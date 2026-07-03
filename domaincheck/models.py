"""Result types shared across the checker."""

from __future__ import annotations

from enum import Enum
from typing import NamedTuple, Optional


class Status(str, Enum):
    """Outcome of an availability check.

    FREE/TAKEN are definitive; the rest describe *why* a check was
    inconclusive so the caller can react (retry, back off, skip, log).
    """

    FREE = "free"                    # available for registration (RDAP 404)
    TAKEN = "taken"                  # already registered (RDAP 200)
    INVALID = "invalid"             # malformed domain input
    NO_RDAP = "no_rdap"             # no RDAP server known for this TLD (e.g. .gg)
    RATE_LIMITED = "rate_limited"   # registry throttled us (HTTP 429)
    NETWORK_ERROR = "network_error" # DNS/connect/timeout/TLS failure
    HTTP_ERROR = "http_error"       # reachable but returned an unexpected code

    @property
    def is_error(self) -> bool:
        """True for any inconclusive outcome (everything but FREE/TAKEN)."""
        return self not in (Status.FREE, Status.TAKEN)


class DnsStatus(str, Enum):
    """Verdict of the fast DNS pre-check.

    A domain's apex carries an SOA record iff the registry has delegated it,
    i.e. iff it is registered. So:
        NXDOMAIN            -> FREE     (not in the parent zone)
        NOERROR + answer    -> TAKEN    (delegated, therefore registered)
        anything else       -> UNKNOWN  (inconclusive; needs RDAP)

    TAKEN is trustworthy enough to skip RDAP. FREE is only a *candidate* —
    a just-registered or on-hold domain can be registered yet undelegated,
    so FREE is confirmed against RDAP when a server is available.
    """

    TAKEN = "taken"
    FREE = "free"
    UNKNOWN = "unknown"


class CheckResult(NamedTuple):
    """Full detail of a single check."""

    domain: str
    status: Status
    http_code: Optional[int]  # RDAP HTTP status, if a response was received
    detail: str               # human-readable explanation
