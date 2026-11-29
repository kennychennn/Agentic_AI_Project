"""組員三負責：把排程計算結果轉成自然語言，之後可替換成 LLM。"""
from src.contracts import ScheduleResult


def explain(baseline: ScheduleResult, proposed: ScheduleResult) -> str:
    saved = baseline.setup_minutes - proposed.setup_minutes
    late_change = baseline.total_tardiness_minutes - proposed.total_tardiness_minutes
    return (
        f"建議採用「{proposed.method}」。相較於依交期排序，換線時間減少 {saved} 分鐘，"
        f"總延遲時間減少 {late_change} 分鐘。請確認交期與現場備料狀況後再採用。"
    )
