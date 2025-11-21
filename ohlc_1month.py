import yfinance as yf
import pandas as pd
import json
import os
from datetime import time
import pytz

def get_5min_candles(symbol: str, period: str = "1mo"):
    """
    Fetches 5-minute candle data for the given stock symbol for the specified period.
    - Converts timestamps to Asia/Kolkata (IST)
    - Ensures first market timestamp is 09:15 IST and filters to market hours (09:15-15:30)
    - Robustly finds OHLCV columns even if yfinance returns MultiIndex
    - Saves the result to a JSON file
    Output datetime format: dd-MMM-yyyy HH:MM (e.g., 01-Oct-2025 09:15)
    """
    print(f"📊 Fetching 5m data for {symbol} (period={period})...")

    try:
        df = yf.download(
            tickers=symbol,
            interval="5m",
            period=period,
            progress=False,
            auto_adjust=False   # keep raw OHLC so detection is easier; change if you prefer adjusted
        )

        if df.empty:
            print("⚠️ No data returned by yfinance.")
            result = {
                "symbol": symbol,
                "interval": "5m",
                "period": period,
                "total_records": 0,
                "data": []
            }
        else:
            # If multiindex columns, flatten them to simple strings
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = [' '.join([str(c) for c in col if c and str(c) != '']) .strip() for col in df.columns]

            # Ensure index is a DatetimeIndex
            if not isinstance(df.index, pd.DatetimeIndex):
                df.index = pd.to_datetime(df.index)

            # Convert/localize timezone -> Asia/Kolkata (IST)
            try:
                if df.index.tz is None:
                    # assume UTC if tz-naive
                    df.index = df.index.tz_localize("UTC").tz_convert("Asia/Kolkata")
                else:
                    df.index = df.index.tz_convert("Asia/Kolkata")
            except Exception:
                # fallback: convert naive as if UTC then to IST
                df.index = pd.to_datetime(df.index).tz_localize("UTC").tz_convert("Asia/Kolkata")

            # Reset index so datetime becomes a column
            df = df.reset_index()
            # standardize datetime column name
            datetime_col = df.columns[0]

            # Build a robust mapping for OHLCV column names
            col_map = {}
            cols = [str(c) for c in df.columns]
            for c in cols:
                lc = c.lower()
                if 'open' in lc and 'open' not in col_map:
                    col_map['open'] = c
                elif ('high' in lc) and 'high' not in col_map:
                    col_map['high'] = c
                elif ('low' in lc) and 'low' not in col_map:
                    col_map['low'] = c
                elif ('close' in lc) and 'close' not in col_map:
                    col_map['close'] = c
                elif ('volume' in lc) and 'volume' not in col_map:
                    col_map['volume'] = c

            # Confirm required columns exist
            required = ['open','high','low','close']
            for r in required:
                if r not in col_map:
                    raise ValueError(f"Required column for '{r}' not found in yfinance result. Columns: {cols}")

            # Prepare data list, filter market hours 09:15-15:30 IST and skip rows with missing OHLC
            market_start = time(9,15)
            market_end   = time(15,30)
            rows = []
            for _, row in df.iterrows():
                dt = pd.to_datetime(row[datetime_col])
                dt_time = dt.time()
                # include only market hours
                if not (market_start <= dt_time <= market_end):
                    continue

                # read OHLCV safely
                o = row.get(col_map['open'], None)
                h = row.get(col_map['high'], None)
                l = row.get(col_map['low'], None)
                c = row.get(col_map['close'], None)
                v = row.get(col_map['volume'], 0)

                # skip if OHLC are missing/NaN
                if pd.isna(o) or pd.isna(h) or pd.isna(l) or pd.isna(c):
                    continue

                # format datetime as requested
                dt_str = dt.strftime("%d-%b-%Y %H:%M")

                rows.append({
                    "datetime": dt_str,
                    "open": round(float(o), 2),
                    "high": round(float(h), 2),
                    "low": round(float(l), 2),
                    "close": round(float(c), 2),
                    "volume": int(v) if not pd.isna(v) else 0
                })

            result = {
                "symbol": symbol,
                "interval": "5m",
                "period": period,
                "total_records": len(rows),
                "data": rows
            }

        # Save file into a data/ directory
        out_dir = os.path.join(os.getcwd(), "data")
        os.makedirs(out_dir, exist_ok=True)
        file_name = f"{symbol.replace('.', '_')}_5m_{period}.json"
        file_path = os.path.join(out_dir, file_name)
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=4)

        print(f"✅ Saved {len(result['data'])} rows to {file_path}")
        return result

    except Exception as e:
        print(f"❌ Error fetching data: {e}")
        # save error info
        err_res = {
            "symbol": symbol,
            "interval": "5m",
            "period": period,
            "total_records": 0,
            "data": [],
            "error": str(e)
        }
        out_dir = os.path.join(os.getcwd(), "data")
        os.makedirs(out_dir, exist_ok=True)
        file_path = os.path.join(out_dir, f"{symbol.replace('.', '_')}_5m_{period}_error.json")
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(err_res, f, indent=4)
        return err_res


# Example usage
if __name__ == "__main__":
    res = get_5min_candles("NETWEB.NS", "2mo")
    print(res["data"][:3])
