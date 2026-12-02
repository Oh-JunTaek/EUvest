"""기준선(Baseline) 전략 - 단순 보유, 정기매수 등.

AI 전략 성과를 비교하기 위한 패시브 기준선들.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from invest_agent.market.calendar import get_calendar
from invest_agent.market.market_data import Market
from invest_agent.storage.repositories import OHLCVRepository


@dataclass(frozen=True)
class BaselineResult:
    """기준선 전략 결과."""
    name: str
    asset_id: str
    start_date: str
    end_date: str
    initial_cash: Decimal
    final_value: Decimal
    total_return: Decimal
    annualized_return: Decimal | None
    max_drawdown: Decimal
    shares_held: Decimal
    cash_remaining: Decimal
    num_trades: int
    total_fees: Decimal


def compute_buy_and_hold(
    db_path: str,
    asset_id: str,
    start_date: str,
    end_date: str,
    initial_cash: Decimal,
    fee_rate: Decimal = Decimal("0.00015"),
    tax_rate: Decimal = Decimal("0"),
    provider: str | None = None,
) -> BaselineResult:
    """단순 보유(Buy & Hold) 기준선.

    시작일에 전액 매수 후 종료일까지 보유.
    """
    repo = OHLCVRepository(db_path)

    start_ohlcv_list = repo.get_range(asset_id, start_date, start_date, provider=provider)
    if not start_ohlcv_list:
        raise ValueError(f"시작일 {start_date} 가격 데이터 없음: {asset_id}")

    start_price = start_ohlcv_list[0].close
    if start_price <= 0:
        raise ValueError(f"시작일 가격이 0 이하: {asset_id}")

    buy_cost_per_share = start_price * (Decimal("1") + fee_rate)
    shares = (initial_cash / buy_cost_per_share).quantize(Decimal("1"), rounding="ROUND_DOWN")
    if shares <= 0:
        raise ValueError("초기 자금으로 1주도 매수 불가")

    cash_used = shares * buy_cost_per_share
    cash_remaining = initial_cash - cash_used

    end_ohlcv_list = repo.get_range(asset_id, end_date, end_date, provider=provider)
    if not end_ohlcv_list:
        all_data = repo.get_range(asset_id, start_date, end_date, provider=provider)
        if not all_data:
            raise ValueError(f"가격 데이터 없음: {asset_id}")
        end_price = all_data[-1].close
    else:
        end_price = end_ohlcv_list[0].close

    final_value = shares * end_price + cash_remaining
    total_return = (final_value - initial_cash) / initial_cash if initial_cash > 0 else Decimal("0")

    days = (datetime.fromisoformat(end_date).date() -
            datetime.fromisoformat(start_date).date()).days
    annualized = None
    if days > 0:
        years = Decimal(days) / Decimal("365")
        annualized = ((Decimal("1") + total_return) ** (Decimal("1") / years) - Decimal("1")).quantize(Decimal("0.0001"))

    all_prices = repo.get_range(asset_id, start_date, end_date, provider=provider)
    all_prices.sort(key=lambda x: x.timestamp)
    max_dd = Decimal("0")
    peak = Decimal("0")
    for ohlcv in all_prices:
        if ohlcv.close > peak:
            peak = ohlcv.close
        elif peak > 0:
            dd = (peak - ohlcv.close) / peak
            if dd > max_dd:
                max_dd = dd

    return BaselineResult(
        name="Buy & Hold",
        asset_id=asset_id,
        start_date=start_date,
        end_date=end_date,
        initial_cash=initial_cash,
        final_value=final_value.quantize(Decimal("1")),
        total_return=total_return.quantize(Decimal("0.0001")),
        annualized_return=annualized,
        max_drawdown=max_dd.quantize(Decimal("0.0001")),
        shares_held=shares,
        cash_remaining=cash_remaining.quantize(Decimal("1")),
        num_trades=1,
        total_fees=(shares * start_price * fee_rate).quantize(Decimal("1")),
    )


def compute_periodic_buy(
    db_path: str,
    asset_id: str,
    start_date: str,
    end_date: str,
    initial_cash: Decimal,
    interval_days: int = 20,
    fee_rate: Decimal = Decimal("0.00015"),
    tax_rate: Decimal = Decimal("0"),
    provider: str | None = None,
) -> BaselineResult:
    """정기 매수(DCA, Dollar Cost Averaging) 기준선.

    정해진 간격으로 일정 금액씩 분할 매수.
    """
    repo = OHLCVRepository(db_path)
    market = Market.KRX if asset_id.startswith("KRX:") else Market.US
    get_calendar(market)

    all_ohlcv = repo.get_range(asset_id, start_date, end_date, provider=provider)
    if not all_ohlcv:
        raise ValueError(f"가격 데이터 없음: {asset_id}")

    all_ohlcv.sort(key=lambda x: x.timestamp)
    trading_dates = [o.timestamp.date().isoformat() for o in all_ohlcv]

    if not trading_dates:
        raise ValueError(f"거래일 데이터 없음: {asset_id}")

    buy_dates = trading_dates[::interval_days]
    if not buy_dates:
        buy_dates = [trading_dates[0]]

    per_buy_cash = initial_cash / len(buy_dates)

    total_shares = Decimal("0")
    total_fees = Decimal("0")
    cash_remaining = initial_cash

    for buy_date in buy_dates:
        day_ohlcv = repo.get_range(asset_id, buy_date, buy_date, provider=provider)
        if not day_ohlcv:
            continue
        price = day_ohlcv[0].close
        if price <= 0:
            continue

        buy_cost = price * (Decimal("1") + fee_rate)
        shares = (per_buy_cash / buy_cost).quantize(Decimal("1"), rounding="ROUND_DOWN")
        if shares <= 0:
            continue

        cost = shares * buy_cost
        if cost > cash_remaining:
            shares = (cash_remaining / buy_cost).quantize(Decimal("1"), rounding="ROUND_DOWN")
            cost = shares * buy_cost

        total_shares += shares
        total_fees += shares * price * fee_rate
        cash_remaining -= cost

    end_ohlcv = repo.get_range(asset_id, end_date, end_date, provider=provider)
    if not end_ohlcv:
        end_price = all_ohlcv[-1].close
    else:
        end_price = end_ohlcv[0].close

    final_value = total_shares * end_price + cash_remaining
    total_return = (final_value - initial_cash) / initial_cash if initial_cash > 0 else Decimal("0")

    days = (datetime.fromisoformat(end_date).date() -
            datetime.fromisoformat(start_date).date()).days
    annualized = None
    if days > 0:
        years = Decimal(days) / Decimal("365")
        annualized = ((Decimal("1") + total_return) ** (Decimal("1") / years) - Decimal("1")).quantize(Decimal("0.0001"))

    daily_values = []
    current_shares = Decimal("0")
    current_cash = initial_cash
    buy_idx = 0

    for ohlcv in all_ohlcv:
        date_str = ohlcv.timestamp.date().isoformat()
        if buy_idx < len(buy_dates) and date_str == buy_dates[buy_idx]:
            price = ohlcv.close
            buy_cost = price * (Decimal("1") + fee_rate)
            shares = (per_buy_cash / buy_cost).quantize(Decimal("1"), rounding="ROUND_DOWN")
            if shares > 0:
                cost = shares * buy_cost
                if cost <= current_cash:
                    current_shares += shares
                    current_cash -= cost
            buy_idx += 1

        daily_value = current_shares * ohlcv.close + current_cash
        daily_values.append(daily_value)

    max_dd = Decimal("0")
    peak = Decimal("0")
    for val in daily_values:
        if val > peak:
            peak = val
        elif peak > 0:
            dd = (peak - val) / peak
            if dd > max_dd:
                max_dd = dd

    return BaselineResult(
        name=f"DCA ({interval_days}일)",
        asset_id=asset_id,
        start_date=start_date,
        end_date=end_date,
        initial_cash=initial_cash,
        final_value=final_value.quantize(Decimal("1")),
        total_return=total_return.quantize(Decimal("0.0001")),
        annualized_return=annualized,
        max_drawdown=max_dd.quantize(Decimal("0.0001")),
        shares_held=total_shares,
        cash_remaining=cash_remaining.quantize(Decimal("1")),
        num_trades=len(buy_dates),
        total_fees=total_fees.quantize(Decimal("1")),
    )


def compute_all_baselines(
    db_path: str,
    asset_id: str,
    start_date: str,
    end_date: str,
    initial_cash: Decimal,
    fee_rate: Decimal = Decimal("0.00015"),
    tax_rate: Decimal = Decimal("0"),
    provider: str | None = None,
) -> list[BaselineResult]:
    """모든 기준선 계산."""
    results = []

    try:
        results.append(compute_buy_and_hold(
            db_path, asset_id, start_date, end_date, initial_cash,
            fee_rate, tax_rate, provider
        ))
    except Exception as e:
        print(f"Buy & Hold 계산 실패: {e}")

    try:
        results.append(compute_periodic_buy(
            db_path, asset_id, start_date, end_date, initial_cash,
            interval_days=20, fee_rate=fee_rate, tax_rate=tax_rate, provider=provider
        ))
    except Exception as e:
        print(f"DCA 20일 계산 실패: {e}")

    try:
        results.append(compute_periodic_buy(
            db_path, asset_id, start_date, end_date, initial_cash,
            interval_days=60, fee_rate=fee_rate, tax_rate=tax_rate, provider=provider
        ))
    except Exception as e:
        print(f"DCA 60일 계산 실패: {e}")

    return results


__all__ = [
    "BaselineResult",
    "compute_buy_and_hold",
    "compute_periodic_buy",
    "compute_all_baselines",
]
