'本地模型 Provider 配置档（Ollama 等，预留位）。'
from __future__ import annotations
from . import ProviderProfile, env_value
OLLAMA = "ollama"
def profiles() -> list[ProviderProfile]:
    return [
        ProviderProfile(
            name=OLLAMA,
            label="Ollama 本地模型",
            base_url=env_value("JZO_OLLAMA_BASE_URL"),
            api_key=env_value("JZO_OLLAMA_API_KEY"),
            model=env_value("JZO_OLLAMA_MODEL"),
            env_prefix="JZO_OLLAMA_",
        ),
    ]
