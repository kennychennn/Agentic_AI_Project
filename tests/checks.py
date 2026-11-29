"""共用的排程檢查：把「第一版驗收指標」寫成可重複使用的斷言。

排程引擎（組員二）和整合測試（組員四）都用這裡的檢查，
所以驗收標準只寫一次。修改前先和組員二、四確認。
"""
import unittest

from src.contracts import Order, ScheduleResult


def assert_valid_schedule(tc: unittest.TestCase, result: ScheduleResult,
                          orders: tuple[Order, ...], settings: dict) -> None:
    """逐張工單重算一次，確認排程結果符合驗收指標。

    `result.items` 視為實際生產順序。
    """
    by_id = {order.order_id: order for order in orders}

    # 指標：每張工單恰好排一次
    tc.assertCountEqual([item.order_id for item in result.items], by_id.keys(),
                        f"{result.method}：每張工單必須恰好排一次")

    clock = settings["shift_start_minute"]
    family = settings["initial_family"]
    for item in result.items:
        order = by_id[item.order_id]
        with tc.subTest(method=result.method, order=item.order_id):
            # 指標：排程計入規格切換所需時間
            expected_setup = settings["changeover_minutes"] if order.family != family else 0
            tc.assertEqual(item.setup_before_minutes, expected_setup, "換線時間計算錯誤")
            # 指標：產線時間沒有重疊（前一張完成、加上換線之後才能開工）
            tc.assertGreaterEqual(item.start_minute, clock + expected_setup,
                                  "和前一張工單重疊，或沒有預留換線時間")
            # 指標：不會在備料完成前開工
            tc.assertGreaterEqual(item.start_minute, order.material_ready_minute,
                                  "在備料完成前就開工")
            tc.assertEqual(item.finish_minute - item.start_minute, order.duration_minutes,
                           "生產時間和工單不一致")
            tc.assertEqual(item.family, order.family)
            tc.assertEqual(item.due_minute, order.due_minute)
            tc.assertEqual(item.tardiness_minutes, max(0, item.finish_minute - order.due_minute),
                           "延遲分鐘數計算錯誤")
        clock = item.finish_minute
        family = order.family

    # 指標：能比較換線時間、總延遲及班別可行性（彙總數字要和明細一致）
    tc.assertEqual(result.total_tardiness_minutes,
                   sum(item.tardiness_minutes for item in result.items), "總延遲和明細不一致")
    tc.assertEqual(result.setup_minutes,
                   sum(item.setup_before_minutes for item in result.items), "換線總時間和明細不一致")
    tc.assertEqual(result.setup_count,
                   sum(1 for item in result.items if item.setup_before_minutes), "換線次數和明細不一致")
    tc.assertEqual(result.feasible, clock <= settings["shift_end_minute"], "班別可行性判斷錯誤")
