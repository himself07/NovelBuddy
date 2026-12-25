"""Runtime configuration.

All settings come from environment variables so the same code runs against
DeepSeek / DashScope / Moonshot / Zhipu / OpenAI-compatible endpoints, or
offline in local demo mode.
"""

from __future__ import annotations

import logging
import os
import re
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
ENV_PATH = ROOT / ".env"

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
    env_base_key: str = ""
    env_model_key: str = ""


PROVIDERS: dict[str, Provider] = {
    "openai": Provider(
        "openai", "OpenAI", "https://api.openai.com/v1", "gpt-4o-mini",
        "OPENAI_API_KEY", "text-embedding-3-small",
    ),
    "deepseek": Provider(
        "deepseek", "DeepSeek", "https://api.deepseek.com/v1", "deepseek-chat",
        "DEEPSEEK_API_KEY",
    ),
    "gemini": Provider(
        "gemini", "Gemini", "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-2.5-flash", "GEMINI_API_KEY",
        env_base_key="GEMINI_BASE_URL", env_model_key="GEMINI_MODEL",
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
    env_path = Path(ENV_PATH)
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


def _dotenv_value(value: str) -> str:
    text = "" if value is None else str(value)
    if text == "":
        return ""
    if re.fullmatch(r"[A-Za-z0-9_./:@+\-]+", text):
        return text
    escaped = text.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')
    return f'"{escaped}"'


def _write_env_updates(updates: dict[str, str | None]) -> None:
    """Update keys in .env in place, preserving comments and unrelated values."""
    path = Path(ENV_PATH)
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    remaining = dict(updates)
    key_re = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
    out: list[str] = []
    for line in lines:
        match = key_re.match(line)
        if match and match.group(1) in remaining:
            key = match.group(1)
            value = remaining.pop(key)
            if value is not None:
                out.append(f"{key}={_dotenv_value(value)}")
            continue
        out.append(line)
    appended = [
        f"{key}={_dotenv_value(value)}"
        for key, value in remaining.items()
        if value is not None
    ]
    if appended:
        if out and out[-1].strip():
            out.append("")
        out.extend(appended)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")
    tmp.replace(path)
    for key, value in updates.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = str(value)


def _host(url: str) -> str:
    return (url or "").split("//")[-1].split("/")[0].lower()


def _provider_base(preset: Provider) -> str:
    return (_env(preset.env_base_key) if preset.env_base_key else "") or preset.base_url


def _provider_default_model(preset: Provider) -> str:
    return (_env(preset.env_model_key) if preset.env_model_key else "") or preset.default_model


def _provider_api_key(preset: Provider) -> str:
    key = _env(preset.env_key)
    if not key and preset.key in ("glm", "zhipu"):
        key = _env("GLM_API_KEY") or _env("ZHIPUAI_API_KEY")
    return key


def _provider_from_base(base_url: str) -> Provider | None:
    host = _host(base_url)
    if not host:
        return None
    for provider in PROVIDERS.values():
        candidates = [provider.base_url]
        if provider.env_base_key:
            candidates.append(_env(provider.env_base_key))
        for candidate in candidates:
            if _host(candidate) == host:
                return provider
    return None


def _mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "已配置"
    return f"{key[:4]}…{key[-4:]}"


def _env_temperature() -> float:
    try:
        return max(0.0, min(2.0, float(_env("NOVELBUDDY_TEMPERATURE", "0.7") or 0.7)))
    except ValueError:
        return 0.7


def resolve_llm() -> LLMSettings:
    """Pick the active model configuration from environment variables / .env.

    NOVELBUDDY_PROVIDER selects a provider explicitly (the admin UI writes it
    to .env). Provider-specific variables such as GEMINI_API_KEY /
    GEMINI_BASE_URL / GEMINI_MODEL take precedence for that provider, with
    NOVELBUDDY_* as the generic fallback. With nothing configured the product
    still works offline: extraction uses the rule engine and chat uses the
    local demo engine.
    """
    forced = _env("NOVELBUDDY_PROVIDER").lower()
    if forced == "mock":
        return LLMSettings("mock", "本地演示引擎", "", "", "", "", "", "", 0.7)

    temperature = _env_temperature()
    generic_base = _env("NOVELBUDDY_BASE_URL")
    generic_key = _env("NOVELBUDDY_API_KEY")
    generic_model = _env("NOVELBUDDY_MODEL")
    embed_model = _env("NOVELBUDDY_EMBED_MODEL")
    inferred_generic = _provider_from_base(generic_base)

    if forced in PROVIDERS:
        preset = PROVIDERS[forced]
        generic_matches = (
            not generic_base
            or inferred_generic is None
            or inferred_generic.key == preset.key
        )
        key = _provider_api_key(preset) or (generic_key if generic_matches else "")
        base = (
            (_env(preset.env_base_key) if preset.env_base_key else "")
            or (generic_base if generic_matches else "")
            or preset.base_url
        )
        model = (
            (_env(preset.env_model_key) if preset.env_model_key else "")
            or (generic_model if generic_matches else "")
            or preset.default_model
        )
        return LLMSettings(
            provider=preset.key,
            label=preset.label,
            api_key=key,
            base_url=base,
            model=model,
            embed_model=embed_model or (preset.embed_model or ""),
            embed_base_url=base,
            embed_api_key=key,
            temperature=temperature,
        )

    if forced == "custom" or (forced and forced not in ("auto", "env")):
        base = generic_base or "https://api.openai.com/v1"
        return LLMSettings(
            provider="custom",
            label="自定义模型",
            api_key=generic_key,
            base_url=base,
            model=generic_model or "gpt-4o-mini",
            embed_model=embed_model,
            embed_base_url=base,
            embed_api_key=generic_key,
            temperature=temperature,
        )

    if generic_key:
        if inferred_generic:
            preset = inferred_generic
            key = _provider_api_key(preset) or generic_key
            base = (
                (_env(preset.env_base_key) if preset.env_base_key else "")
                or generic_base
                or preset.base_url
            )
            model = (
                (_env(preset.env_model_key) if preset.env_model_key else "")
                or generic_model
                or preset.default_model
            )
            return LLMSettings(
                provider=preset.key,
                label=preset.label,
                api_key=key,
                base_url=base,
                model=model,
                embed_model=embed_model or (preset.embed_model or ""),
                embed_base_url=base,
                embed_api_key=key,
                temperature=temperature,
            )
        base = generic_base or "https://api.openai.com/v1"
        return LLMSettings(
            provider="custom",
            label="自定义模型",
            api_key=generic_key,
            base_url=base,
            model=generic_model or "gpt-4o-mini",
            embed_model=embed_model,
            embed_base_url=base,
            embed_api_key=generic_key,
            temperature=temperature,
        )

    for preset in PROVIDERS.values():
        candidate_key = _env(preset.env_key)
        if not candidate_key:
            continue
        base = _provider_base(preset)
        model = _provider_default_model(preset)
        if inferred_generic and inferred_generic.key == preset.key:
            base = generic_base or base
            model = generic_model or model
        return LLMSettings(
            provider=preset.key,
            label=preset.label,
            api_key=candidate_key,
            base_url=base,
            model=model,
            embed_model=embed_model or (preset.embed_model or ""),
            embed_base_url=base,
            embed_api_key=candidate_key,
            temperature=temperature,
        )

    return LLMSettings("mock", "本地演示引擎", "", "", "", "", "", "", temperature)


def model_settings_status() -> dict[str, Any]:
    """Safe, masked view of the active agent model configuration."""
    settings = resolve_llm()
    if settings.provider == "mock":
        source = "mock" if _env("NOVELBUDDY_PROVIDER").lower() == "mock" else "local"
    else:
        source = "env"
    active_key = settings.provider

    def preset_has_key(preset: Provider) -> bool:
        return bool(
            _provider_api_key(preset)
            or (preset.key == active_key and settings.api_key)
        )

    presets = [
        {
            "key": p.key,
            "label": p.label,
            "base_url": _provider_base(p),
            "default_model": _provider_default_model(p),
            "env_key": p.env_key,
            "embed_model": p.embed_model or "",
            "has_key": preset_has_key(p),
        }
        for p in PROVIDERS.values()
    ]
    presets.append({
        "key": "custom", "label": "自定义 OpenAI 兼容端点", "base_url": "",
        "default_model": "", "env_key": "NOVELBUDDY_API_KEY", "embed_model": "",
        "has_key": bool(_env("NOVELBUDDY_API_KEY")),
    })
    presets.append({
        "key": "mock", "label": "强制离线（本地演示引擎）", "base_url": "",
        "default_model": "", "env_key": "", "embed_model": "", "has_key": False,
    })
    return {
        "enabled": settings.enabled,
        "provider": settings.provider,
        "provider_label": settings.label,
        "model": settings.model if settings.enabled else "",
        "base_url": settings.base_url,
        "temperature": settings.temperature,
        "source": source,
        "config_path": str(ENV_PATH),
        "has_api_key": bool(settings.api_key),
        "api_key_hint": _mask_key(settings.api_key),
        "env_files": list(ENV_FILES),
        "presets": presets,
    }


def save_model_settings(data: dict[str, Any]) -> dict[str, Any]:
    """Persist admin model settings into .env and apply them immediately."""
    provider = str(data.get("provider") or "custom").strip().lower()
    if provider in ("auto", "env"):
        return clear_model_settings()
    if provider not in PROVIDERS and provider not in ("custom", "mock"):
        raise ValueError("不支持的模型服务商")
    if provider == "mock":
        _write_env_updates({
            "NOVELBUDDY_PROVIDER": "mock",
            "NOVELBUDDY_TEMPERATURE": "0.7",
        })
        return model_settings_status()

    settings = resolve_llm()
    existing_provider = _env("NOVELBUDDY_PROVIDER").lower() or settings.provider
    existing_same = existing_provider == provider
    preset = PROVIDERS.get(provider)
    generic_base = _env("NOVELBUDDY_BASE_URL")
    generic_model = _env("NOVELBUDDY_MODEL")

    base_url = str(data.get("base_url") or "").strip()
    if not base_url:
        if preset:
            base_url = _provider_base(preset)
        elif existing_same:
            base_url = generic_base
    if not base_url:
        raise ValueError("请填写 Base URL（OpenAI 兼容端点，例如 https://api.deepseek.com/v1）")
    model = str(data.get("model") or "").strip()
    if not model:
        if preset:
            model = _provider_default_model(preset)
        elif existing_same:
            model = generic_model
    if not model:
        raise ValueError("请填写模型名，例如 deepseek-chat")

    supplied_key = str(data.get("api_key") or "").strip()
    if not supplied_key:
        fallback_key = _provider_api_key(preset) if preset else ""
        if not fallback_key and existing_same:
            fallback_key = _env("NOVELBUDDY_API_KEY")
        if not fallback_key and provider == "ollama":
            fallback_key = "ollama"
        if not fallback_key:
            raise ValueError(
                "缺少 API Key：请在输入框填写，或先设置对应服务商的环境变量"
            )
    try:
        temperature = max(0.0, min(2.0, float(data.get("temperature", 0.7))))
    except (TypeError, ValueError):
        temperature = 0.7

    updates: dict[str, str | None] = {}
    previous_preset = (
        PROVIDERS.get(existing_provider)
        if existing_provider in PROVIDERS
        else _provider_from_base(generic_base)
    )
    if previous_preset and previous_preset.key != provider:
        previous_key = _env("NOVELBUDDY_API_KEY")
        if previous_key and not _provider_api_key(previous_preset):
            updates[previous_preset.env_key] = previous_key

    updates.update({
        "NOVELBUDDY_PROVIDER": provider,
        "NOVELBUDDY_BASE_URL": base_url,
        "NOVELBUDDY_MODEL": model,
        "NOVELBUDDY_TEMPERATURE": str(temperature),
    })
    if preset:
        if preset.env_base_key:
            updates[preset.env_base_key] = base_url
        if preset.env_model_key:
            updates[preset.env_model_key] = model
        if supplied_key:
            updates[preset.env_key] = supplied_key
        elif provider == "ollama" and not _provider_api_key(preset):
            updates[preset.env_key] = "ollama"
    elif supplied_key:
        updates["NOVELBUDDY_API_KEY"] = supplied_key
    _write_env_updates(updates)
    return model_settings_status()


def clear_model_settings() -> dict[str, Any]:
    """Drop the explicit provider choice and let .env auto-detection decide."""
    _write_env_updates({
        "NOVELBUDDY_PROVIDER": None,
        "NOVELBUDDY_TEMPERATURE": None,
    })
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
    if low.startswith("gemini"):
        return PROVIDERS["gemini"]
    return None


def _key_for_provider(preset: Provider) -> str:
    key = _provider_api_key(preset)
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
