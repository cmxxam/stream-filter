import hashlib
import ipaddress
import math
import secrets
import socket
import sys
import time
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

import psutil
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from qrcode import QRCode
from qrcode.image.svg import SvgPathImage

COOKIE_NAME = "stream_filter_device"
LAN_NETWORKS = (
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def lan_addresses() -> list[str]:
    addresses = set()
    for entries in psutil.net_if_addrs().values():
        for entry in entries:
            if entry.family == socket.AF_INET:
                address = ipaddress.ip_address(entry.address)
                if any(address in network for network in LAN_NETWORKS):
                    addresses.add(str(address))
    return sorted(addresses)


def validate_pairing_url(value: str) -> str:
    url = urlsplit(value)
    if (
        url.scheme not in {"http", "https"}
        or not url.hostname
        or url.username is not None
        or url.password is not None
        or url.path not in {"", "/"}
        or url.query
        or url.fragment
    ):
        raise ValueError("配对地址必须是电脑的局域网 HTTP/HTTPS 地址，不包含路径或凭据")
    address = ipaddress.ip_address(url.hostname)
    if not (address.is_loopback or any(address in network for network in LAN_NETWORKS)):
        raise ValueError("配对地址必须使用电脑的局域网 IP")
    if url.port is None:
        raise ValueError("配对地址必须包含服务端口")
    return value.rstrip("/")


class PairingManager:
    def __init__(self, token_ttl_s: float = 300, session_ttl_s: float = 43200):
        if any(not math.isfinite(value) or value <= 0 for value in (token_ttl_s, session_ttl_s)):
            raise ValueError("配对令牌与设备会话有效期必须大于零且有限")
        self.token_ttl_s = token_ttl_s
        self.session_ttl_s = session_ttl_s
        self.allowed_hosts = {"localhost", "127.0.0.1", "::1"}
        self._pending: tuple[str, float] | None = None
        self._sessions: dict[str, float] = {}

    def issue(self, base_url: str) -> dict:
        base_url = validate_pairing_url(base_url)
        self.allowed_hosts.add(urlsplit(base_url).hostname)
        token = secrets.token_urlsafe(32)
        self._pending = (self._digest(token), time.monotonic() + self.token_ttl_s)
        return {
            "token": token,
            "url": f"{base_url}/pair#token={token}",
            "expires_in": self.token_ttl_s,
        }

    def redeem(self, token: str) -> str:
        now = time.monotonic()
        self._prune(now)
        if (
            self._pending is None
            or self._pending[1] <= now
            or not secrets.compare_digest(self._pending[0], self._digest(token))
        ):
            raise ValueError("配对令牌无效或过期，请在电脑重新生成")
        if len(self._sessions) >= 32:
            raise ValueError("已配对设备数量达到限制，请在电脑撤销旧设备")
        credential = secrets.token_urlsafe(32)
        self._sessions[self._digest(credential)] = now + self.session_ttl_s
        self._pending = None
        return credential

    def valid(self, credential: str | None) -> bool:
        now = time.monotonic()
        self._prune(now)
        return credential is not None and self._sessions.get(self._digest(credential), 0) > now

    def revoke(self, credential: str | None) -> None:
        if credential:
            self._sessions.pop(self._digest(credential), None)

    def revoke_all(self) -> None:
        self._pending = None
        self._sessions.clear()

    def _prune(self, now: float) -> None:
        self._sessions = {key: expiry for key, expiry in self._sessions.items() if expiry > now}

    @staticmethod
    def _digest(value: str) -> str:
        return hashlib.sha256(value.encode()).hexdigest()


class PairingInvitation(BaseModel):
    base_url: str = Field(min_length=1, max_length=256)
    target: Literal["mobile"] | None = None


class PairingRedemption(BaseModel):
    token: str = Field(min_length=1, max_length=128)


@dataclass(frozen=True)
class PairingConnection:
    host: str
    port: int
    platform: str
    entry: str
    guard_invitations: bool = False


def connection_addresses(host: str | None, port: int, scheme: str) -> list[dict]:
    result = []
    stats = psutil.net_if_stats()
    for interface, entries in psutil.net_if_addrs().items():
        if interface in stats and not stats[interface].isup:
            continue
        for entry in entries:
            if entry.family != socket.AF_INET:
                continue
            address = ipaddress.ip_address(entry.address)
            if address.is_loopback or address.is_link_local:
                continue
            if not any(address in network for network in LAN_NETWORKS):
                continue
            if host is not None and host not in {"0.0.0.0", str(address)}:
                continue
            result.append(
                {
                    "interface": interface,
                    "address": str(address),
                    "url": f"{scheme}://{address}:{port}",
                }
            )
    return result


def pairing_connection_info(binding: PairingConnection | None, port: int, scheme: str) -> dict:
    mode = "unknown"
    if binding is not None:
        address = ipaddress.ip_address(binding.host)
        mode = "loopback" if address.is_loopback else "lan"
    candidates = connection_addresses(binding.host if binding else None, port, scheme)
    guarded = bool(binding and binding.guard_invitations)
    return {
        "mode": mode,
        "host": binding.host if binding else None,
        "port": port,
        "server_platform": binding.platform
        if binding
        else {"win32": "windows", "darwin": "macos"}.get(sys.platform, "other"),
        "entry": binding.entry if binding else "unreported",
        "candidates": candidates,
        "guarded": guarded,
        "can_generate": bool(candidates) and (mode == "lan" or not guarded),
    }


def create_pairing_router(
    manager: PairingManager, static_dir, connection: PairingConnection | None = None
) -> APIRouter:
    from stream_filter.server.auth import is_local_connection

    router = APIRouter()

    @router.get("/api/pairing/connection")
    async def connection_status(request: Request):
        return JSONResponse(
            pairing_connection_info(connection, request.scope["server"][1], request.url.scheme),
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/pair")
    async def pair_page():
        return FileResponse(
            static_dir / "pair.html",
            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
        )

    @router.get("/api/pairing/status")
    async def pairing_status(request: Request):
        return {
            "local": is_local_connection(request),
            "paired": manager.valid(request.cookies.get(COOKIE_NAME)),
        }

    @router.get("/api/pairing/addresses")
    async def pairing_addresses(request: Request):
        port = request.scope["server"][1]
        return {
            "addresses": [f"{request.url.scheme}://{address}:{port}" for address in lan_addresses()]
        }

    @router.post("/api/pairing/token")
    async def issue_token(body: PairingInvitation, request: Request):
        if connection and connection.guard_invitations:
            info = pairing_connection_info(
                connection, request.scope["server"][1], request.url.scheme
            )
            if not info["can_generate"]:
                raise HTTPException(
                    409, "当前服务仅本机访问或没有可用电脑地址，请先查看开启与连接教程"
                )
            if body.base_url.rstrip("/") not in {item["url"] for item in info["candidates"]}:
                raise HTTPException(422, "请选择当前服务列出的电脑局域网地址及端口")
        try:
            url = urlsplit(validate_pairing_url(body.base_url))
            if not (
                ipaddress.ip_address(url.hostname).is_loopback or url.hostname in lan_addresses()
            ):
                raise ValueError("配对地址必须属于这台电脑的已连接网卡")
            if url.port != request.scope["server"][1]:
                raise ValueError("配对地址端口必须与当前服务端口一致")
            invitation = manager.issue(body.base_url)
            if body.target == "mobile":
                invitation["url"] = invitation["url"].replace("/pair#", "/pair?target=mobile#")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        qr = QRCode(border=4)
        qr.add_data(invitation["url"])
        qr.make(fit=True)
        invitation["qr_svg"] = qr.make_image(image_factory=SvgPathImage).to_string(
            encoding="unicode"
        )
        return JSONResponse(invitation, headers={"Cache-Control": "no-store"})

    @router.post("/api/pairing/redeem")
    async def redeem_token(body: PairingRedemption, request: Request):
        try:
            credential = manager.redeem(body.token)
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        response = JSONResponse({"paired": True}, headers={"Cache-Control": "no-store"})
        response.set_cookie(
            COOKIE_NAME,
            credential,
            max_age=math.ceil(manager.session_ttl_s),
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https",
        )
        return response

    @router.post("/api/pairing/logout")
    async def logout(request: Request):
        manager.revoke(request.cookies.get(COOKIE_NAME))
        response = JSONResponse({"paired": False})
        response.delete_cookie(COOKIE_NAME, httponly=True, samesite="strict")
        return response

    @router.post("/api/pairing/revoke")
    async def revoke_devices():
        manager.revoke_all()
        return {"revoked": True}

    return router
