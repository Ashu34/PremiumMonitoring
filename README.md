# Upstox FNO Premium Monitor

Alert-only monitor for Indian F&O. It watches plus and minus N out of the money
call and put premiums on all F&O stocks and these indices: Nifty, Bank Nifty,
Midcap Select, Sensex, Bankex. When a premium doubles from its lowest value in
the lookback window, it sends a Telegram alert and tracks the trade to target
or stop loss. It does not place orders.

## Strategy

- Reference low = lowest of the last 7 days' daily lows and today's low so far.
- Trigger level = reference low x 2.
- Entry = trigger level, when the live price crosses it during the session.
- Target = entry x 2. Stop loss = reference low. Risk to reward is 1 to 2.
- Gap rule: if the first tick of the day is already above the trigger, the
  option is skipped for the day.
- Open trades stay active across market days and close only when their stop loss
  or target is reached. The first live price on a later day is checked against
  those same levels.
- The selected contracts are pinned through their expiry. After expiry the
  monitor selects a new pair using the automatic strike logic.

## Setup

1. Python 3.10 or newer.
2. pip install -r requirements.txt
3. Create an app at the Upstox developer portal and note the API key and
   secret. For local CLI login, set the redirect URI to
   http://127.0.0.1:5000/callback. For Streamlit Community Cloud, register the
   public URL of the deployed app instead.
4. Create a Telegram bot with BotFather and copy its token. Send the bot a
   message, then open https://api.telegram.org/bot<TOKEN>/getUpdates to read
   your chat id.
5. For command-line use, create a `.env` file with the Upstox and Telegram
   credentials. For Streamlit, use Streamlit secrets as described below.
6. Edit config.yaml if you want different strikes, lookback or multiples.

## Run

    streamlit run dashboard.py

The dashboard starts the monitor and its Upstox WebSocket feed in one
background thread. On first run each day, sign in to Upstox from the dashboard;
the access token is cached until the next day. To continue monitoring across
days, open the dashboard and sign in again when prompted so it can reconnect
with the new daily token. Do not also run `monitor.py` against the same
database while the dashboard monitor is running.

To run the monitor without Streamlit, start it separately:

    python monitor.py

## Streamlit Community Cloud

1. Deploy this project and select `dashboard.py` as the app's main file.
2. In the Upstox developer settings, register your app's public Streamlit URL
   (for example, `https://your-app.streamlit.app`) as its redirect URI.
3. Add the following values in the app's **Settings > Secrets**, replacing the
   example values. The redirect URI must exactly match the one registered at
   Upstox:

       [upstox]
       api_key = "your-api-key"
       api_secret = "your-api-secret"
       redirect_uri = "https://your-app.streamlit.app"

       [telegram]
       enabled = true
       bot_token = "your-telegram-bot-token"
       chat_id = "your-telegram-chat-id"

The app handles the Upstox redirect and runs the live feed in the Streamlit
server process. Streamlit Community Cloud can sleep or restart an app, and its
local filesystem is not durable. The SQLite database, token, and
`history_lows.json` cache can therefore be reset; use an always-on host and
persistent storage if uninterrupted monitoring or durable history is
required. Keep secrets out of source control.

For local Streamlit secrets, copy `.streamlit/secrets.toml.example` to
`.streamlit/secrets.toml`, set the redirect URI to
`http://localhost:8501`, and fill in the credentials. The secrets file is
ignored by Git.

## Strike refresh

The **Strike refresh** tab has buttons to refresh all F&O stocks, all indices,
or a single underlying. A single underlying can use automatic strike selection
or exact manual call/put strikes. These refreshes replace the pinned contracts;
any open trade on a contract that is replaced remains subscribed and monitored
until its stop or target is reached.

## Configuration

| Key | Meaning |
| --- | --- |
| otm_strikes | How many OTM strikes on each side |
| lookback_days | Days used for the reference low |
| trigger_multiple | Entry when price reaches low x this |
| target_multiple | Target as a multiple of entry |
| min_premium | Ignore options whose low is below this |
| skip_gap | Skip options that open above the trigger |
| include_fno_stocks | Add every F&O stock to the universe |
| exclude | Underlyings to leave out |
| history_cache | JSON file used to cache daily historical lows |

Historical daily lows are cached in `history_lows.json` and reused for the
same trading date and lookback setting. The cache refreshes on a new date or
when the lookback setting changes.

## Files

auth.py, instruments.py, history.py, engine.py, store.py, telegram_alert.py,
feed.py, monitor.py, dashboard.py, config.yaml.

## Known limits

- Test first outside market hours with Telegram disabled. Alerts then print
  to the terminal.
- Upstox field names and rate limits change. If the instrument master,
  historical candle or streamer calls fail, check the current Upstox API docs.
- Very cheap options trade in 0.05 steps, so a doubling can be one or two
  ticks. The min_premium setting filters most of that noise.
- Entry is recorded at the trigger level, but a real fill could be worse.
  Tracking results are a guide, not a backtest.
- Strikes stay pinned through expiry even if spot moves; use the dashboard's
  strike refresh controls when you want to recenter early.
- This is an alert tool, not financial advice.