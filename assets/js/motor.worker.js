/* Challenge Engine — Web Worker que ejecuta el motor Python con Pyodide (WebAssembly).
   Corre fuera del hilo de la interfaz para que la página no se congele mientras simula. */
"use strict";

const PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.2/full/";
const MODULOS = ["__init__.py", "challenge_engine_sim.py", "day_index.py", "synthetic_trades.py", "derivation.py", "VERSION"];

importScripts(`${PYODIDE_URL}pyodide.js`);

const PUENTE_PY = `
import json, math
import numpy as np
from engine.derivation import combinar
from engine.challenge_engine_sim import simulate, business_risk, sample_growth_paths, simulate_calendar_sequences
from engine.synthetic_trades import generar_trade_file_sintetico

K_RUINA = [1, 3, 5, 10, 20, 40]
MAX_K_RUINA = 200   # tope de la fila "tu capital" (igual que MAX_PRUEBAS_RUINA en simular.js)
MAX_K_CRECIMIENTO = 100   # horizonte de la grafica de crecimiento: pruebas que paga el capital, tope 100
K_CRECIMIENTO_SIN_COSTO = 40   # si la prueba no tiene costo no hay "pruebas que paga el capital"
BINS_HISTOGRAMA = 30

def _limpiar(x):
    """Convierte a tipos JSON validos: numpy -> python, NaN/inf -> None, claves -> str."""
    if isinstance(x, dict):
        return {str(k): _limpiar(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_limpiar(v) for v in x]
    if isinstance(x, np.ndarray):
        return _limpiar(x.tolist())
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        x = float(x)
        return x if math.isfinite(x) else None
    return x

def ejecutar(payload_json):
    p = json.loads(payload_json)
    prm = p["params"]
    try:
        config, avisos = combinar(p["reglas"], p["sistema"])
        kw = dict(seed=int(prm["seed"]), n_paths=int(prm["n_paths"]),
                  horizon_days=int(prm["horizon_days"]), block_len_days=int(prm["block_len_days"]))
        if p.get("trades"):
            r = simulate(config, p["trades"], **kw)
        else:
            r = simulate(config, pi=float(prm["pi"]), trades_per_day=int(prm["trades_per_day"]), **kw)
    except ValueError as e:
        return json.dumps({"ok": False, "error": str(e)})
    muestra = r.pop("_X_i_sample")
    n_capital = prm.get("n_pruebas")   # pruebas que paga el capital; None si la prueba no tiene costo
    ks = sorted(set(K_RUINA + ([min(int(n_capital), MAX_K_RUINA)] if n_capital else [])))
    r["business_risk"] = business_risk(muestra, ks, capital_negocio=float(prm["capital_negocio"]),
                                       coste_examen=float(config["coste_examen"]))
    k_crec = min(int(n_capital), MAX_K_CRECIMIENTO) if n_capital else K_CRECIMIENTO_SIN_COSTO
    r["crecimiento"] = {"trayectorias": sample_growth_paths(muestra, float(prm["capital_negocio"]), k_crec, n_sample_paths=8)}
    conteos, bordes = np.histogram(muestra, bins=BINS_HISTOGRAMA)
    r["histograma_X_i"] = {"bordes": bordes, "fracciones": conteos / len(muestra)}
    r["percentiles_X_i_usd"] = {q: float(np.percentile(muestra, q)) for q in (5, 25, 50, 75, 95)}
    return json.dumps(_limpiar({"ok": True, "avisos": avisos, "config": config, "resultado": r}))

def ejecutar_secuencias(payload_json):
    """Secuencias de calendario: el historial partido en n_divisiones tramos, recorrido en todos los
    ordenes posibles encadenando pruebas. Con sistema sintetico se recorre el mismo historial
    sintetico que genera simulate() (misma semilla y horizonte)."""
    p = json.loads(payload_json)
    prm = p["params"]
    try:
        config, _ = combinar(p["reglas"], p["sistema"])
        trades = p.get("trades") or generar_trade_file_sintetico(
            float(prm["pi"]), int(prm["trades_per_day"]), int(prm["horizon_days"]), int(prm["seed"]))
        res = simulate_calendar_sequences(config, trades, float(prm["capital_negocio"]),
                                          n_divisiones=int(prm["n_divisiones"]),
                                          seed_margen_flotante=int(prm["seed"]))
    except ValueError as e:
        return json.dumps({"ok": False, "error": str(e)})
    secuencias = [{
        "orden": s["orden_divisiones"], "es_orden_real": s["es_orden_real"], "aun_activo": s["aun_activo"],
        "n_challenges_completados": s["n_challenges_completados"], "path": s["path"],
        "dia_primer_retiro": s["dia_primer_retiro"], "dias_hasta_recupero_tarifas": s["dias_hasta_recupero_tarifas"],
    } for s in res["secuencias"]]
    return json.dumps(_limpiar({"ok": True, "secuencias": {
        "n_divisiones": int(prm["n_divisiones"]), "n_dias": res["secuencias"][0]["n_real_days_usados"],
        "seed": int(prm["seed"]),
        "metricas": res["metricas"], "secuencias": secuencias}}))
`;

let pyodide = null;
let funciones = null;   // tipo de mensaje -> función Python del puente

async function iniciar() {
  try {
    pyodide = await loadPyodide({ indexURL: PYODIDE_URL });
    await pyodide.loadPackage("numpy");
    pyodide.FS.mkdirTree("/home/pyodide/engine");
    const base = new URL("../../py/engine/", self.location.href);
    await Promise.all(MODULOS.map(async nombre => {
      const resp = await fetch(new URL(nombre, base));
      if (!resp.ok) throw new Error(`no se encontró ${nombre} (${resp.status})`);
      pyodide.FS.writeFile(`/home/pyodide/engine/${nombre}`, await resp.text());
    }));
    pyodide.runPython("import sys; sys.path.insert(0, '/home/pyodide')");
    pyodide.runPython(PUENTE_PY);
    funciones = { simular: pyodide.globals.get("ejecutar"), secuencias: pyodide.globals.get("ejecutar_secuencias") };
    const version = pyodide.FS.readFile("/home/pyodide/engine/VERSION", { encoding: "utf8" }).trim();
    const python = pyodide.runPython("import sys; sys.version.split()[0]");
    self.postMessage({ tipo: "listo", version, python });
  } catch (err) {
    self.postMessage({ tipo: "error-carga", mensaje: String(err.message || err) });
  }
}

const listo = iniciar();

self.onmessage = async ({ data }) => {
  if (!["simular", "secuencias"].includes(data.tipo)) return;
  await listo;
  if (!funciones) {
    self.postMessage({ tipo: "resultado", ok: false, error: "el motor no está cargado." });
    return;
  }
  try {
    const respuesta = JSON.parse(funciones[data.tipo](JSON.stringify(data.payload)));
    self.postMessage({ tipo: "resultado", ...respuesta });
  } catch (err) {
    self.postMessage({ tipo: "resultado", ok: false, error: `error inesperado del motor: ${err.message || err}` });
  }
};
