import os
import asyncio
import requests
import pandas as pd
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo
from dotenv import load_dotenv
from alpaca.data.live import StockDataStream
from alpaca.data.enums import DataFeed

# 1. Load API keys from .env
load_dotenv()

API_KEY = os.getenv("APCA_API_KEY_ID")
SECRET_KEY = os.getenv("APCA_API_SECRET_KEY")

if not API_KEY or not SECRET_KEY:
    raise ValueError("Missing APCA_API_KEY_ID or APCA_API_SECRET_KEY in .env file.")

TICKER = "SPY"
HISTORICAL_BAR_LIMIT = 500  # 500 bars provides accurate EMA initialization

HEADERS = {
    "accept": "application/json",
    "APCA-API-KEY-ID": API_KEY,
    "APCA-API-SECRET-KEY": SECRET_KEY
}

df_bars = pd.DataFrame()
df_lock = asyncio.Lock()


def get_session_label(dt_et: pd.Timestamp) -> str:
    """Identifies which 24/5 session a timestamp belongs to."""
    t = dt_et.time()
    if time(4, 0) <= t < time(9, 30):
        return "PRE-MARKET (SIP)"
    elif time(9, 30) <= t < time(16, 0):
        return "REGULAR (SIP)"
    elif time(16, 0) <= t < time(20, 0):
        return "AFTER-HOURS (SIP)"
    else:
        return "OVERNIGHT (BOATS)"


def is_24_5_session(dt_et: pd.Timestamp) -> bool:
    """Returns True if Eastern Time timestamp falls within Alpaca's 24/5 session (Sun 20:00 - Fri 20:00 ET)."""
    dow = dt_et.day_of_week  # Monday=0 ... Saturday=5, Sunday=6
    t = dt_et.time()

    if dow == 5:  # Saturday: closed all day
        return False
    if dow == 6:  # Sunday: opens at 20:00 ET
        return t >= time(20, 0)
    if dow == 4:  # Friday: closes at 20:00 ET
        return t < time(20, 0)
    return True   # Monday–Thursday: open 24 hours


def _fetch_single_feed(symbol: str, feed: str, start_dt: str, limit: int) -> pd.DataFrame:
    """Helper to pull historical 1-Hour bars for a specific feed ('sip' or 'boats')."""
    endpoint = "https://" + "data.alpaca.markets/v2/stocks/bars"
    params = {
        "symbols": symbol,
        "timeframe": "1Hour",
        "start": start_dt,
        "limit": limit,
        "adjustment": "split",
        "feed": feed,
        "sort": "desc"
    }

    response = requests.get(endpoint, headers=HEADERS, params=params)
    if response.status_code == 403:
        print(f"[Warning] 403 Forbidden for feed='{feed}'. Check your Alpaca data subscription.")
        return pd.DataFrame()
    response.raise_for_status()

    if not response.text.strip():
        return pd.DataFrame()

    raw_bars = response.json().get("bars", {}).get(symbol, [])
    if not raw_bars:
        return pd.DataFrame()

    data = []
    timestamps = []
    for b in raw_bars:
        data.append({
            "open": float(b["o"]),
            "high": float(b["h"]),
            "low": float(b["l"]),
            "close": float(b["c"]),
            "volume": float(b["v"]),
            "feed": feed.upper()
        })
        timestamps.append(pd.to_datetime(b["t"]))

    df = pd.DataFrame(data, index=timestamps)
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    df.index = df.index.tz_convert("America/New_York")
    return df


def fetch_24_5_historical_bars(symbol: str, limit: int = HISTORICAL_BAR_LIMIT) -> pd.DataFrame:
    """Fetches SIP (04:00-19:59 ET) and BOATS (20:00-03:59 ET), stitches them chronologically, and trims to limit."""
    # Look back 35 calendar days (~25 trading days * 24 hours = ~600 bars)
    start_dt = (datetime.now(ZoneInfo("America/New_York")) - timedelta(days=35)).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Fetch 500 bars from each feed so we have plenty to stitch together
    df_sip = _fetch_single_feed(symbol, "sip", start_dt, limit=500)
    df_boats = _fetch_single_feed(symbol, "boats", start_dt, limit=500)

    # Strictly partition hours so SIP owns 04:00-19:59 ET and BOATS owns 20:00-03:59 ET
    if not df_sip.empty:
        df_sip = df_sip.between_time("04:00", "19:59")

    if not df_boats.empty:
        # between_time wraps across midnight when start_time > end_time
        df_boats = df_boats.between_time("20:00", "03:59")

    # Concatenate SIP + BOATS into one continuous timeline
    df_combined = pd.concat([df_sip, df_boats])

    if not df_combined.empty:
        # Remove any duplicate timestamps (preferring SIP if an overlap occurs)
        df_combined = df_combined[~df_combined.index.duplicated(keep="first")]

        # Enforce Sunday 20:00 ET -> Friday 20:00 ET window
        mask = [is_24_5_session(ts) for ts in df_combined.index]
        df_combined = df_combined[mask]

        # Sort chronologically ascending and keep the most recent `limit` bars
        df_combined = df_combined.sort_index().iloc[-limit:]

    return df_combined


def calculate_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Calculates Wilder's RSI (14) and MACD (12, 26, 9) across the continuous 24/5 series."""
    if df.empty:
        return df

    df = df.copy()
    for col in ['open', 'high', 'low', 'close', 'volume']:
        df[col] = pd.to_numeric(df[col], errors='coerce')

    for col in ['RSI', 'MACD', 'MACD_Signal', 'MACD_Hist']:
        df[col] = float('nan')

    if len(df) < 26:
        return df

    # --- Wilder's RSI (14) ---
    delta = df['close'].diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)

    avg_gain = gain.ewm(alpha=1/14, min_periods=1, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1/14, min_periods=1, adjust=False).mean()

    rs = avg_gain / avg_loss.replace(0, 1e-10)
    df['RSI'] = 100.0 - (100.0 / (1.0 + rs))

    # --- MACD (12, 26, 9) ---
    ema_12 = df['close'].ewm(span=12, adjust=False).mean()
    ema_26 = df['close'].ewm(span=26, adjust=False).mean()

    df['MACD'] = ema_12 - ema_26
    df['MACD_Signal'] = df['MACD'].ewm(span=9, adjust=False).mean()
    df['MACD_Hist'] = df['MACD'] - df['MACD_Signal']

    return df


def display_recent_bars(df: pd.DataFrame, count: int = 12):
    """Outputs the display table showing seamless SIP -> BOATS -> SIP transitions."""
    print(f"\n================ [ Last {count} {TICKER} Continuous 24/5 1-Hour Bars ] ================")
    if df.empty:
        print("No historical bars available.")
        return

    subset = df.tail(count)
    for timestamp, row in subset.iterrows():
        session = get_session_label(timestamp)
        rsi_str = f"{row['RSI']:.2f}" if pd.notna(row.get('RSI')) else "Calculating..."
        macd_str = (
            f"Line={row['MACD']:.4f} | Signal={row['MACD_Signal']:.4f} | Hist={row['MACD_Hist']:.4f}"
            if pd.notna(row.get('MACD'))
            else "Calculating..."
        )
        print(f"Time    : {timestamp}  [{session}]")
        print(f"OHLC    : O={row['open']:.2f} | H={row['high']:.2f} | L={row['low']:.2f} | C={row['close']:.2f} | Vol={int(row['volume'])}")
        print(f"RSI(14) : {rsi_str}")
        print(f"MACD    : {macd_str}")
        print("-" * 80)


async def handle_live_bar(bar, source_feed: str):
    """Aggregates incoming 1-minute WebSocket ticks from either SIP or BOATS into the active 1-Hour bar."""
    global df_bars

    bar_time = pd.to_datetime(bar.timestamp)
    if bar_time.tz is None:
        bar_time = bar_time.tz_localize("UTC")
    bar_time_et = bar_time.tz_convert("America/New_York")

    if not is_24_5_session(bar_time_et):
        return

    # Enforce strict feed ownership by hour so SIP and BOATS never collide
    t = bar_time_et.time()
    is_sip_hours = time(4, 0) <= t < time(20, 0)
    if source_feed == "SIP" and not is_sip_hours:
        return
    if source_feed == "BOATS" and is_sip_hours:
        return

    hour_bucket = bar_time_et.replace(minute=0, second=0, microsecond=0)

    async with df_lock:
        if hour_bucket in df_bars.index:
            df_bars.loc[hour_bucket, "high"] = max(df_bars.loc[hour_bucket, "high"], float(bar.high))
            df_bars.loc[hour_bucket, "low"] = min(df_bars.loc[hour_bucket, "low"], float(bar.low))
            df_bars.loc[hour_bucket, "close"] = float(bar.close)
            df_bars.loc[hour_bucket, "volume"] += float(bar.volume)
            df_bars.loc[hour_bucket, "feed"] = source_feed
        else:
            new_row = pd.DataFrame([{
                "open": float(bar.open),
                "high": float(bar.high),
                "low": float(bar.low),
                "close": float(bar.close),
                "volume": float(bar.volume),
                "feed": source_feed
            }], index=[hour_bucket])
            df_bars = pd.concat([df_bars, new_row])

        df_bars = df_bars.sort_index()
        if len(df_bars) > HISTORICAL_BAR_LIMIT:
            df_bars = df_bars.iloc[-HISTORICAL_BAR_LIMIT:]

        df_bars = calculate_indicators(df_bars)
        latest = df_bars.iloc[-1]

    session = get_session_label(hour_bucket)
    rsi_str = f"{latest['RSI']:.2f}" if pd.notna(latest.get('RSI')) else "Calculating..."
    macd_str = (
        f"Line={latest['MACD']:.4f} | Signal={latest['MACD_Signal']:.4f} | Hist={latest['MACD_Hist']:.4f}"
        if pd.notna(latest.get('MACD'))
        else "Calculating..."
    )

    print(f"\n================ [ LIVE 1-Hour Update: {bar.symbol} | {session} (Tick: {bar_time_et.strftime('%H:%M')}) ] ================")
    print(f"Hour    : {hour_bucket}")
    print(f"OHLC    : O={latest['open']:.2f} | H={latest['high']:.2f} | L={latest['low']:.2f} | C={latest['close']:.2f} | Vol={int(latest['volume'])}")
    print(f"RSI(14) : {rsi_str}")
    print(f"MACD    : {macd_str}")
    print("=" * 85)


async def sip_callback(bar):
    await handle_live_bar(bar, "SIP")


async def boats_callback(bar):
    await handle_live_bar(bar, "BOATS")


async def start_streams():
    """Runs both SIP (04:00-20:00 ET) and BOATS (20:00-04:00 ET) streams concurrently."""
    sip_stream = StockDataStream(api_key=API_KEY, secret_key=SECRET_KEY, feed=DataFeed.SIP)
    sip_stream.subscribe_bars(sip_callback, TICKER)

    boats_stream = StockDataStream(api_key=API_KEY, secret_key=SECRET_KEY, feed=DataFeed.BOATS)
    boats_stream.subscribe_bars(boats_callback, TICKER)
    print(f"\nListening to SIP (04:00–20:00 ET) + BOATS (20:00–04:00 ET) streams for {TICKER}... Press Ctrl+C to exit.\n")
    await asyncio.gather(
    sip_stream._run_forever(),
    boats_stream._run_forever()
    )

def main():
    global df_bars
    print(f"Fetching & stitching {HISTORICAL_BAR_LIMIT} continuous 24/5 1-Hour bars (SIP -> BOATS -> SIP) for {TICKER}...")
    df_bars = fetch_24_5_historical_bars(TICKER, limit=HISTORICAL_BAR_LIMIT)
    df_bars = calculate_indicators(df_bars)
    # Display last 12 bars to verify seamless transition across Market -> After-Hours -> Overnight -> Pre-Market
    display_recent_bars(df_bars, count=12)
    try:
        asyncio.run(start_streams())
    except KeyboardInterrupt:
        print("\n[System] 24/5 Streams stopped.")



if __name__ == "__main__":
    main()
