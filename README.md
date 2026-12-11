# Network Monitoring & Ticket Automation

Python scripts, run by cron, that health-check servers and network services, **raise a ticket automatically when something fails**, auto-resolve it on recovery, and produce an operations report with **outage resolution time, MTTR, SLA breaches and repeat issues** that need root-cause analysis.

It monitors the servers from my [Linux Server & Network Services Home Lab](https://github.com/SanaJNManikantaSwamy/linux-server-network-lab), and it copies the ticket-based workflow I used in NOC / core network operations: watch the queue, triage by priority, record the category / type / item (CTI) correctly, track to resolution, and flag repeat faults for RCA.

**Stack:** Python 3 (standard library only, nothing to install) · Bash · cron · CSV / JSON

---

## What it does

| Stage | How |
|---|---|
| **Health checks** | ICMP ping, TCP port, HTTP status + response time, and DNS (sends an A-record query straight to the DNS server over UDP, so it tests the DNS service itself). Checks run in parallel. |
| **Logging** | Every result goes to `data/checks.csv` (timestamp, target, check, UP/DOWN, response ms, detail) and `data/netmon.log`. |
| **Ticket automation** | After 2 failed checks in a row (configurable, stops one-off blips from opening tickets), a ticket like `INC-000004` is opened with **category / type / item** and **priority (P1–P4)** from the config. Further failures update the same ticket and add to its timeline; no duplicates. When the check passes again the ticket is **auto-resolved** and the outage time is recorded. |
| **Repeat issues** | A target with 3+ tickets in 7 days is flagged `REPEAT - RCA required`. |
| **Reporting** | `ops_report.md` with tickets open/resolved, **MTTR** overall and by category, **SLA compliance and breaches** (open tickets count against SLA too), availability % and average response time per service, plus `tickets_export.csv` for Excel / Power BI. |

Outage resolution time is measured from the **first failed check** to the **first passing check**, not from when the ticket was opened.

## Project layout

```
netmon/
  checks.py     ping / tcp / http / dns checks
  tickets.py    ticket store: open, update, auto-resolve, repeat detection
  report.py     MTTR, SLA, availability, markdown + CSV output
  cli.py        `check`, `report`, `tickets` commands
config/targets.json   what to monitor, CTI tags, priorities, SLA targets
cron/netmon.cron      crontab lines (checks every 5 min, daily report)
demo/run_demo.py      local demo, no lab needed
tests/                unit tests
sample_output/        report + tickets produced by the demo
```

## Quick start

```bash
git clone https://github.com/SanaJNManikantaSwamy/network-monitoring-ticket-automation.git
cd network-monitoring-ticket-automation

# 1. Try it with no lab: starts local services, breaks and fixes them,
#    and simulates 2 hours of cron runs in a few seconds
python3 demo/run_demo.py

# 2. Run the tests
python3 -m unittest -v

# 3. Point it at real servers: edit config/targets.json, then
python3 -m netmon.cli check     # one round of checks (exit code 2 if anything is down)
python3 -m netmon.cli tickets   # open tickets
python3 -m netmon.cli report    # write data/ops_report.md and data/tickets_export.csv
```

### Schedule with cron

```bash
sudo cp -r . /opt/network-monitoring-ticket-automation
crontab -e    # paste the lines from cron/netmon.cron
```

## Configuring a target

```json
{
  "name": "srv-dns01",
  "check": "dns",
  "host": "192.168.56.10",
  "query": "srv-web01.lab.local",
  "priority": "P1",
  "cti": { "category": "Network Services", "type": "DNS", "item": "srv-dns01 bind9" }
}
```

Check types: `ping` (host), `tcp` (host, port), `http` (url, expect_status), `dns` (host, query). Any target can add `max_response_ms` so a slow answer counts as a failure. SLA targets per priority are set in `sla_minutes`.

## Example output (from the demo)

```
--- cron run 05 @ 09:20 UTC ---
WARNING TICKET OPENED INC-000001 P2 web-portal::http: request failed: [Errno 111] Connection refused
...
WARNING TICKET OPENED INC-000004 P2 web-portal::http: request failed: ... [REPEAT - RCA required]
INFO    TICKET RESOLVED INC-000003 ssh-bastion::tcp after 25.0 min
```

| Metric | Value |
|---|---|
| Tickets (total / open / resolved) | 4 / 0 / 4 |
| MTTR | 18.8 min |
| SLA compliance | 75.0% (1 breach: P1 outage of 25 min against a 15 min SLA) |

Full report: [`sample_output/ops_report.md`](sample_output/ops_report.md). The demo uses a simulated clock and short SLA targets so a whole incident cycle fits in a few seconds.

## Ideas to extend

- Send ticket open/resolve notifications to email or a Teams/Slack webhook
- Push tickets into a real ticket system's API instead of a JSON file
- Add SNMP interface checks for switches and routers
