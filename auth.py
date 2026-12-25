import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs, urlencode
from zoneinfo import ZoneInfo
import requests

TOKEN_FILE = "token.json"
AUTH_URL = "https://api.upstox.com/v2/login/authorization/dialog"
TOKEN_URL = "https://api.upstox.com/v2/login/authorization/token"


def load_cached_token():
    if os.path.exists(TOKEN_FILE):
        data = json.load(open(TOKEN_FILE))
        if data.get("date") == str(datetime.now(ZoneInfo("Asia/Kolkata")).date()):
            return data["access_token"]
    return None


def login_url(cfg, state=None):
    u = cfg["upstox"]
    params = {"client_id": u["api_key"], "redirect_uri": u["redirect_uri"],
              "response_type": "code"}
    if state:
        params["state"] = state
    return AUTH_URL + "?" + urlencode(params)


def create_oauth_state(cfg):
    """Create a signed, short-lived OAuth state that survives a new browser tab."""
    u = cfg["upstox"]
    issued_at = str(int(time.time()))
    nonce = secrets.token_urlsafe(24)
    payload = f"{issued_at}.{nonce}"
    signature = hmac.new(
        u["api_secret"].encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    return f"{payload}.{signature}"


def verify_oauth_state(state, cfg, max_age=600):
    """Verify OAuth state without relying on the originating Streamlit session."""
    if not isinstance(state, str):
        return False
    try:
        issued_at, nonce, signature = state.split(".", 2)
        timestamp = int(issued_at)
    except (ValueError, TypeError):
        return False
    now = int(time.time())
    if not nonce or timestamp > now + 60 or now - timestamp > max_age:
        return False
    payload = f"{issued_at}.{nonce}"
    expected = hmac.new(
        cfg["upstox"]["api_secret"].encode(), payload.encode(), hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(signature, expected)


def exchange_code(code, cfg):
    u = cfg["upstox"]
    r = requests.post(TOKEN_URL, data={
        "code": code, "client_id": u["api_key"],
        "client_secret": u["api_secret"],
        "redirect_uri": u["redirect_uri"],
        "grant_type": "authorization_code"},
        headers={"Accept": "application/json"})
    r.raise_for_status()
    token = r.json()["access_token"]
    temp_file = f"{TOKEN_FILE}.tmp"
    with open(temp_file, "w") as token_file:
        json.dump({"date": str(datetime.now(ZoneInfo("Asia/Kolkata")).date()),
                   "access_token": token}, token_file)
    os.replace(temp_file, TOKEN_FILE)
    return token


def _wait_for_code(port):
    box = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            q = parse_qs(urlparse(self.path).query)
            box["code"] = q.get("code", [None])[0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Login done. You can close this tab.")

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.handle_request).start()
    return server, box


def get_token(cfg):
    token = load_cached_token()
    if token:
        return token
    u = cfg["upstox"]
    port = int(urlparse(u["redirect_uri"]).port or 5000)
    server, box = _wait_for_code(port)
    webbrowser.open(login_url(cfg))
    print("Waiting for Upstox login in the browser...")
    while "code" not in box:
        pass
    server.server_close()
    return exchange_code(box["code"], cfg)