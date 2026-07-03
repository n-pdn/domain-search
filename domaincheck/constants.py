"""Shared configuration: IANA endpoints, fallbacks, cache paths, resolvers."""

from __future__ import annotations

import os
import tempfile

# Authoritative TLD -> RDAP server map, fetched at runtime.
IANA_BOOTSTRAP_URL = "https://data.iana.org/rdap/dns.json"

# The full list of delegated TLDs (a superset of the RDAP set). Many ccTLDs
# (e.g. .tg, .gg) have no RDAP server but are still checkable via DNS.
IANA_TLD_LIST_URL = "https://data.iana.org/TLD/tlds-alpha-by-domain.txt"

# Registries that serve RDAP but are absent from IANA's bootstrap (e.g. .io).
# Consulted only when the bootstrap has no entry. TLDs with no RDAP server
# anywhere (e.g. .gg) are still resolved via the DNS pre-check.
RDAP_FALLBACKS = {
    "io": "https://rdap.identitydigital.services/rdap/",
}

# Public recursive resolvers, tried in order for the DNS pre-check.
DNS_SERVERS = ["1.1.1.1", "8.8.8.8", "9.9.9.9"]

# On-disk caches for the (daily-refreshed) IANA data.
DEFAULT_BOOTSTRAP_CACHE = os.path.join(tempfile.gettempdir(), "domaincheck_rdap_bootstrap.json")
DEFAULT_TLD_CACHE = os.path.join(tempfile.gettempdir(), "domaincheck_tld_list.txt")
CACHE_TTL = 24 * 60 * 60  # refresh cached IANA data once a day

DEFAULT_TIMEOUT = 10.0
USER_AGENT = "domaincheck/1.0"
