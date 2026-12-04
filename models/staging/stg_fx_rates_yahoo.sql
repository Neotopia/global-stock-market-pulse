-- Daily EUR cross rates from Yahoo (EURXXX=X tickers in prices_daily_raw):
-- one row per currency and date, rate = units of `currency` per 1 EUR (close).
-- Fallback and cross-check for the ECB reference rates (stg_fx_rates).
select
    substr(ticker, 4, 3)::text  as currency,
    ticker::text                as fx_ticker,
    date::date                  as rate_date,
    close::numeric              as rate
from {{ source('pea_raw', 'prices_daily_raw') }}
where ticker like 'EUR___=X'   -- FX_TICKERS in ingest/yahoo_prices.py
  and close > 0
