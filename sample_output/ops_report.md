# Network Operations Report
_Generated 2026-12-01 10:55 UTC_

## Summary

| Metric | Value |
|---|---|
| Tickets (total / open / resolved) | 4 / 0 / 4 |
| MTTR (mean time to resolve) | 18.8 min |
| SLA compliance | 75.0% (1 breach(es)) |

## Availability by service

| Target :: check | Checks | Availability | Avg response |
|---|---|---|---|
| web-portal::http | 24 | 58.33% | 1.6 ms |
| ssh-bastion::tcp | 24 | 79.17% | 0.2 ms |

## MTTR by category / type

| Category / Type | MTTR (min) |
|---|---|
| Application / Web Service | 16.7 |
| Server / Remote Access | 25.0 |

## Open tickets

None.

## SLA breaches

| ID | Priority | SLA (min) | Elapsed (min) | Status |
|---|---|---|---|---|
| INC-000003 | P1 | 15 | 25.0 | RESOLVED |

## Repeat issues (candidates for root-cause analysis)

| Target :: check | Tickets |
|---|---|
| web-portal::http | 3 |
