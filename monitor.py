import os, re, time, threading
from collections.abc import Mapping
from datetime import datetime
from zoneinfo import ZoneInfo
import yaml
from dotenv import load_dotenv

import auth, instruments as ins, history
from engine import OptionState
from store import Store
from telegram_alert import Telegram
from feed import Feed


def load_config(path="config.yaml", secret_values=None):
    load_dotenv()
    text = open(path).read()
    text = re.sub(r"\$\{(\w+)\}", lambda m: os.getenv(m.group(1), ""), text)
    cfg = yaml.safe_load(text)
    if secret_values is not None:
        for section in ("upstox", "telegram"):
            values = secret_values.get(section, {})
            if isinstance(values, Mapping):
                cfg.setdefault(section, {}).update(values)
    return cfg


class Monitor:
    def __init__(self, cfg=None, token=None):
        self.cfg = cfg or load_config()
        self.store = Store(self.cfg["database"])
        self.tg = Telegram(self.cfg)
        self.token = token if token is not None else auth.get_token(self.cfg)
        self.states = {}
        self.feed = None
        self.lock = threading.Lock()
        self.reconnect_requested = threading.Event()

    def update_token(self, token):
        if token != self.token:
            self.token = token
            self.reconnect_requested.set()

    # ---------- build the watch list ----------
    def build(self):
        s = self.cfg["strategy"]
        u = self.cfg["universe"]
        today = datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
        print("Loading instruments...")
        master = ins.load_master()
        opts = ins.option_chain_table(master)

        names = list(u["indices"])
        if u.get("include_fno_stocks"):
            names += ins.fno_stock_names(opts)
        names = [n for n in names if n not in u.get("exclude", [])]

        pins = self.store.pins()
        manual = self.store.manual_overrides()
        refresh_requests = set(getattr(self, "_refresh_underlyings", set()))
        refresh_names = {
            name for name in names
            if name in refresh_requests
            or name not in pins
            or pins[name]["expiry"] < today
        }
        spot_keys = self._spot_keys(master, sorted(refresh_names))
        spots = ins.get_spot(self.token, list(spot_keys.values()))
        contracts = []
        for n in names:
            if n not in refresh_names:
                contracts.extend(pins[n]["contracts"])
                continue
            spot_key = spot_keys.get(n)
            spot = spots.get(spot_key)
            if not spot:
                continue
            if n in manual:
                m = manual[n]
                selected = ins.find_manual(
                    opts, n, m["call_strike"], m["put_strike"])
            else:
                selected = ins.pick_strikes(opts, n, spot, s["otm_strikes"])
            contracts.extend(selected)

        print(f"Fetching {s['lookback_days']} day lows for {len(contracts)} options...")
        contracts = history.bulk_lows(
            self.token, contracts, s["lookback_days"],
            cache_path=self.cfg.get("history_cache", history.CACHE_FILE))
        contracts = [c for c in contracts if c["hist_low"] >= s["min_premium"]]

        for name in refresh_names:
            selected = [contract for contract in contracts
                        if contract["underlying"] == name]
            if selected:
                self.store.set_pin(
                    name, selected, "manual" if name in manual else "auto")
            else:
                self.store.delete_pin(name)

        old_watch = {row["key"]: row for row in self.store.query("SELECT * FROM watch")}
        by_key = {contract["key"]: contract for contract in contracts}
        option_rows = master.set_index("instrument_key", drop=False)
        for trade in self.store.active_trades():
            if trade["key"] in by_key:
                continue
            previous = old_watch.get(trade["key"])
            if previous:
                by_key[trade["key"]] = {
                    key: previous[key] for key in (
                        "key", "underlying", "symbol", "side", "strike", "expiry",
                        "hist_low")
                }
            elif trade["key"] in option_rows.index:
                row = option_rows.loc[trade["key"]]
                expiry = datetime.fromtimestamp(
                    row["expiry"] / 1000, ZoneInfo("Asia/Kolkata")).date().isoformat()
                by_key[trade["key"]] = {
                    "key": trade["key"], "underlying": trade["underlying"],
                    "symbol": trade["symbol"], "side": trade["side"],
                    "strike": float(row["strike_price"]), "expiry": expiry,
                    "hist_low": trade["ref_low"],
                }

        contracts = list(by_key.values())
        open_trades = {trade["key"]: trade for trade in self.store.active_trades()}
        today_rows = self.store.query("SELECT key, session_date FROM watch")
        session_dates = {row["key"]: row["session_date"] for row in today_rows}
        states = {}
        for contract in contracts:
            previous = old_watch.get(contract["key"], {})
            same_day = session_dates.get(contract["key"]) == today
            trade_row = open_trades.get(contract["key"])
            state_trade = None
            state_status = previous.get("status", "WATCHING")
            if trade_row:
                state_trade = {
                    key: trade_row[key] for key in (
                        "key", "underlying", "symbol", "side", "ref_low", "entry",
                        "target", "stop")
                }
                state_status = "TRIGGERED"
            day_low = previous.get("day_low") if same_day else None
            first_tick = previous.get("first_tick") if same_day else None
            if not trade_row and not same_day and state_status == "SKIPPED":
                state_status = "WATCHING"
            states[contract["key"]] = OptionState(
                contract, s, trade=state_trade, status=state_status,
                day_low=day_low, first_tick=first_tick)
            contract["day_low"] = day_low
            contract["first_tick"] = first_tick
            contract["status"] = state_status
            contract["session_date"] = today

        with self.lock:
            self.states = states
        self.store.replace_watch(contracts)
        print(f"Watching {len(contracts)} options")

    def _spot_keys(self, master, names):
        keys = dict(ins.INDEX_SPOT)
        eq = master[(master["segment"] == "NSE_EQ") & (master["instrument_type"] == "EQ")]
        lookup = dict(zip(eq["trading_symbol"], eq["instrument_key"]))
        for n in names:
            if n not in keys and n in lookup:
                keys[n] = lookup[n]
        return {n: keys[n] for n in names if n in keys}

    # ---------- live ticks ----------
    def on_price(self, key, price):
        with self.lock:
            st = self.states.get(key)
            if not st:
                return
            event = st.on_tick(price)
            self.store.update_watch(key, ltp=price, day_low=st.day_low,
                                    first_tick=st.first_tick, status=st.status)
            if st.trade:
                self.store.update_trade_range(key, price)
        if not event:
            return
        kind, data = event
        if kind == "ENTRY":
            self.store.open_trade(data)
            self.store.update_trade_range(key, price)
            self.tg.entry(data)
        elif kind in ("TARGET", "STOP"):
            result = "TARGET" if kind == "TARGET" else "STOP"
            self.store.close_trade(key, result, price)
            self.tg.exit(st.trade, result, price)

    # ---------- main loop ----------
    def run(self):
        self.build()
        self.feed = Feed(self.token, self.states.keys(), self.on_price)
        self.feed.start()
        self.tg.send(f"Monitor started with {len(self.states)} options.")
        current_day = self.store.today()
        while True:
            time.sleep(5)
            today = self.store.today()
            if today != current_day:
                current_day = today
                self.store.reset_session_date(today)
                with self.lock:
                    for state in self.states.values():
                        state.reset_day()
                for key, state in self.states.items():
                    self.store.update_watch(
                        key, day_low=None, first_tick=None, status=state.status)
                expired = {
                    name for name, pin in self.store.pins().items()
                    if pin["expiry"] < today
                }
                if expired:
                    self.store.clear_manual_many(sorted(expired))
                    self._refresh_underlyings = expired
                    self.build()
                    if self.feed:
                        self.feed.streamer.disconnect()
                    self.feed = Feed(self.token, self.states.keys(), self.on_price)
                    self.feed.start()
                    self._refresh_underlyings = set()

            if self.reconnect_requested.is_set():
                self.reconnect_requested.clear()
                if self.feed:
                    self.feed.streamer.disconnect()
                self.feed = Feed(self.token, self.states.keys(), self.on_price)
                self.feed.start()

            requests = self.store.pending_refreshes()
            if requests:
                refresh_names = set()
                auto_names = set()
                master = ins.load_master()
                opts = ins.option_chain_table(master)
                all_names = list(self.cfg["universe"]["indices"])
                if self.cfg["universe"].get("include_fno_stocks"):
                    all_names += ins.fno_stock_names(opts)
                stocks = set(all_names) - set(self.cfg["universe"]["indices"]) - set(self.cfg["universe"]["indices"])
                excluded = set(self.cfg["universe"].get("exclude", []))
                stocks.difference_update(excluded)
                for request in requests:
                    if request["scope"] == "stocks":
                        refresh_names.update(stocks)
                        auto_names.update(stocks)
                    elif request["scope"] == "indices":
                        indices = set(self.cfg["universe"]["indices"]) - excluded
                        refresh_names.update(indices)
                        auto_names.update(indices)
                    elif request["underlying"]:
                        refresh_names.add(request["underlying"])
                        if request["mode"] == "auto":
                            auto_names.add(request["underlying"])
                self.store.clear_manual_many(sorted(auto_names))
                self._refresh_underlyings = refresh_names
                try:
                    self.build()
                    for request in requests:
                        self.store.finish_refresh(request["id"], True)
                    if self.feed:
                        self.feed.streamer.disconnect()
                    self.feed = Feed(self.token, self.states.keys(), self.on_price)
                    self.feed.start()
                except Exception:
                    for request in requests:
                        self.store.finish_refresh(request["id"], False)
                    raise
                finally:
                    self._refresh_underlyings = set()


if __name__ == "__main__":
    Monitor().run()