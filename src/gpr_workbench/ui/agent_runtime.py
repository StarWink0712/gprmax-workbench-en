"""OpenAI-compatible chat transport. Solver/tool execution is a separate adapter."""

import json

import httpx


SYSTEM = (
    "You are a Ground-Penetrating Radar (GPR) and FDTD research assistant. Respond clearly and concisely in English. "
    "The attached scene is a read-only snapshot of the current draft; you cannot directly mutate parameters or execute solver runs without explicit tools. "
    "Cite exact field paths for validation findings. Distinguish constitutive provenance, modeling assumptions, and physical inference. "
    "When solver logs or HDF5 outputs are absent, state that no empirical data is available instead of fabricating numbers. "
    "Logs in execution belong strictly to the specified record_id, attempt_id, and revision_id; cite attempt_id and verbatim log lines as evidence."
)


async def stream_reply(connection, api_key, messages, context, *, transport=None):
    payload = {
        "model": connection["model"], "stream": True,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "system", "content": "Current experiment context:\n" + json.dumps(context, ensure_ascii=False)}]
                    + [{"role": item["role"], "content": item["text"]} for item in messages
                       if item.get("status", "complete") == "complete"],
    }
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    timeout = httpx.Timeout(120, connect=15)
    async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
        async with client.stream("POST", connection["base_url"] + "/chat/completions",
                                 json=payload, headers=headers) as response:
            if response.is_error:
                await response.aread()
                # Do not reflect provider response bodies which may contain credentials.
                raise ValueError(f"Model endpoint returned HTTP {response.status_code}; verify model ID, base URL, and API key.")
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]":
                    return
                if not raw:
                    continue
                item = json.loads(raw)
                if item.get("error"):
                    raise ValueError("Model endpoint returned an error; verify provider configuration and retry.")
                choices = item.get("choices") or []
                if not choices:
                    continue
                content = (choices[0].get("delta") or {}).get("content")
                if isinstance(content, str) and content:
                    yield content
