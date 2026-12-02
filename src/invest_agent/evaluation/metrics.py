"""성과 지표 계산 - TWR, MDD, 비용/현금흐름 분리.

투자 성과를 공정하게 평가하기 위한 지표들.
입금/출금이 수익률로 나타나지 않도록 현금흐름 분리 필수.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from invest_agent.storage.repositories import (
    CashFlowRepository,
    EquitySnapshotRepository,
    PortfolioSnapshotRepository,
)


@dataclass(frozen=True)
class PerformanceMetrics:
    start_date: str
    end_date: str
    total_days: int
    twr_total: Decimal
    twr_annualized: Decimal | None
    max_drawdown: Decimal
    max_drawdown_date: str | None
    max_drawdown_recovery_date: str | None
    total_return: Decimal
    annualized_return: Decimal | None
    volatility: Decimal | None
    sharpe_ratio: Decimal | None
    total_fees: Decimal
    total_taxes: Decimal
    total_slippage: Decimal
    cost_drag_bps: Decimal
    net_cash_flow: Decimal
    cash_flow_adjusted_return: Decimal
    benchmark_return: Decimal | None = None
    excess_return: Decimal | None = None
    information_ratio: Decimal | None = None


@dataclass(frozen=True)
class DailyEquityPoint:
    date: str
    total_equity: Decimal
    cash_flow: Decimal
    daily_return: Decimal

def calculate_twr(equity_points):
    if len(equity_points) < 2:
        return Decimal("0")
    twr = Decimal("1")
    for i in range(1, len(equity_points)):
        prev = equity_points[i - 1]
        curr = equity_points[i]
        beginning_value = prev.total_equity + curr.cash_flow
        if beginning_value <= 0:
            continue
        daily_return = (curr.total_equity - beginning_value) / beginning_value
        twr *= (Decimal("1") + daily_return)
    return twr - Decimal("1")

def calculate_mdd(equity_points):
    if len(equity_points) < 2:
        return Decimal("0"), None, None
    peak = equity_points[0].total_equity
    max_dd = Decimal("0")
    max_dd_date = None
    recovery_date = None
    in_drawdown = False
    for point in equity_points[1:]:
        if point.total_equity > peak:
            peak = point.total_equity
            if in_drawdown:
                recovery_date = point.date
                in_drawdown = False
        else:
            dd = (peak - point.total_equity) / peak
            if dd > max_dd:
                max_dd = dd
                max_dd_date = point.date
                in_drawdown = True
                recovery_date = None
    return max_dd, max_dd_date, recovery_date

def calculate_volatility(equity_points, annualize=True):
    if len(equity_points) < 3:
        return None
    returns = []
    for i in range(1, len(equity_points)):
        prev = equity_points[i - 1]
        curr = equity_points[i]
        beginning = prev.total_equity + curr.cash_flow
        if beginning > 0:
            r = (curr.total_equity - beginning) / beginning
            returns.append(r)
    if len(returns) < 2:
        return None
    mean = sum(returns) / len(returns)
    variance = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    vol = variance.sqrt()
    if annualize:
        vol *= Decimal("252").sqrt()
    return vol.quantize(Decimal("0.0001"))

def calculate_sharpe_ratio(equity_points, risk_free_rate=Decimal("0.03")):
    if len(equity_points) < 3:
        return None
    twr = calculate_twr(equity_points)
    vol = calculate_volatility(equity_points, annualize=True)
    if vol is None or vol == 0:
        return None
    days = (datetime.fromisoformat(equity_points[-1].date).date() - datetime.fromisoformat(equity_points[0].date).date()).days
    if days <= 0:
        return None
    years = Decimal(days) / Decimal("365")
    if years == 0:
        return None
    annualized_twr = (Decimal("1") + twr) ** (Decimal("1") / years) - Decimal("1")
    excess_return = annualized_twr - risk_free_rate
    return (excess_return / vol).quantize(Decimal("0.01"))

def compute_performance_metrics(db_path, start_date, end_date, risk_free_rate=Decimal("0.03")):
    equity_repo = EquitySnapshotRepository(db_path)
    cashflow_repo = CashFlowRepository(db_path)
    PortfolioSnapshotRepository(db_path)
    snapshots = equity_repo.get_by_date_range(datetime.fromisoformat(start_date).replace(tzinfo=UTC), datetime.fromisoformat(end_date).replace(tzinfo=UTC))
    snapshots.sort(key=lambda s: s.timestamp)
    cashflows = cashflow_repo.get_by_date_range(datetime.fromisoformat(start_date).replace(tzinfo=UTC), datetime.fromisoformat(end_date).replace(tzinfo=UTC))
    daily_cashflow = {}
    for cf in cashflows:
        date_str = cf.timestamp.date().isoformat()
        amount = cf.amount if cf.flow_type.value == "DEPOSIT" else -cf.amount
        daily_cashflow[date_str] = daily_cashflow.get(date_str, Decimal("0")) + amount
    equity_points = []
    for snap in snapshots:
        date_str = snap.timestamp.date().isoformat()
        cf = daily_cashflow.get(date_str, Decimal("0"))
        daily_return = Decimal("0")
        if equity_points:
            prev = equity_points[-1]
            beginning = prev.total_equity + cf
            if beginning > 0:
                daily_return = (snap.total_equity - beginning) / beginning
        equity_points.append(DailyEquityPoint(date=date_str, total_equity=snap.total_equity, cash_flow=cf, daily_return=daily_return))
    if not equity_points:
        return PerformanceMetrics(start_date=start_date, end_date=end_date, total_days=0, twr_total=Decimal("0"), twr_annualized=None, max_drawdown=Decimal("0"), max_drawdown_date=None, max_drawdown_recovery_date=None, total_return=Decimal("0"), annualized_return=None, volatility=None, sharpe_ratio=None, total_fees=Decimal("0"), total_taxes=Decimal("0"), total_slippage=Decimal("0"), cost_drag_bps=Decimal("0"), net_cash_flow=Decimal("0"), cash_flow_adjusted_return=Decimal("0"))
    twr_total = calculate_twr(equity_points)
    days = (datetime.fromisoformat(end_date).date() - datetime.fromisoformat(start_date).date()).days
    twr_annualized = None
    if days > 0:
        years = Decimal(days) / Decimal("365")
        twr_annualized = ((Decimal("1") + twr_total) ** (Decimal("1") / years) - Decimal("1")).quantize(Decimal("0.0001"))
    max_dd, max_dd_date, recovery_date = calculate_mdd(equity_points)
    first_equity = equity_points[0].total_equity
    last_equity = equity_points[-1].total_equity
    total_return = Decimal("0")
    if first_equity > 0:
        total_return = (last_equity - first_equity) / first_equity
    annualized_return = None
    if days > 0 and first_equity > 0:
        years = Decimal(days) / Decimal("365")
        annualized_return = ((Decimal("1") + total_return) ** (Decimal("1") / years) - Decimal("1")).quantize(Decimal("0.0001"))
    volatility = calculate_volatility(equity_points, annualize=True)
    sharpe = calculate_sharpe_ratio(equity_points, risk_free_rate)
    net_cash_flow = sum(daily_cashflow.values())
    total_fees = Decimal("0")
    total_taxes = Decimal("0")
    total_slippage = Decimal("0")
    cost_drag_bps = Decimal("0")
    cash_flow_adjusted_return = twr_total
    return PerformanceMetrics(start_date=start_date, end_date=end_date, total_days=days, twr_total=twr_total.quantize(Decimal("0.0001")), twr_annualized=twr_annualized, max_drawdown=max_dd.quantize(Decimal("0.0001")), max_drawdown_date=max_dd_date, max_drawdown_recovery_date=recovery_date, total_return=total_return.quantize(Decimal("0.0001")), annualized_return=annualized_return, volatility=volatility, sharpe_ratio=sharpe, total_fees=total_fees, total_taxes=total_taxes, total_slippage=total_slippage, cost_drag_bps=cost_drag_bps, net_cash_flow=net_cash_flow, cash_flow_adjusted_return=cash_flow_adjusted_return.quantize(Decimal("0.0001")))

__all__ = ["PerformanceMetrics", "DailyEquityPoint", "calculate_twr", "calculate_mdd", "calculate_volatility", "calculate_sharpe_ratio", "compute_performance_metrics"]
