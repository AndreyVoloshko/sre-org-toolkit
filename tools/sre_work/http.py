"""Minimal JSON-over-HTTPS client on urllib. Knows only GET and POST; talks only to profile hosts."""

from __future__ import annotations

import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import urlencode, urlparse

from . import __version__
from .errors import ApiError, AuthError, SreError

ALLOWED_METHODS = frozenset({"GET", "POST"})
RETRY_STATUSES = frozenset({429, 502, 503, 504})
TLS_HINT = ("If your network re-signs TLS (a corporate proxy), set [network] ca_bundle in "
            "~/.sre-toolkit/config.toml to your company's CA file, or export SSL_CERT_FILE.")


@dataclass
class Request:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes | None
    timeout: float


@dataclass
class Response:
    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8")) if self.body else None


Transport = Callable[[Request], Response]

_default_transport: Transport | None = None


def set_default_transport(transport: Transport | None) -> None:
    """Test seam: route every HttpClient without an explicit transport through `transport`."""
    global _default_transport
    _default_transport = transport


def urllib_transport(ca_bundle: str | None = None) -> Transport:
    context = ssl.create_default_context(cafile=ca_bundle) if ca_bundle else ssl.create_default_context()

    def send(req: Request) -> Response:
        r = urllib.request.Request(req.url, data=req.body, method=req.method, headers=req.headers)
        try:
            with urllib.request.urlopen(r, timeout=req.timeout, context=context) as resp:
                return Response(resp.status, dict(resp.headers.items()), resp.read())
        except urllib.error.HTTPError as e:
            body = e.read() if e.fp is not None else b""
            return Response(e.code, dict(e.headers.items()) if e.headers else {}, body)

    return send


class HttpError(ApiError):
    def __init__(self, status: int, payload: Any, message: str, **kw):
        super().__init__(message, **kw)
        self.status = status
        self.payload = payload


def _error_text(payload: Any) -> str:
    """Pull a readable message out of a Rally or ServiceNow error body."""
    if isinstance(payload, dict):
        for value in payload.values():
            if isinstance(value, dict) and value.get("Errors"):
                return "; ".join(str(x) for x in value["Errors"])
        err = payload.get("error")
        if isinstance(err, dict):
            return " — ".join(str(err[k]) for k in ("message", "detail") if err.get(k))
    if isinstance(payload, str):
        return " ".join(payload.split())[:200]
    return ""


class HttpClient:
    def __init__(self, allowed_hosts: set[str], *, transport: Transport | None = None, timeout: float = 30.0,
                 ca_bundle: str | None = None, retries: int = 2, sleep: Callable[[float], None] = time.sleep):
        self.allowed_hosts = {h.lower() for h in allowed_hosts}
        self.transport = transport or _default_transport or urllib_transport(ca_bundle)
        self.timeout = timeout
        self.retries = retries
        self.sleep = sleep
        self.user_agent = f"sre-toolkit/{__version__}"

    def get_json(self, url: str, params: dict | None = None, headers: dict | None = None) -> Any:
        return self._request("GET", url, params, headers, None)

    def post_json(self, url: str, body: Any, params: dict | None = None, headers: dict | None = None) -> Any:
        return self._request("POST", url, params, headers, body)

    def _request(self, method: str, url: str, params: dict | None, headers: dict | None, body: Any) -> Any:
        if method not in ALLOWED_METHODS:
            raise SreError(f"HTTP method {method} is not allowed: the toolkit only reads (GET) and creates "
                           f"or updates (POST)")
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https":
            raise ApiError(f"refusing non-HTTPS URL for {host or url}")
        if host not in self.allowed_hosts:
            raise ApiError(f"host {host} is not in the profile", hint="Only hosts from the team profile are allowed.")
        if params:
            url = url + ("&" if "?" in url else "?") + urlencode(params)
        hdrs = {"Accept": "application/json", "User-Agent": self.user_agent}
        hdrs.update(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        attempts = 1 + (self.retries if method == "GET" else 0)
        resp: Response | None = None
        for attempt in range(attempts):
            try:
                resp = self.transport(Request(method, url, hdrs, data, self.timeout))
            except urllib.error.URLError as e:
                if isinstance(e.reason, ssl.SSLError):
                    raise ApiError(f"TLS error talking to {host}: {e.reason}", hint=TLS_HINT) from e
                if isinstance(e.reason, (TimeoutError, socket.timeout)) and attempt < attempts - 1:
                    self.sleep(2.0 ** attempt)
                    continue
                raise ApiError(f"cannot reach {host}: {e.reason}", hint="Check your network or VPN.") from e
            except ssl.SSLError as e:
                raise ApiError(f"TLS error talking to {host}: {e}", hint=TLS_HINT) from e
            except (TimeoutError, socket.timeout, ConnectionError) as e:
                if attempt < attempts - 1:
                    self.sleep(2.0 ** attempt)
                    continue
                raise ApiError(f"{host} did not answer: {e}", hint="Check your network or VPN.") from e
            if resp.status in RETRY_STATUSES and attempt < attempts - 1:
                self.sleep(self._retry_after(resp, attempt))
                continue
            break
        assert resp is not None
        return self._decode(resp, host)

    @staticmethod
    def _retry_after(resp: Response, attempt: int) -> float:
        value = {k.lower(): v for k, v in resp.headers.items()}.get("retry-after", "")
        try:
            return min(float(value), 10.0)
        except ValueError:
            return min(2.0 ** attempt, 10.0)

    @staticmethod
    def _decode(resp: Response, host: str) -> Any:
        try:
            payload: Any = resp.json()
        except (ValueError, UnicodeDecodeError):
            payload = resp.body.decode("utf-8", "replace")
        if resp.status in (401, 403):
            raise AuthError(f"{host} rejected the credentials (HTTP {resp.status})",
                            hint="Check with `sre auth status --check`; store a new key with `sre auth`.")
        if resp.status >= 400:
            detail = _error_text(payload)
            raise HttpError(resp.status, payload, f"{host} returned HTTP {resp.status}" + (f": {detail}" if detail else ""))
        if isinstance(payload, str):
            raise ApiError(f"{host} returned something that is not JSON (HTTP {resp.status})",
                           hint="A proxy login page or captive portal can cause this.")
        return payload
