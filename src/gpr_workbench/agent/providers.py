"""Model connection presets for OpenAI-compatible Chat Completions."""

# (base URL, example model); region endpoints and model names remain editable.
MODEL_GROUPS = {
    "Global": {
        "OpenAI": ("https://api.openai.com/v1", "gpt-4.1"),
        "Anthropic / Claude": ("https://api.anthropic.com/v1", "claude-sonnet-4-6"),
        "Google Gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash"),
        "xAI / Grok": ("https://api.x.ai/v1", "grok-4.7"),
        "DeepSeek": ("https://api.deepseek.com", "deepseek-flash"),
        "Mistral AI": ("https://api.mistral.ai/v1", "mistral-small-latest"),
        "Cohere": ("https://api.cohere.ai/compatibility/v1", ""),
        "Groq": ("https://api.groq.com/openai/v1", ""),
        "Together AI": ("https://api.together.xyz/v1", ""),
        "Fireworks AI": ("https://api.fireworks.ai/inference/v1", ""),
        "OpenRouter": ("https://openrouter.ai/api/v1", ""),
        "Hugging Face": ("https://router.huggingface.co/v1", ""),
        "NVIDIA NIM": ("https://integrate.api.nvidia.com/v1", ""),
        "Cerebras": ("https://api.cerebras.ai/v1", ""),
        "Z.ai Global": ("https://api.z.ai/api/paas/v4", "glm-4.7"),
        "Azure OpenAI": ("", ""),
    },
    "CN": {
        "Zhipu GLM": ("https://open.bigmodel.cn/api/paas/v4", "glm-4.7"),
        "Alibaba Bailian / Qwen": ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"),
        "Moonshot / Kimi": ("https://api.moonshot.cn/v1", "kimi-k2.6"),
        "MiniMax": ("https://api.minimaxi.com/v1", "MiniMax-M2.5"),
        "Volcengine Ark / Doubao": ("https://ark.cn-beijing.volces.com/api/v3", ""),
        "Baidu Qianfan / ERNIE": ("https://qianfan.baidubce.com/v2", "ernie-4.5-turbo-128k"),
        "Tencent Hunyuan": ("https://api.hunyuan.cloud.tencent.com/v1", "hunyuan-turbos-latest"),
        "Tencent Cloud LKEAP": ("https://api.lkeap.cloud.tencent.com/v1", ""),
        "SiliconFlow": ("https://api.siliconflow.cn/v1", "Qwen/Qwen3-32B"),
        "StepFun": ("https://api.stepfun.com/v1", ""),
        "iFLYTEK Spark": ("https://spark-api-open.xf-yun.com/v1", ""),
        "SenseNova": ("https://api.sensenova.cn/compatible-mode/v2", "SenseChat-5"),
        "Infini-AI": ("https://cloud.infini-ai.com/maas/v1", ""),
    },
    "Local / Custom": {
        "Ollama": ("http://localhost:11434/v1", ""),
        "LM Studio": ("http://localhost:1234/v1", ""),
        "vLLM": ("http://localhost:8000/v1", ""),
        "Custom Endpoint": ("", ""),
    },
}

MODEL_PRESETS = {name: preset for group in MODEL_GROUPS.values() for name, preset in group.items()}
MODEL_OPTIONS = {name: f"{name} · {region}" for region, group in MODEL_GROUPS.items() for name in group}


def chat_options(connection):
    """Keep tool turns compatible with providers that otherwise require reasoning replay."""
    provider, model = connection.get("provider"), connection.get("model", "")
    address = connection.get("base_url", "").rstrip("/")
    if (provider == "Moonshot / Kimi" and address == MODEL_PRESETS[provider][0]
            and model in {"kimi-k2.5", "kimi-k2.6"}):
        return {"extra_body": {"thinking": {"type": "disabled"}}}
    if (provider == "DeepSeek" and address in {"https://api.deepseek.com", "https://api.deepseek.com/v1"}
            and (model == "deepseek-flash" or model.startswith("deepseek-v4-"))):
        return {"extra_body": {"thinking": {"type": "disabled"}}}
    return {}
