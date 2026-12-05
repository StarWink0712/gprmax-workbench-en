from copy import deepcopy

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from gpr_workbench.compiler import compile_scene, execution_manifest
from gpr_workbench.models import SceneConfig, scene_schema
from gpr_workbench.units import format_quantity, split_quantity
from gpr_workbench.validation import check_scene


def rules(report, severity=None):
    return {issue.rule_id for issue in report.issues if severity is None or issue.severity == severity}


def test_unit_normalization_schema_and_legal_2d(scene):
    scene["grid"]["spacing"][0] = {"value": 2, "unit": "mm"}
    model = SceneConfig.model_validate(scene)
    assert model.grid.spacing == (0.002, 0.002, 0.002)
    assert model.waveforms[0].freq == 800_000_000
    assert model.time_window.time == pytest.approx(12e-9)
    assert model.materials[0].se == 0.01
    assert model.domain.size[2] == "inf"
    assert check_scene(model).valid
    assert scene_schema()["$id"].endswith("gprmax:4.0.2")
    assert scene_schema()["$defs"]["Material"]["required"] == ["id", "er", "se", "mr", "sm"]
    assert scene_schema()["$defs"]["Waveform"]["properties"]["freq"]["exclusiveMinimum"] == 0


@pytest.mark.parametrize("value", [True, "NaN", float("nan"), float("inf"), "1 GHz", "0 mm", "-2 mm"])
def test_invalid_grid_values_are_located(scene, value):
    scene["grid"]["spacing"][1] = value
    report = check_scene(scene)
    assert not report.valid
    assert any(issue.path == "grid.spacing.1" for issue in report.issues)


def test_material_required_properties_and_special_conductivity(scene):
    del scene["materials"][0]["mr"]
    assert not check_scene(scene).valid
    scene["materials"][0]["mr"] = 1
    scene["materials"][0]["se"] = "inf"
    assert check_scene(scene).valid
    assert "#material: 9.0 inf 1.0 0.0 wet_sand" in compile_scene(scene)


def test_missing_time_and_time_precedence(scene):
    scene["time_window"] = {}
    assert "time.required" in rules(check_scene(scene), "error")
    scene["time_window"] = {"time": "12 ns", "iterations": 8}
    report = check_scene(scene)
    assert report.valid
    assert "time.precedence" in rules(report, "warning")
    assert "#time_window: 8\n" not in compile_scene(scene)
    scene["time_window"] = {"iterations": 8}
    assert "#time_window: 8\n" in compile_scene(scene)


def test_duplicates_missing_references_and_optional_materials(scene):
    scene["materials"] = []
    assert "reference.material" in rules(check_scene(scene), "error")
    scene["geometry"][0]["material_id"] = "free_space"
    assert check_scene(scene).valid
    scene["waveforms"].append(deepcopy(scene["waveforms"][0]))
    scene["sources"][0]["waveform_id"] = "missing"
    report = check_scene(scene)
    assert {"reference.duplicate", "reference.waveform"} <= rules(report, "error")


def test_unknown_fields_are_not_silently_ignored(scene):
    scene["grid"]["spaceing"] = "2 mm"
    assert not check_scene(scene).valid


def test_no_rx_is_legal_unless_result_requires_it(scene):
    scene["receivers"] = []
    scene["result_intent"] = "fields"
    assert check_scene(scene).valid
    scene["result_intent"] = "a_scan"
    assert "result.receiver_required" in rules(check_scene(scene), "error")
    scene["execution"]["geometry_only"] = True
    assert check_scene(scene).valid


def test_2d_source_duality_and_invariant_axis(scene):
    scene["sources"][0]["polarisation"] = "x"
    assert "source.2d_component" in rules(check_scene(scene), "error")
    scene["domain"]["mode"] = "TE"
    assert check_scene(scene).valid
    scene["sources"][0]["kind"] = "magnetic_dipole"
    assert not check_scene(scene).valid
    scene["sources"][0]["polarisation"] = "z"
    assert check_scene(scene).valid
    scene["domain"]["size"][0] = "inf"
    assert "domain.invariant" in rules(check_scene(scene), "error")


def test_legacy_single_cell_2d_is_accepted(scene):
    scene["domain"]["size"][2] = "2 mm"
    scene["domain"].pop("mode")
    assert check_scene(scene).valid


def test_scan_last_position_is_checked(scene):
    scene["result_intent"] = "b_scan"
    scene["acquisition"] = {"traces": 6, "source_step": ["100 mm", 0, 0], "receiver_step": ["100 mm", 0, 0]}
    assert "geometry.bounds" in rules(check_scene(scene), "error")
    scene["acquisition"]["traces"] = 4
    assert check_scene(scene).valid
    assert execution_manifest(scene)["run_kwargs"]["n"] == 4


def test_pml_overflow_and_disabled_invariant_faces(scene):
    scene["pml_cells"] = [10, 10, 30, 10, 10, 30]
    assert check_scene(scene).valid
    assert "pml.invariant" in rules(check_scene(scene), "info")
    scene["pml_cells"][0] = 300
    assert "pml.extent" in rules(check_scene(scene), "error")


def test_backend_rules_and_environment_is_not_claimed(scene):
    scene["execution"] = {"backend": "cuda", "subgrid": True}
    assert "execution.subgrid" in rules(check_scene(scene), "error")
    scene["execution"] = {"backend": "metal"}
    assert check_scene(scene, "Darwin").valid
    assert not check_scene(scene, "Windows").valid
    scene["execution"] = {"backend": "cpu", "study": True, "taskfarm": True}
    assert "execution.study_parallel" in rules(check_scene(scene), "error")
    scene["execution"] = {"backend": "cuda", "device_ids": [0]}
    manifest = execution_manifest(scene)
    assert manifest["run_kwargs"]["gpu"] == [0]
    assert not check_scene(scene).environment_verified


def test_advanced_required_unknown_and_unimplemented_compilation(scene):
    scene["advanced_objects"] = [{
        "api_id": "gprMax.user_objects.cmds_singleuse.DomainMode", "parameters": {"typo": "TE"}
    }]
    assert not check_scene(scene).valid
    scene["advanced_objects"][0]["parameters"] = {"mode": "TE"}
    assert check_scene(scene).valid
    with pytest.raises(ValueError, match="Advanced API"):
        compile_scene(scene)


def test_compiler_preserves_order_inf_and_user_units(scene):
    text = compile_scene(scene)
    assert text == compile_scene(scene)
    assert "#domain: 0.6 0.5 inf" in text
    assert "#waveform: ricker 1.0 800000000.0 pulse" in text
    assert text.index("#box:") < text.index("#cylinder:")
    assert "#rx: 0.12 0.42 inf rx Ez" in text
    assert "MHz" not in text.split("#waveform:")[1].splitlines()[0]


def test_display_name_cannot_inject_commands(scene):
    scene["display_name"] = "Model\n#domain: 100 100 100"
    assert not check_scene(scene).valid
    scene["display_name"] = "Model"
    scene["materials"][0]["id"] = "x\n#material"
    with pytest.raises(ValidationError):
        SceneConfig.model_validate(scene)


def test_mutated_model_is_revalidated(scene):
    model = SceneConfig.model_validate(scene)
    model.grid.spacing = (0, 0.002, 0.002)
    assert not check_scene(model).valid


def test_extreme_grid_ratio_is_reported_instead_of_crashing(scene):
    scene["domain"]["size"][0] = 1e308
    scene["grid"]["spacing"][0] = 1e-308
    assert not check_scene(scene).valid


def test_exported_schema_enforces_numeric_constraints(scene):
    schema = scene_schema()
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    normalized = SceneConfig.model_validate(scene).model_dump(mode="json")
    assert not list(validator.iter_errors(normalized))
    normalized["grid"]["spacing"][0] = -0.001
    normalized["waveforms"][0]["freq"] = 0
    errors = list(validator.iter_errors(normalized))
    assert any(list(error.path) == ["grid", "spacing", 0] for error in errors)
    assert any(list(error.path) == ["waveforms", 0, "freq"] for error in errors)


def test_format_quantity_humanizes_si_floats_and_geometry_view_compiles(scene):
    assert format_quantity(1.20002e-08, "time") == "12 ns"
    assert format_quantity(0.6, "length") == "600 mm"
    assert format_quantity(0.002, "length") == "2 mm"
    assert format_quantity(800_000_000.0, "frequency") == "800 MHz"
    assert format_quantity(0.01, "conductivity") == "10 mS/m"
    assert format_quantity("inf", "length") == "inf"
    assert split_quantity(1.20002e-08, "time") == ("12", "ns")
    assert split_quantity("800 MHz", "frequency") == ("800", "MHz")
    assert split_quantity("inf", "length") == ("inf", "inf")
    scene["outputs"] = {"geometry_view": True, "geometry_view_type": "n", "geometry_view_filename": "geometry"}
    compiled = compile_scene(scene)
    assert "#geometry_view: 0 0 0 0.6 0.5 0.002 0.002 0.002 0.002 geometry n" in compiled
    scene["outputs"]["geometry_view_filename"] = "../bad"
    assert not check_scene(scene).valid
