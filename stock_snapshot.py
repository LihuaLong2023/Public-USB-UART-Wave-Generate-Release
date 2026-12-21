#!/usr/bin/env python3
"""A股市场每日快照。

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
import json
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
    """获取不晚于今天的最近一个交易日。"""
    import akshare as ak

    today = pd.Timestamp.today().normalize()
    try:
        cal = ak.tool_trade_date_hist_sina()
        dates = pd.to_datetime(cal["trade_date"])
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
    if sectors is not None and not sectors.empty:
        sec = sectors.sort_values("涨跌幅", ascending=False)
        cols = ["板块", "涨跌幅", "公司家数", "总成交额", "股票名称"]
        sector_up = clean_records(sec[cols].head(8).to_dict("records"))
        sector_down = clean_records(sec[cols].tail(5).iloc[::-1].to_dict("records"))
        for rec in sector_up + sector_down:
            amount = rec.pop("总成交额", None)
            rec["总成交额(亿)"] = round(amount / 1e8, 2) if isinstance(amount, (int, float)) else None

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
        "个股榜单": {"涨幅榜": top_gainers, "跌幅榜": top_losers, "成交额榜": top_turnover},
    }
    return snapshot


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
    lines.append(f"# A股市场每日快照（{s['数据日期']}）")
    lines.append("")
    lines.append(f"> 生成时间：{s['生成时间']}　数据来源：新浪财经 / 腾讯行情 / 东方财富")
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

    lines.append("---")
    lines.append("")
    lines.append("> 说明：盘中运行则为实时快照，收盘后运行即为当日收盘快照。数据仅供参考，不构成投资建议。")
    return "\n".join(lines)


BG = "#f4f6fa"
CARD = "#ffffff"
TEXT = "#1f2937"
MUTED = "#6b7280"
UP = "#d92d20"
DOWN = "#12805c"
ACCENT = "#2f6fed"
BORDER = "#eef1f5"
HEADER_BG = "#13294b"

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


def _value_color(text):
    s = str(text)
    if s.startswith("+"):
        return UP
    if s.startswith("-"):
        return DOWN
    return TEXT


def _section_title(draw, x, y, text):
    draw.rounded_rectangle([x, y + 4, x + 4, y + 26], radius=2, fill=ACCENT)
    draw.text((x + 14, y + 15), text, font=_font(21, True), fill=TEXT, anchor="lm")
    return y + 40


def _draw_table(draw, x, y, widths, headers, rows, aligns=None, color_cols=()):
    total_w = sum(widths)
    aligns = aligns or ["l"] * len(headers)
    hdr_h, row_h = 34, 32
    anchors = {"l": "lm", "r": "rm", "c": "mm"}
    draw.rounded_rectangle([x, y, x + total_w, y + hdr_h], radius=8, fill="#e9eef6")
    cx = x
    for i, header in enumerate(headers):
        align = aligns[i]
        tx = cx + 12 if align == "l" else (cx + widths[i] - 12 if align == "r" else cx + widths[i] / 2)
        draw.text((tx, y + hdr_h / 2), header, font=_font(14, True), fill=TEXT, anchor=anchors[align])
        cx += widths[i]
    yy = y + hdr_h + 4
    for ri, row in enumerate(rows):
        if ri % 2 == 1:
            draw.rectangle([x, yy, x + total_w, yy + row_h], fill="#f7f9fc")
        cx = x
        for ci, cell in enumerate(row):
            align = aligns[ci]
            tx = cx + 12 if align == "l" else (cx + widths[ci] - 12 if align == "r" else cx + widths[ci] / 2)
            color = _value_color(cell) if ci in color_cols else TEXT
            draw.text((tx, yy + row_h / 2), str(cell), font=_font(15), fill=color, anchor=anchors[align])
            cx += widths[ci]
        draw.line([x, yy + row_h, x + total_w, yy + row_h], fill=BORDER, width=1)
        yy += row_h
    return yy + 10


def _sub_title(draw, x, y, text):
    draw.text((x, y + 14), text, font=_font(16, True), fill=TEXT, anchor="lm")
    return y + 32


def render_png(snapshot, out_path):
    """把快照渲染成一张 PNG 图片。"""
    s = snapshot
    ov = s["市场概览"]
    W, M = 1280, 36
    CW = W - 2 * M
    img = Image.new("RGB", (W, 2800), BG)
    draw = ImageDraw.Draw(img)
    y = M

    # 顶部标题栏
    draw.rounded_rectangle([M, y, M + CW, y + 112], radius=16, fill=HEADER_BG)
    draw.text((M + 28, y + 40), "A股市场每日快照", font=_font(34, True), fill="#ffffff", anchor="lm")
    draw.text(
        (M + 28, y + 82),
        f"数据来源：新浪财经 / 腾讯行情 / 东方财富　生成时间：{s['生成时间']}",
        font=_font(15),
        fill="#b9c6da",
        anchor="lm",
    )
    draw.text((M + CW - 28, y + 52), s["数据日期"], font=_font(26, True), fill="#ffffff", anchor="rm")
    y += 112 + 20

    # 市场概览 KPI 卡片
    y = _section_title(draw, M, y, "市场概览")
    avg_pct = ov["平均涨跌幅(%)"]
    cards = [
        ("上涨家数", f"{ov['上涨家数']:,}", UP),
        ("下跌家数", f"{ov['下跌家数']:,}", DOWN),
        ("涨停家数", f"{ov['涨停家数']:,}", UP),
        ("跌停家数", f"{ov['跌停家数']:,}", DOWN),
        ("涨超5%", f"{ov['涨超5%家数']:,}", UP),
        ("跌超5%", f"{ov['跌超5%家数']:,}", DOWN),
        ("总成交额(亿)", f"{ov['总成交额(亿)']:,.2f}", TEXT),
        ("平均涨跌幅", pct_str(avg_pct), UP if (avg_pct or 0) >= 0 else DOWN),
    ]
    gap = 14
    card_w = (CW - gap * 3) / 4
    card_h = 90
    for i, (label, value, color) in enumerate(cards):
        row, col = divmod(i, 4)
        cx = M + col * (card_w + gap)
        cy = y + row * (card_h + gap)
        draw.rounded_rectangle([cx, cy, cx + card_w, cy + card_h], radius=12, fill=CARD)
        draw.text((cx + 16, cy + 24), label, font=_font(14), fill=MUTED, anchor="lm")
        draw.text((cx + 16, cy + 60), value, font=_font(26, True), fill=color, anchor="lm")
    y += 2 * card_h + gap + 14
    extra = f"平盘 {ov['平盘家数']:,} 家　·　涨跌比 {fmt_num(ov['涨跌比'])}　·　炸板 {fmt_num(ov['炸板家数'])} 家"
    if ov["封板率(%)"] is not None:
        extra += f"　·　封板率 {ov['封板率(%)']:.2f}%"
    draw.text((M + 4, y + 8), extra, font=_font(15), fill=MUTED, anchor="lm")
    y += 34

    # 主要指数
    y = _section_title(draw, M, y, "主要指数")
    idx_rows = [
        [i["名称"], fmt_num(i["最新价"]), pct_str(i["涨跌幅"]), f"{i['涨跌额']:+.2f}", fmt_num(i["成交额(亿)"])]
        for i in s["主要指数"]
    ]
    y = _draw_table(
        draw,
        M,
        y,
        [300, 240, 220, 220, CW - 980],
        ["指数", "收盘", "涨跌幅", "涨跌额", "成交额(亿)"],
        idx_rows,
        aligns=["l", "r", "r", "r", "r"],
        color_cols=(2, 3),
    )
    y += 12

    # 行业板块（左右两栏）
    y = _section_title(draw, M, y, "行业板块")
    col_w = (CW - 24) // 2
    sec_cols = [int(col_w * 0.44), int(col_w * 0.24), col_w - int(col_w * 0.44) - int(col_w * 0.24)]
    y_left = _sub_title(draw, M, y, "领涨板块")
    y_right = _sub_title(draw, M + col_w + 24, y, "领跌板块")
    ends = []
    for key, x0, yy in (("领涨", M, y_left), ("领跌", M + col_w + 24, y_right)):
        data = s["行业板块"][key][:5]
        rows = [
            [x.get("板块", "-"), pct_str(x.get("涨跌幅")), x.get("股票名称", "-")]
            for x in data
        ]
        if rows:
            ends.append(
                _draw_table(draw, x0, yy, sec_cols, ["板块", "涨跌幅", "领涨股"], rows, aligns=["l", "r", "l"], color_cols=(1,))
            )
        else:
            draw.text((x0 + 4, yy + 16), "暂无数据", font=_font(15), fill=MUTED, anchor="lm")
            ends.append(yy + 32)
    y = max(ends) + 8

    # 涨停梯队
    y = _section_title(draw, M, y, "涨停梯队")
    ladder = s["涨停梯队"]
    if ladder["连板分布"]:
        dist_text = "　".join(f"{k} {v} 家" for k, v in ladder["连板分布"].items())
        summary = f"涨停 {ov['涨停家数']} 家　最高 {ladder['最高连板']} 连板　|　{dist_text}"
    else:
        summary = f"涨停 {ov['涨停家数']} 家"
    draw.text((M + 4, y + 8), summary, font=_font(15), fill=TEXT, anchor="lm")
    y += 32
    if ladder["个股"]:
        rows = []
        for st in ladder["个股"][:8]:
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
        y = _draw_table(
            draw,
            M,
            y,
            [130, 160, 90, 180, 140, 150, CW - 850],
            ["代码", "名称", "连板", "行业", "最新价", "涨跌幅", "封板资金(亿)"],
            rows,
            aligns=["l", "l", "c", "l", "r", "r", "r"],
            color_cols=(5,),
        )
    y += 12

    # 个股榜单
    y = _section_title(draw, M, y, "个股榜单")
    list_cols = [int(col_w * 0.30), int(col_w * 0.34), int(col_w * 0.16), col_w - int(col_w * 0.30) - int(col_w * 0.34) - int(col_w * 0.16)]
    y_left = _sub_title(draw, M, y, "涨幅榜")
    y_right = _sub_title(draw, M + col_w + 24, y, "跌幅榜")
    ends = []
    for key, x0, yy in (("涨幅榜", M, y_left), ("跌幅榜", M + col_w + 24, y_right)):
        data = s["个股榜单"][key][:5]
        rows = [
            [x.get("代码", "-"), x.get("名称", "-"), fmt_num(x.get("最新价")), pct_str(x.get("涨跌幅"))]
            for x in data
        ]
        if rows:
            ends.append(
                _draw_table(draw, x0, yy, list_cols, ["代码", "名称", "最新价", "涨跌幅"], rows, aligns=["l", "l", "r", "r"], color_cols=(3,))
            )
    y = max(ends) + 8 if ends else y_left
    y_left = _sub_title(draw, M, y, "成交额榜")
    data = s["个股榜单"]["成交额榜"][:5]
    rows = [
        [x.get("代码", "-"), x.get("名称", "-"), fmt_num(x.get("最新价")), pct_str(x.get("涨跌幅")), fmt_num(x.get("成交额(亿)"))]
        for x in data
    ]
    if rows:
        y = _draw_table(
            draw,
            M,
            y_left,
            [220, 280, 220, 220, CW - 940],
            ["代码", "名称", "最新价", "涨跌幅", "成交额(亿)"],
            rows,
            aligns=["l", "l", "r", "r", "r"],
            color_cols=(3,),
        )

    # 底部说明
    y += 8
    draw.text(
        (M + 4, y + 12),
        "说明：盘中运行则为实时快照，收盘后运行即为当日收盘快照。数据仅供参考，不构成投资建议。",
        font=_font(14),
        fill=MUTED,
        anchor="lm",
    )
    y += 44

    img = img.crop((0, 0, W, y))
    img.save(out_path, format="PNG", optimize=True)


def main():
    parser = argparse.ArgumentParser(description="A股市场每日快照")
    parser.add_argument("--out-dir", default="reports", help="输出目录（默认 reports）")
    args = parser.parse_args()

    patch_requests_ua()
    trade_date = fetch_trade_date()
    snapshot = build_snapshot(trade_date)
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


if __name__ == "__main__":
    main()
