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


class RecentOrderByChatIdTests(unittest.TestCase):
    """get_recent_order_by_chat_id：用会话sid(chat_id)精确定位订单。

    背景：真实故障——「等待卖家发货」red-reminder 帧里 message['1']='<sid>@goofish'
    里的 sid（如 69860899435）是会话ID，不是买家真实 userId（如 2780306569）。
    若拿 sid 当 buyer_id 去比对卖家端订单，永远匹配不上。必须能用 sid 经
    chat_id 反解出订单的真实 buyer_id。
    """

    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp_dir.cleanup)
        self.db_path = os.path.join(self._temp_dir.name, "orders_by_chat.db")
        self.manager = DBManager(self.db_path)
        self.addCleanup(self.manager.close)
        self.manager.save_cookie(COOKIE, "cookie-" + COOKIE, 1)
        self.manager.save_cookie(OTHER_COOKIE, "cookie-" + OTHER_COOKIE, 1)

    def test_find_by_chat_id_returns_real_buyer(self):
        # sid=69860899435, 真实买家=2780306569
        self.manager.insert_or_update_order(
            order_id="ORD-ZA", item_id="1100135897148", buyer_id="2780306569",
            order_status="pending_ship", cookie_id=COOKIE,
            chat_id="69860899435", created_at="2026-11-30 08:46:42",
        )
        order = self.manager.get_recent_order_by_chat_id(COOKIE, "69860899435")
        self.assertIsNotNone(order)
        self.assertEqual(order["order_id"], "ORD-ZA")
        self.assertEqual(order["buyer_id"], "2780306569")
        self.assertEqual(order["item_id"], "1100135897148")

    def test_chat_id_not_found_returns_none(self):
        self.assertIsNone(self.manager.get_recent_order_by_chat_id(COOKIE, "000000"))

    def test_chat_id_not_cross_account(self):
        self.manager.insert_or_update_order(
            order_id="ORD-OTHER-C", item_id="ITEM-X", buyer_id="2780306569",
            order_status="pending_ship", cookie_id=OTHER_COOKIE,
            chat_id="69860899435", created_at="2026-11-30 08:46:42",
        )
        self.assertIsNone(self.manager.get_recent_order_by_chat_id(COOKIE, "69860899435"))

    def test_chat_id_takes_latest(self):
        self.manager.insert_or_update_order(
            order_id="ORD-OLD", item_id="ITEM-A", buyer_id="2780306569",
            order_status="completed", cookie_id=COOKIE,
            chat_id="69860899435", created_at="2026-11-30 08:00:00",
        )
        self.manager.insert_or_update_order(
            order_id="ORD-NEW", item_id="ITEM-B", buyer_id="2780306569",
            order_status="pending_ship", cookie_id=COOKIE,
            chat_id="69860899435", created_at="2026-11-30 08:46:42",
        )
        order = self.manager.get_recent_order_by_chat_id(COOKIE, "69860899435")
        self.assertEqual(order["order_id"], "ORD-NEW")


if __name__ == "__main__":
    unittest.main()
