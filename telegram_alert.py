import requests


class Telegram:
    def __init__(self, cfg):
        t = cfg.get("telegram", {})
        self.on = t.get("enabled", False)
        self.token = t.get("bot_token")
        self.chat = t.get("chat_id")

    def send(self, text):
        if not self.on:
            print(text)
            return
        try:
            requests.post(
                f"https://api.telegram.org/bot{self.token}/sendMessage",
                data={"chat_id": self.chat, "text": text}, timeout=10)
        except Exception as e:
            print("Telegram failed:", e)

    def entry(self, t):
        self.send(
            f"ENTRY {t['symbol']}\n"
            f"Reference low: {t['ref_low']:.2f}\n"
            f"Entry: {t['entry']:.2f}\n"
            f"Target: {t['target']:.2f}\n"
            f"Stop loss: {t['stop']:.2f}")

    def exit(self, t, result, price):
        tag = "TARGET HIT" if result == "TARGET" else "STOP LOSS HIT"
        if result == "EXPIRED":
            tag = "CLOSED AT MARKET END"
        self.send(f"{tag} {t['symbol']}\n"
                  f"Entry {t['entry']:.2f}, exit {price:.2f}")