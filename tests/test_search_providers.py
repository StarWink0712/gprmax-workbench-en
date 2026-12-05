import asyncio
import json

import httpx
import pytest

from gpr_workbench.agent.config import AgentConfig, AgentPreferences
from gpr_workbench.agent.providers import MODEL_PRESETS
from gpr_workbench.agent.search import PROVIDERS, resolve_search, search_web
from gpr_workbench.agent.tools import AgentTools


URL = "https://example.org/gpr"
HIT = {"title": "GPR", "url": URL, "content": "Source excerpt"}
ANNOTATION = {"output": [{"type": "message", "content": [
    {"annotations": [{"type": "url_citation", **HIT}]}]}]}


@pytest.mark.parametrize("provider,host,path,method,header,payload", [
    ("deepseek", "api.deepseek.com", "/v1/tools/search", "POST", "authorization",
     {"results": [{"title": "GPR", "url": URL, "summary": HIT["content"], "content": ""}]}),
    ("zhipu", "open.bigmodel.cn", "/api/paas/v4/web_search", "POST", "authorization",
     {"search_result": [{"title": "GPR", "link": URL, "content": HIT["content"]}]}),
    ("zai", "api.z.ai", "/api/paas/v4/web_search", "POST", "authorization",
     {"search_result": [HIT]}),
    ("qwen", "dashscope.aliyuncs.com", "/compatible-mode/v1/responses", "POST", "authorization",
     ANNOTATION),
    ("openai", "api.openai.com", "/v1/responses", "POST", "authorization", ANNOTATION),
    ("xai", "api.x.ai", "/v1/responses", "POST", "authorization", ANNOTATION),
    ("anthropic", "api.anthropic.com", "/v1/messages", "POST", "x-api-key",
     {"content": [{"type": "web_search_tool_result", "content": [{"type": "web_search_result", **HIT}]}]}),
    ("gemini", "generativelanguage.googleapis.com", "/v1beta/models/gemini-2.5-flash:generateContent",
     "POST", "x-goog-api-key", {"candidates": [{"groundingMetadata": {
         "groundingChunks": [{"web": {"title": "GPR", "uri": URL}}],
         "groundingSupports": [{"groundingChunkIndices": [0], "segment": {"text": HIT["content"]}}]}}]}),
    ("tavily", "api.tavily.com", "/search", "POST", "authorization", {"results": [HIT]}),
    ("brave", "api.search.brave.com", "/res/v1/web/search", "GET", "x-subscription-token",
     {"web": {"results": [{"title": "GPR", "url": URL, "description": HIT["content"]}]}}),
    ("exa", "api.exa.ai", "/search", "POST", "x-api-key",
     {"results": [{"title": "GPR", "url": URL, "highlights": [HIT["content"]]}]}),
    ("serper", "google.serper.dev", "/search", "POST", "x-api-key",
     {"organic": [{"title": "GPR", "link": URL, "snippet": HIT["content"]}]}),
    ("perplexity", "api.perplexity.ai", "/search", "POST", "authorization",
     {"results": [{"title": "GPR", "url": URL, "snippet": HIT["content"]}]}),
    ("searxng", "localhost", "/search", "GET", "authorization", {"results": [HIT]}),
    ("custom", "localhost", "/search", "POST", "authorization", {"results": [HIT]}),
])
def test_provider_uses_its_own_wire_contract(provider, host, path, method, header, payload):
    def handler(request):
        assert (request.url.host, request.url.path, request.method) == (host, path, method)
        assert request.headers[header] == ("Bearer sample-key" if header == "authorization" else "sample-key")
        assert b"sample-key" not in request.content and "sample-key" not in str(request.url)
        if request.method == "GET":
            assert request.url.params["q"] == "gprMax"
        else:
            assert "gprMax" in request.content.decode()
        return httpx.Response(200, json=payload)
    result = asyncio.run(search_web(provider, "gprMax", "sample-key", model=PROVIDERS[provider].model,
                                    endpoint="http://localhost:8080/search", transport=httpx.MockTransport(handler)))
    assert result == [HIT]


def test_follow_resolves_only_official_model_credentials():
    config = AgentPreferences(web_enabled=True, web_provider="follow")
    official = {"provider": "Zhipu GLM", "base_url": MODEL_PRESETS["Zhipu GLM"][0], "model": "glm-4.7"}
    assert resolve_search(config, official, "glm-key") == ("zhipu", "glm-key", "")
    assert resolve_search(config, {**official, "base_url": "https://proxy.example.com/v1"}, "proxy-key") is None
    assert resolve_search(config, {**official, "provider": "Custom Endpoint"}, "custom-key") is None
    assert resolve_search(config, official, "") is None
    assert resolve_search(AgentPreferences(), official, "glm-key") is None
    assert resolve_search(AgentPreferences(web_enabled=True, web_provider="brave"), official, "glm-key") == (
        "brave", None, "")


def test_existing_tavily_key_is_preserved_and_custom_keys_are_endpoint_bound(tmp_path, monkeypatch):
    config = AgentConfig(tmp_path)
    config.path.write_text(json.dumps({"web_enabled": True}))
    vault = {(config.vault, "tavily"): "old-tavily"}
    monkeypatch.setattr("keyring.get_password", lambda scope, slot: vault.get((scope, slot)))
    monkeypatch.setattr("keyring.set_password", lambda scope, slot, key: vault.__setitem__((scope, slot), key))
    assert resolve_search(config.load(), None, "") == ("tavily", None, "")
    assert config.web_secret("tavily") == "old-tavily"
    home = "https://search.example.com/search"
    config.set_web_secret("custom", "own-key", endpoint=home)
    config.save({"web_provider": "custom", "web_endpoint": home})
    config.save({"recursion_limit": 50})
    assert config.load().web_endpoint == home
    assert config.web_secret("custom", home) == "own-key"
    assert config.web_secret("custom", "https://other.example.com/search") == ""
    assert config.web_secret("brave") == ""
    assert "own-key" not in config.path.read_text()
    with pytest.raises(ValueError, match="HTTPS"):
        config.save({"web_endpoint": "http://search.example.com/search"})


def test_agent_uses_search_credential_selected_by_mode(monkeypatch):
    import types
    calls = []
    async def capture(provider, query, key, **kwargs):
        calls.append((provider, key))
        return [HIT]
    monkeypatch.setattr("gpr_workbench.agent.tools.search_web", capture)
    services = types.SimpleNamespace(agent_config=types.SimpleNamespace(
        web_secret=lambda provider, endpoint: f"{provider}-search-key"))
    official = {"provider": "Zhipu GLM", "base_url": MODEL_PRESETS["Zhipu GLM"][0]}
    for mode in ["off", "follow", "brave"]:
        config = AgentPreferences(web_enabled=mode != "off", web_provider=mode)
        tools = AgentTools(services, None, "case", "run", config, connection=official, model_key="model-key")
        available = {tool.name: tool for tool in tools.build()}
        if mode == "off":
            assert "web_search" not in available
        else:
            assert asyncio.run(available["web_search"].ainvoke({"query": "gprMax"})) == [HIT]
    assert calls == [("zhipu", "model-key"), ("brave", "brave-search-key")]


def test_search_never_follows_redirects_with_credentials():
    requests = []
    def handler(request):
        requests.append(request)
        return httpx.Response(302, headers={"Location": "https://other.example.com/search"})
    with pytest.raises(ValueError, match="HTTP 302"):
        asyncio.run(search_web("tavily", "gprMax", "key", transport=httpx.MockTransport(handler)))
    assert len(requests) == 1
