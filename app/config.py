"""Runtime configuration.

All settings come from environment variables so the same code runs against
DeepSeek / DashScope / Moonshot / Zhipu / OpenAI-compatible endpoints, or
offline in local demo mode.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("NOVELBUDDY_DATA_DIR", ROOT / "data"))
DB_PATH = Path(os.environ.get("NOVELBUDDY_DB", DATA_DIR / "novelbuddy.sqlite3"))
STATIC_DIR = ROOT / "static"
SKILLS_DIR = Path(os.environ.get("NOVELBUDDY_SKILLS_DIR", ROOT / "skills"))

APP_NAME = "NovelBuddy"
APP_TAGLINE = "网文灵感引擎"


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    base_url: str
    default_model: str
    env_key: str
    embed_model: str | None = None


PROVIDERS: dict[str, Provider] = {
    "openai": Provider(
        "openai", "OpenAI", "https://api.openai.com/v1", "gpt-4o-mini",
        "OPENAI_API_KEY", "text-embedding-3-small",
    ),
    "deepseek": Provider(
        "deepseek", "DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat",
        "DEEPSEEK_API_KEY",
    ),
    "dashscope": Provider(
        "dashscope", "通义千问", "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "qwen-plus", "DASHSCOPE_API_KEY", "text-embedding-v3",
    ),
    "moonshot": Provider(
        "moonshot", "Kimi", "https://api.moonshot.cn/v1", "moonshot-v1-32k",
        "MOONSHOT_API_KEY",
    ),
    "zhipu": Provider(
        "zhipu", "智谱 GLM", "https://open.bigmodel.cn/api/paas/v4", "glm-4-plus",
        "ZHIPUAI_API_KEY", "embedding-3",
    ),
    "siliconflow": Provider(
        "siliconflow", "SiliconFlow", "https://api.siliconflow.cn/v1",
        "deepseek-ai/DeepSeek-V3", "SILICONFLOW_API_KEY", "BAAI/bge-m3",
    ),
    "ollama": Provider(
        "ollama", "Ollama 本地", "http://localhost:11434/v1", "qwen2.5:7b",
        "OLLAMA_API_KEY",
    ),
}


ENV_FILES: list[str] = []

logger = logging.getLogger("novelbuddy")


def _has_llm_credentials() -> bool:
    if os.environ.get("NOVELBUDDY_API_KEY"):
        return True
    return any(os.environ.get(provider.env_key) for provider in PROVIDERS.values())


def load_env_files() -> list[str]:
    """Load .env, then .env.example only if .env supplied no credentials.

    Values already present in the real environment always win.
    """
    loaded: list[str] = []
    env_path = ROOT / ".env"
    if env_path.is_file():
        load_dotenv(env_path, override=False)
        loaded.append(".env")

    example_path = ROOT / ".env.example"
    if example_path.is_file() and not _has_llm_credentials():
        load_dotenv(example_path, override=False)
        loaded.append(".env.example")
        logger.warning(
            "模型配置从 .env.example 读取。该文件通常用于提交模板，"
            "建议把配置移到 .env，并清空 .env.example 中的密钥。",
        )

    ENV_FILES[:] = loaded
    return loaded


@dataclass(frozen=True)
class LLMSettings:
    provider: str
    label: str
    api_key: str
    base_url: str
    model: str
    embed_model: str
    embed_base_url: str
    embed_api_key: str
    temperature: float

    @property
    def enabled(self) -> bool:
        return self.provider != "mock" and bool(self.api_key) and bool(self.model)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _provider_from_base(base_url: str) -> Provider | None:
    host = (base_url or "").split("//")[-1].split("/")[0].lower()
    if not host:
        return None
    for provider in PROVIDERS.values():
        preset_host = provider.base_url.split("//")[-1].split("/")[0].lower()
        if preset_host and preset_host == host:
            return provider
    return None


def resolve_llm() -> LLMSettings:
    """Pick a provider the user has actually configured.

    Explicit NOVELBUDDY_* variables win. Otherwise the first well-known
    provider key found in the environment is used. With nothing configured
    the product still works: extraction falls back to the rule engine and
    chat falls back to the local demo engine.
    """
    forced = _env("NOVELBUDDY_PROVIDER").lower()
    base = _env("NOVELBUDDY_BASE_URL")
    key = _env("NOVELBUDDY_API_KEY")
    model = _env("NOVELBUDDY_MODEL")
    embed_model = _env("NOVELBUDDY_EMBED_MODEL")

    if forced == "mock":
        return LLMSettings("mock", "本地演示引擎", "", "", "", "", "", "", 0.7)

    temperature = float(_env("NOVELBUDDY_TEMPERATURE", "0.7") or 0.7)

    if key:
        preset = PROVIDERS.get(forced) if forced in PROVIDERS else _provider_from_base(base)
        if preset:
            return LLMSettings(
                provider=preset.key,
                label=preset.label,
                api_key=key,
                base_url=base or preset.base_url,
                model=model or preset.default_model,
                embed_model=embed_model or (preset.embed_model or ""),
                embed_base_url=base or preset.base_url,
                embed_api_key=key,
                temperature=temperature,
            )
        return LLMSettings(
            provider="custom",
            label="自定义模型",
            api_key=key,
            base_url=base or "https://api.openai.com/v1",
            model=model or "gpt-4o-mini",
            embed_model=embed_model,
            embed_base_url=base or "https://api.openai.com/v1",
            embed_api_key=key,
            temperature=temperature,
        )

    for pkey in list(PROVIDERS):
        preset = PROVIDERS[pkey]
        candidate_key = _env(preset.env_key)
        if not candidate_key:
            continue
        return LLMSettings(
            provider=pkey,
            label=preset.label,
            api_key=candidate_key,
            base_url=base or preset.base_url,
            model=model or preset.default_model,
            embed_model=embed_model or (preset.embed_model or ""),
            embed_base_url=base or preset.base_url,
            embed_api_key=candidate_key,
            temperature=temperature,
        )

    return LLMSettings("mock", "本地演示引擎", "", "", "", "", "", "", temperature)


ENV_FILES = load_env_files()


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
