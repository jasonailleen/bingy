"""系統預設設定、代碼轉換與交易類型常數。"""
from __future__ import annotations

import re
from typing import Dict, List

APP_NAME = "Personal Portfolio Analytics Suite"
APP_VERSION = "1.1.0"
BASE_CURRENCY = "TWD"
FX_YAHOO_SYMBOL = "TWD=X"
RISK_FREE_RATE = 0.015  # 年化無風險利率預設 1.5%（台灣口徑）

# 支援的交易類型（對應 04_交易流水帳 下拉選單）
TX_TYPES: List[str] = [
    "入金",
    "出金",
    "買進",
    "賣出",
    "換匯",
    "現金股利",
    "股票股利",
    "拆併股",
    "利息費用",
]

# 預設支援的現金幣別帳戶（可於 Excel 自由擴充）
DEFAULT_CURRENCIES: List[str] = ["TWD", "USD"]

# 預設比較基準清單（使用者可在 02_基準設定 自由增刪或開關）
DEFAULT_BENCHMARKS: List[Dict] = [
    {
        "benchmark_id": "0050.TW",
        "yahoo_symbol": "0050.TW",
        "name": "元大台灣50 (0050 含息)",
        "currency": "TWD",
        "total_return": True,
        "color": "#f59e0b",
        "enabled": True,
    },
    {
        "benchmark_id": "VT",
        "yahoo_symbol": "VT",
        "name": "全球股市 (VT 含息台幣)",
        "currency": "USD",
        "total_return": True,
        "color": "#10b981",
        "enabled": True,
    },
    {
        "benchmark_id": "VOO",
        "yahoo_symbol": "VOO",
        "name": "標普500 (VOO 含息台幣)",
        "currency": "USD",
        "total_return": True,
        "color": "#6366f1",
        "enabled": True,
    },
    {
        "benchmark_id": "QQQ",
        "yahoo_symbol": "QQQ",
        "name": "那斯達克100 (QQQ 含息台幣)",
        "currency": "USD",
        "total_return": True,
        "color": "#ec4899",
        "enabled": True,
    },
]

# 常見 ETF 預設中文名稱與分類（未收錄的標的會自動以代碼命名並歸類）
KNOWN_ASSETS: Dict[str, Dict[str, str]] = {
    "0050": {"name": "元大台灣50", "region": "台灣", "asset_class": "大盤ETF", "currency": "TWD", "yahoo": "0050.TW"},
    "006208": {"name": "富邦台50", "region": "台灣", "asset_class": "大盤ETF", "currency": "TWD", "yahoo": "006208.TW"},
    "0056": {"name": "元大高股息", "region": "台灣", "asset_class": "高股息ETF", "currency": "TWD", "yahoo": "0056.TW"},
    "00878": {"name": "國泰永續高股息", "region": "台灣", "asset_class": "高股息ETF", "currency": "TWD", "yahoo": "00878.TW"},
    "2330": {"name": "台積電", "region": "台灣", "asset_class": "個股", "currency": "TWD", "yahoo": "2330.TW"},
    "VUG": {"name": "Vanguard 成長股ETF", "region": "美國", "asset_class": "成長ETF", "currency": "USD", "yahoo": "VUG"},
    "VGT": {"name": "Vanguard 資訊科技ETF", "region": "美國", "asset_class": "科技ETF", "currency": "USD", "yahoo": "VGT"},
    "SMH": {"name": "VanEck 半導體ETF", "region": "美國", "asset_class": "半導體ETF", "currency": "USD", "yahoo": "SMH"},
    "VOO": {"name": "Vanguard S&P 500 ETF", "region": "美國", "asset_class": "大盤ETF", "currency": "USD", "yahoo": "VOO"},
    "VT": {"name": "Vanguard 全世界股票ETF", "region": "全球", "asset_class": "大盤ETF", "currency": "USD", "yahoo": "VT"},
    "QQQ": {"name": "Invesco QQQ (Nasdaq 100)", "region": "美國", "asset_class": "科技ETF", "currency": "USD", "yahoo": "QQQ"},
    "QQQM": {"name": "Invesco Nasdaq 100 ETF", "region": "美國", "asset_class": "科技ETF", "currency": "USD", "yahoo": "QQQM"},
    "VTI": {"name": "Vanguard 全美股市ETF", "region": "美國", "asset_class": "大盤ETF", "currency": "USD", "yahoo": "VTI"},
    "VWRA": {"name": "Vanguard 全球累積ETF (倫敦)", "region": "全球", "asset_class": "大盤ETF", "currency": "USD", "yahoo": "VWRA.L"},
}

# 禁止出現在公開脫敏 JSON 的敏感鍵名
FORBIDDEN_PUBLIC_KEYS = {
    "total_mv",
    "total_mv_twd",
    "total_cost",
    "total_cost_twd",
    "real_shares",
    "shares",
    "cost_twd",
    "cost_native",
    "avg_cost_native",
    "avg_cost_twd",
    "unrealized_pnl_twd",
    "realized_pnl_twd",
    "daily_pnl_twd",
    "cash_balance",
    "cash_twd",
    "transactions",
    "external_cf_twd",
}


def infer_asset_metadata(raw_symbol: str) -> Dict[str, str]:
    """依標的代碼自動推斷 Yahoo 代碼、幣別、市場與資產類別。"""
    sym = str(raw_symbol).strip().upper()
    base_sym = sym.split(".")[0] if "." in sym else sym

    if base_sym in KNOWN_ASSETS:
        meta = dict(KNOWN_ASSETS[base_sym])
        if "." in sym:
            meta["yahoo"] = sym
        return {
            "symbol": base_sym if sym.endswith(".TW") else sym,
            "yahoo_symbol": meta["yahoo"],
            "name": meta["name"],
            "currency": meta["currency"],
            "region": meta["region"],
            "asset_class": meta["asset_class"],
        }

    # 台灣上市/上櫃代碼判斷（純數字或 00 開頭加英文字尾如 00679B）
    if sym.endswith(".TW") or sym.endswith(".TWO"):
        return {
            "symbol": base_sym,
            "yahoo_symbol": sym,
            "name": base_sym,
            "currency": "TWD",
            "region": "台灣",
            "asset_class": "台股/ETF",
        }
    if re.match(r"^(00\d{3,4}[A-Z]?|\d{4,5})$", sym):
        return {
            "symbol": sym,
            "yahoo_symbol": f"{sym}.TW",
            "name": sym,
            "currency": "TWD",
            "region": "台灣",
            "asset_class": "台股ETF" if sym.startswith("00") else "台股個股",
        }
    if sym.endswith(".HK"):
        return {
            "symbol": sym,
            "yahoo_symbol": sym,
            "name": sym,
            "currency": "HKD",
            "region": "香港",
            "asset_class": "港股/ETF",
        }
    if sym.endswith(".L"):
        return {
            "symbol": sym,
            "yahoo_symbol": sym,
            "name": sym,
            "currency": "USD",
            "region": "全球/英國",
            "asset_class": "倫敦ETF",
        }

    # 預設為美股/美股ETF
    return {
        "symbol": sym,
        "yahoo_symbol": sym,
        "name": sym,
        "currency": "USD",
        "region": "美國",
        "asset_class": "美股/ETF",
    }


def fx_symbol_for_currency(currency: str) -> str:
    """回傳將指定幣別換算為 TWD 所需的 Yahoo Finance 匯率代碼。"""
    ccy = str(currency).strip().upper()
    if ccy == "TWD":
        return ""
    if ccy == "USD":
        return "TWD=X"
    return f"{ccy}TWD=X"
