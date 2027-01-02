---
section: s07_prices
ord: 70
title: Prices and valuation
---
**stock_prices** (stock_code, trade_date), 1990-01-03 to today, one row per ticker per trading day: open/high/low/close_price (KRW, integer), volume, market_cap (KRW), shares_out, and KRX-published per, pbr, eps, bps, dps, div_yield.
- `close_price` is the **adjusted** close (splits and bonus issues back-adjusted). Use it for charts and returns.
- Since 2026-09-14 (KRX after-market until 20:00) open/high/low/close_price are replaced by KRX regular-session values (adjusted basis kept). The latest trading day is provisional until the next night (no KRX data yet; close may be an after-market trade).
- `close_price` is re-based over the **whole history** of a stock when a split, bonus issue or reverse split moves its adjustment basis: the night job detects the break (adjusted close jumps while `close_raw` does not) and re-fetches that stock's full history, so the series is continuous from the next night (since 2026-11-18). A few breaks are in the source itself (re-listing after a spin-off halt, e.g. 002380 2020-01-21) and stay. Use `close_raw` for the official close of the day.
- `close_raw` is the **unadjusted** close of the day and `list_shares` the listed common shares of the day (treasury included), both from KRX daily trade data, 2010 onward. `krx_mktcap` is KRX's own market cap (close_raw x list_shares).
- `shares_out` is the **float** share count of the day: list_shares x the float ratio (float shares / common shares) of the latest report on or before that day, so splits and reverse splits inside a quarter scale the treasury part too. `market_cap` = close_raw x shares_out. It changes on the day a share change is reflected by KRX (bonus issues: when the new shares are listed, usually 2-3 weeks after the ex-rights date, as in KRX's own figure).
- Where no report share count exists yet (share counts from reports before 2015 are not loaded yet), market_cap / shares_out use close_price x the latest reported float shares and are approximate; before 2010 (no KRX daily data) they stay approximate.
Map tickers to financials via `corporations` (stock_code <-> corp_code). Prices use stock_code; financials use corp_code.

**valuation_daily** (materialized view, active companies only): per, pbr, psr, pcr, ev, ev_ebitda, ev_ebit, eps, bps, dps, dividend_yield per (stock_code, trade_date), computed from market_cap and the most recent annual (`FY`) row of `std_financials_v3` with `period_end <= trade_date`.
Caveats:
- It uses **annual** values, not TTM.
- It is **not point-in-time**: the annual report is used from its period end, but it is only disclosed about 2-3 months later. Do not use it for backtests; build your own from `std_financials_calendar` plus `filings.filed_at`.
- A ratio is NULL when its denominator is <= 0 (loss-making, negative equity).
- dps and dividend_yield are derived from cash-flow dividends paid (dividend_yield = dividends / market_cap), so they are approximations.
- It is refreshed by tj_finance; check `max(trade_date)` before relying on it.
