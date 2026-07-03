"""DomainChecker: hybrid DNS + RDAP availability checking."""

from __future__ import annotations

import http.client
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlsplit

from . import constants
from .dns import DNSChecker
from .idn import to_ascii
from .models import CheckResult, DnsStatus, Status
from .registry import Registry


class DomainChecker:
    """Thread-safe, connection-pooling hybrid (DNS + RDAP) availability checker.

    Reuse a single instance across many checks to benefit from the cached
    registry data and pooled keep-alive connections.

    Availability is derived from the RDAP HTTP status code (404 -> free,
    200 -> taken), with a DNS SOA pre-check that settles taken domains
    without an RDAP call and answers TLDs that have no RDAP server at all.
    """

    def __init__(
        self,
        timeout: float = constants.DEFAULT_TIMEOUT,
        user_agent: str = constants.USER_AGENT,
        cache_path: Optional[str] = constants.DEFAULT_BOOTSTRAP_CACHE,
        max_retries: int = 2,
        use_dns: bool = True,
        dns_servers=None,
    ):
        self.timeout = timeout
        self.user_agent = user_agent
        self.max_retries = max_retries  # retries on transient failure / 429
        # DNS pre-check: shortcuts the (usually large) set of taken domains
        # away from RDAP, dodging rate limits, and answers TLDs with no RDAP.
        self.use_dns = use_dns
        self._dns = DNSChecker(servers=dns_servers) if use_dns else None
        self.registry = Registry(timeout=timeout, user_agent=user_agent,
                                 cache_path=cache_path)
        # Per-thread {host: HTTPSConnection} keep-alive pool.
        self._local = threading.local()

    # -- public API ---------------------------------------------------------

    def inspect(self, domain: str) -> CheckResult:
        """Full result: status + HTTP code + explanation. Never raises.

        Hybrid path: a DNS SOA pre-check settles taken domains instantly
        (no RDAP call); RDAP then confirms DNS-"free" candidates and resolves
        anything DNS left inconclusive.
        """
        original = domain
        domain = domain.strip().strip(".").lower()
        if not domain or "." not in domain:
            return CheckResult(original, Status.INVALID, None,
                               f"malformed domain: {original!r}")
        domain = to_ascii(domain)  # IDN -> punycode for DNS/RDAP lookups

        dns = self._dns.status(domain) if self.use_dns else None
        if dns is DnsStatus.TAKEN:
            return CheckResult(domain, Status.TAKEN, None,
                               "registered (DNS: apex delegated)")

        base = self.registry.endpoint_for(domain)
        if base is None:
            # No RDAP server for this TLD (e.g. .gg): fall back to DNS.
            if dns is DnsStatus.FREE:
                return CheckResult(domain, Status.FREE, None,
                                   "available (DNS: NXDOMAIN, no RDAP server)")
            return CheckResult(domain, Status.NO_RDAP, None,
                               f"no RDAP server for .{Registry.tld_of(domain)}")

        # DNS said FREE or was inconclusive -> confirm authoritatively via RDAP.
        url = base.rstrip("/") + "/domain/" + domain
        code = self._http_status(url)
        status, detail = self._interpret(code)
        return CheckResult(domain, status, code, detail)

    def check(self, domain: str) -> Status:
        """Return the granular Status for a single domain. Never raises."""
        return self.inspect(domain).status

    def is_free(self, domain: str) -> Optional[bool]:
        """True if free, False if taken, None on any inconclusive outcome."""
        status = self.check(domain)
        if status is Status.FREE:
            return True
        if status is Status.TAKEN:
            return False
        return None

    def inspect_many(
        self, domains: Iterable[str], workers: int = 12
    ) -> Dict[str, CheckResult]:
        """Concurrent full-detail check. Returns {domain: CheckResult}."""
        unique: List[str] = list(dict.fromkeys(domains))
        if not unique:
            return {}
        self.registry.ensure_loaded()
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            return {r.domain: r for r in pool.map(self.inspect, unique)}

    def check_many(
        self, domains: Iterable[str], workers: int = 12
    ) -> Dict[str, Status]:
        """Check many domains concurrently. Returns {domain: Status}.

        Duplicates are collapsed. `workers` bounds concurrency; too high risks
        registry rate limits (429 -> Status.RATE_LIMITED), so keep it modest.
        """
        unique: List[str] = list(dict.fromkeys(domains))
        if not unique:
            return {}

        # Resolve the bootstrap once, up front, so worker threads don't race.
        self.registry.ensure_loaded()

        results: Dict[str, Status] = {}
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            for domain, status in zip(unique, pool.map(self.check, unique)):
                results[domain] = status
        return results

    def is_free_many(
        self, domains: Iterable[str], workers: int = 12
    ) -> Dict[str, Optional[bool]]:
        """Concurrent variant of is_free. Returns {domain: True/False/None}."""
        def to_bool(s: Status) -> Optional[bool]:
            return True if s is Status.FREE else False if s is Status.TAKEN else None
        return {d: to_bool(s) for d, s in self.check_many(domains, workers).items()}

    def available_tlds(self) -> List[str]:
        """Sorted list of every TLD checkable via RDAP (bootstrap + fallbacks)."""
        return self.registry.available_tlds()

    def all_tlds(self) -> List[str]:
        """Sorted list of every delegated TLD (RDAP set + DNS-only ccTLDs)."""
        return self.registry.all_tlds()

    def close(self) -> None:
        """Close pooled connections for the calling thread."""
        for conn in getattr(self._local, "conns", {}).values():
            try:
                conn.close()
            except Exception:
                pass
        self._local.conns = {}

    # -- HTTP with pooled keep-alive connections ----------------------------

    def _get_conn(self, host: str) -> http.client.HTTPSConnection:
        conns = getattr(self._local, "conns", None)
        if conns is None:
            conns = self._local.conns = {}
        conn = conns.get(host)
        if conn is None:
            conn = conns[host] = http.client.HTTPSConnection(host, timeout=self.timeout)
        return conn

    def _drop_conn(self, host: str) -> None:
        conn = getattr(self._local, "conns", {}).pop(host, None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def _interpret(code: Optional[int]):
        """Map an RDAP HTTP status code to (Status, human detail)."""
        if code is None:
            return Status.NETWORK_ERROR, "network error (DNS/connect/timeout/TLS)"
        if code == 404:
            return Status.FREE, "available (RDAP 404)"
        if code == 200:
            return Status.TAKEN, "registered (RDAP 200)"
        if code == 429:
            return Status.RATE_LIMITED, "rate limited by registry (HTTP 429)"
        return Status.HTTP_ERROR, f"unexpected HTTP {code}"

    def _http_status(self, url: str) -> Optional[int]:
        """RDAP GET returning the HTTP status code, reusing keep-alive conns.

        Retries on transient errors and on 429 (with brief backoff). The body
        is drained so the connection can be reused for the next request.
        """
        parts = urlsplit(url)
        host = parts.netloc
        path = parts.path + (("?" + parts.query) if parts.query else "")
        headers = {"User-Agent": self.user_agent, "Accept": "application/rdap+json"}

        for attempt in range(self.max_retries + 1):
            conn = self._get_conn(host)
            try:
                conn.request("GET", path, headers=headers)
                resp = conn.getresponse()
                resp.read()  # drain body to keep the connection alive
                code = resp.status
            except (http.client.HTTPException, OSError):
                # Stale/broken connection: reset and retry.
                self._drop_conn(host)
                if attempt < self.max_retries:
                    continue
                return None

            if code == 429 and attempt < self.max_retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            return code
        return None
