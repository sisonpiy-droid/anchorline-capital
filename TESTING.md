# TESTING.md — Verification & Automated Test Suite

## Running Tests Locally

```bash
cd backend
.venv/Scripts/python.exe -m pytest -v
.venv/Scripts/ruff.exe check anchorline tests
```

## Milestone 1 Test Coverage (26 Passing Tests)

| Test File | Coverage |
|---|---|
| `tests/test_money_and_calendar.py` | 14-family exact cent apportionment (`$100,000.00`), floor share sizing, USD formatting, Dec 14–18 trading days, NYSE holidays, IST 20:00 <-> EST 09:30 mapping, inclusive 3-day exit deadline, EOD exit window. |
| `tests/test_paper_only_guard.py` | Rejects `https://api.alpaca.markets`, rejects `ANCHORLINE_MODE=LIVE`, rejects non-`PA` Alpaca account numbers, verifies idempotent `client_order_id` order submission with zero duplicate fills. |
| `tests/test_risk_manager.py` | Valid BUY approval, oversizing auto-clip below 10% cap, cash reserve floor preventing cash depletion, duplicate idempotency/pending-symbol/news-event rejection, stale quote & unverified link rejection, trading halt blocking BUY while permitting protective SELL, mandatory exits (3-day hold, stop-loss, take-profit, dynamic blocked-sector liquidation). |
| `tests/test_pilot_config_and_audit.py` | Valid Karthik email rule patch (`v1 -> v2`), rejection of unsafe attempts (disabling paper-only, enabling margin, 50% single-stock cap, 0% cash reserve), SHA-256 audit hash-chain verification & tamper detection, daily LLM + fixed infra cost aggregation. |
| `tests/test_restart_recovery_and_locks.py` | Distributed DB scheduler lease prevents concurrent overlapping ticks and cleanly recovers after simulated crash/TTL expiry. |
| `tests/test_api_health_and_roles.py` | `/api/health`, `/api/pilot/rules`, `/api/dashboards/karthik`, `/api/dashboards/anand`, `/api/dashboards/family` (`FAM-01` representative isolation, `HTTP 403` on unauthorized `FAM-02`, `HTTP 200` with valid token). |

## Planned Test Suites (Milestones 2–6)

- **M2:** News deduplication, staleness filtering, rumor rejection, live HTTP-200 link verification mocks, event categorization, Bull/Bear/Quant scoring deterministic parity tests.
- **M3:** Bayesian source credibility down-weighting over winning/losing sequences, probation/block thresholds, 5-day end-to-end paper market simulation verifying >=20 selective trades with zero rule breaches.
- **M4:** Email sender authentication (`squad_1@pg27.mesaschool.co` vs spoofed/external noise), natural-language condition extraction ("cap single stock at 5%", "exclude energy", "halt until Thursday", "max 2 days"), effective-time enforcement, confirmation email formatting, quiet-day report generation.
- **M5–M6:** Frontend build/typecheck, CDP headless browser visual verification (desktop 1440px + mobile 390px), live Alpaca paper order round-trip test, and live email round-trip test before Dec 13 EoD.
