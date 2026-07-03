"""Minimal stdlib DNS client used as a fast availability pre-check."""

from __future__ import annotations

import os
import socket
import struct

from .constants import DNS_SERVERS
from .idn import to_ascii
from .models import DnsStatus


class DNSChecker:
    """Minimal stdlib DNS client: one SOA query per domain, no dependencies."""

    def __init__(self, servers=None, timeout: float = 3.0, attempts: int = 2):
        self.servers = servers or DNS_SERVERS
        self.timeout = timeout
        self.attempts = attempts

    def status(self, domain: str) -> DnsStatus:
        domain = to_ascii(domain.strip().strip(".").lower())
        if not domain or "." not in domain:
            return DnsStatus.UNKNOWN
        query, tid = self._build(domain)
        for i in range(self.attempts):
            server = self.servers[i % len(self.servers)]
            data = self._exchange(query, server)
            if data is None:
                continue
            verdict = self._interpret(data, tid)
            if verdict is not None:
                return verdict
        return DnsStatus.UNKNOWN

    @staticmethod
    def _enc_label(label: str) -> bytes:
        try:
            return label.encode("ascii")
        except UnicodeEncodeError:
            return label.encode("idna")

    def _build(self, name: str):
        tid = int.from_bytes(os.urandom(2), "big")
        header = struct.pack(">HHHHHH", tid, 0x0100, 1, 0, 0, 0)  # RD set, 1 question
        qname = b"".join(
            bytes([len(l)]) + self._enc_label(l) for l in name.split(".") if l
        ) + b"\x00"
        question = struct.pack(">HH", 6, 1)  # QTYPE=SOA, QCLASS=IN
        return header + qname + question, tid

    def _exchange(self, query: bytes, server: str):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(self.timeout)
            sock.sendto(query, (server, 53))
            data, _ = sock.recvfrom(4096)
            return data
        except OSError:
            return None
        finally:
            sock.close()

    @staticmethod
    def _interpret(data: bytes, tid: int):
        if len(data) < 12:
            return None
        rid, flags, _qd, ancount, _ns, _ar = struct.unpack(">HHHHHH", data[:12])
        if rid != tid:
            return None  # stray/mismatched packet -> retry
        rcode = flags & 0x000F
        if rcode == 3:                      # NXDOMAIN
            return DnsStatus.FREE
        if rcode == 0:                      # NOERROR
            return DnsStatus.TAKEN if ancount > 0 else DnsStatus.UNKNOWN
        return DnsStatus.UNKNOWN            # SERVFAIL/REFUSED/etc.
