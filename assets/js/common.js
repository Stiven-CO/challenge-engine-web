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
  function nuevoId() {
    return `run-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
  }

  return { usd, pct, num, fecha, escapar, listarCorridas, escribirCorridas, guardarCorrida, eliminarCorrida, obtenerCorrida, nuevoId };
})();
