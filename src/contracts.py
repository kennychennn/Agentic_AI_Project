"""跨組共用的資料格式。修改前先和其他組員確認。"""
from dataclasses import dataclass

@dataclass(frozen=True)
class Order:
    order_id: str
    family: str
    duration_minutes: int
    due_minute: int
    material_ready_minute: int
    urgent: bool = False

@dataclass(frozen=True)
class ScheduledOrder:
    order_id: str
    family: str
    start_minute: int
    finish_minute: int
    due_minute: int
    tardiness_minutes: int
    setup_before_minutes: int

@dataclass(frozen=True)
class ScheduleResult:
    method: str
    items: tuple[ScheduledOrder, ...]
    total_tardiness_minutes: int
    setup_count: int
    setup_minutes: int
    feasible: bool
