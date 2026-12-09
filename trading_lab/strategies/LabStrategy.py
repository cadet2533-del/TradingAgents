"""Freqtrade baseline using the same closed-candle signals as the portfolio replay."""

from typing import ClassVar

from freqtrade.enums import RunMode, TradingMode
from freqtrade.strategy import IStrategy

from trading_lab.settings import FEE, STOP, TIMEFRAME, TRADE_RISK
from trading_lab.signals import signals


class LabStrategy(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = TIMEFRAME
    startup_candle_count = 50
    can_short = False
    stoploss = -STOP
    minimal_roi: ClassVar[dict] = {}
    position_adjustment_enable = False

    def __init__(self, config):
        if (
            config.get("runmode") != RunMode.BACKTEST
            or config.get("dry_run") is not True
            or config.get("trading_mode") != TradingMode.SPOT
        ):
            raise ValueError("LabStrategy only supports offline spot backtests.")
        super().__init__(config)

    def populate_indicators(self, dataframe, metadata):
        dataframe["lab_entry"], dataframe["lab_exit"] = signals(dataframe)
        return dataframe

    def populate_entry_trend(self, dataframe, metadata):
        dataframe["enter_long"] = dataframe["lab_entry"].astype(int)
        return dataframe

    def populate_exit_trend(self, dataframe, metadata):
        dataframe["exit_long"] = dataframe["lab_exit"].astype(int)
        return dataframe

    def custom_stake_amount(
        self,
        pair,
        current_time,
        current_rate,
        proposed_stake,
        min_stake,
        max_stake,
        leverage,
        entry_tag,
        side,
        **kwargs,
    ):
        loss_per_notional = (1 + FEE) - (1 - STOP) * (1 - FEE)
        stake = min(
            max_stake,
            self.wallets.get_total_stake_amount() * TRADE_RISK / loss_per_notional,
        )
        return 0 if min_stake and stake < min_stake else stake
