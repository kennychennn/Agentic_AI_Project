"""組員三：對話回報轉成自訂事件的測試。用假的語言模型，確認抄錯或編造的欄位不會送進排程。"""
from datetime import datetime
import unittest

from src.ai.messages import Catalog
from src.ai.reports import _ITEM, parse_report

NOW = "2026-12-14 12:00"
CATALOG = Catalog(skus={}, presses=frozenset({"C03", "C08"}), lots={"LOT0023": datetime(2026, 12, 16, 7)},
                  orders={"WO26120045": {"料號": "S1", "數量": 120, "需求完工時間": datetime(2026, 12, 19, 15)}})


class Model:
    def __init__(self, *items):
        self.items = [{**dict.fromkeys(_ITEM), **i} for i in items]

    def chat_json(self, *args):
        return {"summary": "", "items": self.items}


def parse(text, *items, batches=()):
    return parse_report(text, NOW, Model(*items), CATALOG, batches)


class ReportTests(unittest.TestCase):
    def events(self, text, *items, **kwargs):
        found = parse(text, *items, **kwargs)
        self.assertIsNotNone(found["event"], found)
        return found["event"]["batch"]["events"]

    def test_two_machines_in_one_sentence(self):
        found = self.events("C03 和 C08 同時故障，都要修六小時", {"type": "machine_breakdown", "press": "C03", "hours": 6},
                            {"type": "machine_breakdown", "press": "C08", "hours": 6})
        self.assertEqual(found, [{"type": "machine_breakdown", "press": p, "until": "2026-12-14 18:00"} for p in ("C03", "C08")])

    def test_quantity_changes_are_computed_by_program(self):
        for text, change, amount, delta in (("追加 200 條", "增加", 200, 200), ("砍掉 50 條", "減少", 50, -50),
                                            ("只要 50 條", "改成", 50, -70)):
            found = self.events(f"WO26120045 {text}", {"type": "order_quantity_change", "order_id": "WO26120045",
                                                       "change": change, "quantity": amount})
            self.assertEqual(found[0]["quantity_delta"], delta, text)

    def test_due_date_can_move_both_ways(self):
        for text, time, word in (("12/17 12:00", "2026-12-17 12:00", "提前"), ("12/22 15:00", "2026-12-22 15:00", "延後")):
            event = parse(f"WO26120045 交期改到 {text}", {"type": "order_due_change", "order_id": "WO26120045", "time": time})["event"]
            self.assertIn(word, event["標題"])

    def test_day_words_decide_the_shift_date(self):
        item = {"type": "staff_shortage", "shift": "夜班", "role": "operator", "people": 2}
        for word, date in (("今晚", "2026-12-14"), ("明天", "2026-12-15"), ("12/18 ", "2026-12-18")):
            self.assertEqual(self.events(f"{word}夜班少兩位操作員", item)[0]["date"], date)

    def test_shift_is_taken_from_the_added_answer(self):
        item = {"type": "staff_shortage", "shift": "晚班", "role": "operator", "people": 3}
        self.assertEqual(self.events("今天晚班有三個人請假；夜班，操作員", item)[0]["shift"], "夜班")
        self.assertIn("中班", parse("今天晚班有 3 位操作員請假", item)["questions"][0])

    def test_more_people_absent_from_the_same_shift_adds_up(self):
        before = {"at": NOW, "events": [{"type": "staff_shortage", "date": "2026-12-14", "shift": "夜班",
                                         "role": "operator", "reduction": 2}]}
        found = self.events("今晚夜班又有 1 位操作員請假", {"type": "staff_shortage", "shift": "夜班", "role": "operator",
                                                "people": 1}, batches=[before])
        self.assertEqual(found[0]["reduction"], 3)

    def test_invented_values_are_asked_not_used(self):
        for text, item, question in (
                ("有機台故障要修 6 小時", {"type": "machine_breakdown", "press": "C03", "hours": 6}, "哪一台機台"),
                ("C03 故障", {"type": "machine_breakdown", "press": "C03", "hours": 4}, "要停幾小時"),
                ("WO26120045 要追加", {"type": "order_quantity_change", "order_id": "WO26120045", "change": "增加",
                                   "quantity": 100}, "幾條"),
                ("夜班有 2 人請假", {"type": "staff_shortage", "shift": "夜班", "role": "operator", "people": 2}, "換模技術員"),
                ("WO26120045 交期改到 12/17", {"type": "order_due_change", "order_id": "WO26120045",
                                          "time": "2026-12-17 15:00"}, "幾點")):
            found = parse(text, item)
            self.assertIsNone(found["event"], text)
            self.assertIn(question, "；".join(found["questions"]), text)

    def test_impossible_values_are_rejected(self):
        for text, item, problem in (
                ("C99 故障要修 3 小時", {"type": "machine_breakdown", "press": "C99", "hours": 3}, "查無硫化機 C99"),
                ("WO1 追加 5 條", {"type": "order_quantity_change", "order_id": "WO1", "change": "增加", "quantity": 5}, "查無工單"),
                ("WO26120045 減少 120 條", {"type": "order_quantity_change", "order_id": "WO26120045", "change": "減少",
                                        "quantity": 120}, "人工處理"),
                ("LOT0023 12/15 07:00 才到", {"type": "material_delay", "lot_id": "LOT0023", "time": "2026-12-15 07:00"}, "沒有比原定")):
            found = parse(text, item)
            self.assertIsNone(found["event"], text)
            self.assertIn(problem, "；".join(found["problems"]), text)

    def test_unknown_or_unsupported_is_never_called_harmless(self):
        for items in ([{"type": "unsupported"}], [{"type": "whatever"}], [],
                      [{"type": "machine_breakdown", "press": "C03", "hours": 6}, {"type": "unsupported"}]):
            found = parse("C03 故障 6 小時，而且停電", *items)
            self.assertTrue(found["unsupported"])
            self.assertIsNone(found["event"])


if __name__ == "__main__":
    unittest.main()
