"""Cash-only portfolio replay; orders are arithmetic on historical candles."""

from dataclasses import dataclass
from math import fsum

import pandas as pd

from trading_lab.settings import (
    DAY_LIMIT,
    DRAWDOWN_LIMIT,
    FEE,
    INITIAL,
    MIN_NOTIONAL,
    PAIRS,
    STOP,
    TRADE_RISK,
)
from trading_lab.signals import signals


@dataclass(frozen=True)
class Position:
    opened: str
    price: float
    units: float
    cost: float
    planned_loss: float
    entry_equity: float
    fee: float
    slippage: float

    @property
    def stop(self):
        return self.price * (1 - STOP)

    def proceeds(self, price):
        return self.units * self.exit_fill(price) * (1 - self.fee)

    def exit_fill(self, price):
        return price * (1 - self.slippage)


class Portfolio:
    def __init__(self, *, fee=FEE, slippage=0.0, disable_underperformance=False):
        self.cash = INITIAL
        self.positions = {}
        self.trades = []
        self.events = []
        self.day = None
        self.day_start = INITIAL
        self.peak = INITIAL
        self.max_drawdown = 0.0
        self.worst_day = 0.0
        self.day_locked = False
        self.halted = False
        self.fee = fee
        self.slippage = slippage
        self.disable_underperformance = disable_underperformance
        self.disabled = None

    def equity(self, prices):
        return self.cash + sum(
            pos.proceeds(prices[pair]) for pair, pos in self.positions.items()
        )

    def new_day(self, stamp, previous_close_equity):
        day = stamp.date()
        if day != self.day:
            self.day = day
            self.day_start = previous_close_equity
            self.day_locked = False

    def risk_floor(self):
        return max(self.day_start * (1 - DAY_LIMIT), self.peak * (1 - DRAWDOWN_LIMIT))

    def buy(self, pair, stamp, prices):
        if self.day_locked or self.halted or self.disabled or pair in self.positions:
            return

        price = prices[pair] * (1 + self.slippage)
        equity = self.equity(prices)
        # Reserve risk for existing stops before committing cash to another position.
        floor = self.cash + sum(
            pos.proceeds(min(pos.stop, prices[symbol]))
            for symbol, pos in self.positions.items()
        )
        headroom = floor - self.risk_floor()
        unit_cost = price * (1 + self.fee)
        unit_stop = price * (1 - STOP) * (1 - self.slippage) * (1 - self.fee)
        unit_loss = unit_cost - unit_stop
        units = min(
            equity * TRADE_RISK / unit_loss,
            max(0, headroom) / unit_loss,
            self.cash / unit_cost,
        )
        if units * price < MIN_NOTIONAL:
            return

        cost = min(self.cash, units * unit_cost)
        self.cash -= cost
        self.positions[pair] = Position(
            stamp.isoformat(),
            price,
            units,
            cost,
            units * unit_loss,
            equity,
            self.fee,
            self.slippage,
        )

    def sell(self, pair, stamp, price, reason):
        position = self.positions.pop(pair)
        proceeds = position.proceeds(price)
        exit_fill = position.exit_fill(price)
        fees = position.units * (position.price + exit_fill) * self.fee
        self.cash += proceeds
        self.trades.append(
            {
                "pair": pair,
                "opened": position.opened,
                "closed": stamp.isoformat(),
                "entry": position.price,
                "exit": exit_fill,
                "quantity": position.units,
                "cost": position.cost,
                "planned_loss": position.planned_loss,
                "entry_equity": position.entry_equity,
                "pnl": proceeds - position.cost,
                "fees": fees,
                "reason": reason,
            }
        )
        if (
            self.disable_underperformance
            and self.disabled is None
            and reason != "end_of_range"
            and len(self.trades) >= 12
        ):
            recent = fsum(trade["pnl"] for trade in self.trades[-12:])
            if recent <= -0.02 * INITIAL:
                self.disabled = {
                    "time": stamp.isoformat(),
                    "net_pnl_last_12": recent,
                    "closed_trades": len(self.trades),
                }

    def flatten(self, stamp, prices, reason):
        for pair in list(self.positions):
            self.sell(pair, stamp, prices[pair], reason)

    def check_limits(self, stamp, prices, *, update_peak=False):
        equity = self.equity(prices)
        if update_peak:
            self.peak = max(self.peak, equity)
        drawdown = (self.peak - equity) / self.peak
        daily_loss = (self.day_start - equity) / self.day_start
        self.max_drawdown = max(self.max_drawdown, drawdown)
        self.worst_day = max(self.worst_day, daily_loss)

        reasons = []
        if not self.halted and drawdown >= DRAWDOWN_LIMIT - 1e-12:
            self.halted = True
            reasons.append("max_drawdown")
        if not self.day_locked and daily_loss >= DAY_LIMIT - 1e-12:
            self.day_locked = True
            reasons.append("daily_limit")
        for reason in reasons:
            self.events.append(
                {"time": stamp.isoformat(), "reason": reason, "equity": equity}
            )
        if reasons:
            self.flatten(stamp, prices, reasons[0])
        return equity

    def stress_candle(self, stamp, opening, lows):
        # Model a simultaneous linear move from the opens to the lows. Stops are
        # applied along the path. Only an opening gap can jump past a threshold.
        def prices_at(fraction):
            return {
                pair: max(
                    position.stop,
                    opening[pair] + (lows[pair] - opening[pair]) * fraction,
                )
                for pair, position in self.positions.items()
            }

        prices = prices_at(1)
        if self.positions and self.equity(prices) <= self.risk_floor():
            safe, unsafe = 0.0, 1.0
            for _ in range(40):
                middle = (safe + unsafe) / 2
                if self.equity(prices_at(middle)) <= self.risk_floor():
                    unsafe = middle
                else:
                    safe = middle
            prices = prices_at(unsafe)

        for pair, position in list(self.positions.items()):
            if prices[pair] <= position.stop:
                self.sell(pair, stamp, position.stop, "stop")
        return self.check_limits(stamp, prices)


def replay(
    frames,
    start,
    end,
    *,
    signals_by_pair=None,
    fee=FEE,
    slippage=0.0,
    disable_underperformance=False,
    entries_allowed=None,
):
    portfolio = Portfolio(
        fee=fee, slippage=slippage, disable_underperformance=disable_underperformance
    )
    close_equity = INITIAL
    equity_curve = []
    views = {}
    for pair in PAIRS:
        frame = frames[pair].copy()
        enter, exit_ = (
            signals(frame) if signals_by_pair is None else signals_by_pair[pair]
        )
        frame["enter"] = enter.shift(fill_value=False)
        frame["exit"] = exit_.shift(fill_value=False)
        views[pair] = frame.loc[(frame.date >= start) & (frame.date < end)].itertuples(
            index=False
        )

    for bars in zip(*views.values(), strict=True):
        candles = dict(zip(PAIRS, bars, strict=True))
        stamp = bars[0].date
        portfolio.new_day(stamp, close_equity)
        opening = {pair: bar.open for pair, bar in candles.items()}
        for pair, position in list(portfolio.positions.items()):
            if opening[pair] <= position.stop:
                portfolio.sell(pair, stamp, opening[pair], "gap_stop")
        portfolio.check_limits(stamp, opening, update_peak=True)

        for pair, bar in candles.items():
            if pair in portfolio.positions and bar.exit:
                portfolio.sell(pair, stamp, bar.open, "model_exit")
        if entries_allowed is None or entries_allowed(stamp):
            for pair, bar in candles.items():
                if bar.enter:
                    portfolio.buy(pair, stamp, opening)

        lows = {pair: bar.low for pair, bar in candles.items()}
        adverse_equity = portfolio.stress_candle(stamp, opening, lows)
        closing = {pair: bar.close for pair, bar in candles.items()}
        close_time = stamp + pd.Timedelta(hours=1)
        close_equity = portfolio.check_limits(stamp, closing, update_peak=True)
        if close_time == end:
            portfolio.flatten(end, closing, "end_of_range")
        equity_curve.append(
            {
                "time": close_time.isoformat(),
                "equity": close_equity,
                "intrabar_equity": adverse_equity,
                "cash": portfolio.cash,
                "open_positions": len(portfolio.positions),
                "daily_lock": portfolio.day_locked,
                "drawdown_lock": portfolio.halted,
            }
        )

    return {
        "final_equity": close_equity,
        "total_fees": fsum(trade["fees"] for trade in portfolio.trades),
        "strategy_disabled": portfolio.disabled,
        "max_drawdown": portfolio.max_drawdown,
        "worst_day": portfolio.worst_day,
        "trades": portfolio.trades,
        "risk_events": portfolio.events,
        "equity_curve": equity_curve,
    }
