import re
from typing import Any


_ERROR_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(workspaces/default/keys/)(?!<redacted>)[A-Za-z0-9_-]+"), r"\1<redacted>"),
    (re.compile(r"(?i)(\bAuthorization[\"']?\s*[:=]\s*[\"']?Bearer\s+)(?!<redacted>)[^\s\"',;)}\]]+"), r"\1<redacted>"),
    (re.compile(r"(?i)(\bBearer\s+)(?!<redacted>)(?:sk-[A-Za-z0-9_-]+|AIza[0-9A-Za-z_-]+|(?=[A-Za-z0-9._~+/=-]*[0-9._~+/=-])[A-Za-z0-9._~+/=-]{8,})"), r"\1<redacted>"),
    (re.compile(r"(?i)(\bx-(?:goog-)?api-key[\"']?\s*[:=]\s*[\"']?)(?!<redacted>)[^\s\"',;)}\]]+"), r"\1<redacted>"),
    (re.compile(r"(?i)([?&](?:api_?key|key|access_token|token)=)(?!<redacted>)[^&\s\"'<>)}\]]+"), r"\1<redacted>"),
    (re.compile(r"(https?://[^/\s:@\"']+:)(?!<redacted>@)[^/\s@\"']+(@)"), r"\1<redacted>\2"),
    (re.compile(r"\bAIza(?!<redacted>)[0-9A-Za-z_-]{16,}"), "AIza<redacted>"),
    (re.compile(r"(?<![A-Za-z0-9])sk-(?!<redacted>)[A-Za-z0-9_-]+"), "sk-<redacted>"),
)


def sanitize_error_text(text: Any) -> str:
    """Redact API keys, bearer tokens, and URL credentials from error messages."""
    sanitized = str(text)
    for pattern, replacement in _ERROR_SECRET_PATTERNS:
        sanitized = pattern.sub(replacement, sanitized)
    return sanitized


def safe_path_component(name) -> str:
    """Sanitize an LLM-derived identifier for use as a filesystem path component.

    Identifiers come from model output over user-supplied story text, so they may
    contain separators or traversal sequences; keep word characters (including
    CJK), dashes, dots and spaces, replace everything else, and strip leading
    dots so the result can never escape or hide within the working directory.
    """
    cleaned = re.sub(r"[^\w\-. ]", "_", str(name))
    cleaned = cleaned.strip().lstrip(".")
    return cleaned or "unnamed"
