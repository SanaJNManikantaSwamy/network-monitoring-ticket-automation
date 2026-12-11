"""Operational report: availability, MTTR, SLA breaches and repeat issues."""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from .tickets import now_utc, parse

DEFAULT_SLA_MINUTES = {"P1": 60, "P2": 240, "P3": 480, "P4": 1440}


def availability(checks_csv: Path) -> dict[str, dict]:
    """Per target+check: % of checks UP and average response time."""
    stats: dict[str, dict] = defaultdict(lambda: {"total": 0, "up": 0, "ms": []})
    if not checks_csv.exists():
        return {}
    with checks_csv.open() as f:
        for row in csv.DictReader(f):
            s = stats[f"{row['target']}::{row['check']}"]
            s["total"] += 1
            if row["status"] == "UP":
                s["up"] += 1
                if row["response_ms"]:
                    s["ms"].append(float(row["response_ms"]))
    out = {}
    for key, s in stats.items():
        out[key] = {
            "checks": s["total"],
            "availability_pct": round(100 * s["up"] / s["total"], 2) if s["total"] else 0.0,
            "avg_response_ms": round(sum(s["ms"]) / len(s["ms"]), 1) if s["ms"] else None,
        }
    return out


def sla_status(ticket: dict, sla: dict, at: datetime) -> tuple[bool, float]:
    """Return (breached, minutes_elapsed). Open tickets are measured to now."""
    limit = sla.get(ticket["priority"], DEFAULT_SLA_MINUTES.get(ticket["priority"], 480))
    if ticket["resolution_minutes"] is not None:
        mins = ticket["resolution_minutes"]
    else:
        mins = (at - parse(ticket.get("outage_started_at", ticket["opened_at"]))).total_seconds() / 60
    return mins > limit, round(mins, 1)


def build_report(tickets: list[dict], checks_csv: Path, sla: dict | None = None,
                 at: datetime | None = None) -> dict:
    sla = {**DEFAULT_SLA_MINUTES, **(sla or {})}
    at = at or now_utc()
    resolved = [t for t in tickets if t["status"] == "RESOLVED"]
    open_ = [t for t in tickets if t["status"] == "OPEN"]

    def mttr(ts):
        vals = [t["resolution_minutes"] for t in ts if t["resolution_minutes"] is not None]
        return round(sum(vals) / len(vals), 1) if vals else None

    by_cat = defaultdict(list)
    for t in resolved:
        by_cat[f"{t['category']} / {t['type']}"].append(t)

    breaches = []
    for t in tickets:
        breached, mins = sla_status(t, sla, at)
        if breached:
            breaches.append({**t, "elapsed_minutes": mins, "sla_minutes": sla.get(t["priority"])})

    per_key = defaultdict(int)
    for t in tickets:
        per_key[t["key"]] += 1
    repeats = sorted(((k, n) for k, n in per_key.items() if n >= 2), key=lambda x: -x[1])

    return {
        "generated_at": at.strftime("%Y-%m-%d %H:%M UTC"),
        "total_tickets": len(tickets),
        "open_tickets": len(open_),
        "resolved_tickets": len(resolved),
        "mttr_minutes": mttr(resolved),
        "mttr_by_category": {k: mttr(v) for k, v in sorted(by_cat.items())},
        "sla_minutes": sla,
        "sla_breaches": breaches,
        "sla_compliance_pct": round(100 * (1 - len(breaches) / len(tickets)), 1) if tickets else 100.0,
        "repeat_issues": repeats,
        "availability": availability(checks_csv),
        "open": open_,
    }


def to_markdown(r: dict) -> str:
    L = [f"# Network Operations Report", f"_Generated {r['generated_at']}_", ""]
    L += ["## Summary", "",
          "| Metric | Value |", "|---|---|",
          f"| Tickets (total / open / resolved) | {r['total_tickets']} / {r['open_tickets']} / {r['resolved_tickets']} |",
          f"| MTTR (mean time to resolve) | {r['mttr_minutes'] if r['mttr_minutes'] is not None else 'n/a'} min |",
          f"| SLA compliance | {r['sla_compliance_pct']}% ({len(r['sla_breaches'])} breach(es)) |", ""]

    L += ["## Availability by service", "", "| Target :: check | Checks | Availability | Avg response |", "|---|---|---|---|"]
    for k, v in sorted(r["availability"].items(), key=lambda kv: kv[1]["availability_pct"]):
        ms = f"{v['avg_response_ms']} ms" if v["avg_response_ms"] is not None else "-"
        L.append(f"| {k} | {v['checks']} | {v['availability_pct']}% | {ms} |")
    L.append("")

    L += ["## MTTR by category / type", "", "| Category / Type | MTTR (min) |", "|---|---|"]
    for k, v in r["mttr_by_category"].items():
        L.append(f"| {k} | {v} |")
    L.append("")

    L += ["## Open tickets", ""]
    if r["open"]:
        L += ["| ID | Priority | CTI | Opened | Last detail |", "|---|---|---|---|---|"]
        for t in r["open"]:
            L.append(f"| {t['id']} | {t['priority']} | {t['category']} / {t['type']} / {t['item']} | {t['opened_at']} | {t['last_detail']} |")
    else:
        L.append("None.")
    L.append("")

    L += ["## SLA breaches", ""]
    if r["sla_breaches"]:
        L += ["| ID | Priority | SLA (min) | Elapsed (min) | Status |", "|---|---|---|---|---|"]
        for t in r["sla_breaches"]:
            L.append(f"| {t['id']} | {t['priority']} | {t['sla_minutes']} | {t['elapsed_minutes']} | {t['status']} |")
    else:
        L.append("None.")
    L.append("")

    L += ["## Repeat issues (candidates for root-cause analysis)", ""]
    if r["repeat_issues"]:
        L += ["| Target :: check | Tickets |", "|---|---|"]
        L += [f"| {k} | {n} |" for k, n in r["repeat_issues"]]
    else:
        L.append("None.")
    return "\n".join(L) + "\n"


def tickets_to_csv(tickets: list[dict], path: Path) -> None:
    """Flat export (e.g. for Excel or Power BI)."""
    cols = ["id", "target", "check", "category", "type", "item", "priority", "status",
            "outage_started_at", "opened_at", "resolved_at", "resolution_minutes", "failure_count", "repeat_issue", "last_detail"]
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(tickets)
