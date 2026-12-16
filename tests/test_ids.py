import re

import pytest

from codespringhub.core.ids import new_id, ulid, ulid_time_ms


def test_format():
    value = ulid()
    assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{26}", value)


def test_time_round_trip_and_order():
    a = ulid(now_ms=1_700_000_000_000)
    b = ulid(now_ms=1_700_000_000_001)
    assert ulid_time_ms(a) == 1_700_000_000_000
    assert a < b


def test_prefix():
    rid = new_id("req")
    assert rid.startswith("req_")
    assert len(rid) == 30
    assert ulid_time_ms(rid) > 0


def test_unique():
    assert len({ulid() for _ in range(1000)}) == 1000


def test_bad_input():
    with pytest.raises(ValueError):
        ulid(now_ms=-1)
    with pytest.raises(ValueError):
        ulid_time_ms("short")
