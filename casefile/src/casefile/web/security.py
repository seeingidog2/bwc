"""Local-only access control for the web UI.

The UI can approve outbound records requests, so "it only listens on 127.0.0.1" is not
enough: any web page you visit can make your browser POST to localhost (CSRF), and a DNS-
rebinding page can even read the responses. Three layers, Jupyter-style:

  1. Host header must be 127.0.0.1:<port> or localhost:<port> (defeats DNS rebinding).
  2. A random per-process token. `casefile web` prints a link with ?token=...; visiting it
     sets an HttpOnly, SameSite=Strict cookie. Every other request needs that cookie, so other
     sites (and other local users' browsers) get 401.
  3. State-changing requests must come from our own origin (Origin / Sec-Fetch-Site).
"""

from __future__ import annotations

import secrets
from urllib.parse import urlsplit

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import PlainTextResponse, RedirectResponse, Response
from starlette.types import ASGIApp

COOKIE = "casefile_session"
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def new_token() -> str:
    return secrets.token_urlsafe(32)


class LocalOnly(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, token: str, port: int | None) -> None:
        super().__init__(app)
        self.token = token
        self.port = port

    def _host_ok(self, host: str) -> bool:
        try:
            u = urlsplit("//" + host)
            name, port = u.hostname, u.port
        except ValueError:
            return False
        if name not in LOOPBACK:
            return False
        return self.port is None or port is None or port == self.port

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        host = request.headers.get("host", "")
        if not self._host_ok(host):
            return PlainTextResponse("casefile only serves 127.0.0.1 / localhost", 400)

        # Exchange the printed link's token for a cookie, then drop it from the URL.
        q = request.query_params.get("token")
        if q is not None and request.method == "GET":
            if not secrets.compare_digest(q, self.token):
                return PlainTextResponse("wrong token: use the link `casefile web` printed", 401)
            resp = RedirectResponse(request.url.remove_query_params("token"), 303)
            resp.set_cookie(COOKIE, self.token, httponly=True, samesite="strict", path="/")
            return resp

        if request.url.path.startswith("/static/"):
            return await call_next(request)  # css/js only, no data

        cookie = request.cookies.get(COOKIE, "")
        if not (cookie and secrets.compare_digest(cookie, self.token)):
            return PlainTextResponse(
                "not signed in: open the link that `casefile web` printed (it has ?token=...)",
                401,
            )

        if request.method not in SAFE_METHODS:
            site = request.headers.get("sec-fetch-site")
            if site is not None and site not in ("same-origin", "none"):
                return PlainTextResponse("cross-site request refused", 403)
            origin = request.headers.get("origin")
            if origin is not None and urlsplit(origin).netloc != host:
                return PlainTextResponse("cross-origin request refused", 403)
        return await call_next(request)
