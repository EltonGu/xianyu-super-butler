# -*- coding: utf-8 -*-
"""订单归属字段（item_id / buyer_id）防脏值覆盖的回归测试。

背景：任意一条含 orderId 的消息（包括「工作台通知」senderUserId、
卖家自己发出的发货凭证帧）都会走「提取 orderId → 写订单」链路，若直接把
消息里提取到的 send_user_id / 商品ID 写进订单，就会把订单正确的
item_id / buyer_id 覆盖成脏值（卖家 cookie_id、xxx@goofish、xxx.PNM、
工作台通知机器人 ID 等），导致后续自动发货时「商品/买家归属不一致」被拒。

本测试覆盖 db_manager.insert_or_update_order 的防污染防线。
"""

import os
import sqlite3
import tempfile
import unittest

from app.db_manager import DBManager

COOKIE = "808316713"
BUYER = "2650287249"
ITEM = "1098403257184"


class OrderOwnerPollutionGuardTests(unittest.TestCase):
    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp_dir.cleanup)
        self.db_path = os.path.join(self._temp_dir.name, "orders_pollution.db")
        self.manager = DBManager(self.db_path)
        self.addCleanup(self.manager.close)
        self.manager.save_cookie(COOKIE, "cookie-" + COOKIE, 1)
        # 建一条归属正确的订单
        self.manager.insert_or_update_order(
            order_id="ORD-1",
            item_id=ITEM,
            buyer_id=BUYER,
            order_status="pending_ship",
            cookie_id=COOKIE,
        )

    def _get(self):
        return self.manager.get_order_by_id("ORD-1")

    def test_seller_cookie_not_overwrite_buyer(self):
        """卖家自己的 cookie_id 被当成买家ID 时不覆盖正确 buyer_id。"""
        self.manager.insert_or_update_order(
            order_id="ORD-1", buyer_id=COOKIE, cookie_id=COOKIE
        )
        self.assertEqual(self._get()["buyer_id"], BUYER)

    def test_at_goofish_string_not_overwrite(self):
        """'xxx@goofish' 原始串不当买家/商品ID写入。"""
        self.manager.insert_or_update_order(
            order_id="ORD-1", buyer_id="2650287249@goofish", cookie_id=COOKIE
        )
        self.manager.insert_or_update_order(
            order_id="ORD-1", item_id="1098403257184.PNM", cookie_id=COOKIE
        )
        row = self._get()
        self.assertEqual(row["buyer_id"], BUYER)
        self.assertEqual(row["item_id"], ITEM)

    def test_legit_new_value_still_updates(self):
        """正常的纯数字新值仍可更新（防线不能误伤合法纠正）。"""
        self.manager.insert_or_update_order(
            order_id="ORD-1", buyer_id="23595849", cookie_id=COOKIE
        )
        self.assertEqual(self._get()["buyer_id"], "23595849")

    def test_value_when_current_empty_still_written(self):
        """库中原值为空时，即便看起来像 cookie_id 也允许首次写入。"""
        self.manager.insert_or_update_order(
            order_id="ORD-2", order_status="pending_ship", cookie_id=COOKIE
        )
        self.manager.insert_or_update_order(
            order_id="ORD-2", buyer_id=COOKIE, cookie_id=COOKIE
        )
        self.assertEqual(self.manager.get_order_by_id("ORD-2")["buyer_id"], COOKIE)


if __name__ == "__main__":
    unittest.main()
