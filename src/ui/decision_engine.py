"""Compare saved enterprise schedules only. Percent inputs are percentage points.

The caller owns the trusted snapshot and any supervisor confirmation. No persistence.
"""
import csv
import json
import math
import re
from dataclasses import asdict, dataclass
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from typing import Iterable

RUNS = {"START": "static_42_360", "E03": "E03_45_120"}
RATES = ("overall_pct", "a_pct")
LIMITS = {"max_change_min": "change_min", "max_delay_h": "delay_h",
          "max_late": "late", "max_modified": "modified"}
MINIMIZE = ("change_min", "delay_h", "modified")
Constraints = dict[str, int | float | str | bool]


@dataclass(frozen=True)
class Candidate:
    scenario: str
    run: str
    revision: str
    strategy: str
    name: str
    schedule_sha: str
    total: int
    on: int
    a_total: int
    a_on: int
    late: int
    unfinished: int
    missing_qty: int
    violations: int
    change_min: int
    delay_h: float
    modified: int | None = None
    urgent_on: bool | None = None
    raw_delay_min: int | None = None
    batches: int | None = None
    source: str = ""


def _digest(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _minutes(path: Path) -> int:
    with path.open(encoding="utf-8-sig") as stream:
        total = 0
        for row in csv.DictReader(stream):
            if row["狀態"] == "延遲":
                delta = (datetime.fromisoformat(row["排程完工時間"])
                         - datetime.fromisoformat(row["需求完工時間"]))
                total += int(delta.total_seconds() / 60)
        return total


def load_candidates(scenario: str) -> tuple[Candidate, ...]:
    """Read the two approved runs only. Fail closed on inconsistent saved files."""
    from src.ui.strategy_view import RUN, build_strategy_view, read

    if scenario not in RUNS:
        raise ValueError("unsupported scenario")
    run = RUNS[scenario]
    folder = RUN.parent / run
    view = build_strategy_view(None if scenario == "START" else scenario)
    result = []
    hashes = {}
    for item in view["strategies"]:
        key = item["id"]
        root = folder / key
        for file in ("schedule.csv", "preview.json", "schedule_orders.csv", "schedule_kpi.json"):
            hashes[key + "/" + file] = sha256((root / file).read_bytes()).hexdigest()
        preview = read(root / "preview.json")
        k = item["kpis"]
        orders = root / "schedule_orders.csv"
        with orders.open(encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
        vip = [r for r in rows if r["優先等級"] == "A"]
        rush = preview.get("event_order")
        a_on = item["a_count"] - preview["a_missed"]
        source = f"outputs/curing/strategies/{run}/{key}/schedule.csv"
        if (preview["source"] != source or item["fingerprint"] != hashes[key + "/schedule.csv"]
                or len(rows) != k["工單數"] or len(vip) != item["a_count"]
                or sum(r["狀態"] == "準時" for r in vip) != a_on
                or sum(r["狀態"] == "準時" for r in rows) != k["準時工單數"]
                or round(sum(float(r["延遲小時"]) for r in rows if r["狀態"] == "延遲"), 1)
                != k["延遲總時數"]
                or (rush and not any(r["工單編號"] == rush["工單編號"]
                                     and r["狀態"] == rush["狀態"] for r in rows))):
            raise ValueError("inconsistent source: " + key)
        result.append(dict(strategy=key, name=item["name"], schedule_sha=item["fingerprint"],
                           total=len(rows), on=k["準時工單數"], a_total=len(vip), a_on=a_on,
                           late=k["延遲工單數"], unfinished=k["未排完工單數"],
                           missing_qty=k["未排產條數"], violations=k["違規數"],
                           change_min=int(k["換線總分鐘"]), delay_h=k["延遲總時數"],
                           modified=item["modified_count"], raw_delay_min=_minutes(orders),
                           urgent_on=None if not rush else rush["狀態"] == "準時",
                           batches=k["批次數"], source=source))
    revision = _digest([run, view["dataset"], view["baseline"], hashes])
    return tuple(Candidate(scenario, run, revision, **fields) for fields in result)


def _number(value: object) -> Fraction:
    if type(value) not in (int, float, str) or not re.fullmatch(r"[0-9]{1,15}(?:\.[0-9]{1,15})?", str(value)):
        raise ValueError("expected nonnegative decimal")
    return Fraction(str(value))


def _parse(limits: Constraints, objective: str | None) -> dict:
    if not isinstance(limits, dict) or objective not in (*MINIMIZE, *RATES, None):
        raise ValueError("invalid request")
    parsed = {}
    for key, value in limits.items():
        if key in ("require_full", "require_urgent"):
            if type(value) is not bool:
                raise ValueError(key)
            parsed[key] = value
        elif key in RATES or key in LIMITS:
            n = _number(value)
            if (key in RATES and n > 100) or (key in ("max_late", "max_modified") and n.denominator != 1):
                raise ValueError(key)
            parsed[key] = n
        else:
            raise ValueError("unknown constraint")
    return parsed


def _issue(c: Candidate) -> str | None:
    counts = (c.total, c.on, c.a_total, c.a_on, c.late, c.unfinished,
              c.missing_qty, c.violations, c.change_min)
    if any(x is None for x in (*counts, c.delay_h, c.schedule_sha)):
        return "missing_data"
    if (any(type(x) is not int or x < 0 for x in (*counts, c.modified, c.batches, c.raw_delay_min)
            if x is not None)
            or type(c.delay_h) not in (float, int) or not math.isfinite(c.delay_h) or c.delay_h < 0
            or (c.urgent_on is not None and type(c.urgent_on) is not bool)
            or not isinstance(c.schedule_sha, str) or not re.fullmatch("[0-9a-f]{64}", c.schedule_sha)
            or c.total != c.on + c.late + c.unfinished or bool(c.unfinished) != bool(c.missing_qty)
            or c.a_on > min(c.on, c.a_total) or c.a_total - c.a_on > c.total - c.on):
        return "invalid_data"
    if not c.total:
        return "zero_total"
    return None


def _metric(c: Candidate, key: str) -> Fraction | None:
    if key in RATES:
        n, d = (c.on, c.total) if key == RATES[0] else (c.a_on, c.a_total)
        return Fraction(100*n, d) if d else None
    value = getattr(c, key)
    return None if value is None else Fraction(str(value))


def _evaluate(rows: tuple[Candidate, ...], limits: dict, objective: str | None) -> dict:
    feasible, rejected, unknown = [], [], []
    reasons, gaps, scores = {}, {}, {}
    for c in rows:
        key = c.strategy
        issue = _issue(c)
        if issue:
            unknown.append(key)
            reasons[key] = [issue]
            continue
        failures = ["violations"] if c.violations else []
        missing = []
        for field, value in limits.items():
            if field == "require_full":
                if value and c.missing_qty:
                    failures.append("unfinished")
                continue
            if field == "require_urgent":
                if value and c.urgent_on is not True:
                    (missing if c.urgent_on is None else failures).append(field)
                continue
            actual = _metric(c, LIMITS.get(field, field))
            if actual is None:
                missing.append(field)
                continue
            gap = value - actual if field in RATES else actual - value
            if gap > 0:
                failures.append(field)
                gaps.setdefault(key, {})[field] = str(gap)
        if failures:
            rejected.append(key)
        elif missing:
            unknown.append(key)
        else:
            feasible.append(key)
            if objective:
                scores[key] = _metric(c, objective)
        if failures or missing:
            reasons[key] = failures + ["unknown:" + f for f in missing]
    winners = []
    incomplete = bool(unknown) or None in scores.values()
    if scores and not incomplete:
        best = (min if objective in MINIMIZE else max)(scores.values())
        winners = [k for k, v in scores.items() if v == best]
    status = ("incomplete" if incomplete else "no_feasible" if not feasible else
              "comparison" if not objective else "tie" if len(winners) > 1 else "best")
    return dict(decision_status=status, feasible_count=len(feasible), feasible_candidates=feasible,
                rejected_candidates=rejected, unknown_candidates=unknown, rejection_reasons=reasons,
                constraint_gaps=gaps, recommended_strategies=winners,
                min_change_min=min((c.change_min for c in rows if c.strategy in feasible), default=None))


def _validate(rows: tuple[Candidate, ...]) -> None:
    from src.ui.strategy_view import LABELS

    if any(not isinstance(c, Candidate) or not isinstance(c.scenario, str) or not isinstance(c.strategy, str) or c.strategy not in LABELS
           or not isinstance(c.revision, str) or not c.revision for c in rows):
        raise ValueError("invalid candidate")
    if len({c.strategy for c in rows}) != len(rows):
        raise ValueError("duplicate strategy")
    if any((c.scenario, c.run, c.revision) != (rows[0].scenario, rows[0].run, rows[0].revision)
           or c.scenario not in RUNS or RUNS[c.scenario] != c.run for c in rows):
        raise ValueError("version mismatch")


def analyze_sensitivity(candidates: Iterable[Candidate], constraints: Constraints,
                        axis: str, objective: str | None = "change_min") -> list[dict]:
    """Exact inclusive bands on a 0.01 percentage point grid, other limits fixed."""
    rows = tuple(candidates)
    _validate(rows)
    limits = _parse(constraints, objective)
    if axis not in RATES:
        raise ValueError("invalid axis")
    cuts = {0, 10001}
    for c in rows:
        if not _issue(c) and (rate := _metric(c, axis)) is not None:
            cuts.add(int(rate * 100) + 1)
    bands = []
    previous = None
    points = sorted(cuts)
    for low, end in zip(points, points[1:]):
        state = _evaluate(rows, {**limits, axis: Fraction(low, 100)}, objective)
        cost = state["min_change_min"]
        extra = cost - previous if previous is not None and cost is not None else None
        bands.append(dict(start_bp=low, end_bp=end-1, extra_min=extra,
                          **{k: state[k] for k in ("decision_status", "feasible_count",
                             "feasible_candidates", "recommended_strategies", "min_change_min")}))
        previous = cost
    return bands


def _suggest(rows: tuple[Candidate, ...], limits: dict) -> dict:
    suggestions = {}
    for field in RATES:
        if field not in limits:
            continue
        fixed = {k: v for k, v in limits.items() if k != field}
        eligible = _evaluate(rows, fixed, field)["recommended_strategies"]
        if not eligible:
            suggestions[field] = {"status": "no_verified_alternative"}
            continue
        high = _metric(next(c for c in rows if c.strategy in eligible), field)
        safe = int(high * 100)
        trial = _evaluate(rows, {**fixed, field: Fraction(safe, 100)}, None)
        suggestions[field] = dict(status="confirmation_required", maximum_pct=str(high),
                                  suggested_pct=f"{safe//100}.{safe%100:02d}",
                                  reduction_pp=str(limits[field] - Fraction(safe, 100)),
                                  feasible_candidates=trial["feasible_candidates"],
                                  min_change_min=trial["min_change_min"],
                                  extra_vs_unconstrained_min=trial["min_change_min"] -
                                  _evaluate(rows, {}, None)["min_change_min"])
    return suggestions


def decide(candidates: Iterable[Candidate], constraints: Constraints,
           objective: str | None = None) -> dict:
    """Rank only the supplied candidates. Errors never grant eligibility."""
    rows = tuple(candidates)
    result = dict(schema_version="1.0", total_candidates=len(rows), warnings=[],
                  sensitivity={}, relaxation_suggestions={}, adoption_eligible=False,
                  **_evaluate((), {}, None))
    try:
        _validate(rows)
        limits = _parse(constraints, objective)
        if not rows:
            raise ValueError("empty candidate set")
        fingerprint = _digest([asdict(c) for c in rows])
    except (ValueError, TypeError, OverflowError) as exc:
        result.update(decision_status="version_mismatch" if str(exc) == "version mismatch"
                      else "invalid_input", warnings=[str(exc)])
        return result
    state = _evaluate(rows, limits, objective)
    groups = {}
    for c in rows:
        if not _issue(c):
            groups.setdefault(c.schedule_sha, []).append(c.strategy)
    result.update(state, scenario_id=rows[0].scenario, candidate_set_id=rows[0].run,
                  source_revision=rows[0].revision, source_fingerprint=fingerprint,
                  constraints=constraints.copy(), objective=objective,
                  candidates=[asdict(c) for c in rows],
                  identical_schedules=[g for g in groups.values() if len(g) > 1],
                  adoption_eligible=bool(state["feasible_count"]) and state["decision_status"] != "incomplete",
                  sensitivity={a: analyze_sensitivity(rows, constraints, a, objective) for a in RATES})
    if state["decision_status"] == "no_feasible":
        result["relaxation_suggestions"] = _suggest(rows, limits)
    if state["decision_status"] == "incomplete":
        result["warnings"].append("unverified ranking")
    return result


def validate_adoption(current: Iterable[Candidate], prior: dict, strategy: str,
                      constraints: Constraints, objective: str | None = None, *,
                      confirmed_strategy: str | None = None) -> dict:
    """Recompute from trusted current rows. Confirmation must come from the supervisor session."""
    fresh = decide(current, constraints, objective)
    fields = ("schema_version", "scenario_id", "candidate_set_id", "source_revision",
              "source_fingerprint", "constraints", "objective", "candidates")
    try:
        same = (isinstance(prior, dict) and all(k in fresh and k in prior for k in fields)
                and _digest([fresh[k] for k in fields]) == _digest([prior[k] for k in fields]))
    except (ValueError, TypeError):
        same = False
    meets = strategy in fresh["feasible_candidates"]
    eligible = same and meets and fresh["decision_status"] != "incomplete"
    return dict(current_version=same, feasible=meets,
                optimal=strategy in fresh["recommended_strategies"],
                adoption_eligible=eligible, supervisor_confirmed=eligible and confirmed_strategy == strategy,
                download_eligible=eligible and confirmed_strategy == strategy)
