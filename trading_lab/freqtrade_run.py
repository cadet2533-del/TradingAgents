"""Run Freqtrade's actual backtest engine on local candles and spot metadata."""

from pathlib import Path

from ccxt import TICK_SIZE
from freqtrade.enums import RunMode
from freqtrade.exchange.binance import Binance
from freqtrade.optimize.backtesting import Backtesting

from trading_lab.settings import FEE, INITIAL, MIN_NOTIONAL, PAIRS, TIMEFRAME


class OfflineBinance(Binance):
    """Fixed simulation metadata. Backtests never require exchange REST access."""

    def reload_markets(self, *args, **kwargs):
        self._api.precisionMode = TICK_SIZE
        self._markets = {}
        for pair in PAIRS:
            base, quote = pair.split("/")
            self._markets[pair] = {
                "id": base + quote,
                "symbol": pair,
                "base": base,
                "quote": quote,
                "spot": True,
                "active": True,
                "type": "spot",
                "contract": False,
                "precision": {
                    "amount": 0.00001 if base == "BTC" else 0.001,
                    "price": 0.01,
                },
                "limits": {
                    "cost": {"min": MIN_NOTIONAL, "max": None},
                    "amount": {"min": None, "max": None},
                },
            }

    def create_order(self, *args, **kwargs):
        raise RuntimeError("The offline laboratory cannot route orders.")


def run_freqtrade(frames, start, end, workdir: Path):
    datadir = workdir / "candles"
    datadir.mkdir(parents=True, exist_ok=True)
    for pair, frame in frames.items():
        frame.to_feather(datadir / f"{pair.replace('/', '_')}-{TIMEFRAME}.feather")

    config = {
        "runmode": RunMode.BACKTEST,
        "dry_run": True,
        "dry_run_wallet": INITIAL,
        "stake_currency": "USDT",
        "stake_amount": "unlimited",
        "tradable_balance_ratio": 1.0,
        "max_open_trades": len(PAIRS),
        "trading_mode": "spot",
        "timeframe": TIMEFRAME,
        "fee": FEE,
        "exchange": {
            "name": "binance",
            "pair_whitelist": list(PAIRS),
            "pair_blacklist": [],
            "enable_ws": False,
        },
        "pairlists": [{"method": "StaticPairList"}],
        "entry_pricing": {"price_side": "same"},
        "exit_pricing": {"price_side": "same"},
        "strategy": "LabStrategy",
        "strategy_path": str(Path(__file__).parent / "strategies"),
        "datadir": datadir,
        "user_data_dir": workdir,
        "dataformat_ohlcv": "feather",
        "timerange": f"{int(start.timestamp())}-{int(end.timestamp()) - 1}",
        "backtest_cache": "none",
        "export": "none",
    }
    exchange = OfflineBinance(config)
    try:
        runner = Backtesting(
            config, exchange=exchange, progress_callback=lambda _: None
        )
        runner.start()
        result = runner.results["strategy"]["LabStrategy"]
        return {
            key: result[key]
            for key in (
                "total_trades",
                "final_balance",
                "profit_total_abs",
                "max_drawdown_account",
                "results_per_pair",
            )
        }
    finally:
        Backtesting.cleanup()
        exchange.close()
