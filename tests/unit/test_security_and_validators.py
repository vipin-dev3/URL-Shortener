"""Unit tests for Base62 encoding, Feistel permutation, hashing, and validators."""

import pytest
from app.core.config import Settings
from app.core.exceptions import ValidationError
from app.core.security import (
    constant_time_equals,
    decode_base62,
    encode_base62,
    generate_short_code_from_id,
    hash_api_key,
    hash_ip,
    permute_sequence_id,
)
from app.core.validators import validate_custom_alias, validate_target_url


@pytest.mark.unit
def test_base62_round_trip_and_errors() -> None:
    """Base62 encoding and decoding are inverses and reject invalid inputs."""
    for value in (0, 1, 61, 62, 3843, 916_132_832, 68_719_476_735):
        encoded = encode_base62(value)
        assert decode_base62(encoded) == value

    with pytest.raises(ValueError):
        encode_base62(-1)
    with pytest.raises(ValueError):
        decode_base62("")
    with pytest.raises(ValueError):
        decode_base62("abc$1")


@pytest.mark.unit
def test_sequence_permutation_is_bijective_and_non_sequential() -> None:
    """Generated short codes from consecutive IDs are unique and at least 6 chars."""
    codes = [generate_short_code_from_id(i) for i in range(1, 500)]
    assert len(set(codes)) == len(codes)
    assert all(len(code) >= 6 for code in codes)
    assert codes[0] != codes[1]
    # Verify permutation uniqueness explicitly
    permuted = {permute_sequence_id(i) for i in range(1, 500)}
    assert len(permuted) == 499


@pytest.mark.unit
def test_security_hashing_helpers() -> None:
    """API key and IP hashing produce deterministic SHA-256 digests."""
    digest1 = hash_api_key("my-secret-key")
    digest2 = hash_api_key("my-secret-key")
    assert len(digest1) == 64
    assert constant_time_equals(digest1, digest2)
    assert not constant_time_equals(digest1, hash_api_key("other"))

    ip_digest_a = hash_ip("203.0.113.10", "salt-1")
    ip_digest_b = hash_ip("203.0.113.10", "salt-2")
    assert len(ip_digest_a) == 64
    assert ip_digest_a != ip_digest_b


@pytest.mark.unit
def test_validate_target_url_accepts_valid_and_rejects_invalid() -> None:
    """URL validator enforces scheme, length, blocked domains, and self-links."""
    settings = Settings(
        base_url="https://sho.rt",
        max_url_length=120,
        blocked_domains="evil.com, malware.org",
    )

    assert (
        validate_target_url("  https://example.com/path?a=1  ", settings)
        == "https://example.com/path?a=1"
    )
    assert (
        validate_target_url("http://localhost:3000/test", settings) == "http://localhost:3000/test"
    )

    with pytest.raises(ValidationError):
        validate_target_url("   ", settings)
    with pytest.raises(ValidationError):
        validate_target_url("javascript:alert(1)", settings)
    with pytest.raises(ValidationError):
        validate_target_url("https://notahost", settings)
    with pytest.raises(ValidationError):
        validate_target_url("https://sho.rt/abc123", settings)
    with pytest.raises(ValidationError):
        validate_target_url("https://evil.com/phish", settings)
    with pytest.raises(ValidationError):
        validate_target_url("https://sub.malware.org/bad", settings)
    with pytest.raises(ValidationError):
        validate_target_url("https://example.com/" + ("x" * 120), settings)


@pytest.mark.unit
def test_validate_custom_alias_rules() -> None:
    """Custom alias validator enforces length, charset, and reserved words."""
    settings = Settings(min_alias_length=3, max_alias_length=16, reserved_aliases="api,health,docs")

    assert validate_custom_alias("  my-Link_01 ", settings) == "my-Link_01"

    for invalid in ("ab", "a" * 17, "bad alias", "bad/slash", "API", "Health"):
        with pytest.raises(ValidationError):
            validate_custom_alias(invalid, settings)
