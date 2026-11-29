"""組員一負責：讀取和檢查模擬資料。"""
import json
from pathlib import Path
from src.contracts import Order


def to_minute(value: str) -> int:
    hour, minute = (int(part) for part in value.split(":"))
    return hour * 60 + minute


def load_scenario(path: Path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    orders = tuple(
        Order(
            order_id=row["order_id"],
            family=row["family"],
            duration_minutes=int(row["duration_minutes"]),
            due_minute=to_minute(row["due_time"]),
            material_ready_minute=to_minute(row["material_ready_time"]),
            urgent=bool(row.get("urgent", False)),
        )
        for row in raw["orders"]
    )
    if len({order.order_id for order in orders}) != len(orders):
        raise ValueError("工單編號不可重複")
    if any(order.duration_minutes <= 0 for order in orders):
        raise ValueError("生產時間必須大於 0")
    settings = {
        "shift_start_minute": to_minute(raw["shift_start"]),
        "shift_end_minute": to_minute(raw["shift_end"]),
        "initial_family": raw["initial_family"],
        "changeover_minutes": int(raw["changeover_minutes"]),
        "scenario_name": raw["scenario_name"],
    }
    return orders, settings
