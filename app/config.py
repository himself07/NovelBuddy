"""Runtime configuration.

All settings come from environment variables so the same code runs against
DeepSeek / DashScope / Moonshot / Zhipu / OpenAI-compatible endpoints, or
offline in local demo mode.
"""

from __future__ import annotations

import json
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
AGENT_ASSETS_DIR = Path(
    os.environ.get("NOVELBUDDY_AGENT_ASSETS_DIR", ROOT / "agent_assets")
)
MODEL_CONFIG_PATH = DATA_DIR / "model_config.json"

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
    "glm": Provider(
        "glm", "智谱 GLM", "https://open.bigmodel.cn/api/paas/v4", "glm-4-plus",
        "GLM_API_KEY", "embedding-3",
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


@dataclass(frozen=True)
class EmbeddingSettings:
    model: str
    base_url: str
    api_key: str
    dim: int | None = None

    @property
    def enabled(self) -> bool:
        return bool(self.model and self.base_url and self.api_key)


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _read_model_overlay() -> dict | None:
    """Settings saved from the admin UI (data/model_config.json), if any."""
    path = Path(MODEL_CONFIG_PATH)
    if not path.is_file():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    return raw if isinstance(raw, dict) and raw else None


def _write_model_overlay(data: dict) -> None:
    path = Path(MODEL_CONFIG_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _overlay_llm_settings(overlay: dict) -> LLMSettings:
    provider = str(overlay.get("provider") or "custom").strip().lower()
    if provider == "mock":
        return LLMSettings("mock", "本地演示引擎", "", "", "", "", "", "", 0.7)
    preset = PROVIDERS.get(provider)
    base_url = str(overlay.get("base_url") or "").strip()
    if not base_url:
        base_url = preset.base_url if preset else "https://api.openai.com/v1"
    if not preset:
        preset = _provider_from_base(base_url)
    api_key = str(overlay.get("api_key") or "").strip()
    if not api_key and preset:
        api_key = _env(preset.env_key) or ""
        if preset.key in ("glm", "zhipu") and not api_key:
            api_key = _env("GLM_API_KEY") or _env("ZHIPUAI_API_KEY") or ""
    if not api_key and provider == "ollama":
        api_key = "ollama"
    model = str(overlay.get("model") or "").strip()
    if not model:
        model = preset.default_model if preset else "gpt-4o-mini"
    embed_model = preset.embed_model if preset else ""
    try:
        temperature = max(0.0, min(2.0, float(overlay.get("temperature", 0.7))))
    except (TypeError, ValueError):
        temperature = 0.7
    label = preset.label if preset else "自定义模型"
    return LLMSettings(
        provider if provider in ("custom", "mock") or preset else "custom",
        label, api_key, base_url, model, embed_model,
        base_url, api_key, temperature,
    )


def _provider_from_base(base_url: str) -> Provider | None:
    host = (base_url or "").split("//")[-1].split("/")[0].lower()
    if not host:
        return None
    for provider in PROVIDERS.values():
        preset_host = provider.base_url.split("//")[-1].split("/")[0].lower()
        if preset_host and preset_host == host:
            return provider
    return None


def _mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "已配置"
    return f"{key[:4]}…{key[-4:]}"


def resolve_llm() -> LLMSettings:
    """Pick a provider the user has actually configured.

    Settings saved from the admin UI live in data/model_config.json and take
    precedence over .env / environment variables. Otherwise explicit
    NOVELBUDDY_* variables win, then the first well-known provider key found
    in the environment. With nothing configured the product still works:
    extraction falls back to the rule engine and chat falls back to the local
    demo engine.
    """
    overlay = _read_model_overlay()
    if overlay:
        return _overlay_llm_settings(overlay)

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


def model_settings_status() -> dict[str, Any]:
    """Safe, masked view of the active agent model configuration."""
    overlay = _read_model_overlay()
    settings = resolve_llm()
    if overlay:
        source = "settings"
    elif settings.provider == "mock":
        source = "mock" if _env("NOVELBUDDY_PROVIDER").lower() == "mock" else "local"
    else:
        source = "env"
    presets = [
        {
            "key": p.key,
            "label": p.label,
            "base_url": p.base_url,
            "default_model": p.default_model,
            "env_key": p.env_key,
            "embed_model": p.embed_model or "",
        }
        for p in PROVIDERS.values()
    ]
    presets.append({
        "key": "custom", "label": "自定义 OpenAI 兼容端点", "base_url": "",
        "default_model": "", "env_key": "NOVELBUDDY_API_KEY", "embed_model": "",
    })
    presets.append({
        "key": "mock", "label": "强制离线（本地演示引擎）", "base_url": "",
        "default_model": "", "env_key": "", "embed_model": "",
    })
    return {
        "enabled": settings.enabled,
        "provider": settings.provider,
        "provider_label": settings.label,
        "model": settings.model if settings.enabled else "",
        "base_url": settings.base_url,
        "temperature": settings.temperature,
        "source": source,
        "config_path": str(MODEL_CONFIG_PATH),
        "has_api_key": bool(settings.api_key),
        "api_key_hint": _mask_key(settings.api_key),
        "env_files": list(ENV_FILES),
        "presets": presets,
    }


def save_model_settings(data: dict[str, Any]) -> dict[str, Any]:
    """Persist admin model settings and apply them immediately."""
    provider = str(data.get("provider") or "custom").strip().lower()
    if provider in ("auto", "env"):
        clear_model_settings()
        return model_settings_status()
    if provider not in PROVIDERS and provider not in ("custom", "mock"):
        raise ValueError("不支持的模型服务商")
    existing = _read_model_overlay() or {}
    existing_same = str(existing.get("provider") or "") == provider
    if provider == "mock":
        _write_model_overlay({
            "provider": "mock", "api_key": "", "base_url": "", "model": "",
            "temperature": 0.7,
        })
        return model_settings_status()

    preset = PROVIDERS.get(provider)
    base_url = str(data.get("base_url") or "").strip()
    if not base_url:
        base_url = (existing.get("base_url") if existing_same else "") or (
            preset.base_url if preset else ""
        )
    if not base_url:
        raise ValueError("请填写 Base URL（OpenAI 兼容端点，例如 https://api.deepseek.com/v1）")
    model = str(data.get("model") or "").strip()
    if not model:
        model = (existing.get("model") if existing_same else "") or (
            preset.default_model if preset else ""
        )
    if not model:
        raise ValueError("请填写模型名，例如 deepseek-chat")

    supplied_key = str(data.get("api_key") or "").strip()
    if not supplied_key and existing_same:
        supplied_key = str(existing.get("api_key") or "").strip()
    fallback_key = ""
    if not supplied_key:
        if preset:
            fallback_key = _env(preset.env_key)
            if preset.key in ("glm", "zhipu") and not fallback_key:
                fallback_key = _env("GLM_API_KEY") or _env("ZHIPUAI_API_KEY")
        if not fallback_key:
            fallback_key = _env("NOVELBUDDY_API_KEY")
        if provider == "ollama":
            supplied_key = "ollama"
        elif not fallback_key:
            raise ValueError(
                "缺少 API Key：请在输入框填写，或先设置对应服务商的环境变量"
            )
    try:
        temperature = max(0.0, min(2.0, float(data.get("temperature", 0.7))))
    except (TypeError, ValueError):
        temperature = 0.7
    _write_model_overlay({
        "provider": provider,
        "base_url": base_url,
        "model": model,
        "api_key": supplied_key,
        "temperature": temperature,
    })
    return model_settings_status()


def clear_model_settings() -> dict[str, Any]:
    path = Path(MODEL_CONFIG_PATH)
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
    return model_settings_status()


def resolve_embedding() -> EmbeddingSettings:
    """Embedding is independent from the chat provider.

    A project can chat with DeepSeek while using GLM embedding-3. The GLM key
    is detected by model family, or set NOVELBUDDY_EMBED_BASE_URL / _API_KEY.
    """
    if _env("NOVELBUDDY_PROVIDER").lower() == "mock":
        return EmbeddingSettings("", "", "")

    model = _env("NOVELBUDDY_EMBED_MODEL")
    base = _env("NOVELBUDDY_EMBED_BASE_URL")
    key = _env("NOVELBUDDY_EMBED_API_KEY")
    raw_dim = _env("NOVELBUDDY_EMBED_DIM")
    dim = int(raw_dim) if raw_dim.isdigit() else None

    if not model:
        model = resolve_llm().embed_model
    if not model:
        return EmbeddingSettings("", "", "", dim)

    low = model.lower()
    if base and key:
        return EmbeddingSettings(model, base, key, dim)
    if (low == "embedding-3" or low.startswith("embedding") or "glm" in low) and _env("GLM_API_KEY"):
        return EmbeddingSettings(
            model, "https://open.bigmodel.cn/api/paas/v4", _env("GLM_API_KEY"), dim
        )
    if low.startswith("text-embedding") and _env("OPENAI_API_KEY"):
        return EmbeddingSettings(model, "https://api.openai.com/v1", _env("OPENAI_API_KEY"), dim)
    if low.startswith("text-embedding-v") and _env("DASHSCOPE_API_KEY"):
        return EmbeddingSettings(
            model, "https://dashscope.aliyuncs.com/compatible-mode/v1",
            _env("DASHSCOPE_API_KEY"), dim,
        )
    if low.startswith("bge") and _env("SILICONFLOW_API_KEY"):
        return EmbeddingSettings(model, "https://api.siliconflow.cn/v1", _env("SILICONFLOW_API_KEY"), dim)

    chat = resolve_llm()
    if chat.embed_model and chat.embed_base_url and chat.embed_api_key:
        return EmbeddingSettings(chat.embed_model, chat.embed_base_url, chat.embed_api_key, dim)
    return EmbeddingSettings("", "", "", dim)


def _provider_for_model(model: str) -> Provider | None:
    low = (model or "").lower()
    if low.startswith("glm") or low.startswith("embedding"):
        return PROVIDERS["glm"]
    if low.startswith("deepseek"):
        return PROVIDERS["deepseek"]
    if low.startswith("qwen"):
        return PROVIDERS["dashscope"]
    if low.startswith("moonshot") or low.startswith("kimi"):
        return PROVIDERS["moonshot"]
    return None


def _key_for_provider(preset: Provider) -> str:
    key = _env(preset.env_key)
    if key:
        return key
    if preset.key in ("glm", "zhipu"):
        key = _env("GLM_API_KEY") or _env("ZHIPUAI_API_KEY")
        if key:
            return key
    chat = resolve_llm()
    host = chat.base_url.split("//")[-1].split("/")[0].lower()
    preset_host = preset.base_url.split("//")[-1].split("/")[0].lower()
    if host and host == preset_host:
        return chat.api_key
    return ""


def role_model(role: str) -> str:
    """Pick a model per task. Explicit NOVELBUDDY_<ROLE>_MODEL wins."""
    explicit = _env(f"NOVELBUDDY_{role.upper()}_MODEL")
    if explicit:
        return explicit
    if _env("GLM_API_KEY") or _env("ZHIPUAI_API_KEY"):
        defaults = {
            "triage": "glm-4-flash",
            "summary": "glm-4-flash",
            "review": "glm-4-flash",
            "card": "glm-4-air",
            "character": "glm-4-air",
            "story": "glm-4-plus",
        }
        if role in defaults:
            return defaults[role]
    return _env("NOVELBUDDY_MODEL") or resolve_llm().model


def resolve_role(role: str) -> LLMSettings:
    """Task-specific chat settings, reusing the provider key of the model family."""
    if _env("NOVELBUDDY_PROVIDER").lower() == "mock":
        return resolve_llm()
    model = role_model(role)
    preset = _provider_for_model(model)
    if preset:
        key = _key_for_provider(preset)
        if key:
            return LLMSettings(
                preset.key, preset.label, key, preset.base_url, model,
                "", preset.base_url, key, 0.2,
            )
    chat = resolve_llm()
    return LLMSettings(
        chat.provider, chat.label, chat.api_key, chat.base_url,
        model or chat.model, chat.embed_model, chat.embed_base_url,
        chat.embed_api_key, chat.temperature,
    )


ENV_FILES = load_env_files()


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    AGENT_ASSETS_DIR.mkdir(parents=True, exist_ok=True)
