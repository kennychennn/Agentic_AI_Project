"""Multi-start construction and variable neighborhoods on dispatch priorities."""
from collections import Counter
from dataclasses import dataclass
from random import Random

from .decoder import Decoder


@dataclass
class Solution:
    sequence: tuple
    bias: float
    batch_limit: int
    rows: list
    score: tuple


def starts(problem):
    orders = problem.orders
    pending = problem.pending
    sku = {o: orders[o]["sku"] for o in pending}
    family = {o: problem.sku[s]["family"] for o, s in sku.items()}
    duration = {o: problem.minutes(sku[o], q) for o, q in pending.items()}
    due = {o: orders[o]["due"] for o in pending}
    urgent = {o: orders[o]["prio"] == "A" for o in pending}
    scarcity = {o: len(problem.eligible[sku[o]]) * len(problem.data["mold"][family[o]])
                for o in pending}
    first = {}
    for o, f in family.items():
        first[f] = min(first.get(f, float("inf")), due[o])
    rules = [
        ("EDD", lambda o: due[o], 0, 100000),
        ("A優先", lambda o: (not urgent[o], due[o]), 2, 200),
        ("寬裕時間", lambda o: due[o] - duration[o] - urgent[o] * 2880, 3, 160),
        ("短工時", lambda o: (not urgent[o], duration[o]), 3, 240),
        ("模具族", lambda o: (first[family[o]], family[o], sku[o], due[o]), 4, 200),
        ("稀缺資源", lambda o: (scarcity[o], due[o] - duration[o]), 2, 160),
        ("交期分組", lambda o: ((due[o] - urgent[o] * 4320) // 2880,
                                family[o], sku[o], due[o]), 5, 160),
        ("提前大單", lambda o: due[o] - 1.5 * duration[o] - urgent[o] * 4320, 6, 120),
    ]
    for name, key, bias, limit in rules:
        yield name, tuple(sorted(pending, key=lambda o: (key(o), o))), bias, limit
    # Pull related jobs forward by a bounded amount instead of grouping the
    # entire fortnight. Long jobs and OE deadlines keep their urgency.
    for window, bias, limit in [(1440, 6, 200), (2880, 8, 240), (4320, 10, 160)]:
        def key(o):
            target = max(first[family[o]], due[o] - window)
            return (target - 2880 * urgent[o], family[o], sku[o], due[o], o)
        yield f"族群提前{window // 1440}日", tuple(sorted(pending, key=key)), bias, limit


def neighbor(problem, solution, k, rng):
    seq = list(solution.sequence)
    bias, limit = solution.bias, solution.batch_limit
    done, ends = Counter(), Counter()
    for r in solution.rows:
        o = r["order"]
        done[o] += r["qty"]
        ends[o] = max(ends[o], r["pe"])
    orders = problem.orders
    missing = [o for o in seq if done[o] < orders[o]["qty"]]
    late = [o for o in seq if ends[o] > orders[o]["due"]]
    a_late = [o for o in late if orders[o]["prio"] == "A" and
              problem.minutes(orders[o]["sku"], problem.pending[o]) <=
              (orders[o]["due"] - problem.now) *
              len(problem.data["mold"][problem.sku[orders[o]["sku"]]["family"]])]
    focus = missing or (a_late if rng.random() < 0.5 else []) or late or seq
    o = rng.choice(focus)
    i = seq.index(o)
    if k == 0:  # Promote an unfinished or late order.
        seq.insert(rng.randrange(i + 1), seq.pop(i))
    elif k == 1:  # Swap dispatch priorities.
        j = rng.randrange(len(seq))
        seq[i], seq[j] = seq[j], seq[i]
    elif k == 2:  # Consolidate a family, keeping different orders traceable.
        def family(x):
            return problem.sku[orders[x]["sku"]]["family"]
        f = family(rng.choice(seq))
        block = [x for x in seq if family(x) == f]
        seq = [x for x in seq if family(x) != f]
        block.sort(key=lambda x: (orders[x]["sku"], orders[x]["due"]))
        j = rng.randrange(len(seq) + 1)
        seq[j:j] = block
    elif k == 3:  # Change lot size or press choice.
        if rng.random() < 0.5:
            limit = rng.choice([80, 120, 160, 200, 300, 100000])
        else:
            bias = rng.choice([0, 1, 2, 4, 8, 12])
    else:  # Shake a window, then repair via the finite-capacity decoder.
        lo = max(0, i - rng.randint(5, 30))
        block = seq[lo:i + 1]
        rng.shuffle(block)
        seq[lo:i + 1] = block
    return tuple(seq), bias, limit


def solve(problem, iterations=120, seed=42, *, objective=None):
    """Use the same ordering for initial solutions and every VNS acceptance."""
    evaluate = problem.score if objective is None else objective
    rng = Random(seed)
    trace, seen = [], set()

    def generate(seq, bias, limit, label):
        seen.add((seq, bias, limit))
        rows = Decoder(problem).decode(seq, bias, limit)
        score = evaluate(rows)
        trace.append(dict(move=label, score=score, bias=bias, batch_limit=limit))
        return Solution(seq, bias, limit, rows, score)

    pool = [generate(seq, bias, limit, name)
            for name, seq, bias, limit in starts(problem)]
    greedy = pool[0]
    pool.sort(key=lambda s: s.score)
    best = pool[0]
    if not best.sequence:
        return greedy, best, trace
    # Alternate between three promising starts, increasing k after a failed move.
    levels = [0, 0, 0]
    for step in range(iterations):
        index = step % len(levels)
        current = pool[index]
        k = levels[index]
        candidate = neighbor(problem, current, k, rng)
        levels[index] = (k + 1) % 5
        if candidate in seen:
            continue
        trial = generate(*candidate, f"N{k + 1}")
        if trial.score < current.score:
            pool[index] = trial
            levels[index] = 0
            if trial.score < best.score:
                best = trial
    return greedy, best, trace
