#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/add_fund.py

一条命令把基金池以外的新基金加进看板：

    python scripts/add_fund.py 563300
    python scripts/add_fund.py 563300 512100 --cat broad
    python scripts/add_fund.py 563300 --no-fetch   # 只登记，不抓数据

脚本会自动：
  1. 通过 ashare-data-lite 的 ETF 目录识别代码对应的基金名称；
  2. 推断跟踪指数、宽基/行业分类、交易所；
  3. 写入 scripts/extra_funds.json（与内置 FUND_POOL 自动合并）；
  4. 只抓这只基金的价格与份额，增量更新 data/ 下的 funds-meta / latest / history。

参数说明（都可省略，脚本会尽力推断）：
  --name      基金名称
  --index     跟踪指数
  --cat       broad（宽基）或 industry（行业）
  --exchange  sse（上交所）或 szse（深交所）
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fetch_data as fd  # noqa: E402


# 常见指数简称 → 标准指数名，用于从基金名称推断跟踪指数
INDEX_HINTS = {
    "沪深300": "沪深300指数",
    "中证500": "中证500指数",
    "中证1000": "中证1000指数",
    "中证2000": "中证2000指数",
    "中证100": "中证100指数",
    "中证A50": "中证A50指数",
    "中证A100": "中证A100指数",
    "中证A500": "中证A500指数",
    "A50": "中证A50指数",
    "A100": "中证A100指数",
    "A500": "中证A500指数",
    "上证50": "上证50指数",
    "上证180": "上证180指数",
    "上证380": "上证380指数",
    "科创50": "科创50指数",
    "科创100": "科创100指数",
    "创业板50": "创业板50指数",
    "创业板": "创业板指数",
    "深证100": "深证100指数",
    "深100": "深证100指数",
    "红利低波": "中证红利低波动指数",
    "红利": "中证红利指数",
}

# 名称里出现这些词时按「行业」基金处理（其余按宽基）
INDUSTRY_KEYWORDS = [
    "半导体", "芯片", "证券", "银行", "保险", "医疗", "医药", "创新药", "生物",
    "白酒", "酒", "食品", "消费", "新能源", "光伏", "军工", "有色", "稀土", "钢铁",
    "煤炭", "地产", "游戏", "影视", "传媒", "通信", "5G", "人工智能", "机器人", "电力",
    "化工", "农业", "养殖", "旅游", "建材", "汽车", "黄金", "石油", "软件",
    "云计算", "大数据", "电子", "家电", "科技",
]

# 基金名称里常见的基金公司后缀，推断指数时先去掉
PROVIDER_SUFFIXES = [
    "华泰柏瑞", "易方达", "华夏", "嘉实", "南方", "广发", "富国", "汇添富", "国泰",
    "天弘", "工银瑞信", "工银", "招商", "鹏华", "博时", "银华", "建信", "平安",
    "中欧", "兴证全球", "大成", "景顺长城", "华宝", "前海开源", "国联安", "万家",
    "永赢", "华安", "国寿安保", "海富通", "方正富邦", "西部利得", "泰康", "华富",
    "浦银安盛", "中银", "浙商", "华商", "摩根", "长城", "民生加银", "中信保诚",
]


def infer_exchange(code: str) -> str:
    return "sse" if code.startswith(("51", "56", "58")) else "szse"


def infer_cat(name: str) -> str:
    return "industry" if any(k in name for k in INDUSTRY_KEYWORDS) else "broad"


def infer_index(name: str) -> str:
    base = name.replace("ETF", "").replace("etf", "").strip()
    for suffix in PROVIDER_SUFFIXES:
        if base.endswith(suffix):
            base = base[: -len(suffix)].strip()
            break
    for key, index_name in INDEX_HINTS.items():
        if key in base:
            return index_name
    return f"{base}指数" if base else ""


def load_extra_config() -> list[dict]:
    if not fd.EXTRA_FUNDS_PATH.exists():
        return []
    try:
        with fd.EXTRA_FUNDS_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception as e:  # noqa: BLE001
        print(f"读取 {fd.EXTRA_FUNDS_PATH} 失败（将重建）：{e}")
        return []


def save_extra_config(items: list[dict]) -> None:
    fd.EXTRA_FUNDS_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd.write_json_atomic(fd.EXTRA_FUNDS_PATH, items)


def resolve_meta(code: str, args, catalog: dict | None) -> dict:
    name = args.name
    if not name:
        name = (catalog or {}).get(code)
        if not name:
            raise SystemExit(
                f"[{code}] 无法从 ETF 目录识别该代码，请用 --name 指定名称：\n"
                f"  python scripts/add_fund.py {code} --name '某ETF' --index '某指数' --cat broad"
            )

    meta = {
        "code": code,
        "name": name,
        "cat": args.cat or infer_cat(name),
        "index": args.index or infer_index(name),
        "exchange": args.exchange or infer_exchange(code),
    }
    return meta


def upsert(items: list[dict], entry: dict, key: str = "code") -> list[dict]:
    """按 key 覆盖或追加，保持原有顺序。"""
    for i, item in enumerate(items):
        if item.get(key) == entry[key]:
            items[i] = {**item, **entry}
            return items
    items.append(entry)
    return items


def fetch_fund(fund: dict) -> tuple[bool, str | None]:
    """只抓单只基金的数据，返回 (是否写入历史, share_start_date)。"""
    code = fund["code"]
    history_path = fd.HISTORY_DIR / f"{code}.json"
    existing_history = fd.load_json(history_path, [])
    history, share_start_date = fd.build_fund_history(fund, existing_history, fd.today_str())
    if history:
        fd.write_json_atomic(history_path, history)
    return bool(history), share_start_date


def main() -> int:
    parser = argparse.ArgumentParser(description="把新基金加入看板（自动识别名称/指数/分类并抓取数据）")
    parser.add_argument("codes", nargs="+", help="基金代码，可多个，如 563300 512100")
    parser.add_argument("--name", help="基金名称（默认自动识别）")
    parser.add_argument("--index", help="跟踪指数（默认按名称推断）")
    parser.add_argument("--cat", choices=["broad", "industry"], help="宽基 / 行业（默认自动推断）")
    parser.add_argument("--exchange", choices=["sse", "szse"], help="交易所（默认按代码前缀推断）")
    parser.add_argument("--no-fetch", action="store_true", help="只登记到 extra_funds.json，不抓数据")
    args = parser.parse_args()

    builtin_codes = {fund["code"] for fund in fd.FUND_POOL}
    extra_items = load_extra_config()
    extra_codes = {str(item.get("code", "")) for item in extra_items if isinstance(item, dict)}

    # 解析参数里的代码（支持 "563300,512100" 这种写法）
    codes: list[str] = []
    for raw in args.codes:
        codes.extend(part.strip() for part in raw.replace(",", " ").split() if part.strip())

    new_funds: list[dict] = []
    catalog: dict | None = None
    for code in codes:
        code = code.zfill(6)
        if code in builtin_codes:
            print(f"[{code}] 已在内置 FUND_POOL 中，无需添加")
            continue
        if code in extra_codes:
            print(f"[{code}] 已在 extra_funds.json 中")
            continue
        if not args.name and catalog is None:
            # 目录接口较慢，整次运行只请求一次
            from ashare_data import get_etf_catalog  # type: ignore

            catalog = get_etf_catalog()
        meta = resolve_meta(code, args, catalog)
        new_funds.append(meta)
        extra_items.append(meta)
        extra_codes.add(code)
        print(f"[{code}] 识别为 {meta['name']}｜{meta['cat']}｜{meta['index']}｜{meta['exchange']}")

    if not new_funds:
        print("没有需要新增的基金。")
        return 0

    if args.no_fetch:
        save_extra_config(extra_items)
        print(f"已写入 {fd.EXTRA_FUNDS_PATH}，稍后运行 python scripts/fetch_data.py 抓取数据即可。")
        return 0

    print("开始抓取数据（上交所 ETF 首次回填份额约需 1~2 分钟）...")
    meta_list = fd.load_json(fd.FUNDS_META_PATH, [])
    latest_list = fd.load_json(fd.LATEST_PATH, [])

    ok_codes: list[str] = []
    for fund in new_funds:
        code = fund["code"]
        try:
            wrote, share_start_date = fetch_fund(fund)
        except Exception as e:  # noqa: BLE001
            print(f"[{code}] 抓取失败：{e}")
            continue
        if not wrote:
            print(f"[{code}] 未获取到价格数据，已跳过（可稍后重试）")
            continue

        entry = {
            "code": fund["code"],
            "name": fund["name"],
            "cat": fund["cat"],
            "index": fund["index"],
            "exchange": fund["exchange"],
        }
        if fund["exchange"] == "szse" and share_start_date:
            entry["share_start_date"] = share_start_date
        upsert(meta_list, entry)

        history = fd.load_json(fd.HISTORY_DIR / f"{code}.json", [])
        latest_entry = fd.compute_latest_entry(code, history)
        if latest_entry:
            upsert(latest_list, latest_entry)
        ok_codes.append(code)

    if ok_codes:
        save_extra_config(extra_items)
        fd.write_json_atomic(fd.FUNDS_META_PATH, meta_list)
        fd.write_json_atomic(fd.LATEST_PATH, latest_list)
        print(f"完成：{', '.join(ok_codes)} 已加入看板，刷新页面即可在「添加基金」里看到。")
    else:
        print("没有成功抓取任何新基金，配置与数据未改动。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
