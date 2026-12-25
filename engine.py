class OptionState:
    def __init__(self, info, strat, trade=None, status="WATCHING",
                 day_low=None, first_tick=None):
        self.info = info
        self.hist_low = info["hist_low"]
        self.day_low = day_low
        self.first_tick = first_tick
        self.status = status
        self.trade = trade
        self.trig_mult = strat["trigger_multiple"]
        self.tgt_mult = strat["target_multiple"]
        self.skip_gap = strat.get("skip_gap", True)

    def reset_day(self):
        self.day_low = None
        self.first_tick = None
        if self.status == "SKIPPED":
            self.status = "WATCHING"

    @property
    def ref_low(self):
        if self.day_low is None:
            return self.hist_low
        return min(self.hist_low, self.day_low)

    @property
    def trigger_level(self):
        return self.ref_low * self.trig_mult

    def on_tick(self, price):
        """Process one price. Returns an event tuple or None."""
        if price is None or price <= 0:
            return None

        if self.first_tick is None:
            self.first_tick = price
            # gap rule: already past the trigger at the open means no live cross
            if (self.status == "WATCHING" and self.skip_gap
                    and price >= self.trigger_level):
                self.status = "SKIPPED"
                return ("SKIPPED", price)

        if self.status == "WATCHING":
            level = self.trigger_level          # level before this tick
            if self.day_low is None or price < self.day_low:
                self.day_low = price
            if price >= level:
                entry = level
                self.status = "TRIGGERED"
                self.trade = {
                    "key": self.info["key"], "underlying": self.info["underlying"],
                    "symbol": self.info["symbol"], "side": self.info["side"],
                    "ref_low": self.ref_low if self.ref_low < level else level / self.trig_mult,
                    "entry": entry,
                    "target": entry * self.tgt_mult,
                    "stop": level / self.trig_mult,
                }
                return ("ENTRY", self.trade)
            return None

        if self.status == "TRIGGERED" and self.trade:
            if price >= self.trade["target"]:
                self.status = "DONE"
                return ("TARGET", price)
            if price <= self.trade["stop"]:
                self.status = "DONE"
                return ("STOP", price)
        return None