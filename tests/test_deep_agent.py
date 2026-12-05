"""Actual Deep Agents graph + OpenAI SSE protocol + real independent CPU Worker."""

import asyncio
import json
import time
from pathlib import Path
from contextlib import aclosing

import httpx
import numpy as np
import pytest

from gpr_workbench.agent.changes import apply
from gpr_workbench.agent.runtime import DeepAgentRuntime
from gpr_workbench.agent.tools import AgentTools
from gpr_workbench.engine.environment import smoke_scene
from gpr_workbench.engine.scheduler import ACTIVE
from gpr_workbench.ui.services import WorkbenchServices
from gpr_workbench.ui.state import WorkbenchState


def sse(*, text=None, name=None, arguments=None, call_id="call_1"):
    base = dict(id="chatcmpl-local", object="chat.completion.chunk", created=1, model="mock-gpr")
    if name:
        delta = dict(role="assistant", tool_calls=[dict(index=0, id=call_id, type="function",
                     function=dict(name=name, arguments=json.dumps(arguments or {}, ensure_ascii=False)))])
    else:
        delta = dict(role="assistant", content=text)
    chunks = [dict(base, choices=[dict(index=0, delta=delta, finish_reason=None)]),
              dict(base, choices=[dict(index=0, delta={}, finish_reason="tool_calls" if name else "stop")])]
    body = "".join("data: " + json.dumps(chunk, ensure_ascii=False) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def test_actual_graph_proposal_review_real_execution_and_evidence_reopen(tmp_path):
    services, state = WorkbenchServices(tmp_path), WorkbenchState()
    conversation = services.chats.create("End-to-End Loop", "mock")
    requests, step = [], 0
    saved, attempt_id = {}, None
    def handler(request):
        nonlocal step
        payload = json.loads(request.content)
        requests.append(payload)
        assert request.url.path == "/v1/chat/completions"
        tool_names = {t["function"]["name"] for t in payload["tools"]}
        assert "propose_scene" in tool_names and "execute" not in tool_names and "task" not in tool_names
        replies = [json.loads(m["content"]) for m in payload["messages"] if m["role"] == "tool"]
        step += 1
        if step == 1:
            return sse(name="read_scene", call_id="read-1")
        if step == 2:
            assert replies[-1]["draft_version"] == 1
            return sse(name="propose_scene", arguments=dict(scene=smoke_scene(), explanation="CPU smoke scene verification"),
                       call_id="propose-1")
        if step == 3:
            assert replies[-1]["status"] == "pending_review"
            return sse(text="Scene proposal is ready for review.")
        if step == 4:
            return sse(name="read_scene", call_id="read-2")
        if step == 5:
            assert replies[-1]["draft_version"] == 2
            return sse(name="save_experiment", arguments=dict(name="Agent Real CPU Experiment"), call_id="save-1")
        if step == 6:
            saved.update(replies[-1])
            return sse(name="start_experiment", arguments=dict(record_id=saved["record_id"]), call_id="start-1")
        if step == 7:
            assert replies[-1]["attempts"][0]["revision_id"] == saved["revision_id"]
            return sse(text="Experiment queued in the serial scheduler.")
        if step == 8:
            return sse(name="read_log", arguments=dict(record_id=saved["record_id"], attempt_id=attempt_id,
                       query="WORKBENCH_CASE_DONE"), call_id="log-1")
        if step == 9:
            assert replies[-1]["attempt_id"] == attempt_id
            assert "WORKBENCH_CASE_DONE 1/1" in replies[-1]["lines"][0]["text"]
            return sse(name="read_result_summary", arguments=dict(record_id=saved["record_id"],
                       attempt_id=attempt_id, sample_indices=[10, 100]), call_id="result-1")
        if step == 10:
            assert replies[-1]["synthetic"] is False and replies[-1]["traces"] == 1
            assert abs(replies[-1]["peaks"][0]["value"]) > 0
            return sse(text=f"attempt_id={attempt_id}: log confirms 1/1 trace completed and measured Ez data read.")
        assert step == 11
        assert any(m["role"] == "assistant" and "measured Ez" in (m.get("content") or "")
                   for m in payload["messages"])
        return sse(text="Conversation and tool evidence restored.")

    connection = dict(id="mock", name="Protocol Test", model="mock-gpr", base_url="http://mock.local/v1")
    async def turn(prompt, runtime=None):
        services.chats.append(conversation, "user", prompt)
        events = [event async for event in (runtime or DeepAgentRuntime(services, state)).stream(
            connection, "protocol-test-key", services.chats.messages(conversation), {}, conversation,
            transport=httpx.MockTransport(handler))]
        text = "".join(e["text"] for e in events if e["kind"] == "token")
        services.chats.append(conversation, "assistant", text)
        return events, text
    try:
        _, text = asyncio.run(turn("Create a small CPU test scene"))
        assert text == "Scene proposal is ready for review."
        proposal = services.agent_audit.proposals(conversation)[0]
        assert state.version == 1
        apply(state, services.agent_audit, proposal["id"])
        _, text = asyncio.run(turn("Applied; stage and run this scene"))
        assert "queued" in text
        attempt = services.scheduler.attempts(saved["record_id"])[0]
        attempt_id = attempt["id"]
        deadline = time.monotonic() + 35
        while services.scheduler.get(attempt_id)["status"] in ACTIVE and time.monotonic() < deadline:
            time.sleep(.05)
        done = services.scheduler.get(attempt_id)
        assert done["status"] == "completed", services.scheduler.logs(attempt_id)
        state.set_value("display_name", "Subsequent Draft Edits Do Not Mutate Frozen Revision")
        _, text = asyncio.run(turn("Analyze the solver log and HDF5 output"))
        assert attempt_id in text
        reopened = WorkbenchServices(tmp_path)
        _, text = asyncio.run(turn("Restore conversation", DeepAgentRuntime(reopened, state)))
        assert "restored" in text
        evidence = reopened.agent_audit.tools(conversation)
        assert all(row["status"] == "complete" for row in evidence)
        result = next(row["result"] for row in evidence if row["name"] == "read_result_summary")
        assert result["revision_id"] == saved["revision_id"]
        assert result["samples"] == 425 and np.isfinite(result["peaks"][0]["value"])
        assert (Path(done["artifact_path"]) / "model.in").exists()
        domain = AgentTools(services, state, conversation, "channel-test", services.agent_config.load())
        wrong_channel = asyncio.run(domain.read_result_summary(saved["record_id"], attempt_id, "rx/Ez"))
        assert wrong_channel["error"] and "rx1/Ez" in wrong_channel["available_channels"]
        assert wrong_channel["requested_channel"] == "rx/Ez"
        assert wrong_channel["attempt_id"] == attempt_id and wrong_channel["revision_id"] == saved["revision_id"]
        for file in tmp_path.glob("*.sqlite3"):
            assert b"protocol-test-key" not in file.read_bytes()
        assert len(requests) == 11
    finally:
        services.scheduler.close()


def test_deep_agent_cancel_archives_partial_and_next_turn_is_usable(tmp_path):
    services, state = WorkbenchServices(tmp_path), WorkbenchState()
    conversation = services.chats.create("Stop Turn")
    ready = None
    connection = dict(id="mock", name="Mock", model="mock-cancel", base_url="http://mock.local/v1")
    async def run():
        nonlocal ready
        ready = asyncio.Event()
        events = []
        async def collect():
            async with aclosing(DeepAgentRuntime(services, state).stream(
                    connection, "", [{"role": "user", "text": "Explain"}], {}, conversation,
                    transport=httpx.MockTransport(lambda r: sse(text="Partial reply")))) as stream:
                async for event in stream:
                    events.append(event)
                    if event["kind"] == "token":
                        ready.set()
                        await asyncio.Event().wait()
        task = asyncio.create_task(collect())
        await ready.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        following = [event async for event in DeepAgentRuntime(services, state).stream(
            connection, "", [{"role": "user", "text": "Continue"}], {}, conversation,
            transport=httpx.MockTransport(lambda r: sse(text="Next turn succeeded")))]
        assert any(e.get("text") == "Next turn succeeded" for e in following)
    asyncio.run(run())
    with services.agent_audit.connection() as conn:
        assert [r[0] for r in conn.execute("SELECT status FROM agent_runs ORDER BY created_at")] == ["cancelled", "complete"]
