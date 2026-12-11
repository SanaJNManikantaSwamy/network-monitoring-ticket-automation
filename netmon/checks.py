"""Health checks: ICMP ping, TCP port, HTTP(S) and DNS.

Standard library only, so the scripts run on a fresh server from cron
without installing anything.
"""
from __future__ import annotations

import random
import re
import socket
import struct
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass


@dataclass
class CheckResult:
    target: str
    check: str
    status: str          # "UP" or "DOWN"
    response_ms: float | None
    detail: str


def _ms(start: float) -> float:
    return round((time.perf_counter() - start) * 1000, 1)


def check_ping(host: str, timeout: int = 2) -> tuple[bool, float | None, str]:
    """One ICMP echo using the system ping binary (no root needed)."""
    try:
        out = subprocess.run(
            ["ping", "-c", "1", "-W", str(timeout), host],
            capture_output=True, text=True, timeout=timeout + 2,
        )
    except FileNotFoundError:
        return False, None, "ping binary not found"
    except subprocess.TimeoutExpired:
        return False, None, "ping timed out"
    if out.returncode == 0:
        m = re.search(r"time[=<]([\d.]+)\s*ms", out.stdout)
        return True, float(m.group(1)) if m else None, "reply received"
    return False, None, "no reply (100% packet loss)"


def check_tcp(host: str, port: int, timeout: float = 3) -> tuple[bool, float | None, str]:
    start = time.perf_counter()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, _ms(start), f"port {port} open"
    except socket.timeout:
        return False, None, f"port {port} timed out"
    except OSError as e:
        return False, None, f"port {port} {e.strerror or e}"


def check_http(url: str, expect_status: int = 200, timeout: float = 5) -> tuple[bool, float | None, str]:
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            code = resp.status
    except urllib.error.HTTPError as e:
        code = e.code
    except (urllib.error.URLError, socket.timeout, OSError) as e:
        reason = getattr(e, "reason", e)
        return False, None, f"request failed: {reason}"
    elapsed = _ms(start)
    if code == expect_status:
        return True, elapsed, f"HTTP {code}"
    return False, elapsed, f"HTTP {code} (expected {expect_status})"


def _build_dns_query(name: str, qid: int) -> bytes:
    header = struct.pack(">HHHHHH", qid, 0x0100, 1, 0, 0, 0)  # recursion desired
    qname = b"".join(bytes([len(p)]) + p.encode() for p in name.rstrip(".").split(".")) + b"\x00"
    return header + qname + struct.pack(">HH", 1, 1)  # type A, class IN


def check_dns(server: str, name: str, port: int = 53, timeout: float = 3) -> tuple[bool, float | None, str]:
    """Send an A-record query straight to a specific DNS server over UDP.

    Querying the server directly (rather than the OS resolver) tests that
    the DNS service itself is answering, which is what a monitor needs.
    """
    qid = random.randint(0, 0xFFFF)
    start = time.perf_counter()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        sock.sendto(_build_dns_query(name, qid), (server, port))
        data, _ = sock.recvfrom(512)
    except socket.timeout:
        return False, None, f"no answer from {server} for {name}"
    except OSError as e:
        return False, None, f"DNS error: {e}"
    finally:
        sock.close()
    elapsed = _ms(start)
    rid, flags, _qd, ancount = struct.unpack(">HHHH", data[:8])
    rcode = flags & 0x000F
    if rid != qid:
        return False, elapsed, "response ID mismatch"
    if rcode != 0:
        names = {1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN", 5: "REFUSED"}
        return False, elapsed, f"{names.get(rcode, 'RCODE ' + str(rcode))} for {name}"
    if ancount == 0:
        return False, elapsed, f"no A record for {name}"
    return True, elapsed, f"{name} resolved ({ancount} answer(s))"


def run_check(target: dict) -> CheckResult:
    """Dispatch one target from the config file to the right check."""
    kind = target["check"]
    host = target.get("host", "")
    if kind == "ping":
        ok, ms, detail = check_ping(host, target.get("timeout", 2))
    elif kind == "tcp":
        ok, ms, detail = check_tcp(host, target["port"], target.get("timeout", 3))
    elif kind == "http":
        ok, ms, detail = check_http(target["url"], target.get("expect_status", 200), target.get("timeout", 5))
    elif kind == "dns":
        ok, ms, detail = check_dns(host, target["query"], target.get("port", 53), target.get("timeout", 3))
    else:
        raise ValueError(f"unknown check type: {kind}")
    # Treat a slow answer as degraded / down if a threshold is set
    limit = target.get("max_response_ms")
    if ok and limit and ms is not None and ms > limit:
        ok, detail = False, f"{detail}; slow response {ms} ms > {limit} ms"
    return CheckResult(target["name"], kind, "UP" if ok else "DOWN", ms, detail)
