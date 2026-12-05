"""批量/单个商品追加描述行的命令行工具。

用法（在项目根目录、已激活虚拟环境或容器内）：

    # 预览（不提交）：看某个商品追加后的差异
    python -m utils.item_edit_cli --cookie 808316713 --item 1100615612724 --line "iPhone/iPad用户请自备签名，本店不提供签名教程和证书" --dry-run

    # 提交单个商品
    python -m utils.item_edit_cli --cookie 808316713 --item 1100615612724 --line "..."

    # 对该账号本地全部商品逐个追加（默认跳过已包含该行的、每个之间间隔 2 秒）
    python -m utils.item_edit_cli --cookie 808316713 --line "..." --all

Cookie 从本地数据库 cookies 表按 id 取，无需另配。
"""

import argparse
import asyncio
import sqlite3
import sys

import aiohttp

from utils.item_edit import append_desc_to_item, replace_desc_in_item


DEFAULT_DB = "/app/data/xianyu_data.db"


def _get_cookie(db_path: str, cookie_id: str) -> str:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute("SELECT value FROM cookies WHERE id=?", (cookie_id,)).fetchone()
    finally:
        conn.close()
    if not row:
        raise SystemExit(f"数据库里找不到 cookie id={cookie_id}")
    return row[0]


def _get_all_item_ids(db_path: str, cookie_id: str):
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT item_id FROM item_info WHERE cookie_id=? AND item_id IS NOT NULL",
            (cookie_id,),
        ).fetchall()
    finally:
        conn.close()
    return [str(r[0]) for r in rows if r[0]]


async def _run(args):
    cookies = _get_cookie(args.db, args.cookie)
    if args.all:
        item_ids = _get_all_item_ids(args.db, args.cookie)
    else:
        if not args.item:
            raise SystemExit("需要 --item 或 --all")
        item_ids = [args.item]

    ok = fail = skip = 0
    async with aiohttp.ClientSession() as session:
        for idx, item_id in enumerate(item_ids, 1):
            if args.remove:
                r = await replace_desc_in_item(
                    session, cookies, item_id, args.remove, args.replace,
                    dry_run=args.dry_run,
                )
            else:
                r = await append_desc_to_item(
                    session, cookies, item_id, args.line, dry_run=args.dry_run,
                    mode=args.mode, heading=args.heading,
                )
            cookies = r["cookies_str"]
            status = "OK" if r["success"] else "FAIL"
            if r.get("submitted") is False and r["success"]:
                skip += 1
            elif r["success"]:
                ok += 1
            else:
                fail += 1
            print(f"[{idx}/{len(item_ids)}] {item_id} {status} {r.get('message')}")
            if not args.dry_run and idx < len(item_ids):
                await asyncio.sleep(args.interval)

    print(f"\n汇总: 提交成功 {ok}，跳过(已含/仅预览) {skip}，失败 {fail}")
    return 0 if fail == 0 else 2


def main():
    parser = argparse.ArgumentParser(description="闲鱼商品描述追加一行")
    parser.add_argument("--cookie", required=True, help="cookie_id(数据库 cookies.id)")
    parser.add_argument("--item", help="单个商品ID")
    parser.add_argument("--all", action="store_true", help="对该账号全部本地商品逐个处理")
    parser.add_argument("--line", help="要追加的一行文字（--remove 时可不填）")
    parser.add_argument("--remove", help="要删除的子串；给出后进入“替换/删除”模式，不做追加")
    parser.add_argument("--replace", default="", help="配合 --remove，把该子串替换成什么（默认空=删除）")
    parser.add_argument("--dry-run", action="store_true", help="只预览不提交")
    parser.add_argument("--interval", type=float, default=2.0, help="每个商品之间的间隔秒数")
    parser.add_argument("--mode", choices=["section", "append"], default="section",
                        help="section=插入到指定标题段落末尾(默认)；append=整段末尾追加")
    parser.add_argument("--heading", default="【发货说明】", help="mode=section 时的目标标题")
    parser.add_argument("--db", default=DEFAULT_DB, help="数据库路径")
    args = parser.parse_args()
    sys.exit(asyncio.run(_run(args)))


if __name__ == "__main__":
    main()
