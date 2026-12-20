"""機構級績效分析引擎（本機私密版與雲端脫敏版共用同一套數學核心）。"""
from __future__ import annotations

import datetime as dt
import json
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from .config import FX_YAHOO_SYMBOL, RISK_FREE_RATE, fx_symbol_for_currency
from .database import PortfolioDB
from .market_data import get_price_on_or_before


def calc_xirr(cashflows: List[Tuple[str, float]]) -> Optional[float]:
    """
    計算年化資金加權報酬率（XIRR）。
    cashflows: [(YYYY-MM-DD, amount), ...]，投入為負值、最終總淨值/出金為正值。
    採 Newton-Raphson + 二分法備援，確保收斂穩定。
    """
    valid = [(dt.date.fromisoformat(d), float(amt)) for d, amt in cashflows if abs(float(amt)) > 1e-8]
    if len(valid) < 2:
        return None
    has_pos = any(a > 0 for _, a in valid)
    has_neg = any(a < 0 for _, a in valid)
    if not (has_pos and has_neg):
        return None

    valid.sort(key=lambda x: x[0])
    d0 = valid[0][0]
    days = np.array([(d - d0).days / 365.0 for d, _ in valid], dtype=float)
    amts = np.array([a for _, a in valid], dtype=float)
    if days[-1] <= 0:
        return None

    def npv(rate: float) -> float:
        if rate <= -0.999999:
            return float("inf")
        return float(np.sum(amts / np.power(1.0 + rate, days)))

    def d_npv(rate: float) -> float:
        return float(np.sum(-days * amts / np.power(1.0 + rate, days + 1.0)))

    # Newton-Raphson
    rate = 0.12
    for _ in range(80):
        f = npv(rate)
        if abs(f) < 1e-6:
            return float(rate)
        df = d_npv(rate)
        if abs(df) < 1e-12:
            break
        nxt = rate - f / df
        if nxt <= -0.99 or nxt > 100.0 or math.isnan(nxt):
            break
        if abs(nxt - rate) < 1e-8:
            return float(nxt)
        rate = nxt

    # Bisection fallback
    lo, hi = -0.95, 10.0
    f_lo, f_hi = npv(lo), npv(hi)
    if f_lo * f_hi > 0:
        return None
    for _ in range(120):
        mid = (lo + hi) / 2.0
        f_mid = npv(mid)
        if abs(f_mid) < 1e-6 or (hi - lo) < 1e-8:
            return float(mid)
        if f_lo * f_mid <= 0:
            hi, f_hi = mid, f_mid
        else:
            lo, f_lo = mid, f_mid
    return float((lo + hi) / 2.0)


def _find_base_nav(dates: List[str], navs: List[float], target_date: str, strict_before: bool = False) -> Optional[float]:
    """尋找最後一個 <= target_date（或 < target_date）的淨值作為區間基準。"""
    best_idx = None
    for i, d in enumerate(dates):
        if (d < target_date) if strict_before else (d <= target_date):
            best_idx = i
        else:
            break
    return navs[best_idx] if best_idx is not None else None


def compute_period_bases(dates: List[str], navs: List[float], ref_date: Optional[str] = None) -> Dict[str, Optional[float]]:
    """
    計算標準機構口徑的期間基準淨值（供收盤與盤中即時試算共用）：
    - prev_close: 前一交易日收盤淨值
    - mtd_base: 上個月最後一個交易日收盤淨值（若成立於本月則取 100.0）
    - ytd_base: 去年最後一個交易日收盤淨值（若成立於今年則取 100.0）
    - y1_base: 一年前最近交易日收盤淨值
    - w1_base: 7 個日曆日前最近交易日收盤淨值
    """
    if not dates:
        return {}
    last_dt = dt.date.fromisoformat(ref_date[:10]) if ref_date else dt.date.fromisoformat(dates[-1])
    prev_month_end = (last_dt.replace(day=1) - dt.timedelta(days=1)).isoformat()
    prev_year_end = dt.date(last_dt.year - 1, 12, 31).isoformat()
    one_year_ago = (last_dt - dt.timedelta(days=365)).isoformat()
    one_week_ago = (last_dt - dt.timedelta(days=7)).isoformat()

    prev_close = navs[-2] if len(navs) >= 2 else 100.0
    mtd_base = _find_base_nav(dates, navs, prev_month_end)
    if mtd_base is None:
        mtd_base = 100.0
    ytd_base = _find_base_nav(dates, navs, prev_year_end)
    if ytd_base is None:
        ytd_base = 100.0
    y1_base = _find_base_nav(dates, navs, one_year_ago)
    w1_base = _find_base_nav(dates, navs, one_week_ago)

    return {
        "prev_close": prev_close,
        "w1_base": w1_base,
        "mtd_base": mtd_base,
        "ytd_base": ytd_base,
        "y1_base": y1_base,
        "inception_base": 100.0,
    }


def compute_analytics_from_history(
    history: List[Dict[str, Any]],
    benchmarks_config: List[Dict[str, Any]],
    risk_free_rate: float = RISK_FREE_RATE,
) -> Dict[str, Any]:
    """
    純函式分析引擎：只依據去識別化的每日淨值與基準序列，計算完整風險報酬指標與圖表資料。
    本機私密版與 GitHub 雲端脫敏版完全共用此函式，確保數學口徑 100% 一致。
    """
    if not history:
        raise ValueError("歷史淨值序列為空，無法計算績效指標。")

    dates = [h["date"] for h in history]
    navs = [float(h["nav"]) for h in history]
    rets = np.array([float(h["daily_ret"]) for h in history], dtype=float)
    fxs = [float(h["fx"]) for h in history]
    cash_weights = [float(h.get("cash_weight", 0.0)) for h in history]
    price_contribs = [float(h.get("price_contrib_pct", 0.0)) for h in history]
    fx_contribs = [float(h.get("fx_contrib_pct", 0.0)) for h in history]

    n = len(dates)
    latest_nav = navs[-1]
    bases = compute_period_bases(dates, navs)

    def _ret(curr: float, base: Optional[float]) -> Optional[float]:
        if base is None or base <= 0:
            return None
        return (curr / base) - 1.0

    today_ret = float(rets[-1])
    w1_ret = _ret(latest_nav, bases["w1_base"])
    mtd_ret = _ret(latest_nav, bases["mtd_base"])
    ytd_ret = _ret(latest_nav, bases["ytd_base"])
    y1_ret = _ret(latest_nav, bases["y1_base"])
    total_twr = (latest_nav / 100.0) - 1.0

    # 年化報酬 CAGR
    d_start = dt.date.fromisoformat(dates[0])
    d_end = dt.date.fromisoformat(dates[-1])
    years = max((d_end - d_start).days / 365.25, 1.0 / 365.25)
    cagr = (latest_nav / 100.0) ** (1.0 / years) - 1.0 if years >= 0.08 else total_twr

    # 回撤序列（Underwater Plot）
    nav_arr = np.array(navs, dtype=float)
    peaks = np.maximum.accumulate(np.insert(nav_arr, 0, 100.0))[1:]
    dd_arr = (nav_arr / peaks) - 1.0
    max_dd = float(np.min(dd_arr))
    max_dd_idx = int(np.argmin(dd_arr))
    max_dd_date = dates[max_dd_idx]
    curr_dd = float(dd_arr[-1])

    # 計算目前水下天數
    underwater_days = 0
    for dd in reversed(dd_arr):
        if dd < -1e-6:
            underwater_days += 1
        else:
            break

    # 波動率與風險調整比率
    ann_factor = 252.0
    if n >= 2:
        ann_vol = float(np.std(rets, ddof=1) * math.sqrt(ann_factor))
        downside = rets[rets < 0]
        downside_dev = float(np.sqrt(np.mean(downside ** 2)) * math.sqrt(ann_factor)) if len(downside) > 0 else 0.0
    else:
        ann_vol = 0.0
        downside_dev = 0.0

    sharpe = (cagr - risk_free_rate) / ann_vol if ann_vol > 1e-8 else 0.0
    sortino = (cagr - risk_free_rate) / downside_dev if downside_dev > 1e-8 else 0.0
    calmar = cagr / abs(max_dd) if abs(max_dd) > 1e-8 else 0.0
    win_rate = float(np.mean(rets > 0)) if n > 0 else 0.0
    pos_rets = rets[rets > 0]
    neg_rets = rets[rets < 0]
    avg_win = float(np.mean(pos_rets)) if len(pos_rets) > 0 else 0.0
    avg_loss = float(np.mean(neg_rets)) if len(neg_rets) > 0 else 0.0
    profit_loss_ratio = (avg_win / abs(avg_loss)) if abs(avg_loss) > 1e-8 else 0.0

    # 年度報酬與月度熱力圖
    annual_list: List[Dict[str, Any]] = []
    monthly_map: Dict[int, Dict[int, float]] = {}

    # 依年月分組計算每月末收盤淨值
    year_end_nav: Dict[int, float] = {}
    month_end_nav: Dict[Tuple[int, int], float] = {}
    for d_str, nv in zip(dates, navs):
        y, m = int(d_str[:4]), int(d_str[5:7])
        year_end_nav[y] = nv
        month_end_nav[(y, m)] = nv

    sorted_years = sorted(year_end_nav.keys())
    prev_y_nav = 100.0
    for y in sorted_years:
        y_nav = year_end_nav[y]
        y_ret = (y_nav / prev_y_nav) - 1.0
        bmk_y: Dict[str, Optional[float]] = {}
        for b in benchmarks_config:
            bid = b["benchmark_id"]
            b_vals = [h.get("benchmarks", {}).get(bid) for h in history if h["date"].startswith(str(y))]
            b_prev = [h.get("benchmarks", {}).get(bid) for h in history if h["date"] < f"{y}-01-01"]
            if b_vals and b_vals[-1] is not None:
                b_start = b_prev[-1] if (b_prev and b_prev[-1] is not None) else 100.0
                bmk_y[bid] = (float(b_vals[-1]) / float(b_start)) - 1.0 if b_start > 0 else None
            else:
                bmk_y[bid] = None
        annual_list.append({"year": y, "return": y_ret, "benchmarks": bmk_y})
        prev_y_nav = y_nav

    sorted_ym = sorted(month_end_nav.keys())
    prev_m_nav = 100.0
    for y, m in sorted_ym:
        m_nav = month_end_nav[(y, m)]
        monthly_map.setdefault(y, {})[m] = (m_nav / prev_m_nav) - 1.0
        prev_m_nav = m_nav

    # 基準風險報酬與 Alpha / Beta / 相關係數
    bmk_series_out: Dict[str, List[Optional[float]]] = {}
    bmk_stats: List[Dict[str, Any]] = []
    for b in benchmarks_config:
        if not b.get("enabled", True):
            continue
        bid = b["benchmark_id"]
        b_navs = [h.get("benchmarks", {}).get(bid) for h in history]
        bmk_series_out[bid] = b_navs
        valid_pairs = [(i, float(v)) for i, v in enumerate(b_navs) if v is not None and v > 0]
        if len(valid_pairs) >= 2:
            b_latest = valid_pairs[-1][1]
            b_tot = (b_latest / 100.0) - 1.0
            b_cagr = (b_latest / 100.0) ** (1.0 / years) - 1.0 if years >= 0.08 else b_tot
            # 對齊日報酬計算 Beta / Corr
            b_arr = np.array([v for _, v in valid_pairs], dtype=float)
            b_rets = np.diff(b_arr) / b_arr[:-1]
            p_aligned = np.array([rets[i] for i, _ in valid_pairs[1:]], dtype=float)
            if len(b_rets) >= 5 and np.std(b_rets) > 1e-8:
                cov = float(np.cov(p_aligned, b_rets)[0, 1])
                var_b = float(np.var(b_rets, ddof=1))
                beta = cov / var_b if var_b > 1e-12 else 0.0
                corr = float(np.corrcoef(p_aligned, b_rets)[0, 1])
            else:
                beta, corr = 0.0, 0.0
            alpha = (cagr - risk_free_rate) - beta * (b_cagr - risk_free_rate)
            b_peaks = np.maximum.accumulate(np.insert(b_arr, 0, 100.0))[1:]
            b_mdd = float(np.min((b_arr / b_peaks) - 1.0))

            # 基準 MTD / YTD
            b_dates = [dates[i] for i, _ in valid_pairs]
            b_vals_clean = [v for _, v in valid_pairs]
            b_bases = compute_period_bases(b_dates, b_vals_clean)
            bmk_stats.append(
                {
                    "benchmark_id": bid,
                    "name": b["name"],
                    "color": b.get("color", "#64748b"),
                    "latest_nav": b_latest,
                    "total_return": b_tot,
                    "cagr": b_cagr,
                    "mtd": _ret(b_latest, b_bases["mtd_base"]),
                    "ytd": _ret(b_latest, b_bases["ytd_base"]),
                    "max_dd": b_mdd,
                    "excess_total": total_twr - b_tot,
                    "beta": beta,
                    "alpha": alpha,
                    "corr": corr,
                }
            )

    # 滾動 1 年報酬（約 252 交易日）
    rolling_1y_dates: List[str] = []
    rolling_1y_vals: List[float] = []
    if n > 252:
        for i in range(252, n):
            rolling_1y_dates.append(dates[i])
            rolling_1y_vals.append((navs[i] / navs[i - 252]) - 1.0)

    # 累計 Price vs FX 歸因（以簡化連加百分比呈現趨勢）
    cum_price_attr = np.cumsum(price_contribs).tolist()
    cum_fx_attr = np.cumsum(fx_contribs).tolist()

    return {
        "metrics": {
            "as_of_date": dates[-1],
            "inception_date": dates[0],
            "trading_days": n,
            "latest_nav": latest_nav,
            "today_ret": today_ret,
            "w1_ret": w1_ret,
            "mtd_ret": mtd_ret,
            "ytd_ret": ytd_ret,
            "y1_ret": y1_ret,
            "total_twr": total_twr,
            "cagr": cagr,
            "ann_vol": ann_vol,
            "sharpe": sharpe,
            "sortino": sortino,
            "calmar": calmar,
            "max_dd": max_dd,
            "max_dd_date": max_dd_date,
            "curr_dd": curr_dd,
            "underwater_days": underwater_days,
            "win_rate": win_rate,
            "profit_loss_ratio": profit_loss_ratio,
            "latest_fx": fxs[-1],
            "latest_cash_weight": cash_weights[-1],
            "today_price_contrib_pct": price_contribs[-1],
            "today_fx_contrib_pct": fx_contribs[-1],
        },
        "period_bases": bases,
        "series": {
            "dates": dates,
            "nav": navs,
            "daily_ret": rets.tolist(),
            "drawdown": dd_arr.tolist(),
            "fx": fxs,
            "cash_weight": cash_weights,
            "cum_price_attr": cum_price_attr,
            "cum_fx_attr": cum_fx_attr,
            "benchmarks": bmk_series_out,
            "rolling_1y": {"dates": rolling_1y_dates, "values": rolling_1y_vals},
        },
        "annual": annual_list,
        "monthly_heatmap": {str(y): {str(m): v for m, v in ms.items()} for y, ms in monthly_map.items()},
        "benchmark_stats": bmk_stats,
    }


def build_full_local_analytics(db: PortfolioDB) -> Dict[str, Any]:
    """
    從本機 SQLite 建構完整分析結果（包含私密金額、股數、XIRR、已實現損益、再平衡建議，
    以及對應的去識別化 history 供公開版對齊）。
    """
    vals = db.get_daily_valuations()
    if not vals:
        raise RuntimeError("daily_valuations 為空，請先執行帳務重播。")

    assets = db.get_assets()
    benchmarks = db.get_benchmarks(only_enabled=True)
    fx_usd_series = db.get_price_series(FX_YAHOO_SYMBOL)

    # 對齊各基準至投組交易日（統一換算為 TWD 含息口徑，並以成立日 Rebase=100）
    bmk_price_cache: Dict[str, Dict[str, Dict[str, float]]] = {}
    bmk_fx_cache: Dict[str, Dict[str, Dict[str, float]]] = {FX_YAHOO_SYMBOL: fx_usd_series}
    for b in benchmarks:
        bmk_price_cache[b["benchmark_id"]] = db.get_price_series(b["yahoo_symbol"])
        fx_s = fx_symbol_for_currency(b["currency"])
        if fx_s and fx_s not in bmk_fx_cache:
            bmk_fx_cache[fx_s] = db.get_price_series(fx_s)

    bmk_base_val: Dict[str, Optional[float]] = {b["benchmark_id"]: None for b in benchmarks}
    history: List[Dict[str, Any]] = []
    xirr_cfs: List[Tuple[str, float]] = []

    total_realized_pnl = 0.0
    total_dividends = 0.0

    for v in vals:
        d = v["trade_date"]
        fx_d = float(v["fx_usdtwd"])
        ext_cf = float(v["external_cf_twd"])
        total_realized_pnl += float(v["realized_pnl_twd"])
        total_dividends += float(v["dividend_twd"])
        if abs(ext_cf) > 1e-6:
            xirr_cfs.append((d, -ext_cf))

        b_map: Dict[str, Optional[float]] = {}
        for b in benchmarks:
            bid = b["benchmark_id"]
            p = get_price_on_or_before(bmk_price_cache[bid], d, use_adj=bool(b["total_return"]))
            if p is None:
                b_map[bid] = None
                continue
            ccy = b["currency"].upper()
            if ccy == "TWD":
                b_fx = 1.0
            elif ccy == "USD":
                b_fx = get_price_on_or_before(fx_usd_series, d, use_adj=False) or fx_d
            else:
                fx_s = fx_symbol_for_currency(ccy)
                b_fx = get_price_on_or_before(bmk_fx_cache.get(fx_s, {}), d, use_adj=False) or 1.0
            twd_val = p * b_fx
            if bmk_base_val[bid] is None and twd_val > 0:
                bmk_base_val[bid] = twd_val
            b_map[bid] = (twd_val / bmk_base_val[bid]) * 100.0 if bmk_base_val[bid] else None

        history.append(
            {
                "date": d,
                "nav": float(v["nav_index"]),
                "daily_ret": float(v["daily_ret"]),
                "fx": fx_d,
                "cash_weight": float(v["cash_weight"]),
                "price_contrib_pct": float(v["price_contrib_pct"]),
                "fx_contrib_pct": float(v["fx_contrib_pct"]),
                "benchmarks": b_map,
            }
        )

    latest = vals[-1]
    latest_total_nav = float(latest["total_nav_twd"])
    xirr_cfs.append((latest["trade_date"], latest_total_nav))
    xirr_val = calc_xirr(xirr_cfs)

    core_analytics = compute_analytics_from_history(history, benchmarks)

    # 建構最新持股明細、配置拆解與再平衡建議（私密版）
    holdings_snap = json.loads(latest["holdings_snapshot_json"])
    cash_snap = json.loads(latest["cash_snapshot_json"])
    latest_fx = float(latest["fx_usdtwd"])

    holdings_table: List[Dict[str, Any]] = []
    region_exp: Dict[str, float] = {}
    class_exp: Dict[str, float] = {}
    ccy_exp: Dict[str, float] = {}

    for sym, h in holdings_snap.items():
        sh = float(h["shares"])
        if sh <= 0:
            continue
        a = assets.get(sym, {"name": sym, "yahoo_symbol": sym, "currency": "TWD", "region": "未分類", "asset_class": "未分類", "target_weight": 0.0})
        mv_twd = float(h["mv_twd"])
        cost_twd = float(h.get("cost_twd", 0.0))
        cost_native = float(h.get("cost_native", 0.0))
        price = float(h["price"])
        fx = float(h["fx"])
        weight = (mv_twd / latest_total_nav) if latest_total_nav > 0 else 0.0
        target_w = float(a.get("target_weight", 0.0))
        drift = weight - target_w
        rebal_twd = (target_w * latest_total_nav) - mv_twd
        unrealized_twd = mv_twd - cost_twd
        unrealized_pct = (unrealized_twd / cost_twd) if cost_twd > 0 else 0.0

        holdings_table.append(
            {
                "symbol": sym,
                "yahoo_symbol": a["yahoo_symbol"],
                "name": a["name"],
                "currency": a["currency"],
                "region": a["region"],
                "asset_class": a["asset_class"],
                "shares": sh,
                "price": price,
                "fx": fx,
                "mv_twd": mv_twd,
                "cost_twd": cost_twd,
                "avg_cost_native": (cost_native / sh) if sh > 0 else 0.0,
                "unrealized_pnl_twd": unrealized_twd,
                "unrealized_pct": unrealized_pct,
                "weight": weight,
                "target_weight": target_w,
                "drift": drift,
                "rebalance_twd": rebal_twd,
            }
        )
        region_exp[a["region"]] = region_exp.get(a["region"], 0.0) + weight
        class_exp[a["asset_class"]] = class_exp.get(a["asset_class"], 0.0) + weight
        ccy_exp[a["currency"]] = ccy_exp.get(a["currency"], 0.0) + weight

    holdings_table.sort(key=lambda x: x["mv_twd"], reverse=True)

    cash_table: List[Dict[str, Any]] = []
    for ccy, bal in cash_snap.items():
        eff_fx = 1.0 if ccy == "TWD" else (latest_fx if ccy == "USD" else (get_price_on_or_before(db.get_price_series(fx_symbol_for_currency(ccy)), latest["trade_date"]) or 1.0))
        mv_twd = float(bal) * eff_fx
        w = (mv_twd / latest_total_nav) if latest_total_nav > 0 else 0.0
        cash_table.append({"currency": ccy, "balance": float(bal), "fx": eff_fx, "mv_twd": mv_twd, "weight": w})
        if w > 0:
            region_exp["現金"] = region_exp.get("現金", 0.0) + w
            class_exp["閒置現金"] = class_exp.get("閒置現金", 0.0) + w
            ccy_exp[ccy] = ccy_exp.get(ccy, 0.0) + w

    prev_nav_twd = float(vals[-2]["total_nav_twd"]) if len(vals) >= 2 else float(latest["cum_net_invested_twd"])
    today_pnl_twd = latest_total_nav - prev_nav_twd - float(latest["external_cf_twd"])
    cum_invested = float(latest["cum_net_invested_twd"])
    total_pnl_twd = latest_total_nav - cum_invested

    private_summary = {
        "total_nav_twd": latest_total_nav,
        "securities_mv_twd": float(latest["securities_mv_twd"]),
        "cash_mv_twd": float(latest["cash_mv_twd"]),
        "cum_net_invested_twd": cum_invested,
        "total_pnl_twd": total_pnl_twd,
        "total_pnl_pct": (total_pnl_twd / cum_invested) if cum_invested > 0 else 0.0,
        "today_pnl_twd": today_pnl_twd,
        "today_price_pnl_twd": float(latest["price_pnl_twd"]),
        "today_fx_pnl_twd": float(latest["fx_pnl_twd"]),
        "total_realized_pnl_twd": total_realized_pnl,
        "total_dividends_twd": total_dividends,
        "xirr": xirr_val,
    }

    exposures = {
        "region": [{"label": k, "weight": v} for k, v in sorted(region_exp.items(), key=lambda kv: -kv[1])],
        "asset_class": [{"label": k, "weight": v} for k, v in sorted(class_exp.items(), key=lambda kv: -kv[1])],
        "currency": [{"label": k, "weight": v} for k, v in sorted(ccy_exp.items(), key=lambda kv: -kv[1])],
    }

    return {
        "generated_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "cutoff_date": db.get_meta("cutoff_date"),
        "benchmarks_config": benchmarks,
        "history": history,
        "analytics": core_analytics,
        "private_summary": private_summary,
        "holdings": holdings_table,
        "cash": cash_table,
        "exposures": exposures,
        "transactions_recent": db.get_transactions()[-20:][::-1],
    }
