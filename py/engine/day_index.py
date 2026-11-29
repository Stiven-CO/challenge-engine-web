"""
Challenge_Engine — indexacion por dia (PRD seccion 4.2).

Convierte un trade_file real ({timestamp, exit_reason}, PRD seccion 4.1) en la estructura
ragged vectorizable que pide el PRD: un array plano de resultados en orden cronologico
(trades_flat) mas un indice de corte por dia de calendario (day_start_idx), analogo a los
"row pointers" de una matriz CSR. El numero de trades de un dia es
day_start_idx[d+1] - day_start_idx[d] -- puede ser 0, 1, 2 o mas, sin inventar filas vacias.
"""
from datetime import date, timedelta

import numpy as np


def build_day_index(trades: list[dict]):
    """
    trades: lista de {"timestamp": "YYYY-MM-DDTHH:MM:SS", "exit_reason": 1|-1}, en cualquier orden.

    Devuelve:
      trades_flat   -- np.int8[n_trades], exit_reason en orden cronologico
      day_start_idx -- np.int64[n_dias + 1], limites de cada dia dentro de trades_flat
      calendar_days -- list[str] fechas ("YYYY-MM-DD") en el mismo orden que day_start_idx

    IMPORTANTE (PRD 4.2, resuelto): un dia SIN trades sigue siendo un dia del calendario --
    aparece en `calendar_days` con longitud 0 (day_start_idx repite el mismo valor), no se
    omite: el bootstrap por bloques necesita poder muestrear "dias sin senal" y el calendario
    de las secuencias conserva su longitud real. `dias_minimos_ciclo` de tipo "cualquiera"
    cuenta solo los dias con trades (dias operados), no estos dias vacios.
    """
    if not trades:
        raise ValueError("trade_file vacio")

    parsed = sorted(
        ((t["timestamp"], int(t["exit_reason"])) for t in trades),
        key=lambda x: x[0],
    )
    for _, exit_reason in parsed:
        if exit_reason not in (1, -1):
            raise ValueError(f"exit_reason invalido: {exit_reason} (debe ser 1 o -1)")

    by_day: dict[str, list[int]] = {}
    for timestamp, exit_reason in parsed:
        day = timestamp[:10]  # prefijo YYYY-MM-DD -- dia real de calendario (PRD 4.2 punto 1)
        by_day.setdefault(day, []).append(exit_reason)

    first_day = date.fromisoformat(parsed[0][0][:10])
    last_day = date.fromisoformat(parsed[-1][0][:10])
    n_days = (last_day - first_day).days + 1
    order = [(first_day + timedelta(days=i)).isoformat() for i in range(n_days)]

    day_start_idx = np.zeros(len(order) + 1, dtype=np.int64)
    trades_flat_list: list[int] = []
    for i, day in enumerate(order):
        dia_trades = by_day.get(day, [])  # [] si no hubo senal ese dia -- SI cuenta como dia
        trades_flat_list.extend(dia_trades)
        day_start_idx[i + 1] = day_start_idx[i] + len(dia_trades)

    trades_flat = np.array(trades_flat_list, dtype=np.int8)
    return trades_flat, day_start_idx, order


def day_trade_counts(day_start_idx: np.ndarray) -> np.ndarray:
    """dias_de_calendario -> numero de trades de ese dia (puede ser 0)."""
    return np.diff(day_start_idx)
