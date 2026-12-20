/* Challenge Engine — página Simular: asistente de 4 pasos (Reglas → Sistema → Simular → Resultados). */
"use strict";

(() => {
  const $ = (sel, raiz = document) => raiz.querySelector(sel);
  const $$ = (sel, raiz = document) => [...raiz.querySelectorAll(sel)];

  // ================================================================ ejemplos de reglas
  const PRESETS = {
    ejemplo25k: {
      A0: 25000, target_evaluacion: 1250, drawdown_evaluacion: 1000, coste_examen: 50,
      drawdown_fondeo: 1000, pausa_diaria_dll: 600, consistencia_pct_fondeo: null,
      dias_minimos_ciclo: 0, tope_maximo_retiro_fijo: 1000, pct_reparticion_ganancias: 0.9,
      pausa_diaria_dll_evaluacion: 600, consistencia_pct_evaluacion: 0.5, disparo_drawdown_flotante: true,
      tipo_drawdown: "eod_trailing", drawdown_congelamiento_en: 26100, drawdown_congelamiento_valor: 25100,
      dias_minimos_ciclo_tipo: "rentables", ganancia_minima_dia_rentable: null,
      tope_maximo_retiro_pct_ganancia: 0.5, colchon_ciclo: 0,
    },
    vacio: {},
  };

  // nombres de campos del motor -> etiqueta visible (para traducir errores y avisos del motor)
  const ETIQUETAS = {
    A0: "Capital de la cuenta", target_evaluacion: "Meta de ganancia", drawdown_evaluacion: "Pérdida máxima (evaluación)",
    coste_examen: "Costo de la prueba", drawdown_fondeo: "Pérdida máxima (fondeo)", pausa_diaria_dll: "Límite de pérdida diaria",
    consistencia_pct_fondeo: "Consistencia (fondeo)", dias_minimos_ciclo: "Días rentables mínimos",
    tope_maximo_retiro_fijo: "Retiro máximo por ciclo", pct_reparticion_ganancias: "Porcentaje de retiro",
    pausa_diaria_dll_evaluacion: "Límite diario en evaluación", consistencia_pct_evaluacion: "Consistencia en evaluación",
    tipo_drawdown: "Tipo de pérdida máxima", drawdown_congelamiento_en: "Congelar el piso al llegar a",
    drawdown_congelamiento_valor: "Piso congelado en", dias_minimos_ciclo_tipo: "Qué días cuentan para el mínimo",
    ganancia_minima_dia_rentable: "Ganancia mínima de un día rentable", tope_maximo_retiro_pct_ganancia: "Retiro máximo como % de la ganancia",
    colchon_ciclo: "Colchón sobre la meta del ciclo", target_ciclo: "Meta del ciclo",
    importe_ganancia_eval: "ganancia por trade (evaluación)", importe_perdida_eval: "riesgo por trade (evaluación)",
    importe_ganancia_ciclo: "ganancia por trade (fondeo)", importe_perdida_ciclo: "riesgo por trade (fondeo)",
    ciclos_para_graduar: "Retiros a cobrar antes de cerrar",
  };
  function traducir(texto) {
    const claves = Object.keys(ETIQUETAS).sort((a, b) => b.length - a.length);
    return claves.reduce((t, k) => t.replace(new RegExp(`\\b${k}\\b`, "g"), `«${ETIQUETAS[k]}»`), String(texto));
  }

  // ================================================================ estado
  const estado = {
    paso: 1,
    maxPaso: 1,
    trades: null,          // trades del CSV subido: [{timestamp, exit_reason}]
    archivo: null,         // {nombre, n_trades, n_dias, acierto}
    reglas: null, sistema: null, params: null,
    ultimo: null,          // respuesta del motor de la última simulación
    entrada: null,         // reglas, sistema y archivo con los que se calculó `ultimo`
    secuencias: null,      // métricas de calendario calculadas para `ultimo`
    guardadoId: null,      // id de `ultimo` en el historial, si está guardada
  };

  function entradaActual() {
    const x = estado.sistemaExtra;
    return { reglas: estado.reglas, sistema: x, archivo: x.origen === "archivo" && estado.archivo ? { ...estado.archivo } : null };
  }

  // ================================================================ navegación entre pasos
  function irA(paso) {
    if (paso > estado.maxPaso) return;
    estado.paso = paso;
    $$("[data-panel]").forEach(p => p.classList.toggle("hidden", Number(p.dataset.panel) !== paso));
    $$("#steps button").forEach(b => {
      const n = Number(b.dataset.step);
      b.toggleAttribute("aria-current", n === paso);
      if (n === paso) b.setAttribute("aria-current", "step");
      b.classList.toggle("done", n < paso);
      b.disabled = n > estado.maxPaso;
    });
    if (paso === 3) { pintarResumen(); actualizarPruebasCapital(); }
    window.scrollTo({ top: 0 });
  }
  function habilitarHasta(paso) {
    estado.maxPaso = Math.max(estado.maxPaso, paso);
  }
  $$("#steps button").forEach(b => b.addEventListener("click", () => irA(Number(b.dataset.step))));
  $$("[data-goto]").forEach(b => b.addEventListener("click", () => irA(Number(b.dataset.goto))));

  // ================================================================ utilidades de formulario
  function leerNumero(id) {
    const el = document.getElementById(id);
    if (!el || el.value.trim() === "") return null;
    const v = Number(el.value);
    if (!Number.isFinite(v)) return null;
    return el.hasAttribute("data-pct") ? v / 100 : v;
  }
  function escribir(id, valor) {
    const el = document.getElementById(id);
    if (!el) return;
    if (el.type === "checkbox") { el.checked = Boolean(valor); return; }
    if (valor === null || valor === undefined) { el.value = el.tagName === "SELECT" ? el.options[0].value : ""; return; }
    el.value = el.hasAttribute("data-pct") ? +(valor * 100).toFixed(6) : valor;
  }
  function mostrarErrores(id, errores) {
    const caja = document.getElementById(id);
    if (!errores.length) { caja.classList.add("hidden"); caja.innerHTML = ""; return; }
    caja.innerHTML = errores.length === 1
      ? CE.escapar(errores[0])
      : `Revisa estos campos:<ul>${errores.map(e => `<li>${CE.escapar(e)}</li>`).join("")}</ul>`;
    caja.classList.remove("hidden");
  }
  function marcarInvalidos(ids) {
    $$(".input.invalid").forEach(el => el.classList.remove("invalid"));
    ids.forEach(id => document.getElementById(id)?.classList.add("invalid"));
  }

  // ================================================================ PASO 1: reglas
  const CAMPOS_REGLAS = Object.keys(PRESETS.ejemplo25k);

  function aplicarPreset(nombre) {
    const p = PRESETS[nombre] || {};
    CAMPOS_REGLAS.forEach(c => escribir(c, p[c] ?? null));
    actualizarMetaCiclo();
  }
  $("#preset").addEventListener("change", e => aplicarPreset(e.target.value));

  // misma fórmula que derivation.derivar_reglas(): colchón + ganancia mínima para cobrar el retiro máximo
  function actualizarMetaCiclo() {
    const tope = leerNumero("tope_maximo_retiro_fijo");
    const topePct = leerNumero("tope_maximo_retiro_pct_ganancia");
    const colchon = leerNumero("colchon_ciclo") ?? 0;
    const salida = $("#target_ciclo");
    if (!tope) { salida.value = "—"; return; }
    const meta = colchon + (topePct ? Math.max(tope, tope / topePct) : tope);
    salida.value = CE.usd(meta);
  }
  ["tope_maximo_retiro_fijo", "tope_maximo_retiro_pct_ganancia", "colchon_ciclo"]
    .forEach(id => document.getElementById(id).addEventListener("input", actualizarMetaCiclo));

  function reglasDesdeFormulario() {
    const errores = [], invalidos = [];
    const r = {};
    const obligatorios = ["A0", "target_evaluacion", "drawdown_evaluacion", "coste_examen", "drawdown_fondeo",
                          "tope_maximo_retiro_fijo", "pct_reparticion_ganancias"];
    for (const c of obligatorios) {
      r[c] = leerNumero(c);
      const minimoCero = c === "coste_examen";
      if (r[c] === null || r[c] < 0 || (!minimoCero && r[c] === 0)) {
        errores.push(`${ETIQUETAS[c]}: ${r[c] === null ? "es obligatorio" : "debe ser mayor que 0"}.`);
        invalidos.push(c);
      }
    }
    if (r.pct_reparticion_ganancias > 1) { errores.push("Porcentaje de retiro: no puede superar 100 %."); invalidos.push("pct_reparticion_ganancias"); }
    for (const c of ["pausa_diaria_dll", "pausa_diaria_dll_evaluacion", "drawdown_congelamiento_en", "drawdown_congelamiento_valor",
                     "ganancia_minima_dia_rentable"]) {
      r[c] = leerNumero(c);
    }
    for (const c of ["consistencia_pct_fondeo", "consistencia_pct_evaluacion", "tope_maximo_retiro_pct_ganancia"]) {
      r[c] = leerNumero(c);
      if (r[c] !== null && (r[c] <= 0 || r[c] > 1)) { errores.push(`${ETIQUETAS[c]}: debe estar entre 1 y 100 %.`); invalidos.push(c); }
    }
    r.colchon_ciclo = leerNumero("colchon_ciclo") ?? 0;
    r.tipo_drawdown = $("#tipo_drawdown").value;
    r.disparo_drawdown_flotante = $("#disparo_drawdown_flotante").checked;

    if ((r.drawdown_congelamiento_en === null) !== (r.drawdown_congelamiento_valor === null)) {
      errores.push("Congelamiento del piso: completa los dos campos o deja ambos vacíos.");
      invalidos.push("drawdown_congelamiento_en", "drawdown_congelamiento_valor");
    }

    // días mínimos: sin mínimo no aplican el tipo ni la ganancia mínima (misma regla que derivation.validar_reglas)
    r.dias_minimos_ciclo = leerNumero("dias_minimos_ciclo") ?? 0;
    if (r.dias_minimos_ciclo > 0) {
      r.dias_minimos_ciclo_tipo = $("#dias_minimos_ciclo_tipo").value;
      if (r.dias_minimos_ciclo_tipo !== "rentables") r.ganancia_minima_dia_rentable = null;
    } else {
      r.dias_minimos_ciclo_tipo = null;
      r.ganancia_minima_dia_rentable = null;
    }
    marcarInvalidos(invalidos);
    return { reglas: r, errores };
  }

  $("#form-reglas").addEventListener("submit", e => {
    e.preventDefault();
    const { reglas, errores } = reglasDesdeFormulario();
    mostrarErrores("errores-reglas", errores);
    if (errores.length) return;
    estado.reglas = reglas;
    habilitarHasta(2);
    irA(2);
  });

  // ================================================================ PASO 2: sistema
  function origenActual() {
    return $("input[name=origen]:checked").value;
  }
  function actualizarOrigen() {
    const archivo = origenActual() === "archivo";
    $("#bloque-archivo").classList.toggle("hidden", !archivo);
    $("#bloque-sintetico").classList.toggle("hidden", archivo);
    actualizarExpectativa();
  }
  $$("input[name=origen]").forEach(r => r.addEventListener("change", actualizarOrigen));

  function actualizarExpectativa() {
    const acierto = origenActual() === "archivo" ? estado.archivo?.acierto ?? null : (leerNumero("pi") ?? NaN) / 100;
    const rr = leerNumero("rr");
    const riesgo = leerNumero("riesgo");
    const caja = $("#expectativa");
    if (acierto === null || !Number.isFinite(acierto) || !rr) {
      caja.textContent = "—";
      $("#expectativa-nota").textContent = origenActual() === "archivo"
        ? "Se calcula con la tasa de acierto de tu archivo." : "E = acierto × R:R − (1 − acierto).";
      return;
    }
    const e = acierto * rr - (1 - acierto);
    caja.innerHTML = `<span class="${e > 0 ? "pos" : e < 0 ? "neg" : ""}">${e >= 0 ? "+" : ""}${CE.num(e, 3)} R</span>` +
      (riesgo ? ` <span class="muted small">(${CE.usd(e * riesgo)} por trade)</span>` : "");
    $("#expectativa-nota").textContent = `Con acierto ${CE.pct(acierto)}: E = acierto × R:R − (1 − acierto).`;
  }
  ["pi", "rr", "riesgo"].forEach(id => document.getElementById(id).addEventListener("input", actualizarExpectativa));

  // lectura del CSV en el navegador: el archivo nunca sale de este equipo
  $("#archivo").addEventListener("change", async e => {
    const caja = $("#archivo-resumen");
    estado.trades = null; estado.archivo = null;
    const f = e.target.files[0];
    if (!f) { caja.classList.add("hidden"); actualizarExpectativa(); return; }
    try {
      const { trades, n_dias } = parsearCSV(await f.text());
      const ganados = trades.filter(t => t.exit_reason === 1).length;
      estado.trades = trades;
      estado.archivo = { nombre: f.name, n_trades: trades.length, n_dias, acierto: ganados / trades.length };
      caja.className = "notice notice--ok";
      caja.textContent = `${f.name}: ${trades.length.toLocaleString("es-CO")} trades en ${n_dias.toLocaleString("es-CO")} días de calendario · ` +
        `tasa de acierto ${CE.pct(estado.archivo.acierto)}.`;
    } catch (err) {
      caja.className = "notice notice--error";
      caja.textContent = `No se pudo leer el archivo: ${err.message}`;
    }
    actualizarExpectativa();
  });

  function parsearCSV(texto) {
    const lineas = texto.replace(/^﻿/, "").split(/\r?\n/).map(l => l.trim()).filter(Boolean);
    if (lineas.length < 2) throw new Error("el archivo no tiene filas de datos.");
    const sep = lineas[0].includes(";") && !lineas[0].includes(",") ? ";" : ",";
    const cab = lineas[0].split(sep).map(c => c.trim().toLowerCase().replace(/"/g, ""));
    const iT = cab.indexOf("timestamp"), iR = cab.indexOf("exit_reason");
    if (iT < 0 || iR < 0) throw new Error("faltan las columnas «timestamp» y «exit_reason» en la primera fila.");
    const trades = [];
    for (let i = 1; i < lineas.length; i++) {
      const cols = lineas[i].split(sep).map(c => c.trim().replace(/"/g, ""));
      const ts = cols[iT], r = Number(cols[iR]);
      if (!/^\d{4}-\d{2}-\d{2}/.test(ts || "")) throw new Error(`fila ${i + 1}: fecha inválida «${ts ?? ""}» (formato AAAA-MM-DD…).`);
      if (r !== 1 && r !== -1) throw new Error(`fila ${i + 1}: exit_reason debe ser 1 o -1, llegó «${cols[iR] ?? ""}».`);
      trades.push({ timestamp: ts.replace(" ", "T"), exit_reason: r });
    }
    const dias = trades.map(t => t.timestamp.slice(0, 10)).sort();
    const n_dias = Math.round((Date.parse(dias.at(-1)) - Date.parse(dias[0])) / 864e5) + 1;
    return { trades, n_dias };
  }

  function sistemaDesdeFormulario() {
    const errores = [], invalidos = [];
    const origen = origenActual();
    const riesgo = leerNumero("riesgo"), rr = leerNumero("rr");
    const riesgoF = leerNumero("riesgo_fondeo") ?? riesgo, rrF = leerNumero("rr_fondeo") ?? rr;
    const retiros = leerNumero("retiros_objetivo");
    const extra = { origen };

    if (origen === "archivo") {
      if (!estado.trades) { errores.push("Sube un archivo de trades válido o elige «Sistema sintético»."); invalidos.push("archivo"); }
    } else {
      const pi = leerNumero("pi"), tpd = leerNumero("trades_per_day");
      if (pi === null || pi <= 0 || pi >= 100) { errores.push("Tasa de acierto: debe estar entre 1 y 99 %."); invalidos.push("pi"); }
      if (tpd === null || tpd < 1 || !Number.isInteger(tpd)) { errores.push("Trades por día: debe ser un entero mayor o igual a 1."); invalidos.push("trades_per_day"); }
      extra.pi = pi / 100; extra.trades_per_day = tpd;
    }
    if (!riesgo || riesgo <= 0) { errores.push("Riesgo por trade: debe ser mayor que 0."); invalidos.push("riesgo"); }
    if (!rr || rr <= 0) { errores.push("R:R: debe ser mayor que 0."); invalidos.push("rr"); }
    if (retiros !== null && (retiros < 1 || !Number.isInteger(retiros))) { errores.push("Retiros a cobrar: entero mayor o igual a 1, o vacío."); invalidos.push("retiros_objetivo"); }
    marcarInvalidos(invalidos);

    const completo = { ...extra, riesgo, rr, riesgo_fondeo: riesgoF, rr_fondeo: rrF, retiros_objetivo: retiros };
    return { sistema: sistemaParaMotor(completo), extra: completo, errores };
  }

  // importes por trade que consume el motor; ciclos_para_graduar = N significa "cerrar al cobrar N-1 retiros"
  function sistemaParaMotor(x) {
    return {
      importe_perdida_eval: x.riesgo, importe_ganancia_eval: x.riesgo * x.rr,
      importe_perdida_ciclo: x.riesgo_fondeo, importe_ganancia_ciclo: x.riesgo_fondeo * x.rr_fondeo,
      ciclos_para_graduar: x.retiros_objetivo ? x.retiros_objetivo + 1 : null,
    };
  }

  $("#form-sistema").addEventListener("submit", e => {
    e.preventDefault();
    const { sistema, extra, errores } = sistemaDesdeFormulario();
    mostrarErrores("errores-sistema", errores);
    if (errores.length) return;
    estado.sistema = sistema;
    estado.sistemaExtra = extra;
    habilitarHasta(3);
    irA(3);
  });

  // ================================================================ PASO 3: simular
  function pintarResumen() {
    const r = estado.reglas, x = estado.sistemaExtra;
    if (!r || !x) return;
    const origen = x.origen === "archivo"
      ? `archivo «${estado.archivo.nombre}» (${estado.archivo.n_trades.toLocaleString("es-CO")} trades, acierto ${CE.pct(estado.archivo.acierto)})`
      : `sintético, acierto ${CE.pct(x.pi)} y ${x.trades_per_day} trades por día`;
    const items = [
      `Cuenta de ${CE.usd(r.A0)}: meta ${CE.usd(r.target_evaluacion)}, pérdida máxima ${CE.usd(r.drawdown_evaluacion)} en evaluación y ${CE.usd(r.drawdown_fondeo)} en fondeo; prueba a ${CE.usd(r.coste_examen)}.`,
      `Sistema ${origen}.`,
      `Riesgo ${CE.usd(x.riesgo)} por trade con R:R ${CE.num(x.rr)}` +
        (x.riesgo_fondeo !== x.riesgo || x.rr_fondeo !== x.rr ? ` (fondeo: ${CE.usd(x.riesgo_fondeo)}, R:R ${CE.num(x.rr_fondeo)})` : "") + ".",
      x.retiros_objetivo ? `La prueba termina con éxito al cobrar ${x.retiros_objetivo} retiro${x.retiros_objetivo > 1 ? "s" : ""}.`
                         : "Sin cierre por número de retiros: se opera hasta fallar o hasta el horizonte.",
    ];
    $("#resumen").innerHTML = items.map(i => `<li>${CE.escapar(i)}</li>`).join("");
  }

  // pruebas que el capital paga sin ningún retiro; null si la prueba no tiene costo (no hay límite)
  const MAX_PRUEBAS_RUINA = 200;   // tope de la tabla de ruina: más filas solo encarecen el cálculo
  function pruebasConCapital(capital, coste) {
    if (!capital || capital <= 0) return 0;
    return coste > 0 ? Math.floor(capital / coste + 1e-9) : null;
  }
  function actualizarPruebasCapital() {
    const caja = $("#pruebas-capital");
    if (!estado.reglas) { caja.textContent = "—"; return; }
    const n = pruebasConCapital(leerNumero("capital_negocio"), estado.reglas.coste_examen);
    if (n === null) caja.textContent = "Sin límite (la prueba no tiene costo)";
    else if (n === 0) caja.innerHTML = '<span class="neg">No alcanza para una prueba</span>';
    else caja.textContent = `${n.toLocaleString("es-CO")} prueba${n > 1 ? "s" : ""} a ${CE.usd(estado.reglas.coste_examen)}`;
  }
  $("#capital_negocio").addEventListener("input", actualizarPruebasCapital);

  function paramsDesdeFormulario() {
    const errores = [];
    const p = {
      n_paths: Number($("#n_paths").value),
      capital_negocio: leerNumero("capital_negocio"),
      horizon_days: leerNumero("horizon_days"),
      block_len_days: leerNumero("block_len_days"),
      seed: leerNumero("seed"),
    };
    p.n_pruebas = pruebasConCapital(p.capital_negocio, estado.reglas.coste_examen);
    if (!p.capital_negocio || p.capital_negocio <= 0) errores.push("Capital para comprar pruebas: debe ser mayor que 0.");
    else if (p.n_pruebas === 0) errores.push(`Capital para comprar pruebas: ${CE.usd(p.capital_negocio)} no alcanza para pagar una prueba de ${CE.usd(estado.reglas.coste_examen)}.`);
    if (!Number.isInteger(p.horizon_days) || p.horizon_days < 20 || p.horizon_days > 1000) errores.push("Horizonte: entero entre 20 y 1000 días.");
    if (!Number.isInteger(p.block_len_days) || p.block_len_days < 1 || p.block_len_days > 60) errores.push("Largo del bloque: entero entre 1 y 60 días.");
    if (!Number.isInteger(p.seed) || p.seed < 0) errores.push("Semilla: entero mayor o igual a 0.");
    return { params: p, errores };
  }

  // ---------------------------------------------------------------- motor (Pyodide en un Web Worker)
  const motor = new Worker("assets/js/motor.worker.js");
  let motorListo = false;
  let pendiente = null;

  function estadoMotor(html, cargando) {
    const caja = $("#estado-motor");
    caja.innerHTML = `${cargando ? '<span class="spinner"></span>' : ""}<span>${html}</span>`;
  }
  motor.onmessage = ({ data }) => {
    if (data.tipo === "listo") {
      motorListo = true;
      estado.motorVersion = data.version;
      estadoMotor(`Motor listo (Python ${CE.escapar(data.python)} en tu navegador).`, false);
      $("#btn-simular").disabled = false;
    } else if (data.tipo === "error-carga") {
      estadoMotor(`No se pudo cargar el motor: ${CE.escapar(data.mensaje)}. Revisa tu conexión y recarga la página.`, false);
    } else if (data.tipo === "resultado" && pendiente) {
      const resolver = pendiente; pendiente = null;
      resolver(data);
    }
  };
  motor.onerror = ev => estadoMotor(`Error del motor: ${CE.escapar(ev.message || "desconocido")}.`, false);

  function simularEnMotor(payload, tipo = "simular") {
    return new Promise(resolve => { pendiente = resolve; motor.postMessage({ tipo, payload }); });
  }

  $("#form-simular").addEventListener("submit", async e => {
    e.preventDefault();
    const { params, errores } = paramsDesdeFormulario();
    mostrarErrores("errores-simular", errores);
    const x = estado.sistemaExtra;
    if (x.origen === "archivo" && !estado.trades) errores.push("Vuelve a subir el archivo de trades en el paso 2 para ejecutar la simulación.");
    mostrarErrores("errores-simular", errores);
    if (errores.length || !motorListo || pendiente) return;

    const payload = {
      reglas: estado.reglas, sistema: estado.sistema,
      trades: x.origen === "archivo" ? estado.trades : null,
      params: { ...params, pi: x.pi ?? null, trades_per_day: x.trades_per_day ?? null },
    };
    const entrada = entradaActual();
    const btn = $("#btn-simular");
    btn.disabled = true;
    const t0 = performance.now();
    const reloj = setInterval(() => estadoMotor(`Simulando ${params.n_paths.toLocaleString("es-CO")} pruebas… ${((performance.now() - t0) / 1000).toFixed(0)} s`, true), 500);
    estadoMotor(`Simulando ${params.n_paths.toLocaleString("es-CO")} pruebas…`, true);

    const resp = await simularEnMotor(payload);
    clearInterval(reloj);
    btn.disabled = false;
    if (!resp.ok) {
      estadoMotor("Motor listo.", false);
      mostrarErrores("errores-simular", [traducir(resp.error)]);
      return;
    }
    const segundos = (performance.now() - t0) / 1000;
    estadoMotor(`Simulación completada en ${CE.num(segundos, 1)} s.`, false);
    estado.params = params;
    estado.ultimo = { ...resp, segundos };
    estado.entrada = entrada;
    estado.secuencias = null;
    estado.guardadoId = null;
    $("#nombre-corrida").value = "";
    pintarAvisos(resp.avisos);
    pintarResultados(estado.ultimo, { params, retiros: x.retiros_objetivo });
    habilitarHasta(4);
    irA(4);
  });

  function pintarAvisos(avisos) {
    const caja = $("#avisos");
    if (!avisos?.length) { caja.classList.add("hidden"); return; }
    caja.innerHTML = `Combinación poco habitual entre reglas y sistema (la simulación se ejecuta igual):<ul>${
      avisos.map(a => `<li>${CE.escapar(traducir(a))}</li>`).join("")}</ul>`;
    caja.classList.remove("hidden");
  }

  // ================================================================ PASO 4: resultados
  function kpi(label, valor, nota, clase = "") {
    return `<div class="kpi"><div class="kpi__label">${label}</div><div class="kpi__value ${clase}">${valor}</div>` +
           (nota ? `<div class="kpi__note">${nota}</div>` : "") + `</div>`;
  }
  function signo(v) { return v > 0 ? "pos" : v < 0 ? "neg" : ""; }

  function pintarResultados(resp, { params, retiros }) {
    const r = resp.resultado;
    $("#meta-resultado").textContent =
      `${r.n_paths.toLocaleString("es-CO")} pruebas simuladas · semilla ${r.seed} · horizonte ${params.horizon_days} días` +
      (resp.segundos ? ` · ${CE.num(resp.segundos, 1)} s` : "");

    $("#kpis").innerHTML = [
      kpi("Valor esperado por prueba", CE.usd(r.EV_per_challenge_usd), `${CE.num(r.roi_per_challenge_pct, 0)} % del costo de la prueba`, signo(r.EV_per_challenge_usd)),
      kpi("Resultado típico (mediana)", CE.usd(r.median_X_i_usd), "Lo que pasa en la mitad de los casos", signo(r.median_X_i_usd)),
      kpi("Prob. de terminar con ganancia", CE.pct(r.p_X_i_positive), "Retiros cobrados mayores que el costo"),
      kpi("Prob. fallo evaluación", CE.pct(r.p_fail_evaluacion)),
      kpi("Prob. fallo fondeo", CE.pct(r.p_fail_fondeo), "Pasó la evaluación pero perdió la cuenta"),
      kpi("Retiros promedio", CE.num(r.avg_n_payouts, 2),
          r.dias_promedio_primer_retiro_fondeo != null ? `Primer retiro a ${CE.num(r.dias_promedio_primer_retiro_fondeo, 0)} días de fondeo` : "Ninguna prueba cobró retiros"),
    ].join("");

    let nota;
    if (r.EV_per_challenge_usd > 0 && r.median_X_i_usd < 0) {
      nota = "El valor esperado es positivo pero el resultado típico es negativo: la mayoría de las pruebas pierden el costo, y unas pocas que encadenan varios retiros compensan en promedio. Es rentable solo si puedes sostener muchos intentos — revisa el riesgo de ruina.";
    } else if (r.EV_per_challenge_usd <= 0) {
      nota = "El valor esperado es negativo o nulo: con estas reglas y este sistema, en promedio cada prueba pierde dinero.";
    } else {
      nota = "El valor esperado y el resultado típico son positivos: la mayoría de las pruebas recuperan su costo.";
    }
    if (r.p_aun_activo_al_horizonte > 0.01) {
      nota += ` Atención: ${CE.pct(r.p_aun_activo_al_horizonte)} de las pruebas no terminó dentro del horizonte; aumenta el horizonte en parámetros avanzados.`;
    }
    $("#nota-ev").textContent = nota;

    // embudo: pasa evaluación -> cobra el retiro k (p_completo_ciclo[k] = llegó al menos al retiro k)
    const filas = [["Pasa la evaluación", r.p_passed_evaluacion]];
    const ciclos = r.p_completo_ciclo || {};
    const n = Math.max(retiros || 0, ...Object.keys(ciclos).map(Number), 1);
    for (let k = 1; k <= n; k++) filas.push([`Cobra el retiro ${k}`, ciclos[k] ?? 0]);
    $("#embudo").innerHTML = filas.map(([label, p]) =>
      `<div class="funnel__row"><span>${label}</span><div class="funnel__track"><div class="funnel__fill" style="width:${(p * 100).toFixed(2)}%"></div></div>` +
      `<span class="funnel__pct">${CE.pct(p)}</span></div>`).join("");

    // fila resaltada: las pruebas que paga el capital (corridas guardadas antes usaban un número elegido a mano)
    const ruina = r.business_risk || {};
    const kCapital = params.n_pruebas != null ? Math.min(params.n_pruebas, MAX_PRUEBAS_RUINA) : null;
    const kMarcada = kCapital ?? params.k_pruebas ?? null;
    const etiqueta = kCapital != null ? " (tu capital)" : " (tu plan)";
    let filasRuina = Object.keys(ruina).map(Number).sort((a, b) => a - b).map(k => {
      const fila = ruina[k];
      const marcada = k === kMarcada ? ' style="background:var(--accent-soft);font-weight:600"' : "";
      return `<tr${marcada}><td>${k}${k === kMarcada ? etiqueta : ""}</td><td class="num">${CE.pct(fila.p_ruin)}</td>` +
             `<td class="num ${signo(fila.E_final_pnl)}">${CE.usd(fila.E_final_pnl)}</td></tr>`;
    }).join("");
    if (params.n_pruebas > MAX_PRUEBAS_RUINA) {
      filasRuina += `<tr><td colspan="3" class="muted small">Tu capital paga ${params.n_pruebas.toLocaleString("es-CO")} pruebas; la tabla llega hasta ${MAX_PRUEBAS_RUINA}.</td></tr>`;
    }
    $("#ruina").innerHTML = filasRuina;
    pintarDetalle(r, params, estado.reglas || {}, retiros);
    pintarGraficas(r, params, estado.reglas || {});
    limpiarSecuencias();
    $("#estado-guardado").classList.add("hidden");
  }

  // ---------------------------------------------------------------- secuencias de calendario (a pedido)
  function limpiarSecuencias() {
    $("#resultado-secuencias").classList.add("hidden");
    $("#estado-secuencias").classList.add("hidden");
    mostrarErrores("errores-secuencias", []);
  }

  $("#btn-secuencias").addEventListener("click", async () => {
    const x = estado.sistemaExtra, params = estado.params;
    const errores = [];
    if (!x || !params) errores.push("Ejecuta primero la simulación.");
    else if (x.origen === "archivo" && !estado.trades) errores.push("Vuelve a subir el archivo de trades en el paso 2 para calcular las secuencias.");
    else if (JSON.stringify(entradaActual()) !== JSON.stringify(estado.entrada)) {
      errores.push("Las reglas, el sistema o el archivo no son los de esta simulación. Vuelve a simular para calcular las secuencias.");
    }
    if (!motorListo) errores.push("El motor todavía se está cargando.");
    mostrarErrores("errores-secuencias", errores);
    if (errores.length || pendiente) return;

    const nDiv = Number($("#n_divisiones").value);
    const payload = {
      reglas: estado.reglas, sistema: estado.sistema,
      trades: x.origen === "archivo" ? estado.trades : null,
      params: { capital_negocio: params.capital_negocio, seed: params.seed, horizon_days: params.horizon_days,
                n_divisiones: nDiv, pi: x.pi ?? null, trades_per_day: x.trades_per_day ?? null },
    };
    const simulacion = estado.ultimo;
    const btn = $("#btn-secuencias"), caja = $("#estado-secuencias");
    btn.disabled = true;
    caja.classList.remove("hidden");
    const t0 = performance.now();
    const texto = () => `<span class="spinner"></span><span>Recorriendo los órdenes del calendario… ${((performance.now() - t0) / 1000).toFixed(0)} s</span>`;
    caja.innerHTML = texto();
    const reloj = setInterval(() => { caja.innerHTML = texto(); }, 500);
    const resp = await simularEnMotor(payload, "secuencias");
    clearInterval(reloj);
    btn.disabled = false;
    if (!resp.ok) {
      caja.classList.add("hidden");
      mostrarErrores("errores-secuencias", [traducir(resp.error)]);
      return;
    }
    if (estado.ultimo !== simulacion) return;   // se abrió otra simulación mientras se calculaban
    const d = resp.secuencias, real = d.secuencias.find(s => s.es_orden_real) || {};
    // sin las curvas de cada orden: son grandes para el almacenamiento del navegador
    estado.secuencias = {
      n_divisiones: d.n_divisiones, n_dias: d.n_dias, seed: d.seed, motor: estado.motorVersion, metricas: d.metricas,
      orden_real: { dia_primer_retiro: real.dia_primer_retiro, dias_hasta_recupero_tarifas: real.dias_hasta_recupero_tarifas },
    };
    const anadidas = estado.guardadoId && CE.actualizarCorrida(estado.guardadoId, { secuencias: estado.secuencias });
    caja.innerHTML = `<span>Secuencias calculadas en ${CE.num((performance.now() - t0) / 1000, 1)} s.` +
      `${anadidas ? " Se añadieron a la simulación guardada." : ""}</span>`;
    pintarSecuencias(d, x);
  });

  function pintarSecuencias(d, x) {
    const m = d.metricas, lista = d.secuencias, n = lista.length;
    const real = lista.find(s => s.es_orden_real) || {};
    const dias = v => (v == null ? null : `${CE.num(v, 1)} días`);
    const diasK = v => (v == null ? "—" : `${CE.num(v, 0)} días`);
    const historial = x.origen === "archivo" ? "tu historial" : "historial sintético";
    $("#meta-secuencias").textContent =
      `${n} órdenes · ${d.n_divisiones} tramos de ${historial} (${d.n_dias.toLocaleString("es-CO")} días) · semilla ${d.seed}`;

    $("#kpis-secuencias").innerHTML = [
      kpi("Días hasta el 1er retiro", diasK(m.dias_promedio_hasta_primer_retiro),
          "Promedio entre los órdenes que cobran, contando desde la primera compra"),
      kpi("Prueba del 1er retiro", m.numero_challenge_promedio_primer_retiro == null ? "—" : `Nº ${CE.num(m.numero_challenge_promedio_primer_retiro, 1)}`,
          "Cuántas pruebas compras, en promedio, hasta la que cobra el primer retiro"),
      kpi("Recuperas las tarifas en orden real", real.dias_hasta_recupero_tarifas == null ? "No las recupera" : diasK(real.dias_hasta_recupero_tarifas),
          "Retiros netos acumulados ≥ tarifas pagadas, en el orden en que pasó"),
      kpi("Órdenes que recuperan las tarifas", CE.pct(m.fraccion_reordenamientos_recupera_tarifas),
          `De ${n} reordenamientos del mismo calendario; no es una probabilidad`),
    ].join("");

    Graficas.secuencias($("#graf-secuencias"), lista);

    $("#sec-retiro").innerHTML = listaDatos([
      { grupo: "Primer retiro" },
      ["Días hasta el 1er retiro (promedio)", dias(m.dias_promedio_hasta_primer_retiro)],
      ["Días hasta el 1er retiro en orden real", real.dia_primer_retiro == null ? "No cobra" : dias(real.dia_primer_retiro)],
      ["Nº de prueba del 1er retiro (promedio)", numO(m.numero_challenge_promedio_primer_retiro)],
      ["Órdenes sin ningún retiro", pctO(m.p_secuencias_sin_retiro)],
      { grupo: "Recuperación de tarifas" },
      ["Órdenes que recuperan las tarifas", pctO(m.fraccion_reordenamientos_recupera_tarifas)],
      ["Días hasta recuperarlas (promedio)", dias(m.dias_promedio_hasta_recupero_tarifas)],
      ["Días hasta recuperarlas (mediana)", dias(m.dias_medianos_hasta_recupero_tarifas)],
      ["Tarifas pagadas al recuperarlas (promedio)", m.tarifas_promedio_pagadas_al_recupero_usd == null ? null : CE.usd(m.tarifas_promedio_pagadas_al_recupero_usd)],
    ]);

    $("#sec-fases").innerHTML = listaDatos([
      { grupo: "Evaluación" },
      ["Si la pasa", dias(m.dias_promedio_evaluacion_si_pasa)],
      ["Si la pierde", dias(m.dias_promedio_evaluacion_si_falla)],
      { grupo: "Fondeo" },
      ["Si pierde la cuenta", dias(m.dias_promedio_fondeo_si_falla)],
      [x.retiros_objetivo ? `Si cobra los ${x.retiros_objetivo} retiros y cierra` : "Si cierra la cuenta", dias(m.dias_promedio_fondeo_si_cierra)],
    ]);

    const evC = m.EV_per_challenge_usd;
    $("#sec-final").innerHTML = listaDatos([
      ["Pruebas terminadas (todos los órdenes)", m.n_challenges_total?.toLocaleString("es-CO")],
      ["Pierde la cuenta en evaluación", pctO(m.p_fail_evaluacion)],
      ["Pierde la cuenta en fondeo", pctO(m.p_fail_fondeo)],
      [x.retiros_objetivo ? `Cobra los ${x.retiros_objetivo} retiros objetivo y cierra` : "Cierra la cuenta", pctO(m.p_cierre_deliberado)],
      ["Retiros promedio por prueba", numO(m.avg_n_payouts, 2)],
      ["Valor esperado por prueba", evC == null ? null : `<span class="${signo(evC)}">${CE.usd(evC)}</span>`],
      ["Órdenes con una prueba sin terminar al final", `${m.n_secuencias_aun_activo} de ${n}`],
    ]);
    $("#resultado-secuencias").classList.remove("hidden");
  }

  // ---------------------------------------------------------------- gráficas
  function pintarGraficas(r, params, reglas) {
    const k = r.crecimiento?.trayectorias?.[0]?.length - 1;
    $("#crecimiento-nota").textContent = k > 0
      ? `8 trayectorias posibles durante ${k} pruebas compradas una tras otra, reinvirtiendo los retiros` +
        (params.n_pruebas > k ? ` (tu capital paga ${params.n_pruebas.toLocaleString("es-CO")}; la gráfica llega hasta ${k}).` : ".") +
        " Cada trayectoria se detiene donde el capital ya no alcanza para la siguiente prueba."
      : "8 trayectorias posibles comprando una prueba tras otra y reinvirtiendo los retiros.";
    Graficas.crecimiento($("#graf-crecimiento"), r.crecimiento,
      { coste: reglas.coste_examen || 0, ev: r.EV_per_challenge_usd, capital: params.capital_negocio });
    Graficas.distribucion($("#graf-distribucion"), r.histograma_X_i);
    Graficas.ciclos($("#graf-ciclos"), r.ciclo_al_fallar_hist, r.p_fail_fondeo);
  }

  // ---------------------------------------------------------------- detalle: métricas complementarias
  // filas: [etiqueta, valor] | { grupo } | { vacio }. Un valor null o undefined se muestra como "—".
  function listaDatos(filas) {
    return filas.map(f => {
      if (f.grupo) return `<dt class="grupo">${f.grupo}</dt>`;
      if (f.vacio) return `<dt class="vacio">${f.vacio}</dt>`;
      const [label, valor] = f;
      return `<dt>${label}</dt><dd>${valor == null ? "—" : valor}</dd>`;
    }).join("");
  }
  const pctO = v => (v == null ? null : CE.pct(v));
  const numO = (v, d = 1) => (v == null ? null : CE.num(v, d));

  function pintarDetalle(r, params, reglas, retiros) {
    const q = r.percentiles_X_i_usd;
    const usdC = v => (v == null ? null : `<span class="${signo(v)}">${CE.usd(v)}</span>`);
    $("#det-rango").innerHTML = q ? listaDatos([
      ["Peor 5 % (percentil 5)", usdC(q[5])],
      ["Percentil 25", usdC(q[25])],
      ["Mediana (percentil 50)", usdC(q[50])],
      ["Percentil 75", usdC(q[75])],
      ["Mejor 5 % (percentil 95)", usdC(q[95])],
      ["Promedio (valor esperado)", usdC(r.EV_per_challenge_usd)],
    ]) : listaDatos([{ vacio: "Esta corrida se guardó sin percentiles. Vuelve a simular para verlos." }]);

    $("#det-final").innerHTML = listaDatos([
      ["Pierde la cuenta en evaluación", pctO(r.p_fail_evaluacion)],
      ["Pierde la cuenta en fondeo", pctO(r.p_fail_fondeo)],
      [`Cobra los ${retiros ?? "—"} retiros objetivo y cierra`, pctO(r.p_cierre_deliberado)],
      ["Sigue abierta al terminar el horizonte", pctO(r.p_aun_activo_al_horizonte)],
    ]);

    const hist = r.ciclo_al_fallar_hist;
    const ks = Object.keys(hist || {}).map(Number).sort((a, b) => a - b);
    $("#det-ciclos").innerHTML = hist == null
      ? listaDatos([{ vacio: "Esta corrida se guardó sin este dato. Vuelve a simular para verlo." }])
      : ks.length
      ? listaDatos(ks.map(k => [`Ciclo ${k}` + (k === 1 ? " (antes del primer retiro)" : ` (tras ${k - 1} retiro${k > 2 ? "s" : ""})`),
          `${CE.pct(hist[k])} <span class="muted">· ${CE.pct(hist[k] * (r.p_fail_fondeo || 0))} del total</span>`]))
      : listaDatos([{ vacio: "Ninguna prueba perdió la cuenta en fondeo." }]);

    const filasReglas = [];
    const conConsistencia = reglas.consistencia_pct_evaluacion != null || reglas.consistencia_pct_fondeo != null;
    if (conConsistencia) {
      filasReglas.push({ grupo: "Consistencia" },
        ["Pruebas con algún trade omitido", pctO(r.p_algun_trade_omitido_consistencia)],
        ["Trades omitidos promedio · evaluación", numO(r.avg_trades_omitidos_consistencia_evaluacion)],
        ["Trades omitidos promedio · fondeo", numO(r.avg_trades_omitidos_consistencia_fondeo)],
        ["Pruebas con algún retiro diferido", pctO(r.p_algun_payout_diferido_consistencia)],
        ["Retiros diferidos promedio", numO(r.avg_payouts_diferidos_consistencia, 2)]);
    }
    if (reglas.disparo_drawdown_flotante) {
      filasReglas.push({ grupo: "Disparo por pérdida flotante" },
        ["Pruebas con algún trade recortado por el drawdown", pctO(r.p_algun_trade_margen_flotante)],
        ["Trades recortados promedio", numO(r.avg_decisiones_margen_flotante, 2)]);
      if (reglas.pausa_diaria_dll != null || reglas.pausa_diaria_dll_evaluacion != null) {
        filasReglas.push(
          ["Pruebas con algún trade recortado por el límite diario", pctO(r.p_algun_trade_limite_diario)],
          ["Trades recortados por el límite diario, promedio", numO(r.avg_decisiones_limite_diario, 2)]);
      }
    }
    if (!filasReglas.length) {
      filasReglas.push({ vacio: "No aplica: estas reglas no usan consistencia ni disparo por pérdida flotante." });
    }
    $("#det-reglas").innerHTML = listaDatos(filasReglas);

    // error de muestreo de una probabilidad: 1,96·√(p(1−p)/N), máximo en p = 0,5
    const margen = r.n_paths ? 1.96 * Math.sqrt(0.25 / r.n_paths) : null;
    $("#det-calidad").innerHTML = listaDatos([
      ["Pruebas simuladas", r.n_paths?.toLocaleString("es-CO")],
      ["Margen de error máximo de las probabilidades", margen == null ? null : `± ${CE.num(margen * 100, 1)} puntos`],
      [estado.sistemaExtra?.origen === "archivo" ? "Días de tu historial que se remuestrean" : "Días sintéticos generados para remuestrear",
       r.n_real_days?.toLocaleString("es-CO")],
      ["Largo de cada bloque remuestreado", params.block_len_days != null ? `${params.block_len_days} días` : null],
      ["Horizonte de cada prueba", params.horizon_days != null ? `${params.horizon_days} días` : null],
      ["Semilla", r.seed],
    ]);
  }

  // ---------------------------------------------------------------- guardar en el historial (este navegador)
  $("#btn-guardar").addEventListener("click", () => {
    if (!estado.ultimo) return;
    const caja = $("#estado-guardado");
    if (estado.guardadoId) {
      caja.className = "notice notice--info"; caja.textContent = "Esta simulación ya está guardada en el historial.";
      return;
    }
    const { reglas, sistema: x, archivo } = estado.entrada;
    const nombre = $("#nombre-corrida").value.trim() ||
      `${CE.usd(reglas.A0)} · ${x.origen === "archivo" ? archivo.nombre : `acierto ${CE.pct(x.pi, 0)}`} · R:R ${CE.num(x.rr)}`;
    const corrida = {
      id: CE.nuevoId(), nombre, fecha: new Date().toISOString(), motor: estado.motorVersion,
      entrada: { ...estado.entrada, params: estado.params },
      resultado: estado.ultimo.resultado, avisos: estado.ultimo.avisos, secuencias: estado.secuencias,
    };
    const ok = CE.guardarCorrida(corrida);
    estado.guardadoId = ok ? corrida.id : null;
    caja.className = ok ? "notice notice--ok" : "notice notice--error";
    caja.innerHTML = ok ? `Guardada como «${CE.escapar(nombre)}». <a href="historial.html">Ver historial</a>`
                        : "No se pudo guardar: el almacenamiento del navegador no está disponible (¿modo privado?).";
  });

  // ================================================================ carga inicial
  function cargarCorridaGuardada(id) {
    const c = CE.obtenerCorrida(id);
    if (!c) return false;
    const { reglas, sistema: x, params } = c.entrada;
    $("#preset").value = "vacio";
    CAMPOS_REGLAS.forEach(k => escribir(k, reglas[k] ?? null));
    if (reglas.dias_minimos_ciclo_tipo) escribir("dias_minimos_ciclo_tipo", reglas.dias_minimos_ciclo_tipo);
    actualizarMetaCiclo();
    $(`input[name=origen][value=${x.origen}]`).checked = true;
    ["riesgo", "rr", "retiros_objetivo"].forEach(k => escribir(k, x[k]));
    if (x.riesgo_fondeo !== x.riesgo) escribir("riesgo_fondeo", x.riesgo_fondeo);
    if (x.rr_fondeo !== x.rr) escribir("rr_fondeo", x.rr_fondeo);
    if (x.origen === "sintetico") { escribir("pi", x.pi * 100); escribir("trades_per_day", x.trades_per_day); }
    Object.entries(params).forEach(([k, v]) => escribir(k, v));
    actualizarOrigen();

    estado.reglas = reglas; estado.sistemaExtra = x; estado.sistema = sistemaParaMotor(x);
    estado.params = params; estado.archivo = c.entrada.archivo;
    estado.ultimo = { resultado: c.resultado, avisos: c.avisos };
    estado.entrada = entradaActual();
    estado.secuencias = c.secuencias ?? null;
    estado.guardadoId = c.id;
    $("#nombre-corrida").value = c.nombre;
    if (x.origen === "archivo") {
      const caja = $("#archivo-resumen");
      caja.className = "notice notice--info";
      caja.textContent = `Esta simulación usó «${c.entrada.archivo?.nombre}». Vuelve a subirlo para ejecutarla de nuevo.`;
    }
    pintarAvisos(c.avisos);
    pintarResultados(estado.ultimo, { params, retiros: x.retiros_objetivo });
    habilitarHasta(4);
    irA(4);
    return true;
  }

  const qs = new URLSearchParams(location.search);
  aplicarPreset("ejemplo25k");
  if (qs.get("origen") === "archivo") $("input[name=origen][value=archivo]").checked = true;
  actualizarOrigen();
  if (!(qs.get("run") && cargarCorridaGuardada(qs.get("run")))) irA(1);
})();
