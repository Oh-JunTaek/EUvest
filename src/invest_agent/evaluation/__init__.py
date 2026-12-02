"""Evaluation package - 성과 평가 및 기준선 비교."""

from invest_agent.decision_eval import (
    DecisionEvaluation,
    EvaluationStatus,
    HorizonEvaluation,
    ModelEvaluationSummary,
    evaluate_decision,
    evaluate_decisions,
)
from invest_agent.evaluation.baselines import (
    BaselineResult,
    compute_all_baselines,
    compute_buy_and_hold,
    compute_periodic_buy,
)
from invest_agent.evaluation.metrics import (
    DailyEquityPoint,
    PerformanceMetrics,
    calculate_mdd,
    calculate_sharpe_ratio,
    calculate_twr,
    calculate_volatility,
    compute_performance_metrics,
)

__all__ = [
    # decision_eval.py
    "EvaluationStatus",
    "HorizonEvaluation",
    "DecisionEvaluation",
    "ModelEvaluationSummary",
    "evaluate_decision",
    "evaluate_decisions",
    # metrics.py
    "PerformanceMetrics",
    "DailyEquityPoint",
    "calculate_twr",
    "calculate_mdd",
    "calculate_volatility",
    "calculate_sharpe_ratio",
    "compute_performance_metrics",
    # baselines.py
    "BaselineResult",
    "compute_buy_and_hold",
    "compute_periodic_buy",
    "compute_all_baselines",
]
