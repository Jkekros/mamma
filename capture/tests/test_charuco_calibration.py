import tempfile
import unittest
from pathlib import Path

import numpy as np

from capture.calibration import Camera, load_calibration
from capture.charuco_calibration import (
    Detection,
    TargetModel,
    _calibrate_intrinsics,
    _camera_pose,
    _intrinsic_target,
    _load_reused_intrinsics,
    calibrate_rig,
    generate_target_pack,
    normalize_target_config,
)
from capture.undistort import get_maps, undistort_rgb


class CharucoCalibrationTests(unittest.TestCase):
    def setUp(self):
        try:
            import cv2
        except ImportError:
            self.skipTest("OpenCV is not installed")
        if not hasattr(cv2, "aruco"):
            self.skipTest("OpenCV aruco is not installed")
        self.cv2 = cv2

    def test_cube_faces_use_disjoint_markers_and_detect_the_right_face(self):
        target = TargetModel({
            "type": "cube", "squaresX": 5, "squaresY": 7,
            "squareLengthMm": 30, "markerLengthMm": 21, "cubeSizeMm": 250,
        })
        all_ids = [marker for face in target.faces for marker in face.marker_ids]
        self.assertEqual(len(all_ids), len(set(all_ids)))

        image = target.faces[2].board.generateImage((600, 840), marginSize=24)
        detected = target.detect(image)
        self.assertGreaterEqual(detected.count, 20)
        self.assertEqual([item.face.name for item in detected.faces], ["BACK"])
        self.assertTrue(np.allclose(detected.object_points[:, 1], 0.125))

        # OpenCV's board +Z (u x v) points into each printed cube face.
        for face in target.faces:
            inward = np.cross(face.axis_u, face.axis_v)
            outward = face.centre / np.linalg.norm(face.centre)
            self.assertTrue(np.allclose(inward, -outward))

    def test_print_pack_contains_all_cube_faces_and_manifest(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "target.zip"
            generate_target_pack({"type": "cube"}, path)
            import zipfile
            with zipfile.ZipFile(path) as archive:
                names = set(archive.namelist())
            self.assertIn("target_manifest.json", names)
            self.assertIn("README.txt", names)
            for face in ("front", "right", "back", "left", "top", "bottom"):
                self.assertTrue(any(name.startswith(f"charuco_{face}_") for name in names))

    def test_ground_array_has_surveyed_geometry_and_layout_csv(self):
        config = {
            "type": "ground_array", "squaresX": 5, "squaresY": 7,
            "squareLengthMm": 30, "markerLengthMm": 21,
            "boards": [
                {"name": "NEAR", "xMm": 0, "yMm": 0, "yawDeg": 0},
                {"name": "FAR", "xMm": 1250, "yMm": -500, "yawDeg": 30},
            ],
        }
        target = TargetModel(config)
        self.assertEqual([face.name for face in target.faces], ["NEAR", "FAR"])
        image = target.faces[1].board.generateImage((600, 840), marginSize=24)
        detected = target.detect(image)
        self.assertEqual([item.face.name for item in detected.faces], ["FAR"])
        self.assertTrue(np.allclose(detected.object_points.mean(axis=0),
                                    [1.25, -0.5, 0.0], atol=1e-7))
        self.assertTrue(np.allclose(np.cross(target.faces[1].axis_u,
                                             target.faces[1].axis_v), [0, 0, -1]))

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "ground.zip"
            generate_target_pack(config, path)
            import zipfile
            with zipfile.ZipFile(path) as archive:
                csv_text = archive.read("ground_layout.csv").decode("utf-8")
                manifest = archive.read("target_manifest.json").decode("utf-8")
            self.assertIn("FAR,1250.000000,-500.000000,30.000000", csv_text)
            self.assertIn('"ground_pose"', manifest)

    def test_ground_array_defaults_to_six_unique_boards(self):
        config = normalize_target_config({"type": "ground_array"})
        self.assertEqual(len(config["boards"]), 6)
        self.assertEqual(len({item["name"] for item in config["boards"]}), 6)
        self.assertEqual(config["square_length_m"], 0.03)
        self.assertEqual(config["marker_length_m"], 0.021)

    def test_ground_array_first_board_is_the_handheld_intrinsic_target(self):
        ground = TargetModel({"type": "ground_array"})
        handheld = _intrinsic_target(ground)
        self.assertEqual(handheld.config["type"], "planar")
        self.assertEqual(handheld.faces[0].marker_ids, ground.faces[0].marker_ids)
        self.assertEqual(handheld.board_width, ground.board_width)
        self.assertEqual(handheld.board_height, ground.board_height)

    def test_existing_radtan_intrinsics_can_be_reused(self):
        text = """\
cameras:
  A001:
    camera_model: pinhole
    distortion_model: radtan
    intrinsics: [900, 901, 640, 360]
    distortion_coeffs: [0.01, -0.02, 0.001, -0.001]
    resolution: [1280, 720]
    translation: [1, 2, 3]
    rotation_quaternion: [1, 0, 0, 0]
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "calibration.yaml"
            path.write_text(text, encoding="utf-8")
            loaded = _load_reused_intrinsics(path, [{
                "name": "A001", "width": 1280, "height": 720,
            }])
        intrinsic = loaded["A001"]
        self.assertEqual(intrinsic["source"], "reused")
        self.assertIsNone(intrinsic["rms"])
        self.assertEqual(intrinsic["distortion"].tolist(),
                         [0.01, -0.02, 0.001, -0.001, 0.0])

    def test_ground_array_end_to_end_with_reused_intrinsics(self):
        cv2 = self.cv2
        width, height = 960, 640
        camera_matrix = np.array(
            [[820.0, 0.0, width / 2], [0.0, 820.0, height / 2], [0.0, 0.0, 1.0]],
            dtype=np.float64,
        )
        config = {
            "type": "ground_array", "squaresX": 5, "squaresY": 7,
            "squareLengthMm": 50, "markerLengthMm": 36,
            "boards": [
                {"name": "BOARD_01", "xMm": -450, "yMm": 0, "yawDeg": 0},
                {"name": "BOARD_02", "xMm": 0, "yMm": 0, "yawDeg": 15},
                {"name": "BOARD_03", "xMm": 450, "yMm": 0, "yawDeg": -10},
                {"name": "BOARD_04", "xMm": 0, "yMm": 500, "yawDeg": 25},
            ],
        }
        target = TargetModel(config)

        def world_to_camera(position, look_at):
            position = np.asarray(position, dtype=np.float64)
            forward = np.asarray(look_at, dtype=np.float64) - position
            forward /= np.linalg.norm(forward)
            right = np.cross(forward, [0.0, 0.0, 1.0])
            right /= np.linalg.norm(right)
            down = np.cross(forward, right)
            rotation = np.stack([right, down, forward])
            return rotation, -rotation @ position

        def render(rotation, translation):
            canvas = np.full((height, width), 255, dtype=np.uint8)
            rvec, _ = cv2.Rodrigues(rotation)
            for face in target.faces:
                local = np.array([
                    [-target.board_width / 2, -target.board_height / 2],
                    [target.board_width / 2, -target.board_height / 2],
                    [target.board_width / 2, target.board_height / 2],
                    [-target.board_width / 2, target.board_height / 2],
                ])
                world = (
                    face.centre[None, :]
                    + local[:, :1] * face.axis_u[None, :]
                    + local[:, 1:] * face.axis_v[None, :]
                )
                pixels, _ = cv2.projectPoints(
                    world, rvec, translation, camera_matrix, np.zeros(5)
                )
                board = face.board.generateImage((600, 840), marginSize=0)
                source = np.array([[0, 0], [599, 0], [599, 839], [0, 839]],
                                  dtype=np.float32)
                transform = cv2.getPerspectiveTransform(
                    source, pixels.reshape(4, 2).astype(np.float32)
                )
                warped = cv2.warpPerspective(
                    board, transform, (width, height), borderValue=255
                )
                canvas = np.minimum(canvas, warped)
            return cv2.cvtColor(canvas, cv2.COLOR_GRAY2BGR)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            videos = []
            cameras = {
                "A001": ((0.0, -1.55, 1.45), (0.0, 0.2, 0.0)),
                "B001": ((1.45, 0.15, 1.35), (0.0, 0.2, 0.0)),
            }
            for name, (position, look_at) in cameras.items():
                rotation, translation = world_to_camera(position, look_at)
                image = render(rotation, translation)
                path = root / f"{name}.avi"
                writer = cv2.VideoWriter(
                    str(path), cv2.VideoWriter_fourcc(*"MJPG"), 5.0, (width, height)
                )
                if not writer.isOpened():
                    self.skipTest("OpenCV MJPG video writer is unavailable")
                for _ in range(3):
                    writer.write(image)
                writer.release()
                videos.append({"name": name, "path": str(path)})

            calibration_path = root / "intrinsics.yaml"
            calibration_path.write_text(
                "cameras:\n" + "".join(
                    f"  {name}:\n"
                    "    camera_model: pinhole\n"
                    "    distortion_model: opencv_brown\n"
                    f"    intrinsics: [820, 820, {width / 2}, {height / 2}]\n"
                    "    distortion_coeffs: [0, 0, 0, 0, 0]\n"
                    f"    resolution: [{width}, {height}]\n"
                    "    translation: [0, 0, 0]\n"
                    "    rotation_quaternion: [1, 0, 0, 0]\n"
                    for name in cameras
                ), encoding="utf-8",
            )
            result = calibrate_rig(
                videos, config,
                {"minCorners": 8, "anchorSearchFrames": 3},
                root / "solved.yaml",
                intrinsic_calibration_path=calibration_path,
            )

            self.assertEqual(result["targetType"], "ground_array")
            self.assertIsNone(result["anchorFrame"])
            self.assertEqual(set(result["anchorFrames"]), set(cameras))
            self.assertTrue(all(item["intrinsicSource"] == "reused"
                                for item in result["cameras"]))
            self.assertTrue(all(item["anchorError"] < 1.0
                                for item in result["cameras"]))
            solved = load_calibration(root / "solved.yaml")
            self.assertEqual(set(solved.cameras), set(cameras))

    def test_synthetic_intrinsics_and_anchor_pose(self):
        cv2 = self.cv2
        target = TargetModel({
            "type": "cube", "squaresX": 5, "squaresY": 7,
            "squareLengthMm": 30, "markerLengthMm": 21, "cubeSizeMm": 250,
        })
        objects = np.concatenate([
            face.object_points(face.board.getChessboardCorners(),
                               target.board_width, target.board_height)
            for face in target.faces
        ]).astype(np.float64)
        camera_matrix = np.array(
            [[910.0, 0.0, 640.0], [0.0, 900.0, 360.0], [0.0, 0.0, 1.0]],
            dtype=np.float64,
        )
        distortion = np.array([0.02, -0.01, 0.001, -0.0005, 0.003])
        observations = []
        for index in range(14):
            rvec = np.array([0.04 * (index - 6), -0.025 * (index % 5),
                             0.018 * (index % 4)], dtype=np.float64)
            tvec = np.array([0.08 * ((index % 4) - 1.5),
                             0.06 * ((index % 3) - 1), 1.55 + 0.035 * index])
            pixels, _ = cv2.projectPoints(objects, rvec, tvec, camera_matrix, distortion)
            observations.append(Detection(objects, pixels.reshape(-1, 2), []))

        solved = _calibrate_intrinsics(observations, (1280, 720), min_views=8)
        self.assertLess(solved["rms"], 1e-3)
        self.assertTrue(np.allclose(solved["camera_matrix"], camera_matrix, atol=0.05))

        anchor_rvec = np.array([0.08, -0.12, 0.04], dtype=np.float64)
        anchor_tvec = np.array([0.15, -0.03, 1.8], dtype=np.float64)
        pixels, _ = cv2.projectPoints(
            objects, anchor_rvec, anchor_tvec, camera_matrix, distortion
        )
        pose = _camera_pose(
            Detection(objects, pixels.reshape(-1, 2), []),
            {"camera_matrix": camera_matrix, "distortion": distortion},
        )
        rotation, _ = cv2.Rodrigues(anchor_rvec)
        expected_position = -rotation.T @ anchor_tvec
        self.assertLess(pose["reprojection_error"], 1e-5)
        self.assertTrue(np.allclose(pose["translation"], expected_position, atol=1e-6))

    def test_yaml_loader_accepts_opencv_brown(self):
        text = """\
cameras:
  A001:
    camera_model: pinhole
    distortion_model: opencv_brown
    intrinsics: [900, 901, 640, 360]
    distortion_coeffs: [0.01, -0.02, 0.001, -0.001, 0.003]
    resolution: [1280, 720]
    translation: [1, 2, 3]
    rotation_quaternion: [1, 0, 0, 0]
"""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "calibration.yaml"
            path.write_text(text, encoding="utf-8")
            calibration = load_calibration(path)
        camera = calibration.cameras["A001"]
        self.assertEqual(camera.distortion_model, "opencv_brown")
        self.assertEqual(len(camera.distortion_coeffs), 5)

    def test_opencv_brown_frames_are_undistorted_with_same_intrinsics(self):
        width, height = 96, 64
        intrinsic = np.array(
            [[75.0, 0.0, width / 2], [0.0, 76.0, height / 2], [0.0, 0.0, 1.0]]
        )
        identity = np.eye(4)
        camera = Camera(
            name="A001", width=width, height=height, intrinsics=intrinsic,
            distortion_model="opencv_brown",
            distortion_coeffs=(0.22, -0.08, 0.002, -0.001, 0.01),
            T_cam_world=identity, T_world_cam=identity,
        )
        maps = get_maps(camera)
        self.assertIsNotNone(maps)
        self.assertEqual(maps[0].shape, (height, width))
        image = np.zeros((height, width, 3), dtype=np.uint8)
        image[:, ::4] = 255
        corrected = undistort_rgb(image, camera)
        self.assertEqual(corrected.shape, image.shape)
        self.assertFalse(np.array_equal(corrected, image))


if __name__ == "__main__":
    unittest.main()
