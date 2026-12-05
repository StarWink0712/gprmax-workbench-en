"""Parameter tools, environment diagnosis and independent CPU smoke tests."""

import argparse
import json
import sys
from pathlib import Path

from .compiler import SUPPORTED_HASH_COMMANDS, compile_scene, execution_manifest
from .models import scene_schema
from .registry import api_entry, catalogue, coverage
from .store import ExperimentStore
from .stdio import configure_utf8
from .validation import check_scene


def read_json(path):
    return json.loads(Path(path).read_text("utf-8"), parse_constant=lambda value: (_ for _ in ()).throw(
        ValueError(f"JSON constant {value} is not allowed; use the string 'inf' where infinity is supported.")
    ))


def emit(value, output=None):
    text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(text, "utf-8")
    else:
        print(text, end="")


def main(argv=None) -> int:
    configure_utf8()
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="Verify Python runtime, gprMax import, and data directory access")
    doctor.add_argument("--data-dir")
    smoke = commands.add_parser("smoke", help="Run a small end-to-end CPU simulation in an isolated worker process")
    smoke.add_argument("--data-dir")
    smoke.add_argument("--traces", type=int, default=1, choices=range(1, 11))
    schema = commands.add_parser("schema", help="Export the shared SceneConfig JSON Schema")
    schema.add_argument("--output")
    registry = commands.add_parser("registry", help="Inspect the official gprMax capability registry and coverage")
    registry.add_argument("--api")
    registry.add_argument("--full", action="store_true")
    registry.add_argument("--output")
    check = commands.add_parser("check", help="Run static scene validation without launching the solver")
    check.add_argument("scene")
    check.add_argument("--platform", choices=["Darwin", "Windows", "Linux"])
    check.add_argument("--output")
    compile_cmd = commands.add_parser("compile", help="Compile a scene into .in syntax and execution manifest without running gprMax")
    compile_cmd.add_argument("scene")
    compile_cmd.add_argument("--output", required=True)
    names = commands.add_parser("names", help="Manage persistent models, single runs, and sweep collections")
    names.add_argument("--db", required=True)
    actions = names.add_subparsers(dest="action", required=True)
    create_model = actions.add_parser("create-model")
    create_model.add_argument("--name", required=True)
    revision = actions.add_parser("save-revision")
    revision.add_argument("model_id")
    revision.add_argument("scene")
    for action in ("create-simulation", "create-collection"):
        command = actions.add_parser(action)
        command.add_argument("--name", required=True)
        command.add_argument("--revision", required=True)
    member = actions.add_parser("create-member")
    member.add_argument("--collection", required=True)
    member.add_argument("--revision", required=True)
    member.add_argument("--variations", required=True, help="Path to parameter variations JSON file")
    member.add_argument("--name")
    rename = actions.add_parser("rename")
    rename.add_argument("id")
    rename.add_argument("--name", required=True)
    rename.add_argument("--expected-version", type=int)
    listing = actions.add_parser("list")
    listing.add_argument("--kind", choices=["model", "simulation", "collection", "member"])
    listing.add_argument("--query", default="")
    listing.add_argument("--parent")
    history = actions.add_parser("history")
    history.add_argument("id")
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            from .engine.environment import inspect_environment
            result = inspect_environment(args.data_dir, verify=True)
            emit(result)
            return 0 if result["engine_connected"] and result["data_writable"] else 2
        elif args.command == "smoke":
            import time
            from .engine.environment import resolve_data_directory, smoke_scene
            from .engine.scheduler import Scheduler
            from .engine.results import read_result
            directory = resolve_data_directory(args.data_dir)
            with ExperimentStore(directory / "workbench.sqlite3") as store:
                model = store.create_model("CPU Installation Self-Check")
                revision = store.save_revision(model["id"], smoke_scene(args.traces))
                record = store.create_simulation(
                    f"CPU Self-Check · {args.traces} Trace{'s' if args.traces != 1 else ''}", revision["id"],
                )
            scheduler = Scheduler(directory / "workbench.sqlite3")
            try:
                attempt = scheduler.submit(record["id"])[0]
                deadline = time.monotonic() + 180
                while attempt["status"] in {"queued", "building", "running", "postprocessing"}:
                    if time.monotonic() > deadline:
                        scheduler.control(record["id"], "cancel")
                        raise ValueError("Smoke test exceeded 180 seconds; solver logs are preserved in the experiment directory.")
                    time.sleep(.2)
                    attempt = scheduler.get(attempt["id"])
                if attempt["status"] != "completed":
                    emit({"attempt": attempt, "log_tail": scheduler.logs(attempt["id"])[-4000:]})
                    return 2
                result = read_result(attempt["artifact_path"])
                peak = max(abs(value) for row in result["data"] for value in row)
                if peak == 0:
                    raise ValueError("Smoke test output is all zeros.")
                emit({"status": "completed", "record_id": record["id"], "attempt": attempt,
                      "samples": len(result["data"]), "traces": len(result["x"]),
                      "peak_amplitude": peak, "unit": result["unit"], "positions_m": result["positions_m"]})
            finally:
                scheduler.close()
        elif args.command == "schema":
            emit(scene_schema(), args.output)
        elif args.command == "registry":
            result = api_entry(args.api) if args.api else catalogue() if args.full else {
                **coverage(), "typed_hash_compiler": list(SUPPORTED_HASH_COMMANDS),
            }
            emit(result, args.output)
        elif args.command == "check":
            report = check_scene(read_json(args.scene), args.platform)
            emit(report.as_dict(), args.output)
            return 0 if report.valid else 2
        elif args.command == "compile":
            raw = read_json(args.scene)
            output = Path(args.output).resolve()
            input_path = Path(args.scene).resolve()
            manifest_path = output.with_suffix(output.suffix + ".run.json")
            if input_path in (output, manifest_path):
                raise ValueError("Output path cannot overwrite the input scene file.")
            content, manifest = compile_scene(raw), execution_manifest(raw)
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(content, "utf-8")
            emit(manifest, manifest_path)
            emit({"input_file": str(output), "execution_manifest": str(manifest_path),
                  "engine_started": False})
        elif args.command == "names":
            with ExperimentStore(args.db) as store:
                if args.action == "create-model":
                    result = store.create_model(args.name)
                elif args.action == "save-revision":
                    result = store.save_revision(args.model_id, read_json(args.scene))
                elif args.action == "create-simulation":
                    result = store.create_simulation(args.name, args.revision)
                elif args.action == "create-collection":
                    result = store.create_collection(args.name, args.revision)
                elif args.action == "create-member":
                    result = store.create_member(args.collection, args.revision,
                                                 read_json(args.variations), args.name)
                elif args.action == "rename":
                    result = store.rename(args.id, args.name, args.expected_version)
                elif args.action == "list":
                    result = store.list_records(args.kind, args.query, args.parent)
                else:
                    result = store.name_history(args.id)
                emit(result)
        return 0
    except (ValueError, KeyError, OSError) as exc:
        emit({"error": str(exc)}, None)
        return 2


if __name__ == "__main__":
    sys.exit(main())
