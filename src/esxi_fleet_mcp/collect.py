"""Lecturas de inventario y estado. Solo propiedades y consultas: nada escribe."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
from typing import Any

from pyVmomi import vim

from .fmt import age_days, attr, human_bytes, iso, pct, uptime


def _view(content: Any, vim_type: Any) -> list[Any]:
    view = content.viewManager.CreateContainerView(content.rootFolder, [vim_type], True)
    try:
        return list(view.view)
    finally:
        with contextlib.suppress(Exception):
            view.Destroy()


def hosts(content: Any) -> list[Any]:
    return _view(content, vim.HostSystem)


def vms(content: Any) -> list[Any]:
    return _view(content, vim.VirtualMachine)


def datastores(content: Any) -> list[Any]:
    return _view(content, vim.Datastore)


def _host_ref(content: Any) -> Any:
    items = hosts(content)
    return items[0] if items else None


def _host_summary(host: Any) -> dict[str, Any]:
    hw = attr(host, "hardware", default=None)
    quick = attr(host, "summary", "quickStats", default=None)
    cpu_total_mhz = None
    cores = attr(hw, "cpuInfo", "numCpuCores")
    mhz = attr(hw, "cpuInfo", "hz")
    if cores and mhz:
        cpu_total_mhz = int(mhz) // 1_000_000 * int(cores)
    mem_total = attr(hw, "memorySize")
    cpu_used = attr(quick, "overallCpuUsage")
    mem_used_mb = attr(quick, "overallMemoryUsage")
    mem_used = int(mem_used_mb) * 1024 * 1024 if mem_used_mb else None

    return {
        "host": attr(host, "name"),
        "vendor": attr(hw, "systemInfo", "vendor"),
        "model": attr(hw, "systemInfo", "model"),
        "serial": attr(hw, "systemInfo", "serialNumber"),
        "esxi_version": attr(host, "config", "product", "version"),
        "esxi_build": attr(host, "config", "product", "build"),
        "uptime": uptime(attr(quick, "uptime")),
        "connection": str(attr(host, "runtime", "connectionState")),
        "maintenance": attr(host, "runtime", "inMaintenanceMode"),
        "cpu": {
            "cores": cores,
            "threads": attr(hw, "cpuInfo", "numCpuThreads"),
            "mhz_total": cpu_total_mhz,
            "used_pct": pct(cpu_used, cpu_total_mhz),
        },
        "memory": {
            "total": human_bytes(mem_total),
            "used": human_bytes(mem_used),
            "used_pct": pct(mem_used, mem_total),
        },
    }


def overview(content: Any) -> dict[str, Any]:
    host = _host_ref(content)
    if host is None:
        raise RuntimeError("el endpoint no expone ningún HostSystem")

    vm_list = vms(content)
    ds_list = datastores(content)
    running = sum(1 for vm in vm_list if str(attr(vm, "runtime", "powerState")) == "poweredOn")
    ds_total = sum(int(attr(ds, "summary", "capacity") or 0) for ds in ds_list)
    ds_free = sum(int(attr(ds, "summary", "freeSpace") or 0) for ds in ds_list)
    sensors = _sensors(host)
    bad = [s for s in sensors if s["estado"] not in ("green", "yellow")]

    return {
        **_host_summary(host),
        "vms": {"total": len(vm_list), "running": running, "stopped": len(vm_list) - running},
        "datastores": {
            "count": len(ds_list),
            "total": human_bytes(ds_total),
            "free": human_bytes(ds_free),
            "used_pct": pct(ds_total - ds_free, ds_total),
        },
        "alarms": {"sensors_not_green": len(bad), "sensors_total": len(sensors)},
    }


def _vm_row(vm: Any, host_label: dict[str, Any] | None = None) -> dict[str, Any]:
    cfg = attr(vm, "config", default=None)
    quick = attr(vm, "summary", "quickStats", default=None)
    guest = attr(vm, "guest", default=None)
    row = {
        "name": attr(cfg, "name") or attr(vm, "name"),
        "power": str(attr(vm, "runtime", "powerState")),
        "vcpu": attr(cfg, "hardware", "numCPU"),
        "ram_mb": attr(cfg, "hardware", "memoryMB"),
        "cpu_used_mhz": attr(quick, "overallCpuUsage"),
        "guest_mem_used_mb": attr(quick, "guestMemoryUsage"),
        "tools": attr(guest, "toolsRunningStatus"),
        "ip": attr(guest, "ipAddress"),
        "guest_os": attr(cfg, "guestFullName"),
        "template": bool(attr(cfg, "template")),
        "host": attr(vm, "runtime", "host", "name"),
        "moid": attr(vm, "_moId"),
    }
    if host_label:
        row.update(host_label)
    return row


def vm_list(content: Any, host_label: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    return [_vm_row(vm, host_label) for vm in vms(content)]


def datastore_list(content: Any, host_label: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    out = []
    for ds in datastores(content):
        cap = attr(ds, "summary", "capacity")
        free = attr(ds, "summary", "freeSpace")
        out.append({
            **(host_label or {}),
            "name": attr(ds, "summary", "name") or attr(ds, "name"),
            "type": attr(ds, "summary", "type"),
            "accessible": attr(ds, "summary", "accessible"),
            "capacity": human_bytes(cap),
            "free": human_bytes(free),
            "used_pct": pct((cap or 0) - (free or 0), cap),
            "vms": len(attr(ds, "vm") or []),
        })
    return out


def _walk_snapshots(node: Any, vm_name: str, host_label: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for snap in node or []:
        created = attr(snap, "createTime")
        out.append({
            **host_label,
            "vm": vm_name,
            "name": attr(snap, "name"),
            "description": attr(snap, "description"),
            "created": iso(created),
            "age_days": age_days(created),
            "quiesced": bool(attr(snap, "quiesced")),
            "power_state": str(attr(snap, "state")),
        })
        out.extend(_walk_snapshots(attr(snap, "childSnapshotList"), vm_name, host_label))
    return out


def snapshot_list(content: Any, host_label: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    out = []
    for vm in vms(content):
        root = attr(vm, "snapshot", "rootSnapshotList")
        if root:
            out.extend(_walk_snapshots(root, attr(vm, "name"), host_label or {}))
    return out


def _sensors(host: Any) -> list[dict[str, Any]]:
    info = attr(host, "runtime", "healthSystemRuntime", "systemHealthInfo")
    out = []
    for sensor in attr(info, "numericSensorInfo") or []:
        reading = attr(sensor, "currentReading")
        modifier = attr(sensor, "unitModifier") or 0
        try:
            value = round(float(reading) * (10 ** int(modifier)), 2)
        except (TypeError, ValueError):
            value = None
        out.append({
            "name": attr(sensor, "name"),
            "tipo": attr(sensor, "sensorType"),
            "estado": str(attr(sensor, "healthState", "key") or "unknown"),
            "valor": value,
            "unidad": attr(sensor, "baseUnits"),
        })
    return out


def health(content: Any) -> dict[str, Any]:
    host = _host_ref(content)
    if host is None:
        raise RuntimeError("el endpoint no expone ningún HostSystem")
    sensors = _sensors(host)
    bad = [s for s in sensors if s["estado"] not in ("green", "unknown")]
    return {
        "sensors_total": len(sensors),
        "not_green": len(bad),
        "sensors": sorted(bad, key=lambda s: s["estado"])[:50] or sensors[:50],
    }


def events(content: Any, hours: int = 24, level: str = "warning",
           limit: int = 100) -> list[dict[str, Any]]:
    host = _host_ref(content)
    if host is None:
        return []
    begin = datetime.now(timezone.utc) - timedelta(hours=hours)
    flt = vim.event.EventFilterSpec(
        entity=vim.event.EventFilterSpec.ByEntity(entity=host, recursion="self"),
        time=vim.event.EventFilterSpec.ByTime(beginTime=begin, endTime=datetime.now(timezone.utc)),
    )
    collector = content.eventManager.CreateCollectorForEvents(filter=flt)
    try:
        raw = collector.ReadNextEvents(limit * 3) or []
    finally:
        with contextlib.suppress(Exception):
            collector.DestroyCollector()

    wanted = {"info", "warning", "error", "user"}
    if level == "error":
        wanted = {"error"}
    elif level == "warning":
        wanted = {"warning", "error"}

    out = []
    for event in raw:
        severity = str(attr(event, "severity") or "info").lower()
        if severity not in wanted:
            continue
        out.append({
            "time": iso(attr(event, "createdTime")),
            "severity": severity,
            "type": type(event).__name__,
            "message": attr(event, "fullFormattedMessage") or attr(event, "msg"),
            "user": attr(event, "userName"),
        })
    out.sort(key=lambda e: e.get("time") or "", reverse=True)
    return out[:limit]


def host_detail(content: Any) -> dict[str, Any]:
    host = _host_ref(content)
    if host is None:
        raise RuntimeError("el endpoint no expone ningún HostSystem")
    hw = attr(host, "hardware", default=None)
    return {
        **_host_summary(host),
        "bios": attr(hw, "biosInfo", "biosVersion"),
        "boot_time": iso(attr(host, "runtime", "bootTime")),
        "power_policy": attr(host, "config", "powerSystemInfo", "currentPolicy", "name"),
        "nics": [
            {
                "device": attr(nic, "device"),
                "speed_mbps": attr(nic, "linkSpeed", "speedMb"),
                "duplex": attr(nic, "linkSpeed", "duplex"),
                "mac": attr(nic, "mac"),
                "driver": attr(nic, "driver"),
            }
            for nic in attr(host, "config", "network", "pnic") or []
        ],
        "datastores": datastore_list(content),
    }


def _find_vm(content: Any, name: str) -> Any:
    wanted = name.strip().lower()
    exact = [vm for vm in vms(content) if str(attr(vm, "name")).lower() == wanted]
    if exact:
        return exact[0]
    partial = [vm for vm in vms(content) if wanted in str(attr(vm, "name")).lower()]
    if len(partial) == 1:
        return partial[0]
    if not partial:
        raise KeyError(f"VM no encontrada: {name}")
    raise KeyError(f"nombre ambiguo '{name}': {', '.join(str(attr(v, 'name')) for v in partial[:5])}")


def vm_detail(content: Any, name: str) -> dict[str, Any]:
    vm = _find_vm(content, name)
    cfg = attr(vm, "config", default=None)
    disks = []
    for device in attr(cfg, "hardware", "device") or []:
        if not isinstance(device, vim.vm.device.VirtualDisk):
            continue
        disks.append({
            "label": attr(device, "deviceInfo", "label"),
            "capacity": human_bytes(attr(device, "capacityInBytes")),
            "thin": bool(attr(device, "backing", "thinProvisioned")),
            "datastore": attr(device, "backing", "datastore", "name"),
        })
    root = attr(vm, "snapshot", "rootSnapshotList")
    return {
        **_vm_row(vm),
        "uuid": attr(cfg, "uuid"),
        "firmware": attr(cfg, "firmware"),
        "disks": disks,
        "snapshots": len(_walk_snapshots(root, str(attr(vm, "name")), {})),
        "annotation": attr(cfg, "annotation"),
        "host_moid": attr(vm, "runtime", "host", "_moId"),
    }
