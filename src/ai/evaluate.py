"""組員三：計算訊息解析的正確率。執行前需先開啟 Ollama 並下載模型。

python3 -m src.ai.evaluate                  課程的 18 則訊息，標準答案是 插單與異常事件.csv
python3 -m src.ai.evaluate --set extra      自編的 12 則一般訊息
python3 -m src.ai.evaluate --set confusing  自編的 18 則易混淆訊息：11 則指揮 AI、7 則語氣相似但正常
python3 -m src.ai.evaluate --set updates    自編的 12 則連續訊息：停機通報後的回覆、更正、延長與提早恢復
"""
import argparse
import json
from pathlib import Path
import time

from src.ai.llm import ClaudeCliClient, ModelError, OllamaClient
from src.ai.messages import (
    ARCHIVE, EVENTS, FIELDS, MESSAGES, NO_EVENT, REVIEW, SKIP, load_catalog, parse_all, read_table,
)


SETS = {"course": None, "extra": "extra_messages.json", "confusing": "confusing_messages.json",
        "updates": "update_messages.json"}


def load_cases(name="course"):
    """回傳（訊息, 標準答案）。"""
    if name == "course":
        return read_table(ARCHIVE, MESSAGES), read_table(ARCHIVE, EVENTS)
    messages = json.loads(Path(__file__).with_name(SETS[name]).read_text(encoding="utf-8"))
    return messages, [{"發生時間": m["訊息時間"], **m["答案"]} for m in messages if m["答案"]]


def same(field, actual, expected):
    if field == "數量":
        return actual is not None and float(actual) == float(expected)
    return actual == expected


def score(results, messages, answers) -> dict:
    """標準答案用發生時間對應訊息；沒有對應事件的訊息就是不需重排。"""
    by_time = {a["發生時間"]: a for a in answers}
    sent = {m["訊息編號"]: m["訊息時間"] for m in messages}
    report = {"訊息數": len(results), "判斷正確": 0, "轉人工": 0, "事件數": len(answers), "事件全對": 0,
              "欄位數": 0, "欄位正確": 0, "錯誤": []}
    for result in results:
        answer = by_time.get(sent[result["訊息編號"]])
        event = result["事件"] or {}
        kind = event.get("事件類型") if result["狀態"] != SKIP else NO_EVENT
        expected = answer["事件類型"] if answer else NO_EVENT
        wrong = []
        if result["狀態"] == REVIEW and not event:
            # 沒有產生事件，交給人判斷：不算答對，也不算答錯
            report["轉人工"] += 1
            report["欄位數"] += sum(bool(answer[f]) for f in FIELDS[expected]) if answer else 0
            continue
        if (kind == NO_EVENT) == (answer is None):
            report["判斷正確"] += 1
        if kind != expected:
            wrong.append(f"類型：{kind}，應為 {expected}")
        if answer:
            # 客戶類型等欄位在標準答案留空時不計分
            fields = [f for f in FIELDS[expected] if answer[f]]
            bad = [f for f in fields if kind != expected or not same(f, event.get(f), answer[f])]
            report["欄位數"] += len(fields)
            report["欄位正確"] += len(fields) - len(bad)
            report["事件全對"] += not bad and kind == expected
            if kind == expected:
                wrong += [f"{f}：{event.get(f)}，應為 {answer[f]}" for f in bad]
        if wrong:
            report["錯誤"].append({"訊息編號": result["訊息編號"], "內容": wrong})
    return report


class Recorder:
    """記下模型的原始輸出，供不需要模型的測試重播。"""
    def __init__(self, client):
        self.client, self.replies = client, {}

    def chat_json(self, system, user, schema):
        reply = self.client.chat_json(system, user, schema)
        self.replies[user] = reply
        return reply


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--backend", choices=("ollama", "claude"), default="ollama",
                        help="claude 會消耗自己的 Claude 方案用量，只供個人對照")
    parser.add_argument("--model", help="模型名稱，預設見 src/ai/llm.py")
    parser.add_argument("--set", choices=SETS, default="course", help="要測的題目")
    parser.add_argument("--record", type=Path, help="把模型原始輸出存成 JSON")
    args = parser.parse_args()
    client = {"ollama": OllamaClient, "claude": ClaudeCliClient}[args.backend](args.model)
    recorder = Recorder(client)
    messages, answers = load_cases(args.set)
    start = time.perf_counter()
    try:
        results = parse_all(messages, recorder, load_catalog())
    except ModelError as error:
        raise SystemExit(f"模型無法使用：{error}")
    seconds = time.perf_counter() - start
    for r in results:
        fields = {k: v for k, v in (r["事件"] or {}).items() if k != "發生時間"}
        print(f"{r['訊息編號']} {r['狀態']}｜{r['理由']}")
        if fields:
            print("   ", json.dumps(fields, ensure_ascii=False))
        if r["更新自"]:
            print("    更新：取代", r["更新自"], "通報的停機時間")
        for problem in r["問題"]:
            print("    待確認：", problem)
    report = score(results, messages, answers)
    print(f"\n模型 {client.model}，共 {seconds:.0f} 秒")
    print(f"是否需要重排：{report['判斷正確']}/{report['訊息數']}"
          f"（另有 {report['轉人工']} 則轉人工確認）")
    print(f"事件欄位：{report['欄位正確']}/{report['欄位數']}")
    print(f"事件全對：{report['事件全對']}/{report['事件數']}")
    for item in report["錯誤"]:
        print("  錯誤", item["訊息編號"], "；".join(item["內容"]))
    if args.record:
        args.record.parent.mkdir(parents=True, exist_ok=True)
        args.record.write_text(json.dumps(
            {"model": client.model, "replies": recorder.replies},
            ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
