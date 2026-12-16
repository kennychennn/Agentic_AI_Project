"""組員四：網頁資料匯出（src/ui/export_demo.py）。

網頁只顯示 docs/demo-data.js，所以這裡確認檔案裡的數字和組員二的存檔一致，
而且檔案是由目前的程式產生的。模型文字用錄下的回應重播，不需要安裝模型。
"""
import csv
import json
from pathlib import Path
import unittest

from src.ai.summary import CURING
from src.ui.export_demo import OUTPUT, Replay, build, minutes, to_script

PAGE = Path(__file__).parents[1] / "docs/index.html"


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = build(Replay())
        cls.steps = {s["id"]: s for s in cls.data["steps"]}

    def test_committed_file_is_up_to_date(self):
        self.assertEqual(OUTPUT.read_text("utf-8"), to_script(self.data),
                         "請執行 python3 -m src.ui.export_demo 重新產生網頁資料")

    def test_steps_follow_the_rescheduling_chain(self):
        self.assertEqual(list(self.steps), ["START", *(f"E{n:02}" for n in range(1, 11))])
        before = self.steps["START"]["recommended"]
        for step in self.data["steps"][1:]:
            self.assertEqual(step["base"], before)
            before = step["recommended"]

    def test_every_plan_matches_the_scheduler_output(self):
        for plan in self.data["plans"].values():
            with self.subTest(plan["source"]):
                prefix = CURING / plan["source"]
                with open(f"{prefix}.csv", encoding="utf-8-sig", newline="") as file:
                    rows = list(csv.DictReader(file))
                expected = [[r["機台"], r["工單編號"], int(r["數量"]), minutes(r["換線開始"]) if r["換線開始"] else None,
                             minutes(r["生產開始"]), minutes(r["生產結束"])] for r in rows]
                self.assertEqual(sorted(plan["batches"], key=str), sorted(expected, key=str))
                self.assertEqual(plan["kpi"], json.loads(Path(f"{prefix}_kpi.json").read_text("utf-8"))["KPI"])
                self.assertEqual(len(plan["orders"]), plan["kpi"]["工單數"])
                self.assertEqual(sum(o[7] == "準時" for o in plan["orders"]), plan["kpi"]["準時工單數"])

    def test_changes_match_the_scheduler_history(self):
        for record in json.loads((CURING / "events_stable/history.json").read_text("utf-8")):
            choice = self.steps[record["event"]]["choices"][0]
            moved = [n for n, (kind, changed) in choice["changes"].items() if changed and kind != "新增"]
            self.assertEqual(sorted(moved), sorted(record["modified_orders"]))
            self.assertEqual(choice["metrics"]["改動既有工單"], len(record["modified_orders"]))

    def test_e03_offers_distinct_options_without_picking_one(self):
        choices = self.steps["E03"]["choices"]
        self.assertEqual([c["label"] for c in choices], ["預設重排", "方案 A", "方案 B", "方案 C"])
        for choice in choices:
            self.assertTrue(choice["tradeoff"]["text"])
            self.assertIn(choice["tradeoff"]["source"], ("模型", "固定範本"))

    def test_lowest_delay_claim_agrees_with_the_table(self):
        choices = self.steps["E03"]["choices"]
        lowest = min(c["metrics"]["延遲總時數"] for c in choices)
        for choice in choices:
            if "延遲總時數最低" in choice["tradeoff"]["text"]:
                self.assertEqual(choice["metrics"]["延遲總時數"], lowest, choice["label"])

    def test_every_choice_has_drafts_for_both_readers(self):
        for step in self.data["steps"][1:]:
            for choice in step["choices"]:
                for reader in ("業務", "現場"):
                    part = choice["summary"][reader]
                    self.assertTrue(part["開頭"] and part["提醒"], (step["id"], choice["label"], reader))

    def test_messages_keep_original_text_and_flag_review(self):
        messages = self.data["messages"]
        self.assertEqual(len(messages), 18)
        self.assertEqual({m["step"] for m in messages if m["step"]}, {f"E{n:02}" for n in range(1, 11)})
        for message in messages:
            self.assertIn(message["status"], ("可重排", "需人工確認", "不需重排"))

    def test_missing_recording_falls_back_to_template(self):
        data = build(Replay({}), with_messages=False)
        part = data["steps"][1]["choices"][0]["summary"]["業務"]
        self.assertEqual(part["來源"], "固定範本")
        self.assertTrue(part["開頭"])
        self.assertEqual(data["plans"], self.data["plans"])


class PageTests(unittest.TestCase):
    """指標：使用者能看見建議並自行決定是否採用。"""
    def test_page_leaves_the_decision_to_the_user(self):
        page = PAGE.read_text("utf-8")
        for text in ("採用這個方案", "不會控制任何設備", "模擬資料", "草稿"):
            self.assertIn(text, page)

    def test_page_works_offline(self):
        page = PAGE.read_text("utf-8")
        for text in ("http://", "https://", "fetch("):
            self.assertNotIn(text, page)


if __name__ == "__main__":
    unittest.main()
