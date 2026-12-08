"""
Small security helpers for Graph path safety, SSRF guards, and secret redaction.
"""

from __future__ import annotations

import ipaddress
import re
import socket
from typing import Any, Dict, Mapping, Optional, Union
from urllib.parse import urlparse

# Meta Graph hosts only — tokens must never be sent elsewhere via env override.
ALLOWED_GRAPH_API_HOSTS = frozenset(
    {
        "graph.facebook.com",
        "graph.instagram.com",
    }
)

# Instagram / Facebook Graph object ids are opaque alphanumeric strings.
# Reject path separators and traversal so tool args cannot rewrite the URL path.
_GRAPH_OBJECT_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")

# Well-known relative Graph nodes / edges used by this client.
_ALLOWED_GRAPH_PATH_SEGMENTS = frozenset(
    {
        "me",
        "accounts",
        "media",
        "media_publish",
        "insights",
        "comments",
        "replies",
        "conversations",
        "messages",
        "stories",
        "tags",
        "content_publishing_limit",
        "ig_hashtag_search",
        "recent_media",
        "top_media",
    }
)

_SENSITIVE_PARAM_KEYS = frozenset(
    {
        "access_token",
        "input_token",
        "fb_exchange_token",
        "client_secret",
        "app_secret",
    }
)

_BLOCKED_OUTBOUND_HOSTS = frozenset(
    {
        "metadata.google.internal",
        "metadata.goog",
        "kubernetes.default",
        "kubernetes.default.svc",
    }
)


def redact_sensitive_params(params: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Return a shallow copy of params with secret values redacted for logging."""
    if not params:
        return {}
    redacted: Dict[str, Any] = {}
    for key, value in params.items():
        if str(key).lower() in _SENSITIVE_PARAM_KEYS:
            redacted[key] = "[REDACTED]"
        else:
            redacted[key] = value
    return redacted


def validate_graph_object_id(value: str, *, field_name: str = "id") -> str:
    """Validate a Graph object id used as a URL path segment."""
    if value is None or not str(value).strip():
        raise ValueError(f"{field_name} must not be empty")
    cleaned = str(value).strip()
    if cleaned in _ALLOWED_GRAPH_PATH_SEGMENTS:
        return cleaned
    if not _GRAPH_OBJECT_ID_RE.fullmatch(cleaned):
        raise ValueError(
            f"Invalid {field_name}: must be a Graph object id "
            "(letters, digits, '.', '_', '-'); path separators are not allowed"
        )
    if ".." in cleaned:
        raise ValueError(f"Invalid {field_name}: path traversal is not allowed")
    return cleaned


def validate_graph_endpoint(endpoint: str) -> str:
    """Validate a relative Graph API path (object id and/or known edges)."""
    if endpoint is None or not str(endpoint).strip():
        raise ValueError("endpoint must not be empty")
    cleaned = str(endpoint).strip().lstrip("/")
    if (
        "://" in cleaned
        or cleaned.startswith("..")
        or "?" in cleaned
        or "#" in cleaned
        or "\\" in cleaned
    ):
        raise ValueError("Invalid Graph endpoint path")
    parts = [p for p in cleaned.split("/") if p]
    if not parts:
        raise ValueError("endpoint must not be empty")
    for part in parts:
        if part in _ALLOWED_GRAPH_PATH_SEGMENTS:
            continue
        validate_graph_object_id(part, field_name="endpoint segment")
    return "/".join(parts)


def normalize_graph_base_url(url: str) -> str:
    """Normalize and validate INSTAGRAM_API_BASE_URL against an allowlist."""
    raw = (url or "").strip().rstrip("/")
    if not raw:
        raise ValueError("instagram_api_base_url must not be empty")
    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise ValueError("instagram_api_base_url must use https")
    host = (parsed.hostname or "").lower()
    if host not in ALLOWED_GRAPH_API_HOSTS:
        raise ValueError(
            "instagram_api_base_url host must be one of: "
            + ", ".join(sorted(ALLOWED_GRAPH_API_HOSTS))
        )
    if parsed.path not in ("", "/"):
        raise ValueError(
            "instagram_api_base_url must not include a path "
            "(version is taken from INSTAGRAM_API_VERSION)"
        )
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise ValueError("instagram_api_base_url must not include credentials or query")
    return f"https://{host}"


def _is_blocked_ip(ip: Union[ipaddress.IPv4Address, ipaddress.IPv6Address]) -> bool:
    """Return True for private, loopback, link-local, and other non-public targets."""
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def assert_safe_outbound_url(url: str, *, field_name: str = "url") -> str:
    """
    Reject clearly unsafe outbound fetch targets (SSRF guard).

    Requires https, blocks private/link-local/metadata IPs after DNS resolution.
    """
    raw = str(url).strip()
    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise ValueError(f"{field_name} must use https")
    if not parsed.hostname:
        raise ValueError(f"{field_name} must include a hostname")
    if parsed.username or parsed.password:
        raise ValueError(f"{field_name} must not include embedded credentials")

    host = parsed.hostname
    host_l = host.lower()
    if host_l in _BLOCKED_OUTBOUND_HOSTS or host_l.endswith(".internal"):
        raise ValueError(f"{field_name} host is not allowed")

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if _is_blocked_ip(ip):
            raise ValueError(f"{field_name} resolves to a blocked address")
        return raw

    try:
        addrinfos = socket.getaddrinfo(
            host, parsed.port or 443, type=socket.SOCK_STREAM
        )
    except socket.gaierror as exc:
        raise ValueError(f"{field_name} hostname could not be resolved") from exc

    if not addrinfos:
        raise ValueError(f"{field_name} hostname could not be resolved")

    for info in addrinfos:
        sockaddr = info[4]
        resolved = ipaddress.ip_address(sockaddr[0])
        if _is_blocked_ip(resolved):
            raise ValueError(f"{field_name} resolves to a blocked address")

    return raw
