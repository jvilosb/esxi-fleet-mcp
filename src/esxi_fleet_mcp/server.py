"""Servidor MCP de solo lectura para una flota multi-cliente de ESXi.

Una sola llamada recorre todos los hosts en paralelo (las VPN del servidor MCP
hacen el enrutado) y devuelve resultados parciales si algún cliente no responde.
"""

from __future__ import annotations

import os
import threading
import time
from typing import Annotated, Any

from fastmcp import FastMCP
from pydantic import Field

from .config import FleetConfig
from .fleet import Fleet, summarize

INSTRUCTIONS = """\
Acceso de SOLO LECTURA a una flota de hosts VMware ESXi de varios clientes/sedes.

Cada herramienta "fleet_*" consulta todos los hosts en paralelo en una sola
llamada y devuelve un resumen con hosts_ok/hosts_failed. Si un cliente está
caído (VPN, host apagado), el resto se devuelve igualmente y el fallo aparece en
`summary.failed`: no reintentes en bucle, informa del host afectado.

Empieza por `list_hosts` para saber qué hosts hay, y por `fleet_overview` para el
estado general. Usa `host_detail` o `vm_detail` solo cuando necesites profundizar.

No existe ninguna herramienta de escritura: no se puede encender, apagar,
borrar, crear ni reconfigurar nada.
"""

mcp = FastMCP(name="esxi-fleet", instructions=INSTRUCTIONS)

_fleet: Fleet | None = None
_lock = threading.Lock()


def _get_fleet() -> Fleet:
    global _fleet
    with _lock:
        if _fleet is None:
            _fleet = Fleet(FleetConfig.load())
        return _fleet


def _error(exc: Exception) -> dict[str, Any]:
    return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def _flat(results: list[dict[str, Any]], key: str = "items") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for result in results:
        if not result.get("ok"):
            continue
        meta = {k: result.get(k) for k in ("host_id", "client", "site")}
        for item in result.get(key) or []:
            out.append({**meta, **item})
    return out


def _clean(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Quita las claves internas de los resultados por host."""
    cleaned = []
    for result in results:
        cleaned.append({k: v for k, v in result.items() if k != "items"})
    return cleaned


@mcp.tool
def list_hosts() -> dict[str, Any]:
    """Hosts registrados: id, cliente, sede, dirección y si verifican TLS."""
    try:
        fleet = _get_fleet()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return {
        "ok": True,
        "count": len(fleet.config.hosts),
        "hosts": [
            {
                "host_id": h.id,
                "client": h.client,
                "site": h.site,
                "host": h.host,
                "port": h.port,
                "user": h.user,
                "verify_ssl": h.verify_ssl,
                "tags": list(h.tags),
            }
            for h in fleet.config.hosts
        ],
    }


@mcp.tool
def fleet_overview(
    refresh: Annotated[bool, Field(description="Ignorar la caché y consultar ahora")] = False,
) -> dict[str, Any]:
    """Estado de todos los hosts en una llamada: CPU, RAM, VMs, datastores y sensores.

    Es la consulta insignia del multi-sitio: abre una sesión por host en paralelo.
    """
    started = time.monotonic()
    try:
        fleet = _get_fleet()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    results = fleet.overview(refresh=refresh)
    return {
        "ok": all(r.get("ok") for r in results),
        "summary": summarize(results, started),
        "hosts": results,
    }


@mcp.tool
def fleet_vms(
    host_ids: Annotated[list[str] | None, Field(description="Limitar a estos ids de host")] = None,
    power: Annotated[str | None, Field(description="poweredOn | poweredOff | suspended")] = None,
    name_filter: Annotated[str | None, Field(description="Subcadena del nombre de la VM")] = None,
) -> dict[str, Any]:
    """VMs de toda la flota, con cliente, sede, host, estado y recursos."""
    started = time.monotonic()
    try:
        fleet = _get_fleet()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    results = fleet.vms(host_ids=host_ids)
    items = _flat(results)
    if power:
        items = [vm for vm in items if vm.get("power") == power]
    if name_filter:
        needle = name_filter.lower()
        items = [vm for vm in items if needle in str(vm.get("name") or "").lower()]
    items.sort(key=lambda vm: (str(vm.get("client") or ""), str(vm.get("name") or "")))
    return {
        "ok": all(r.get("ok") for r in results),
        "summary": summarize(results, started),
        "count": len(items),
        "vms": items,
    }


@mcp.tool
def fleet_datastores(
    host_ids: Annotated[list[str] | None, Field(description="Limitar a estos ids de host")] = None,
    max_free_pct: Annotated[float | None, Field(description="Solo los que tengan menos libre que esto")] = None,
) -> dict[str, Any]:
    """Datastores de toda la flota, con capacidad, libre y porcentaje usado."""
    started = time.monotonic()
    try:
        fleet = _get_fleet()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    results = fleet.datastores(host_ids=host_ids)
    items = _flat(results)
    if max_free_pct is not None:
        items = [
            ds for ds in items
            if ds.get("used_pct") is not None and 100 - float(ds["used_pct"]) < max_free_pct
        ]
    items.sort(key=lambda ds: float(ds.get("used_pct") or 0), reverse=True)
    return {
        "ok": all(r.get("ok") for r in results),
        "summary": summarize(results, started),
        "count": len(items),
        "datastores": items,
    }


@mcp.tool
def fleet_snapshots(
    host_ids: Annotated[list[str] | None, Field(description="Limitar a estos ids de host")] = None,
    older_than_days: Annotated[float, Field(description="Solo snapshots más antiguos")] = 0,
) -> dict[str, Any]:
    """Snapshots de toda la flota, con antigüedad y VM afectada."""
    started = time.monotonic()
    try:
        fleet = _get_fleet()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    results = fleet.snapshots(host_ids=host_ids)
    items = _flat(results)
    if older_than_days > 0:
        items = [s for s in items if (s.get("age_days") or 0) >= older_than_days]
    items.sort(key=lambda s: float(s.get("age_days") or 0), reverse=True)
    return {
        "ok": all(r.get("ok") for r in results),
        "summary": summarize(results, started),
        "count": len(items),
        "snapshots": items,
    }


@mcp.tool
def fleet_events(
    host_ids: Annotated[list[str] | None, Field(description="Limitar a estos ids de host")] = None,
    hours: Annotated[int, Field(description="Ventana en horas")] = 24,
    level: Annotated[str, Field(description="error | warning | info")] = "warning",
    limit: Annotated[int, Field(description="Máximo por host")] = 50,
) -> dict[str, Any]:
    """Eventos recientes de todos los hosts (errores, alarmas, tareas, logins)."""
    started = time.monotonic()
    try:
        fleet = _get_fleet()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    results = fleet.events(hours=hours, level=level, host_ids=host_ids)
    items = _flat(results)
    items.sort(key=lambda e: (str(e.get("client") or ""), str(e.get("time") or "")), reverse=False)
    return {
        "ok": all(r.get("ok") for r in results),
        "summary": summarize(results, started),
        "count": len(items),
        "events": items[: max(1, limit) * max(1, len(results))],
    }


@mcp.tool
def fleet_health(
    host_ids: Annotated[list[str] | None, Field(description="Limitar a estos ids de host")] = None,
) -> dict[str, Any]:
    """Sensores de hardware (temperaturas, ventiladores, fuentes) que no están en verde."""
    started = time.monotonic()
    try:
        fleet = _get_fleet()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    results = fleet.health(host_ids=host_ids)
    items = _flat(results, key="sensors")
    return {
        "ok": all(r.get("ok") for r in results),
        "summary": summarize(results, started),
        "count": len(items),
        "sensors": items,
    }


@mcp.tool
def host_detail(
    host_id: Annotated[str, Field(description="Id del host (ver list_hosts)")],
) -> dict[str, Any]:
    """Detalle de un host: hardware, BIOS, uptime, NICs y datastores."""
    try:
        fleet = _get_fleet()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return fleet.host_detail(host_id)


@mcp.tool
def vm_detail(
    host_id: Annotated[str, Field(description="Id del host")],
    vm_name: Annotated[str, Field(description="Nombre exacto o parcial de la VM")],
) -> dict[str, Any]:
    """Detalle de una VM: estado, recursos, IP, discos y snapshots."""
    try:
        fleet = _get_fleet()
    except Exception as exc:  # noqa: BLE001
        return _error(exc)
    return fleet.vm_detail(host_id, vm_name)


def main() -> None:
    transport = os.getenv("ESXI_MCP_TRANSPORT", "stdio").lower()
    if transport in {"http", "streamable-http", "streamable_http"}:
        mcp.run(
            transport="http",
            host=os.getenv("ESXI_MCP_HOST", "127.0.0.1"),
            port=int(os.getenv("ESXI_MCP_PORT", "8766")),
        )
    else:
        mcp.run()


if __name__ == "__main__":
    main()
