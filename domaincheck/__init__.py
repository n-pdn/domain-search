"""Hybrid DNS + RDAP domain availability checker.

Quick start:

    from domaincheck import DomainChecker

    c = DomainChecker()
    c.is_free("example.com")            # -> True / False / None
    c.check("example.dev")              # -> Status.FREE / TAKEN / ...
    c.inspect("nic.онлайн")             # -> CheckResult(status, http_code, detail)
    c.is_free_many(["a.com", "b.io"])   # -> {"a.com": True, "b.io": False}

Launch the terminal UI with:  python -m domaincheck
"""

from __future__ import annotations

from . import constants
from .checker import DomainChecker
from .constants import (
    DNS_SERVERS,
    IANA_BOOTSTRAP_URL,
    IANA_TLD_LIST_URL,
    RDAP_FALLBACKS,
)
from .dns import DNSChecker
from .idn import to_ascii, to_unicode
from .models import CheckResult, DnsStatus, Status
from .registry import Registry

__all__ = [
    "DomainChecker",
    "DNSChecker",
    "Registry",
    "Status",
    "DnsStatus",
    "CheckResult",
    "to_unicode",
    "to_ascii",
    "constants",
    "RDAP_FALLBACKS",
    "DNS_SERVERS",
    "IANA_BOOTSTRAP_URL",
    "IANA_TLD_LIST_URL",
]
