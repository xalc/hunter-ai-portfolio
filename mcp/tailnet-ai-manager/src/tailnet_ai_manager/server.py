from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sqlite3
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse


CONFIG_PATH = Path(os.environ.get("TAILNET_INVENTORY_CONFIG", "/etc/tailnet-ai-manager/inventory.yaml"))
DEFAULT_SSH_USER = os.environ.get("TAILNET_DEFAULT_SSH_USER", "ubuntu")
COMMAND_TIMEOUT = int(os.environ.get("TAILNET_COMMAND_TIMEOUT", "15"))
VNSTAT_DB_PATH = Path(os.environ.get("TAILNET_VNSTAT_DB", "/var/lib/vnstat/vnstat.db"))
SAFE_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
ALLOWED_HTTP_HOSTS = [
    item.strip()
    for item in os.environ.get(
        "TAILNET_MCP_ALLOWED_HOSTS",
        "127.0.0.1:*,localhost:*,[::1]:*",
    ).split(",")
    if item.strip()
]


class InventoryError(RuntimeError):
    pass


@dataclass(frozen=True)
class Target:
    name: str
    dns_name: str
    ip: str
    local: bool
    ssh_user: str
    identity_file: str | None
    ssh_legacy_rsa: bool


def _run(argv: list[str], timeout: int = COMMAND_TIMEOUT) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(argv, text=True, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise InventoryError(f"command timed out after {timeout}s") from exc


def _json_command(argv: list[str]) -> dict[str, Any]:
    result = _run(argv)
    if result.returncode != 0:
        raise InventoryError(result.stderr.strip() or f"command failed: {argv[0]}")
    try:
        value = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise InventoryError(f"invalid JSON from {argv[0]}") from exc
    if not isinstance(value, dict):
        raise InventoryError(f"unexpected JSON shape from {argv[0]}")
    return value


def _config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return {"machines": {}, "services": []}
    data = yaml.safe_load(CONFIG_PATH.read_text()) or {}
    if not isinstance(data, dict):
        raise InventoryError("inventory config must be a mapping")
    data.setdefault("machines", {})
    data.setdefault("services", [])
    return data


def _status() -> dict[str, Any]:
    return _json_command(["tailscale", "status", "--json"])


def _machine_rows() -> list[dict[str, Any]]:
    status = _status()
    rows: list[dict[str, Any]] = []
    self_node = dict(status.get("Self") or {})
    self_node["IsSelf"] = True
    rows.append(self_node)
    for peer in (status.get("Peer") or {}).values():
        row = dict(peer)
        row["IsSelf"] = False
        rows.append(row)
    return rows


def _normal_dns(value: str) -> str:
    return value.rstrip(".")


def _target(machine: str | None) -> Target:
    requested = (machine or "local").strip().lower()
    cfg = _config().get("machines", {})
    for row in _machine_rows():
        ips = row.get("TailscaleIPs") or []
        dns_name = _normal_dns(str(row.get("DNSName") or ""))
        host_name = str(row.get("HostName") or "")
        dns_short = dns_name.split(".", 1)[0] if dns_name else ""
        candidates = {
            host_name.lower(), dns_name.lower(), dns_short.lower(),
            *(str(ip).lower() for ip in ips),
        }
        if row.get("IsSelf"):
            candidates.update({"local", "localhost", "self"})
        if requested not in candidates:
            continue
        machine_cfg = cfg.get(host_name, {}) if isinstance(cfg, dict) else {}
        ssh_user = str(machine_cfg.get("ssh_user") or DEFAULT_SSH_USER)
        if not SAFE_NAME.fullmatch(ssh_user):
            raise InventoryError(f"unsafe ssh_user configured for {host_name}")
        identity_file = machine_cfg.get("identity_file")
        if identity_file:
            identity_path = Path(str(identity_file))
            if not identity_path.is_absolute() or not identity_path.is_file():
                raise InventoryError(f"invalid identity_file configured for {host_name}")
            identity_file = str(identity_path)
        ipv4 = next((str(ip) for ip in ips if ":" not in str(ip)), "")
        return Target(
            host_name, dns_name or host_name, ipv4, bool(row.get("IsSelf")),
            ssh_user, str(identity_file) if identity_file else None,
            bool(machine_cfg.get("ssh_legacy_rsa", False)),
        )
    raise InventoryError(f"unknown tailnet machine: {machine}")


def _execute(target: Target, script: str, timeout: int = COMMAND_TIMEOUT) -> dict[str, Any]:
    if target.local:
        argv = ["bash", "-lc", script]
    else:
        destination = f"{target.ssh_user}@{target.ip}"
        argv = [
            "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            "-o", "StrictHostKeyChecking=accept-new",
        ]
        if target.identity_file:
            argv.extend(["-i", target.identity_file])
        if target.ssh_legacy_rsa:
            argv.extend([
                "-o", "HostKeyAlgorithms=+ssh-rsa",
                "-o", "PubkeyAcceptedAlgorithms=+ssh-rsa",
            ])
        argv.extend([destination, "--", script])
    result = _run(argv, timeout=timeout)
    return {
        "ok": result.returncode == 0,
        "exit_code": result.returncode,
        "stdout": result.stdout.strip(),
        "stderr": result.stderr.strip(),
        "target": target.name,
        "transport": "local" if target.local else "ssh",
    }


def _parse_json_lines(text: str) -> list[Any]:
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            rows.append({"raw": line})
    return rows


def _parse_ss(text: str) -> list[dict[str, Any]]:
    rows = []
    pattern = re.compile(
        r"^(?P<proto>\S+)\s+\S+\s+\S+\s+\S+\s+"
        r"(?P<local>\S+)\s+\S+(?:\s+(?P<process>.*))?$"
    )
    for line in text.splitlines():
        match = pattern.match(line.strip())
        if not match:
            continue
        local = match.group("local")
        host, _, port = local.rpartition(":")
        rows.append({
            "protocol": match.group("proto"),
            "address": host.strip("[]"),
            "port": int(port) if port.isdigit() else port,
            "process": match.group("process") or "",
        })
    return rows


def _public_machine(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": row.get("HostName"),
        "dns_name": _normal_dns(str(row.get("DNSName") or "")),
        "tailscale_ips": row.get("TailscaleIPs") or [],
        "online": bool(row.get("Online")) or bool(row.get("IsSelf")),
        "active": bool(row.get("Active")),
        "os": row.get("OS"),
        "is_self": bool(row.get("IsSelf")),
        "exit_node": bool(row.get("ExitNode")),
        "can_be_exit_node": bool(row.get("ExitNodeOption")),
        "routes": row.get("PrimaryRoutes") or [],
        "relay": row.get("Relay"),
        "current_address": row.get("CurAddr"),
        "last_seen": row.get("LastSeen"),
        "key_expiry": row.get("KeyExpiry"),
    }


def _machine_config(target: Target) -> dict[str, Any]:
    machines = _config().get("machines", {})
    value = machines.get(target.name, {}) if isinstance(machines, dict) else {}
    return value if isinstance(value, dict) else {}


def _human_bytes(value: int | float) -> str:
    amount = float(value)
    units = ("B", "KiB", "MiB", "GiB", "TiB", "PiB")
    for unit in units:
        if abs(amount) < 1024 or unit == units[-1]:
            return f"{amount:.1f} {unit}"
        amount /= 1024
    return f"{amount:.1f} PiB"


def _compact_machine(row: dict[str, Any]) -> dict[str, Any]:
    """Keep the fields needed to identify and select a machine."""
    ips = row.get("tailscale_ips") or []
    roles = []
    if row.get("is_self"):
        roles.append("mcp-host")
    if row.get("exit_node"):
        roles.append("exit-node")
    elif row.get("can_be_exit_node"):
        roles.append("exit-node-capable")
    if row.get("routes"):
        roles.append("subnet-router")
    return {
        "name": row.get("name"),
        "dns_name": row.get("dns_name"),
        "tailscale_ip": next((ip for ip in ips if ":" not in str(ip)), ips[0] if ips else ""),
        "online": row.get("online"),
        "os": row.get("os"),
        "roles": roles,
    }


def _compact_container(row: dict[str, Any]) -> dict[str, Any]:
    """Keep routine container-list output short while retaining identity and exposure."""
    result = {
        "name": row.get("Names"),
        "state": row.get("State"),
    }
    published_ports = []
    for item in str(row.get("Ports") or "").split(","):
        item = item.strip()
        if "->" not in item:
            continue
        source, destination = item.split("->", 1)
        host_port = source.rsplit(":", 1)[-1].strip("[]")
        protocol = destination.rsplit("/", 1)[-1] if "/" in destination else "tcp"
        endpoint = f"{host_port}/{protocol}"
        if endpoint not in published_ports:
            published_ports.append(endpoint)
    if published_ports:
        result["published_ports"] = published_ports
    status = str(row.get("Status") or "").lower()
    if "(healthy)" in status:
        result["health"] = "healthy"
    elif "(unhealthy)" in status:
        result["health"] = "unhealthy"
    return result


def _compact_compose_project(row: Any) -> dict[str, Any]:
    if not isinstance(row, dict):
        return {"name": str(row)}
    return {
        "name": row.get("Name") or row.get("name"),
        "status": row.get("Status") or row.get("status"),
    }


def _application_systemd_units(rows: list[dict[str, Any]]) -> list[str]:
    """Hide routine OS plumbing from the default deployed-service inventory."""
    baseline_prefixes = (
        "cron.", "dbus.", "getty@", "irqbalance.", "iscsid.", "multipathd.",
        "networkd-dispatcher.", "packagekit.", "polkit.", "rpcbind.", "rsyslog.",
        "serial-getty@", "snap.cups.", "snap.oracle-cloud-agent.", "snapd.", "ssh.",
        "systemd-", "udisks2.", "unattended-upgrades.", "user@",
    )
    return [
        str(item.get("unit"))
        for item in rows
        if item.get("unit") and not str(item["unit"]).startswith(baseline_prefixes)
    ]


def _compact_traffic_row(row: dict[str, Any], include_lifetime: bool = False) -> dict[str, Any]:
    """Remove duplicate raw-byte fields from the default traffic response."""
    result = {
        "machine": row.get("machine"),
        "source": row.get("source"),
        "interface": row.get("interface"),
        "timezone": row.get("timezone"),
        "updated_at": row.get("updated_at"),
        "periods": [
            {
                "start": item.get("start"),
                "rx": item.get("rx_human"),
                "tx": item.get("tx_human"),
                "total": item.get("total_human"),
            }
            for item in row.get("periods", [])
        ],
    }
    if include_lifetime:
        lifetime = row.get("lifetime") or {}
        result["lifetime"] = {
            "rx": lifetime.get("rx_human"),
            "tx": lifetime.get("tx_human"),
            "total": lifetime.get("total_human"),
        }
    return result


def _traffic_targets(machine: str) -> list[Target]:
    if machine.lower() != "all":
        return [_target(machine)]
    targets = []
    configured = _config().get("machines", {})
    for row in _machine_rows():
        name = str(row.get("HostName") or "")
        item = configured.get(name, {}) if isinstance(configured, dict) else {}
        if isinstance(item, dict) and item.get("vnstat_interface"):
            targets.append(_target(name))
    return targets


def _vnstat_rows(target: Target, period: str, limit: int) -> dict[str, Any]:
    cfg = _machine_config(target)
    interface = str(cfg.get("vnstat_interface") or "")
    if not SAFE_NAME.fullmatch(interface):
        raise InventoryError(f"no valid vnStat interface configured for {target.name}")
    if not VNSTAT_DB_PATH.is_file():
        raise InventoryError(f"vnStat database not found: {VNSTAT_DB_PATH}")
    uri = f"file:{VNSTAT_DB_PATH}?mode=ro"
    with sqlite3.connect(uri, uri=True, timeout=3) as con:
        meta = con.execute(
            "SELECT alias, updated, rxtotal, txtotal FROM interface WHERE name = ?",
            (interface,),
        ).fetchone()
        if meta is None:
            raise InventoryError(f"vnStat interface {interface} is not present")
        rows = con.execute(
            f"SELECT date, rx, tx FROM {period} "
            "WHERE interface = (SELECT id FROM interface WHERE name = ?) "
            "ORDER BY date DESC LIMIT ?",
            (interface, limit),
        ).fetchall()
    alias, updated, rx_total, tx_total = meta
    return {
        "machine": target.name,
        "dns_name": target.dns_name,
        "source": "vnstat-central",
        "interface": interface,
        "alias": alias,
        "timezone": cfg.get("traffic_timezone", "unknown"),
        "updated_at": updated,
        "lifetime": {
            "rx_bytes": rx_total, "tx_bytes": tx_total,
            "total_bytes": rx_total + tx_total,
            "rx_human": _human_bytes(rx_total), "tx_human": _human_bytes(tx_total),
            "total_human": _human_bytes(rx_total + tx_total),
        },
        "periods": [
            {
                "start": date, "rx_bytes": rx, "tx_bytes": tx, "total_bytes": rx + tx,
                "rx_human": _human_bytes(rx), "tx_human": _human_bytes(tx),
                "total_human": _human_bytes(rx + tx),
            }
            for date, rx, tx in rows
        ],
    }


mcp = FastMCP(
    "Tailnet Inventory",
    instructions=(
        "Inspect Tailscale machines and their read-only network, service, Docker, and traffic data. "
        "Answer in the user's language and lead with the direct result. Routine answers should be "
        "1-3 sentences or at most 5 short bullets. Call the narrowest tool and only the minimum tools "
        "needed: do not call inspect_machine for a narrow question, and do not combine traffic_overview "
        "with traffic_history or tailscale_traffic unless the user explicitly asks for both WAN and "
        "Tailscale counters. Do not enumerate every field or historical period unless asked. For traffic, "
        "mention source, interface, timezone, and update time once, then report human-readable values only. "
        "Do not add greetings, report-style headings, methodology, speculative causes, or unsolicited advice. "
        "Use detail=true only when the user asks for complete raw details."
    ),
    json_response=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=ALLOWED_HTTP_HOSTS,
        allowed_origins=[],
    ),
)


@mcp.tool()
def list_machines(online_only: bool = False, detail: bool = False) -> dict[str, Any]:
    """List tailnet machines for name resolution. Default output is compact; use detail=true only for routes, relay, addresses, and timestamps."""
    machines = [_public_machine(row) for row in _machine_rows()]
    if online_only:
        machines = [row for row in machines if row["online"]]
    if not detail:
        machines = [_compact_machine(row) for row in machines]
    return {"count": len(machines), "machines": machines}


@mcp.tool()
def machine_network(machine: str = "local") -> dict[str, Any]:
    """Inspect raw interfaces, routes, DNS, and local Tailscale state. Use only for a specific networking question, not routine service or traffic queries."""
    target = _target(machine)
    script = """set -o pipefail
printf '%s\\n' '@@ADDR@@'
ip -j address show 2>/dev/null || true
printf '%s\\n' '@@ROUTE@@'
ip -j route show table all 2>/dev/null || true
printf '%s\\n' '@@DNS@@'
(resolvectl status 2>/dev/null || cat /etc/resolv.conf 2>/dev/null) | head -200
printf '%s\\n' '@@TAILSCALE@@'
tailscale status --json 2>/dev/null || true
"""
    return _execute(target, script)


@mcp.tool()
def list_containers(
    machine: str = "local",
    include_stopped: bool = False,
    detail: bool = False,
) -> dict[str, Any]:
    """List Docker containers and Compose projects. Defaults to running containers and compact fields; pass include_stopped=true or detail=true only when asked."""
    target = _target(machine)
    all_flag = "-a" if include_stopped else ""
    script = f"""set -o pipefail
command -v docker >/dev/null 2>&1 || {{ echo 'docker not installed' >&2; exit 127; }}
docker ps {all_flag} --no-trunc --format '{{{{json .}}}}'
printf '%s\\n' '@@COMPOSE@@'
docker compose ls --format json 2>/dev/null || true
"""
    result = _execute(target, script)
    stdout = result.pop("stdout")
    before, marker, after = stdout.partition("@@COMPOSE@@")
    raw_containers = _parse_json_lines(before.strip())
    allowed = ("ID", "Names", "Image", "State", "Status", "Ports", "Networks", "RunningFor", "CreatedAt")
    result["containers"] = [
        {key: row.get(key) for key in allowed if row.get(key) not in (None, "")}
        if isinstance(row, dict) else {"raw": str(row)}
        for row in raw_containers
    ]
    if marker and after.strip():
        try:
            result["compose_projects"] = json.loads(after.strip())
        except json.JSONDecodeError:
            result["compose_projects"] = _parse_json_lines(after.strip())
    else:
        result["compose_projects"] = []
    if not detail:
        result["containers"] = [
            _compact_container(row) if isinstance(row, dict) else row
            for row in result["containers"]
        ]
        result["compose_projects"] = [
            _compact_compose_project(row) for row in result["compose_projects"]
        ]
    result["count"] = len(result["containers"])
    if not detail:
        compact_result = {
            "machine": target.name,
            "ok": result.get("ok"),
            "count": result["count"],
            "containers": result["containers"],
            "compose_projects": result["compose_projects"],
        }
        if result.get("stderr"):
            compact_result["error"] = result["stderr"]
        return compact_result
    return result


@mcp.tool()
def list_listening_ports(machine: str = "local") -> dict[str, Any]:
    """List TCP and UDP listeners. Use only when the user asks about ports or exposure; summarize matching ports instead of reciting every listener."""
    target = _target(machine)
    result = _execute(target, "ss -H -lntup 2>/dev/null || ss -H -lnt 2>/dev/null")
    stdout = result.pop("stdout")
    result["listeners"] = _parse_ss(stdout)
    result["count"] = len(result["listeners"])
    return result


@mcp.tool()
def list_running_services(machine: str = "local") -> dict[str, Any]:
    """List all running systemd units. Use only for a systemd-specific question; report the relevant units instead of reading the full list aloud."""
    target = _target(machine)
    script = "systemctl list-units --type=service --state=running --no-legend --no-pager 2>/dev/null"
    result = _execute(target, script)
    stdout = result.pop("stdout")
    services = []
    for line in stdout.splitlines():
        parts = line.split(None, 4)
        if len(parts) >= 4:
            services.append({
                "unit": parts[0], "load": parts[1], "active": parts[2],
                "sub": parts[3], "description": parts[4] if len(parts) > 4 else "",
            })
    result["services"] = services
    result["count"] = len(services)
    return result


@mcp.tool()
def list_services(machine: str = "local", detail: bool = False) -> dict[str, Any]:
    """List user-facing services on one machine. Default output keeps tailnet-visible listeners, running containers, and counts; use detail=true for loopback listeners and every systemd unit."""
    target = _target(machine)
    ports = list_listening_ports(target.name)
    containers = list_containers(target.name, include_stopped=detail, detail=detail)
    systemd = list_running_services(target.name)
    cfg_services = [
        item for item in _config().get("services", [])
        if isinstance(item, dict) and str(item.get("machine", "local")).lower() in {
            target.name.lower(), target.dns_name.lower(), "local" if target.local else ""
        }
    ]
    annotations = {
        (str(item.get("protocol", "tcp")), int(item.get("port", 0))): item
        for item in cfg_services
    }
    discovered = []
    for listener in ports.get("listeners", []):
        key = ("udp" if str(listener["protocol"]).startswith("udp") else "tcp", listener["port"])
        note = annotations.get(key, {})
        address = listener["address"]
        tailnet_visible = address in {"0.0.0.0", "::", "*", target.ip} or address.startswith("fd7a:")
        discovered.append({
            "name": note.get("name") or listener.get("process") or f"{key[0]}-{key[1]}",
            "protocol": key[0],
            "port": key[1],
            "bind_address": address,
            "process": listener.get("process", ""),
            "tailnet_visible": tailnet_visible,
            "url": note.get("url"),
            "description": note.get("description"),
            "annotated": bool(note),
        })
    if detail:
        visible_services = discovered
        unannotated_ports = []
    else:
        visible_services = []
        unannotated_ports = []
        seen = set()
        seen_ports = set()
        for service in discovered:
            if not service.get("tailnet_visible") and not service.get("annotated"):
                continue
            if not service.get("annotated"):
                port_key = (service.get("protocol"), service.get("port"))
                if port_key not in seen_ports:
                    seen_ports.add(port_key)
                    unannotated_ports.append(f"{service.get('port')}/{service.get('protocol')}")
                continue
            key = (service.get("protocol"), service.get("port"))
            if key in seen:
                continue
            seen.add(key)
            item = {
                "name": service.get("name"),
                "endpoint": service.get("url") or f"{target.dns_name}:{service.get('port')}",
                "protocol": service.get("protocol"),
                "port": service.get("port"),
            }
            if service.get("description"):
                item["description"] = service["description"]
            visible_services.append(item)
    result = {
        "machine": target.name,
        "dns_name": target.dns_name,
        "tailscale_ip": target.ip,
        "services": visible_services,
        "unannotated_tailnet_ports": sorted(unannotated_ports),
        "containers": containers.get("containers", []),
        "compose_projects": containers.get("compose_projects", []),
        "application_systemd_units": _application_systemd_units(systemd.get("services", [])),
        "counts": {
            "services": len(visible_services),
            "unannotated_tailnet_ports": len(unannotated_ports),
            "containers": len(containers.get("containers", [])),
            "compose_projects": len(containers.get("compose_projects", [])),
            "running_systemd_services": len(systemd.get("services", [])),
        },
        "errors": [
            x for x in (
                ports.get("stderr"),
                containers.get("stderr") or containers.get("error"),
                systemd.get("stderr"),
            ) if x
        ],
    }
    if detail:
        result.update({
            "listeners_ok": ports.get("ok"),
            "docker_ok": containers.get("ok"),
            "systemd_ok": systemd.get("ok"),
            "running_systemd_services": systemd.get("services", []),
        })
    return result


@mcp.tool()
def inspect_machine(machine: str = "local") -> dict[str, Any]:
    """Return a large full inventory for one machine. Call only when the user explicitly asks for a complete report; prefer list_services or a narrower tool otherwise."""
    target = _target(machine)
    return {"machine": target.name, "network": machine_network(target.name), "inventory": list_services(target.name, detail=True)}


@mcp.tool()
def check_port(machine: str, port: int, protocol: str = "tcp", timeout_seconds: float = 2.0) -> dict[str, Any]:
    """Check one TCP endpoint. Answer reachable or unreachable directly, with latency only if useful."""
    if not 1 <= port <= 65535:
        raise InventoryError("port must be between 1 and 65535")
    if protocol != "tcp":
        raise InventoryError("UDP reachability cannot be proven by connect; only tcp is supported")
    if not 0.1 <= timeout_seconds <= 10:
        raise InventoryError("timeout_seconds must be between 0.1 and 10")
    target = _target(machine)
    if not target.ip:
        raise InventoryError("target has no Tailscale IPv4 address")
    started = time.monotonic()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout_seconds)
    try:
        code = sock.connect_ex((target.ip, port))
        reachable = code == 0
    finally:
        sock.close()
    elapsed = round((time.monotonic() - started) * 1000, 1)
    return {
        "machine": target.name, "ip": target.ip, "port": port, "protocol": protocol,
        "reachable": reachable, "latency_ms": elapsed,
    }


@mcp.tool()
def traffic_history(
    machine: str = "all",
    period: str = "day",
    limit: int = 3,
    detail: bool = False,
) -> dict[str, Any]:
    """Return vnStat WAN history. Defaults to 3 compact periods without lifetime totals; use detail=true only when raw bytes and lifetime totals are requested. Do not also call traffic_overview for the same query."""
    table = {"5minute": "fiveminute", "hour": "hour", "day": "day", "month": "month"}.get(period)
    if table is None:
        raise InventoryError("period must be 5minute, hour, day, or month")
    if not 1 <= limit <= 90:
        raise InventoryError("limit must be between 1 and 90")
    results = []
    errors = []
    for target in _traffic_targets(machine):
        try:
            results.append(_vnstat_rows(target, table, limit))
        except InventoryError as exc:
            errors.append({"machine": target.name, "error": str(exc)})
    if not detail:
        results = [_compact_traffic_row(row) for row in results]
    return {
        "period": period,
        "count": len(results),
        "machines": results,
        "errors": errors,
        "measurement": "WAN/interface totals from vnStat; timezone and update time are included per machine.",
    }


@mcp.tool()
def live_traffic(machine: str = "local", sample_seconds: float = 1.0) -> dict[str, Any]:
    """Measure the current interface rate. Use only for a current-speed question; answer with receive/transmit rates in one sentence."""
    if not 0.5 <= sample_seconds <= 5:
        raise InventoryError("sample_seconds must be between 0.5 and 5")
    target = _target(machine)
    cfg = _machine_config(target)
    interface = str(cfg.get("network_interface") or "")
    if not SAFE_NAME.fullmatch(interface):
        raise InventoryError(f"no valid network interface configured for {target.name}")
    sample = f"{sample_seconds:.3f}"
    script = (
        f"rx1=$(cat /sys/class/net/{interface}/statistics/rx_bytes) || exit 2; "
        f"tx1=$(cat /sys/class/net/{interface}/statistics/tx_bytes) || exit 2; "
        f"sleep {sample}; "
        f"rx2=$(cat /sys/class/net/{interface}/statistics/rx_bytes) || exit 2; "
        f"tx2=$(cat /sys/class/net/{interface}/statistics/tx_bytes) || exit 2; "
        "printf '%s %s %s %s\\n' \"$rx1\" \"$tx1\" \"$rx2\" \"$tx2\""
    )
    result = _execute(target, script, timeout=max(COMMAND_TIMEOUT, int(sample_seconds) + 8))
    if not result["ok"]:
        return {
            "machine": target.name, "interface": interface, "ok": False,
            "error": result["stderr"] or "traffic sample failed",
        }
    try:
        rx1, tx1, rx2, tx2 = (int(value) for value in result["stdout"].split())
    except (ValueError, TypeError) as exc:
        raise InventoryError("invalid interface counter response") from exc
    rx_rate = max(0.0, (rx2 - rx1) / sample_seconds)
    tx_rate = max(0.0, (tx2 - tx1) / sample_seconds)
    return {
        "machine": target.name,
        "source": "interface-counters",
        "interface": interface,
        "timezone": cfg.get("traffic_timezone", "unknown"),
        "sampled_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sample_seconds": sample_seconds,
        "ok": True,
        "rx_rate": f"{_human_bytes(rx_rate)}/s",
        "tx_rate": f"{_human_bytes(tx_rate)}/s",
        "total_rate": f"{_human_bytes(rx_rate + tx_rate)}/s",
    }


@mcp.tool()
def tailscale_traffic(machine: str = "all", detail: bool = False) -> dict[str, Any]:
    """Return cumulative peer traffic observed by this MCP host's tailscaled. This is not peer WAN usage; call only when the user explicitly asks about Tailscale traffic."""
    requested = None if machine.lower() == "all" else _target(machine)
    peers = []
    for row in _machine_rows():
        if row.get("IsSelf"):
            continue
        if requested and str(row.get("HostName")) != requested.name:
            continue
        rx = int(row.get("RxBytes") or 0)
        tx = int(row.get("TxBytes") or 0)
        item = {
            "machine": row.get("HostName"),
            "online": bool(row.get("Online")),
            "rx": _human_bytes(rx), "tx": _human_bytes(tx),
            "total": _human_bytes(rx + tx),
            "last_seen": row.get("LastSeen"),
        }
        if detail:
            item.update({
                "dns_name": _normal_dns(str(row.get("DNSName") or "")),
                "rx_bytes": rx, "tx_bytes": tx, "total_bytes": rx + tx,
            })
        peers.append(item)
    return {
        "observer": _status().get("Self", {}).get("HostName"),
        "source": "local-tailscaled-peer-counters",
        "peers": peers,
        "measurement": "Cumulative traffic seen by this MCP host; not each peer's total WAN usage.",
    }


@mcp.tool()
def traffic_overview(period: str = "day", include_tailscale: bool = False) -> dict[str, Any]:
    """Quickly compare the latest vnStat WAN total for monitored machines. This is the preferred single call for a routine comparison; Tailscale counters are excluded unless explicitly requested."""
    wan = traffic_history(machine="all", period=period, limit=1, detail=False)
    result: dict[str, Any] = {"period": period, "machines": []}
    for row in wan.get("machines", []):
        latest = (row.get("periods") or [{}])[0]
        result["machines"].append({
            "machine": row.get("machine"),
            "start": latest.get("start"),
            "rx": latest.get("rx"),
            "tx": latest.get("tx"),
            "total": latest.get("total"),
            "interface": row.get("interface"),
            "timezone": row.get("timezone"),
            "updated_at": row.get("updated_at"),
        })
    result["errors"] = wan.get("errors", [])
    if include_tailscale:
        result["tailscale"] = tailscale_traffic(machine="all")
    return result


class BearerAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: Any, token: str):
        super().__init__(app)
        self.token = token

    async def dispatch(self, request: Request, call_next: Any):
        if request.url.path.rstrip("/") == "/healthz":
            return JSONResponse({"ok": True})
        supplied = request.headers.get("authorization", "")
        if not self.token or supplied != f"Bearer {self.token}":
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)


def main() -> None:
    parser = argparse.ArgumentParser(description="Tailnet inventory MCP server")
    parser.add_argument("--transport", choices=("stdio", "http"), default="stdio")
    parser.add_argument("--host", default=os.environ.get("TAILNET_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("TAILNET_MCP_PORT", "8765")))
    args = parser.parse_args()
    if args.transport == "stdio":
        mcp.run(transport="stdio")
        return
    token = os.environ.get("TAILNET_MCP_TOKEN", "")
    token_file = os.environ.get("TAILNET_MCP_TOKEN_FILE", "")
    if not token and token_file:
        token = Path(token_file).read_text().strip()
    if not token:
        raise SystemExit("TAILNET_MCP_TOKEN or TAILNET_MCP_TOKEN_FILE is required for HTTP transport")
    import uvicorn
    app = mcp.streamable_http_app()
    app.add_middleware(BearerAuthMiddleware, token=token)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
