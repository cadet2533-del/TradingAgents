"""One virtual basket per disjoint episode, minute liquidation marks and risk breaks."""

import numpy as np


def simulate(markets, rows, origin, mult=1, *, before_funding=False):
    equity = peak = day_open = 10_000.0
    dd = 0.0
    last_day = None
    locked = False
    halt = False
    ledger = []
    charges = dict(fees=0.0, spread=0.0, slippage=0.0, funding=0.0)
    gross = 0.0
    spread = mult * 0.0001
    slip = mult * 0.0002
    fee = mult * 0.0005

    def level(nav):
        nonlocal peak, dd, locked, halt
        peak = max(peak, nav)
        dd = max(dd, 1 - nav / peak)
        locked |= nav <= day_open * 0.98
        halt |= nav <= peak * 0.90

    for row in rows:
        side = {"buyers": 1, "sellers": -1, "mixed": 0}[row["flow"]]
        entry = row["t"] + mult
        end = entry + 30
        day = (entry + origin) // 1440
        if day != last_day:
            last_day = day
            day_open = equity
            locked = False
        if not side or locked or halt:
            continue
        before = equity
        live = [True, True]
        start = [m.data[entry, 0] for m in markets]
        unit = [0.15 * equity / p for p in start]
        stops = [p * (1 - side * 0.01) for p in start]
        legs = []

        def frictions(i, p, action):
            value = unit[i] * p
            return np.array(
                [
                    value * (1 + action * (spread + slip)) * fee,
                    value * spread,
                    value * slip,
                ]
            )

        def book(cost):
            nonlocal equity
            for name, v in zip(("fees", "spread", "slippage"), cost):
                charges[name] += v
            equity -= sum(cost)

        for i in range(2):
            book(frictions(i, start[i], side))

        def close(i, t, p, reason):
            nonlocal equity, gross
            gain = side * unit[i] * (p - start[i])
            equity += gain
            gross += gain
            book(frictions(i, p, -side))
            live[i] = False
            legs.append(
                dict(
                    asset=("BTC", "ETH")[i],
                    minute=t - entry,
                    reason=reason,
                    exit=float(p),
                )
            )

        def mark(t, col):
            return equity + sum(
                side * unit[i] * (m.data[t, col] - start[i])
                - sum(frictions(i, m.data[t, col], -side))
                for i, m in enumerate(markets)
                if live[i]
            )

        level(mark(entry, 0))
        for t in range(entry, end + 1):
            if not any(live):
                break
            open_day = (t + origin) // 1440
            if open_day != last_day:
                day_open = mark(t, 0)
                last_day = open_day
                locked = False
            for i, m in enumerate(markets):
                if not live[i]:
                    continue
                o, h, low = m.data[t, :3]
                gap = side * (o - stops[i]) <= 0
                hit = t < end and (low <= stops[i] if side == 1 else h >= stops[i])
                at_open = gap or t == end
                # Assign a settlement on the exit boundary, exclude one exactly at entry.
                left = np.searchsorted(
                    m.funding_ms, t * 60000, side="right" if t == entry else "left"
                )
                right = np.searchsorted(m.funding_ms, (t + 1) * 60000, side="left")
                for j in range(left, left if before_funding else right):
                    cost = side * unit[i] * (m.cum_funding[j + 1] - m.cum_funding[j])
                    at_boundary = m.funding_ms[j] == t * 60000
                    if at_boundary or (not at_open and (not hit or cost > 0)):
                        equity -= cost
                        charges["funding"] += cost
                if at_open or hit:
                    close(
                        i,
                        t,
                        o if at_open else stops[i],
                        "stop" if gap or hit else "time",
                    )
            level(mark(t, 3))
            if locked or halt:
                for i, m in enumerate(markets):
                    if live[i]:
                        close(i, t, m.data[t, 3], "risk")
                level(equity)
        ledger.append(
            dict(
                utc=row["utc"], side=side, pnl=equity - before, equity=equity, legs=legs
            )
        )
    assert np.isclose(equity, 10_000 + gross - sum(charges.values()))
    if before_funding:
        return dict(
            initial=10_000.0,
            balance_before_funding=equity,
            pnl_before_funding=equity - 10_000.0,
            drawdown_before_funding_pct=dd * 100,
            price_pnl=gross,
            fees=charges["fees"],
            spread=charges["spread"],
            slippage=charges["slippage"],
            funding=None,
            baskets=len(ledger),
            executions=ledger,
        )
    return dict(
        initial=10_000.0,
        final=equity,
        net_usdt=equity - 10_000,
        net_pct=(equity / 10_000 - 1) * 100,
        max_drawdown_pct=dd * 100,
        gross_usdt=gross,
        costs_usdt=charges,
        baskets=len(ledger),
        legs=len(ledger) * 2,
        halted=bool(halt),
        ledger=ledger,
    )
