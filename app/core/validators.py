"""Input validators for target URLs and custom short-code aliases."""

import re
from urllib.parse import urlsplit

from app.core.config import Settings
from app.core.exceptions import ValidationError

ALIAS_PATTERN = re.compile(r"^[a-zA-Z0-9_-]+$")
ALLOWED_SCHEMES = frozenset({"http", "https"})


def validate_target_url(raw_url: str, settings: Settings) -> str:
    """Validate scheme, length, domain blocklist, and self-referencing links."""
    candidate = raw_url.strip()
    if not candidate:
        raise ValidationError("URL cannot be empty.")

    if len(candidate) > settings.max_url_length:
        raise ValidationError(
            f"URL exceeds maximum length of {settings.max_url_length} characters.",
            details={"max_length": settings.max_url_length, "actual_length": len(candidate)},
        )

    parsed = urlsplit(candidate)
    scheme = parsed.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise ValidationError(
            "URL must use http or https scheme.",
            details={"scheme": parsed.scheme},
        )

    hostname = (parsed.hostname or "").lower()
    netloc = parsed.netloc.lower()
    if not hostname or ("." not in hostname and hostname != "localhost"):
        raise ValidationError("URL must contain a valid host.", details={"host": hostname})

    if settings.base_host and netloc == settings.base_host:
        raise ValidationError(
            "Self-referencing URLs pointing to this shortener are not allowed.",
            details={"host": netloc},
        )

    for blocked in settings.blocked_domains_set:
        if hostname == blocked or hostname.endswith(f".{blocked}"):
            raise ValidationError(
                "Target domain is blocked.",
                details={"domain": hostname},
            )

    return candidate


def validate_custom_alias(alias: str, settings: Settings) -> str:
    """Validate custom alias length, allowed characters, and reserved keywords."""
    cleaned = alias.strip()
    if len(cleaned) < settings.min_alias_length or len(cleaned) > settings.max_alias_length:
        raise ValidationError(
            f"Custom alias must be between {settings.min_alias_length} "
            f"and {settings.max_alias_length} characters.",
            details={
                "min_length": settings.min_alias_length,
                "max_length": settings.max_alias_length,
            },
        )

    if not ALIAS_PATTERN.match(cleaned):
        raise ValidationError(
            "Custom alias may only contain letters, numbers, hyphens, and underscores.",
            details={"alias": cleaned},
        )

    if cleaned.lower() in settings.reserved_aliases_set:
        raise ValidationError(
            f"Alias '{cleaned}' is reserved and cannot be used.",
            details={"alias": cleaned},
        )

    return cleaned
