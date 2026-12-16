"""Time-sortable IDs (ULID) for requests, sessions, plans and runs (decision G4).

A ULID is 26 characters: 48 bits of milliseconds since 1970, then 80 random bits, in Crockford
base32. Sorting IDs as text sorts them by time, so logs from the tool, the portal and csp line up.
"""

from __future__ import annotations

import secrets
import time

_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32: no I, L, O, U


def _encode(value: int, length: int) -> str:
    out = []
    for _ in range(length):
        value, rem = divmod(value, 32)
        out.append(_ALPHABET[rem])
    return "".join(reversed(out))


def ulid(now_ms: int | None = None) -> str:
    """A new ULID. `now_ms` is for tests."""
    ms = int(time.time() * 1000) if now_ms is None else now_ms
    if not 0 <= ms < 2**48:
        raise ValueError("timestamp out of range for a ULID")
    return _encode(ms, 10) + _encode(secrets.randbits(80), 16)


def new_id(prefix: str) -> str:
    """A prefixed ID such as req_01JF... ; prefixes say what the ID is for."""
    return f"{prefix}_{ulid()}"


def ulid_time_ms(value: str) -> int:
    """Milliseconds encoded in a ULID (or prefixed ID)."""
    core = value.rsplit("_", 1)[-1]
    if len(core) != 26:
        raise ValueError("not a ULID")
    ms = 0
    for ch in core[:10]:
        ms = ms * 32 + _ALPHABET.index(ch)
    return ms
