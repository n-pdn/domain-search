"""IANA data: RDAP endpoint resolution and the delegated-TLD list, with caching."""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from typing import Dict, List, Optional

from . import constants


class Registry:
    """Resolves a TLD to its RDAP server and enumerates delegated TLDs.

    Backed by IANA's RDAP bootstrap and full TLD list, both cached in memory
    and on disk (refreshed daily). Safe to share across threads.
    """

    def __init__(
        self,
        timeout: float = constants.DEFAULT_TIMEOUT,
        user_agent: str = constants.USER_AGENT,
        cache_path: Optional[str] = constants.DEFAULT_BOOTSTRAP_CACHE,
        tld_cache_path: Optional[str] = constants.DEFAULT_TLD_CACHE,
    ):
        self.timeout = timeout
        self.user_agent = user_agent
        self.cache_path = cache_path
        self.tld_cache_path = tld_cache_path
        self._bootstrap: Optional[Dict[str, str]] = None
        self._lock = threading.Lock()

    # -- public -------------------------------------------------------------

    def ensure_loaded(self) -> None:
        """Load the RDAP bootstrap if not already in memory (thread-safe)."""
        if self._bootstrap is not None:
            return
        with self._lock:
            if self._bootstrap is None:
                self._bootstrap = self._load_bootstrap()

    def endpoint_for(self, domain: str) -> Optional[str]:
        """RDAP base URL for a domain's TLD, or None if none is known."""
        self.ensure_loaded()
        tld = self.tld_of(domain)
        return self._bootstrap.get(tld) or constants.RDAP_FALLBACKS.get(tld)

    def available_tlds(self) -> List[str]:
        """Sorted list of every TLD checkable via RDAP (bootstrap + fallbacks)."""
        self.ensure_loaded()
        return sorted(set(self._bootstrap) | set(constants.RDAP_FALLBACKS))

    def all_tlds(self) -> List[str]:
        """Sorted list of *every* delegated TLD (RDAP set + DNS-only ccTLDs).

        Sourced from IANA's tlds-alpha-by-domain list (cached daily). Falls
        back to the RDAP set if that list can't be fetched. TLDs without RDAP
        are still checkable — the DNS pre-check answers them.
        """
        tlds = self._fetch_tld_list()
        if not tlds:
            return self.available_tlds()
        return sorted(set(tlds) | set(self.available_tlds()))

    @staticmethod
    def tld_of(domain: str) -> str:
        return domain.rsplit(".", 1)[-1]

    # -- bootstrap loading --------------------------------------------------

    def _load_bootstrap(self) -> Dict[str, str]:
        raw = self._read_cache() or self._fetch_bootstrap()
        mapping: Dict[str, str] = {}
        for entry in (raw or {}).get("services", []):
            tlds, urls = entry[0], entry[1]
            if urls:
                for t in tlds:
                    mapping[t.lower()] = urls[0]
        return mapping

    def _read_cache(self) -> Optional[dict]:
        if not self.cache_path:
            return None
        try:
            if time.time() - os.path.getmtime(self.cache_path) > constants.CACHE_TTL:
                return None
            with open(self.cache_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _fetch_bootstrap(self) -> Optional[dict]:
        try:
            req = urllib.request.Request(
                constants.IANA_BOOTSTRAP_URL, headers={"User-Agent": self.user_agent}
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
            data = json.loads(raw)
        except (urllib.error.URLError, ValueError, OSError):
            return None
        if self.cache_path:
            try:
                with open(self.cache_path, "w", encoding="utf-8") as f:
                    f.write(raw)
            except OSError:
                pass
        return data

    # -- TLD list -----------------------------------------------------------

    def _fetch_tld_list(self) -> List[str]:
        # Try the daily on-disk cache first.
        if self.tld_cache_path:
            try:
                if time.time() - os.path.getmtime(self.tld_cache_path) <= constants.CACHE_TTL:
                    with open(self.tld_cache_path, "r", encoding="utf-8") as f:
                        return self._parse_tld_list(f.read())
            except OSError:
                pass
        try:
            req = urllib.request.Request(
                constants.IANA_TLD_LIST_URL, headers={"User-Agent": self.user_agent}
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                text = resp.read().decode("utf-8")
        except (urllib.error.URLError, OSError):
            return []
        if self.tld_cache_path:
            try:
                with open(self.tld_cache_path, "w", encoding="utf-8") as f:
                    f.write(text)
            except OSError:
                pass
        return self._parse_tld_list(text)

    @staticmethod
    def _parse_tld_list(text: str) -> List[str]:
        return [l.strip().lower() for l in text.splitlines()
                if l.strip() and not l.startswith("#")]
