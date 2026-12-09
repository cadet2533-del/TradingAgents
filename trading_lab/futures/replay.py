"""Minute-marked, cash-only simulations of linear USD-M LONG and SHORT positions."""

import math

import numpy as np
import pandas as pd
from numba import njit

INITIAL, RISK, MAX_POSITION, STOP = 10_000.0, 0.005, 0.18, 0.01
DAILY_LIMIT, DRAWDOWN, BOOK_RISK, PARTICIPATION = 0.02, 0.10, 0.015, 0.001
FEE, SLIP = 0.0005, 0.0002


@njit(cache=True)
def mark(cash, qty, direction, fills, prices, fee, slip):
    equity, gross = cash, 0.0
    for j in range(len(qty)):
        if direction[j] == 0:
            continue
        execution = prices[j] * (1 - direction[j] * slip)
        equity += qty[j] * (direction[j] * (execution - fills[j]) - fee * execution)
        gross += qty[j] * prices[j]
    return equity, gross


@njit(cache=True)
def close(
    cash,
    i,
    raw,
    qty,
    side,
    fills,
    balance_at_entry,
    counters_by_market,
    records,
    fee,
    slip,
):
    execution = raw * (1 - side[i] * slip)
    cost = qty[i] * execution * fee
    cash += side[i] * qty[i] * (execution - fills[i]) - cost
    pnl = side[i] * qty[i] * (execution - fills[i]) - cost + balance_at_entry[i]
    records[0] += 1
    records[1 if side[i] == 1 else 2] += 1
    records[3] += cost
    records[4] += qty[i] * abs(execution - raw)
    records[6] += qty[i] * execution
    if pnl > 0:
        records[7] += pnl
        records[9] += 1
    else:
        records[8] -= pnl
    counters_by_market[i, 0] += 1
    counters_by_market[i, 1] += pnl
    side[i] = 0
    return cash


@njit(cache=True)
def replay(prices, rates, votes, width, lo, hi, hold, fee, slip, delay, passive=False):
    symbols = prices.shape[0]
    qty = np.zeros(symbols)
    side = np.zeros(symbols, np.int8)
    fills = np.zeros(symbols)
    stops = np.zeros(symbols)
    planned = np.zeros(symbols)
    expiry = np.zeros(symbols, np.int64)
    accrued = np.zeros(symbols)
    current = np.full(symbols, np.nan)
    adverse = np.empty(symbols)
    lowpath = np.empty(symbols)
    counters = np.zeros(14)
    per_market = np.zeros((symbols, 2))
    days = np.empty((hi - lo) // 1440)
    cash = peak = previous = day_start = INITIAL
    maximum_dd, worst_day, max_exposure = 0.0, 0.0, 0.0
    day_locked = halted = False
    active = 0
    for t in range(lo, hi):
        if (t - lo) % 1440 == 0:
            day_start, day_locked = previous, False
        flags = t - delay
        has_vote = flags > lo and flags % width == 0 and (passive or t + hold < hi)
        if halted:
            for d in range((t - lo) // 1440, len(days)):
                days[d] = cash
            return cash, maximum_dd, worst_day, max_exposure, counters, per_market, days
        if not active and (not has_vote or day_locked):
            if (t - lo) % 1440 == 1439:
                days[(t - lo) // 1440] = cash
            previous = cash
            continue

        for j in range(symbols):
            o = prices[j, t, 0]
            if np.isfinite(o):
                current[j] = o
            if side[j] != 0 and rates[j, t] != 0:
                funding = -side[j] * qty[j] * current[j] * rates[j, t]
                cash += funding
                accrued[j] += funding
                counters[5] += funding
            if side[j] != 0 and np.isfinite(o):
                stopped = not passive and side[j] * (o - stops[j]) <= 0
                if stopped or t >= expiry[j]:
                    cash = close(
                        cash,
                        j,
                        o,
                        qty,
                        side,
                        fills,
                        accrued,
                        per_market,
                        counters,
                        fee,
                        slip,
                    )
                    counters[10] += stopped
                    active -= 1

        opening, gross = mark(cash, qty, side, fills, current, fee, slip)
        peak = max(peak, opening)
        daily_floor = day_start * (1 - DAILY_LIMIT)
        dd_floor = peak * (1 - DRAWDOWN)
        floor = max(daily_floor, dd_floor)
        maximum_dd = max(maximum_dd, (peak - opening) / peak)
        worst_day = max(worst_day, (day_start - opening) / day_start)
        max_exposure = max(max_exposure, gross / max(opening, 1e-12))
        if not day_locked and opening <= daily_floor:
            day_locked = True
            counters[11] += 1
        if opening <= dd_floor:
            halted = True
        if halted or day_locked or gross > opening:
            for j in range(symbols):
                if side[j] != 0:
                    cash = close(
                        cash,
                        j,
                        current[j],
                        qty,
                        side,
                        fills,
                        accrued,
                        per_market,
                        counters,
                        fee,
                        slip,
                    )
            active, opening, gross = 0, cash, 0.0

        if has_vote and not day_locked and not halted:
            reserved = 0.0
            for j in range(symbols):
                if side[j] != 0:
                    reserved += planned[j]
            for j in range(symbols):
                v = votes[j, flags // width - 1]
                raw = prices[j, t, 0]
                if v == 0 or side[j] != 0 or not np.isfinite(raw):
                    continue
                fill = raw * (1 + v * slip)
                stop = fill * (1 - v * STOP)
                stop_exec = stop * (1 - v * slip)
                risk_per_unit = abs(fill - stop_exec) + fee * (fill + stop_exec)
                notional = min(MAX_POSITION * opening, max(0.0, 0.98 * opening - gross))
                units = (
                    min(notional / fill, opening * RISK / risk_per_unit)
                    if not passive
                    else notional / fill
                )
                liquid = prices[j, t - 1, 4] * PARTICIPATION
                if not np.isfinite(liquid):
                    continue
                units = min(units, liquid)
                if not passive:
                    units = min(
                        units, max(0.0, opening * BOOK_RISK - reserved) / risk_per_unit
                    )
                if units * fill < 10:
                    continue
                planned[j] = units * risk_per_unit
                reserved += planned[j]
                counters[13] = max(counters[13], reserved / opening)
                qty[j], fills[j], stops[j], side[j] = units, fill, stop, v
                expiry[j] = hi if passive else t + hold
                entry_fee = qty[j] * fill * fee
                accrued[j] = -entry_fee
                cash -= entry_fee
                counters[3] += entry_fee
                counters[4] += qty[j] * abs(fill - raw)
                counters[6] += qty[j] * fill
                gross += qty[j] * raw
                active += 1

        if active:
            for j in range(symbols):
                point = prices[j, t, 2 if side[j] >= 0 else 1]
                if side[j] == 0 or not np.isfinite(point):
                    point = current[j]
                if side[j] != 0 and not passive and side[j] * (point - stops[j]) < 0:
                    point = stops[j]
                adverse[j] = point
            low, gross = mark(cash, qty, side, fills, adverse, fee, slip)
            if low <= floor or gross > low:
                safe, unsafe = 0.0, 1.0
                for _ in range(24):
                    x = (safe + unsafe) / 2
                    for j in range(symbols):
                        lowpath[j] = current[j] + x * (adverse[j] - current[j])
                    e, g = mark(cash, qty, side, fills, lowpath, fee, slip)
                    if e <= floor or g > e:
                        unsafe = x
                    else:
                        safe = x
                for j in range(symbols):
                    adverse[j] = current[j] + unsafe * (adverse[j] - current[j])
                low, gross = mark(cash, qty, side, fills, adverse, fee, slip)
                if low <= daily_floor and not day_locked:
                    counters[11] += 1
                    day_locked = True
                halted = low <= dd_floor
                for j in range(symbols):
                    if side[j] != 0:
                        cash = close(
                            cash,
                            j,
                            adverse[j],
                            qty,
                            side,
                            fills,
                            accrued,
                            per_market,
                            counters,
                            fee,
                            slip,
                        )
                active = 0
            elif not passive:
                for j in range(symbols):
                    if side[j] != 0 and side[j] * (adverse[j] - stops[j]) <= 0:
                        cash = close(
                            cash,
                            j,
                            stops[j],
                            qty,
                            side,
                            fills,
                            accrued,
                            per_market,
                            counters,
                            fee,
                            slip,
                        )
                        counters[10] += 1
                        active -= 1
            maximum_dd = max(maximum_dd, (peak - low) / peak)
            worst_day = max(worst_day, (day_start - low) / day_start)
            max_exposure = max(max_exposure, gross / max(low, 1e-12))
        for j in range(symbols):
            c = prices[j, t, 3]
            if np.isfinite(c):
                current[j] = c
            if side[j] != 0 and t == hi - 1:
                cash = close(
                    cash,
                    j,
                    current[j],
                    qty,
                    side,
                    fills,
                    accrued,
                    per_market,
                    counters,
                    fee,
                    slip,
                )
        previous, gross = mark(cash, qty, side, fills, current, fee, slip)
        peak = max(peak, previous)
        max_exposure = max(max_exposure, gross / max(previous, 1e-12))
        if halted:
            counters[12] = t
        if (t - lo) % 1440 == 1439:
            days[(t - lo) // 1440] = previous
    return cash, maximum_dd, worst_day, max_exposure, counters, per_market, days


def metrics(
    prices,
    rates,
    votes,
    width,
    lo,
    hi,
    hold,
    start,
    symbols,
    *,
    stress=False,
    passive=False,
):
    fee, slip, delay = (2 * FEE, 2 * SLIP, 1) if stress else (FEE, SLIP, 0)
    final, dd, worst, leverage, count, per_market, days = replay(
        prices,
        rates,
        np.ascontiguousarray(votes),
        width,
        lo,
        hi,
        hold,
        fee,
        slip,
        delay,
        passive,
    )
    stamps = pd.date_range(start, periods=len(days), freq="D")
    equity = pd.Series(days, index=stamps)
    months_end = equity.groupby(equity.index.to_period("M")).last()
    monthly = months_end / months_end.shift(fill_value=INITIAL) - 1
    daily = days / np.concatenate(([INITIAL], days[:-1])) - 1
    std = daily.std()
    standardized = (daily - daily.mean()) / std if std else None
    sharpe = math.sqrt(365) * daily.mean() / std if std else None
    return {
        "final_usdt": final,
        "net_return": final / INITIAL - 1,
        "max_drawdown": dd,
        "worst_day": worst,
        "max_gross_equity_ratio": leverage,
        "max_planned_book_risk_at_entry": count[13],
        "geometric_monthly_return": (final / INITIAL) ** (1 / len(monthly)) - 1
        if final > 0
        else -1.0,
        "profitable_month_fraction": float((monthly > 0).mean()),
        "annualized_daily_sharpe": sharpe,
        "daily_observations": len(daily),
        "daily_skew": float(np.mean(standardized**3)) if std else None,
        "daily_kurtosis": float(np.mean(standardized**4)) if std else None,
        "profit_factor": count[7] / count[8] if count[8] else None,
        "trades": int(count[0]),
        "long_trades": int(count[1]),
        "short_trades": int(count[2]),
        "fees_usdt": count[3],
        "slippage_usdt": count[4],
        "funding_pnl_usdt": count[5],
        "turnover_usdt": count[6],
        "win_fraction": count[9] / count[0] if count[0] else None,
        "stop_exits": int(count[10]),
        "daily_halts": int(count[11]),
        "drawdown_halt_minute": int(count[12]) if count[12] else None,
        "monthly_returns": {str(month): value for month, value in monthly.items()},
        "per_symbol": {
            s: {"trades": int(n), "net_usdt": pnl}
            for s, (n, pnl) in zip(symbols, per_market, strict=True)
        },
    }
