"""OpenCV ChArUco calibration for MAMMA camera rigs.

The tool estimates intrinsics independently from a moving target, then uses
known target geometry to express every camera in a shared metric world. Three
targets are supported:

``planar``
    A conventional ChArUco board.  At the anchor frame it must be visible in
    every camera and lie flat; its normal defines world +Z.

``cube``
    Six generated ChArUco faces with non-overlapping marker ID ranges.  The
    cube may show a different face to each camera.  Its centre is the world
    origin and the face labelled TOP defines world +Z.

``ground_array``
    Multiple small boards with non-overlapping IDs and surveyed planar poses.
    Each camera may use a different board subset and a different video frame.

The output is the native MAMMA YAML schema.  OpenCV's five-parameter Brown
distortion is retained as ``opencv_brown``.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

import numpy as np


class CalibrationToolError(RuntimeError):
    """An actionable calibration or target-generation error."""


ProgressCallback = Callable[[str, float, str], None]

VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm"}
DICTIONARIES = (
    "DICT_4X4_250",
    "DICT_4X4_1000",
    "DICT_5X5_250",
    "DICT_5X5_1000",
    "DICT_6X6_250",
    "DICT_6X6_1000",
    "DICT_7X7_250",
    "DICT_7X7_1000",
)
FACE_NAMES = ("FRONT", "RIGHT", "BACK", "LEFT", "TOP", "BOTTOM")


def _opencv():
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - environment failure
        raise CalibrationToolError(
            "OpenCV is required. Install opencv-python>=4.7 in the MAMMA environment."
        ) from exc
    if not hasattr(cv2, "aruco") or not hasattr(cv2.aruco, "CharucoDetector"):
        raise CalibrationToolError(
            "This OpenCV build does not include the modern aruco/ChArUco API. "
            "Install opencv-python>=4.7 (or opencv-contrib-python for older builds)."
        )
    return cv2


def _value(raw: Mapping[str, Any], snake: str, camel: str, default: Any) -> Any:
    if snake in raw:
        return raw[snake]
    if camel in raw:
        return raw[camel]
    return default


def normalize_target_config(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Validate UI/CLI target settings and return canonical SI-unit values."""
    raw = raw or {}
    kind = str(_value(raw, "type", "type", "cube")).strip().lower()
    if kind not in {"planar", "cube", "ground_array"}:
        raise CalibrationToolError(
            "Target type must be 'planar', 'cube', or 'ground_array'."
        )

    dictionary = str(_value(raw, "dictionary", "dictionary", "DICT_5X5_1000"))
    if dictionary not in DICTIONARIES:
        raise CalibrationToolError(
            f"Unsupported dictionary {dictionary!r}; choose one of {', '.join(DICTIONARIES)}."
        )

    try:
        squares_x = int(_value(raw, "squares_x", "squaresX", 5))
        squares_y = int(_value(raw, "squares_y", "squaresY", 7))
        default_square_mm = 30.0 if kind == "ground_array" else 50.0
        default_marker_mm = 21.0 if kind == "ground_array" else 36.0
        square_mm = (
            float(raw["square_length_m"]) * 1000.0
            if "square_length_m" in raw else
            float(_value(raw, "square_length_mm", "squareLengthMm", default_square_mm))
        )
        marker_mm = (
            float(raw["marker_length_m"]) * 1000.0
            if "marker_length_m" in raw else
            float(_value(raw, "marker_length_mm", "markerLengthMm", default_marker_mm))
        )
        cube_mm = (
            float(raw["cube_size_m"]) * 1000.0
            if "cube_size_m" in raw else
            float(_value(raw, "cube_size_mm", "cubeSizeMm", 400.0))
        )
        dpi = int(_value(raw, "dpi", "dpi", 300))
    except (TypeError, ValueError) as exc:
        raise CalibrationToolError("Target dimensions must be numeric.") from exc

    if squares_x < 3 or squares_y < 3:
        raise CalibrationToolError("A ChArUco board needs at least 3 x 3 squares.")
    if squares_x > 20 or squares_y > 20:
        raise CalibrationToolError("Board size is limited to 20 x 20 squares.")
    if square_mm <= 0 or marker_mm <= 0 or marker_mm >= square_mm:
        raise CalibrationToolError("Marker length must be positive and smaller than square length.")
    if dpi < 100 or dpi > 1200:
        raise CalibrationToolError("Print DPI must be between 100 and 1200.")
    # Generated sheets include 12 mm white margins and a 12 mm label band.
    required_cube_mm = max(
        squares_x * square_mm + 24.0,
        squares_y * square_mm + 36.0,
    )
    if kind == "cube" and cube_mm < required_cube_mm:
        required = required_cube_mm
        raise CalibrationToolError(
            f"Cube edge is too small for the board and detection margin; "
            f"use at least {required:.1f} mm."
        )

    normalized = {
        "type": kind,
        "dictionary": dictionary,
        "squares_x": squares_x,
        "squares_y": squares_y,
        "square_length_m": square_mm / 1000.0,
        "marker_length_m": marker_mm / 1000.0,
        "cube_size_m": cube_mm / 1000.0,
        "dpi": dpi,
    }
    if kind == "ground_array":
        raw_boards = raw.get("boards") or [
            {"name": f"BOARD_{index + 1:02d}",
             "xMm": float((index % 3) - 1) * 1000.0,
             "yMm": float(index // 3) * 1200.0,
             "yawDeg": 0.0}
            for index in range(6)
        ]
        if not isinstance(raw_boards, Sequence) or isinstance(raw_boards, (str, bytes)):
            raise CalibrationToolError("Ground-array boards must be a list.")
        if not 2 <= len(raw_boards) <= 50:
            raise CalibrationToolError("A ground array needs between 2 and 50 boards.")
        boards: list[dict[str, Any]] = []
        names: set[str] = set()
        for index, item in enumerate(raw_boards):
            if not isinstance(item, Mapping):
                raise CalibrationToolError(f"Ground board {index + 1} must be an object.")
            name = str(item.get("name") or f"BOARD_{index + 1:02d}").strip()
            if not name or not name.replace("_", "").replace("-", "").isalnum():
                raise CalibrationToolError(
                    f"Ground board {index + 1} needs an alphanumeric name."
                )
            if name in names:
                raise CalibrationToolError(f"Duplicate ground-board name: {name}")
            try:
                x_m = (float(item["x_m"]) if "x_m" in item
                       else float(item.get("xMm", 0.0)) / 1000.0)
                y_m = (float(item["y_m"]) if "y_m" in item
                       else float(item.get("yMm", 0.0)) / 1000.0)
                yaw_deg = float(item.get("yaw_deg", item.get("yawDeg", 0.0)))
            except (TypeError, ValueError) as exc:
                raise CalibrationToolError(
                    f"Ground board {name} has invalid X, Y, or rotation."
                ) from exc
            if not all(math.isfinite(v) for v in (x_m, y_m, yaw_deg)):
                raise CalibrationToolError(f"Ground board {name} values must be finite.")
            names.add(name)
            boards.append({"name": name, "x_m": x_m, "y_m": y_m,
                           "yaw_deg": yaw_deg})
        normalized["boards"] = boards
    return normalized


@dataclass
class Face:
    name: str
    board: Any
    centre: np.ndarray
    axis_u: np.ndarray
    axis_v: np.ndarray
    marker_ids: list[int]

    def object_points(self, local_points: np.ndarray, board_width: float,
                      board_height: float) -> np.ndarray:
        local = np.asarray(local_points, dtype=np.float64).reshape(-1, 3)
        u = local[:, 0] - board_width / 2.0
        v = local[:, 1] - board_height / 2.0
        return (
            self.centre[None, :]
            + u[:, None] * self.axis_u[None, :]
            + v[:, None] * self.axis_v[None, :]
        )


@dataclass
class FaceDetection:
    face: Face
    corners: np.ndarray
    ids: np.ndarray


@dataclass
class Detection:
    object_points: np.ndarray
    image_points: np.ndarray
    faces: list[FaceDetection]

    @property
    def count(self) -> int:
        return int(len(self.image_points))


class TargetModel:
    """Generated OpenCV boards plus their common world geometry."""

    def __init__(self, raw_config: Mapping[str, Any] | None = None):
        cv2 = _opencv()
        self.config = normalize_target_config(raw_config)
        cfg = self.config
        dictionary_id = getattr(cv2.aruco, cfg["dictionary"], None)
        if dictionary_id is None:
            raise CalibrationToolError(
                f"OpenCV {cv2.__version__} does not provide {cfg['dictionary']}."
            )
        self.dictionary = cv2.aruco.getPredefinedDictionary(dictionary_id)
        self.board_width = cfg["squares_x"] * cfg["square_length_m"]
        self.board_height = cfg["squares_y"] * cfg["square_length_m"]

        probe = cv2.aruco.CharucoBoard(
            (cfg["squares_x"], cfg["squares_y"]),
            cfg["square_length_m"], cfg["marker_length_m"], self.dictionary,
        )
        marker_count = int(len(probe.getIds()))
        face_count = (
            6 if cfg["type"] == "cube"
            else len(cfg["boards"]) if cfg["type"] == "ground_array"
            else 1
        )
        capacity = int(self.dictionary.bytesList.shape[0])
        if marker_count * face_count > capacity:
            raise CalibrationToolError(
                f"{cfg['dictionary']} has {capacity} markers, but this target needs "
                f"{marker_count * face_count}. Choose a larger dictionary or fewer squares."
            )

        self.faces = self._make_faces(cv2, marker_count)
        self.marker_detector = cv2.aruco.ArucoDetector(self.dictionary)
        self.detectors = {
            face.name: cv2.aruco.CharucoDetector(face.board) for face in self.faces
        }

    def _make_faces(self, cv2: Any, marker_count: int) -> list[Face]:
        cfg = self.config
        if cfg["type"] == "planar":
            definitions = [
                # OpenCV 4.6+ ChArUco +Z points *into* the printed board.
                # Mapping printed-down to world -Y therefore makes the
                # visible face point upward while preserving a rigid basis.
                ("BOARD", (0, 0, 0), (1, 0, 0), (0, -1, 0)),
            ]
        elif cfg["type"] == "cube":
            e = cfg["cube_size_m"] / 2.0
            # World axes: X right, Y forward, Z up.  Each face's V axis is
            # the printed top-to-bottom direction when the cube is upright.
            definitions = [
                ("FRONT",  (0, -e, 0), (1, 0, 0), (0, 0, -1)),
                ("RIGHT",  (e, 0, 0),  (0, 1, 0), (0, 0, -1)),
                ("BACK",   (0, e, 0),  (-1, 0, 0), (0, 0, -1)),
                ("LEFT",   (-e, 0, 0), (0, -1, 0), (0, 0, -1)),
                ("TOP",    (0, 0, e),  (1, 0, 0), (0, -1, 0)),
                ("BOTTOM", (0, 0, -e), (1, 0, 0), (0, 1, 0)),
            ]
        else:
            definitions = []
            for item in cfg["boards"]:
                yaw = math.radians(item["yaw_deg"])
                # yaw is the printed board's right-edge direction from +X.
                # Printed-down is chosen 90° clockwise so OpenCV board +Z
                # points into the floor and the visible face points world +Z.
                axis_u = (math.cos(yaw), math.sin(yaw), 0.0)
                axis_v = (math.sin(yaw), -math.cos(yaw), 0.0)
                definitions.append((
                    item["name"], (item["x_m"], item["y_m"], 0.0),
                    axis_u, axis_v,
                ))

        faces: list[Face] = []
        for index, (name, centre, axis_u, axis_v) in enumerate(definitions):
            ids = np.arange(
                index * marker_count, (index + 1) * marker_count, dtype=np.int32
            )
            board = cv2.aruco.CharucoBoard(
                (cfg["squares_x"], cfg["squares_y"]),
                cfg["square_length_m"], cfg["marker_length_m"],
                self.dictionary, ids,
            )
            faces.append(Face(
                name=name,
                board=board,
                centre=np.asarray(centre, dtype=np.float64),
                axis_u=np.asarray(axis_u, dtype=np.float64),
                axis_v=np.asarray(axis_v, dtype=np.float64),
                marker_ids=[int(v) for v in ids],
            ))
        return faces

    def detect(self, image: np.ndarray) -> Detection:
        marker_corners, marker_ids, _rejected = self.marker_detector.detectMarkers(image)
        if marker_ids is None or not len(marker_ids):
            return Detection(np.empty((0, 3)), np.empty((0, 2)), [])

        object_parts: list[np.ndarray] = []
        image_parts: list[np.ndarray] = []
        detections: list[FaceDetection] = []
        for face in self.faces:
            corners, ids, _mc, _mi = self.detectors[face.name].detectBoard(
                image, None, None, marker_corners, marker_ids
            )
            if ids is None or corners is None or len(ids) == 0:
                continue
            ids_flat = np.asarray(ids, dtype=np.int32).reshape(-1)
            local = np.asarray(face.board.getChessboardCorners(), dtype=np.float64)[ids_flat]
            world = face.object_points(local, self.board_width, self.board_height)
            pixels = np.asarray(corners, dtype=np.float64).reshape(-1, 2)
            object_parts.append(world)
            image_parts.append(pixels)
            detections.append(FaceDetection(face, np.asarray(corners), np.asarray(ids)))

        if not object_parts:
            return Detection(np.empty((0, 3)), np.empty((0, 2)), [])
        return Detection(
            np.concatenate(object_parts, axis=0),
            np.concatenate(image_parts, axis=0),
            detections,
        )

    def annotate(self, image: np.ndarray, detection: Detection,
                 camera_matrix: np.ndarray | None = None,
                 distortion: np.ndarray | None = None,
                 rvec: np.ndarray | None = None,
                 tvec: np.ndarray | None = None) -> np.ndarray:
        cv2 = _opencv()
        out = image.copy()
        palette = ((67, 217, 173), (255, 184, 77), (112, 173, 255),
                   (220, 130, 255), (80, 220, 255), (255, 130, 130))
        for index, item in enumerate(detection.faces):
            color = palette[index % len(palette)]
            cv2.aruco.drawDetectedCornersCharuco(out, item.corners, item.ids, color)
            point = tuple(np.round(item.corners.reshape(-1, 2)[0]).astype(int))
            cv2.putText(out, item.face.name, point, cv2.FONT_HERSHEY_SIMPLEX,
                        0.65, color, 2, cv2.LINE_AA)
        if all(v is not None for v in (camera_matrix, distortion, rvec, tvec)):
            axis = max(self.config["square_length_m"] * 2.0, 0.05)
            cv2.drawFrameAxes(out, camera_matrix, distortion, rvec, tvec, axis, 3)
        cv2.putText(out, f"{detection.count} ChArUco corners", (18, 32),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.75, (35, 245, 220), 2, cv2.LINE_AA)
        return out


def _pil_png(image: np.ndarray, dpi: int) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.fromarray(image).save(buf, format="PNG", dpi=(dpi, dpi))
    return buf.getvalue()


def generate_target_pack(raw_config: Mapping[str, Any] | None,
                         destination: str | os.PathLike[str]) -> Path:
    """Create printable target PNGs, placement manifest, and instructions."""
    cv2 = _opencv()
    target = TargetModel(raw_config)
    cfg = target.config
    dpi = cfg["dpi"]
    px_per_m = dpi / 0.0254
    board_w_px = max(300, int(round(target.board_width * px_per_m)))
    board_h_px = max(300, int(round(target.board_height * px_per_m)))
    margin_px = int(round(0.012 * px_per_m))
    label_px = int(round(0.012 * px_per_m))

    destination = Path(destination).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "target": cfg,
        "board_size_mm": [target.board_width * 1000.0, target.board_height * 1000.0],
        "faces": [],
    }

    with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
        for face in target.faces:
            board = face.board.generateImage((board_w_px, board_h_px), marginSize=0,
                                             borderBits=1)
            canvas = np.full(
                (board_h_px + 2 * margin_px + label_px,
                 board_w_px + 2 * margin_px), 255, dtype=np.uint8
            )
            canvas[margin_px + label_px:margin_px + label_px + board_h_px,
                   margin_px:margin_px + board_w_px] = board
            cv2.putText(canvas, f"MAMMA {face.name}  |  print at 100% / actual size",
                        (margin_px, max(20, margin_px + label_px - 10)),
                        cv2.FONT_HERSHEY_SIMPLEX, max(0.45, dpi / 600.0), 0,
                        max(1, dpi // 150), cv2.LINE_AA)
            filename = f"charuco_{face.name.lower()}_{dpi}dpi.png"
            archive.writestr(filename, _pil_png(canvas, dpi))
            face_manifest = {
                "name": face.name,
                "file": filename,
                "marker_ids": [min(face.marker_ids), max(face.marker_ids)],
            }
            if cfg["type"] == "ground_array":
                layout = next(item for item in cfg["boards"] if item["name"] == face.name)
                face_manifest["ground_pose"] = {
                    "x_mm": layout["x_m"] * 1000.0,
                    "y_mm": layout["y_m"] * 1000.0,
                    "yaw_deg": layout["yaw_deg"],
                }
            manifest["faces"].append(face_manifest)

        instructions = [
            "MAMMA ChArUco calibration target",
            "=================================",
            "",
            "Print every PNG at 100% / actual size. Disable 'fit to page'.",
            f"Verify the black/white board rectangle measures "
            f"{target.board_width * 1000:.1f} x {target.board_height * 1000:.1f} mm.",
            "Keep the white margin; it improves marker detection.",
        ]
        if cfg["type"] == "cube":
            instructions += [
                "",
                f"Centre each board on a rigid {cfg['cube_size_m'] * 1000:.1f} mm cube face.",
                "Attach faces in the labelled FRONT/RIGHT/BACK/LEFT/TOP/BOTTOM positions.",
                "Side faces: point each label edge toward TOP.",
                "TOP face: point the label edge toward BACK. BOTTOM: point it toward FRONT.",
                "Keep TOP facing upward during the synchronized anchor frame.",
            ]
        elif cfg["type"] == "ground_array":
            instructions += [
                "",
                "Use BOARD_01 (or any one generated board) as the small handheld intrinsic target.",
                "After intrinsic recording, mount every board rigidly and lay it printed-side up.",
                "Place each board centre at the measured X/Y in ground_layout.csv.",
                "yaw_deg is the printed board's right-edge direction measured from world +X.",
                "Boards must not move between the layout measurement and extrinsic recordings.",
                "Ground-array extrinsic recordings may be captured separately per camera because the array is static.",
            ]
            rows = ["name,x_mm,y_mm,yaw_deg"] + [
                f"{item['name']},{item['x_m'] * 1000.0:.6f},"
                f"{item['y_m'] * 1000.0:.6f},{item['yaw_deg']:.6f}"
                for item in cfg["boards"]
            ]
            archive.writestr("ground_layout.csv", "\n".join(rows) + "\n")
        else:
            instructions += [
                "",
                "Mount the board flat on a rigid surface.",
                "At the synchronized anchor frame, lay it flat so its normal is world +Z.",
            ]
        archive.writestr("README.txt", "\n".join(instructions) + "\n")
        archive.writestr("target_manifest.json", json.dumps(manifest, indent=2))
    return destination


def inspect_video_directory(directory: str | os.PathLike[str], recursive: bool = False
                            ) -> list[dict[str, Any]]:
    """Return camera-name and OpenCV metadata for videos in a directory."""
    cv2 = _opencv()
    root = Path(directory).expanduser().resolve()
    if not root.is_dir():
        raise CalibrationToolError(f"Video directory does not exist: {root}")
    iterator: Iterable[Path] = root.rglob("*") if recursive else root.iterdir()
    paths = sorted(
        p for p in iterator if p.is_file() and p.suffix.lower() in VIDEO_EXTENSIONS
    )
    if not paths:
        raise CalibrationToolError(f"No supported video files found in {root}.")

    videos: list[dict[str, Any]] = []
    for path in paths:
        name = path.stem
        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            raise CalibrationToolError(f"OpenCV could not open video: {path}")
        try:
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = float(cap.get(cv2.CAP_PROP_FPS))
        finally:
            cap.release()
        if width <= 0 or height <= 0 or frames <= 0:
            raise CalibrationToolError(f"Video has invalid metadata: {path}")
        videos.append({
            "name": name,
            "path": str(path),
            "width": width,
            "height": height,
            "frameCount": frames,
            "fps": fps,
            "durationSeconds": frames / fps if fps > 0 else None,
        })
    return videos


def _normalize_videos(raw: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    cv2 = _opencv()
    if len(raw) < 2:
        raise CalibrationToolError("Multi-camera calibration needs at least two videos.")
    videos: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in raw:
        name = str(entry.get("name") or "").strip()
        path = Path(str(entry.get("path") or "")).expanduser().resolve()
        if not name:
            raise CalibrationToolError("Every video needs a camera name.")
        if name in seen:
            raise CalibrationToolError(f"Duplicate camera name: {name}")
        if not path.is_file():
            raise CalibrationToolError(f"Video for {name} does not exist: {path}")
        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            raise CalibrationToolError(f"OpenCV could not open {path}")
        try:
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = float(cap.get(cv2.CAP_PROP_FPS))
        finally:
            cap.release()
        if min(width, height, frames) <= 0:
            raise CalibrationToolError(f"Invalid video metadata for {name}: {path}")
        seen.add(name)
        videos.append({"name": name, "path": str(path), "width": width,
                       "height": height, "frames": frames, "fps": fps})
    return videos


def _frame(cap: Any, index: int) -> np.ndarray:
    cv2 = _opencv()
    cap.set(cv2.CAP_PROP_POS_FRAMES, int(index))
    ok, image = cap.read()
    if not ok or image is None:
        raise CalibrationToolError(f"Could not decode frame {index} from the video.")
    return image


def _view_errors(object_points: Sequence[np.ndarray], image_points: Sequence[np.ndarray],
                 camera_matrix: np.ndarray, distortion: np.ndarray,
                 rvecs: Sequence[np.ndarray], tvecs: Sequence[np.ndarray]) -> list[float]:
    cv2 = _opencv()
    errors: list[float] = []
    for obj, img, rvec, tvec in zip(object_points, image_points, rvecs, tvecs):
        projected, _ = cv2.projectPoints(obj, rvec, tvec, camera_matrix, distortion)
        delta = projected.reshape(-1, 2) - img.reshape(-1, 2)
        errors.append(float(np.sqrt(np.mean(np.sum(delta * delta, axis=1)))))
    return errors


def _calibrate_intrinsics(observations: list[Detection], image_size: tuple[int, int],
                          min_views: int) -> dict[str, Any]:
    cv2 = _opencv()
    if len(observations) < min_views:
        raise CalibrationToolError(
            f"Only {len(observations)} usable target views were found; at least {min_views} "
            "are required. Move the target through more angles and fill the image."
        )
    objects = [d.object_points.astype(np.float32) for d in observations]
    images = [d.image_points.astype(np.float32) for d in observations]
    width, height = image_size
    focal = float(max(width, height))
    initial_k = np.array([[focal, 0, width / 2.0], [0, focal, height / 2.0],
                          [0, 0, 1]], dtype=np.float64)
    flags = cv2.CALIB_USE_INTRINSIC_GUESS
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 100, 1e-9)

    def solve(obj: list[np.ndarray], img: list[np.ndarray]):
        return cv2.calibrateCamera(
            obj, img, image_size, initial_k.copy(), np.zeros((5, 1)),
            flags=flags, criteria=criteria,
        )

    rms, k, dist, rvecs, tvecs = solve(objects, images)
    errors = _view_errors(objects, images, k, dist, rvecs, tvecs)
    median = float(np.median(errors))
    mad = float(np.median(np.abs(np.asarray(errors) - median)))
    threshold = median + max(0.35, 3.5 * mad)
    keep = [index for index, error in enumerate(errors) if error <= threshold]
    if len(keep) >= min_views and len(keep) < len(objects):
        objects = [objects[index] for index in keep]
        images = [images[index] for index in keep]
        rms, k, dist, rvecs, tvecs = solve(objects, images)
        errors = _view_errors(objects, images, k, dist, rvecs, tvecs)

    all_pixels = np.concatenate([p.reshape(-1, 2) for p in images], axis=0)
    extent = np.ptp(all_pixels, axis=0)
    coverage = float(np.clip((extent[0] / width) * (extent[1] / height), 0.0, 1.0))
    return {
        "camera_matrix": k,
        "distortion": np.asarray(dist, dtype=np.float64).reshape(-1)[:5],
        "rms": float(rms),
        "view_errors": errors,
        "views": len(objects),
        "rejected_views": len(observations) - len(objects),
        "coverage": coverage,
    }


def _rotmat_to_hamilton(rotation: np.ndarray) -> list[float]:
    """Convert a proper rotation matrix to normalized Hamilton [w,x,y,z]."""
    r = np.asarray(rotation, dtype=np.float64)
    trace = float(np.trace(r))
    if trace > 0:
        s = math.sqrt(trace + 1.0) * 2.0
        q = np.array([0.25 * s, (r[2, 1] - r[1, 2]) / s,
                      (r[0, 2] - r[2, 0]) / s, (r[1, 0] - r[0, 1]) / s])
    else:
        index = int(np.argmax(np.diag(r)))
        if index == 0:
            s = math.sqrt(1.0 + r[0, 0] - r[1, 1] - r[2, 2]) * 2.0
            q = np.array([(r[2, 1] - r[1, 2]) / s, 0.25 * s,
                          (r[0, 1] + r[1, 0]) / s, (r[0, 2] + r[2, 0]) / s])
        elif index == 1:
            s = math.sqrt(1.0 + r[1, 1] - r[0, 0] - r[2, 2]) * 2.0
            q = np.array([(r[0, 2] - r[2, 0]) / s,
                          (r[0, 1] + r[1, 0]) / s, 0.25 * s,
                          (r[1, 2] + r[2, 1]) / s])
        else:
            s = math.sqrt(1.0 + r[2, 2] - r[0, 0] - r[1, 1]) * 2.0
            q = np.array([(r[1, 0] - r[0, 1]) / s,
                          (r[0, 2] + r[2, 0]) / s,
                          (r[1, 2] + r[2, 1]) / s, 0.25 * s])
    q /= np.linalg.norm(q)
    if q[0] < 0:
        q = -q
    return [float(v) for v in q]


def _camera_pose(detection: Detection, intrinsic: Mapping[str, Any]) -> dict[str, Any]:
    cv2 = _opencv()
    obj = detection.object_points.astype(np.float64)
    img = detection.image_points.astype(np.float64)
    k = np.asarray(intrinsic["camera_matrix"], dtype=np.float64)
    dist = np.asarray(intrinsic["distortion"], dtype=np.float64)
    ok, rvec, tvec, inliers = cv2.solvePnPRansac(
        obj, img, k, dist, iterationsCount=300, reprojectionError=3.0,
        confidence=0.999, flags=cv2.SOLVEPNP_ITERATIVE,
    )
    if not ok:
        ok, rvec, tvec = cv2.solvePnP(obj, img, k, dist, flags=cv2.SOLVEPNP_ITERATIVE)
        inliers = None
    if not ok:
        raise CalibrationToolError("OpenCV could not solve the anchor-frame camera pose.")
    refine_obj, refine_img = obj, img
    if inliers is not None and len(inliers) >= 6:
        inlier_indices = np.asarray(inliers).reshape(-1)
        refine_obj, refine_img = obj[inlier_indices], img[inlier_indices]
    if hasattr(cv2, "solvePnPRefineLM"):
        rvec, tvec = cv2.solvePnPRefineLM(
            refine_obj, refine_img, k, dist, rvec, tvec
        )
    rotation_cw, _ = cv2.Rodrigues(rvec)
    rotation_wc = rotation_cw.T
    position = (-rotation_wc @ np.asarray(tvec).reshape(3)).reshape(3)
    projected, _ = cv2.projectPoints(refine_obj, rvec, tvec, k, dist)
    delta = projected.reshape(-1, 2) - refine_img
    error = float(np.sqrt(np.mean(np.sum(delta * delta, axis=1))))
    return {
        "rvec": rvec,
        "tvec": tvec,
        "translation": [float(v) for v in position],
        "quaternion": _rotmat_to_hamilton(rotation_wc),
        "reprojection_error": error,
        "inliers": int(len(inliers)) if inliers is not None else int(len(obj)),
    }


def _sampling(raw: Mapping[str, Any] | None) -> dict[str, Any]:
    raw = raw or {}
    try:
        maximum = int(_value(raw, "max_frames", "maxFrames", 80))
        minimum_corners = int(_value(raw, "min_corners", "minCorners", 8))
        minimum_views = int(_value(raw, "min_views", "minViews", 8))
        anchor_search = int(_value(raw, "anchor_search_frames", "anchorSearchFrames", 60))
        anchor_raw = _value(raw, "anchor_frame", "anchorFrame", None)
        anchor_frame = None if anchor_raw in (None, "") else int(anchor_raw)
    except (TypeError, ValueError) as exc:
        raise CalibrationToolError("Sampling settings must be whole numbers.") from exc
    if maximum < minimum_views or maximum > 1000:
        raise CalibrationToolError("Sample frames must be between min views and 1000.")
    if minimum_corners < 4:
        raise CalibrationToolError("At least four corners are required per view.")
    if minimum_views < 5:
        raise CalibrationToolError("At least five usable views are required.")
    if anchor_search < 1 or anchor_search > 1000:
        raise CalibrationToolError("Anchor search frames must be between 1 and 1000.")
    if anchor_frame is not None and anchor_frame < 0:
        raise CalibrationToolError("Anchor frame cannot be negative.")
    return {"max_frames": maximum, "min_corners": minimum_corners,
            "min_views": minimum_views, "anchor_search_frames": anchor_search,
            "anchor_frame": anchor_frame}


def _normalize_intrinsic_videos(
    raw: Sequence[Mapping[str, Any]],
    rig_videos: Sequence[Mapping[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Validate any number of intrinsic clips and group them by camera."""
    cv2 = _opencv()
    references = {str(video["name"]): video for video in rig_videos}
    grouped: dict[str, list[dict[str, Any]]] = {name: [] for name in references}
    for entry in raw:
        name = str(
            entry.get("cameraName") or entry.get("camera") or entry.get("name") or ""
        ).strip()
        path = Path(str(entry.get("path") or "")).expanduser().resolve()
        if name not in references:
            raise CalibrationToolError(
                f"Intrinsic recording {path.name!r} is assigned to unknown camera {name!r}."
            )
        if not path.is_file():
            raise CalibrationToolError(f"Intrinsic video for {name} does not exist: {path}")
        cap = cv2.VideoCapture(str(path))
        if not cap.isOpened():
            raise CalibrationToolError(f"OpenCV could not open {path}")
        try:
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
            frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            fps = float(cap.get(cv2.CAP_PROP_FPS))
        finally:
            cap.release()
        reference = references[name]
        if (width, height) != (reference["width"], reference["height"]):
            raise CalibrationToolError(
                f"{name}: intrinsic clip {path.name} is {width}x{height}, but the "
                f"extrinsic recording is {reference['width']}x{reference['height']}."
            )
        if frames <= 0:
            raise CalibrationToolError(f"Intrinsic video has no readable frames: {path}")
        grouped[name].append({"name": name, "path": str(path), "width": width,
                              "height": height, "frames": frames, "fps": fps})
    missing = [name for name, clips in grouped.items() if not clips]
    if missing:
        raise CalibrationToolError(
            "Missing intrinsic recording for cameras: " + ", ".join(missing)
        )
    return grouped


def _intrinsic_target(target: TargetModel) -> TargetModel:
    """Use the first ground-array board as the small handheld target."""
    if target.config["type"] != "ground_array":
        return target
    cfg = target.config
    return TargetModel({
        "type": "planar",
        "dictionary": cfg["dictionary"],
        "squares_x": cfg["squares_x"],
        "squares_y": cfg["squares_y"],
        "square_length_m": cfg["square_length_m"],
        "marker_length_m": cfg["marker_length_m"],
        "dpi": cfg["dpi"],
    })


def _calibrate_intrinsics_from_clips(
    grouped: Mapping[str, Sequence[Mapping[str, Any]]],
    rig_videos: Sequence[Mapping[str, Any]],
    target: TargetModel,
    sampling: Mapping[str, Any],
    report: ProgressCallback,
) -> dict[str, dict[str, Any]]:
    cv2 = _opencv()
    intrinsics: dict[str, dict[str, Any]] = {}
    for camera_index, video in enumerate(rig_videos):
        clips = list(grouped[video["name"]])
        per_clip = max(1, math.ceil(sampling["max_frames"] / len(clips)))
        observations: list[Detection] = []
        sampled = 0
        planned = sum(min(per_clip, clip["frames"]) for clip in clips)
        for clip in clips:
            cap = cv2.VideoCapture(clip["path"])
            indices = np.unique(np.linspace(
                0, clip["frames"] - 1, min(per_clip, clip["frames"]), dtype=np.int64,
            ))
            try:
                for frame_index in indices:
                    detected = target.detect(_frame(cap, int(frame_index)))
                    if detected.count >= sampling["min_corners"]:
                        observations.append(detected)
                    sampled += 1
                    fraction = (camera_index + sampled / max(1, planned)) / len(rig_videos)
                    report(
                        "intrinsics", 0.05 + 0.57 * fraction,
                        f"{video['name']}: {len(observations)} usable views "
                        f"from {len(clips)} clip(s) ({sampled}/{planned} sampled)",
                    )
            finally:
                cap.release()
        try:
            solved = _calibrate_intrinsics(
                observations, (video["width"], video["height"]),
                sampling["min_views"],
            )
        except CalibrationToolError as exc:
            raise CalibrationToolError(f"{video['name']}: {exc}") from exc
        solved["source"] = "recordings"
        intrinsics[video["name"]] = solved
    return intrinsics


def _load_reused_intrinsics(
    calibration_path: str | os.PathLike[str],
    rig_videos: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    from capture.calibration import load_calibration
    path = Path(calibration_path).expanduser().resolve()
    if not path.is_file():
        raise CalibrationToolError(f"Intrinsic calibration does not exist: {path}")
    calibration = load_calibration(path)
    result: dict[str, dict[str, Any]] = {}
    for video in rig_videos:
        camera = calibration.cameras.get(video["name"])
        if camera is None:
            raise CalibrationToolError(
                f"Intrinsic calibration has no camera named {video['name']!r}."
            )
        if (camera.width, camera.height) != (video["width"], video["height"]):
            raise CalibrationToolError(
                f"{video['name']}: reused intrinsics are {camera.width}x{camera.height}, "
                f"but the extrinsic recording is {video['width']}x{video['height']}."
            )
        if camera.distortion_model not in {"radtan", "opencv_brown"}:
            raise CalibrationToolError(
                f"{video['name']}: {camera.distortion_model} cannot be reused by OpenCV "
                "solvePnP. Use OpenCV Brown/radtan intrinsics or new intrinsic recordings."
            )
        distortion = list(float(value) for value in camera.distortion_coeffs)
        distortion += [0.0] * (5 - len(distortion))
        result[video["name"]] = {
            "camera_matrix": camera.intrinsics.astype(np.float64),
            "distortion": np.asarray(distortion[:5], dtype=np.float64),
            "rms": None,
            "view_errors": [],
            "views": 0,
            "rejected_views": 0,
            "coverage": None,
            "source": "reused",
        }
    return result


def _candidate_frames(video: Mapping[str, Any], sampling: Mapping[str, Any]) -> list[int]:
    explicit = sampling["anchor_frame"]
    if explicit is not None:
        if explicit >= video["frames"]:
            raise CalibrationToolError(
                f"Anchor frame {explicit} is outside {video['name']} "
                f"({video['frames']} frames)."
            )
        return [int(explicit)]
    return [int(value) for value in np.unique(np.linspace(
        0, video["frames"] - 1,
        min(sampling["anchor_search_frames"], video["frames"]), dtype=np.int64,
    ))]


def _find_ground_anchors(
    videos: Sequence[Mapping[str, Any]], target: TargetModel,
    sampling: Mapping[str, Any], report: ProgressCallback,
) -> tuple[dict[str, int], dict[str, np.ndarray], dict[str, Detection]]:
    """Choose each camera's best frame; the surveyed array is static."""
    cv2 = _opencv()
    anchor_frames: dict[str, int] = {}
    anchor_images: dict[str, np.ndarray] = {}
    anchor_detections: dict[str, Detection] = {}
    for camera_index, video in enumerate(videos):
        candidates = _candidate_frames(video, sampling)
        cap = cv2.VideoCapture(video["path"])
        best: tuple[int, int, np.ndarray, Detection] | None = None
        best_corners = 0
        try:
            for candidate_index, frame_index in enumerate(candidates):
                image = _frame(cap, frame_index)
                detected = target.detect(image)
                best_corners = max(best_corners, detected.count)
                # More distinct boards improves world coverage after corner count.
                score = detected.count * 100 + len(detected.faces)
                if detected.count >= sampling["min_corners"] and (
                    best is None or score > best[0]
                ):
                    best = (score, frame_index, image, detected)
                fraction = (
                    camera_index + (candidate_index + 1) / len(candidates)
                ) / len(videos)
                report(
                    "anchor", 0.64 + 0.18 * fraction,
                    f"{video['name']}: best ground-array view has "
                    f"{best_corners} corners ({candidate_index + 1}/{len(candidates)})",
                )
        finally:
            cap.release()
        if best is None:
            raise CalibrationToolError(
                f"{video['name']}: no frame detected at least "
                f"{sampling['min_corners']} ground-array corners (best {best_corners}). "
                "Move a board closer, improve lighting, or sample more frames."
            )
        _score, frame_index, image, detected = best
        anchor_frames[video["name"]] = frame_index
        anchor_images[video["name"]] = image
        anchor_detections[video["name"]] = detected
    return anchor_frames, anchor_images, anchor_detections


def _find_synchronized_anchor(
    videos: Sequence[Mapping[str, Any]], target: TargetModel,
    sampling: Mapping[str, Any], report: ProgressCallback,
) -> tuple[dict[str, int], dict[str, np.ndarray], dict[str, Detection]]:
    cv2 = _opencv()
    common_frames = min(video["frames"] for video in videos)
    if sampling["anchor_frame"] is not None:
        if sampling["anchor_frame"] >= common_frames:
            raise CalibrationToolError(
                f"Anchor frame {sampling['anchor_frame']} is outside the shortest video "
                f"({common_frames} frames)."
            )
        candidates = [sampling["anchor_frame"]]
    else:
        candidates = [int(value) for value in np.unique(np.linspace(
            0, common_frames - 1,
            min(sampling["anchor_search_frames"], common_frames), dtype=np.int64,
        ))]

    captures = {video["name"]: cv2.VideoCapture(video["path"]) for video in videos}
    best: tuple[int, int, dict[str, np.ndarray], dict[str, Detection]] | None = None
    best_camera_count = 0
    try:
        for candidate_index, frame_index in enumerate(candidates):
            frames: dict[str, np.ndarray] = {}
            detections: dict[str, Detection] = {}
            for video in videos:
                image = _frame(captures[video["name"]], frame_index)
                detected = target.detect(image)
                frames[video["name"]] = image
                if detected.count >= sampling["min_corners"]:
                    detections[video["name"]] = detected
            best_camera_count = max(best_camera_count, len(detections))
            if len(detections) == len(videos):
                score = min(item.count for item in detections.values()) * 10000 + sum(
                    item.count for item in detections.values()
                )
                if best is None or score > best[0]:
                    best = (score, frame_index, frames, detections)
            report(
                "anchor", 0.64 + 0.18 * (candidate_index + 1) / len(candidates),
                f"Anchor search {candidate_index + 1}/{len(candidates)}; "
                f"best visibility {best_camera_count}/{len(videos)} cameras",
            )
    finally:
        for cap in captures.values():
            cap.release()
    if best is None:
        hint = (
            "Use a cube so different cameras can see different faces, keep it still, and "
            "enter that synchronized frame number explicitly."
            if target.config["type"] == "cube" else
            "The planar board must be visible in every camera at the same frame."
        )
        raise CalibrationToolError(
            f"No anchor frame contained at least {sampling['min_corners']} corners in every "
            f"camera (best was {best_camera_count}/{len(videos)}). {hint}"
        )
    _score, frame_index, images, detections = best
    return ({video["name"]: frame_index for video in videos}, images, detections)


def calibrate_rig(videos_raw: Sequence[Mapping[str, Any]],
                  target_raw: Mapping[str, Any] | None,
                  sampling_raw: Mapping[str, Any] | None,
                  output_path: str | os.PathLike[str],
                  artifacts_dir: str | os.PathLike[str] | None = None,
                  progress: ProgressCallback | None = None,
                  intrinsic_videos_raw: Sequence[Mapping[str, Any]] | None = None,
                  intrinsic_calibration_path: str | os.PathLike[str] | None = None,
                  ) -> dict[str, Any]:
    """Calibrate recordings and write a validated MAMMA YAML file."""
    cv2 = _opencv()
    target = TargetModel(target_raw)
    sampling = _sampling(sampling_raw)
    videos = _normalize_videos(videos_raw)
    report = progress or (lambda _stage, _fraction, _message: None)
    if intrinsic_calibration_path:
        report("intrinsics", 0.05, "Loading reusable camera intrinsics")
        intrinsics = _load_reused_intrinsics(intrinsic_calibration_path, videos)
        report("intrinsics", 0.62, "Reusable intrinsics validated for every camera")
    else:
        # Backward compatibility: without an explicit intrinsic-video list,
        # the rig recordings still serve both stages as in the original tool.
        raw_intrinsics = list(
            intrinsic_videos_raw
            if intrinsic_videos_raw is not None else
            [
                {"cameraName": video["name"], "path": video["path"]}
                for video in videos
            ]
        )
        grouped = _normalize_intrinsic_videos(raw_intrinsics, videos)
        report("intrinsics", 0.02, "Opening small-board intrinsic recordings")
        intrinsics = _calibrate_intrinsics_from_clips(
            grouped, videos, _intrinsic_target(target), sampling, report
        )

    if target.config["type"] == "ground_array":
        report("anchor", 0.64, "Searching each camera for its best static-array frame")
        anchor_frames, anchor_images, anchor_detections = _find_ground_anchors(
            videos, target, sampling, report
        )
    else:
        report("anchor", 0.64, "Searching for a synchronized shared-world frame")
        anchor_frames, anchor_images, anchor_detections = _find_synchronized_anchor(
            videos, target, sampling, report
        )
    output = Path(output_path).expanduser().resolve()
    if output.suffix.lower() not in {".yaml", ".yml"}:
        output = output.with_suffix(".yaml")
    output.parent.mkdir(parents=True, exist_ok=True)
    assets = Path(artifacts_dir).expanduser().resolve() if artifacts_dir else (
        output.parent / f"{output.stem}_calibration_assets"
    )
    assets.mkdir(parents=True, exist_ok=True)

    cameras_yaml: dict[str, Any] = {}
    camera_results: list[dict[str, Any]] = []
    anchor_summary = (
        f"shared frame {next(iter(anchor_frames.values()))}"
        if target.config["type"] != "ground_array"
        and len(set(anchor_frames.values())) == 1
        else "per-camera static-array frames"
    )
    report("extrinsics", 0.84, f"Solving camera poses from {anchor_summary}")
    for index, video in enumerate(videos):
        name = video["name"]
        intrinsic = intrinsics[name]
        pose = _camera_pose(anchor_detections[name], intrinsic)
        k = intrinsic["camera_matrix"]
        dist = intrinsic["distortion"]
        cameras_yaml[name] = {
            "camera_model": "pinhole",
            "distortion_model": "opencv_brown",
            "intrinsics": [float(k[0, 0]), float(k[1, 1]),
                           float(k[0, 2]), float(k[1, 2])],
            "distortion_coeffs": [float(v) for v in dist[:5]],
            "resolution": [int(video["width"]), int(video["height"])],
            "translation": pose["translation"],
            "rotation_quaternion": pose["quaternion"],
        }
        preview = target.annotate(
            anchor_images[name], anchor_detections[name], k, dist,
            pose["rvec"], pose["tvec"],
        )
        max_width = 1600
        if preview.shape[1] > max_width:
            scale = max_width / preview.shape[1]
            preview = cv2.resize(preview, None, fx=scale, fy=scale,
                                 interpolation=cv2.INTER_AREA)
        preview_path = assets / f"{name}_anchor.jpg"
        if not cv2.imwrite(str(preview_path), preview, [cv2.IMWRITE_JPEG_QUALITY, 92]):
            raise CalibrationToolError(f"Could not write preview: {preview_path}")
        errors = intrinsic["view_errors"]
        camera_results.append({
            "name": name,
            "intrinsicSource": intrinsic.get("source", "recordings"),
            "views": intrinsic["views"],
            "rejectedViews": intrinsic["rejected_views"],
            "intrinsicRms": intrinsic["rms"],
            "medianViewError": float(np.median(errors)) if errors else None,
            "coverage": intrinsic["coverage"],
            "anchorFrame": int(anchor_frames[name]),
            "anchorCorners": anchor_detections[name].count,
            "anchorInliers": pose["inliers"],
            "anchorError": pose["reprojection_error"],
            "previewPath": str(preview_path),
        })
        report("extrinsics", 0.84 + 0.11 * (index + 1) / len(videos),
               f"Solved {name} ({pose['reprojection_error']:.2f}px anchor error)")

    generated = datetime.now(timezone.utc).isoformat()
    document = {
        "calibration_tool": {
            "name": "MAMMA OpenCV ChArUco",
            "generated_at": generated,
            "target_type": target.config["type"],
            "dictionary": target.config["dictionary"],
            "anchor_frames": {name: int(value) for name, value in anchor_frames.items()},
        },
        "cameras": cameras_yaml,
    }
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover
        raise CalibrationToolError("PyYAML is required to write MAMMA calibration files.") from exc
    with tempfile.NamedTemporaryFile(
        "w", suffix=output.suffix, prefix=f".{output.stem}.",
        dir=str(output.parent), delete=False, encoding="utf-8",
    ) as handle:
        temporary = Path(handle.name)
        yaml.safe_dump(document, handle, sort_keys=False, default_flow_style=None)
    try:
        from capture.calibration import load_calibration
        load_calibration(temporary)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)

    result = {
        "outputPath": str(output),
        "artifactsDir": str(assets),
        "anchorFrame": (
            int(next(iter(anchor_frames.values())))
            if target.config["type"] != "ground_array"
            and len(set(anchor_frames.values())) == 1
            else None
        ),
        "anchorFrames": {name: int(value) for name, value in anchor_frames.items()},
        "targetType": target.config["type"],
        "generatedAt": generated,
        "cameras": camera_results,
    }
    (assets / "calibration_report.json").write_text(
        json.dumps(result, indent=2), encoding="utf-8"
    )
    report("complete", 1.0, f"Calibration saved to {output}")
    return result


def _main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    calibrate = sub.add_parser("calibrate", help="Run a JSON calibration job")
    calibrate.add_argument("--job", required=True, help="Job JSON file")
    pack = sub.add_parser("target-pack", help="Generate printable target files")
    pack.add_argument("--target", required=True, help="Target JSON file")
    pack.add_argument("--out", required=True, help="Destination .zip")
    args = parser.parse_args(argv)

    if args.command == "target-pack":
        target = json.loads(Path(args.target).read_text(encoding="utf-8"))
        print(generate_target_pack(target, args.out))
        return 0

    job = json.loads(Path(args.job).read_text(encoding="utf-8"))
    result = calibrate_rig(
        job["videos"], job.get("target"), job.get("sampling"), job["outputPath"],
        job.get("artifactsDir"),
        progress=lambda stage, fraction, message: print(
            f"[{stage}] {fraction * 100:5.1f}% {message}", flush=True
        ),
        intrinsic_videos_raw=job.get("intrinsicVideos"),
        intrinsic_calibration_path=job.get("intrinsicCalibrationPath"),
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through CLI
    raise SystemExit(_main())
