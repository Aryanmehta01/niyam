"""Polite, cached, resumable HTTP for rbi.org.in.

Rules (non-negotiable, see the ingest brief):
- at most one request per second, plus random jitter, across the whole process;
- gzip on the wire, a generic browser User-Agent and nothing that identifies a person;
- every successful response is cached on disk under ``data/raw/http/`` keyed by method + URL + the
  meaningful POST parameters, with an append-only ``data/raw/manifest.jsonl``; a cached URL is never
  fetched again (resumable by construction);
- HTTP 418 or the F5 "Unauthorised Access" page raises :class:`WafBlocked`; the crawl stops at once.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import random
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0 Safari/537.36"
)
HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip",
}
MIN_INTERVAL_S = 1.0
JITTER_S = 0.5
# ASP.NET state fields change on every GET; they are not part of a request's identity.
VOLATILE_FIELDS = {
    "__VIEWSTATE",
    "__VIEWSTATEGENERATOR",
    "__EVENTVALIDATION",
    "__EVENTTARGET",
    "__EVENTARGUMENT",
}


def is_waf_page(status: int, body: bytes) -> bool:
    """HTTP 418, or the small F5 page (title "Unauthorised Access" plus a "Support ID").

    Matching only the phrase would misfire on cyber-security directions that talk about unauthorised
    access, so the block page is recognised by its title and the Support ID it always carries.
    """
    if status == 418:
        return True
    head = body[:4000]
    return b"<title>Unauthorised Access" in head and b"Support ID" in body[:8000]


class WafBlocked(RuntimeError):
    """The site's WAF answered (HTTP 418 / F5 block page). Stop crawling and back off."""


class TransientHttpError(RuntimeError):
    pass


@dataclass(slots=True)
class Response:
    url: str
    status: int
    body: bytes
    content_type: str
    from_cache: bool

    @property
    def text(self) -> str:
        charset = "utf-8"
        if "charset=" in self.content_type:
            charset = self.content_type.split("charset=")[-1].split(";")[0].strip() or "utf-8"
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def cache_key(method: str, url: str, data: dict[str, str] | None = None) -> str:
    ident = {k: v for k, v in sorted((data or {}).items()) if k not in VOLATILE_FIELDS}
    raw = json.dumps([method.upper(), url, ident], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


class PoliteClient:
    """One instance per process. Not thread-safe (it does not need to be: we crawl serially)."""

    def __init__(self, raw_dir: Path, *, offline: bool = False, min_interval: float = MIN_INTERVAL_S) -> None:
        self.raw_dir = raw_dir
        self.store = raw_dir / "http"
        self.manifest_path = raw_dir / "manifest.jsonl"
        self.offline = offline
        self.min_interval = min_interval
        self.store.mkdir(parents=True, exist_ok=True)
        self.manifest: dict[str, dict[str, Any]] = {}
        if self.manifest_path.exists():
            with self.manifest_path.open() as fh:
                for line in fh:
                    if line.strip():
                        rec = json.loads(line)
                        self.manifest[rec["key"]] = rec
        self._client: httpx.Client | None = None
        self._last_request = 0.0
        self.requests_made = 0
        self.bytes_on_wire = 0

    # ---- cache --------------------------------------------------------------------------------
    def _path(self, key: str) -> Path:
        return self.store / key[:2] / f"{key}.gz"

    def cached(self, method: str, url: str, data: dict[str, str] | None = None) -> Response | None:
        key = cache_key(method, url, data)
        rec = self.manifest.get(key)
        if rec is None:
            return None
        path = self._path(key)
        if not path.exists():
            return None
        return Response(
            rec["url"], rec["status"], gzip.decompress(path.read_bytes()), rec.get("content_type", ""), True
        )

    def is_cached(self, method: str, url: str, data: dict[str, str] | None = None) -> bool:
        key = cache_key(method, url, data)
        return key in self.manifest and self._path(key).exists()

    def _save(self, key: str, method: str, url: str, data: dict[str, str] | None, resp: Response) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(resp.body, compresslevel=6))
        tmp.rename(path)
        rec = {
            "key": key,
            "method": method,
            "url": url,
            "params": {k: v for k, v in sorted((data or {}).items()) if k not in VOLATILE_FIELDS},
            "status": resp.status,
            "content_type": resp.content_type,
            "bytes": len(resp.body),
            "sha256": hashlib.sha256(resp.body).hexdigest(),
            "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        with self.manifest_path.open("a") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.manifest[key] = rec

    # ---- network ------------------------------------------------------------------------------
    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(
                headers=HEADERS, timeout=httpx.Timeout(60.0, connect=20.0), follow_redirects=True
            )
        return self._client

    def _throttle(self) -> None:
        wait = self._last_request + self.min_interval + random.uniform(0.0, JITTER_S) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._last_request = time.monotonic()

    @retry(
        retry=retry_if_exception_type(TransientHttpError),
        stop=stop_after_attempt(4),
        wait=wait_exponential(multiplier=2, min=4, max=60),
        reraise=True,
    )
    def _send(self, method: str, url: str, data: dict[str, str] | None, referer: str | None) -> Response:
        self._throttle()
        headers = {"Referer": referer} if referer else {}
        try:
            r = self._http().request(method, url, data=data, headers=headers)
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError) as exc:
            raise TransientHttpError(f"{type(exc).__name__}: {exc}") from exc
        self.requests_made += 1
        self.bytes_on_wire += r.num_bytes_downloaded
        self.last_encoding = r.headers.get("content-encoding", "")
        body = r.content
        if is_waf_page(r.status_code, body):
            raise WafBlocked(f"WAF block (HTTP {r.status_code}) on {url}")
        if r.status_code >= 500 or r.status_code == 429:
            raise TransientHttpError(f"HTTP {r.status_code} on {url}")
        return Response(str(r.url), r.status_code, body, r.headers.get("content-type", ""), False)

    def fetch(
        self,
        url: str,
        *,
        method: str = "GET",
        data: dict[str, str] | None = None,
        referer: str | None = None,
        refresh: bool = False,
    ) -> Response:
        """Cached fetch. 200 and 404 responses are cached; other statuses are returned but not cached."""
        key = cache_key(method, url, data)
        if not refresh:
            hit = self.cached(method, url, data)
            if hit is not None:
                return hit
        if self.offline:
            raise FileNotFoundError(
                f"not in cache (offline): {method} {url} {data and {k: v for k, v in data.items() if k not in VOLATILE_FIELDS}}"
            )
        resp = self._send(method.upper(), url, data, referer)
        if resp.status in (200, 404):
            self._save(key, method.upper(), url, data, resp)
        return resp

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
