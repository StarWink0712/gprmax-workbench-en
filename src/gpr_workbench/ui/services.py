"""Application adapter for the UI; no renderer or solver calls are hidden here."""

import json
import os
import math
import shutil
import subprocess
import sys
from itertools import product
from copy import deepcopy
from pathlib import Path

from ..models import SceneConfig, normalize_name
from ..store import ExperimentStore, member_name, parameter_definition
from ..units import UNITS, to_si
from ..validation import check_scene
from .state import WorkbenchState
from .batch_parameters import scan_parameters
from .model_connections import ModelConnections
from .agent_store import AgentStore
from ..engine.scheduler import Scheduler, ACTIVE
from ..engine.artifacts import change_output, list_outputs, purge_all_outputs, storage_summary
from ..engine.environment import inspect_environment, resolve_data_directory
from ..agent.config import AgentConfig
from ..agent.store import AgentAuditStore


PARAMETER_CHOICES = {
    "waveforms.0.freq": ("Center Frequency", "MHz"),
    "geometry.1.radius": ("Target Radius", "mm"),
    "materials.0.er": ("Relative Permittivity", ""),
    "time_window.time": ("Time Window", "ns"),
}


class WorkbenchServices:
    def __init__(self, data_directory: str | Path | None = None):
        self.data_directory = resolve_data_directory(data_directory)
        self.database = self.data_directory / "workbench.sqlite3"
        self.models = ModelConnections(self.data_directory)
        self.chats = AgentStore(self.database)
        self.agent_config = AgentConfig(self.data_directory)
        self.agent_audit = AgentAuditStore(self.database)
        self.scheduler = Scheduler(self.database)

    def store(self):
        return ExperimentStore(self.database)

    def save_model(self, state: WorkbenchState) -> dict:
        report = state.report()
        if not report.valid:
            raise ValueError("Resolve validation errors before saving a model revision.")
        name = normalize_name(state.scene["display_name"])
        with self.store() as store:
            if state.model_id is None:
                model = store.create_model(name)
                state.model_id = model["id"]
            elif store.get(state.model_id)["display_name"] != name:
                store.rename(state.model_id, name)
            revision = store.save_revision(state.model_id, state.scene)
        state.saved_revision = revision
        state.dirty = False
        return revision

    def records(self, kind=None, query="", parent=None):
        with self.store() as store:
            records = store.list_records(kind, query, parent)
            all_attempts = self.scheduler.attempts()
            latest = {}
            by_record = {}
            for attempt in all_attempts:
                latest.setdefault(attempt["record_id"], attempt)
                by_record.setdefault(attempt["record_id"], []).append(attempt)
            for record in records:
                record["attempt"] = latest.get(record["id"])
                record["execution_status"] = record["attempt"]["status"] if record["attempt"] else "not_submitted"
                target_attempts = list(by_record.get(record["id"], ()))
                if record["kind"] == "collection":
                    members = store.list_records(parent_id=record["id"])
                    attempts = [latest.get(member["id"]) for member in members]
                    statuses = [item["status"] if item else "not_submitted" for item in attempts]
                    record["member_attempts"] = [item for item in attempts if item]
                    for member in members:
                        target_attempts.extend(by_record.get(member["id"], ()))
                    if statuses:
                        record["execution_status"] = next(
                            (status for status in ["running", "building", "postprocessing", "queued", "paused", "failed",
                                                  "interrupted", "cancelled"] if status in statuses),
                            "completed" if all(status == "completed" for status in statuses) else
                            "not_submitted" if all(status == "not_submitted" for status in statuses) else "mixed")
                total_bytes = 0
                total_files = 0
                for item in target_attempts:
                    summary = storage_summary(item["artifact_path"])
                    total_bytes += summary["bytes"]
                    total_files += summary["active_count"] + summary["trash_count"]
                record["storage_bytes"] = total_bytes
                record["output_file_count"] = total_files
            return records

    def environment(self):
        return inspect_environment(self.data_directory)

    def execute(self, record_id, action="start"):
        if action == "start":
            return self.scheduler.submit(record_id)
        return self.scheduler.control(record_id, action)

    def _output_attempt(self, record_id, attempt_id):
        attempt = self.scheduler.get(attempt_id)
        with self.store() as store:
            root = store.artifact_root.resolve()
            expected = Path(store.get(record_id)["artifact_path"]) / "attempts" / attempt_id
        directory = Path(attempt["artifact_path"])
        if (attempt["record_id"] != record_id or directory != expected
                or not directory.resolve().is_relative_to(root)
                or directory.resolve() != root / directory.relative_to(root)):
            raise ValueError("Execution attempt does not belong to this experiment or its path changed.")
        return attempt, directory

    def run_files(self, record_id, attempt_id, *, trash=False):
        _, directory = self._output_attempt(record_id, attempt_id)
        return list_outputs(directory, trash=trash)

    def reveal_attempt_directory(self, record_id, attempt_id) -> str:
        _, directory = self._output_attempt(record_id, attempt_id)
        resolved = directory.resolve()
        if not resolved.is_dir():
            raise ValueError("Experiment output directory does not exist.")
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(resolved)])
        elif os.name == "nt":
            os.startfile(str(resolved))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(resolved)])
        return str(resolved)

    def change_run_file(self, record_id, attempt_id, name, action):
        with self.scheduler.guard:
            attempt, directory = self._output_attempt(record_id, attempt_id)
            if attempt["status"] in ACTIVE:
                raise ValueError("Output files can only be modified after execution finishes.")
            return change_output(directory, name, action)

    def purge_attempt_outputs(self, record_id, attempt_id) -> int:
        with self.scheduler.guard:
            attempt, directory = self._output_attempt(record_id, attempt_id)
            if attempt["status"] in ACTIVE:
                raise ValueError("Output files can only be cleared after execution finishes.")
            return purge_all_outputs(directory)

    def purge_record_outputs(self, record_id) -> int:
        with self.scheduler.guard:
            with self.store() as store:
                record = store.get(record_id)
                targets = [record]
                if record["kind"] == "collection":
                    targets.extend(store.list_records(parent_id=record_id))
            removed = 0
            for item in targets:
                for attempt in self.scheduler.attempts(item["id"]):
                    if attempt["status"] in ACTIVE:
                        raise ValueError("Cancel or wait for active/queued runs to finish before clearing files.")
            for item in targets:
                for attempt in self.scheduler.attempts(item["id"]):
                    _, directory = self._output_attempt(item["id"], attempt["id"])
                    removed += purge_all_outputs(directory)
            return removed

    def delete_record(self, record_id) -> bool:
        with self.scheduler.guard:
            with self.store() as store:
                record = store.get(record_id)
                if record["kind"] not in {"simulation", "collection"}:
                    raise ValueError("Only single simulation or sweep collection records can be deleted.")
                members = store.list_records(parent_id=record_id) if record["kind"] == "collection" else []
                targets = [*members, record]
                for item in targets:
                    if any(a["status"] in ACTIVE for a in self.scheduler.attempts(item["id"])):
                        raise ValueError("Run is currently active or queued; cancel it before deleting.")
                root = store.artifact_root.resolve()
                dirs = [Path(item["artifact_path"]).resolve() for item in targets]
                for directory in dirs:
                    if not directory.is_relative_to(root) or directory == root:
                        raise ValueError("Invalid artifact directory path; deletion refused.")
                with store._transaction():
                    for item in targets:
                        store.connection.execute("DELETE FROM execution_attempts WHERE record_id=?", (item["id"],))
                        store.connection.execute("DELETE FROM name_history WHERE record_id=?", (item["id"],))
                        store.connection.execute("DELETE FROM records WHERE id=?", (item["id"],))
                for directory in dirs:
                    if directory.is_dir() and not directory.is_symlink():
                        shutil.rmtree(directory)
            return {item["id"] for item in targets}

    def delete_conversation(self, conversation_id: str) -> bool:
        self.agent_audit.delete_conversation(conversation_id)
        self.chats.delete(conversation_id)
        return True

    def execution_context(self, record_id, attempt_id=None):
        context = {"connected": self.environment()["engine_connected"], "record_id": record_id,
                   "attempt_id": None, "logs": None, "results": None}
        if not record_id or record_id == "__demo__":
            return context
        attempts = self.scheduler.attempts(record_id)
        if not attempts:
            return context
        attempt = next((item for item in attempts if item["id"] == attempt_id), attempts[0])
        with self.store() as store:
            frozen_scene = store.revision(attempt["revision_id"])["scene"]
        context.update(attempt_id=attempt["id"], revision_id=attempt["revision_id"],
                       frozen_scene=frozen_scene,
                       status=attempt["status"], completed_cases=attempt["completed_cases"],
                       logs=self.scheduler.logs(attempt["id"], max_bytes=16_000),
                       results={"artifact_directory": attempt["artifact_path"]})
        return context

    def rename(self, record, name):
        with self.store() as store:
            return store.rename(record["id"], name, expected_version=record["version"])

    def open_model(self, state: WorkbenchState, model_id: str):
        with self.store() as store:
            model = store.get(model_id)
            row = store.connection.execute(
                "SELECT id FROM revisions WHERE model_id=? ORDER BY number DESC LIMIT 1", (model_id,)
            ).fetchone()
            if row is None:
                raise ValueError("This model has no saved parameter revisions yet.")
            revision = store.revision(row["id"])
        scene = deepcopy(revision["scene"])
        scene["display_name"] = model["display_name"]
        state.replace_scene(scene, model_id=model_id, saved_revision=revision)

    def create_experiment(self, state, name):
        revision = self.save_model(state)
        with self.store() as store:
            return store.create_simulation(name, revision["id"])

    def expand_batch(self, state: WorkbenchState) -> list[dict]:
        state.batch_name = normalize_name(state.batch_name)
        base_report = state.report()
        if not base_report.valid:
            raise ValueError("Base model has validation errors; fix them in Modeling first.")
        available = scan_parameters(base_report.normalized_scene)
        rows = state.batch_rows or [{"path": state.batch_parameter, "unit": state.batch_unit,
                                     "values": state.batch_values}]
        columns, paths = [], set()
        for row in rows:
            path, unit = row["path"], row["unit"]
            if path in paths:
                raise ValueError("Duplicate sweep parameter; combine candidate values in a single row.")
            paths.add(path)
            if path not in available:
                raise ValueError(f"Sweep parameter no longer exists or is non-finite: {path}")
            choice = available[path]
            tokens = [token.strip() for token in row["values"].replace("\uff0c", ",").split(",") if token.strip()]
            if not tokens or len(tokens) > 100:
                raise ValueError("Enter between 1 and 100 comma-separated candidate values per parameter.")
            values = []
            for token in tokens:
                value = to_si({"value": token, "unit": unit}, choice["dimension"])
                if choice["integer"]:
                    if not value.is_integer():
                        raise ValueError(f"{choice['label']} must be an integer.")
                    value = int(value)
                values.append((path, value, {"path": path, "label": choice["label"],
                                             "value": float(token), "unit": unit}))
            columns.append(values)
        if state.batch_mode == "paired":
            if len({len(column) for column in columns}) != 1:
                raise ValueError("Paired mode requires the same number of values for every parameter.")
            combinations = zip(*columns)
        elif state.batch_mode == "product":
            if math.prod(len(column) for column in columns) > 100:
                raise ValueError("Parameter combinations exceed 100; reduce values or use paired mode.")
            combinations = product(*columns)
        else:
            raise ValueError("Unknown parameter combination mode.")
        candidates = []
        for ordinal, combination in enumerate(combinations, 1):
            candidate = deepcopy(base_report.normalized_scene)
            variations = []
            for path, value, variation in combination:
                parts = path.split(".")
                target = candidate
                for part in parts[:-1]:
                    target = target[int(part)] if isinstance(target, list) else target[part]
                target[int(parts[-1]) if isinstance(target, list) else parts[-1]] = value
                variations.append(variation)
            report = check_scene(candidate)
            candidates.append({
                "ordinal": ordinal,
                "name": member_name(state.batch_name, variations, ordinal),
                "valid": report.valid, "scene": candidate, "issues": report.issues,
                "variation": variations[0], "variations": variations,
            })
        state.batch_candidates = candidates
        return candidates

    def save_batch(self, state: WorkbenchState):
        # Rebuild from latest state; never save an old candidate list after editing.
        candidates = self.expand_batch(state)
        if any(not candidate["valid"] for candidate in candidates):
            raise ValueError("Sweep collection contains invalid candidates; fix them before saving.")
        revision = self.save_model(state)
        with self.store() as store:
            collection = store.create_collection(state.batch_name, revision["id"])
            for candidate in candidates:
                member_revision = store.save_revision(state.model_id, candidate["scene"])
                store.create_member(collection["id"], member_revision["id"], candidate["variations"])
        return collection

    def local_analysis(self, state: WorkbenchState, prompt: str) -> str:
        report = state.report()
        if "log" in prompt.lower():
            return "Select a simulation run and execution attempt in Simulations to inspect, filter, or download raw solver logs."
        if not report.valid:
            errors = [issue for issue in report.issues if issue.severity == "error"]
            return "Current draft has validation errors:\n" + "\n".join(
                f"• {issue.path}: {issue.message}" for issue in errors[:8]
            ) + "\nResolve these errors before staging or running experiments."
        scene = SceneConfig.model_validate(report.normalized_scene)
        frequency = scene.waveforms[0].freq / 1e6 if scene.waveforms else None
        return (
            f"Loaded draft v{state.version}: {scene.display_name}.\n"
            f"Scene contains {len(scene.geometry)} geometry object(s), {len(scene.materials)} custom material(s), "
            f"and {scene.acquisition.traces} scheduled trace(s)."
            + (f" Primary waveform center frequency is {frequency:g} MHz." if frequency is not None else "")
            + "\nStatic validation passed. Verify constitutive assumptions, spatial discretization against minimum wavelength, "
              "and two-way travel time before running gprMax.\n"
              "Generated by local rules; connect an LLM provider in Settings for interactive analysis and reviewable parameter patches."
        )

    def save_preferences(self, preferences: dict):
        self.data_directory.mkdir(parents=True, exist_ok=True)
        # UI preferences contain no API credentials.
        path = self.data_directory / "ui_preferences.json"
        existing = self.preferences()
        existing.update(preferences)
        path.write_text(json.dumps(existing, ensure_ascii=False, indent=2), "utf-8")

    def preferences(self):
        try:
            return json.loads((self.data_directory / "ui_preferences.json").read_text("utf-8"))
        except (ValueError, OSError):
            return {}
