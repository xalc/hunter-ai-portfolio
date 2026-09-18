"""零依赖 OCI Usage API 客户端。

不装 oci SDK：只用标准库 + 系统 openssl 完成 OCI REST API 的
RSA-SHA256 签名（Signature v1）。逻辑来自已验证的 oci_cost_monitor_lite.py。
"""

from __future__ import annotations

import base64
import configparser
import datetime as dt
import hashlib
import json
import os
import subprocess
import urllib.error
import urllib.parse
import urllib.request

_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
           "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class OciError(RuntimeError):
    """查询失败，携带人类可读的原因。"""


def http_date() -> str:
    """RFC 1123 GMT 时间串（手工拼，避免受系统 locale 影响）"""
    d = dt.datetime.now(dt.timezone.utc)
    return (
        f"{_DAYS[d.weekday()]}, {d.day:02d} {_MONTHS[d.month - 1]} {d.year} "
        f"{d.hour:02d}:{d.minute:02d}:{d.second:02d} GMT"
    )


def load_config(path: str, profile: str = "DEFAULT") -> dict:
    p = os.path.expanduser(path)
    if not os.path.exists(p):
        raise OciError(f"OCI config 不存在: {p}")
    cp = configparser.ConfigParser()
    cp.read(p)
    # configparser 把 [DEFAULT] 当特殊默认段，不会出现在 sections() 里，
    # 而 OCI 的默认 profile 名恰恰就是 DEFAULT，必须单独处理。
    avail = list(cp.sections())
    if cp.defaults():
        avail.insert(0, cp.default_section)
    if profile not in avail:
        raise OciError(f"config 里没有 profile [{profile}]，可用的: {avail}")
    cfg = dict(cp[profile])
    cfg["key_file"] = os.path.expanduser(cfg["key_file"])
    if not os.path.exists(cfg["key_file"]):
        raise OciError(f"私钥不存在: {cfg['key_file']}")
    return cfg


def _sign(cfg: dict, method: str, host: str, path: str,
          query: str = "", body: bytes = b"") -> dict:
    target = f"{method.lower()} {path}" + (f"?{query}" if query else "")
    date = http_date()
    names = ["date", "(request-target)", "host"]
    vals = {"date": date, "(request-target)": target, "host": host}
    if body:
        sha = base64.b64encode(hashlib.sha256(body).digest()).decode()
        names += ["content-length", "content-type", "x-content-sha256"]
        vals.update({
            "content-length": str(len(body)),
            "content-type": "application/json",
            "x-content-sha256": sha,
        })
    signing_string = "\n".join(f"{n}: {vals[n]}" for n in names)
    try:
        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", cfg["key_file"]],
            input=signing_string.encode(), capture_output=True, check=True,
        )
    except FileNotFoundError:
        raise OciError("容器内缺少 openssl，无法签名")
    except subprocess.CalledProcessError as exc:
        raise OciError(f"签名失败: {exc.stderr.decode(errors='replace').strip()}")
    sig = base64.b64encode(proc.stdout).decode()
    key_id = f"{cfg['tenancy']}/{cfg['user']}/{cfg['fingerprint']}"
    headers = {
        "date": date,
        "host": host,
        "authorization": (
            f'Signature version="1",keyId="{key_id}",algorithm="rsa-sha256",'
            f'headers="{" ".join(names)}",signature="{sig}"'
        ),
    }
    if body:
        headers.update({
            "content-type": "application/json",
            "content-length": str(len(body)),
            "x-content-sha256": vals["x-content-sha256"],
        })
    return headers


def _call(cfg: dict, method: str, host: str, path: str,
          query: str = "", body: bytes = b"", timeout: int = 45):
    url = f"https://{host}{path}" + (f"?{query}" if query else "")
    req = urllib.request.Request(url, data=body or None, method=method)
    for k, v in _sign(cfg, method, host, path, query, body).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return (json.loads(raw) if raw else {}), resp.headers
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        if exc.status in (401, 403):
            raise OciError(
                f"认证/权限失败 (HTTP {exc.status}): {detail}；"
                f"需要 allow group <组> to read usage-report in tenancy"
            )
        raise OciError(f"HTTP {exc.status}: {detail}")
    except urllib.error.URLError as exc:
        raise OciError(f"网络失败: {exc.reason}") from exc
    except TimeoutError as exc:
        raise OciError("OCI API 请求超时，请稍后重试") from exc


def home_region(cfg: dict, region: str, timeout: int = 30) -> tuple[str, str | None]:
    """查 tenancy 主区域（Usage API 必须打在主区域）。顺带验证凭据。"""
    host = f"identity.{region}.oraclecloud.com"
    try:
        data, _ = _call(cfg, "GET", host, f"/20160918/tenancies/{cfg['tenancy']}",
                        timeout=timeout)
    except OciError:
        return region, None
    name = data.get("name")
    key = data.get("homeRegionKey")
    try:
        subs, _ = _call(cfg, "GET", host, "/20160918/regionSubscriptions",
                        query=f"tenancyId={cfg['tenancy']}", timeout=timeout)
    except OciError:
        subs = None
    if subs and key:
        for s in subs:
            if s.get("regionKey") == key:
                return s.get("regionName", region), name
    return region, name


def fetch_usage(cfg: dict, region: str, tenant_id: str,
                start: dt.datetime, end: dt.datetime,
                granularity: str, group_by: list[str],
                timeout: int = 45) -> list[dict]:
    """POST /20200107/usage，自动翻页。groupBy 合法值含 service/region/resourceId。"""
    host = f"usageapi.{region}.oci.oraclecloud.com"
    path = "/20200107/usage"
    query = f"tenantId={urllib.parse.quote(tenant_id, safe='')}"
    base = {
        "tenantId": tenant_id,
        "timeUsageStarted": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "timeUsageEnded": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "granularity": granularity.upper(),
        "queryType": "COST",
        "groupBy": group_by,
        "isAggregateByTime": False,
    }
    items: list[dict] = []
    page = None
    for _ in range(50):
        body = dict(base)
        if page:
            body["page"] = page
        data, hdrs = _call(cfg, "POST", host, path, query,
                           json.dumps(body).encode(), timeout=timeout)
        items.extend(data.get("items", []))
        page = hdrs.get("opc-next-page") if hdrs else None
        if not page:
            break
    else:
        raise OciError("OCI API 分页超过 50 页，结果不完整")
    return items



def list_oci_pages(cfg: dict, host: str, path: str, params: dict[str, str],
                   timeout: int = 10) -> list[dict]:
    """Read every page of an OCI List response; reject incomplete inventories."""
    items: list[dict] = []
    page = None
    for _ in range(50):
        query_params = dict(params)
        if page:
            query_params["page"] = page
        data, headers = _call(cfg, "GET", host, path,
                              urllib.parse.urlencode(query_params), timeout=timeout)
        if not isinstance(data, list):
            raise OciError(f"OCI 资源清单格式异常: {path}")
        items.extend(data)
        page = headers.get("opc-next-page") if headers else None
        if not page:
            return items
    raise OciError(f"OCI 资源清单分页超过 50 页: {path}")


def fetch_block_capacity(cfg: dict, region: str, tenant_id: str) -> dict:
    """Sum current boot and block volume sizes in the tenancy home region.

    Include all compartments and availability domains. A permission or page
    error aborts the total instead of silently reporting unused headroom.
    """
    identity = f"identity.{region}.oraclecloud.com"
    iaas = f"iaas.{region}.oraclecloud.com"
    compartments = [tenant_id]
    subcompartments = list_oci_pages(
        cfg, identity, "/20160918/compartments",
        {"compartmentId": tenant_id, "compartmentIdInSubtree": "true",
         "accessLevel": "ANY"},
    )
    compartments.extend(
        c["id"] for c in subcompartments
        if c.get("lifecycleState") not in ("DELETED", "DELETING")
    )
    domains = list_oci_pages(
        cfg, identity, "/20160918/availabilityDomains",
        {"compartmentId": tenant_id},
    )
    if not domains:
        raise OciError("OCI 未返回可用域，无法核对块存储容量")

    sizes: dict[str, list[float]] = {"boot": [], "block": []}
    seen: set[str] = set()
    for compartment in compartments:
        for domain in domains:
            for kind, path in (("boot", "/20160918/bootVolumes"),
                               ("block", "/20160918/volumes")):
                volumes = list_oci_pages(
                    cfg, iaas, path,
                    {"compartmentId": compartment, "availabilityDomain": domain["name"]},
                )
                for volume in volumes:
                    if volume.get("lifecycleState") in ("TERMINATED", "TERMINATING"):
                        continue
                    volume_id = volume.get("id")
                    size = volume.get("sizeInGBs")
                    if not volume_id or size is None:
                        raise OciError("OCI 卷清单缺少 ID 或容量，无法计算完整额度")
                    if volume_id in seen:
                        continue
                    seen.add(volume_id)
                    sizes[kind].append(float(size))
    return {
        "boot_volume_sizes_gb": sizes["boot"],
        "block_volume_sizes_gb": sizes["block"],
        "total_gb": sum(sizes["boot"]) + sum(sizes["block"]),
        "compartments_checked": len(compartments),
        "availability_domains_checked": len(domains),
    }


def day0(d: dt.datetime) -> dt.datetime:
    """规整到 UTC 当天 00:00:00——Usage API 拒绝带时分秒的时间"""
    return d.replace(hour=0, minute=0, second=0, microsecond=0)


def resolve_range(days: int | None = None, last_month: bool = False,
                  start: str | None = None, end: str | None = None,
                  now: dt.datetime | None = None):
    """返回 (start, end)。结束日 +1 天以包含当天。"""
    now = now or dt.datetime.now(dt.timezone.utc)
    if (start is None) != (end is None):
        raise OciError("start 和 end 必须同时提供")
    if days is not None and days <= 0:
        raise OciError("days 必须是正整数")
    if start and end:
        try:
            s = day0(dt.datetime.strptime(start, "%Y-%m-%d"))
            e = day0(dt.datetime.strptime(end, "%Y-%m-%d")) + dt.timedelta(days=1)
        except ValueError as exc:
            raise OciError("日期必须是 YYYY-MM-DD 格式") from exc
        if s >= e:
            raise OciError("start 不能晚于 end")
        return s, e
    if last_month:
        first = day0(now.replace(day=1))
        return day0((first - dt.timedelta(days=1)).replace(day=1)), first
    if days:
        return day0(now - dt.timedelta(days=days)), day0(now) + dt.timedelta(days=1)
    return day0(now.replace(day=1)), day0(now) + dt.timedelta(days=1)


def aggregate(items: list[dict], keys: list[str]) -> dict[tuple, dict]:
    """按 keys 聚合 Usage API 返回的 item（REST 层字段是 camelCase）"""
    out: dict[tuple, dict] = {}
    for it in items:
        k = tuple(str(it.get(ky, "") or "-") for ky in keys)
        rec = out.setdefault(k, {"amount": 0.0, "quantity": 0.0,
                                 "unit": it.get("unit", "")})
        rec["amount"] += float(it.get("computedAmount") or 0)
        rec["quantity"] += float(it.get("computedQuantity") or 0)
        if it.get("unit"):
            rec["unit"] = it["unit"]
    return out


def shorten(s: str) -> str:
    return "…" + s[-8:] if s.startswith("ocid1.") else s
