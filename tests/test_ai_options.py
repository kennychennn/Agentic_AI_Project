"""組員三：多個重排方案的比較（src/ai/options.py），使用組員二存檔的 E03 五種策略結果。"""
import unittest

from src.ai.options import check_comparison, compare, describe_options, load_options
from src.ai.summary import CURING, load_events, load_plan


class FakeClient:
    """說明方案時回傳 texts，其他摘要一律回傳空白（改用固定範本）。"""
    def __init__(self, **texts):
        self.texts = texts

    def chat_json(self, system, user, schema):
        return self.texts if "A" in schema["properties"] else {"summary": ""}


class OptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        plans = load_options(CURING / "strategies/E03_45_120")
        cls.options = compare(load_plan(CURING / "events_stable/E02"), plans, load_events()["E03"])
        cls.a, cls.b, cls.c = cls.options

    def problems(self, text):
        return check_comparison(text, self.options)

    def test_identical_schedules_become_one_option(self):
        self.assertEqual([o["策略"] for o in self.options], [
            ["vip_first"], ["balanced", "delivery_first", "stability_first"], ["cost_first"]])
        self.assertEqual([o["方案"] for o in self.options], ["A", "B", "C"])

    def test_numbers_match_the_scheduler(self):
        self.assertEqual([o["指標"]["準時工單"] for o in self.options], [216, 224, 183])
        self.assertEqual([o["指標"]["延遲總時數"] for o in self.options], [1840.8, 833.3, 1904.4])
        self.assertEqual([o["指標"]["改動既有工單"] for o in self.options], [12, 0, 209])
        self.assertEqual([o["指標"]["換模次數"] for o in self.options], [121, 116, 64])
        self.assertEqual([o["指標"]["A 級未準時"] for o in self.options], [2, 3, 6])
        self.assertEqual([o["事件工單"] for o in self.options],
                         ["WO2612R002 準時", "WO2612R002 晚 229.9 小時", "WO2612R002 晚 78 小時"])

    def test_pros_and_cons_come_from_numbers_not_strategy_names(self):
        self.assertIn("準時工單最多（224 張）", self.b["優點"])
        self.assertIn("WO2612R002 晚 229.9 小時", self.b["代價"])
        self.assertIn("換模次數最少（64 次）", self.c["優點"])
        self.assertIn("準時工單最少（183 張）", self.c["代價"])
        self.assertIn("WO2612R002 準時", self.a["優點"])

    def test_correct_comparison_passes(self):
        for text in ("方案 A 讓急單 WO2612R002 準時，但延遲總時數為 1840.8 小時。方案 B 完全不改動既有工單，但急單晚 229.9 小時。",
                     "方案 C 的換模次數最少，只有 64 次，但準時工單最少，改動 209 張既有工單。",
                     "三個方案各有取捨，請生管依優先順序決定。"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), [])

    def test_correct_qwen_lists_are_not_rejected(self):
        """Qwen 習慣把幾個指標並列成一句，每一項要分開核對。"""
        for text in ("方案 B 使準時工單最多、延遲總時數最低且改動既有工單最少，卻讓急單 WO2612R002 晚 229.9 小時。",
                     "方案 C 換模次數最少，但急單 WO2612R002 晚 78 小時、準時工單最少、A 級未準時最多、"
                     "延遲總時數最高且改動既有工單最多。",
                     "方案 B 擁有最多的準時工單與最低的延遲總時數。",
                     "方案 C 的準時工單最少，僅 183 張。"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(text), [])

    def test_wrong_item_inside_a_list_is_rejected(self):
        for text in ("方案 A 讓急單準時、換模次數最少且 A 級未準時最少。",
                     "方案 B 使準時工單最多、延遲總時數最高。",
                     "方案 C 使換模次數最少、急單準時。",
                     "方案 A 確保急單準時。",                     # 排程只是預估，不能保證
                     "方案 C 會使準時工單減少。"):                 # 沒說和誰比
            with self.subTest(text=text):
                self.assertTrue(self.problems(text))

    def test_wrong_comparison_is_rejected(self):
        for text in ("方案 A 的延遲總時數為 833.3 小時。",       # 數字屬於方案 B
                     "方案 B 讓急單準時。",                       # 結論相反
                     "方案 A 的急單會延遲。",
                     "方案 A 的準時工單最多。",                   # 最多的是方案 B
                     "方案 B 的換模次數最少。",
                     "方案 D 最穩定。",                           # 沒有這個方案
                     "建議採用方案 A。",                          # 不可以替人決定
                     "方案 B 的延遲比方案 A 高。",                # 不讓模型自己比大小
                     ""):
            with self.subTest(text=text):
                self.assertTrue(self.problems(text))

    def test_every_option_gets_its_own_summary(self):
        result = describe_options(self.options)
        self.assertEqual(len(result["方案"]), 3)
        for option in result["方案"]:
            self.assertEqual(option["來源"], "固定範本")
            self.assertTrue(option["摘要"]["業務"]["開頭"])
            self.assertTrue(option["摘要"]["現場"]["開頭"])
        # 方案 B 的急單趕不上，業務提醒要叫人聯絡；方案 A 則可以回覆客戶
        self.assertIn("聯絡 WO2612R002", result["方案"][1]["摘要"]["業務"]["提醒"])
        self.assertIn("回覆 WO2612R002", result["方案"][0]["摘要"]["業務"]["提醒"])

    def test_each_option_is_checked_on_its_own(self):
        """一句沒通過，只有那個方案改用固定範本。"""
        good = "讓急單 WO2612R002 準時，但換模次數最多。"
        result = describe_options(self.options, FakeClient(
            A=good, B="讓準時工單最多。", C="取捨分析"))["方案"]
        self.assertEqual((result[0]["說明"], result[0]["來源"]), (good, "模型"))
        self.assertEqual([o["來源"] for o in result[1:]], ["固定範本", "固定範本"])
        self.assertIn("沒提到 WO2612R002", "".join(result[1]["未採用原因"]))   # 漏講急單趕不上
        self.assertIn("229.9", result[1]["說明"])
        other = describe_options(self.options, FakeClient(
            A="讓急單 WO2612R002 準時，其他和方案 A 相同。", B="", C=""))["方案"][0]
        self.assertIn("提到其他方案", "".join(other["未採用原因"]))
        self.assertTrue(result[2]["未採用原因"])                               # 只有標題，沒有內容


if __name__ == "__main__":
    unittest.main()
