"""雙軌互動式網頁儀表板生成器（本機私密完整版 & GitHub 公開去識別化版，內建新手友善欄位提示與名詞辭典）。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List


def build_public_dashboard_payload(
    public_state: Dict[str, Any],
    analytics: Dict[str, Any],
) -> Dict[str, Any]:
    """組裝公開脫敏版網頁所需的純前端 JSON（嚴格不含任何金額、股數、成本與交易明細）。"""
    region_map: Dict[str, float] = {}
    class_map: Dict[str, float] = {}
    ccy_map: Dict[str, float] = {}

    weights_table: List[Dict[str, Any]] = []
    for h in public_state.get("unit_holdings", []):
        w = float(h.get("weight", 0.0))
        weights_table.append(
            {
                "symbol": h["symbol"],
                "name": h["name"],
                "currency": h["currency"],
                "region": h["region"],
                "asset_class": h["asset_class"],
                "weight": w,
            }
        )
        region_map[h["region"]] = region_map.get(h["region"], 0.0) + w
        class_map[h["asset_class"]] = class_map.get(h["asset_class"], 0.0) + w
        ccy_map[h["currency"]] = ccy_map.get(h["currency"], 0.0) + w

    for c in public_state.get("unit_cash", []):
        w = float(c.get("weight", 0.0))
        if w > 1e-6:
            weights_table.append(
                {
                    "symbol": f"CASH-{c['currency']}",
                    "name": f"閒置現金 ({c['currency']})",
                    "currency": c["currency"],
                    "region": "現金",
                    "asset_class": "閒置現金",
                    "weight": w,
                }
            )
            region_map["現金"] = region_map.get("現金", 0.0) + w
            class_map["閒置現金"] = class_map.get("閒置現金", 0.0) + w
            ccy_map[c["currency"]] = ccy_map.get(c["currency"], 0.0) + w

    weights_table.sort(key=lambda x: x["weight"], reverse=True)

    return {
        "mode": "public",
        "generated_at": public_state.get("generated_at", ""),
        "analytics": analytics,
        "benchmarks_config": public_state.get("benchmarks_config", []),
        "weights_table": weights_table,
        "exposures": {
            "region": [{"label": k, "weight": v} for k, v in sorted(region_map.items(), key=lambda kv: -kv[1])],
            "asset_class": [{"label": k, "weight": v} for k, v in sorted(class_map.items(), key=lambda kv: -kv[1])],
            "currency": [{"label": k, "weight": v} for k, v in sorted(ccy_map.items(), key=lambda kv: -kv[1])],
        },
        "live_snapshot": public_state.get("live_snapshot"),
    }


def build_private_dashboard_payload(full_local: Dict[str, Any]) -> Dict[str, Any]:
    """組裝本機私密完整版網頁所需的 JSON。"""
    return {
        "mode": "private",
        "generated_at": full_local.get("generated_at", ""),
        "analytics": full_local["analytics"],
        "benchmarks_config": full_local["benchmarks_config"],
        "private_summary": full_local["private_summary"],
        "holdings": full_local["holdings"],
        "cash": full_local["cash"],
        "exposures": full_local["exposures"],
        "transactions_recent": full_local.get("transactions_recent", []),
        "live_snapshot": None,
    }


HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>__PAGE_TITLE__</title>
<script src="https://cdn.plot.ly/plotly-2.32.0.min.js"></script>
<style>
  :root {
    --bg: #f1f5f9;
    --card: #ffffff;
    --border: #e2e8f0;
    --text: #0f172a;
    --muted: #64748b;
    --primary: #2563eb;
    --primary-bg: #eff6ff;
    --up: #dc2626;
    --down: #16a34a;
    --shadow: 0 1px 3px rgba(15, 23, 42, 0.06), 0 1px 2px rgba(15, 23, 42, 0.04);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: "Microsoft JhengHei", "Segoe UI", -apple-system, BlinkMacSystemFont, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.55;
  }
  header {
    background: #0f172a;
    color: #f8fafc;
    padding: 15px 26px;
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
    position: sticky;
    top: 0;
    z-index: 100;
    box-shadow: 0 2px 10px rgba(0, 0, 0, 0.14);
  }
  .brand h1 { margin: 0; font-size: 19px; font-weight: 700; letter-spacing: 0.3px; }
  .brand .sub { font-size: 12px; color: #94a3b8; margin-top: 2px; }
  .header-actions { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; }
  .badge {
    display: inline-flex; align-items: center; gap: 6px;
    padding: 4px 11px; border-radius: 999px; font-size: 12px; font-weight: 600;
  }
  .badge-private { background: rgba(239, 68, 68, 0.2); color: #fecaca; border: 1px solid rgba(248, 113, 113, 0.4); }
  .badge-public { background: rgba(16, 185, 129, 0.2); color: #a7f3d0; border: 1px solid rgba(52, 211, 153, 0.4); }
  .btn-live {
    background: linear-gradient(135deg, #2563eb, #1d4ed8);
    color: #fff; border: none; border-radius: 8px;
    padding: 7px 14px; font-size: 13px; font-weight: 600;
    cursor: pointer; display: inline-flex; align-items: center; gap: 6px;
  }
  .btn-live:hover { opacity: 0.92; }
  .btn-live:disabled { opacity: 0.55; cursor: wait; }
  .btn-glossary {
    background: rgba(255, 255, 255, 0.12);
    color: #e2e8f0; border: 1px solid rgba(255, 255, 255, 0.24);
    border-radius: 8px; padding: 6px 12px; font-size: 12.5px; font-weight: 600;
    cursor: pointer;
  }
  .btn-glossary:hover { background: rgba(255, 255, 255, 0.2); }
  .container { max-width: 1400px; margin: 0 auto; padding: 20px 22px 56px; }
  .live-banner {
    background: linear-gradient(135deg, #0f172a, #1e3a8a);
    color: #f8fafc; border-radius: 12px; padding: 16px 20px; margin-bottom: 18px;
    display: none; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 14px;
    box-shadow: 0 4px 14px rgba(30, 58, 138, 0.2);
  }
  .live-banner.active { display: flex; }
  .live-title { font-size: 14px; font-weight: 700; color: #fde68a; }
  .live-meta { font-size: 12px; color: #cbd5e1; margin-top: 2px; }
  .live-metrics { display: flex; flex-wrap: wrap; gap: 18px; }
  .live-kv { text-align: right; }
  .live-kv .k { font-size: 11px; color: #cbd5e1; }
  .live-kv .v { font-size: 18px; font-weight: 700; }
  .kpi-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(215px, 1fr));
    gap: 14px;
    margin-bottom: 20px;
  }
  .kpi-card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 12px; padding: 16px 18px; box-shadow: var(--shadow);
  }
  .kpi-label { font-size: 12px; color: var(--muted); font-weight: 600; margin-bottom: 6px; display: flex; align-items: center; gap: 5px; }
  .kpi-value { font-size: 24px; font-weight: 700; letter-spacing: -0.3px; }
  .kpi-sub { font-size: 12px; color: var(--muted); margin-top: 5px; }
  .pos { color: var(--up); }
  .neg { color: var(--down); }
  .live-banner .pos { color: #fca5a5; }
  .live-banner .neg { color: #86efac; }
  .card {
    background: var(--card); border: 1px solid var(--border);
    border-radius: 12px; padding: 18px 20px; margin-bottom: 18px; box-shadow: var(--shadow);
  }
  .card-header {
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 10px; margin-bottom: 12px;
  }
  .card-title { font-size: 16px; font-weight: 700; margin: 0; color: var(--text); }
  .card-desc { font-size: 12px; color: var(--muted); }
  .range-group { display: inline-flex; gap: 6px; flex-wrap: wrap; }
  .range-btn {
    border: 1px solid var(--border); background: #fff; color: var(--text);
    padding: 4px 11px; border-radius: 7px; font-size: 12px; font-weight: 600; cursor: pointer;
  }
  .range-btn.active { background: var(--primary); color: #fff; border-color: var(--primary); }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(460px, 1fr)); gap: 18px; }
  @media (max-width: 640px) { .grid-2 { grid-template-columns: 1fr; } }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th {
    text-align: right; padding: 10px 10px; background: #f8fafc;
    border-bottom: 2px solid var(--border); color: #475569; font-weight: 700; white-space: nowrap;
  }
  th:first-child, td:first-child { text-align: left; }
  td { padding: 9px 10px; border-bottom: 1px solid #f1f5f9; text-align: right; white-space: nowrap; }
  tr:hover td { background: #f8fafc; }
  .table-wrap { overflow-x: auto; }
  .pill {
    display: inline-block; padding: 2px 8px; border-radius: 999px;
    font-size: 11px; font-weight: 600; background: #f1f5f9; color: #334155;
  }
  .hm-cell { text-align: center !important; font-weight: 600; font-size: 12px; border-radius: 4px; }
  /* 新手友善 Tooltip */
  .tip {
    display: inline-flex; align-items: center; justify-content: center;
    width: 15px; height: 15px; border-radius: 50%;
    background: #e2e8f0; color: #475569; font-size: 10px; font-weight: 700;
    cursor: help; position: relative; vertical-align: middle; margin-left: 3px;
  }
  .tip:hover { background: var(--primary); color: #fff; }
  .tip:hover::after {
    content: attr(data-tip);
    position: fixed;
    left: 50%; bottom: 20px; transform: translateX(-50%);
    background: #0f172a; color: #f8fafc; padding: 10px 14px;
    border-radius: 9px; font-size: 12.5px; font-weight: 400; line-height: 1.5;
    width: min(440px, 92vw); white-space: normal; text-align: left;
    box-shadow: 0 8px 24px rgba(15, 23, 42, 0.35); z-index: 9999; pointer-events: none;
  }
  /* 新手名詞辭典區塊 */
  .glossary-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
    gap: 12px;
    margin-top: 12px;
  }
  .g-item {
    background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px;
  }
  .g-term { font-size: 13.5px; font-weight: 700; color: #1e3a8a; margin-bottom: 4px; }
  .g-desc { font-size: 12.5px; color: #334155; margin: 0; }
  .g-hint { font-size: 11.5px; color: #0f766e; margin-top: 5px; font-weight: 600; }
  details.glossary-box summary {
    cursor: pointer; font-weight: 700; font-size: 15px; color: #0f172a; list-style: none;
    display: flex; align-items: center; justify-content: space-between;
  }
  details.glossary-box summary::-webkit-details-marker { display: none; }
  footer { text-align: center; font-size: 12px; color: var(--muted); margin-top: 28px; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <h1 id="pageTitle">個人投資組合績效儀表板</h1>
    <div class="sub" id="pageSub">資料基準日：載入中...</div>
  </div>
  <div class="header-actions">
    <span id="modeBadge" class="badge"></span>
    <button class="btn-glossary" onclick="openGlossary()">📖 投資名詞白話說明</button>
    <button id="btnLive" class="btn-live" style="display:none;" onclick="refreshLiveQuotes()">⚡ 即時刷新市價</button>
  </div>
</header>

<div class="container">
  <div id="liveBanner" class="live-banner">
    <div>
      <div class="live-title">⚡ 盤中即時試算（未收盤，不覆蓋正式 Day-End 紀錄）</div>
      <div class="live-meta" id="liveMeta">更新時間：--</div>
    </div>
    <div class="live-metrics" id="liveMetrics"></div>
  </div>

  <div class="kpi-grid" id="kpiGrid"></div>

  <div class="card">
    <div class="card-header">
      <div>
        <h2 class="card-title">淨值走勢與動態基準對比（區間起點 = 100）</h2>
        <div class="card-desc">想像從 100 元開始投資，看你的策略跟大盤（0050、VT、VOO、QQQ）誰跑得快；可點擊圖例開關基準</div>
      </div>
      <div class="range-group" id="rangeGroup">
        <button class="range-btn" data-range="1M">1M</button>
        <button class="range-btn" data-range="3M">3M</button>
        <button class="range-btn" data-range="YTD">YTD</button>
        <button class="range-btn" data-range="1Y">1Y</button>
        <button class="range-btn active" data-range="ALL">成立以來</button>
      </div>
    </div>
    <div id="chartNav" style="height:390px;"></div>
  </div>

  <div class="grid-2">
    <div class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">水下回撤曲線（Underwater Drawdown）</h2>
          <div class="card-desc">顯示距離「歷史最高點」跌了幾%，用來檢視遇股災時的抗跌能力與多久能創新高</div>
        </div>
      </div>
      <div id="chartDD" style="height:280px;"></div>
    </div>
    <div class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">累計損益歸因：股價貢獻 vs 匯率貢獻</h2>
          <div class="card-desc">拆解獲利來自「股票本身上漲」還是「美元升貶值」，投資美股 ETF 必看！</div>
        </div>
      </div>
      <div id="chartAttr" style="height:280px;"></div>
    </div>
  </div>

  <div class="grid-2">
    <div class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">年度報酬與基準對比</h2>
          <div class="card-desc">每一年你的投資組合跟大盤基準各自的年度成績單</div>
        </div>
      </div>
      <div id="chartAnnual" style="height:290px;"></div>
    </div>
    <div class="card">
      <div class="card-header">
        <div>
          <h2 class="card-title">資產配置結構</h2>
          <div class="card-desc">看資金分散在哪些類別、市場與幣別（含閒置現金）</div>
        </div>
        <div class="range-group" id="expGroup">
          <button class="range-btn active" data-exp="asset_class">資產類別</button>
          <button class="range-btn" data-exp="region">市場地區</button>
          <button class="range-btn" data-exp="currency">計價幣別</button>
        </div>
      </div>
      <div id="chartPie" style="height:290px;"></div>
    </div>
  </div>

  <div class="card">
    <div class="card-header">
      <div>
        <h2 class="card-title">月度報酬熱力圖（Monthly Heatmap）</h2>
        <div class="card-desc">台灣慣例紅漲綠跌，顏色越深代表當月漲跌幅越大（單位：%）</div>
      </div>
    </div>
    <div class="table-wrap" id="heatmapWrap"></div>
  </div>

  <div class="card">
    <div class="card-header">
      <div>
        <h2 class="card-title">基準風險報酬與超額績效（Alpha / Beta）</h2>
        <div class="card-desc">把滑鼠移到表頭的「?」可立刻查看新手白話定義；可在 Excel「02_基準設定」自由新增基準</div>
      </div>
    </div>
    <div class="table-wrap" id="bmkTableWrap"></div>
  </div>

  <div class="card" id="holdingsCard">
    <div class="card-header">
      <div>
        <h2 class="card-title" id="holdingsTitle">持股配置明細</h2>
        <div class="card-desc" id="holdingsDesc"></div>
      </div>
    </div>
    <div class="table-wrap" id="holdingsTableWrap"></div>
  </div>

  <div class="card" id="cashCard" style="display:none;">
    <div class="card-header">
      <div>
        <h2 class="card-title">多幣別閒置現金帳戶（本機私密）</h2>
        <div class="card-desc">追蹤尚未投入市場的台幣與外幣閒置資金與佔比</div>
      </div>
    </div>
    <div class="table-wrap" id="cashTableWrap"></div>
  </div>

  <div class="card" id="glossaryCard">
    <details class="glossary-box" id="glossaryDetails">
      <summary>
        <span>📖 投資新手必讀：儀表板指標與欄位白話辭典（點擊展開／收合）</span>
        <span style="font-size:12px;color:#2563eb;">不懂專有名詞？點這裡看白話解釋 ▼</span>
      </summary>
      <div class="glossary-grid">
        <div class="g-item">
          <div class="g-term">淨值指數（Base = 100）與 TWR（時間加權報酬率）</div>
          <p class="g-desc">把你的投資想像成一檔從 100 元起跑的基金。今天淨值 203 代表累積賺了 +103%。TWR 會排除你中途存錢或領錢的干擾，最公平衡量你的「選股與配置功力」。</p>
          <div class="g-hint">怎麼看：拿來跟 0050、VOO 等大盤公平賽跑！</div>
        </div>
        <div class="g-item">
          <div class="g-term">XIRR（年化資金加權報酬率）</div>
          <p class="g-desc">考量你「何時投入多少錢」後，換算成每年平均複利賺幾%。如果你在低點剛好加碼較多，XIRR 會比 CAGR 更高。</p>
          <div class="g-hint">怎麼看：最貼近你口袋實際感受到的「年化賺錢速度」。</div>
        </div>
        <div class="g-item">
          <div class="g-term">MTD / YTD / CAGR</div>
          <p class="g-desc"><b>MTD</b>＝本月 1 號到今天的報酬；<b>YTD</b>＝今年 1 月 1 日到今天的報酬；<b>CAGR</b>＝成立以來換算成「每年平均複利成長幾%」。</p>
          <div class="g-hint">怎麼看：CAGR 就像長期定存利率的對照組，8%～10% 已達長期股市平均水準。</div>
        </div>
        <div class="g-item">
          <div class="g-term">最大回撤（MDD）與水下天數</div>
          <p class="g-desc">從歷史最高點往下跌「最慘的那一次跌幅」。例如 -20% 代表你帳戶從高點最多曾經蒸發五分之一；水下天數代表目前已經連續幾天還沒漲回前高。</p>
          <div class="g-hint">怎麼看：用來測試心臟強度，數字越小（越接近 0%）代表越抗跌。</div>
        </div>
        <div class="g-item">
          <div class="g-term">年化波動率（Volatility）</div>
          <p class="g-desc">衡量資產上下震盪的劇烈程度。定存幾乎是 0%，大盤 ETF 通常在 15%～20%，科技/半導體 ETF 可能超過 25%～35%。</p>
          <div class="g-hint">怎麼看：數字越大代表「雲霄飛車越刺激」，短期起伏大。</div>
        </div>
        <div class="g-item">
          <div class="g-term">Sharpe（夏普值）/ Sortino / Calmar</div>
          <p class="g-desc"><b>夏普值</b>＝每承受 1 分波動風險，多賺多少超過定存的報酬；<b>Sortino</b> 只懲罰往下跌的波動；<b>Calmar</b>＝年化報酬 ÷ 最大回撤。</p>
          <div class="g-hint">怎麼看：夏普值 &gt; 1 算不錯、&gt; 2 非常優秀（代表高CP值報酬）。</div>
        </div>
        <div class="g-item">
          <div class="g-term">投組超額報酬（Excess Return）</div>
          <p class="g-desc">你的投組累積報酬「減掉」該基準（如 0050 或 VOO）同期間的報酬。</p>
          <div class="g-hint">怎麼看：正數（紅字）代表你的配置打敗該基準！負數代表直接買該基準會賺更多。</div>
        </div>
        <div class="g-item">
          <div class="g-term">Beta（貝塔值）</div>
          <p class="g-desc">衡量你的投組對大盤漲跌的「敏感度」。Beta = 1 代表跟大盤同步；Beta = 1.2 代表大盤漲跌 1%，你的投組平均會漲跌 1.2%。</p>
          <div class="g-hint">怎麼看：&gt; 1 偏積極進攻型；&lt; 1 偏防禦抗跌型（例如現金比例高時）。</div>
        </div>
        <div class="g-item">
          <div class="g-term">年化 Alpha（阿爾法值）</div>
          <p class="g-desc">扣除掉大盤本身的漲跌以及你承擔的 Beta 風險後，你靠「選股與資產配置」額外創造的超額年化報酬。</p>
          <div class="g-hint">怎麼看：正數代表你真的有靠配置創造額外價值，不只是運氣好搭到大盤順風車。</div>
        </div>
        <div class="g-item">
          <div class="g-term">相關係數（Correlation）</div>
          <p class="g-desc">介於 -1 到 +1 之間，衡量你的投組跟該基準「同漲同跌」的程度。+1 代表完全同步，0 代表毫無關係。</p>
          <div class="g-hint">怎麼看：若配置台股 + 美股，相關係數通常在 0.6～0.85，代表兼具成長與分散效果。</div>
        </div>
        <div class="g-item">
          <div class="g-term">股價貢獻 vs 匯率貢獻</div>
          <p class="g-desc">投資美股 ETF 時，換回台幣的獲利來自兩件事：「美股上漲」與「美元升值」。系統把兩者拆開，避免美元貶值吃掉獲利時誤以為選錯標的。</p>
          <div class="g-hint">怎麼看：長期而言「股價貢獻」才是核心引擎，匯率只是短期波動雜訊。</div>
        </div>
        <div class="g-item">
          <div class="g-term">再平衡建議（Rebalance）</div>
          <p class="g-desc">根據你在 Excel 設定的「目標權重 %」，自動算出目前哪檔漲太多（負數＝可減碼或暫緩買）、哪檔落後（正數＝下次定期定額優先補買）。</p>
          <div class="g-hint">怎麼看：新手最推薦用「新增資金補買正數標的」，不用賣股也能自然做到低買高賣！</div>
        </div>
      </div>
    </details>
  </div>

  <footer id="footerNote">Personal Portfolio Analytics Suite v1.1 ｜ 本系統僅供個人記帳與績效分析參考，不構成投資建議</footer>
</div>

<script>
const PAYLOAD = __PAYLOAD_JSON__;

function tip(text) {
  const safe = String(text).replace(/"/g, "&quot;");
  return `<span class="tip" data-tip="${safe}">?</span>`;
}

function openGlossary() {
  const det = document.getElementById("glossaryDetails");
  det.open = true;
  document.getElementById("glossaryCard").scrollIntoView({ behavior: "smooth", block: "start" });
}

function fmtPct(v, digits = 2, showSign = true) {
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  const pct = v * 100;
  const sign = showSign && pct > 0 ? "+" : "";
  return `${sign}${pct.toFixed(digits)}%`;
}

function fmtMoney(v, digits = 0, showSign = false) {
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  const sign = showSign && v > 0 ? "+" : "";
  return `${sign}NT$${Number(v).toLocaleString("zh-TW", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
}

function fmtNum(v, digits = 2) {
  if (v === null || v === undefined || Number.isNaN(v)) return "--";
  return Number(v).toLocaleString("zh-TW", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function clsSign(v) {
  if (v === null || v === undefined) return "";
  return v > 1e-8 ? "pos" : (v < -1e-8 ? "neg" : "");
}

function renderHeader() {
  const m = PAYLOAD.analytics.metrics;
  const isPriv = PAYLOAD.mode === "private";
  document.getElementById("pageTitle").textContent = isPriv
    ? "個人投資組合績效儀表板（私密完整版）"
    : "個人投資組合績效追蹤（公開去識別化版）";
  document.getElementById("pageSub").textContent =
    `收盤基準日：${m.as_of_date} ｜ 成立日：${m.inception_date}（共 ${m.trading_days} 交易日）｜ 匯率 USDTWD：${fmtNum(m.latest_fx, 3)}`;
  const badge = document.getElementById("modeBadge");
  badge.className = `badge ${isPriv ? "badge-private" : "badge-public"}`;
  badge.textContent = isPriv ? "🔒 本機私密版・含完整金額" : "🛡️ 公開去識別化版・無金額股數";
  if (isPriv) {
    document.getElementById("btnLive").style.display = "inline-flex";
  }
}

function renderLiveBanner(live, isPriv) {
  const banner = document.getElementById("liveBanner");
  if (!live) {
    banner.classList.remove("active");
    return;
  }
  banner.classList.add("active");
  document.getElementById("liveMeta").textContent =
    `即時報價更新時間：${live.updated_at} ｜ 即時 USDTWD：${fmtNum(live.live_fx_usd, 3)}`;

  const items = [];
  if (isPriv && live.live_total_nav_twd !== undefined) {
    items.push({ k: "即時總淨值", v: fmtMoney(live.live_total_nav_twd, 0), c: "" });
    items.push({ k: "即時當日損益", v: `${fmtMoney(live.live_day_pnl_twd, 0, true)} (${fmtPct(live.live_day_ret)})`, c: clsSign(live.live_day_ret) });
  } else {
    items.push({ k: "即時淨值指數", v: fmtNum(live.live_nav_index, 2), c: "" });
    items.push({ k: "即時當日獲利率", v: fmtPct(live.live_day_ret), c: clsSign(live.live_day_ret) });
  }
  items.push({ k: "即時 MTD 獲利率", v: fmtPct(live.live_mtd_ret), c: clsSign(live.live_mtd_ret) });
  items.push({ k: "即時 YTD 獲利率", v: fmtPct(live.live_ytd_ret), c: clsSign(live.live_ytd_ret) });
  items.push({ k: "即時成立以來 TWR", v: fmtPct(live.live_total_twr), c: clsSign(live.live_total_twr) });

  document.getElementById("liveMetrics").innerHTML = items.map(it =>
    `<div class="live-kv"><div class="k">${it.k}</div><div class="v ${it.c}">${it.v}</div></div>`
  ).join("");
}

function renderKPIs() {
  const m = PAYLOAD.analytics.metrics;
  const isPriv = PAYLOAD.mode === "private";
  const cards = [];

  if (isPriv) {
    const p = PAYLOAD.private_summary;
    cards.push({
      label: `總資產淨值（含現金）${tip("目前所有持股的台幣市值加上各幣別閒置現金餘額的總和。")}`,
      value: fmtMoney(p.total_nav_twd, 0),
      sub: `持股 ${fmtMoney(p.securities_mv_twd, 0)} ｜ 現金 ${fmtMoney(p.cash_mv_twd, 0)} (${fmtPct(m.latest_cash_weight, 1, false)})`,
      cls: "",
    });
    cards.push({
      label: `累積總損益 / 淨投入本金${tip("總資產淨值減去你從頭到尾淨投入的總本金，代表帳面上總共賺了多少錢。")}`,
      value: fmtMoney(p.total_pnl_twd, 0, true),
      sub: `本金 ${fmtMoney(p.cum_net_invested_twd, 0)} ｜ 報酬 ${fmtPct(p.total_pnl_pct)}`,
      cls: clsSign(p.total_pnl_twd),
    });
    cards.push({
      label: `當日收盤損益${tip("今天收盤相較前一個交易日收盤的賺賠金額，並拆分為『股價漲跌』與『美元匯率波動』兩部分。")}`,
      value: `${fmtMoney(p.today_pnl_twd, 0, true)} (${fmtPct(m.today_ret)})`,
      sub: `股價 ${fmtMoney(p.today_price_pnl_twd, 0, true)} ｜ 匯率 ${fmtMoney(p.today_fx_pnl_twd, 0, true)}`,
      cls: clsSign(m.today_ret),
    });
  } else {
    cards.push({
      label: `最新淨值指數（Base = 100）${tip("把你的投組想像成從 100 元起步的基金。指數 200 代表累積賺了 +100%，排除存領錢干擾，公平衡量策略績效。")}`,
      value: fmtNum(m.latest_nav, 2),
      sub: `成立以來累積 TWR：${fmtPct(m.total_twr)}`,
      cls: clsSign(m.total_twr),
    });
    cards.push({
      label: `當日收盤獲利率${tip("今日收盤相較前一交易日的漲跌幅，並拆出『股價貢獻』與『美元匯率貢獻』。")}`,
      value: fmtPct(m.today_ret),
      sub: `股價貢獻 ${fmtPct(m.today_price_contrib_pct)} ｜ 匯率貢獻 ${fmtPct(m.today_fx_contrib_pct)}`,
      cls: clsSign(m.today_ret),
    });
  }

  cards.push({
    label: `今年以來 YTD / 本月 MTD${tip("YTD = 今年 1 月 1 日以來的報酬率；MTD = 本月 1 日以來的報酬率。")}`,
    value: fmtPct(m.ytd_ret),
    sub: `本月 MTD：${fmtPct(m.mtd_ret)} ｜ 近 1 週：${fmtPct(m.w1_ret)}`,
    cls: clsSign(m.ytd_ret),
  });

  cards.push({
    label: isPriv
      ? `年化報酬（CAGR / XIRR）${tip("CAGR 是排除存領錢干擾的每年平均複利成長率；XIRR 則考量每筆進場時間點，最貼近真實口袋體感年化報酬。")}`
      : `年化報酬（TWR CAGR）${tip("CAGR（年化複合報酬率）：把成立以來累積報酬換算成『平均每年複利賺幾%』，方便跟定存或大盤比較。")}`,
    value: fmtPct(m.cagr),
    sub: isPriv
      ? `資金加權 XIRR：${fmtPct(PAYLOAD.private_summary.xirr)} ｜ 1Y：${fmtPct(m.y1_ret)}`
      : `近 1 年報酬：${fmtPct(m.y1_ret)} ｜ 現金水位：${fmtPct(m.latest_cash_weight, 1, false)}`,
    cls: clsSign(m.cagr),
  });

  cards.push({
    label: `最大回撤（MDD）${tip("從歷史最高點往下跌『最慘的一次跌幅』。用來衡量遇到股災時心臟承受的最大考驗，越接近 0% 越抗跌。")}`,
    value: fmtPct(m.max_dd, 2, false),
    sub: `發生於 ${m.max_dd_date} ｜ 目前：${fmtPct(m.curr_dd, 2, false)}（水下 ${m.underwater_days} 日）`,
    cls: "neg",
  });

  cards.push({
    label: `夏普值（Sharpe Ratio）${tip("衡量『報酬的 CP 值』：每承擔 1 單位波動風險，多賺多少超過定存的報酬。通常 > 1 不錯，> 2 非常優秀。")}`,
    value: fmtNum(m.sharpe, 2),
    sub: `Sortino：${fmtNum(m.sortino, 2)} ｜ Calmar：${fmtNum(m.calmar, 2)} ｜ 波動率：${fmtPct(m.ann_vol, 1, false)}`,
    cls: "",
  });

  document.getElementById("kpiGrid").innerHTML = cards.map(c => `
    <div class="kpi-card">
      <div class="kpi-label">${c.label}</div>
      <div class="kpi-value ${c.cls}">${c.value}</div>
      <div class="kpi-sub">${c.sub}</div>
    </div>
  `).join("");
}

function renderNavChart(rangeKey = "ALL") {
  const s = PAYLOAD.analytics.series;
  const dates = s.dates;
  const lastStr = dates[dates.length - 1];
  const [ly, lm, ld] = lastStr.split("-").map(Number);
  let startIdx = 0;

  if (rangeKey !== "ALL") {
    if (rangeKey === "YTD") {
      const prevYearEnd = `${ly - 1}-12-31`;
      let best = 0;
      for (let i = 0; i < dates.length; i++) {
        if (dates[i] <= prevYearEnd) best = i;
        else break;
      }
      startIdx = best;
    } else {
      const dt = new Date(Date.UTC(ly, lm - 1, ld));
      if (rangeKey === "1M") dt.setUTCMonth(dt.getUTCMonth() - 1);
      else if (rangeKey === "3M") dt.setUTCMonth(dt.getUTCMonth() - 3);
      else if (rangeKey === "1Y") dt.setUTCFullYear(dt.getUTCFullYear() - 1);
      const iso = dt.toISOString().slice(0, 10);
      const found = dates.findIndex(d => d >= iso);
      startIdx = found >= 0 ? found : 0;
    }
  }

  const subDates = dates.slice(startIdx);
  const subNav = s.nav.slice(startIdx);
  const navBase = subNav[0] || 100;
  const rebasedNav = subNav.map(v => (v / navBase) * 100);

  const traces = [{
    x: subDates,
    y: rebasedNav,
    type: "scatter",
    mode: "lines",
    name: "我的投資組合 (TWR)",
    line: { color: "#2563eb", width: 2.8 },
    hovertemplate: "%{x}<br>投組指數：%{y:.2f}<extra></extra>",
  }];

  const bmkCfg = PAYLOAD.benchmarks_config || [];
  bmkCfg.forEach(b => {
    if (!b.enabled) return;
    const raw = (s.benchmarks && s.benchmarks[b.benchmark_id]) || [];
    const subB = raw.slice(startIdx);
    const firstValid = subB.find(v => v !== null && v !== undefined && v > 0);
    if (!firstValid) return;
    const rebasedB = subB.map(v => (v !== null && v !== undefined ? (v / firstValid) * 100 : null));
    traces.push({
      x: subDates,
      y: rebasedB,
      type: "scatter",
      mode: "lines",
      name: b.name,
      line: { color: b.color || "#64748b", width: 1.7, dash: "dot" },
      hovertemplate: `%{x}<br>${b.name}：%{y:.2f}<extra></extra>`,
    });
  });

  Plotly.newPlot("chartNav", traces, {
    margin: { t: 14, r: 16, b: 36, l: 50 },
    hovermode: "x unified",
    legend: { orientation: "h", y: 1.08 },
    xaxis: { showgrid: false },
    yaxis: { title: "指數 (起點=100)", gridcolor: "#f1f5f9" },
    paper_bgcolor: "transparent",
    plot_bgcolor: "transparent",
  }, { responsive: true, displayModeBar: false });
}

function renderDrawdownAndAttr() {
  const s = PAYLOAD.analytics.series;
  Plotly.newPlot("chartDD", [{
    x: s.dates,
    y: s.drawdown.map(v => v * 100),
    type: "scatter",
    fill: "tozeroy",
    mode: "lines",
    name: "回撤 (%)",
    line: { color: "#16a34a", width: 1.6 },
    fillcolor: "rgba(22, 163, 74, 0.16)",
    hovertemplate: "%{x}<br>回撤：%{y:.2f}%<extra></extra>",
  }], {
    margin: { t: 10, r: 16, b: 34, l: 50 },
    yaxis: { title: "回撤 (%)", gridcolor: "#f1f5f9" },
    xaxis: { showgrid: false },
    paper_bgcolor: "transparent",
    plot_bgcolor: "transparent",
  }, { responsive: true, displayModeBar: false });

  Plotly.newPlot("chartAttr", [
    {
      x: s.dates,
      y: s.cum_price_attr.map(v => v * 100),
      type: "scatter",
      mode: "lines",
      name: "累計股價貢獻 (%)",
      line: { color: "#2563eb", width: 2.2 },
    },
    {
      x: s.dates,
      y: s.cum_fx_attr.map(v => v * 100),
      type: "scatter",
      mode: "lines",
      name: "累計匯率貢獻 (%)",
      line: { color: "#f59e0b", width: 2.0 },
    },
  ], {
    margin: { t: 10, r: 16, b: 34, l: 50 },
    hovermode: "x unified",
    legend: { orientation: "h", y: 1.12 },
    yaxis: { title: "累計貢獻 (%)", gridcolor: "#f1f5f9" },
    xaxis: { showgrid: false },
    paper_bgcolor: "transparent",
    plot_bgcolor: "transparent",
  }, { responsive: true, displayModeBar: false });
}

function renderAnnualChart() {
  const ann = PAYLOAD.analytics.annual || [];
  const years = ann.map(a => String(a.year));
  const traces = [{
    x: years,
    y: ann.map(a => a.return * 100),
    type: "bar",
    name: "我的投組",
    marker: { color: "#2563eb" },
    hovertemplate: "%{x}年 投組：%{y:+.2f}%<extra></extra>",
  }];

  (PAYLOAD.benchmarks_config || []).filter(b => b.enabled).slice(0, 3).forEach(b => {
    const vals = ann.map(a => {
      const v = a.benchmarks && a.benchmarks[b.benchmark_id];
      return v !== null && v !== undefined ? v * 100 : null;
    });
    if (vals.some(v => v !== null)) {
      traces.push({
        x: years,
        y: vals,
        type: "bar",
        name: b.benchmark_id,
        marker: { color: b.color || "#94a3b8" },
      });
    }
  });

  Plotly.newPlot("chartAnnual", traces, {
    barmode: "group",
    margin: { t: 12, r: 12, b: 34, l: 46 },
    legend: { orientation: "h", y: 1.12 },
    yaxis: { title: "年報酬 (%)", gridcolor: "#f1f5f9" },
    paper_bgcolor: "transparent",
    plot_bgcolor: "transparent",
  }, { responsive: true, displayModeBar: false });
}

function renderExposurePie(key = "asset_class") {
  const list = (PAYLOAD.exposures && PAYLOAD.exposures[key]) || [];
  Plotly.newPlot("chartPie", [{
    labels: list.map(i => i.label),
    values: list.map(i => +(i.weight * 100).toFixed(2)),
    type: "pie",
    hole: 0.48,
    textinfo: "label+percent",
    hovertemplate: "%{label}：%{value:.2f}%<extra></extra>",
  }], {
    margin: { t: 12, r: 12, b: 12, l: 12 },
    showlegend: false,
    paper_bgcolor: "transparent",
  }, { responsive: true, displayModeBar: false });
}

function renderHeatmap() {
  const hm = PAYLOAD.analytics.monthly_heatmap || {};
  const years = Object.keys(hm).sort().reverse();
  const months = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12];

  let html = "<table><thead><tr><th>年份</th>";
  months.forEach(m => { html += `<th style="text-align:center;">${m}月</th>`; });
  html += "<th>全年</th></tr></thead><tbody>";

  const annMap = {};
  (PAYLOAD.analytics.annual || []).forEach(a => { annMap[String(a.year)] = a.return; });

  years.forEach(y => {
    html += `<tr><td><strong>${y}</strong></td>`;
    months.forEach(m => {
      const v = hm[y] ? hm[y][String(m)] : undefined;
      if (v === undefined || v === null) {
        html += `<td class="hm-cell" style="color:#cbd5e1;">-</td>`;
      } else {
        const pct = v * 100;
        const alpha = Math.min(0.45, Math.abs(pct) / 18 + 0.06);
        const bg = pct >= 0 ? `rgba(220, 38, 38, ${alpha})` : `rgba(22, 163, 74, ${alpha})`;
        const color = pct >= 0 ? "#991b1b" : "#14532d";
        html += `<td class="hm-cell" style="background:${bg};color:${color};">${pct >= 0 ? "+" : ""}${pct.toFixed(1)}%</td>`;
      }
    });
    const yr = annMap[y];
    html += `<td class="${clsSign(yr)}"><strong>${fmtPct(yr)}</strong></td></tr>`;
  });
  html += "</tbody></table>";
  document.getElementById("heatmapWrap").innerHTML = html;
}

function renderBenchmarkTable() {
  const stats = PAYLOAD.analytics.benchmark_stats || [];
  if (!stats.length) {
    document.getElementById("bmkTableWrap").innerHTML =
      `<p style="color:#64748b;font-size:13px;">尚無基準行情資料（執行 03_本機每日更新與同步.bat 或 GitHub Actions 後將自動補齊）。</p>`;
    return;
  }
  let html = `<table><thead><tr>
    <th>基準名稱${tip("用來當對照組的大盤指數或 ETF（均已換算台幣並含息還原，方便公平對比）。")}</th>
    <th>MTD${tip("本月以來報酬率（從上個月最後一個交易日收盤至今）。")}</th>
    <th>YTD${tip("今年以來報酬率（從去年最後一個交易日收盤至今）。")}</th>
    <th>成立以來總報酬${tip("從你的投資組合成立日當天起算，如果把錢拿去買這個基準，到今天累積的總報酬率。")}</th>
    <th>CAGR${tip("年化複合報酬率：把成立以來的總報酬換算成『平均每年複利賺幾%』。")}</th>
    <th>最大回撤${tip("同期間這個基準從歷史高點往下跌『最慘的一次跌幅』，數字越接近 0% 越抗跌。")}</th>
    <th>投組超額報酬${tip("你的投組累積總報酬『減掉』該基準的總報酬。正數（紅字）代表你打敗大盤！")}</th>
    <th>Beta${tip("敏感度係數：Beta=1 代表跟該基準同步漲跌；>1 代表波動比它大（大盤漲跌1%你動超過1%）；<1 代表較抗跌。")}</th>
    <th>年化 Alpha${tip("扣除大盤漲跌與你承擔的 Beta 風險後，你靠選股與配置『額外多賺』的年化能力。正數代表有真實超額實力！")}</th>
    <th>相關係數${tip("介於 -1 到 +1：越接近 1 代表你的投組跟它越容易同漲同跌；越低代表分散風險效果越好。")}</th>
  </tr></thead><tbody>`;
  stats.forEach(b => {
    html += `<tr>
      <td><span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:${b.color};margin-right:6px;"></span><strong>${b.name}</strong></td>
      <td class="${clsSign(b.mtd)}">${fmtPct(b.mtd)}</td>
      <td class="${clsSign(b.ytd)}">${fmtPct(b.ytd)}</td>
      <td class="${clsSign(b.total_return)}">${fmtPct(b.total_return)}</td>
      <td class="${clsSign(b.cagr)}">${fmtPct(b.cagr)}</td>
      <td class="neg">${fmtPct(b.max_dd, 2, false)}</td>
      <td class="${clsSign(b.excess_total)}"><strong>${fmtPct(b.excess_total)}</strong></td>
      <td>${fmtNum(b.beta, 2)}</td>
      <td class="${clsSign(b.alpha)}">${fmtPct(b.alpha)}</td>
      <td>${fmtNum(b.corr, 2)}</td>
    </tr>`;
  });
  html += "</tbody></table>";
  document.getElementById("bmkTableWrap").innerHTML = html;
}

function renderHoldingsAndCash() {
  const isPriv = PAYLOAD.mode === "private";
  if (isPriv) {
    document.getElementById("holdingsTitle").textContent = "持股明細與目標權重再平衡試算（本機私密）";
    document.getElementById("holdingsDesc").textContent = "含真實股數、平均成本、未實現損益與再平衡建議投入／減碼金額";
    const rows = PAYLOAD.holdings || [];
    let html = `<table><thead><tr>
      <th>標的</th><th>分類</th><th>幣別</th><th>股數</th><th>最新價</th>
      <th>市值(TWD)</th>
      <th>未實現損益${tip("目前市值減去買進成本（還沒賣出前的帳面賺賠）。")}</th>
      <th>實際權重</th><th>目標權重</th>
      <th>再平衡建議${tip("正數代表目前比例低於目標，下次定期定額可優先買進；負數代表漲超過目標比例。")}</th>
    </tr></thead><tbody>`;
    rows.forEach(h => {
      html += `<tr>
        <td><strong>${h.symbol}</strong> <span style="color:#64748b;font-size:12px;">${h.name}</span></td>
        <td><span class="pill">${h.asset_class}</span></td>
        <td>${h.currency}</td>
        <td>${fmtNum(h.shares, 2)}</td>
        <td>${fmtNum(h.price, 2)}</td>
        <td><strong>${fmtMoney(h.mv_twd, 0)}</strong></td>
        <td class="${clsSign(h.unrealized_pnl_twd)}">${fmtMoney(h.unrealized_pnl_twd, 0, true)} (${fmtPct(h.unrealized_pct)})</td>
        <td>${fmtPct(h.weight, 1, false)}</td>
        <td>${fmtPct(h.target_weight, 1, false)}</td>
        <td class="${clsSign(h.rebalance_twd)}">${fmtMoney(h.rebalance_twd, 0, true)}</td>
      </tr>`;
    });
    html += "</tbody></table>";
    document.getElementById("holdingsTableWrap").innerHTML = html;

    document.getElementById("cashCard").style.display = "block";
    const cashRows = PAYLOAD.cash || [];
    let cHtml = `<table><thead><tr><th>幣別</th><th>原幣餘額</th><th>估值匯率</th><th>折合台幣(TWD)</th><th>佔總淨值權重</th></tr></thead><tbody>`;
    cashRows.forEach(c => {
      cHtml += `<tr>
        <td><strong>${c.currency}</strong></td>
        <td>${fmtNum(c.balance, 2)}</td>
        <td>${fmtNum(c.fx, 3)}</td>
        <td><strong>${fmtMoney(c.mv_twd, 0)}</strong></td>
        <td>${fmtPct(c.weight, 2, false)}</td>
      </tr>`;
    });
    cHtml += "</tbody></table>";
    document.getElementById("cashTableWrap").innerHTML = cHtml;
  } else {
    document.getElementById("holdingsTitle").textContent = "投資組合配置權重（去識別化）";
    document.getElementById("holdingsDesc").textContent = "僅揭露標的分類與配置百分比，不含任何真實金額、股數或成本";
    const rows = PAYLOAD.weights_table || [];
    let html = `<table><thead><tr><th>標的</th><th>名稱</th><th>地區</th><th>資產類別</th><th>幣別</th><th>配置權重</th></tr></thead><tbody>`;
    rows.forEach(h => {
      html += `<tr>
        <td><strong>${h.symbol}</strong></td>
        <td style="text-align:left;">${h.name}</td>
        <td>${h.region}</td>
        <td><span class="pill">${h.asset_class}</span></td>
        <td>${h.currency}</td>
        <td><strong>${fmtPct(h.weight, 2, false)}</strong></td>
      </tr>`;
    });
    html += "</tbody></table>";
    document.getElementById("holdingsTableWrap").innerHTML = html;
  }
}

async function refreshLiveQuotes() {
  const btn = document.getElementById("btnLive");
  btn.disabled = true;
  btn.textContent = "⏳ 抓取即時報價中...";
  try {
    const resp = await fetch("/api/live-quotes");
    if (!resp.ok) throw new Error("無法連線至本機即時伺服器");
    const data = await resp.json();
    if (!data.ok) throw new Error(data.error || "抓價失敗");
    renderLiveBanner(data.live, true);
  } catch (err) {
    alert("請透過「04_開啟本機即時儀表板.bat」開啟網頁，即可使用秒級即時刷新功能。\n錯誤：" + err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "⚡ 即時刷新市價";
  }
}

document.querySelectorAll("#rangeGroup .range-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#rangeGroup .range-btn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    renderNavChart(btn.dataset.range);
  });
});

document.querySelectorAll("#expGroup .range-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#expGroup .range-btn").forEach(b => b.classList.remove("active"));
    btn.classList.add("active");
    renderExposurePie(btn.dataset.exp);
  });
});

renderHeader();
renderKPIs();
renderLiveBanner(PAYLOAD.live_snapshot, PAYLOAD.mode === "private");
renderNavChart("ALL");
renderDrawdownAndAttr();
renderAnnualChart();
renderExposurePie("asset_class");
renderHeatmap();
renderBenchmarkTable();
renderHoldingsAndCash();
</script>
</body>
</html>
"""


def render_dashboard_html(payload: Dict[str, Any], output_path: str | Path) -> str:
    """將 payload 注入 HTML 範本並寫入指定路徑，回傳完整 HTML 字串。"""
    title = (
        "個人投資組合績效儀表板（私密完整版）"
        if payload.get("mode") == "private"
        else "個人投資組合績效追蹤（公開去識別化版）"
    )
    json_str = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = HTML_TEMPLATE.replace("__PAGE_TITLE__", title).replace("__PAYLOAD_JSON__", json_str)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return html
