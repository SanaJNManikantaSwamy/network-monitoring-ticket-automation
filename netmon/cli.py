"""Command line entry point.

    python -m netmon.cli check   --config config/targets.json   # run all checks once (cron does this)
    python -m netmon.cli report  --config config/targets.json   # write the ops report
    python -m netmon.cli tickets --config config/targets.json   # list open tickets
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .checks import run_check
from .report import build_report, tickets_to_csv, to_markdown
from .tickets import TicketStore, fmt, now_utc

CHECK_COLS = ["timestamp", "target", "check", "status", "response_ms", "detail"]


def load_config(path: str) -> dict:
    cfg = json.loads(Path(path).read_text())
    base = Path(path).resolve().parent.parent  # repo root
    data_dir = Path(cfg.get("data_dir", "data"))
    cfg["_data_dir"] = data_dir if data_dir.is_absolute() else base / data_dir
    return cfg


def setup_logging(data_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(data_dir / "netmon.log"), logging.StreamHandler(sys.stdout)],
    )


def cmd_check(cfg: dict, at=None) -> int:
    data_dir = cfg["_data_dir"]
    targets = [t for t in cfg["targets"] if t.get("enabled", True)]
    with ThreadPoolExecutor(max_workers=min(16, len(targets) or 1)) as pool:
        results = list(pool.map(run_check, targets))

    at = at or now_utc()
    checks_csv = data_dir / "checks.csv"
    new_file = not checks_csv.exists()
    with checks_csv.open("a", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(CHECK_COLS)
        for r in results:
            w.writerow([fmt(at), r.target, r.check, r.status, r.response_ms if r.response_ms is not None else "", r.detail])

    store = TicketStore(data_dir / "tickets.json", cfg.get("ticketing", {}))
    down = 0
    for target, r in zip(targets, results):
        logging.info("%-22s %-5s %-4s %s", r.target, r.check, r.status, r.detail)
        action = store.process(target, r, at)
        if action:
            logging.warning("TICKET %s", action) if not action.startswith("RESOLVED") else logging.info("TICKET %s", action)
        down += r.status == "DOWN"
    store.save()
    # exit code 2 = something is down (handy for chaining alerts in cron)
    return 2 if down else 0


def cmd_report(cfg: dict, out: str | None) -> int:
    data_dir = cfg["_data_dir"]
    store = TicketStore(data_dir / "tickets.json", cfg.get("ticketing", {}))
    rep = build_report(store.tickets, data_dir / "checks.csv", cfg.get("sla_minutes"))
    md = to_markdown(rep)
    out_dir = Path(out) if out else data_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ops_report.md").write_text(md)
    tickets_to_csv(store.tickets, out_dir / "tickets_export.csv")
    print(md)
    print(f"Report written to {out_dir / 'ops_report.md'}")
    return 0


def cmd_tickets(cfg: dict) -> int:
    store = TicketStore(cfg["_data_dir"] / "tickets.json")
    open_ = [t for t in store.tickets if t["status"] == "OPEN"]
    if not open_:
        print("No open tickets.")
    for t in open_:
        print(f"{t['id']}  {t['priority']}  {t['category']}/{t['type']}/{t['item']}  since {t['opened_at']}  - {t['last_detail']}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="netmon", description="Network health checks with automatic ticketing")
    p.add_argument("command", choices=["check", "report", "tickets"])
    p.add_argument("--config", default="config/targets.json")
    p.add_argument("--out", help="output folder for the report (default: data dir)")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    setup_logging(cfg["_data_dir"])
    if a.command == "check":
        return cmd_check(cfg)
    if a.command == "report":
        return cmd_report(cfg, a.out)
    return cmd_tickets(cfg)


if __name__ == "__main__":
    sys.exit(main())
