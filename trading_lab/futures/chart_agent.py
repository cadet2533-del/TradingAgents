"""A read-only computer-vision specialist for OHLCV chart evidence."""

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from trading_lab.futures.archive import START, minute

UP, DOWN, NEUTRAL = (70, 216, 171), (247, 118, 126), (149, 163, 183)
BACKGROUND, PANEL = (12, 17, 26), (20, 28, 41)
CANDLES, STEP, LEFT, TOP = 36, 27, 38, 48
HEIGHT, WIDTH = 184, 1040
DEFAULT_STAMP = "2026-03-16 12:00"


def draw_panel(panel, frame, width, symbol):
    draw = ImageDraw.Draw(panel)
    font = ImageFont.load_default(size=13)
    draw.text((LEFT, 13), f"{symbol} / {width} min", font=font, fill=(229, 238, 246))
    o, h, l, c, vol = frame[["open", "high", "low", "close", "volume"]].to_numpy().T
    if len(c) != CANDLES or not np.isfinite(frame.to_numpy()).all():
        return False
    low, high = min(l), max(h)
    span = max(high - low, high * 1e-8)
    peakvol = max(max(vol), 1e-9)

    def ordinate(value):
        return TOP + round((high - value) * 78 / span)

    for i, (opened, high, low, closed, scale) in enumerate(
        zip(o, h, l, c, vol, strict=True)
    ):
        x = LEFT + i * STEP
        color = UP if closed > opened else DOWN if closed < opened else NEUTRAL
        yopen, yclose = ordinate(opened), ordinate(closed)
        draw.line((x, ordinate(high), x, ordinate(low)), fill=color)
        draw.rectangle(
            (x - 3, min(yopen, yclose), x + 3, max(yopen, yclose)), fill=color
        )
        draw.rectangle(
            (x - 3, 159 - round(27 * scale / peakvol), x + 3, 159), fill=color
        )
    return True


def inspect_panel(panel):
    pixels = np.asarray(panel)
    geometry, volume = [], []
    for i in range(CANDLES):
        x = LEFT + STEP * i
        column = pixels[TOP:127, x - 3]
        vols = pixels[132:160, x - 3]
        observed = next(
            (
                (color, label)
                for color, label in ((UP, "up"), (DOWN, "down"), (NEUTRAL, "flat"))
                if np.any(np.all(column == color, axis=1))
            ),
            None,
        )
        if observed is None:
            raise ValueError(f"Missing candle body at position {i}")
        color, label = observed
        body = np.flatnonzero(np.all(column == color, axis=1))
        wick = np.flatnonzero(np.all(pixels[TOP:127, x] == color, axis=1))
        volume.append(int(np.count_nonzero(np.all(vols == color, axis=1))))
        geometry.append(
            {
                "direction": label,
                "body_pixels": len(body),
                "upper_wick_pixels": int(body[0] - wick[0]),
                "lower_wick_pixels": int(wick[-1] - body[-1]),
            }
        )
    last = geometry[-1]
    return {
        "up_candles": sum(c["direction"] == "up" for c in geometry),
        "down_candles": sum(c["direction"] == "down" for c in geometry),
        "last_three": [c["direction"] for c in geometry[-3:]],
        "last_candle": last,
        "last_volume_height": volume[-1],
        "median_volume_height": float(np.median(volume[:-1])),
        "wick_rejection_candidate": max(
            last["upper_wick_pixels"], last["lower_wick_pixels"]
        )
        > 2 * last["body_pixels"],
    }


def audit(width_bars, symbols, directory, stamp=DEFAULT_STAMP, *, preselected=False):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    by_symbol = {}
    cutoff = minute(stamp) - minute(START)
    font = ImageFont.load_default(size=17)
    for i, symbol in enumerate(symbols):
        combined = Image.new(
            "RGB", (WIDTH + 24, 54 + (HEIGHT + 8) * len(width_bars)), BACKGROUND
        )
        ImageDraw.Draw(combined).text(
            (18, 19),
            f"{symbol} USD-M | Closed before {stamp} UTC",
            fill=(229, 238, 246),
            font=font,
        )
        rows = []
        for j, (width, frames) in enumerate(width_bars.items()):
            # Last allowed bin ends at or before cutoff. No forecast-time candles enter the image.
            bounded = (
                frames[i]
                if preselected
                else frames[i].iloc[max(0, cutoff // width - CANDLES) : cutoff // width]
            )
            panel = Image.new("RGB", (WIDTH, HEIGHT), PANEL)
            ready = draw_panel(panel, bounded, width, symbol)
            row = {
                "timeframe_minutes": width,
                "as_of_utc": f"{stamp} UTC",
                "status": "incomplete",
            }
            if ready:
                evidence = inspect_panel(panel)
                truth = int((bounded.close > bounded.open).sum())
                if evidence["up_candles"] != truth:
                    raise ValueError(
                        "Chart-agent audit did not reproduce the rendered candle directions"
                    )
                row.update(status="complete", evidence=evidence)
            combined.paste(panel, (12, 54 + j * (HEIGHT + 8)))
            rows.append(row)
        name = f"{symbol.lower()}-chart.png"
        combined.save(directory / name, optimize=True)
        by_symbol[symbol] = {"image": f"charts/{name}", "panels": rows}
    return by_symbol
