"""由存檔建立靜態儀表板。改編自 lance-ching 的 PR #8 e098cb8。
執行 python -m src.ui.export_demo。僅使用離線摘要及取捨文字。
"""
from datetime import datetime
import hashlib
import json
from pathlib import Path

from src.ui.strategy_view import build_strategy_view
from src.ai.llm import ModelError
from src.ai.messages import ARCHIVE, BREAKDOWN, TIME, read_table
from src.ai.options import STRATEGIES, compare, describe_options, load_options
from src.ai.summary import CURING, load_events, load_plan

OUTPUT = Path(__file__).parents[2] / "docs/demo-data.js"
REPLIES = Path(__file__).with_name("model_replies.json")
START = datetime(2026, 12, 14)
DAYS = 14
STATIC = {"vns": "VNS 搜尋", "greedy": "Greedy 交期", "manual": "人工排程"}
DEFAULT = "default"     # events_stable 的重排結果
# 有多方案試算的事件。組員二存了新的試算後加在這裡，畫面就會出現
OPTION_FOLDERS = {"E03": "strategies/E03_45_120"}


# ---------- 模型回應的錄製與重播 ----------

def key(system, user, schema) -> str:
    text = json.dumps([system, user, schema], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class Replay:
    """只重播必要的 AI 摘要，由原本的 AI 模組核對或回退範本。"""
    def __init__(self, replies=None):
        self.replies = json.loads(REPLIES.read_text("utf-8")) if replies is None else replies

    def chat_json(self, system, user, schema):
        name = key(system, user, schema)
        if name not in self.replies:
            raise ModelError("無預錄摘要")
        return self.replies[name]


def minutes(text) -> int:
    """從 2026-12-14 00:00 起算的分鐘數，畫甘特圖用。"""
    return int((datetime.strptime(text, TIME) - START).total_seconds() // 60)


def pack(source, plan) -> dict:
    """班表改成陣列以縮小檔案，欄位順序寫在 build 的 columns。"""
    return {
        "source": source, "kpi": plan["KPI"],
        "orders": [[o["工單編號"], o["料號"], o["優先等級"], o["客戶類型"], int(o["工單數量"]), int(o["已排數量"]),
                    minutes(o["需求完工時間"]), o["狀態"], float(o["延遲小時"]) if o["延遲小時"] else None,
                    minutes(o["排程完工時間"]) if o["排程完工時間"] else None] for o in plan["工單"].values()],
        "batches": [[b["機台"], number, int(b["數量"]), minutes(b["換線開始"]) if b["換線開始"] else None,
                     minutes(b["生產開始"]), minutes(b["生產結束"])]
                    for number, batches in plan["批次"].items() for b in batches],
    }


def changed_orders(facts) -> dict:
    return {o["工單編號"]: [o["變動"], o["班表有變"]] for o in facts["工單"]}


def drafts(summary) -> dict:
    """網頁用不到逐張工單的明細，班表裡已經有了。"""
    return {k: v for k, v in summary.items() if k != "工單"}


def build(client=None) -> dict:
    events = load_events()
    plans, packed = {}, {}

    def add(source, plan=None):
        plans[source] = plan or load_plan(CURING / source)
        packed[source] = pack(source, plans[source])
        return source

    for source in STATIC:
        add(source)
    selected = json.loads((CURING / "comparison.json").read_text("utf-8"))["selected"]
    steps = [{"id": "START", "title": "初始排程", "kind": "", "time": None,
              "note": f"{len(plans[selected]['工單'])} 張工單的兩週計畫，尚未發生任何事件。",
              "target": None, "base": "manual", "recommended": selected,
              "choices": [{"plan": s, "label": name} for s, name in STATIC.items()]}]

    base = selected
    for name, event in events.items():
        after = add(f"events_stable/{name}")
        # 指標與取捨都用組員三的 compare 算。預設重排要一起比，否則說明的「最低」會和畫面上的數字矛盾
        tried = load_options(CURING / OPTION_FOLDERS[name]) if name in OPTION_FOLDERS else {}
        options = compare(plans[base], {**tried, DEFAULT: plans[after]}, event)
        choices = []
        for option, text in zip(options, describe_options(options, client)["方案"]):
            default = DEFAULT in option["策略"]
            names = ["A 級優先，後續事件接續這一版"] if default else []
            choice = {
                "plan": after if default else add(f"{OPTION_FOLDERS[name]}/{option['策略'][0]}/schedule", option["班表"]),
                "label": "預設重排" if default else f"方案 {option['方案']}",
                "strategies": names + [STRATEGIES[s] for s in option["策略"] if s != DEFAULT],
                "target": option["事件工單"], "moved": option["指標"]["改動既有工單"],
                "changes": changed_orders(option["差異"]), "summary": drafts(text["摘要"])}
            if len(options) > 1:
                choice["tradeoff"] = {"text": text["說明"], "source": text["來源"]}
            choices.insert(0 if default else len(choices), choice)
        steps.append({"id": name, "title": options[0]["差異"]["事件"], "kind": event["事件類型"],
                      "time": minutes(event["發生時間"]), "note": event["說明"], "target": event["工單編號"] or None,
                      "base": base, "recommended": after, "choices": choices})
        base = after

    # 班表以完整 CSV 指紋共用。保留各自的來源，勿拿首頁 VNS 替代。
    enterprise = build_strategy_view()
    event_view = build_strategy_view("E03")
    shared = {}
    for model in (enterprise, event_view):
        for row in model["strategies"]:
            source = f"strategies/{model['experiment_id']}/{row['id']}/schedule"
            fingerprint = row["fingerprint"]
            if fingerprint not in shared:
                shared[fingerprint] = next((key for key in packed
                    if key.startswith(f"strategies/{model['experiment_id']}/")
                    and hashlib.sha256((CURING / f"{key}.csv").read_bytes()).hexdigest() == fingerprint), source)
            key = shared[fingerprint]
            if key not in packed:
                add(key)
            plan = packed[key]
            if plan["kpi"] != row["kpis"] or pack(source, load_plan(CURING/source))["orders"] != plan["orders"]:
                raise ValueError(f"{source} 明細或指標不一致")
            row["plan"] = key
            row["source"] = source
            plan["fingerprint"] = fingerprint

    stops = [[r["機台"], minutes(r["開始時間"]), minutes(r["結束時間"]), r["說明"], "START"]
             for r in read_table(ARCHIVE, "04_人力與行事曆/機台保養計畫.csv") if r["機台"].startswith("C")]
    stops += [[e["機台"], minutes(e["發生時間"]), minutes(e["停機結束時間"]), "故障停機", name]
              for name, e in events.items() if e["事件類型"] == BREAKDOWN]
    return {
        "origin": START.strftime("%Y-%m-%d"), "days": DAYS,
        "machines": sorted({b[0] for p in packed.values() for b in p["batches"]}),
        "columns": {"orders": "工單、料號、等級、客戶、數量、已排、交期、狀態、延遲小時、末批結束",
                    "batches": "機台、工單、數量、換線開始、生產開始、生產結束"},
        "enterprise": enterprise, "enterpriseE03": event_view,
        "stops": stops, "steps": steps, "plans": packed,
    }


def to_script(data) -> str:
    """每份班表一行，排程有變時比較容易看出改到哪一份。"""
    parts = []
    for name, value in data.items():
        if name in ("plans", "steps"):
            pairs = value.items() if isinstance(value, dict) else ((None, v) for v in value)
            rows = ",\n".join((json.dumps(k) + ":" if k else "") + dump(v) for k, v in pairs)
            text = f"{{\n{rows}\n}}" if isinstance(value, dict) else f"[\n{rows}\n]"
        else:
            text = dump(value)
        parts.append(f"{json.dumps(name)}:{text}")
    return ("// 由 python3 -m src.ui.export_demo 產生，請勿手改。全部是教學用模擬資料。\n"
            "window.M_FACTORY_DEMO = {\n" + ",\n".join(parts) + "\n};\n")


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


if __name__ == "__main__":
    OUTPUT.write_text(to_script(build(Replay())), encoding="utf-8")
