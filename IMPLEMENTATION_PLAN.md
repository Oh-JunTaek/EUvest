# EUvest Implementation Plan

## Phase 1: Core Execution Path Stabilization

### 1.1 CLI Exit Code Handling Fix
- [ ] Fix `typer.Exit` being caught by broad `except Exception` in CLI
- [ ] Ensure proper exit codes are returned:
  - 0: COMPLETED (TRADE/NO_TRADE/BLOCKED)
  - 2: SKIPPED_ALREADY_RUNNING
  - 3: RECOVERY_REQUIRED
  - 4: ERROR/FAILED
- [ ] Add CLI tests for exit codes

### 1.2 Execution Mode & Initial Capital
- [ ] Ensure CLI mode matches Orchestrator settings
- [ ] Validate initial capital (100,000 KRW default, --initial-cash override)
- [ ] Block orders in non-OFFLINE_SIM modes

### 1.3 Provider Configuration & Safety
- [ ] Verify Settings and ProviderRouter consistency
- [ ] Ensure FakeProvider auto-transition is disabled
- [ ] Validate no global registry state mixing

### 1.4 Data Reading Safety
- [ ] Verify evidence_ids string handling (normal UUID, legacy, empty, invalid JSON, non-list, invalid elements, non-existent refs)
- [ ] Test with existing DB (read-only)

### 1.4 Scheduler Safety
- [ ] Fix async/sync lock usage (run_in_executor)
- [ ] Remove force=True from auto-execution
- [ ] Prevent duplicate lock acquisition
- [ ] Verify lock release on exceptions
- [ ] Block execution when scheduler.enabled=False
- [ ] Block execution in non-OFFLINE_SIM modes

### 1.5 Windows Task Script
- [ ] Review install_schedule.ps1 for --force removal
- [ ] Remove highest privilege requirement
- [ ] Verify environment variable passing
- [ ] Test with dry-run

## Phase 2: Market Data & AI Research Expansion

### 2.1 Market Data Pipeline
- [ ] Verify OHLCV ingestion pipeline (FDR → normalize → DB → validation → indicators → context)
- [ ] Implement market data refresh (incremental, date range, provider tracking)
- [ ] Implement market calendar (KRX/US, DST, trading hours)
- [ ] Add data freshness checks

### 2.2 Official Filings (DART)
- [ ] Complete DartClient implementation
- [ ] Add corp_code mapping (corpCode.xml ZIP)
- [ ] Add filing detail retrieval (ZIP processing)
- [ ] Add search by date/company/type
- [ ] Add Evidence conversion with timestamps

### 2.3 News & Company Info
- [ ] Define EvidenceSource interface for news
- [ ] Add free news RSS/API sources
- [ ] Add company IR materials
- [ ] Add economic indicators
- [ ] Document provider capabilities/limits/costs

### 2.4 AI Research Planner
- [ ] Complete ResearchPlanner with tool calls
- [ ] Add GET_QUOTE, GET_OHLCV, GET_OFFICIAL_FILING, GET_ALLOWED_NEWS tools
- [ ] Add budget/quota management
- [ ] Add deduplication and evidence ID tracking
- [ ] Add research summary generation

### 2.5 Context Builder Integration
- [ ] Connect market data, filings, news to ContextBuilder
- [ ] Add evidence_id tracking in ContextEnvelope
- [ ] Add data source/observed_at/collected_at tracking
- [ ] Distinguish real data, fixture, unavailable

### 2.6 AI Decision Integration
- [ ] Ensure ResearchPlanner results flow to AIProvider
- [ ] Add evidence_ids to DecisionProposal
- [ ] Add source validation in SafetyGate
- [ ] Handle insufficient data → NO_TRADE/block

## Phase 3: Documentation & Status Tracking

### 3.1 Implementation Status Document
- [ ] Create docs/IMPLEMENTATION_STATUS.md
- [ ] Track all components: status, files, working features, gaps, verification

### 3.2 Technical Debt Document
- [ ] Create docs/TECHNICAL_DEBT.md
- [ ] Track all known issues with severity, location, recommended fix

### 3.3 Development Policy Update
- [ ] Update AGENTS.md with new policies

## Phase 4: Verification & Testing

### 4.1 Core Path Tests
- [ ] CLI exit code tests
- [ ] Scheduler lock tests
- [ ] Baseline calculation tests (Buy&Hold, DCA)
- [ ] Metrics calculation tests

### 4.2 Integration Tests
- [ ] End-to-end OFFLINE_SIM run
- [ ] AI research → decision pipeline
- [ ] Real Ollama continuous experiment (2+ runs)

### 4.3 Regression Tests
- [ ] Full test suite pass
- [ ] Ruff check pass
- [ ] Real Ollama tests pass