import upstox_client


class Feed:
    def __init__(self, token, keys, on_price):
        cfg = upstox_client.Configuration()
        cfg.access_token = token
        self.keys = list(keys)
        self.on_price = on_price
        self.streamer = upstox_client.MarketDataStreamerV3(
            upstox_client.ApiClient(cfg), self.keys, "ltpc")
        self.streamer.auto_reconnect(True, 5, 20)
        self.streamer.on("message", self._on_message)
        self.streamer.on("open", lambda *a: print("Feed connected"))
        self.streamer.on("error", lambda e: print("Feed error:", e))

    def _on_message(self, msg):
        feeds = msg.get("feeds", {})
        for key, f in feeds.items():
            try:
                ltp = f["fullFeed"]["marketFF"]["ltpc"]["ltp"]
            except KeyError:
                try:
                    ltp = f["ltpc"]["ltp"]
                except KeyError:
                    continue
            self.on_price(key, ltp)

    def start(self):
        self.streamer.connect()      # runs in its own thread