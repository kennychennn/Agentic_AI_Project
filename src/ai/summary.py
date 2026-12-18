"""組員三：重排後的變更摘要，分成給業務和給現場兩份草稿。

程式負責比對新舊班表、挑出重點、寫明細與提醒；模型只寫每份開頭的兩三句話。
模型寫的內容要通過 check_text 才採用：工單、機台、數字、時間必須來自班表，
結論與方向不能相反。沒通過或模型沒開時改用固定範本，摘要仍可使用。

班表只看得出改了什麼，看不出為什麼這樣排，所以摘要不解釋原因，也不說「最快」「保證」。

python3 -m src.ai.summary --event E02              用本機 Qwen 寫開頭
python3 -m src.ai.summary --event E02 --no-model   只用固定範本
"""
import argparse
import csv
from datetime import datetime, timedelta
import json
from pathlib import Path
import re

from src.ai.llm import ModelError, OllamaClient
from src.ai.messages import (
    ARCHIVE, BREAKDOWN, DELAY, EARLIER, EVENTS, REDUCE, RUSH, TIME, arabic, read_table,
)

CURING = Path(__file__).parents[2] / "outputs/curing"
LIMIT = 5          # 每份最多列幾張；A 級的延遲不受此限，一定會列
ADDED, TURNED_LATE, LATER, SOONER, RECOVERED, OTHER = (
    "新增", "轉為延遲", "延遲更久", "延遲縮短", "恢復準時", "其他調整")
STOCK = "備庫"      # 備庫工單沒有客戶
NOTE = "這是草稿，請生管確認後再發送。"


# ---------- 讀取 ----------

def load_events() -> dict:
    return {e["事件編號"]: e for e in read_table(ARCHIVE, EVENTS)}


def load_plan(prefix) -> dict:
    """讀取組員二輸出的一份班表，例如 outputs/curing/events_stable/E02。"""
    def rows(suffix):
        with open(f"{prefix}{suffix}.csv", encoding="utf-8-sig", newline="") as file:
            return list(csv.DictReader(file))
    batches = {}
    for row in rows(""):
        batches.setdefault(row["工單編號"], []).append(
            {k: row[k] for k in ("機台", "數量", "換線開始", "生產開始", "生產結束")})
    kpi = json.loads(Path(f"{prefix}_kpi.json").read_text(encoding="utf-8"))["KPI"]
    return {"工單": {r["工單編號"]: r for r in rows("_orders")}, "批次": batches, "KPI": kpi}


# ---------- 找出差異 ----------

def find_changes(before, after, event) -> dict:
    """比對事件前後的班表。event 的欄位同課程的 插單與異常事件.csv。"""
    now = event["發生時間"]
    soon = (datetime.strptime(now, TIME) + timedelta(hours=24)).strftime(TIME)
    orders = []
    for number, new in after["工單"].items():
        old = before["工單"].get(number)
        was, will = before["批次"].get(number, []), after["批次"].get(number, [])
        gone = [b for b in was if b not in will]
        fresh = sorted((b for b in will if b not in was), key=lambda b: b["生產開始"])
        target = number == event.get("工單編號")
        if not (gone or fresh or target or old is None):
            continue
        # 時間格式固定，可以直接比較字串。近期指未來 24 小時內要換線或生產的批次有變
        ahead = [b for b in gone + fresh if b["生產結束"] > now]
        first = min((b["換線開始"] or b["生產開始"] for b in ahead), default=None)
        near = first is not None and first < soon
        late, was_late = new["狀態"] != "準時", bool(old) and old["狀態"] != "準時"
        hours, was_hours = (float(r["延遲小時"]) if r and r["延遲小時"] else None for r in (new, old))
        # 還沒排完的工單沒有完工時間，比任何延遲都嚴重
        weight, was_weight = (float("inf") if h is None else h for h in (hours, was_hours))
        if old is None:
            kind = ADDED
        elif late and not was_late:
            kind = TURNED_LATE
        elif was_late and not late:
            kind = RECOVERED
        elif late and weight != was_weight:
            kind = LATER if weight > was_weight else SOONER
        else:
            kind = OTHER
        orders.append({
            "工單編號": number, "料號": new["料號"], "客戶類型": new["客戶類型"], "優先等級": new["優先等級"],
            "數量": int(new["工單數量"]), "已排數量": int(new["已排數量"]),
            "需求完工時間": new["需求完工時間"], "狀態": new["狀態"],
            "原完工時間": (old and old["排程完工時間"]) or None, "新完工時間": new["排程完工時間"] or None,
            "原延遲小時": was_hours, "延遲小時": hours, "變動": kind, "事件工單": target, "近期": near, "最早變動": first,
            "原機台": sorted({b["機台"] for b in was}), "新機台": sorted({b["機台"] for b in will}),
            "班表有變": bool(gone or fresh), "新批次": [b for b in fresh if b in ahead],
        })
    count = {k: sum(o["變動"] == k for o in orders)
             for k in (ADDED, TURNED_LATE, LATER, SOONER, RECOVERED)}
    count["既有工單異動"] = sum(o["班表有變"] and o["變動"] != ADDED for o in orders)
    count["近期"] = sum(o["近期"] for o in orders)
    return {"事件": describe(event), "事件類型": event["事件類型"], "張數": count, "工單": orders,
            "KPI": {k: [before["KPI"][k], after["KPI"][k]]
                    for k in ("準時工單數", "延遲總時數", "換模次數", "未排產條數")}}


def short(time):
    """2026-12-18 15:00 → 12/18 15:00"""
    return f"{int(time[5:7])}/{int(time[8:10])} {time[11:16]}"


def describe(event) -> str:
    kind, order = event["事件類型"], event.get("工單編號")
    due = event.get("需求完工時間") and short(event["需求完工時間"])
    if event.get("標題"):       # 對話中回報的自訂事件，一次可能有好幾件事
        return event["標題"]
    return {
        RUSH: lambda: f"新增急單 {order}（{event['客戶類型']}，{event['數量']} 條），交期 {due}",
        BREAKDOWN: lambda: f"{event['機台']} 故障停機，預計 {short(event['停機結束時間'])} 恢復",
        DELAY: lambda: f"物料 {event['到貨批號']} 延遲，預計 {short(event['新預計到貨時間'])} 到貨",
        EARLIER: lambda: f"{order} 交期提前到 {due}",
        REDUCE: lambda: f"{order} 減量為 {event['數量']} 條",
    }[kind]()


# ---------- 挑重點、寫明細 ----------

def attention(orders) -> list:
    """業務要留意的工單：事件本身的工單、新增的，以及變得更晚的。最嚴重的排前面。"""
    chosen = [o for o in orders if o["事件工單"] or o["變動"] in (ADDED, TURNED_LATE, LATER)]
    return sorted(chosen, key=lambda o: (
        not o["事件工單"], o["狀態"] == "準時", o["優先等級"], o["狀態"] != "未排完", -(o["延遲小時"] or 0)))


def upcoming(orders) -> list:
    """現場要留意的工單：未來 24 小時內有變的，最早開始的排前面。"""
    return sorted((o for o in orders if o["近期"]), key=lambda o: (
        not o["事件工單"], o["最早變動"]))


def sales_line(o) -> str:
    head = f"{o['工單編號']}（{o['客戶類型']}，{o['優先等級']} 級，{o['數量']} 條）"
    due = short(o["需求完工時間"])
    if o["狀態"] == "未排完":
        return f"{head}排不完：還有 {o['數量'] - o['已排數量']} 條排不進去，交期 {due}"
    finish = short(o["新完工時間"])
    if o["狀態"] == "準時":
        same = "，完工時間不變" if o["原完工時間"] == o["新完工時間"] else ""
        return f"{head}可準時：預計 {finish} 完工{same}，交期 {due}"
    text = f"{head}趕不上交期：預計 {finish} 完工，比交期 {due} 晚 {o['延遲小時']:g} 小時"
    if o["變動"] == LATER and o["原延遲小時"] is not None:
        text += f"（原本晚 {o['原延遲小時']:g} 小時）"
    elif o["變動"] == TURNED_LATE:
        text += f"（原定 {short(o['原完工時間'])} 完工）"
    return text


def floor_line(o) -> str:
    was, will = "、".join(o["原機台"]), "、".join(o["新機台"])
    move = f"排在 {will}" if not was or was == will else f"從 {was} 改到 {will}"
    steps = []
    for b in o["新批次"][:2]:
        setup = f"{short(b['換線開始'])} 開始換線，" if b["換線開始"] else ""
        steps.append(f"{b['機台']} {setup}{short(b['生產開始'])} 生產 {b['數量']} 條")
    more = f"；另有 {len(o['新批次']) - 2} 批" if len(o["新批次"]) > 2 else ""
    return f"{o['工單編號']}（{o['料號']}）{move}" + ("：" + "；".join(steps) + more if steps else "")


def overall(kpi) -> list:
    lines = []
    for key, label, unit in (("準時工單數", "準時工單", "張"), ("延遲總時數", "延遲總時數", "小時"),
                             ("換模次數", "換模次數", "次"), ("未排產條數", "未排產條數", "條")):
        old, new = kpi[key]
        gap = round(new - old, 1)
        if key == "未排產條數" and not old and not new:
            continue
        change = f"{'增加' if gap > 0 else '減少'} {abs(gap):g} {unit}" if gap else "不變"
        lines.append(f"{label} {old:g} → {new:g} {unit}（{change}）")
    return lines


# ---------- 核對模型寫的文字 ----------

TOKEN = re.compile(r"[A-Z0-9]+-[A-Z0-9]+-[A-Z0-9]+|[A-Z]+\d[A-Z0-9]*|\d+/\d+(?: \d+:\d+)?|\d+:\d+|\d+(?:\.\d+)?")
MOMENT = r"(\d+/\d+(?: \d+:\d+)?)"
OVERCLAIM = re.compile("最快|最早|最佳|最好|保證|一定|確保")
IS_LATE = re.compile("延遲|延誤|逾期|趕不上|來不及|(?<!提)晚")
IS_ON_TIME = re.compile("準時|如期|趕得上|來得及|準點|[按依][^，。]{0,3}交期|滿足|排得進")
NEGATIVE = re.compile("(?:無法|不能|未能|不會|沒有|不|無|未)(?:既有)?(?:工單)?[^，。]{0,2}$")


def says(pattern, text) -> bool:
    """文字是否主張某件事；「無法準時」不算主張準時。"""
    return any(not NEGATIVE.search(text[:m.start()]) for m in pattern.finditer(text))


def plain_numbers(text) -> str:
    """「三張」「1,480 條」都換成 3 張、1480 條，才能和計算結果比對。"""
    return re.sub("[零一二兩三四五六七八九十百]+(?= ?[張條台個種小天日點分週批次成倍])",
                  lambda m: arabic(m[0]), re.sub(r"(?<=\d),(?=\d{3})", "", text))


def check_text(text, facts, orders, data="", must_warn=False) -> list:
    """回傳模型文字的問題；空清單表示可以採用。orders、data 是給模型看的工單與資料。

    must_warn：有工單延遲時一定要提到（給業務的摘要）。
    """
    if not text.strip():
        return ["沒有內容"]
    text = plain_numbers(text)
    known = {o["工單編號"]: o for o in orders}
    count = facts["張數"]
    general = {*TOKEN.findall(facts["事件"]), *map(str, count.values()), str(len(orders)), "24",
               str(sum(o["狀態"] != "準時" for o in orders)),
               *re.findall(r"(\d+) 張", data)}
    presses = set(re.findall(r"C\d+", data))
    problems = [f"用了班表無法證明的說法：{m}" for m in OVERCLAIM.findall(text)]
    if must_warn and any(o["狀態"] != "準時" for o in orders) and not (says(IS_LATE, text) or "無法" in text):
        problems.append("沒提到有工單延遲")
    if any(o["狀態"] != "準時" and o["客戶類型"] != STOCK for o in orders) and re.search("(?:不需要?|無需|無須|不必|不用)[^，。]{0,3}(?:聯絡|通知)", text):
        problems.append("有工單延遲，卻說不需聯絡客戶")
    problems += [f"總數已包含點名的工單，不能說另有：{m}"
                 for m in re.findall(r"(?:另有|其餘|其他|還有) ?\d+ ?張(?:工單)?(?:轉為延遲|延遲更久)", text)]
    for number, detail in re.findall(r"(WO[A-Z0-9]+) ?（([^）]*)）", text):
        if number in known:
            problems += [f"{t} 不是 {number} 的資料" for t in TOKEN.findall(detail)
                         if t not in order_tokens(known[number])]
            problems += [f"{number} 不是{t}" for t in customers(detail) if t != known[number]["客戶類型"]]
    # 括號裡的逗號不斷句
    text = re.sub("（[^）]*）", lambda m: m[0].replace("，", "、"), text)
    subject = []
    # 逐個分句核對；沒有提到工單的分句，視為延續前一句的工單
    for clause in re.split("[，。；！？\n]", text):
        numbers = re.findall(r"WO[A-Z0-9]+", clause)
        problems += [f"沒有提供過的工單 {n}" for n in numbers if n not in known and n not in general]
        if numbers:
            subject = [known[n] for n in numbers if n in known]
        allowed = general | {t for o in subject for t in order_tokens(o)} | (set() if numbers else presses)
        problems += [f"{t} 不是這裡的計算結果" for t in TOKEN.findall(clause)
                     if t not in allowed and not t.startswith("WO")]
        for kind, words in ((TURNED_LATE, "轉為延遲"), (LATER, "更久"), (RECOVERED, "恢復準時")):
            problems += [f"{kind}的是 {count[kind]} 張，不是 {n} 張"
                         for n in re.findall(rf"(\d+) ?張[^\d，。、]*{words}", clause) if int(n) != count[kind]]
        named = [known[n] for n in numbers if n in known]
        for kind in customers(re.sub("（[^）]*）", "", clause)):
            # 有點名就每一張都要符合；沒點名時，至少要有一張是這種客戶
            if not (all if named else any)(o["客戶類型"] == kind for o in named or orders):
                problems.append(f"客戶類型不符：{clause}")
        if not subject:
            continue
        # 「既有工單有 11 張轉為延遲」說的是整體，不是前一句的工單
        overall_claim = re.search(r"既有工單中?有? ?\d+ ?張", clause) or (
            not numbers and re.search(r"\d ?張|既有工單|其他工單", clause))
        if not overall_claim and says(IS_LATE, clause) and all(o["狀態"] == "準時" for o in subject):
            problems.append(f"準時的工單被說成延遲：{clause}")
        if not overall_claim and says(IS_ON_TIME, clause) and all(o["狀態"] != "準時" for o in subject):
            problems.append(f"延遲的工單被說成準時：{clause}")
        for words, kind in (("減少|縮短", SOONER), ("增加|更久", LATER)):
            if not overall_claim and re.search(f"延遲[^，。]{{0,4}}(?:{words})", clause) \
                    and all(o["變動"] != kind for o in subject):
                problems.append(f"延遲的增減說反了：{clause}")
        for words, field in (("從|由|原在|原本在", "原機台"), ("改到|改至|改由|移到|移至|轉到|轉至|調到|調至|換到", "新機台")):
            moved = re.findall(rf"(?:{words}) ?(C\d+(?:[、和與及 ]+C\d+)*)", clause)
            for press in re.findall(r"C\d+", " ".join(moved)):
                if not any(press in o[field] for o in subject):
                    problems.append(f"{press} 不是{field}：{clause}")
        for field, pattern in (("需求完工時間", rf"交期(?:是|為|在|到)? ?{MOMENT}"),
                               ("需求完工時間", rf"{MOMENT} ?之?前(?:完工|完成|交)"),
                               ("新完工時間", rf"(?<!原定 )(?<!原定)(?<!原本 )(?<![\d/]){MOMENT} ?(?:才能?|可|會)?(?:完工|完成)")):
            for moment in re.findall(pattern, clause):
                if not any(o[field] and short(o[field]).startswith(moment) for o in subject):
                    problems.append(f"{moment} 不是{field}：{clause}")
    return list(dict.fromkeys(problems))


def customers(text) -> list:
    return re.findall("OE車廠|外銷|替換市場|備庫", text.replace("OE 車廠", "OE車廠"))


def order_tokens(o) -> set:
    """一張工單可以出現的代號、數字與時間；時間也允許只寫日期。"""
    tokens = {t for line in (sales_line(o), floor_line(o)) for t in TOKEN.findall(line)}
    tokens |= {o["料號"], *o["原機台"], *o["新機台"]}
    return tokens | {t.split()[0] for t in tokens if " " in t}


# ---------- 產生摘要 ----------

SCHEMA = {"type": "object", "properties": {"summary": {"type": "string"}},
          "required": ["summary"], "additionalProperties": False}
SYSTEM = """你是輪胎廠生管的助理。排程剛重排完，程式已經算好影響。請用繁體中文替{reader}寫摘要的開頭，兩到三句話，不超過 100 字：先說發生什麼事，再說最重要的影響，最後用自己的話轉達資料裡的「提醒」。

規則：
- 只能使用資料裡的工單、機台、數字與時間，照原樣抄寫；不要自己計算、換算或四捨五入。
- 工單較多時只點名最重要的一兩張，其他用資料裡的張數帶過。
- 不要解釋排程為什麼這樣安排，也不要說最快、保證、一定。
- 資料沒有提到的事不要寫。明細會另外列出，不必逐張重複。"""
READERS = {"業務": "業務", "現場": "硫化現場的班長"}


def opening(reader, facts, orders, lines, rest, fallback, reminder, client) -> dict:
    if client is None:
        return {"開頭": fallback, "來源": "固定範本", "未採用原因": []}
    data = "\n".join([f"事件：{facts['事件']}", fallback, "明細：", *(lines or ["（沒有）"]), rest, f"提醒：{reminder}"])
    try:
        reply = client.chat_json(SYSTEM.format(reader=READERS[reader]), data, SCHEMA)
        text = str(reply.get("summary") or "").strip()
        problems = check_text(text, facts, orders, data, must_warn=reader == "業務")
    except ModelError as error:
        problems = [f"模型無法使用：{error}"]
    if problems:
        return {"開頭": fallback, "來源": "固定範本", "未採用原因": problems}
    return {"開頭": text, "來源": "模型", "未採用原因": []}


def summarize(facts, client=None) -> dict:
    """產生摘要。facts 來自 find_changes；client 為 None 時不使用模型。"""
    count = facts["張數"]
    watch, near = attention(facts["工單"]), upcoming(facts["工單"])
    # A 級延遲一定列出，其餘依嚴重程度補到上限
    urgent = [o for o in watch if o["優先等級"] == "A" and o["狀態"] != "準時"]
    sales = [o for o in watch if o in urgent or o in watch[:LIMIT]]
    floor = near[:LIMIT]

    missed = [o for o in watch if o["變動"] == ADDED and o["狀態"] != "準時"]
    start = f"{facts['事件']}。"
    impact = "、".join(f"{count[k]} 張{k}" for k in (TURNED_LATE, LATER) if count[k])
    sales_text = (start + ("這張急單趕不上交期。" if missed else "")
                  + (f"既有工單有 {impact}。" if impact else "沒有既有工單因此延遲。")
                  + (f"另有 {count[RECOVERED]} 張{RECOVERED}。" if count[RECOVERED] else ""))
    floor_text = start + (f"未來 24 小時內有 {len(near)} 張工單的安排有變。" if near
                          else "未來 24 小時內的班表不變，照原班表生產。")
    # 該做什麼由程式決定，避免模型對延遲的工單說不需聯絡
    late = [o["工單編號"] for o in sales if o["狀態"] != "準時" and o["客戶類型"] != STOCK]
    stock = [o["工單編號"] for o in sales if o["狀態"] != "準時" and o["客戶類型"] == STOCK]
    granted = [o["工單編號"] for o in sales if o["事件工單"] and o["狀態"] == "準時"
               and facts["事件類型"] in (RUSH, EARLIER)]
    todo = [f"可以回覆 {n} 的客戶，目前排得進交期。" for n in granted]
    if late:
        todo.append(f"請先聯絡 {'、'.join(late)} 的客戶協調交期。")
    if stock:
        todo.append(f"{'、'.join(stock)} 是備庫工單，請確認庫存是否足夠。")
    sales_todo = "".join(todo) or "沒有工單因此延遲，不需聯絡客戶。"
    places = sorted({c for o in floor for c in o["原機台"] + o["新機台"]})
    floor_todo = f"請依新班表確認 {'、'.join(places)} 的安排。" if floor else "照原班表生產。"
    parts = {}
    for reader, chosen, total, line, text, rest, todo in (
            ("業務", sales, watch, sales_line, sales_text, "需要留意，請看完整清單。", sales_todo),
            ("現場", floor, near, floor_line, floor_text, "在 24 小時內有變，請看新班表。", floor_todo)):
        lines = [line(o) for o in chosen]
        hidden = len(total) - len(chosen)
        rest = f"另有 {hidden} 張{rest}" if hidden else ""
        parts[reader] = {**opening(reader, facts, chosen, lines, rest, text, todo, client),
                         "明細": lines, "其餘": rest, "提醒": todo}
    return {"事件": facts["事件"], "整體": overall(facts["KPI"]), **parts, "工單": facts["工單"], "備註": NOTE}


def render(summary) -> str:
    text = [f"【{summary['事件']}】", *summary["整體"]]
    for reader in READERS:
        part = summary[reader]
        text += ["", f"給{reader}（開頭：{part['來源']}）", part["開頭"], *(f"- {x}" for x in part["明細"])]
        text += [part["其餘"]] if part["其餘"] else []
        text.append(f"提醒：{part['提醒']}")
        text += [f"（未採用模型文字：{x}）" for x in part["未採用原因"]]
    return "\n".join([*text, "", summary["備註"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    events = load_events()
    parser.add_argument("--event", choices=events, required=True)
    parser.add_argument("--folder", type=Path, default=CURING / "events_stable", help="重排結果的資料夾")
    parser.add_argument("--no-model", action="store_true", help="不使用 Qwen，只用固定範本")
    args = parser.parse_args()
    names = list(events)
    position = names.index(args.event)
    selected = json.loads((CURING / "comparison.json").read_text(encoding="utf-8"))["selected"]
    before = args.folder / names[position - 1] if position else CURING / selected
    facts = find_changes(load_plan(before), load_plan(args.folder / args.event), events[args.event])
    print(render(summarize(facts, None if args.no_model else OllamaClient())))


if __name__ == "__main__":
    main()
