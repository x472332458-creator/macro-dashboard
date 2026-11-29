# -*- coding: utf-8 -*-
"""
跨资产广度 / 结构 / 风险偏好日报 —— 行情抓取与信号生成脚本

运行环境：GitHub Actions（海外 runner）或本地 Python 3.9+（仅标准库，无第三方依赖）
数据源（按顺序尝试，单标的失败不影响整体）：
  1. Yahoo Finance v8 chart 接口（主源，覆盖 ETF / 指数 / 期货 / 加密）
  2. Stooq 历史 CSV（兜底，加密货币无兜底）

用法：
  python fetch_data.py --out ../assets/data.json          # 真实抓取
  python fetch_data.py --out ../assets/data.json --sample # 生成示例数据（本地预览用）
"""

import argparse
import csv
import io
import json
import math
import os
import random
import ssl
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

# ---------------------------------------------------------------------------
# 指标台账：group / key / 展示名 / Yahoo 代码 / Stooq 代码 / 类别
# ---------------------------------------------------------------------------
INSTRUMENTS = [
    ("广度",   "SPY",  "标普500 市值加权", "SPY",        "spy.us",  "etf"),
    ("广度",   "RSP",  "标普500 等权重",   "RSP",        "rsp.us",  "etf"),
    ("结构",   "SOXX", "半导体 ETF",       "SOXX",       "soxx.us", "etf"),
    ("结构",   "IGV",  "科技软件 ETF",     "IGV",        "igv.us",  "etf"),
    ("消费",   "XLY",  "可选消费 ETF",     "XLY",        "xly.us",  "etf"),
    ("消费",   "XLP",  "必需消费 ETF",     "XLP",        "xlp.us",  "etf"),
    ("跨资产", "DXY",  "美元指数",         "DX-Y.NYB",   "dx.f",    "index"),
    ("跨资产", "XAU",  "黄金期货",         "GC=F",       "gc.f",    "future"),
    ("跨资产", "XAG",  "白银期货",         "SI=F",       "si.f",    "future"),
    ("跨资产", "HG",   "铜期货",           "HG=F",       "hg.f",    "future"),
    ("跨资产", "WTI",  "WTI 原油",         "CL=F",       "cl.f",    "future"),
    ("跨资产", "BTC",  "比特币",           "BTC-USD",    None,      "crypto"),
]

# 成对强弱：key / 标题 / A / B / 解读维度
PAIRS = [
    ("RSP_SPY", "广度：等权 / 市值加权", "RSP", "SPY",
     "RSP 跑赢 SPY = 行情扩散、中小盘跟进；RSP 跑输 = 巨头拉指数、广度偏弱"),
    ("SOXX_IGV", "结构：硬件 / 软件", "SOXX", "IGV",
     "SOXX 代表 AI 算力硬件周期，IGV 代表软件与企业 IT 预算；同步走强 = 产业链全面进攻"),
    ("XLY_XLP", "风险偏好：可选 / 必需消费", "XLY", "XLP",
     "XLY 跑赢 XLP = 风险偏好上升、经济预期乐观；XLP 跑赢 = 资金避险、定价衰退"),
]

HISTORY_DAYS = 30
HTTP_TIMEOUT = 15
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept": "application/json,text/csv,*/*",
}


def http_get(url: str, retries: int = 2) -> str:
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT, context=SSL_CTX) as resp:
                return resp.read().decode("utf-8", errors="ignore")
        except Exception as err:  # noqa: BLE001 - 网络异常统一兜底
            last_err = err
            time.sleep(1.5 * (attempt + 1))
    raise last_err


def _clean_series(rows):
    """过滤收盘价为空的记录，保留最近 HISTORY_DAYS 条。"""
    out = [(d, c) for d, c in rows if c is not None and not math.isnan(c)]
    return out[-HISTORY_DAYS:]


def fetch_yahoo(symbol: str):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/"
           f"{urllib.parse.quote(symbol)}?range=2mo&interval=1d")
    raw = json.loads(http_get(url))
    result = raw["chart"]["result"][0]
    ts = result.get("timestamp") or []
    closes = result["indicators"]["quote"][0].get("close") or []
    rows = []
    for t, c in zip(ts, closes):
        if c is None:
            continue
        day = datetime.fromtimestamp(t, tz=timezone.utc).strftime("%Y-%m-%d")
        rows.append((day, round(float(c), 4)))
    # 注意：不采用 meta.previousClose——该字段与 close 序列可能不在同一
    # 复权/合约基准上（期货、指数尤其明显），日涨跌统一用序列末两根收盘计算。
    return _clean_series(rows), None


def fetch_stooq(symbol: str):
    end = datetime.now(timezone.utc).strftime("%Y%m%d")
    start = (datetime.now(timezone.utc) - timedelta(days=70)).strftime("%Y%m%d")
    url = (f"https://stooq.com/q/d/l/?s={symbol}&i=d&d1={start}&d2={end}")
    text = http_get(url)
    if "<html" in text.lower():
        raise ValueError("Stooq 返回验证页面，非 CSV 数据")
    reader = csv.DictReader(io.StringIO(text))
    rows = []
    for r in reader:
        try:
            close = r.get("Close")
            if close in (None, "", "null"):
                continue
            rows.append((r["Date"], round(float(close), 4)))
        except (KeyError, ValueError):
            continue
    rows = _clean_series(rows)
    prev_close = rows[-2][1] if len(rows) >= 2 else None
    return rows, prev_close


def fetch_one(group, key, name, yahoo_sym, stooq_sym, kind):
    rec = {"group": group, "name": name, "kind": kind,
           "price": None, "change_pct": None, "prev_close": None,
           "series": [], "source": None, "error": None,
           "basis": None, "note": None}
    series = None
    # 主源 Yahoo
    try:
        series, _ = fetch_yahoo(yahoo_sym)
        rec["source"] = "Yahoo Finance"
    except Exception as err:  # noqa: BLE001
        # 兜底 Stooq（加密货币无兜底）
        if stooq_sym:
            try:
                series, _ = fetch_stooq(stooq_sym)
                rec["source"] = "Stooq（兜底）"
            except Exception as err2:  # noqa: BLE001
                rec["error"] = f"Yahoo: {type(err).__name__}; Stooq: {type(err2).__name__}"
        else:
            rec["error"] = f"Yahoo: {type(err).__name__}"
    if series:
        rec["series"] = [[d, c] for d, c in series]
        last = series[-1][1]
        # 前收与涨跌幅一律取序列末两根收盘，保证同一价格基准
        base = series[-2][1] if len(series) >= 2 else None
        rec["price"] = round(last, 4)
        rec["prev_close"] = round(base, 4) if base is not None else None
        if kind == "future":
            rec["basis"] = "连续合约收盘口径，非交易所结算价；历史序列可能含换月调整"
        elif kind == "crypto":
            rec["basis"] = "现货美元报价，未经独立行情源核验"
        else:
            rec["basis"] = "收盘对收盘"
        if base:
            d_last = datetime.strptime(series[-1][0], "%Y-%m-%d")
            d_prev = datetime.strptime(series[-2][0], "%Y-%m-%d")
            gap = (d_last - d_prev).days
            if gap > 5:
                # 跨缺交易日（含换月/休市缺口），不把多日涨跌当作单日涨幅
                rec["change_pct"] = None
                rec["note"] = f"前后两笔间隔 {gap} 个自然日，缺交易日，单日涨跌不可比"
            else:
                rec["change_pct"] = round((last - base) / base * 100, 2)
    return rec


# ---------------------------------------------------------------------------
# 信号规则（基于文档框架的确定性判读，不生成主观预测）
# ---------------------------------------------------------------------------

def pct(inst, key):
    v = inst.get(key)
    return v.get("change_pct") if v else None


def build_pairs(inst):
    out = []
    for key, label, a, b, note in PAIRS:
        ra, rb = inst.get(a), inst.get(b)
        ca, cb = pct(inst, a), pct(inst, b)
        ratio_series = []
        if ra and rb and ra.get("series") and rb.get("series"):
            sa = {d: c for d, c in ra["series"]}
            sb = {d: c for d, c in rb["series"]}
            for d in sorted(set(sa) & set(sb)):
                if sb[d]:
                    ratio_series.append([d, round(sa[d] / sb[d], 4)])
        signal = "数据不足"
        diff = None
        if ca is not None and cb is not None:
            diff = round(ca - cb, 2)
            if key == "RSP_SPY":
                if diff > 0.1:
                    signal = "等权跑赢市值加权，行情扩散、中小盘跟进"
                elif diff < -0.1:
                    signal = "等权跑输市值加权，巨头拉指数、广度偏弱"
                else:
                    signal = "两者基本同步，广度中性"
            elif key == "SOXX_IGV":
                if ca > 0 and cb > 0:
                    signal = "硬件与软件同步走强，AI 产业链全面进攻"
                elif diff > 0.1:
                    signal = "硬件强于软件，资金偏向算力周期"
                elif diff < -0.1:
                    signal = "软件强于硬件，应用端占优"
                else:
                    signal = "软硬分化不明显"
            elif key == "XLY_XLP":
                if diff > 0.1:
                    signal = "可选消费跑赢必需消费，风险偏好上升"
                elif diff < -0.1:
                    signal = "必需消费跑赢，资金转向防御、定价衰退"
                else:
                    signal = "消费内部中性"
        out.append({"key": key, "label": label, "a": a, "b": b,
                    "a_chg": ca, "b_chg": cb, "diff": diff,
                    "ratio_series": ratio_series, "note": note, "signal": signal})
    return out


def build_signals(inst, pairs):
    def chg(k):
        return pct(inst, k)

    breadth = next((p["signal"] for p in pairs if p["key"] == "RSP_SPY"), "数据不足")
    structure = next((p["signal"] for p in pairs if p["key"] == "SOXX_IGV"), "数据不足")
    risk = next((p["signal"] for p in pairs if p["key"] == "XLY_XLP"), "数据不足")

    dxy, xau, xag, hg, wti, btc = (chg("DXY"), chg("XAU"), chg("XAG"),
                                    chg("HG"), chg("WTI"), chg("BTC"))
    cross_bits = []
    if None not in (dxy, xau, xag, hg):
        up_metals = sum(1 for v in (xau, xag, hg) if v > 0)
        if dxy > 0 and up_metals >= 2:
            cross_bits.append("美元与金银铜同涨，属避险与流动性定价并存的组合")
        elif dxy < 0 and up_metals >= 2:
            cross_bits.append("美元走弱助推贵金属与工业金属")
    if wti is not None:
        if wti < -1:
            cross_bits.append("油价明显走弱，需区分供给释放还是需求预期下修")
        elif wti > 1:
            cross_bits.append("油价走强，通胀与需求预期同步抬升")
    if btc is not None:
        cross_bits.append("BTC 当日 %+.2f%%，跟随宏观流动性与风险偏好" % btc)
    cross = "；".join(cross_bits) if cross_bits else "跨资产数据不足"

    # 矛盾校验：风险偏好修复与避险信号并存时给出提示
    caution = ""
    if risk and "风险偏好上升" in risk and dxy is not None and dxy > 0 and xau is not None and xau > 0:
        caution = "股市风险偏好修复与美元、黄金走强同时出现，内部信号有分歧，留意拐点前置信号。"

    summary = ("广度：%s；结构：%s；消费风险偏好：%s。跨资产：%s。%s"
               % (breadth, structure, risk, cross, caution)).strip("。 ")
    return {"breadth": breadth, "structure": structure, "risk": risk,
            "cross_asset": cross, "caution": caution, "summary": summary}


# ---------------------------------------------------------------------------
# 示例数据（本地预览，固定种子，确定性序列）
# ---------------------------------------------------------------------------

SAMPLE_BASE = {
    "SPY": 592.4, "RSP": 162.8, "SOXX": 238.5, "IGV": 98.2,
    "XLY": 218.3, "XLP": 78.6, "DXY": 104.2, "XAU": 2685.0,
    "XAG": 31.4, "HG": 4.52, "WTI": 71.8, "BTC": 97400.0,
}


def make_sample():
    inst = {}
    rnd = random.Random(20261129)
    for group, key, name, _y, _s, kind in INSTRUMENTS:
        base = SAMPLE_BASE[key]
        series = []
        price = base
        for i in range(HISTORY_DAYS):
            drift = rnd.uniform(-0.012, 0.014)
            price = max(base * 0.85, price * (1 + drift))
            day = (datetime.now(timezone.utc) - timedelta(days=HISTORY_DAYS - i)).strftime("%Y-%m-%d")
            series.append([day, round(price, 4)])
        prev = series[-2][1] if len(series) >= 2 else base
        basis = ("连续合约收盘口径，非交易所结算价；历史序列可能含换月调整" if kind == "future"
                 else "现货美元报价，未经独立行情源核验" if kind == "crypto"
                 else "收盘对收盘")
        inst[key] = {"group": group, "name": name, "kind": kind,
                     "price": round(series[-1][1], 4),
                     "prev_close": round(prev, 4),
                     "change_pct": round((series[-1][1] - prev) / prev * 100, 2),
                     "series": series, "source": "示例数据（本地预览）", "error": None,
                     "basis": basis, "note": None}
    pairs = build_pairs(inst)
    signals = build_signals(inst, pairs)
    return inst, pairs, signals


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--sample", action="store_true", help="生成示例数据，不访问网络")
    args = parser.parse_args()

    if args.sample:
        inst, pairs, signals = make_sample()
        source = "sample"
    else:
        inst = {}
        for group, key, name, y_sym, s_sym, kind in INSTRUMENTS:
            print(f"[fetch] {key} {name}", flush=True)
            inst[key] = fetch_one(group, key, name, y_sym, s_sym, kind)
        pairs = build_pairs(inst)
        signals = build_signals(inst, pairs)
        source = "Yahoo Finance（Stooq 兜底）"

    payload = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "source": source,
        "instruments": inst,
        "pairs": pairs,
        "signals": signals,
    }

    out_dir = os.path.dirname(args.out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"[done] wrote {args.out}")


if __name__ == "__main__":
    main()
