"""One HTTP path to api.hanzo.ai for both clients: the credential, optional org/project headers, retries, refusals.

Stdlib only (urllib), so a zero-dependency harness can import it.
"""

from __future__ import annotations

import os
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping
from importlib import metadata

import hanzo_login as login

from .errors import Error, Denied, Unavailable, refusal

DEFAULT_BASE = "https://api.hanzo.ai"
try:
    # one statement of the version: the installed distribution's (pyproject.toml)
    VERSION = metadata.version("hanzo-research")
except metadata.PackageNotFoundError:
    VERSION = "source"
# A body past this is refused rather than read (the crate's cap is 8 MiB, which the hanzo
# org's run listing, 1.5 MB at 330 runs, passes at about 1,800 runs).
MAX_RESPONSE_BYTES = 64 << 20
# 503 is the research store's failover answer ("retry"): asked again after 2, 4 and 8 s.
WAITS = (2, 4, 8)
LOOPBACK = ("127.0.0.1", "localhost", "::1")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        raise Error(f"redirect to {newurl} refused", code, req.get_method(), urllib.parse.urlsplit(req.full_url).path)


class Transport:
    """Base URL, credential, and optional org/project headers shared by `Research` and `Arena`.

    `token` None resolves `hanzo_login`'s credential (`HANZO_API_KEY`, else `hanzo auth token`,
    else the legacy stored key) on the first call that needs one; "" sends no credential.
    Hanzo IAM and `api.hanzo.ai` own all authentication and org/project authorization: this
    transport sends `Authorization: Bearer <token>` and, when explicitly configured,
    `X-Org-Id` (`org=` or `HANZO_ORG_ID`) and `X-Project-Id` (`project=`, `RESEARCH_PROJECT`,
    or `HANZO_PROJECT_ID`) without inspecting JWT claims client-side.
    """

    def __init__(
        self,
        base: str | None = None,
        token: str | None = None,
        org: str | None = None,
        project: str | None = None,
        timeout: float = 120.0,
    ):
        self.base = (base or os.environ.get("RESEARCH_BASE") or DEFAULT_BASE).rstrip("/")
        parts = urllib.parse.urlsplit(self.base)
        if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname in LOOPBACK):
            # a bearer token never crosses a network in the clear
            raise ValueError(f"base {self.base!r} is neither https nor http on this machine")
        self.timeout = timeout
        self._token = token
        self._cli = False
        raw_org = org if org is not None else os.environ.get("HANZO_ORG_ID")
        self._org = (raw_org or "").strip() or None
        raw_project = (
            project
            if project is not None
            else (os.environ.get("RESEARCH_PROJECT") or os.environ.get("HANZO_PROJECT_ID"))
        )
        self._project = (raw_project or "").strip() or None
        self._checked = False
        self._opener = urllib.request.build_opener(_NoRedirect)

    # ── identity ────────────────────────────────────────────────────────────────

    @property
    def token(self) -> str:
        if self._token is None:
            cred = login.credential()
            self._token, self._cli = cred.secret, cred.source == "login"
        if not self._checked:
            self._check()
        return self._token

    @property
    def project(self) -> str:
        """The configured project, or `default` when none is set."""
        return self._project or "default"

    @property
    def org(self) -> str | None:
        """The explicitly requested org (`org=` or `HANZO_ORG_ID`), or None when server/IAM decides."""
        return self._org

    def _check(self) -> None:
        tok = self._token or ""
        if any(not 32 < ord(ch) < 127 for ch in tok):
            # never echoed: the value is a secret
            raise Denied("the credential holds characters an HTTP header cannot carry")
        self._checked = True

    # ── calls ───────────────────────────────────────────────────────────────────

    def get(self, path: str, query: Mapping[str, Any] | None = None, auth: bool = True) -> Any:
        return json.loads(self.call("GET", path, query, None, auth) or b"null")

    def post(
        self,
        path: str,
        body: Any,
        query: Mapping[str, Any] | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Any:
        return json.loads(self.call("POST", path, query, body, True, extra_headers=extra_headers) or b"null")

    def delete(
        self,
        path: str,
        query: Mapping[str, Any] | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> Any:
        return json.loads(self.call("DELETE", path, query, None, True, extra_headers=extra_headers) or b"null")

    def post_zap(
        self,
        path: str,
        payload: bytes,
        *,
        timeout: float | None = None,
        content_type: str = "application/x-zap",
    ) -> tuple[int, bytes]:
        """POST raw binary ZAP v2 envelope(s) to `/v1/zap`, returning `(http_status, raw_bytes)`."""
        url = self.base + path
        hdrs = self._headers(True, False)
        hdrs["Content-Type"] = content_type
        hdrs["Accept"] = content_type
        req = urllib.request.Request(url, data=payload, method="POST", headers=hdrs)  # noqa: S310
        try:
            with self._opener.open(req, timeout=timeout or self.timeout) as r:
                return int(getattr(r, "status", 200) or 200), _read(r, "POST", path)
        except urllib.error.HTTPError as e:
            raw = _read(e, "POST", path) if e.fp else b""
            return int(e.code), raw

    def open_stream(
        self,
        path: str,
        query: Mapping[str, Any] | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Open a live Server-Sent Events (`text/event-stream`) HTTP response stream."""
        url = self.base + path + _query(query)
        hdrs = self._headers(True, False)
        hdrs["Accept"] = "text/event-stream"
        hdrs["Cache-Control"] = "no-cache"
        req = urllib.request.Request(url, method="GET", headers=hdrs)  # noqa: S310
        return self._opener.open(req, timeout=timeout or self.timeout)

    def call(
        self,
        method: str,
        path: str,
        query: Mapping[str, Any] | None,
        body: Any,
        auth: bool,
        extra_headers: Mapping[str, str] | None = None,
    ) -> bytes:
        """One request; its raw answer on 2xx, else the typed error. 503 is asked again after 2, 4 and 8 s."""
        url = self.base + path + _query(query)
        data = None if body is None else json.dumps(body, allow_nan=False).encode()
        waits = list(WAITS)
        refreshed = False
        while True:
            # the base is https, or http to this machine, checked in __init__
            hdrs = self._headers(auth, data is not None)
            if extra_headers:
                hdrs.update(extra_headers)
            req = urllib.request.Request(url, data=data, method=method, headers=hdrs)  # noqa: S310
            try:
                with self._opener.open(req, timeout=self.timeout) as r:
                    return _read(r, method, path)
            except urllib.error.HTTPError as e:
                raw = _read(e, method, path) if e.fp else b""
                if e.code == 503 and waits:
                    time.sleep(waits.pop(0))
                    continue
                if e.code == 401 and auth and self._cli and not refreshed:
                    # a CLI token lives about an hour: fetch the current one and ask once more
                    login.forget()
                    refreshed, self._token, self._checked = True, login.credential().secret, False
                    continue
                err = refusal(e.code, raw, method, path, _retry(e.headers))
                if isinstance(err, Denied) and auth and not self._token:
                    err.message += " (no credential: set HANZO_API_KEY or run `hanzo auth login`)"
                    err.args = (f"{method} {path}: {err.status}: {err.message}",)
                raise err from None
            except Error:
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                raise Unavailable(f"no answer: {getattr(e, 'reason', e)}", 0, method, path) from None

    def _headers(self, auth: bool, body: bool) -> dict[str, str]:
        h = {"Accept": "application/json", "User-Agent": f"hanzo-research/{VERSION} (python)"}
        if body:
            h["Content-Type"] = "application/json"
        if auth:
            tok = self.token
            if tok:
                h["Authorization"] = f"Bearer {tok}"
            if self._project:
                h["X-Project-Id"] = self._project
            if self._org:
                h["X-Org-Id"] = self._org
        return h


def _query(q: Mapping[str, Any] | None) -> str:
    pairs = []
    for k, v in (q or {}).items():
        if v is None or v == "":
            continue
        if isinstance(v, bool):
            v = "true" if v else "false"
        pairs.append(f"{urllib.parse.quote(str(k), safe='')}={urllib.parse.quote(str(v), safe='')}")
    return "?" + "&".join(pairs) if pairs else ""


def _read(r: Any, method: str, path: str) -> bytes:
    raw = r.read(MAX_RESPONSE_BYTES + 1)
    if len(raw) > MAX_RESPONSE_BYTES:
        raise Error(f"answer past {MAX_RESPONSE_BYTES} bytes refused", getattr(r, "status", 0) or 0, method, path)
    return bytes(raw)


def _retry(headers: Any) -> float | None:
    v = headers.get("Retry-After") if headers else None
    try:
        return float(v) if v else None
    except ValueError:
        return None
