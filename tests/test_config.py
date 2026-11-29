import pytest

from config import _number_env


def test_empty_setting_uses_the_default(monkeypatch):
    monkeypatch.setenv("CHECK_INTERVAL_SECONDS", "")
    assert _number_env("CHECK_INTERVAL_SECONDS", "120", minimum=1) == 120


def test_number_setting(monkeypatch):
    monkeypatch.setenv("REARM_MARGIN_PERCENT", " 2.5 ")
    assert _number_env("REARM_MARGIN_PERCENT", "1", kind=float, minimum=0, below=100) == 2.5


@pytest.mark.parametrize(
    "name, value, kwargs, message",
    [
        ("CHECK_INTERVAL_SECONDS", "abc", {"minimum": 1}, "must be a number"),
        ("CHECK_INTERVAL_SECONDS", "0", {"minimum": 1}, "at least 1"),
        ("MAX_ALERTS_PER_USER", "-1", {"minimum": 0}, "at least 0"),
        ("REARM_MARGIN_PERCENT", "-1", {"kind": float, "minimum": 0, "below": 100}, "at least 0"),
        ("REARM_MARGIN_PERCENT", "100", {"kind": float, "minimum": 0, "below": 100}, "below 100"),
        ("REARM_MARGIN_PERCENT", "nan", {"kind": float, "minimum": 0}, "finite"),
    ],
)
def test_invalid_settings_fail_at_startup(monkeypatch, name, value, kwargs, message):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=message):
        _number_env(name, "1", **kwargs)
