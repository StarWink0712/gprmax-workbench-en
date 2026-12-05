from copy import deepcopy

import pytest

from gpr_workbench.ui.services import WorkbenchServices
from gpr_workbench.ui.state import WorkbenchState
from gpr_workbench.ui.visualizations import data_csv, processed_data, scene_svg, synthetic_data


def test_client_drafts_are_isolated_and_undo_restores_value():
    first, second = WorkbenchState(), WorkbenchState()
    first.set_value("geometry.1.radius", "50 mm")
    assert first.scene["geometry"][1]["radius"] == "50 mm"
    assert second.scene["geometry"][1]["radius"] == "30 mm"
    assert first.undo()
    assert first.scene["geometry"][1]["radius"] == "30 mm"
    assert first.version == 3


def test_new_source_after_removing_all_waveforms_has_fixable_reference():
    state = WorkbenchState()
    state.scene["waveforms"] = []
    state.add_object("sources")
    assert state.scene["sources"][-1]["waveform_id"] == ""
    assert not state.report().valid


def test_ui_saved_model_and_renamed_model_reopen(tmp_path):
    service, state = WorkbenchServices(tmp_path), WorkbenchState()
    revision = service.save_model(state)
    state.set_value("display_name", "Renamed GPR Model")
    service.save_model(state)
    opened = WorkbenchState()
    service.open_model(opened, state.model_id)
    assert opened.scene["display_name"] == "Renamed GPR Model"
    with service.store() as store:
        assert store.revision(revision["id"])["scene"]["display_name"] != opened.scene["display_name"]

def test_switching_models_cannot_undo_into_another_models_parameters(tmp_path):
    service, state = WorkbenchServices(tmp_path), WorkbenchState()
    original = service.save_model(state)
    original_id = state.model_id
    state.set_value("geometry.1.radius", "50 mm")
    other = WorkbenchState()
    other.set_value("display_name", "Independent Second Model")
    service.save_model(other)
    service.open_model(state, other.model_id)
    assert not state.undo()
    assert state.model_id == other.model_id != original_id
    assert state.scene["geometry"][1]["radius"] == 0.03
    with service.store() as store:
        assert store.revision(original["id"])["scene"]["geometry"][1]["radius"] == 0.03


def test_ui_batch_values_match_frozen_member_configuration(tmp_path):
    service, state = WorkbenchServices(tmp_path), WorkbenchState()
    candidates = service.expand_batch(state)
    assert [candidate["scene"]["waveforms"][0]["freq"] for candidate in candidates] == [6e8, 8e8, 1e9]
    state.batch_values = "700, 900"
    collection = service.save_batch(state)
    members = service.records(parent=collection["id"])
    assert len(members) == 2
    assert [member["variations"][0]["value_si"] for member in members] == [7e8, 9e8]


def test_ui_invalid_candidate_cannot_be_saved(tmp_path):
    service, state = WorkbenchServices(tmp_path), WorkbenchState()
    state.batch_values = "800, -2"
    candidates = service.expand_batch(state)
    assert candidates[0]["valid"]
    assert not candidates[1]["valid"]
    with pytest.raises(ValueError):
        service.save_batch(state)
    assert not service.records("collection")


def test_preview_updates_from_actual_draft_and_handles_invalid_data():
    state = WorkbenchState()
    before = scene_svg(state.scene)
    state.set_value("geometry.1.radius", "50 mm")
    after = scene_svg(state.scene)
    assert before != after
    assert "r = 50 mm" in after
    state.set_value("grid.spacing.0", "invalid")
    assert "Cannot render scene" in scene_svg(state.scene)


def test_processing_keeps_synthetic_original_and_exports_identified_csv():
    before = deepcopy(synthetic_data())
    processed = processed_data(background=True, gain_db=6)
    assert synthetic_data() == before
    assert all(abs(sum(row)) < 1e-10 for row in processed)
    assert data_csv(True, 6).decode("utf-8-sig").startswith("synthetic_demo_time_ns")


def test_scan_choices_follow_all_objects_and_numeric_contract():
    from gpr_workbench.ui.batch_parameters import scan_parameters
    state = WorkbenchState()
    state.add_object("materials")
    choices = scan_parameters(state.report().normalized_scene)
    assert "materials.1.er" in choices
    assert "geometry.1.p1.0" in choices
    assert "waveforms.0.amp" in choices
    assert "domain.size.2" not in choices
    assert "execution.omp_threads" not in choices
    assert choices["acquisition.traces"]["integer"]


def test_multidimensional_batch_members_preserve_every_variation(tmp_path):
    service, state = WorkbenchServices(tmp_path), WorkbenchState()
    state.batch_rows = [
        {"path": "waveforms.0.freq", "unit": "MHz", "values": "600, 800"},
        {"path": "geometry.1.radius", "unit": "mm", "values": "20, 30"},
    ]
    candidates = service.expand_batch(state)
    assert len(candidates) == 4
    collection = service.save_batch(state)
    members = service.records(parent=collection["id"])
    assert len(members) == 4
    with service.store() as store:
        for member in members:
            scene = store.revision(member["revision_id"])["scene"]
            assert len(member["variations"]) == 2
            assert scene["waveforms"][0]["freq"] == member["variations"][0]["value_si"]
            assert scene["geometry"][1]["radius"] == member["variations"][1]["value_si"]


def test_batch_pairing_limits_and_integer_values(tmp_path):
    service, state = WorkbenchServices(tmp_path), WorkbenchState()
    state.batch_rows = [
        {"path": "waveforms.0.freq", "unit": "MHz", "values": "600, 800"},
        {"path": "acquisition.traces", "unit": "", "values": "1, 2"},
    ]
    state.batch_mode = "paired"
    candidates = service.expand_batch(state)
    assert len(candidates) == 2
    assert isinstance(candidates[1]["scene"]["acquisition"]["traces"], int)
    state.batch_rows[1]["values"] = "1"
    with pytest.raises(ValueError, match="same number of values"):
        service.expand_batch(state)
    state.batch_rows[1]["values"] = "1, 1.5"
    with pytest.raises(ValueError, match="integer"):
        service.expand_batch(state)
    state.batch_mode = "product"
    state.batch_rows[1]["values"] = ",".join(str(i) for i in range(1, 60))
    with pytest.raises(ValueError, match="exceed 100"):
        service.expand_batch(state)


def test_signal_processing_mute_and_polarity_keep_original():
    original = deepcopy(synthetic_data())
    muted = processed_data(dewow=True, mute_ns=2, invert=True)
    assert all(value == 0 for row in muted[:14] for value in row)
    assert synthetic_data() == original
    positive, negative = processed_data(dewow=True), processed_data(dewow=True, invert=True)
    assert all(a == -b for row_a, row_b in zip(positive, negative) for a, b in zip(row_a, row_b))
