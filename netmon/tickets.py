"""Automatic ticket handling.

- A target that fails `fail_threshold` checks in a row gets a ticket,
  tagged with CTI (category / type / item) and a priority.
- While it stays down the same ticket is updated (no duplicates).
- When the check passes again the ticket is auto-resolved and the outage
  resolution time is recorded.
- A target that has had `repeat_threshold` tickets inside the repeat
  window is flagged as a repeat issue that needs root-cause analysis.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

TIME_FMT = "%Y-%m-%dT%H:%M:%SZ"


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def fmt(ts: datetime) -> str:
    return ts.strftime(TIME_FMT)


def parse(ts: str) -> datetime:
    return datetime.strptime(ts, TIME_FMT).replace(tzinfo=timezone.utc)


class TicketStore:
    def __init__(self, path: str | Path, settings: dict | None = None):
        self.path = Path(path)
        s = settings or {}
        self.fail_threshold = s.get("fail_threshold", 2)
        self.repeat_threshold = s.get("repeat_threshold", 3)
        self.repeat_window_days = s.get("repeat_window_days", 7)
        if self.path.exists():
            self.data = json.loads(self.path.read_text())
        else:
            self.data = {"next_id": 1, "fail_streak": {}, "fail_since": {}, "tickets": []}
        self.data.setdefault("fail_since", {})

    # ---- persistence -------------------------------------------------
    def save(self) -> None:
        """Write atomically so a cron run killed mid-write can't corrupt the file."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(self.data, f, indent=2)
        os.replace(tmp, self.path)

    # ---- helpers -----------------------------------------------------
    @property
    def tickets(self) -> list[dict]:
        return self.data["tickets"]

    def open_ticket_for(self, key: str) -> dict | None:
        for t in self.tickets:
            if t["key"] == key and t["status"] == "OPEN":
                return t
        return None

    def _is_repeat(self, key: str, at: datetime) -> tuple[bool, int]:
        since = at - timedelta(days=self.repeat_window_days)
        count = sum(1 for t in self.tickets if t["key"] == key and parse(t["opened_at"]) >= since)
        return count >= self.repeat_threshold, count

    # ---- main entry point -------------------------------------------
    def process(self, target: dict, result, at: datetime | None = None) -> str | None:
        """Update tickets for one check result. Returns a short action log line."""
        at = at or now_utc()
        key = f"{target['name']}::{target['check']}"
        streak = self.data["fail_streak"]
        ticket = self.open_ticket_for(key)

        since = self.data["fail_since"]

        if result.status == "UP":
            streak[key] = 0
            since.pop(key, None)
            if ticket:
                ticket["status"] = "RESOLVED"
                ticket["resolved_at"] = fmt(at)
                # outage resolution time = first failed check -> first passing check
                mins = (at - parse(ticket["outage_started_at"])).total_seconds() / 60
                ticket["resolution_minutes"] = round(mins, 1)
                ticket["timeline"].append({"at": fmt(at), "event": f"Auto-resolved: check passing again ({result.detail})"})
                return f"RESOLVED {ticket['id']} {key} after {ticket['resolution_minutes']} min"
            return None

        # DOWN
        streak[key] = streak.get(key, 0) + 1
        since.setdefault(key, fmt(at))
        if ticket:
            ticket["failure_count"] += 1
            ticket["last_detail"] = result.detail
            ticket["timeline"].append({"at": fmt(at), "event": f"Still failing: {result.detail}"})
            return f"UPDATED {ticket['id']} {key} (failures={ticket['failure_count']})"

        if streak[key] < self.fail_threshold:
            return f"WARN {key} failed {streak[key]}/{self.fail_threshold} - no ticket yet"

        cti = target.get("cti", {})
        tid = f"INC-{self.data['next_id']:06d}"
        self.data["next_id"] += 1
        new = {
            "id": tid,
            "key": key,
            "target": target["name"],
            "check": target["check"],
            "category": cti.get("category", "Infrastructure"),
            "type": cti.get("type", "Monitoring"),
            "item": cti.get("item", target["name"]),
            "priority": target.get("priority", "P3"),
            "status": "OPEN",
            "outage_started_at": since[key],
            "opened_at": fmt(at),
            "resolved_at": None,
            "resolution_minutes": None,
            "failure_count": streak[key],
            "last_detail": result.detail,
            "repeat_issue": False,
            "timeline": [{"at": fmt(at), "event": f"Opened automatically after {streak[key]} failed checks: {result.detail}"}],
        }
        self.tickets.append(new)
        repeat, count = self._is_repeat(key, at)
        if repeat:
            new["repeat_issue"] = True
            new["timeline"].append({"at": fmt(at), "event": f"Repeat issue: {count} tickets in {self.repeat_window_days} days - RCA required"})
        flag = " [REPEAT - RCA required]" if repeat else ""
        return f"OPENED {tid} {new['priority']} {key}: {result.detail}{flag}"
