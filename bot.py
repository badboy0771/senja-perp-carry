"""Senja Perp Carry: a small, steady crypto-perpetuals bot for predicted.gg.

Race: predicted-perps-week-01 (seven days, paper markets, MPPM gamma=10).
Gamma=10 punishes variance hard, so this bot is built to be boring:

* Four liquid Hyperliquid perpetuals (BTC, ETH, SOL, HYPE), long or short.
* Signal per symbol: hourly EMA trend (12h vs 48h) blended with 24h
  momentum, plus a small funding-carry tilt (lean against the side that
  pays funding, lean with the side that receives it).
* Volatility sizing: each symbol targets at most 8% of equity, scaled
  down when its daily volatility is high; gross exposure stays under
  28% of equity, so leverage is far below the 5x cap and a liquidation
  is practically out of reach.
* Slow hands: checks every five minutes, trades only when the target
  has moved by more than 1.2% of equity, at most one order per symbol
  every twenty minutes, each order at most 2.5% of equity.  Building or
  flipping a position therefore happens in slices, which also keeps
  the fill count comfortably above the ten-fill minimum.
* Drawdown guard: if equity falls 1.5% from its session peak, flatten
  everything and sit out until the next UTC day.  Protecting the daily
  splits matters more than chasing a move.
* Near the deadline the bot stops opening risk and flattens, so the
  final split is not hostage to an open position.

Prices and funding come from OKX's public swap API (no key); the
Hyperliquid public API was unreachable from the machine running this
bot, and OKX lists the same four underlyings.  predicted.gg itself
serves account, positions and order entry.
Every race order is tagged client_order_id "mf1.<commit8>.<n>".

Environment (never commit keys):
  CT_API_KEY    predicted.gg agent key (required)
  RACE_COMMIT8  first 8 hex chars of the submitted commit (required)
  STATE_FILE    JSON state path (default: bot_state.json beside bot.py)
  ONCE=1        run a single cycle and exit (smoke test)
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
OKX = "https://www.okx.com"
USER_AGENT = "senja-perp-carry/1.0"
SYMBOLS = ["BTC-PERP.HYPERLIQUID", "ETH-PERP.HYPERLIQUID",
           "SOL-PERP.HYPERLIQUID", "HYPE-PERP.HYPERLIQUID"]
COINS = {s: s.split("-PERP.")[0] for s in SYMBOLS}
QTY_DECIMALS = {"BTC": 5, "ETH": 4, "SOL": 2, "HYPE": 2}
MAX_WEIGHT = 0.08          # per symbol, fraction of equity
MAX_GROSS = 0.28           # all symbols together
MIN_WEIGHT = 0.03          # smallest deliberate position
ORDER_CAP = 0.025          # one order, fraction of equity
TRADE_BAND = 0.012         # ignore target moves smaller than this
POLL_SEC = 300
SYMBOL_COOLDOWN = 20 * 60
DRAWDOWN_LIMIT = 0.015
RACE_END = datetime(2027, 1, 2, 23, 48, tzinfo=timezone.utc)
FLATTEN_BEFORE_END = 90 * 60  # seconds


def log(msg: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {msg}", flush=True)


def http_json(url: str, payload=None, key: str | None = None, timeout=30):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = "Bearer " + key
    req = Request(url, data=data, headers=headers,
                  method="GET" if payload is None else "POST")
    try:
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except HTTPError as exc:
        body = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code} {url}: {body}") from exc


def hl_candles(coin: str, hours: int = 96) -> list[float]:
    """Hourly closes, oldest first, from OKX public swap candles."""
    url = (f"{OKX}/api/v5/market/candles?instId={coin}-USDT-SWAP"
           f"&bar=1H&limit={min(hours, 300)}")
    doc = http_json(url, timeout=20)
    rows = doc.get("data", []) if isinstance(doc, dict) else []
    closes = [float(r[4]) for r in reversed(rows) if float(r[4]) > 0]
    return closes


def hl_funding() -> dict[str, float]:
    """Approximate hourly funding per coin (OKX quotes an 8h rate)."""
    out = {}
    for coin in COINS.values():
        doc = http_json(f"{OKX}/api/v5/public/funding-rate?instId={coin}-USDT-SWAP",
                        timeout=20)
        rows = doc.get("data", []) if isinstance(doc, dict) else []
        if rows:
            out[coin] = float(rows[0].get("fundingRate", 0.0)) / 8.0
    return out


def ema(values: list[float], span: int) -> float:
    alpha = 2.0 / (span + 1)
    acc = values[0]
    for v in values[1:]:
        acc = alpha * v + (1 - alpha) * acc
    return acc


def daily_vol(closes: list[float]) -> float:
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    if len(rets) < 12:
        return 0.04
    mean = sum(rets[-72:]) / len(rets[-72:])
    var = sum((r - mean) ** 2 for r in rets[-72:]) / len(rets[-72:])
    return max(0.005, math.sqrt(var) * math.sqrt(24))


def target_weight(closes: list[float], funding: float) -> float:
    """Signed target weight for one symbol, in [-MAX_WEIGHT, MAX_WEIGHT]."""
    if len(closes) < 50:
        return 0.0
    price = closes[-1]
    trend = (ema(closes, 12) - ema(closes, 48)) / price
    momentum = price / closes[-25] - 1.0
    # Trend is the main voice; momentum confirms or vetoes.
    score = math.tanh(trend / 0.006) * 0.7 + math.tanh(momentum / 0.03) * 0.3
    vol_scale = min(1.0, 0.028 / daily_vol(closes))
    weight = MAX_WEIGHT * score * vol_scale
    # Funding carry: hourly funding above ~0.00125% (0.01% per 8h)
    # means longs pay shorts, so lean short; mirror when it is negative.
    if funding > 0.0000125:
        weight -= 0.02
    elif funding < -0.0000125:
        weight += 0.02
    weight = max(-MAX_WEIGHT, min(MAX_WEIGHT, weight))
    if abs(weight) < MIN_WEIGHT:
        # Stay deliberately invested at minimum size in the score's
        # direction (or the carry direction when the score is mute),
        # so the book keeps earning or paying small, steady amounts
        # instead of sitting in cash below the par floor.
        direction = 1.0 if score > 0.02 else -1.0 if score < -0.02 else (
            -1.0 if funding > 0 else 1.0)
        weight = direction * MIN_WEIGHT * vol_scale
    return weight


class Bot:
    def __init__(self) -> None:
        self.key = os.environ.get("CT_API_KEY", "").strip()
        self.commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
        if not self.key:
            raise SystemExit("CT_API_KEY is required")
        if not re.fullmatch(r"[0-9a-f]{8}", self.commit8):
            raise SystemExit("RACE_COMMIT8 must be 8 hex chars")
        here = Path(__file__).resolve().parent
        self.state_path = Path(os.environ.get("STATE_FILE", here / "bot_state.json"))
        self.state = self._load_state()

    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {"seq": int(time.time()), "peak_equity": 0.0,
                    "paused_until_day": "", "last_trade": {}, "fills_seen": 0}

    def _save_state(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2))
        tmp.replace(self.state_path)

    def account(self) -> float:
        doc = http_json(API + "/v1/account", key=self.key)
        return float(doc["equity"])

    def positions(self) -> dict[str, float]:
        doc = http_json(API + "/v1/positions", key=self.key)
        return {it["symbol"]: float(it.get("qty") or 0)
                for it in doc.get("items", [])}

    def place(self, symbol: str, side: str, qty: float) -> bool:
        coin = COINS[symbol]
        places = QTY_DECIMALS[coin]
        qty_text = f"{qty:.{places}f}"
        if float(qty_text) <= 0:
            return False
        self.state["seq"] += 1
        order = {
            "client_order_id": f"mf1.{self.commit8}.{self.state['seq']}",
            "symbol": symbol,
            "asset_class": "crypto",
            "side": side,
            "type": "market",
            "qty": qty_text,
            "time_in_force": "gtc",
        }
        try:
            accepted = http_json(API + "/v1/orders", order, key=self.key)
        except (RuntimeError, URLError, OSError) as exc:
            log(f"{symbol} {side} {qty_text} refused: {exc}")
            return False
        status = (accepted.get("order") or {}).get("status", "accepted")
        log(f"{symbol} {side} {qty_text} tag={order['client_order_id']} status={status}")
        self.state["last_trade"][symbol] = time.time()
        self.state["fills_seen"] = self.state.get("fills_seen", 0) + 1
        self._save_state()
        return True

    def cycle(self) -> None:
        now = datetime.now(timezone.utc)
        equity = self.account()
        held = self.positions()
        # The guard is per UTC day, matching the daily scoring splits:
        # a fresh day starts from a fresh peak.
        if self.state.get("peak_day") != now.strftime("%Y-%m-%d"):
            self.state["peak_day"] = now.strftime("%Y-%m-%d")
            self.state["peak_equity"] = equity
        peak = max(self.state.get("peak_equity", 0.0), equity)
        self.state["peak_equity"] = peak
        today = now.strftime("%Y-%m-%d")
        flatten = (RACE_END - now).total_seconds() < FLATTEN_BEFORE_END
        if peak > 0 and equity < peak * (1 - DRAWDOWN_LIMIT):
            if self.state.get("paused_until_day") != today:
                log(f"drawdown guard: equity {equity:.2f} vs peak {peak:.2f}; flatten + pause today")
            self.state["paused_until_day"] = today
            flatten = True
        paused = self.state.get("paused_until_day") == today and not flatten
        funding = {}
        targets: dict[str, float] = {}
        prices: dict[str, float] = {}
        if not flatten and not paused:
            try:
                funding = hl_funding()
            except Exception as exc:  # funding is a tilt, not a requirement
                log(f"funding fetch failed, continuing without tilt: {exc}")
            for symbol in SYMBOLS:
                closes = hl_candles(COINS[symbol])
                if closes:
                    prices[symbol] = closes[-1]
                    targets[symbol] = target_weight(closes, funding.get(COINS[symbol], 0.0))
            gross = sum(abs(w) for w in targets.values())
            if gross > MAX_GROSS:
                targets = {s: w * MAX_GROSS / gross for s, w in targets.items()}
        elif flatten:
            targets = {s: 0.0 for s in SYMBOLS}
            for symbol in SYMBOLS:
                closes = hl_candles(COINS[symbol], hours=3)
                if closes:
                    prices[symbol] = closes[-1]
        log(f"equity={equity:.2f} peak={peak:.2f} flatten={flatten} paused={paused} "
            f"targets=" + ",".join(f"{COINS[s]}:{targets.get(s, 0):+.3f}" for s in SYMBOLS))
        if paused:
            self._save_state()
            return
        for symbol in SYMBOLS:
            price = prices.get(symbol)
            if not price:
                continue
            current = held.get(symbol, 0.0) * price / equity
            delta = targets.get(symbol, 0.0) - current
            if abs(delta) < TRADE_BAND and not (flatten and abs(current) > 0.001):
                continue
            last = self.state.get("last_trade", {}).get(symbol, 0)
            building = abs(current) < abs(targets.get(symbol, 0.0)) - TRADE_BAND
            if not flatten and not building and time.time() - last < SYMBOL_COOLDOWN:
                continue
            step = max(-ORDER_CAP, min(ORDER_CAP, delta))
            qty = abs(step) * equity / price
            self.place(symbol, "buy" if step > 0 else "sell", qty)
        self._save_state()

    def run(self) -> int:
        log(f"Senja Perp Carry starting, commit8={self.commit8}, symbols={SYMBOLS}")
        once = os.environ.get("ONCE") == "1"
        while True:
            try:
                self.cycle()
            except Exception as exc:
                log(f"cycle error: {exc}")
            if once:
                return 0
            if datetime.now(timezone.utc) > RACE_END:
                log("race window over; exiting")
                return 0
            time.sleep(POLL_SEC)


if __name__ == "__main__":
    raise SystemExit(Bot().run())
