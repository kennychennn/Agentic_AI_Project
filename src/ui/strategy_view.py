"""分別核對初始與事件存檔，沿用課程檢核器，不執行搜尋。"""
from hashlib import sha256
import json

from src.scheduling.curing.course import dataset
from src.scheduling.curing.preview import ARCHIVE, OUTPUT, recommend_previews
from src.scheduling.curing.stability import assignments, changes

RUN = OUTPUT / "strategies/static_42_360"
LABELS = {
    "vip_first": ("VIP 優先", "保障 A 級重要客戶交期", "A 級未準時張數 → 綜合分數"),
    "delivery_first": ("交期優先", "減少逾期與等待", "未準時張數 → 累計延遲"),
    "cost_first": ("成本優先", "減少換線與生產耗損", "換線分鐘 → 耗損 → 換模"),
    "stability_first": ("穩定優先", "降低現場改排負擔", "近期異動 → 既有異動"),
    "balanced": ("平衡策略", "兼顧交期與排程穩定", "綜合分數 → A 級未準時張數"),
}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def same_run(rows, event=None):
    if event not in (None, "E03"):
        return False
    seed, iterations = (45, 120) if event else (42, 360)
    return (len(rows) == len(LABELS) and {r["strategy"] for r in rows} == LABELS.keys()
            and all(r["event"] == event and r["seed"] == seed and r["iterations"] == iterations
                    and (event or r["method"] == "VNS") and r["requires_confirmation"] is True
                    for r in rows))


def verified_selection(rows, saved, event=None):
    if not saved or not same_run(rows, event):
        return {}
    result = recommend_previews(rows)
    return result["selected"] if result["status"] == "ok" and result == saved else {}


def build_strategy_view(event=None):
    run = RUN.parent / "E03_45_120" if event else RUN
    rows = read(run / "comparison.json")
    if not same_run(rows, event):
        raise ValueError("企業策略混入其他實驗或缺少候選班表")
    try:
        saved = read(run / "recommendations.json")
    except (FileNotFoundError, json.JSONDecodeError):
        saved = None
    choices = verified_selection(rows, saved, event)
    archive = sha256(ARCHIVE.read_bytes()).hexdigest()
    strategies = []
    with dataset(ARCHIVE) as (checker, manual):
        previous = checker.read_schedule(OUTPUT/"events_stable/E02.csv") if event else manual
        before = assignments(previous)
        baseline = sha256(json.dumps(before, sort_keys=True).encode()).hexdigest()
        data = checker.load_data(event_id=event)
        at = data["events"][-1]["t"] if event else None
        if event:
            prior = checker.load_data(event_id="E02")
            if checker.check(prior, [r.copy() for r in previous])[0]:
                raise ValueError("事件前班表未通過 E02 檢核")
        for key, (name, description, priority) in LABELS.items():
            folder = run / key
            preview = read(folder / "preview.json")
            report = read(folder / "schedule_kpi.json")
            path = folder / "schedule.csv"
            batches = checker.read_schedule(path)
            modified, added, imminent = changes(before, assignments(batches), at or 0)
            errors, kpi, orders = checker.check(data, batches, previous if event else None, at)
            vip = orders["優先等級"] == "A"
            counts = (len(modified), len(added), len(imminent))
            if (errors or report["違規"] or preview not in rows or preview["strategy"] != key
                    or preview["status"] != "ok" or preview["archive_sha256"] != archive
                    or preview["base_sha256"] != baseline or len(kpi) != 17
                    or not kpi == preview["kpi"] == report["KPI"]
                    or counts != (preview["modified_count"], preview["added_count"], preview["imminent_count"])
                    or preview["a_missed"] != int((vip & (orders["狀態"] != "準時")).sum())):
                raise ValueError(f"{key} 班表、基準或檢核結果不一致")
            strategies.append(dict(
                modified=modified, imminent=imminent, added=added,
                id=key, name=name, description=description, priority=priority,
                kpis=report["KPI"], modified_count=len(modified), imminent_count=len(imminent),
                fingerprint=sha256(path.read_bytes()).hexdigest(), dataset=archive,
                baseline=baseline, a_count=int(vip.sum()), validation_status="ok",
                recommendation=choices.get(key)))
    return dict(event_id=event, experiment_id=run.name, dataset=archive, baseline=baseline,
                strategies=strategies, recommendations=choices)
