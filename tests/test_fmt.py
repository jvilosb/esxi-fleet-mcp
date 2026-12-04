from __future__ import annotations

from esxi_fleet_mcp.fmt import age_days, human_bytes, pct, uptime


def test_human_bytes():
    assert human_bytes(0) == "0 B"
    assert human_bytes(1024) == "1.0 KB"
    assert human_bytes(1024 ** 4) == "1.0 TB"
    assert human_bytes(None) is None


def test_pct():
    assert pct(25, 100) == 25.0
    assert pct(1, 0) is None


def test_uptime():
    assert uptime(90061) == "1d 1h 1m"
    assert uptime(3600) == "1h 0m"
    assert uptime(0) is None


def test_age_days_none_for_string():
    assert age_days("ayer") is None
