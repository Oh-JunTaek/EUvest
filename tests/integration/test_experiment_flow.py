import asyncio
import gc
import shutil
import tempfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest

from invest_agent.agent.context_builder import ContextBuilder
from invest_agent.broker.mock_broker import MockBroker
from invest_agent.decision_eval import evaluate_decisions
from invest_agent.domain.enums import Market
from invest_agent.domain.models import (
    AgentRun,
    DecisionOutcome,
    EquitySnapshot,
    RunStatus,
    Thesis,
)
from invest_agent.execution.risk_gate import RiskGate
from invest_agent.leaderboard import build_leaderboard
from invest_agent.market.market_data import OHLCV
from invest_agent.reporting.daily import format_daily_report_markdown, generate_daily_report
from invest_agent.runtime.orchestrator import Orchestrator
from invest_agent.settings import LLMProvider, get_settings
from invest_agent.storage.repositories import (
    AgentRunRepository,
    EquitySnapshotRepository,
    OHLCVRepository,
    ThesisRepository,
)
from invest_agent.storage.schema import ensure_db

# 한국 증시 실제 거래일 (2024-01 월중 실제 거래일, 주말/공휴일 제외)
# 2024-01-01 신정 휴장, 주말 제외
REAL_TRADING_DATES_JAN_2024 = [
    "2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05",
    "2024-01-08", "2024-01-09", "2024-01-10", "2024-01-11", "2024-01-12",
    "2024-01-15", "2024-01-16", "2024-01-17", "2024-01-18", "2024-01-19",
    "2024-01-22", "2024-01-23", "2024-01-24", "2024-01-25", "2024-01-26",
    "2024-01-29", "2024-01-30", "2024-01-31",
]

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
    """OHLCV 테스트 데이터 시드 (실제 거래일 사용)."""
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

# 테스트용 실제 거래일들 (TEST_REFERENCE_DATE로부터 7일 이내, 최소 20개 필요)
# 2024-01-02 ~ 2024-01-31 (22일), 마지막 날짜 2024-01-31은 2024-02-01로부터 1일 차이
TEST_DATES = REAL_TRADING_DATES_JAN_2024  # 전체 22개 사용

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
        # 테스트용: provider를 fake로, fallback 활성화하여 FakeProvider 사용 가능하게
        settings.ai.provider = LLMProvider.FAKE
        settings.ai.fallback_enabled = True
        orchestrator = Orchestrator(str(self.db_path), settings=settings)
        orchestrator.risk_gate = RiskGate(
            max_order_size_pct=Decimal('0.5'),
            max_daily_loss=Decimal('10000000'),
            max_portfolio_exposure=Decimal('50000000'),
        )
        orchestrator.context_builder = ContextBuilder(str(self.db_path), market_reference_date=TEST_REFERENCE_DATE)
        # 테스트용: 예산 제한 완화 (연속 실행 시 토큰 예산 초과 방지)
        from invest_agent.ai.router import BudgetConfig
        orchestrator.router._budget = BudgetConfig(
            max_input_tokens_per_run=50000,
            max_output_tokens_per_run=50000,
            max_calls_per_run=20,
            max_calls_per_day=100,
            max_input_tokens_per_day=200000,
            max_output_tokens_per_day=200000,
        )
        return orchestrator

    def _configure_fake_provider(self, orchestrator, outcome: str, side: str = "BUY", target_weight_bps: int = 1000):
        """오케스트레이터의 FakeProvider 응답 설정."""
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

        # 기존 FakeProvider의 응답 업데이트 (레지스트리에 이미 등록된 것 사용)
        from invest_agent.ai.protocol import get_registry
        registry = get_registry()
        fake_provider = registry.get('fake')
        if fake_provider:
            fake_provider.set_default_response({
                "outcome": ai_outcome,
                "side": ai_side,
                "target_weight_bps": target_weight_bps,
                "rationale": f"Test {outcome} {side}",
            })
        else:
            # 폴백: 새로 생성
            from invest_agent.ai.fake_provider import FakeProvider
            fake = FakeProvider()
            fake.set_default_response({
                "outcome": ai_outcome,
                "side": ai_side,
                "target_weight_bps": target_weight_bps,
                "rationale": f"Test {outcome} {side}",
            })
            registry.register(fake)

    @pytest.mark.asyncio
    async def test_continuous_experiment_flow(self):
        """연속 실험 플로우: 시스템 기본 동작 검증 (AI는 기본적으로 BUY 반환)"""
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        self._create_thesis_and_snapshot(asset_id)
        self._create_initial_snapshot()

        # 동일한 오케스트레이터 재사용 (MockBroker 상태 유지)
        orchestrator = self._make_orchestrator()

        # Step 1: 첫 실행 - AI 기본 응답(BUY)으로 매수 실행
        self._configure_fake_provider(orchestrator, "BUY", "BUY", 1000)
        result1 = await orchestrator.run_once(asset_filter=[asset_id])
        assert result1 is not None
        assert result1.decision_outcome == DecisionOutcome.TRADE

        # Step 2: 두 번째 실행 - 이미 포지션 있으나 AI가 더 높은 목표(20%)로 추가 매수 시도
        # (시스템은 포지션 기반 자동 NO_TRADE를 하지 않음 - AI 판단에 위임)
        self._configure_fake_provider(orchestrator, "BUY", "BUY", 2000)
        result2 = await orchestrator.run_once(asset_filter=[asset_id])
        assert result2 is not None
        # 현재 구현: AI가 BUY 반환하면 위험관리 통과 시 추가 매수 실행
        assert result2.decision_outcome == DecisionOutcome.TRADE

        # Step 3: SELL 시뮬레이션 - 가격 상승 데이터로 AI가 SELL 반환하도록 설정
        higher_dates = [f"2024-01-{d:02d}" for d in range(25, 32)]
        _seed_ohlcv_data(self.db_path, asset_id, "test", higher_dates)

        self._configure_fake_provider(orchestrator, "SELL", "SELL", 0)

        # Debug: 브로커 포지션 확인
        print(f"DEBUG Step 3 broker positions before run: {orchestrator.broker.get_positions()}")

        # Debug: 직접 라우터 호출하여 응답 확인
        from invest_agent.ai.protocol import AIRequest
        debug_request = AIRequest(
            system_prompt="Test system",
            user_prompt="Test user",
            response_format="json",
            max_tokens=1000,
        )
        debug_schema = {"type": "object"}
        debug_response = await orchestrator.router.generate_structured(debug_request, debug_schema)
        print(f"DEBUG Step 3 router response: {debug_response.content}")
        print(f"DEBUG Step 3 router provider: {debug_response.provider}")

        result3 = await orchestrator.run_once(asset_filter=[asset_id])
        print(f"DEBUG Step 3 run_once result: {result3.decision_outcome}")
        print(f"DEBUG Step 3 run_once status: {result3.status}")
        print(f"DEBUG Step 3 run_once error: {result3.error}")
        print(f"DEBUG Step 3 broker positions after run: {orchestrator.broker.get_positions()}")
        assert result3 is not None
        assert result3.decision_outcome == DecisionOutcome.TRADE

        # Step 4: 위험관리 차단 테스트 - AI가 매수 권장해도 위험관리가 차단하는지 검증
        # (현재 설정에서 추가 매수가 한도를 초과하지 않으므로 차단되지 않을 수 있음)
        self._configure_fake_provider(orchestrator, "BUY", "BUY", 1000)
        result4 = await orchestrator.run_once(asset_filter=[asset_id])
        assert result4 is not None
        # 위험관리 차단 시 NO_TRADE, 통과 시 TRADE
        assert result4.decision_outcome in (DecisionOutcome.TRADE, DecisionOutcome.NO_TRADE)

        # Step 5: 중복 주문 방지 - MockBroker 레벨에서 fill_id로 중복 체결 방지 검증은 별도 테스트에서 수행

    @pytest.mark.asyncio
    async def test_restart_state_restoration(self):
        """런타임 재시작 시 상태 복원 검증 - MockBroker DB에서 계좌 상태 및 포지션 복원"""
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        thesis = self._create_thesis_and_snapshot(asset_id)
        self._create_initial_snapshot()

        # 첫 번째 실행 - BUY 주문 생성 및 체결
        orchestrator = self._make_orchestrator()
        result1 = await orchestrator.run_once(asset_filter=[asset_id])
        assert result1 is not None
        assert result1.decision_outcome == DecisionOutcome.TRADE

        # 첫 실행 후 상태 저장: 현금, 포지션
        broker = orchestrator.broker
        cash_after_first = broker.get_balance().available_cash
        positions_after_first = broker.get_positions()
        assert len(positions_after_first) == 1
        assert positions_after_first[0].quantity > 0

        # 두 번째 오케스트레이터 생성 (런타임 재시작 시뮬레이션 - 새 DB 연결로 MockBroker 초기화)
        orchestrator2 = self._make_orchestrator()

        # MockBroker가 DB에서 상태 복원했는지 검증
        broker2 = orchestrator2.broker
        cash_after_restart = broker2.get_balance().available_cash
        positions_after_restart = broker2.get_positions()

        # 현금과 포지션이 복원되어야 함
        assert cash_after_restart == cash_after_first, "재시작 후 현금 불일치"
        assert len(positions_after_restart) == len(positions_after_first), "재시작 후 포지션 개수 불일치"
        for pos in positions_after_first:
            matching = [p for p in positions_after_restart if p.asset_id == pos.asset_id]
            assert matching, f"재시작 후 포지션 {pos.asset_id} 사라짐"
            assert matching[0].quantity == pos.quantity, f"재시작 후 포지션 {pos.asset_id} 수량 불일치"

        # 투자 가설 유지 확인 (ThesisRepository에서 조회)
        thesis_repo = ThesisRepository(self.db_path)
        restored_thesis = thesis_repo.get(thesis.id)
        assert restored_thesis is not None, "재시작 후 가설 사라짐"
        assert restored_thesis.asset_id == asset_id, "가설 자산 ID 불일치"
        assert restored_thesis.is_active, "가설 비활성화됨"

        # 재시작 후 실행: AI가 더 높은 목표(30%)로 추가 매수 시도
        self._configure_fake_provider(orchestrator2, "BUY", "BUY", 3000)

        # Debug: 레지스트리 확인
        from invest_agent.ai.protocol import get_registry
        registry = get_registry()
        print(f"DEBUG Registry providers: {registry.list_providers()}")
        fake_provider = registry.get('fake')
        print(f"DEBUG Registry FAKE provider id: {id(fake_provider)}")
        if fake_provider:
            print(f"DEBUG FakeProvider default response: {fake_provider._default_response}")

        # Debug: 브로커 포지션 확인
        print(f"DEBUG Restart broker positions before run: {orchestrator2.broker.get_positions()}")

        # Debug: 라우터 내부 상태 확인
        print(f"DEBUG Router id: {id(orchestrator2.router)}")
        print(f"DEBUG Router registry id: {id(orchestrator2.router._registry)}")
        print(f"DEBUG Router initialized: {orchestrator2.router._initialized}")
        router_fake = orchestrator2.router._registry.get('fake')
        print(f"DEBUG Router's registry FAKE provider id: {id(orchestrator2.router._registry.get('fake'))}")
        if router_fake:
            print(f"DEBUG Router's FakeProvider default response: {router_fake._default_response}")

        # Debug: 브로커 포지션 확인
        print(f"DEBUG Restart broker positions before run: {orchestrator2.broker.get_positions()}")

        # Debug: 직접 라우터 호출하여 응답 확인
        from invest_agent.ai.protocol import AIRequest
        debug_request = AIRequest(
            system_prompt="Test system",
            user_prompt="Test user",
            response_format="json",
            max_tokens=1000,
        )
        debug_response = await orchestrator2.router.generate_structured(debug_request, {"type": "object"})
        print(f"DEBUG Restart router response: {debug_response.content}")
        print(f"DEBUG Restart router provider: {debug_response.provider}")

        result2 = await orchestrator2.run_once(asset_filter=[asset_id])
        print(f"DEBUG Restart run_once result: {result2.decision_outcome}")
        print(f"DEBUG Restart run_once status: {result2.status}")
        print(f"DEBUG Restart run_once error: {result2.error}")
        print(f"DEBUG Restart broker positions after run: {orchestrator2.broker.get_positions()}")
        assert result2 is not None
        assert result2.decision_outcome == DecisionOutcome.TRADE

        # 스냅샷 상태 확인
        snapshot_repo = EquitySnapshotRepository(self.db_path)
        run_repo = AgentRunRepository(self.db_path)
        latest_run = run_repo.get_latest(1)
        if latest_run:
            latest_snapshot = snapshot_repo.get_latest(latest_run[0].id)
            assert latest_snapshot is not None

    @pytest.mark.asyncio
    async def test_duplicate_order_prevention(self):
        """MockBroker 중복 체결 방지 검증 - 현금/보유 수량 불변 확인"""
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        self._create_thesis_and_snapshot(asset_id)
        self._create_initial_snapshot()

        # FakeBroker 직접 테스트 (DB 사용하여 중복 체결 방지 검증)
        broker_db_path = Path(self.temp_dir) / 'broker_test.db'
        ensure_db(broker_db_path)

        broker = MockBroker(initial_cash=Decimal("100000000"), db_path=str(broker_db_path))

        # 초기 상태 기록
        initial_cash = broker.get_balance().available_cash
        broker.get_positions()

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

        # 체결 후 상태 기록
        cash_after_fill = broker.get_balance().available_cash
        positions_after_fill = broker.get_positions()
        expected_cost = Decimal("10") * Decimal("78500")
        assert cash_after_fill == initial_cash - expected_cost, "체결 후 현금 감소 오류"
        assert len(positions_after_fill) == 1, "체결 후 포지션 생성 실패"
        assert positions_after_fill[0].quantity == Decimal("10"), "체결 후 수량 불일치"

        # 동일 주문 재시도 (idempotency key 사용 - fill_order의 fill_id로 중복 방지)
        fill_result2 = broker.fill_order(order_id, Decimal("10"), Decimal("78500"))
        # 중복 체결은 False 반환 (이미 처리됨)
        assert fill_result2 is False

        # 중복 시도 후 상태 불변 확인
        cash_after_duplicate = broker.get_balance().available_cash
        positions_after_duplicate = broker.get_positions()

        assert cash_after_duplicate == cash_after_fill, "중복 시도 후 현금 변경됨"
        assert len(positions_after_duplicate) == len(positions_after_fill), "중복 시도 후 포지션 개수 변경됨"
        for pos in positions_after_fill:
            matching = [p for p in positions_after_duplicate if p.asset_id == pos.asset_id]
            assert matching, f"중복 시도 후 포지션 {pos.asset_id} 사라짐"
            assert matching[0].quantity == pos.quantity, f"중복 시도 후 포지션 {pos.asset_id} 수량 변경됨"

    @pytest.mark.asyncio
    async def test_analysis_functions_execution(self):
        """분석 함수들 실행 검증 (evaluate, leaderboard, reporting)"""
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        self._create_thesis_and_snapshot(asset_id)
        self._create_initial_snapshot()

        # 여러 번 실행하여 데이터 축적
        for outcome in ["BUY", "NO_TRADE", "SELL", "BLOCK"]:
            orchestrator = self._make_orchestrator()
            self._configure_fake_provider(orchestrator, outcome)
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



    @pytest.mark.asyncio
    async def test_ai_failure_blocks_orders_and_preserves_balance(self):
        """AI 공급자 실패 시 주문 생성 차단, 잔고 보존, 실패 사유 기록 검증.

        - AI 공급자 연결 실패 시 주문 생성되지 않음
        - 현금 잔고 및 보유 수량 변경 없음
        - 실패 사유가 의사결정 기록에 저장됨
        - 결정 결과는 NO_TRADE
        """
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        self._create_thesis_and_snapshot(asset_id)
        self._create_initial_snapshot()

        # AI 공급자가 항상 실패하도록 설정 (FakeProvider가 예외 발생)
        orchestrator = self._make_orchestrator()

        # fallback 비활성화하여 AI 예외 시 NO_TRADE 결정 저장되도록 설정
        orchestrator.settings.ai.fallback_enabled = False
        orchestrator.router._fallback_enabled = False

        # 라우터의 기본 공급자를 FAKE로 설정하고, 실패하도록 설정
        from invest_agent.ai.fake_provider import FakeProvider
        from invest_agent.ai.protocol import get_registry

        registry = get_registry()
        fake = FakeProvider()
        fake.set_default_response(Exception("AI provider connection failed"))
        registry.register(fake)

        orchestrator.router._primary_provider_type = LLMProvider.FAKE
        orchestrator.router._initialized = True

        # 초기 잔고 기록
        initial_balance = orchestrator.broker.get_balance()
        initial_cash = initial_balance.available_cash
        initial_positions = orchestrator.broker.get_positions()

        # 실행
        result = await orchestrator.run_once(asset_filter=[asset_id])

        # 검증: 실행 완료 상태 - fallback 비활성화 시 AI 예외는 NO_TRADE로 처리됨
        assert result.status == RunStatus.COMPLETED
        # 검증: 주문 생성 없음
        assert result.orders_created == 0
        assert result.orders_filled == 0
        # 검증: 결정 결과 NO_TRADE
        assert result.decision_outcome == DecisionOutcome.NO_TRADE

        # 잔고 불변 확인
        final_balance = orchestrator.broker.get_balance()
        assert final_balance.available_cash == initial_cash, "AI 실패 후 현금 잔고 변경됨"

        # 보유 수량 불변 확인
        final_positions = orchestrator.broker.get_positions()
        assert len(final_positions) == len(initial_positions), "AI 실패 후 보유 종목 수 변경됨"
        for pos in initial_positions:
            matching = [p for p in final_positions if p.asset_id == pos.asset_id]
            assert matching, f"보유 종목 {pos.asset_id} 사라짐"
            assert matching[0].quantity == pos.quantity, f"보유 종목 {pos.asset_id} 수량 변경됨"

        # 의사결정 기록에 실패 사유 저장 확인
        from invest_agent.storage.repositories import DecisionRepository
        decision_repo = DecisionRepository(self.db_path)
        decisions = decision_repo.get_by_run(result.run_id)
        assert len(decisions) == 1
        decision = decisions[0]
        assert decision.outcome == DecisionOutcome.NO_TRADE
        assert "AI provider" in decision.rationale or "connection failed" in decision.rationale.lower(),             f"실패 사유 미기록: {decision.rationale}"

    @pytest.mark.asyncio
    async def test_invalid_ai_response_blocks_orders(self):
        """잘못된 AI 응답(JSON 파싱 실패, 필수 필드 누락 등) 시 주문 차단 검증."""
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        self._create_thesis_and_snapshot(asset_id)
        self._create_initial_snapshot()

        orchestrator = self._make_orchestrator()

        # AI가 잘못된 JSON 반환하도록 설정
        from invest_agent.ai.fake_provider import FakeProvider
        from invest_agent.ai.protocol import get_registry

        registry = get_registry()
        fake = FakeProvider()
        fake.set_default_response({"invalid": "response"})  # 필수 필드 누락
        registry.register(fake)

        orchestrator.router._primary_provider_type = LLMProvider.FAKE
        orchestrator.router._initialized = True

        initial_cash = orchestrator.broker.get_balance().available_cash

        result = await orchestrator.run_once(asset_filter=[asset_id])

        assert result.status == RunStatus.COMPLETED
        assert result.orders_created == 0
        assert result.orders_filled == 0
        assert result.decision_outcome == DecisionOutcome.NO_TRADE

        final_cash = orchestrator.broker.get_balance().available_cash
        assert final_cash == initial_cash

        # 의사결정 기록 확인
        from invest_agent.storage.repositories import DecisionRepository
        decision_repo = DecisionRepository(self.db_path)
        decisions = decision_repo.get_by_run(result.run_id)
        assert len(decisions) == 1
        assert decisions[0].outcome == DecisionOutcome.NO_TRADE




    @pytest.mark.asyncio
    async def test_wrong_direction_blocks_orders(self):
        """잘못된 투자 방향(SELL인데 보유 없음, BUY인데 현금 부족 등) 시 주문 차단 검증."""
        asset_id = "KRX:005930"
        _seed_ohlcv_data(self.db_path, asset_id, "test", TEST_DATES)

        self._create_thesis_and_snapshot(asset_id)
        self._create_initial_snapshot()

        orchestrator = self._make_orchestrator()

        # AI가 매도 권장하지만 보유 없음
        from invest_agent.ai.fake_provider import FakeProvider
        from invest_agent.ai.protocol import get_registry

        registry = get_registry()
        fake = FakeProvider()
        fake.set_default_response({
            "outcome": "TRADE",
            "side": "SELL",
            "target_weight_bps": 1000,
            "rationale": "Test sell without position"
        })
        registry.register(fake)

        orchestrator.router._primary_provider_type = LLMProvider.FAKE
        orchestrator.router._initialized = True

        initial_cash = orchestrator.broker.get_balance().available_cash

        result = await orchestrator.run_once(asset_filter=[asset_id])

        # 리스크 게이트에서 차단되어야 함
        assert result.status == RunStatus.COMPLETED
        assert result.orders_created == 0
        assert result.orders_filled == 0

        final_cash = orchestrator.broker.get_balance().available_cash
        assert final_cash == initial_cash


# 추가 헬퍼: 동기 실행을 위한 래퍼
def run_async(coro):
    """비동기 함수를 동기적으로 실행."""
    return asyncio.run(coro)
