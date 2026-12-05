"""Fast environment checks; solver import check runs outside the web process."""

import importlib.metadata
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


def resolve_data_directory(data_directory=None):
    return Path(data_directory or os.environ.get("GPR_WORKBENCH_EN_DATA",
                                                 Path.home() / ".gpr-workbench-en")).expanduser().resolve()


def inspect_environment(data_directory=None, verify=False):
    directory = resolve_data_directory(data_directory)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        version = importlib.metadata.version("gprMax")
    except importlib.metadata.PackageNotFoundError:
        version = None
    packages = {"metal": "metalcompute", "cuda": "pycuda", "opencl": "pyopencl"}
    result = {"platform": platform.system(), "architecture": platform.machine(),
              "python": platform.python_version(), "python_executable": sys.executable,
              "gprmax_version": version, "engine_connected": version == "4.0.2",
              "data_directory": str(directory), "data_writable": os.access(directory, os.W_OK),
              "disk_free_bytes": shutil.disk_usage(directory).free,
              "cpu_threads": os.cpu_count(), "gpu_packages": {
                  name: importlib.util.find_spec(package) is not None for name, package in packages.items()},
              "gpu_note": "Installed accelerator packages do not guarantee hardware availability; gprMax verifies devices at runtime."}
    if verify:
        probe = subprocess.run([sys.executable, "-c",
                                "import gprMax; import h5py; print('WORKBENCH_ENGINE_OK')"],
                               capture_output=True, encoding="utf-8", errors="replace", timeout=90,
                               env={**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
        result["engine_connected"] = probe.returncode == 0 and version == "4.0.2"
        result["import_verified"] = probe.returncode == 0
        result["import_error"] = probe.stderr[-4000:] if probe.returncode else None
    return result


def smoke_scene(traces=1):
    return {
        "display_name": "CPU Installation Self-Check", "engine_version": "4.0.2",
        "domain": {"size": [.12, .10, "inf"], "mode": "TM"},
        "grid": {"spacing": [.002, .002, .002]}, "time_window": {"time": 2e-9},
        "pml_cells": [6, 6, 0, 6, 6, 0],
        "waveforms": [{"id": "pulse", "wave_type": "ricker", "amp": 1, "freq": 2e9}],
        "sources": [{"kind": "hertzian_dipole", "position": [.04, .06, "inf"],
                     "polarisation": "z", "waveform_id": "pulse"}],
        "receivers": [{"id": "rx", "position": [.05, .06, "inf"], "outputs": ["Ez"]}],
        "acquisition": {"traces": traces, "source_step": [.002, 0, 0],
                        "receiver_step": [.002, 0, 0]},
        "execution": {"backend": "cpu", "precision": "single", "omp_threads": 2},
        "random_seed": 42, "result_intent": "b_scan" if traces > 1 else "a_scan",
    }
