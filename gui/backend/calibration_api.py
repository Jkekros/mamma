"""Flask routes for the local MAMMA ChArUco calibration workspace."""
from __future__ import annotations

import io
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from flask import jsonify, request, send_file

from capture.charuco_calibration import (
    CalibrationToolError,
    DICTIONARIES,
    calibrate_rig,
    generate_target_pack,
    inspect_video_directory,
    normalize_target_config,
)


_LOCK = threading.Lock()
_JOBS: dict[str, dict[str, Any]] = {}


def _public_job(job: dict[str, Any]) -> dict[str, Any]:
    result = job.get("result")
    return {
        "id": job["id"],
        "status": job["status"],
        "stage": job.get("stage"),
        "progress": job.get("progress", 0.0),
        "message": job.get("message", ""),
        "error": job.get("error"),
        "createdAt": job["createdAt"],
        "startedAt": job.get("startedAt"),
        "finishedAt": job.get("finishedAt"),
        "result": result,
    }


def register_routes(app, *, repo_root: str | os.PathLike[str],
                    data_dir: str | os.PathLike[str]) -> None:
    repo = Path(repo_root).resolve()
    root = Path(data_dir).expanduser().resolve() / "calibration"
    jobs_root = root / "jobs"
    packs_root = root / "target_packs"
    jobs_root.mkdir(parents=True, exist_ok=True)
    packs_root.mkdir(parents=True, exist_ok=True)

    @app.route("/api/calibration/options", methods=["GET"])
    def calibration_options():
        stamp = datetime.now().strftime("%Y%m%d")
        return jsonify({
            "repoRoot": str(repo),
            "defaultOutputPath": str(
                repo / "configs" / "examples" / "calib" / f"charuco_{stamp}.yaml"
            ),
            "dictionaries": list(DICTIONARIES),
            "defaults": {
                "target": {
                    "type": "ground_array",
                    "dictionary": "DICT_5X5_1000",
                    "squaresX": 5,
                    "squaresY": 7,
                    "squareLengthMm": 30,
                    "markerLengthMm": 21,
                    "cubeSizeMm": 400,
                    "dpi": 300,
                    "boards": [
                        {"name": "BOARD_01", "xMm": -1000, "yMm": 0, "yawDeg": 0},
                        {"name": "BOARD_02", "xMm": 0, "yMm": 0, "yawDeg": 0},
                        {"name": "BOARD_03", "xMm": 1000, "yMm": 0, "yawDeg": 0},
                        {"name": "BOARD_04", "xMm": -1000, "yMm": 1200, "yawDeg": 0},
                        {"name": "BOARD_05", "xMm": 0, "yMm": 1200, "yawDeg": 0},
                        {"name": "BOARD_06", "xMm": 1000, "yMm": 1200, "yawDeg": 0},
                    ],
                },
                "sampling": {
                    "maxFrames": 80,
                    "minCorners": 8,
                    "minViews": 8,
                    "anchorSearchFrames": 60,
                    "anchorFrame": None,
                },
            },
        })

    @app.route("/api/calibration/videos", methods=["POST"])
    def calibration_videos():
        payload = request.get_json(silent=True) or {}
        directory = str(payload.get("directory") or "").strip()
        if not directory:
            return jsonify({"error": "Choose a directory containing one video per camera."}), 400
        try:
            videos = inspect_video_directory(directory, bool(payload.get("recursive", False)))
        except CalibrationToolError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify({"directory": str(Path(directory).expanduser().resolve()), "videos": videos})

    @app.route("/api/calibration/target-pack", methods=["POST"])
    def calibration_target_pack():
        payload = request.get_json(silent=True) or {}
        token = uuid.uuid4().hex
        path = packs_root / f"mamma_charuco_{token}.zip"
        try:
            target = normalize_target_config(payload.get("target") or payload)
            generate_target_pack(target, path)
            contents = path.read_bytes()
        except CalibrationToolError as exc:
            return jsonify({"error": str(exc)}), 400
        finally:
            path.unlink(missing_ok=True)
        suffix = {
            "cube": "cube", "planar": "board", "ground_array": "ground_array",
        }[target["type"]]
        return send_file(
            io.BytesIO(contents), mimetype="application/zip", as_attachment=True,
            download_name=f"mamma_charuco_{suffix}.zip",
        )

    @app.route("/api/calibration/jobs", methods=["POST"])
    def calibration_start_job():
        payload = request.get_json(silent=True) or {}
        videos = payload.get("videos")
        output_path = str(payload.get("outputPath") or "").strip()
        if not isinstance(videos, list) or len(videos) < 2:
            return jsonify({"error": "Scan and select at least two camera recordings."}), 400
        if not output_path:
            return jsonify({"error": "Choose the output calibration YAML path."}), 400
        intrinsic_mode = str(payload.get("intrinsicsMode") or "recordings")
        if intrinsic_mode not in {"recordings", "reuse"}:
            return jsonify({"error": "Intrinsics mode must be 'recordings' or 'reuse'."}), 400
        if intrinsic_mode == "reuse" and not str(
            payload.get("intrinsicCalibrationPath") or ""
        ).strip():
            return jsonify({"error": "Choose the calibration whose intrinsics will be reused."}), 400
        try:
            normalize_target_config(payload.get("target"))
        except CalibrationToolError as exc:
            return jsonify({"error": str(exc)}), 400

        with _LOCK:
            active = next(
                (item for item in _JOBS.values()
                 if item["status"] in {"queued", "running"}), None
            )
            if active is not None:
                return jsonify({
                    "error": "A calibration is already running.",
                    "job": _public_job(active),
                }), 409
            job_id = uuid.uuid4().hex[:12]
            job = {
                "id": job_id,
                "status": "queued",
                "stage": "queued",
                "progress": 0.0,
                "message": "Calibration queued",
                "error": None,
                "result": None,
                "createdAt": datetime.now(timezone.utc).isoformat(),
            }
            _JOBS[job_id] = job

        def update(stage: str, fraction: float, message: str) -> None:
            with _LOCK:
                job.update(stage=stage, progress=max(0.0, min(1.0, float(fraction))),
                           message=message)

        def run() -> None:
            with _LOCK:
                job.update(
                    status="running", stage="starting", message="Starting OpenCV",
                    startedAt=datetime.now(timezone.utc).isoformat(),
                )
            try:
                result = calibrate_rig(
                    videos, payload.get("target"), payload.get("sampling"), output_path,
                    artifacts_dir=jobs_root / job_id, progress=update,
                    intrinsic_videos_raw=(
                        payload.get("intrinsicVideos") if intrinsic_mode != "reuse" else None
                    ),
                    intrinsic_calibration_path=(
                        payload.get("intrinsicCalibrationPath")
                        if intrinsic_mode == "reuse" else None
                    ),
                )
            except Exception as exc:  # keep the worker boundary visible to the UI
                with _LOCK:
                    job.update(
                        status="failed", stage="failed", error=str(exc), message=str(exc),
                        finishedAt=datetime.now(timezone.utc).isoformat(),
                    )
                return
            with _LOCK:
                job.update(
                    status="completed", stage="complete", progress=1.0,
                    message=f"Saved {result['outputPath']}", result=result,
                    finishedAt=datetime.now(timezone.utc).isoformat(),
                )

        threading.Thread(
            target=run, name=f"charuco-calibration-{job_id}", daemon=True
        ).start()
        return jsonify(_public_job(job)), 202

    @app.route("/api/calibration/jobs/<job_id>", methods=["GET"])
    def calibration_job(job_id: str):
        with _LOCK:
            job = _JOBS.get(job_id)
            if job is None:
                return jsonify({"error": "Calibration job not found."}), 404
            return jsonify(_public_job(job))

    @app.route("/api/calibration/jobs/<job_id>/preview/<camera_name>", methods=["GET"])
    def calibration_preview(job_id: str, camera_name: str):
        with _LOCK:
            job = _JOBS.get(job_id)
            result = job.get("result") if job else None
        if not result:
            return jsonify({"error": "Calibration previews are not ready."}), 404
        camera = next((item for item in result["cameras"] if item["name"] == camera_name), None)
        if camera is None:
            return jsonify({"error": "Camera preview not found."}), 404
        path = Path(camera["previewPath"]).resolve()
        job_root = (jobs_root / job_id).resolve()
        try:
            path.relative_to(job_root)
        except ValueError:
            return jsonify({"error": "Invalid preview path."}), 400
        if not path.is_file():
            return jsonify({"error": "Preview file is missing."}), 404
        return send_file(path, mimetype="image/jpeg", conditional=True)

    @app.route("/api/calibration/jobs/<job_id>/download", methods=["GET"])
    def calibration_download(job_id: str):
        with _LOCK:
            job = _JOBS.get(job_id)
            result = job.get("result") if job else None
        if not result:
            return jsonify({"error": "Calibration output is not ready."}), 404
        path = Path(result["outputPath"]).resolve()
        if not path.is_file():
            return jsonify({"error": "Calibration YAML is missing."}), 404
        return send_file(path, mimetype="application/x-yaml", as_attachment=True,
                         download_name=path.name)
