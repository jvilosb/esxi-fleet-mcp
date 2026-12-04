from __future__ import annotations

import pytest

from esxi_fleet_mcp.config import ConfigError, FleetConfig


def test_loads_hosts_and_resolves_password_from_env(monkeypatch):
    monkeypatch.setenv("ESXI_CLIENTE_A_PASSWORD", "secret-a")
    monkeypatch.setenv("ESXI_B_PASSWORD", "secret-b")
    cfg = FleetConfig.from_dict({
        "defaults": {"port": 8443, "user": "mcp-readonly"},
        "hosts": [
            {"id": "cliente-a", "host": "10.0.0.10", "client": "Cliente A", "site": "Madrid"},
            {"id": "cliente-b", "host": "10.0.0.20", "user": "otro",
             "password_env": "ESXI_B_PASSWORD"},
        ],
    })
    assert len(cfg.hosts) == 2
    first = cfg.hosts[0]
    assert first.password == "secret-a"
    assert first.port == 8443
    assert first.user == "mcp-readonly"
    assert first.verify_ssl is False
    assert cfg.by_id("cliente-a").client == "Cliente A"


def test_password_env_missing_raises(monkeypatch):
    monkeypatch.delenv("ESXI_B_PASSWORD", raising=False)
    with pytest.raises(ConfigError, match="ESXI_B_PASSWORD"):
        FleetConfig.from_dict({
            "hosts": [{"id": "b", "host": "10.0.0.20", "user": "u",
                       "password_env": "ESXI_B_PASSWORD"}],
        })


def test_duplicate_id_is_rejected(monkeypatch):
    monkeypatch.setenv("ESXI_A_PASSWORD", "x")
    with pytest.raises(ConfigError, match="duplicado"):
        FleetConfig.from_dict({
            "hosts": [
                {"id": "a", "host": "10.0.0.1", "user": "u"},
                {"id": "a", "host": "10.0.0.2", "user": "u"},
            ],
        })


def test_empty_hosts_is_rejected():
    with pytest.raises(ConfigError, match="no hay hosts"):
        FleetConfig.from_dict({"hosts": []})


def test_unknown_host_error_lists_known(monkeypatch):
    monkeypatch.setenv("ESXI_A_PASSWORD", "x")
    cfg = FleetConfig.from_dict({
        "hosts": [{"id": "a", "host": "10.0.0.1", "user": "u"}],
    })
    with pytest.raises(KeyError, match="a"):
        cfg.by_id("zzz")
