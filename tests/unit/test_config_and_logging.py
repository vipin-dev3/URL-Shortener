"""Unit tests for configuration, structured logging, and error handling."""

import json
import logging

import pytest
from app.core.config import Settings
from app.core.logging import JsonFormatter, request_id_ctx_var


@pytest.mark.unit
def test_settings_normalizes_base_url_and_sets() -> None:
    """Verify settings normalize trailing slashes and parse comma-separated sets."""
    settings = Settings(
        app_env="prod",
        base_url="https://sho.rt/",
        blocked_domains="Bad.com, EVIL.org ",
        reserved_aliases="api, Health ,ADMIN",
    )

    assert settings.base_url == "https://sho.rt"
    assert settings.base_host == "sho.rt"
    assert settings.is_prod is True
    assert settings.is_test is False
    assert settings.blocked_domains_set == frozenset({"bad.com", "evil.org"})
    assert settings.reserved_aliases_set == frozenset({"api", "health", "admin"})


@pytest.mark.unit
def test_settings_coerces_redirect_status_code_from_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify REDIRECT_STATUS_CODE string env vars coerce to 301/302 integers."""
    monkeypatch.setenv("REDIRECT_STATUS_CODE", "301")
    settings = Settings()
    assert settings.redirect_status_code == 301


@pytest.mark.unit
def test_json_formatter_includes_request_id_and_extra_fields() -> None:
    """Verify JsonFormatter outputs valid JSON with request_id and custom extras."""
    formatter = JsonFormatter()
    token = request_id_ctx_var.set("req-abc-123")
    try:
        record = logging.LogRecord(
            name="app.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=10,
            msg="hello world",
            args=(),
            exc_info=None,
        )
        record.short_code = "abc123"
        rendered = formatter.format(record)
    finally:
        request_id_ctx_var.reset(token)

    parsed = json.loads(rendered)
    assert parsed["level"] == "INFO"
    assert parsed["logger"] == "app.test"
    assert parsed["message"] == "hello world"
    assert parsed["request_id"] == "req-abc-123"
    assert parsed["short_code"] == "abc123"
    assert "timestamp" in parsed
