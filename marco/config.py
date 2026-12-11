"""Settings, read from environment variables and an optional .env file."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Tiny .env reader so MARCO needs no extra packages.

    Values already set in the real environment win over the file.
    """
    if not path.exists():
        return
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass
class Settings:
    provider: str
    ollama_url: str
    ollama_model: str
    groq_api_key: str
    groq_model: str
    openrouter_api_key: str
    openrouter_model: str
    home: Path
    workspace: Path
    allowed_root: Path
    gmail_address: str
    gmail_app_password: str
    dry_run: bool
    code_timeout: int


def load_settings() -> Settings:
    _load_dotenv(PROJECT_ROOT / ".env")
    env = os.environ.get
    home = Path(env("MARCO_HOME", "~/.marco")).expanduser()
    workspace = Path(env("MARCO_WORKSPACE", "~/MARCO")).expanduser()
    return Settings(
        provider=env("MARCO_PROVIDER", "auto").lower(),
        ollama_url=env("OLLAMA_URL", "http://localhost:11434").rstrip("/"),
        ollama_model=env("OLLAMA_MODEL", "qwen2.5:3b"),
        groq_api_key=env("GROQ_API_KEY", ""),
        groq_model=env("GROQ_MODEL", "llama-3.3-70b-versatile"),
        openrouter_api_key=env("OPENROUTER_API_KEY", ""),
        openrouter_model=env("OPENROUTER_MODEL", "meta-llama/llama-3.3-70b-instruct:free"),
        home=home,
        workspace=workspace,
        allowed_root=Path(env("MARCO_ALLOWED_ROOT", "~")).expanduser().resolve(),
        gmail_address=env("GMAIL_ADDRESS", ""),
        gmail_app_password=env("GMAIL_APP_PASSWORD", ""),
        dry_run=env("MARCO_DRY_RUN", "0") in ("1", "true", "yes"),
        code_timeout=int(env("MARCO_CODE_TIMEOUT", "60")),
    )
