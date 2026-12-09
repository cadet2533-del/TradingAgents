"""Deterministic local model stub. No training or inference service is required."""


def score(frame):
    close = frame["close"]
    fast = close.rolling(12).mean()
    slow = close.rolling(48).mean()
    return 0.65 * (fast / slow - 1) + 0.35 * (close / close.shift(12) - 1)


def signals(frame):
    value = score(frame)
    enter = (value > 0.003) & (value.shift() <= 0.003)
    exit_ = (value < 0) & (value.shift() >= 0)
    return enter & (frame.volume > 0), exit_
