"""自动评价/求花：动作收集要能覆盖历史订单（翻页后的单）。

回归的故障：自动评价原先只拉成功订单的「第一页」（get_sold_orders 默认 page_number=1，
rows_per_page=50），超出这一页的历史待评价订单永远扫不到，用户积压几十条历史项
始终不会被自动评价。修复改为全量翻页（iter_sold_orders），并把「从解析后的订单里
收集待执行动作」抽成纯函数，便于测试跨页、去重、已评价跳过等语义。
"""

import unittest

from utils.buyer_interaction_actions import build_interaction_actions


def _order(order_id, seller_rate_status=None, actions=None):
    """构造一条 parse_sold_order 后的最小订单字典。"""
    return {
        'order_id': order_id,
        'seller_rate_status': seller_rate_status,
        'trade_actions': actions or [],
    }


class BuildInteractionActionsTests(unittest.TestCase):
    def test_rates_unrated_order(self):
        """未评价（seller_rate_status != 4）的成功订单应被安排评价。"""
        actions = build_interaction_actions(
            [_order('o1', seller_rate_status=0)],
            rate_on=True, flower_on=False,
            rated_set=set(), flowered_set=set(),
        )
        self.assertEqual(actions, [('rate', 'o1')])

    def test_skips_already_rated(self):
        """seller_rate_status == 4 表示卖家已评价，不重复评价。"""
        actions = build_interaction_actions(
            [_order('o1', seller_rate_status=4)],
            rate_on=True, flower_on=False,
            rated_set=set(), flowered_set=set(),
        )
        self.assertEqual(actions, [])

    def test_collects_actions_across_pages(self):
        """跨页传入的多条历史订单应全部被收集（这是修复的核心）。"""
        orders = [_order(f'old{i}', seller_rate_status=0) for i in range(5)]
        actions = build_interaction_actions(
            orders,
            rate_on=True, flower_on=False,
            rated_set=set(), flowered_set=set(),
        )
        self.assertEqual(
            actions,
            [('rate', f'old{i}') for i in range(5)],
        )

    def test_skips_orders_in_rated_set(self):
        """已在本次会话处理过的订单不再重复安排（id 幂等）。"""
        actions = build_interaction_actions(
            [_order('o1', seller_rate_status=0)],
            rate_on=True, flower_on=False,
            rated_set={'o1'}, flowered_set=set(),
        )
        self.assertEqual(actions, [])

    def test_flower_action_when_requestable(self):
        """可求花的订单（trade_actions 含 REQUIRE_FLOWER）安排求花。"""
        actions = build_interaction_actions(
            [_order('o1', seller_rate_status=4, actions=['REQUIRE_FLOWER'])],
            rate_on=False, flower_on=True,
            rated_set=set(), flowered_set=set(),
        )
        self.assertEqual(actions, [('flower', 'o1')])

    def test_both_off_yields_nothing(self):
        actions = build_interaction_actions(
            [_order('o1', seller_rate_status=0, actions=['REQUIRE_FLOWER'])],
            rate_on=False, flower_on=False,
            rated_set=set(), flowered_set=set(),
        )
        self.assertEqual(actions, [])


if __name__ == '__main__':
    unittest.main()
