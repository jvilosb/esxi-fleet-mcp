from __future__ import annotations

import threading

from esxi_fleet_mcp import collect
from esxi_fleet_mcp.config import FleetConfig, HostConfig
from esxi_fleet_mcp.fleet import Fleet, summarize


class FakeSession:
    def __init__(self, content):
        self._content = content
        self.lock = threading.Lock()

    def content(self):
        return self._content

    def close(self):
        pass


def make_fleet(*hosts, ttl=0):
    config = FleetConfig(
        hosts=tuple(HostConfig(id=h, host=f"10.0.0.{i+1}", user="u", password="p")
                    for i, h in enumerate(hosts)),
        max_workers=4,
        cache_ttl=ttl,
    )
    fleet = Fleet(config)
    fleet._sessions = {h: FakeSession(h) for h in hosts}
    return fleet


def test_fan_out_returns_partial_results(monkeypatch):
    def fake_overview(content):
        if content == "b":
            raise ConnectionError("VPN caída")
        return {"model": f"host-{content}", "vms": {"total": 1}}

    monkeypatch.setattr(collect, "overview", fake_overview)
    fleet = make_fleet("a", "b")
    results = fleet.overview()
    by_id = {r["host_id"]: r for r in results}
    assert by_id["a"]["ok"] is True
    assert by_id["b"]["ok"] is False
    assert "VPN" in by_id["b"]["error"]
    summary = summarize(results, 0)
    assert summary["hosts_total"] == 2
    assert summary["hosts_ok"] == 1
    assert summary["hosts_failed"] == 1


def test_failure_does_not_stop_other_hosts(monkeypatch):
    def fake_overview(content):
        if content == "b":
            raise TimeoutError("sin respuesta")
        return {"model": "ok"}

    monkeypatch.setattr(collect, "overview", fake_overview)
    fleet = make_fleet("a", "b", "c")
    results = fleet.overview()
    summary = summarize(results, 0)
    assert summary["hosts_total"] == 3
    assert summary["hosts_ok"] == 2
    assert summary["hosts_failed"] == 1
    assert summary["ok"] is False


def test_overview_cache_hits_once(monkeypatch):
    calls = []

    def fake_overview(content):
        calls.append(content)
        return {"model": "x"}

    monkeypatch.setattr(collect, "overview", fake_overview)
    fleet = make_fleet("a", ttl=60)
    fleet.overview()
    fleet.overview()
    assert len(calls) == 1
    fleet.overview(refresh=True)
    assert len(calls) == 2


def test_host_filter_only_queries_selected(monkeypatch):
    calls = []

    def fake_vms(content):
        calls.append(content)
        return [{"name": f"vm-{content}", "power": "poweredOn"}]

    monkeypatch.setattr(collect, "vm_list", fake_vms)
    fleet = make_fleet("a", "b", "c")
    results = fleet.vms(host_ids=["b"])
    assert len(results) == 1
    assert calls == ["b"]


def test_unknown_host_returns_error():
    fleet = make_fleet("a")
    result = fleet.host_detail("zzz")
    assert result["ok"] is False
    assert "no encontrado" in result["error"]
