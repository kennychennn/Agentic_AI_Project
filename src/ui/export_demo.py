"""組員四：把組員二的班表和組員三的說明整理成網頁資料 docs/demo-data.js。

網頁是靜態的，不會執行 Python 或模型，所有數字都來自這支程式讀到的存檔。
Qwen 的原始回應錄在 model_replies.json，重播時仍會經過組員三的核對，
所以沒有安裝模型也能產生相同的檔案；找不到錄音的部分改用固定範本。

python3 -m src.ui.export_demo           重播錄下的回應（幾秒）
python3 -m src.ui.export_demo --model   缺少的回應改問本機 Qwen 並錄下來（第一次約十分鐘）

排程存檔或 src/ai 的提示詞有改動時，重跑並一起 commit 兩個檔案。
"""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path

from src.ai.llm import ModelError, OllamaClient
from src.ai.messages import ARCHIVE, BREAKDOWN, EVENTS, FIELDS, MESSAGES, TIME, load_catalog, parse_all, read_table
from src.ai.options import METRICS, STRATEGIES, compare, describe_options, load_options
from src.ai.summary import CURING, load_events, load_plan

OUTPUT = Path(__file__).parents[2] / "docs/demo-data.js"
REPLIES = Path(__file__).with_name("model_replies.json")
START = datetime(2026, 12, 14)
DAYS = 14
STATIC = {"vns": "搜尋排程", "greedy": "依交期排序", "manual": "人工排程"}
DEFAULT = "default"     # events_stable 的重排結果
# 有多方案試算的事件。組員二存了新的試算後加在這裡，畫面就會出現
OPTION_FOLDERS = {"E03": "strategies/E03_45_120"}


# ---------- 模型回應的錄製與重播 ----------

def key(system, user, schema) -> str:
    text = json.dumps([system, user, schema], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class Replay:
    """重播錄下的回應。給 client 時，沒錄過的才問模型；used 只留下這次用到的。"""
    def __init__(self, replies=None, client=None):
        if replies is None:
            replies = json.loads(REPLIES.read_text("utf-8")) if REPLIES.exists() else {}
        self.replies, self.client, self.used = replies, client, {}

    def chat_json(self, system, user, schema):
        name = key(system, user, schema)
        if name not in self.replies:
            if not self.client:
                raise ModelError("沒有錄到這次的回應，請加 --model 重新產生")
            self.replies[name] = self.client.chat_json(system, user, schema)
        self.used[name] = self.replies[name]
        return self.replies[name]


# ---------- 整理成網頁需要的格式 ----------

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


def static_metrics(plan) -> dict:
    """初始排程沒有事件前的班表，所以沒有「改動既有工單」。"""
    kpi = plan["KPI"]
    return {"準時工單": kpi["準時工單數"], "延遲總時數": kpi["延遲總時數"],
            "A 級未準時": sum(o["優先等級"] == "A" and o["狀態"] != "準時" for o in plan["工單"].values()),
            "改動既有工單": None, "換模次數": kpi["換模次數"], "未排產條數": kpi["未排產條數"]}


def build(client=None, with_messages=True) -> dict:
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
              "choices": [{"plan": s, "label": name, "metrics": static_metrics(plans[s])} for s, name in STATIC.items()]}]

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
                "target": option["事件工單"], "metrics": option["指標"],
                "changes": changed_orders(option["差異"]), "summary": drafts(text["摘要"])}
            if len(options) > 1:
                choice["tradeoff"] = {"text": text["說明"], "source": text["來源"]}
            choices.insert(0 if default else len(choices), choice)
        steps.append({"id": name, "title": options[0]["差異"]["事件"], "kind": event["事件類型"],
                      "time": minutes(event["發生時間"]), "note": event["說明"], "target": event["工單編號"] or None,
                      "base": base, "recommended": after, "choices": choices})
        base = after

    stops = [[r["機台"], minutes(r["開始時間"]), minutes(r["結束時間"]), r["說明"], "START"]
             for r in read_table(ARCHIVE, "04_人力與行事曆/機台保養計畫.csv") if r["機台"].startswith("C")]
    stops += [[e["機台"], minutes(e["發生時間"]), minutes(e["停機結束時間"]), "故障停機", name]
              for name, e in events.items() if e["事件類型"] == BREAKDOWN]
    return {
        "origin": START.strftime("%Y-%m-%d"), "days": DAYS,
        "machines": sorted({b[0] for p in packed.values() for b in p["batches"]}),
        "columns": {"orders": "工單、料號、等級、客戶、數量、已排、交期、狀態、延遲小時、完工",
                    "batches": "機台、工單、數量、換線開始、生產開始、生產結束"},
        "metrics": [[name, unit, bigger] for name, (unit, bigger, *_) in METRICS.items()],
        "stops": stops, "steps": steps, "plans": packed,
        "messages": read_messages(client, events) if with_messages else [],
    }


def read_messages(client, events) -> list:
    """課程的 18 則現場訊息與解析結果；step 是同一時間發生的事件。"""
    messages = read_table(ARCHIVE, MESSAGES)
    by_time = {e["發生時間"]: name for name, e in events.items()}
    found = {r["訊息編號"]: r for r in parse_all(messages, client, load_catalog())}
    rows = []
    for message in messages:
        result = found[message["訊息編號"]]
        event = result["事件"] or {}
        rows.append({
            "id": message["訊息編號"], "time": minutes(message["訊息時間"]), "sender": message["發送者"],
            "channel": message["管道"], "text": message["訊息內容"], "status": result["狀態"],
            "reason": result["理由"], "problems": result["問題"], "kind": event.get("事件類型"),
            "fields": [[f, event[f]] for f in FIELDS.get(event.get("事件類型"), ()) if event.get(f) is not None],
            "step": by_time.get(message["訊息時間"]) if event else None,
        })
    return rows


def to_script(data) -> str:
    """每份班表一行，排程有變時比較容易看出改到哪一份。"""
    parts = []
    for name, value in data.items():
        if name in ("plans", "steps", "messages"):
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


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", action="store_true", help="沒錄過的回應改問本機 Qwen，並更新 model_replies.json")
    args = parser.parse_args()
    replay = Replay(client=OllamaClient() if args.model else None)
    try:
        data = build(replay)
    except ModelError as error:
        raise SystemExit(f"訊息解析需要模型回應：{error}")
    finally:
        if args.model:
            # 中途失敗也先存檔，下次可以接著跑
            REPLIES.write_text(json.dumps(replay.replies, ensure_ascii=False, indent=1, sort_keys=True) + "\n", "utf-8")
    if args.model:
        REPLIES.write_text(json.dumps(replay.used, ensure_ascii=False, indent=1, sort_keys=True) + "\n", "utf-8")
    OUTPUT.write_text(to_script(data), "utf-8")
    parts = [p for s in data["steps"] for c in s["choices"] if "summary" in c
             for p in (c["summary"]["業務"], c["summary"]["現場"])]
    written = sum(p["來源"] == "模型" for p in parts)
    print(f"已寫入 {OUTPUT.name}（{OUTPUT.stat().st_size // 1024} KB）；摘要開頭有 {written}/{len(parts)} 份採用模型文字，其餘為固定範本")


if __name__ == "__main__":
    main()
