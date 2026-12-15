"""Shared resources. All time intervals are half-open, in minutes from T0."""
from bisect import bisect_right
from collections import defaultdict
from math import ceil

SHIFT = 480


class Capacity:
    """Track changes in available units and cache saturated time intervals."""

    def __init__(self, changes):
        self.delta = defaultdict(int)
        for t, change in changes:
            self.delta[t] += change
        self.blocked = None

    def reserve(self, start, end):
        self.delta[start] -= 1
        self.delta[end] += 1
        self.blocked = None

    def intervals(self, horizon):
        if self.blocked is None:
            left = available = 0
            self.blocked = []
            for t in sorted(self.delta):
                if not available and left < t:
                    self.blocked.append((left, t))
                available += self.delta[t]
                if available < 0:
                    raise ValueError(f"共享資源在第 {t} 分鐘超額")
                left = t
            if not available and left < horizon:
                self.blocked.append((left, horizon))
        return self.blocked


class Stock:
    """An earlier insertion must leave stock for all previously booked batches."""

    def __init__(self, supply):
        self.balance = defaultdict(float)
        for t, qty, _ in supply:
            self.balance[ceil(t)] += qty
        self.cache = None

    def reserve(self, t, qty):
        self.balance[t] -= qty
        self.cache = None

    def ready(self, qty, horizon):
        # Find the first time with sufficient stock through the end of the plan.
        if self.cache is None:
            times = sorted(self.balance)
            total = 0.0
            values = []
            for t in times:
                total += self.balance[t]
                values.append(total)
            for i in range(len(values) - 2, -1, -1):
                values[i] = min(values[i], values[i + 1])
            self.cache = (times, values)
        times, values = self.cache
        i = bisect_right(values, qty - 1e-7)
        return times[i] if i < len(times) else horizon


def conflict_end(intervals, start, end):
    for a, b in intervals:
        if a >= end:
            break
        if b > start:
            return b
    return None


class Calendar:
    def __init__(self, data, horizon):
        self.horizon = horizon
        self.molds = {f: Capacity((ceil(t), 1) for t in times)
                      for f, times in data["mold"].items()}
        cap = data["crew_cap"]
        self.crew = Capacity((i * SHIFT, n - cap.get(i - 1, 0)) for i, n in cap.items())
        self.run = defaultdict(set)
        self.op_cap = data["op_cap"]
        self.stock = {m: Stock(s) for m, s in data["supply"].items()}
        self.down = {p: sorted((int(a), ceil(b)) for a, b, _ in data["down"].get(p, []))
                     for p in data["press"]}

    def ready(self, bom, qty):
        return max((self.stock[m].ready(u * qty, self.horizon) for m, u in bom), default=0)

    def first_slot(self, press, family, earliest, ready, setup, duration):
        """Advance directly to the next resource boundary after a collision."""
        start = max(earliest, ready - setup)
        mold = self.molds[family].intervals(self.horizon)
        crew = self.crew.intervals(self.horizon) if setup else ()
        while start + setup + duration <= self.horizon:
            ps = start + setup
            end = ps + duration
            resume = (conflict_end(self.down[press], start, end)
                      or conflict_end(mold, start, end)
                      or conflict_end(crew, start, ps))
            if resume is not None:
                start = resume
                continue
            # R11 counts distinct presses used over the whole shift.
            for shift in range(ps // SHIFT, (end - 1) // SHIFT + 1):
                active = self.run[shift]
                if press not in active and len(active) >= self.op_cap[shift]:
                    start = (shift + 1) * SHIFT - setup
                    break
            else:
                return ps
        return None

    def book(self, row, family, bom, setup):
        cs, ps, pe = row["cs"], row["ps"], row["pe"]
        if setup:
            self.crew.reserve(cs, cs + setup)
        self.molds[family].reserve(cs if setup else ps, pe)
        for shift in range(ps // SHIFT, (pe - 1) // SHIFT + 1):
            self.run[shift].add(row["press"])
        for mat, unit in bom:
            self.stock[mat].reserve(ps, unit * row["qty"])
