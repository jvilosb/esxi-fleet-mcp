"""Fan-out concurrente sobre la flota: una llamada, todos los hosts."""

from __future__ import annotations

import contextlib
import socket
import ssl
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, wait
from typing import Any

from pyVim.connect import Disconnect, SmartConnect

from . import collect
from .config import FleetConfig, HostConfig


class HostSession:
    """Una sesión SOAP por host, reutilizada y protegida con lock."""

    def __init__(self, cfg: HostConfig):
        self.cfg = cfg
        self.lock = threading.Lock()
        self._si: Any = None

    def _ssl_context(self) -> ssl.SSLContext:
        if self.cfg.verify_ssl:
            return ssl.create_default_context(cafile=self.cfg.ca_bundle or None)
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def connect(self) -> Any:
        if self._si is not None:
            try:
                if self._si.content.sessionManager.currentSession:
                    return self._si
            except Exception:  # noqa: BLE001
                self._si = None
        self._si = SmartConnect(
            host=self.cfg.host,
            user=self.cfg.user,
            pwd=self.cfg.password,
            port=self.cfg.port,
            sslContext=self._ssl_context(),
            httpConnectionTimeout=int(self.cfg.timeout),
        )
        return self._si

    def content(self) -> Any:
        return self.connect().RetrieveContent()

    def close(self) -> None:
        if self._si is not None:
            with contextlib.suppress(Exception):
                Disconnect(self._si)
            self._si = None


class Fleet:
    def __init__(self, config: FleetConfig):
        self.config = config
        self._sessions = {h.id: HostSession(h) for h in config.hosts}
        self._cache: dict[str, tuple[float, Any]] = {}
        self._cache_lock = threading.Lock()
        # pyVmomi acepta httpConnectionTimeout por conexión; esto es el respaldo.
        socket.setdefaulttimeout(max(h.timeout for h in config.hosts))

    # ------------------------------------------------------------------ utilidades

    def _cached(self, key: str, ttl: float, fn: Callable[[], Any]) -> Any:
        if ttl <= 0:
            return fn()
        now = time.monotonic()
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit and now - hit[0] < ttl:
                return hit[1]
        value = fn()
        with self._cache_lock:
            self._cache[key] = (time.monotonic(), value)
        return value

    def hosts(self, host_ids: list[str] | None = None) -> list[HostConfig]:
        if not host_ids:
            return list(self.config.hosts)
        wanted = set(host_ids)
        return [h for h in self.config.hosts if h.id in wanted]

    def run_all(self, fn: Callable[[Any], Any], host_ids: list[str] | None = None,
                cache_key: str | None = None, ttl: float = 0) -> list[dict[str, Any]]:
        targets = self.hosts(host_ids)
        if not targets:
            return []

        def one(host: HostConfig) -> dict[str, Any]:
            meta = {"host_id": host.id, "client": host.client, "site": host.site}
            session = self._sessions[host.id]

            def call() -> dict[str, Any]:
                with session.lock:
                    data = fn(session.content())
                if isinstance(data, dict):
                    return {**meta, **data}
                return {**meta, "items": data}

            try:
                if cache_key:
                    return {"ok": True, **self._cached(f"{cache_key}:{host.id}", ttl, call)}
                return {"ok": True, **call()}
            except Exception as exc:  # noqa: BLE001
                return {
                    "ok": False,
                    **meta,
                    "error": f"{type(exc).__name__}: {exc}",
                }

        workers = min(self.config.max_workers, len(targets))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="esxi") as pool:
            futures = {pool.submit(one, host): host for host in targets}
            done, _pending = wait(futures, timeout=max(h.timeout for h in targets) + 10)
            results = []
            for future, host in futures.items():
                if future in done:
                    results.append(future.result())
                else:
                    results.append({
                        "ok": False, "host_id": host.id, "client": host.client,
                        "site": host.site, "error": "timeout esperando al host",
                    })
            return results

    # ------------------------------------------------------------------ consultas

    def overview(self, refresh: bool = False) -> list[dict[str, Any]]:
        return self.run_all(
            collect.overview,
            cache_key=None if refresh else "overview",
            ttl=0 if refresh else self.config.cache_ttl,
        )

    def vms(self, host_ids: list[str] | None = None) -> list[dict[str, Any]]:
        return self.run_all(collect.vm_list, host_ids=host_ids)

    def datastores(self, host_ids: list[str] | None = None) -> list[dict[str, Any]]:
        return self.run_all(collect.datastore_list, host_ids=host_ids)

    def snapshots(self, host_ids: list[str] | None = None) -> list[dict[str, Any]]:
        return self.run_all(collect.snapshot_list, host_ids=host_ids)

    def events(self, hours: int = 24, level: str = "warning",
               host_ids: list[str] | None = None) -> list[dict[str, Any]]:
        return self.run_all(
            lambda content: collect.events(content, hours=hours, level=level),
            host_ids=host_ids,
        )

    def health(self, host_ids: list[str] | None = None) -> list[dict[str, Any]]:
        return self.run_all(collect.health, host_ids=host_ids)

    def host_detail(self, host_id: str) -> dict[str, Any]:
        results = self.run_all(collect.host_detail, host_ids=[host_id])
        return results[0] if results else {"ok": False, "error": "host no encontrado"}

    def vm_detail(self, host_id: str, vm_name: str) -> dict[str, Any]:
        results = self.run_all(
            lambda content: collect.vm_detail(content, vm_name), host_ids=[host_id],
        )
        if not results:
            return {"ok": False, "error": "host no encontrado"}
        return results[0]

    def close(self) -> None:
        for session in self._sessions.values():
            session.close()


def summarize(results: list[dict[str, Any]], started: float) -> dict[str, Any]:
    ok = [r for r in results if r.get("ok")]
    failed = [r for r in results if not r.get("ok")]
    return {
        "ok": not failed,
        "hosts_total": len(results),
        "hosts_ok": len(ok),
        "hosts_failed": len(failed),
        "duration_s": round(time.monotonic() - started, 2),
        "failed": [
            {"host_id": r.get("host_id"), "client": r.get("client"), "error": r.get("error")}
            for r in failed
        ],
    }
