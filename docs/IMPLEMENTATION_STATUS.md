# EUvest Implementation Status

**Last Updated:** 2026-12-02
**Baseline Commit:** dc92381 (P1-12A-R)

## Component Status Overview

| Component | Status | Verification | Key Files | Notes |
|-----------|--------|--------------|-----------|-------|
| Project Setup | ✅ VERIFIED_REAL | Tests pass | pyproject.toml, settings.py | - |
| Execution Modes | ✅ VERIFIED_REAL | Tests pass | cli.py, settings.py | OFFLINE_SIM default |
| SQLite Storage | ✅ VERIFIED_REAL | Tests pass | storage/ | Migrations working |
| Market Data | ✅ VERIFIED_REAL | Tests pass | market/ | FDR provider |
| MockBroker | ✅ VERIFIED_REAL | Tests pass | broker/mock_broker.py | - |
| Order Engine | ✅ VERIFIED_REAL | Tests pass | execution/ | Idempotency, sizing |
| Risk Gate | ✅ VERIFIED_REAL | Tests pass | execution/risk_gate.py | - |
| AI Provider | ✅ VERIFIED_REAL | Tests pass | ai/ | Router, Ollama, Fake |
| Decision Eval | ✅ VERIFIED_REAL | Tests pass | decision_eval.py | TWR, MDD, Sharpe |
| Investment Memory | ✅ VERIFIED_REAL | Tests pass | agent/ | Thesis, handoff |
| Research Pipeline | 🔄 PARTIAL | Unit tests | agent/research_planner.py | DART only |
| News/Filings | 🔄 PARTIAL | Unit tests | market/filings_dart.py | DART only |
| Market Calendar | ✅ VERIFIED_REAL | Tests pass | market/calendar.py | KRX, US |
| Indicators | ✅ VERIFIED_REAL | Tests pass | market/indicators.py | SMA, EMA, RSI, BB |
| Context Builder | ✅ VERIFIED_REAL | Tests pass | agent/context_builder.py | - |
| Orchestrator | ✅ VERIFIED_REAL | Tests pass | runtime/orchestrator.py | Run pipeline |
| Scheduler | 🔄 PARTIAL | Unit tests | runtime/scheduler.py | Lock fixed |
| KIS Adapter | 🔄 PARTIAL | READ_ONLY | broker/kis_adapter.py | Read only |
| Evaluation | ✅ VERIFIED_REAL | Tests pass | evaluation/ | TWR, MDD, baselines |
| Reporting | ✅ VERIFIED_REAL | Tests pass | reporting/ | Daily, summary |
| CLI | ✅ VERIFIED_REAL | Tests pass | cli.py | Exit codes fixed |
| KIS PAPER | ❌ NOT_IMPLEMENTED | - | broker/kis_adapter.py | Needs PAPER key |
| LIVE | 🚫 BLOCKED | - | - | User approval required |

## Verification Status

- **Unit Tests:** 398 passing
- **Integration Tests:** All passing (experiment, run_once, daily)
- **Real Ollama Tests:** 6 passing (qwen3.5:9b)
- **Ruff:** All checks passed
- **CLI Exit Codes:** Fixed (typer.Exit handling)

## Known Technical Debt

| ID | Severity | Component | Description | Status |
|----|----------|-----------|-------------|--------|
| TD-001 | MEDIUM | CLI | Some `except Exception` without explicit `typer.Exit` handling | ✅ FIXED |
| TD-002 | MEDIUM | Scheduler | Lock acquisition uses `run_in_executor` for sync lock | ⚠️ WORKS |
| TD-003 | LOW | Market Data | DART client network disabled (mock only) | 🔄 PENDING |
| TD-004 | LOW | Research | Financial statements collection not implemented | 🔄 PENDING |
| TD-005 | LOW | Research | News collection not implemented | 🔄 PENDING |
| TD-006 | LOW | Research | Technical analysis collection not implemented | 🔄 PENDING |
| TD-007 | LOW | Research | Macro data collection not implemented | 🔄 PENDING |
| TD-008 | MEDIUM | DART | Corp code ZIP mapping not implemented | 🔄 PENDING |
| TD-009 | MEDIUM | DART | Filing detail (ZIP) not implemented | 🔄 PENDING |
| TD-010 | MEDIUM | Scheduler | Windows task script has --force, highest privilege | 🔄 PENDING |
| TD-011 | LOW | Metrics | Cost data (fees/tax/slippage) not implemented | 🔄 PENDING |
| TD-012 | LOW | Baselines | DCA actual vs planned trades not tracked | 🔄 PENDING |

## Next Development Priorities

1. **Market Data Refresh** - Implement `refresh_if_needed` with proper date handling
2. **DART Enhancements** - Corp code mapping, filing detail retrieval
3. **News Sources** - Add RSS/API news sources with provider tracking
4. **Research Planner** - Complete all evidence source implementations
5. **Scheduler Safety** - Fix Windows task script, remove --force
6. **KIS PAPER** - Implement write adapter when keys available