import socket
import struct
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from netmon.checks import CheckResult, check_dns, check_tcp
from netmon.report import build_report
from netmon.tickets import TicketStore

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
TARGET = {"name": "web", "check": "http", "priority": "P1",
          "cti": {"category": "Application", "type": "Web", "item": "web"}}


def res(status):
    return CheckResult("web", "http", status, 1.0 if status == "UP" else None, status.lower())


class TicketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = TicketStore(Path(self.tmp.name) / "t.json", {"fail_threshold": 2, "repeat_threshold": 2})

    def tearDown(self):
        self.tmp.cleanup()

    def run_seq(self, seq, start=T0):
        for i, s in enumerate(seq):
            self.store.process(TARGET, res(s), start + timedelta(minutes=5 * i))

    def test_single_blip_does_not_open_ticket(self):
        self.run_seq(["UP", "DOWN", "UP"])
        self.assertEqual(self.store.tickets, [])

    def test_open_update_resolve(self):
        self.run_seq(["DOWN", "DOWN", "DOWN", "UP"])
        self.assertEqual(len(self.store.tickets), 1)
        t = self.store.tickets[0]
        self.assertEqual(t["status"], "RESOLVED")
        self.assertEqual(t["failure_count"], 3)
        self.assertEqual(t["category"], "Application")
        self.assertEqual(t["resolution_minutes"], 15.0)  # first failure 09:00 -> recovery 09:15

    def test_repeat_issue_flagged(self):
        self.run_seq(["DOWN", "DOWN", "UP", "DOWN", "DOWN", "UP"])
        self.assertFalse(self.store.tickets[0]["repeat_issue"])
        self.assertTrue(self.store.tickets[1]["repeat_issue"])

    def test_persistence(self):
        self.run_seq(["DOWN", "DOWN"])
        self.store.save()
        again = TicketStore(self.store.path)
        self.assertEqual(again.tickets[0]["status"], "OPEN")

    def test_report_sla_and_mttr(self):
        self.run_seq(["DOWN"] * 15 + ["UP"])  # 75 min outage, P1 SLA 60
        rep = build_report(self.store.tickets, Path(self.tmp.name) / "none.csv", at=T0 + timedelta(hours=2))
        self.assertEqual(rep["mttr_minutes"], 75.0)
        self.assertEqual(len(rep["sla_breaches"]), 1)


class CheckTests(unittest.TestCase):
    def test_tcp_closed_port(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        ok, _, _ = check_tcp("127.0.0.1", port, timeout=1)
        self.assertFalse(ok)

    def test_tcp_open_port(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(); port = s.getsockname()[1]
        try:
            ok, ms, _ = check_tcp("127.0.0.1", port, timeout=1)
            self.assertTrue(ok)
            self.assertIsNotNone(ms)
        finally:
            s.close()

    def _fake_dns(self, rcode, ancount):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("127.0.0.1", 0))

        def serve():
            data, addr = sock.recvfrom(512)
            qid = struct.unpack(">H", data[:2])[0]
            sock.sendto(struct.pack(">HHHHHH", qid, 0x8180 | rcode, 1, ancount, 0, 0) + data[12:], addr)
            sock.close()
        threading.Thread(target=serve, daemon=True).start()
        return sock.getsockname()[1]

    def test_dns_answer(self):
        port = self._fake_dns(0, 1)
        ok, _, detail = check_dns("127.0.0.1", "srv-web01.lab.local", port=port, timeout=2)
        self.assertTrue(ok, detail)

    def test_dns_nxdomain(self):
        port = self._fake_dns(3, 0)
        ok, _, detail = check_dns("127.0.0.1", "missing.lab.local", port=port, timeout=2)
        self.assertFalse(ok)
        self.assertIn("NXDOMAIN", detail)


if __name__ == "__main__":
    unittest.main()
