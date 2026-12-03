import streamlit as st
import pandas as pd
import sqlite3
import json
import os
from datetime import datetime, timedelta
import pytz
from streamlit_autorefresh import st_autorefresh
import requests
import base64
import time
import yfinance as yf

# --- 1. AUTO REFRESH LOGIC (9 AM to 4 PM) ---
ist = pytz.timezone('Asia/Kolkata')
now_ist = datetime.now(ist)
is_weekday = now_ist.weekday() < 5 

market_open = now_ist.replace(hour=9, minute=0, second=0, microsecond=0)
market_close = now_ist.replace(hour=16, minute=0, second=0, microsecond=0)
is_market_hours = market_open <= now_ist <= market_close

if is_weekday and is_market_hours:
    st_autorefresh(interval=3600000, key="market_hours_refresh") # Refreshes every 1 hour

# --- 2. PAGE SETUP & UI ---
st.set_page_config(page_title="Opportunity Scanner", layout="wide", page_icon="🏛️")

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600;700&family=IBM+Plex+Mono:wght@400;500;600&display=swap');
    :root { --bg-app: #0A0D12; --bg-panel: #12161D; --border-hairline: #232A35; --text-primary: #E7EAEE; --text-secondary: #8891A0; --accent-gold: #C6992F; }
    .stApp { background-color: var(--bg-app); font-family: 'IBM Plex Sans', sans-serif; }
    [data-testid="stHeader"] { background-color: transparent; }
    .block-container { padding-top: 2rem; max-width: 1400px; }
    .omc-eyebrow { font-family: 'IBM Plex Mono', monospace; font-size: 0.72rem; letter-spacing: 0.18em; color: var(--accent-gold); text-transform: uppercase; margin-bottom: 0.3rem; }
    .omc-title { font-family: 'IBM Plex Sans', sans-serif; font-weight: 700; font-size: 2.05rem; color: var(--text-primary); margin: 0 0 0.35rem 0; }
    .omc-subtitle { font-family: 'IBM Plex Sans', sans-serif; font-size: 0.95rem; color: var(--text-secondary); margin-bottom: 1.1rem; }
    div[data-testid="stDataFrame"] { border: 1px solid var(--border-hairline); border-radius: 3px; }
    div[data-testid="stMetric"] { background-color: var(--bg-panel); border: 1px solid var(--border-hairline); border-radius: 5px; padding: 15px; }
    div[data-testid="stMetric"] label { color: var(--text-secondary) !important; font-family: 'IBM Plex Mono', monospace !important; }
    div[data-testid="stMetricValue"] { color: var(--accent-gold) !important; font-weight: 700 !important; }
    hr { border-color: var(--border-hairline) !important; }
    </style>
    """, unsafe_allow_html=True
)

if is_weekday and is_market_hours:
    st.success("🟢 Market is OPEN. Filtered companies will auto-refresh live prices every 1 hour.")
else:
    st.info("🔴 Market is CLOSED. Displaying pre-market static data.")

# --- 3. GITHUB PERSISTENCE ---
REPO = "AjayParekh/10_percent_opportunity_scanner"
TRACKER_FILE = "portfolio_history.db"
GITHUB_TOKEN = st.secrets.get("GITHUB_TOKEN", "")

def load_db_from_github():
    if not GITHUB_TOKEN: return
    url = f"https://api.github.com/repos/{REPO}/contents/{TRACKER_FILE}"
    headers = {"Authorization": f"token {GITHUB_TOKEN}", "Accept": "application/vnd.github.v3.raw"}
    res = requests.get(url, headers=headers)
    if res.status_code == 200:
        with open(TRACKER_FILE, "wb") as f:
            f.write(res.content)

def save_db_to_github():
    if not GITHUB_TOKEN: 
        st.warning("No GITHUB_TOKEN found. Data will not be saved permanently.")
        return False
    
    url = f"https://api.github.com/repos/{REPO}/contents/{TRACKER_FILE}"
    headers = {"Authorization": f"token {GITHUB_TOKEN}", "Accept": "application/vnd.github.v3+json"}
    
    res = requests.get(url, headers=headers)
    sha = res.json().get("sha") if res.status_code == 200 else None
    
    with open(TRACKER_FILE, "rb") as f:
        content = base64.b64encode(f.read()).decode("utf-8")
        
    data = {"message": "Streamlit Tracker Update", "content": content}
    if sha: data["sha"] = sha
        
    put_res = requests.put(url, headers=headers, json=data)
    return put_res.status_code in [200, 201]

load_db_from_github()

def init_tracker():
    conn = sqlite3.connect(TRACKER_FILE)
    conn.execute('''CREATE TABLE IF NOT EXISTS tracker (
        id INTEGER PRIMARY KEY AUTOINCREMENT, date_logged TEXT, ticker TEXT, 
        entry_price REAL, target_price REAL, status TEXT, days_active INTEGER, snapshot_json TEXT
    )''')
    try:
        conn.execute("ALTER TABLE tracker ADD COLUMN achieved_date TEXT")
    except sqlite3.OperationalError:
        pass 
    conn.commit()
    conn.close()

init_tracker()

# --- 4. DATA FETCHING ---
SNAPSHOT_DB = "market_snapshot.db"

def get_snapshot_data():
    if os.path.exists(SNAPSHOT_DB):
        conn = sqlite3.connect(SNAPSHOT_DB)
        try:
            df = pd.read_sql_query("SELECT * FROM daily_snapshot", conn)
            conn.close()
            df['pb_float'] = pd.to_numeric(df['pb'], errors='coerce').fillna(999.0)
            df = df.sort_values(by=['score', 'pb_float'], ascending=[False, True]).drop(columns=['pb_float'])
            return df
        except: return pd.DataFrame()
    return pd.DataFrame()

def get_tracker_data():
    conn = sqlite3.connect(TRACKER_FILE)
    df = pd.read_sql_query("SELECT * FROM tracker ORDER BY date_logged DESC", conn)
    conn.close()
    return df

@st.cache_data(ttl=300) 
def get_bulk_live_prices(tickers):
    if not tickers: return {}
    tickers_yf = [f"{t}.NS" for t in tickers]
    try:
        data = yf.download(tickers_yf, period="1d", progress=False)
        if 'Close' in data:
            close_prices = data['Close'].iloc[-1]
            return {t: float(close_prices[f"{t}.NS"]) for t in tickers if f"{t}.NS" in close_prices and pd.notna(close_prices[f"{t}.NS"])}
    except Exception:
        pass
    return {}

@st.cache_data(ttl=300) 
def get_live_price(ticker):
    try:
        stock = yf.Ticker(f"{ticker}.NS")
        hist = stock.history(period="1d")
        if not hist.empty:
            return float(hist['Close'].iloc[-1])
    except Exception:
        pass
    return None

# --- 5. APP HEADER ---
st.markdown('<div class="omc-eyebrow">Institutional Coverage · Data Matrix</div>', unsafe_allow_html=True)
st.markdown('<div class="omc-title">🏛️ Opportunity Scanner & Tracker</div>', unsafe_allow_html=True)
st.markdown('<div class="omc-subtitle">Scanning Top 5000 companies with Sector-Specific Scoring & Consistency Checks.</div>', unsafe_allow_html=True)

df = get_snapshot_data()
tab1, tab2 = st.tabs(["🎯 Live Scanner & 10% Engine", "📈 Performance Tracker"])

# --- 6. TAB 1: LIVE SCANNER ---
with tab1:
    if df.empty:
        st.error("Database not found. Please run the GitHub Action.")
    else:
        st.sidebar.markdown("### 🏭 Sector Filter")
        all_sectors = ["All Sectors"] + sorted(df['sector'].dropna().unique().tolist())
        selected_sector = st.sidebar.selectbox("Choose Sector", all_sectors)
        
        filtered_df = df if selected_sector == "All Sectors" else df[df['sector'] == selected_sector]

        top_100_tickers = filtered_df.head(100)['ticker'].tolist()
        live_prices = get_bulk_live_prices(top_100_tickers)

        filtered_df = filtered_df.copy()
        
        if 'group' not in filtered_df.columns:
            filtered_df['group'] = 'N/A'

        filtered_df['price'] = filtered_df.apply(lambda r: live_prices.get(r['ticker'], r['price']), axis=1)
        filtered_df['target'] = filtered_df['price'] * 1.10

        st.markdown(f"### 🎯 Top 3 Opportunities ({selected_sector})")
        top_3 = filtered_df.head(3)
        
        cols = st.columns(3)
        for idx, (_, row) in enumerate(top_3.iterrows()):
            current_price = row['price']
            target = row['target']
            stock_group = row.get('group', 'T') 
            
            with cols[idx]:
                st.metric(label=f"**{row['ticker']}** [{stock_group} Group] | {row['sector']}", value=f"₹{current_price:.2f}", delta=f"Target: ₹{target:.2f}")
                
                bv_display = row.get('book_value', 0.0)
                st.caption(f"**Score:** {row['score']}/18 | **P/B:** {row['pb']} | **BV:** ₹{bv_display:.2f} | **Drop:** {row['drop_52w']}")
                
                conn = sqlite3.connect(TRACKER_FILE)
                past_trades = pd.read_sql_query(
                    f"SELECT days_active FROM tracker WHERE status='Achieved' AND json_extract(snapshot_json, '$.score') BETWEEN {row['score']-2} AND {row['score']+2}", conn)
                conn.close()
                
                if not past_trades.empty:
                    st.info(f"🔮 **Historical Edge:** Similar setups took avg **{past_trades['days_active'].mean():.0f} days** to hit 10%.")
                else:
                    st.caption("🔮 *Not enough past data to predict timeframe.*")
                
                if st.button(f"💾 Track {row['ticker']}", key=f"btn_{row['ticker']}"):
                    snapshot = {
                        "score": int(row['score']), "pe": row['pe'], "pb": row['pb'], 
                        "book_value": bv_display, "roe": row['roe'], "drop_52w": row['drop_52w'],
                        "sector": row['sector'],
                        "group": stock_group
                    }
                    conn = sqlite3.connect(TRACKER_FILE)
                    c = conn.cursor()
                    c.execute("SELECT id FROM tracker WHERE ticker=? AND status='Pending'", (row['ticker'],))
                    if not c.fetchone():
                        c.execute("INSERT INTO tracker (date_logged, ticker, entry_price, target_price, status, snapshot_json) VALUES (date('now'), ?, ?, ?, 'Pending', ?)", 
                                  (row['ticker'], current_price, target, json.dumps(snapshot)))
                        conn.commit()
                        conn.close()
                        with st.spinner("Saving permanently to GitHub..."):
                            if save_db_to_github():
                                st.success(f"Saved {row['ticker']} to GitHub History!")
                            else:
                                st.error("Failed to save to GitHub. Check your token.")
                    else:
                        st.warning(f"You are already tracking {row['ticker']} (Pending).")
                        conn.close()

        st.markdown("<hr style='margin:1.5em 0;'>", unsafe_allow_html=True)
        st.markdown(f"### 📋 Full Scanned Matrix - {selected_sector} (Top 100)")
        
        cols_to_show = ['ticker', 'group', 'sector', 'price', 'pe', 'pb', 'book_value', 'roe', 'drop_52w', 'score']
        display_cols = [col for col in cols_to_show if col in filtered_df.columns]
        
        display_df = filtered_df[display_cols].head(100).copy()
        display_df = display_df.rename(columns={'group': 'Company Group', 'sector': 'Sector'})
        
        st.dataframe(display_df, use_container_width=True, hide_index=True)

# --- 7. TAB 2: PERFORMANCE TRACKER ---
with tab2:
    st.markdown("### 📈 Historical Performance")
    st.markdown("This table shows every stock you've ever tracked, including its exact metrics on the day you tracked it.")
    
    tracker_df = get_tracker_data()
    
    if tracker_df.empty:
        st.info("No picks saved yet. Go to the Live Scanner and click 'Track'.")
    else:
        # THE FIX: Added .drop_duplicates(subset=['ticker']) to prevent the ValueError
        df_dict = df.drop_duplicates(subset=['ticker']).set_index('ticker').to_dict('index') if not df.empty else {}
        
        display_rows = []
        for _, row in tracker_df.iterrows():
            live_price = get_live_price(row['ticker'])
            current_price = live_price if live_price else row['entry_price']
            
            days_active = (datetime.now() - datetime.strptime(row['date_logged'], "%Y-%m-%d")).days
            return_pct = ((current_price - row['entry_price']) / row['entry_price']) * 100 if row['entry_price'] > 0 else 0
            
            status_updated = False
            achieved_date = row.get('achieved_date') if pd.notna(row.get('achieved_date')) else None
            
            if current_price >= row['target_price'] and row['status'] == 'Pending':
                achieved_date = datetime.now().strftime("%Y-%m-%d")
                conn = sqlite3.connect(TRACKER_FILE)
                conn.execute("UPDATE tracker SET status='Achieved', days_active=?, achieved_date=? WHERE id=?", (days_active, achieved_date, row['id']))
                conn.commit()
                conn.close()
                status = "✅ Achieved!"
                status_updated = True
            else:
                status = "⏳ In Progress" if row['status'] == 'Pending' else row['status']
                
            if status == "✅ Achieved!" and not achieved_date:
                log_date = datetime.strptime(row['date_logged'], "%Y-%m-%d")
                achieved_date = (log_date + timedelta(days=int(row['days_active']))).strftime("%Y-%m-%d (Est)")
                
            # Calculate Achieved in days
            achieved_in_days = "-"
            if status == "✅ Achieved!":
                try:
                    clean_date = str(achieved_date).replace(" (Est)", "")
                    acc_dt = datetime.strptime(clean_date, "%Y-%m-%d")
                    log_dt = datetime.strptime(str(row['date_logged']), "%Y-%m-%d")
                    achieved_in_days = (acc_dt - log_dt).days
                except:
                    achieved_in_days = row['days_active']

            live_meta = df_dict.get(row['ticker'], {})
            
            try:
                snap = json.loads(row['snapshot_json'])
                entry_score = snap.get('score', 'N/A')
                entry_pe = snap.get('pe', 'N/A')
                entry_pb = snap.get('pb', 'N/A')
                entry_bv = snap.get('book_value', 'N/A')
                entry_roe = snap.get('roe', 'N/A')
                
                entry_group = snap.get('group')
                if not entry_group or entry_group == 'N/A': 
                    entry_group = live_meta.get('group', 'N/A')
                
                entry_sector = snap.get('sector')
                if not entry_sector or entry_sector == 'N/A': 
                    entry_sector = live_meta.get('sector', 'N/A')

            except:
                entry_score, entry_pe, entry_pb, entry_bv, entry_roe = 'N/A', 'N/A', 'N/A', 'N/A', 'N/A'
                entry_group, entry_sector = 'N/A', 'N/A'
                
            # EXACT COLUMN ORDER AS REQUESTED
            display_rows.append({
                "Ticker": row['ticker'],
                "Company Group": entry_group,
                "Sector": entry_sector,
                "Entry": f"₹{row['entry_price']:.2f}",
                "Target": f"₹{row['target_price']:.2f}",
                "Current": f"₹{current_price:.2f}",
                "Return": f"{return_pct:+.2f}%",
                "Date Logged": row['date_logged'],
                "Achieved Date": achieved_date if achieved_date else "-",
                "Days": days_active,
                "Achieved in Days": achieved_in_days, 
                "Status": status,
                "Entry Score": entry_score,
                "Entry P/E": entry_pe,
                "Entry P/B": entry_pb,
                "Entry BV": entry_bv,
                "Entry ROE": entry_roe
            })
            
        if status_updated:
            save_db_to_github()
            
        st.dataframe(pd.DataFrame(display_rows), use_container_width=True, hide_index=True)
        
    # --- DANGER ZONE TO CLEAR TRACKER ---
    st.markdown("<br><br>", unsafe_allow_html=True)
    st.markdown("---")
    st.markdown("### ⚠️ Danger Zone")
    st.markdown("If you want to start fresh and remove all test data, you can completely wipe your tracker history below. This will delete it from GitHub as well.")
    
    confirm_delete = st.checkbox("I understand this will permanently delete all historical tracking data.")
    
    if st.button("🗑️ Clear All Tracker History", disabled=not confirm_delete, type="primary"):
        conn = sqlite3.connect(TRACKER_FILE)
        conn.execute("DELETE FROM tracker")
        conn.commit()
        conn.close()
        
        with st.spinner("Erasing history from GitHub..."):
            if save_db_to_github():
                st.success("All tracker history cleared successfully! Reloading app...")
                time.sleep(2)
                st.rerun()
            else:
                st.error("Failed to update GitHub. Please check your GITHUB_TOKEN.")

# --- 8. MANUAL REFRESH ---
st.markdown("<hr style='margin:1.5em 0;'>", unsafe_allow_html=True)
if st.button("🔄 Force Refresh Now"):
    st.cache_data.clear()
    st.rerun()
