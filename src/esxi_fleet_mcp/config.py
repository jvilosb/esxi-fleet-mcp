"""Configuración de la flota: registro de hosts y credenciales por entorno."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_CONFIG_PATHS = (
    Path("configs/hosts.yaml"),
    Path.home() / ".config" / "esxi-fleet" / "hosts.yaml",
)


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class HostConfig:
    id: str
    host: str
    user: str
    password: str
    port: int = 443
    client: str | None = None
    site: str | None = None
    verify_ssl: bool = False
    ca_bundle: str | None = None
    timeout: float = 20.0
    tags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def label(self) -> str:
        bits = [self.client, self.site, self.id]
        return " / ".join(b for b in bits if b)


@dataclass(frozen=True)
class FleetConfig:
    hosts: tuple[HostConfig, ...]
    max_workers: int = 8
    cache_ttl: float = 30.0

    def by_id(self, host_id: str) -> HostConfig:
        for host in self.hosts:
            if host.id == host_id:
                return host
        known = ", ".join(h.id for h in self.hosts)
        raise KeyError(f"host desconocido: {host_id}. Disponibles: {known}")

    @classmethod
    def load(cls, path: str | Path | None = None) -> FleetConfig:
        raw_path = path or os.getenv("ESXI_FLEET_CONFIG")
        config_path = Path(raw_path).expanduser() if raw_path else _first_existing()
        if config_path is None or not config_path.is_file():
            raise ConfigError(
                "No encuentro el registro de hosts. Define ESXI_FLEET_CONFIG o crea "
                "configs/hosts.yaml (ver configs/hosts.example.yaml)."
            )
        with open(config_path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
        return cls.from_dict(data, source=str(config_path))

    @classmethod
    def from_dict(cls, data: dict, source: str = "<dict>") -> FleetConfig:
        defaults = data.get("defaults") or {}
        entries = data.get("hosts") or []
        if not entries:
            raise ConfigError(f"{source}: no hay hosts definidos")

        hosts = []
        seen = set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ConfigError(f"{source}: cada host debe ser un mapa")
            host_id = str(entry.get("id") or entry.get("name") or "").strip()
            if not host_id:
                raise ConfigError(f"{source}: host sin 'id'")
            if host_id in seen:
                raise ConfigError(f"{source}: id duplicado '{host_id}'")
            seen.add(host_id)
            if not entry.get("host"):
                raise ConfigError(f"{source}: '{host_id}' sin 'host'")
            user = entry.get("user") or defaults.get("user")
            if not user:
                raise ConfigError(f"{source}: '{host_id}' sin 'user'")
            hosts.append(HostConfig(
                id=host_id,
                host=str(entry["host"]),
                user=str(user),
                password=_password(host_id, entry, defaults),
                port=int(entry.get("port") or defaults.get("port") or 443),
                client=entry.get("client"),
                site=entry.get("site"),
                verify_ssl=bool(entry.get("verify_ssl", defaults.get("verify_ssl", False))),
                ca_bundle=entry.get("ca_bundle") or defaults.get("ca_bundle"),
                timeout=float(entry.get("timeout") or defaults.get("timeout") or 20),
                tags=tuple(entry.get("tags") or ()),
            ))
        return cls(
            hosts=tuple(hosts),
            max_workers=int(data.get("max_workers") or 8),
            cache_ttl=float(data.get("cache_ttl") or 30),
        )


def _first_existing() -> Path | None:
    for candidate in DEFAULT_CONFIG_PATHS:
        if candidate.expanduser().is_file():
            return candidate.expanduser()
    return None


def _password(host_id: str, entry: dict, defaults: dict) -> str:
    """La contraseña nunca se guarda en el YAML: se referencia por variable."""
    if entry.get("password"):
        return str(entry["password"])  # permitido, pero desaconsejado
    env_name = entry.get("password_env") or defaults.get("password_env")
    if env_name:
        value = os.getenv(str(env_name))
        if value:
            return value
        raise ConfigError(f"falta la variable de entorno {env_name} para '{host_id}'")
    derived = f"ESXI_{host_id.upper().replace('-', '_').replace('.', '_')}_PASSWORD"
    value = os.getenv(derived) or os.getenv("ESXI_FLEET_PASSWORD")
    if value:
        return value
    raise ConfigError(
        f"sin contraseña para '{host_id}': define {derived} o usa 'password_env'"
    )
