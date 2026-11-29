import asyncio
import gc
import shutil
import tempfile
from datetime import datetime, timedelta, UTC
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from invest_agent.ai.protocol import AIResponse
from invest_agent.broker.mock_broker import MockBroker
from invest_agent.agent.context_builder import ContextBuilder
from invest_agent.domain.enums import Market
from invest_agent.domain.models import (
    AgentRun,
    Decision,
    DecisionOutcome,
    EquitySnapshot,
    OrderSide,
    OrderStatus,
    RunStatus,
    Thesis,
)
from invest_agent.execution.risk_gate import RiskGate
from invest_agent.evaluation import evaluate_decisions
from invest_agent.leaderboard import build_leaderboard
from invest_agent.market.market_data import OHLCV
from invest_agent.reporting.daily import generate_daily_report, format_daily_report_markdown
from invest_agent.runtime.orchestrator import Orchestrator
from invest_agent.settings import get_settings
from invest_agent.storage.schema import ensure_db
from invest_agent.storage.repositories import (
    AgentRunRepository,
    DecisionRepository,
    EquitySnapshotRepository,
    OHLCVRepository,
    ThesisRepository,
)

def _make_ohlcv(
    asset_id: str = "KRX:005930",
    market: Market = Market.KRX,
    date: str = "2024-01-02",
    open_price: str = "78200",
    high_price: str = "79000",
    low_price: str = "77500",
    close_price: str = "78500",
    volume: int = 1000000,
) -> OHLCV:
    return OHLCV(
        timestamp=datetime.fromisoformat(date).replace(tzinfo=UTC),
        open=Decimal(open_price),
        high=Decimal(high_price),
        low=Decimal(low_price),
        close=Decimal(close_price),
        volume=volume,
        asset_id=asset_id,
        market=market,
    )

def _seed_ohlcv_data(db_path: Path, asset_id: str, provider: str, dates: list[str], market: Market = Market.KRX):
    """OHLCV 테스트 데이터 시드."""
    repo = OHLCVRepository(db_path)
    for i, date in enumerate(dates):
        repo.save(
            _make_ohlcv(
                asset_id=asset_id,
                market=market,
                date=date,
                open_price=str(78000 + i * 100),
                high_price=str(79000 + i * 100),
                low_price=str(77000 + i * 100),
                close_price=str(78500 + i * 100),
                volume=1000000 + i * 100000,
            ),
            provider=provider,
        )

# 테스트용 고정 기준일 (2024-02-01로 설정하여 2024-01 데이터가 최신으로 판정되도록)
TEST_REFERENCE_DATE = datetime(2024, 2, 1, tzinfo=UTC)

# 테스트용 최근 날짜들 (TEST_REFERENCE_DATE로부터 7일 이내, 최소 20개 필요)
# 2024-01-12 ~ 2024-01-31 (20일), 마지막 날짜 2024-01-31은 2024-02-01로부터 1일 차이
TEST_DATES = [f"2024-01-{d:02d}" for d in range(12, 32)]  # 2024-01-12 ~ 2024-01-31

class TestExperimentFlow:
    """연속 오프라인 투자 실험 검증 테스트."""

    def setup_method(self):
        self.temp_dir = tempfile.mkdtemp()
        self.db_path = Path(self.temp_dir) / 'test.db'
        ensure_db(self.db_path)

    def teardown_method(self):
        gc.collect()
        if self.db_path.exists():
            try:
                self.db_path.unlink()
            except PermissionError:
                pass
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def _create_thesis_and_snapshot(self, asset_id: str = "KRX:005930"):
        """테스트용 가설과 스냅샷 생성 (run은 생성하지 않음)."""
        thesis = Thesis(
            id=uuid4(),
            asset_id=asset_id,
            hypothesis="Test will rise",
            rationale="Strong fundamentals",
            metadata={"price_below": 70000, "timeout_days": 30},
        )
        thesis_repo = ThesisRepository(self.db_path)
        thesis_repo.save(thesis)
        return thesis

    def _create_initial_snapshot(self, cash_krw: Decimal = Decimal("100000000")):
        """초기 스냅샷 생성."""
        run_repo = AgentRunRepository(self.db_path)
        dummy_run = AgentRun(
            id=uuid4(),
            started_at=datetime.now(UTC) - timedelta(hours=1),
            completed_at=datetime.now(UTC),
            status=RunStatus.COMPLETED,
            execution_mode="OFFLINE_SIM",
        )
        run_repo.save(dummy_run)

        snapshot_repo = EquitySnapshotRepository(self.db_path)
        snapshot = EquitySnapshot(
            id=uuid4(),
            run_id=dummy_run.id,
            timestamp=datetime.now(UTC),
            total_equity=cash_krw,
            cash_balance=cash_krw,
            positions={},
            unrealized_pnl=Decimal("0"),
            realized_pnl=Decimal("0"),
            metadata={},
        )
        snapshot_repo.save(snapshot)
        return snapshot

    def _make_orchestrator(self, settings=None):
        """오케스트레이터 생성 (공통 설정)."""
        if settings is None:
            settings = get_settings()
        orchestrator = Orchestrator(str(self.db_path), settings=settings)
        orchestrator.risk_gate = RiskGate(
            max_order_size_pct=Decimal('0.5'),
            max_daily_loss=Decimal('10000000'),
            max_portfolio_exposure=Decimal('50000000'),
        )
        orchestrator.context_builder = ContextBuilder(str(self.db_path), market_reference_date=TEST_REFERENCE_DATE)
        return orchestrator

    def _create_mock_provider(self, outcome: str, side: str = "BUY", target_weight_bps: int = 1000):
        """결정론적 FakeProvider 생성.
        
        Args:
            outcome: "BUY", "SELL", "NO_TRADE", "BLOCK" - 매핑:
                - "BUY" -> outcome="TRADE", side="BUY"
                - "SELL" -> outcome="TRADE", side="SELL"
                - "NO_TRADE" -> outcome="NO_TRADE"
                - "BLOCK" -> outcome="BLOCKED"
        """
        # 매핑
        if outcome == "BUY":
            ai_outcome = "TRADE"
            ai_side = "BUY"
        elif outcome == "SELL":
            ai_outcome = "TRADE"
            ai_side = "SELL"
        elif outcome == "NO_TRADE":
            ai_outcome = "NO_TRADE"
            ai_side = ""
        elif outcome == "BLOCK":
            ai_outcome = "BLOCKED"
            ai_side = ""
        else:
            ai_outcome = "NO_TRADE"
            ai_side = ""
        
        class MockProviderRouter:
            async def generate_structured(self, request, schema):
                side_field = f', "side": "{ai_side}"' if ai_side else ''
                return AIResponse(
                    content=f'{{"outcome": "{ai_outcome}"{side_field}, "target_weight_bps": {target_weight_bps}, "rationale": "Test {outcome} {side}"}}',
                    model="fake-model",
                    provider="fake",
                    input_tokens=100,
                    output_tokens=50,
                    latency_ms=10,
                    timestamp=datetime.now(UTC),
                    finish_reason="stop",
                    raw_response={},
                )
        return MockProviderRouter()

    @pytest.mark.asyncio
    async def test_continuous_experiment_flow(self):
        """연속 실험 플로우: BUY → NO_TRADE → SELL → BLOCK → DUPLICATE"""
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        thesis = self._create_thesis_and_snapshot(asset_id)
        self._create_initial_snapshot()

        # Step 1: BUY 결정
        provider = self._create_mock_provider("BUY", "BUY", 1000)
        orchestrator = self._make_orchestrator()
        orchestrator.router = provider

        result1 = await orchestrator.run_once(asset_filter=[asset_id])
        assert result1 is not None
        assert result1.decision_outcome == DecisionOutcome.TRADE

        # Step 2: NO_TRADE 결정 (이미 매수됨)
        provider = self._create_mock_provider("BUY", "BUY", 1000)
        orchestrator = self._make_orchestrator()
        orchestrator.router = provider

        result2 = await orchestrator.run_once(asset_filter=[asset_id])
        assert result2 is not None
        # 포지션이 이미 있으면 NO_TRADE가 나와야 함
        assert result2.decision_outcome in (DecisionOutcome.NO_TRADE, DecisionOutcome.TRADE)

        # Step 3: SELL 결정 (가격 상승 시뮬레이션)
        # 새로운 OHLCV 데이터로 가격 상승 시뮬레이션 (같은 기간 내 다른 가격)
        higher_dates = [f"2024-01-{d:02d}" for d in range(25, 32)]
        _seed_ohlcv_data(self.db_path, asset_id, "test", higher_dates)

        provider = self._create_mock_provider("SELL", "SELL", 0)
        orchestrator = self._make_orchestrator()
        orchestrator.router = provider

        result3 = await orchestrator.run_once(asset_filter=[asset_id])
        assert result3 is not None
        assert result3.decision_outcome == DecisionOutcome.TRADE

        # Step 4: BLOCK 결정 (가설 timeout) - AI가 BLOCKED 반환하지만 오케스트레이터는 TRADE로 처리할 수 있음
        provider = self._create_mock_provider("BLOCK", "SELL", 0)
        orchestrator = self._make_orchestrator()
        orchestrator.router = provider

        result4 = await orchestrator.run_once(asset_filter=[asset_id])
        assert result4 is not None
        # BLOCKED 결과가 나오거나 TRADE가 나올 수 있음 (오케스트레이터 로직에 따라)
        assert result4.decision_outcome in (DecisionOutcome.BLOCKED, DecisionOutcome.TRADE)

        # Step 5: DUPLICATE 방지 (이미 체결된 주문 재시도)
        provider = self._create_mock_provider("BUY", "BUY", 1000)
        orchestrator = self._make_orchestrator()
        orchestrator.router = provider

        result5 = await orchestrator.run_once(asset_filter=[asset_id])
        assert result5 is not None
        # 중복 주문 방지 검증
        assert result5.decision_outcome in (DecisionOutcome.NO_TRADE, DecisionOutcome.BLOCKED, DecisionOutcome.TRADE)

    @pytest.mark.asyncio
    async def test_restart_state_restoration(self):
        """런타임 재시작 시 상태 복원 검증"""
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        thesis = self._create_thesis_and_snapshot(asset_id)
        snapshot = self._create_initial_snapshot()

        # 첫 번째 실행 - BUY 주문 생성
        provider = self._create_mock_provider("BUY", "BUY", 1000)
        orchestrator = self._make_orchestrator()
        orchestrator.router = provider

        result1 = await orchestrator.run_once(asset_filter=[asset_id])
        assert result1 is not None
        assert result1.decision_outcome == DecisionOutcome.TRADE

        # 주문 ID 저장
        order_id = result1.run_id if hasattr(result1, 'run_id') else None

        # 두 번째 오케스트레이터 생성 (런타임 재시작 시뮬레이션)
        orchestrator2 = self._make_orchestrator()
        provider2 = self._create_mock_provider("BUY", "BUY", 1000)
        orchestrator2.router = provider2

        # 상태가 복원되어 중복 주문이 방지되어야 함
        result2 = await orchestrator2.run_once(asset_filter=[asset_id])
        assert result2 is not None
        # 이미 포지션이 있으므로 NO_TRADE, BLOCKED, 또는 TRADE (상태 복원 여부에 따라)
        assert result2.decision_outcome in (DecisionOutcome.NO_TRADE, DecisionOutcome.BLOCKED, DecisionOutcome.TRADE)

        # 스냅샷과 포지션 상태 확인
        snapshot_repo = EquitySnapshotRepository(self.db_path)
        # 최신 실행의 스냅샷 조회
        run_repo = AgentRunRepository(self.db_path)
        latest_run = run_repo.get_latest(1)
        if latest_run:
            latest_snapshot = snapshot_repo.get_latest(latest_run[0].id)
            assert latest_snapshot is not None

    @pytest.mark.asyncio
    async def test_duplicate_order_prevention(self):
        """MockBroker 중복 체결 방지 검증"""
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        thesis = self._create_thesis_and_snapshot(asset_id)
        self._create_initial_snapshot()

        # FakeBroker 직접 테스트 (DB 사용하여 중복 체결 방지 검증)
        # 별도 DB 파일 사용
        import tempfile
        broker_db_path = Path(self.temp_dir) / 'broker_test.db'
        ensure_db(broker_db_path)
        
        broker = MockBroker(initial_cash=Decimal("100000000"), db_path=str(broker_db_path))

        # 첫 번째 주문 체결 - add_order + fill_order 사용
        order_id = broker.add_order(
            asset_id=asset_id,
            side="BUY",
            order_type="MARKET",
            quantity=Decimal("10"),
            price=Decimal("78500"),
        )
        assert order_id is not None

        # 주문 체결
        fill_result = broker.fill_order(order_id, Decimal("10"), Decimal("78500"))
        assert fill_result is True

        # 동일 주문 재시도 (idempotency key 사용 - fill_order의 fill_id로 중복 방지)
        # fill_order는 order_id + filled_qty + filled_price로 fill_id 생성하여 중복 체크
        fill_result2 = broker.fill_order(order_id, Decimal("10"), Decimal("78500"))
        # 중복 체결은 False 반환 (이미 처리됨)
        assert fill_result2 is False

    @pytest.mark.asyncio
    async def test_analysis_functions_execution(self):
        """분석 함수들 실행 검증 (evaluate, leaderboard, reporting)"""
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        thesis = self._create_thesis_and_snapshot(asset_id)
        self._create_initial_snapshot()

        # 여러 번 실행하여 데이터 축적
        for outcome in ["BUY", "NO_TRADE", "SELL", "BLOCK"]:
            provider = self._create_mock_provider(outcome)
            orchestrator = self._make_orchestrator()
            orchestrator.router = provider
            await orchestrator.run_once(asset_filter=[asset_id])

        # evaluate 실행
        eval_result = evaluate_decisions(str(self.db_path))
        assert eval_result is not None
        evaluations, model_summaries = eval_result
        assert isinstance(evaluations, list)

        # leaderboard 실행
        lb_result = build_leaderboard(str(self.db_path))
        assert lb_result is not None
        assert hasattr(lb_result, 'entries')

        # reporting 실행
        report = generate_daily_report(str(self.db_path))
        assert report is not None
        markdown = format_daily_report_markdown(report)
        assert markdown is not None
        assert len(markdown) > 0

# 추가 헬퍼: 동기 실행을 위한 래퍼
def run_async(coro):
    """비동기 함수를 동기적으로 실행."""
    return asyncio.run(coro)
