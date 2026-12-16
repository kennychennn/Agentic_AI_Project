"""組員三負責：把排程計算結果轉成自然語言，之後可替換成 LLM。"""
from src.contracts import ScheduleResult


def change(before: int, after: int) -> str:
    """說明增減方向；變差時要說增加，不能寫成「減少 -20 分鐘」。"""
    if before == after:
        return "不變"
    return f"{'減少' if after < before else '增加'} {abs(after - before)} 分鐘"


def explain(baseline: ScheduleResult, proposed: ScheduleResult) -> str:
    setup = change(baseline.setup_minutes, proposed.setup_minutes)
    late = change(baseline.total_tardiness_minutes, proposed.total_tardiness_minutes)
    return (
        f"建議採用「{proposed.method}」。相較於依交期排序，換線時間{setup}，"
        f"總延遲時間{late}。請確認交期與現場備料狀況後再採用。"
    )
