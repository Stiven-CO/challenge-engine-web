/* Challenge Engine — utilidades compartidas por todas las páginas. */
"use strict";

const CE = (() => {
  const CLAVE_CORRIDAS = "ce.corridas.v1";

  // ---------------------------------------------------------------- formato
  const fmtUSD = new Intl.NumberFormat("es-CO", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
  const fmtNum = (d = 2) => new Intl.NumberFormat("es-CO", { maximumFractionDigits: d, minimumFractionDigits: d });

  function usd(v) {
    if (v === null || v === undefined || Number.isNaN(v)) return "—";
    return fmtUSD.format(v);
  }
  function pct(v, d = 1) {
    if (v === null || v === undefined || Number.isNaN(v)) return "—";
    return `${fmtNum(d).format(v * 100)} %`;
  }
  function num(v, d = 2) {
    if (v === null || v === undefined || Number.isNaN(v)) return "—";
    return fmtNum(d).format(v);
  }
  function fecha(iso) {
    try {
      return new Date(iso).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" });
    } catch { return iso; }
  }
  function escapar(texto) {
    return String(texto ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // ---------------------------------------------------------------- corridas guardadas (solo este navegador)
  function listarCorridas() {
    try {
      const crudo = localStorage.getItem(CLAVE_CORRIDAS);
      const lista = crudo ? JSON.parse(crudo) : [];
      return Array.isArray(lista) ? lista : [];
    } catch { return []; }
  }
  function escribirCorridas(lista) {
    try {
      localStorage.setItem(CLAVE_CORRIDAS, JSON.stringify(lista));
      return true;
    } catch { return false; }
  }
  function guardarCorrida(corrida) {
    const lista = listarCorridas();
    lista.unshift(corrida);
    return escribirCorridas(lista);
  }
  function eliminarCorrida(id) {
    return escribirCorridas(listarCorridas().filter(c => c.id !== id));
  }
  function obtenerCorrida(id) {
    return listarCorridas().find(c => c.id === id) || null;
  }
  function actualizarCorrida(id, cambios) {
    const lista = listarCorridas();
    const i = lista.findIndex(c => c.id === id);
    if (i < 0) return false;
    lista[i] = { ...lista[i], ...cambios };
    return escribirCorridas(lista);
  }
  function nuevoId() {
    return `run-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
  }

  // ---------------------------------------------------------------- exportación
  function descargar(nombre, contenido, tipo) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([contenido], { type: tipo }));
    a.download = nombre;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  const x100 = v => (v == null ? null : v * 100);
  // [encabezado, extractor]. Los porcentajes van de 0 a 100; un dato que la corrida no tiene queda vacío.
  const COLUMNAS_CSV = [
    ["Nombre", c => c.nombre],
    ["Fecha", c => c.fecha],
    ["Versión del motor", c => c.motor],
    ["Sistema", c => (c.entrada.sistema.origen === "archivo" ? c.entrada.archivo?.nombre || "archivo" : "sintético")],
    ["Trades del archivo", c => (c.entrada.sistema.origen === "archivo" ? c.entrada.archivo?.n_trades : null)],
    ["Acierto %", c => x100(c.entrada.sistema.origen === "archivo" ? c.entrada.archivo?.acierto : c.entrada.sistema.pi)],
    ["Riesgo evaluación USD", c => c.entrada.sistema.riesgo],
    ["R:R evaluación", c => c.entrada.sistema.rr],
    ["Ganancia por trade evaluación USD", c => c.entrada.sistema.riesgo * c.entrada.sistema.rr],
    ["Riesgo fondeo USD", c => c.entrada.sistema.riesgo_fondeo],
    ["R:R fondeo", c => c.entrada.sistema.rr_fondeo],
    ["Retiros objetivo", c => c.entrada.sistema.retiros_objetivo],
    // rentabilidad
    ["Valor esperado por prueba USD", c => c.resultado.EV_per_challenge_usd],
    ["ROI por prueba %", c => c.resultado.roi_per_challenge_pct],
    ["Mediana USD", c => c.resultado.median_X_i_usd],
    ["Percentil 5 USD", c => c.resultado.percentiles_X_i_usd?.[5]],
    ["Percentil 95 USD", c => c.resultado.percentiles_X_i_usd?.[95]],
    ["Retiros promedio", c => c.resultado.avg_n_payouts],
    // riesgo
    ["Prob. de terminar con ganancia %", c => x100(c.resultado.p_X_i_positive)],
    ["Prob. fallo evaluación %", c => x100(c.resultado.p_fail_evaluacion)],
    ["Prob. fallo fondeo %", c => x100(c.resultado.p_fail_fondeo)],
    ["Prob. de cobrar el 1er retiro %", c => x100(c.resultado.p_completo_ciclo?.[1])],
    ["Capital para pruebas USD", c => c.entrada.params.capital_negocio],
    ["Pruebas que paga el capital", c => c.entrada.params.n_pruebas],
    // la ruina en las pruebas que el capital ya paga es siempre 0: se exportan horizontes fijos, comparables entre corridas
    ["Prob. de ruina en 20 pruebas %", c => x100(c.resultado.business_risk?.[20]?.p_ruin)],
    ["Prob. de ruina en 40 pruebas %", c => x100(c.resultado.business_risk?.[40]?.p_ruin)],
    // tiempo
    ["Días de fondeo hasta el 1er retiro", c => c.resultado.dias_promedio_primer_retiro_fondeo],
    ["Calendario: tramos", c => c.secuencias?.n_divisiones],
    ["Calendario: días hasta el 1er retiro", c => c.secuencias?.metricas.dias_promedio_hasta_primer_retiro],
    ["Calendario: días hasta el 1er retiro en orden real", c => c.secuencias?.orden_real.dia_primer_retiro],
    ["Calendario: nº de prueba del 1er retiro", c => c.secuencias?.metricas.numero_challenge_promedio_primer_retiro],
    ["Calendario: órdenes sin ningún retiro %", c => x100(c.secuencias?.metricas.p_secuencias_sin_retiro)],
    ["Calendario: órdenes que recuperan las tarifas %", c => x100(c.secuencias?.metricas.fraccion_reordenamientos_recupera_tarifas)],
    ["Calendario: días hasta recuperar las tarifas", c => c.secuencias?.metricas.dias_promedio_hasta_recupero_tarifas],
    ["Calendario: versión del motor", c => c.secuencias?.motor],
    // reglas y parámetros
    ["Cuenta USD", c => c.entrada.reglas.A0],
    ["Costo de la prueba USD", c => c.entrada.reglas.coste_examen],
    ["Meta evaluación USD", c => c.entrada.reglas.target_evaluacion],
    ["Pérdida máxima evaluación USD", c => c.entrada.reglas.drawdown_evaluacion],
    ["Pérdida máxima fondeo USD", c => c.entrada.reglas.drawdown_fondeo],
    ["Límite diario evaluación USD", c => c.entrada.reglas.pausa_diaria_dll_evaluacion],
    ["Límite diario fondeo USD", c => c.entrada.reglas.pausa_diaria_dll],
    ["Consistencia evaluación %", c => x100(c.entrada.reglas.consistencia_pct_evaluacion)],
    ["Consistencia fondeo %", c => x100(c.entrada.reglas.consistencia_pct_fondeo)],
    ["Trayectorias", c => c.resultado.n_paths],
    ["Semilla", c => c.resultado.seed],
    ["Horizonte días", c => c.entrada.params.horizon_days],
    ["Largo de bloque días", c => c.entrada.params.block_len_days],
  ];

  // «;» como separador y punto decimal
  function celdaCSV(v) {
    if (v == null || Number.isNaN(v)) return "";
    if (typeof v === "number") return String(+v.toFixed(4));
    const texto = /^[=+\-@]/.test(v) ? `'${v}` : String(v);   // un texto no debe abrirse como fórmula
    return /[";\r\n]/.test(texto) ? `"${texto.replace(/"/g, '""')}"` : texto;
  }
  function corridasACSV(lista) {
    const filas = [COLUMNAS_CSV.map(([titulo]) => titulo), ...lista.map(c => COLUMNAS_CSV.map(([, f]) => f(c)))];
    return "\ufeff" + filas.map(f => f.map(celdaCSV).join(";")).join("\r\n") + "\r\n";
  }

  return { usd, pct, num, fecha, escapar, listarCorridas, escribirCorridas, guardarCorrida, eliminarCorrida, obtenerCorrida, actualizarCorrida, nuevoId,
           descargar, corridasACSV };
})();
