# Challenge Engine — web

Simulador de pruebas de fondeo (prop firm challenges) que estima, con Monte Carlo, cuánto dinero deja en promedio
y en el caso típico cada prueba que compras, dadas las reglas de la firma y tu sistema de trading.

**Sitio:** https://stiven-co.github.io/challenge-engine-web/

## Qué hace

1. **Reglas:** capital, meta de ganancia, pérdida máxima (fija o dinámica al cierre del día), límite diario,
   consistencia, días mínimos y condiciones de retiro.
2. **Sistema:** un registro de trades real (CSV con `timestamp`, `exit_reason`) o un sistema sintético
   definido por tasa de acierto y trades por día, más riesgo por trade y R:R.
3. **Simular:** miles de pruebas recorren días del historial con bootstrap por bloques (preserva rachas),
   aplicando las reglas trade a trade: evaluación → fondeo con ciclos de retiro.
4. **Resultados:** valor esperado por prueba, resultado típico (mediana), probabilidad de terminar con ganancia,
   probabilidad de fallar en cada fase, embudo por retiro y riesgo de ruina del capital destinado a pruebas.

Las simulaciones se guardan en el navegador, se comparan lado a lado y se exportan a CSV (una fila por
simulación, para Excel) o a JSON (copia completa, importable).

## Arquitectura

- **Sin servidor de cálculo.** El motor es Python + NumPy y corre en el navegador con
  [Pyodide](https://pyodide.org) (WebAssembly) dentro de un Web Worker, para que la interfaz no se bloquee.
  Los resultados son idénticos, con la misma semilla, a los del motor ejecutado en CPython.
- **Interfaz:** HTML, CSS y JavaScript sin frameworks, construida a partir de un wireframe en Figma.
- **Privacidad:** los archivos de trades se leen localmente y no se envían a ningún servidor.

```
index.html  simular.html  comparar.html  historial.html  ayuda.html
assets/css/styles.css
assets/js/common.js          formato y almacenamiento local
assets/js/simular.js         asistente de 4 pasos
assets/js/motor.worker.js    Pyodide + puente al motor Python
py/engine/                   motor (copia sincronizada, ver VERSION)
scripts/sync_engine.py       sincroniza el motor desde su repositorio de origen
```

## Ejecutar en local

```bash
cd challenge-engine-web
python -m http.server 8000 --bind 127.0.0.1
# abrir http://localhost:8000
```

La primera carga descarga Pyodide y NumPy (~15–20 s); después quedan en la caché del navegador.

## Limitaciones

- Los resultados dependen de que las reglas ingresadas coincidan con las vigentes de la firma.
- El historial se trata como representativo del futuro.
- La pérdida máxima intradía en tiempo real no está modelada.

_Estimaciones estadísticas basadas en supuestos; no son recomendación de inversión ni garantía de resultados._
