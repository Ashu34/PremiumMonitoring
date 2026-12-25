import json
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo


class Store:
    def __init__(self, path):
        self.path = path
        with self._conn() as c:
            c.executescript("""
            CREATE TABLE IF NOT EXISTS watch (
                key TEXT PRIMARY KEY, underlying TEXT, symbol TEXT, side TEXT,
                strike REAL, expiry TEXT, hist_low REAL, day_low REAL,
                first_tick REAL, ltp REAL, status TEXT, updated TEXT);
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT, key TEXT, underlying TEXT,
                symbol TEXT, side TEXT, ref_low REAL, entry REAL, target REAL,
                stop REAL, opened TEXT, closed TEXT, exit_price REAL,
                result TEXT, max_price REAL, min_price REAL, trade_date TEXT);
            CREATE TABLE IF NOT EXISTS manual (
                underlying TEXT PRIMARY KEY, call_strike REAL, put_strike REAL);
            CREATE TABLE IF NOT EXISTS pinned_contracts (
                underlying TEXT PRIMARY KEY, expiry TEXT NOT NULL,
                contracts_json TEXT NOT NULL, mode TEXT NOT NULL,
                updated TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS refresh_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT NOT NULL,
                underlying TEXT, mode TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING',
                created TEXT NOT NULL);
            """)
            columns = {row["name"] for row in c.execute("PRAGMA table_info(watch)")}
            if "session_date" not in columns:
                c.execute("ALTER TABLE watch ADD COLUMN session_date TEXT")

    def _conn(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        return c

    def run(self, sql, args=()):
        with self._conn() as c:
            c.execute(sql, args)

    def query(self, sql, args=()):
        with self._conn() as c:
            return [dict(r) for r in c.execute(sql, args).fetchall()]

    def reset_watch(self):
        self.run("DELETE FROM watch")

    def add_watch(self, o):
        self.run("""INSERT OR REPLACE INTO watch
            (key, underlying, symbol, side, strike, expiry, hist_low, status, updated,
             session_date)
            VALUES (?,?,?,?,?,?,?,?,?,?)""",
                 (o["key"], o["underlying"], o["symbol"], o["side"], o["strike"],
                  o["expiry"], o["hist_low"], "WATCHING", self.now(), self.today()))

    def replace_watch(self, contracts):
        old_rows = {row["key"]: row for row in self.query("SELECT * FROM watch")}
        with self._conn() as c:
            c.execute("DELETE FROM watch")
            for contract in contracts:
                old = old_rows.get(contract["key"], {})
                c.execute("""INSERT INTO watch
                    (key, underlying, symbol, side, strike, expiry, hist_low,
                     day_low, first_tick, ltp, status, updated, session_date)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                          (contract["key"], contract["underlying"], contract["symbol"],
                           contract["side"], contract["strike"], contract["expiry"],
                           contract["hist_low"], contract.get("day_low", old.get("day_low")),
                           contract.get("first_tick", old.get("first_tick")),
                           old.get("ltp"), contract.get("status", old.get("status", "WATCHING")),
                           old.get("updated", self.now()),
                           contract.get("session_date", old.get("session_date", self.today()))))

    def update_watch(self, key, **f):
        sets = ", ".join(f"{k}=?" for k in f)
        self.run(f"UPDATE watch SET {sets}, updated=? WHERE key=?",
                 (*f.values(), self.now(), key))

    def pins(self):
        return {
            row["underlying"]: {
                "contracts": json.loads(row["contracts_json"]),
                "expiry": row["expiry"],
                "mode": row["mode"],
            }
            for row in self.query("SELECT * FROM pinned_contracts")
        }

    def set_pin(self, underlying, contracts, mode):
        if not contracts:
            return
        self.run("""INSERT OR REPLACE INTO pinned_contracts
            (underlying, expiry, contracts_json, mode, updated)
            VALUES (?,?,?,?,?)""",
                 (underlying, contracts[0]["expiry"],
                  json.dumps(contracts), mode, self.now()))

    def delete_pin(self, underlying):
        self.run("DELETE FROM pinned_contracts WHERE underlying=?", (underlying,))

    def request_refresh(self, scope, underlying=None, mode="auto"):
        self.run("""INSERT INTO refresh_requests (scope, underlying, mode, created)
            VALUES (?,?,?,?)""", (scope, underlying, mode, self.now()))

    def pending_refreshes(self):
        return self.query(
            "SELECT * FROM refresh_requests WHERE status='PENDING' ORDER BY id")

    def finish_refresh(self, request_id, success):
        status = "DONE" if success else "FAILED"
        self.run("UPDATE refresh_requests SET status=? WHERE id=?",
                 (status, request_id))

    def active_trades(self):
        return self.query("SELECT * FROM trades WHERE result='OPEN'")

    def reset_session_date(self, session_date):
        self.run("UPDATE watch SET day_low=NULL, first_tick=NULL, session_date=?",
                 (session_date,))

    def open_trade(self, t):
        self.run("""INSERT INTO trades (key, underlying, symbol, side, ref_low,
            entry, target, stop, opened, result, max_price, min_price, trade_date)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                 (t["key"], t["underlying"], t["symbol"], t["side"], t["ref_low"],
                  t["entry"], t["target"], t["stop"], self.now(), "OPEN",
                  t["entry"], t["entry"],
                  datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()))

    def update_trade_range(self, key, price):
        self.run("""UPDATE trades SET max_price=MAX(max_price,?),
            min_price=MIN(min_price,?) WHERE key=? AND result='OPEN'""",
                 (price, price, key))

    def close_trade(self, key, result, price):
        self.run("""UPDATE trades SET result=?, exit_price=?, closed=?
            WHERE key=? AND result='OPEN'""", (result, price, self.now(), key))

    def set_manual(self, underlying, call_strike, put_strike):
        self.run("INSERT OR REPLACE INTO manual VALUES (?,?,?)",
                 (underlying, call_strike, put_strike))

    def clear_manual(self, underlying):
        self.run("DELETE FROM manual WHERE underlying=?", (underlying,))

    def clear_manual_many(self, underlyings):
        if underlyings:
            placeholders = ",".join("?" for _ in underlyings)
            self.run(f"DELETE FROM manual WHERE underlying IN ({placeholders})",
                     tuple(underlyings))

    def manual_overrides(self):
        return {r["underlying"]: r for r in self.query("SELECT * FROM manual")}

    @staticmethod
    def now():
        return datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def today():
        return datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()