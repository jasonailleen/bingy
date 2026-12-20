"""
Yahoo Finance v8 Chart JSON API（免 Cookie/Crumb）+ TWSE/TPEX 官方 OpenAPI + yfinance 靜音備援。
徹底避免 yfinance 的 Cookie/crumb 連線錯誤與台股 0050.TW 偶發 possibly delisted 誤判。
"""
from __future__ import annotations

import datetime as dt
import logging
import math
import random
import time
from typing import Dict, Iterable, List, Optional, Tuple

import pandas as pd

# 壓低 yfinance 雜訊
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

try:
    import requests
except ImportError:
    requests = None

try:
    import yfinance as yf
except ImportError:
    yf = None

from .config import FX_YAHOO_SYMBOL, fx_symbol_for_currency
from .database import PortfolioDB

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/plain,*/*",
    "Accept-Language": "en-US,en;q=0.9,zh-TW;q=0.8",
}

_SESSION = None


def _get_session():
    global _SESSION
    if _SESSION is None and requests is not None:
        _SESSION = requests.Session()
        _SESSION.headers.update(BROWSER_HEADERS)
    return _SESSION


def _safe_float(val) -> Optional[float]:
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f) or f <= 0:
            return None
        return f
    except (TypeError, ValueError):
        return None


def _parse_yahoo_v8_history_json(js: Dict) -> List[Tuple[str, float, float]]:
    """解析 Yahoo Finance v8 chart JSON 回傳的歷史收盤與含息還原價。"""
    results = (js.get("chart") or {}).get("result") or []
    if not results:
        return []
    res = results[0]
    ts_list = res.get("timestamp") or []
    if not ts_list:
        return []

    quote = ((res.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quote.get("close") or []
    adj_list = (((res.get("indicators") or {}).get("adjclose") or [{}])[0]).get("adjclose")

    by_date: Dict[str, Tuple[float, float]] = {}
    tz_utc = dt.timezone.utc
    for i, ts in enumerate(ts_list):
        c_val = _safe_float(closes[i]) if i < len(closes) else None
        if c_val is None:
            continue
        a_val = _safe_float(adj_list[i]) if (adj_list and i < len(adj_list)) else c_val
        if a_val is None:
            a_val = c_val
        d_str = dt.datetime.fromtimestamp(int(ts), tz=tz_utc).strftime("%Y-%m-%d")
        by_date[d_str] = (c_val, a_val)

    return [(d, by_date[d][0], by_date[d][1]) for d in sorted(by_date.keys())]


def fetch_yahoo_v8_history(
    yahoo_symbol: str,
    start_date: str,
    end_date: Optional[str] = None,
) -> List[Tuple[str, float, float]]:
    """
    順位 1：直接呼叫 Yahoo Finance v8 Chart JSON API（免 Cookie/Crumb，雙節點自動重試）。
    """
    sess = _get_session()
    if sess is None:
        return []

    start_dt = dt.date.fromisoformat(start_date[:10]) - dt.timedelta(days=7)
    today_plus_1 = dt.date.today() + dt.timedelta(days=1)
    if end_date:
        req_end = dt.date.fromisoformat(end_date[:10]) + dt.timedelta(days=2)
        end_dt = min(req_end, today_plus_1)
    else:
        end_dt = today_plus_1

    p1 = int(dt.datetime(start_dt.year, start_dt.month, start_dt.day, tzinfo=dt.timezone.utc).timestamp())
    p2 = int(dt.datetime(end_dt.year, end_dt.month, end_dt.day, 23, 59, 59, tzinfo=dt.timezone.utc).timestamp())

    params = {
        "interval": "1d",
        "period1": p1,
        "period2": p2,
        "events": "div,split",
        "includeAdjustedClose": "true",
    }
    hosts = ["https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com"]
    for attempt in range(4):
        host = hosts[attempt % len(hosts)]
        url = f"{host}/v8/finance/chart/{yahoo_symbol}"
        try:
            time.sleep(random.uniform(0.12, 0.28))
            r = sess.get(url, params=params, timeout=15)
            if r.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code != 200:
                continue
            parsed = _parse_yahoo_v8_history_json(r.json())
            if parsed:
                return parsed
        except Exception:
            time.sleep(0.4 * (attempt + 1))
    return []


def fetch_twse_latest_close(code: str) -> Optional[Tuple[str, float]]:
    """台股官方 TWSE / TPEX OpenAPI 最新收盤價備援（免鎖、免金鑰）。"""
    sess = _get_session()
    if sess is None:
        return None
    clean_code = code.split(".")[0].strip()
    today_str = dt.date.today().isoformat()
    try:
        r = sess.get("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", timeout=12)
        if r.status_code == 200:
            for item in r.json():
                if str(item.get("Code", "")).strip() == clean_code:
                    val = _safe_float(str(item.get("ClosingPrice", "")).replace(",", ""))
                    if val:
                        return (today_str, val)
    except Exception:
        pass
    try:
        r = sess.get("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes", timeout=12)
        if r.status_code == 200:
            for item in r.json():
                if str(item.get("SecuritiesCompanyCode", "")).strip() == clean_code:
                    val = _safe_float(str(item.get("Close", "")).replace(",", ""))
                    if val:
                        return (today_str, val)
    except Exception:
        pass
    return None


def fetch_yahoo_history(
    yahoo_symbol: str,
    start_date: str,
    end_date: Optional[str] = None,
) -> List[Tuple[str, float, float]]:
    """
    下載指定標的之歷史收盤價 (Close) 與含息還原價 (Adj Close)：
      順位 1：Yahoo Finance v8 Chart JSON API（免 Cookie/Crumb，最穩）
      順位 2：yfinance 靜音備援
      順位 3：台股 TWSE/TPEX 官方最新收盤備援（僅在台股上述皆失敗時補最新日）
    """
    rows = fetch_yahoo_v8_history(yahoo_symbol, start_date=start_date, end_date=end_date)
    if rows:
        return rows

    # 順位 2：yfinance 靜音備援
    if yf is not None:
        try:
            start_dt = dt.date.fromisoformat(start_date[:10]) - dt.timedelta(days=7)
            today_plus_1 = dt.date.today() + dt.timedelta(days=1)
            end_dt = min(dt.date.fromisoformat(end_date[:10]) + dt.timedelta(days=2), today_plus_1) if end_date else today_plus_1
            tk = yf.Ticker(yahoo_symbol)
            df = tk.history(start=start_dt.isoformat(), end=end_dt.isoformat(), auto_adjust=False)
            if df is not None and not df.empty:
                close_col = "Close" if "Close" in df.columns else None
                adj_col = "Adj Close" if "Adj Close" in df.columns else close_col
                if close_col:
                    out: List[Tuple[str, float, float]] = []
                    for idx, row in df.iterrows():
                        d_str = pd.Timestamp(idx).strftime("%Y-%m-%d")
                        c = _safe_float(row[close_col])
                        if c is None:
                            continue
                        ac = _safe_float(row[adj_col]) if adj_col else c
                        out.append((d_str, c, ac or c))
                    if out:
                        return out
        except Exception:
            pass

    # 順位 3：台股官方 OpenAPI 補最新一日
    if yahoo_symbol.endswith((".TW", ".TWO")):
        tw_res = fetch_twse_latest_close(yahoo_symbol)
        if tw_res:
            return [(tw_res[0], tw_res[1], tw_res[1])]

    return []


def sync_market_data_to_db(
    db: PortfolioDB,
    yahoo_symbols: Iterable[str],
    start_date: str,
    end_date: Optional[str] = None,
) -> Dict[str, int]:
    """批次同步多個 Yahoo 代碼之歷史價格與匯率至本機 SQLite。"""
    counts: Dict[str, int] = {}
    unique_syms = sorted({s.strip() for s in yahoo_symbols if s and s.strip()})
    for sym in unique_syms:
        hist = fetch_yahoo_history(sym, start_date=start_date, end_date=end_date)
        if hist:
            rows = [(sym, d, c, ac, "yahoo_v8") for d, c, ac in hist]
            db.upsert_prices(rows)
        counts[sym] = len(hist)
    return counts


def fetch_live_quotes(yahoo_symbols: Iterable[str]) -> Dict[str, Dict[str, object]]:
    """
    抓取最新盤中／最新成交報價：
      順位 1：Yahoo Finance v8 Chart JSON API（免 Cookie/Crumb，零洗版警告、秒級回應）
      順位 2：台股官方 TWSE/TPEX（針對 .TW/.TWO）
      順位 3：yfinance 靜音備援
    """
    unique_syms = sorted({s.strip() for s in yahoo_symbols if s and s.strip()})
    out: Dict[str, Dict[str, object]] = {}
    sess = _get_session()
    hosts = ["https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com"]
    tz_tw = dt.timezone(dt.timedelta(hours=8))

    for sym in unique_syms:
        price = None
        prev_close = None
        source = "yahoo_v8"
        market_time = dt.datetime.now(tz_tw).strftime("%Y-%m-%d %H:%M:%S")

        # 順位 1：直接打 Yahoo Finance v8 Chart API（免 Cookie/Crumb）
        if sess is not None:
            for attempt in range(2):
                host = hosts[attempt % len(hosts)]
                url = f"{host}/v8/finance/chart/{sym}?range=5d&interval=15m"
                try:
                    resp = sess.get(url, timeout=10)
                    if resp.status_code == 200:
                        results = (resp.json().get("chart") or {}).get("result") or []
                        if results:
                            meta = results[0].get("meta") or {}
                            price = _safe_float(meta.get("regularMarketPrice"))
                            prev_close = _safe_float(meta.get("chartPreviousClose") or meta.get("previousClose"))
                            ts = meta.get("regularMarketTime")
                            if ts:
                                market_time = dt.datetime.fromtimestamp(int(ts), tz=tz_tw).strftime("%Y-%m-%d %H:%M:%S")
                            if price is not None:
                                break
                except Exception:
                    continue

        # 順位 2：台股官方 OpenAPI 備援
        if price is None and sym.endswith((".TW", ".TWO")):
            tw_res = fetch_twse_latest_close(sym)
            if tw_res:
                price = tw_res[1]
                prev_close = price
                source = "twse_openapi"

        # 順位 3：yfinance 靜音備援
        if price is None and yf is not None:
            try:
                tk = yf.Ticker(sym)
                intraday = tk.history(period="5d", interval="1d")
                if intraday is not None and not intraday.empty:
                    price = _safe_float(intraday["Close"].dropna().iloc[-1])
                    prev_close = price
                    source = "yfinance"
            except Exception:
                pass

        if price is not None:
            out[sym] = {
                "price": price,
                "prev_close": prev_close or price,
                "market_time": market_time,
                "source": source,
            }
    return out


def get_price_on_or_before(
    series: Dict[str, Dict[str, float]],
    target_date: str,
    use_adj: bool = False,
) -> Optional[float]:
    """在已排序的日期字典中，取得 <= target_date 的最新有效收盤價（Carry-forward 跨市場休市）。"""
    if not series:
        return None
    key = "adj_close" if use_adj else "close"
    if target_date in series:
        return series[target_date][key]
    best_date = None
    for d in series.keys():
        if d <= target_date:
            best_date = d
        else:
            break
    if best_date is None:
        return None
    return series[best_date][key]


def build_trading_calendar(
    db: PortfolioDB,
    cutoff_date: str,
    end_date: Optional[str] = None,
    anchor_symbols: Optional[List[str]] = None,
) -> List[str]:
    """建立切換日之後的估值日曆（以台灣交易日為主軸，若無台股則合併所有標的交易日）。"""
    if end_date is None:
        end_date = dt.date.today().isoformat()

    syms = anchor_symbols or ["0050.TW"]
    tw_dates = set()
    for sym in syms:
        if sym.endswith(".TW") or sym.endswith(".TWO"):
            s = db.get_price_series(sym)
            tw_dates.update(d for d in s.keys() if cutoff_date < d <= end_date)

    if tw_dates:
        return sorted(tw_dates)

    all_dates = set()
    for sym in syms:
        s = db.get_price_series(sym)
        all_dates.update(d for d in s.keys() if cutoff_date < d <= end_date)
    return sorted(all_dates)


def required_yahoo_symbols(db: PortfolioDB) -> List[str]:
    """彙整所有需要向 Yahoo Finance 抓取的代碼（持股標的 + 啟用基準 + 各幣別匯率）。"""
    syms = {FX_YAHOO_SYMBOL, "0050.TW"}
    for a in db.get_assets().values():
        syms.add(a["yahoo_symbol"])
        fx_s = fx_symbol_for_currency(a["currency"])
        if fx_s:
            syms.add(fx_s)
    for ccy in db.get_cutoff_cash().keys():
        fx_s = fx_symbol_for_currency(ccy)
        if fx_s:
            syms.add(fx_s)
    for b in db.get_benchmarks(only_enabled=True):
        syms.add(b["yahoo_symbol"])
        fx_s = fx_symbol_for_currency(b["currency"])
        if fx_s:
            syms.add(fx_s)
    return sorted(syms)
