"""从解析后的卖出订单里收集「自动评价 / 求花」待执行动作。

抽成纯函数的原因：
1. 便于单元测试跨页收集、去重、已评价跳过等语义，无需构造 XianyuLive（依赖
   websocket / 登录态，难以单测）。
2. 与「拉订单」解耦：调用方负责用 iter_sold_orders 全量翻页拿到所有订单，
   本函数只负责根据订单状态决定该做哪些动作。

历史故障：自动评价原先只拉成功订单第一页，超出首页的历史待评价订单扫不到。
"""

from typing import Dict, Iterable, List, Set, Tuple


def build_interaction_actions(
    parsed_orders: Iterable[Dict],
    rate_on: bool,
    flower_on: bool,
    rated_set: Set[str],
    flowered_set: Set[str],
) -> List[Tuple[str, str]]:
    """返回本轮要执行的动作列表 ``[(kind, order_id), ...]``。

    kind 为 ``'rate'`` 或 ``'flower'``。``rated_set`` / ``flowered_set`` 是本次
    会话已处理过的订单集合（幂等，避免重复提交）。

    评价判定：``seller_rate_status != 4``（4 表示卖家已评价）。
    求花判定：``trade_actions`` 含 ``REQUIRE_FLOWER``。
    """
    pending: List[Tuple[str, str]] = []
    if not rate_on and not flower_on:
        return pending

    for parsed in parsed_orders or []:
        if not isinstance(parsed, dict):
            continue
        order_id = parsed.get('order_id')
        if not order_id:
            continue
        actions = parsed.get('trade_actions') or []

        if rate_on and order_id not in rated_set:
            rated_set.add(order_id)
            if parsed.get('seller_rate_status') != 4:
                pending.append(('rate', order_id))

        if flower_on and order_id not in flowered_set:
            flowered_set.add(order_id)
            if 'REQUIRE_FLOWER' in actions:
                pending.append(('flower', order_id))

    return pending
