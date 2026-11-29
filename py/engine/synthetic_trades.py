"""
Challenge_Engine — generacion de trade_file sintetico.

Responsabilidad unica: producir una secuencia de trades Bernoulli(pi), en el mismo formato
que ya consumen `day_index.build_day_index()` y el upload CSV de la API (`{"timestamp",
"exit_reason"}`). No contiene logica de simulacion -- el trade_file resultante se trata como
cualquier trade_file real (pasa por el mismo pipeline de bootstrap por bloques en
`challenge_engine_sim.simulate()`), no por un motor Bernoulli-iid separado.

Se genera lo bastante largo (`multiplicador_historia` veces `horizon_days`) para que el
bootstrap por bloques tenga material de sobra y no repita las mismas rachas en todas las
corridas simuladas.
"""
from datetime import date, timedelta

import numpy as np


def generar_trade_file_sintetico(pi: float, trades_per_day: int, horizon_days: int, seed: int,
                                  multiplicador_historia: int = 20) -> list[dict]:
    rng = np.random.default_rng(seed)
    n_dias = horizon_days * multiplicador_historia
    wins = rng.random(n_dias * trades_per_day) < pi

    trades = []
    dia = date(2020, 1, 1)
    idx = 0
    for _ in range(n_dias):
        for _ in range(trades_per_day):
            trades.append({
                "timestamp": dia.isoformat(),
                "exit_reason": 1 if wins[idx] else -1,
            })
            idx += 1
        dia += timedelta(days=1)
    return trades
