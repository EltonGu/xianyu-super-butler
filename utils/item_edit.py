"""闲鱼商品描述编辑。

闲鱼「编辑商品」走 PC 端发布链路，分两步：

1. ``mtop.idle.pc.idleitem.editDetail``：读取该商品编辑页的完整可编辑数据
   （标题、描述、价格、类目、图片、地址等在同一个 payload 里，**必须原样带回**，
   缺字段可能导致校验失败或数据被清空）。
2. ``mtop.idle.pc.idleitem.edit``：把修改后的完整 payload 提交。

商品描述 ``itemTextDTO`` 里有三个需要同步维护的字段：

* ``desc``：纯文本，换行分隔，最权威、最简单。
* ``richTextDesc``：Slate 风格富文本树（JSON 字符串），每个非空行是一个
  ``{"type":"Element","children":[{"type":"Text","text":...}],"properties":{}}``，
  空行是 ``{"type":"Element","children":[{"type":"Text","text":""}],"properties":{}}``。
* ``wlDescription``：标题 + desc 的拼接（兼容旧字段）。

修改描述时以 ``desc`` 为准，重建 ``richTextDesc`` 与 ``wlDescription``，
保证三处一致，避免前端渲染与搜索展示错位。

注意：接口走 H5 端签名（与擦亮一致用 ``generate_sign``，appKey=34839810）。
闲鱼对虚拟商品的 PC 端发布/编辑有管控，可能返回
``FAIL_BIZ_PC_NOT_SUPPORT_PUBLISH_OR_EDIT`` 之类的业务错误，此时应如实上报，
不要重试刷接口。
"""

import asyncio
import json
import time
from typing import Any, Dict, List, Optional

import aiohttp
from loguru import logger

from utils.xianyu_utils import generate_sign, trans_cookies
from utils.user_agents import CHROME_UA

EDIT_DETAIL_API = "mtop.idle.pc.idleitem.editDetail"
EDIT_API = "mtop.idle.pc.idleitem.edit"
H5_BASE = "https://h5api.m.goofish.com/h5"
APP_KEY = "34839810"


def _build_headers(cookies_str: str) -> Dict[str, str]:
    return {
        "accept": "application/json",
        "content-type": "application/x-www-form-urlencoded",
        "origin": "https://www.goofish.com",
        "referer": "https://www.goofish.com/",
        "user-agent": CHROME_UA,
        "cookie": cookies_str.replace("\n", "").replace("\r", ""),
    }


def _build_params(api: str, data_val: str, cookies_str: str) -> Dict[str, str]:
    timestamp = str(int(time.time() * 1000))
    try:
        token_value = trans_cookies(cookies_str).get("_m_h5_tk", "")
    except ValueError:
        token_value = ""
    token = token_value.split("_")[0] if token_value else ""
    return {
        "jsv": "2.7.2",
        "appKey": APP_KEY,
        "t": timestamp,
        "sign": generate_sign(timestamp, token, data_val),
        "v": "1.0",
        "type": "originaljson",
        "accountSite": "xianyu",
        "dataType": "json",
        "timeout": "20000",
        "api": api,
        "sessionOption": "AutoLoginOnly",
        "spm_cnt": "a21ybx.publish.0.0",
    }


def _merge_cookies(response, cookies_str: str) -> str:
    """合并响应下发的新令牌（_m_h5_tk / _m_h5_tk_enc），保持后续签名有效。"""
    if "set-cookie" not in response.headers:
        return cookies_str
    updates = {}
    for raw in response.headers.getall("set-cookie", []):
        pair = raw.split(";", 1)[0].strip()
        if "=" not in pair:
            continue
        key, value = pair.split("=", 1)
        if key in ("_m_h5_tk", "_m_h5_tk_enc"):
            updates[key] = value
    if not updates:
        return cookies_str
    try:
        current = trans_cookies(cookies_str) if cookies_str else {}
    except ValueError:
        current = {}
    current.update(updates)
    return "; ".join(f"{k}={v}" for k, v in current.items())


async def _post_mtop(
    session: aiohttp.ClientSession,
    cookies_str: str,
    api: str,
    data_obj: Dict[str, Any],
    timeout: int = 30,
) -> Dict[str, Any]:
    data_val = json.dumps(data_obj, ensure_ascii=False, separators=(",", ":"))
    url = f"{H5_BASE}/{api}/1.0/"
    try:
        async with session.post(
            url,
            params=_build_params(api, data_val, cookies_str),
            data={"data": data_val},
            headers=_build_headers(cookies_str),
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as response:
            result = await response.json(content_type=None)
            new_cookies = _merge_cookies(response, cookies_str)
    except Exception as e:
        return {"success": False, "message": f"请求异常: {e}", "cookies_str": cookies_str}
    ret_list = result.get("ret", []) if isinstance(result, dict) else []
    message = "; ".join(str(v) for v in ret_list) or "未知响应"
    success = any("SUCCESS" in str(v) for v in ret_list)
    return {
        "success": success,
        "message": message,
        "data": result.get("data") if isinstance(result, dict) else None,
        "raw": result,
        "cookies_str": new_cookies,
    }


def _build_rich_text_desc(desc_text: str) -> str:
    """把纯文本 desc 转成闲鱼富文本树（按行拆分，空行保留）。"""
    children = []
    for line in desc_text.split("\n"):
        children.append({
            "type": "Element",
            "children": [{"type": "Text", "text": line, "properties": {}}],
            "properties": {},
        })
    tree = {"type": None, "properties": {}, "version": "1.0", "children": children}
    return json.dumps(tree, ensure_ascii=False, separators=(",", ":"))


def append_line_to_desc(desc_text: str, extra_line: str) -> str:
    """在描述末尾追加一行（若已包含该行则幂等返回原样）。

    追加时与已有内容之间空一行，保持段落感。
    """
    desc_text = desc_text or ""
    extra_line = (extra_line or "").strip()
    if not extra_line:
        return desc_text
    # 幂等：已存在则不重复添加
    if extra_line in desc_text:
        return desc_text
    if desc_text.strip():
        return desc_text.rstrip("\n") + "\n\n" + extra_line
    return extra_line


SECTION_HEADING = "【发货说明】"


def insert_line_into_section(desc_text: str, extra_line: str, heading: str = SECTION_HEADING) -> str:
    """把一行插入到指定 **[标题] 段落** 的末尾（该段最后一个非空行之后、下一个【标题】或空行块之前）。

    - 若描述中没有该标题，回退为整段末尾追加（幂等）。
    - 若该行已存在于描述中，原样返回（幂等）。
    - 分段规则：从标题所在行开始，其后连续的非空行属于该段；遇到空行或下一个以【开头的标题行即结束。
    """
    desc_text = desc_text or ""
    extra_line = (extra_line or "").strip()
    if not extra_line:
        return desc_text
    if extra_line in desc_text:
        return desc_text

    lines = desc_text.split("\n")
    # 找标题行（去空白后等于 heading 或以 heading 开头）
    head_idx = None
    for i, ln in enumerate(lines):
        if ln.strip().startswith(heading):
            head_idx = i
            break
    if head_idx is None:
        # 无该段，回退末尾追加
        return append_line_to_desc(desc_text, extra_line)

    # 从标题后往下找到该段最后一行内容的索引
    last_content_idx = head_idx
    j = head_idx + 1
    while j < len(lines):
        s = lines[j].strip()
        if s == "":
            break  # 空行结束本段
        if s.startswith("【"):
            break  # 下一个标题
        last_content_idx = j
        j += 1

    # 在该段最后一行之后插入（若标题下没有任何内容行，则紧跟标题插入）
    insert_at = last_content_idx + 1
    new_lines = lines[:insert_at] + [extra_line] + lines[insert_at:]
    return "\n".join(new_lines)


async def fetch_edit_detail(
    session: aiohttp.ClientSession,
    cookies_str: str,
    item_id: str,
) -> Dict[str, Any]:
    """读取商品编辑页完整数据。返回 ``{success,message,data,cookies_str}``。"""
    if not item_id or not cookies_str:
        return {"success": False, "message": "缺少商品ID或Cookie", "cookies_str": cookies_str}
    res = await _post_mtop(session, cookies_str, EDIT_DETAIL_API, {"itemId": str(item_id)})
    return res


async def edit_item_payload(
    session: aiohttp.ClientSession,
    cookies_str: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
    """提交完整编辑 payload 到 edit 接口。"""
    request_payload = dict(payload or {})
    request_payload.setdefault("uniqueCode", _gen_uuid_hex())
    request_payload.setdefault("bizcode", "pcMainPublish")
    request_payload.setdefault("publishScene", "pcMainPublish")
    request_payload.setdefault("sourceId", request_payload.get("itemId", ""))
    res = await _post_mtop(session, cookies_str, EDIT_API, request_payload)
    return res


def build_edit_payload(
    edit_detail_data: Dict[str, Any],
    new_desc: str,
) -> Dict[str, Any]:
    """基于 editDetail 返回的 data 构造可提交的 edit payload。

    仅改动 itemTextDTO 的 desc / richTextDesc / wlDescription（以及必要的 title），
    其余字段原样带回。
    """
    payload = dict(edit_detail_data or {})
    item_text = dict(payload.get("itemTextDTO") or {})
    title = item_text.get("title") or ""
    if not title:
        title = (new_desc or "").strip().splitlines()[0][:60] if new_desc else ""
        item_text["title"] = title

    item_text["desc"] = new_desc
    item_text["richTextDesc"] = _build_rich_text_desc(new_desc)
    if "wlDescription" in item_text:
        item_text["wlDescription"] = f"{title}{new_desc}"
    payload["itemTextDTO"] = item_text
    return payload


def _gen_uuid_hex() -> str:
    import uuid
    return uuid.uuid4().hex


async def replace_desc_in_item(
    session: aiohttp.ClientSession,
    cookies_str: str,
    item_id: str,
    old: str,
    new: str = "",
    dry_run: bool = False,
) -> Dict[str, Any]:
    """把描述中的 ``old`` 子串替换为 ``new``（默认删除）后提交。

    - 若描述里不含 ``old``，视为已处理，返回 success + submitted=False（幂等）。
    - dry_run 只返回差异，不提交。

    Returns:
        ``{"success","message","item_id","old_desc","new_desc","submitted","cookies_str"}``
    """
    detail = await fetch_edit_detail(session, cookies_str, item_id)
    cookies_str = detail["cookies_str"]
    if not detail["success"]:
        return {
            "success": False,
            "message": f"读取编辑详情失败: {detail['message']}",
            "item_id": str(item_id),
            "cookies_str": cookies_str,
        }
    data = detail.get("data") or {}
    old_desc = (data.get("itemTextDTO") or {}).get("desc") or ""

    if old not in old_desc:
        return {
            "success": True,
            "message": "描述不含该内容，跳过（幂等）",
            "item_id": str(item_id),
            "old_desc": old_desc,
            "new_desc": old_desc,
            "submitted": False,
            "cookies_str": cookies_str,
        }

    new_desc = old_desc.replace(old, new)
    payload = build_edit_payload(data, new_desc)

    if dry_run:
        return {
            "success": True,
            "message": "dry_run：未提交",
            "item_id": str(item_id),
            "old_desc": old_desc,
            "new_desc": new_desc,
            "submitted": False,
            "cookies_str": cookies_str,
        }

    result = await edit_item_payload(session, cookies_str, payload)
    return {
        "success": result["success"],
        "message": result["message"],
        "item_id": str(item_id),
        "old_desc": old_desc,
        "new_desc": new_desc,
        "submitted": result["success"],
        "cookies_str": result["cookies_str"],
    }


async def append_desc_to_item(
    session: aiohttp.ClientSession,
    cookies_str: str,
    item_id: str,
    extra_line: str,
    dry_run: bool = False,
    mode: str = "section",
    heading: str = SECTION_HEADING,
) -> Dict[str, Any]:
    """读取商品编辑详情 → 插入/追加一行描述 → 提交。dry_run 时只返回差异不真正提交。

    Args:
        mode: ``"section"``（默认，插入到【发货说明】段落末尾）或 ``"append"``（整段末尾追加）。

    Returns:
        ``{"success", "message", "item_id", "old_desc", "new_desc", "submitted", "cookies_str"}``
    """
    detail = await fetch_edit_detail(session, cookies_str, item_id)
    cookies_str = detail["cookies_str"]
    if not detail["success"]:
        return {
            "success": False,
            "message": f"读取编辑详情失败: {detail['message']}",
            "item_id": str(item_id),
            "cookies_str": cookies_str,
        }

    data = detail.get("data") or {}
    item_text = data.get("itemTextDTO") or {}
    old_desc = item_text.get("desc") or ""

    if extra_line.strip() and extra_line.strip() in old_desc:
        return {
            "success": True,
            "message": "描述已包含该内容，跳过（幂等）",
            "item_id": str(item_id),
            "old_desc": old_desc,
            "new_desc": old_desc,
            "submitted": False,
            "cookies_str": cookies_str,
        }

    if mode == "section":
        new_desc = insert_line_into_section(old_desc, extra_line, heading=heading)
    else:
        new_desc = append_line_to_desc(old_desc, extra_line)
    payload = build_edit_payload(data, new_desc)

    if dry_run:
        return {
            "success": True,
            "message": "dry_run：未提交",
            "item_id": str(item_id),
            "old_desc": old_desc,
            "new_desc": new_desc,
            "submitted": False,
            "cookies_str": cookies_str,
        }

    result = await edit_item_payload(session, cookies_str, payload)
    cookies_str = result["cookies_str"]
    return {
        "success": result["success"],
        "message": result["message"],
        "item_id": str(item_id),
        "old_desc": old_desc,
        "new_desc": new_desc,
        "submitted": result["success"],
        "cookies_str": cookies_str,
    }
