"""Security utilities: Base62 code generation, API key hashing, and IP hashing."""

import hashlib
import hmac

BASE62_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
BASE62_BASE = len(BASE62_ALPHABET)
_BASE62_INDEX: dict[str, int] = {char: idx for idx, char in enumerate(BASE62_ALPHABET)}

# Offset ensures auto-generated codes are always >= 6 characters in Base62 ("100000"+).
_CODE_OFFSET = BASE62_BASE**5
_FEISTEL_HALF_BITS = 18
_FEISTEL_HALF_MASK = (1 << _FEISTEL_HALF_BITS) - 1
_FEISTEL_MASK_36 = (1 << (_FEISTEL_HALF_BITS * 2)) - 1
_FEISTEL_ROUND_KEYS = (0x2A6F3, 0x19C5B, 0x35E1D)


def encode_base62(value: int) -> str:
    """Encode a non-negative integer into a Base62 string."""
    if value < 0:
        raise ValueError("Base62 encoding requires a non-negative integer.")
    if value == 0:
        return BASE62_ALPHABET[0]

    chars: list[str] = []
    remaining = value
    while remaining > 0:
        remaining, remainder = divmod(remaining, BASE62_BASE)
        chars.append(BASE62_ALPHABET[remainder])
    chars.reverse()
    return "".join(chars)


def decode_base62(code: str) -> int:
    """Decode a Base62 string back into its integer value."""
    if not code:
        raise ValueError("Base62 code cannot be empty.")
    value = 0
    for char in code:
        digit = _BASE62_INDEX.get(char)
        if digit is None:
            raise ValueError(f"Invalid Base62 character: {char!r}")
        value = value * BASE62_BASE + digit
    return value


def _feistel_round_fn(right: int, key: int) -> int:
    mixed = ((right ^ key) * 0x45D9F3B) & _FEISTEL_HALF_MASK
    return (mixed ^ (mixed >> 7)) & _FEISTEL_HALF_MASK


def permute_sequence_id(seq_id: int) -> int:
    """Apply a bijective 36-bit Feistel permutation so codes are non-sequential."""
    if seq_id < 0 or seq_id > _FEISTEL_MASK_36:
        raise ValueError(f"Sequence ID out of 36-bit bijection range: {seq_id}")

    left = (seq_id >> _FEISTEL_HALF_BITS) & _FEISTEL_HALF_MASK
    right = seq_id & _FEISTEL_HALF_MASK
    for round_key in _FEISTEL_ROUND_KEYS:
        left, right = right, left ^ _feistel_round_fn(right, round_key)
    return (left << _FEISTEL_HALF_BITS) | right


def generate_short_code_from_id(seq_id: int) -> str:
    """Generate a collision-free, non-sequential Base62 short code from a DB sequence ID."""
    permuted = permute_sequence_id(seq_id)
    return encode_base62(permuted + _CODE_OFFSET)


def hash_api_key(raw_key: str) -> str:
    """Compute a SHA-256 hex digest for storing and matching API keys."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def extract_api_key_prefix(raw_key: str) -> str:
    """Return a short non-secret prefix for identifying an API key in logs/DB."""
    return raw_key[:12]


def constant_time_equals(a: str, b: str) -> bool:
    """Compare two strings using constant-time comparison."""
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def hash_ip(ip_address: str, salt: str) -> str:
    """Hash a client IP address with a secret salt for privacy-preserving analytics."""
    payload = f"{salt}:{ip_address}".encode()
    return hashlib.sha256(payload).hexdigest()
