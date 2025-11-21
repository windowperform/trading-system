"""
This file contains functions for different stock screeners and the API route to run them.
"""
from flask import Blueprint, jsonify, request, session
import yfinance as yf
import datetime
import requests
import pandas as pd
import pytz
import os
import json
from back_test import STOCKS

# Create a Blueprint for screener-related routes
screeners_bp = Blueprint('screeners_api', __name__)

WATCHLIST = []
try:
    with open(os.path.join('data', 'watchlist.json'), 'r') as f:
        WATCHLIST = json.load(f)
except Exception:
    WATCHLIST = []

# --- Screener Functions ---

def get_52_week_high():
    print("Running 52 Week High Screener...")
    return [
        {"symbol": "RELIANCE.NS", "ltp": 2850.50, "change": 12.30, "change_percent": 0.43},
        {"symbol": "TCS.NS", "ltp": 3800.75, "change": -5.10, "change_percent": -0.13},
        {"symbol": "HDFCBANK.NS", "ltp": 1450.00, "change": 25.55, "change_percent": 1.79},
    ]

def get_52_week_low():
    print("Running 52 Week Low Screener...")
    return [
        {"symbol": "PAYTM.NS", "ltp": 350.20, "change": -8.00, "change_percent": -2.23},
        {"symbol": "ZEEL.NS", "ltp": 130.90, "change": 1.15, "change_percent": 0.89},
    ]

def get_volume_shockers():
    print("Running Volume Shockers Screener...")
    return []  # Placeholder


def get_monthly_breakout():
    """
    Monthly Breakout Screener:
    1. Fetch last 3 months of monthly candles using yfinance.
    2. If the 2nd previous candle is bearish and last candle is bullish,
       and last candle close > 50% of previous candle range,
       and last close > 2nd previous candle close,
       then it’s a bullish monthly breakout.
    """
    print("Running Monthly Breakout Screener...")

    # Example watchlist (you can replace with NSE500 list or DB symbols)
    symbols = [
        "RELIANCE.NS", "TCS.NS", "HDFCBANK.NS", "INFY.NS", "ICICIBANK.NS",
        "SBIN.NS", "LT.NS", "HINDUNILVR.NS", "AXISBANK.NS", "ITC.NS"
    ]

    breakout_stocks = []
    end_date = datetime.datetime.now()
    start_date = end_date - datetime.timedelta(days=400)  # fetch enough data

    for symbol in symbols:
        try:
            data = yf.download(symbol, start=start_date, end=end_date, interval='1mo', progress=False)

            if len(data) < 3:
                continue

            # Take last 3 monthly candles
            prev2 = data.iloc[-3]  # second previous month
            prev1 = data.iloc[-2]  # previous month
            last = data.iloc[-1]   # current month so far

            # Candle types
            prev2_bearish = prev2['Close'] < prev2['Open']
            prev1_bullish = prev1['Close'] > prev1['Open']

            # 50% level of previous month's candle
            prev1_mid = (prev1['High'] + prev1['Low']) / 2

            if prev2_bearish and prev1_bullish and prev1['Close'] > prev1_mid and prev1['Close'] > prev2['Close']:
                ltp = round(prev1['Close'], 2)
                change = round(prev1['Close'] - prev1['Open'], 2)
                change_percent = round((change / prev1['Open']) * 100, 2)
                breakout_stocks.append({
                    "symbol": symbol,
                    "ltp": ltp,
                    "change": change,
                    "change_percent": change_percent
                })

        except Exception as e:
            print(f"Error fetching {symbol}: {e}")
            continue

    return breakout_stocks


def _security_id_for(symbol):
    try:
        sym = (symbol or "").split('.')[0].upper()
        for s in (WATCHLIST or STOCKS):
            if (s.get('SYMBOL') or '').upper() == sym:
                return s.get('SECURITY_ID')
    except Exception:
        return None
    return None


def _fetch_intraday_today(symbol, token):
    sid = _security_id_for(symbol)
    if not sid or not token:
        return None
    today = datetime.datetime.now().strftime('%Y-%m-%d')
    url = "https://api.dhan.co/v2/charts/intraday"
    payload = {
        "securityId": sid,
        "exchangeSegment": "NSE_EQ",
        "instrument": "EQUITY",
        "interval": 5,
        "oi": False,
        "fromDate": today,
        "toDate": today
    }
    headers = {"Accept": "application/json", "Content-Type": "application/json", "access-token": token}
    r = requests.post(url, headers=headers, json=payload)
    if r.status_code != 200:
        return None
    data = r.json()
    rows = []
    if all(k in data for k in ['open','high','low','close','timestamp']):
        vols = data.get('volume') or [0] * len(data.get('timestamp', []))
        tz = pytz.timezone('Asia/Kolkata')
        for i, ts in enumerate(data.get('timestamp', [])):
            dt = datetime.datetime.fromtimestamp(int(ts), tz)
            rows.append({'Datetime': dt, 'open': float(data['open'][i]), 'high': float(data['high'][i]), 'low': float(data['low'][i]), 'close': float(data['close'][i]), 'volume': int(vols[i]) if i < len(vols) else 0})
    else:
        candles = data.get('candles') or data.get('data') or []
        for c in candles:
            if isinstance(c, dict):
                dt = pd.to_datetime(c.get('time') or c.get('Datetime'))
                rows.append({'Datetime': dt, 'open': float(c.get('open')), 'high': float(c.get('high')), 'low': float(c.get('low')), 'close': float(c.get('close')), 'volume': int(c.get('volume') or 0)})
            else:
                dt = pd.to_datetime(c[0], unit='s')
                rows.append({'Datetime': dt, 'open': float(c[1]), 'high': float(c[2]), 'low': float(c[3]), 'close': float(c[4]), 'volume': int(c[5]) if len(c) > 5 else 0})
    df = pd.DataFrame(rows)
    if df.empty:
        return None
    df.sort_values('Datetime', inplace=True)
    df['Date'] = df['Datetime'].dt.date
    df['Time'] = df['Datetime'].dt.time
    return df


def get_orb_breakouts(live=False, min_volume=None):
    print("Running ORB Screener...")
    tok = session.get('access_token')
    if not tok:
        return []
    out = []
    symbols = [s.get('SYMBOL') for s in (WATCHLIST or STOCKS) if s.get('SYMBOL')]
    for sym in symbols:
        try:
            df = _fetch_intraday_today(sym, tok)
            if df is None or df.empty:
                continue
            day_df = df[df['Date'] == df['Date'].max()].sort_values('Datetime')
            day_volume = int(day_df['volume'].sum()) if 'volume' in day_df.columns else 0
            if isinstance(min_volume, (int, float)) and day_volume < int(min_volume):
                continue
            # Primary range 9:15–9:55
            primary = day_df[(day_df['Time'] >= datetime.time(9,15)) & (day_df['Time'] <= datetime.time(9,55))]
            if primary.empty:
                continue
            ph = float(primary['high'].max())
            pl = float(primary['low'].min())
            # Broken before 10:20?
            chk = day_df[(day_df['Time'] > datetime.time(9,55)) & (day_df['Time'] <= datetime.time(10,20))]
            broken = False
            if not chk.empty:
                if (chk['high'] > ph).any() or (chk['low'] < pl).any():
                    broken = True
            # Fallback range if broken: 9:15–10:45
            if broken:
                fb = day_df[(day_df['Time'] >= datetime.time(9,15)) & (day_df['Time'] <= datetime.time(10,45))]
                rh = float(fb['high'].max())
                rl = float(fb['low'].min())
                after = day_df[day_df['Time'] > datetime.time(10,45)]
            else:
                rh, rl = ph, pl
                after = day_df[day_df['Time'] > datetime.time(10,20)]
            if after.empty:
                continue
            brk = None
            for i in range(1, len(after)):
                row = after.iloc[i]
                prev = after.iloc[i-1]
                if prev['close'] <= rh and row['close'] > rh:
                    brk = {'symbol': sym, 'type': 'Breakout High', 'time': row['Datetime'].strftime('%H:%M'), 'ltp': round(float(row['close']),2), 'volume': day_volume}
                    break
                if prev['close'] >= rl and row['close'] < rl:
                    brk = {'symbol': sym, 'type': 'Breakdown Low', 'time': row['Datetime'].strftime('%H:%M'), 'ltp': round(float(row['close']),2), 'volume': day_volume}
                    break
            if brk:
                out.append(brk)
        except Exception:
            continue
    return out


# --- API Route ---

@screeners_bp.route("/api/run_screener", methods=['POST'])
def run_screener():
    """Run the selected screener and return results."""
    data = request.json
    screener_name = data.get('screener')
    live = bool(data.get('live'))

    if not screener_name:
        return jsonify({"error": "Screener name not provided"}), 400

    screener_functions = {
        "52_week_high": get_52_week_high,
        "52_week_low": get_52_week_low,
        "volume_shockers": get_volume_shockers,
        "monthly_breakout": get_monthly_breakout,
        "ORB": lambda: get_orb_breakouts(live=live, min_volume=data.get('min_volume')),
    }

    if screener_name in screener_functions:
        results = screener_functions[screener_name]()
        return jsonify({"stocks": results})
    else:
        return jsonify({"error": "Invalid screener selected"}), 404
