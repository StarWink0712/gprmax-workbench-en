"""Persistent serial queue. Solver processes are separate from the UI process."""

import hashlib
import json
import math
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

import psutil

from ..compiler import compile_scene, execution_manifest
from ..store import ExperimentStore, canonical_json, now
from ..validation import check_scene, resolve_domain
from ..models import SceneConfig
from .artifacts import list_outputs
from .environment import inspect_environment
from .results import merge_bscan, output_files


ACTIVE = {"queued", "building", "running", "postprocessing", "paused"}
LABELS = {"not_submitted": "Ready", "queued": "Queued", "building": "Building",
          "running": "Running", "postprocessing": "Post-processing", "completed": "Completed",
          "failed": "Failed", "cancelled": "Cancelled", "interrupted": "Interrupted",
          "paused": "Paused", "mixed": "Partial"}


class Scheduler:
    def __init__(self, database):
        self.database = Path(database)
        self.guard = threading.RLock()
        self.stop_event = threading.Event()
        self.thread = None
        self.process = None
        self.process_attempt = None
        self.lock_file = None
        with self.store() as store:
            store.connection.executescript("""
                CREATE TABLE IF NOT EXISTS execution_attempts (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    id TEXT NOT NULL UNIQUE, record_id TEXT NOT NULL REFERENCES records(id),
                    revision_id TEXT NOT NULL REFERENCES revisions(id),
                    status TEXT NOT NULL, created_at TEXT NOT NULL, started_at TEXT,
                    finished_at TEXT, artifact_path TEXT NOT NULL,
                    total_cases INTEGER NOT NULL, completed_cases INTEGER NOT NULL DEFAULT 0,
                    progress REAL NOT NULL DEFAULT 0, eta_seconds REAL,
                    pause_requested INTEGER NOT NULL DEFAULT 0,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    exit_code INTEGER, error TEXT, pid INTEGER
                );
                CREATE INDEX IF NOT EXISTS attempts_record ON execution_attempts(record_id,seq);
                CREATE UNIQUE INDEX IF NOT EXISTS attempts_one_active ON execution_attempts(record_id)
                WHERE status IN ('queued','building','running','postprocessing','paused');
            """)

    def store(self):
        return ExperimentStore(self.database)

    def attempts(self, record_id=None):
        with self.store() as store:
            clause, params = (" WHERE record_id=?", (record_id,)) if record_id else ("", ())
            return [dict(row) for row in store.connection.execute(
                "SELECT * FROM execution_attempts" + clause + " ORDER BY seq DESC", params)]

    def get(self, identifier):
        with self.store() as store:
            row = store.connection.execute("SELECT * FROM execution_attempts WHERE id=?", (identifier,)).fetchone()
            if row is None:
                raise ValueError("Execution attempt not found.")
            return dict(row)

    def update(self, identifier, **values):
        with self.store() as store:
            store.connection.execute("UPDATE execution_attempts SET " + ",".join(f"{key}=?" for key in values)
                                     + " WHERE id=?", (*values.values(), identifier))
            store.connection.commit()

    def start(self):
        with self.guard:
            if self.thread and self.thread.is_alive():
                return
            lock = open(self.database.with_suffix(".solver.lock"), "a+b")
            try:
                if os.name == "nt":
                    import msvcrt
                    lock.seek(0)
                    if not lock.read(1):
                        lock.write(b"0")
                        lock.flush()
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                lock.close()
                raise ValueError("Another workbench instance already holds the solver lock for this data directory; use that instance or choose a different data directory.") from exc
            self.lock_file = lock
            with self.store() as store:
                orphaned = store.connection.execute("""SELECT * FROM execution_attempts
                    WHERE status IN ('building','running','postprocessing') AND pid IS NOT NULL""").fetchall()
                for orphan in orphaned:
                    try:
                        process = psutil.Process(orphan["pid"])
                        command = process.cmdline()
                        manifest_path = str(Path(orphan["artifact_path"]) / "manifest.json")
                        if "gpr_workbench.engine.worker" in command and manifest_path in command:
                            process.terminate()
                            try:
                                process.wait(timeout=3)
                            except psutil.TimeoutExpired:
                                process.kill()
                                process.wait(timeout=3)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                store.connection.execute("""UPDATE execution_attempts SET status='interrupted', finished_at=?,
                    error='Previous solver worker exited unexpectedly; start a new attempt.', pid=NULL
                    WHERE status IN ('building','running','postprocessing')""", (now(),))
                store.connection.commit()
            self.stop_event.clear()
            self.thread = threading.Thread(target=self._loop, name="gpr-serial-scheduler", daemon=True)
            self.thread.start()

    def submit(self, record_id):
        self.start()
        with self.guard, self.store() as store:
            record = store.get(record_id)
            records = store.list_records(parent_id=record_id) if record["kind"] == "collection" else [record]
            records.sort(key=lambda row: row.get("ordinal") or 0)
            if not records or any(row["kind"] not in {"simulation", "member"} for row in records):
                raise ValueError("Select a simulation run or a non-empty sweep collection.")
            prepared = []
            repeat_collection = record["kind"] == "collection" and all(
                (self.attempts(row["id"]) or [{}])[0].get("status") == "completed" for row in records)
            environment = inspect_environment(self.database.parent)
            if not environment["engine_connected"] or not environment["data_writable"]:
                raise ValueError("gprMax 4.0.2 or the data directory is not ready; run 'gpr-workbench doctor'.")
            for row in records:
                latest = self.attempts(row["id"])
                if latest and latest[0]["status"] in ACTIVE:
                    # Starting a paused collection resumes its current attempts.
                    if latest[0]["status"] == "paused":
                        prepared.append(("resume", latest[0]))
                        continue
                    raise ValueError(f'"{row["display_name"]}" is already queued or active.')
                if record["kind"] == "collection" and not repeat_collection and latest and latest[0]["status"] == "completed":
                    continue
                revision = store.revision(row["revision_id"])
                scene = revision["scene"]
                report = check_scene(scene)
                if not report.valid:
                    raise ValueError("This frozen revision did not pass validation on the current platform.")
                execution = scene["execution"]
                if execution.get("taskfarm") or execution.get("mpi"):
                    raise ValueError("Local serial queue does not yet support MPI or task-farm execution.")
                backend = execution["backend"]
                if backend != "cpu" and not environment["gpu_packages"].get(backend):
                    raise ValueError(f"{backend.upper()} acceleration package is not installed; see README for GPU setup.")
                manifest = execution_manifest(scene)
                prepared.append(("new", (row, revision, compile_scene(scene), manifest)))
            created, paths = [], []
            try:
                with store._transaction():
                    for action, item in prepared:
                        if action == "resume":
                            store.connection.execute("UPDATE execution_attempts SET status='queued',pause_requested=0 WHERE id=?",
                                                     (item["id"],))
                            created.append(item["id"])
                            continue
                        row, revision, content, manifest = item
                        identifier = str(uuid4())
                        path = Path(row["artifact_path"]) / "attempts" / identifier
                        path.mkdir(parents=True)
                        paths.append(path)
                        (path / "model.in").write_text(content, "utf-8")
                        (path / "scene.json").write_text(canonical_json(revision["scene"]), "utf-8")
                        manifest.update(random_seed=revision["scene"].get("random_seed"),
                                        revision_id=revision["id"], scene_sha256=revision["content_sha256"],
                                        input_sha256=hashlib.sha256(content.encode()).hexdigest(),
                                        environment=environment, record_id=row["id"], attempt_id=identifier)
                        manifest.pop("note", None)
                        (path / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
                        (path / "solver.log").touch()
                        store.connection.execute("""INSERT INTO execution_attempts
                            (id,record_id,revision_id,status,created_at,artifact_path,total_cases)
                            VALUES(?,?,?,'queued',?,?,?)""",
                            (identifier, row["id"], revision["id"], now(), str(path), manifest["run_kwargs"]["n"]))
                        created.append(identifier)
            except BaseException:
                import shutil
                for path in paths:
                    shutil.rmtree(path)
                raise
            return [self.get(identifier) for identifier in created]

    def control(self, record_id, action):
        if action not in {"pause", "cancel"}:
            raise ValueError("Unknown execution control action.")
        with self.guard, self.store() as store:
            record = store.get(record_id)
            rows = store.list_records(parent_id=record_id) if record["kind"] == "collection" else [record]
            for row in rows:
                attempts = self.attempts(row["id"])
                if not attempts or attempts[0]["status"] not in ACTIVE:
                    continue
                attempt = attempts[0]
                if action == "pause":
                    self.update(attempt["id"], pause_requested=1,
                                **({"status": "paused"} if attempt["status"] == "queued" else {}))
                else:
                    self.update(attempt["id"], cancel_requested=1,
                                **({"status": "cancelled", "finished_at": now()}
                                   if attempt["status"] in {"queued", "paused"} else {}))
                    if self.process_attempt == attempt["id"] and self.process:
                        self._terminate(self.process)
        return True

    @staticmethod
    def _terminate(process):
        if process.poll() is not None:
            return
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               capture_output=True, timeout=10)
            else:
                os.killpg(process.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    def close(self):
        self.stop_event.set()
        with self.guard:
            if self.process:
                self._terminate(self.process)
        if self.thread:
            self.thread.join(timeout=15)
        if self.thread and self.thread.is_alive():
            return
        if self.lock_file:
            self.lock_file.close()
            self.lock_file = None

    def _loop(self):
        while not self.stop_event.is_set():
            attempt = None
            try:
                with self.guard, self.store() as store:
                    row = store.connection.execute("""SELECT * FROM execution_attempts
                        WHERE status='queued' ORDER BY seq LIMIT 1""").fetchone()
                    if row:
                        attempt = dict(row)
                        self.update(attempt["id"], status="building",
                                    started_at=attempt["started_at"] or now())
                if attempt:
                    self._run(attempt)
                else:
                    self.stop_event.wait(.2)
            except Exception as exc:
                with self.guard:
                    if self.process:
                        self._terminate(self.process)
                        try:
                            self.process.wait(timeout=3)
                        except subprocess.TimeoutExpired:
                            self.process.kill()
                            self.process.wait(timeout=3)
                        self.process, self.process_attempt = None, None
                if attempt:
                    path = Path(attempt["artifact_path"]) / "solver.log"
                    with path.open("a", encoding="utf-8") as log:
                        log.write(f"\nWORKBENCH_ERROR: {exc}\n")
                    self.update(attempt["id"], status="failed", error=str(exc),
                                finished_at=now(), pid=None, eta_seconds=None)
                else:
                    self.stop_event.wait(.5)

    def _run(self, attempt):
        identifier, directory = attempt["id"], Path(attempt["artifact_path"])
        scene = SceneConfig.model_validate(json.loads((directory / "scene.json").read_text("utf-8")))
        _, cells, invariant, _ = resolve_domain(scene)
        # Conservative lower-cost guard. gprMax's own memory and dispersion checks follow.
        dt = scene.grid.time_step_factor / (299792458 * math.sqrt(
            sum(1 / spacing**2 for axis, spacing in enumerate(scene.grid.spacing) if axis != invariant)))
        samples = math.ceil(scene.time_window.time / dt) + 1 if scene.time_window.time else scene.time_window.iterations
        components = sum(len(receiver.outputs) if receiver.outputs is not None else 6 for receiver in scene.receivers)
        output_size = samples * components * (4 if scene.execution.precision == "single" else 8)
        estimated = int(cells[0] * cells[1] * cells[2] * 200 + output_size + 128 * 2**20)
        if estimated > psutil.virtual_memory().available * .85:
            raise ValueError("Estimated FDTD grid memory exceeds 85% of available RAM; reduce domain/grid size or free memory.")
        import shutil
        if shutil.disk_usage(directory).free < max(64 * 2**20, output_size * attempt["total_cases"] * 2):
            raise ValueError("Insufficient free disk space for simulation outputs.")
        began = time.monotonic()
        for case in range(attempt["completed_cases"] + 1, attempt["total_cases"] + 1):
            with self.guard:
                current = self.get(identifier)
                if self.stop_event.is_set() or current["cancel_requested"]:
                    self.update(identifier, status="interrupted" if self.stop_event.is_set() else "cancelled",
                                finished_at=now(), eta_seconds=None, pid=None)
                    return
                if current["pause_requested"]:
                    self.update(identifier, status="paused", eta_seconds=None)
                    return
                self.update(identifier, status="building")
                log_path = directory / "solver.log"
                position = log_path.stat().st_size
                with log_path.open("ab") as log:
                    process = subprocess.Popen(
                        [sys.executable, "-u", "-m", "gpr_workbench.engine.worker",
                         str(directory / "manifest.json"), "--case", str(case)],
                        stdout=log, stderr=subprocess.STDOUT, cwd=directory,
                        env={**os.environ, "PYTHONUNBUFFERED": "1",
                             "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"},
                        start_new_session=os.name != "nt",
                        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
                self.process, self.process_attempt = process, identifier
                self.update(identifier, pid=process.pid)
            pending = ""
            terminate_time = None
            with log_path.open("rb") as reader:
                reader.seek(position)
                while True:
                    chunk = reader.read().decode("utf-8", errors="replace")
                    pending = (pending + chunk)[-8000:]
                    matches = list(re.finditer(r"\|--->:\s*(\d+)%.*?(\d+)/(\d+)", pending))
                    if matches:
                        done, total = int(matches[-1][2]), int(matches[-1][3])
                        fraction = min(done / total, .999) if total else 0
                        progress = (case - 1 + fraction) / attempt["total_cases"]
                        elapsed = time.monotonic() - began
                        eta = elapsed / max(progress - attempt["completed_cases"] / attempt["total_cases"], 1e-9) * (1 - progress)
                        self.update(identifier, status="running", progress=progress,
                                    eta_seconds=eta if done >= 2 else None)
                    code = process.poll()
                    if code is not None:
                        break
                    current = self.get(identifier)
                    if self.stop_event.is_set() or current["cancel_requested"]:
                        self._terminate(process)
                        terminate_time = terminate_time or time.monotonic()
                        if time.monotonic() - terminate_time > 3:
                            process.kill()
                    self.stop_event.wait(.2) if not self.stop_event.is_set() else time.sleep(.05)
            with self.guard:
                self.process, self.process_attempt = None, None
                current = self.get(identifier)
                if current["cancel_requested"] or self.stop_event.is_set():
                    self.update(identifier, status="interrupted" if self.stop_event.is_set() else "cancelled",
                                exit_code=code, finished_at=now(), pid=None, eta_seconds=None)
                    return
                if code:
                    self.update(identifier, status="failed", exit_code=code,
                                error="gprMax exited with an error; inspect the solver log for this attempt.", finished_at=now(), pid=None, eta_seconds=None)
                    return
                self.update(identifier, status="postprocessing", completed_cases=case,
                            progress=case / attempt["total_cases"], pid=None)
                if not scene.execution.geometry_only and len(output_files(directory)) != case:
                    raise ValueError("Solver exited cleanly, but the number of output trace files does not match; inspect solver.log.")
        manifest = json.loads((directory / "manifest.json").read_text("utf-8"))
        outputs = output_files(directory)
        if scene.acquisition.merge_bscan:
            merged = merge_bscan(directory)
            outputs.append(merged)
            with (directory / "solver.log").open("a", encoding="utf-8") as log:
                log.write(f"\nWORKBENCH_BSCAN {merged.name} ({attempt['total_cases']} traces)\n")
        recorded = list_outputs(directory)
        if scene.outputs.geometry_view and not any(item["kind"] == "geometry_view" for item in recorded):
            raise ValueError("Geometry view export was enabled, but no geometry output file was generated; inspect solver.log.")
        all_names = [item["name"] for item in recorded] or [path.name for path in outputs]
        manifest.update(engine_verified=True, completed_at=now(),
                        output_files=all_names)
        (directory / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), "utf-8")
        self.update(identifier, status="completed", progress=1, eta_seconds=0,
                    exit_code=0, finished_at=now(), pid=None)

    def logs(self, attempt_id, query="", max_bytes=150_000):
        path = Path(self.get(attempt_id)["artifact_path"]) / "solver.log"
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - max_bytes))
            text = stream.read().decode("utf-8", errors="replace")
        text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", text).replace("\r", "\n")
        return "\n".join(line for line in text.splitlines() if query.casefold() in line.casefold())
