"""Serial schedule generation with finite molds, people, stock and downtime."""
from collections import Counter, defaultdict
from math import ceil

from .resources import Calendar


class Problem:
    def __init__(self, checker, data, frozen=(), now=0):
        self.data = data
        self.horizon = checker.H
        self.now = int(now)
        self.orders = data["orders"]
        self.sku = data["sku"]
        self.frozen = sorted(frozen, key=lambda r: r["ps"])
        self.change = {(a, b): checker.changeover(data, a, b)
                       for a in self.sku for b in self.sku}
        self.eligible = {s: [p for p in data["press"] if checker.compatible(data, p, s)]
                         for s in self.sku}
        self.bom = {}
        for sku in self.sku:
            units = defaultdict(float)
            for m, u in data["bom"][sku]:
                units[m] += u
            self.bom[sku] = tuple(units.items())
        booked = Counter()
        for row in self.frozen:
            booked[row["order"]] += row["qty"]
        self.pending = {o: d["qty"] - booked[o] for o, d in self.orders.items()
                        if d["qty"] > booked[o]}

    def minutes(self, sku, qty):
        spec = self.sku[sku]
        return ceil(ceil(qty / spec["per"]) * spec["cycle"])

    def score(self, rows):
        done = Counter()
        ends = Counter()
        last = {p: d["sku"] for p, d in self.data["init"].items()}
        mold = minutes = 0
        scrap = []
        for r in sorted(rows, key=lambda r: r["ps"]):
            p, o, s = r["press"], r["order"], r["sku"]
            code, setup = self.change[last[p], s]
            last[p] = s
            mold += code in ("CU_MOLD", "CU_MOLD_RIM")
            scrap.append((p, r["ps"], self.data["co"][code]["scrap"] * self.sku[s]["weight"]))
            minutes += setup
            ends[o] = max(ends[o], r["pe"])
            done[o] += r["qty"]
        missing = a_late = late = delay = 0
        for o, d in self.orders.items():
            gap = max(0, d["qty"] - done[o])
            missing += gap
            if gap or ends[o] > d["due"]:
                a_late += d["prio"] == "A"
                late += 1
                if not gap:
                    delay += round((ends[o] - d["due"]) / 60, 1)
        kg = sum(x[2] for x in sorted(scrap))
        return missing, a_late, late, round(delay, 1), mold, round(kg, 1), minutes


class Decoder:
    def __init__(self, problem):
        self.problem = problem
        self.calendar = Calendar(problem.data, problem.horizon)
        self.rows = []
        self.gaps = defaultdict(list)
        self.tail = {p: (max(problem.now, ceil(d["ready"])), d["sku"])
                     for p, d in problem.data["init"].items()}
        for row in problem.frozen:
            start = row["cs"] if row["cs"] is not None else row["ps"]
            self.add(row, frozen=start < problem.now)

    def add(self, row, frozen=False):
        p, s = row["press"], row["sku"]
        clock, previous = self.tail[p]
        gap_index = row.pop("_gap", None)
        if gap_index is not None:
            clock, previous, end, next_sku, next_setup = self.gaps[p].pop(gap_index)
            self.gaps[p].append((row["pe"], s, end, next_sku, next_setup))
        else:
            self.tail[p] = (max(self.problem.now, int(row["pe"])), s)
        _, setup = self.problem.change[previous, s]
        start = row["cs"] if setup else row["ps"]
        if not frozen and start > clock:
            self.gaps[p].append((clock, previous, start, s, setup))
        self.calendar.book(row, self.problem.sku[s]["family"], self.problem.bom[s], int(setup))
        self.rows.append(row)

    def openings(self, press, sku, duration, ready):
        # Insertion is safe if the following batch keeps its reserved setup.
        for index, (t, prev, end, nxt, setup) in enumerate(self.gaps[press]):
            if max(t, ready) + duration <= end and self.problem.change[sku, nxt][1] == setup:
                yield t, prev, end, index
        yield (*self.tail[press], self.problem.horizon, -1)

    def candidate(self, order, qty, setup_bias):
        problem = self.problem
        d = problem.orders[order]
        sku = d["sku"]
        family = problem.sku[sku]["family"]
        if not problem.data["mold"].get(family):
            return None
        ready = self.calendar.ready(problem.bom[sku], qty)
        duration = problem.minutes(sku, qty)
        if ready + duration > problem.horizon:
            return None
        choices = []
        for p in problem.eligible[sku]:
            for clock, previous, until, index in self.openings(p, sku, duration, ready):
                setup = int(problem.change[previous, sku][1])
                earliest = max(clock, ceil(d["release"]))
                if earliest + setup + duration > until:
                    continue
                ps = self.calendar.first_slot(p, family, earliest, ready, setup, duration)
                if ps is None or ps + duration > until:
                    continue
                end = ps + duration
                # Preserve versatile medium presses for LT/AT tires when possible.
                flexibility = len(problem.data["press"][p]["types"]) - 1
                cost = end + setup_bias * setup + 60 * flexibility
                choices.append((max(0, end - d["due"]), cost, setup, end, p, ps, index))
        if not choices:
            return None
        _, _, setup, end, p, ps, index = min(choices)
        return dict(press=p, order=order, sku=sku, qty=qty, _gap=index if index >= 0 else None,
                    cs=ps - setup if setup else None,
                    ps=ps, pe=end)

    def largest_fit(self, order, remaining, bias):
        # A smaller batch fits any slot that accepts a larger one.
        low, high, best = 1, remaining - 1, None
        while low <= high:
            qty = (low + high) // 2
            row = self.candidate(order, qty, bias)
            if row is None:
                high = qty - 1
            else:
                best = row
                low = qty + 1
        if best and best["qty"] > 1 and best["qty"] % 2:
            best = self.candidate(order, best["qty"] - 1, bias)
        return best

    def decode(self, sequence, bias, batch_limit):
        for o in sequence:
            d = self.problem.orders[o]
            remaining = self.problem.pending[o]
            while remaining:
                qty = min(remaining, batch_limit)
                row = self.candidate(o, qty, bias)
                if row is None:
                    row = self.largest_fit(o, qty, bias)
                    if row is None:
                        break
                elif qty >= 80 and row["pe"] > d["due"]:
                    # Split when parallel molds or an earlier material lot can help.
                    half = 2 * (qty // 4)
                    first = self.candidate(o, half, bias)
                    family = self.problem.sku[d["sku"]]["family"]
                    parallel = len(self.problem.data["mold"][family]) > 1
                    if first and (first["ps"] < row["ps"] or
                                  (parallel and first["pe"] <= d["due"])):
                        row = first
                self.add(row)
                remaining -= row["qty"]
        return self.rows
