import json
import time
import io
import zipfile
from pathlib import Path

import h5py
import numpy as np
import pytest

from gpr_workbench.engine.environment import smoke_scene
from gpr_workbench.engine.results import read_result, processed_matrix, result_csv
from gpr_workbench.engine.scheduler import Scheduler, ACTIVE
from gpr_workbench.store import ExperimentStore


@pytest.mark.parametrize("component,unit", [("Ez", "V/m"), ("Hy", "A/m"), ("Ix", "A"),
                                           ("Iy", "A"), ("Iz", "A"), ("custom", "engine output units")])
def test_result_units_and_trace_labels(tmp_path, component, unit):
    with h5py.File(tmp_path / "model.h5", "w") as file:
        file.attrs["dt"] = 1e-9
        receiver = file.create_group("rxs/rx1")
        receiver.attrs["Position"] = [0.05, 0.06, 0]
        receiver.create_dataset(component, data=[0., 1., -1.])
    result = read_result(tmp_path)
    assert result["unit"] == unit
    assert result["x_label"] == "Trace number"


def record(database, traces=1, name="Engine Test", merge=False):
    with ExperimentStore(database) as store:
        model = store.create_model(name)
        scene = smoke_scene(traces)
        scene["acquisition"]["merge_bscan"] = merge
        revision = store.save_revision(model["id"], scene)
        return store.create_simulation(name, revision["id"])


def until(scheduler, identifier, predicate, timeout=40):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        attempt = scheduler.get(identifier)
        if predicate(attempt):
            return attempt
        time.sleep(.05)
    pytest.fail(f"Task timed out: {scheduler.get(identifier)}\n{scheduler.logs(identifier)[-3000:]}")


def test_real_bscan_positions_timing_archive_and_processing(tmp_path):
    database = tmp_path / "workbench.sqlite3"
    scheduler = Scheduler(database)
    try:
        run = record(database, traces=3)
        attempt = scheduler.submit(run["id"])[0]
        done = until(scheduler, attempt["id"], lambda a: a["status"] not in ACTIVE)
        assert done["status"] == "completed", scheduler.logs(done["id"])
        result = read_result(done["artifact_path"])
        assert len(result["x"]) == 3
        assert np.allclose(result["x"], [50, 52, 54])
        assert np.allclose([sources[0][0] for sources in result["sources_m"]], [.04, .042, .044])
        assert len(result["data"]) == 425
        assert np.isfinite(result["data"]).all() and np.abs(result["data"]).max() > 0
        assert np.allclose(np.diff(result["times_ns"]), result["times_ns"][1])
        original = np.array(result["data"])
        processed = processed_matrix(result, background=True, dewow=True)
        assert np.allclose(processed.mean(axis=1), 0, atol=1e-12)
        assert np.array_equal(original, np.array(result["data"]))
        assert b"synthetic" not in result_csv(result)
        manifest = json.loads((Path(done["artifact_path"]) / "manifest.json").read_text())
        assert manifest["engine_verified"] and manifest["random_seed"] == 42
        assert len(manifest["output_files"]) == 3
        assert "WORKBENCH_CASE_DONE 3/3" in scheduler.logs(done["id"])
        with pytest.raises(ValueError, match="already holds the solver lock"):
            Scheduler(database).start()
    finally:
        scheduler.close()


def test_real_bscan_merge_and_attempt_file_recovery(tmp_path):
    from gpr_workbench.engine.results import experiment_archive
    from gpr_workbench.ui.services import WorkbenchServices

    services = WorkbenchServices(tmp_path)
    scheduler = services.scheduler
    try:
        run = record(services.database, traces=3, merge=True)
        other = record(services.database, name="Other Experiment")
        with scheduler.guard:
            attempt = scheduler.submit(run["id"])[0]
            directory = Path(attempt["artifact_path"])
            with (directory / "model.in").open("a", encoding="utf-8") as model:
                model.write("#snapshot: 0.02 0.02 0.0 0.04 0.04 0.002 0.002 0.002 0.002 60 field.vtkhdf\n")
            with pytest.raises(ValueError, match="after execution finishes"):
                services.change_run_file(run["id"], attempt["id"], "model1.h5", "trash")
        done = until(scheduler, attempt["id"], lambda a: a["status"] not in ACTIVE)
        assert done["status"] == "completed", scheduler.logs(done["id"])
        files = services.run_files(run["id"], done["id"])
        snapshot = next(file["name"] for file in files if file["kind"] == "field_snapshot")
        merged = read_result(directory)
        assert merged["files"] == [str(directory / "bscan.out")]
        with pytest.raises(ValueError, match="does not belong to this experiment"):
            services.change_run_file(other["id"], done["id"], snapshot, "trash")
        with pytest.raises(ValueError, match="not a managed simulation output"):
            services.change_run_file(run["id"], done["id"], "model.in", "trash")
        assert services.change_run_file(run["id"], done["id"], "bscan.out", "trash")
        raw = read_result(directory)
        assert {k: v for k, v in raw.items() if k != "files"} == {
            k: v for k, v in merged.items() if k != "files"}
        assert services.change_run_file(run["id"], done["id"], "bscan.out", "restore")
        assert services.change_run_file(run["id"], done["id"], "model2.h5", "trash")
        assert services.change_run_file(run["id"], done["id"], snapshot, "trash")
        assert read_result(directory) == merged
        assert not (directory / snapshot).exists()
        with zipfile.ZipFile(io.BytesIO(experiment_archive(directory))) as archive:
            assert not any(".output-trash" in path for path in archive.namelist())
            assert "bscan.out" in archive.namelist()
        assert services.change_run_file(run["id"], done["id"], snapshot, "restore")
        assert (directory / snapshot).is_file()
        assert services.change_run_file(run["id"], done["id"], "model2.h5", "purge")
        assert services.run_files(run["id"], done["id"], trash=True) == []
    finally:
        scheduler.close()


def test_pause_between_cases_releases_queue_and_resume_preserves_outputs(tmp_path):
    database = tmp_path / "workbench.sqlite3"
    scheduler = Scheduler(database)
    try:
        first, second = record(database, 3, "Pausable Run"), record(database, 1, "Queued Run")
        a = scheduler.submit(first["id"])[0]
        until(scheduler, a["id"], lambda row: row["pid"] is not None)
        b = scheduler.submit(second["id"])[0]
        scheduler.control(first["id"], "pause")
        paused = until(scheduler, a["id"], lambda row: row["status"] == "paused")
        assert paused["completed_cases"] == 1
        done_b = until(scheduler, b["id"], lambda row: row["status"] not in ACTIVE)
        assert done_b["status"] == "completed"
        resumed = scheduler.submit(first["id"])[0]
        assert resumed["id"] == a["id"]
        done_a = until(scheduler, a["id"], lambda row: row["status"] not in ACTIVE)
        assert done_a["status"] == "completed"
        assert len(read_result(done_a["artifact_path"])["x"]) == 3
    finally:
        scheduler.close()


def test_failure_log_retry_new_attempt_and_cancel_queued(tmp_path):
    database = tmp_path / "workbench.sqlite3"
    scheduler = Scheduler(database)
    try:
        run = record(database)
        # Keep the scheduler from claiming the queue before pause is recorded.
        with scheduler.guard:
            a = scheduler.submit(run["id"])[0]
            scheduler.control(run["id"], "pause")
        until(scheduler, a["id"], lambda row: row["status"] == "paused")
        (Path(a["artifact_path"]) / "model.in").write_text("#invalid_command: 1\n")
        scheduler.submit(run["id"])
        failed = until(scheduler, a["id"], lambda row: row["status"] not in ACTIVE)
        assert failed["status"] == "failed"
        assert failed["exit_code"] != 0
        assert "Traceback" in scheduler.logs(a["id"])
        retry = scheduler.submit(run["id"])[0]
        assert retry["id"] != a["id"] and retry["revision_id"] == a["revision_id"]
        done = until(scheduler, retry["id"], lambda row: row["status"] not in ACTIVE)
        assert done["status"] == "completed"
        with scheduler.guard:
            queued = scheduler.submit(run["id"])[0]
            scheduler.control(run["id"], "cancel")
        cancelled = until(scheduler, queued["id"], lambda row: row["status"] not in ACTIVE)
        assert cancelled["status"] == "cancelled"
        assert scheduler.get(a["id"])["status"] == "failed"
        from gpr_workbench.ui.services import WorkbenchServices
        context = WorkbenchServices(tmp_path).execution_context(run["id"], a["id"])
        assert context["attempt_id"] == a["id"] and context["status"] == "failed"
        assert "Traceback" in context["logs"]
        assert context["frozen_scene"]["display_name"] == "CPU Installation Self-Check"
    finally:
        scheduler.close()


def test_collection_members_are_serial_and_completed_collection_can_rerun(tmp_path):
    database = tmp_path / "workbench.sqlite3"
    with ExperimentStore(database) as store:
        model = store.create_model("Sweep Model")
        revision = store.save_revision(model["id"], smoke_scene())
        collection = store.create_collection("Two Amplitudes", revision["id"])
        for amplitude in [1, 2]:
            scene = smoke_scene()
            scene["waveforms"][0]["amp"] = amplitude
            member_revision = store.save_revision(model["id"], scene)
            store.create_member(collection["id"], member_revision["id"],
                                [{"path": "waveforms.0.amp", "label": "Amplitude", "value": amplitude, "unit": ""}])
    scheduler = Scheduler(database)
    try:
        attempts = scheduler.submit(collection["id"])
        first = until(scheduler, attempts[0]["id"], lambda row: row["status"] not in ACTIVE)
        second = until(scheduler, attempts[1]["id"], lambda row: row["status"] not in ACTIVE)
        assert first["status"] == second["status"] == "completed"
        assert second["started_at"] >= first["finished_at"]
        rerun = scheduler.submit(collection["id"])
        assert len(rerun) == 2
        assert {row["id"] for row in rerun}.isdisjoint({row["id"] for row in attempts})
        scheduler.control(collection["id"], "cancel")
        for row in rerun:
            assert until(scheduler, row["id"], lambda item: item["status"] not in ACTIVE)["status"] == "cancelled"
    finally:
        scheduler.close()


def test_cancel_running_process_preserves_attempt_and_log(tmp_path):
    database = tmp_path / "workbench.sqlite3"
    with ExperimentStore(database) as store:
        scene = smoke_scene()
        scene["time_window"] = {"iterations": 5_000_000}
        model = store.create_model("Cancel Test")
        revision = store.save_revision(model["id"], scene)
        run = store.create_simulation("Cancel Test", revision["id"])
    scheduler = Scheduler(database)
    try:
        a = scheduler.submit(run["id"])[0]
        running = until(scheduler, a["id"], lambda row: row["pid"] is not None)
        scheduler.control(run["id"], "cancel")
        cancelled = until(scheduler, a["id"], lambda row: row["status"] == "cancelled")
        assert cancelled["pid"] is None
        assert (Path(a["artifact_path"]) / "manifest.json").exists()
        import psutil
        assert not psutil.pid_exists(running["pid"])
    finally:
        scheduler.close()


def test_geometry_view_output_purge_and_record_deletion(tmp_path):
    import asyncio
    from gpr_workbench.agent.tools import AgentTools
    from gpr_workbench.ui.services import WorkbenchServices
    from gpr_workbench.ui.state import WorkbenchState

    services = WorkbenchServices(tmp_path)
    try:
        scene = smoke_scene()
        scene["outputs"] = {"geometry_view": True, "geometry_view_type": "n", "geometry_view_filename": "geometry"}
        scene["execution"]["geometry_only"] = True
        with services.store() as store:
            model = store.create_model("Geometry View Test")
            revision = store.save_revision(model["id"], scene)
            run = store.create_simulation("Geometry View Test", revision["id"])
        attempt = services.scheduler.submit(run["id"])[0]
        done = until(services.scheduler, attempt["id"], lambda row: row["status"] not in ACTIVE)
        assert done["status"] == "completed", services.scheduler.logs(done["id"])
        manifest = json.loads((Path(done["artifact_path"]) / "manifest.json").read_text("utf-8"))
        assert any(name.startswith("geometry") and name.endswith(".vtkhdf") for name in manifest["output_files"])
        tools = AgentTools(services, WorkbenchState(), "conv", "run", services.agent_config.load())
        summary = asyncio.run(tools.read_result_summary(run["id"], done["id"]))
        assert summary["has_field_waveforms"] is False and summary["geometry_only"] is True
        assert any(item["kind"] == "geometry_view" for item in summary["output_files"])
        files = services.run_files(run["id"], done["id"])
        assert any(item["kind"] == "geometry_view" and item["name"].startswith("geometry") for item in files)
        row = next(r for r in services.records("simulation") if r["id"] == run["id"])
        assert row["storage_bytes"] > 0 and row["output_file_count"] >= 1
        removed = services.purge_attempt_outputs(run["id"], done["id"])
        assert removed >= 1
        assert services.run_files(run["id"], done["id"]) == []
        assert services.delete_record(run["id"])
        assert not any(r["id"] == run["id"] for r in services.records("simulation"))
        assert not Path(run["artifact_path"]).exists()
    finally:
        services.scheduler.close()
