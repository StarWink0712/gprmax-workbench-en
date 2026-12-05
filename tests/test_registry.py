import importlib.util
from pathlib import Path

from gpr_workbench.registry import api_entry, catalogue, coverage, structural_issues


def test_complete_inventory_and_provenance():
    data = catalogue()
    assert coverage()["hash_commands"] == 96
    assert coverage()["primary_api_entries"] == 120
    assert coverage()["documented_members"] == 340
    assert coverage()["toolbox_pages"] == 17
    assert coverage()["constructors_source_checked"] == 115
    assert coverage()["constructors_with_structural_rules"] == 104
    assert len({entry["id"] for entry in data["python_api"]}) == 120
    assert all(entry["source_url"] for entry in data["python_api"])
    assert data["baseline"]["commit"] == "947f5da2247ce5e78d2fe218b92a2413f890e9c8"
    assert not coverage()["engine_verified"]


def test_explicit_constructor_required_fields_and_none_default():
    entry = api_entry("gprMax.user_objects.cmds_multiuse.Rx")
    fields = {field["name"]: field for field in entry["parameters"]}
    assert fields["p1"]["required"] is True
    assert fields["id"]["required"] is False
    assert fields["id"]["default"] is None
    issues = structural_issues(entry["id"], {"outputs": ["Ez"], "misspelled": 1})
    assert any(issue["field"] == "p1" and issue["severity"] == "error" for issue in issues)
    assert any(issue["field"] == "misspelled" and issue["severity"] == "error" for issue in issues)


def test_kwargs_do_not_become_unconditional_required_fields():
    entry = api_entry("gprMax.user_objects.cmds_multiuse.Waveform")
    assert {field["name"] for field in entry["parameters"]} == set(entry["allowed_kwargs"])
    assert all(field["required"] is None for field in entry["parameters"])
    assert not any(issue["severity"] == "error" for issue in structural_issues(
        entry["id"], {"wave_type": "user"}
    ))
    assert any(issue["severity"] == "warning" for issue in structural_issues(entry["id"], {}))


def test_results_are_not_scene_inputs_and_catalogue_is_not_mutable():
    result_id = "gprMax.studies.PortStudyResult"
    assert api_entry(result_id)["role"] == "result"
    assert structural_issues(result_id, {})[0]["severity"] == "error"
    data = catalogue()
    data["python_api"].clear()
    assert len(catalogue()["python_api"]) == 120


def test_signature_parser_does_not_evaluate_defaults():
    path = Path(__file__).parents[1] / "tools/build_registry.py"
    spec = importlib.util.spec_from_file_location("build_registry", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fields, kwargs = module.signature_fields("self, required: float, option=unknown_call(), *, flag=False")
    assert fields[1]["default_expression"] == "unknown_call()"
    assert fields[2]["default"] is False
    assert kwargs is False
