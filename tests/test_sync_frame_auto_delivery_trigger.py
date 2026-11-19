"""回归：闲鱼"增量更新帧"付款通知必须能触发自动发货。

故障实况（2026-11-19 22:01:59，订单 5127947785044000409 异度神剑2）：
闲鱼把付款通知改成"增量更新帧"下发——
  - message['1'] 不是 dict，而是形如 '4403222030062.PNM' 的字符串
  - 触发文案 '[我已付款，等待你发货]' 放在 message['4']['reminderContent']
  - message['4'] 里还有 senderUserId / reminderUrl(itemId=&sid=)
旧代码在 `if not self.is_chat_message(message): return` 处直接丢弃这类帧，
导致自动发货永远不触发（漏发），卖家只能手动去闲鱼发货。

修复：在 is_chat_message 早退之前，先尝试 _try_handle_sync_frame_auto_delivery，
从 message['4'] 识别付款触发文案，并用 (item_id, buyer_id) 反查订单ID后走自动发货。
"""

import asyncio
import unittest
from unittest.mock import patch

from XianyuAutoAsync import XianyuLive

COOKIE_ID = '808316713'
ORDER_ID = '5127947785044000409'
ITEM_ID = '1098300891371'
BUYER_ID = '2222674631688'
CHAT_ID = '69305749933'


def make_sync_frame(reminder_content='[我已付款，等待你发货]', with_url=True, with_sender=True):
    four = {
        'reminderContent': reminder_content,
        'detailNotice': reminder_content,
        'reminderTitle': '等待你发货',
    }
    if with_sender:
        four['senderUserId'] = BUYER_ID
    if with_url:
        four['reminderUrl'] = (
            f'fleamarket://message_chat?itemId={ITEM_ID}&peerUserId={BUYER_ID}'
            f'&sid={CHAT_ID}&messageId=cb8696abc8774c6eb92d88bac8ca493b&adv=no'
        )
    return {
        '1': '4403222030062.PNM',   # 关键：字符串，不是 dict
        '2': f'{CHAT_ID}@goofish',
        '3': 1,                       # int，不是 dict
        '4': four,
    }


def make_bare_instance():
    """构造不触发 __init__ 的裸实例，只挂上本测试需要的最小属性/方法。"""
    live = XianyuLive.__new__(XianyuLive)
    live.cookie_id = COOKIE_ID
    live._safe_str = lambda e: str(e)
    return live


class SyncFrameAutoDeliveryTriggerTest(unittest.TestCase):

    def _run(self, coro):
        return asyncio.get_event_loop().run_until_complete(coro)

    def test_non_chat_frame_with_empty_list_is_ignored(self):
        """标准判据：这种帧 is_chat_message 必为 False（证明确实会被旧逻辑丢弃）。"""
        live = make_bare_instance()
        frame = make_sync_frame()
        self.assertFalse(live.is_chat_message(frame))

    def test_sync_frame_triggers_auto_delivery_via_buyer_lookup(self):
        """核心回归：帧无 orderId，但能按 (item, buyer) 反查订单并调用自动发货。"""
        live = make_bare_instance()
        frame = make_sync_frame()

        called = {}

        async def fake_handle(websocket, message, send_user_name, send_user_id,
                              item_id, chat_id, msg_time):
            # 修复把 order_id 注入 message['3'].orderId，正是 _extract_order_id 方法2.5 读取的位置
            called['args'] = dict(
                item_id=item_id, chat_id=chat_id, send_user_id=send_user_id,
                injected_order_id=(message.get('3') or {}).get('orderId'),
            )

        # 该帧本身解析不出订单ID
        live._extract_order_id = lambda m: None
        live._handle_auto_delivery = fake_handle

        fake_order = {'order_id': ORDER_ID, 'item_id': ITEM_ID, 'buyer_id': BUYER_ID,
                      'order_status': 'pending_ship'}
        with patch('app.db_manager.db_manager.get_recent_order_by_item_and_buyer',
                   return_value=fake_order) as mock_lookup:
            handled = self._run(
                live._try_handle_sync_frame_auto_delivery(websocket=None, message=frame)
            )

        self.assertTrue(handled)
        mock_lookup.assert_called_once_with(ITEM_ID, BUYER_ID)
        self.assertIn('args', called)
        self.assertEqual(called['args']['item_id'], ITEM_ID)
        self.assertEqual(called['args']['chat_id'], CHAT_ID)
        self.assertEqual(called['args']['send_user_id'], BUYER_ID)
        # 注入后的 message 必须能被 _extract_order_id 还原出 order_id
        self.assertEqual(called['args']['injected_order_id'], ORDER_ID)

    def test_sync_frame_uses_direct_order_id_when_present(self):
        """若帧里能直接解析出 orderId，则无需反查 DB。"""
        live = make_bare_instance()
        frame = make_sync_frame()
        live._extract_order_id = lambda m: ORDER_ID
        captured = {}

        async def fake_handle(*a, **k):
            captured['ok'] = True

        live._handle_auto_delivery = fake_handle
        with patch('app.db_manager.db_manager.get_recent_order_by_item_and_buyer') as mock_lookup:
            handled = self._run(
                live._try_handle_sync_frame_auto_delivery(websocket=None, message=frame)
            )
        self.assertTrue(handled)
        self.assertTrue(captured.get('ok'))
        mock_lookup.assert_not_called()

    def test_non_trigger_content_is_not_handled(self):
        """普通文案（非付款触发）不应被当作自动发货。"""
        live = make_bare_instance()
        frame = make_sync_frame(reminder_content='[我已拍下，待付款]')

        async def boom(*a, **k):
            raise AssertionError('不应调用 _handle_auto_delivery')

        live._extract_order_id = lambda m: None
        live._handle_auto_delivery = boom
        handled = self._run(
            live._try_handle_sync_frame_auto_delivery(websocket=None, message=frame)
        )
        self.assertFalse(handled)

    def test_no_order_found_returns_false(self):
        """识别为触发但既无 orderId 又反查不到订单 → 不处理、返回 False（不吞消息）。"""
        live = make_bare_instance()
        frame = make_sync_frame()
        live._extract_order_id = lambda m: None

        async def boom(*a, **k):
            raise AssertionError('不应调用 _handle_auto_delivery')

        live._handle_auto_delivery = boom
        with patch('app.db_manager.db_manager.get_recent_order_by_item_and_buyer',
                   return_value=None):
            handled = self._run(
                live._try_handle_sync_frame_auto_delivery(websocket=None, message=frame)
            )
        self.assertFalse(handled)

    def test_non_dict_frame_returns_false(self):
        """非 dict 帧（如字符串）安全返回 False。"""
        live = make_bare_instance()
        self.assertFalse(self._run(
            live._try_handle_sync_frame_auto_delivery(websocket=None, message='plain text')
        ))


if __name__ == '__main__':
    unittest.main()
