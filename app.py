from flask import Flask, render_template, request, jsonify, send_file, redirect, session, url_for
import requests
import pandas as pd
from io import StringIO
from datetime import datetime, timedelta, time
import os
import json
from urllib.parse import quote
from screeners import screeners_bp # Import the blueprint from the screeners file
from deploy_strategy import deploy_bp
from back_test import analyze_12_15_candle, analyze_gann_strategy, analyze_ORB, STOCKS # Import backtesting functions

app = Flask(__name__)
app.secret_key = os.urandom(24)  # replace with a fixed key in production

# Register the blueprint from screeners.py
app.register_blueprint(screeners_bp)
app.register_blueprint(deploy_bp)

TOKEN_FILE = "dhan_token.json"

def save_token(token_data):
    with open(TOKEN_FILE, "w") as f:
        json.dump(token_data, f)

def load_token():
    if os.path.exists(TOKEN_FILE):
        with open(TOKEN_FILE, "r") as f:
            return json.load(f)
    return None

STOCKS = []
try:
    stocks_path = os.path.join('data', 'equity_stocks.json')
    with open(stocks_path, 'r') as f:
        STOCKS = json.load(f)
except Exception:
    STOCKS = []


# --- Load credentials from environment (.env optional) ---
ENV_FILE = ".env"

def _load_env():
    try:
        if os.path.exists(ENV_FILE):
            with open(ENV_FILE, "r") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    key = k.strip()
                    val = v.strip().strip('"').strip("'")
                    os.environ[key] = val
    except Exception:
        pass

_load_env()

API_KEY = os.getenv("DHAN_API_KEY", "")
API_SECRET = os.getenv("DHAN_API_SECRET", "")
CLIENT_ID = os.getenv("DHAN_CLIENT_ID", "")
REDIRECT_URI = os.getenv("DHAN_REDIRECT_URI", "http://127.0.0.1:5000/auth/callback")

PROGRESS = {}

def _env_missing_or_placeholder():
    placeholders = {"", "your_client_id", "your_api_key", "your_api_secret"}
    def is_ph(v):
        try:
            return v.strip().lower() in placeholders
        except Exception:
            return True
    missing = []
    if is_ph(CLIENT_ID):
        missing.append("DHAN_CLIENT_ID")
    if is_ph(API_KEY):
        missing.append("DHAN_API_KEY")
    if is_ph(API_SECRET):
        missing.append("DHAN_API_SECRET")
    return missing

@app.route("/")
def index():
    """Show homepage, display login status if available"""
    logged_in = "access_token" in session
    profile_name = session.get("profile_name")

    if not logged_in:
        token_data = load_token()
        if token_data and "access_token" in token_data:
            session["access_token"] = token_data["access_token"]
            session["profile_name"] = token_data.get("profile_name", "Trader")
            logged_in = True
            profile_name = session["profile_name"]

    available_balance = None
    today_pnl = 0.0
    today_qty = 0
    if logged_in:
        try:
            url = "https://api.dhan.co/v2/fundlimit"
            headers = {"Content-Type": "application/json", "access-token": session.get("access_token")}
            resp = requests.get(url, headers=headers)
            if resp.status_code == 401:
                clear_token()
            else:
                data = resp.json()
                available_balance = data.get("availabelBalance", 0.0)
        except Exception:
            available_balance = None

    # Aggregate today's P&L and qty from logs
    try:
        with open(os.path.join('data','trade_logs.json'), 'r') as f:
            logs = json.load(f) or []
        today_str = datetime.now().strftime('%Y-%m-%d')
        for l in logs:
            ts = (l.get('timestamp') or '')
            if ts.startswith(today_str):
                pnl = l.get('pnl')
                qty = l.get('qty') or 0
                if isinstance(pnl, (int,float)):
                    today_pnl += pnl
                if isinstance(qty, int):
                    today_qty += qty
    except Exception:
        pass

    return render_template("index.html", logged_in=logged_in, profile_name=profile_name, available_balance=available_balance, today_pnl=today_pnl, today_qty=today_qty)

def clear_token():
    if os.path.exists(TOKEN_FILE):
        os.remove(TOKEN_FILE)
    session.clear()

@app.route("/fund")
def fund():
    logged_in = "access_token" in session
    profile_name = session.get("profile_name")
    available_balance = None
    if logged_in:
        try:
            url = "https://api.dhan.co/v2/fundlimit"
            headers = {"Content-Type": "application/json", "access-token": session.get("access_token")}
            resp = requests.get(url, headers=headers)
            if resp.status_code == 401:
                clear_token()
            else:
                data = resp.json()
                available_balance = data.get("availableBalance", 0.0)
        except Exception as e:
            print(f"Error fetching fund limit: {e}")
            available_balance = None
    return render_template("index.html", logged_in=logged_in, profile_name=profile_name, available_balance=available_balance)
   

@app.route("/api/positions")
def get_positions():
    """Return current day positions from Dhan API"""
    access_token = session.get("access_token")
    if not access_token:
        return jsonify({"error": "Not logged in"}), 401

    try:
        url = "https://api.dhan.co/v2/positions"
        headers = {"Content-Type": "application/json", "access-token": access_token}
        resp = requests.get(url, headers=headers)
        
        if resp.status_code == 401:
            clear_token()
            return jsonify({"error": "Unauthorized: Please log in again."}), 401

        resp.raise_for_status()
        dhan_positions = resp.json()

        positions = []
        for pos in dhan_positions:
            if pos.get("exchangeSegment") != "NSE_EQ":
                quantity = pos.get("dayBuyQty", 0) or pos.get("daySellQty", 0)
               
            quantity = pos.get("buyQty", 0) or pos.get("sellQty", 0)

            # if quantity == 0:
            #     continue
            # quantity = pos.get("netQty", 0)
            net_pnl = pos.get("realizedProfit", 0.0) + pos.get("unrealizedProfit", 0.0)
            positions.append({
                "symbol": pos.get("tradingSymbol"),
                "quantity": quantity,
                "buy_price": pos.get("buyAvg"),
                "sell_price": pos.get("sellAvg"),
                "net_pnl": net_pnl
            })
        return jsonify({"positions": positions})

    except requests.exceptions.RequestException as e:
        return jsonify({"error": f"Error fetching positions from Dhan API: {str(e)}"}), 500
    except Exception as e:
        return jsonify({"error": f"An unexpected error occurred: {str(e)}"}), 500

@app.route("/api/orders")
def get_orders():
    """Return current day orders from Dhan API"""
    access_token = session.get("access_token")
    if not access_token:
        return jsonify({"error": "Not logged in"}), 401

    try:
        url = "https://api.dhan.co/v2/orders"
        headers = {"Content-Type": "application/json", "access-token": access_token}
        resp = requests.get(url, headers=headers)

        if resp.status_code == 401:
            clear_token()
            return jsonify({"error": "Unauthorized: Please log in again."}), 401

        resp.raise_for_status()
        dhan_orders = resp.json()

        orders = []
        for order in dhan_orders:
            orders.append({
                "order_id": order.get("orderId"),
                "symbol": order.get("tradingSymbol"),
                "type": order.get("transactionType"),
                "quantity": order.get("quantity"),
                "price": order.get("price"),
                "status": order.get("orderStatus")
            })
        return jsonify({"orders": orders})

    except requests.exceptions.RequestException as e:
        return jsonify({"error": f"Error fetching orders from Dhan API: {str(e)}"}), 500
    except Exception as e:
        return jsonify({"error": f"An unexpected error occurred: {str(e)}"}), 500

@app.route("/screener")
def screener():
    """Show screener page"""
    logged_in = "access_token" in session
    profile_name = session.get("profile_name")
    return render_template("screener.html", logged_in=logged_in, profile_name=profile_name)

@app.route("/deploy_strategy")
def deploy_strategy():
    """Show deploy strategy page"""
    logged_in = "access_token" in session
    profile_name = session.get("profile_name")
    return render_template("deploy_strategy.html", logged_in=logged_in, profile_name=profile_name, stocks=STOCKS)


@app.route("/back_test")
def back_test():
    """Show backtest page, display login status if available"""
    logged_in = "access_token" in session
    profile_name = session.get("profile_name")
    return render_template("back_test.html", logged_in=logged_in, profile_name=profile_name)


@app.route("/start_login")
def start_login():
    """Try existing Dhan session/token first; else start consent login."""
    try:
        tok = session.get("access_token")
        if not tok:
            td = load_token()
            tok = (td or {}).get("access_token")
        if tok:
            try:
                profile_resp = requests.get("https://api.dhan.co/v2/user-details", headers={"access-token": tok}, timeout=5)
                if profile_resp.status_code == 200:
                    profile_data = profile_resp.json()
                    session["access_token"] = tok
                    session["profile_name"] = profile_data.get("clientName", session.get("profile_name") or "Trader")
                    return redirect(url_for("index"))
            except Exception:
                pass

        missing = _env_missing_or_placeholder()
        if missing:
            return f"Missing or invalid environment values: {', '.join(missing)}", 500
        url = "https://auth.dhan.co/app/generate-consent"
        params = {"client_id": CLIENT_ID}
        headers = {"app_id": API_KEY, "app_secret": API_SECRET}
        resp = requests.post(url, params=params, headers=headers)
        resp.raise_for_status()
        data = resp.json()
        consentAppId = data.get("consentAppId")
        if not consentAppId:
            return f"Error: consentAppId not returned. Response: {data}", 400
        ru = quote(REDIRECT_URI, safe="")
        login_url = f"https://auth.dhan.co/login/consentApp-login?consentAppId={consentAppId}&redirect_uri={ru}"
        return redirect(login_url)
    except Exception as e:
        return f"Error generating consent: {str(e)}", 500


@app.route("/auth/callback")
def callback():
    """Exchange tokenId for accessToken and fetch profile"""
    tokenId = request.args.get("tokenId")
    if not tokenId:
        return "Error: tokenId missing from callback.", 400

    try:
        # Step 3: consume consent
        url = f"https://auth.dhan.co/app/consumeApp-consent?tokenId={tokenId}"
        headers = {"app_id": API_KEY, "app_secret": API_SECRET}
        resp = requests.post(url, headers=headers)
        resp.raise_for_status()
        data = resp.json()

        access_token = data.get("accessToken")
        dhan_client_id = data.get("dhanClientId")
        dhan_username = data.get("dhanClientName")

        if not access_token:
            return f"Error: accessToken not found. Response: {data}", 400

        # Save tokens to session
        session["access_token"] = access_token
        session["dhan_client_id"] = dhan_client_id

        # Fetch Dhan profile
        profile_url = "https://api.dhan.co/v2/user-details"
        profile_headers = {"access-token": access_token}
        profile_resp = requests.get(profile_url, headers=profile_headers)

        if profile_resp.status_code == 200:
            profile_data = profile_resp.json()
            profile_name = profile_data.get("clientName", "Trader")
            session["profile_name"] = profile_name
        else:
            session["profile_name"] = dhan_username

        # Save token to file for persistence
        save_token({"access_token": access_token, "profile_name": session["profile_name"]})

        return redirect(url_for("index"))

    except Exception as e:
        return f"Error consuming consent: {str(e)}", 500


@app.route("/logout")
def logout():
    """Confirm logout, then clear session and saved token so no auto-login occurs"""
    clear_token()
    return redirect(url_for("index"))


# ----------------------
# Trade Simulation with Re-Entry Logic
# ----------------------
@app.route('/analyze', methods=['POST'])
def analyze():
    try:
        data = request.get_json()
        stock = data.get('stock')
        start_date = data.get('from')
        end_date = data.get('to')
        mode = data.get('mode')
        capital = data.get('capital', 10000)

        if not stock or not start_date or not end_date or not mode:
            return jsonify({'error': 'Missing required parameters'}), 400

        print(f"🔍 Running backtest for mode: {mode}, stock: {stock}")

        job_id = data.get('job_id') or f"job_{int(datetime.now().timestamp())}"
        PROGRESS[job_id] = {'percent': 0}

        tok = session.get("access_token")
        def make_chunks(s, e):
            sd = datetime.strptime(s, '%Y-%m-%d')
            ed = datetime.strptime(e, '%Y-%m-%d')
            cur = sd
            out = []
            while cur <= ed:
                nxt = min(cur + timedelta(days=89), ed)
                out.append((cur.strftime('%Y-%m-%d'), nxt.strftime('%Y-%m-%d')))
                cur = nxt + timedelta(days=1)
            return out
        chunks = make_chunks(start_date, end_date)
        total = len(chunks)
        agg = {'results': [], 'equity_curve': [], 'gann_levels': []}
        running_capital = capital
        for i, (cs, ce) in enumerate(chunks, start=1):
            if mode == 'ORB':
                res = analyze_ORB(stock, cs, ce, running_capital, token=tok)
            elif mode == '12_15_candle':
                res = analyze_12_15_candle(stock, cs, ce, running_capital, token=tok)
            elif mode in ['45', 'combo']:
                res = analyze_gann_strategy(stock, cs, ce, mode, running_capital, token=tok)
            else:
                return jsonify({'error': f'Invalid mode: {mode}'}), 400
            if isinstance(res, dict) and res.get('error'):
                continue
            agg['results'].extend(res.get('results', []))
            agg['equity_curve'].extend(res.get('equity_curve', []))
            agg['gann_levels'].extend(res.get('gann_levels', []))
            pnl_key = 'pnl' if mode == 'ORB' else 'Profit (₹)'
            net = 0.0
            for r in res.get('results', []):
                try:
                    net += float(r.get(pnl_key) or 0)
                except Exception:
                    pass
            running_capital += net
            PROGRESS[job_id] = {'percent': int((i / total) * 100)}
        PROGRESS[job_id] = {'percent': 100}
        return jsonify(agg | {'job_id': job_id})

    except Exception as e:
        print("❌ Error:", e)
        return jsonify({'error': str(e)}), 500

@app.route('/analyze_progress')
def analyze_progress():
    job_id = request.args.get('job_id')
    if not job_id:
        return jsonify({'percent': 0})
    return jsonify(PROGRESS.get(job_id, {'percent': 0}))

@app.route('/bulk_back_test', methods=['POST'])
def bulk_back_test():
    try:
        data = request.get_json()
        start_date = data.get('from')
        end_date = data.get('to')
        mode = data.get('mode')
        capital = data.get('capital', 10000)
        tok = session.get('access_token')
        if not start_date or not end_date or not mode:
            return jsonify({'error': 'Missing required parameters'}), 400
        def make_chunks(s, e):
            sd = datetime.strptime(s, '%Y-%m-%d')
            ed = datetime.strptime(e, '%Y-%m-%d')
            cur = sd
            out = []
            while cur <= ed:
                nxt = min(cur + timedelta(days=89), ed)
                out.append((cur.strftime('%Y-%m-%d'), nxt.strftime('%Y-%m-%d')))
                cur = nxt + timedelta(days=1)
            return out
        chunks = make_chunks(start_date, end_date)
        summary = []
        details = []
        symbols = [s.get('SYMBOL') for s in STOCKS if s.get('SYMBOL')]
        for sym in symbols:
            wins = 0
            losses = 0
            for cs, ce in chunks:
                if mode == 'ORB':
                    res = analyze_ORB(sym, cs, ce, capital, token=tok)
                elif mode == '12_15_candle':
                    res = analyze_12_15_candle(sym, cs, ce, capital, token=tok)
                elif mode in ['45', 'combo']:
                    res = analyze_gann_strategy(sym, cs, ce, mode, capital, token=tok)
                else:
                    res = {'error': 'Invalid mode'}
                if isinstance(res, dict) and res.get('error'):
                    continue
                for r in res.get('results', []):
                    p = r.get('pnl') if mode == 'ORB' else r.get('Profit (₹)')
                    try:
                        val = float(p or 0)
                    except Exception:
                        val = 0.0
                    if val > 0:
                        wins += 1
                    elif val < 0:
                        losses += 1
                    row = dict(r)
                    row['Stock'] = sym
                    details.append(row)
            total = wins + losses
            win_pct = round((wins / total) * 100, 2) if total else 0.0
            summary.append({'stock': sym, 'wins': wins, 'losses': losses, 'win_pct': win_pct})
        return jsonify({'summary': summary, 'details': details})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# @app.route('/')
# def index():
#     return render_template('index.html')


@app.route('/export_csv', methods=['POST'])
def export_csv():
    data = request.json.get('results', [])
    df = pd.DataFrame(data)
    csv_data = StringIO()
    df.to_csv(csv_data, index=False)
    csv_data.seek(0)
    return send_file(
        csv_data,
        mimetype='text/csv',
        download_name='backtest_results.csv',
        as_attachment=True
    )


if __name__ == '__main__':
    app.run(debug=True)
