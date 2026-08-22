"""Host and NVIDIA GPU telemetry for the GUI performance panel."""

from __future__ import annotations

import csv
import shutil
import subprocess
import time
from io import StringIO
from typing import Any

import psutil


# psutil documents the first non-blocking CPU sample as meaningless. Prime it
# at backend startup so the first panel request measures the elapsed interval.
psutil.cpu_percent(interval=None)


_NVIDIA_FIELDS = (
    "index,name,utilization.gpu,memory.used,memory.total,"
    "temperature.gpu,power.draw"
)


def _number(value: str, cast: type[int] | type[float]) -> int | float | None:
    value = value.strip()
    if not value or value.lower() in {"n/a", "[n/a]", "not supported"}:
        return None
    try:
        return cast(value)
    except (TypeError, ValueError):
        return None


def _nvidia_gpus() -> tuple[list[dict[str, Any]], str | None]:
    executable = shutil.which("nvidia-smi")
    if not executable:
        return [], "nvidia-smi was not found"

    startupinfo = None
    if hasattr(subprocess, "STARTUPINFO"):
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

    try:
        result = subprocess.run(
            [
                executable,
                f"--query-gpu={_NVIDIA_FIELDS}",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            check=True,
            text=True,
            timeout=2,
            startupinfo=startupinfo,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [], f"GPU metrics unavailable: {exc}"

    gpus: list[dict[str, Any]] = []
    for row in csv.reader(StringIO(result.stdout)):
        if len(row) != 7:
            continue
        index, name, utilization, used, total, temperature, power = row
        used_mib = _number(used, int)
        total_mib = _number(total, int)
        gpus.append(
            {
                "index": _number(index, int),
                "name": name.strip(),
                "utilizationPercent": _number(utilization, int),
                "memoryUsedMiB": used_mib,
                "memoryTotalMiB": total_mib,
                "memoryPercent": (
                    round(100 * used_mib / total_mib, 1)
                    if used_mib is not None and total_mib
                    else None
                ),
                "temperatureC": _number(temperature, int),
                "powerDrawW": _number(power, float),
            }
        )
    return gpus, None if gpus else "No NVIDIA GPUs were reported"


def collect_system_metrics() -> dict[str, Any]:
    """Return a JSON-serializable, point-in-time host telemetry snapshot."""
    memory = psutil.virtual_memory()
    gpus, gpu_error = _nvidia_gpus()
    return {
        "timestamp": time.time(),
        "cpu": {
            "utilizationPercent": psutil.cpu_percent(interval=None),
            "logicalCores": psutil.cpu_count(logical=True),
            "physicalCores": psutil.cpu_count(logical=False),
        },
        "memory": {
            "usedBytes": memory.used,
            "totalBytes": memory.total,
            "availableBytes": memory.available,
            "utilizationPercent": memory.percent,
        },
        "gpus": gpus,
        "gpuError": gpu_error,
    }
