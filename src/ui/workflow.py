"""python -m src.ui.workflow 只使用已錄製的課程訊息和既有歷史，不呼叫模型。"""
from collections import Counter
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path

from src.ai.evaluate import same
from src.ai.llm import ModelError
from src.ai.messages import (ARCHIVE, EVENTS, FIELDS, MESSAGES, READY, REVIEW, SKIP,
                             load_catalog, parse_all, parse_message, read_table)
from src.ai.summary import CURING
from src.ui.export_demo import Replay, key, dump

INPUT = Path(__file__).with_name("message_replies.json")
OUTPUT = INPUT.parents[2] / "docs/workflow-data.js"
# Reviewed links to the stable history, never inferred from position or time alone.
LINKS = {"MSG002": "E01", "MSG003": "E02", "MSG005": "E03", "MSG006": "E04",
         "MSG008": "E05", "MSG010": "E06", "MSG011": "E07", "MSG013": "E08",
         "MSG015": "E09", "MSG016": "E10"}


def decode(text):
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except ValueError:
        return {}


def extract(original):
    """Select only message calls from a git-show byte stream of the reviewed PR."""
    digest = hashlib.sha256(original).hexdigest()
    if digest != '84fcf096fd12cb9d23760146e8131cf00fa5058dd5177c814b3e921bb8c9a9fa':
        raise ValueError("PR #8 來源雜湊不符")
    client = Evidence(decode(original))
    parse_all(read_table(ARCHIVE, MESSAGES), client, load_catalog())
    keys = dict(client.calls)
    if len(keys) != 36 or keys.keys() & Replay().replies.keys():
        raise ValueError("解析鍵數量或用途不符")
    return dict(pr=8, commit="e098cb88fcbe48f89eda63f3a5d6c6b23e48e64e",
                file="src/ui/model_replies.json", sha256=digest,
                model="Qwen（依 PR #8，原檔未記錄模型版本）", version=1,
                replies=dict(sorted(keys.items())))


def read_archive():
    if not INPUT.exists():
        return {}
    try:
        archive = decode(INPUT.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        return {}
    # Reject a modified set rather than attributing edits to the recorded model.
    fingerprint = hashlib.sha256(dump(archive.get("replies")).encode()).hexdigest()
    if fingerprint != "dd9afd5b2ba6696fd7fadc3b60cd60d0507fae025ec0318c1118f1648538c1a0":
        return {}
    return archive


class Evidence(Replay):
    def __init__(self, replies):
        super().__init__(replies if isinstance(replies, dict) else {})
        self.calls = []

    def chat_json(self, system, user, schema):
        name = key(system, user, schema)
        if name not in self.replies:
            raise ModelError("缺少模型回覆")
        reply = super().chat_json(system, user, schema)
        if not isinstance(reply, dict) or set(reply) != set(schema["properties"]):
            raise ModelError("模型回覆欄位不完整")
        for field, value in reply.items():
            spec = schema["properties"][field]
            if "anyOf" in spec:
                if value is None:
                    continue
                spec = spec["anyOf"][0]
            valid = {"string": isinstance(value, str), "integer": type(value) is int,
                     "number": type(value) in (float, int) and math.isfinite(value)}
            if not valid.get(spec["type"]) or ("enum" in spec and value not in spec["enum"]):
                raise ModelError("模型回覆格式錯誤")
        self.calls.append((name, reply))
        return reply


def match(event, answers):
    """Independent validation only. No fields are copied into the parsed event."""
    kind = event.get("事件類型")
    if kind not in FIELDS:
        return None
    required = ("發生時間", "事件類型", *FIELDS[kind])
    hits = [a for a in answers if all(event.get(f) not in (None, "") and
            a.get(f) not in (None, "") and same(f, event[f], a[f]) for f in required)]
    return hits[0] if len(hits) == 1 else None


def replay(messages, client, catalog):
    try:
        return parse_all(messages, client, catalog)
    except (ModelError, ValueError, TypeError, AttributeError, OverflowError):
        # Keep valid messages available when an individual recording is damaged.
        client.calls.clear()
        known, results = [], []
        for m in sorted(messages, key=lambda x: x["訊息時間"]):
            start = len(client.calls)
            try:
                result = parse_message(m, client, catalog, known)
            except (ModelError, ValueError, TypeError, AttributeError, OverflowError) as exc:
                reason = str(exc) if isinstance(exc, ModelError) else "模型資料無法解析"
                result = dict(訊息編號=m["訊息編號"], 狀態=REVIEW, 事件=None, 理由=reason,
                              問題=[reason], 更新自=None)
            result["calls"] = client.calls[start:]
            if result["事件"]:
                known.append(result)
            results.append(result)
        return results


def recovery(at, hours, original, verified):
    """Explain the existing verifier, without changing its result."""
    if not verified:
        return "缺少資料", ""
    fmt = "%Y-%m-%d %H:%M"
    try:
        start, end = datetime.strptime(at, fmt), datetime.strptime(verified, fmt)
        raw = datetime.strptime(original, fmt) if original is not None else None
        if end <= start:
            return "驗證失敗", ""
        if hours is None:
            return ("已通過", "") if raw == end else ("缺少資料", "")
        if hours <= 0 or start + timedelta(hours=hours) != end:
            return "驗證失敗", ""
    except (ValueError, TypeError, OverflowError):
        return "驗證失敗", ""
    clock = end.strftime("%H:%M" if end.date() == start.date() else "%m/%d %H:%M")
    formula = f"{start:%H:%M} + {hours:g} 小時 = {clock}。"
    if raw is None:
        return "已補算", formula + "模型僅提供停機時數，Python 依通報時間推導恢復時間。"
    if raw != end:
        return "已修正", formula + "模型推估時間與明確停機時數不一致，Python 依通報時間及時數重算。"
    return "已通過", formula + "模型時間與停機時數一致。"


def build(archive=None):
    archive = read_archive() if archive is None else archive
    client = Evidence(archive.get("replies"))
    messages = read_table(ARCHIVE, MESSAGES)
    catalog = load_catalog()
    results = replay(messages, client, catalog)
    answers = read_table(ARCHIVE, EVENTS)
    history = json.loads((CURING / "events_stable/history.json").read_text("utf-8"))
    counts = Counter(m["訊息編號"] for m in messages)
    by_id = {m["訊息編號"]: m for m in messages}
    rows = []
    for result in results:
        mid = result["訊息編號"]
        m = by_id[mid]
        # Derive the exact prompt keys per message, independent of the number of guard calls.
        trace = Evidence(client.replies)
        if "calls" in result:
            calls = result["calls"]
        else:
            parse_message(m, trace, catalog)
            calls = trace.calls
        guard = calls[0][1] if calls else {}
        raw = calls[1][1] if len(calls) == 2 else {}
        status, issues = result["狀態"], list(result["問題"])
        verified = result["事件"] or {}
        eid, method, correction = None, None, ""
        if status == READY and not issues:
            expected = LINKS.get(mid)
            answer = match(verified, answers)
            runs = [h for h in history if h["event"] == expected and h["time"] == m["訊息時間"]]
            if (counts[mid] == 1 and answer and answer["事件編號"] == expected and
                    len(runs) == 1 and not result["更新自"]):
                eid, method = expected, runs[0]["strategy"]
            else:
                issues.append("驗證失敗，無唯一且一致的歷史班表")
                status = REVIEW
        elif status == SKIP and mid in LINKS:
            issues.append("歷史事件與判斷不一致")
            status = REVIEW
        validation = {READY: "已通過", SKIP: "無須重排", REVIEW: "需人工確認"}[status]
        if not raw and not guard:
            validation = "缺少資料" if not calls else "需人工確認"
        if any("驗證失敗" in issue for issue in issues):
            validation = "驗證失敗"
        if eid and "停機結束時間" in verified:
            validation, correction = recovery(m["訊息時間"], raw.get("down_hours"),
                                               raw.get("down_until"), verified["停機結束時間"])
            if validation in ("缺少資料", "驗證失敗"):
                issues.append(validation)
                status, eid, method = REVIEW, None, None
        rows.append(dict(id=mid, time=m["訊息時間"], channel=m["管道"], sender=m["發送者"],
                         text=m["訊息內容"], keys=[k for k, _ in calls], guard=guard, raw=raw,
                         verified=verified, reason=result["理由"], issues=issues, validation=validation, correction=correction,
                         status=status, review=status == REVIEW, reschedule={READY: True, SKIP: False}.get(status),
                         historyKpi=runs[0]["kpi"] if eid else None,
                         event=eid, method=method, plan=f"events_stable/{eid}" if eid else None,
                         source=archive.get("model") if raw else "缺少完整解析紀錄"))
    return dict(metadata={k: archive.get(k) for k in ("pr", "commit", "file", "sha256", "model", "version")},
                messages=rows)


def script(data):
    text = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False).replace("<", "\\u003c")
    return "window.M_FACTORY_WORKFLOW = " + text + ";\n"


if __name__ == "__main__":
    import argparse
    import sys

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extract", action="store_true", help="從 stdin 重新擷取已核對的 PR #8 JSON")
    if parser.parse_args().extract:
        data = extract(sys.stdin.buffer.read())
        INPUT.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    OUTPUT.write_text(script(build()), encoding="utf-8")
