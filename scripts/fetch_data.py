#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/fetch_data.py

抓取基金池中 ETF 的价格日线和份额数据，生成前端所需的 JSON 文件：
  - data/funds-meta.json
  - data/latest.json
  - data/history/{code}.json

数据源：
  - 价格：优先使用 akshare 的 fund_etf_hist_em，失败时降级使用 ashare-data-lite 的 get_etf_history。
  - 份额（上交所 51 开头）：ashare-data-lite 的 get_sse_etf_shares 获取历史份额序列。
  - 份额（深交所 15 开头）：免费接口通常只有最新份额快照，历史份额从脚本首次运行当天起逐日累积写入
    本地已有的 history 文件，不回溯补齐过去的数据；在 funds-meta 中记录 share_start_date。

设计原则：
  - 任何单只基金/单个数据源抓取失败都不能中断整体流程，也不能破坏已有的 JSON 文件。
  - 所有写盘操作都是"先在内存构建完整结果，成功后整体覆盖写入"，避免半截写坏文件。
  - 全部使用 UTF-8 编码，数字保留合理精度（价格 3 位小数，份额 4 位小数，百分比 2 位小数）。

运行方式：
  python scripts/fetch_data.py
"""

from __future__ import annotations

import json
import logging
import sys
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

# --------------------------------------------------------------------------
# 基本配置
# --------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
HISTORY_DIR = DATA_DIR / "history"
FUNDS_META_PATH = DATA_DIR / "funds-meta.json"
LATEST_PATH = DATA_DIR / "latest.json"
# 可选的扩充基金池配置（不需要改代码即可加基金）
EXTRA_FUNDS_PATH = ROOT / "scripts" / "extra_funds.json"

# 至少保留最近 N 个交易日的历史
HISTORY_DAYS = 260
# 实际写入时裁剪到的交易日数量
HISTORY_KEEP = 250

# 北京时间（抓取发生在北京时间下午，用于日志与 share_start_date 记录）
BEIJING_TZ = timezone(timedelta(hours=8))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("fetch_data")


# --------------------------------------------------------------------------
# 基金池：预定义，脚本只抓取池内基金
# --------------------------------------------------------------------------
# cat: 'broad' 宽基指数 ETF；'industry' 行业指数 ETF
# exchange: 'sse' 上交所 (51 开头)；'szse' 深交所 (15 开头)

FUND_POOL = [
    # ---- 宽基指数 ETF ----
    {"code": "510300", "name": "沪深300ETF", "cat": "broad", "index": "沪深300指数", "exchange": "sse"},
    {"code": "510050", "name": "上证50ETF", "cat": "broad", "index": "上证50指数", "exchange": "sse"},
    {"code": "510500", "name": "中证500ETF", "cat": "broad", "index": "中证500指数", "exchange": "sse"},
    {"code": "510880", "name": "红利ETF", "cat": "broad", "index": "上证红利指数", "exchange": "sse"},
    {"code": "588000", "name": "科创50ETF", "cat": "broad", "index": "科创50指数", "exchange": "sse"},
    {"code": "563350", "name": "A50ETF华泰柏瑞", "cat": "broad", "index": "中证A50指数", "exchange": "sse"},
    {"code": "563360", "name": "A500ETF华泰柏瑞", "cat": "broad", "index": "中证A500指数", "exchange": "sse"},
    {"code": "159919", "name": "沪深300ETF(深)", "cat": "broad", "index": "沪深300指数", "exchange": "szse"},
    {"code": "159915", "name": "创业板ETF", "cat": "broad", "index": "创业板指数", "exchange": "szse"},
    {"code": "159901", "name": "深100ETF", "cat": "broad", "index": "深证100指数", "exchange": "szse"},
    {"code": "159912", "name": "沪深300ETF易方达", "cat": "broad", "index": "沪深300指数", "exchange": "szse"},
    {"code": "159949", "name": "创业板50ETF", "cat": "broad", "index": "创业板50指数", "exchange": "szse"},
    # ---- 行业指数 ETF ----
    {"code": "512880", "name": "证券ETF", "cat": "industry", "index": "中证全指证券公司指数", "exchange": "sse"},
    {"code": "512480", "name": "半导体ETF", "cat": "industry", "index": "中证全指半导体指数", "exchange": "sse"},
    {"code": "512170", "name": "医疗ETF", "cat": "industry", "index": "中证医疗指数", "exchange": "sse"},
    {"code": "512690", "name": "酒ETF", "cat": "industry", "index": "中证白酒指数", "exchange": "sse"},
    {"code": "512800", "name": "银行ETF", "cat": "industry", "index": "中证银行指数", "exchange": "sse"},
    {"code": "515030", "name": "新能源车ETF", "cat": "industry", "index": "中证新能源汽车指数", "exchange": "sse"},
    {"code": "515790", "name": "光伏ETF", "cat": "industry", "index": "中证光伏产业指数", "exchange": "sse"},
    {"code": "515050", "name": "5GETF", "cat": "industry", "index": "中证5G通信主题指数", "exchange": "sse"},
    {"code": "159928", "name": "消费ETF", "cat": "industry", "index": "中证主要消费指数", "exchange": "szse"},
    {"code": "159995", "name": "芯片ETF", "cat": "industry", "index": "中证芯片产业指数", "exchange": "szse"},
    {"code": "159992", "name": "创新药ETF", "cat": "industry", "index": "中证创新药产业指数", "exchange": "szse"},
    {"code": "159869", "name": "游戏ETF", "cat": "industry", "index": "中证动漫游戏指数", "exchange": "szse"},
]


def load_extra_funds() -> list[dict]:
    """读取可选的 scripts/extra_funds.json，把它里面的基金追加到基金池。

    每条记录：{"code": "512100", "name": "中证1000ETF南方",
              "cat": "broad|industry", "index": "中证1000指数",
              "exchange": "sse|szse"}
    只有 code 必填，其余字段缺省时会尽量推断。
    """
    if not EXTRA_FUNDS_PATH.exists():
        return []
    try:
        with EXTRA_FUNDS_PATH.open("r", encoding="utf-8") as f:
            items = json.load(f)
    except Exception as e:  # noqa: BLE001
        log.warning("读取 %s 失败，已忽略：%s", EXTRA_FUNDS_PATH, e)
        return []
    if not isinstance(items, list):
        log.warning("%s 内容不是数组，已忽略", EXTRA_FUNDS_PATH)
        return []

    known = {fund["code"] for fund in FUND_POOL}
    extra: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code", "")).strip()
        if not code:
            continue
        if code in known:
            log.warning("[%s] 已在 FUND_POOL 中，忽略 extra_funds.json 里的重复定义", code)
            continue
        cat = item.get("cat")
        exchange = item.get("exchange")
        extra.append(
            {
                "code": code,
                "name": item.get("name") or code,
                "cat": cat if cat in ("broad", "industry") else "broad",
                "index": item.get("index") or "",
                "exchange": exchange if exchange in ("sse", "szse")
                else ("sse" if code.startswith(("51", "56", "58")) else "szse"),
            }
        )
        known.add(code)

    if extra:
        log.info("从 extra_funds.json 追加 %d 只基金：%s", len(extra), ", ".join(f["code"] for f in extra))
    return extra


def get_fund_pool() -> list[dict]:
    return FUND_POOL + load_extra_funds()


@dataclass
class DailyBar:
    date: str  # YYYY-MM-DD
    price: Optional[float] = None
    share: Optional[float] = None  # 亿份


# --------------------------------------------------------------------------
# 工具函数
# --------------------------------------------------------------------------

def today_str() -> str:
    return datetime.now(BEIJING_TZ).strftime("%Y-%m-%d")


def round_or_none(v, ndigits):
    if v is None:
        return None
    try:
        return round(float(v), ndigits)
    except (TypeError, ValueError):
        return None


def load_json(path: Path, default):
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:  # noqa: BLE001
        log.warning("读取已有文件失败，使用默认值：%s (%s)", path, e)
        return default


def write_json_atomic(path: Path, data) -> None:
    """先写临时文件再原子替换，避免写坏已有数据。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp_path.replace(path)


# --------------------------------------------------------------------------
# 价格抓取：优先 akshare，失败降级 ashare-data-lite
# --------------------------------------------------------------------------

def fetch_price_history_akshare(code: str, start_date: str, end_date: str) -> dict[str, float]:
    """返回 {date: price} 字典，price 为收盘价。"""
    import akshare as ak

    df = ak.fund_etf_hist_em(
        symbol=code,
        period="daily",
        start_date=start_date.replace("-", ""),
        end_date=end_date.replace("-", ""),
        adjust="",
    )
    result: dict[str, float] = {}
    if df is None or df.empty:
        return result

    # akshare 列名：日期 开盘 收盘 最高 最低 成交量 成交额 振幅 涨跌幅 涨跌额 换手率
    date_col = "日期" if "日期" in df.columns else df.columns[0]
    close_col = "收盘" if "收盘" in df.columns else None
    if close_col is None:
        return result

    for _, row in df.iterrows():
        d = str(row[date_col])
        d = d[:10]
        price = row[close_col]
        result[d] = float(price)
    return result


def fetch_price_history_ashare_lite(code: str, start_date: str, end_date: str) -> dict[str, float]:
    """降级数据源：ashare-data-lite 包，导入模块名为 ashare_data（不是 ashare_data_lite）。
    get_etf_history(symbol, start_date, end_date) 为位置参数，返回 dataclass 列表，
    每项有 .timestamp（或 .date）和 .close 属性。用 _get_field 做防御性取值，
    避免因具体字段名差异导致整体抓取失败。
    """
    from ashare_data import get_etf_history  # type: ignore

    rows = get_etf_history(code, start_date, end_date)
    result: dict[str, float] = {}
    for row in rows:
        d = _get_field(row, ["date", "timestamp", "日期"])
        price = _get_field(row, ["close", "price", "收盘"])
        if d is None or price is None:
            continue
        d = str(d)[:10]
        if price is None:
            continue
        result[d] = float(price)
    return result


def _get_field(obj, candidates: list[str]):
    """从 dict 或 dataclass/对象中按候选字段名依次取值，兼容不同版本的返回结构。"""
    if isinstance(obj, dict):
        for name in candidates:
            if name in obj and obj[name] is not None:
                return obj[name]
        return None
    # dataclass / 普通对象：优先尝试 to_dict()，否则直接 getattr
    if hasattr(obj, "to_dict"):
        try:
            d = obj.to_dict()
            for name in candidates:
                if name in d and d[name] is not None:
                    return d[name]
        except Exception:  # noqa: BLE001
            pass
    for name in candidates:
        if hasattr(obj, name):
            val = getattr(obj, name)
            if val is not None:
                return val
    return None


def _retry_call(fn, *, attempts: int = 3, delay_seconds: float = 3.0, label: str = ""):
    """重试包装：对偶发网络错误（连接重置、网关 502 等）做几次短间隔重试。

    最后一次失败会把异常原样抛出，交给调用方已有的 except 分支按原逻辑处理
    （记录日志、保留旧数据），不改变失败时的行为，只是减少偶发抖动造成的
    整体失败概率。
    """
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            last_exc = e
            if attempt < attempts:
                log.warning("%s 第 %d/%d 次尝试失败：%s，%.0f 秒后重试", label, attempt, attempts, e, delay_seconds)
                time.sleep(delay_seconds)
    raise last_exc  # type: ignore[misc]


def fetch_price_history(code: str, start_date: str, end_date: str) -> dict[str, float]:
    try:
        data = fetch_price_history_akshare(code, start_date, end_date)
        if data:
            log.info("[%s] 价格数据来自 akshare，共 %d 个交易日", code, len(data))
            return data
        log.warning("[%s] akshare 返回空数据，尝试降级数据源", code)
    except Exception as e:  # noqa: BLE001
        log.warning("[%s] akshare 抓取价格失败：%s，尝试降级数据源", code, e)

    try:
        data = fetch_price_history_ashare_lite(code, start_date, end_date)
        if data:
            log.info("[%s] 价格数据来自 ashare-data-lite，共 %d 个交易日", code, len(data))
            return data
        log.warning("[%s] ashare-data-lite 也返回空数据", code)
    except Exception as e:  # noqa: BLE001
        log.error("[%s] ashare-data-lite 抓取价格也失败：%s", code, e)

    return {}


# --------------------------------------------------------------------------
# 份额抓取
# --------------------------------------------------------------------------

# 上交所份额按日缓存：一次请求返回当日全部 ETF 的份额，
# 基金池内多只上交所 ETF 共用同一份结果，避免重复请求。
_SSE_SHARES_DAY_CACHE: dict[str, dict[str, float]] = {}


def _sse_shares_for_day(day: str) -> dict[str, float]:
    """抓取上交所某个统计日的全部 ETF 份额，返回 {code: 亿份}。失败时返回空字典。"""
    if day in _SSE_SHARES_DAY_CACHE:
        return _SSE_SHARES_DAY_CACHE[day]

    day_map: dict[str, float] = {}
    try:
        from ashare_data import get_sse_etf_shares  # type: ignore

        rows = get_sse_etf_shares(day)
    except Exception as e:  # noqa: BLE001
        log.debug("[SSE] %s 份额抓取失败：%s", day, e)
        rows = []

    for row in rows:
        row_code = _get_field(row, ["code", "symbol"])
        share = _get_field(row, ["shares", "share", "total_share", "份额", "总份额"])
        if row_code is None or share is None:
            continue
        # 原始单位是"份"，统一换算为"亿份"
        day_map[str(row_code).zfill(6)] = float(share) / 1e8

    _SSE_SHARES_DAY_CACHE[day] = day_map
    return day_map


def _weekdays(start_date: str, end_date: str) -> list[str]:
    """start_date ~ end_date（含）之间的所有工作日，用于兜底时的候选统计日。"""
    days: list[str] = []
    cur = datetime.strptime(start_date, "%Y-%m-%d")
    end = datetime.strptime(end_date, "%Y-%m-%d")
    while cur <= end:
        if cur.weekday() < 5:
            days.append(cur.strftime("%Y-%m-%d"))
        cur += timedelta(days=1)
    return days


# 深交所官方日频份额：一次最多查 6 个月，按 170 天分段
_SZSE_SCALE_CACHE: dict[tuple[str, str], dict[str, dict[str, float]]] = {}


def _date_chunks(start_date: str, end_date: str, days: int = 170) -> list[tuple[str, str]]:
    chunks: list[tuple[str, str]] = []
    cur = datetime.strptime(start_date, "%Y-%m-%d")
    end = datetime.strptime(end_date, "%Y-%m-%d")
    while cur <= end:
        chunk_end = min(cur + timedelta(days=days - 1), end)
        chunks.append((cur.strftime("%Y-%m-%d"), chunk_end.strftime("%Y-%m-%d")))
        cur = chunk_end + timedelta(days=1)
    return chunks


def _szse_scale_range(start_date: str, end_date: str) -> dict[str, dict[str, float]]:
    """深交所官方日频份额，返回 {date: {code: 亿份}}；按区间缓存，多只基金共用。"""
    key = (start_date, end_date)
    if key in _SZSE_SCALE_CACHE:
        return _SZSE_SCALE_CACHE[key]

    result: dict[str, dict[str, float]] = {}
    df = None
    try:
        import akshare as ak

        df = _retry_call(
            lambda: ak.fund_scale_daily_szse(
                start_date=start_date.replace("-", ""),
                end_date=end_date.replace("-", ""),
                symbol="ETF",
            ),
            label=f"[SZSE] {start_date}~{end_date} 份额抓取",
        )
    except Exception as e:  # noqa: BLE001
        log.warning("[SZSE] %s~%s 份额抓取失败：%s", start_date, end_date, e)

    if df is not None and not df.empty:
        code_col = "基金代码" if "基金代码" in df.columns else None
        date_col = "日期" if "日期" in df.columns else None
        share_col = "基金份额" if "基金份额" in df.columns else None
        if code_col and date_col and share_col:
            for _, row in df.iterrows():
                try:
                    day = str(row[date_col])[:10]
                    code = str(row[code_col]).zfill(6)
                    result.setdefault(day, {})[code] = float(row[share_col]) / 1e8
                except (TypeError, ValueError):
                    continue

    _SZSE_SCALE_CACHE[key] = result
    return result


def fetch_szse_share_history(code: str, start_date: str, end_date: str) -> dict[str, float]:
    """深交所 ETF 份额历史（亿份）：官方日频接口 fund_scale_daily_szse，可回溯。"""
    result: dict[str, float] = {}
    for chunk_start, chunk_end in _date_chunks(start_date, end_date):
        for day, code_map in _szse_scale_range(chunk_start, chunk_end).items():
            share = code_map.get(code)
            if share is not None:
                result[day] = share

    if result:
        log.info("[%s] 深交所份额历史抓取成功，共 %d 条", code, len(result))
    else:
        log.warning("[%s] 深交所份额历史未获取到数据，将退回最新快照", code)
    return result


def fetch_sse_share_history(
    code: str,
    start_date: str,
    end_date: str,
    trade_dates: Optional[set[str]] = None,
    known_dates: Optional[set[str]] = None,
) -> dict[str, float]:
    """上交所 ETF：使用 ashare-data-lite（导入模块名 ashare_data）的 get_sse_etf_shares
    获取份额历史（亿份）。

    ashare-data-lite 0.1.x 的 get_sse_etf_shares(day) 只接受单个统计日（返回当日全部
    ETF 份额），因此这里按交易日逐日抓取：
      - trade_dates：已知的交易日（通常来自价格序列），避免对周末/节假日发请求；
      - known_dates：已入库份额的日期，跳过重复抓取。
    """
    try:
        if trade_dates:
            days = sorted(d for d in trade_dates if start_date <= d <= end_date)
        else:
            days = _weekdays(start_date, end_date)
        if known_dates:
            days = [d for d in days if d not in known_dates]

        result: dict[str, float] = {}
        total = len(days)
        for i, day in enumerate(days, 1):
            share = _sse_shares_for_day(day).get(code)
            if share is not None:
                result[day] = share
            # 首次回填约 250 个交易日，定期输出进度避免看起来像卡住
            if total >= 50 and i % 50 == 0:
                log.info("[%s] 上交所份额回填进度 %d/%d", code, i, total)

        if result:
            log.info("[%s] 上交所份额历史抓取成功，共 %d 条", code, len(result))
        elif days:
            log.warning("[%s] 上交所份额历史未获取到数据（查询 %d 天）", code, len(days))
        return result
    except Exception as e:  # noqa: BLE001
        log.error("[%s] 上交所份额历史抓取失败：%s", code, e)
        return {}


_ETF_SPOT_CACHE: Optional[tuple[Optional[str], dict[str, float]]] = None


def _etf_spot_snapshot() -> tuple[Optional[str], dict[str, float]]:
    """akshare ETF 现货快照：返回 (快照数据日期, {code: 亿份})。

    该接口需要翻十几页、耗时约 20 秒，因此整个进程只抓一次，所有深交所 ETF 共用。
    """
    global _ETF_SPOT_CACHE
    if _ETF_SPOT_CACHE is not None:
        return _ETF_SPOT_CACHE

    snapshot_date: Optional[str] = None
    shares: dict[str, float] = {}
    try:
        import akshare as ak

        df = _retry_call(ak.fund_etf_spot_em, label="ETF现货快照抓取")
        if df is not None and not df.empty:
            col_code = "代码" if "代码" in df.columns else None
            # 不同 akshare 版本列名不同：1.20.x 为「最新份额」
            col_share = next(
                (c for c in ("最新份额", "流通份额", "场内份额", "份额") if c in df.columns),
                None,
            )
            if col_code and col_share:
                for _, row in df.iterrows():
                    try:
                        shares[str(row[col_code]).zfill(6)] = float(row[col_share]) / 1e8
                    except (TypeError, ValueError):
                        continue
            for col_date in ("数据日期", "更新时间"):
                if col_date in df.columns:
                    snapshot_date = str(df.iloc[0][col_date])[:10]
                    break
    except Exception as e:  # noqa: BLE001
        log.error("ETF 现货快照抓取失败：%s", e)

    _ETF_SPOT_CACHE = (snapshot_date, shares)
    return _ETF_SPOT_CACHE


def fetch_szse_latest_share(code: str) -> Optional[tuple[str, float]]:
    """深交所 ETF：免费接口只有最新份额快照，返回 (快照日期, 亿份)。失败返回 None。"""
    snapshot_date, shares = _etf_spot_snapshot()
    share = shares.get(code)
    if share is None:
        log.error("[%s] 深交所最新份额抓取失败：快照中没有该代码", code)
        return None
    # 快照日期缺失时退回今天，保证至少有一条最新数据
    return (snapshot_date or today_str(), share)


# --------------------------------------------------------------------------
# 单只基金处理
# --------------------------------------------------------------------------

def build_fund_history(fund: dict, existing_history: list[dict], today: str) -> tuple[list[dict], Optional[str]]:
    """
    返回 (新的 history 列表, share_start_date)。
    existing_history: 已有的 history/{code}.json 内容（可能为空列表）。
    """
    code = fund["code"]
    exchange = fund["exchange"]

    start_dt = datetime.now(BEIJING_TZ) - timedelta(days=int(HISTORY_DAYS * 1.6))  # 覆盖非交易日
    start_date = start_dt.strftime("%Y-%m-%d")

    existing_by_date = {row["date"]: row for row in existing_history}
    existing_share_start = None
    for row in existing_history:
        if row.get("share") is not None:
            existing_share_start = row["date"]
            break

    price_map = fetch_price_history(code, start_date, today)

    if not price_map:
        log.warning("[%s] 本次未获取到任何价格数据，保留已有历史文件不变", code)
        return existing_history, existing_share_start

    share_start_date = existing_share_start

    if exchange == "sse":
        known_share_dates = {d for d, row in existing_by_date.items() if row.get("share") is not None}
        share_map = fetch_sse_share_history(
            code,
            start_date,
            today,
            trade_dates=set(price_map.keys()),
            known_dates=known_share_dates,
        )
        if share_map and share_start_date is None:
            share_start_date = min(share_map.keys())
    else:
        # 深交所：优先官方日频份额（可回溯历史），接口失败时退回最新快照
        share_map = {d: row["share"] for d, row in existing_by_date.items() if row.get("share") is not None}

        # 已有较多历史时只补最近 30 天（留 10 天重叠，防数据修订），避免每天全量重拉
        hist_start = start_date
        if len(share_map) >= 60:
            last_day = max(share_map)
            hist_start = max(
                start_date,
                (datetime.strptime(last_day, "%Y-%m-%d") - timedelta(days=10)).strftime("%Y-%m-%d"),
            )
        hist = fetch_szse_share_history(code, hist_start, today)
        share_map.update(hist)
        if share_start_date is None and hist:
            share_start_date = min(hist.keys())

        latest = fetch_szse_latest_share(code)
        if latest is not None:
            snap_date, latest_share = latest
            # 官方日频数据优先；快照只补官方还没发布的日期
            if snap_date not in share_map:
                share_map[snap_date] = latest_share
                if share_start_date is None:
                    share_start_date = snap_date
        elif not share_map:
            log.warning("[%s] 深交所份额抓取失败，且无历史份额数据", code)

    # 统一校正份额起始日（深交所回填后可能比旧记录更早）
    if share_map:
        earliest_share = min(share_map.keys())
        share_start_date = earliest_share if share_start_date is None else min(share_start_date, earliest_share)

    all_dates = sorted(set(price_map.keys()) | set(existing_by_date.keys()))
    merged: list[dict] = []
    for d in all_dates:
        price = price_map.get(d)
        if price is None:
            price = (existing_by_date.get(d) or {}).get("price")
        share = share_map.get(d)
        if share is None:
            share = (existing_by_date.get(d) or {}).get("share")
        if price is None:
            continue
        merged.append(
            {
                "date": d,
                "price": round_or_none(price, 3),
                "share": round_or_none(share, 4),
            }
        )

    merged.sort(key=lambda r: r["date"])
    if len(merged) > HISTORY_KEEP:
        merged = merged[-HISTORY_KEEP:]

    return merged, share_start_date


def compute_latest_entry(code: str, history: list[dict]) -> Optional[dict]:
    if not history:
        return None
    last = history[-1]
    prev = history[-2] if len(history) >= 2 else None

    price = last.get("price")
    share = last.get("share")

    chg_pct = None
    if prev and prev.get("price") not in (None, 0) and price is not None:
        chg_pct = (price - prev["price"]) / prev["price"] * 100

    share_chg_pct = None
    share_delta = None
    if prev and prev.get("share") is not None and share is not None:
        share_delta = share - prev["share"]
        if prev["share"] not in (None, 0):
            share_chg_pct = share_delta / prev["share"] * 100

    return {
        "code": code,
        "date": last["date"],
        "price": round_or_none(price, 3),
        "chg_pct": round_or_none(chg_pct, 2),
        "share": round_or_none(share, 4),
        "share_chg_pct": round_or_none(share_chg_pct, 2),
        "share_delta": round_or_none(share_delta, 4),
    }


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------

def main() -> int:
    today = today_str()
    log.info("=== 开始抓取数据，today=%s ===", today)

    existing_meta = load_json(FUNDS_META_PATH, [])
    existing_meta_by_code = {m["code"]: m for m in existing_meta if "code" in m}

    new_meta: list[dict] = []
    latest_list: list[dict] = []
    failures: list[str] = []

    for fund in get_fund_pool():
        code = fund["code"]
        log.info("--- 处理基金 %s %s ---", code, fund["name"])

        history_path = HISTORY_DIR / f"{code}.json"
        existing_history = load_json(history_path, [])

        try:
            history, share_start_date = build_fund_history(fund, existing_history, today)
        except Exception as e:  # noqa: BLE001
            log.error("[%s] 处理过程中发生异常，跳过并保留已有数据：%s", code, e)
            log.error(traceback.format_exc())
            failures.append(code)
            history = existing_history
            share_start_date = (existing_meta_by_code.get(code) or {}).get("share_start_date")

        if history:
            try:
                write_json_atomic(history_path, history)
                log.info("[%s] 历史数据写入成功，共 %d 条", code, len(history))
            except Exception as e:  # noqa: BLE001
                log.error("[%s] 历史数据写入失败：%s", code, e)
                failures.append(code)
        else:
            log.warning("[%s] 无任何历史数据可写入", code)

        meta_entry = {
            "code": code,
            "name": fund["name"],
            "cat": fund["cat"],
            "index": fund["index"],
            "exchange": fund["exchange"],
        }
        if fund["exchange"] == "szse" and share_start_date:
            meta_entry["share_start_date"] = share_start_date
        new_meta.append(meta_entry)

        latest_entry = compute_latest_entry(code, history)
        if latest_entry:
            latest_list.append(latest_entry)

    try:
        write_json_atomic(FUNDS_META_PATH, new_meta)
        log.info("funds-meta.json 写入成功，共 %d 只基金", len(new_meta))
    except Exception as e:  # noqa: BLE001
        log.error("funds-meta.json 写入失败：%s", e)

    try:
        write_json_atomic(LATEST_PATH, latest_list)
        log.info("latest.json 写入成功，共 %d 条快照", len(latest_list))
    except Exception as e:  # noqa: BLE001
        log.error("latest.json 写入失败：%s", e)

    if failures:
        log.warning("本次运行中以下基金处理失败（已保留原有数据）：%s", ", ".join(failures))

    log.info("=== 数据抓取完成 ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
