"""Hermes MCP server: OCI 费用查询 + Always Free 额度体检。"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import time
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from .oci_usage import (
    OciError,
    aggregate,
    fetch_usage,
    fetch_block_capacity,
    home_region,
    load_config,
    resolve_range,
    shorten,
)

CONFIG_FILE = os.environ.get("OCI_COST_CONFIG_FILE", "/run/secrets/oci/config")
TOKEN_FILE = os.environ.get("OCI_COST_MCP_TOKEN_FILE", "")
TOKEN = os.environ.get("OCI_COST_MCP_TOKEN", "").strip() or (
    Path(TOKEN_FILE).read_text().strip() if TOKEN_FILE and Path(TOKEN_FILE).exists() else ""
)

# Always Free 额度；块存储使用当前资源容量，其它项目仅在账单单位可靠时判断。
# Compute 不给上限：账单里 Compute 的用量单位不是 OCPU 小时，无法直接对比 4 OCPU。
FREE_TIER_LIMITS: dict[str, tuple[float, str, str]] = {
    "Block Storage": (200.0, "GB", "主区域启动卷和块存储卷的当前配置容量；卷备份另有限额"),
    "Object Storage": (20.0, "GB", "账单月平均容量估算；当前存储量需由资源清单确认"),
    "Virtual Cloud Network": (10240.0, "GB", "月累计出网流量；仅接受出网 SKU 的 GB/GiB 用量"),
}

_CACHE: dict[str, tuple[float, Any]] = {}
_CACHE_TTL = 60.0


def _cached(key: str, fn) -> Any:
    now = time.time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < _CACHE_TTL:
        return hit[1]
    value = fn()
    _CACHE[key] = (now, value)
    return value


def _context() -> tuple[dict, str, str | None]:
    """加载配置并解析主区域，带缓存。"""
    def build():
        cfg = load_config(CONFIG_FILE)
        region = cfg.get("region", "")
        home, name = home_region(cfg, region)
        return cfg, home, name
    return _cached("ctx", build)


def _block_capacity() -> dict:
    cfg, home, _ = _context()
    return _cached("block_capacity", lambda: fetch_block_capacity(cfg, home, cfg["tenancy"]))


def _query(group_by: list[str], granularity: str = "monthly",
           days: int | None = None, last_month: bool = False,
           start: str | None = None, end: str | None = None) -> dict:
    cfg, home, name = _context()
    s, e = resolve_range(days=days, last_month=last_month, start=start, end=end)
    items = fetch_usage(cfg, home, cfg["tenancy"], s, e, granularity, group_by)
    currency = items[0].get("currency", "USD") if items else "USD"
    return {
        "items": items,
        "start": s.strftime("%Y-%m-%d"),
        "end_inclusive": (e - dt.timedelta(days=1)).strftime("%Y-%m-%d"),
        "currency": currency,
        "tenancy": name or "",
        "region": home,
    }


def _rows(group_by: list[str], *, data: dict | None = None, **kw) -> list[dict]:
    data = data if data is not None else _query(group_by, **kw)
    agg = aggregate(data["items"], group_by)
    out = []
    for k, v in sorted(agg.items(), key=lambda x: (-x[1]["amount"], x[0])):
        row = {
            "service": k[0],
            "amount": round(v["amount"], 6),
            "quantity": round(v["quantity"], 6),
            "unit": v["unit"],
        }
        if len(group_by) > 1:
            row["dimension"] = shorten(k[1])
        out.append(row)
    return out


mcp = FastMCP(
    "oci_cost",
    instructions=(
        "Oracle Cloud (OCI) billing query for the Always Free tenancy. "
        "Costs are the official COST figures (real charges, not usage estimates); "
        "resources within the Always Free allowance are always 0. "
        "Use oci_cost_summary for 'how much did I spend', "
        "oci_free_tier_check for current boot/block volume capacity and other free-tier checks."
    ),
    stateless_http=True,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*"],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*"],
    ),
)


@mcp.tool()
def oci_cost_summary(days: int | None = None, last_month: bool = False,
                     start: str | None = None, end: str | None = None,
                     threshold: float = 0.01) -> dict[str, Any]:
    """Total OCI spend for the period with per-service breakdown and threshold verdict.

    Args:
        days: last N days (e.g. 7). Omit for current month to date.
        last_month: query the previous calendar month.
        start/end: explicit range as YYYY-MM-DD (both required).
        threshold: alert threshold in billing currency (default 0.01).
    """
    try:
        data = _query(["service"], days=days, last_month=last_month, start=start, end=end)
    except OciError as exc:
        return {"error": str(exc)}
    rows = _rows(["service"], data=data)
    total = round(sum(r["amount"] for r in rows), 6)
    return {
        "tenancy": data["tenancy"],
        "region": data["region"],
        "period": f"{data['start']} .. {data['end_inclusive']}",
        "currency": data["currency"],
        "total": total,
        "threshold": threshold,
        "over_threshold": total > threshold,
        "verdict": ("超出阈值" if total > threshold else "零消费 / 在阈值内"),
        "by_service": rows,
    }


@mcp.tool()
def oci_cost_by_service(days: int | None = None, last_month: bool = False,
                        start: str | None = None, end: str | None = None) -> dict[str, Any]:
    """OCI cost broken down by service (e.g. Compute, Block Storage, VCN)."""
    try:
        data = _query(["service"], days=days, last_month=last_month, start=start, end=end)
        rows = _rows(["service"], data=data)
    except OciError as exc:
        return {"error": str(exc)}
    return {
        "period": f"{data['start']} .. {data['end_inclusive']}",
        "currency": data["currency"],
        "services": rows,
    }


@mcp.tool()
def oci_cost_resources(top: int = 10, days: int | None = None,
                       last_month: bool = False,
                       start: str | None = None, end: str | None = None) -> dict[str, Any]:
    """OCI cost per individual resource, highest first. Use to find which resource is charging.

    Args:
        top: how many resources to return (default 10).
    """
    try:
        data = _query(["service", "resourceId"], days=days, last_month=last_month,
                      start=start, end=end)
        rows = _rows(["service", "resourceId"], data=data)
    except OciError as exc:
        return {"error": str(exc)}
    return {
        "period": f"{data['start']} .. {data['end_inclusive']}",
        "currency": data["currency"],
        "resources": rows[:top],
        "charged_resources": [r for r in rows if r["amount"] > 0],
    }


@mcp.tool()
def oci_cost_daily(days: int = 14, start: str | None = None,
                   end: str | None = None) -> dict[str, Any]:
    """Day-by-day OCI cost trend for the last N days.

    Args:
        days: number of days to look back (default 14).
    """
    try:
        cfg, home, name = _context()
        s, e = resolve_range(days=days, start=start, end=end)
        items = fetch_usage(cfg, home, cfg["tenancy"], s, e, "DAILY", ["service"])
    except OciError as exc:
        return {"error": str(exc)}
    by_day: dict[str, float] = {}
    for it in items:
        started = (it.get("timeUsageStarted") or "")[:10]
        by_day[started] = by_day.get(started, 0.0) + float(it.get("computedAmount") or 0)
    return {
        "period": f"{s.strftime('%Y-%m-%d')} .. {(e - dt.timedelta(days=1)).strftime('%Y-%m-%d')}",
        "currency": items[0].get("currency", "USD") if items else "USD",
        "daily": [{"date": d, "amount": round(a, 6)}
                  for d, a in sorted(by_day.items())],
        "total": round(sum(by_day.values()), 6),
    }


@mcp.tool()
def oci_free_tier_check() -> dict[str, Any]:
    """Check current block-volume capacity and estimate other free-tier headroom.

    Boot and block volumes use the live OCI resource inventory. Object storage
    uses a billing estimate; outbound transfer needs a plain GB/GiB quantity.
    Missing or incompatible data is unknown, never treated as zero usage.
    """
    import calendar

    errors: dict[str, str] = {}
    capacity = None
    try:
        capacity = _block_capacity()
    except OciError as exc:
        errors["block_storage"] = str(exc)
    try:
        data = _query(["skuName", "unit"])
    except OciError as exc:
        errors["billing"] = str(exc)
        data = {"items": []}

    now = dt.datetime.now(dt.timezone.utc)
    days_in_month = calendar.monthrange(now.year, now.month)[1]
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    elapsed = max(1.0, (now - month_start).total_seconds() / 86400)
    scale = days_in_month / elapsed

    def category(sku: str) -> str | None:
        name = sku.lower()
        if "backup" not in name and ("block volume" in name or "boot volume" in name):
            return "Block Storage"
        if "object storage" in name or "archive storage" in name:
            return "Object Storage"
        if "outbound data transfer" in name or "internet egress" in name:
            return "Virtual Cloud Network"
        return None

    matched: dict[str, list[dict]] = {name: [] for name in FREE_TIER_LIMITS}
    for row in data["items"]:
        service = category(str(row.get("skuName") or ""))
        if service:
            matched[service].append(row)

    items: list[dict[str, Any]] = []
    for service, (limit, unit, note) in FREE_TIER_LIMITS.items():
        rows = matched[service]
        if service == "Block Storage":
            configured = capacity["total_gb"] if capacity is not None else None
            ratio = configured / limit if configured is not None else None
            status = "unknown" if ratio is None else (
                "critical" if ratio >= 1.0 else "warning" if ratio >= 0.85 else "ok"
            )
            billed = sum(float(row.get("computedQuantity") or 0) for row in rows
                         if str(row.get("unit") or "").strip().lower() in
                         {"gb months", "gb-months", "gb month"})
            items.append({
                "service": service,
                "usage_month_to_date": None,
                "billing_reference_gb_months": round(billed, 4) if rows else None,
                "compared_usage": round(configured, 4) if configured is not None else None,
                "daily_equivalent": None,
                "basis": "current_configured_gb" if capacity is not None else "unknown",
                "source": "oci_volume_inventory" if capacity is not None else "unavailable",
                "limit": limit,
                "unit": unit,
                "remaining": round(limit - configured, 4) if configured is not None else None,
                "used_pct": round(ratio * 100, 1) if ratio is not None else None,
                "status": status,
                "present": bool(capacity and (capacity["boot_volume_sizes_gb"] or
                                              capacity["block_volume_sizes_gb"])),
                "boot_volume_sizes_gb": capacity["boot_volume_sizes_gb"] if capacity else None,
                "block_volume_sizes_gb": capacity["block_volume_sizes_gb"] if capacity else None,
                "observed_units": ["GB"] if capacity is not None else [],
                "note": note,
            })
            continue
        observed_units = sorted({str(row.get("unit") or "(missing)") for row in rows})
        storage = service != "Virtual Cloud Network"
        allowed = {"gb months", "gb-months", "gb month"} if storage else {"gb", "gib"}
        compatible = bool(rows) and all(str(row.get("unit") or "").strip().lower() in allowed for row in rows)
        quantity = None
        estimate = None
        if compatible:
            quantity = sum(float(row.get("computedQuantity") or 0) for row in rows)
            if not storage and all(str(row.get("unit") or "").strip().lower() == "gib" for row in rows):
                quantity *= 1.073741824  # GiB -> decimal GB
            elif not storage and len(observed_units) > 1:
                compatible = False  # avoid adding unlike units
            if compatible:
                estimate = quantity * scale if storage else quantity
        ratio = estimate / limit if estimate is not None else None
        status = "unknown" if ratio is None else (
            "critical" if ratio >= 1.0 else "warning" if ratio >= 0.85 else
            "unknown" if storage else "ok"
        )
        items.append({
            "service": service,
            "usage_month_to_date": round(quantity, 4) if compatible else None,
            "compared_usage": round(estimate, 4) if estimate is not None else None,
            "daily_equivalent": round(estimate, 4) if storage and estimate is not None else None,
            "basis": ("estimated_storage_gb" if storage else "outbound_gb_month_to_date") if compatible else "unknown",
            "source": "oci_usage_api" if compatible else "unavailable",
            "limit": limit,
            "unit": unit,
            "remaining": round(limit - estimate, 4) if estimate is not None else None,
            "used_pct": round(ratio * 100, 1) if ratio is not None else None,
            "status": status,
            "present": bool(rows),
            "observed_units": observed_units,
            "note": note,
        })
    items.sort(key=lambda x: (x["used_pct"] is None, -(x["used_pct"] or 0)))
    tight = [i for i in items if i["status"] in ("warning", "critical")]
    unknown = [i["service"] for i in items if i["status"] == "unknown"]
    return {
        "period": f"资源容量截至 {now:%Y-%m-%d %H:%M} UTC；账单 {now:%Y-%m} 月初至今",
        "items": items,
        "any_tight": bool(tight),
        "all_clear": not tight and not unknown,
        "tight_services": [i["service"] for i in tight],
        "unknown_services": unknown,
        "errors": errors,
        "note": (
            "块存储按主区域当前启动卷和块存储卷配置容量计算；对象存储仍是账单月平均量估算；"
            "出网只接受 GB/GiB 用量。账单可能延迟，缺失或单位不符时标为 unknown。"
            "Compute 和卷备份的免费额度未纳入本次容量对比。"
        ),
    }


class BearerAuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: Any):
        if request.url.path.rstrip("/") == "/healthz":
            return JSONResponse({"ok": True})
        if not TOKEN or request.headers.get("authorization", "") != f"Bearer {TOKEN}":
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=os.environ.get("OCI_COST_MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int,
                        default=int(os.environ.get("OCI_COST_MCP_PORT", "8771")))
    args = parser.parse_args()
    if not TOKEN:
        raise SystemExit("OCI_COST_MCP_TOKEN is required")
    try:
        _context()
    except OciError as exc:
        raise SystemExit(f"OCI config 校验失败: {exc}")
    import uvicorn
    app = mcp.streamable_http_app()
    app.add_middleware(BearerAuthMiddleware)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()
