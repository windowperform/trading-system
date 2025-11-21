from flask import Blueprint, render_template, request, jsonify, session
import json
import threading
import time
import random
import requests
import os
from datetime import datetime, date, time as _time
import pandas as pd
from back_test import analyze_gann_strategy
import pytz

deploy_bp = Blueprint('deploy', __name__)

# --- Load stocks ---
try:
    stocks_path = os.path.join('data', 'equity_stocks.json')
    with open(stocks_path, 'r') as f:
        STOCKS = json.load(f)
except Exception:
    STOCKS = []

# --- Globals ---
running_strategies = {}
strategy_threads = {}
LOG_FILE = 'data/trade_logs.json'
SAVE_FILE = 'data/saved_strategies.json'
active_trades = {}
pending_entries = {}

def _security_id_for(symbol):
    try:
        for s in STOCKS:
            if s.get('SYMBOL') == symbol:
                return s.get('SECURITY_ID')
    except Exception:
        pass
    return None

# --- Load existing logs ---
if not os.path.exists(LOG_FILE):
    with open(LOG_FILE, 'w') as f:
        json.dump([], f)

if not os.path.exists(SAVE_FILE):
    with open(SAVE_FILE, 'w') as f:
        json.dump([], f)

def _safe_load_list(path):
    try:
        with open(path, 'r') as f:
            content = f.read().strip()
            if not content:
                return []
            return json.loads(content)
    except Exception:
        return []


# -----------------------------
# 🔹 Helper: Log trades
# -----------------------------
def log_trade(strategy, symbol, mode, capital, status, pnl=None, order_id=None, qty=None):
    logs = _safe_load_list(LOG_FILE)

    entry = {
        "timestamp": time.strftime('%Y-%m-%d %H:%M:%S'),
        "strategy": strategy,
        "symbol": symbol,
        "mode": mode,
        "capital": capital,
        "status": status,
        "pnl": pnl,
        "order_id": order_id,
        "qty": qty
    }
    logs.append(entry)

    with open(LOG_FILE, 'w') as f:
        json.dump(logs, f, indent=2)

def _update_saved_fields(strategy_name, symbol, mode, updates):
    saved = _safe_load_list(SAVE_FILE)
    changed = False
    for s in saved:
        if s.get('strategy') == strategy_name and s.get('symbol') == symbol and s.get('mode') == mode:
            for k, v in updates.items():
                s[k] = v
            changed = True
            break
    if changed:
        with open(SAVE_FILE, 'w') as f:
            json.dump(saved, f, indent=2)
    return changed

def _ist_now():
    tz = pytz.timezone('Asia/Kolkata')
    return datetime.now(tz)

def _is_market_hours(now=None):
    n = now or _ist_now().time()
    start = _time(9, 15)
    end = _time(15, 30)
    return start <= n <= end

def _is_trading_day(d=None):
    tz = pytz.timezone('Asia/Kolkata')
    today = d or _ist_now().date()
    wd = today.weekday()
    return wd >= 0 and wd <= 4

def _latest_close(sym, tok):
    df = _fetch_dhan_candles(symbol=sym, tok=tok)
    if df is None or df.empty:
        return None
    row = df.iloc[-1]
    return float(row['close'])

def _levels_orb(sym, tok):
    df = _fetch_dhan_candles(symbol=sym, tok=tok)
    if df is None or df.empty:
        return None
    df['Date'] = df['Datetime'].dt.date
    df['Time'] = df['Datetime'].dt.time
    day_df = df[df['Date'] == df['Date'].max()].sort_values('Datetime')
    pr = day_df[(day_df['Time'] >= _time(9, 15)) & (day_df['Time'] <= _time(9, 55))]
    if pr.empty:
        return None
    ph = pr['high'].max()
    pl = pr['low'].min()
    t20 = day_df[(day_df['Time'] > _time(9, 55)) & (day_df['Time'] <= _time(10, 20))]
    broken = any((t20['high'] > ph) | (t20['low'] < pl))
    if not broken:
        rh, rl = ph, pl
    else:
        fb = day_df[(day_df['Time'] >= _time(9, 15)) & (day_df['Time'] <= _time(10, 45))]
        rh = fb['high'].max()
        rl = fb['low'].min()
    rng = rh - rl
    if rng <= 0:
        return None
    return {
        'buy_entry': float(rh), 'sell_entry': float(rl),
        'buy_t1': float(rh + rng * 0.5), 'sell_t1': float(rl - rng * 0.5),
        'buy_t2': float(rh + rng * 1.0), 'sell_t2': float(rl - rng * 1.0),
        'buy_sl': float(rh - rng * 0.6), 'sell_sl': float(rl + rng * 0.6)
    }

def _levels_1215(sym, tok):
    df = _fetch_dhan_candles(symbol=sym, tok=tok)
    if df is None or df.empty:
        return None
    df['Date'] = df['Datetime'].dt.date
    df['Time'] = df['Datetime'].dt.time
    day_df = df[df['Date'] == df['Date'].max()].sort_values('Datetime')
    rng = day_df[(day_df['Time'] >= _time(12, 15)) & (day_df['Time'] <= _time(12, 25))]
    if rng.empty:
        return None
    rh = float((rng['High'] if 'High' in rng.columns else rng['high']).max())
    rl = float((rng['Low'] if 'Low' in rng.columns else rng['low']).min())
    return {'range_high': rh, 'range_low': rl, 'buy_target': rh * 1.01, 'sell_target': rl * 0.99, 'buy_sl': rl, 'sell_sl': rh}


# -----------------------------
# 🔹 Execute Strategy Function
# -----------------------------
def execute_strategy(strategy_name, symbol, capital, mode, dhan_token=None):
    key = f"{strategy_name}_{symbol}_{mode}"
    running_strategies[key] = {
        "strategy": strategy_name,
        "symbol": symbol,
        "capital": capital,
        "mode": mode,
        "status": "running"
    }

    try:
        log_trade(strategy_name, symbol, mode, capital, "started")

        while running_strategies.get(key, {}).get("status") == "running":
            # Sync with saved status: if saved says Stopped, halt
            saved = _safe_load_list(SAVE_FILE)
            for s in saved:
                if s.get('strategy') == strategy_name and s.get('symbol') == symbol and s.get('mode') == mode:
                    if (s.get('status') or 'Stopped') == 'Stopped':
                        running_strategies[key]["status"] = "stopped"
                    break
            if not _is_market_hours():
                time.sleep(30)
                continue

            now = _ist_now()
            print(f"Running {strategy_name} on {symbol} [{mode}] @ {now.strftime('%H:%M:%S')}")

            if not dhan_token:
                try:
                    dhan_token = session.get('access_token')
                except Exception:
                    pass
            px = _latest_close(symbol, dhan_token)
            placed = False
            if key in pending_entries:
                lvp = _levels_orb(symbol, dhan_token)
                dfp = _fetch_dhan_candles(symbol=symbol, tok=dhan_token)
                if dfp is not None and not dfp.empty and len(dfp) > pending_entries[key]['next_index']:
                    open_row = dfp.iloc[pending_entries[key]['next_index']]
                    entry_price = float(open_row['open'])
                    direction = pending_entries[key]['direction']
                    qty = int((float(capital) or 0) / (entry_price / 5)) if entry_price > 0 else 1
                    target = (lvp['buy_t1'] if direction == 'Buy' else lvp['sell_t1']) if lvp else None
                    stop = (lvp['buy_sl'] if direction == 'Buy' else lvp['sell_sl']) if lvp else None
                    active_trades[key] = {
                        'direction': direction,
                        'entry_price': entry_price,
                        'target': target,
                        'stop': stop,
                        'entry_time': now.strftime('%H:%M:%S'),
                        'qty': qty
                    }
                    if mode == 'real':
                        url = "https://api.dhan.co/orders"
                        headers = {"Content-Type": "application/json", "access-token": dhan_token}
                        trx = "BUY" if direction == 'Buy' else "SELL"
                        sid = _security_id_for(symbol)
                        payload = {"transactionType": trx, "exchangeSegment": "NSE_EQ", "productType": "INTRADAY", "orderType": "MARKET", "validity": "DAY", "securityId": sid, "quantity": qty, "price": 0}
                        requests.post(url, headers=headers, json=payload)
                    log_trade(strategy_name, symbol, mode, capital, "entry", qty=qty)
                    pending_entries.pop(key, None)
                    placed = True
            if strategy_name == 'ORB':
                lv = _levels_orb(symbol, dhan_token)
                if lv:
                    df = _fetch_dhan_candles(symbol=symbol, tok=dhan_token)
                    if df is not None and len(df) >= 2:
                        prev = df.iloc[-2]
                        row = df.iloc[-1]
                        if prev['close'] <= lv['buy_entry'] and row['close'] > lv['buy_entry']:
                            placed = True
                            pending_entries[key] = {'direction': 'Buy', 'next_index': len(df)}
                            log_trade(strategy_name, symbol, mode, capital, "pending_entry")
                    df = _fetch_dhan_candles(symbol=symbol, tok=dhan_token)
                    if df is not None and len(df) >= 2:
                        prev = df.iloc[-2]
                        row = df.iloc[-1]
                        if prev['close'] >= lv['sell_entry'] and row['close'] < lv['sell_entry']:
                            placed = True
                            pending_entries[key] = {'direction': 'Sell', 'next_index': len(df)}
                            log_trade(strategy_name, symbol, mode, capital, "pending_entry")
            elif strategy_name == '12_15_candle':
                lv = _levels_1215(symbol, dhan_token)
                if lv and px:
                    if px > lv['range_high']:
                        placed = True
                        # open trade long
                        active_trades[key] = {
                            'direction': 'Buy',
                            'entry_price': px,
                            'target': lv['buy_target'],
                            'stop': lv['buy_sl'],
                            'entry_time': now.strftime('%H:%M:%S'),
                            'qty': int((float(capital) or 0) / (px / 5)) if px else 1
                        }
                        log_trade(strategy_name, symbol, mode, capital, "entry", qty=active_trades[key].get('qty'))
                    elif px < lv['range_low']:
                        placed = True
                        active_trades[key] = {
                            'direction': 'Sell',
                            'entry_price': px,
                            'target': lv['sell_target'],
                            'stop': lv['sell_sl'],
                            'entry_time': now.strftime('%H:%M:%S'),
                            'qty': int((float(capital) or 0) / (px / 5)) if px else 1
                        }
                        log_trade(strategy_name, symbol, mode, capital, "entry", qty=active_trades[key].get('qty'))
            else:
                sd = date.today().strftime('%Y-%m-%d')
                res = analyze_gann_strategy(symbol, sd, sd, strategy_name, capital)
                tbl = res.get('gann_levels') or []
                if tbl and px:
                    today_str = date.today().strftime('%d-%b-%Y')
                    rows = [r for r in tbl if r.get('date') == today_str]
                    row45 = next((r for r in rows if r.get('degree') == '45'), None)
                    row15 = next((r for r in rows if r.get('degree') == '15'), None)
                    if strategy_name == '45' and row45:
                        b = float(row45.get('buy_level') or 0)
                        s = float(row45.get('sell_level') or 0)
                        bt1 = float(row45.get('buy_t1') or 0)
                        st1 = float(row45.get('sell_t1') or 0)
                        sl = float(row45.get('stop_loss') or 0)
                    elif strategy_name == 'combo' and row15 and row45:
                        b = float(row15.get('buy_level') or 0)
                        s = float(row15.get('sell_level') or 0)
                        bt1 = float(row45.get('buy_t1') or 0)
                        st1 = float(row45.get('sell_t1') or 0)
                        sl = float(row45.get('stop_loss') or 0)
                    else:
                        b = s = bt1 = st1 = sl = 0.0
                    if b and px >= b:
                        placed = True
                        active_trades[key] = {
                            'direction': 'Buy',
                            'entry_price': px,
                            'target': bt1,
                            'stop': sl,
                            'entry_time': now.strftime('%H:%M:%S'),
                            'qty': int((float(capital) or 0) / (px / 5)) if px else 1
                        }
                        log_trade(strategy_name, symbol, mode, capital, "entry", qty=active_trades[key].get('qty'))
                    elif s and px <= s:
                        placed = True
                        active_trades[key] = {
                            'direction': 'Sell',
                            'entry_price': px,
                            'target': st1,
                            'stop': sl,
                            'entry_time': now.strftime('%H:%M:%S'),
                            'qty': int((float(capital) or 0) / (px / 5)) if px else 1
                        }
                        log_trade(strategy_name, symbol, mode, capital, "entry", qty=active_trades[key].get('qty'))

            if placed:
                _update_saved_fields(strategy_name, symbol, mode, {"status": "Running"})

            # manage open trade exits and EOD close (15:15)
            if key in active_trades and px:
                t = active_trades[key]
                exit_reason = None
                exit_price = None
                if t['direction'] == 'Buy':
                    if px <= t['stop']:
                        exit_reason, exit_price = 'SL Hit', t['stop']
                    elif px >= t['target']:
                        exit_reason, exit_price = 'Target Hit', t['target']
                else:
                    if px >= t['stop']:
                        exit_reason, exit_price = 'SL Hit', t['stop']
                    elif px <= t['target']:
                        exit_reason, exit_price = 'Target Hit', t['target']

                ist_time = now.time()
                if exit_reason is None and ist_time >= _time(15, 15):
                    exit_reason, exit_price = 'EOD Close', px

                if exit_reason:
                    if mode == 'real':
                        url = "https://api.dhan.co/orders"
                        headers = {"Content-Type": "application/json", "access-token": dhan_token}
                        trx = "SELL" if t['direction'] == 'Buy' else "BUY"
                        sid = _security_id_for(symbol)
                        payload = {"transactionType": trx, "exchangeSegment": "NSE_EQ", "productType": "INTRADAY", "orderType": "MARKET", "validity": "DAY", "securityId": sid, "quantity": int(t.get('qty', 1)), "price": 0}
                        r = requests.post(url, headers=headers, json=payload)
                    diff = (exit_price - t['entry_price']) if t['direction'] == 'Buy' else (t['entry_price'] - exit_price)
                    qty = int(t.get('qty', 1))
                    pnl = diff * qty
                    if mode == 'real':
                        try:
                            pos_url = "https://api.dhan.co/v2/positions"
                            pos_headers = {"Content-Type": "application/json", "access-token": dhan_token}
                            pr = requests.get(pos_url, headers=pos_headers)
                            if pr.status_code == 200:
                                arr = pr.json()
                                for p in arr:
                                    if p.get('tradingSymbol') == symbol:
                                        pnl = float(p.get('realizedProfit', 0.0)) + float(p.get('unrealizedProfit', 0.0))
                                        break
                        except Exception:
                            pass
                    log_trade(strategy_name, symbol, mode, capital, f"exit:{exit_reason}", pnl=pnl, qty=t.get('qty'))
                    active_trades.pop(key, None)
                    _update_saved_fields(strategy_name, symbol, mode, {"status": "Stopped"})

            time.sleep(10)

    except Exception as e:
        print("❌ Error:", e)
    finally:
        log_trade(strategy_name, symbol, mode, capital, "stopped")
        running_strategies.pop(key, None)
        strategy_threads.pop(key, None)


# -----------------------------
# 🔹 Flask Routes
# -----------------------------
 


@deploy_bp.route('/start_strategy', methods=['POST'])
def start_strategy():
    data = request.json
    strategy_name = data.get('strategy')
    symbol = data.get('symbol')
    capital = data.get('capital')
    mode = data.get('mode')
    dhan_token = data.get('dhan_token', None) or session.get('access_token')

    key = f"{strategy_name}_{symbol}_{mode}"
    if key in running_strategies:
        return jsonify({"success": False, "message": "Strategy already running."})

    thread = threading.Thread(target=execute_strategy, args=(strategy_name, symbol, capital, mode, dhan_token), daemon=True)
    strategy_threads[key] = thread
    thread.start()

    _update_saved_fields(strategy_name, symbol, mode, {"status": "Running"})
    session['last_symbol'] = symbol
    try:
        session['last_security_id'] = _security_id_for(symbol)
    except Exception:
        session['last_security_id'] = None

    return jsonify({"success": True, "message": f"Started {strategy_name} on {symbol} in {mode} mode."})


@deploy_bp.route('/stop_strategy', methods=['POST'])
def stop_strategy():
    data = request.json
    key = f"{data.get('strategy')}_{data.get('symbol')}_{data.get('mode')}"
    found = False
    if key in running_strategies:
        running_strategies[key]["status"] = "stopped"
        found = True
    pending_entries.pop(key, None)
    active_trades.pop(key, None)
    _update_saved_fields(data.get('strategy'), data.get('symbol'), data.get('mode'), {"status": "Stopped"})
    return jsonify({"success": True, "message": "Stopped successfully." if found else "Marked stopped."})

@deploy_bp.route('/restart_strategy', methods=['POST'])
def restart_strategy():
    data = request.json
    strategy_name = data.get('strategy')
    symbol = data.get('symbol')
    mode = data.get('mode')
    capital = data.get('capital')
    dhan_token = data.get('dhan_token', None) or session.get('access_token')
    key = f"{strategy_name}_{symbol}_{mode}"
    if key in running_strategies and running_strategies[key].get('status') == 'running':
        return jsonify({"success": False, "message": "Strategy already running."})
    _update_saved_fields(strategy_name, symbol, mode, {"status": "Running"})
    thread = threading.Thread(target=execute_strategy, args=(strategy_name, symbol, capital, mode, dhan_token), daemon=True)
    strategy_threads[key] = thread
    thread.start()
    return jsonify({"success": True, "message": "Restarted."})

@deploy_bp.route('/start_saved_running', methods=['POST'])
def start_saved_running():
    started = []
    token = session.get('access_token')
    saved = _safe_load_list(SAVE_FILE)
    for s in saved:
        try:
            if (s.get('status') or 'Stopped') != 'Running':
                continue
            strategy_name = s.get('strategy')
            symbol = s.get('symbol')
            mode = s.get('mode')
            capital = s.get('capital')
            key = f"{strategy_name}_{symbol}_{mode}"
            if key in running_strategies:
                continue
            th = threading.Thread(target=execute_strategy, args=(strategy_name, symbol, capital, mode, token), daemon=True)
            strategy_threads[key] = th
            th.start()
            started.append(key)
        except Exception:
            continue
    return jsonify({"success": True, "started": started})


@deploy_bp.route('/running_strategies')
def get_running_strategies():
    mode_filter = request.args.get('mode')
    data = list(running_strategies.values())
    if mode_filter and mode_filter != "all":
        data = [d for d in data if d["mode"] == mode_filter]
    return jsonify(data)


@deploy_bp.route('/trade_logs')
def get_trade_logs():
    if not _is_trading_day():
        return jsonify([])
    with open(LOG_FILE, 'r') as f:
        logs = json.load(f)
    return jsonify(logs)

@deploy_bp.route('/live_trades')
def live_trades():
    if not _is_trading_day() or not _is_market_hours():
        return jsonify([])
    out = []
    for k, t in active_trades.items():
        sname, sym, m = k.split('_')
        out.append({
            'strategy': sname,
            'symbol': sym,
            'mode': m,
            'direction': t.get('direction'),
            'entry_price': t.get('entry_price'),
            'target': t.get('target'),
            'stop': t.get('stop'),
            'entry_time': t.get('entry_time'),
            'qty': t.get('qty')
        })
    return jsonify(out)


@deploy_bp.route('/save_strategy', methods=['POST'])
def save_strategy():
    payload = request.get_json(force=True)
    strategy_name = payload.get('strategy')
    symbol = payload.get('symbol')
    capital = payload.get('capital')
    mode = payload.get('mode')

    if not strategy_name or not symbol or not capital or not mode:
        return jsonify({"success": False, "message": "Missing fields"}), 400

    saved = _safe_load_list(SAVE_FILE)

    updated = False
    for s in saved:
        if s.get('strategy') == strategy_name and s.get('symbol') == symbol and s.get('mode') == mode:
            s['capital'] = capital
            if not s.get('status'):
                s['status'] = 'Stopped'
            updated = True
            break

    if not updated:
        saved.append({
            'strategy': strategy_name,
            'symbol': symbol,
            'capital': capital,
            'mode': mode,
            'status': 'Stopped'
        })

    with open(SAVE_FILE, 'w') as f:
        json.dump(saved, f, indent=2)

    return jsonify({"success": True, "message": "Strategy saved"})


@deploy_bp.route('/saved_strategies')
def saved_strategies():
    saved = _safe_load_list(SAVE_FILE)
    return jsonify(saved)

@deploy_bp.route('/delete_strategy', methods=['POST'])
def delete_strategy():
    payload = request.get_json(force=True)
    strategy_name = payload.get('strategy')
    symbol = payload.get('symbol')
    mode = payload.get('mode')

    if not strategy_name or not symbol or not mode:
        return jsonify({"success": False, "message": "Missing fields"}), 400

    saved = _safe_load_list(SAVE_FILE)
    new_saved = [s for s in saved if not (s.get('strategy') == strategy_name and s.get('symbol') == symbol and s.get('mode') == mode)]

    with open(SAVE_FILE, 'w') as f:
        json.dump(new_saved, f, indent=2)

    return jsonify({"success": True, "message": "Strategy deleted"})
def _fetch_dhan_candles(symbol=None, tok=None):
    try:
        if not tok:
            return None
        s = _security_id_for(symbol) if symbol else session.get('last_security_id')
        if not s:
            return None
        url = "https://api.dhan.co/v2/charts/intraday"
        payload = {
            "securityId": s,
            "exchangeSegment": "NSE_EQ",
            "instrument": "EQUITY",
            "resolution": 5,
            "period": "1D"
        }
        headers = {"Content-Type": "application/json", "access-token": tok}
        r = requests.post(url, headers=headers, json=payload)
        if r.status_code != 200:
            return None
        data = r.json()
        candles = data.get('candles') or data.get('data') or []
        if not candles:
            return None
        rows = []
        for c in candles:
            if isinstance(c, dict):
                dt = pd.to_datetime(c.get('time') or c.get('Datetime'))
                rows.append({
                    'Datetime': dt,
                    'open': float(c.get('open')),
                    'high': float(c.get('high')),
                    'low': float(c.get('low')),
                    'close': float(c.get('close'))
                })
            else:
                dt = pd.to_datetime(c[0], unit='s')
                rows.append({'Datetime': dt, 'open': float(c[1]), 'high': float(c[2]), 'low': float(c[3]), 'close': float(c[4])})
        df = pd.DataFrame(rows)
        df.sort_values('Datetime', inplace=True)
        return df
    except Exception:
        return None
