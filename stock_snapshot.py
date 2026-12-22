#!/usr/bin/env python3
"""A股每日快照。

数据来源：
- 全市场个股行情：新浪（akshare stock_zh_a_spot）
- 主要指数：腾讯行情
- 涨停/跌停/炸板池：东方财富（akshare）
- 行业板块：新浪行业（akshare）

用法：
    python stock_snapshot.py
    python stock_snapshot.py --out-dir reports
"""

import argparse
import io
import json
import math
import re
import warnings
from datetime import datetime
from pathlib import Path

import pandas as pd
import requests
from PIL import Image, ImageDraw, ImageFont

warnings.filterwarnings("ignore")

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 主要指数（腾讯代码）
MAIN_INDICES = [
    ("sh000001", "上证指数"),
    ("sz399001", "深证成指"),
    ("sz399006", "创业板指"),
    ("sh000688", "科创50"),
    ("bj899050", "北证50"),
    ("sh000300", "沪深300"),
    ("sh000905", "中证500"),
    ("sh000852", "中证1000"),
    ("sh000016", "上证50"),
]


def patch_requests_ua():
    """akshare 部分接口未带 User-Agent，会被数据源断开连接。"""
    if getattr(requests.get, "_ua_patched", False):
        return
    orig_get = requests.get

    def _get(url, **kwargs):
        headers = dict(kwargs.pop("headers", None) or {})
        headers.setdefault("User-Agent", UA)
        return orig_get(url, headers=headers, **kwargs)

    _get._ua_patched = True
    requests.get = _get


def fetch_trade_date():
    """获取当前行情对应的交易日；开盘前（09:30 前）取上一个交易日。"""
    import akshare as ak

    now = datetime.now()
    today = pd.Timestamp(now.date())
    try:
        cal = ak.tool_trade_date_hist_sina()
        dates = pd.to_datetime(cal["trade_date"])
        if now.time() < datetime.strptime("09:30", "%H:%M").time():
            valid = dates[dates < today]
        else:
            valid = dates[dates <= today]
        if not valid.empty:
            return valid.max().date()
    except Exception as exc:  # 交易日历失败时退回自然日
        print(f"[warn] 获取交易日历失败，使用今天日期：{exc}")
    return today.date()


def fetch_indices():
    """腾讯行情：主要指数快照。"""
    codes = ",".join(code for code, _ in MAIN_INDICES)
    resp = requests.get(f"https://qt.gtimg.cn/q={codes}", timeout=15)
    resp.encoding = "gbk"
    name_map = dict(MAIN_INDICES)
    rows = []
    for line in resp.text.strip().splitlines():
        if "=" not in line:
            continue
        head, body = line.split("=", 1)
        code = head.replace("v_", "").strip()
        fields = body.strip().strip('";').split("~")
        if len(fields) < 36:
            continue
        try:
            price = float(fields[3])
            pct = float(fields[32])
            change = float(fields[31])
            amount = float(fields[35].split("/")[2]) / 1e8
        except (ValueError, IndexError):
            continue
        rows.append(
            {
                "代码": code,
                "名称": name_map.get(code, fields[1]),
                "最新价": round(price, 2),
                "涨跌额": round(change, 2),
                "涨跌幅": round(pct, 2),
                "成交额(亿)": round(amount, 2),
            }
        )
    return rows


def fetch_spot():
    """全市场 A 股实时行情（新浪）。"""
    import akshare as ak

    df = ak.stock_zh_a_spot()
    for col in ("最新价", "涨跌幅", "成交额", "成交量", "换手率"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df[df["最新价"].fillna(0) > 0].copy()
    df = df.drop_duplicates(subset=["代码"])
    return df


def fetch_pool(func_name, date_str):
    """获取涨停/跌停/炸板池，失败时返回 None。"""
    import akshare as ak

    func = getattr(ak, func_name, None)
    if func is None:
        return None
    try:
        df = func(date=date_str)
        if df is None or df.empty:
            return pd.DataFrame()
        for col in ("涨跌幅", "最新价", "成交额", "封板资金", "封单资金", "连板数", "连续跌停"):
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")
        return df
    except Exception as exc:
        print(f"[warn] {func_name} 获取失败：{exc}")
        return None


def fetch_sectors():
    """新浪行业板块行情。"""
    import akshare as ak

    try:
        df = ak.stock_sector_spot(indicator="新浪行业")
        df["涨跌幅"] = pd.to_numeric(df["涨跌幅"], errors="coerce")
        df["总成交额"] = pd.to_numeric(df["总成交额"], errors="coerce")
        return df
    except Exception as exc:
        print(f"[warn] 行业板块获取失败：{exc}")
        return None


def fetch_sector_turnover(label):
    """按板块成分股汇总计算行业换手率：成交额 / 流通市值。"""
    import akshare as ak

    try:
        detail = ak.stock_sector_detail(sector=label)
        amount = pd.to_numeric(detail["amount"], errors="coerce").sum()
        nmc = pd.to_numeric(detail["nmc"], errors="coerce").sum()
        if nmc and nmc > 0:
            # nmc 单位为万元，amount 单位为元
            return round(float(amount) / (float(nmc) * 1e4) * 100, 2)
    except Exception as exc:
        print(f"[warn] 板块 {label} 换手率获取失败：{exc}")
    return None


def clean_records(records):
    """把 numpy / NaN 转成可 JSON 序列化的值。"""
    result = []
    for rec in records:
        item = {}
        for key, value in rec.items():
            if isinstance(value, (pd.Timestamp, datetime)):
                value = value.strftime("%Y-%m-%d %H:%M:%S")
            elif hasattr(value, "item"):
                value = value.item()
            if isinstance(value, float):
                if pd.isna(value):
                    value = None
                else:
                    value = round(value, 4)
            item[key] = value
        result.append(item)
    return result


def _clamp(value, lo=0.0, hi=100.0):
    return max(lo, min(hi, value))


def _score_from_pct(pct, scale=3.0):
    """把涨跌幅映射成 0~100 的情绪分。"""
    if pct is None:
        return 50.0
    return _clamp(50 + pct / scale * 50)


def _position_label(position):
    if position >= 80:
        return "重仓"
    if position >= 60:
        return "中高仓"
    if position >= 40:
        return "半仓"
    if position >= 20:
        return "轻仓"
    return "空仓"


def _prediction_view(value):
    if value >= 60:
        return "偏多"
    if value <= 40:
        return "偏空"
    return "中性"


def _model_from_score(score, momentum):
    """由情绪分与短期动量分生成情绪观点、仓位建议和未来预测。"""
    if score >= 80:
        view = "乐观"
    elif score >= 60:
        view = "偏多"
    elif score > 40:
        view = "中性"
    elif score > 20:
        view = "偏空"
    else:
        view = "悲观"

    # 温和仓位：以 50% 为中枢，按情绪分上下浮动（0.5 倍），整体压缩在 20%~80%
    position = int(round((50 + (score - 50) * 0.5) / 10) * 10)
    position = int(_clamp(position, 20, 80))
    position_label = _position_label(position)

    horizons = [
        ("未来一周", _clamp(0.6 * score + 0.4 * momentum)),
        ("未来一个月", _clamp(50 + (score - 50) * 0.6)),
        ("未来一个季度", _clamp(50 + (score - 50) * 0.35)),
        ("未来一年", _clamp(50 + (score - 50) * 0.15)),
    ]
    predictions = []
    for name, value in horizons:
        value = round(value, 1)
        predictions.append({"周期": name, "得分": value, "观点": _prediction_view(value)})

    return {
        "情绪得分": score,
        "情绪观点": view,
        "适合仓位": position,
        "仓位建议": position_label,
        "未来预测": predictions,
    }


def apply_strategy(model, strategy):
    """顺势保持原结果；逆势仅将仓位与未来一周得分取反（100-原值），其余不变。"""
    if strategy != "逆势":
        return model
    result = dict(model)
    position = 100 - model["适合仓位"]
    result["适合仓位"] = position
    result["仓位建议"] = _position_label(position)
    predictions = [dict(p) for p in model["未来预测"]]
    if predictions:
        inverted = round(100 - predictions[0]["得分"], 1)
        predictions[0]["得分"] = inverted
        predictions[0]["观点"] = _prediction_view(inverted)
    result["未来预测"] = predictions
    return result


_VIEW_EN = {"乐观": "Optimistic", "偏多": "Bullish", "中性": "Neutral", "偏空": "Bearish", "悲观": "Pessimistic"}
_POS_EN = {"重仓": "Heavy", "中高仓": "Medium-High", "半仓": "Half", "轻仓": "Light", "空仓": "Empty"}
_PERIOD_EN = {"未来一周": "1 Week", "未来一个月": "1 Month", "未来一个季度": "1 Quarter", "未来一年": "1 Year"}
_STRATEGY_EN = {"顺势": "Trend", "逆势": "Contrarian"}


def bilingual_strategy(strategy):
    return f"{strategy} / {_STRATEGY_EN.get(strategy, strategy)}"


def bilingual_model(model):
    """将美股模型输出转为中英文双语展示。"""
    result = dict(model)
    result["情绪观点"] = f"{model['情绪观点']} / {_VIEW_EN.get(model['情绪观点'], model['情绪观点'])}"
    result["仓位建议"] = f"{model['仓位建议']} / {_POS_EN.get(model['仓位建议'], model['仓位建议'])}"
    predictions = []
    for p in model["未来预测"]:
        q = dict(p)
        q["周期"] = f"{p['周期']} / {_PERIOD_EN.get(p['周期'], p['周期'])}"
        q["观点"] = f"{p['观点']} / {_VIEW_EN.get(p['观点'], p['观点'])}"
        predictions.append(q)
    result["未来预测"] = predictions
    return result


def build_model(s):
    """基于市场广度、涨跌停、平均涨跌幅、指数动量生成情绪/仓位/未来预测。"""
    ov = s["市场概览"]
    total = ov["上涨家数"] + ov["下跌家数"]
    breadth = ov["上涨家数"] / total * 100 if total else 50
    zt, dt = ov["涨停家数"] or 0, ov["跌停家数"] or 0
    limit_ratio = zt / (zt + dt) * 100 if (zt + dt) else 50
    avg_score = _score_from_pct(ov.get("平均涨跌幅(%)"), 3.0)
    idx_pcts = [i["涨跌幅"] for i in s["主要指数"] if i.get("涨跌幅") is not None]
    idx_score = _score_from_pct(sum(idx_pcts) / len(idx_pcts), 2.0) if idx_pcts else 50

    score = round(0.35 * breadth + 0.25 * avg_score + 0.15 * limit_ratio + 0.25 * idx_score, 1)
    return _model_from_score(score, avg_score)


def build_snapshot(trade_date):
    print("正在获取全市场行情...")
    spot = fetch_spot()
    print(f"  共 {len(spot)} 只个股")

    print("正在获取主要指数...")
    indices = fetch_indices()

    date_str = trade_date.strftime("%Y%m%d")
    print("正在获取涨停/跌停/炸板池...")
    zt = fetch_pool("stock_zt_pool_em", date_str)
    dt = fetch_pool("stock_zt_pool_dtgc_em", date_str)
    zb = fetch_pool("stock_zt_pool_zbgc_em", date_str)

    print("正在获取行业板块...")
    sectors = fetch_sectors()

    pct = spot["涨跌幅"].dropna()
    up = int((pct > 0).sum())
    down = int((pct < 0).sum())
    flat = int((pct == 0).sum())
    up5 = int((pct >= 5).sum())
    down5 = int((pct <= -5).sum())

    total_amount = round(float(spot["成交额"].sum()) / 1e8, 2)

    # 涨跌停家数优先用东财池，失败则按涨跌幅近似
    zt_count = len(zt) if zt is not None else int((pct >= 9.8).sum())
    dt_count = len(dt) if dt is not None else int((pct <= -9.8).sum())
    zb_count = len(zb) if zb is not None else None
    seal_rate = None
    if zb_count is not None and (zt_count + zb_count) > 0:
        seal_rate = round(zt_count / (zt_count + zb_count) * 100, 2)

    buckets = [
        ("涨超9%", int((pct >= 9).sum())),
        ("涨5%~9%", int(((pct >= 5) & (pct < 9)).sum())),
        ("涨0%~5%", int(((pct > 0) & (pct < 5)).sum())),
        ("平盘", flat),
        ("跌0%~5%", int(((pct < 0) & (pct > -5)).sum())),
        ("跌5%~9%", int(((pct <= -5) & (pct > -9)).sum())),
        ("跌超9%", int((pct <= -9).sum())),
    ]

    # 涨停梯队
    zt_ladder = []
    zt_dist = {}
    max_board = 0
    if zt is not None and not zt.empty and "连板数" in zt.columns:
        boards = pd.to_numeric(zt["连板数"], errors="coerce").fillna(1).astype(int)
        max_board = int(boards.max())
        zt_dist = {f"{k}板": int((boards == k).sum()) for k in sorted(boards.unique())}
        zt_sorted = zt.assign(_boards=boards).sort_values(
            ["_boards", "首次封板时间"] if "首次封板时间" in zt.columns else ["_boards"],
            ascending=[False, True] if "首次封板时间" in zt.columns else [False],
        )
        cols = ["代码", "名称", "连板数", "所属行业", "最新价", "涨跌幅", "封板资金", "成交额"]
        zt_ladder = clean_records(zt_sorted[cols].head(15).to_dict("records"))

    # 行业板块
    sector_up, sector_down = [], []
    sector_focus = {}
    if sectors is not None and not sectors.empty:
        sec = sectors.sort_values("涨跌幅", ascending=False)
        cols = ["板块", "涨跌幅", "公司家数", "总成交额", "股票名称"]
        sector_up = clean_records(sec[cols].head(8).to_dict("records"))
        sector_down = clean_records(sec[cols].tail(5).iloc[::-1].to_dict("records"))
        for rec in sector_up + sector_down:
            amount = rec.pop("总成交额", None)
            rec["总成交额(亿)"] = round(amount / 1e8, 2) if isinstance(amount, (int, float)) else None

        print("正在获取板块换手率...")
        strongest = sectors.sort_values("涨跌幅", ascending=False).iloc[0]
        hottest = sectors.sort_values("总成交额", ascending=False).iloc[0]
        for key, row in (("最强", strongest), ("最热", hottest)):
            sector_focus[key] = {
                "板块": row["板块"],
                "涨跌幅": round(float(row["涨跌幅"]), 2),
                "换手率(%)": fetch_sector_turnover(row["label"]),
                "成交额(亿)": round(float(row["总成交额"]) / 1e8, 2),
                "领涨股": row.get("股票名称", ""),
            }

    # 个股榜单
    gain_cols = ["代码", "名称", "最新价", "涨跌幅", "成交额"]
    top_gainers = clean_records(
        spot.sort_values("涨跌幅", ascending=False)[gain_cols].head(10).to_dict("records")
    )
    top_losers = clean_records(
        spot.sort_values("涨跌幅", ascending=True)[gain_cols].head(10).to_dict("records")
    )
    top_turnover = clean_records(
        spot.sort_values("成交额", ascending=False)[gain_cols].head(10).to_dict("records")
    )
    for rec in top_gainers + top_losers + top_turnover:
        if rec.get("成交额") is not None:
            rec["成交额(亿)"] = round(rec.pop("成交额") / 1e8, 2)

    dt_list = []
    if dt is not None and not dt.empty:
        cols = [c for c in ["代码", "名称", "最新价", "涨跌幅", "连续跌停", "所属行业"] if c in dt.columns]
        dt_list = clean_records(dt.sort_values("涨跌幅")[cols].head(10).to_dict("records"))

    snapshot = {
        "生成时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "数据日期": trade_date.strftime("%Y-%m-%d"),
        "市场概览": {
            "上涨家数": up,
            "下跌家数": down,
            "平盘家数": flat,
            "涨停家数": zt_count,
            "跌停家数": dt_count,
            "炸板家数": zb_count,
            "封板率(%)": seal_rate,
            "涨超5%家数": up5,
            "跌超5%家数": down5,
            "总成交额(亿)": total_amount,
            "平均涨跌幅(%)": round(float(pct.mean()), 2) if not pct.empty else None,
            "涨跌比": round(up / down, 2) if down else None,
        },
        "涨跌幅分布": [{"区间": k, "家数": v} for k, v in buckets],
        "主要指数": indices,
        "涨停梯队": {"最高连板": max_board, "连板分布": zt_dist, "个股": zt_ladder},
        "跌停股": dt_list,
        "行业板块": {"领涨": sector_up, "领跌": sector_down},
        "板块焦点": sector_focus,
        "个股榜单": {"涨幅榜": top_gainers, "跌幅榜": top_losers, "成交额榜": top_turnover},
    }
    snapshot["模型"] = build_model(snapshot)
    return snapshot


US_INDICES = [
    ("us.INX", "标普500 / S&P 500", "usSPY"),
    ("usNDX", "纳指100 / Nasdaq 100", "usQQQ"),
    ("usDJI", "道琼斯 / Dow Jones", "usDIA"),
]

SPY_HOLDINGS_URL = (
    "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-spy.xlsx"
)
DIA_HOLDINGS_URL = (
    "https://www.ssga.com/us/en/intermediary/library-content/products/fund-data/etfs/us/holdings-daily-us-en-dia.xlsx"
)
QQQ_COMPONENTS_URL = "https://www.slickcharts.com/nasdaq100"

US_SECTORS = [
    ("usXLK", "科技 / Tech"),
    ("usXLF", "金融 / Financials"),
    ("usXLE", "能源 / Energy"),
    ("usXLV", "医疗保健 / Health Care"),
    ("usXLY", "可选消费 / Cons. Disc."),
    ("usXLP", "必需消费 / Cons. Staples"),
    ("usXLI", "工业 / Industrials"),
    ("usXLB", "原材料 / Materials"),
    ("usXLRE", "房地产 / Real Estate"),
    ("usXLU", "公用事业 / Utilities"),
    ("usXLC", "通信服务 / Comm. Services"),
]


def fetch_us_quotes(codes):
    """腾讯行情：美股指数 / ETF 快照。"""
    resp = requests.get(f"https://qt.gtimg.cn/q={','.join(codes)}", timeout=15)
    resp.encoding = "gbk"
    quotes = {}
    for line in resp.text.strip().splitlines():
        if "=" not in line:
            continue
        head, body = line.split("=", 1)
        code = head.replace("v_", "").strip()
        fields = body.strip().strip('";').split("~")
        if len(fields) < 44:
            continue
        try:
            price = float(fields[3])
            change = float(fields[31])
            pct = float(fields[32])
        except ValueError:
            continue
        amount = None
        if fields[37] not in ("", "-"):
            try:
                amount = round(float(fields[37]) / 1e8, 2)
            except ValueError:
                amount = None
        turnover = None
        if fields[43] not in ("", "-"):
            try:
                turnover = round(float(fields[43]), 2)
            except ValueError:
                turnover = None
        quotes[code] = {
            "代码": code,
            "名称": fields[1],
            "最新价": price,
            "涨跌额": change,
            "涨跌幅": pct,
            "成交额(亿)": amount,
            "换手率(%)": turnover,
            "时间": fields[30],
        }
    return quotes


def _holdings_tickers(url):
    """从 SPDR 持仓 xlsx 中提取成分股代码。"""
    resp = requests.get(url, headers={"User-Agent": UA}, timeout=20)
    resp.raise_for_status()
    df = pd.read_excel(io.BytesIO(resp.content), header=None)
    tickers = []
    for value in df.iloc[5:, 1].tolist():
        s = str(value).strip()
        if re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,6}", s):
            tickers.append(s)
    return sorted(set(tickers))


def _qqq_tickers():
    """从 slickcharts 纳指100成分表提取成分股代码。"""
    resp = requests.get(QQQ_COMPONENTS_URL, headers={"User-Agent": UA}, timeout=20)
    resp.raise_for_status()
    tickers = re.findall(
        r'<tr><td>\d+</td>.*?<a href="/symbol/[^"]+">[^<]+</a></td><td><a href="/symbol/([A-Z0-9.\-]+)">',
        resp.text,
    )
    return sorted(set(tickers))


def fetch_us_amounts(tickers):
    """批量获取美股个股成交额（美元）。"""
    amounts = {}
    codes = [f"us{t}" for t in tickers]
    for i in range(0, len(codes), 60):
        batch = codes[i : i + 60]
        resp = requests.get("https://qt.gtimg.cn/q=" + ",".join(batch), headers={"User-Agent": UA}, timeout=15)
        resp.encoding = "gbk"
        for line in resp.text.strip().splitlines():
            if "=" not in line:
                continue
            head, body = line.split("=", 1)
            code = head.replace("v_", "").strip()
            fields = body.strip().strip('";').split("~")
            if len(fields) < 38:
                continue
            try:
                amounts[code[2:]] = float(fields[37])
            except ValueError:
                continue
    return amounts


def build_us_snapshot():
    print("正在获取美股行情...")
    codes = [c for c, _, _ in US_INDICES] + [p for _, _, p in US_INDICES] + [c for c, _ in US_SECTORS]
    quotes = fetch_us_quotes(codes)
    if not quotes:
        raise RuntimeError("美股行情获取失败")

    print("正在获取美股指数成分股成交额...")
    constituent_map = {}
    for code, name, _proxy in US_INDICES:
        try:
            if code == "us.INX":
                ts = _holdings_tickers(SPY_HOLDINGS_URL)
            elif code == "usNDX":
                ts = _qqq_tickers()
            else:
                ts = _holdings_tickers(DIA_HOLDINGS_URL)
            constituent_map[code] = ts
        except Exception as exc:
            print(f"[warn] {name} 成分股获取失败，改用 ETF 成交额代理：{exc}")
            constituent_map[code] = []
    all_tickers = sorted({t for ts in constituent_map.values() for t in ts})
    amounts = fetch_us_amounts(all_tickers) if all_tickers else {}

    data_date = None
    indices = []
    for code, name, proxy in US_INDICES:
        q = quotes.get(code)
        if not q:
            continue
        if not data_date and q.get("时间"):
            data_date = q["时间"][:10]
        pq = quotes.get(proxy) or {}
        proxy_amount = pq.get("成交额(亿)")
        ts = constituent_map.get(code) or []
        total = sum(amounts.get(t, 0.0) for t in ts)
        amount_yi = round(total / 1e8, 2) if ts and total > 0 else proxy_amount
        indices.append(
            {
                "代码": code,
                "名称": name,
                "最新价": round(q["最新价"], 2),
                "涨跌额": round(q["涨跌额"], 2),
                "涨跌幅": round(q["涨跌幅"], 2),
                "成交额(亿)": amount_yi,
                "成分股数": len(ts) if ts else None,
            }
        )
    if not data_date:
        data_date = datetime.now().strftime("%Y-%m-%d")

    sectors = []
    for code, name in US_SECTORS:
        q = quotes.get(code)
        if not q:
            continue
        sectors.append(
            {
                "板块": name,
                "涨跌幅": round(q["涨跌幅"], 2),
                "成交额(亿)": q.get("成交额(亿)"),
                "换手率(%)": q.get("换手率(%)"),
            }
        )
    sectors_sorted = sorted(sectors, key=lambda x: x["涨跌幅"], reverse=True)
    strongest = sectors_sorted[0] if sectors_sorted else None
    hottest = max(sectors, key=lambda x: x["成交额(亿)"] or 0) if sectors else None

    idx_pcts = [i["涨跌幅"] for i in indices]
    idx_score = sum(_score_from_pct(p, 2.0) for p in idx_pcts) / len(idx_pcts) if idx_pcts else 50
    up_sec = sum(1 for x in sectors if x["涨跌幅"] > 0)
    breadth = up_sec / len(sectors) * 100 if sectors else 50
    avg_sec = sum(x["涨跌幅"] for x in sectors) / len(sectors) if sectors else 0.0
    sec_score = _score_from_pct(avg_sec, 2.0)
    score = round(0.5 * idx_score + 0.25 * breadth + 0.25 * sec_score, 1)

    snapshot = {
        "生成时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "数据日期": data_date,
        "类型": "美股",
        "市场概览": {
            "上涨板块": up_sec,
            "下跌板块": len(sectors) - up_sec,
            "平均涨跌幅(%)": round(avg_sec, 2),
            "三大指数平均涨跌幅(%)": round(sum(idx_pcts) / len(idx_pcts), 2) if idx_pcts else None,
        },
        "主要指数": indices,
        "行业板块": sectors_sorted,
        "板块焦点": {"最强": strongest, "最热": hottest},
        "模型": _model_from_score(score, idx_score),
    }
    return snapshot


def render_us_markdown(s):
    lines = [f"# 美股每日快照 / US Daily Snapshot（{s['数据日期']}）", ""]
    lines.append(
        f"> 策略 / Strategy：{s.get('策略', '顺势 / Trend')}　"
        "数据来源 / Source：腾讯行情（美股指数与行业 ETF 代理 / Tencent quotes: US indices & sector ETFs）"
    )
    lines.append("")
    lines.append("## 一、主要指数 / Major Indices")
    lines.append("")
    rows = [
        [i["名称"], fmt_num(i["最新价"]), pct_str(i["涨跌幅"]), f"{i['涨跌额']:+.2f}", fmt_num(i["成交额(亿)"])]
        for i in s["主要指数"]
    ]
    lines.append(table(["指数 / Index", "收盘 / Close", "涨跌幅 / Change", "涨跌额 / Chg", "成交额(亿) / Turnover ($100M)"], rows))
    lines.append("")
    lines.append("## 二、行业板块 / Sector ETFs（SPDR 行业 ETF）")
    lines.append("")
    rows = [
        [x["板块"], pct_str(x["涨跌幅"]), fmt_num(x["成交额(亿)"]), f"{x['换手率(%)']:.2f}%" if x.get("换手率(%)") is not None else "-"]
        for x in s["行业板块"]
    ]
    lines.append(table(["板块 / Sector", "涨跌幅 / Change", "成交额(亿) / Turnover ($100M)", "换手率 / Turnover Rate"], rows))
    lines.append("")
    model = s.get("模型", {})
    lines.append("## 三、模型验证 / Model Validation")
    lines.append("")
    lines.append(f"- 市场情绪 / Sentiment：{model['情绪得分']:.0f} / 100（{model['情绪观点']}）")
    lines.append(f"- 适合仓位 / Position：{model['适合仓位']}%（{model['仓位建议']}）")
    preds = "；".join(f"{p['周期']} {p['观点']}（{p['得分']:.0f}）" for p in model["未来预测"])
    lines.append(f"- 整体市场预测 / Overall Market Forecast：{preds}")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(
        "> 量化模型持续验证中，不做任何投资建议，对此不负任何法律责任！ / "
        "Quantitative model under continuous validation. Not investment advice. No liability accepted!"
    )
    return "\n".join(lines)


def fmt_num(value, digits=2):
    if value is None:
        return "-"
    if isinstance(value, (int,)):
        return f"{value:,}"
    if isinstance(value, float):
        return f"{value:,.{digits}f}"
    return str(value)


def pct_str(value):
    if value is None:
        return "-"
    return f"{value:+.2f}%"


def table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join([" --- "] * len(headers)) + "|"]
    for row in rows:
        lines.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(lines)


def render_markdown(s):
    ov = s["市场概览"]
    lines = []
    lines.append(f"# A股每日快照（{s['数据日期']}）")
    lines.append("")
    lines.append(f"> 策略：{s.get('策略', '顺势')}　数据来源：新浪财经 / 腾讯行情 / 东方财富")
    lines.append("")

    lines.append("## 一、市场概览")
    lines.append("")
    lines.append(
        table(
            ["指标", "数值", "指标", "数值"],
            [
                ["上涨家数", f"{ov['上涨家数']:,}", "下跌家数", f"{ov['下跌家数']:,}"],
                ["平盘家数", f"{ov['平盘家数']:,}", "涨跌比", fmt_num(ov["涨跌比"])],
                ["涨停家数", f"{ov['涨停家数']:,}", "跌停家数", f"{ov['跌停家数']:,}"],
                ["涨超5%", f"{ov['涨超5%家数']:,}", "跌超5%", f"{ov['跌超5%家数']:,}"],
                ["炸板家数", fmt_num(ov["炸板家数"]), "封板率", f"{ov['封板率(%)']:.2f}%" if ov["封板率(%)"] is not None else "-"],
                ["总成交额", f"{ov['总成交额(亿)']:,.2f} 亿", "平均涨跌幅", pct_str(ov["平均涨跌幅(%)"])],
            ],
        )
    )
    lines.append("")

    lines.append("### 涨跌幅分布")
    lines.append("")
    lines.append(table(["区间", "家数"], [[b["区间"], f"{b['家数']:,}"] for b in s["涨跌幅分布"]]))
    lines.append("")

    lines.append("## 二、主要指数")
    lines.append("")
    idx_rows = [
        [i["名称"], fmt_num(i["最新价"]), pct_str(i["涨跌幅"]), fmt_num(i["涨跌额"]), fmt_num(i["成交额(亿)"])]
        for i in s["主要指数"]
    ]
    lines.append(table(["指数", "收盘", "涨跌幅", "涨跌额", "成交额(亿)"], idx_rows))
    lines.append("")

    lines.append("## 三、涨停梯队")
    lines.append("")
    ladder = s["涨停梯队"]
    if ladder["连板分布"]:
        dist_text = "，".join(f"{k} {v} 家" for k, v in ladder["连板分布"].items())
        lines.append(f"- 涨停 {ov['涨停家数']} 家，最高 {ladder['最高连板']} 连板；连板分布：{dist_text}")
    else:
        lines.append(f"- 涨停 {ov['涨停家数']} 家（涨停池数据不可用，仅显示统计）")
    lines.append("")
    if ladder["个股"]:
        rows = []
        for st in ladder["个股"]:
            seal = st.get("封板资金")
            seal_yi = f"{seal / 1e8:.2f}" if isinstance(seal, (int, float)) else "-"
            rows.append(
                [
                    st.get("代码", "-"),
                    st.get("名称", "-"),
                    f"{int(st.get('连板数') or 1)}板",
                    st.get("所属行业", "-"),
                    fmt_num(st.get("最新价")),
                    pct_str(st.get("涨跌幅")),
                    seal_yi,
                ]
            )
        lines.append(table(["代码", "名称", "连板", "行业", "最新价", "涨跌幅", "封板资金(亿)"], rows))
        lines.append("")

    if s["跌停股"]:
        lines.append("### 跌停股")
        lines.append("")
        rows = [
            [
                d.get("代码", "-"),
                d.get("名称", "-"),
                fmt_num(d.get("最新价")),
                pct_str(d.get("涨跌幅")),
                d.get("连续跌停", "-"),
                d.get("所属行业", "-"),
            ]
            for d in s["跌停股"]
        ]
        lines.append(table(["代码", "名称", "最新价", "涨跌幅", "连续跌停", "行业"], rows))
        lines.append("")

    lines.append("## 四、行业板块")
    lines.append("")
    for title, key in (("领涨板块", "领涨"), ("领跌板块", "领跌")):
        data = s["行业板块"][key]
        if data:
            lines.append(f"### {title}")
            lines.append("")
            rows = [
                [
                    x.get("板块", "-"),
                    pct_str(x.get("涨跌幅")),
                    x.get("公司家数", "-"),
                    fmt_num(x.get("总成交额(亿)")),
                    x.get("股票名称", "-"),
                ]
                for x in data
            ]
            lines.append(table(["板块", "涨跌幅", "公司家数", "成交额(亿)", "领涨股"], rows))
            lines.append("")

    lines.append("## 五、个股榜单")
    lines.append("")
    for title, key in (("涨幅榜", "涨幅榜"), ("跌幅榜", "跌幅榜"), ("成交额榜", "成交额榜")):
        data = s["个股榜单"][key]
        if data:
            lines.append(f"### {title}")
            lines.append("")
            rows = [
                [
                    x.get("代码", "-"),
                    x.get("名称", "-"),
                    fmt_num(x.get("最新价")),
                    pct_str(x.get("涨跌幅")),
                    fmt_num(x.get("成交额(亿)")),
                ]
                for x in data
            ]
            lines.append(table(["代码", "名称", "最新价", "涨跌幅", "成交额(亿)"], rows))
            lines.append("")

    model = s.get("模型", {})
    if model:
        lines.append("## 六、模型验证")
        lines.append("")
        lines.append(f"- 市场情绪：{model['情绪得分']:.0f} / 100（{model['情绪观点']}）")
        lines.append(f"- 适合仓位：{model['适合仓位']}%（{model['仓位建议']}）")
        preds = "；".join(f"{p['周期']} {p['观点']}（{p['得分']:.0f}）" for p in model["未来预测"])
        lines.append(f"- 整体市场预测：{preds}")
        lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("> 量化模型持续验证中，不做任何投资建议，对此不负任何法律责任！")
    return "\n".join(lines)


BG = "#f4f6fa"
CARD = "#ffffff"
TEXT = "#1f2937"
MUTED = "#6b7280"
HEADER_BG = "#13294b"

# 情绪色带：绿（悲观）→ 灰（中性）→ 橙 → 红（乐观）
COLOR_STOPS = [
    (0.00, (21, 128, 61)),
    (0.25, (34, 197, 94)),
    (0.50, (100, 116, 139)),
    (0.75, (234, 88, 12)),
    (1.00, (220, 38, 38)),
]

# 美股情绪色带：红（悲观）→ 橙 → 灰（中性）→ 绿 → 深绿（乐观）
US_COLOR_STOPS = [
    (0.00, (220, 38, 38)),
    (0.25, (234, 88, 12)),
    (0.50, (100, 116, 139)),
    (0.75, (22, 163, 74)),
    (1.00, (21, 128, 61)),
]

_FONT_CACHE = {}


def _font(size, bold=False):
    key = (size, bold)
    if key not in _FONT_CACHE:
        candidates = (
            ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simhei.ttf"]
            if bold
            else ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"]
        )
        path = next((p for p in candidates if Path(p).exists()), None)
        if path:
            _FONT_CACHE[key] = ImageFont.truetype(path, size)
        else:
            _FONT_CACHE[key] = ImageFont.load_default()
    return _FONT_CACHE[key]


def sentiment_color(score, stops=None):
    """0=最悲观，50=中性（灰），100=最乐观；stops 默认为 A 股色带。"""
    stops = stops or COLOR_STOPS
    t = _clamp(score, 0, 100) / 100
    for (p0, c0), (p1, c1) in zip(stops, stops[1:]):
        if t <= p1:
            local = 0 if p1 == p0 else (t - p0) / (p1 - p0)
            return tuple(int(round(a + (b - a) * local)) for a, b in zip(c0, c1))
    return stops[-1][1]


def _amount_text(amount):
    if amount is None:
        return "-"
    if amount >= 10000:
        return f"{amount / 10000:.2f}万亿"
    return f"{amount:.0f}亿"


def render_png(
    snapshot,
    out_path,
    title="A股每日快照",
    zones=None,
    focus_titles=("最强板块", "最热板块"),
    palette=None,
    color_labels=("悲观（绿色）", "乐观（红色）"),
    bilingual=False,
):
    """按情绪看板样式渲染 PNG。"""
    s = snapshot
    model = s.get("模型") or build_model(s)
    score = model["情绪得分"]

    def sc(value):
        return sentiment_color(value, palette)

    if bilingual:
        L = {
            "date": "数据日期 / Date",
            "gen": "生成时间 / Generated",
            "strategy": "策略 / Strategy",
            "sentiment": "情绪 / Sentiment",
            "market_sentiment": "市场情绪 / Market Sentiment",
            "amount": "成交额 / Turnover",
            "turnover": "换手率 / Turnover",
            "position": "适合仓位 / Position",
            "advice": "仓位建议 / Advice",
            "forecast": "整体市场预测 / Overall Market Forecast",
            "forecast_note": "模型综合指数动量、行业板块广度与均值回归 / Model: index momentum, sector breadth & mean reversion",
            "legend": "颜色说明 / Color Legend",
            "neutral": "中性 / Neutral",
            "disclaimer": "量化模型持续验证中，不做任何投资建议，对此不负任何法律责任！ / Quantitative model under continuous validation. Not investment advice. No liability accepted!",
            "ticks": ("0% 空仓/Empty", "25% 轻仓/Light", "50% 半仓/Half", "75% 中高仓/Med-High", "100% 重仓/Heavy"),
        }
    else:
        L = {
            "date": "数据日期",
            "gen": "生成时间",
            "strategy": "策略",
            "sentiment": "情绪",
            "market_sentiment": "市场情绪",
            "amount": "成交额",
            "turnover": "换手率",
            "position": "适合仓位",
            "advice": "仓位建议",
            "forecast": "整体市场预测",
            "forecast_note": "模型综合市场广度、涨跌停、指数动量与均值回归",
            "legend": "颜色说明",
            "neutral": "中性",
            "disclaimer": "量化模型持续验证中，不做任何投资建议，对此不负任何法律责任！",
            "ticks": ("0% 空仓", "25% 轻仓", "50% 半仓", "75% 中高仓", "100% 重仓"),
        }

    main_color = sc(score)
    focus = s.get("板块焦点") or {}

    W, M = 1280, 36
    CW = W - 2 * M
    img = Image.new("RGB", (W, 1700), BG)
    draw = ImageDraw.Draw(img)
    y = M

    # ---------- 顶部标题栏 ----------
    draw.rounded_rectangle([M, y, M + CW, y + 104], radius=16, fill=HEADER_BG)
    draw.text((M + 28, y + 38), title, font=_font(32, True), fill="#ffffff", anchor="lm")
    draw.text(
        (M + 28, y + 76),
        f"{L['date']} {s['数据日期']}　{L['strategy']} {s.get('策略', '顺势')}",
        font=_font(15),
        fill="#b9c6da",
        anchor="lm",
    )
    chip_text = f"{L['sentiment']} {score:.0f} · {model['情绪观点']}"
    chip_font = _font(16, True)
    chip_w = draw.textlength(chip_text, font=chip_font) + 40
    chip_x1 = M + CW - 28
    chip_x0 = chip_x1 - chip_w
    draw.rounded_rectangle([chip_x0, y + 30, chip_x1, y + 74], radius=22, fill=main_color)
    draw.text(((chip_x0 + chip_x1) / 2, y + 52), chip_text, font=chip_font, fill="#ffffff", anchor="mm")
    y += 104 + 18

    # ---------- 上半圆情绪仪表 ----------
    R_out, ring_w = 280, 26
    inner_r = R_out - ring_w - 16
    card_top = y
    card_h = R_out + 46 + 70
    draw.rounded_rectangle([M, card_top, M + CW, card_top + card_h], radius=16, fill=CARD)
    cx = W / 2
    cy = card_top + 46 + R_out

    # 外圈：整体市场情绪颜色
    bbox = [cx - R_out, cy - R_out, cx + R_out, cy + R_out]
    draw.arc(bbox, 180, 360, fill=main_color, width=ring_w)
    cap = ring_w / 2
    for ang in (180, 360):
        px = cx + (R_out - cap) * math.cos(math.radians(ang))
        py = cy + (R_out - cap) * math.sin(math.radians(ang))
        draw.ellipse([px - cap, py - cap, px + cap, py + cap], fill=main_color)

    # 内圈：三个扇形
    if zones is None:
        idx_map = {i["代码"]: i for i in s["主要指数"]}
        zones = []
        for name, code in (("上证指数", "sh000001"), ("创业板指", "sz399006"), ("科创50", "sh000688")):
            data = idx_map.get(code, {})
            zones.append({"名称": name, "涨跌幅": data.get("涨跌幅") or 0.0, "成交额(亿)": data.get("成交额(亿)")})
    for i, zone in enumerate(zones[:3]):
        start = 180 + i * 60
        end = start + 60
        pct = zone.get("涨跌幅") or 0.0
        zcolor = sc(_score_from_pct(pct, 3.0))
        draw.pieslice([cx - inner_r, cy - inner_r, cx + inner_r, cy + inner_r], start + 1.2, end - 1.2, fill=zcolor)
        mid = math.radians((start + end) / 2)
        lr = inner_r * 0.60
        tx = cx + lr * math.cos(mid)
        ty = cy + lr * math.sin(mid)
        amount_text = zone.get("成交额文本") or _amount_text(zone.get("成交额(亿)"))
        if bilingual:
            draw.text((tx, ty - 30), zone.get("名称", "-"), font=_font(13, True), fill="#ffffff", anchor="mm")
            draw.text((tx, ty - 6), pct_str(pct), font=_font(23, True), fill="#ffffff", anchor="mm")
            draw.text((tx, ty + 24), L["amount"], font=_font(10), fill="#f1f5f9", anchor="mm")
            draw.text((tx, ty + 40), amount_text, font=_font(13, True), fill="#ffffff", anchor="mm")
        else:
            draw.text((tx, ty - 22), zone.get("名称", "-"), font=_font(17, True), fill="#ffffff", anchor="mm")
            draw.text((tx, ty + 6), pct_str(pct), font=_font(25, True), fill="#ffffff", anchor="mm")
            draw.text((tx, ty + 34), f"{L['amount']} {amount_text}", font=_font(13), fill="#f1f5f9", anchor="mm")

    draw.text(
        (cx, cy + 28),
        f"{L['market_sentiment']} {score:.0f} / 100 · {model['情绪观点']}",
        font=_font(18 if bilingual else 20, True),
        fill=main_color,
        anchor="mm",
    )
    y = card_top + card_h + 16

    # ---------- 横杠：最强板块 / 最热板块 ----------
    bar_h = 92
    half = (CW - 8) / 2
    blocks = [
        (focus_titles[0], focus.get("最强"), M),
        (focus_titles[1], focus.get("最热"), M + half + 8),
    ]
    for title, data, bx in blocks:
        data = data or {}
        pct = data.get("涨跌幅") or 0.0
        bcolor = sc(_score_from_pct(pct, 5.0))
        draw.rounded_rectangle([bx, y, bx + half, y + bar_h], radius=14, fill=bcolor)
        title_font = _font(13 if bilingual else 14)
        name_font = _font(20 if bilingual else 22, True)
        draw.text((bx + 22, y + 28), title, font=title_font, fill="#eef2f7", anchor="lm")
        title_w = draw.textlength(title, font=title_font)
        draw.text((bx + 22 + title_w + 12, y + 28), data.get("板块", "-"), font=name_font, fill="#ffffff", anchor="lm")
        turnover = data.get("换手率(%)")
        turn_text = f"{L['turnover']} {turnover:.2f}%" if isinstance(turnover, (int, float)) else f"{L['turnover']} -"
        draw.text((bx + 22, y + 64), f"{pct_str(pct)}　{turn_text}", font=_font(15 if bilingual else 16), fill="#ffffff", anchor="lm")
    y += bar_h + 16

    # ---------- 适合仓位 ----------
    pos = model["适合仓位"]
    pos_label = model["仓位建议"]
    pcolor = sc(pos)
    card_h = 118
    draw.rounded_rectangle([M, y, M + CW, y + card_h], radius=16, fill=CARD)
    draw.text((M + 26, y + 34), L["position"], font=_font(13 if bilingual else 15), fill=MUTED, anchor="lm")
    pos_text = f"{pos}%"
    draw.text((M + 26, y + 78), pos_text, font=_font(42, True), fill=pcolor, anchor="lm")
    pos_w = draw.textlength(pos_text, font=_font(42, True))
    badge_font = _font(15, True)
    badge_w = draw.textlength(pos_label, font=badge_font) + 28
    badge_x0 = M + 26 + pos_w + 16
    draw.rounded_rectangle([badge_x0, y + 64, badge_x0 + badge_w, y + 92], radius=14, fill=pcolor)
    draw.text((badge_x0 + badge_w / 2, y + 78), pos_label, font=badge_font, fill="#ffffff", anchor="mm")

    bar_x0, bar_x1, bar_y, bar_h2 = M + 400, M + CW - 28, y + 56, 16
    draw.text((bar_x0, y + 32), L["advice"], font=_font(13 if bilingual else 14), fill=MUTED, anchor="lm")
    draw.rounded_rectangle([bar_x0, bar_y, bar_x1, bar_y + bar_h2], radius=8, fill="#e5e9f0")
    if pos > 0:
        fill_w = max(bar_h2, (bar_x1 - bar_x0) * pos / 100)
        draw.rounded_rectangle([bar_x0, bar_y, bar_x0 + fill_w, bar_y + bar_h2], radius=8, fill=pcolor)
    for frac, txt in zip((0, 0.25, 0.5, 0.75, 1), L["ticks"]):
        lx = bar_x0 + (bar_x1 - bar_x0) * frac
        if frac == 0:
            anchor = "lm"
        elif frac == 1:
            anchor = "rm"
        else:
            anchor = "mm"
        draw.text((lx, bar_y + 38), txt, font=_font(12), fill=MUTED, anchor=anchor)
    y += card_h + 16

    # ---------- 未来预测 ----------
    preds = model["未来预测"]
    card_h = 178
    draw.rounded_rectangle([M, y, M + CW, y + card_h], radius=16, fill=CARD)
    forecast_font = _font(15 if bilingual else 16, True)
    draw.text((M + 26, y + 34), L["forecast"], font=forecast_font, fill=TEXT, anchor="lm")
    sub_note = L["forecast_note"]
    sub_x = M + 26 + draw.textlength(L["forecast"], font=forecast_font) + 14
    draw.text((sub_x, y + 34), sub_note, font=_font(12 if bilingual else 13), fill=MUTED, anchor="lm")

    inner_x = M + 26
    inner_w = CW - 52
    gap = 14
    seg_w = (inner_w - gap * 3) / 4
    seg_y, seg_h = y + 88, 26
    draw.line([inner_x, seg_y + seg_h / 2, inner_x + inner_w, seg_y + seg_h / 2], fill="#dfe4ec", width=4)
    for i, pred in enumerate(preds):
        sx = inner_x + i * (seg_w + gap)
        pc = sc(pred["得分"])
        draw.rounded_rectangle([sx, seg_y, sx + seg_w, seg_y + seg_h], radius=13, fill=pc)
        draw.text((sx + seg_w / 2, seg_y + seg_h / 2), f"{pred['得分']:.0f}", font=_font(14, True), fill="#ffffff", anchor="mm")
        draw.text((sx + seg_w / 2, seg_y - 22), pred["观点"], font=_font(19, True), fill=pc, anchor="mm")
        draw.text((sx + seg_w / 2, seg_y + seg_h + 24), pred["周期"], font=_font(14), fill=TEXT, anchor="mm")
    y += card_h + 16

    # ---------- 颜色说明 ----------
    card_h = 116
    draw.rounded_rectangle([M, y, M + CW, y + card_h], radius=16, fill=CARD)
    draw.text((M + 26, y + 30), L["legend"], font=_font(15, True), fill=TEXT, anchor="lm")
    gx, gw, gy, gh = M + 26, CW - 52, y + 52, 16
    grad = Image.new("RGB", (gw, gh), "#ffffff")
    gd = ImageDraw.Draw(grad)
    for px in range(gw):
        gd.line([(px, 0), (px, gh)], fill=sc(px / (gw - 1) * 100))
    mask = Image.new("L", (gw, gh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, gw - 1, gh - 1], radius=gh // 2, fill=255)
    img.paste(grad, (gx, gy), mask)
    draw.text((gx, gy + gh + 18), color_labels[0], font=_font(13), fill=MUTED, anchor="lm")
    draw.text((gx + gw / 2, gy + gh + 18), L["neutral"], font=_font(13), fill=MUTED, anchor="mm")
    draw.text((gx + gw, gy + gh + 18), color_labels[1], font=_font(13), fill=MUTED, anchor="rm")
    y += card_h + 14

    # ---------- 免责声明 ----------
    disclaimer = L["disclaimer"]
    draw.text((W / 2, y + 14), disclaimer, font=_font(11 if bilingual else 12), fill="#b6bdc9", anchor="mm")
    y += 38

    img = img.crop((0, 0, W, y))
    img.save(out_path, format="PNG", optimize=True)


def _ask_console_strategy(label):
    answer = input(f"请选择{label}策略（1=顺势，2=逆势，默认1）：").strip()
    return "逆势" if answer == "2" else "顺势"


def ask_strategies(args):
    """弹出窗口选择 A股/美股 的顺势或逆势策略；可用命令行参数跳过窗口。"""
    a_strategy = args.a_strategy
    us_strategy = args.us_strategy
    if a_strategy and us_strategy:
        return a_strategy, us_strategy
    try:
        import tkinter as tk

        root = tk.Tk()
        root.title("选择策略")
        root.attributes("-topmost", True)
        root.resizable(False, False)
        root.geometry("380x280")
        a_var = tk.StringVar(value=a_strategy or "顺势")
        us_var = tk.StringVar(value=us_strategy or "顺势")

        tk.Label(root, text="A股策略", font=("Microsoft YaHei", 11, "bold")).pack(pady=(18, 6))
        frame_a = tk.Frame(root)
        frame_a.pack()
        tk.Radiobutton(frame_a, text="顺势", variable=a_var, value="顺势").pack(side="left", padx=14)
        tk.Radiobutton(frame_a, text="逆势", variable=a_var, value="逆势").pack(side="left", padx=14)

        tk.Label(root, text="美股策略", font=("Microsoft YaHei", 11, "bold")).pack(pady=(16, 6))
        frame_us = tk.Frame(root)
        frame_us.pack()
        tk.Radiobutton(frame_us, text="顺势", variable=us_var, value="顺势").pack(side="left", padx=14)
        tk.Radiobutton(frame_us, text="逆势", variable=us_var, value="逆势").pack(side="left", padx=14)

        tk.Button(root, text="确定", width=14, command=root.destroy).pack(pady=22)
        root.mainloop()
        return a_var.get(), us_var.get()
    except Exception:
        return (
            a_strategy or _ask_console_strategy("A股"),
            us_strategy or _ask_console_strategy("美股"),
        )


def main():
    parser = argparse.ArgumentParser(description="A股每日快照")
    parser.add_argument("--out-dir", default="reports", help="输出目录（默认 reports）")
    parser.add_argument("--a-strategy", choices=["顺势", "逆势"], help="A股策略（不填则弹窗选择）")
    parser.add_argument("--us-strategy", choices=["顺势", "逆势"], help="美股策略（不填则弹窗选择）")
    args = parser.parse_args()

    a_strategy, us_strategy = ask_strategies(args)
    print(f"策略：A股 {a_strategy}，美股 {us_strategy}")

    patch_requests_ua()
    trade_date = fetch_trade_date()
    snapshot = build_snapshot(trade_date)
    snapshot["策略"] = a_strategy
    snapshot["模型"] = apply_strategy(snapshot["模型"], a_strategy)
    markdown = render_markdown(snapshot)

    print()
    print(markdown)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"snapshot_{snapshot['数据日期']}"
    md_path = out_dir / f"{stem}.md"
    json_path = out_dir / f"{stem}.json"
    png_path = out_dir / f"{stem}.png"
    md_path.write_text(markdown, encoding="utf-8")
    json_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    render_png(snapshot, png_path)
    print()
    print(f"已保存：{md_path}")
    print(f"已保存：{json_path}")
    print(f"已保存：{png_path}")

    try:
        us = build_us_snapshot()
        us["模型"] = apply_strategy(us["模型"], us_strategy)
        us["策略"] = bilingual_strategy(us_strategy)
        us["模型"] = bilingual_model(us["模型"])
        us_md = render_us_markdown(us)
        us_stem = f"snapshot_us_{us['数据日期']}"
        us_md_path = out_dir / f"{us_stem}.md"
        us_json_path = out_dir / f"{us_stem}.json"
        us_png_path = out_dir / f"{us_stem}.png"
        us_md_path.write_text(us_md, encoding="utf-8")
        us_json_path.write_text(json.dumps(us, ensure_ascii=False, indent=2), encoding="utf-8")
        us_zones = []
        for idx in us["主要指数"]:
            amount = idx.get("成交额(亿)")
            us_zones.append(
                {
                    "名称": idx["名称"],
                    "涨跌幅": idx["涨跌幅"],
                    "成交额(亿)": amount,
                    "成交额文本": f"${amount:,.2f}亿" if isinstance(amount, (int, float)) else "-",
                }
            )
        render_png(
            us,
            us_png_path,
            title="美股每日快照 / US Daily Snapshot",
            zones=us_zones,
            focus_titles=("最强板块 / Top Sector", "最热板块 / Most Active"),
            palette=US_COLOR_STOPS,
            color_labels=("悲观 / Pessimistic", "乐观 / Optimistic"),
            bilingual=True,
        )
        print(f"已保存：{us_md_path}")
        print(f"已保存：{us_json_path}")
        print(f"已保存：{us_png_path}")
    except Exception as exc:
        print(f"[warn] 美股快照生成失败：{exc}")


if __name__ == "__main__":
    main()
