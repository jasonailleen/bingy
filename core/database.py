"""SQLite 本機帳務資料庫管理（100% 留存本機，絕不上傳 GitHub）。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assets (
    symbol TEXT PRIMARY KEY,
    yahoo_symbol TEXT NOT NULL,
    name TEXT NOT NULL,
    currency TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT '未分類',
    asset_class TEXT NOT NULL DEFAULT '未分類',
    target_weight REAL NOT NULL DEFAULT 0.0,
    notes TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS benchmarks (
    benchmark_id TEXT PRIMARY KEY,
    yahoo_symbol TEXT NOT NULL,
    name TEXT NOT NULL,
    currency TEXT NOT NULL,
    total_return INTEGER NOT NULL DEFAULT 1,
    color TEXT NOT NULL DEFAULT '#64748b',
    enabled INTEGER NOT NULL DEFAULT 1
);

-- 歷史封存的每日估值（切換日當天及之前，保留 100% 原始流水帳快照）
CREATE TABLE IF NOT EXISTS legacy_daily (
    trade_date TEXT PRIMARY KEY,
    add_cost_twd REAL NOT NULL,
    cum_cost_twd REAL NOT NULL,
    market_value_twd REAL NOT NULL,
    day_cost_twd REAL NOT NULL,
    fx_usdtwd REAL NOT NULL,
    daily_ret REAL NOT NULL,
    nav_index REAL NOT NULL,
    holdings_json TEXT NOT NULL
);

-- 切換日期初封存的持股與現金
CREATE TABLE IF NOT EXISTS cutoff_holdings (
    symbol TEXT PRIMARY KEY,
    shares REAL NOT NULL,
    cost_twd REAL NOT NULL,
    cost_native REAL NOT NULL,
    cutoff_price REAL NOT NULL,
    cutoff_fx REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS cutoff_cash (
    currency TEXT PRIMARY KEY,
    balance REAL NOT NULL
);

-- 切換日之後的交易流水帳（從 Portfolio_Ledger.xlsx 同步）
CREATE TABLE IF NOT EXISTS transactions (
    tx_id TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    tx_type TEXT NOT NULL,
    symbol TEXT DEFAULT '',
    quantity REAL NOT NULL DEFAULT 0.0,
    price REAL NOT NULL DEFAULT 0.0,
    fee REAL NOT NULL DEFAULT 0.0,
    tax REAL NOT NULL DEFAULT 0.0,
    total_amount REAL NOT NULL DEFAULT 0.0,
    account_ccy TEXT NOT NULL DEFAULT 'TWD',
    to_amount REAL NOT NULL DEFAULT 0.0,
    to_account_ccy TEXT DEFAULT '',
    trade_fx REAL NOT NULL DEFAULT 0.0,
    notes TEXT DEFAULT '',
    row_order INTEGER NOT NULL DEFAULT 0
);

-- Yahoo Finance 每日收盤與含息還原價快取
CREATE TABLE IF NOT EXISTS market_prices (
    yahoo_symbol TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    close_price REAL NOT NULL,
    adj_close REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'yfinance',
    PRIMARY KEY (yahoo_symbol, trade_date)
);

-- 每日計算後的完整淨值與歸因紀錄（含歷史封存 + 切換日後重播）
CREATE TABLE IF NOT EXISTS daily_valuations (
    trade_date TEXT PRIMARY KEY,
    is_legacy INTEGER NOT NULL DEFAULT 0,
    total_nav_twd REAL NOT NULL,
    securities_mv_twd REAL NOT NULL,
    cash_mv_twd REAL NOT NULL,
    external_cf_twd REAL NOT NULL,
    cum_net_invested_twd REAL NOT NULL,
    daily_ret REAL NOT NULL,
    nav_index REAL NOT NULL,
    fx_usdtwd REAL NOT NULL,
    cash_weight REAL NOT NULL,
    price_pnl_twd REAL NOT NULL DEFAULT 0.0,
    fx_pnl_twd REAL NOT NULL DEFAULT 0.0,
    price_contrib_pct REAL NOT NULL DEFAULT 0.0,
    fx_contrib_pct REAL NOT NULL DEFAULT 0.0,
    realized_pnl_twd REAL NOT NULL DEFAULT 0.0,
    dividend_twd REAL NOT NULL DEFAULT 0.0,
    holdings_snapshot_json TEXT NOT NULL,
    cash_snapshot_json TEXT NOT NULL
);
"""


class PortfolioDB:
    """封裝 SQLite 資料庫連線與常用 CRUD 操作。"""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self.init_schema()

    def init_schema(self) -> None:
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "PortfolioDB":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def set_meta(self, key: str, value: Any) -> None:
        val_str = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
        self.conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
            (key, val_str),
        )
        self.conn.commit()

    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        raw = row["value"]
        try:
            return json.loads(raw)
        except (ValueError, TypeError):
            return raw

    def upsert_assets(self, assets: List[Dict[str, Any]]) -> None:
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO assets
            (symbol, yahoo_symbol, name, currency, region, asset_class, target_weight, notes)
            VALUES (:symbol, :yahoo_symbol, :name, :currency, :region, :asset_class, :target_weight, :notes)
            """,
            [
                {
                    "symbol": a["symbol"],
                    "yahoo_symbol": a["yahoo_symbol"],
                    "name": a.get("name", a["symbol"]),
                    "currency": a.get("currency", "TWD"),
                    "region": a.get("region", "未分類"),
                    "asset_class": a.get("asset_class", "未分類"),
                    "target_weight": float(a.get("target_weight", 0.0) or 0.0),
                    "notes": str(a.get("notes", "") or ""),
                }
                for a in assets
            ],
        )
        self.conn.commit()

    def get_assets(self) -> Dict[str, Dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM assets ORDER BY symbol").fetchall()
        return {r["symbol"]: dict(r) for r in rows}

    def replace_benchmarks(self, benchmarks: List[Dict[str, Any]]) -> None:
        self.conn.execute("DELETE FROM benchmarks")
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO benchmarks
            (benchmark_id, yahoo_symbol, name, currency, total_return, color, enabled)
            VALUES (:benchmark_id, :yahoo_symbol, :name, :currency, :total_return, :color, :enabled)
            """,
            [
                {
                    "benchmark_id": b["benchmark_id"],
                    "yahoo_symbol": b["yahoo_symbol"],
                    "name": b["name"],
                    "currency": b.get("currency", "TWD"),
                    "total_return": 1 if b.get("total_return", True) else 0,
                    "color": b.get("color", "#64748b"),
                    "enabled": 1 if b.get("enabled", True) else 0,
                }
                for b in benchmarks
            ],
        )
        self.conn.commit()

    def get_benchmarks(self, only_enabled: bool = False) -> List[Dict[str, Any]]:
        sql = "SELECT * FROM benchmarks"
        if only_enabled:
            sql += " WHERE enabled = 1"
        sql += " ORDER BY rowid"
        rows = self.conn.execute(sql).fetchall()
        res = []
        for r in rows:
            d = dict(r)
            d["total_return"] = bool(d["total_return"])
            d["enabled"] = bool(d["enabled"])
            res.append(d)
        return res

    def upsert_prices(self, rows: List[tuple]) -> None:
        """rows: list of (yahoo_symbol, trade_date, close_price, adj_close, source)"""
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO market_prices
            (yahoo_symbol, trade_date, close_price, adj_close, source)
            VALUES (?, ?, ?, ?, ?)
            """,
            rows,
        )
        self.conn.commit()

    def get_price_series(self, yahoo_symbol: str) -> Dict[str, Dict[str, float]]:
        rows = self.conn.execute(
            "SELECT trade_date, close_price, adj_close FROM market_prices WHERE yahoo_symbol = ? ORDER BY trade_date",
            (yahoo_symbol,),
        ).fetchall()
        return {
            r["trade_date"]: {"close": float(r["close_price"]), "adj_close": float(r["adj_close"])}
            for r in rows
        }

    def get_legacy_daily(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM legacy_daily ORDER BY trade_date").fetchall()
        return [dict(r) for r in rows]

    def get_cutoff_holdings(self) -> Dict[str, Dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM cutoff_holdings ORDER BY symbol").fetchall()
        return {r["symbol"]: dict(r) for r in rows}

    def get_cutoff_cash(self) -> Dict[str, float]:
        rows = self.conn.execute("SELECT currency, balance FROM cutoff_cash").fetchall()
        return {r["currency"]: float(r["balance"]) for r in rows}

    def get_transactions(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM transactions ORDER BY trade_date, row_order, tx_id"
        ).fetchall()
        return [dict(r) for r in rows]

    def get_daily_valuations(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM daily_valuations ORDER BY trade_date").fetchall()
        return [dict(r) for r in rows]
