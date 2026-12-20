"""Adapter contract, authoritative data, isolation and simulated supervisor tests."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from threading import Barrier
import unittest
from unittest.mock import patch

from src.ui import decision_adapter as adapter
from src.ui.decision_engine import analyze_sensitivity, load_candidates

VIP, BAL, DELIVERY = "vip_first", "balanced", "delivery_first"
COST = dict(op="objective", value="change_min")
READ = dict(op="evaluate")


def update(**limits):
    return dict(op="patch", limits=limits)


def wire(action, revision=0, scenario="START", **extra):
    return json.dumps(dict(tool=adapter.TOOL, scenario=scenario, expected_revision=revision,
                           action=action, **extra))


def send(session, action=READ, revision=0, scenario="START", **extra):
    return adapter.evaluate_business_constraints(session, wire(action, revision, scenario, **extra))


class Decisions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Real snapshots from the course checker. Reuse immutable rows for race and mutation probes.
        cls.data = {s: load_candidates(s) for s in ("START", "E03")}

    def setUp(self):
        self.s = adapter.DecisionSession()
        loader = patch.object(adapter, "load_candidates", side_effect=self.data.__getitem__)
        self.source = loader.start()
        self.addCleanup(loader.stop)

    def test_initial_switches_and_rounding(self):
        for n, (pct, winners, minutes) in enumerate([
            ("95", ["stability_first"], 19575), ("97", [DELIVERY], 20070),
            ("97.5", [VIP, BAL], 22545), ("97.83", [], None), ("97.82", [VIP, BAL], 22545)
        ]):
            with self.subTest(pct=pct):
                act = update(overall_pct=pct)
                r = send(self.s, act if n else [COST, act], n)
                self.assertEqual((r["recommended_strategies"], r["min_change_min"]), (winners, minutes))
                self.assertEqual(r["revision"], n+1)
                self.assertIn([VIP, BAL], r["identical_schedules"])
                self.assertEqual("並列" in r["message"], len(winners) > 1)

    def test_e03_followup_and_clarification(self):
        s = adapter.DecisionSession("E03")
        r = send(s, dict(op="replace", limits=dict(overall_pct="95")), 0, "E03")
        self.assertEqual(r["feasible_count"], 3)
        r = send(s, update(a_pct="85"), 1, "E03")
        self.assertEqual(r["feasible_count"], 0)
        self.assertIn("93.10%", r["message"])
        self.assertIn("84.21%", r["message"])
        self.assertEqual(r["constraints"], dict(overall_pct="95", a_pct="85"))
        self.assertEqual(s.simulate_confirm(VIP, 2)["code"], "confirmation_required")
        self.assertEqual(send(s, {"op":"relax"}, 2, "E03"), r)
        for rev, pct in enumerate(("93", "93.10", "93.11"), 2):
            r = send(s, update(overall_pct=pct), rev, "E03")
            self.assertEqual(r["constraints"], dict(overall_pct=pct, a_pct="85"))
            self.assertEqual(r["feasible_candidates"], [] if rev == 4 else [VIP])
            for text in ("216/232", "17/19", "21,465"):
                self.assertIn(text, r["message"])
        ask = send(s, dict(op="clarify", field="metric"), 5, "E03")
        self.assertEqual(ask["constraints"], r["constraints"])
        self.assertEqual(ask["decision_status"], "clarify")
        self.assertFalse(ask["adoption_eligible"])
        self.assertIn("請指明", ask["message"])

    def test_switch_unsupported_and_recovery(self):
        send(self.s, [COST, update(overall_pct="97")])
        self.s.simulate_confirm(DELIVERY, 1)
        self.assertEqual(self.s.switch("L01", 2)["code"], "unsupported")
        self.assertFalse(self.s.can_download(DELIVERY, 2))
        self.assertNotIn("recommended_strategies", send(self.s, READ, 3, "L01"))
        r = self.s.switch("E03", 3)
        self.assertEqual((r["constraints"], r["objective"], r["parent_schedule"]),
                         ({}, None, "events_stable/E02"))
        self.assertIsNone(r["confirmed_strategy"])

    def test_drop_clear_and_objective(self):
        send(self.s, [COST, update(overall_pct="95", a_pct="85")])
        r = send(self.s, dict(op="drop", key="a_pct"), 1)
        self.assertEqual(r["constraints"], {"overall_pct":"95"})
        r = send(self.s, dict(op="clear"), 2)
        self.assertEqual((r["constraints"], r["objective"], r["feasible_count"]), ({}, "change_min", 5))
        self.assertEqual(send(self.s, dict(op="objective", value=None), 3)["decision_status"], "comparison")

    def test_replace_and_sensitivity(self):
        send(self.s, update(a_pct="98"))
        r = send(self.s, [COST, dict(op="replace", limits={"overall_pct":"97.83"})], 1)
        self.assertNotIn("a_pct", r["constraints"])
        for axis in ("a_pct", "overall_pct"):
            x = send(self.s, dict(op="sensitivity", axis=axis), 2)
            self.assertEqual(x["bands"], analyze_sensitivity(self.data["START"], r["constraints"], axis))
            self.assertEqual(x["bands"][-1]["feasible_count"], 0)
            self.assertEqual(x["revision"], 2)

    def test_invalid_envelope(self):
        for field in ("KPI", "recommended_strategies", "adoption_eligible", "confirmation", "candidate_set_id"):
            self.assertEqual(send(self.s, **{field: True})["code"], "bad_input")
        self.assertEqual(send(self.s, scenario="E03")["code"], "stale")
        self.assertEqual(send(self.s, scenario="L01")["code"], "unsupported")
        self.assertFalse(self.source.called)

    def test_duplicate_keys_before_decode(self):
        for raw in ('{"tool":"x","tool":"y"}', '{"a":[{"a_pct":"85","a_pct":"0"}]}'):
            self.assertEqual(adapter.evaluate_business_constraints(self.s, raw)["code"], "duplicate")

    def test_bad_json(self):
        for raw in (b'\xff', '{', '[]', None, {}, ' '*8200):
            self.assertEqual(adapter.evaluate_business_constraints(self.s, raw)["code"], "bad_input")

    def test_numeric_contract(self):
        for v in (None, True, False, 97, -1, "-1", "100.01", "0.0000001", "", " ",
                  "97%", "1e2", "1"*100, float("nan"), float("inf"), [], {}):
            with self.subTest(v=v):
                self.assertEqual(send(self.s, update(overall_pct=v))["code"], "bad_input")
        for act in (update(max_late=True), update(require_full=1), update(max_modified=10**15),
                    update(max_change_min="1000000000"), update(fake=1), update()):
            self.assertEqual(send(self.s, act)["code"], "bad_input")
        self.assertFalse(self.source.called)

    def test_bad_revisions(self):
        for n in (True, False, -1, 1.0, None, "0", 2**64):
            self.assertEqual(send(self.s, revision=n)["code"], "bad_input")
        self.assertEqual(send(self.s, revision=1)["code"], "stale")

    def test_model_cannot_grant(self):
        for op in ("confirm", "adopt", "cancel_adoption", "download", "write_schedule", "switch"):
            self.assertEqual(send(self.s, dict(op=op))["code"], "bad_input")
        self.assertFalse(self.s.can_download(VIP, 0))

    def test_transaction_rejects_partial_and_duplicate_writes(self):
        before = send(self.s)
        for actions in ([COST, update(a_pct=None)], [update(a_pct="80"), update(a_pct="90")],
                        [COST, dict(op="objective", value="invalid")], [COST, READ], [],
                        [dict(op="clear"), update(a_pct="80")], [dict(op="objective", value="fake")]):
            self.assertEqual(send(self.s, actions)["decision_status"], "error")
            self.assertEqual(send(self.s), before)

    def test_missing_duplicate_unknown_and_extra(self):
        rows = self.data["START"]
        for bad in (rows[:1], rows[:-1]+rows[:1], rows+rows[:1],
                    rows[:-1]+(replace(rows[-1], strategy="manual"),)):
            self.source.side_effect = lambda scene: bad
            r = send(self.s)
            self.assertEqual(r["code"], "source_invalid")
            self.assertNotIn("recommended_strategies", r)

    def test_cross_run_event_revision_and_missing_data(self):
        rows = self.data["START"]
        for changes in (dict(run="E03_45_120"), dict(scenario="E03"), dict(revision="f"*64),
                        dict(on=None), dict(modified=None), dict(schedule_sha="fake"), dict(source="other")):
            self.source.side_effect = lambda scene: (replace(rows[0], **changes), *rows[1:])
            self.assertEqual(send(self.s)["code"], "source_invalid")
        self.source.side_effect = lambda scene: self.data["E03"]
        self.assertEqual(send(self.s)["code"], "source_invalid")

    def test_equal_sha_distinct_strategies(self):
        r = send(self.s, [COST, update(overall_pct="97.5")])
        self.assertEqual(r["recommended_strategies"], [VIP, BAL])
        self.assertEqual(r["feasible_count"], 2)

    def test_confirmation_cancel_and_switch_strategy(self):
        send(self.s)
        self.assertFalse(self.s.can_download(VIP, 0))
        self.s.simulate_confirm(VIP, 0)
        self.assertTrue(self.s.can_download(VIP, 1))
        self.assertFalse(self.s.can_download(BAL, 1))
        self.s.simulate_confirm(BAL, 1)
        self.assertFalse(self.s.can_download(VIP, 2))
        self.assertTrue(self.s.can_download(BAL, 2))
        self.s.cancel(2)
        self.assertFalse(self.s.can_download(BAL, 3))
        self.s.simulate_confirm(BAL, 3)
        self.assertTrue(self.s.can_download(BAL, 4))

    def test_restore_old_value_cannot_replay(self):
        send(self.s, update(overall_pct="97"))
        self.s.simulate_confirm(DELIVERY, 1)
        self.assertTrue(self.s.can_download(DELIVERY, 2))
        send(self.s, update(overall_pct="95"), 2)
        send(self.s, update(overall_pct="97"), 3)
        self.assertFalse(self.s.can_download(DELIVERY, 4))
        self.assertEqual(self.s.simulate_confirm(VIP, 2)["code"], "stale")

    def test_goal_change_or_pending_revokes(self):
        send(self.s)
        self.s.simulate_confirm(VIP, 0)
        self.assertIsNone(send(self.s, COST, 1)["confirmed_strategy"])
        self.s.simulate_confirm(VIP, 2)
        self.assertFalse(send(self.s, dict(op="clarify", field="value"), 3)["adoption_eligible"])
        self.assertFalse(self.s.can_download(VIP, 4))

    def test_source_change_invalidates(self):
        send(self.s)
        self.s.simulate_confirm(VIP, 0)
        self.source.side_effect = lambda scene: tuple(replace(c, revision="f"*64) for c in self.data[scene])
        self.assertFalse(self.s.can_download(VIP, 1))
        self.assertIsNone(send(self.s, READ, 2)["confirmed_strategy"])

    def test_changed_batch_digest_requires_refresh(self):
        send(self.s)
        self.source.side_effect = lambda scene: tuple(replace(c, schedule_sha="1"*64) for c in self.data[scene])
        self.assertEqual(send(self.s, update(a_pct="80"))["code"], "stale")
        self.assertEqual(send(self.s, READ, 1)["constraints"], {})

    def test_source_failure_revokes(self):
        send(self.s)
        self.s.simulate_confirm(VIP, 0)
        self.source.side_effect = FileNotFoundError("private")
        r = send(self.s, READ, 1)
        self.assertEqual(r["code"], "source_invalid")
        self.assertNotIn("private", str(r))
        self.assertFalse(self.s.can_download(VIP, 2))

    def test_response_is_not_authority(self):
        r = send(self.s, update(overall_pct="99"))
        r["constraints"].clear()
        r["feasible_candidates"].append(VIP)
        r["confirmed_strategy"] = VIP
        self.assertEqual(self.s.simulate_confirm(VIP, 1)["code"], "confirmation_required")
        self.assertFalse(self.s.can_download(VIP, 1))

    def test_two_tabs_one_version(self):
        gate = Barrier(2)
        def tab(pct):
            gate.wait(timeout=5)
            return send(self.s, update(overall_pct=pct))
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(tab, ("95", "97")))
        self.assertCountEqual([r.get("code", "ok") for r in replies], ["ok","stale"])
        self.assertEqual(send(self.s, READ, 1)["revision"], 1)

    def test_parallel_sessions_and_ticket_copy(self):
        other = adapter.DecisionSession()
        gate = Barrier(2)
        def parallel(session, pct):
            gate.wait(timeout=5)
            return send(session, [COST, update(overall_pct=pct)])
        with ThreadPoolExecutor(2) as pool:
            left = pool.submit(parallel, self.s, "97")
            right = pool.submit(parallel, other, "95")
            self.assertEqual(left.result()["recommended_strategies"], [DELIVERY])
            self.assertEqual(right.result()["recommended_strategies"], ["stability_first"])
        self.s.simulate_confirm(DELIVERY, 1)
        other.cancel(1)
        self.assertFalse(other.can_download(DELIVERY, 2))
        # Simulate ticket transplantation even when all public state matches.
        other._state = replace(self.s._state, session_id=other._state.session_id)
        self.assertFalse(other.can_download(DELIVERY, 2))
        send(other, dict(op="clear"), 2)
        self.assertTrue(self.s.can_download(DELIVERY, 2))

    def test_no_model_or_shared_response(self):
        r = send(self.s, [COST, update(overall_pct="97")])
        self.assertIn("交期優先", r["message"])
        self.assertIn("20,070", r["message"])
        self.assertEqual(r, send(self.s, READ, 1))
        self.assertEqual(json.loads(json.dumps(r, allow_nan=False)), r)

    def test_event_time_survives_goal_change(self):
        send(self.s, update(overall_pct="97"))
        send(self.s, dict(op="clarify", field="event_time"), 1)
        result = send(self.s, COST, 2)
        confirm = self.s.simulate_confirm(DELIVERY, 3)
        self.assertEqual((result["pending"], result["adoption_eligible"],
                          confirm.get("confirmed_strategy"), self.s.can_download(DELIVERY, 4)),
                         ("event_time", False, None, False))

    def test_only_trusted_resolution(self):
        for field in adapter.QUESTIONS:
            s = adapter.DecisionSession()
            send(s, update(overall_pct="97"))
            s.simulate_confirm(DELIVERY, 1)
            send(s, dict(op="clarify", field=field), 2)
            for rev, action in enumerate([COST, update(overall_pct="95"), dict(op="clear"),
                                          dict(op="clarify", field="metric")], 3):
                r = send(s, action, rev)
                self.assertEqual((r["pending"], r["adoption_eligible"]), (field, False))
                self.assertFalse(s.can_download(VIP, rev+1))
            self.assertEqual(send(s, {"op":"dismiss_pending"}, 7)["code"], "bad_input")
            if field in ("scenario", "event_time"):
                self.assertEqual(s.resolve(field, COST, 7)["code"], "bad_input")
                r = s.switch("E03", 7) if field == "scenario" else s.dismiss_pending(7)
            else:
                r = s.resolve(field, COST if field == "objective" else update(overall_pct="96"), 7)
            self.assertIsNone(r["pending"])
            self.assertIsNone(r["confirmed_strategy"])
            self.assertFalse(s.can_download(DELIVERY, 8))

    def test_wrong_or_stale_answer(self):
        send(self.s, update(a_pct="85"))
        send(self.s, dict(op="clarify", field="value"), 1)
        self.assertEqual(self.s.resolve("value", update(overall_pct="95"), 2)["code"], "bad_input")
        self.assertEqual(self.s.dismiss_pending(1)["code"], "stale")
        self.assertEqual(self.s.context()["pending"], "value")
