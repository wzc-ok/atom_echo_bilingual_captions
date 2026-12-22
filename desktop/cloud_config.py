"""Cloud backend selection and per-session workshop vocabulary."""

import json
import os
import re
from pathlib import Path

from .credentials import CloudCredentials, read_saved
from .i18n import DEFAULT_LANGUAGE, backend_label, translate
from .translation import DEFAULT_DIRECTION, normalize_direction

BACKENDS = {"local": "本地离线", "doubao": "火山引擎 · 豆包同传",
            "hybrid": "本地草稿 + 豆包云端复核",
            "qwen35": "阿里云 · 千问 3.5 同传", "qwen": "阿里云 · 千问 3.8 同传"}
CONFIG = Path(__file__).resolve().parents[1] / "config"


def resolve_backend(backend):
    """Route saved settings and replay commands for the retired mode to Doubao AST."""
    return "doubao" if backend == "doubao_live" else backend


def credential_provider(backend):
    if backend == "hybrid":
        return "doubao"
    return "qwen" if backend == "qwen35" else resolve_backend(backend)


def environment_credentials(backend):
    key_name = "DOUBAO_API_KEY" if credential_provider(backend) == "doubao" else "DASHSCOPE_API_KEY"
    workspace = os.getenv("DASHSCOPE_WORKSPACE_ID", "") if credential_provider(backend) == "qwen" else ""
    return CloudCredentials(os.getenv(key_name, "").strip(), workspace.strip())


def validate_backend(backend, credentials=None, *, language=DEFAULT_LANGUAGE):
    backend = resolve_backend(backend)
    if backend not in BACKENDS:
        raise ValueError(translate(language, "unknown_backend", backend=backend))
    if backend == "local":
        return None
    if credentials is None:
        try:
            credentials = read_saved(credential_provider(backend))
        except OSError:
            pass  # Direct entry and environment credentials also work without a vault.
        credentials = credentials or environment_credentials(backend)
    if not credentials.api_key:
        variable = "DOUBAO_API_KEY" if credential_provider(backend) == "doubao" else "DASHSCOPE_API_KEY"
        raise ValueError(translate(language, "api_key_required",
                                   backend=backend_label(language, backend), variable=variable))
    if not credentials.api_key.isascii() or not all(33 <= ord(c) <= 126 for c in credentials.api_key):
        raise ValueError(translate(language, "invalid_api_key"))
    if credential_provider(backend) == "qwen" and not re.fullmatch(r"[A-Za-z0-9-]+", credentials.workspace_id):
        raise ValueError(translate(language, "workspace_required"))
    return credentials


def cloud_terms(direction=DEFAULT_DIRECTION):
    products = json.loads((CONFIG / "m5-product-aliases.json").read_text("utf-8"))
    spellings = {name: name for name in products}
    terms = json.loads((CONFIG / "cloud-terms.json").read_text("utf-8"))
    if not isinstance(terms, dict) or not all(
        isinstance(k, str) and k.strip() and isinstance(v, str) and v.strip()
        for k, v in terms.items()
    ):
        raise ValueError("cloud-terms.json 应使用原词到英文译法的映射")
    spellings.update(terms)
    if normalize_direction(direction) == "en-zh":
        return {value: key for key, value in spellings.items()}
    return spellings
