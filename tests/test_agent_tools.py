import asyncio
from copy import deepcopy

import pytest

from gpr_workbench.agent.changes import apply
from gpr_workbench.agent.tools import AgentTools
from gpr_workbench.ui.services import WorkbenchServices
from gpr_workbench.ui.state import WorkbenchState
from gpr_workbench.engine.environment import smoke_scene


@pytest.fixture
def setup(tmp_path):
    services, state = WorkbenchServices(tmp_path), WorkbenchState()
    conversation = services.chats.create("Test Conversation")
    run_id = services.agent_audit.start(conversation, "test")
    tools = AgentTools(services, state, conversation, run_id, services.agent_config.load())
    return services, state, conversation, tools


def test_review_does_not_mutate_and_application_is_one_undo(setup):
    services, state, conversation, tools = setup
    original = deepcopy(state.scene)
    proposal = asyncio.run(tools.propose_changes(
        [{"path": "waveforms.0.freq", "value": "600 MHz"},
         {"path": "geometry.1.radius", "value": "20 mm"}], "Frequency and pipe radius experiment"))
    assert state.scene == original and state.version == 1
    assert len(proposal["changes"]) == 2 and proposal["status"] == "pending_review"
    apply(state, services.agent_audit, proposal["proposal_id"])
    assert state.scene["waveforms"][0]["freq"] == "600 MHz"
    assert state.version == 2 and len(state.undo_stack) == 1 and len(state.agent_changes) == 2
    assert state.undo() and state.scene == original and not state.agent_changes
    with pytest.raises(ValueError, match="already been reviewed"):
        apply(state, services.agent_audit, proposal["proposal_id"])


def test_manual_change_and_other_draft_prevent_stale_proposal(setup):
    services, state, _, tools = setup
    proposal = asyncio.run(tools.propose_changes([{"path": "waveforms.0.freq", "value": "600 MHz"}], "Change frequency"))
    with pytest.raises(ValueError, match="Draft has changed"):
        apply(WorkbenchState(), services.agent_audit, proposal["proposal_id"])
    state.set_value("display_name", "Manually Edited")
    with pytest.raises(ValueError, match="Draft has changed"):
        apply(state, services.agent_audit, proposal["proposal_id"])
    assert state.scene["display_name"] == "Manually Edited"


@pytest.mark.parametrize("changes", [
    [{"path": "geometry.-1.radius", "value": "10 mm"}],
    [{"path": "geometry.50.radius", "value": "10 mm"}],
    [{"path": "nonexistent.path", "value": 1}],
    [{"path": "waveforms.0.freq", "value": "-100 MHz"}],
    [{"path": "geometry.1.material_id", "value": "missing"}],
    [{"path": "materials.0.provenance", "value": ""}, {"path": "materials.0.er", "value": 6}],
])
def test_invalid_modifications_never_mutate_or_archive_proposals(setup, changes):
    services, state, conversation, tools = setup
    original = deepcopy(state.scene)
    with pytest.raises(ValueError):
        asyncio.run(tools.propose_changes(changes, "Invalid edit"))
    assert original == state.scene and not services.agent_audit.proposals(conversation)


def test_pending_and_rejected_proposal_save_current_reviewed_scene(setup):
    services, state, _, tools = setup
    row = asyncio.run(tools.propose_changes([{"path": "waveforms.0.freq", "value": "600 MHz"}], "Change frequency"))
    with pytest.raises(ValueError, match="pending parameter proposals"):
        asyncio.run(tools.save_experiment("Cannot Save"))
    services.agent_audit.transition(row["proposal_id"], "rejected")
    saved = asyncio.run(tools.save_experiment("Original Scene Run"))
    with services.store() as store:
        frozen = store.revision(saved["revision_id"])["scene"]
    assert frozen["waveforms"][0]["freq"] != 600e6
    assert saved["status"] == "saved" and not services.scheduler.attempts(saved["record_id"])


def test_scene_defaults_and_attempt_ownership_and_single_trace_pause(setup):
    services, state, _, tools = setup
    proposal = asyncio.run(tools.propose_scene(smoke_scene(), "Smoke test scene"))
    apply(state, services.agent_audit, proposal["proposal_id"])
    assert "materials" in state.scene and "geometry" in state.scene
    a, b = asyncio.run(tools.save_experiment("A")), asyncio.run(tools.save_experiment("B"))
    with pytest.raises(ValueError, match="Single-trace"):
        asyncio.run(tools.control_experiment(a["record_id"], "pause"))
    with pytest.raises(ValueError, match="Execution attempt not found"):
        asyncio.run(tools.read_log(b["record_id"], "missing"))


def test_tool_and_skill_configuration_excludes_disabled_capabilities(setup, tmp_path):
    services, state, conversation, _ = setup
    local = tmp_path / "custom"
    local.mkdir()
    (local / "SKILL.md").write_text("---\nname: local-test\ndescription: local\n---\nLocal custom guidance", "utf-8")
    prefs = services.agent_config.save(dict(tool_groups=["evidence"], skills=["analysis"],
                                           skill_directories=[str(local)], recursion_limit=20))
    tools = AgentTools(services, state, conversation, "run", prefs)
    names = {tool.name for tool in tools.build()}
    assert "read_log" in names and "start_experiment" not in names and "propose_scene" not in names
    assets = services.agent_config.skill_files()
    assert "/skills/analysis/SKILL.md" in assets and "/skills/modeling/SKILL.md" not in assets
    assert any("Local custom guidance" in text for text in assets.values())
    with pytest.raises(ValueError):
        services.agent_config.save(dict(tool_groups=["bad"]))


def test_structured_tool_nested_arguments_reach_domain_as_json(setup):
    services, state, conversation, tools = setup
    registered = {tool.name: tool for tool in tools.build()}
    proposal = asyncio.run(registered["propose_changes"].ainvoke({
        "changes": [{"path": "waveforms.0.freq", "value": "600 MHz"}], "explanation": "Actual tool arguments"}))
    assert proposal["status"] == "pending_review"
    services.agent_audit.transition(proposal["proposal_id"], "rejected")
    collection = asyncio.run(registered["save_batch"].ainvoke({
        "name": "Actual Parameter Sweep", "parameters": [{"path": "waveforms.0.freq", "values": "600,800", "unit": "MHz"}]}))
    assert len(collection["members"]) == 2


def test_propose_changes_initializes_outputs_section_on_legacy_draft(setup):
    services, state, conversation, tools = setup
    state.scene.pop("outputs", None)
    registered = {tool.name: tool for tool in tools.build()}
    proposal = asyncio.run(registered["propose_changes"].ainvoke({
        "changes": [{"path": "outputs.geometry_view", "value": True}],
        "explanation": "Enable discrete geometry view export",
    }))
    assert proposal["status"] == "pending_review"
    apply(state, services.agent_audit, proposal["proposal_id"])
    assert state.scene["outputs"]["geometry_view"] is True
