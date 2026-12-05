import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from gpr_workbench.ui.agent_runtime import stream_reply
from gpr_workbench.ui.agent_store import AgentStore
from gpr_workbench.ui.model_connections import ModelConnections
from gpr_workbench.ui.services import WorkbenchServices


@pytest.fixture
def vault(monkeypatch):
    values = {}
    monkeypatch.setattr("keyring.set_password", lambda s, i, k: values.__setitem__((s, i), k))
    monkeypatch.setattr("keyring.get_password", lambda s, i: values.get((s, i)))
    monkeypatch.setattr("keyring.delete_password", lambda s, i: values.pop((s, i)))
    return values


def test_model_reopen_and_secrets_never_enter_configuration(tmp_path, vault):
    registry = ModelConnections(tmp_path)
    row = registry.save(name="DeepSeek", provider="DeepSeek", model="deepseek-chat",
                        base_url="https://api.deepseek.com/", api_key="test-secret")
    reopened = ModelConnections(tmp_path)
    assert reopened.secret(row["id"]) == "test-secret"
    assert "test-secret" not in registry.path.read_text()
    assert reopened.all(enabled_only=True)[0]["base_url"] == "https://api.deepseek.com"
    registry.save(**{k: v for k, v in row.items() if k != "id"},
                  identifier=row["id"], api_key="session-secret", remember_key=False)
    assert registry.secret(row["id"]) == "session-secret"
    assert reopened.secret(row["id"]) == ""
    assert not vault


def test_invalid_model_url_and_disabled_model(tmp_path, vault):
    registry = ModelConnections(tmp_path)
    with pytest.raises(ValueError):
        registry.save(name="x", provider="Custom Endpoint", model="x", base_url="file:///tmp/model")
    registry.save(name="x", provider="Custom Endpoint", model="x", base_url="http://localhost:9000", enabled=False)
    assert registry.all(enabled_only=True) == []


def test_model_key_is_not_retained_when_edit_changes_service(tmp_path, vault):
    registry = ModelConnections(tmp_path)
    row = registry.save(name="GLM", provider="Zhipu GLM", model="glm-4.7",
                        base_url="https://open.bigmodel.cn/api/paas/v4", api_key="original-key")
    with pytest.raises(ValueError, match="re-enter"):
        registry.save(name=row["name"], provider=row["provider"], model=row["model"], identifier=row["id"],
                      base_url="https://gateway.example.com/v1")
    assert registry.get(row["id"]) == row
    assert registry.secret(row["id"]) == "original-key"


def test_conversation_reopen_isolated_and_cancelled_status_preserved(tmp_path):
    store = AgentStore(tmp_path / "workbench.sqlite3")
    first, second = store.create("Buried Pipe Analysis", "model-one"), store.create("Another Experiment")
    store.append(first, "user", "Explain the scene", "You")
    store.append(first, "assistant", "Partial reply", "DeepSeek", "cancelled")
    store.update(first, title="Pipe Parameter Check", model_id="model-two")
    reopened = AgentStore(store.database)
    assert reopened.messages(second) == []
    assert reopened.messages(first)[1]["status"] == "cancelled"
    assert reopened.list("Parameter")[0]["model_id"] == "model-two"


def test_preferences_merge_preserves_layout_and_model(tmp_path):
    services = WorkbenchServices(tmp_path)
    services.save_preferences({"layout": {"object-width": 220}, "selected_model": "one"})
    services.save_preferences({"theme": "dark"})
    assert services.preferences() == {
        "layout": {"object-width": 220}, "selected_model": "one", "theme": "dark"}


def test_transport_selects_model_context_and_parses_stream_without_partial_history():
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(200, text=(
            'data: {"choices":[]}\n\n'
            'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"Scene "}}]}\n\n'
            'data: {"choices":[{"delta":{"content":"checked"}}]}\n\n'
            'data: [DONE]\n\n'), headers={"Content-Type": "text/event-stream"})
    async def run():
        return "".join([chunk async for chunk in stream_reply(
            {"base_url": "http://local.test/v1", "model": "configured-model"}, "secret",
            [{"role": "user", "text": "Explain"}, {"role": "assistant", "text": "partial", "status": "cancelled"}],
            {"draft_version": 7}, transport=httpx.MockTransport(handler))])
    assert asyncio.run(run()) == "Scene checked"
    request = requests[0]
    assert request.url.path == "/v1/chat/completions"
    payload = json.loads(request.content)
    assert payload["model"] == "configured-model"
    assert "draft_version" in payload["messages"][1]["content"]
    assert len(payload["messages"]) == 3
    assert request.headers["Authorization"] == "Bearer secret"


def test_http_error_does_not_reflect_provider_body_or_secret():
    async def run():
        async for _ in stream_reply({"base_url": "http://local.test", "model": "x"}, "",
                                    [], {}, transport=httpx.MockTransport(
                                        lambda r: httpx.Response(401, text="provider-secret"))):
            pass
    with pytest.raises(ValueError, match="HTTP 401") as error:
        asyncio.run(run())
    assert "provider-secret" not in str(error.value)


def test_cancelled_request_archives_partial_reply_in_original_conversation(tmp_path, monkeypatch):
    from gpr_workbench.ui.chat import ChatController
    services = WorkbenchServices(tmp_path)
    first, second = services.chats.create("First Run"), services.chats.create("Second Run")
    state = SimpleNamespace(conversation_id=first, messages=[])
    controller = ChatController(SimpleNamespace(services=services, state=state))
    controller.reply = {"text": ""}

    async def run():
        started = asyncio.Event()
        async def streaming(*args):
            yield {"kind": "token", "text": "Partial output"}
            started.set()
            await asyncio.Event().wait()
        monkeypatch.setattr("gpr_workbench.ui.chat.DeepAgentRuntime.stream", streaming)
        controller.task = asyncio.create_task(controller.run(
            {"name": "Selected Model"}, "", [], {}, first))
        await started.wait()
        state.conversation_id = second
        task = controller.task
        controller.stop()
        await task
    asyncio.run(run())
    assert services.chats.messages(second) == []
    message = services.chats.messages(first)[0]
    assert message["text"] == "Partial output" and message["status"] == "cancelled"
    assert controller.reply is None and not controller.busy


def test_conversation_rename_and_cascade_deletion_clear_audit(tmp_path):
    services = WorkbenchServices(tmp_path)
    conv_id = services.chats.create("Initial Conversation Title")
    services.chats.append(conv_id, "user", "Explain the scene", "You")
    run_id = services.agent_audit.start(conv_id, None)
    services.agent_audit.tool_start("evt1", run_id, "read_scene", {})
    services.agent_audit.tool_end("evt1", {"ok": True})
    services.agent_audit.finish(run_id, "complete")
    services.chats.update(conv_id, title="Renamed Conversation")
    assert services.chats.get(conv_id)["title"] == "Renamed Conversation"
    assert len(services.agent_audit.tools(conv_id)) == 1
    assert services.delete_conversation(conv_id)
    assert services.chats.get(conv_id) is None
    assert services.agent_audit.tools(conv_id) == []
