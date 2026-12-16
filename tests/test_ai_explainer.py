"""組員三：排程說明。

驗收指標：AI 解釋中的數字必須來自程式計算結果。
之後換成語言模型時，這個檢查要保留：模型輸出的每個數字都必須能在計算結果裡找到，
測試時可以把模型呼叫換成固定回應，讓 CI 不需要 API key 也能跑。
"""
import re
import unittest

from src.ai.explainer import explain
from src.contracts import ScheduleResult


def make_result(method: str, tardiness: int, setup_minutes: int) -> ScheduleResult:
    return ScheduleResult(method=method, items=(), total_tardiness_minutes=tardiness,
                          setup_count=setup_minutes // 45, setup_minutes=setup_minutes,
                          feasible=True)


def numbers_in(text: str) -> set[int]:
    return {int(value) for value in re.findall(r"-?\d+", text)}


class ExplainTest(unittest.TestCase):
    CASES = [
        # (基準總延遲, 基準換線, 建議總延遲, 建議換線)
        (195, 135, 90, 45),
        (60, 90, 60, 45),
        (30, 45, 50, 0),     # 建議排程延遲反而較多
    ]

    def test_numbers_come_from_computed_results(self):
        for base_late, base_setup, new_late, new_setup in self.CASES:
            with self.subTest(case=(base_late, base_setup, new_late, new_setup)):
                baseline = make_result("依交期排序", base_late, base_setup)
                proposed = make_result("搜尋排程", new_late, new_setup)
                text = explain(baseline, proposed)
                allowed = {
                    base_late, base_setup, new_late, new_setup,
                    base_setup - new_setup,      # 換線減少
                    base_late - new_late,        # 延遲減少
                    abs(base_setup - new_setup),
                    abs(base_late - new_late),
                }
                invented = numbers_in(text) - allowed
                self.assertFalse(invented, f"說明出現不是計算結果的數字：{invented}\n{text}")

    def test_mentions_key_differences(self):
        baseline = make_result("依交期排序", 195, 135)
        proposed = make_result("搜尋排程", 90, 45)
        text = explain(baseline, proposed)
        self.assertIn("搜尋排程", text)
        self.assertIn("90", text, "要說明換線時間的差異")
        self.assertIn("105", text, "要說明總延遲的差異")

    def test_says_increase_when_the_result_is_worse(self):
        """變差時要說增加，不能寫成「減少 -20 分鐘」；沒變就說不變。"""
        text = explain(make_result("依交期排序", 30, 45), make_result("搜尋排程", 50, 45))
        self.assertIn("總延遲時間增加 20 分鐘", text)
        self.assertIn("換線時間不變", text)
        self.assertNotIn("-", text)

    def test_asks_user_to_confirm(self):
        """指標：使用者自行決定是否採用，說明不可以替使用者做決定。"""
        text = explain(make_result("依交期排序", 10, 45), make_result("搜尋排程", 0, 0))
        self.assertIn("確認", text)


if __name__ == "__main__":
    unittest.main()
