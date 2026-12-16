import json

from codespringhub.core.envelope import TRUNCATED_WARNING, fail, fit, ok, size
from codespringhub.core.errors import ERROR_CODES, HubError, InvalidInput

KEYS = {"ok", "data", "say", "next", "refs", "warnings"}


def test_ok_shape():
    r = ok({"a": 1}, say="hi", refs=["kb:x"])
    assert set(r) == KEYS
    assert r["ok"] is True
    assert r["next"] == [] and r["warnings"] == []


def test_fail_shape():
    r = fail(InvalidInput("bad", "do this"))
    assert set(r) == KEYS | {"error"}
    assert r["ok"] is False
    assert r["error"] == {"code": "INVALID_INPUT", "message": "bad", "fix": "do this"}


def test_every_error_class_has_a_listed_code_and_fix():
    classes = HubError.__subclasses__()
    assert {c.code for c in classes} == set(ERROR_CODES)
    assert all(c("x").fix for c in classes)


def test_fit_leaves_small_replies_alone():
    r = ok({"rows": [1, 2, 3]})
    assert fit(r, 1000) is r


def test_fit_halves_lists_and_stays_valid_json():
    r = ok({"rows": [{"n": i, "text": "x" * 50} for i in range(500)], "total": 500})
    out = fit(r, 5000)
    assert size(out) <= 5000
    assert out["data"]["total"] == 500
    assert 0 < len(out["data"]["rows"]) < 500
    assert TRUNCATED_WARNING in out["warnings"]
    json.loads(json.dumps(out))
    assert len(r["data"]["rows"]) == 500  # the original is not changed


def test_fit_cuts_long_strings():
    out = fit(ok({"text": "y" * 50_000}), 2000)
    assert size(out) <= 2000
    assert out["data"]["text"].endswith("[...]")


def test_fit_drops_data_when_nothing_else_works():
    out = fit(ok(12345, say="s" * 3000), 1000)
    assert out["data"] is None
    assert TRUNCATED_WARNING in out["warnings"]
