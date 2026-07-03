# domaincheck

Hybrid **DNS + RDAP** domain availability checker with a terminal UI.

Checks whether a domain is free across any of IANA's ~1400 delegated TLDs.
A fast DNS pre-check settles already-registered domains instantly (no RDAP
call, no rate limits) and even handles TLDs that have no RDAP server (e.g.
`.gg`, `.tg`); RDAP then authoritatively confirms the candidates that look
available. Pure standard library — **no dependencies**.

## Layout

```
domaincheck/
├── __init__.py     # public API re-exports
├── __main__.py     # `python -m domaincheck` -> launches the TUI
├── constants.py    # IANA URLs, RDAP fallbacks, cache paths, DNS servers
├── models.py       # Status, DnsStatus, CheckResult
├── idn.py          # to_unicode / to_ascii (IDNA / punycode helpers)
├── dns.py          # DNSChecker (stdlib SOA query)
├── registry.py     # IANA bootstrap + delegated-TLD list, with caching
├── checker.py      # DomainChecker (RDAP + hybrid orchestration)
└── tui.py          # curses terminal UI
```

## Installation

```bash
pip install git+https://github.com/n-pdn/domain-search
# or, from a local clone:
pip install -e .
```

Pure standard library — no runtime dependencies. Requires Python 3.8+.
Installing adds a `domaincheck` console command (launches the TUI).

## Library usage

```python
from domaincheck import DomainChecker, Status

c = DomainChecker()                      # hybrid DNS+RDAP by default

c.is_free("example.com")                 # -> True / False / None
c.check("example.dev")                   # -> Status.FREE / TAKEN / NO_RDAP / ...
c.inspect("nic.онлайн")                  # -> CheckResult(domain, status, http_code, detail)

# Concurrent batches (connection-pooled, deduplicated):
c.is_free_many(["a.com", "b.io", "c.ai"])   # -> {"a.com": True, ...}
c.inspect_many(["x.dev", "y.tg"])           # -> {"x.dev": CheckResult(...), ...}

c.all_tlds()          # every delegated TLD (RDAP + DNS-only ccTLDs)
c.available_tlds()    # only TLDs with an RDAP server
```

`Status` is granular: `FREE`, `TAKEN`, `INVALID`, `NO_RDAP`, `RATE_LIMITED`,
`NETWORK_ERROR`, `HTTP_ERROR` (use `status.is_error` to test for any of the
inconclusive outcomes). `is_free*` collapse everything but FREE/TAKEN to `None`.

Internationalized names work in either direction: pass Unicode (`nic.онлайн`)
or punycode (`nic.xn--80asehdb`); use `to_unicode` / `to_ascii` to convert.

## Terminal UI

```
python -m domaincheck
```

- **Left column:** name input (top) + live results (bottom).
- **Right column:** filterable, scrollable zone (TLD) selector — all delegated
  TLDs, IDN zones shown in native script.
- Type a name; checking runs automatically ~1s after your last keystroke,
  across every selected zone.
- `→` / `←` jump to/from the zone sidebar, `Tab` cycles focus, `Space` toggles
  a zone, `f` filters results (all / available / taken / errors), `Ctrl+Q` quits.

## Notes

- IANA data (RDAP bootstrap + TLD list) is cached on disk for 24h.
- The DNS pre-check queries public resolvers (`1.1.1.1`, `8.8.8.8`, `9.9.9.9`)
  on UDP 53; if that's blocked it falls back to RDAP transparently.
- Disable the DNS layer with `DomainChecker(use_dns=False)` for pure RDAP.
