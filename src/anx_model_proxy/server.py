"""MCP server exposing multi-account model proxy management tools (Codex / Claude / Gemini)."""
from __future__ import annotations

import asyncio
import csv
import io
import json
import os
import re
from pathlib import Path
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer
from mcpkit import Service

from .auto_login import auto_login_oauth
from .codex_auth import CodexAuthError, fetch_quota, generate_totp, parse_totp_secret, refresh_access_token
from .local_proxy import (
    OXYLABS,
    OXYLABS_RESIDENTIAL,
    PROVIDER_ID,
    PROVIDERS,
    Account,
    OxylabsConfig,
    ProxyRuntime,
    Store,
    detect_local_public_ips,
)


def _sanitize_name(raw: str, index: int) -> str:
    base = raw.split("@", 1)[0].lower()
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", base).strip("-_")
    if not cleaned or not cleaned[0].isalnum():
        cleaned = f"acc-{index}"
    return cleaned[:32]


def parse_import_records(raw_text: str) -> list[dict[str, Any]]:
    text = raw_text.strip()
    if not text:
        return []
    if text.startswith("[") or text.startswith("{"):
        parsed = json.loads(text)
        items = parsed if isinstance(parsed, list) else parsed.get("accounts", [])
        return [item for item in items if isinstance(item, dict)]

    records: list[dict[str, Any]] = []
    lines = [line.strip() for line in text.splitlines() if line.strip() and not line.strip().startswith("#")]
    if not lines:
        return []

    first = lines[0].lower()
    if "," in first and any(h in first for h in ("email", "password", "totp")):
        reader = csv.DictReader(io.StringIO("\n".join(lines)))
        for idx, row in enumerate(reader, start=1):
            email = (row.get("email") or "").strip()
            if not email:
                continue
            records.append({
                "name": (row.get("name") or "").strip() or _sanitize_name(email, idx),
                "email": email,
                "password": (row.get("password") or "").strip(),
                "totp_secret": (row.get("totp_secret") or row.get("2fa") or row.get("totp") or "").strip() or None,
                "mail_code_url": (row.get("mail_code_url") or "").strip() or None,
                "oxylabs_port": int(row["oxylabs_port"]) if (row.get("oxylabs_port") or "").strip() else None,
            })
        return records

    for idx, line in enumerate(lines, start=1):
        parts = [p.strip() for p in (line.split("----") if "----" in line else line.split("," if "," in line else (":" if ":" in line else "\t")))]
        if len(parts) < 2:
            raise ValueError(f"第 {idx} 行格式无效")
        mail_code_url = None
        port = None
        if "@" in parts[0]:
            email, password = parts[0], parts[1]
            totp = parts[2] if len(parts) >= 3 and parts[2] else None
            rest = parts[3:]
            name = _sanitize_name(email, idx)
        else:
            name, email, password = parts[0], parts[1], parts[2]
            totp = parts[3] if len(parts) >= 4 and parts[3] else None
            rest = parts[4:]
        for extra in rest:
            if not extra:
                continue
            if extra.lower().startswith(("http://", "https://")):
                mail_code_url = extra
            elif extra.isdigit():
                port = int(extra)
        records.append({
            "name": name,
            "email": email,
            "password": password,
            "totp_secret": totp,
            "mail_code_url": mail_code_url,
            "oxylabs_port": port,
        })
    return records


def resolve_state_dir(service: Service | None = None) -> Path:
    env_dir = os.environ.get("ANX_MODEL_PROXY_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    root = getattr(service, "root", None)
    if root:
        return (Path(root) / ".anx" / "model-proxy").resolve()
    return (Path.home() / ".agent-nexus" / ".anx" / "model-proxy").resolve()


def build_server(service: Service) -> MCPServer:
    mcp = MCPServer("model-proxy")
    store = Store(resolve_state_dir(service))
    runtime = ProxyRuntime(store)

    settings = getattr(service, "settings", {}) or {}
    if settings.get("autostart_proxy"):
        try:
            if not store.has_token():
                store.rotate_token()
            runtime.start(int(settings.get("proxy_port") or 8410), bool(settings.get("failover", True)))
        except Exception:
            pass

    @mcp.tool()
    async def proxy_status() -> dict[str, Any]:
        """Return reverse proxy server status, local public IPs, upstream pool config, and accounts."""
        oxylabs = await asyncio.to_thread(store.get_oxylabs)
        accounts = await asyncio.to_thread(store.accounts)
        return {
            "server": runtime.status(),
            "local_public_ips": detect_local_public_ips(),
            "oxylabs": {
                "mode": oxylabs.mode,
                "host": oxylabs.host,
                "port": oxylabs.port,
                "country": oxylabs.country or "",
                "session_minutes": oxylabs.session_minutes,
                "port_start": oxylabs.port_start,
                "port_end": oxylabs.port_end,
                "local_ips": oxylabs.local_ips or "",
                "configured": oxylabs.is_enabled(),
            },
            "accounts": [acc.public_summary(oxylabs, idx) for idx, acc in enumerate(accounts)],
        }

    @mcp.tool()
    async def proxy_account_add(
        name: str,
        provider: str = "codex",
        auth_mode: str = "oauth",
        email: str = "",
        password: str = "",
        totp_secret: str = "",
        mail_code_url: str = "",
        api_key: str = "",
        oxylabs_port: int | None = None,
    ) -> dict[str, Any]:
        """Add or update an account in the Codex / Claude / Gemini multi-account pool."""
        name = name.strip().lower()
        if not PROVIDER_ID.fullmatch(name):
            return {"error": "账号名须为 1-32 位小写字母、数字、下划线或连字符"}
        if provider not in PROVIDERS:
            return {"error": f"不支持的平台: {provider}"}
        totp_clean = parse_totp_secret(totp_secret) if totp_secret.strip() else None
        acc = Account(
            name=name,
            key=api_key.strip(),
            proxy_port=oxylabs_port,
            proxy_host=OXYLABS if oxylabs_port else None,
            auth_mode=auth_mode,
            provider=provider,
            email=email.strip() or None,
            password=password or None,
            totp_secret=totp_clean,
            mail_code_url=mail_code_url.strip() or None,
        )
        await asyncio.to_thread(store.put, acc)
        return {"ok": True, "name": name}

    @mcp.tool()
    async def proxy_account_import(text: str, provider: str = "codex") -> dict[str, Any]:
        """Batch import accounts from email----password----2fa----mail_code_url, CSV, or JSON."""
        records = parse_import_records(text)
        imported = []
        for rec in records:
            name = str(rec["name"]).strip().lower()
            totp_raw = rec.get("totp_secret")
            store.put(Account(
                name=name,
                proxy_port=rec.get("oxylabs_port"),
                proxy_host=OXYLABS if rec.get("oxylabs_port") else None,
                auth_mode="oauth",
                provider=str(rec.get("provider") or provider),
                email=str(rec["email"]).strip(),
                password=str(rec["password"]),
                totp_secret=parse_totp_secret(str(totp_raw)) if totp_raw else None,
                mail_code_url=str(rec.get("mail_code_url") or "").strip() or None,
            ))
            imported.append(name)
        return {"ok": True, "imported": imported}

    @mcp.tool()
    async def proxy_account_remove(name: str) -> dict[str, Any]:
        """Remove an account from the pool."""
        return {"ok": await asyncio.to_thread(store.remove, name.strip())}

    @mcp.tool()
    async def proxy_account_login(name: str, headed: bool = True, timeout_s: float = 120.0) -> dict[str, Any]:
        """Run automated OAuth login with 2FA TOTP and mail-code polling for a stored account."""
        accounts = await asyncio.to_thread(store.accounts)
        pair = next(((i, a) for i, a in enumerate(accounts) if a.name == name), None)
        if pair is None:
            return {"error": f"账号不存在: {name}"}
        idx, acc = pair
        oxylabs = await asyncio.to_thread(store.get_oxylabs)
        proxy = acc.proxy(oxylabs, slot_index=idx)
        tokens = await auto_login_oauth(
            acc.email or "",
            acc.password or "",
            acc.totp_secret,
            mail_code_url=acc.mail_code_url,
            provider=acc.provider,
            proxy=proxy,
            headed=headed,
            timeout_s=timeout_s,
        )
        updated = await asyncio.to_thread(store.update_tokens, name, tokens, sync_cli_profile=True)
        return {"ok": True, "name": updated.name, "plan_type": updated.plan_type, "logged_in": updated.is_ready()}

    @mcp.tool()
    async def proxy_account_quota(name: str = "") -> dict[str, Any]:
        """Fetch 5h / 7d remaining quota for one or all Codex OAuth accounts."""
        accounts = await asyncio.to_thread(store.accounts)
        oxylabs = await asyncio.to_thread(store.get_oxylabs)
        results = []
        for idx, acc in enumerate(accounts):
            if name and acc.name != name:
                continue
            if acc.provider != "codex" or acc.auth_mode != "oauth" or not acc.is_ready():
                continue
            try:
                snap = await fetch_quota(acc.access_token or "", acc.chatgpt_account_id, proxy=acc.proxy(oxylabs, idx))
                await asyncio.to_thread(store.update_quota, acc.name, snap)
                results.append({
                    "name": acc.name,
                    "plan_type": snap.plan_type,
                    "5h_remaining_percent": None if snap.primary_used_percent is None else max(0.0, 100.0 - snap.primary_used_percent),
                    "7d_remaining_percent": None if snap.secondary_used_percent is None else max(0.0, 100.0 - snap.secondary_used_percent),
                })
            except CodexAuthError as exc:
                results.append({"name": acc.name, "error": str(exc)})
        return {"results": results}

    @mcp.tool()
    async def proxy_totp(name: str) -> dict[str, Any]:
        """Generate the live 6-digit 2FA TOTP code for a stored account."""
        acc = await asyncio.to_thread(store.get, name.strip())
        if acc is None or not acc.totp_secret:
            return {"error": "该账号未配置 2FA Key"}
        code, rem = generate_totp(acc.totp_secret)
        return {"ok": True, "code": code, "remaining_seconds": round(rem, 1)}

    @mcp.tool()
    async def proxy_pool_config(
        mode: str = "direct",
        host: str = "",
        port: int = 0,
        username: str = "",
        password: str = "",
        country: str = "",
        session_minutes: int = 30,
        port_start: int | None = None,
        port_end: int | None = None,
        local_ips: str = "",
    ) -> dict[str, Any]:
        """Configure upstream proxy pool: direct, local_ip_pool, residential_sticky, or dedicated_isp."""
        if mode == "direct":
            await asyncio.to_thread(store.clear_oxylabs)
            return {"ok": True, "mode": "direct"}
        if mode == "local_ip_pool":
            cfg = OxylabsConfig(mode="local_ip_pool", local_ips=local_ips or ",".join(detect_local_public_ips()))
            if not cfg.resolved_local_ips():
                return {"error": "当前设备未检测到可用公网 IP"}
            await asyncio.to_thread(store.set_oxylabs, cfg)
            return {"ok": True, "mode": mode, "local_ips": cfg.resolved_local_ips()}
        cfg = OxylabsConfig(
            mode=mode,
            host=host or (OXYLABS_RESIDENTIAL if mode == "residential_sticky" else OXYLABS),
            port=port or (7777 if mode == "residential_sticky" else 8000),
            username=username or None,
            password=password or None,
            country=country or None,
            session_minutes=session_minutes,
            port_start=port_start,
            port_end=port_end,
            scheme="http" if mode == "residential_sticky" else "https",
        )
        await asyncio.to_thread(store.set_oxylabs, cfg)
        return {"ok": True, "mode": mode}

    @mcp.tool()
    async def proxy_server_start(port: int = 8410, failover: bool = True, custom_token: str = "") -> dict[str, Any]:
        """Start the unified OpenAI / Anthropic / Gemini reverse proxy node on 127.0.0.1."""
        token = None
        if custom_token.strip() or not await asyncio.to_thread(store.has_token):
            token = await asyncio.to_thread(store.rotate_token, custom_token.strip() or None)
        status = await asyncio.to_thread(runtime.start, port, failover)
        out: dict[str, Any] = {"ok": True, "server": status}
        if token:
            out["token"] = token
        return out

    @mcp.tool()
    async def proxy_server_stop() -> dict[str, Any]:
        """Stop the unified reverse proxy node."""
        return {"ok": True, "server": await asyncio.to_thread(runtime.stop)}

    @mcp.tool()
    async def proxy_token_generate(custom_token: str = "") -> dict[str, Any]:
        """Generate a random Bearer token or set a custom Bearer token for the reverse proxy node."""
        token = await asyncio.to_thread(store.rotate_token, custom_token.strip() or None)
        return {"ok": True, "token": token}

    return mcp
