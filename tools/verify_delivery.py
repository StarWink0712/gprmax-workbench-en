"""Run the test suite and persist contract and CPU integration evidence."""

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from gpr_workbench.compiler import compile_scene, execution_manifest
from gpr_workbench.models import scene_schema
from gpr_workbench.registry import coverage
from gpr_workbench.store import ExperimentStore
from gpr_workbench.validation import check_scene


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", "utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("docs/verification"))
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    project = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-v", f"--junitxml={output / 'tests.junit.xml'}"],
        cwd=project, capture_output=True, text=True,
    )
    # Save complete output before processing it.
    (output / "tests.log").write_text(result.stdout + result.stderr, "utf-8")
    if result.returncode:
        print(result.stdout + result.stderr)
        raise SystemExit(result.returncode)
    raw = json.loads((project / "examples/buried_pipe.json").read_text("utf-8"))
    check = check_scene(raw, platform.system())
    if not check.valid:
        raise RuntimeError("Example scene validation failed")
    write_json(output / "buried_pipe.check.json", check.as_dict())
    write_json(output / "scene.schema.json", scene_schema())
    write_json(output / "coverage.json", coverage())
    text = compile_scene(raw)
    (output / "buried_pipe.in").write_text(text, "utf-8")
    write_json(output / "buried_pipe.in.run.json", execution_manifest(raw))
    with tempfile.TemporaryDirectory(prefix="gpr-workbench-verification-") as directory:
        with ExperimentStore(Path(directory) / "workbench.sqlite3") as store:
            model = store.create_model("Buried Metal Pipe in Wet Sand")
            revision = store.save_revision(model["id"], raw)
            run = store.create_simulation("Buried Pipe · Initial Run", revision["id"])
            renamed = store.rename(run["id"], "Buried Pipe · 800 MHz · A-scan")
            collection = store.create_collection("Buried Pipe · Center Frequency Sweep", revision["id"])
            members = []
            for frequency in (600, 800, 1000):
                candidate = json.loads(json.dumps(raw))
                candidate["waveforms"][0]["freq"] = f"{frequency} MHz"
                candidate_revision = store.save_revision(model["id"], candidate)
                members.append(store.create_member(collection["id"], candidate_revision["id"], [
                    {"path": "waveforms.0.freq", "label": "Center Frequency", "value": frequency, "unit": "MHz"}
                ]))
            store.rename(model["id"], "Buried Metal Pipe in Wet Sand (Renamed)")
            assert run["artifact_path"] == renamed["artifact_path"]
            assert store.get(run["id"])["revision_id"] == revision["id"]
            summary = {
                "model_id": model["id"], "simulation_id": run["id"], "collection_id": collection["id"],
                "renamed_simulation": renamed["display_name"],
                "member_names": [member["display_name"] for member in members],
                "member_frequencies_hz": [member["variations"][0]["value_si"] for member in members],
                "same_artifact_path_after_rename": True,
                "original_revision_unchanged": True,
                "execution_status": "not_submitted",
            }
        with ExperimentStore(Path(directory) / "workbench.sqlite3") as reopened:
            assert reopened.get(run["id"])["display_name"] == renamed["display_name"]
            summary["reopen_verified"] = True
    write_json(output / "naming-demo.json", summary)
    import xml.etree.ElementTree as ET
    suite = ET.parse(output / "tests.junit.xml").getroot().find("testsuite")
    engine_verified = any(
        case.attrib["name"] == "test_real_bscan_positions_timing_archive_and_processing"
        and not any(case.find(tag) is not None for tag in ("skipped", "failure", "error"))
        for case in suite.findall("testcase")
    )
    write_json(output / "verification.json", {
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "tests": int(suite.attrib["tests"]),
        "failures": int(suite.attrib["failures"]),
        "errors": int(suite.attrib["errors"]),
        "skipped": int(suite.attrib["skipped"]),
        "example_input_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "scope": "Pytest suite including CPU solver integration, Scene contract, official registry, Hash compilation, and SQLite naming/revisions.",
        "gprmax_installed_by_this_stage": False,
        "engine_solve_verified": engine_verified,
        "ui_verified": False,
    })
    print(json.dumps({"verification_directory": str(output), "tests": suite.attrib["tests"],
                      "engine_solve_verified": engine_verified}, ensure_ascii=False))


if __name__ == "__main__":
    main()
