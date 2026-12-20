"""
GitHub Actions 雲端自動更新腳本（零敏感資料架構）。
僅讀取去識別化的 data/public_state.json（正規化單位 norm_units + 歷史淨值指數），
支援兩種模式：
  - --mode eod  ：收盤 Mark-to-Market 更新，將新交易日寫入 history 並重建 docs/index.html
  - --mode live ：盤中即時快照更新，僅更新 live_snapshot（不寫入 history）並重建 docs/index.html
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.analytics_engine import compute_analytics_from_history, compute_period_bases
from core.config import FX_YAHOO_SYMBOL, fx_symbol_for_currency
from core.dashboard_builder import build_public_dashboard_payload, render_dashboard_html
from core.market_data import fetch_live_quotes, fetch_yahoo_history, get_price_on_or_before


def _taipei_now_str() -> str:
    tz_tw = dt.timezone(dt.timedelta(hours=8))
    return dt.datetime.now(tz_tw).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")


def _compute_nav_from_units(
    unit_holdings: List[Dict[str, Any]],
    unit_cash: List[Dict[str, Any]],
    prices_map: Dict[str, float],
    fx_map: Dict[str, float],
) -> Dict[str, Any]:
    """依據正規化單位計算精確淨值指數、各標的權重與現金水位。"""
    sec_nav = 0.0
    holding_vals = []
    for h in unit_holdings:
        ys = h["yahoo_symbol"]
        ccy = h["currency"].upper()
        p = float(prices_map.get(ys, h["last_price"]))
        fx = 1.0 if ccy == "TWD" else float(fx_map.get(ccy, h["last_fx"]))
        v = float(h["norm_units"]) * p * fx
        sec_nav += v
        holding_vals.append((h, p, fx, v))

    cash_nav = 0.0
    cash_vals = []
    for c in unit_cash:
        ccy = c["currency"].upper()
        fx = 1.0 if ccy == "TWD" else float(fx_map.get(ccy, c["last_fx"]))
        v = float(c["norm_units"]) * fx
        cash_nav += v
        cash_vals.append((c, fx, v))

    total_nav = sec_nav + cash_nav
    return {
        "total_nav": total_nav,
        "sec_nav": sec_nav,
        "cash_nav": cash_nav,
        "cash_weight": (cash_nav / total_nav) if total_nav > 0 else 0.0,
        "holding_vals": holding_vals,
        "cash_vals": cash_vals,
    }


def apply_eod_update(
    public_state: Dict[str, Any],
    history_fetcher: Optional[Callable] = None,
    end_date: Optional[str] = None,
) -> Dict[str, Any]:
    """使用正規化單位執行收盤 EOD 更新（支援離線注入 mock history_fetcher 進行精確驗證）。"""
    fetcher = history_fetcher or fetch_yahoo_history
    as_of = public_state["as_of_date"]
    if end_date is None:
        tz_tw = dt.timezone(dt.timedelta(hours=8))
        end_date = dt.datetime.now(tz_tw).date().isoformat()

    unit_holdings = public_state["unit_holdings"]
    unit_cash = public_state["unit_cash"]
    bmk_cfg = [b for b in public_state.get("benchmarks_config", []) if b.get("enabled", True)]

    # 收集所有需要的 Yahoo 代碼
    need_syms = {FX_YAHOO_SYMBOL, "0050.TW"}
    for h in unit_holdings:
        need_syms.add(h["yahoo_symbol"])
        fx_s = fx_symbol_for_currency(h["currency"])
        if fx_s:
            need_syms.add(fx_s)
    for c in unit_cash:
        fx_s = fx_symbol_for_currency(c["currency"])
        if fx_s:
            need_syms.add(fx_s)
    for b in bmk_cfg:
        need_syms.add(b["yahoo_symbol"])
        fx_s = fx_symbol_for_currency(b["currency"])
        if fx_s:
            need_syms.add(fx_s)

    series_map: Dict[str, Dict[str, Dict[str, float]]] = {}
    for sym in sorted(need_syms):
        rows = fetcher(sym, start_date=as_of, end_date=end_date)
        series_map[sym] = {d: {"close": float(c), "adj_close": float(ac)} for d, c, ac in rows}

    # 以台股交易日為主軸尋找 as_of 之後的新交易日
    tw_syms = [h["yahoo_symbol"] for h in unit_holdings if h["yahoo_symbol"].endswith((".TW", ".TWO"))] or ["0050.TW"]
    new_dates = sorted(
        {
            d
            for sym in tw_syms
            for d in series_map.get(sym, {}).keys()
            if as_of < d <= end_date
        }
    )
    if not new_dates:
        # 若無台股，改用所有持倉交易日聯集
        new_dates = sorted(
            {
                d
                for h in unit_holdings
                for d in series_map.get(h["yahoo_symbol"], {}).keys()
                if as_of < d <= end_date
            }
        )

    history = public_state["history"]
    prev_entry = history[-1]
    prev_nav = float(prev_entry["nav"])
    prev_fx_usd = float(prev_entry["fx"])

    # 取得各基準在 as_of 當日的收盤水準以做比例接續
    bmk_prev_raw: Dict[str, Optional[float]] = {}
    bmk_prev_idx: Dict[str, Optional[float]] = {}
    for b in bmk_cfg:
        bid = b["benchmark_id"]
        b_idx = prev_entry.get("benchmarks", {}).get(bid)
        p0 = get_price_on_or_before(series_map.get(b["yahoo_symbol"], {}), as_of, use_adj=bool(b.get("total_return", True)))
        ccy = b["currency"].upper()
        fx0 = 1.0 if ccy == "TWD" else (get_price_on_or_before(series_map.get(fx_symbol_for_currency(ccy), {}), as_of) or prev_fx_usd)
        bmk_prev_raw[bid] = (p0 * fx0) if p0 else None
        bmk_prev_idx[bid] = float(b_idx) if b_idx is not None else 100.0

    for d in new_dates:
        fx_usd = get_price_on_or_before(series_map.get(FX_YAHOO_SYMBOL, {}), d) or prev_fx_usd
        fx_map = {"TWD": 1.0, "USD": fx_usd}
        for c in unit_cash:
            ccy = c["currency"].upper()
            if ccy not in fx_map:
                fx_s = fx_symbol_for_currency(ccy)
                fx_map[ccy] = get_price_on_or_before(series_map.get(fx_s, {}), d) or c["last_fx"]
        for h in unit_holdings:
            ccy = h["currency"].upper()
            if ccy not in fx_map:
                fx_s = fx_symbol_for_currency(ccy)
                fx_map[ccy] = get_price_on_or_before(series_map.get(fx_s, {}), d) or h["last_fx"]

        prices_map = {}
        for h in unit_holdings:
            ys = h["yahoo_symbol"]
            p = get_price_on_or_before(series_map.get(ys, {}), d, use_adj=False)
            prices_map[ys] = p if p is not None else h["last_price"]

        # Price vs FX 歸因（使用正規化單位，百分比與真實帳本完全一致）
        price_delta = 0.0
        fx_delta = 0.0
        for h in unit_holdings:
            u = float(h["norm_units"])
            p0 = float(h["last_price"])
            fx0 = float(h["last_fx"])
            p1 = float(prices_map[h["yahoo_symbol"]])
            fx1 = float(fx_map[h["currency"].upper()])
            price_delta += u * (p1 - p0) * fx0
            fx_delta += u * p1 * (fx1 - fx0)
        for c in unit_cash:
            if c["currency"].upper() != "TWD":
                fx0 = float(c["last_fx"])
                fx1 = float(fx_map[c["currency"].upper()])
                fx_delta += float(c["norm_units"]) * (fx1 - fx0)

        res = _compute_nav_from_units(unit_holdings, unit_cash, prices_map, fx_map)
        new_nav = res["total_nav"]
        daily_ret = (new_nav / prev_nav) - 1.0 if prev_nav > 0 else 0.0
        price_contrib_pct = price_delta / prev_nav if prev_nav > 0 else 0.0
        fx_contrib_pct = fx_delta / prev_nav if prev_nav > 0 else 0.0

        # 更新各標的與現金最新價匯與權重
        for h, p1, fx1, v in res["holding_vals"]:
            h["last_price"] = p1
            h["last_fx"] = fx1
            h["weight"] = round(v / new_nav, 6) if new_nav > 0 else 0.0
        for c, fx1, v in res["cash_vals"]:
            c["last_fx"] = fx1
            c["weight"] = round(v / new_nav, 6) if new_nav > 0 else 0.0

        # 接續各基準指數
        b_map: Dict[str, Optional[float]] = {}
        for b in bmk_cfg:
            bid = b["benchmark_id"]
            p1 = get_price_on_or_before(series_map.get(b["yahoo_symbol"], {}), d, use_adj=bool(b.get("total_return", True)))
            ccy = b["currency"].upper()
            fx1 = 1.0 if ccy == "TWD" else (get_price_on_or_before(series_map.get(fx_symbol_for_currency(ccy), {}), d) or fx_usd)
            if p1 is not None and bmk_prev_raw.get(bid):
                raw1 = p1 * fx1
                b_idx = bmk_prev_idx[bid] * (raw1 / bmk_prev_raw[bid])
                b_map[bid] = b_idx
                bmk_prev_raw[bid] = raw1
                bmk_prev_idx[bid] = b_idx
            else:
                b_map[bid] = bmk_prev_idx.get(bid)

        history.append(
            {
                "date": d,
                "nav": new_nav,
                "daily_ret": daily_ret,
                "fx": fx_usd,
                "cash_weight": res["cash_weight"],
                "price_contrib_pct": price_contrib_pct,
                "fx_contrib_pct": fx_contrib_pct,
                "benchmarks": b_map,
            }
        )
        prev_nav = new_nav
        prev_fx_usd = fx_usd

    if new_dates:
        public_state["as_of_date"] = new_dates[-1]
        public_state["live_snapshot"] = None
    public_state["generated_at"] = _taipei_now_str()
    return public_state


def apply_live_update(
    public_state: Dict[str, Any],
    quote_fetcher: Optional[Callable] = None,
) -> Dict[str, Any]:
    """使用正規化單位執行盤中即時快照試算（僅寫入 live_snapshot，不改動 history）。"""
    fetcher = quote_fetcher or fetch_live_quotes
    unit_holdings = public_state["unit_holdings"]
    unit_cash = public_state["unit_cash"]

    syms = {FX_YAHOO_SYMBOL}
    for h in unit_holdings:
        syms.add(h["yahoo_symbol"])
        fx_s = fx_symbol_for_currency(h["currency"])
        if fx_s:
            syms.add(fx_s)
    for c in unit_cash:
        fx_s = fx_symbol_for_currency(c["currency"])
        if fx_s:
            syms.add(fx_s)

    quotes = fetcher(syms)
    history = public_state["history"]
    dates = [h["date"] for h in history]
    navs = [float(h["nav"]) for h in history]
    today_tw = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
    bases = compute_period_bases(dates, navs, ref_date=today_tw)
    last_eod_nav = navs[-1]
    last_fx = float(history[-1]["fx"])

    live_fx_usd = float(quotes.get(FX_YAHOO_SYMBOL, {}).get("price") or last_fx)
    fx_map = {"TWD": 1.0, "USD": live_fx_usd}
    for h in unit_holdings:
        ccy = h["currency"].upper()
        if ccy not in fx_map:
            fx_s = fx_symbol_for_currency(ccy)
            fx_map[ccy] = float(quotes.get(fx_s, {}).get("price") or h["last_fx"])

    prices_map = {
        h["yahoo_symbol"]: float(quotes.get(h["yahoo_symbol"], {}).get("price") or h["last_price"])
        for h in unit_holdings
    }
    res = _compute_nav_from_units(unit_holdings, unit_cash, prices_map, fx_map)
    live_nav = res["total_nav"]
    live_day_ret = (live_nav / last_eod_nav) - 1.0 if last_eod_nav > 0 else 0.0
    mtd_base = bases.get("mtd_base") or 100.0
    ytd_base = bases.get("ytd_base") or 100.0

    public_state["live_snapshot"] = {
        "updated_at": _taipei_now_str(),
        "live_fx_usd": live_fx_usd,
        "live_nav_index": live_nav,
        "live_day_ret": live_day_ret,
        "live_mtd_ret": (live_nav / mtd_base) - 1.0 if mtd_base > 0 else 0.0,
        "live_ytd_ret": (live_nav / ytd_base) - 1.0 if ytd_base > 0 else 0.0,
        "live_total_twr": (live_nav / 100.0) - 1.0,
    }
    public_state["generated_at"] = _taipei_now_str()
    return public_state


def main() -> None:
    parser = argparse.ArgumentParser(description="GitHub Actions 雲端脫敏績效更新")
    parser.add_argument("--mode", choices=["eod", "live"], default="eod")
    parser.add_argument("--state", default="data/public_state.json")
    parser.add_argument("--out-html", default="docs/index.html")
    args = parser.parse_args()

    state_path = Path(args.state)
    if not state_path.exists():
        raise FileNotFoundError(f"找不到 {state_path}，請先於本機執行首次發布。")

    state = json.loads(state_path.read_text(encoding="utf-8"))
    if args.mode == "eod":
        state = apply_eod_update(state)
    else:
        state = apply_live_update(state)

    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    analytics = compute_analytics_from_history(state["history"], state.get("benchmarks_config", []))
    payload = build_public_dashboard_payload(state, analytics)
    render_dashboard_html(payload, args.out_html)
    print(f"[OK] Cloud update ({args.mode}) complete. as_of={state['as_of_date']}")


if __name__ == "__main__":
    main()
