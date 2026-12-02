from __future__ import annotations

import contextlib
import io
import math
import threading
from collections import deque
from datetime import datetime, timezone
from typing import Any

from .config import settings
from . import trading_engine


class BotController:
    """Controlador de una única instancia del motor dentro del proceso."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._state = "stopped"
        self._started_at: str | None = None
        self._last_error: str | None = None
        self._stats: dict[str, Any] = {}
        self._logs: deque[dict[str, Any]] = deque(maxlen=max(100, settings.log_buffer_size))
        self._next_log_id = 1
        self._safe_config: dict[str, Any] = {}

    def log(self, message: str) -> None:
        text = str(message)
        with self._lock:
            if "BOT DETENIDO POR SEGURIDAD" in text or "Cinco errores consecutivos" in text or text.startswith("ERROR FATAL:"):
                self._last_error = text
                self._state = "error"
            self._logs.append({
                "id": self._next_log_id,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "message": text,
            })
            self._next_log_id += 1

    def update_stats(self, payload: dict[str, Any]) -> None:
        clean = dict(payload)
        factor = clean.get("profit_factor")
        if isinstance(factor, float) and not math.isfinite(factor):
            clean["profit_factor"] = "∞"
        with self._lock:
            self._stats = clean

    def start(self, config: dict[str, Any]) -> None:
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise RuntimeError("El bot ya está iniciado o se está iniciando.")
            if not config.get("api_key") or not config.get("api_secret"):
                raise ValueError("Debes ingresar API Key y API Secret de Binance.")
            self._stop_event.clear()
            self._state = "starting"
            self._last_error = None
            self._started_at = datetime.now(timezone.utc).isoformat()
            self._stats = {}
            self._safe_config = {
                key: value for key, value in config.items()
                if key not in {"api_key", "api_secret"}
            }
            self.log("Solicitud recibida. Inicializando conexión con Binance Futures REAL...")
            self._thread = threading.Thread(
                target=self._run, args=(config,), name="binance-futures-engine", daemon=True
            )
            self._thread.start()

    def _run(self, config: dict[str, Any]) -> None:
        try:
            with contextlib.redirect_stdout(_ThreadLogWriter(self)), contextlib.redirect_stderr(_ThreadLogWriter(self)):
                with self._lock:
                    self._state = "running"
                trading_engine.run_bot(config, self.log, self._stop_event, self.update_stats)
        except Exception as exc:
            self._last_error = str(exc)
            self.log(f"ERROR FATAL: {exc}")
            with self._lock:
                self._state = "error"
        finally:
            with self._lock:
                if self._state != "error":
                    self._state = "stopped"
            self.log("Motor finalizado.")

    def stop(self) -> None:
        with self._lock:
            if not self._thread or not self._thread.is_alive():
                self._state = "stopped"
                return
            self._state = "stopping"
            self._stop_event.set()
            self.log("Solicitud de detención enviada. Esperando el cierre del ciclo actual...")

    def shutdown(self, timeout: float = 25.0) -> None:
        self.stop()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=timeout)

    def status(self) -> dict[str, Any]:
        with self._lock:
            alive = bool(self._thread and self._thread.is_alive())
            if not alive and self._state not in {"error"}:
                self._state = "stopped"
            return {
                "state": self._state,
                "running": alive,
                "started_at": self._started_at,
                "last_error": self._last_error,
                "stats": dict(self._stats),
                "config": dict(self._safe_config),
            }

    def logs(self, after: int = 0) -> dict[str, Any]:
        with self._lock:
            items = [item for item in self._logs if item["id"] > after]
            return {"items": items, "next_id": self._next_log_id - 1}


class _ThreadLogWriter(io.TextIOBase):
    def __init__(self, controller: BotController):
        self.controller = controller
        self._buffer = ""

    def write(self, text: str) -> int:
        self._buffer += str(text)
        while "\n" in self._buffer:
            line, self._buffer = self._buffer.split("\n", 1)
            if line.strip():
                self.controller.log(line.rstrip())
        return len(text)

    def flush(self) -> None:
        if self._buffer.strip():
            self.controller.log(self._buffer.rstrip())
        self._buffer = ""


controller = BotController()
