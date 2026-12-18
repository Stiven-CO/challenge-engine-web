/* Challenge Engine — gráficas en SVG hecho a mano (sin librerías).
   Cada función recibe el contenedor y los datos ya calculados por el motor; si faltan datos
   (corridas guardadas antes de que existieran) muestra un aviso en lugar de la gráfica. */
"use strict";

const Graficas = (() => {
  const NS = "http://www.w3.org/2000/svg";
  const C = { serie: "#2f49d1", referencia: "#0f1729", ruina: "#b3261e", grilla: "#e8ebf1", eje: "#566074", fondo: "#ffffff" };

  function el(tag, attrs = {}, padre) {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (padre) padre.appendChild(n);
    return n;
  }

  // ticks "redondos" (1, 2 o 5 × 10^n) que cubren [min, max]
  function ticks(min, max, n = 5) {
    if (min === max) { min -= 1; max += 1; }
    const bruto = (max - min) / n;
    const mag = 10 ** Math.floor(Math.log10(bruto));
    const f = bruto / mag;
    const paso = (f < 1.5 ? 1 : f < 3 ? 2 : f < 7 ? 5 : 10) * mag;
    const out = [];
    for (let v = Math.floor(min / paso) * paso; v <= max + paso * 1e-9; v += paso) out.push(Math.round(v / paso) * paso);
    if (out[out.length - 1] < max) out.push(out[out.length - 1] + paso);
    return out;
  }
  const usdEje = v => (Math.abs(v) >= 10000 ? `${v < 0 ? "-" : ""}US$ ${CE.num(Math.abs(v) / 1000, 0)}K` : CE.usd(v));

  function aviso(cont, texto) {
    cont.innerHTML = `<p class="muted small grafica__vacia">${texto}</p>`;
  }

  // lienzo común: svg con viewBox fijo + tooltip HTML; devuelve helpers para el hover
  function lienzo(cont, W, H, etiqueta) {
    cont.innerHTML = "";
    cont.classList.add("grafica");
    const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": etiqueta }, cont);
    const tip = document.createElement("div");
    tip.className = "grafica__tip hidden";
    cont.appendChild(tip);
    const aViewBox = ev => {
      const p = svg.createSVGPoint(); p.x = ev.clientX; p.y = ev.clientY;
      return p.matrixTransform(svg.getScreenCTM().inverse());
    };
    const mostrar = (ev, html) => {
      tip.innerHTML = html;
      tip.classList.remove("hidden");
      const r = cont.getBoundingClientRect();
      let x = ev.clientX - r.left + 14, y = ev.clientY - r.top + 14;
      if (x + tip.offsetWidth > r.width) x = ev.clientX - r.left - tip.offsetWidth - 14;
      tip.style.left = `${x}px`; tip.style.top = `${y}px`;
    };
    const ocultar = () => tip.classList.add("hidden");
    return { svg, aViewBox, mostrar, ocultar };
  }

  function ejeY(svg, yt, escY, x0, x1, fmt) {
    yt.forEach(v => {
      el("line", { x1: x0, x2: x1, y1: escY(v), y2: escY(v), stroke: C.grilla, "stroke-width": 1 }, svg);
      el("text", { x: x0 - 8, y: escY(v) + 4, "text-anchor": "end", class: "grafica__eje" }, svg).textContent = fmt(v);
    });
  }

  // ------------------------------------------------------------ crecimiento del capital para pruebas
  // trayectorias: [8][k+1] con capital + suma acumulada de resultados (x = pruebas compradas).
  // Se corta cada trayectoria donde el capital ya no paga la siguiente prueba (misma regla que la ruina).
  function crecimiento(cont, datos, { coste, ev, capital }) {
    if (!datos?.trayectorias?.length) return aviso(cont, "Esta corrida se guardó sin la gráfica. Vuelve a simular para verla.");
    const tray = datos.trayectorias, k = tray[0].length - 1;
    // corte = índice donde la trayectoria ya no paga la siguiente prueba (k si llega al final pagando);
    // al final del horizonte también se marca si el capital que queda no alcanza para otra prueba
    const cortes = tray.map(p => {
      for (let j = 0; j < k; j++) if (p[j] < coste - 1e-9) return j;
      return k;
    });
    const enRuinaEn = (i, j) => cortes[i] <= j && tray[i][cortes[i]] < coste - 1e-9;
    const esperado = Array.from({ length: k + 1 }, (_, j) => capital + j * ev);
    const visibles = tray.flatMap((p, i) => p.slice(0, cortes[i] + 1)).concat(esperado, [coste, 0]);
    const yt = ticks(Math.min(...visibles), Math.max(...visibles));
    const W = 860, H = 320, m = { l: 78, r: 20, t: 14, b: 40 };
    const escX = j => m.l + (j / k) * (W - m.l - m.r);
    const escY = v => H - m.b - ((v - yt[0]) / (yt[yt.length - 1] - yt[0])) * (H - m.t - m.b);
    const { svg, aViewBox, mostrar, ocultar } = lienzo(cont, W, H, `Capital para pruebas en ${tray.length} trayectorias posibles a lo largo de ${k} pruebas`);

    ejeY(svg, yt, escY, m.l, W - m.r, usdEje);
    ticks(0, k, 8).filter(j => j <= k).forEach(j => {
      el("text", { x: escX(j), y: H - m.b + 18, "text-anchor": "middle", class: "grafica__eje" }, svg).textContent = j;
    });
    el("text", { x: (m.l + W - m.r) / 2, y: H - 4, "text-anchor": "middle", class: "grafica__eje" }, svg).textContent = "Pruebas compradas";

    // línea de ruina: por debajo de este capital no se puede pagar la siguiente prueba
    el("line", { x1: m.l, x2: W - m.r, y1: escY(coste), y2: escY(coste), stroke: C.ruina, "stroke-width": 1.5, "stroke-dasharray": "5 4" }, svg);

    const linea = pts => pts.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join("");
    tray.forEach((p, i) => {
      const pts = p.slice(0, cortes[i] + 1).map((v, j) => [escX(j), escY(v)]);
      el("path", { d: linea(pts), fill: "none", stroke: C.serie, "stroke-width": 2, "stroke-opacity": 0.55, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);
    });
    el("path", { d: linea(esperado.map((v, j) => [escX(j), escY(v)])), fill: "none", stroke: C.referencia, "stroke-width": 2, "stroke-dasharray": "2 4", "stroke-linecap": "round" }, svg);
    // punto donde cada trayectoria cae en ruina
    tray.forEach((p, i) => {
      if (enRuinaEn(i, k)) el("circle", { cx: escX(cortes[i]), cy: escY(p[cortes[i]]), r: 4.5, fill: C.ruina, stroke: C.fondo, "stroke-width": 2 }, svg);
    });

    // hover: guía vertical + resumen en la prueba más cercana
    const guia = el("line", { y1: m.t, y2: H - m.b, stroke: C.eje, "stroke-width": 1, visibility: "hidden" }, svg);
    const zona = el("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" }, svg);
    zona.addEventListener("mousemove", e => {
      const j = Math.max(0, Math.min(k, Math.round(((aViewBox(e).x - m.l) / (W - m.l - m.r)) * k)));
      guia.setAttribute("x1", escX(j)); guia.setAttribute("x2", escX(j)); guia.setAttribute("visibility", "visible");
      const activos = tray.filter((_, i) => cortes[i] >= j).map(p => p[j]);
      const enRuina = tray.filter((_, i) => enRuinaEn(i, j)).length;
      mostrar(e, `<strong>Tras ${j} prueba${j === 1 ? "" : "s"}</strong>` +
        `<div>Esperado: ${CE.usd(esperado[j])}</div>` +
        (activos.length ? `<div>Trayectorias: ${CE.usd(Math.min(...activos))} a ${CE.usd(Math.max(...activos))}</div>` : "") +
        `<div>En ruina: ${enRuina} de ${tray.length}</div>`);
    });
    zona.addEventListener("mouseleave", () => { guia.setAttribute("visibility", "hidden"); ocultar(); });
  }

  // ------------------------------------------------------------ distribución del resultado por prueba
  // hist: { bordes: [n+1], fracciones: [n] } en USD (retiros cobrados − costo)
  function distribucion(cont, hist) {
    if (!hist?.fracciones?.length) return aviso(cont, "Esta corrida se guardó sin la gráfica. Vuelve a simular para verla.");
    const { bordes, fracciones } = hist, n = fracciones.length;
    const W = 600, H = 220, m = { l: 48, r: 12, t: 12, b: 40 };
    const yt = ticks(0, Math.max(...fracciones), 4);
    const escX = v => m.l + ((v - bordes[0]) / (bordes[n] - bordes[0] || 1)) * (W - m.l - m.r);
    const escY = v => H - m.b - (v / yt[yt.length - 1]) * (H - m.t - m.b);
    const { svg, mostrar, ocultar } = lienzo(cont, W, H, "Distribución del resultado por prueba");
    ejeY(svg, yt, escY, m.l, W - m.r, v => `${CE.num(v * 100, 0)} %`);
    const xt = ticks(bordes[0], bordes[n], 4).filter(v => v >= bordes[0] - 1e-9 && v <= bordes[n] + 1e-9);
    xt.forEach(v => { el("text", { x: escX(v), y: H - m.b + 18, "text-anchor": "middle", class: "grafica__eje" }, svg).textContent = usdEje(v); });
    el("text", { x: (m.l + W - m.r) / 2, y: H - 4, "text-anchor": "middle", class: "grafica__eje" }, svg).textContent = "Resultado por prueba (retiros − costo)";

    fracciones.forEach((f, i) => {
      const x0 = escX(bordes[i]) + 1, x1 = escX(bordes[i + 1]) - 1;   // 1 + 1 px = separación de 2 px
      const y = escY(f), h = H - m.b - y;
      if (f > 0) el("path", { d: barra(x0, x1, y, h), fill: C.serie }, svg);
      const zona = el("rect", { x: escX(bordes[i]), y: m.t, width: Math.max(escX(bordes[i + 1]) - escX(bordes[i]), 1), height: H - m.t - m.b, fill: "transparent" }, svg);
      zona.addEventListener("mousemove", e => mostrar(e,
        `<strong>${CE.usd(bordes[i])} a ${CE.usd(bordes[i + 1])}</strong><div>${CE.pct(f)} de las pruebas</div>`));
      zona.addEventListener("mouseleave", ocultar);
    });
  }

  // columna con el extremo superior redondeado 4 px y la base recta
  function barra(x0, x1, y, h) {
    const r = Math.min(4, (x1 - x0) / 2, h);
    return `M${x0},${y + h}V${y + r}Q${x0},${y} ${x0 + r},${y}H${x1 - r}Q${x1},${y} ${x1},${y + r}V${y + h}Z`;
  }

  // ------------------------------------------------------------ ciclo en que se pierde la cuenta fondeada
  function ciclos(cont, hist, pFailFondeo) {
    const ks = Object.keys(hist || {}).map(Number).sort((a, b) => a - b);
    if (hist == null) return aviso(cont, "Esta corrida se guardó sin este dato. Vuelve a simular para verlo.");
    if (!ks.length) { cont.innerHTML = ""; return; }
    const W = 600, H = 200, m = { l: 48, r: 12, t: 22, b: 40 };
    const yt = ticks(0, Math.max(...ks.map(k => hist[k])), 4);
    const banda = (W - m.l - m.r) / ks.length, ancho = Math.min(24, banda * 0.6);
    const escY = v => H - m.b - (v / yt[yt.length - 1]) * (H - m.t - m.b);
    const { svg, mostrar, ocultar } = lienzo(cont, W, H, "Ciclo de retiro en que se pierde la cuenta fondeada");
    ejeY(svg, yt, escY, m.l, W - m.r, v => `${CE.num(v * 100, 0)} %`);
    el("text", { x: (m.l + W - m.r) / 2, y: H - 4, "text-anchor": "middle", class: "grafica__eje" }, svg).textContent = "Ciclo de retiro";
    ks.forEach((k, i) => {
      const cx = m.l + banda * (i + 0.5), y = escY(hist[k]), h = H - m.b - y;
      if (h > 0) el("path", { d: barra(cx - ancho / 2, cx + ancho / 2, y, h), fill: C.serie }, svg);
      el("text", { x: cx, y: y - 6, "text-anchor": "middle", class: "grafica__valor" }, svg).textContent = CE.pct(hist[k]);
      el("text", { x: cx, y: H - m.b + 18, "text-anchor": "middle", class: "grafica__eje" }, svg).textContent = k;
      const zona = el("rect", { x: cx - banda / 2, y: m.t, width: banda, height: H - m.t - m.b, fill: "transparent" }, svg);
      zona.addEventListener("mousemove", e => mostrar(e,
        `<strong>Ciclo ${k}</strong><div>${CE.pct(hist[k])} de las cuentas perdidas</div><div>${CE.pct(hist[k] * (pFailFondeo || 0))} de todas las pruebas</div>`));
      zona.addEventListener("mouseleave", ocultar);
    });
  }

  // ------------------------------------------------------------ secuencias de calendario
  // secuencias: [{ orden, es_orden_real, path }] con path = capital tras cada prueba terminada (x = pruebas).
  // Cada orden termina en un número distinto de pruebas: el eje x llega a la más larga.
  function secuencias(cont, lista) {
    if (!lista?.length) return aviso(cont, "No hay secuencias para dibujar.");
    const k = Math.max(...lista.map(s => s.path.length)) - 1;
    if (k < 1) return aviso(cont, "Ningún orden alcanzó a terminar una prueba.");
    const yt = ticks(Math.min(0, ...lista.flatMap(s => s.path)), Math.max(...lista.flatMap(s => s.path)));
    const W = 860, H = 320, m = { l: 78, r: 20, t: 14, b: 40 };
    const escX = j => m.l + (j / k) * (W - m.l - m.r);
    const escY = v => H - m.b - ((v - yt[0]) / (yt[yt.length - 1] - yt[0])) * (H - m.t - m.b);
    const { svg, aViewBox, mostrar, ocultar } = lienzo(cont, W, H, `Capital para pruebas en ${lista.length} órdenes del calendario`);

    ejeY(svg, yt, escY, m.l, W - m.r, usdEje);
    ticks(0, k, 8).filter(j => j <= k).forEach(j => {
      el("text", { x: escX(j), y: H - m.b + 18, "text-anchor": "middle", class: "grafica__eje" }, svg).textContent = j;
    });
    el("text", { x: (m.l + W - m.r) / 2, y: H - 4, "text-anchor": "middle", class: "grafica__eje" }, svg).textContent = "Pruebas terminadas";
    el("line", { x1: m.l, x2: W - m.r, y1: escY(0), y2: escY(0), stroke: C.ruina, "stroke-width": 1.5, "stroke-dasharray": "5 4" }, svg);

    const linea = p => p.map((v, j) => `${j ? "L" : "M"}${escX(j).toFixed(1)},${escY(v).toFixed(1)}`).join("");
    const real = lista.find(s => s.es_orden_real);
    lista.filter(s => !s.es_orden_real).forEach(s =>
      el("path", { d: linea(s.path), fill: "none", stroke: "#aab3c5", "stroke-width": 1.25, "stroke-opacity": 0.7, "stroke-linejoin": "round" }, svg));
    if (real) el("path", { d: linea(real.path), fill: "none", stroke: C.serie, "stroke-width": 2.5, "stroke-linejoin": "round", "stroke-linecap": "round" }, svg);

    const guia = el("line", { y1: m.t, y2: H - m.b, stroke: C.eje, "stroke-width": 1, visibility: "hidden" }, svg);
    const zona = el("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" }, svg);
    zona.addEventListener("mousemove", e => {
      const j = Math.max(0, Math.min(k, Math.round(((aViewBox(e).x - m.l) / (W - m.l - m.r)) * k)));
      guia.setAttribute("x1", escX(j)); guia.setAttribute("x2", escX(j)); guia.setAttribute("visibility", "visible");
      const valores = lista.filter(s => s.path.length > j).map(s => s.path[j]);
      mostrar(e, `<strong>Tras ${j} prueba${j === 1 ? "" : "s"}</strong>` +
        (real && real.path.length > j ? `<div>Orden real: ${CE.usd(real.path[j])}</div>` : "") +
        (valores.length ? `<div>Todos los órdenes: ${CE.usd(Math.min(...valores))} a ${CE.usd(Math.max(...valores))}</div>` : "") +
        `<div>Órdenes que llegan aquí: ${valores.length} de ${lista.length}</div>`);
    });
    zona.addEventListener("mouseleave", () => { guia.setAttribute("visibility", "hidden"); ocultar(); });
  }

  return { crecimiento, distribucion, ciclos, secuencias };
})();
