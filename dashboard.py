import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError
from streamlit_autorefresh import st_autorefresh

import auth
from monitor import Monitor, load_config
from store import Store

st.set_page_config(page_title="FNO Premium Monitor", layout="wide")
try:
    secret_values = st.secrets
except StreamlitSecretNotFoundError:
    secret_values = None
cfg = load_config(secret_values=secret_values)
store = Store(cfg["database"])
st_autorefresh(interval=1000, key="refresh")

st.title("FNO Premium Monitor")


@st.cache_resource
def _get_worker_state():
    return {"lock": threading.Lock(), "thread": None, "monitor": None,
            "error": None, "started_date": None}


def _start_monitor(token):
    state = _get_worker_state()
    with state["lock"]:
        thread = state["thread"]
        today = str(datetime.now(ZoneInfo("Asia/Kolkata")).date())
        if thread is not None and thread.is_alive():
            state["monitor"].update_token(token)
            return state
        can_restart = (thread is None or
                       (not thread.is_alive() and state["error"] is None
                        and state["started_date"] != today))
        if can_restart:
            monitor = Monitor(cfg=cfg, token=token)
            state["monitor"] = monitor
            state["error"] = None
            state["started_date"] = today

            def run_monitor():
                try:
                    monitor.run()
                except Exception as exc:
                    state["error"] = f"{type(exc).__name__}: {exc}"
                    raise

            thread = threading.Thread(
                target=run_monitor, name="premium-monitor", daemon=True)
            state["thread"] = thread
            thread.start()
    return state


def _upstox_token():
    code = st.query_params.get("code")
    if code:
        returned_state = st.query_params.get("state")
        if not auth.verify_oauth_state(returned_state, cfg):
            st.error("Upstox login could not be verified. Please sign in again.")
            st.stop()
        try:
            token = auth.exchange_code(code, cfg)
        except (KeyError, ValueError, requests.exceptions.RequestException) as exc:
            st.error(f"Upstox login failed: {exc}")
            st.stop()
        st.query_params.clear()
        return token

    token = auth.load_cached_token()
    if token:
        return token

    upstox = cfg["upstox"]
    if not all(upstox.get(key) for key in ("api_key", "api_secret", "redirect_uri")):
        st.error("Set the Upstox API key, API secret, and app redirect URI in Streamlit secrets.")
        st.stop()
    state = auth.create_oauth_state(cfg)
    st.info("Sign in to Upstox to start the live monitor.")
    st.link_button("Sign in to Upstox", auth.login_url(cfg, state))
    st.stop()


access_token = _upstox_token()

worker = _start_monitor(access_token)
if worker["error"]:
    st.error(f"Live monitor stopped with an error: {worker['error']}")
    if st.button("Retry monitor"):
        worker["error"] = None
        worker["thread"] = None
        st.rerun()
elif worker["thread"] and worker["thread"].is_alive():
    st.caption("Live monitor is running in the background; prices update from the Upstox WebSocket feed.")

watch = pd.DataFrame(store.query("SELECT * FROM watch"))
trades = pd.DataFrame(store.query("SELECT * FROM trades ORDER BY id DESC"))

# ---------- top numbers ----------
c1, c2, c3, c4 = st.columns(4)
c1.metric("Options watched", len(watch))
c2.metric("Open signals", 0 if trades.empty else int((trades["result"] == "OPEN").sum()))
if trades.empty:
    c3.metric("Targets hit", 0)
    c4.metric("Stops hit", 0)
else:
    c3.metric("Targets hit", int((trades["result"] == "TARGET").sum()))
    c4.metric("Stops hit", int((trades["result"] == "STOP").sum()))

tab_live, tab_trades, tab_manual = st.tabs(["Live watch", "Trades", "Strike refresh"])

# ---------- live watch ----------
with tab_live:
    if watch.empty:
        st.info("Waiting for the live monitor to load the instrument list.")
    else:
        mult = cfg["strategy"]["trigger_multiple"]
        target_mult = cfg["strategy"]["target_multiple"]
        watch["ref_low"] = watch[["hist_low", "day_low"]].min(axis=1)
        watch["trigger"] = watch["ref_low"] * mult
        watch["entry"] = float("nan")
        watch["stop"] = watch["ref_low"]
        watch["target"] = watch["trigger"] * target_mult
        open_trades = {trade["key"]: trade for trade in store.active_trades()}
        for index, row in watch.iterrows():
            trade = open_trades.get(row["key"])
            if trade:
                watch.at[index, "ref_low"] = trade["ref_low"]
                watch.at[index, "entry"] = trade["entry"]
                watch.at[index, "trigger"] = trade["entry"]
                watch.at[index, "stop"] = trade["stop"]
                watch.at[index, "target"] = trade["target"]
        watch["away_pct"] = ((watch["trigger"] - watch["ltp"]) / watch["trigger"] * 100).round(1)
        f1, f2, f3 = st.columns(3)
        under = f1.multiselect("Underlying", sorted(watch["underlying"].unique()))
        side = f2.multiselect("Side", ["CE", "PE"])
        stat = f3.multiselect("Status", sorted(watch["status"].unique()))
        if under:
            watch = watch[watch["underlying"].isin(under)]
        if side:
            watch = watch[watch["side"].isin(side)]
        if stat:
            watch = watch[watch["status"].isin(stat)]
        cols = ["underlying", "symbol", "side", "strike", "expiry", "hist_low",
                "day_low", "ref_low", "trigger", "entry", "stop", "target",
                "ltp", "away_pct", "status", "updated"]
        index_names = set(cfg["universe"]["indices"])
        index_watch = watch[watch["underlying"].isin(index_names)]
        stock_watch = watch[~watch["underlying"].isin(index_names)]
        st.subheader("Indices")
        if index_watch.empty:
            st.caption("No index options are currently being watched.")
        else:
            st.dataframe(index_watch[cols].sort_values("away_pct"),
                         use_container_width=True, height=350)
        st.subheader("F&O stocks")
        if stock_watch.empty:
            st.caption("No F&O stock options are currently being watched.")
        else:
            st.dataframe(stock_watch[cols].sort_values("away_pct"),
                         use_container_width=True, height=550)
        st.caption("away_pct is how far the live price is below the trigger. Closest first.")

# ---------- trades ----------
with tab_trades:
    if trades.empty:
        st.info("No triggers yet.")
    else:
        trades["best_move_pct"] = ((trades["max_price"] / trades["entry"] - 1) * 100).round(1)
        trades["worst_move_pct"] = ((trades["min_price"] / trades["entry"] - 1) * 100).round(1)
        live_prices = (watch[["key", "ltp"]].rename(columns={"ltp": "current_price"})
                       if not watch.empty else
                       pd.DataFrame(columns=["key", "current_price"]))
        trades = trades.merge(live_prices, on="key", how="left")
        cols = ["trade_date", "underlying", "symbol", "ref_low", "entry", "stop",
                "target", "current_price", "result", "exit_price",
                "best_move_pct", "worst_move_pct", "opened", "closed"]
        st.dataframe(trades[cols], use_container_width=True, height=500)
        closed = trades[trades["result"].isin(["TARGET", "STOP"])]
        if not closed.empty:
            win = (closed["result"] == "TARGET").mean() * 100
            st.write(f"Win rate on closed trades: {win:.1f}%")
        st.download_button("Download trades CSV", trades.to_csv(index=False), "trades.csv")

# ---------- manual strikes ----------
with tab_manual:
    st.write("Contracts stay fixed through expiry. Refreshing selects a new contract pair.")
    indices = list(cfg["universe"]["indices"])
    names = sorted(set(watch["underlying"].unique()) if not watch.empty else set())
    names = sorted(set(names) | set(indices))
    controls1, controls2 = st.columns(2)
    if controls1.button("Refresh all F&O stocks", use_container_width=True):
        store.request_refresh("stocks")
        st.success("Queued automatic strike refresh for all F&O stocks.")
    if controls2.button("Refresh all indices", use_container_width=True):
        store.request_refresh("indices")
        st.success("Queued automatic strike refresh for all indices.")

    m1, m2, m3 = st.columns(3)
    name = m1.selectbox("Refresh one underlying", names) if names else m1.text_input("Underlying")
    choice = m2.radio("Strike selection", ["Automatic", "Manual"], horizontal=True)
    active_manual = store.manual_overrides().get(name, {})
    call_strike = m3.number_input(
        "Call strike (0 to skip)", min_value=0.0, step=1.0,
        value=float(active_manual.get("call_strike") or 0.0))
    put_strike = st.number_input(
        "Put strike (0 to skip)", min_value=0.0, step=1.0,
        value=float(active_manual.get("put_strike") or 0.0))
    if st.button("Refresh this underlying") and name:
        if choice == "Manual":
            if not call_strike and not put_strike:
                st.error("Enter at least one manual strike.")
            else:
                store.set_manual(name, call_strike or None, put_strike or None)
                store.request_refresh("underlying", name, mode="manual")
                st.success(f"Queued manual strike refresh for {name}.")
        else:
            store.clear_manual(name)
            store.request_refresh("underlying", name, mode="auto")
            st.success(f"Queued automatic strike refresh for {name}.")
    current = store.manual_overrides()
    if current:
        st.write("Active manual overrides")
        st.dataframe(pd.DataFrame(current.values()))