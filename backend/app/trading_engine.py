# -*- coding: utf-8 -*-
"""Motor del bot Binance USDⓈ-M Futures, desacoplado de la interfaz gráfica."""

# Motor EMA / RSI configurable + ATR | Binance USDⓈ-M Futures

import time, hmac, hashlib, math, requests, pandas as pd
from decimal import Decimal, ROUND_DOWN, ROUND_UP
from urllib.parse import urlencode
from datetime import datetime, timezone

BASE_URL = "https://fapi.binance.com"
AVAILABLE_SYMBOLS = ["DOGEUSDT", "SOLUSDT", "LINKUSDT", "BTCUSDT", "XRPUSDT", "ETHUSDT"]
VALID_INTERVALS = ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M"]
BOT_TAG = "EMA2050_"  # Solo se cancelan órdenes del propio bot con este prefijo.

# Los parámetros de estrategia se reciben desde la interfaz gráfica.
SL_ATR_MULT = 2.0
TP_R_MULT = 3.0
EMA_FAST = 20
EMA_SLOW = 50
ATR_PERIOD = 14
EMA_FILTER_ENABLED = True
EMA_FILTER_PERIOD = 200
RSI_PERIOD = 14
RSI_SMA_PERIOD = 14

class BinanceAPIError(RuntimeError):
    pass

class CriticalProtectionError(RuntimeError):
    pass

class BinanceFuturesREST:
    def __init__(self, api_key, api_secret):
        # Esta versión se conecta exclusivamente a Binance Futures REAL.
        self.api_key = api_key.strip()
        self.api_secret = api_secret.strip().encode("utf-8")
        self.session = requests.Session()
        self.session.headers.update({"X-MBX-APIKEY": self.api_key})
        self.time_offset_ms = 0
        self.sync_time()

    def sync_time(self):
        r = requests.get(BASE_URL + "/fapi/v1/time", timeout=10)
        r.raise_for_status()
        server_ms = int(r.json()["serverTime"])
        self.time_offset_ms = server_ms - int(time.time() * 1000)

    def server_now_ms(self):
        return int(time.time() * 1000) + self.time_offset_ms

    def request(self, method, path, params=None, signed=False):
        params = dict(params or {})
        for attempt in range(2 if signed else 1):
            p = dict(params)
            if signed:
                p["timestamp"] = self.server_now_ms()
                p["recvWindow"] = 10000
                query = urlencode(p, doseq=True)
                signature = hmac.new(self.api_secret, query.encode("utf-8"), hashlib.sha256).hexdigest()
                url = f"{BASE_URL}{path}?{query}&signature={signature}"
                response = self.session.request(method.upper(), url, timeout=12)
            else:
                response = self.session.request(method.upper(), BASE_URL + path, params=p, timeout=12)
            try:
                data = response.json()
            except Exception:
                response.raise_for_status()
                raise BinanceAPIError(f"Respuesta no JSON de Binance ({response.status_code}).")

            if signed and isinstance(data, dict) and data.get("code") == -1021 and attempt == 0:
                self.sync_time()
                continue
            if not response.ok or (isinstance(data, dict) and isinstance(data.get("code"), int) and data["code"] < 0):
                message = data.get("msg", str(data)) if isinstance(data, dict) else str(data)
                code = data.get("code", response.status_code) if isinstance(data, dict) else response.status_code
                raise BinanceAPIError(f"Binance API {code}: {message}")
            return data
        raise BinanceAPIError("No fue posible sincronizar el reloj con Binance.")

    def public(self, path, params=None):
        return self.request("GET", path, params, signed=False)

    def private(self, method, path, params=None):
        return self.request(method, path, params, signed=True)


def D(x):
    return Decimal(str(x))


def dec_str(x):
    return format(D(x).normalize(), "f")


def round_to_step(value, step, rounding=ROUND_DOWN):
    value, step = D(value), D(step)
    if step <= 0:
        return value
    return (value / step).to_integral_value(rounding=rounding) * step


def get_symbol_rules(client, requested_symbols):
    info = client.public("/fapi/v1/exchangeInfo")
    result = {}
    by_symbol = {s["symbol"]: s for s in info.get("symbols", [])}
    for symbol in requested_symbols:
        item = by_symbol.get(symbol)
        if not item or item.get("status") != "TRADING" or item.get("contractType") != "PERPETUAL" or item.get("quoteAsset") != "USDT":
            raise RuntimeError(f"{symbol} no aparece como contrato perpetuo USDT disponible para operar.")
        filters = {f["filterType"]: f for f in item.get("filters", [])}
        lot = filters.get("MARKET_LOT_SIZE") or filters.get("LOT_SIZE")
        if not lot or D(lot.get("stepSize", "0")) <= 0:
            lot = filters.get("LOT_SIZE")
        price_filter = filters.get("PRICE_FILTER")
        if not lot or not price_filter:
            raise RuntimeError(f"No se pudieron leer los filtros de cantidad/precio para {symbol}.")
        notional_filter = filters.get("NOTIONAL") or filters.get("MIN_NOTIONAL") or {}
        min_notional = notional_filter.get("minNotional", notional_filter.get("notional", "0"))
        result[symbol] = {
            "step": D(lot["stepSize"]),
            "min_qty": D(lot["minQty"]),
            "max_qty": D(lot.get("maxQty", "1e50")),
            "tick": D(price_filter["tickSize"]),
            "min_notional": D(min_notional or "0"),
        }
    return result


def get_closed_candles(client, symbol, interval, limit=500):
    rows = client.public("/fapi/v1/klines", {"symbol": symbol, "interval": interval, "limit": limit})
    now_ms = client.server_now_ms()
    rows = [r for r in rows if int(r[6]) < now_ms - 250]  # Solo velas completamente cerradas.
    if len(rows) < 60:
        raise RuntimeError(f"No hay suficientes velas cerradas para {symbol} ({interval}).")
    df = pd.DataFrame(rows, columns=["open_time", "open", "high", "low", "close", "volume", "close_time", "qav", "trades", "tbbav", "tbqav", "ignore"])
    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["open_time"] = pd.to_numeric(df["open_time"], errors="coerce").astype("int64")
    df = df.dropna(subset=["open", "high", "low", "close"]).reset_index(drop=True)
    required_bars = max(60, EMA_SLOW + 1, ATR_PERIOD + 1, (EMA_FILTER_PERIOD + 1) if EMA_FILTER_ENABLED else 0)
    if len(df) < required_bars:
        raise RuntimeError(f"Se requieren al menos {required_bars} velas cerradas para calcular los indicadores de {symbol}; llegaron {len(df)}.")
    df["ema_fast"] = df["close"].ewm(span=EMA_FAST, adjust=False).mean()
    df["ema_slow"] = df["close"].ewm(span=EMA_SLOW, adjust=False).mean()
    if EMA_FILTER_ENABLED:
        df["ema_filter"] = df["close"].ewm(span=EMA_FILTER_PERIOD, adjust=False).mean()
    prev_close = df["close"].shift(1)
    tr = pd.concat([
        df["high"] - df["low"],
        (df["high"] - prev_close).abs(),
        (df["low"] - prev_close).abs()
    ], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1/ATR_PERIOD, adjust=False).mean()

    # RSI de Wilder. La SMA opcional se calcula sobre la propia línea RSI.
    delta = df["close"].diff()
    gains = delta.clip(lower=0)
    losses = -delta.clip(upper=0)
    avg_gain = gains.ewm(alpha=1 / RSI_PERIOD, adjust=False, min_periods=RSI_PERIOD).mean()
    avg_loss = losses.ewm(alpha=1 / RSI_PERIOD, adjust=False, min_periods=RSI_PERIOD).mean()
    safe_avg_loss = avg_loss.replace(0, float("nan"))
    rs = avg_gain / safe_avg_loss
    rsi = 100 - (100 / (1 + rs))
    rsi = rsi.mask((avg_loss == 0) & (avg_gain > 0), 100.0)
    rsi = rsi.mask((avg_gain == 0) & (avg_loss > 0), 0.0)
    rsi = rsi.mask((avg_gain == 0) & (avg_loss == 0), 50.0)
    df["rsi"] = rsi
    df["rsi_sma"] = df["rsi"].rolling(RSI_SMA_PERIOD, min_periods=RSI_SMA_PERIOD).mean()
    return df


def crossed_signal(df, direction_mode="BOTH"):
    """Señal de entrada por cruce EMA, con filtro de tendencia y dirección permitida."""
    prev, cur = df.iloc[-2], df.iloc[-1]
    long_cross = prev["ema_fast"] <= prev["ema_slow"] and cur["ema_fast"] > cur["ema_slow"]
    short_cross = prev["ema_fast"] >= prev["ema_slow"] and cur["ema_fast"] < cur["ema_slow"]
    if long_cross:
        if direction_mode == "SHORT":
            return None
        if EMA_FILTER_ENABLED and cur["close"] <= cur["ema_filter"]:
            return None
        return "LONG"
    if short_cross:
        if direction_mode == "LONG":
            return None
        if EMA_FILTER_ENABLED and cur["close"] >= cur["ema_filter"]:
            return None
        return "SHORT"
    return None


def rsi_signal(df, oversold=30.0, overbought=70.0, use_sma_filter=False,
               sma_lookback=20):
    """Señal RSI sobre vela cerrada.

    Sin filtro SMA: detecta un giro local después de entrar en sobreventa/sobrecompra.
    Con filtro SMA: exige un cruce del RSI sobre/bajo su SMA y que el RSI haya
    visitado la zona extrema dentro de las últimas `sma_lookback` velas previas.
    """
    if len(df) < 3:
        return None
    prevprev, prev, cur = df.iloc[-3], df.iloc[-2], df.iloc[-1]
    prevprev_rsi = float(prevprev["rsi"])
    prev_rsi = float(prev["rsi"])
    cur_rsi = float(cur["rsi"])
    if not all(math.isfinite(x) for x in (prevprev_rsi, prev_rsi, cur_rsi)):
        return None

    if use_sma_filter:
        prev_sma = float(prev["rsi_sma"])
        cur_sma = float(cur["rsi_sma"])
        if not all(math.isfinite(x) for x in (prev_sma, cur_sma)):
            return None
        lookback = max(1, int(sma_lookback))
        recent_rsi = df["rsi"].iloc[max(0, len(df) - lookback - 1):-1].dropna()
        came_from_oversold = bool((recent_rsi < oversold).any())
        came_from_overbought = bool((recent_rsi > overbought).any())
        if prev_rsi <= prev_sma and cur_rsi > cur_sma and came_from_oversold:
            return "LONG"
        if prev_rsi >= prev_sma and cur_rsi < cur_sma and came_from_overbought:
            return "SHORT"
        return None

    # El RSI debe haber estado en zona extrema y mostrar un giro confirmado.
    if prev_rsi < oversold and prev_rsi < prevprev_rsi and cur_rsi > prev_rsi:
        return "LONG"
    if prev_rsi > overbought and prev_rsi > prevprev_rsi and cur_rsi < prev_rsi:
        return "SHORT"
    return None


def strategy_signal(df, cfg):
    """Selecciona la lógica de entrada configurada en la interfaz."""
    if cfg.get("strategy_mode", "EMA_CROSS") == "RSI":
        return rsi_signal(
            df,
            oversold=cfg.get("rsi_oversold", 30.0),
            overbought=cfg.get("rsi_overbought", 70.0),
            use_sma_filter=cfg.get("rsi_sma_enabled", False),
            sma_lookback=cfg.get("rsi_sma_lookback", 20),
        )
    return crossed_signal(df, cfg.get("direction_mode", "BOTH"))


def opposite_ema_cross(df, direction):
    """True cuando EMA rápida cruza contra la posición en una vela ya cerrada.

    No aplica el filtro EMA de tendencia: una posición LONG debe salir ante un
    cruce bajista, y una SHORT ante un cruce alcista, independientemente de EMA200.
    """
    prev, cur = df.iloc[-2], df.iloc[-1]
    if direction == "LONG":
        return prev["ema_fast"] >= prev["ema_slow"] and cur["ema_fast"] < cur["ema_slow"]
    if direction == "SHORT":
        return prev["ema_fast"] <= prev["ema_slow"] and cur["ema_fast"] > cur["ema_slow"]
    return False


def open_positions(client):
    data = client.private("GET", "/fapi/v3/positionRisk")
    return data if isinstance(data, list) else [data]


def active_positions_for(rows, symbol):
    return [p for p in rows if p.get("symbol") == symbol and abs(float(p.get("positionAmt", "0"))) > 0]


def open_algo_orders(client, symbol):
    data = client.private("GET", "/fapi/v1/openAlgoOrders", {"symbol": symbol, "algoType": "CONDITIONAL"})
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and data:
        return [data]
    return []


def cancel_bot_algo_orders(client, symbol, orders):
    for order in orders:
        client_id = str(order.get("clientAlgoId", ""))
        if client_id.startswith(BOT_TAG):
            client.private("DELETE", "/fapi/v1/algoOrder", {"symbol": symbol, "algoId": order.get("algoId")})
            print(f"[{symbol}] Orden condicional antigua del bot cancelada: {client_id}")


def get_available_balance(client):
    account = client.private("GET", "/fapi/v3/account")
    bal = account.get("availableBalance")
    if bal is None:
        raise RuntimeError("Binance no devolvió availableBalance en la cuenta de Futures.")
    return float(bal)


def get_mark_price(client, symbol):
    data = client.public("/fapi/v1/premiumIndex", {"symbol": symbol})
    return float(data["markPrice"])


def emergency_flatten(client, symbol, hedge_mode, desired_side=None):
    """Intenta cerrar la posición del bot; no modifica el apalancamiento."""
    try:
        time.sleep(0.25)
        rows = client.private("GET", "/fapi/v3/positionRisk", {"symbol": symbol})
        if not isinstance(rows, list):
            rows = [rows]
        positions = [p for p in rows if p.get("symbol") == symbol and abs(float(p.get("positionAmt", "0"))) > 0]
        if desired_side:
            positions = [p for p in positions if p.get("positionSide", "BOTH") == (desired_side if hedge_mode else "BOTH")]
        if not positions:
            # Confirma varias veces para no confundir un retraso de actualización con una posición cerrada.
            for _ in range(3):
                time.sleep(0.35)
                again = client.private("GET", "/fapi/v3/positionRisk", {"symbol": symbol})
                if not isinstance(again, list):
                    again = [again]
                positions = [p for p in again if p.get("symbol") == symbol and abs(float(p.get("positionAmt", "0"))) > 0]
                if desired_side and hedge_mode:
                    positions = [p for p in positions if p.get("positionSide") == desired_side]
                if positions:
                    break
            if not positions:
                return True
        for p in positions:
            amount = float(p["positionAmt"])
            qty = abs(amount)
            if qty <= 0:
                continue
            # Para Hedge Mode se usa la positionSide de la posición; en One-way se utiliza reduceOnly.
            pos_side = p.get("positionSide", "BOTH")
            if hedge_mode:
                close_side = "SELL" if pos_side == "LONG" else "BUY"
                params = {"symbol": symbol, "side": close_side, "type": "MARKET", "quantity": dec_str(qty), "positionSide": pos_side, "newOrderRespType": "RESULT", "newClientOrderId": f"EMA2050_EM_{int(time.time()*1000)}"}
            else:
                close_side = "SELL" if amount > 0 else "BUY"
                params = {"symbol": symbol, "side": close_side, "type": "MARKET", "quantity": dec_str(qty), "reduceOnly": "true", "newOrderRespType": "RESULT", "newClientOrderId": f"EMA2050_EM_{int(time.time()*1000)}"}
            client.private("POST", "/fapi/v1/order", params)
        time.sleep(0.4)
        check = client.private("GET", "/fapi/v3/positionRisk", {"symbol": symbol})
        if not isinstance(check, list):
            check = [check]
        return not active_positions_for(check, symbol)
    except Exception as e:
        print(f"🚨 CIERRE DE EMERGENCIA FALLÓ para {symbol}: {e}")
        return False


def close_managed_position_market(client, symbol, direction, hedge_mode):
    """Cierra por MARKET solo el lado administrado y confirma que quedó cerrado."""
    for attempt in range(3):
        rows = client.private("GET", "/fapi/v3/positionRisk", {"symbol": symbol})
        if not isinstance(rows, list):
            rows = [rows]

        positions = [p for p in rows
                     if p.get("symbol") == symbol
                     and abs(float(p.get("positionAmt", "0") or 0)) > 0]
        if hedge_mode:
            positions = [p for p in positions if p.get("positionSide") == direction]
        else:
            positions = [p for p in positions
                         if (float(p.get("positionAmt", "0") or 0) > 0) == (direction == "LONG")]

        if not positions:
            return True

        for index, position in enumerate(positions):
            amount = D(position.get("positionAmt", "0"))
            quantity = abs(amount)
            if quantity <= 0:
                continue

            if hedge_mode:
                position_side = position.get("positionSide", direction)
                close_side = "SELL" if position_side == "LONG" else "BUY"
                params = {
                    "symbol": symbol, "side": close_side, "type": "MARKET",
                    "quantity": dec_str(quantity), "positionSide": position_side,
                    "newOrderRespType": "RESULT",
                    "newClientOrderId": f"EMA2050_EC_{int(time.time()*1000)}_{attempt}_{index}"
                }
            else:
                close_side = "SELL" if amount > 0 else "BUY"
                params = {
                    "symbol": symbol, "side": close_side, "type": "MARKET",
                    "quantity": dec_str(quantity), "reduceOnly": "true",
                    "newOrderRespType": "RESULT",
                    "newClientOrderId": f"EMA2050_EC_{int(time.time()*1000)}_{attempt}_{index}"
                }
            client.private("POST", "/fapi/v1/order", params)

        time.sleep(0.5)

    # Última comprobación: no declarar el cierre exitoso si aún queda cantidad abierta.
    rows = client.private("GET", "/fapi/v3/positionRisk", {"symbol": symbol})
    if not isinstance(rows, list):
        rows = [rows]
    remaining = [p for p in rows
                 if p.get("symbol") == symbol
                 and abs(float(p.get("positionAmt", "0") or 0)) > 0]
    if hedge_mode:
        remaining = [p for p in remaining if p.get("positionSide") == direction]
    else:
        remaining = [p for p in remaining
                     if (float(p.get("positionAmt", "0") or 0) > 0) == (direction == "LONG")]
    return not remaining


def calculate_sl_tp_prices(entry_price, direction, atr, leverage, rules, cfg):
    """Calcula SL/TP usando ATR o ROI porcentual del margen estimado.

    En modo ROI: ROI% ≈ variación porcentual del precio × apalancamiento.
    Es una aproximación bruta, antes de comisiones, funding y deslizamiento.
    """
    entry = D(entry_price)
    lev = D(leverage)
    if entry <= 0 or lev <= 0:
        raise ValueError("Precio de entrada y apalancamiento deben ser positivos.")

    if cfg["sl_method"] == "ROI":
        sl_fraction = D(cfg["sl_roi_pct"]) / (D("100") * lev)
        if sl_fraction <= 0 or sl_fraction >= 1:
            raise ValueError(
                f"SL ROI {cfg['sl_roi_pct']}% no válido para apalancamiento {leverage}x. "
                f"Debe ser menor que {float(lev * D('100')):.2f}% para evitar un precio de stop cero o negativo."
            )
        risk_distance = entry * sl_fraction
    else:
        risk_distance = D(atr) * D(cfg["sl_atr"])

    if risk_distance <= 0:
        raise ValueError("La distancia calculada del Stop Loss debe ser mayor que cero.")

    tick = rules["tick"]
    if direction == "LONG":
        sl = round_to_step(entry - risk_distance, tick, ROUND_DOWN)
        actual_risk = entry - sl
        if cfg["exit_mode"] == "TAKE_PROFIT":
            if cfg["sl_method"] == "ROI":
                tp_fraction = D(cfg["tp_roi_pct"]) / (D("100") * lev)
                tp = round_to_step(entry * (D("1") + tp_fraction), tick, ROUND_UP)
            else:
                tp = round_to_step(entry + actual_risk * D(cfg["tp_r"]), tick, ROUND_UP)
        else:
            tp = None
    else:
        sl = round_to_step(entry + risk_distance, tick, ROUND_UP)
        actual_risk = sl - entry
        if cfg["exit_mode"] == "TAKE_PROFIT":
            if cfg["sl_method"] == "ROI":
                tp_fraction = D(cfg["tp_roi_pct"]) / (D("100") * lev)
                if tp_fraction >= 1:
                    raise ValueError(
                        f"TP ROI {cfg['tp_roi_pct']}% no es válido para SHORT con {leverage}x: "
                        "el precio objetivo sería cero o negativo."
                    )
                tp = round_to_step(entry * (D("1") - tp_fraction), tick, ROUND_DOWN)
            else:
                tp = round_to_step(entry - actual_risk * D(cfg["tp_r"]), tick, ROUND_DOWN)
        else:
            tp = None

    if sl <= 0 or actual_risk <= 0 or (tp is not None and tp <= 0):
        raise ValueError("Los precios calculados para SL/TP no son válidos.")
    return float(sl), (float(tp) if tp is not None else None), float(actual_risk)


def create_protection(client, symbol, direction, entry_price, executed_qty, atr, rules,
                     hedge_mode, leverage, cfg):
    """Instala SL + Take Profit fijo o trailing stop. El SL siempre queda en Binance."""
    sl_value, tp_value, actual_risk = calculate_sl_tp_prices(
        entry_price, direction, atr, leverage, rules, cfg
    )
    sl = D(sl_value)
    tp = D(tp_value) if tp_value is not None else None
    actual_r = D(actual_risk)
    entry = D(entry_price)
    exit_side, position_side = ("SELL", "LONG") if direction == "LONG" else ("BUY", "SHORT")

    mark = D(get_mark_price(client, symbol))
    if direction == "LONG" and mark <= sl:
        raise ValueError(f"El mark price ({mark}) ya alcanzó o atravesó el SL ({sl}).")
    if direction == "SHORT" and mark >= sl:
        raise ValueError(f"El mark price ({mark}) ya alcanzó o atravesó el SL ({sl}).")
    if tp is not None:
        if direction == "LONG" and mark >= tp:
            raise ValueError(f"El mark price ({mark}) ya alcanzó el TP ({tp}).")
        if direction == "SHORT" and mark <= tp:
            raise ValueError(f"El mark price ({mark}) ya alcanzó el TP ({tp}).")

    stamp = int(time.time() * 1000)
    base = {"algoType": "CONDITIONAL", "symbol": symbol, "side": exit_side,
            "workingType": "MARK_PRICE", "closePosition": "true", "priceProtect": "false"}
    if hedge_mode:
        base["positionSide"] = position_side

    created = []
    try:
        sl_params = dict(base, type="STOP_MARKET", triggerPrice=dec_str(sl), clientAlgoId=f"{BOT_TAG}SL_{stamp}")
        sl_resp = client.private("POST", "/fapi/v1/algoOrder", sl_params)
        created.append(sl_resp)
        if sl_resp.get("algoStatus") not in (None, "NEW"):
            raise RuntimeError(f"Binance no confirmó el estado NEW para el stop: {sl_resp}")

        if cfg["exit_mode"] == "TAKE_PROFIT":
            exit_params = dict(base, type="TAKE_PROFIT_MARKET", triggerPrice=dec_str(tp), clientAlgoId=f"{BOT_TAG}TP_{stamp}")
        elif cfg["exit_mode"] == "TRAILING_STOP":
            # El trailing stop no admite closePosition=true. Se cierra la cantidad ejecutada.
            # En One-way usa reduceOnly; en Hedge se indica positionSide.
            exit_params = {
                "algoType": "CONDITIONAL", "symbol": symbol, "side": exit_side,
                "type": "TRAILING_STOP_MARKET", "quantity": dec_str(executed_qty),
                "callbackRate": dec_str(cfg["trail_callback_rate"]), "workingType": "MARK_PRICE",
                "clientAlgoId": f"{BOT_TAG}TR_{stamp}"
            }
            if hedge_mode:
                exit_params["positionSide"] = position_side
            else:
                exit_params["reduceOnly"] = "true"

            exit_resp = client.private("POST", "/fapi/v1/algoOrder", exit_params)
            created.append(exit_resp)
            if exit_resp.get("algoStatus") not in (None, "NEW"):
                raise RuntimeError(f"Binance no confirmó el estado de la salida: {exit_resp}")
        # EMA_CROSS: no se crea TP en Binance. El bot cerrará MARKET al confirmar
        # el cruce contrario; el SL anterior sí queda instalado en Binance.
        return float(sl), (float(tp) if tp is not None else None), created
    except Exception as e:
        print(f"🚨 No se pudieron instalar todas las protecciones para {symbol}: {e}")
        flattened = emergency_flatten(client, symbol, hedge_mode, position_side if hedge_mode else None)
        if flattened:
            try:
                cancel_bot_algo_orders(client, symbol, open_algo_orders(client, symbol))
            except Exception:
                for order in created:
                    try:
                        if order.get("algoId") is not None:
                            client.private("DELETE", "/fapi/v1/algoOrder", {"symbol": symbol, "algoId": order["algoId"]})
                    except Exception:
                        pass
            raise CriticalProtectionError(f"{symbol}: protección incompleta; la posición se cerró por seguridad. Verifica órdenes abiertas en Binance. Bot detenido.")
        raise CriticalProtectionError(f"{symbol}: NO SE PUDO confirmar SL + salida ni cerrar la posición. Revisa Binance inmediatamente. Bot detenido.")


def replace_stop_with_breakeven(client, meta, hedge_mode, log):
    """Instala primero el SL break-even y luego intenta retirar el SL anterior."""
    symbol = meta["symbol"]
    direction = meta["direction"]
    position_side = meta["position_side"]
    entry = D(meta["entry_price"])
    mark = D(get_mark_price(client, symbol))
    if direction == "LONG" and mark <= entry:
        raise RuntimeError("El precio volvió a la entrada antes de instalar el break-even; se reintentará.")
    if direction == "SHORT" and mark >= entry:
        raise RuntimeError("El precio volvió a la entrada antes de instalar el break-even; se reintentará.")

    exit_side = "SELL" if direction == "LONG" else "BUY"
    stamp = int(time.time() * 1000)
    params = {
        "algoType": "CONDITIONAL", "symbol": symbol, "side": exit_side,
        "type": "STOP_MARKET", "triggerPrice": dec_str(entry),
        "workingType": "MARK_PRICE", "closePosition": "true", "priceProtect": "false",
        "clientAlgoId": f"{BOT_TAG}BE_{stamp}"
    }
    if hedge_mode:
        params["positionSide"] = position_side

    response = client.private("POST", "/fapi/v1/algoOrder", params)
    if response.get("algoStatus") not in (None, "NEW"):
        raise RuntimeError(f"Binance no confirmó el SL break-even: {response}")

    new_algo_id = response.get("algoId")
    if not new_algo_id:
        for order in open_algo_orders(client, symbol):
            if order.get("clientAlgoId") == params["clientAlgoId"]:
                new_algo_id = order.get("algoId")
                break
    old_algo_id = meta.get("stop_algo_id")
    if not old_algo_id and meta.get("stop_client_algo_id"):
        for order in open_algo_orders(client, symbol):
            if order.get("clientAlgoId") == meta["stop_client_algo_id"]:
                old_algo_id = order.get("algoId")
                break
    meta["stop_algo_id"] = new_algo_id
    meta["stop_client_algo_id"] = params["clientAlgoId"]
    meta["break_even_applied"] = True
    meta["break_even_algo_id"] = new_algo_id
    if old_algo_id and old_algo_id != new_algo_id:
        try:
            client.private("DELETE", "/fapi/v1/algoOrder", {"symbol": symbol, "algoId": old_algo_id})
        except Exception as e:
            log(f"[{symbol}] Break-even activo, pero no se pudo retirar el SL anterior: {e}")
    log(f"✅ [{symbol}] Break-even activado. Nuevo SL en precio de entrada {entry}.")


def get_trade_income(client, symbol, start_ms, end_ms):
    """Devuelve PnL realizado neto de comisiones y funding para una posición de la sesión."""
    totals = {"realized": 0.0, "commission": 0.0, "funding": 0.0}
    cursor = max(0, int(start_ms) - 3000)
    end_ms = int(end_ms)
    # Binance limita el tamaño temporal de algunas consultas de ingresos; consulta por bloques de 7 días.
    while cursor <= end_ms:
        chunk_end = min(end_ms, cursor + 7 * 24 * 60 * 60 * 1000 - 1)
        rows = client.private("GET", "/fapi/v1/income", {
            "symbol": symbol, "startTime": cursor, "endTime": chunk_end, "limit": 1000
        })
        for row in rows if isinstance(rows, list) else []:
            kind = row.get("incomeType")
            value = float(row.get("income", 0) or 0)
            if kind == "REALIZED_PNL": totals["realized"] += value
            elif kind == "COMMISSION": totals["commission"] += value
            elif kind == "FUNDING_FEE": totals["funding"] += value
        cursor = chunk_end + 1
    totals["net"] = totals["realized"] + totals["commission"] + totals["funding"]
    totals["available"] = any(abs(totals[k]) > 1e-12 for k in ("realized", "commission", "funding"))
    return totals


def record_managed_trade_close(client, symbol, meta, session_stats, log):
    """Registra en estadísticas una posición administrada que el bot acaba de cerrar."""
    close_ms = int(time.time() * 1000)
    try:
        income = get_trade_income(client, symbol, meta.get("opened_ms", close_ms), close_ms)
        net = income["net"] if income["available"] else None
    except Exception as exc:
        income = {"realized": 0.0, "commission": 0.0, "funding": 0.0, "net": None, "available": False}
        net = None
        log(f"[{symbol}] No se pudo consultar el PnL realizado del cierre: {exc}")
    session_stats["trades"].append({
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "symbol": symbol,
        "direction": meta.get("direction"),
        "entry": meta.get("entry_price"),
        "net_pnl": net,
        "realized": income.get("realized"),
        "commission": income.get("commission"),
        "funding": income.get("funding"),
    })
    if net is not None:
        log(f"📊 [{symbol}] Operación {meta.get('direction')} cerrada. PnL neto: {net:.4f} USDT")
    else:
        log(f"📊 [{symbol}] Operación {meta.get('direction')} cerrada. PnL no disponible en el historial de ingresos.")


def update_session_stats(stats, stats_callback, open_count=None):
    history = stats["trades"]
    known = [t for t in history if t.get("net_pnl") is not None]
    wins = sum(1 for t in known if t["net_pnl"] > 0)
    losses = sum(1 for t in known if t["net_pnl"] < 0)
    gross_profit = sum(t["net_pnl"] for t in known if t["net_pnl"] > 0)
    gross_loss = abs(sum(t["net_pnl"] for t in known if t["net_pnl"] < 0))
    equity = float(stats.get("initial_balance", 0))
    peak = equity
    max_dd = 0.0
    for trade in history:
        if trade.get("net_pnl") is None:
            continue
        equity += trade["net_pnl"]
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak * 100.0)
    net = sum(t["net_pnl"] for t in known)
    payload = {
        "closed": len(history), "known": len(known), "wins": wins, "losses": losses,
        "win_rate": wins / (wins + losses) * 100.0 if wins + losses else 0.0,
        "net_pnl": net,
        "profit_factor": gross_profit / gross_loss if gross_loss > 0 else (float("inf") if gross_profit > 0 else 0.0),
        "max_drawdown_pct": max_dd,
        "open_positions": int(open_count if open_count is not None else 0),
        "initial_balance": float(stats.get("initial_balance", 0)),
        "trades": list(history)
    }
    if stats_callback:
        stats_callback(payload)


def open_trade(client, symbol, direction, atr, rules, risk_pct, margin_pct, symbol_configs,
               hedge_mode, processed_positions, managed_positions, cfg):
    # Revalidación justo antes de enviar la orden para bloquear duplicados/órdenes ajenas.
    positions = open_positions(client)
    if active_positions_for(positions, symbol):
        print(f"[{symbol}] Señal {direction} ignorada: ya existe una posición abierta.")
        return
    normal_orders = client.private("GET", "/fapi/v1/openOrders", {"symbol": symbol})
    if normal_orders:
        print(f"[{symbol}] Señal ignorada: existen órdenes normales abiertas en este símbolo.")
        return
    algos = open_algo_orders(client, symbol)
    cancel_bot_algo_orders(client, symbol, algos)
    algos = open_algo_orders(client, symbol)
    if algos:
        print(f"[{symbol}] Señal ignorada: existen órdenes condicionales abiertas que no son del bot.")
        return

    balance = get_available_balance(client)
    if balance <= 0:
        print("Saldo disponible de Futures igual o inferior a cero; no se abrirá la operación.")
        return
    risk_budget = balance * risk_pct / 100.0
    config = symbol_configs.get(symbol)
    if not config or int(config.get("leverage", 0)) < 1:
        raise RuntimeError(f"No se pudo consultar el apalancamiento actual de {symbol}; no se abrirá la operación.")
    leverage = int(config["leverage"])  # Se lee de Binance; el bot no lo modifica.
    requested_margin = balance * margin_pct / 100.0
    # Reserva un 2% del saldo disponible para comisiones y pequeños cambios de margen.
    usable_margin = min(requested_margin, balance * 0.98)
    target_notional_usdt = usable_margin * leverage
    exchange_max_notional = float(config.get("maxNotionalValue", 0) or 0)
    if exchange_max_notional > 0:
        target_notional_usdt = min(target_notional_usdt, exchange_max_notional)
    reference = get_mark_price(client, symbol)
    if reference <= 0:
        print(f"[{symbol}] Precio de referencia inválido; no se opera.")
        return
    try:
        estimated_sl, _estimated_tp, risk_distance = calculate_sl_tp_prices(
            reference, direction, atr, leverage, rules, cfg
        )
    except ValueError as e:
        print(f"[{symbol}] Configuración SL/TP inválida: {e}. No se opera.")
        return
    risk_per_unit = D(risk_distance)
    order_side, position_side = ("BUY", "LONG") if direction == "LONG" else ("SELL", "SHORT")
    if risk_per_unit <= 0:
        print(f"[{symbol}] Distancia del stop igual a cero; no se opera.")
        return

    # El porcentaje de margen define el nocional objetivo: margen × apalancamiento.
    # Se aplica también un tope de riesgo: el bot usa el menor tamaño de ambos cálculos.
    raw_qty_by_risk = D(risk_budget) / risk_per_unit
    raw_qty_by_margin = D(target_notional_usdt) / D(reference)
    raw_qty = min(raw_qty_by_risk, raw_qty_by_margin, rules["max_qty"])
    qty = round_to_step(raw_qty, rules["step"], ROUND_DOWN)
    if qty < rules["min_qty"]:
        print(f"[{symbol}] Cantidad calculada ({qty}) menor al mínimo del contrato ({rules['min_qty']}); no se opera.")
        return
    if rules["min_notional"] > 0 and qty * D(reference) < rules["min_notional"]:
        print(f"[{symbol}] Valor nocional ({qty * D(reference):.6f} USDT) bajo el mínimo ({rules['min_notional']}); no se opera.")
        return
    est_risk = float(qty * risk_per_unit)
    est_notional = float(qty * D(reference))
    if est_risk > risk_budget * 1.02:
        print(f"[{symbol}] Riesgo estimado excede el presupuesto por redondeo; operación cancelada.")
        return
    if est_notional > target_notional_usdt * 1.001:
        print(f"[{symbol}] El valor nocional calculado supera el objetivo por margen/apalancamiento; operación cancelada.")
        return

    estimated_margin_used = est_notional / leverage
    print(f"\n[{symbol}] Señal {direction} | saldo disponible≈{balance:.4f} USDT")
    print(f"   Margen elegido={margin_pct:.2f}% (≈{requested_margin:.4f} USDT) | apalancamiento configurado en Binance={leverage}x")
    print(f"   Valor nocional objetivo≈{target_notional_usdt:.4f} USDT | nocional estimado de la orden≈{est_notional:.4f} USDT | margen teórico usado≈{estimated_margin_used:.4f} USDT")
    print(f"   Riesgo máximo solicitado≈{risk_budget:.4f} USDT ({risk_pct:.2f}% del saldo) | pérdida estimada al SL≈{est_risk:.4f} USDT | qty={dec_str(qty)}")
    if est_notional < target_notional_usdt * 0.98:
        print("   Aviso: el tamaño quedó por debajo del nocional objetivo porque lo limita el riesgo máximo o los filtros del contrato.")
    entry_params = {"symbol": symbol, "side": order_side, "type": "MARKET", "quantity": dec_str(qty),
                    "newOrderRespType": "RESULT", "newClientOrderId": f"EMA2050_IN_{int(time.time()*1000)}"}
    if hedge_mode:
        entry_params["positionSide"] = position_side

    try:
        entry_order = client.private("POST", "/fapi/v1/order", entry_params)
    except Exception as e:
        # Una respuesta API de rechazo es distinta de un timeout: en este último no sabemos si el exchange recibió la orden.
        try:
            rows = client.private("GET", "/fapi/v3/positionRisk", {"symbol": symbol})
            if not isinstance(rows, list): rows = [rows]
            if active_positions_for(rows, symbol):
                flattened = emergency_flatten(client, symbol, hedge_mode, position_side if hedge_mode else None)
                raise CriticalProtectionError(f"{symbol}: resultado de entrada ambiguo ({e}); se intentó cerrar la posición. Resultado cierre={flattened}. Bot detenido.")
        except CriticalProtectionError:
            raise
        except Exception:
            pass
        if isinstance(e, requests.exceptions.RequestException):
            raise CriticalProtectionError(f"{symbol}: timeout/error de red al enviar la entrada; el resultado puede ser ambiguo. Verifica posiciones y órdenes en Binance antes de reiniciar. Bot detenido.")
        raise

    executed_qty = float(entry_order.get("executedQty", "0") or 0)
    entry_price = float(entry_order.get("avgPrice", "0") or 0)
    if executed_qty <= 0:
        print(f"[{symbol}] Binance no reportó cantidad ejecutada; no se instaló posición nueva.")
        return
    if entry_price <= 0:
        time.sleep(0.3)
        rows = client.private("GET", "/fapi/v3/positionRisk", {"symbol": symbol})
        if not isinstance(rows, list): rows = [rows]
        candidates = active_positions_for(rows, symbol)
        if hedge_mode:
            candidates = [p for p in candidates if p.get("positionSide") == position_side]
        if candidates:
            entry_price = float(candidates[0].get("entryPrice", "0") or 0)
    if entry_price <= 0:
        flattened = emergency_flatten(client, symbol, hedge_mode, position_side if hedge_mode else None)
        raise CriticalProtectionError(f"{symbol}: hubo ejecución pero no se pudo obtener el precio de entrada. Cierre de emergencia={flattened}; bot detenido.")

    try:
        sl, tp, created = create_protection(
            client, symbol, direction, entry_price, executed_qty, atr, rules, hedge_mode,
            leverage, cfg
        )
        processed_positions[symbol] = time.time()
        risk_real_est = executed_qty * abs(entry_price - sl)
        position_side = "LONG" if direction == "LONG" else "SHORT"
        stop_order = created[0] if created else {}
        managed_positions[symbol] = {
            "symbol": symbol, "direction": direction, "position_side": position_side,
            "entry_price": entry_price, "quantity": executed_qty,
            "initial_sl": sl, "initial_risk": abs(entry_price - sl),
            "stop_algo_id": stop_order.get("algoId"),
            "stop_client_algo_id": stop_order.get("clientAlgoId"),
            "opened_ms": int(time.time() * 1000), "missing_checks": 0,
            "break_even_enabled": cfg["breakeven_enabled"],
            "break_even_trigger_r": cfg["breakeven_trigger_r"],
            "exit_mode": cfg["exit_mode"],
            "break_even_applied": False, "last_be_attempt": 0
        }
        print(f"✅ {symbol} {direction} abierto | entrada≈{entry_price:.8g} | qty ejecutada={executed_qty:g}")
        sl_description = (f"SL ROI={cfg['sl_roi_pct']}% a {leverage}x" if cfg["sl_method"] == "ROI"
                          else f"SL={cfg['sl_atr']}×ATR")
        if cfg["exit_mode"] == "TAKE_PROFIT":
            tp_description = (f"TP ROI={cfg['tp_roi_pct']}% a {leverage}x" if cfg["sl_method"] == "ROI"
                              else f"TP={cfg['tp_r']}R")
            print(f"   {sl_description} ({sl:.8g}) | {tp_description} ({tp:.8g}) | pérdida estimada al SL≈{risk_real_est:.4f} USDT antes de fees/slippage")
        elif cfg["exit_mode"] == "TRAILING_STOP":
            print(f"   {sl_description} ({sl:.8g}) | trailing stop={cfg['trail_callback_rate']}% | pérdida estimada al SL≈{risk_real_est:.4f} USDT antes de fees/slippage")
        else:
            print(f"   {sl_description} ({sl:.8g}) | salida por cruce contrario EMA al cierre de vela | pérdida estimada al SL≈{risk_real_est:.4f} USDT antes de fees/slippage")
        if cfg["breakeven_enabled"]:
            print(f"   Break-even activado: se moverá a la entrada al alcanzar {cfg['breakeven_trigger_r']}R.")
        if cfg["exit_mode"] == "EMA_CROSS":
            print("   Stop Loss enviado a Binance; el cierre EMA se ejecuta desde la aplicación al cierre de vela.")
        else:
            print("   SL y salida enviados a Binance como órdenes condicionales.")
    except CriticalProtectionError:
        raise
    except Exception as e:
        flattened = emergency_flatten(client, symbol, hedge_mode, position_side if hedge_mode else None)
        raise CriticalProtectionError(f"{symbol}: error instalando protección ({e}); cierre de emergencia={flattened}; bot detenido.")





def run_bot(cfg, log, stop_event, stats_callback=None):
    global SL_ATR_MULT, EMA_FAST, EMA_SLOW, ATR_PERIOD
    global EMA_FILTER_ENABLED, EMA_FILTER_PERIOD, RSI_PERIOD, RSI_SMA_PERIOD
    SL_ATR_MULT = cfg["sl_atr"]
    EMA_FAST = cfg["ema_fast"]
    EMA_SLOW = cfg["ema_slow"]
    ATR_PERIOD = cfg["atr_period"]
    # El filtro EMA solo pertenece a la estrategia de entrada EMA.
    EMA_FILTER_ENABLED = bool(cfg["filter_enabled"]) and cfg.get("strategy_mode", "EMA_CROSS") == "EMA_CROSS"
    EMA_FILTER_PERIOD = cfg["filter_period"]
    RSI_PERIOD = cfg["rsi_period"]
    RSI_SMA_PERIOD = cfg["rsi_sma_period"]
    # Endpoint fijo: Binance USDⓈ-M Futures de producción (fondos reales).
    symbols, interval = cfg["symbols"], cfg["interval"]
    risk_pct, margin_pct = cfg["risk_pct"], cfg["margin_pct"]
    client = BinanceFuturesREST(cfg["api_key"], cfg["api_secret"])
    account = client.private("GET", "/fapi/v3/account")
    try:
        multi_assets = client.private("GET", "/fapi/v1/multiAssetsMargin")
        if bool(multi_assets.get("multiAssetsMargin", False)):
            raise RuntimeError("La cuenta está en Multi-Assets Mode. Este bot requiere Single-Asset Mode (USDT).")
    except BinanceAPIError as e:
        raise RuntimeError(f"No se pudo verificar el modo de margen: {e}")
    mode = client.private("GET", "/fapi/v1/positionSide/dual")
    hedge_mode = bool(mode.get("dualSidePosition", False))
    balance = float(account.get("availableBalance", 0) or 0)
    if balance <= 0: raise RuntimeError("El saldo disponible de Futures es cero o no se pudo leer.")
    rules = get_symbol_rules(client, symbols)
    raw_configs = client.private("GET", "/fapi/v1/symbolConfig")
    if isinstance(raw_configs, dict): raw_configs = [raw_configs]
    config_map = {x.get("symbol"): x for x in raw_configs if isinstance(x, dict)}
    symbol_configs = {}
    for sym in symbols:
        item = config_map.get(sym)
        if item is None:
            individual = client.private("GET", "/fapi/v1/symbolConfig", {"symbol": sym})
            if isinstance(individual, list): item = next((x for x in individual if x.get("symbol") == sym), None)
            elif isinstance(individual, dict) and individual.get("symbol") == sym: item = individual
        if not item or int(item.get("leverage", 0) or 0) < 1:
            raise RuntimeError(f"Binance no devolvió apalancamiento válido para {sym}.")
        symbol_configs[sym] = {"leverage": int(item["leverage"]), "maxNotionalValue": float(item.get("maxNotionalValue", 0) or 0)}
        lev = symbol_configs[sym]["leverage"]
        if cfg["sl_method"] == "ROI":
            if cfg["sl_roi_pct"] >= lev * 100:
                raise RuntimeError(f"SL ROI {cfg['sl_roi_pct']}% debe ser menor que {lev * 100}% para {sym} ({lev}x).")
            if cfg["exit_mode"] == "TAKE_PROFIT" and cfg["tp_roi_pct"] >= lev * 100:
                raise RuntimeError(f"TP ROI {cfg['tp_roi_pct']}% no es válido para {sym} SHORT con {lev}x; debe ser menor que {lev * 100}%.")

    log(f"Conexión OK con Binance Futures REAL | {balance:.4f} USDT | modo {'Hedge' if hedge_mode else 'One-way'}")
    sl_summary = (f"SL ROI {cfg['sl_roi_pct']}% (apalancamiento por símbolo)" if cfg["sl_method"] == "ROI"
                  else f"SL {cfg['sl_atr']}×ATR")
    if cfg.get("strategy_mode", "EMA_CROSS") == "RSI":
        log(
            f"Estrategia de entrada RSI({RSI_PERIOD}) | sobreventa={cfg['rsi_oversold']} "
            f"| sobrecompra={cfg['rsi_overbought']} | filtro SMA del RSI: "
            f"{'ON (' + str(RSI_SMA_PERIOD) + ', ventana ' + str(cfg['rsi_sma_lookback']) + ')' if cfg['rsi_sma_enabled'] else 'OFF'} "
            f"| ATR {ATR_PERIOD} | {sl_summary} | salida {cfg['exit_mode']}"
        )
    else:
        direction_label = "Filtro EMA determina LONG/SHORT" if EMA_FILTER_ENABLED else f"Direcciones permitidas: {cfg.get('direction_mode', 'BOTH')}"
        log(f"Estrategia de entrada Cruce EMA {EMA_FAST}/{EMA_SLOW} | ATR {ATR_PERIOD} | {sl_summary} | salida {cfg['exit_mode']} | filtro EMA {EMA_FILTER_PERIOD}: {'ON' if EMA_FILTER_ENABLED else 'OFF'} | {direction_label}")
    if cfg["sl_method"] == "ROI" and cfg["exit_mode"] == "TAKE_PROFIT":
        log(f"Take Profit ROI: {cfg['tp_roi_pct']}% (retorno estimado sobre margen, antes de costes)")
    elif cfg["exit_mode"] == "TAKE_PROFIT":
        log(f"Take Profit: {cfg['tp_r']}R")
    elif cfg["exit_mode"] == "TRAILING_STOP":
        log(f"Trailing stop: callback {cfg['trail_callback_rate']}% (seguimiento desde el precio actual)")
    else:
        log("Take Profit por cruce contrario EMA: cierre MARKET al cierre confirmado de vela; requiere la aplicación activa.")
    log(f"Break-even: {'ON a ' + str(cfg['breakeven_trigger_r']) + 'R' if cfg['breakeven_enabled'] else 'OFF'}")
    for sym in symbols: log(f"{sym}: apalancamiento actual {symbol_configs[sym]['leverage']}x")
    log("⚠️ MODO REAL: las señales pueden enviar órdenes y comprometer fondos reales.")

    session_stats = {"initial_balance": balance, "trades": []}
    if stats_callback:
        stats_callback({"closed": 0, "known": 0, "wins": 0, "losses": 0, "win_rate": 0.0,
                        "net_pnl": 0.0, "profit_factor": 0.0, "max_drawdown_pct": 0.0,
                        "open_positions": 0, "initial_balance": balance, "trades": []})

    initial_positions = open_positions(client)
    for sym in symbols:
        if not active_positions_for(initial_positions, sym):
            try: cancel_bot_algo_orders(client, sym, open_algo_orders(client, sym))
            except Exception as e: log(f"Aviso limpieza {sym}: {e}")
    last_seen = {}
    for sym in symbols:
        df0 = get_closed_candles(client, sym, interval)
        last_seen[sym] = int(df0.iloc[-1]["open_time"])
        log(f"{sym}: inicializado; esperando próximo cierre de vela.")

    recent_entries = {}
    managed_positions = {}
    consecutive_errors = 0
    if cfg["exit_mode"] == "EMA_CROSS":
        log("Bot iniciado. El Stop Loss queda en Binance; el TP por cruce EMA requiere que la aplicación siga ejecutándose.")
    else:
        log("Bot iniciado. SL y salida permanecen en Binance aunque cierres la interfaz.")
    while not stop_event.is_set():
        try:
            pos_snapshot = open_positions(client)
            active_managed = 0
            for sym, meta in list(managed_positions.items()):
                side_rows = [p for p in pos_snapshot if p.get("symbol") == sym and abs(float(p.get("positionAmt", "0"))) > 0]
                if hedge_mode:
                    side_rows = [p for p in side_rows if p.get("positionSide") == meta["position_side"]]
                else:
                    side_rows = [p for p in side_rows if (float(p.get("positionAmt", "0")) > 0) == (meta["direction"] == "LONG")]
                if side_rows:
                    active_managed += 1
                    meta["missing_checks"] = 0
                    if meta["break_even_enabled"] and not meta["break_even_applied"] and time.time() - meta.get("last_be_attempt", 0) >= 30:
                        mark = get_mark_price(client, sym)
                        risk_distance = float(meta["initial_risk"])
                        trigger_distance = risk_distance * float(meta["break_even_trigger_r"])
                        reached = (mark >= meta["entry_price"] + trigger_distance) if meta["direction"] == "LONG" else (mark <= meta["entry_price"] - trigger_distance)
                        if reached:
                            meta["last_be_attempt"] = time.time()
                            try: replace_stop_with_breakeven(client, meta, hedge_mode, log)
                            except Exception as e: log(f"[{sym}] No se pudo mover el SL a break-even; se conserva el stop anterior: {e}")
                else:
                    meta["missing_checks"] += 1
                    if meta["missing_checks"] >= 3 and time.time() - recent_entries.get(sym, 0) >= 15:
                        close_ms = int(time.time() * 1000)
                        try:
                            income = get_trade_income(client, sym, meta["opened_ms"], close_ms)
                            net = income["net"] if income["available"] else None
                        except Exception as e:
                            income = {"realized": 0.0, "commission": 0.0, "funding": 0.0, "net": None, "available": False}
                            net = None
                            log(f"[{sym}] No se pudo consultar el PnL realizado: {e}")
                        trade = {
                            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "symbol": sym,
                            "direction": meta["direction"], "entry": meta["entry_price"],
                            "net_pnl": net, "realized": income.get("realized"),
                            "commission": income.get("commission"), "funding": income.get("funding")
                        }
                        session_stats["trades"].append(trade)
                        log(f"📊 [{sym}] Posición cerrada. PnL neto: {net:.4f} USDT" if net is not None else f"📊 [{sym}] Posición cerrada. PnL no disponible en el historial de ingresos.")
                        try: cancel_bot_algo_orders(client, sym, open_algo_orders(client, sym))
                        except Exception as e: log(f"[{sym}] Aviso al limpiar órdenes hermanas: {e}")
                        managed_positions.pop(sym, None)
            update_session_stats(session_stats, stats_callback, active_managed)

            for sym in symbols:
                if active_positions_for(pos_snapshot, sym) or time.time() - recent_entries.get(sym, 0) < 15: continue
                try: cancel_bot_algo_orders(client, sym, open_algo_orders(client, sym))
                except Exception as e: log(f"Aviso reconciliando {sym}: {e}")
            for sym in symbols:
                if stop_event.is_set(): break
                try:
                    df = get_closed_candles(client, sym, interval)
                    candle_time = int(df.iloc[-1]["open_time"])
                    if candle_time <= last_seen.get(sym, -1): continue
                    last_seen[sym] = candle_time
                    cur = df.iloc[-1]
                    ts = datetime.fromtimestamp(candle_time / 1000, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
                    if cfg.get("strategy_mode", "EMA_CROSS") == "RSI":
                        rsi_text = f"RSI{RSI_PERIOD}={cur['rsi']:.2f}"
                        if cfg["rsi_sma_enabled"]:
                            rsi_text += f" SMA_RSI{RSI_SMA_PERIOD}={cur['rsi_sma']:.2f}"
                        log(f"[{ts}] {sym} close={cur['close']:.8g} {rsi_text} ATR{ATR_PERIOD}={cur['atr']:.8g}")
                    else:
                        log(f"[{ts}] {sym} close={cur['close']:.8g} EMA{EMA_FAST}={cur['ema_fast']:.8g} EMA{EMA_SLOW}={cur['ema_slow']:.8g} ATR{ATR_PERIOD}={cur['atr']:.8g}")
                    managed = managed_positions.get(sym)
                    closed_this_candle = False
                    closed_direction_this_candle = None
                    if managed and managed.get("exit_mode") == "EMA_CROSS":
                        if opposite_ema_cross(df, managed["direction"]):
                            log(f"[{sym}] Cruce contrario EMA confirmado. Cerrando {managed['direction']} a MARKET.")
                            closed = close_managed_position_market(client, sym, managed["direction"], hedge_mode)
                            if not closed:
                                raise CriticalProtectionError(
                                    f"{sym}: no se pudo confirmar el cierre MARKET por cruce EMA. "
                                    "El Stop Loss permanece en Binance; verifica la posición manualmente. Bot detenido."
                                )
                            try:
                                cancel_bot_algo_orders(client, sym, open_algo_orders(client, sym))
                                remaining_bot_orders = [
                                    order for order in open_algo_orders(client, sym)
                                    if str(order.get("clientAlgoId", "")).startswith(BOT_TAG)
                                ]
                                if remaining_bot_orders:
                                    raise RuntimeError("quedaron órdenes condicionales del bot sin cancelar")
                            except Exception as e:
                                raise CriticalProtectionError(
                                    f"{sym}: posición cerrada, pero no se pudo confirmar la cancelación del SL anterior ({e}). "
                                    "Revisa las órdenes abiertas en Binance antes de continuar. Bot detenido."
                                )
                            record_managed_trade_close(client, sym, managed, session_stats, log)
                            managed_positions.pop(sym, None)
                            recent_entries[sym] = time.time()
                            closed_this_candle = True
                            closed_direction_this_candle = managed["direction"]
                            log(f"✅ [{sym}] Posición {managed['direction']} cerrada por cruce contrario EMA.")

                    signal = strategy_signal(df, cfg)
                    if closed_this_candle and signal != ("SHORT" if closed_direction_this_candle == "LONG" else "LONG"):
                        # Una salida EMA no debe reabrir la misma dirección si la estrategia activa es RSI.
                        signal = None
                    if signal:
                        # Reversión automática: solo cerramos posiciones que este bot administra.
                        # Posiciones manuales/externas se mantienen protegidas y bloquean la entrada.
                        current_managed = managed_positions.get(sym)
                        if current_managed and current_managed.get("direction") != signal:
                            old_direction = current_managed["direction"]
                            log(f"🔄 [{sym}] Nueva señal {signal} contra posición {old_direction}. Cerrando la anterior antes de invertir.")
                            closed = close_managed_position_market(client, sym, old_direction, hedge_mode)
                            if not closed:
                                raise CriticalProtectionError(
                                    f"{sym}: no se pudo confirmar el cierre de {old_direction} para revertir a {signal}. "
                                    "No se abrirá la posición contraria. Verifica Binance manualmente. Bot detenido."
                                )
                            try:
                                cancel_bot_algo_orders(client, sym, open_algo_orders(client, sym))
                                remaining_bot_orders = [
                                    order for order in open_algo_orders(client, sym)
                                    if str(order.get("clientAlgoId", "")).startswith(BOT_TAG)
                                ]
                                if remaining_bot_orders:
                                    raise RuntimeError("quedaron órdenes condicionales anteriores del bot sin cancelar")
                            except Exception as e:
                                raise CriticalProtectionError(
                                    f"{sym}: posición anterior cerrada, pero no se pudo confirmar la cancelación de su SL ({e}). "
                                    "No se abrirá la posición contraria; revisa Binance. Bot detenido."
                                )
                            record_managed_trade_close(client, sym, current_managed, session_stats, log)
                            managed_positions.pop(sym, None)
                            recent_entries[sym] = time.time()
                            log(f"✅ [{sym}] Posición {old_direction} cerrada. Preparando apertura {signal}.")
                        elif current_managed and current_managed.get("direction") == signal:
                            log(f"[{sym}] Señal {signal} ignorada: ya existe una posición {signal} administrada por el bot.")
                            continue

                        atr_value = float(cur["atr"])
                        if not math.isfinite(atr_value) or atr_value <= 0: continue
                        # Tras cerrar una posición propia, open_trade vuelve a consultar Binance.
                        # Si queda una posición ajena/externa o alguna orden no cancelada, rechazará la entrada.
                        open_trade(client, sym, signal, atr_value, rules[sym], risk_pct, margin_pct,
                                   symbol_configs, hedge_mode, recent_entries, managed_positions, cfg)
                        update_session_stats(session_stats, stats_callback, len(managed_positions))
                    elif closed_this_candle:
                        update_session_stats(session_stats, stats_callback, len(managed_positions))
                except CriticalProtectionError: raise
                except Exception as e: log(f"[{sym}] Error procesando vela: {e}")
            consecutive_errors = 0
            stop_event.wait(5)
        except CriticalProtectionError as e:
            log(f"🛑 BOT DETENIDO POR SEGURIDAD: {e}"); break
        except Exception as e:
            consecutive_errors += 1
            log(f"Error general ({consecutive_errors}/5): {e}")
            if consecutive_errors >= 5: log("🛑 Cinco errores consecutivos. Bot detenido."); break
            stop_event.wait(5)
    log("Escaneo detenido. Las órdenes condicionales ya enviadas a Binance no se cancelan automáticamente.")
