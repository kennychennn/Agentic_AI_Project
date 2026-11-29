"""組員四負責：呈現排程、比較結果與互動流程。"""
from datetime import timedelta
from src.contracts import ScheduleResult


def format_time(value: int) -> str:
    return f"{value // 60:02d}:{value % 60:02d}"


def show_schedule(result: ScheduleResult):
    print(f"\n【{result.method}】")
    print("工單 | 規格 | 開始 | 完成 | 交期 | 延遲")
    for item in result.items:
        print(f"{item.order_id:>2}   | {item.family}    | {format_time(item.start_minute)} "
              f"| {format_time(item.finish_minute)} | {format_time(item.due_minute)} "
              f"| {item.tardiness_minutes} 分")
    print(f"換線 {result.setup_count} 次，共 {result.setup_minutes} 分鐘；"
          f"總延遲 {result.total_tardiness_minutes} 分鐘；"
          f"班別內可完成：{'是' if result.feasible else '否'}")
