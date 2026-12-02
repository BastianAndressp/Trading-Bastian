from typing import Literal
from pydantic import BaseModel, Field, SecretStr, model_validator


class StartBotRequest(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=6)
    interval: str = "5m"
    api_key: SecretStr
    api_secret: SecretStr

    strategy_mode: Literal["EMA_CROSS", "RSI"] = "EMA_CROSS"
    ema_fast: int = Field(default=20, ge=1, le=449)
    ema_slow: int = Field(default=50, ge=2, le=450)
    atr_period: int = Field(default=14, ge=2, le=450)
    rsi_period: int = Field(default=14, ge=2, le=450)
    rsi_oversold: float = Field(default=30, gt=0, lt=100)
    rsi_overbought: float = Field(default=70, gt=0, lt=100)
    rsi_sma_enabled: bool = False
    rsi_sma_period: int = Field(default=14, ge=2, le=450)
    rsi_sma_lookback: int = Field(default=20, ge=1, le=450)

    sl_method: Literal["ATR", "ROI"] = "ATR"
    sl_atr: float = Field(default=2.0, gt=0)
    sl_roi_pct: float = Field(default=20.0, gt=0)
    tp_r: float = Field(default=3.0, gt=0)
    tp_roi_pct: float = Field(default=60.0, gt=0)
    trail_callback_rate: float = Field(default=1.0, ge=0.1, le=20)
    exit_mode: Literal["TAKE_PROFIT", "TRAILING_STOP", "EMA_CROSS"] = "TAKE_PROFIT"

    filter_enabled: bool = True
    filter_period: int = Field(default=200, ge=2, le=450)
    direction_mode: Literal["BOTH", "LONG", "SHORT"] = "BOTH"
    breakeven_enabled: bool = False
    breakeven_trigger_r: float = Field(default=1.0, gt=0)
    risk_pct: float = Field(default=1.0, gt=0, le=5)
    margin_pct: float = Field(default=10.0, gt=0, le=100)

    @model_validator(mode="after")
    def validate_strategy(self):
        supported_symbols = {"DOGEUSDT", "SOLUSDT", "LINKUSDT", "BTCUSDT", "XRPUSDT", "ETHUSDT"}
        intervals = {"1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M"}
        if len(set(self.symbols)) != len(self.symbols) or any(s not in supported_symbols for s in self.symbols):
            raise ValueError("Selecciona símbolos válidos y sin duplicados.")
        if self.interval not in intervals:
            raise ValueError("Temporalidad no válida.")
        if self.ema_fast >= self.ema_slow:
            raise ValueError("EMA rápida debe ser menor que EMA lenta.")
        if max(self.ema_slow, self.filter_period, self.atr_period) > 450:
            raise ValueError("Los períodos EMA/ATR no pueden superar 450.")
        if not (0 < self.rsi_oversold < self.rsi_overbought < 100):
            raise ValueError("Se requiere 0 < sobreventa < sobrecompra < 100.")
        if self.rsi_sma_enabled and self.rsi_period + self.rsi_sma_period + self.rsi_sma_lookback > 450:
            raise ValueError("RSI + SMA RSI + ventana no pueden superar 450 velas.")
        if self.sl_method == "ROI" and self.sl_roi_pct <= 0:
            raise ValueError("Stop Loss ROI debe ser mayor que cero.")
        if self.exit_mode == "TAKE_PROFIT":
            if self.sl_method == "ROI" and self.tp_roi_pct <= 0:
                raise ValueError("Take Profit ROI debe ser mayor que cero.")
            if self.sl_method == "ATR" and self.tp_r <= 0:
                raise ValueError("Take Profit (R) debe ser mayor que cero.")
        return self

    def to_engine_config(self) -> dict:
        data = self.model_dump(exclude={"api_key", "api_secret"})
        data["api_key"] = self.api_key.get_secret_value().strip()
        data["api_secret"] = self.api_secret.get_secret_value().strip()
        data["symbols"] = list(data["symbols"])
        return data
