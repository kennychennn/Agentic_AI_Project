"""組員三：同一個事件有多個重排方案時，並排比較並說明取捨，每個方案各附一份變更摘要。

優點與代價一律由程式比較實際數字得出，不看策略名稱：排程是啟發式搜尋，
「最多工單準時」這個策略不保證算出來的準時工單真的最多。
模型只把取捨寫成一段話，通過 check_comparison 才採用；不可以替使用者選方案。

python3 -m src.ai.options --no-model        E03 的五種策略，只用固定範本
python3 -m src.ai.options                   用本機 Qwen 寫說明，約需一分鐘

其他事件要先用組員二的程式試算，再用 --folder 指定輸出資料夾，例如：
python3 -m src.scheduling.curing.preview --strategy all --event E04 \\
    --base outputs/curing/events_stable/E03.csv --seed 46 --iterations 120 --run E04_demo
python3 -m src.ai.options --event E04 --folder outputs/curing/strategies/E04_demo
"""
import argparse
from pathlib import Path
import re

from src.ai.llm import ModelError, OllamaClient
from src.ai.summary import (
    CURING, IS_LATE, IS_ON_TIME, NOTE, OVERCLAIM, TOKEN, find_changes, load_events, load_plan,
    plain_numbers, render, says, summarize,
)

STRATEGIES = {"vip_first": "優先保 A 級交期", "balanced": "交期和改單折衷", "delivery_first": "最多工單準時",
              "cost_first": "減少換線及耗損", "stability_first": "盡量不動明天的班"}
# 指標：單位、越大越好嗎、說到最大與最小時的用詞
METRICS = {"準時工單": ("張", True, "最多", "最少"), "A 級未準時": ("張", False, "最多", "最少"),
           "延遲總時數": ("小時", False, "最高", "最低"), "改動既有工單": ("張", False, "最多", "最少"),
           "換模次數": ("次", False, "最多", "最少"), "未排產條數": ("條", False, "最多", "最少")}


def load_options(folder) -> dict:
    """讀取組員二策略試算的資料夾，每個策略一個子資料夾。"""
    found = {name: load_plan(Path(folder) / name / "schedule") for name in STRATEGIES
             if (Path(folder) / name / "schedule.csv").exists()}
    if not found:
        raise FileNotFoundError(f"{folder} 沒有策略試算結果")
    return found


def compare(before, plans, event) -> list:
    """plans 是 {策略代號: 班表}。班表完全相同的策略合併成一個方案。"""
    options = []
    for name, plan in plans.items():
        same = next((o for o in options if o["班表"]["批次"] == plan["批次"]), None)
        if same:
            same["策略"].append(name)
            continue
        facts = find_changes(before, plan, event)
        target = next((o for o in facts["工單"] if o["事件工單"]), None)
        kpi = plan["KPI"]
        options.append({
            "方案": "ABCDEFGH"[len(options)], "策略": [name], "班表": plan, "差異": facts,
            "事件工單": target and target["工單編號"] + " " + (
                "準時" if target["狀態"] == "準時" else
                f"有 {target['數量'] - target['已排數量']} 條排不進去" if target["狀態"] == "未排完" else
                f"晚 {target['延遲小時']:g} 小時"),
            "指標": {"準時工單": kpi["準時工單數"], "延遲總時數": kpi["延遲總時數"],
                   "A 級未準時": sum(o["優先等級"] == "A" and o["狀態"] != "準時" for o in plan["工單"].values()),
                   "改動既有工單": facts["張數"]["既有工單異動"], "換模次數": kpi["換模次數"],
                   "未排產條數": kpi["未排產條數"]}})
    for option in options:
        pros, cons = [], []
        if option["事件工單"]:
            (pros if option["事件工單"].endswith("準時") else cons).append(option["事件工單"])
        for key, (unit, more_is_better, most, least) in METRICS.items():
            values, value = [o["指標"][key] for o in options], option["指標"][key]
            if min(values) == max(values):
                continue
            for edge, word, good in ((max(values), most, more_is_better), (min(values), least, not more_is_better)):
                if value == edge:
                    (pros if good else cons).append(f"{key}{word}（{value:g} {unit}）")
        option.update(優點=pros, 代價=cons)
    return options


# ---------- 核對模型寫的比較 ----------

KEYWORDS = (("A 級未準時", "A ?級"), ("延遲總時數", "延遲"), ("換模次數", "換模"), ("改動既有工單", "改動|異動|變動|調整|更動"),
            ("未排產條數", "未排"), ("準時工單", "準時"))


def check_comparison(text, options) -> list:
    """回傳問題清單；空清單表示可以採用。"""
    if not text.strip():
        return ["沒有內容"]
    text = plain_numbers(text)
    known = {o["方案"]: o for o in options}
    general = {*TOKEN.findall(options[0]["差異"]["事件"]), str(len(options))}
    problems = [f"用了不該用的說法：{m}" for m in OVERCLAIM.findall(text)]
    problems += [f"不可以替使用者決定：{m}" for m in re.findall("建議(?:採用|選擇|使用)|推薦|應(?:該)?(?:採用|選擇)", text)]
    if re.search("比 ?方案|[優高低多少]於 ?方案", text):
        problems.append("方案之間的大小比較由程式負責")
    problems += [f"沒說和誰比較：{m}" for m in re.findall("(?:工單|未準時|時數|次數)(?:數量)?(?:減少|增加|上升|升高|下降|降低)", text)]
    subject = []
    for clause in re.split("[，。；！？\n]", text):
        named = re.findall(r"方案 ?([A-Z])", clause)
        named += [x for group in re.findall(r"方案 ?[A-Z]((?:[、和與及 ]+[A-Z](?![A-Za-z0-9 ]*級))+)", clause)
                  for x in re.findall("[A-Z]", group)]
        problems += [f"沒有方案 {n}" for n in named if n not in known]
        subject = [known[n] for n in named if n in known] or subject
        allowed = general | {t for o in subject for t in option_tokens(o)}
        problems += [f"{t} 不是這個方案的計算結果" for t in TOKEN.findall(clause) if t not in allowed]
        if not subject:
            continue
        on_time = [bool(o["事件工單"]) and o["事件工單"].endswith("準時") for o in subject]
        numbers = {o["事件工單"].split()[0] for o in subject if o["事件工單"]}
        # 「準時工單最多、延遲總時數最低且…」是好幾件事，每一項分開核對
        for item in re.split("[、且與及並和]|以及|同時", clause):
            about_event = "急單" in item or any(n in item for n in numbers)
            if about_event and says(IS_LATE, item) and all(on_time):
                problems.append(f"準時的工單被說成延遲：{item}")
            if about_event and says(IS_ON_TIME, item) and not any(on_time):
                problems.append(f"延遲的工單被說成準時：{item}")
            for word in re.findall("最([多少高低])", item):
                key = next((k for k, pattern in KEYWORDS if re.search(pattern, item)), None)
                edge = max if word in "多高" else min
                if key is None or any(o["指標"][key] != edge(x["指標"][key] for x in options) for o in subject):
                    problems.append(f"不是最{word}：{item}")
    return list(dict.fromkeys(problems))


def option_tokens(option) -> set:
    text = " ".join([*option["優點"], *option["代價"], *(f"{v:g}" for v in option["指標"].values())])
    return set(TOKEN.findall(text))


# ---------- 產生說明 ----------

SYSTEM = """你是輪胎廠生管的助理。同一個事件有幾個重排方案，程式已經比較好每個方案的優點與代價。請用繁體中文替每個方案寫一句完整的話給生管看：先說最大的好處，再說最大的代價。例如：「讓急單準時，但換模次數最多。」

規則：
- 只能使用該方案自己的資料，工單與數字照原樣抄寫，不要自己計算。
- 不要提到其他方案，也不要寫標題或方案代號。
- 資料寫到某張工單晚幾小時，一定要照實寫出來。
- 只有資料寫「最多」「最少」「最高」「最低」時才能這樣說；不要寫指標「增加」「減少」「上升」「降低」，因為沒有說明和誰比。
- 排程只是預估，用「讓」或「可」，不要用「確保」「保證」「最佳」。
- 不要推薦或建議採用任何方案，由生管決定。"""


def fallback(option) -> str:
    return (f"優點是 {'、'.join(option['優點']) or '各項都不是最差'}；"
            f"代價是 {'、'.join(option['代價']) or '各項都不是最差'}。")


def explain_options(options, client=None) -> list:
    """每個方案一句取捨說明，逐句核對；沒通過的那一句改用固定範本。"""
    replies, broken = {}, []
    if client is not None and len(options) > 1:
        names = [o["方案"] for o in options]
        schema = {"type": "object", "properties": {n: {"type": "string"} for n in names},
                  "required": names, "additionalProperties": False}
        data = "\n".join([f"事件：{options[0]['差異']['事件']}", *(f"方案 {o['方案']}：{fallback(o)}" for o in options)])
        try:
            replies = client.chat_json(SYSTEM, data, schema)
        except ModelError as error:
            broken = [f"模型無法使用：{error}"]
    parts = []
    for option in options:
        text, problems = str(replies.get(option["方案"]) or "").strip(), list(broken)
        if replies:
            problems = check_comparison(f"方案 {option['方案']} {text}" if text else "", options)
            target = option["事件工單"]
            # 只查寫錯不夠，最重要的代價漏掉也不行
            if target and not target.endswith("準時") and not re.search(f"急單|{target.split()[0]}", text):
                problems.append(f"沒提到 {target}")
            if "方案" in text:
                problems.append("提到其他方案")
            if not (TOKEN.search(text) or re.search("最[多少高低]", text)):
                problems.append("沒有說明優點或代價")
        used = bool(replies) and not problems
        parts.append({"說明": text if used else fallback(option), "來源": "模型" if used else "固定範本",
                      "未採用原因": problems})
    return parts


def describe_options(options, client=None) -> dict:
    """每個方案的取捨說明，加上各自的變更摘要。client 為 None 時不使用模型。"""
    return {"事件": options[0]["差異"]["事件"],
            "方案": [{**{k: o[k] for k in ("方案", "策略", "事件工單", "指標", "優點", "代價")}, **part,
                    "摘要": summarize(o["差異"], client)}
                   for o, part in zip(options, explain_options(options, client))],
            "備註": "請生管選擇方案。" + NOTE}


def render_options(result) -> str:
    """輸出 Markdown，方便貼到文件。"""
    options = result["方案"]
    text = [f"# {result['事件']}", "", "| | " + " | ".join(f"方案 {o['方案']}" for o in options) + " |",
            "|---" * (len(options) + 1) + "|",
            "| 策略 | " + " | ".join("、".join(STRATEGIES.get(s, s) for s in o["策略"]) for o in options) + " |"]
    if options[0]["事件工單"]:
        text.append("| 事件工單 | " + " | ".join(o["事件工單"] for o in options) + " |")
    text += [f"| {key} | " + " | ".join(f"{o['指標'][key]:g} {unit}" for o in options) + " |"
             for key, (unit, *_) in METRICS.items()]
    text += ["", "## 取捨說明", ""]
    for o in options:
        text.append(f"- **方案 {o['方案']}**（{o['來源']}）：{o['說明']}")
        text += [f"  - 未採用模型文字：{x}" for x in o["未採用原因"]]
    for o in options:
        text += ["", f"## 方案 {o['方案']} 的變更摘要", "", render(o["摘要"])]
    return "\n".join([*text, "", result["備註"]])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    events = load_events()
    parser.add_argument("--event", choices=events, default="E03")
    parser.add_argument("--folder", type=Path, default=CURING / "strategies/E03_45_120", help="策略試算的資料夾")
    parser.add_argument("--base", type=Path, help="事件前的班表，不含副檔名；預設是 events_stable 的前一個事件")
    parser.add_argument("--no-model", action="store_true", help="不使用 Qwen，只用固定範本")
    args = parser.parse_args()
    if args.event != "E03" and args.folder == parser.get_default("folder"):
        parser.error("存檔只有 E03，其他事件請先試算並用 --folder 指定資料夾")
    position = list(events).index(args.event)
    base = args.base or (CURING / "events_stable" / list(events)[position - 1] if position else CURING / "vns")
    options = compare(load_plan(base), load_options(args.folder), events[args.event])
    print(render_options(describe_options(options, None if args.no_model else OllamaClient())))


if __name__ == "__main__":
    main()
