import ipaddress

from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import HTTPConnection
from starlette.responses import JSONResponse, RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from stream_filter.server.pairing import COOKIE_NAME, PairingManager

PUBLIC_PATHS = {"/pair", "/static/pair.js", "/static/style.css", "/api/pairing/status"}
LOCAL_PATHS = {
    "/ws/audio",
    "/api/settings",
    "/api/settings/key",
    "/api/models",
    "/api/asr/engine",
    "/api/context",
    "/api/strength",
    "/api/pairing/token",
    "/api/pairing/revoke",
    "/api/pairing/addresses",
    "/api/pairing/connection",
    "/api/file",
    "/api/audio/stop",
    "/api/audio/sources",
    "/api/audio/permission",
    "/api/audio/live",
    "/api/audio/pause",
    "/api/audio/scope",
    "/api/subtitle/import",
    "/api/audio/response-policy",
    "/api/online-services",
    "/api/online-services/test",
    "/api/profile",
    "/api/scenes",
    "/docs",
    "/docs/oauth2-redirect",
    "/openapi.json",
    "/redoc",
}


def is_local_connection(connection: HTTPConnection) -> bool:
    return (
        connection.client is not None and ipaddress.ip_address(connection.client.host).is_loopback
    )


def connection_authorized(connection: HTTPConnection, manager: PairingManager) -> bool:
    return is_local_connection(connection) or manager.valid(connection.cookies.get(COOKIE_NAME))


class PairingMiddleware:
    def __init__(self, app: ASGIApp, manager: PairingManager):
        self.app = app
        self.manager = manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        trusted = TrustedHostMiddleware(
            self.authorize, allowed_hosts=list(self.manager.allowed_hosts), www_redirect=False
        )
        await trusted(scope, receive, send)

    async def authorize(self, scope: Scope, receive: Receive, send: Send) -> None:
        connection = HTTPConnection(scope)
        path = scope["path"]
        origin = connection.headers.get("origin")
        scheme = {"ws": "http", "wss": "https"}.get(scope["scheme"], scope["scheme"])
        expected_origin = f"{scheme}://{connection.headers['host']}"
        if origin and origin != expected_origin:
            await self.reject(scope, receive, send, 403, "拒绝跨来源访问")
            return
        local = is_local_connection(connection)
        if (path in LOCAL_PATHS or path.startswith("/api/scenes/")) and not local:
            await self.reject(scope, receive, send, 403, "此操作只能在电脑本机执行")
            return
        public = scope["type"] == "http" and (
            (scope["method"] in {"GET", "HEAD"} and path in PUBLIC_PATHS)
            or (scope["method"] == "POST" and path == "/api/pairing/redeem")
        )
        if not public and not connection_authorized(connection, self.manager):
            if scope["type"] == "http" and path in {"/", "/mobile", "/mobile/"}:
                target = "/pair?target=mobile" if path.startswith("/mobile") else "/pair"
                await RedirectResponse(target, status_code=303)(scope, receive, send)
            else:
                await self.reject(scope, receive, send, 401, "请先在电脑生成链接并配对")
            return
        if scope["type"] == "http" and scope["method"] in {"POST", "PUT", "PATCH", "DELETE"}:
            content_type = connection.headers.get("content-type", "").split(";", 1)[0].strip()
            if content_type != "application/json":
                await self.reject(scope, receive, send, 415, "控制操作必须使用 application/json")
                return
        await self.app(scope, receive, send)

    @staticmethod
    async def reject(scope: Scope, receive: Receive, send: Send, status: int, detail: str):
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008, "reason": detail})
        else:
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)
