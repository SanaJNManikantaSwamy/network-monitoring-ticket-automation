"""Local demo: no lab VMs needed.

Starts a small web server and a TCP listener on 127.0.0.1, then runs the
real checks 24 times as if cron were firing every 5 minutes (the clock is
simulated so the demo takes seconds, not two hours). Services are stopped
and started along the way to create outages, so you can watch tickets
open, update, auto-resolve and get flagged as repeat issues.

    python demo/run_demo.py
"""
from __future__ import annotations

import http.server
import json
import shutil
import socket
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from netmon import cli  # noqa: E402

WEB_PORT, TCP_PORT = 18080, 18022


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class Service:
    """A start/stoppable local service to break and fix on purpose."""

    def __init__(self, kind: str, port: int):
        self.kind, self.port, self.srv = kind, port, None

    def start(self):
        if self.srv:
            return
        if self.kind == "http":
            self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), QuietHandler)
            threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        else:
            s = socket.socket()
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", self.port))
            s.listen()
            self.srv = s

    def stop(self):
        if not self.srv:
            return
        if self.kind == "http":
            self.srv.shutdown()
            self.srv.server_close()
        else:
            self.srv.close()
        self.srv = None


def main():
    data = ROOT / "demo" / "data"
    shutil.rmtree(data, ignore_errors=True)
    cfg = {
        "_data_dir": data,
        "ticketing": {"fail_threshold": 2, "repeat_threshold": 3, "repeat_window_days": 7},
        "sla_minutes": {"P1": 15, "P2": 30, "P3": 60, "P4": 240},
        "targets": [
            {"name": "web-portal", "check": "http", "url": f"http://127.0.0.1:{WEB_PORT}/",
             "priority": "P2", "cti": {"category": "Application", "type": "Web Service", "item": "web-portal"}},
            {"name": "ssh-bastion", "check": "tcp", "host": "127.0.0.1", "port": TCP_PORT,
             "priority": "P1", "cti": {"category": "Server", "type": "Remote Access", "item": "bastion SSH"}},
        ],
    }
    cli.setup_logging(data)
    web, ssh = Service("http", WEB_PORT), Service("tcp", TCP_PORT)

    # Outage plan per 5-minute run: which services are down
    web_down = {3, 4, 5, 9, 10, 15, 16, 17, 18, 19}   # three outages -> repeat issue
    ssh_down = {12, 13, 14, 15, 16}                   # one 25-min P1 outage -> SLA breach

    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    for run in range(24):
        (web.stop if run in web_down else web.start)()
        (ssh.stop if run in ssh_down else ssh.start)()
        at = t0 + timedelta(minutes=5 * run)
        print(f"\n--- cron run {run + 1:02d} @ {at:%H:%M} UTC ---")
        cli.cmd_check(cfg, at=at)
    web.stop(); ssh.stop()

    # Report as of the last run
    from netmon.report import build_report, tickets_to_csv, to_markdown
    from netmon.tickets import TicketStore
    store = TicketStore(data / "tickets.json")
    rep = build_report(store.tickets, data / "checks.csv", cfg["sla_minutes"], at=at)
    out = ROOT / "sample_output"
    out.mkdir(exist_ok=True)
    (out / "ops_report.md").write_text(to_markdown(rep))
    tickets_to_csv(store.tickets, out / "tickets_export.csv")
    shutil.copy(data / "tickets.json", out / "tickets.json")
    shutil.copy(data / "checks.csv", out / "checks.csv")
    print("\n" + to_markdown(rep))
    print(json.dumps({"mttr_minutes": rep["mttr_minutes"], "sla_breaches": len(rep["sla_breaches"])}))


if __name__ == "__main__":
    main()
