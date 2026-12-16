"""組員三：重排變更摘要（src/ai/summary.py）。

差異由程式計算，用組員二存檔的 E01～E10 重排結果核對。CI 沒有模型，所以模型用固定回應代替。
"""
import json
import unittest

from src.ai.llm import ModelError
from src.ai.summary import CURING, check_text, find_changes, load_events, load_plan, summarize

STABLE = CURING / "events_stable"


def steps():
    """依序回傳（事件編號, 差異, 組員二的紀錄）。"""
    events = load_events()
    before = load_plan(CURING / json.loads((CURING / "comparison.json").read_text("utf-8"))["selected"])
    for record in json.loads((STABLE / "history.json").read_text("utf-8")):
        after = load_plan(STABLE / record["event"])
        yield record["event"], find_changes(before, after, events[record["event"]]), record
        before = after


class FakeClient:
    """回傳固定文字，並記下收到的內容。"""
    def __init__(self, *texts):
        self.texts, self.prompts = list(texts), []

    def chat_json(self, system, user, schema):
        self.prompts.append(user)
        text = self.texts.pop(0)
        if isinstance(text, Exception):
            raise text
        return {"summary": text}


class ChangeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.steps = {name: (facts, record) for name, facts, record in steps()}

    def order(self, event, number):
        return next(o for o in self.steps[event][0]["工單"] if o["工單編號"] == number)

    def test_counts_match_the_scheduler_records(self):
        self.assertEqual(len(self.steps), 10)
        for name, (facts, record) in self.steps.items():
            with self.subTest(event=name):
                count = facts["張數"]
                self.assertEqual(count["既有工單異動"], len(record["modified_orders"]))
                self.assertEqual(count["新增"], len(record["added_orders"]))
                imminent = {o["工單編號"] for o in facts["工單"] if o["近期"] and o["變動"] != "新增"}
                self.assertEqual(imminent, set(record["imminent_changes"]))
                self.assertEqual(facts["KPI"]["準時工單數"][1], record["kpi"]["準時工單數"])

    def test_breakdown_moves_one_order_to_other_presses(self):
        order = self.order("E02", "WO26120025")
        self.assertEqual((order["變動"], order["延遲小時"]), ("轉為延遲", 207.8))
        self.assertEqual((order["原機台"], order["新機台"]), (["C12"], ["C10", "C16"]))
        self.assertEqual(self.order("E02", "WO26120221")["變動"], "其他調整")

    def test_floor_sees_only_work_that_is_not_finished(self):
        """故障前已完成的批次會被截斷，班表上算有變，但現場不用再處理。"""
        now = self.steps["E02"][1]["time"]
        for order in self.steps["E02"][0]["工單"]:
            for batch in order["新批次"]:
                self.assertGreater(batch["生產結束"], now)

    def test_event_order_is_kept_even_if_schedule_did_not_change(self):
        order = self.order("E06", "WO26120007")
        self.assertTrue(order["事件工單"])
        self.assertEqual((order["需求完工時間"], order["狀態"]), ("2026-12-21 15:00", "準時"))
        self.assertEqual(self.steps["E06"][0]["張數"]["既有工單異動"], 0)


class SummaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.facts = {name: facts for name, facts, _ in steps()}

    def test_missed_rush_order_comes_first_and_is_stated_plainly(self):
        result = summarize(self.facts["E01"])
        first = result["業務"]["明細"][0]
        self.assertIn("WO2612R001", first)
        self.assertIn("趕不上交期", first)
        self.assertIn("205.5", first)

    def test_long_lists_are_cut_but_the_rest_is_counted(self):
        result = summarize(self.facts["E04"])
        self.assertEqual(len(result["業務"]["明細"]), 5)
        self.assertIn("48 張", result["業務"]["其餘"])      # 45 張轉為延遲 + 8 張延遲更久 - 列出的 5 張
        self.assertLessEqual(len(result["現場"]["明細"]), 5)

    def test_every_late_priority_a_order_is_listed(self):
        facts = json.loads(json.dumps(self.facts["E04"]))
        late = [o for o in facts["工單"] if o["變動"] == "轉為延遲"][:8]
        for order in late:
            order["優先等級"] = "A"
        text = "\n".join(summarize(facts)["業務"]["明細"])
        for order in late:
            self.assertIn(order["工單編號"], text)

    def test_unfinished_order_says_how_many_are_missing(self):
        facts = json.loads(json.dumps(self.facts["E02"]))
        order = next(o for o in facts["工單"] if o["工單編號"] == "WO26120025")
        order.update(狀態="未排完", 延遲小時=None, 新完工時間=None, 已排數量=30)
        self.assertIn("還有 50 條排不進去", summarize(facts)["業務"]["明細"][0])

    def test_worse_and_better_numbers_have_the_right_direction(self):
        text = "\n".join(summarize(self.facts["E03"])["整體"])
        self.assertIn("準時工單 224 → 217 張（減少 7 張）", text)
        self.assertIn("延遲總時數 603.4 → 513.9 小時（減少 89.5 小時）", text)
        self.assertIn("換模次數 116 → 120 次（增加 4 次）", text)

    def test_model_text_is_used_only_when_it_passes(self):
        good = "C12 故障使 WO26120025 延遲 207.8 小時，請先與客戶協調。"
        bad = "WO26120025 改到 C11 生產。"
        result = summarize(self.facts["E02"], FakeClient(good, bad))
        self.assertEqual((result["業務"]["開頭"], result["業務"]["來源"]), (good, "模型"))
        self.assertEqual(result["現場"]["來源"], "固定範本")
        self.assertNotIn("C11", result["現場"]["開頭"])
        self.assertIn("C11", "".join(result["現場"]["未採用原因"]))

    def test_action_is_decided_by_the_program(self):
        late = summarize(self.facts["E01"])["業務"]["提醒"]
        self.assertIn("WO2612R001", late)
        self.assertIn("聯絡", late)
        self.assertIn("不需", summarize(self.facts["E07"])["業務"]["提醒"])
        # 客戶要求的事做得到，要回覆；同時有別的客戶受影響時兩件事都要提
        self.assertIn("回覆 WO26120007", summarize(self.facts["E06"])["業務"]["提醒"])
        both = summarize(self.facts["E03"])["業務"]["提醒"]
        self.assertIn("回覆 WO2612R002", both)
        self.assertIn("聯絡 WO26120040", both)
        self.assertIn("照原班表", summarize(self.facts["E07"])["現場"]["提醒"])

    def test_stock_orders_have_no_customer_to_call(self):
        facts = json.loads(json.dumps(self.facts["E02"]))
        next(o for o in facts["工單"] if o["工單編號"] == "WO26120025")["客戶類型"] = "備庫"
        todo = summarize(facts)["業務"]["提醒"]
        self.assertNotIn("聯絡 WO26120025", todo)
        self.assertIn("WO26120025 是備庫", todo)

    def test_summary_still_works_without_the_model(self):
        result = summarize(self.facts["E02"], FakeClient(ModelError("連不上"), ModelError("連不上")))
        self.assertEqual({result[a]["來源"] for a in ("業務", "現場")}, {"固定範本"})
        self.assertIn("WO26120025", result["業務"]["明細"][0])


class CheckTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.all = {name: f for name, f, _ in steps()}
        cls.facts = cls.all["E02"]

    def test_correct_qwen_sentences_are_not_rejected(self):
        """Qwen 實際寫過、內容正確的句子。"""
        for event, text in (
                ("E01", "新增急單 WO2612R001，交期 12/16 07:00。未來 24 小時內的班表不變，照原班表生產。"),
                ("E03", "新增急單 WO2612R002，交期 12/18 15:00。既有工單有 11 張轉為延遲、2 張延遲更久。"),
                ("E03", "請注意 C04、C03 機台。另有 47 張在 24 小時內有變。"),
                ("E05", "WO2612R003 可準時，因無既有工單延遲。")):
            with self.subTest(event=event, text=text):
                facts = self.all[event]
                data = "請注意 C04、C03。另有 47 張在 24 小時內有變"
                self.assertEqual(check_text(text, facts, [], data) if event in ("E01", "E03")
                                 else check_text(text, facts, facts["工單"], data), [])

    def test_correct_qwen_paragraphs_are_not_rejected(self):
        for event, text in (
                ("E02", "導致工單 WO26120025 轉為延遲。該工單原定 12/16 07:01 完工，現預計 12/27 06:45 完工，"
                        "將比交期 12/18 15:00 晚 207.8 小時。"),
                ("E06", "WO26120007 交期已調整至 12/21 15:00，該工單預計於 12/20 14:00 完工且無既有工單延遲。"),
                ("E06", "WO26120007 工單無既有工單延遲影響，可準時滿足 12/21 15:00 交期。"),
                ("E03", "新增急單 WO2612R002（外銷，480 條）導致既有工單有 11 張轉為延遲、2 張延遲更久及 3 張恢復準時。"),
                ("E07", "WO26120172 已減量為 160 條，因無既有工單影響，預計於 12/22 05:35 完工並可準時交付。"),
                ("E08", "導致 WO26120196（替換市場，B 級，100 條）與 WO26120147（替換市場，B 級，110 條）無法趕上交期。")):
            with self.subTest(event=event):
                self.assertEqual(check_text(text, self.all[event], self.all[event]["工單"]), [])

    def test_reversed_meaning_is_rejected(self):
        """刻意把 Qwen 的正確句子改錯，確認抓得到。"""
        late = next(o["工單編號"] for o in self.all["E04"]["工單"] if o["變動"] == "轉為延遲")
        worse = next(o["工單編號"] for o in self.all["E04"]["工單"] if o["變動"] == "延遲更久")
        for text in (f"{late} 可以按原定交期完工。", f"{late} 排得進交期。", f"{worse} 的延遲時數減少。",
                     "既有工單有 45 張轉為延遲、5 張延遲更久。", "另有 8 張恢復準時。"):
            with self.subTest(text=text):
                self.assertTrue(check_text(text, self.all["E04"], self.all["E04"]["工單"]))
        right = f"既有工單有 45 張轉為延遲、8 張延遲更久，另有 1 張恢復準時。{late} 無法按原定交期完工。{worse} 的延遲時數增加。"
        self.assertEqual(check_text(right, self.all["E04"], self.all["E04"]["工單"]), [])

    def test_late_orders_cannot_be_left_out(self):
        facts = self.all["E02"]
        self.assertTrue(check_text("C12 故障停機摘要。", facts, facts["工單"], must_warn=True))
        self.assertEqual(check_text("C12 故障停機，WO26120025 趕不上交期。", facts, facts["工單"], must_warn=True), [])

    def test_customer_type_must_match(self):
        for text in ("WO26120025（外銷，80 條）趕不上交期。", "外銷工單 WO26120025 趕不上交期。",
                     "WO26120025 趕不上交期，請聯絡外銷客戶。"):
            with self.subTest(text=text):
                self.assertTrue(self.problems(text))
        self.assertEqual(self.problems("WO26120025（替換市場，80 條）趕不上交期，請聯絡替換市場客戶。"), [])

    def test_count_of_named_orders(self):
        """「上述四張工單」可以；把總數說成「另有」會重複計算。"""
        facts = self.all["E04"]
        shown = [o for o in facts["工單"] if o["變動"] == "轉為延遲"][:4]
        names = "、".join(o["工單編號"] for o in shown)
        self.assertEqual(check_text(f"{names} 趕不上交期。請聯絡上述四張工單的客戶。", facts, shown), [])
        self.assertTrue(check_text(f"{names} 趕不上交期。請聯絡上述三張工單的客戶。", facts, shown))
        self.assertTrue(check_text(f"{names} 等工單延遲，另有 45 張轉為延遲。", facts, shown))

    def test_details_in_brackets_must_belong_to_that_order(self):
        text = "WO26120196（替換市場，B 級，110 條）與 WO26120147（替換市場，B 級，100 條）無法趕上交期。"
        self.assertTrue(check_text(text, self.all["E08"], self.all["E08"]["工單"]))

    def test_late_order_cannot_be_called_no_action(self):
        """E01 急單晚 205.5 小時，Qwen 曾寫成不需聯絡客戶。"""
        facts = self.all["E01"]
        for text in ("沒有既有工單因此延遲，不需聯絡客戶。", "無需通知客戶。", "不用聯絡客戶。"):
            with self.subTest(text=text):
                self.assertTrue(check_text(text, facts, facts["工單"]))
        facts = self.all["E07"]
        self.assertEqual(check_text("不需聯絡客戶。", facts, facts["工單"]), [])

    def problems(self, text):
        return check_text(text, self.facts, self.facts["工單"])

    def test_correct_text_passes(self):
        for text in ("C12 故障，預計 12/15 21:40 恢復。WO26120025 預計 12/27 06:45 完工，比交期晚 207.8 小時。",
                     "WO26120025 從 C12 改到 C10、C16；WO26120221 仍可準時。",
                     "這次有 2 張既有工單調整，其中一張轉為延遲。"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), [])

    def test_wrong_text_is_rejected(self):
        for text in ("WO26120025 晚 8.7 天。",                       # 自己換算
                     "WO26120221 預計 12/27 06:45 完工。",           # 張冠李戴
                     "WO26129999 受影響。",                          # 編造工單
                     "WO26120025 仍可準時。",                        # 結論相反
                     "WO26120221 會延遲。",
                     "WO26120025 從 C10 改到 C12。",                 # 方向相反
                     "WO26120025 的交期是 12/27 06:45。",            # 交期和完工時間對調
                     "WO26120025 預計 12/18 15:00 完工。",
                     "共有三張工單轉為延遲。",                       # 中文數字也要核對
                     "WO26120221 工單將由 C12 移至 C10、C16 生產。",   # Qwen 實際寫錯過
                     "WO26120025 由 C12 移至 C10、C14。",
                     "WO26120025 最快 12/27 06:45 完工。",           # 排程方法不保證最佳
                     ""):
            with self.subTest(text=text):
                self.assertTrue(self.problems(text))


if __name__ == "__main__":
    unittest.main()
