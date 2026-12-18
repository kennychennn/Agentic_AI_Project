"""Apply one confirmed batch of simultaneous incidents to a fresh course dataset."""

FIELDS = {
    "staff_shortage": "date shift role reduction",
    "order_quantity_change": "order_id quantity_delta",
    "order_due_change": "order_id due",
    "machine_breakdown": "press until",
    "material_delay": "lot arrival",
}


def minute(checker, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("請提供日期與時間")
    t = checker.tm(value)
    if t != int(t):
        raise ValueError("時間須對齊整分鐘")
    return int(t)


def staffing(checker, data, e, at):
    role = e["role"]
    if role not in ("operator", "technician") or e["shift"] not in checker.SHIFT_NAMES:
        raise ValueError("請指定 operator 或 technician，班別限早班、中班、夜班")
    n = e["reduction"]
    if type(n) is not int or n <= 0:
        raise ValueError("請假人數須為正整數")

    def read(name):
        return checker.read_csv("04_人力與行事曆/" + name + ".csv")

    roster = read("輪班表_20261214-20261227")
    rows = roster[(roster["日期"] == e["date"]) & (roster["班別"] == e["shift"])]
    if len(rows) != 1:
        raise ValueError("找不到指定日期與班別")
    row = rows.iloc[0]
    start = checker.tm(row["開始時間"])
    if start < at:
        raise ValueError("僅支援尚未開始或剛開始的整班請假")
    s = checker.shift_of(start)
    staff = read("員工名冊")
    leave = read("請假紀錄_20261214-20261227")
    absent = leave.loc[leave["日期"] == e["date"], "員工編號"]
    title = "硫化操作員" if role == "operator" else "換模技術員"
    present = staff[(staff["組別"] == row["值班組別"]) & (staff["職務"] == title)
                    & ~staff["員工編號"].isin(absent)]
    remaining = len(present) - n
    if remaining < 0:
        raise ValueError(f"該班僅有 {len(present)} 位{title}可出勤")
    rules = read("人力配置規則")
    rv = dict(zip(rules["規則代碼"], rules["數值"].astype(float)))
    if role == "operator":
        key = "op_cap"
        cap = int(remaining * rv["CURE_PRESS_PER_OP"])
    else:
        key = "crew_cap"
        cap = int(remaining // rv["MOLD_CREW_SIZE"])
        if e["shift"] == "夜班":
            cap = min(cap, int(rv["NIGHT_MOLD_CREW_MAX"]))
    before = data[key][s]
    data[key][s] = cap
    return dict(resource=key, before=before, after=cap, remaining_staff=remaining)


def apply_batch(checker, data, batch):
    if not isinstance(batch, dict) or set(batch) != {"at", "events"}:
        raise ValueError("需要 at 和 events")
    at = minute(checker, batch["at"])
    if not 0 <= at < checker.H or any(ev["t"] > at for ev in data["events"]):
        raise ValueError("通報時間超出排程期或早於基準事件")
    events = batch["events"]
    if not isinstance(events, list) or not events:
        raise ValueError("events 必須是非空陣列")
    seen, impacts, targets = set(), [], set()
    failures = []
    for e in events:
        if not isinstance(e, dict) or not isinstance(e.get("type"), str):
            raise ValueError("事件缺少 type")
        kind = e["type"]
        if kind not in FIELDS or set(e) != {"type", *FIELDS[kind].split()}:
            raise ValueError(f"不支援的事件或欄位不符：{kind}")
        ids = FIELDS[kind].split()[:-1]
        if any(not isinstance(e[k], str) or not e[k].strip() for k in ids):
            raise ValueError("識別欄位需為非空字串")
        key = (kind, *(e[k] for k in ids))
        if key in seen:
            raise ValueError(f"同一目標重複變更，請先合併：{key}")
        seen.add(key)
        if kind == "staff_shortage":
            change = staffing(checker, data, e, at)
        elif kind.startswith("order_"):
            oid = e["order_id"]
            if oid not in data["orders"]:
                raise ValueError(f"查無工單 {oid}")
            targets.add(oid)
            order = data["orders"][oid]
            if kind == "order_quantity_change":
                delta = e["quantity_delta"]
                if type(delta) is not int or not delta or order["qty"] + delta <= 0:
                    raise ValueError("增減量須為非零整數，調整後數量必須大於零")
                change = dict(before=order["qty"], after=order["qty"] + delta)
                order["qty"] += delta
            else:
                due = minute(checker, e["due"])
                if due < at:
                    raise ValueError("新交期不得早於通報時間")
                change = dict(before=checker.ts(order["due"]), after=checker.ts(due))
                order["due"] = due
        elif kind == "machine_breakdown":
            p = e["press"]
            end = minute(checker, e["until"])
            if p not in data["press"] or end <= at:
                raise ValueError("機台不存在或復機時間不晚於通報")
            down = data["down"][p]
            if any(a < end and b > at for a, b, _ in down):
                raise ValueError("故障時段與既有停機重疊，請先確認停機區間")
            down.append((at, end, "故障"))
            fault = dict(id="custom", kind="機台故障", t=at, row={"機台": p})
            failures.append(fault)
            data["events"].append(fault)
            change = dict(start=batch["at"], end=e["until"])
        else:
            lot = data["lots"].get(e["lot"])
            arrival = minute(checker, e["arrival"])
            if not lot or lot["t"] < at or arrival <= lot["t"]:
                raise ValueError("請指定尚未到貨批號及較晚的到貨時間")
            supply = data["supply"][lot["mat"]]
            supply.remove((lot["t"], lot["qty"], "到貨"))
            change = dict(before=checker.ts(lot["t"]), after=checker.ts(arrival))
            lot["t"] = arrival
            supply.append((arrival, lot["qty"], "到貨"))
            supply.sort()
        impacts.append({**e, **change})
    event = dict(t=at, kind="自訂事件", row={"工單編號": next(iter(targets), "")
                 if len(targets) == 1 else "", "料號": ""})
    return event, impacts, failures, sorted(targets)
