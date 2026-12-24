"""Session-scoped business decisions. Only evaluate_business_constraints is a model tool.

Bind each DecisionSession to one trusted server session. Supervisor operations
simulate confirmation only. No authentication, file delivery, or persistence.
"""
from copy import deepcopy
from dataclasses import dataclass, field, replace
import json
import re
from secrets import token_hex
from threading import Lock

from src.ui.decision_engine import (
    Candidate, LIMITS, MINIMIZE, RATES, RUNS, analyze_sensitivity, decide,
    load_candidates, validate_adoption,
)
from src.ui.strategy_view import LABELS

TOOL = "evaluate_business_constraints"
PARENTS = {"START": "manual", "E03": "events_stable/E02"}
GOALS = {None: "僅比較", "change_min": "換線最短", "delay_h": "累計延遲最少",
         "modified": "既有工單調整最少", "overall_pct": "整體準時率最高", "a_pct": "A 級準時率最高"}
FIELDS = {"overall_pct": "整體準時率下限", "a_pct": "A 級準時率下限",
          "max_change_min": "換線分鐘上限", "max_delay_h": "延遲小時上限",
          "max_late": "延遲工單上限", "max_modified": "調整單數上限",
          "require_full": "完整排產", "require_urgent": "本次插入急單準時"}
MESSAGES = {"bad_input": "請檢查欄位、動作及數值格式。", "duplicate": "請勿重複指定欄位或條件。",
            "stale": "版本已變更，請重新確認。", "unsupported": "目前不支援此情境，未提供舊推薦。",
            "source_invalid": "候選來源無法驗證，請重新載入。", "confirmation_required": "目前無法確認此策略。"}
QUESTIONS = {"metric": "請指明要調整哪項限制及新數值。", "scenario": "請指定排程情境。",
             "objective": "請確認最佳化目標。", "value": "請提供明確的調整數值。", "event_time": "請確認事件時間。"}


class Invalid(ValueError):
    def __init__(self, code="bad_input"):
        self.code = code


def _require(ok, code="bad_input"):
    if not ok:
        raise Invalid(code)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "duplicate")
        result[key] = value
    return result


def _reject(value):
    raise Invalid()


def parse_request(raw: str | bytes) -> dict:
    """Use at the wire boundary before any ordinary JSON decoder loses duplicate keys."""
    _require(type(raw) in (str, bytes) and len(raw) <= 8192)
    try:
        value = json.loads(raw, object_pairs_hook=_unique, parse_constant=_reject, parse_float=_reject)
    except Invalid:
        raise
    except (ValueError, RecursionError):
        raise Invalid() from None
    _require(type(value) is dict)
    return value


def _revision(value, current):
    _require(type(value) is int and 0 <= value <= 2**53 - 1)
    _require(value == current, "stale")


def _limit(key, value):
    _require(type(key) is str and key in FIELDS)
    if key in ("require_full", "require_urgent"):
        _require(type(value) is bool)
    elif key in ("max_modified", "max_late"):
        _require(type(value) is int and 0 <= value <= 999999999)
    else:
        _require(type(value) is str and re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.[0-9]{1,6})?", value))
        if key in RATES:
            whole, _, tail = value.partition(".")
            _require(int(whole) < 100 or (int(whole) == 100 and not tail.strip("0")))


@dataclass(frozen=True)
class _State:
    session_id: str
    scenario: str
    revision: int = 0
    constraints: dict = field(default_factory=dict)
    objective: str | None = None
    focus: str | None = None
    pending: str | None = None
    deferred: str | None = None
    result: dict | None = None
    confirmation: tuple | None = None

    @property
    def parent_schedule(self):
        return PARENTS.get(self.scenario)

    def binding(self, key):
        candidate = next(c for c in self.result["candidates"] if c["strategy"] == key)
        return (self.session_id, self.scenario, self.parent_schedule, self.revision, key,
                tuple(sorted(self.constraints.items())), self.objective,
                self.result["source_revision"], self.result["source_fingerprint"], candidate["schedule_sha"])


def _prepare(state, action):
    """Build a private draft. A batch can change multiple disjoint fields."""
    actions = action if type(action) is list else [action]
    _require(1 <= len(actions) <= len(FIELDS) + 1)
    limits = state.constraints.copy()
    goal, focus = state.objective, state.focus
    touched = set()
    for item in actions:
        _require(type(item) is dict and type(item.get("op")) is str)
        op = item["op"]
        if op in ("evaluate", "sensitivity", "relax", "clarify"):
            _require(len(actions) == 1)
            if op == "clarify":
                _require(set(item) == {"op", "field"} and type(item["field"]) is str
                         and item["field"] in QUESTIONS)
                pending = item["field"] if item["field"] == "event_time" else state.pending or item["field"]
                deferred = state.pending if state.pending and pending != state.pending else state.deferred
                return replace(state, pending=pending, deferred=deferred, confirmation=None,
                               revision=state.revision+1), op
            if op == "sensitivity":
                _require(set(item) == {"op", "axis"} and item["axis"] in RATES)
            else:
                _require(set(item) == {"op"})
            return state, op
        if op == "objective":
            _require(set(item) == {"op", "value"} and item["value"] in (*MINIMIZE, *RATES, None))
            keys = {"objective"}
            goal = item["value"]
        elif op in ("patch", "replace"):
            _require(set(item) == {"op", "limits"} and type(item["limits"]) is dict)
            values = item["limits"]
            _require(op == "replace" or values)
            for k, v in values.items():
                _limit(k, v)
            keys = set(FIELDS) if op == "replace" else set(values)
            limits = values.copy() if op == "replace" else {**limits, **values}
            focus = next(iter(values)) if len(values) == 1 else None
        elif op == "drop":
            k = item.get("key")
            _require(set(item) == {"op", "key"} and type(k) is str and k in limits)
            keys = {k}
            del limits[k]
            focus = None
        elif op == "clear":
            _require(set(item) == {"op"})
            keys = set(FIELDS)
            limits, focus = {}, None
        else:
            raise Invalid()
        _require(not touched.intersection(keys), "duplicate")
        touched.update(keys)
    return replace(state, constraints=limits, objective=goal, focus=state.focus if state.pending else focus,
                   revision=state.revision+1, confirmation=None), "update"


def _source(scene: str) -> tuple[Candidate, ...]:
    """Only the trusted engine loader may supply rows. Fail closed before ranking."""
    try:
        rows = tuple(load_candidates(scene))
        if len(rows) != 5 or {c.strategy for c in rows} != set(LABELS):
            raise ValueError
        for c in rows:
            if (not isinstance(c, Candidate) or c.scenario != scene or c.run != RUNS[scene]
                    or c.revision != rows[0].revision or not re.fullmatch("[0-9a-f]{64}", c.revision)
                    or c.source != f"outputs/curing/strategies/{c.run}/{c.strategy}/schedule.csv"
                    or c.name != LABELS[c.strategy][0] or c.modified is None
                    or c.batches is None or c.raw_delay_min is None
                    or (scene == "E03" and c.urgent_on is None)):
                raise ValueError
        return rows
    except Exception as exc:
        raise Invalid("source_invalid") from exc


def _describe(r: dict) -> str:
    def names(keys):
        return "、".join(LABELS[k][0] for k in keys)

    conditions = "、".join(FIELDS[k] + (("開啟" if v else "關閉") if type(v) is bool
                          else str(v) + ("%" if k in RATES else "")) for k, v in sorted(r["constraints"].items()))
    lines = [f'{r["scenario_id"]}｜{conditions or "未設限制"}｜{GOALS[r["objective"]]}',
             f'合格 {r["feasible_count"]}/{r["total_candidates"]}。來源 {r["candidate_set_id"]}。']
    for c in r["candidates"]:
        reasons = []
        for reason in r["rejection_reasons"].get(c["strategy"], []):
            if reason.startswith("unknown:"):
                reasons.append(FIELDS[reason.split(":")[1]] + "資料不足")
            elif reason in FIELDS:
                reasons.append("未達" + FIELDS[reason] if reason not in LIMITS else "超過" + FIELDS[reason])
            else:
                reasons.append({"violations": "排程違規", "unfinished": "未排完"}.get(reason, "資料不足"))
        lines.append(f'{c["name"]}｜整體 {c["on"]}/{c["total"]}、A 級 {c["a_on"]}/{c["a_total"]}、'
                     f'換線 {c["change_min"]:,} 分、延遲 {c["delay_h"]} 小時、調整 {c["modified"]} 單。'
                     + ("、".join(reasons) or "合格"))
    winners = r["recommended_strategies"]
    if winners:
        lines.append("目前合格候選中" + ("並列" if len(winners)>1 else "") + "最佳為" + names(winners) + "。")
        for c in r["candidates"]:
            if c["strategy"] in winners:
                continue
            if c["strategy"] in r["feasible_candidates"]:
                lines.append(f'取捨參考｜{c["name"]}也合格，換線 {c["change_min"]:,} 分，'
                             f'延遲 {c["delay_h"]} 小時，請對照所選目標。')
                break
    elif r["decision_status"] == "no_feasible":
        lines[0] = f'{r["scenario_id"]}｜目前生效的條件｜{conditions or "未設限制"}｜{GOALS[r["objective"]]}'
        lines.insert(2, "目前無符合方案。系統不會自動放寬條件。")
        for key, v in r["relaxation_suggestions"].items():
            if "suggested_pct" in v:
                lines.append(f'放寬建議（尚未套用）｜可單獨將{FIELDS[key]}調至 {v["suggested_pct"]}%，'
                             f'{names(v["feasible_candidates"])}符合，最低換線 {v["min_change_min"]:,} 分。需另行確認。')
            else:
                lines.append(FIELDS[key]+"無可驗證的單項放寬建議。")
    elif r["decision_status"] == "incomplete":
        lines.append("資料不足，無法確認最佳方案。")
    else:
        lines.append("合格候選為" + names(r["feasible_candidates"]) + "。未指定目標，不另排名。")
    return "\n".join(lines)


class DecisionSession:
    """One instance per server session. Never reconstruct confirmation from client JSON."""

    def __init__(self, scenario: str = "START"):
        _require(type(scenario) is str and scenario in RUNS, "unsupported")
        self._state = _State(token_hex(16), scenario)
        self._lock = Lock()

    def _error(self, code):
        return dict(schema_version="B3", revision=self._state.revision, decision_status="error",
                    code=code, message=MESSAGES[code], adoption_eligible=False, download_eligible=False)

    def _view(self):
        s = self._state
        r = deepcopy(s.result or {})
        r.update(schema_version="B3", revision=s.revision, scenario_id=s.scenario,
                 parent_schedule=s.parent_schedule, focus=s.focus, pending=s.pending,
                 confirmed_strategy=s.confirmation[4] if s.confirmation else None,
                 adoption_eligible=bool(r.get("adoption_eligible") and not s.pending))
        if s.pending == "event_time":
            return dict(schema_version="B3", revision=s.revision, scenario_id=s.scenario,
                        pending=s.pending, constraints=s.constraints.copy(), objective=s.objective,
                        adoption_eligible=False, confirmed_strategy=None, decision_status="clarify",
                        recommended_strategies=[], message="請交由事件模組確認時間，尚待重排。")
        if s.pending:
            r.update(message=QUESTIONS[s.pending], decision_status="clarify", recommended_strategies=[])
        elif s.result:
            r["message"] = _describe(s.result)
        return r

    def _invalidate(self):
        s = self._state
        if s.result or s.confirmation:
            self._state = replace(s, result=None, confirmation=None, revision=s.revision+1)

    def _calculate(self, draft):
        rows = _source(draft.scenario)
        result = decide(rows, draft.constraints, draft.objective)
        _require(result["decision_status"] not in ("invalid_input", "version_mismatch")
                 and not result["unknown_candidates"], "source_invalid")
        return rows, result

    def _run(self, request):
        _require(set(request) == {"tool", "scenario", "expected_revision", "action"}
                 and request["tool"] == TOOL)
        s = self._state
        _revision(request["expected_revision"], s.revision)
        scene = request["scenario"]
        _require(type(scene) is str and scene in RUNS, "unsupported")
        _require(scene == s.scenario, "stale")
        draft, op = _prepare(s, request["action"])
        if op == "clarify":
            self._state = draft
            return self._view()
        rows, result = self._calculate(draft)
        if s.result and result["source_fingerprint"] != s.result["source_fingerprint"]:
            self._invalidate()
            raise Invalid("stale")
        self._state = replace(draft, result=result)
        reply = self._view()
        if op == "sensitivity" and not draft.pending:
            action = request["action"]
            axis = (action[0] if isinstance(action, list) else action)["axis"]
            reply["bands"] = analyze_sensitivity(rows, draft.constraints, axis, draft.objective)
        return reply

    def _guard(self, operation, *args):
        with self._lock:
            try:
                return operation(*args)
            except Invalid as exc:
                if exc.code == "source_invalid":
                    self._invalidate()
                return self._error(exc.code)

    def hold_event(self, expected_revision: int) -> dict:
        """Drop stale schedule displays while the event module has not re-planned."""
        def hold():
            s = self._state
            _revision(expected_revision, s.revision)
            self._state = replace(s, revision=s.revision+1, pending="event_time",
                                  deferred=s.deferred if s.pending == "event_time" else s.pending,
                                  confirmation=None, result=None)
            return self._view()
        return self._guard(hold)

    def context(self) -> dict:
        """Server snapshot for intent parsing. _run rechecks its revision under lock."""
        with self._lock:
            s = self._state
            return dict(scenario=s.scenario, revision=s.revision, focus=s.focus,
                        pending=s.pending, constraints=s.constraints.copy(), objective=s.objective)

    def resolve(self, field: str, action: dict, expected_revision: int) -> dict:
        """Explicit human answer. Event time belongs to the event handler, never the model."""
        def answer():
            s = self._state
            _revision(expected_revision, s.revision)
            _require(field == s.pending and type(action) is dict)
            if field == "objective":
                _require(action.get("op") == "objective" and action.get("value") is not None)
            else:
                _require(field in ("metric", "value") and action.get("op") == "patch"
                         and type(action.get("limits")) is dict and len(action["limits"]) == 1)
                key = next(iter(action["limits"]))
                _require(key in RATES and (field != "value" or s.focus is None or key == s.focus))
            self._run(dict(tool=TOOL, scenario=s.scenario, expected_revision=expected_revision,
                           action=deepcopy(action)))
            self._state = replace(self._state, pending=None)
            return self._view()
        return self._guard(answer)

    def dismiss_pending(self, expected_revision: int) -> dict:
        """Trusted explicit cancellation only. Never reinstate an old confirmation."""
        def dismiss():
            s = self._state
            _revision(expected_revision, s.revision)
            _require(s.pending is not None)
            self._state = replace(s, pending=s.deferred, deferred=None, revision=s.revision+1,
                                  confirmation=None, result=None)
            return self._run(dict(tool=TOOL, scenario=s.scenario, expected_revision=s.revision+1,
                                  action={"op":"evaluate"}))
        return self._guard(dismiss)

    def switch(self, scenario: str, expected_revision: int) -> dict:
        """Trusted navigation. Unsupported events suspend the old decision."""
        def change():
            s = self._state
            _revision(expected_revision, s.revision)
            _require(type(scenario) is str and re.fullmatch(r"[A-Z][A-Z0-9]{0,15}", scenario))
            draft = _State(s.session_id, scenario, s.revision+1)
            if scenario not in RUNS:
                self._state = draft
                raise Invalid("unsupported")
            _, result = self._calculate(draft)
            self._state = replace(draft, result=result)
            return self._view()
        return self._guard(change)

    def simulate_confirm(self, strategy: str, expected_revision: int) -> dict:
        def confirm():
            s = self._state
            _revision(expected_revision, s.revision)
            _require(type(strategy) is str and strategy in LABELS)
            _require(s.result and not s.pending, "confirmation_required")
            rows, fresh = self._calculate(s)
            check = validate_adoption(rows, s.result, strategy, s.constraints, s.objective)
            if not check["current_version"]:
                self._invalidate()
                raise Invalid("stale")
            _require(check["adoption_eligible"], "confirmation_required")
            draft = replace(s, revision=s.revision+1, result=fresh)
            self._state = replace(draft, confirmation=draft.binding(strategy))
            return self._view()
        return self._guard(confirm)

    def cancel(self, expected_revision: int) -> dict:
        def revoke():
            s = self._state
            _revision(expected_revision, s.revision)
            self._state = replace(s, confirmation=None, revision=s.revision+1)
            return self._view()
        return self._guard(revoke)

    def can_download(self, strategy: str, expected_revision: int) -> bool:
        """Simulation only. Re-read the source even when the local ticket matches."""
        with self._lock:
            s = self._state
            if (type(expected_revision) is not int or s.revision != expected_revision
                    or not s.confirmation or s.pending or type(strategy) is not str
                    or strategy not in LABELS or s.confirmation != s.binding(strategy)):
                return False
            try:
                rows, _ = self._calculate(s)
                check = validate_adoption(rows, s.result, strategy, s.constraints, s.objective,
                                          confirmed_strategy=strategy)
                if check["download_eligible"]:
                    return True
            except Invalid:
                pass
            self._invalidate()
            return False


def evaluate_business_constraints(session: DecisionSession, raw: str | bytes) -> dict:
    """The sole model-facing operation. Supply the original JSON, never an untrusted dict."""
    return session._guard(lambda: session._run(parse_request(raw)))
