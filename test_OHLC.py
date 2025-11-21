import yfinance as yf
import pandas as pd
import json
import os

def get_5min_candles(symbol: str, start_date: str, end_date: str):
    """
    Fetches 5-minute candle data for the given stock symbol and date range.
    Saves the data as a JSON file in the current directory.
    """
    print(f"Fetching 5-minute data for {symbol} from {start_date} to {end_date}...")

    try:
        # Download data
        df = yf.download(
            tickers=symbol,
            interval="5m",
            start=start_date,
            end=end_date,
            progress=False,
            auto_adjust=True
        )

        if df.empty:
            print("⚠️ No data found for the given date range or symbol.")
            result = {"symbol": symbol, "interval": "5m", "start_date": start_date, "end_date": end_date, "total_records": 0, "data": []}
        else:
            # Reset index to access Datetime column
            df.reset_index(inplace=True)
            
            # Debug: Print column names to see what we have
            print(f"Available columns: {df.columns.tolist()}")

            # Convert dataframe to desired JSON structure
            data = []
            
            # Get the datetime column name - handle different cases
            dt_col = None
            col_list = df.columns.tolist()
            
            # Check which datetime column exists
            if 'Datetime' in col_list:
                dt_col = 'Datetime'
            elif 'Date' in col_list:
                dt_col = 'Date'
            else:
                # Find any column with datetime-like name
                for col in ['Datetime', 'Date', 'Time']:
                    if col in col_list:
                        dt_col = col
                        break
            
            for idx, row in df.iterrows():
                # Get datetime value
                if dt_col:
                    dt = row[dt_col]
                else:
                    # Fallback to index
                    dt = df.index[idx] if idx < len(df.index) else None
                
                # Convert to string format safely
                dt_str = None
                if dt is not None and pd.notna(dt):
                    if hasattr(dt, 'strftime'):
                        try:
                            dt_str = dt.strftime("%Y-%m-%d %H:%M:%S")
                        except:
                            dt_str = str(dt)
                    else:
                        dt_str = str(dt)

                data.append({
                    "datetime": dt_str,
                    "open": round(float(row["Open"]), 2),
                    "high": round(float(row["High"]), 2),
                    "low": round(float(row["Low"]), 2),
                    "close": round(float(row["Close"]), 2),
                    "volume": int(row["Volume"])
                })

            result = {
                "symbol": symbol,
                "interval": "5m",
                "start_date": start_date,
                "end_date": end_date,
                "total_records": len(data),
                "data": data
            }

        # Define output file name
        file_name = f"{symbol.replace('.', '_')}_5m_data.json"

        # Save JSON to file
        with open(file_name, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=4)

        print(f"✅ Data saved successfully as: {os.path.abspath(file_name)}")
        if result.get("total_records", 0) > 0:
            print(f"✅ Total records saved: {result['total_records']}")

        return result
    
    except Exception as e:
        print(f"❌ Error fetching data: {e}")
        result = {"symbol": symbol, "interval": "5m", "start_date": start_date, "end_date": end_date, "total_records": 0, "data": [], "error": str(e)}
        
        # Still save the error result
        file_name = f"{symbol.replace('.', '_')}_5m_data.json"
        with open(file_name, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=4)
        
        return result


# Example usage
if __name__ == "__main__":
    symbol = "NETWEB.NS"      # Example NSE symbol (more liquid stock)
    start_date = "2025-10-20"    # Use past dates when market was open
    end_date = "2025-10-25"      # Single day for 5-minute data

    result = get_5min_candles(symbol, start_date, end_date)
    
    print("\n" + "="*60)
    print("Note: Use recent past dates for intraday data.")
    print("yfinance intraday data is typically available for the last 60 days.")
    print("="*60)
