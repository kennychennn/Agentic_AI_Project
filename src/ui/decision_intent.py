"""Conservative Traditional Chinese decision grammar and untrusted JSON intent boundary."""
from decimal import Decimal
from datetime import datetime, timedelta
import json
import re
import unicodedata

from src.ui.decision_adapter import (
    TOOL, DecisionSession, Invalid, evaluate_business_constraints, parse_request,
)

LOCAL = "本機規則解析"
EXTERNAL = "外部結構化意圖"
OVERALL = "overall_pct"
VIP = "a_pct"
A_NAME = r"(?:A級|VIP)(?:客戶|工單)?(?:準時率|交期達成率)?"
ALL_NAME = r"(?:整體(?:工單)?(?:準時率|交期達成率)?|準時率|交期達成率)"
METRIC = f"(?:{A_NAME}|{ALL_NAME})"
SET = r"(?:至少(?:要有|達到|為)?|達到|不能低於|不得低於|不低於|要有|大於等於|>=|維持(?:在)?|(?:放寬|提高|調整|降低|改|設)(?:到|至|成|為))"
RATE = re.compile(f"(?P<keep>保留)?(?P<field>{METRIC}|門檻)?(?:的)?(?:下限|門檻|限制)?(?:{SET})?(?P<n>[0-9]+(?:[.][0-9]+)?)%")
GOALS = [
    (A_NAME + r"(?:最高|最大化)", VIP),
    (ALL_NAME + r"(?:最高|最大化)", OVERALL),
    (r"(?:盡可能|盡量)降低換線(?:時間|分鐘)?", "change_min"),
    (r"換線(?:時間|分鐘)?(?:最短|最少|最低)", "change_min"),
    (r"(?:累計|總)?延遲(?:時間|時數)?(?:最少|最短|最低)", "delay_h"),
    (r"(?:盡量(?:不要|少)改動既有工單|既有工單(?:調整|改動)最少)", "modified"),
]
EVENT = re.compile(r"故障|停機|壞掉|機台異常|重新排程|重排|插單|新增急單|缺員|缺料")
NEG = re.compile(r"沒有(?:發生)?(?:故障|停機|壞)|(?:未|沒|並未|無|不是)(?:發生)?(?:故障|停機|壞)|不必|無須|無需|不需|不用|不要|不打算|取消停機|暫緩|禁止|先別|別(?=再|重排|執行|採用|更動|取消|停機|調整|把|幫|修改|設定|改)|不想|不准|不可以")
EVENT_DENIAL = re.compile(
    r"不(?:再|要|用|必|能|可|需|應|准|會)?(?:自動|直接|立即|執行|進行|做|重新)*"
    r"(?:重排|排程|試算|改動|更動|調整|處理|採用|停機|故障|重算)|"
    r"勿|暫不|先不|只(?:想|需|要)?(?:看|問|說明|查詢|記錄|紀錄|回報|了解)|僅(?:供參考|查詢|記錄|回報)"
)
_BREAKDOWN = re.compile(r"故障|停機|壞掉|機台異常")
_OTHER_EVENT = re.compile(r"插單|追加(?:訂單|工單|急單)|新(?:增|來)(?:一張)?急單|缺料|物料(?:到貨)?延遲|缺員|請假|交期提前|訂單減量")
REQUEST = re.compile(r"採用|下載|核准|寫入班表|確認方案")


def _metric(word):
    return VIP if re.fullmatch(A_NAME, word) else OVERALL


def _clarify(field):
    return {"kind": "clarification", "action": {"op": "clarify", "field": field}}


_CLOCK = re.compile(
    r"(?<![\d./-])(?:(?P<m>\d{1,2})(?:月|/)(?P<d>\d{1,2})日?)?"
    r"(?P<period>上午|下午|晚上|凌晨|中午)?(?P<h>\d{1,2})(?:點(?P<minute>半|\d{1,2}分?)?|:(?P<colon>\d{2}))"
)
_DURATION = re.compile(
    r"(?<![\d.負+-])(?:(?P<half>半)個?小時|(?P<h>\d+(?:\.\d+)?)個?小時"
    r"(?:(?P<extra>半)|(?P<part>\d+)分(?:鐘)?)?|(?P<minutes>\d+)分(?:鐘)?)"
)


def _clock(match, default_date=None):
    period = match["period"]
    hour = int(match["h"])
    if period:
        if not 1 <= hour <= 12 or (period == "中午" and hour != 12) or (period == "晚上" and hour == 12):
            raise ValueError
        hour = hour % 12 + (12 if period in ("下午", "晚上", "中午") else 0)
    raw = match["minute"] or match["colon"] or "0"
    minute = 30 if raw == "半" else int(raw.rstrip("分"))
    if match["m"]:
        return datetime(2026, int(match["m"]), int(match["d"]), hour, minute)
    if default_date is None:
        raise ValueError
    return default_date.replace(hour=hour, minute=minute)


def _minutes(span):
    if span["part"] and int(span["part"]) >= 60:
        raise ValueError
    if span["h"] and ("." in span["h"] and (span["part"] or span["extra"])
                      or len(span["h"]) > 12):
        raise ValueError
    n = Decimal(span["h"] or 0) * 60 + int(span["minutes"] or span["part"] or 0)
    if span["half"] or span["extra"]:
        n += 30
    if n <= 0 or n != int(n):
        raise ValueError
    return int(n)


def _durations(remainder):
    """Collapse an explicit restatement only. Two separate outages are never added."""
    spans = list(_DURATION.finditer(remainder))
    if len(spans) == 2:
        first, second = spans
        between = remainder[first.end():second.start()]
        parenthesis = re.fullmatch(r"[(](?:共|即|等於|也就是)?", between) and remainder[second.end():].startswith(")")
        equivalent = re.fullmatch(",?(?:即|也就是|等於|換算為)", between)
        if parenthesis or equivalent:
            try:
                if _minutes(first) == _minutes(second):
                    return [first]
            except (ValueError, OverflowError):
                pass
    return spans


def event_warning(text, *, check_duration=True):
    if not _BREAKDOWN.search(text):
        return None
    other = _OTHER_EVENT.search(text)
    if other:
        return f"同時提到停機與{other[0]}。請分開回報，每次只試算單一機台停機。未重排。"
    for year in re.findall(r"([0-9]{4})(?=年|[/-]\d{1,2}[/-])", text):
        if year != "2026":
            return f"輸入的 {year} 年超出這份 2026 年班表，請確認事件年份。未重排。"
    if re.search(r"晚上12(?:點|:)", text):
        return "請確認午夜屬於哪一天，並用該日 00:00 表示。未重排。"
    if check_duration:
        spans = _durations(_CLOCK.sub(" ", text))
        if len(spans) > 1:
            values = "、".join(s[0] for s in spans)
            return f"收到多個停機時長（{values}），請確認一次停機的總分鐘數。未重排。"
        start, end, _ = _timing(text)
        # Same two-week window as the course checker's T0 and H.
        first = datetime(2026, 12, 14, 7)
        if start and (start < first or (end or start) > first + timedelta(days=14)):
            return "本次班表範圍為 12/14 07:00 至 12/28 07:00，請確認停機區間。未重排。"
    return None


def _timing(text):
    """Only minute-exact durations. A clock alone cannot select a course date."""
    text = re.sub(r"2026[-/](\d{1,2})[-/](\d{1,2})(?=\d{1,2}:|上|下|晚|中|凌)", r"\1月\2日", text)
    clocks = list(_CLOCK.finditer(text))
    remainder = _CLOCK.sub(" ", text)
    spans = _durations(remainder)
    residue = _DURATION.sub(" ", remainder)
    if (len(clocks) not in (1, 2) or len(spans) > 1
            or re.search(r"(?:小時|分鐘|點半|:\d\d)\d+(?!\d*分)", text)
            or re.search(r"分鐘|\d分|小時|半|\d秒|\d點|\d月|\d日|\d:|小時|明天|翌日|隔天|大約|約莫|負|−", residue)):
        return None, None, None
    try:
        at = _clock(clocks[0])
        if not spans:
            return at, None, None
        n = _minutes(spans[0])
        until = at + timedelta(minutes=int(n))
        if until.year != at.year:
            raise ValueError
        if len(clocks) == 2:
            if not re.search("恢復|復機|結束|停至|停到", text[clocks[0].end():]):
                raise ValueError
            if until != _clock(clocks[1], at):
                raise ValueError
        elif re.search("恢復|復機", text):
            raise ValueError
        return at, until, int(n)
    except (ValueError, OverflowError):
        return None, None, None


def _event(text):
    presses = set(re.findall(r"(?<![A-Z])C[0-9]{2}(?![0-9])", text))
    at, end, minutes = _timing(text)
    start = at.strftime("%m/%d %H:%M") if at else None
    end = end.strftime("%m/%d %H:%M") if end else None
    duration = minutes / 60 if minutes else None
    wants = [label for term, label in (("受影響", "受影響工單"), ("準時率", "準時率"),
             ("延遲", "累計延遲"), ("急單", "急單交付"), ("KPI", "KPI")) if term in text]
    parent = bool(re.search(r"(?:採用|確認)的?班表", text))
    breakdown = bool(_BREAKDOWN.search(text))
    return dict(kind="compound_event" if wants or parent else "schedule_event",
                event=dict(type="machine_breakdown" if breakdown else "unclassified",
                           machine=next(iter(presses)) if len(presses) == 1 else None,
                           start=start, hours=duration, duration_minutes=minutes, until=end, requires_adopted_parent=parent,
                           requested=wants, before_after="前後" in text, status="awaiting_reschedule"))


def parse_chinese(text: str, context: dict) -> dict:
    if not isinstance(text, str) or not text.strip() or len(text) > 500:
        raise Invalid()
    normalized = unicodedata.normalize("NFKC", text).upper()
    if re.search(r"\d\s+\d", normalized) and not EVENT.search(normalized):
        return _clarify("value")
    t = re.sub(r"\s+", "", normalized).strip("。!?")
    if EVENT.search(t):
        if NEG.search(t) or EVENT_DENIAL.search(t) or re.search(r"假設|如果", t):
            return _clarify("event_time")
        if event_warning(t, check_duration=False):
            return _clarify("event_time")
        return _event(t)
    if REQUEST.search(t):
        return dict(kind="adoption_request")
    if re.search(r"目前(?:是|在哪個|的)?(?:哪個)?(?:情境|事件)|現在是哪個情境", t):
        return dict(kind="scenario_query")
    # A matching scenario prefix is context, never a request to switch.
    if context.get("scenario") and t.startswith(context["scenario"] + "整體"):
        t = t.removeprefix(context["scenario"])
    if re.search(r"START|E\d{2}|L\d{2}|切換情境", t):
        return _clarify("scenario")
    if re.search(r"不要(?!改動既有工單)|不是|不想|不用|無需|別(?=再|動|用|選|取消|執行|修改|調整|改|把|將)|不准|不可以|或|還是|改動既有工單(?!$)", t):
        return _clarify("metric")
    if re.fullmatch(r"(?:請問|請)?(?:目前|現在)?(?:有哪些|哪些|有幾個|有幾種|列出)(?:策略|方案)?(?:符合|合格|可行)(?:條件|限制|的方案)?", t):
        return dict(kind="business_followup", action=dict(op="evaluate"))
    if re.fullmatch(r"(?:請問)?(?:為什麼沒有方案符合|為何無解|為什麼無解|(?:最少|至少)?(?:需要|要)?放寬(?:到)?多少|如何放寬限制)", t):
        return dict(kind="business_followup", action=dict(op="relax"))
    if re.fullmatch(r"(?:請)?(?:清空|清除|取消)(?:所有|全部)?(?:營運)?限制", t):
        return dict(kind="business_followup", action=dict(op="clear"))
    drop = re.fullmatch(rf"(?:請)?(?:取消|移除|刪除)({METRIC})(?:的)?(?:限制|門檻|下限)", t)
    if drop:
        key = _metric(drop[1])
        return (dict(kind="business_followup", action=dict(op="drop", key=key))
                if key in context["constraints"] else _clarify("metric"))
    if "敏感度" in t:
        axes = METRICS.findall(t)
        if len(axes) != 1 or "%" in t:
            return _clarify("metric")
        return dict(kind="business_followup", action=dict(op="sensitivity", axis=_metric(axes[0])))
    if re.search(r"(?<![0-9])[-+]\d|超過|高於|(?<![能得不])低於|以下|至多|不超過|小於|(?<![<>=])>(?!=)", t):
        return _clarify("value")

    # Match the whole follow-up, including its optional question tail.
    follow = re.fullmatch(r"(?:那麼?|請問|如果|若|假如|再|請|要是)*(?:把|將)?((?:整體準時率|整體|A級準時率|A級|VIP|準時率|門檻)?(?:提高|放寬|調整|降低|改|設)(?:至|到|成|為)[0-9]+(?:[.][0-9]+)?%)(?:[,，]?(?:後|時|的話)?(?:還|仍|會|是否|有|能|可以|幾|多少|個|種|哪些|方案|策略|符合|合格|可行|達標|嗎|呢|條件|的|剩|下|也|再|通過)*)?",t)
    if follow:
        t = follow[1]
    t = re.sub(r"其他(?:條件|限制)?(?:維持|照舊|保持)(?:原樣|不變)?$", "其他條件不變",t)
    t = re.sub(rf"只放寬({METRIC})(?=至|到)", lambda m: m[1] + "放寬", t)
    t = re.sub(rf"只(?={METRIC}放寬)", "", t)
    goals = []
    for pattern, goal in GOALS:
        t, count = re.subn(pattern, "，", t)
        goals.extend([goal] * count)
    if len(goals) > 1:
        return _clarify("objective")
    rates = {}
    for match in RATE.finditer(t):
        name, value = match["field"], match["n"]
        if not re.fullmatch(r"(?:0|[1-9][0-9]?)(?:[.]\d{1,6})?|100(?:[.]0{1,6})?", value):
            return _clarify("value")
        if name and name != "門檻":
            key = _metric(name)
        else:
            active = set(context["constraints"]) & {VIP, OVERALL}
            if len(active) != 1 or context.get("pending") or rates:
                return _clarify("metric")
            key = next(iter(active))
        if key in rates:
            return _clarify("value")
        old = context["constraints"].get(key)
        if match["keep"] and (old is None or Decimal(old) != Decimal(value)):
            return _clarify("value")
        if old is not None:
            delta = Decimal(value) - Decimal(old)
            if (("提高" in match[0] and delta < 0) or ("維持" in match[0] and delta != 0)
                    or (re.search("放寬|降低", match[0]) and delta > 0)):
                return _clarify("value")
        rates[key] = value

    # Only known connective phrases may remain. Never execute half a sentence.
    rest = RATE.sub("", t)
    if rates and goals:
        rest = re.sub(r"在符合條件的方案中|優先選擇|先篩選|再找出|前提下|哪一個方案|(?<=，)者", "", rest)
    rest = re.sub(r"請比較五種排程策略|比較五種策略|其他(?:條件)?(?:維持)?不變|限制下|條件下|推薦|選擇|要求|改成|改為|方案|請|把|將|在|的|並且|以及|且|並|和|[,，、;。]", "", rest)
    if rest:
        if rates or goals or re.search(r"門檻|放寬|提高|準時率|至少|%|限制|交期達成率", t):
            return _clarify("value" if not rates else "metric")
        return {"kind": "unsupported"}
    actions = []
    if rates:
        actions.append(dict(op="patch", limits=rates))
    if goals:
        actions.append(dict(op="objective", value=goals[0]))
    if not actions:
        return {"kind": "unsupported"}
    return dict(kind="business_followup" if context["constraints"] or context["objective"] else "business_decision",
                action=actions[0] if len(actions) == 1 else actions)


METRICS = re.compile(METRIC)


def _model(raw):
    proposal = parse_request(raw)
    if set(proposal) != {"kind", "action"} or proposal["kind"] not in (
            "business_decision", "business_followup", "clarification"):
        raise Invalid()
    action = proposal["action"]
    items = action if isinstance(action, list) else [action]
    if not items or not all(isinstance(i, dict) for i in items):
        raise Invalid()
    if (proposal["kind"] == "clarification") != any(i.get("op") == "clarify" for i in items):
        raise Invalid()
    return proposal


def respond(session: DecisionSession, payload: str, expected_revision: int, *, model=False) -> dict:
    """Caller supplies trusted revision and session, never drawn from the model."""
    context = session.context()
    source = EXTERNAL if model else LOCAL

    def packet(intent, message, result=None):
        return dict(source=source, intent=intent, message=message, result=result,
                    revision=result["revision"] if result else context["revision"])

    try:
        if type(expected_revision) is not int or expected_revision < 0:
            raise Invalid()
        if expected_revision != context["revision"]:
            raise Invalid("stale")
        intent = _model(payload) if model else parse_chinese(payload, context)
    except Invalid as exc:
        r = session._error(exc.code)
        return packet({"kind":"unsupported"}, r["message"], r)

    kind = intent["kind"]
    if kind == "adoption_request":
        return packet(intent, "請使用主管確認按鈕。對話不能核准或下載班表。")
    if kind == "unsupported":
        return packet(intent, "目前不支援此問法，請指定準時率下限或比較目標。")
    if kind == "scenario_query":
        return packet(intent, "目前情境為 " + context["scenario"] + "。")
    if "event" in intent:
        event = intent["event"]
        message = "事件交接，尚待重排。尚無新班表、受影響工單或前後 KPI。"
        if event["until"] and event["machine"]:
            message += f' 申報 {event["start"]}，預計 {event["until"]} 恢復。'
        else:
            message += " 請向事件模組確認單一機台、日期、發生時間與停機時長。"
        result = session.hold_event(expected_revision)
        return packet(intent, result.get("message", message) if result.get("code") else message, result)
    raw = json.dumps(dict(tool=TOOL, scenario=context["scenario"], expected_revision=expected_revision,
                          action=intent["action"]))
    result = evaluate_business_constraints(session, raw)
    return packet(intent if "code" not in result else {"kind":"unsupported"}, result["message"], result)
