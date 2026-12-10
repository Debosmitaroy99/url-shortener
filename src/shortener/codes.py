"""Short code generation: cryptographically random Base62 strings.

Uniqueness is enforced by the UNIQUE constraint on `links.code`, not by this module.
On the (very rare) duplicate, the service catches the constraint violation and retries
with a fresh code. See README -> "How short codes are generated".
"""

from __future__ import annotations

import secrets

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
_ALPHABET_SET = frozenset(ALPHABET)

MIN_CODE_LENGTH = 4
MAX_CODE_LENGTH = 16


def generate_code(length: int) -> str:
    """Random code from the OS CSPRNG, so codes are unpredictable and not enumerable."""
    if not MIN_CODE_LENGTH <= length <= MAX_CODE_LENGTH:
        raise ValueError(f"length must be between {MIN_CODE_LENGTH} and {MAX_CODE_LENGTH}")
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def is_well_formed(code: str) -> bool:
    """Cheap check that rejects junk before it reaches the cache or database.

    Accepts any supported length so that raising CODE_LENGTH later keeps old links valid.
    """
    return MIN_CODE_LENGTH <= len(code) <= MAX_CODE_LENGTH and all(
        char in _ALPHABET_SET for char in code
    )


def keyspace(length: int) -> int:
    return int(len(ALPHABET) ** length)
