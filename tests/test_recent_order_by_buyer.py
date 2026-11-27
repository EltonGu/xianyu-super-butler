# -*- coding: utf-8 -*-
"""db_manager.get_recent_order_by_buyer 的回归测试。

背景：闲鱼新版付款通知的「等待卖家发货」red-reminder 帧不带 orderId，
只能凭买家ID反查该买家的订单来触发自动发货。该查询需要：
  1) 优先返回该买家「待发货」的最近订单；
  2) 若无待发货订单，退一步返回该买家最近任意一单（让上层自行判状态）；
  3) 不跨账号、不跨买家。
"""

import os
import tempfile
import unittest

from app.db_manager import DBManager

COOKIE = "808316713"
OTHER_COOKIE = "999999999"
BUYER = "69766291131"


class RecentOrderByBuyerTests(unittest.TestCase):
    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp_dir.cleanup)
        self.db_path = os.path.join(self._temp_dir.name, "orders_by_buyer.db")
        self.manager = DBManager(self.db_path)
        self.addCleanup(self.manager.close)
        self.manager.save_cookie(COOKIE, "cookie-" + COOKIE, 1)
        self.manager.save_cookie(OTHER_COOKIE, "cookie-" + OTHER_COOKIE, 1)

    def test_prefers_pending_ship(self):
        # 先有一条已完成的更"新"订单，再来一条待发货订单；应取待发货的
        self.manager.insert_or_update_order(
            order_id="ORD-DONE", item_id="ITEM-A", buyer_id=BUYER,
            order_status="completed", cookie_id=COOKIE, created_at="2026-11-27 21:50:00",
        )
        self.manager.insert_or_update_order(
            order_id="ORD-PENDING", item_id="ITEM-B", buyer_id=BUYER,
            order_status="pending_ship", cookie_id=COOKIE, created_at="2026-11-27 21:54:00",
        )
        order = self.manager.get_recent_order_by_buyer(COOKIE, BUYER)
        self.assertIsNotNone(order)
        self.assertEqual(order["order_id"], "ORD-PENDING")
        self.assertEqual(order["item_id"], "ITEM-B")

    def test_fallback_to_any_when_no_pending(self):
        self.manager.insert_or_update_order(
            order_id="ORD-SHIPPED", item_id="ITEM-C", buyer_id=BUYER,
            order_status="shipped", cookie_id=COOKIE, created_at="2026-11-27 20:00:00",
        )
        order = self.manager.get_recent_order_by_buyer(COOKIE, BUYER)
        self.assertIsNotNone(order)
        self.assertEqual(order["order_id"], "ORD-SHIPPED")

    def test_not_cross_account(self):
        # 同买家、不同账号的订单不能被查到
        self.manager.insert_or_update_order(
            order_id="ORD-OTHER", item_id="ITEM-X", buyer_id=BUYER,
            order_status="pending_ship", cookie_id=OTHER_COOKIE, created_at="2026-11-27 21:00:00",
        )
        order = self.manager.get_recent_order_by_buyer(COOKIE, BUYER)
        self.assertIsNone(order)

    def test_not_cross_buyer(self):
        self.manager.insert_or_update_order(
            order_id="ORD-B2", item_id="ITEM-Y", buyer_id="111111",
            order_status="pending_ship", cookie_id=COOKIE, created_at="2026-11-27 21:00:00",
        )
        order = self.manager.get_recent_order_by_buyer(COOKIE, BUYER)
        self.assertIsNone(order)


if __name__ == "__main__":
    unittest.main()
