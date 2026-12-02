"use client";

import { useCallback, useEffect, useState } from "react";
import type { FormEvent } from "react";

type BotStatus = {
  state: "stopped" | "starting" | "running" | "stopping" | "error";
  running: boolean;
  started_at: string | null;
  last_error: string | null;
  stats: Record<string, any>;
};

type LogItem = { id: number; created_at: string; message: string };

const SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "LINKUSDT"];
const INTERVALS = ["1m", "3m", "5m", "15m", "30m", "1h", "2h", "4h", "6h", "8h", "12h", "1d", "3d", "1w", "1M"];
const initialForm = {
  symbols: ["DOGEUSDT", "SOLUSDT", "LINKUSDT", "BTCUSDT", "XRPUSDT", "ETHUSDT"],
  interval: "5m", api_key: "", api_secret: "", strategy_mode: "EMA_CROSS",
  ema_fast: "20", ema_slow: "50", atr_period: "14", rsi_period: "14",
  rsi_oversold: "30", rsi_overbought: "70", rsi_sma_enabled: false,
  rsi_sma_period: "14", rsi_sma_lookback: "20", sl_method: "ATR",
  sl_atr: "2", sl_roi_pct: "20", tp_r: "3", tp_roi_pct: "60",
  trail_callback_rate: "1", exit_mode: "TAKE_PROFIT", filter_enabled: true,
  filter_period: "200", direction_mode: "BOTH", breakeven_enabled: false,
  breakeven_trigger_r: "1", risk_pct: "1", margin_pct: "10",
};

type FormState = typeof initialForm;

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, { ...init, cache: "no-store", headers: { "Content-Type": "application/json", ...(init?.headers || {}) } });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || data.message || `Error HTTP ${response.status}`);
  return data as T;
}

function NumberField({ label, value, onChange, step = "any", min }: { label: string; value: string; onChange: (value: string) => void; step?: string; min?: string }) {
  return <label className="field"><span>{label}</span><input type="number" value={value} step={step} min={min} onChange={(event) => onChange(event.target.value)} /></label>;
}

function StatCard({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return <div className="stat-card"><span>{label}</span><strong>{value}</strong>{hint && <small>{hint}</small>}</div>;
}

export default function Home() {
  const [authenticated, setAuthenticated] = useState<boolean | null>(null);
  const [password, setPassword] = useState("");
  const [loginError, setLoginError] = useState("");
  const [form, setForm] = useState<FormState>(initialForm);
  const [status, setStatus] = useState<BotStatus>({ state: "stopped", running: false, started_at: null, last_error: null, stats: {} });
  const [logs, setLogs] = useState<LogItem[]>([]);
  const [lastLogId, setLastLogId] = useState(0);
  const [busy, setBusy] = useState(false);
  const [settingsLoaded, setSettingsLoaded] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [activeTab, setActiveTab] = useState<"connection" | "strategy" | "risk" | "monitor">("connection");

  const update = (key: keyof FormState, value: string | boolean | string[]) => setForm((current) => ({ ...current, [key]: value }));

  const refresh = useCallback(async () => {
    try {
      const current = await requestJson<BotStatus>("/api/backend/bot/status");
      setStatus(current);
      const recent = await requestJson<{ items: LogItem[]; next_id: number }>(`/api/backend/logs?after=${lastLogId}`);
      if (recent.items.length) {
        setLogs((items) => [...items, ...recent.items].slice(-400));
        setLastLogId(recent.next_id);
      }
    } catch (err) {
      const message = err instanceof Error ? err.message : "No se pudo consultar el backend.";
      if (message.includes("Sesión no autorizada")) setAuthenticated(false);
      else setError(message);
    }
  }, [lastLogId]);

  useEffect(() => {
    requestJson<{ authenticated: boolean }>("/api/auth/session")
      .then((result) => setAuthenticated(result.authenticated))
      .catch(() => setAuthenticated(false));
    try {
      const saved = window.localStorage.getItem("futures-control-settings-v1");
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed && typeof parsed === "object") {
          setForm((current) => ({ ...current, ...parsed, api_key: "", api_secret: "" }));
        }
      }
    } catch {
      window.localStorage.removeItem("futures-control-settings-v1");
    }
    setSettingsLoaded(true);
  }, []);

  useEffect(() => {
    if (!settingsLoaded) return;
    const { api_key: _apiKey, api_secret: _apiSecret, ...safeSettings } = form;
    window.localStorage.setItem("futures-control-settings-v1", JSON.stringify(safeSettings));
  }, [form, settingsLoaded]);

  useEffect(() => {
    if (!authenticated) return;
    void refresh();
    const timer = window.setInterval(() => void refresh(), 2500);
    return () => window.clearInterval(timer);
  }, [authenticated, refresh]);

  const stats = status.stats || {};
  const statusLabels: Record<BotStatus["state"], string> = { stopped: "Detenido", starting: "Conectando", running: "En ejecución", stopping: "Deteniendo", error: "Error" };
  const statusLabel = statusLabels[status.state] || "Desconocido";

  async function login(event: FormEvent) {
    event.preventDefault(); setLoginError("");
    try {
      await requestJson("/api/auth/login", { method: "POST", body: JSON.stringify({ password }) });
      setPassword(""); setAuthenticated(true);
    } catch (err) { setLoginError(err instanceof Error ? err.message : "No se pudo iniciar sesión."); }
  }

  async function logout() {
    await requestJson("/api/auth/logout", { method: "POST" });
    setAuthenticated(false); setLogs([]); setLastLogId(0);
  }

  async function startBot(event?: FormEvent) {
    event?.preventDefault(); setError(""); setNotice("");
    if (!form.symbols.length) { setError("Selecciona al menos un mercado."); return; }
    if (!form.api_key.trim() || !form.api_secret.trim()) { setError("Ingresa las credenciales API de Binance."); return; }
    const confirmed = window.confirm("ATENCIÓN: este bot opera en Binance Futures REAL. Puede enviar órdenes con fondos reales y generar pérdidas. ¿Confirmas que deseas iniciarlo?");
    if (!confirmed) return;
    setBusy(true);
    try {
      const payload = {
        ...form,
        ema_fast: Number(form.ema_fast), ema_slow: Number(form.ema_slow), atr_period: Number(form.atr_period),
        rsi_period: Number(form.rsi_period), rsi_oversold: Number(form.rsi_oversold), rsi_overbought: Number(form.rsi_overbought),
        rsi_sma_period: Number(form.rsi_sma_period), rsi_sma_lookback: Number(form.rsi_sma_lookback),
        sl_atr: Number(form.sl_atr), sl_roi_pct: Number(form.sl_roi_pct), tp_r: Number(form.tp_r),
        tp_roi_pct: Number(form.tp_roi_pct), trail_callback_rate: Number(form.trail_callback_rate),
        filter_period: Number(form.filter_period), breakeven_trigger_r: Number(form.breakeven_trigger_r),
        risk_pct: Number(form.risk_pct), margin_pct: Number(form.margin_pct),
      };
      await requestJson("/api/backend/bot/start", { method: "POST", body: JSON.stringify(payload) });
      setForm((current) => ({ ...current, api_key: "", api_secret: "" }));
      setNotice("Solicitud enviada. El motor está conectando con Binance.");
      setLogs([]); setLastLogId(0); await refresh();
    } catch (err) { setError(err instanceof Error ? err.message : "No se pudo iniciar el bot."); }
    finally { setBusy(false); }
  }

  async function stopBot() {
    setBusy(true); setError(""); setNotice("");
    try { await requestJson("/api/backend/bot/stop", { method: "POST" }); setNotice("Solicitud de detención enviada."); await refresh(); }
    catch (err) { setError(err instanceof Error ? err.message : "No se pudo detener el bot."); }
    finally { setBusy(false); }
  }

  if (authenticated === null) return <main className="center-screen"><div className="login-card"><div className="brand-mark">F</div><h1>Futures Control</h1><p>Verificando sesión...</p></div></main>;
  if (!authenticated) return (
    <main className="center-screen">
      <form className="login-card" onSubmit={login}>
        <div className="brand-mark">F</div><p className="eyebrow">PANEL PRIVADO</p><h1>Futures Control</h1>
        <p className="muted">Accede al panel de tu bot de Binance.</p>
        <label className="field"><span>Contraseña de acceso</span><input type="password" value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="current-password" required /></label>
        {loginError && <div className="alert error">{loginError}</div>}
        <button className="button primary full" type="submit">Ingresar al panel</button>
      </form>
    </main>
  );

  const tabs = [
    { id: "connection" as const, number: "01", label: "Conexión y mercado", caption: "API · Símbolos · Temporalidad" },
    { id: "strategy" as const, number: "02", label: "Estrategia", caption: "EMA · RSI · Filtros" },
    { id: "risk" as const, number: "03", label: "Salidas y riesgo", caption: "SL · TP · Capital" },
    { id: "monitor" as const, number: "04", label: "Estadísticas y registro", caption: "Rendimiento · Historial · Logs" },
  ];

  return (
    <main className="app-shell">
      <div className="ambient ambient-one" />
      <div className="ambient ambient-two" />
      <header className="topbar glass-surface">
        <div className="brand">
          <div className="brand-mark small"><span>F</span></div>
          <div><strong>Futures Control</strong><span>BINANCE USDⓈ-M <i /> WEB TERMINAL</span></div>
        </div>
        <div className="top-actions">
          <span className={`status-pill ${status.state}`}><i />{statusLabel}</span>
          <button className="button ghost logout-button" onClick={logout}>Cerrar sesión <span aria-hidden="true">↗</span></button>
        </div>
      </header>

      <section className="hero-row">
        <div>
          <p className="eyebrow">CENTRO DE CONTROL / TRADING AUTOMATIZADO</p>
          <h1>Binance <span>Futures</span> Bot</h1>
          <p className="hero-copy">Configura, ejecuta y supervisa tu estrategia desde un solo lugar.</p>
        </div>
        <div className="real-badge"><span className="real-dot" /> CONEXIÓN DE PRODUCCIÓN <b>·</b> FONDOS REALES</div>
      </section>

      {(error || notice) && <div className={`alert glass-surface ${error ? "error" : "success"}`}>{error || notice}<button onClick={() => { setError(""); setNotice(""); }}>×</button></div>}

      <section className="control-bar glass-surface">
        <div className="control-copy"><span className={`control-indicator ${status.running ? "active" : ""}`} /><div><strong>{status.running ? "Motor en ejecución" : status.state === "starting" ? "Conectando con Binance" : "Motor detenido"}</strong><small>{status.running ? "El bot está supervisando los mercados seleccionados" : "Configura los parámetros antes de iniciar"}</small></div></div>
        <div className="control-actions">
          <button className="button primary start-button" type="button" onClick={() => void startBot()} disabled={busy || status.running}>▶ <span>{busy ? "PROCESANDO" : "INICIAR BOT"}</span></button>
          <button className="button stop-button" type="button" onClick={stopBot} disabled={busy || !status.running}>■ <span>DETENER BOT</span></button>
        </div>
      </section>

      <nav className="tab-bar glass-surface" role="tablist" aria-label="Configuración del bot">
        {tabs.map((tab) => (
          <button key={tab.id} type="button" role="tab" aria-selected={activeTab === tab.id} className={`tab-button ${activeTab === tab.id ? "active" : ""}`} onClick={() => setActiveTab(tab.id)}>
            <span className="tab-number">{tab.number}</span>
            <span className="tab-label-wrap"><strong>{tab.label}</strong><small>{tab.caption}</small></span>
            <span className="tab-chevron" aria-hidden="true">›</span>
          </button>
        ))}
      </nav>

      <div className="tab-content glass-surface" role="tabpanel">
        {activeTab === "connection" && <section className="tab-panel">
          <div className="panel-heading"><div><p className="eyebrow">01 / CONFIGURACIÓN INICIAL</p><h2>Conexión y mercado</h2><p className="section-description">Conecta tu cuenta de Binance y define qué mercados va a analizar el bot.</p></div><span className="section-mark">API</span></div>
          <div className="content-grid connection-grid">
            <div className="inner-card">
              <div className="inner-card-heading"><span className="mini-icon">⌘</span><div><h3>Credenciales Binance</h3><p>Acceso API seguro para Futures</p></div><span className="secure-tag">● PRIVADO</span></div>
              <div className="two-cols">
                <label className="field"><span>API Key</span><input type="password" autoComplete="off" value={form.api_key} onChange={(e) => update("api_key", e.target.value)} placeholder="Pega tu API Key" /></label>
                <label className="field"><span>API Secret</span><input type="password" autoComplete="off" value={form.api_secret} onChange={(e) => update("api_secret", e.target.value)} placeholder="Pega tu API Secret" /></label>
              </div>
              <div className="inline-info"><span>i</span><p>Las credenciales se envían al backend por HTTPS y permanecen en memoria durante la ejecución. No se guardan en el navegador ni en disco.</p></div>
            </div>
            <div className="inner-card market-card">
              <div className="inner-card-heading"><span className="mini-icon">◈</span><div><h3>Parámetros de mercado</h3><p>Temporalidad y activos a supervisar</p></div></div>
              <label className="field"><span>Temporalidad de vela</span><select value={form.interval} onChange={(e) => update("interval", e.target.value)}>{INTERVALS.map((item) => <option key={item}>{item}</option>)}</select></label>
              <div className="field"><span>Mercados seleccionados <b className="field-count">{form.symbols.length} de {SYMBOLS.length}</b></span><div className="symbol-grid">{SYMBOLS.map((symbol) => <label className={`check-chip ${form.symbols.includes(symbol) ? "checked" : ""}`} key={symbol}><input type="checkbox" checked={form.symbols.includes(symbol)} onChange={(e) => update("symbols", e.target.checked ? [...form.symbols, symbol] : form.symbols.filter((s) => s !== symbol))} /><span>{symbol.replace("USDT", "")}</span><small>USDT</small></label>)}</div></div>
            </div>
          </div>
          <div className="bottom-hint"><span>◌</span> Los parámetros de mercado se recuerdan automáticamente en este navegador. Las claves API se solicitan cada vez que inicias el bot.</div>
        </section>}

        {activeTab === "strategy" && <section className="tab-panel">
          <div className="panel-heading"><div><p className="eyebrow">02 / LÓGICA DE ENTRADA</p><h2>Estrategia</h2><p className="section-description">Elige cómo detectar oportunidades y qué filtros deben cumplirse antes de abrir una posición.</p></div><span className="section-mark">ENTRY</span></div>
          <div className="strategy-selector">
            <label className={`strategy-option ${form.strategy_mode === "EMA_CROSS" ? "selected" : ""}`}><input type="radio" name="strategy_mode" checked={form.strategy_mode === "EMA_CROSS"} onChange={() => update("strategy_mode", "EMA_CROSS")} /><span className="strategy-glyph">∿</span><span><b>Cruce de EMAs</b><small>Señal por cruce de medias exponenciales</small></span><i>{form.strategy_mode === "EMA_CROSS" ? "✓" : ""}</i></label>
            <label className={`strategy-option ${form.strategy_mode === "RSI" ? "selected" : ""}`}><input type="radio" name="strategy_mode" checked={form.strategy_mode === "RSI"} onChange={() => update("strategy_mode", "RSI")} /><span className="strategy-glyph">⌁</span><span><b>RSI · Giro de zona extrema</b><small>Busca rebotes desde sobreventa o sobrecompra</small></span><i>{form.strategy_mode === "RSI" ? "✓" : ""}</i></label>
          </div>
          {form.strategy_mode === "EMA_CROSS" ? <div className="inner-card strategy-settings">
            <div className="inner-card-heading"><span className="mini-icon">∿</span><div><h3>Parámetros EMA</h3><p>Velocidad de señal y filtro direccional</p></div><span className="tag">EMA CROSS</span></div>
            <div className="three-cols"><NumberField label="EMA rápida" value={form.ema_fast} onChange={(v) => update("ema_fast", v)} min="1" step="1" /><NumberField label="EMA lenta" value={form.ema_slow} onChange={(v) => update("ema_slow", v)} min="2" step="1" /><NumberField label="ATR · período" value={form.atr_period} onChange={(v) => update("atr_period", v)} min="2" step="1" /></div>
            <label className="switch-row"><input type="checkbox" checked={form.filter_enabled} onChange={(e) => update("filter_enabled", e.target.checked)} /><span><b>Filtro de tendencia EMA</b><small>LONG sobre la EMA de filtro; SHORT bajo ella.</small></span><i className="switch-visual" /></label>
            <div className="two-cols"><NumberField label="Período EMA filtro" value={form.filter_period} onChange={(v) => update("filter_period", v)} min="2" step="1" /><label className="field"><span>Dirección permitida (sin filtro)</span><select value={form.direction_mode} disabled={form.filter_enabled} onChange={(e) => update("direction_mode", e.target.value)}><option value="BOTH">LONG y SHORT</option><option value="LONG">Solo LONG</option><option value="SHORT">Solo SHORT</option></select></label></div>
          </div> : <div className="inner-card strategy-settings">
            <div className="inner-card-heading"><span className="mini-icon">⌁</span><div><h3>Parámetros RSI</h3><p>Niveles de sobrecompra y sobreventa</p></div><span className="tag">RSI</span></div>
            <div className="three-cols"><NumberField label="Período RSI" value={form.rsi_period} onChange={(v) => update("rsi_period", v)} min="2" step="1" /><NumberField label="Sobreventa · LONG" value={form.rsi_oversold} onChange={(v) => update("rsi_oversold", v)} min="1" /><NumberField label="Sobrecompra · SHORT" value={form.rsi_overbought} onChange={(v) => update("rsi_overbought", v)} min="1" /></div>
            <label className="switch-row"><input type="checkbox" checked={form.rsi_sma_enabled} onChange={(e) => update("rsi_sma_enabled", e.target.checked)} /><span><b>Activar filtro SMA del RSI</b><small>Exige cruce RSI/SMA después de visitar la zona extrema.</small></span><i className="switch-visual" /></label>
            <div className="two-cols"><NumberField label="Período SMA RSI" value={form.rsi_sma_period} onChange={(v) => update("rsi_sma_period", v)} min="2" step="1" /><NumberField label="Ventana zona extrema (velas)" value={form.rsi_sma_lookback} onChange={(v) => update("rsi_sma_lookback", v)} min="1" step="1" /></div>
            <NumberField label="ATR · período para Stop Loss" value={form.atr_period} onChange={(v) => update("atr_period", v)} min="2" step="1" />
          </div>}
          <div className="bottom-hint"><span>ⓘ</span> La estrategia activa define las señales de entrada. Las reglas de salida se configuran en la pestaña «Salidas y riesgo».</div>
        </section>}

        {activeTab === "risk" && <section className="tab-panel">
          <div className="panel-heading"><div><p className="eyebrow">03 / GESTIÓN DE POSICIÓN</p><h2>Salidas y riesgo</h2><p className="section-description">Define los mecanismos de protección y los límites de capital para cada operación.</p></div><span className="section-mark">RISK</span></div>
          <div className="content-grid risk-grid">
            <div className="inner-card">
              <div className="inner-card-heading"><span className="mini-icon">⌖</span><div><h3>Stop Loss y Take Profit</h3><p>Reglas de protección y cierre</p></div></div>
              <div className="two-cols"><label className="field"><span>Método Stop Loss</span><select value={form.sl_method} onChange={(e) => update("sl_method", e.target.value)}><option value="ATR">ATR</option><option value="ROI">ROI (%)</option></select></label><label className="field"><span>Tipo de salida</span><select value={form.exit_mode} onChange={(e) => update("exit_mode", e.target.value)}><option value="TAKE_PROFIT">Take Profit fijo</option><option value="TRAILING_STOP">Trailing Stop</option><option value="EMA_CROSS">Cruce contrario EMA</option></select></label></div>
              <div className="two-cols">{form.sl_method === "ATR" ? <NumberField label="Stop Loss · multiplicador ATR" value={form.sl_atr} onChange={(v) => update("sl_atr", v)} min="0.01" /> : <NumberField label="Stop Loss · ROI de pérdida (%)" value={form.sl_roi_pct} onChange={(v) => update("sl_roi_pct", v)} min="0.01" />}
                {form.exit_mode === "TAKE_PROFIT" && (form.sl_method === "ATR" ? <NumberField label="Take Profit · múltiplos R" value={form.tp_r} onChange={(v) => update("tp_r", v)} min="0.01" /> : <NumberField label="Take Profit · ROI (%)" value={form.tp_roi_pct} onChange={(v) => update("tp_roi_pct", v)} min="0.01" />)}
                {form.exit_mode === "TRAILING_STOP" && <NumberField label="Trailing callback (%)" value={form.trail_callback_rate} onChange={(v) => update("trail_callback_rate", v)} min="0.1" />}</div>
              <div className="inline-info"><span>i</span><p>El Stop Loss se instala directamente en Binance. El cierre por cruce contrario EMA necesita que el backend permanezca activo.</p></div>
            </div>
            <div className="inner-card">
              <div className="inner-card-heading"><span className="mini-icon">◉</span><div><h3>Break-even automático</h3><p>Protege la operación al alcanzar beneficio</p></div></div>
              <label className="switch-row"><input type="checkbox" checked={form.breakeven_enabled} onChange={(e) => update("breakeven_enabled", e.target.checked)} /><span><b>Activar break-even</b><small>Mueve el Stop Loss al precio de entrada al alcanzar el umbral.</small></span><i className="switch-visual" /></label>
              <NumberField label="Activar al alcanzar (R)" value={form.breakeven_trigger_r} onChange={(v) => update("breakeven_trigger_r", v)} min="0.01" />
              <div className="risk-callout"><b>Importante</b><p>El break-even se gestiona desde el motor Python. Si el backend se detiene, esta función deja de actualizar la protección.</p></div>
            </div>
          </div>
          <div className="inner-card capital-card">
            <div className="inner-card-heading"><span className="mini-icon">＄</span><div><h3>Gestión de capital</h3><p>Exposición permitida por operación</p></div></div>
            <div className="two-cols"><NumberField label="Riesgo máximo por operación (%)" value={form.risk_pct} onChange={(v) => update("risk_pct", v)} min="0.01" /><NumberField label="Margen por operación (%)" value={form.margin_pct} onChange={(v) => update("margin_pct", v)} min="0.01" /></div>
            <p className="field-help">El apalancamiento no se modifica desde esta aplicación: se utiliza el configurado en Binance.</p>
          </div>
        </section>}

        {activeTab === "monitor" && <section className="tab-panel">
          <div className="panel-heading"><div><p className="eyebrow">04 / MONITOREO</p><h2>Estadísticas y registro</h2><p className="section-description">Rendimiento de la sesión, operaciones cerradas y actividad reciente del motor.</p></div><span className={`monitor-live-tag ${status.running ? "live" : ""}`}><i /> {status.running ? "ACTUALIZACIÓN EN VIVO" : "MOTOR INACTIVO"}</span></div>
          <div className="monitor-overview">
            <div className="monitor-main glass-inset"><span className="metric-label">ESTADO DEL MOTOR</span><strong>{statusLabel}</strong><small>{status.started_at ? `En ejecución desde ${new Date(status.started_at).toLocaleString("es-CL")}` : "No hay una ejecución activa"}</small>{status.last_error && <div className="alert error">{status.last_error}</div>}</div>
            <div className="monitor-micro-grid"><div className="mini-metric"><span>Ganadoras</span><b>{stats.wins ?? "—"}</b></div><div className="mini-metric"><span>Perdedoras</span><b>{stats.losses ?? "—"}</b></div><div className="mini-metric"><span>Saldo inicial</span><b>{stats.initial_balance === undefined ? "—" : `${Number(stats.initial_balance).toFixed(2)} USDT`}</b></div></div>
          </div>
          <div className="stats-grid">
            <StatCard label="PnL neto de sesión" value={stats.net_pnl === undefined ? "—" : `${Number(stats.net_pnl).toFixed(2)} USDT`} hint="Resultado neto registrado" />
            <StatCard label="Win rate" value={stats.win_rate === undefined ? "—" : `${Number(stats.win_rate).toFixed(1)}%`} />
            <StatCard label="Operaciones cerradas" value={stats.closed === undefined ? "—" : String(stats.closed)} />
            <StatCard label="Factor de beneficio" value={stats.profit_factor === undefined ? "—" : String(stats.profit_factor === "∞" ? "∞" : Number(stats.profit_factor).toFixed(2))} />
            <StatCard label="Posiciones del bot" value={stats.open_positions === undefined ? "—" : String(stats.open_positions)} />
            <StatCard label="Drawdown máx." value={stats.max_drawdown_pct === undefined ? "—" : `${Number(stats.max_drawdown_pct).toFixed(2)}%`} />
          </div>
          <div className="monitor-columns">
            <div className="inner-card"><div className="inner-card-heading"><span className="mini-icon">▤</span><div><h3>Operaciones cerradas</h3><p>Últimas operaciones de esta sesión</p></div><span className="tag">{stats.trades?.length ?? 0} registros</span></div>
              <div className="table-wrap"><table><thead><tr><th>Hora</th><th>Par</th><th>Lado</th><th>PnL neto</th></tr></thead><tbody>{(stats.trades || []).slice(-20).reverse().map((trade: any, index: number) => <tr key={`${trade.time}-${index}`}><td>{trade.time || "—"}</td><td>{trade.symbol}</td><td><span className={trade.direction === "LONG" ? "long" : "short"}>{trade.direction}</span></td><td className={trade.net_pnl > 0 ? "positive" : trade.net_pnl < 0 ? "negative" : ""}>{trade.net_pnl == null ? "—" : `${Number(trade.net_pnl).toFixed(3)} USDT`}</td></tr>)}</tbody></table>{!stats.trades?.length && <p className="empty">Todavía no hay operaciones cerradas en esta sesión.</p>}</div>
            </div>
            <div className="inner-card"><div className="inner-card-heading"><span className="mini-icon">⌁</span><div><h3>Registro de actividad</h3><p>Mensajes del backend en tiempo real</p></div><button className="button ghost compact" onClick={() => setLogs([])}>Limpiar vista</button></div>
              <div className="logs">{logs.length ? logs.slice().reverse().map((item) => <div className="log-line" key={item.id}><time>{new Date(item.created_at).toLocaleTimeString("es-CL")}</time><span>{item.message}</span></div>) : <p className="empty">Esperando mensajes del backend...</p>}</div>
            </div>
          </div>
          <div className="bottom-hint"><span>ⓘ</span> Las estadísticas y los registros pertenecen a la sesión actual del backend; se reinician cuando el contenedor se reinicia.</div>
        </section>}
      </div>

      <footer>FUTURES CONTROL <i /> PYTHON ENGINE <i /> FRONTEND NEXT.JS</footer>
    </main>
  );
}
