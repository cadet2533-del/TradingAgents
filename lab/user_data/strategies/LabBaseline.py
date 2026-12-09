from freqtrade.strategy import IStrategy
from pandas import DataFrame
import json
from pathlib import Path
from datetime import timezone
class LabBaseline(IStrategy):
    INTERFACE_VERSION = 3
    timeframe = "1h"
    can_short = False
    startup_candle_count = 200
    stoploss = -0.03
    minimal_roi = {"0": 0.06}
    position_adjustment_enable = False
    process_only_new_candles = True
    @property
    def protections(self):
        return [{"method":"CooldownPeriod","stop_duration_candles":4},
                {"method":"StoplossGuard","lookback_period_candles":24,"trade_limit":2,"stop_duration_candles":24,"only_per_pair":False}]
    def bot_start(self, **kwargs):
        if self.config.get("dry_run") is not True:
            raise RuntimeError("Paper only")
    def populate_indicators(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe["fast"] = dataframe.close.ewm(span=20, adjust=False).mean()
        dataframe["slow"] = dataframe.close.ewm(span=100, adjust=False).mean()
        return dataframe
    def populate_entry_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[(dataframe.fast > dataframe.slow) & (dataframe.fast.shift(1) <= dataframe.slow.shift(1)) & (dataframe.volume > 0), "enter_long"] = 1
        return dataframe
    def populate_exit_trend(self, dataframe: DataFrame, metadata: dict) -> DataFrame:
        dataframe.loc[(dataframe.fast < dataframe.slow) & (dataframe.volume > 0), "exit_long"] = 1
        return dataframe
class LabAgent(LabBaseline):
    def confirm_trade_entry(self, pair, order_type, amount, rate, time_in_force, current_time, entry_tag, side, **kwargs):
        if self.config.get("dry_run") is not True or side != "long" or amount * rate > 501:
            return False
        try:
            from datetime import datetime
            d = json.loads(Path("/freqtrade/user_data/approval.json").read_text())
            age = (current_time - datetime.fromisoformat(d["as_of"])).total_seconds()
            return 0 <= age <= 3600 and d["pairs"].get(pair) == "ALLOW"
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return False
