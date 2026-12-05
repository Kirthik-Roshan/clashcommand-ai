"""Protect the local browser app and API from other websites."""

import re

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

APP_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' blob:; media-src 'self' blob:; "
    "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
)
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}
LOOPBACK = r"localhost|127\.0\.0\.1|\[::1\]"


class BrowserSecurity:
    def __init__(self, app: ASGIApp, *, allow_test_host: bool = False):
        self.app = app
        hosts = f"{LOOPBACK}|testserver" if allow_test_host else LOOPBACK
        self.local_host = re.compile(rf"(?:{hosts})(?::[0-9]{{1,5}})?", re.IGNORECASE)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        is_websocket = scope["type"] == "websocket"
        is_api = scope["path"].startswith("/api/")
        scheme = {"ws": "http", "wss": "https"}.get(scope["scheme"], scope["scheme"])
        hosts = headers.getlist("host")
        origins = headers.getlist("origin")
        host = hosts[0].lower() if len(hosts) == 1 and self.local_host.fullmatch(hosts[0]) else None

        async def secured_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                response = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    response.setdefault(name, value)
                if is_api:
                    response.setdefault("Cache-Control", "no-store")
                if scope["path"] == "/":
                    websocket = f" {'wss' if scheme == 'https' else 'ws'}://{host}" if host else ""
                    response["Content-Security-Policy"] = f"{APP_CSP}; connect-src 'self'{websocket}"
            await send(message)

        error = None
        if host is None:
            error = "Use a loopback address to open ClashCommand."
        elif (is_api or is_websocket) and (
            headers.get("sec-fetch-site") == "cross-site"
            or (origins and [origin.lower() for origin in origins] != [f"{scheme}://{host}"])
        ):
            error = "Open the API from the same origin as ClashCommand."

        if error is None:
            await self.app(scope, receive, secured_send)
        elif is_websocket:
            await send({"type": "websocket.close", "code": 1008})
        else:
            response = JSONResponse({"detail": {"code": "UNTRUSTED_REQUEST", "message": error}}, status_code=403)
            await response(scope, receive, secured_send)
