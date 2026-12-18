"""組員三：替 Agent 準備方案。已經算好的直接讀存檔，沒有的就呼叫排程引擎即時計算。

排程、檢核與指標都沿用組員二的程式和課程檢核器，這裡只負責串接，不改規則。
每個情境是「一串事件＋事件前的班表」。課程事件 E01～E10 接續 events_stable 的示範班表；
使用者現場回報的事件接續他剛採用的班表。
"""
from contextlib import contextmanager
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
import time

from src.ai.messages import ARCHIVE, EVENTS, RUSH, TIME
from src.ai.summary import CURING, describe, load_events

START = "START"
MANUAL = "manual"
SAVED = {START: CURING / "strategies/static_42_360", "E03": CURING / "strategies/E03_45_120"}
COLUMNS = ("事件編號", "發生時間", "事件類型", "說明", "工單編號", "客戶類型", "料號", "數量", "需求完工時間",
           "機台", "停機結束時間", "到貨批號", "新預計到貨時間")
ITERATIONS = 120


class PlanError(RuntimeError):
    """排程引擎找不到可行的班表，需要人工處理。"""


@dataclass(frozen=True)
class Scenario:
    id: str
    events: tuple       # 到目前為止的事件，最後一個是正在處理的
    base: Path          # 事件前的班表（不含副檔名）；初始情境則是人工班表
    origin: str         # 說明班表起點，給畫面顯示

    @property
    def event(self):
        return self.events[-1] if self.events else None

    @property
    def title(self):
        return describe(self.event) if self.event else "初始排程：230 張工單的兩週計畫"

    @property
    def now(self):
        """現場回報新事件時的模擬時間：目前事件的一小時後。"""
        at = datetime.strptime(self.event["發生時間"], TIME) if self.event else datetime(2026, 12, 14, 11)
        return (at + timedelta(hours=1)).strftime(TIME)


def course_scenarios() -> dict:
    events = load_events()
    found = {START: Scenario(START, (), CURING / "manual", "老師提供的人工班表")}
    base, origin = CURING / "vns", "初始的 VNS 班表"
    for i, name in enumerate(events):
        found[name] = Scenario(name, tuple(events.values())[:i + 1], base, origin)
        base, origin = CURING / "events_stable" / name, f"{name} 預設重排後的班表"
    return found


def strategy_names(scenario) -> dict:
    """策略名稱和現有網頁一致；急單算 A 級，所以處理急單時把 VIP 優先說成急單優先。"""
    rush = scenario.event and scenario.event["事件類型"] == RUSH
    return {"vip_first": "急單優先" if rush else "VIP 優先", "delivery_first": "交期優先",
            "cost_first": "成本優先", "stability_first": "穩定優先", "balanced": "平衡策略"}


class Planner:
    """work 是存放即時結果的資料夾，不會寫進 outputs/。"""

    def __init__(self, work, iterations=ITERATIONS):
        self.work, self.iterations = Path(work), iterations
        self.impacts = {}       # 自訂事件造成的限制變化，情境代號 -> 引擎回傳的清單

    def get(self, scenario, kind):
        """kind 是策略代號或 MANUAL。回傳 (班表位置, 即時計算的秒數；讀存檔時為 None)。"""
        if scenario.id == START and kind == MANUAL:
            return scenario.base, None
        saved = SAVED.get(scenario.id)
        if saved and kind != MANUAL:
            return saved / kind / "schedule", None
        path = self.work / f"{scenario.id}_{kind}"
        if path.with_suffix(".csv").exists():
            return path, None
        began = time.monotonic()
        self._compute(scenario, kind, path)
        return path, time.monotonic() - began

    def ready(self, scenario, kind) -> bool:
        """不用等待就能取得嗎。"""
        return (scenario.id in SAVED and kind != MANUAL or scenario.id == START
                or (self.work / f"{scenario.id}_{kind}.csv").exists())

    @contextmanager
    def _problem(self, scenario):
        # 需要 pandas，用到時才載入，沒安裝時仍可讀存檔
        from src.scheduling.curing.course import dataset
        from src.scheduling.curing.decoder import Problem
        from src.scheduling.curing.events import freeze
        course = [e for e in scenario.events if "batch" not in e]
        with dataset(ARCHIVE) as (checker, _):
            # 只改解壓到暫存資料夾的事件表，原始壓縮檔不變
            with (Path(checker.ROOT) / EVENTS).open("w", encoding="utf-8-sig", newline="") as file:
                writer = csv.DictWriter(file, COLUMNS)
                writer.writeheader()
                writer.writerows({k: cell(e.get(k)) for k in COLUMNS} for e in course)
            data = checker.load_data(event_id=course[-1]["事件編號"] if course else None)
            previous = checker.read_schedule(f"{scenario.base}.csv")
            try:
                event, failures, targets = self._apply(checker, data, scenario)
                frozen = freeze(data, previous, event)
                for failure in failures:
                    frozen = freeze(data, frozen, failure)
                self._check_started(checker, data, previous, frozen, targets, event["t"])
            except ValueError as error:
                raise PlanError(str(error)) from error
            yield checker, data, event, previous, Problem(checker, data, frozen, event["t"])

    def _apply(self, checker, data, scenario):
        """依發生順序套用自訂事件，回傳 (正在處理的事件, 這次的故障, 這次指定的工單)。

        引擎的 preview_custom_schedule 每次都從固定班表試算；這裡改用它的 apply_batch 逐批累加，
        才能接在使用者剛採用的班表後面。
        """
        from src.scheduling.curing.incidents import apply_batch
        course = {e["id"]: e for e in data["events"]}
        current, failures, targets = None, [], []
        for e in scenario.events:
            if "batch" not in e:
                current, failures, targets = course[e["事件編號"]], [], []
                continue
            # apply_batch 不接受比自己晚的事件；後面才發生的急單先拿開，套用完再放回去
            at = checker.tm(e["batch"]["at"])
            later = [x for x in data["events"] if x["t"] > at]
            data["events"] = [x for x in data["events"] if x["t"] <= at]
            current, impacts, failures, targets = apply_batch(checker, data, e["batch"])
            data["events"] += later
            if e is scenario.event:
                self.impacts[scenario.id] = impacts
        return current, failures, targets

    @staticmethod
    def _check_started(checker, data, previous, frozen, targets, at):
        """已經開工的批次不能改，檢查新條件是否和它們衝突。和引擎的試算做法相同。"""
        for order in targets:
            booked = sum(r["qty"] for r in frozen if r["order"] == order)
            if booked > data["orders"][order]["qty"]:
                raise ValueError(f"{order} 已經生產或開工 {booked} 條，無法減到更少")
        if targets or frozen:
            problems = checker.check(data, [dict(r) for r in frozen], previous, at)[0]
            if problems:
                raise ValueError("和已經開工的批次衝突：" + problems[0]["說明"])

    def _compute(self, scenario, kind, path):
        from src.scheduling.curing.course import export
        with self._problem(scenario) as (checker, data, event, previous, problem):
            candidates = (self._by_due_date(problem) if kind == MANUAL
                          else self._by_strategy(checker, problem, previous, event, kind))
            for rows in candidates:
                numbered = [dict(row, line=i) for i, row in enumerate(rows, 2)]
                if not checker.check(data, numbered, previous, event["t"])[0]:
                    break
            else:
                raise PlanError("找不到通過檢核的班表")
            try:
                # export 會重讀寫出的 CSV 再檢核一次
                export(checker, data, rows, path.parent, path.name, previous, event["t"], quiet=True)
            except ValueError as error:
                path.with_suffix(".csv").unlink(missing_ok=True)    # 否則下次會被當成可用的結果
                raise PlanError(str(error)) from error

    def _by_strategy(self, checker, problem, previous, event, strategy):
        from src.scheduling.curing.events import event_candidates
        from src.scheduling.curing.search import solve
        from src.scheduling.curing.stability import objective_for
        evaluate = objective_for(problem, previous, strategy)
        _, best, _ = solve(problem, self.iterations, 42, objective=evaluate)
        found = event_candidates(checker, problem, previous, event, best.rows)
        return (rows for _, rows in sorted(found, key=lambda pair: evaluate(pair[1])))

    @staticmethod
    def _by_due_date(problem):
        """模擬人工做法。課程資料說明人工是「依交期先後」排，這裡從同一個時間點依交期重排。"""
        from src.scheduling.curing.decoder import Decoder
        order = sorted(problem.pending, key=lambda o: (problem.orders[o]["due"], o))
        for limit in (80, 160, 300):
            yield Decoder(problem).decode(order, 0, limit)


def cell(value):
    return "" if value is None else f"{value:g}" if isinstance(value, float) else value
