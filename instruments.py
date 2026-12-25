import gzip, json
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd
import requests

MASTER_URL = "https://assets.upstox.com/market-quote/instruments/exchange/complete.json.gz"
QUOTE_URL = "https://api.upstox.com/v2/market-quote/ltp"

# index name -> spot instrument key and the exchange its options trade on
INDEX_SPOT = {
    "NIFTY": "NSE_INDEX|Nifty 50",
    "BANKNIFTY": "NSE_INDEX|Nifty Bank",
    "MIDCPNIFTY": "NSE_INDEX|NIFTY MID SELECT",
    "SENSEX": "BSE_INDEX|SENSEX",
    "BANKEX": "BSE_INDEX|BANKEX",
}
INDEX_SEGMENT = {"NIFTY": "NSE_FO", "BANKNIFTY": "NSE_FO",
                 "MIDCPNIFTY": "NSE_FO", "SENSEX": "BSE_FO", "BANKEX": "BSE_FO"}


def load_master():
    response = requests.get(MASTER_URL, timeout=60)
    response.raise_for_status()
    data = json.loads(gzip.decompress(response.content))
    return pd.DataFrame(data)


def option_chain_table(master):
    """Keep only option contracts and add a readable expiry date."""
    opts = master[master["instrument_type"].isin(["CE", "PE"])].copy()
    opts = opts[opts["segment"].isin(["NSE_FO", "BSE_FO"])]
    opts["expiry_dt"] = pd.to_datetime(opts["expiry"], unit="ms").dt.date
    return opts


def fno_stock_names(opts):
    names = set(opts["underlying_symbol"].unique())
    return sorted(names - set(INDEX_SPOT))


def get_spot(token, keys):
    """Last traded price for a list of instrument keys."""
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    out = {}
    for i in range(0, len(keys), 400):
        chunk = keys[i:i + 400]
        r = requests.get(QUOTE_URL, headers=headers,
                         params={"instrument_key": ",".join(chunk)}, timeout=30)
        r.raise_for_status()
        for _, v in r.json()["data"].items():
            out[v["instrument_token"]] = v["last_price"]
    return out


def nearest_expiry(opts, name):
    today = datetime.now(ZoneInfo("Asia/Kolkata")).date()
    rows = opts[(opts["underlying_symbol"] == name) & (opts["expiry_dt"] >= today)]
    return None if rows.empty else rows["expiry_dt"].min()


def pick_strikes(opts, name, spot, n):
    """Return the n OTM calls and n OTM puts for the nearest expiry."""
    exp = nearest_expiry(opts, name)
    if exp is None:
        return []
    chain = opts[(opts["underlying_symbol"] == name) & (opts["expiry_dt"] == exp)]
    calls = chain[(chain["instrument_type"] == "CE") & (chain["strike_price"] > spot)]
    puts = chain[(chain["instrument_type"] == "PE") & (chain["strike_price"] < spot)]
    calls = calls.sort_values("strike_price").head(n)
    puts = puts.sort_values("strike_price", ascending=False).head(n)
    picked = []
    for _, r in pd.concat([calls, puts]).iterrows():
        picked.append({"underlying": name, "key": r["instrument_key"],
                       "symbol": r["trading_symbol"], "side": r["instrument_type"],
                       "strike": float(r["strike_price"]), "expiry": str(exp),
                       "lot": int(r.get("lot_size", 0) or 0)})
    return picked


def find_manual(opts, name, call_strike, put_strike):
    """Look up exact strikes the user typed in the dashboard."""
    exp = nearest_expiry(opts, name)
    chain = opts[(opts["underlying_symbol"] == name) & (opts["expiry_dt"] == exp)]
    picked = []
    for side, strike in (("CE", call_strike), ("PE", put_strike)):
        if not strike:
            continue
        row = chain[(chain["instrument_type"] == side) &
                    (chain["strike_price"] == float(strike))]
        if not row.empty:
            r = row.iloc[0]
            picked.append({"underlying": name, "key": r["instrument_key"],
                           "symbol": r["trading_symbol"], "side": side,
                           "strike": float(strike), "expiry": str(exp),
                           "lot": int(r.get("lot_size", 0) or 0)})
    return picked