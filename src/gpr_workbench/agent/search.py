"""Provider-specific web search behind one Agent tool."""

import re
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import urlsplit

import httpx

from .providers import MODEL_PRESETS


@dataclass(frozen=True)
class SearchProvider:
    label: str
    endpoint: str = ""
    model_provider: str = ""
    model: str = ""


PROVIDERS = {
    "deepseek": SearchProvider("DeepSeek Search", "https://api.deepseek.com/v1/tools/search", "DeepSeek"),
    "zhipu": SearchProvider("Zhipu Web Search", "https://open.bigmodel.cn/api/paas/v4/web_search", "Zhipu GLM"),
    "zai": SearchProvider("Z.ai Web Search", "https://api.z.ai/api/paas/v4/web_search", "Z.ai Global"),
    "qwen": SearchProvider("Alibaba Bailian Search", "https://dashscope.aliyuncs.com/compatible-mode/v1/responses",
                           "Alibaba Bailian / Qwen", "qwen4-max"),
    "openai": SearchProvider("OpenAI Web Search", "https://api.openai.com/v1/responses", "OpenAI", "gpt-4.1-mini"),
    "anthropic": SearchProvider("Claude Web Search", "https://api.anthropic.com/v1/messages", "Anthropic / Claude", "claude-sonnet-4-6"),
    "gemini": SearchProvider("Google Search (Gemini)", model_provider="Google Gemini", model="gemini-2.5-flash"),
    "xai": SearchProvider("xAI Web Search", "https://api.x.ai/v1/responses", "xAI / Grok", "grok-4.7"),
    "tavily": SearchProvider("Tavily", "https://api.tavily.com/search"),
    "brave": SearchProvider("Brave Search", "https://api.search.brave.com/res/v1/web/search"),
    "exa": SearchProvider("Exa", "https://api.exa.ai/search"),
    "perplexity": SearchProvider("Perplexity Search", "https://api.perplexity.ai/search"),
    "serper": SearchProvider("Serper", "https://google.serper.dev/search"),
    "searxng": SearchProvider("SearXNG"),
    "custom": SearchProvider("Custom Search API"),
}
CUSTOM_ENDPOINTS = {"searxng", "custom"}
SEARCH_MODES = {"off": "Disabled", "follow": "Follow Active Model Provider",
                **{key: provider.label for key, provider in PROVIDERS.items()}}


def validate_endpoint(address):
    try:
        parsed = urlsplit(address)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Enter a valid HTTP(S) search endpoint URL.") from exc
    if (parsed.scheme not in {"https", "http"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment or port == 0
            or any(char.isspace() or ord(char) < 32 for char in address) or "\\" in address):
        raise ValueError("Enter a clean search endpoint URL without credentials, query parameters, or fragments.")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Search endpoints must use HTTPS (HTTP is allowed for localhost only).")
    return address


def credential_slot(provider, endpoint=""):
    if provider not in PROVIDERS:
        raise ValueError("Unknown web search provider.")
    if provider in CUSTOM_ENDPOINTS:
        digest = sha256(validate_endpoint(endpoint).encode()).hexdigest()
        return f"search:{provider}:{digest}"
    # Retain the existing Tavily vault entry.
    return "tavily" if provider == "tavily" else f"search:{provider}"


def resolve_search(config, connection, model_key):
    """Return (provider, reusable key or None, search model). None means disabled."""
    if not config.web_enabled or config.web_provider == "off":
        return None
    if config.web_provider != "follow":
        provider = config.web_provider
        return provider, None, config.web_model or PROVIDERS[provider].model
    if not connection or not model_key:
        return None
    name = connection.get("provider")
    address = str(connection.get("base_url", "")).rstrip("/")
    for key, provider in PROVIDERS.items():
        if not provider.model_provider or name != provider.model_provider:
            continue
        official = {MODEL_PRESETS[name][0]}
        if key == "deepseek":
            official.add("https://api.deepseek.com/v1")
        if address in official:
            return key, model_key, connection.get("model") if provider.model else ""
    return None


def _rows(payload, key):
    value = payload.get(key, []) if isinstance(payload, dict) else []
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def _response_sources(payload):
    for output in _rows(payload, "output"):
        if output.get("type") == "message":
            for block in _rows(output, "content"):
                for row in _rows(block, "annotations"):
                    if row.get("type") == "url_citation":
                        yield row
        elif output.get("type") == "web_search_call" and isinstance(output.get("action"), dict):
            yield from _rows(output["action"], "sources")


def _claude_sources(payload):
    for block in _rows(payload, "content"):
        if block.get("type") == "web_search_tool_result":
            if isinstance(block.get("content"), dict):
                raise ValueError("Claude web search failed; check search permissions or quota.")
            yield from _rows(block, "content")
        elif block.get("type") == "text":
            for row in _rows(block, "citations"):
                if row.get("type") == "web_search_result_location":
                    yield {**row, "content": row.get("cited_text")}


def _gemini_sources(payload):
    for candidate in _rows(payload, "candidates"):
        meta = candidate.get("groundingMetadata")
        if not isinstance(meta, dict):
            continue
        snippets = {}
        for support in _rows(meta, "groundingSupports"):
            segment = support.get("segment") or {}
            for index in support.get("groundingChunkIndices") or []:
                if isinstance(index, int) and isinstance(segment, dict) and isinstance(segment.get("text"), str):
                    snippets.setdefault(index, []).append(segment["text"])
        chunks = meta.get("groundingChunks") or []
        for index, chunk in enumerate(chunks):
            web = chunk.get("web") if isinstance(chunk, dict) else None
            if isinstance(web, dict):
                yield dict(url=web.get("uri"), title=web.get("title"), content=" ".join(snippets.get(index, [])))


def _normalize(rows):
    result = {}
    for row in rows:
        url = row.get("url") or row.get("link")
        if not isinstance(url, str):
            continue
        try:
            parsed = urlsplit(url)
        except ValueError:
            continue
        if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username is not None:
            continue
        title = row.get("title")
        highlights = row.get("highlights")
        highlight = " ".join(s for s in highlights if isinstance(s, str)) if isinstance(highlights, list) else ""
        snippets = (row.get("content"), row.get("summary"), row.get("snippet"), row.get("description"), highlight)
        content = next((s for s in snippets if isinstance(s, str) and s.strip()), "")
        if url not in result:
            result[url] = dict(title=title[:300] if isinstance(title, str) and title else parsed.hostname,
                               url=url, content=content[:1600])
        elif content and not result[url]["content"]:
            result[url]["content"] = content[:1600]
    return list(result.values())[:5]


async def search_web(provider, query, key, *, model="", endpoint="", transport=None):
    service = PROVIDERS[provider]
    if not key and provider not in CUSTOM_ENDPOINTS:
        raise ValueError(f"Configure an API key for {service.label} in Settings.")
    address = validate_endpoint(endpoint) if provider in CUSTOM_ENDPOINTS else service.endpoint
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    method, options, result_key = "POST", {"json": {"query": query}}, "results"
    decode = None
    if provider == "deepseek":
        options["json"] = dict(query=query[:128], count=5, need_content=False)
    elif provider in {"zhipu", "zai"}:
        options["json"] = dict(search_query=query[:70], search_engine="search_std", search_intent=False, count=5)
        result_key = "search_result"
    elif provider == "tavily":
        options["json"].update(max_results=5, include_raw_content=False)
    elif provider == "brave":
        headers = {"X-Subscription-Token": key, "Accept": "application/json"}
        method, options = "GET", {"params": {"q": query, "count": 5}}
        decode = lambda payload: _rows(payload.get("web") or {}, "results")
    elif provider == "exa":
        headers = {"x-api-key": key}
        options["json"].update(numResults=5, contents={"highlights": True})
    elif provider == "perplexity":
        options["json"].update(max_results=5)
    elif provider == "serper":
        headers = {"X-API-KEY": key}
        options["json"] = {"q": query, "num": 5}
        result_key = "organic"
    elif provider == "searxng":
        method, options = "GET", {"params": {"q": query, "format": "json"}}
    elif provider == "custom":
        options["json"].update(max_results=5)
    elif provider in {"openai", "xai", "qwen"}:
        options["json"] = dict(model=model, input=[{"role": "user", "content": f"Search the web for: {query}"}],
                               tools=[{"type": "web_search"}])
        if provider == "openai":
            options["json"].update(include=["web_search_call.action.sources"], store=False, tool_choice="required")
        elif provider == "qwen":
            options["json"].update(include=["web_search_call.action.sources"])
        decode = _response_sources
    elif provider == "anthropic":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        options["json"] = dict(model=model, max_tokens=768,
                              messages=[{"role": "user", "content": f"Search the web for: {query}"}],
                              tools=[{"type": "web_search_20250305", "name": "web_search", "max_uses": 1}])
        decode = _claude_sources
    elif provider == "gemini":
        model_id = model.removeprefix("models/")
        if not re.fullmatch(r"[a-zA-Z0-9._-]+", model_id):
            raise ValueError("Enter a valid Gemini search model ID.")
        address = f"https://generativelanguage.googleapis.com/v1beta/models/{model_id}:generateContent"
        headers = {"x-goog-api-key": key}
        options["json"] = dict(contents=[{"parts": [{"text": f"Use Google Search to find sources for: {query}"}]}],
                               tools=[{"google_search": {}}])
        decode = _gemini_sources
    async with httpx.AsyncClient(timeout=45, follow_redirects=False, transport=transport) as client:
        response = await client.request(method, address, headers=headers, **options)
    if not response.is_success:
        raise ValueError(f"{service.label} returned HTTP {response.status_code}; check credentials, search permissions, or quota.")
    try:
        payload = response.json()
    except ValueError:
        raise ValueError(f"{service.label} did not return valid JSON.") from None
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError(f"{service.label} returned an error response; check search permissions or quota.")
    return _normalize(decode(payload) if decode else _rows(payload, result_key))
