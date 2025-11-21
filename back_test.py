import math
import os
import json
from datetime import datetime, time
import yfinance as yf
import pandas as pd
import requests
import pytz
import time as tmod

def epoch_to_ist(epoch_seconds):
    tz = pytz.timezone('Asia/Kolkata')
    return datetime.fromtimestamp(int(epoch_seconds), tz)

def _post_with_retry(url, headers, payload, attempts=3, delay=0.5):
    last = None
    for _ in range(attempts):
        try:
            r = requests.post(url, headers=headers, json=payload)
            if r.status_code >= 500:
                last = r
                tmod.sleep(delay)
                continue
            return r
        except Exception:
            tmod.sleep(delay)
    return last

TOKEN_FILE = "dhan_token.json"

def _load_access_token():
    try:
        if os.path.exists(TOKEN_FILE):
            with open(TOKEN_FILE, "r") as f:
                d = json.load(f)
                return d.get("access_token")
    except Exception:
        return None
    return None

STOCKS = []
try:
    with open(os.path.join('data', 'equity_stocks.json'), 'r') as f:
        STOCKS = json.load(f)
except Exception:
    STOCKS = []

def _market_holidays():
    raw = os.getenv("MARKET_HOLIDAYS", "")
    hols = set()
    for part in raw.split(","):
        s = part.strip()
        if not s:
            continue
        try:
            hols.add(datetime.strptime(s, "%Y-%m-%d").date())
        except Exception:
            continue
    return hols

def _security_id_for(symbol):
    try:
        sym = (symbol or "").split('.')[0].upper()
        if sym.isdigit():
            return sym
        for s in STOCKS:
            if (s.get('SYMBOL') or '').upper() == sym:
                return s.get('SECURITY_ID')
    except Exception:
        pass
    return None

def _fetch_dhan_historical(symbol, from_date, to_date, token):
    sid = _security_id_for(symbol)
    if not sid or not token:
        return {"error": "Unauthorized or missing token/securityId"}
    url = "https://api.dhan.co/v2/charts/historical"
    payload = {
        "securityId": sid,
        "exchangeSegment": "NSE_EQ",
        "instrument": "EQUITY",
        "expiryCode": 0,
        "oi": False,
        "fromDate": from_date,
        "toDate": to_date
    }
    headers = {"Content-Type": "application/json", "access-token": token}
    r = _post_with_retry(url, headers, payload)
    if not r or r.status_code != 200:
        return {"error": "Historical data requires paid access or valid token", "status": getattr(r,'status_code','N/A')}
    d = r.json()
    arrs = [d.get('open'), d.get('high'), d.get('low'), d.get('close'), d.get('volume'), d.get('timestamp')]
    if not all(arrs) or len(d.get('timestamp', [])) == 0:
        return {"error": "No historical data returned"}
    rows = []
    for i, ts in enumerate(d['timestamp']):
        rows.append({
            'Datetime': epoch_to_ist(ts),
            'Open': float(d['open'][i]),
            'High': float(d['high'][i]),
            'Low': float(d['low'][i]),
            'Close': float(d['close'][i]),
            'Volume': int(d['volume'][i]) if d['volume'] else 0
        })
    df = pd.DataFrame(rows)
    df.sort_values('Datetime', inplace=True)
    return df

def _fetch_dhan_intraday_5m(symbol, token, from_date=None, to_date=None):
    sid = _security_id_for(symbol)
    sym = (symbol or "").split('.')[0].upper()
    if not sid or not token:
        return {"error": "Unauthorized or missing token/securityId"}
    url = "https://api.dhan.co/v2/charts/intraday"

    # Normalize dates to YYYY-MM-DD
    if not from_date:
        from_date = datetime.now().strftime("%Y-%m-%d")
    else:
        try:
            if isinstance(from_date, (datetime, pd.Timestamp)):
                from_date = from_date.strftime("%Y-%m-%d")
        except Exception:
            pass
    if not to_date:
        to_date = datetime.now().strftime("%Y-%m-%d")
    else:
        try:
            if isinstance(to_date, (datetime, pd.Timestamp)):
                to_date = to_date.strftime("%Y-%m-%d")
        except Exception:
            pass

    is_nifty = sym in {"NIFTY", "NIFTY50", "NIFTY 50", "NIFTY_INDEX", "NIFTYIDX"}
    if is_nifty:
        sid = "13"
        payload = {
            "securityId": sid,
            "exchangeSegment": "IDX_I",
            "instrument": "INDEX",
            "interval": 5,
            "oi": False,
            "fromDate": from_date,
            "toDate": to_date
        }
    else:
        payload = {
            "securityId": sid,
            "exchangeSegment": "NSE_EQ",
            "instrument": "EQUITY",
            "interval": 5,
            "oi": False,
            "fromDate": from_date,
            "toDate": to_date
        }
    headers = {"Accept": "application/json", "Content-Type": "application/json", "access-token": token}
    r = _post_with_retry(url, headers, payload)
    if not r or r.status_code != 200:
        return {"error": f"Intraday data unavailable or unauthorized (status={getattr(r,'status_code', 'N/A')})", "details": (r.text[:200] if r else ''), "payload": payload}
    data = r.json()
    rows = []
    # Support array-shaped response
    if all(k in data for k in ['open', 'high', 'low', 'close', 'timestamp']):
        vols = data.get('volume') or [0] * len(data.get('timestamp', []))
        for i, ts in enumerate(data.get('timestamp', [])):
            dt = epoch_to_ist(ts)
            rows.append({
                'Datetime': dt,
                'open': float(data['open'][i]),
                'high': float(data['high'][i]),
                'low': float(data['low'][i]),
                'close': float(data['close'][i]),
                'volume': int(vols[i]) if i < len(vols) else 0
            })
    else:
        # Fallback to candle-shaped response
        candles = data.get('candles') or data.get('data') or []
        if not candles:
            return {"error": "No intraday data returned"}
        for c in candles:
            if isinstance(c, dict):
                t = c.get('time') or c.get('Datetime')
                if isinstance(t, (int, float)):
                    dt = epoch_to_ist(t)
                else:
                    dt = pd.to_datetime(t)
                    try:
                        dt = dt.tz_localize('Asia/Kolkata') if dt.tzinfo is None else dt.tz_convert('Asia/Kolkata')
                    except Exception:
                        pass
                rows.append({'Datetime': dt, 'open': float(c.get('open')), 'high': float(c.get('high')), 'low': float(c.get('low')), 'close': float(c.get('close')), 'volume': int(c.get('volume') or 0)})
            else:
                dt = epoch_to_ist(c[0])
                rows.append({'Datetime': dt, 'open': float(c[1]), 'high': float(c[2]), 'low': float(c[3]), 'close': float(c[4]), 'volume': int(c[5]) if len(c) > 5 else 0})
    df = pd.DataFrame(rows)
    df.sort_values('Datetime', inplace=True)
    return df

def calculate_gann_levels_ohlc(open_price):
    sqrt_of_open = math.sqrt(open_price)
    home_degree = 1 / 360

    # 45° Levels
    buy_45 = (sqrt_of_open + (45 * home_degree)) ** 2
    sell_45 = ((sqrt_of_open - 1) + (315 * home_degree)) ** 2
    target1_45_buy = (sqrt_of_open + (90 * home_degree)) ** 2
    target2_45_buy = (sqrt_of_open + (135 * home_degree)) ** 2
    target1_45_sell = ((sqrt_of_open - 1) + (270 * home_degree)) ** 2
    target2_45_sell = ((sqrt_of_open - 1) + (225 * home_degree)) ** 2
    common_stoploss = ((360* home_degree) + (sqrt_of_open - 1)) ** 2

    # 15° Levels
    buy_15 = (sqrt_of_open + (15 * home_degree)) ** 2
    sell_15 = ((sqrt_of_open - 1) + (345 * home_degree)) ** 2
    target1_15_buy = (sqrt_of_open + (30 * home_degree)) ** 2
    target2_15_buy = (sqrt_of_open + (45 * home_degree)) ** 2
    target1_15_sell = ((sqrt_of_open - 1) + (330 * home_degree)) ** 2
    target2_15_sell = ((sqrt_of_open - 1) + (315 * home_degree)) ** 2

    return {
        '45': {
            'buy': round(buy_45, 2),
            'buy_t1': round(target1_45_buy, 2),
            'buy_t2': round(target2_45_buy, 2),
            'sell': round(sell_45, 2),
            'sell_t1': round(target1_45_sell, 2),
            'sell_t2': round(target2_45_sell, 2),
            'stop_loss': round(common_stoploss, 2)
        },
        '15': {
            'buy': round(buy_15, 2),
            'buy_t1': round(target1_15_buy, 2),
            'buy_t2': round(target2_15_buy, 2),
            'sell': round(sell_15, 2),
            'sell_t1': round(target1_15_sell, 2),
            'sell_t2': round(target2_15_sell, 2),
            'stop_loss': round(common_stoploss, 2)
        }
    }

def analyze_12_15_candle(stock, start_date, end_date, capital, token=None):
    try:
        token = token or _load_access_token()
        df = _fetch_dhan_intraday_5m(stock, token, start_date, end_date)
        if isinstance(df, dict):
            return df
        if df is None or df.empty:
            return {'error': 'No intraday data found'}
        df['Date'] = df['Datetime'].dt.date
        df['Time'] = df['Datetime'].dt.time
        df = df[df['Datetime'].dt.weekday <= 4]
        hols = _market_holidays()
        if hols:
            df = df[~df['Date'].isin(hols)]
        hols = _market_holidays()
        if hols:
            df = df[~df['Date'].isin(hols)]
        start_dt_date = None
        end_dt_date = None
        if start_date:
            start_dt_date = datetime.strptime(start_date, "%Y-%m-%d").date()
        if end_date:
            end_dt_date = datetime.strptime(end_date, "%Y-%m-%d").date()
        if start_dt_date and end_dt_date:
            df = df[(df['Date'] >= start_dt_date) & (df['Date'] <= end_dt_date)]
        elif start_dt_date:
            df = df[df['Date'] >= start_dt_date]
        elif end_dt_date:
            df = df[df['Date'] <= end_dt_date]
        data = []
        for _, row in df.iterrows():
            data.append({
                "dt": row['Datetime'],
                "Open": float(row.get('Open') if 'Open' in df.columns else row['open']),
                "High": float(row.get('High') if 'High' in df.columns else row['high']),
                "Low": float(row.get('Low') if 'Low' in df.columns else row['low']),
                "Close": float(row.get('Close') if 'Close' in df.columns else row['close']),
                "Volume": int(row.get('Volume') if 'Volume' in df.columns else row.get('volume', 0))
            })
        data.sort(key=lambda x: x["dt"]) 

        # Parse provided start/end into date objects (if given)
        start_dt_date = None
        end_dt_date = None
        if start_date:
            try:
                start_dt_date = datetime.strptime(start_date, "%Y-%m-%d").date()
            except Exception:
                return {'error': 'start_date must be in YYYY-MM-DD format'}
        if end_date:
            try:
                end_dt_date = datetime.strptime(end_date, "%Y-%m-%d").date()
            except Exception:
                return {'error': 'end_date must be in YYYY-MM-DD format'}

        # data already built from broker intraday response
        if not data:
            return {'error': 'No valid data found in given date range'}
        
        # --- Strategy setup ---
        results = []
        equity_curve = []
        equity = 0.0
        current_capital = capital

        range_high = None
        range_low = None
        in_trade = False
        direction = None
        entry_price = None
        stop_loss = None
        target_price = None
        entry_date = None
        is_reverse_trade = False  # Track if current trade is a reverse trade

        traded_today = False
        pending_reverse = False
        reverse_direction = None
        reverse_level = None
        reverse_taken = False

        target_percent = 1.0

        for i, row in enumerate(data):
            current_time = row["dt"].time()
            current_date = row["dt"].date()

            # New day reset
            if i == 0 or current_date != data[i - 1]["dt"].date():
                # If carryover trade exists, close it at prev close
                if in_trade and entry_date:
                    prev_close = data[i - 1]["Close"] if i > 0 else entry_price
                    pnl = (prev_close - entry_price) if direction == "Buy" else (entry_price - prev_close)
                    qty = int(current_capital / (entry_price / 5)) if entry_price and entry_price > 0 else 0
                    profit_amount = pnl * qty
                    equity += profit_amount
                    current_capital += profit_amount
                    
                    trade_type = "Reverse" if is_reverse_trade else "Initial"
                    results.append({
                        'Date': entry_date.strftime("%d-%b-%Y"),
                        'Trade': f"{direction} ({trade_type})",
                        'Entry': round(entry_price, 2),
                        'Target': round(target_price, 2) if target_price else None,
                        'SL': round(stop_loss, 2) if stop_loss else None,
                        'Result': 'Closed (EOD carry)',
                        'Quantity': qty,
                        'Profit (₹)': round(profit_amount, 2)
                    })
                    equity_curve.append({'Date': entry_date.strftime("%d-%b-%Y"), 'Equity': round(capital + equity, 2)})

                # Reset intraday state
                range_high = None
                range_low = None
                in_trade = False
                direction = None
                entry_price = None
                stop_loss = None
                target_price = None
                entry_date = None
                is_reverse_trade = False
                traded_today = False
                pending_reverse = False
                reverse_direction = None
                reverse_level = None
                reverse_taken = False

            # Build 12:15–12:25 range
            if time(12, 15) <= current_time <= time(12, 25):
                if range_high is None:
                    range_high = row["High"]
                    range_low = row["Low"]
                else:
                    range_high = max(range_high, row["High"])
                    range_low = min(range_low, row["Low"])
                continue

            # Trade window: 12:26–14:49
            if not (time(12, 25) < current_time < time(14, 50)):
                continue

            # Reverse logic
            if pending_reverse and not reverse_taken and not in_trade:
                if reverse_direction == "Buy" and row["Close"] > reverse_level:
                    direction = "Buy"
                    entry_price = row["Close"]
                    stop_loss = range_low
                    target_price = entry_price * (1 + target_percent / 100)
                    in_trade = True
                    is_reverse_trade = True
                    reverse_taken = True
                    entry_date = current_date
                elif reverse_direction == "Sell" and row["Close"] < reverse_level:
                    direction = "Sell"
                    entry_price = row["Close"]
                    stop_loss = range_high
                    target_price = entry_price * (1 - target_percent / 100)
                    in_trade = True
                    is_reverse_trade = True
                    reverse_taken = True
                    entry_date = current_date

                if reverse_taken:
                    traded_today = True
                    pending_reverse = False
                    reverse_direction = None
                    reverse_level = None

            # Initial entry logic
            if not in_trade and not pending_reverse and not traded_today and range_high and range_low:
                if row["Close"] > range_high:
                    direction = "Buy"
                    entry_price = row["Close"]
                    stop_loss = range_low
                    target_price = entry_price * (1 + target_percent / 100)
                    in_trade = True
                    is_reverse_trade = False
                    traded_today = True
                    entry_date = current_date
                elif row["Close"] < range_low:
                    direction = "Sell"
                    entry_price = row["Close"]
                    stop_loss = range_high
                    target_price = entry_price * (1 - target_percent / 100)
                    in_trade = True
                    is_reverse_trade = False
                    traded_today = True
                    entry_date = current_date

            # Exit conditions for both initial and reverse trades
            if in_trade:
                exit_taken = False
                exit_reason = None
                pnl = 0.0

                if direction == "Buy":
                    if row["Low"] <= stop_loss:
                        exit_taken, exit_reason = True, "SL Hit"
                        pnl = stop_loss - entry_price
                        # Only set up reverse if this was NOT already a reverse trade
                        if not is_reverse_trade:
                            pending_reverse = True
                            reverse_direction, reverse_level = "Sell", stop_loss
                    elif row["High"] >= target_price:
                        exit_taken, exit_reason = True, "Target Hit"
                        pnl = target_price - entry_price
                        
                elif direction == "Sell":
                    if row["High"] >= stop_loss:
                        exit_taken, exit_reason = True, "SL Hit"
                        pnl = entry_price - stop_loss
                        # Only set up reverse if this was NOT already a reverse trade
                        if not is_reverse_trade:
                            pending_reverse = True
                            reverse_direction, reverse_level = "Buy", stop_loss
                    elif row["Low"] <= target_price:
                        exit_taken, exit_reason = True, "Target Hit"
                        pnl = entry_price - target_price

                if exit_taken:
                    qty = int(current_capital / (entry_price / 5)) if entry_price and entry_price > 0 else 0
                    profit_amount = pnl * qty
                    equity += profit_amount
                    current_capital += profit_amount

                    trade_type = "Reverse" if is_reverse_trade else "Initial"
                    results.append({
                        'Date': entry_date.strftime("%d-%b-%Y"),
                        'Trade': f"{direction} ({trade_type})",
                        'Entry': round(entry_price, 2),
                        'Target': round(target_price, 2) if target_price else None,
                        'SL': round(stop_loss, 2) if stop_loss else None,
                        'Result': exit_reason,
                        'Quantity': qty,
                        'Profit (₹)': round(profit_amount, 2)
                    })
                    equity_curve.append({'Date': entry_date.strftime("%d-%b-%Y"), 'Equity': round(capital + equity, 2)})

                    # Reset trade state
                    in_trade = False
                    direction = None
                    entry_price = None
                    stop_loss = None
                    target_price = None
                    entry_date = None
                    is_reverse_trade = False

                    # If this was a reverse trade or target was hit, clear pending reverse
                    if is_reverse_trade or exit_reason == "Target Hit":
                        pending_reverse = False
                        reverse_taken = False
                        reverse_direction = None
                        reverse_level = None

        # Close open trade at end of period
        if in_trade and entry_date:
            last_close = data[-1]["Close"]
            pnl = (last_close - entry_price) if direction == "Buy" else (entry_price - last_close)
            qty = int(current_capital / (entry_price / 5)) if entry_price and entry_price > 0 else 0
            profit_amount = pnl * qty
            equity += profit_amount
            current_capital += profit_amount
            
            trade_type = "Reverse" if is_reverse_trade else "Initial"
            results.append({
                'Date': entry_date.strftime("%d-%b-%Y"),
                'Trade': f"{direction} ({trade_type})",
                'Entry': round(entry_price, 2),
                'Target': round(target_price, 2) if target_price else None,
                'SL': round(stop_loss, 2) if stop_loss else None,
                'Result': 'Closed EOD',
                'Quantity': qty,
                'Profit (₹)': round(profit_amount, 2)
            })
            equity_curve.append({'Date': entry_date.strftime("%d-%b-%Y"), 'Equity': round(capital + equity, 2)})

        return {
            'results': results,
            'equity_curve': equity_curve,
            'gann_levels': []
        }

    except Exception as e:
        return {'error': f'Error in 12:15 candle strategy: {str(e)}'}

def analyze_gann_strategy(stock, start_date, end_date, mode, capital, token=None):
    token = token or _load_access_token()
    df = _fetch_dhan_historical(stock, start_date, end_date, token)
    if isinstance(df, dict):
        return df
    if df is None or df.empty:
        return {'error': 'No historical data found'}
    df.set_index('Datetime', inplace=True)
    df = df[df.index.weekday <= 4]
    hols = _market_holidays()
    if hols:
        m = pd.Series(df.index.date).isin(hols).values
        df = df[~m]

    results = []
    equity_curve = []
    gann_table = []
    equity = 0

    for idx, row in df.iterrows():
        date = idx.strftime("%d-%b-%Y")
        
        # Use .item() for robust scalar extraction from Series
        open_price = float(row['Open'].item() if hasattr(row['Open'], "item") else row['Open'])
        high = float(row['High'].item() if hasattr(row['High'], "item") else row['High'])
        low = float(row['Low'].item() if hasattr(row['Low'], "item") else row['Low'])
        close = float(row['Close'].item() if hasattr(row['Close'], "item") else row['Close'])

        gann_levels = calculate_gann_levels_ohlc(open_price)

        for deg in ['45', '15']:
            gann_table.append({
                'date': date,
                'degree': deg,
                'buy_level': round(gann_levels[deg]['buy'], 0),
                'buy_t1': round(gann_levels[deg]['buy_t1'], 0),
                'buy_t2': round(gann_levels[deg]['buy_t2'], 0),
                'sell_level': round(gann_levels[deg]['sell'], 0),
                'sell_t1': round(gann_levels[deg]['sell_t1'], 0),
                'sell_t2': round(gann_levels[deg]['sell_t2'], 0),
                'stop_loss': round(gann_levels[deg]['stop_loss'], 0)
            })

        day_trades = []  # to track multiple trades on same day
        last_trade_type = None

        def execute_trade(trade_type, entry, target, stop_loss):
            nonlocal equity, last_trade_type
            quantity = capital / (entry / 5)

            # Buy trade
            if trade_type == 'Buy':
                if high >= target:
                    profit = target - entry
                    result = 'Target Hit'
                elif low <= stop_loss:
                    profit = stop_loss - entry
                    result = 'SL Hit'
                else:
                    profit = close - entry
                    result = 'Close'

            # Sell trade
            else:
                if low <= target:
                    profit = entry - target
                    result = 'Target Hit'
                elif high >= stop_loss:
                    profit = entry - stop_loss
                    result = 'SL Hit'
                else:
                    profit = entry - close
                    result = 'Close'

            profit_amount = profit * quantity
            equity += profit_amount
            last_trade_type = trade_type

            trade_data = {
                'Date': date,
                'Open': round(open_price, 2),
                'Trade': trade_type,
                'Entry': round(entry, 0),
                'Target': round(target, 0),
                'SL': round(stop_loss, 0),
                'Result': result,
                'Profit/Share': round(profit, 2),
                'Quantity': int(quantity),
                'Profit (₹)': round(profit_amount, 2)
            }
            day_trades.append(trade_data)
            results.append(trade_data)

            return result

        # ----------------
        # Main Trade Logic
        # ----------------
        if mode == '45':
            buy_lvl = gann_levels['45']['buy']
            sell_lvl = gann_levels['45']['sell']
            buy_t1 = gann_levels['45']['buy_t2']
            sell_t1 = gann_levels['45']['sell_t2']
            stop_loss = gann_levels['45']['stop_loss']
        else:  # combo
            buy_lvl = gann_levels['15']['buy']
            sell_lvl = gann_levels['15']['sell']
            buy_t1 = gann_levels['45']['buy_t1']
            sell_t1 = gann_levels['45']['sell_t1']
            stop_loss = gann_levels['45']['stop_loss']

        # --- Trade 1: Initial Entry ---
        if high >= buy_lvl:
            result = execute_trade('Buy', buy_lvl, buy_t1, stop_loss)

            # Re-entry logic if SL hit
            if result == 'SL Hit':
                execute_trade('Sell', sell_lvl, sell_t1, stop_loss)

        elif low <= sell_lvl:
            result = execute_trade('Sell', sell_lvl, sell_t1, stop_loss)

            # Re-entry logic if SL hit
            if result == 'SL Hit':
                execute_trade('Buy', buy_lvl, buy_t1, stop_loss)

        if day_trades:
            equity_curve.append({'Date': date, 'Equity': round(capital + equity, 2)})

    return {
        'results': results,
        'equity_curve': equity_curve,
        'gann_levels': gann_table
    }


def analyze_ORB(stock, start_date, end_date, capital, token=None):
    """
    Open Range Breakout (ORB) backtest logic using static JSON 5-min candle data.
    Reads data from static/data/sample_data.json.
    Range period: Primary = 9:15–9:55 if not broken till 10:20 else fallback = 9:15–10:45.
    Entry: Next 5-min candle after breakout.
    Targets: 50% & 100% of range from entry.
    Stop Loss: 60% of range from entry.
    """

    try:
        token = token or _load_access_token()
        df = _fetch_dhan_intraday_5m(stock, token, start_date, end_date)
        if isinstance(df, dict):
            return df
        if df is None or df.empty:
            return {'error': 'No intraday data found'}
        if 'Datetime' not in df.columns:
            return {'error': 'Datetime missing in intraday data'}

        # Parse input dates
        sd = pd.to_datetime(start_date)
        ed = pd.to_datetime(end_date)
        if sd.tzinfo is None:
            sd = sd.tz_localize('Asia/Kolkata')
        if ed.tzinfo is None:
            ed = ed.tz_localize('Asia/Kolkata')

        # Sort and filter by provided date range
        df.sort_values('Datetime', inplace=True)
        df = df[(df['Datetime'] >= sd) & (df['Datetime'] <= ed)]
        if df.empty:
            return {'results': [], 'equity_curve': []}

        # Normalize datetime helpers
        df['Date'] = df['Datetime'].dt.date
        df['Time'] = df['Datetime'].dt.time
        df = df[df['Datetime'].dt.weekday <= 4]

        results = []
        equity_curve = []
        equity = 0.0
        current_capital = capital

        for date, day_df in df.groupby('Date'):
            day_df = day_df.sort_values('Datetime').reset_index(drop=True)
            if day_df.empty:
                continue

            # --- STEP 2: Get initial range 9:15–9:55 ---
            primary_range = day_df[
                (day_df['Time'] >= time(9, 15)) & (day_df['Time'] <= time(9, 55))
            ]
            if primary_range.empty:
                continue

            primary_high = primary_range['high'].max()
            primary_low = primary_range['low'].min()

            # --- STEP 3: Check if range broken before 10:20 ---
            till_1020 = day_df[
                (day_df['Time'] > time(9, 55)) & (day_df['Time'] <= time(10, 20))
            ]
            broken = any(
                (till_1020['high'] > primary_high) | (till_1020['low'] < primary_low)
            )

            if not broken:
                range_high, range_low = primary_high, primary_low
            else:
                fallback_range = day_df[
                    (day_df['Time'] >= time(9, 15)) & (day_df['Time'] <= time(10, 45))
                ]
                range_high = fallback_range['high'].max()
                range_low = fallback_range['low'].min()

            range_size = range_high - range_low
            if range_size <= 0:
                continue

            buy_entry = range_high
            sell_entry = range_low
            buy_t1 = buy_entry + (range_size * 0.5)
            buy_t2 = buy_entry + (range_size * 1.0)
            sell_t1 = sell_entry - (range_size * 0.5)
            sell_t2 = sell_entry - (range_size * 1.0)
            buy_sl = buy_entry - (range_size * 0.6)
            sell_sl = sell_entry + (range_size * 0.6)

            # --- STEP 4: Look for breakout after 10:45 ---
            if not broken:
                after_range = day_df[(day_df['Time'] > time(10, 20)) & (day_df['Time'] <= time(15, 15))]
            else:
                after_range = day_df[(day_df['Time'] > time(10, 45)) & (day_df['Time'] <= time(15, 15))]
            if after_range.empty or len(after_range) < 2:
                continue

            in_trade = False
            direction = None
            entry_price = None
            exit_price = None
            result = None
            entry_time = None
            exit_time = None

            for i in range(1, len(after_range) - 1):
                row = after_range.iloc[i]
                prev = after_range.iloc[i - 1]

                if not in_trade:
                    if prev['close'] <= buy_entry and row['close'] > buy_entry:
                        # Ignore entry if breakout candle is too strong
                        mid_point_to_target = buy_entry + (range_size * 0.25) # 50% of the way to T1
                        if row['close'] > mid_point_to_target:
                            continue # Skip this breakout, it moved too far
                        
                        # Ignore if high is too close to target
                        target_proximity_threshold = buy_t1 * 0.999 # e.g., within 0.1% of target
                        if row['high'] >= target_proximity_threshold:
                            continue # Skip, too close to target already

                        direction = "Buy"
                        next_dt = after_range.iloc[i + 1]['Datetime']
                        if next_dt.time() > time(14, 45):
                            break
                        entry_price = after_range.iloc[i + 1]['open']
                        in_trade = True
                        entry_time = next_dt
                    elif prev['close'] >= sell_entry and row['close'] < sell_entry:
                        # Ignore entry if breakdown candle is too strong
                        mid_point_to_target = sell_entry - (range_size * 0.25) # 50% of the way to T1
                        if row['close'] < mid_point_to_target:
                            continue # Skip this breakdown, it moved too far

                        # Ignore if low is too close to target
                        target_proximity_threshold = sell_t1 * 1.001 # e.g., within 0.1% of target
                        if row['low'] <= target_proximity_threshold:
                            continue # Skip, too close to target already

                        direction = "Sell"
                        next_dt = after_range.iloc[i + 1]['Datetime']
                        if next_dt.time() > time(14, 45):
                            break
                        entry_price = after_range.iloc[i + 1]['open']
                        in_trade = True
                        entry_time = next_dt
                else:
                    if direction == "Buy":
                        if row['low'] <= buy_sl:
                            exit_price = buy_sl
                            result = "SL Hit"
                        elif row['high'] >= buy_t1 and row['high'] < buy_t2:
                            exit_price = buy_t1
                            result = "Target 1"
                        elif row['high'] >= buy_t2:
                            exit_price = buy_t2
                            result = "Target 2"
                    elif direction == "Sell":
                        if row['high'] >= sell_sl:
                            exit_price = sell_sl
                            result = "SL Hit"
                        elif row['low'] <= sell_t1 and row['low'] > sell_t2:
                            exit_price = sell_t1
                            result = "Target 1"
                        elif row['low'] <= sell_t2:
                            exit_price = sell_t2
                            result = "Target 2"

                    if result:
                        exit_time = row['Datetime']
                        break

            # --- STEP 5: Record trade outcome ---
            if in_trade and entry_price:
                qty = int(current_capital / (entry_price / 5))
                if not result:
                    eod = day_df[day_df['Time'] == time(15, 15)]
                    if not eod.empty:
                        exit_price = float(eod.iloc[0]['close'])
                        exit_time = eod.iloc[0]['Datetime']
                    else:
                        fallback = day_df[day_df['Time'] <= time(15, 15)]
                        exit_price = float(fallback.iloc[-1]['close'])
                        exit_time = fallback.iloc[-1]['Datetime']
                    result = "EOD Close"

                pnl = (exit_price - entry_price) if direction == "Buy" else (entry_price - exit_price)
                profit_amount = pnl * qty
                equity += profit_amount
                current_capital += profit_amount

                # Map to UI-expected keys for ORB mode
                results.append({
                    'date': date.strftime('%d-%b-%Y'),
                    'entry_time': pd.to_datetime(entry_time).strftime('%H:%M') if entry_time is not None else '-',
                    'exit_time': pd.to_datetime(exit_time).strftime('%H:%M') if exit_time is not None else '-',
                    'entry_price': round(entry_price, 2),
                    'exit_price': round(exit_price, 2),
                    'trade_type': direction,
                    'orb_high': round(range_high, 2),
                    'orb_low': round(range_low, 2),
                    'target1': round(buy_t1 if direction == 'Buy' else sell_t1, 2),
                    'stop_loss': round(buy_sl if direction == 'Buy' else sell_sl, 2),
                    'exit_type': result,
                    'quantity': qty,
                    'pnl': round(profit_amount, 2)
                })

                equity_curve.append({
                    'Date': date.strftime("%d-%b-%Y"),
                    'Equity': round(capital + equity, 2)
                })

        return {
            'results': results,
            'equity_curve': equity_curve
        }

    except Exception as e:
        return {'error': f'Error in analyze_ORB: {str(e)}'}