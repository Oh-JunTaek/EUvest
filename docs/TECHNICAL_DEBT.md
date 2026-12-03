# Technical Debt Registry

**Last Updated:** 2026-12-02
**Baseline Commit:** dc92381 (P1-12A-R)

## Debt Classification

| Severity | Definition |
|--------|------------|
| HIGH | Blocks core functionality, data corruption risk, security issue |
| MEDIUM | Degraded functionality, maintenance burden, partial feature |
| LOW | Cosmetic, documentation, optimization, nice-to-have |

---

## Debt Items

### TD-001: CLI Exit Code Handling
- **Severity:** MEDIUM (was HIGH)
- **Component:** CLI (`src/invest_agent/cli.py`)
- **Description:** `typer.Exit` inherits from `RuntimeError` -> `Exception`, so bare `except Exception` caught exit codes
- **Location:** 15 locations in cli.py
- **Current Behavior:** Exit codes could be swallowed by broad exception handlers
- **Expected Behavior:** `typer.Exit` should propagate to return proper exit codes
- **Fix Attempted:** Added `except typer.Exit: raise` before each `except Exception` (15 locations)
- **Fix Result:** ✅ VERIFIED - All tests pass, exit codes work correctly
- **Resolution:** CLOSED (commit ce37339)

### TD-002: Scheduler Async/Sync Lock
- **Severity:** MEDIUM
- **Component:** Scheduler (`src/invest_agent/runtime/scheduler.py`)
- **Description:** `ExecutionLock` is synchronous but used in async context via `run_in_executor`
- **Location:** `_acquire_lock_async`, `_release_lock_async` methods
- **Current Behavior:** Works but uses thread pool for sync operations
- **Expected Behavior:** Consider async-native lock or document limitation
- **Safety:** Lock release on exception verified working
- **Status:** WORKS - Not blocking, documented as known limitation

### TD-003: DART Client Network Disabled
- **Severity:** LOW
- **Component:** Market Data (`src/invest_agent/market/filings_dart.py`)
- **Description:** `DartClient.search_filings` raises `RuntimeError("DART_NETWORK_DISABLED_PENDING_SECRET_LOG_REVIEW")` for real requests
- **Location:** Line 86-87 in filings_dart.py
- **Current Behavior:** Only mock transport works
- **Expected Behavior:** Real network calls when API key provided
- **Blocker:** Need to verify API key handling, log sanitization
- **Status:** PENDING - Network call disabled for security review

### TD-004: Financial Statements Collection
- **Severity:** LOW
- **Component:** Research (`src/invest_agent/agent/research_planner.py`)
- **Description:** `_collect_financial_statements` returns empty list
- **Location:** Line 163 in research_planner.py
- **Expected:** OpenDART financial statement API or alternative
- **Status:** PENDING - Not implemented

### TD-005: News Collection
- **Severity:** LOW
- **Component:** Research (`src/invest_agent/agent/research_planner.py`)
- **Description:** `_collect_news` returns empty list
- **Location:** Line 166 in research_planner.py
- **Expected:** RSS feeds, free news APIs (with terms verified)
- **Status:** PENDING - No free news sources integrated

### TD-006: Technical Analysis Collection
- **Severity:** LOW
- **Component:** Research (`src/invest_agent/agent/research_planner.py`)
- **Description:** `_collect_technical` returns empty list
- **Location:** Line 169 in research_planner.py
- **Expected:** Technical indicators already computed in context
- **Status:** PENDING - Can reuse existing indicators from MarketContextBuilder

### TD-008: Macro Data Collection
- **Severity:** LOW
- **Component:** Research (`src/invest_agent/agent/research_planner.py`)
- **Description:** `_collect_macro` returns empty list
- **Location:** Line 172 in research_planner.py
- **Expected:** Economic indicators (rates, FX, PMI, etc.)
- **Status:** PENDING

### TD-009: DART Corp Code Mapping
- **Severity:** MEDIUM
- **Component:** Market Data (`src/invest_agent/market/filings_dart.py`)
- **Description:** `resolve_corp_code` raises `NotImplementedError`
- **Location:** Line 153 in filings_dart.py
- **Expected:** Download and parse corpCode.xml ZIP from OpenDART
- **Status:** PENDING - Need to implement ZIP download/parsing

### TD-010: DART Filing Detail (ZIP)
- **Severity:** MEDIUM
- **Component:** Market Data (`src/invest_agent/market/filings_dart.py`)
- **Description:** `get_filing_detail` raises `NotImplementedError`
- **Location:** Line 150 in filings_dart.py
- **Expected:** Download and parse filing XML from ZIP
- **Status:** PENDING - Need ZIP download/parsing

### TD-011: Scheduler Windows Task Script
- **Severity:** MEDIUM
- **Component:** Scheduler (`scripts/install_schedule.ps1`)
- **Description:** Script uses `--force` in CLI call and requests highest privileges
- **Location:** `scripts/install_schedule.ps1` lines 146-156, 198
- **Issues:**
  - `--force` bypasses scheduler lock (should use scheduler-level lock)
  - `/RL HIGHEST` requests admin rights unnecessarily
  - No dry-run mode for verification
- **Expected:** Remove `--force`, remove `/RL HIGHEST`, add dry-run
- **Status:** PENDING

### TD-011: Metrics Cost Data
- **Severity:** LOW
- **Component:** Evaluation (`src/invest_agent/evaluation/metrics.py`)
- **Description:** `total_fees`, `total_taxes`, `total_slippage`, `cost_drag_bps` hardcoded to 0
- **Location:** Lines 271-274 in metrics.py
- **Expected:** Extract from order fills (fee, tax, slippage)
- **Status:** PENDING - Requires order fill data enhancement

### TD-013: Baselines DCA Trade Tracking
- **Severity:** LOW
- **Component:** Evaluation (`src/invest_agent/evaluation/baselines.py`)
- **Description:** `num_trades` counts planned buys, not actual fills
- **Location:** Line 236 in baselines.py
- **Expected:** Track actual executed trades vs planned
- **Status:** PENDING

### TD-014: Baselines Price Provider Consistency
- **Severity:** LOW
- **Component:** Evaluation (`src/invest_agent/evaluation/baselines.py`)
- **Description:** Baseline calculations use same provider for all prices, but evaluation uses fixed provider
- **Location:** `compute_buy_and_hold`, `compute_periodic_buy`
- **Expected:** Use same provider as evaluation for fair comparison
- **Status:** PENDING

---

## Resolved Items

| ID | Title | Resolution | Commit |
|----|-------|------------|--------|
| TD-001 | CLI Exit Code Handling | Added explicit `except typer.Exit: raise` | ce37339 |

---

## Resolution Guidelines

1. **HIGH severity:** Fix before next release, max 2 attempts then disable
2. **MEDIUM severity:** Fix when possible, document if deferred
3. **LOW severity:** Track in backlog, fix during relevant feature work

## Debt Closure Process

When resolving a debt item:
1. Implement fix with tests
2. Run full test suite (`uv run pytest tests/ -q`)
3. Run linter (`uv run ruff check src tests`)
4. Update this document: mark CLOSED with commit hash
5. Commit with message: `fix: resolve TD-XXX - <description>`