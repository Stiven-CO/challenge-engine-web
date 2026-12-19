"""
Challenge_Engine — motor de trayectoria vectorizado (PRD secciones 4.2-4.4).

Implementa exactamente la estructura de 2 fases del PRD:
  Fase 1 Evaluacion -> Fase 2 Fondeo (ciclos de payout repetidos, drawdown unico para toda la fase).

Mecanicas modeladas (todas confirmadas en el PRD, seccion 8.1):
  - pausa_diaria_dll (Fondeo) / pausa_diaria_dll_evaluacion (Evaluacion): limite de perdida
    diaria OPCIONAL, mecanica independiente por fase -- una firma puede tenerla en ambas, en
    una sola, o en ninguna (PRD 3.1). Al tocarlo se descartan los trades restantes de ese dia,
    pero la corrida sigue viva (no falla la fase).
  - dias minimos del ciclo (dias_minimos_ciclo / dias_minimos_ciclo_tipo): opcionales; el tipo
    "rentables" cuenta solo los dias con PnL neto >= ganancia_minima_dia_rentable (y > 0);
    "cualquiera" cuenta solo los dias con trades en el trade_file. Sin minimo (0) el ciclo es elegible en cuanto llega al target.
  - regla de consistencia (consistencia_pct_evaluacion / consistencia_pct_fondeo, opcionales por
    fase): mejor dia (PnL neto diario) / ganancia total <= umbral. Dos piezas: (1) chequeo previo
    a cada trade -- si ganar llevaria el PnL del dia por encima del tope p * max(ganancia de la
    fase con este trade, target) se omite ese trade y el resto del dia (la cuenta sigue viva) y se
    cuentan los omitidos; (2) en Fondeo, al pedir el retiro se comprueba el ratio real del ciclo
    y, si supera el umbral, el retiro se difiere (se cuenta) hasta que cumpla. El ciclo reinicia
    la ganancia y el mejor dia tras cada retiro.
  - drawdown trailing EOD (Fondeo): el maximo y el piso se recalculan una vez al dia con el
    balance de cierre; durante el dia el piso es el del cierre anterior.
  - drawdown_congelamiento_en/valor: el piso trailing de drawdown_fondeo deja de subir la primera
    vez que ocurre alguno de dos eventos (el balance de cierre cruza el umbral, o se cobra un
    retiro) y queda fijo para siempre desde ahi. Se dan JUNTOS o ninguno: sin ellos el drawdown
    trailing NUNCA se congela y running_max solo sube (tras un retiro el balance baja pero el
    maximo no -- confirmado para las firmas sin congelamiento).
  - dias del challenge: un dia pertenece a la fase en la que la corrida ESTABA AL EMPEZAR el dia. El
    dia en que se pasa la Evaluacion es un dia de Evaluacion: no suma a ningun contador de Fondeo
    (aunque los trades que quedan ese dia ya se ejecutan en la cuenta de Fondeo nueva).
  - cierre_deliberado: al completar el ciclo (ciclos_para_graduar - 1), la corrida termina en un
    estado de exito distinto de "graduacion" -- el negocio decide no seguir hacia la firma real.
  - X_i (PRD seccion 3.4): acumula los retiros YA cobrados en cada ciclo completado, aunque la
    corrida falle despues en un ciclo posterior. No es binario (pierde todo / gana todo).
  - disparo_drawdown_flotante (opcional, confirmado para Lucid: el riesgo de la firma vigila el
    equity flotante en tiempo real, no solo el balance cerrado -- cubre dos mecanicas con el mismo
    campo): (1) drawdown de la cuenta -- un trade ganador cuyo margen disponible ya era menor que
    lo que arriesgaba se resortea (con la probabilidad de no haber tocado ese margen, dado que gano), o se
    resuelve como si hubiera perdido exactamente el margen) en vez de acreditarse completo; (2)
    pausa_diaria_dll / _evaluacion -- un trade perdedor cuya perdida completa pasaria el limite
    diario se capa al margen diario restante (sin sorteo: ya es un trade perdedor en el
    trade_file, solo se le recorta el monto). El trade_file solo trae el resultado final de cada
    trade, nunca la ruta de precio intermedia. Ver README, "Arbol de decisiones por trade".

Fuente unica de simulacion: `simulate()` siempre camina un `trade_file` indexado por dia
(PRD seccion 4.2), muestreado por bloques de dias de calendario (PRD 4.3 paso 2) -- real
(subido por el usuario) o sintetico (generado por `synthetic_trades.generar_trade_file_sintetico`
cuando no hay uno real, PRD seccion 4.1). No hay un motor Bernoulli-iid separado: el sintetico
se trata igual que un trade_file real una vez generado.

Hay UNA sola maquina de estados del challenge (`_Motor`, sobre `_Reglas` y `_Estado`): `simulate()` la corre
con N corridas y dias elegidos por bootstrap; `_consecutive_days_walking_()` la corre con una corrida por
secuencia fija de dias (todas en paralelo), encadenando challenges. Las reglas viven solo en `_Motor`.

Mapa del modulo (de abajo hacia arriba):
  Resultado            como termina un challenge (IntEnum; `.etiqueta` da el texto que ven los resultados).
  _Reglas              reglas de la firma, leidas Y VALIDADAS del config (`_Reglas.desde_config`).
  _Estado / _Dia       estado de las N corridas / lo que solo vale durante un dia.
  _Motor               la maquina de estados: `procesar_dia()` = `_trades_del_dia()` (trade a trade) +
                       `_cierre_del_dia()` (trailing EOD, dias, retiro, cambio de ciclo).
  simulate()           N corridas con bootstrap por bloques -> metricas agregadas (`_metricas_simulate`).
  simulate_calendar_sequences()   todas las permutaciones de tramos del calendario, en paralelo.
  business_risk() / sample_growth_paths()   riesgo del negocio a partir de la muestra X_i.
"""
import itertools
import math
import numpy as np
import json
import warnings
from dataclasses import dataclass
from enum import IntEnum
from numbers import Real
from typing import Optional

# tolerancia para comparar montos en USD con el tope de consistencia (evita que 2000.0000000001 > 2000)
_EPS = 1e-9

try:
    from .day_index import build_day_index, day_trade_counts
    from .synthetic_trades import generar_trade_file_sintetico
except ImportError:  # permite `python engine/challenge_engine_sim.py` directo, sin -m
    from day_index import build_day_index, day_trade_counts
    from synthetic_trades import generar_trade_file_sintetico


def _calcular_margenes(balance, day_pnl, piso, limite_dia):
    """
    Pura, usada por `_Motor` (balance/day_pnl/piso/limite_dia como arrays numpy, una posicion
    por corrida).

    `piso` y `limite_dia` ya vienen elegidos para la fase actual (estatico en Evaluacion, trailing
    o congelado en Fondeo; `limite_dia` en `inf` si esa fase no tiene limite diario configurado).
    Devuelve (margen_drawdown, margen_diario): cuanto puede moverse el balance / el PnL del dia
    antes de tocar cada piso, respectivamente.
    """
    margen_drawdown = balance - piso
    margen_diario = limite_dia + day_pnl
    return margen_drawdown, margen_diario


def _ajustar_resultado_flotante(active, wins, gan, perd, margen_drawdown, margen_diario, rng):
    """
    Pura, usada por `_Motor` -- unifica B2 (margen de
    drawdown insuficiente, lado ganador), B3 (margen diario insuficiente, lado perdedor) y B4
    (margen diario insuficiente, lado ganador) del arbol de decisiones (README).

    Si el trade GANA y el margen EFECTIVO (el menor entre drawdown y diario -- en la realidad el
    precio toca la barrera mas cercana primero, PRD/README) ya era menor que lo que arriesgaba, se
    resortea con ese margen: sigue ganando con la probabilidad de que el precio NO haya tocado el
    margen antes de llegar a la ganancia, DADO que el trade_file ya dice que llego a la ganancia
    antes que a la perdida completa. Con precio sin tendencia (m = margen, g = ganancia, p = perdida):

        P(gana con stop m | gana con stop p) = [m/(m+g)] / [p/(p+g)] = m*(p+g) / (p*(m+g))

    Tiende a 1 cuando el margen se acerca a la perdida del trade y a 0 cuando no queda margen. Si no
    sigue ganando, se resuelve como si hubiera perdido exactamente ese margen. No hace falta distinguir despues si el corte
    fue "de drawdown" o "de limite diario" -- los chequeos posteriores (balance vs piso, PnL del
    dia vs limite) ya detectan solos la consecuencia correcta a partir del balance resultante.

    Si el trade PIERDE, no hay ambiguedad que resortear (el desenlace final es el mismo haya
    tocado el margen o la perdida completa) -- solo se capa el monto al margen diario restante,
    sin sorteo, para que el PnL del dia no se pase del limite de mas de lo que deberia.

    `active`: mascara de que corridas participan en este chequeo.
    Devuelve (wins_final, perd_final, dispara_margen_drawdown, dispara_margen_diario) -- las dos
    ultimas para los contadores `n_decisiones_margen_flotante` / `n_decisiones_limite_diario`.
    """
    margen_efectivo = np.minimum(margen_drawdown, margen_diario)
    dispara_ganador = active & wins & (margen_efectivo < perd)
    if np.any(dispara_ganador):
        u = rng.random(size=np.shape(margen_efectivo))
        # la division se evalua para TODAS las posiciones (vectorizado), incluidas las que
        # dispara_ganador descarta despues via np.where -- con margen_efectivo+gan == 0 en algun
        # path irrelevante, numpy avisa "divide by zero" aunque el resultado nunca se use.
        with np.errstate(divide="ignore", invalid="ignore"):
            sigue_ganando = u < margen_efectivo * (perd + gan) / (perd * (margen_efectivo + gan))
        wins = np.where(dispara_ganador, sigue_ganando, wins)
        perd = np.where(dispara_ganador & ~sigue_ganando, margen_efectivo, perd)

    # solo trades que el trade_file YA marca como perdedores -- por construccion nunca se solapa
    # con dispara_ganador (ese requiere wins=True). Los que el sorteo de arriba convirtio de
    # ganador a perdedor ya quedaron con perd = margen_efectivo, no hay que volver a caparlos.
    dispara_perdedor = active & ~wins & (margen_diario < perd)
    perd = np.where(dispara_perdedor, np.maximum(margen_diario, 0.0), perd)

    # el resorteo solo pudo haber disparado por drawdown si el margen efectivo que se uso fue el
    # de drawdown (es decir, el drawdown era el mas chico o igual) -- para contarlo en el contador
    # correcto cuando los dos aplicaban a la vez, se atribuye al mas chico.
    dispara_margen_drawdown = dispara_ganador & (margen_drawdown <= margen_diario)
    dispara_margen_diario = (dispara_ganador & (margen_diario < margen_drawdown)) | dispara_perdedor
    return wins, perd, dispara_margen_drawdown, dispara_margen_diario



class Resultado(IntEnum):
    """Como termina (o no) un challenge. Se guarda como int8 en `_Estado.outcome`; hacia afuera se usa `etiqueta`."""
    EN_CURSO = 0            # sin resolver al terminar el horizonte (en los resultados se informa como "aun_activo")
    FAIL_EVALUACION = 1
    FAIL_FONDEO = 2
    CIERRE_DELIBERADO = 3

    @property
    def etiqueta(self) -> str:
        return _ETIQUETAS[self]


_ETIQUETAS = {
    Resultado.EN_CURSO: "aun_activo",
    Resultado.FAIL_EVALUACION: "fail_evaluacion",
    Resultado.FAIL_FONDEO: "fail_fondeo",
    Resultado.CIERRE_DELIBERADO: "cierre_deliberado",
}

# claves del `config` que el motor lee; las ignoradas existen en configs ya guardados pero no tienen efecto
_CLAVES_OBLIGATORIAS = (
    "A0", "target_evaluacion", "drawdown_evaluacion", "importe_ganancia_eval", "importe_perdida_eval",
    "drawdown_fondeo", "target_ciclo", "tope_maximo_retiro_fijo", "pct_reparticion_ganancias",
    "dias_minimos_ciclo", "importe_ganancia_ciclo", "importe_perdida_ciclo", "coste_examen",
)
_CLAVES_OPCIONALES = (
    "pausa_diaria_dll_evaluacion", "consistencia_pct_evaluacion", "consistencia_pct_fondeo", "tipo_drawdown",
    "drawdown_congelamiento_en", "drawdown_congelamiento_valor", "pausa_diaria_dll", "ciclos_para_graduar",
    "disparo_drawdown_flotante", "tope_maximo_retiro_pct_ganancia", "dias_minimos_ciclo_tipo",
    "ganancia_minima_dia_rentable",
)
_CLAVES_IGNORADAS = frozenset({"colchon_ciclo"})
_TIPOS_DRAWDOWN = ("eod_trailing", "estatico")
_TIPOS_DIAS_MINIMOS = (None, "rentables", "cualquiera")


def _revisar_numero(errores, nombre, valor, *, minimo=None, incluir_minimo=False, maximo=None, opcional=False, entero=False):
    """Agrega a `errores` un mensaje si `valor` no es un numero valido para `nombre`."""
    if valor is None:
        if not opcional:
            errores.append(f"{nombre}: es obligatorio")
        return
    if isinstance(valor, bool) or not isinstance(valor, Real):
        errores.append(f"{nombre}: debe ser un numero, llego {valor!r}")
        return
    if entero and int(valor) != valor:
        errores.append(f"{nombre}: debe ser un entero, llego {valor!r}")
    if minimo is not None and (valor < minimo or (valor == minimo and not incluir_minimo)):
        errores.append(f"{nombre}: debe ser {'>=' if incluir_minimo else '>'} {minimo}, llego {valor!r}")
    if maximo is not None and valor > maximo:
        errores.append(f"{nombre}: debe ser <= {maximo}, llego {valor!r}")


@dataclass(frozen=True)
class _Reglas:
    """
    Reglas de la firma ya leidas del `config` (una sola vez, un solo lugar) y VALIDADAS al crearse: un config
    invalido falla aqui con todos sus problemas listados, no a mitad de una simulacion con un error de numpy.
    Ver README para el significado de cada campo.
    """
    A0: float
    target_evaluacion: float
    drawdown_evaluacion: float
    importe_ganancia_eval: float
    importe_perdida_eval: float
    pausa_diaria_dll_evaluacion: Optional[float]   # PRD 3.1: opcional, distinta de la de Fondeo
    consistencia_eval: Optional[float]             # PRD 3.1: None = no aplica
    consistencia_fondeo: Optional[float]           # PRD 3.1: None = no aplica
    drawdown_fondeo: float
    tipo_drawdown: str                             # "eod_trailing" (el maximo sube) | "estatico" (piso fijo)
    drawdown_congelamiento_en: Optional[float]     # con `_valor`: o ambos o ninguno. Ninguno = el piso NUNCA se congela
    drawdown_congelamiento_valor: Optional[float]
    pausa_diaria_dll: Optional[float]
    ciclos_para_graduar: Optional[int]
    disparo_drawdown_flotante: bool
    target_ciclo: float
    tope_maximo_retiro_fijo: float
    tope_maximo_retiro_pct_ganancia: Optional[float]
    pct_reparticion_ganancias: float
    dias_minimos_ciclo: int                        # 0 = sin minimo (PRD 3.1)
    dias_minimos_ciclo_tipo: Optional[str]         # "rentables" | "cualquiera" | None (cuenta como "cualquiera")
    ganancia_minima_dia_rentable: float            # solo con tipo "rentables"
    importe_ganancia_ciclo: float
    importe_perdida_ciclo: float
    coste_examen: float

    def __post_init__(self):
        e = []
        for n in ("A0", "target_evaluacion", "drawdown_evaluacion", "importe_ganancia_eval", "importe_perdida_eval",
                  "drawdown_fondeo", "target_ciclo", "tope_maximo_retiro_fijo", "importe_ganancia_ciclo",
                  "importe_perdida_ciclo"):
            _revisar_numero(e, n, getattr(self, n), minimo=0)
        _revisar_numero(e, "coste_examen", self.coste_examen, minimo=0, incluir_minimo=True)
        _revisar_numero(e, "pct_reparticion_ganancias", self.pct_reparticion_ganancias, minimo=0, incluir_minimo=True, maximo=1)
        _revisar_numero(e, "ganancia_minima_dia_rentable", self.ganancia_minima_dia_rentable, minimo=0, incluir_minimo=True)
        _revisar_numero(e, "dias_minimos_ciclo", self.dias_minimos_ciclo, minimo=0, incluir_minimo=True, entero=True)
        for n in ("pausa_diaria_dll_evaluacion", "pausa_diaria_dll"):
            _revisar_numero(e, n, getattr(self, n), minimo=0, opcional=True)
        for n in ("consistencia_eval", "consistencia_fondeo", "tope_maximo_retiro_pct_ganancia"):
            _revisar_numero(e, n, getattr(self, n), minimo=0, maximo=1, opcional=True)
        _revisar_numero(e, "ciclos_para_graduar", self.ciclos_para_graduar, minimo=1, incluir_minimo=True, opcional=True, entero=True)
        if self.tipo_drawdown not in _TIPOS_DRAWDOWN:
            e.append(f"tipo_drawdown: debe ser uno de {_TIPOS_DRAWDOWN}, llego {self.tipo_drawdown!r}")
        if self.dias_minimos_ciclo_tipo not in _TIPOS_DIAS_MINIMOS:
            e.append(f"dias_minimos_ciclo_tipo: debe ser uno de {_TIPOS_DIAS_MINIMOS}, llego {self.dias_minimos_ciclo_tipo!r}")
        # congelamiento: ambos o ninguno. Si ninguno, el piso trailing nunca se congela y running_max nunca baja.
        if (self.drawdown_congelamiento_en is None) != (self.drawdown_congelamiento_valor is None):
            e.append("drawdown_congelamiento_en y drawdown_congelamiento_valor: deben darse JUNTOS o ninguno "
                     "(ninguno = el drawdown trailing nunca se congela)")
        else:
            _revisar_numero(e, "drawdown_congelamiento_en", self.drawdown_congelamiento_en, opcional=True)
            _revisar_numero(e, "drawdown_congelamiento_valor", self.drawdown_congelamiento_valor, opcional=True)
        if e:
            raise ValueError("config invalido:\n  - " + "\n  - ".join(e))

    @classmethod
    def desde_config(cls, config: dict) -> "_Reglas":
        faltan = [k for k in _CLAVES_OBLIGATORIAS if config.get(k) is None]
        if faltan:
            raise ValueError(f"config invalido: faltan claves obligatorias {faltan}")
        desconocidas = sorted(set(config) - set(_CLAVES_OBLIGATORIAS) - set(_CLAVES_OPCIONALES) - _CLAVES_IGNORADAS)
        if desconocidas:
            warnings.warn(f"claves de config desconocidas (se ignoran): {desconocidas}", UserWarning, stacklevel=3)
        return cls(
            A0=config["A0"],
            target_evaluacion=config["target_evaluacion"],
            drawdown_evaluacion=config["drawdown_evaluacion"],
            importe_ganancia_eval=config["importe_ganancia_eval"],
            importe_perdida_eval=config["importe_perdida_eval"],
            pausa_diaria_dll_evaluacion=config.get("pausa_diaria_dll_evaluacion"),
            consistencia_eval=config.get("consistencia_pct_evaluacion"),
            consistencia_fondeo=config.get("consistencia_pct_fondeo"),
            drawdown_fondeo=config["drawdown_fondeo"],
            tipo_drawdown=config.get("tipo_drawdown", "eod_trailing"),
            drawdown_congelamiento_en=config.get("drawdown_congelamiento_en"),
            drawdown_congelamiento_valor=config.get("drawdown_congelamiento_valor"),
            pausa_diaria_dll=config.get("pausa_diaria_dll"),
            ciclos_para_graduar=config.get("ciclos_para_graduar"),
            disparo_drawdown_flotante=bool(config.get("disparo_drawdown_flotante") or False),
            target_ciclo=config["target_ciclo"],
            tope_maximo_retiro_fijo=config["tope_maximo_retiro_fijo"],
            tope_maximo_retiro_pct_ganancia=config.get("tope_maximo_retiro_pct_ganancia"),
            pct_reparticion_ganancias=config["pct_reparticion_ganancias"],
            dias_minimos_ciclo=config["dias_minimos_ciclo"],
            dias_minimos_ciclo_tipo=config.get("dias_minimos_ciclo_tipo"),
            ganancia_minima_dia_rentable=config.get("ganancia_minima_dia_rentable") or 0.0,
            importe_ganancia_ciclo=config["importe_ganancia_ciclo"],
            importe_perdida_ciclo=config["importe_perdida_ciclo"],
            coste_examen=config["coste_examen"],
        )

    @property
    def consistencia_activa(self) -> bool:
        return self.consistencia_eval is not None or self.consistencia_fondeo is not None

    @property
    def p_cons_eval(self) -> float:      # inf = sin regla en esa fase (el tope diario nunca se alcanza)
        return self.consistencia_eval if self.consistencia_eval is not None else np.inf

    @property
    def p_cons_fondeo(self) -> float:
        return self.consistencia_fondeo if self.consistencia_fondeo is not None else np.inf


class _Estado:
    """Estado de N corridas en paralelo (una posicion por corrida). Cada corrida es UN challenge en curso."""

    def __init__(self, n: int, A0: float):
        self.n = n
        self.phase = np.zeros(n, dtype=np.int8)                    # 0 = Evaluacion, 1 = Fondeo
        self.balance = np.full(n, A0, dtype=np.float64)
        self.resolved = np.zeros(n, dtype=bool)
        self.outcome = np.zeros(n, dtype=np.int8)                  # valores de `Resultado`

        self.ciclo_idx = np.ones(n, dtype=np.int32)
        self.ciclo_al_fallar = np.zeros(n, dtype=np.int32)
        self.ciclo_start_balance = np.zeros(n, dtype=np.float64)
        self.running_max = self.balance.copy()
        self.frozen = np.zeros(n, dtype=bool)
        self.day_count_ciclo = np.zeros(n, dtype=np.int32)
        self.rentable_days_ciclo = np.zeros(n, dtype=np.int32)

        self.cash_out = np.zeros(n, dtype=np.float64)
        self.n_payouts = np.zeros(n, dtype=np.int32)
        self.max_ciclo_completado = np.zeros(n, dtype=np.int32)    # para p_completo_ciclo (UI)

        # dias del challenge por fase (un dia pertenece a la fase en la que la corrida estaba AL EMPEZAR
        # -- PRD 4.4); dias_fondeo NO se resetea entre ciclos de Fondeo
        self.dias_evaluacion = np.zeros(n, dtype=np.int32)
        self.dias_fondeo = np.zeros(n, dtype=np.int32)
        self.dias_primer_retiro = np.full(n, np.nan)               # dias_fondeo al momento del 1er retiro

        # regla de consistencia: mejor dia de la fase/ciclo actual y contadores de eventos
        self.best_day_eval = np.zeros(n, dtype=np.float64)         # mejor PnL neto diario en Evaluacion
        self.best_day_ciclo = np.zeros(n, dtype=np.float64)        # mejor PnL neto diario del ciclo de Fondeo actual
        self.omitidos_eval = np.zeros(n, dtype=np.int32)           # trades no ejecutados por el tope diario (Evaluacion)
        self.omitidos_fondeo = np.zeros(n, dtype=np.int32)         # idem (Fondeo)
        self.payouts_diferidos = np.zeros(n, dtype=np.int32)       # retiros no cobrados el dia pedido por consistencia
        self.n_decisiones_margen_flotante = np.zeros(n, dtype=np.int32)
        self.n_decisiones_limite_diario = np.zeros(n, dtype=np.int32)

    def resolver(self, mascara, resultado: Resultado):
        """Marca como terminadas, con ese resultado, las corridas de `mascara`."""
        self.outcome = np.where(mascara, np.int8(resultado), self.outcome)
        self.resolved = self.resolved | mascara

    def reiniciar(self, mascara, A0: float):
        """Deja las corridas indicadas por `mascara` como un challenge nuevo (las demas no se tocan)."""
        limpio = _Estado(self.n, A0)
        for nombre, valor in vars(limpio).items():
            if isinstance(valor, np.ndarray):
                setattr(self, nombre, np.where(mascara, valor, getattr(self, nombre)))


@dataclass
class _Dia:
    """Lo que solo vale durante UN dia procesado (se descarta al cerrarlo)."""
    active: np.ndarray             # corridas no resueltas al empezar el dia
    fondeo_al_inicio: np.ndarray   # estaban en Fondeo al empezar el dia (PRD 4.4: el dia es de esa fase)
    n_trades: np.ndarray           # trades reales de su dia asignado, por corrida
    base_idx: np.ndarray           # offset de inicio de esos trades en trades_flat
    day_open: np.ndarray           # se cierra si la pausa diaria / la consistencia se activa hoy
    pnl_eval: np.ndarray           # PnL del dia en Evaluacion (pausa diaria de Evaluacion y consistencia)
    pnl_ciclo: np.ndarray          # PnL del dia en Fondeo (pausa diaria, dia rentable, consistencia)


class _Motor:
    """
    UNICA maquina de estados del challenge (Evaluacion -> Fondeo con ciclos de retiro), vectorizada sobre N
    corridas. La usan los dos modos de simulacion, que solo se diferencian en COMO eligen el dia real de cada
    corrida y en que hacen cuando una corrida se resuelve:
      - `simulate()`: N corridas con dias elegidos por bootstrap; una corrida resuelta queda terminada.
      - `_consecutive_days_walking_()`: una corrida por secuencia de dias fija (todas en paralelo); al resolverse
        una corrida se compra otro challenge solo para ella.
    El motor no sabe nada de eso: `procesar_dia()` avanza un dia a todas las corridas aun activas.

    Un dia = `_trades_del_dia()` (trade a trade, con el piso del drawdown y la pausa diaria fijos durante el dia)
    + `_cierre_del_dia()` (una vez por dia: trailing EOD, conteo de dias, retiro y cambio de ciclo).
    """

    def __init__(self, reglas: _Reglas, trades_flat, day_start_idx, counts_por_dia, n: int, rng):
        self.r = reglas
        self.rng = rng
        self.trades_flat = trades_flat
        self.day_start_idx = day_start_idx
        self.counts_por_dia = counts_por_dia
        self.n_flat = len(trades_flat)
        self.max_slots = int(counts_por_dia.max()) if len(counts_por_dia) else 0
        self.est = _Estado(n, reglas.A0)
        self.dia = None
        # retiro cobrado en el ULTIMO dia procesado (lo consume el caminador secuencial para sus metricas de negocio)
        self.retiro_hoy = np.zeros(n, dtype=bool)
        self.retiro_neto_hoy = np.zeros(n, dtype=np.float64)

    def reiniciar(self, mascara):
        """Las corridas de `mascara` empiezan un challenge nuevo (se compra el siguiente)."""
        self.est.reiniciar(mascara, self.r.A0)

    def procesar_dia(self, dias_reales):
        """Avanza UN dia a las corridas no resueltas. `dias_reales`: (N,) indice de dia real que le toca a cada una."""
        e = self.est
        active = ~e.resolved
        # un dia pertenece a la fase en la que la corrida ESTABA AL EMPEZAR (PRD 4.4): el dia en que se pasa
        # la Evaluacion es un dia de Evaluacion y no suma a ningun contador de Fondeo.
        fondeo_al_inicio = e.phase == 1
        e.dias_evaluacion += active & ~fondeo_al_inicio
        e.dias_fondeo += active & fondeo_al_inicio

        self.dia = _Dia(
            active=active, fondeo_al_inicio=fondeo_al_inicio,
            n_trades=self.counts_por_dia[dias_reales],       # (N,) trades reales de ese dia, por corrida
            base_idx=self.day_start_idx[dias_reales],         # (N,) offset de inicio en trades_flat
            day_open=active.copy(),
            pnl_eval=np.zeros(e.n, dtype=np.float64), pnl_ciclo=np.zeros(e.n, dtype=np.float64),
        )
        self.retiro_hoy = np.zeros(e.n, dtype=bool)
        self.retiro_neto_hoy = np.zeros(e.n, dtype=np.float64)

        self._trades_del_dia()
        self._cierre_del_dia()

    # ================================================================== trades del dia
    def _trades_del_dia(self):
        r, e, d = self.r, self.est, self.dia
        # dentro del dia: hasta max_slots trades (el dia con mas trades de todo el trade_file);
        # cada corrida procesa solo hasta su propio n_trades (dias reales tienen distinto n)
        for slot in range(self.max_slots):
            activos = d.active & d.day_open & ~e.resolved & (slot < d.n_trades)
            if not activos.any():
                break  # ninguna corrida activa tiene un trade en este slot -- resto del dia vacio

            flat_idx = np.clip(d.base_idx + slot, 0, self.n_flat - 1)
            wins = self.trades_flat[flat_idx] == 1  # solo valido donde `activos`; se enmascara en el pnl
            # tamano del trade segun la fase (bracket de Evaluacion o de Fondeo, PRD 3.2)
            gan = np.where(e.phase == 0, r.importe_ganancia_eval, r.importe_ganancia_ciclo)
            perd = np.where(e.phase == 0, r.importe_perdida_eval, r.importe_perdida_ciclo)

            if r.consistencia_activa:
                activos = self._omitir_por_consistencia(activos, slot, gan)
                if not activos.any():
                    break
            if r.disparo_drawdown_flotante:
                wins, perd = self._ajustar_por_flotante(activos, wins, gan, perd)

            pnl = np.where(activos, np.where(wins, gan, -perd), 0.0)
            e.balance = e.balance + pnl

            eval_pass = self._paso_evaluacion(activos, pnl)
            self._paso_fondeo(activos, eval_pass, pnl)

    def _piso_fondeo(self):
        """Piso de drawdown de Fondeo: el valor congelado, o running_max - drawdown_fondeo mientras no se congele."""
        r, e = self.r, self.est
        piso = e.running_max - r.drawdown_fondeo
        if r.drawdown_congelamiento_valor is not None:   # sin congelamiento el piso solo sigue al maximo
            piso = np.where(e.frozen, r.drawdown_congelamiento_valor, piso)
        return piso

    def _omitir_por_consistencia(self, activos, slot, gan):
        """
        Consistencia, chequeo previo (PRD 4.3): si este trade GANARA, el PnL del dia quedaria por encima del
        tope p * max(ganancia de la fase con este trade, target)? Solo se evita CREAR o EXTENDER un mejor dia
        por encima del tope (D + w > max(B, tope)): un dia que no supera el mejor dia ya registrado no empeora
        el ratio. Si se omite, la cuenta sigue viva pero deja de operar el resto del dia (mismo mecanismo que
        la pausa diaria) y se cuentan los trades que quedaban. Devuelve `activos` sin las corridas omitidas.
        """
        r, e, d = self.r, self.est, self.dia
        dia_pnl = np.where(e.phase == 0, d.pnl_eval, d.pnl_ciclo)
        ganancia_fase = np.where(e.phase == 0, e.balance - r.A0, e.balance - e.ciclo_start_balance)
        mejor_dia = np.where(e.phase == 0, e.best_day_eval, e.best_day_ciclo)
        target_ref = np.where(e.phase == 0, r.target_evaluacion, r.target_ciclo)
        p_cons = np.where(e.phase == 0, r.p_cons_eval, r.p_cons_fondeo)
        tope_dia = p_cons * np.maximum(ganancia_fase + gan, target_ref)
        omitir = activos & (dia_pnl + gan > np.maximum(mejor_dia, tope_dia) + _EPS)
        if omitir.any():
            restantes = d.n_trades - slot   # incluye este trade
            e.omitidos_eval = e.omitidos_eval + np.where(omitir & (e.phase == 0), restantes, 0)
            e.omitidos_fondeo = e.omitidos_fondeo + np.where(omitir & (e.phase == 1), restantes, 0)
            d.day_open = np.where(omitir, False, d.day_open)
            activos = activos & ~omitir
        return activos

    def _ajustar_por_flotante(self, activos, wins, gan, perd):
        """
        Disparo por perdida flotante (opcional, confirmado para Lucid, README "Arbol de decisiones por trade",
        pasos 1/1c): B2 (margen de drawdown, lado ganador), B3 (margen diario, lado perdedor) y B4 (margen
        diario, lado ganador) unificados en _ajustar_resultado_flotante(). Devuelve (wins, perd) ajustados.
        """
        r, e, d = self.r, self.est, self.dia
        piso_margen = np.where(e.phase == 0, r.A0 - r.drawdown_evaluacion, self._piso_fondeo())
        limite_dia = np.where(
            e.phase == 0,
            r.pausa_diaria_dll_evaluacion if r.pausa_diaria_dll_evaluacion is not None else np.inf,
            r.pausa_diaria_dll if r.pausa_diaria_dll is not None else np.inf,
        )
        dia_pnl_hasta_ahora = np.where(e.phase == 0, d.pnl_eval, d.pnl_ciclo)
        margen_drawdown, margen_diario = _calcular_margenes(e.balance, dia_pnl_hasta_ahora, piso_margen, limite_dia)
        wins, perd, dispara_dd, dispara_dl = _ajustar_resultado_flotante(
            activos, wins, gan, perd, margen_drawdown, margen_diario, self.rng
        )
        e.n_decisiones_margen_flotante = e.n_decisiones_margen_flotante + dispara_dd.astype(np.int32)
        e.n_decisiones_limite_diario = e.n_decisiones_limite_diario + dispara_dl.astype(np.int32)
        return wins, perd

    def _paso_evaluacion(self, activos, pnl):
        """
        Evaluacion: drawdown estatico fijo, un fallo termina la corrida; al llegar al target se pasa a Fondeo.
        Tambien lleva el PnL del dia y la pausa diaria de Evaluacion (opcional, distinta de la de Fondeo -- PRD 3.1).
        Devuelve las corridas que pasaron a Fondeo con este trade.
        """
        r, e, d = self.r, self.est, self.dia
        eval_today = activos & (e.phase == 0)
        eval_fail = eval_today & (e.balance <= r.A0 - r.drawdown_evaluacion)
        e.resolver(eval_fail, Resultado.FAIL_EVALUACION)

        eval_pass = eval_today & ~eval_fail & (e.balance >= r.A0 + r.target_evaluacion)
        if eval_pass.any():
            self._pasar_a_fondeo(eval_pass)

        d.pnl_eval = np.where(eval_today, d.pnl_eval + pnl, d.pnl_eval)
        if r.pausa_diaria_dll_evaluacion is not None:
            pausa = eval_today & ~eval_fail & ~eval_pass & (d.pnl_eval <= -r.pausa_diaria_dll_evaluacion)
            d.day_open = np.where(pausa, False, d.day_open)
        return eval_pass

    def _pasar_a_fondeo(self, eval_pass):
        """
        Fondeo es una cuenta NUEVA de la firma, A0 limpio -- no hereda el overshoot sobre target_evaluacion del
        trade que hizo pasar la evaluacion (confirmado por el usuario: la firma asigna una cuenta fondeada
        nueva, no continua la de evaluacion).
        """
        r, e = self.r, self.est
        e.balance = np.where(eval_pass, r.A0, e.balance)
        e.phase = np.where(eval_pass, 1, e.phase)
        e.ciclo_idx = np.where(eval_pass, 1, e.ciclo_idx)
        e.ciclo_start_balance = np.where(eval_pass, r.A0, e.ciclo_start_balance)
        e.running_max = np.where(eval_pass, r.A0, e.running_max)
        e.frozen = np.where(eval_pass, False, e.frozen)
        e.day_count_ciclo = np.where(eval_pass, 0, e.day_count_ciclo)
        e.rentable_days_ciclo = np.where(eval_pass, 0, e.rentable_days_ciclo)
        e.best_day_ciclo = np.where(eval_pass, 0.0, e.best_day_ciclo)

    def _paso_fondeo(self, activos, eval_pass, pnl):
        """
        Fondeo: durante el dia el piso es fijo (el calculado al cierre anterior); running_max y el congelamiento
        se actualizan solo al cierre del dia (EOD). ~eval_pass: el trade que pasa la Evaluacion pertenece a la
        cuenta de Evaluacion, no suma al PnL del dia de la cuenta de Fondeo recien creada.
        """
        r, e, d = self.r, self.est, self.dia
        fondeo_today = activos & (e.phase == 1) & ~e.resolved & ~eval_pass
        fondeo_fail = fondeo_today & (e.balance <= self._piso_fondeo())
        e.ciclo_al_fallar = np.where(fondeo_fail, e.ciclo_idx, e.ciclo_al_fallar)
        e.resolver(fondeo_fail, Resultado.FAIL_FONDEO)

        d.pnl_ciclo = np.where(fondeo_today, d.pnl_ciclo + pnl, d.pnl_ciclo)
        if r.pausa_diaria_dll is not None:
            pausa = fondeo_today & ~fondeo_fail & (d.pnl_ciclo <= -r.pausa_diaria_dll)
            d.day_open = np.where(pausa, False, d.day_open)

    # ================================================================== cierre del dia
    def _cierre_del_dia(self):
        """Progreso de ciclo: una sola vez por dia, no por trade."""
        e, d = self.est, self.dia

        # mejor dia de Evaluacion (PnL neto diario) para la regla de consistencia
        eval_active_eod = (e.phase == 0) & ~e.resolved
        e.best_day_eval = np.where(eval_active_eod, np.maximum(e.best_day_eval, d.pnl_eval), e.best_day_eval)

        fondeo_active_eod = (e.phase == 1) & ~e.resolved
        if not fondeo_active_eod.any():
            return

        # mejor dia del ciclo, ya con el PnL de hoy (se usa en la comprobacion del retiro)
        e.best_day_ciclo = np.where(fondeo_active_eod, np.maximum(e.best_day_ciclo, d.pnl_ciclo), e.best_day_ciclo)

        self._actualizar_trailing(fondeo_active_eod)
        self._contar_dias_de_fondeo(fondeo_active_eod)
        target_hit, ganancia_ciclo = self._ciclo_completo(fondeo_active_eod)
        if not target_hit.any():
            return
        self._cobrar_retiro(target_hit, ganancia_ciclo)
        self._cerrar_o_avanzar_ciclo(target_hit)

    def _actualizar_trailing(self, fondeo_active_eod):
        """Trailing EOD: el maximo y el congelamiento usan el balance de CIERRE del dia (antes del retiro), no cada
        trade intradia (PRD 6, 4.3 paso 7). Sin congelamiento configurado, running_max solo sube (nunca baja)."""
        r, e = self.r, self.est
        if r.tipo_drawdown != "eod_trailing":
            return
        e.running_max = np.where(fondeo_active_eod, np.maximum(e.running_max, e.balance), e.running_max)
        if r.drawdown_congelamiento_en is not None:
            freeze_now = fondeo_active_eod & ~e.frozen & (e.balance >= r.drawdown_congelamiento_en)
            e.frozen = e.frozen | freeze_now

    def _contar_dias_de_fondeo(self, fondeo_active_eod):
        r, e, d = self.r, self.est, self.dia
        # dias de Fondeo "completos": la corrida ya estaba en Fondeo al empezar el dia (no el dia del pase)
        dia_fondeo = fondeo_active_eod & d.fondeo_al_inicio
        # minimo de dias "cualquiera": cuenta solo dias CON trades en el trade_file (un dia sin senal
        # sigue siendo dia de calendario, pero no es un dia operado)
        e.day_count_ciclo = np.where(dia_fondeo & (d.n_trades > 0), e.day_count_ciclo + 1, e.day_count_ciclo)
        # dia rentable: PnL neto del dia > 0 y >= la ganancia minima de la firma (0 = cualquier ganancia)
        e.rentable_days_ciclo = np.where(
            dia_fondeo & (d.pnl_ciclo > 0) & (d.pnl_ciclo >= r.ganancia_minima_dia_rentable - _EPS),
            e.rentable_days_ciclo + 1, e.rentable_days_ciclo
        )

    def _ciclo_completo(self, fondeo_active_eod):
        """Corridas que piden retiro hoy y su ganancia del ciclo. Ciclo completo = ya se cumplio el minimo de dias
        Y la ganancia acumulada llego al target (y, con consistencia de Fondeo, el retiro no queda diferido)."""
        r, e = self.r, self.est
        dias_transcurridos = e.rentable_days_ciclo if r.dias_minimos_ciclo_tipo == "rentables" else e.day_count_ciclo
        dias_ok = dias_transcurridos >= r.dias_minimos_ciclo
        ganancia_ciclo = e.balance - e.ciclo_start_balance
        target_hit = fondeo_active_eod & dias_ok & (ganancia_ciclo >= r.target_ciclo)

        # comprobacion al pedir el retiro (Lucid: solo entonces, con la ganancia total del ciclo en ese momento):
        # si mejor dia / ganancia del ciclo supera el umbral, el retiro no se cobra hoy -- la cuenta sigue viva
        # y se vuelve a pedir al dia siguiente.
        if r.consistencia_fondeo is not None:
            retiro_bloqueado = target_hit & (e.best_day_ciclo > r.consistencia_fondeo * ganancia_ciclo + _EPS)
            e.payouts_diferidos = e.payouts_diferidos + retiro_bloqueado
            target_hit = target_hit & ~retiro_bloqueado
        return target_hit, ganancia_ciclo

    def _cobrar_retiro(self, target_hit, ganancia_ciclo):
        r, e = self.r, self.est
        # retiro real: limitado por el tope fijo y, si existe, el tope porcentual
        if r.tope_maximo_retiro_pct_ganancia is not None:
            retiro_real = np.minimum(
                np.minimum(ganancia_ciclo, r.tope_maximo_retiro_fijo),
                ganancia_ciclo * r.tope_maximo_retiro_pct_ganancia,
            )
        else:
            retiro_real = np.minimum(ganancia_ciclo, r.tope_maximo_retiro_fijo)
        retiro_real = np.maximum(retiro_real, 0.0)

        # se captura ANTES de incrementar n_payouts -- si ya tenia payouts, no es el primero
        primer_retiro_ahora = target_hit & (e.n_payouts == 0)
        e.dias_primer_retiro = np.where(primer_retiro_ahora, e.dias_fondeo, e.dias_primer_retiro)

        retiro_neto = retiro_real * r.pct_reparticion_ganancias
        e.cash_out = np.where(target_hit, e.cash_out + retiro_neto, e.cash_out)
        self.retiro_hoy = target_hit
        self.retiro_neto_hoy = np.where(target_hit, retiro_neto, 0.0)
        e.n_payouts = np.where(target_hit, e.n_payouts + 1, e.n_payouts)
        e.max_ciclo_completado = np.where(target_hit, e.ciclo_idx, e.max_ciclo_completado)
        if r.tipo_drawdown == "eod_trailing" and r.drawdown_congelamiento_valor is not None:
            e.frozen = np.where(target_hit, True, e.frozen)   # tras el primer retiro el piso queda congelado
        e.balance = np.where(target_hit, e.balance - retiro_real, e.balance)

    def _cerrar_o_avanzar_ciclo(self, target_hit):
        r, e = self.r, self.est
        # cierre deliberado: el negocio decide no llegar al ciclo de graduacion (PRD 4.3 paso 9)
        if r.ciclos_para_graduar is not None:
            cierre_now = target_hit & (e.ciclo_idx == r.ciclos_para_graduar - 1)
        else:
            cierre_now = np.zeros(e.n, dtype=bool)
        e.resolver(cierre_now, Resultado.CIERRE_DELIBERADO)

        # si no cerro, avanza al siguiente ciclo con el balance actual como nuevo punto de partida
        sigue = target_hit & ~cierre_now
        e.ciclo_idx = np.where(sigue, e.ciclo_idx + 1, e.ciclo_idx)
        e.ciclo_start_balance = np.where(sigue, e.balance, e.ciclo_start_balance)
        e.day_count_ciclo = np.where(sigue, 0, e.day_count_ciclo)
        e.rentable_days_ciclo = np.where(sigue, 0, e.rentable_days_ciclo)
        e.best_day_ciclo = np.where(sigue, 0.0, e.best_day_ciclo)  # el ciclo nuevo arranca con la consistencia en 0


def _preparar_trade_file(trades, pi, trades_per_day, horizon_days, seed):
    """Trade_file ya indexado por dia de calendario (PRD 4.2): (trades_flat, day_start_idx, counts_por_dia)."""
    # sin trade_file real -> generarlo con pi, y de ahi en adelante tratarlo igual que uno real
    if trades is None:
        if pi is None:
            raise ValueError("hay que dar 'trades' (trade_file) o 'pi' (para generar uno sintetico)")
        trades = generar_trade_file_sintetico(pi, trades_per_day, horizon_days, seed)

    # indexar los trades por dia de calendario: cuantos trades tiene cada dia y donde empiezan
    # dentro del array plano (formato CSR-like, ver day_index.py)
    trades_flat, day_start_idx, calendar_days = build_day_index(trades)
    counts_por_dia = day_trade_counts(day_start_idx)
    if len(calendar_days) == 0 or int(counts_por_dia.max()) == 0:
        raise ValueError("el trade_file no tiene ningun trade utilizable")
    return trades_flat, day_start_idx, counts_por_dia


def _bootstrap_dias(rng, n_paths, horizon_days, n_real_days, block_len_days):
    """
    Bootstrap por bloques de dias de calendario (PRD 4.3 paso 2 / 4.2 punto 4): que dia real
    (0..n_real_days-1) usa cada path en cada dia SIMULADO -- precomputado de una vez. Se avanza de a bloques
    de block_len_days dias consecutivos (no dia a dia) para preservar rachas: cada bloque arranca en un dia
    al azar del trade_file y camina hacia adelante (con vuelta al inicio al llegar al final).
    """
    assigned_real_day = np.zeros((n_paths, horizon_days), dtype=np.int64)
    filled = 0
    while filled < horizon_days:
        block_starts = rng.integers(0, n_real_days, size=n_paths)
        take = min(block_len_days, horizon_days - filled)
        offsets = np.arange(take)
        assigned_real_day[:, filled:filled + take] = (block_starts[:, None] + offsets[None, :]) % n_real_days
        filled += take
    return assigned_real_day


def _metricas_simulate(e: _Estado, coste_examen, n_real_days, block_len_days, seed, perdida_real_por_ciclo):
    """Metricas agregadas sobre las N corridas (ya resueltas o aun activas al terminar el horizonte)."""
    N = e.n
    outcome, phase, n_payouts = e.outcome, e.phase, e.n_payouts
    ciclo_al_fallar, max_ciclo_completado, dias_primer_retiro = e.ciclo_al_fallar, e.max_ciclo_completado, e.dias_primer_retiro
    omitidos_eval, omitidos_fondeo, payouts_diferidos = e.omitidos_eval, e.omitidos_fondeo, e.payouts_diferidos

    fail_eval = outcome == Resultado.FAIL_EVALUACION
    fail_fondeo = outcome == Resultado.FAIL_FONDEO
    cierre = outcome == Resultado.CIERRE_DELIBERADO
    aun_activo = outcome == Resultado.EN_CURSO                  # lo que no se resolvio en horizon_days
    X_i = e.cash_out - coste_examen                            # PRD 3.4: retiros ya cobrados - coste
    passed_eval_mask = fail_fondeo | cierre | (aun_activo & (phase == 1))

    # cobertura opcional con posicion espejo en real (ver docstring de simulate): protege el coste_examen
    # solo en su primera oportunidad de perderse -- se paga UNA vez (al completar el primer ciclo)
    # y se recupera solo si falla ANTES de completar ninguno.
    if perdida_real_por_ciclo is not None:
        fallo_antes_del_primer_retiro = fail_fondeo & (n_payouts == 0)
        completo_primer_ciclo = n_payouts >= 1
        X_i_cubierto = (X_i + fallo_antes_del_primer_retiro * coste_examen
                         - completo_primer_ciclo * perdida_real_por_ciclo)
        ev_cubierto = float(X_i_cubierto.mean())
    else:
        ev_cubierto = None

    return {
        "n_real_days": n_real_days, "block_len_days": block_len_days,
        "n_paths": N, "seed": seed,
        "p_fail_evaluacion": float(fail_eval.mean()),
        "p_passed_evaluacion": float(passed_eval_mask.mean()),
        "p_fail_fondeo": float(fail_fondeo.mean()),
        "p_cierre_deliberado": float(cierre.mean()),
        "p_aun_activo_al_horizonte": float(aun_activo.mean()),
        "ciclo_al_fallar_hist": {
            int(k): float((ciclo_al_fallar[fail_fondeo] == k).mean())
            for k in sorted(set(ciclo_al_fallar[fail_fondeo].tolist()))
        } if fail_fondeo.any() else {},
        "EV_per_challenge_usd": float(X_i.mean()),
        "EV_per_challenge_usd_cubierto": ev_cubierto,
        "roi_per_challenge_pct": float(X_i.mean() / coste_examen * 100),
        "median_X_i_usd": float(np.median(X_i)),
        "p_X_i_positive": float((X_i > 0).mean()),
        "avg_n_payouts": float(n_payouts.mean()),
        # solo entre las corridas que SI cobraron algun retiro -- None si ninguna lo logro
        "dias_promedio_primer_retiro_fondeo": float(dias_primer_retiro[n_payouts >= 1].mean()) if (n_payouts >= 1).any() else None,
        "avg_trades_omitidos_consistencia": float((omitidos_eval + omitidos_fondeo).mean()),
        "avg_trades_omitidos_consistencia_evaluacion": float(omitidos_eval.mean()),
        "avg_trades_omitidos_consistencia_fondeo": float(omitidos_fondeo.mean()),
        "p_algun_trade_omitido_consistencia": float(((omitidos_eval + omitidos_fondeo) > 0).mean()),
        "avg_payouts_diferidos_consistencia": float(payouts_diferidos.mean()),
        "p_algun_payout_diferido_consistencia": float((payouts_diferidos > 0).mean()),
        "avg_decisiones_margen_flotante": float(e.n_decisiones_margen_flotante.mean()),
        "p_algun_trade_margen_flotante": float((e.n_decisiones_margen_flotante > 0).mean()),
        "avg_decisiones_limite_diario": float(e.n_decisiones_limite_diario.mean()),
        "p_algun_trade_limite_diario": float((e.n_decisiones_limite_diario > 0).mean()),
        "p_completo_ciclo": {
            int(k): float((max_ciclo_completado >= k).mean())
            for k in range(1, int(max_ciclo_completado.max()) + 1)
        } if max_ciclo_completado.max() > 0 else {},
        "_X_i_sample": X_i,
    }


def simulate(config: dict, trades: list[dict] = None, *, pi: float = None, trades_per_day: int = 3,
             seed: int, n_paths: int = 20_000, horizon_days: int = 300, block_len_days: int = 5,
             perdida_real_por_ciclo: float = None):
    """
    Motor de trayectoria (PRD secciones 4.2 + 4.3): camina un `trade_file` indexado por dia
    (PRD 4.2), muestreado por bloques de `block_len_days` dias de calendario (PRD 4.3 paso 2)
    para preservar rachas -- no bootstrap trade-a-trade.

    `trades`: trade_file real (o ya generado) -- si se omite, hace falta `pi` y se genera uno
    sintetico con `synthetic_trades.generar_trade_file_sintetico()` (PRD 4.1), que a partir de
    ahi se trata exactamente igual que uno real: mismo pipeline de bootstrap por bloques, sin
    un motor Bernoulli-iid separado.

    `perdida_real_por_ciclo`: opcional -- costo de la cobertura con una posicion espejo en una
    cuenta de mercado real (misma senal, direccion opuesta, tamano fijo durante todo el ciclo),
    que solo se abre en Fondeo (nunca en Evaluacion, ahi no hay retiro que cubrir). Su tamano se
    ancla a que, si el ciclo FALLA (la cuenta de Fondeo se mueve drawdown_fondeo en contra), la
    posicion espejo gane exactamente `coste_examen` -- eso fija el factor de escala de la
    posicion. Por ese mismo factor, si el ciclo en cambio COMPLETA el retiro (la cuenta de Fondeo
    se mueve target_ciclo a favor), la posicion espejo pierde
    `coste_examen * (target_ciclo / drawdown_fondeo)`: es `perdida_real_por_ciclo`.

    La cobertura protege puntualmente el `coste_examen` en su primera oportunidad de perderse:
    se paga UNA sola vez (al completarse el primer ciclo de Fondeo, `n_payouts` pasa de 0 a 1) y
    se recupera solo si la corrida falla ANTES de haber completado ningun ciclo (`n_payouts == 0`
    al momento de fallar) -- una vez cobrado el primer retiro, ese dinero real ya cubre el
    `coste_examen` de sobra, y un fallo en un ciclo posterior no borra los retiros ya cobrados
    (`cash_out` nunca se revierte), asi que no hay nada mas que seguir asegurando. Si se pasa,
    se devuelve `EV_per_challenge_usd_cubierto` junto al `EV_per_challenge_usd` normal.
    """
    trades_flat, day_start_idx, counts_por_dia = _preparar_trade_file(trades, pi, trades_per_day, horizon_days, seed)
    n_real_days = len(counts_por_dia)
    reglas = _Reglas.desde_config(config)
    rng = np.random.default_rng(seed)
    asignacion = _bootstrap_dias(rng, n_paths, horizon_days, n_real_days, block_len_days)

    # N corridas independientes, cada una UN challenge, avanzando un dia SIMULADO a la vez
    motor = _Motor(reglas, trades_flat, day_start_idx, counts_por_dia, n_paths, rng)
    for dia in range(horizon_days):
        if motor.est.resolved.all():
            break  # todas las corridas ya terminaron (fallaron o cerraron) -- nada mas que hacer
        motor.procesar_dia(asignacion[:, dia])

    return _metricas_simulate(motor.est, reglas.coste_examen, n_real_days, block_len_days, seed, perdida_real_por_ciclo)


def business_risk(X_i_sample, K_list, capital_negocio, *, coste_examen, n_boot=20_000, seed=7):
    """
    Riesgo de ruina del negocio (PRD 4.4) al comprar K challenges seguidos, financiados por
    `capital_negocio` y re-muestreando con reemplazo los resultados `X_i` (retiros - coste).

    Ruina = en algun momento del plan, antes de comprar uno de los K challenges, el capital
    disponible ya no alcanza para pagar `coste_examen`. El capital antes de la compra k es
    `capital_negocio + X_1 + ... + X_(k-1)`; el resultado del ultimo challenge del plan no se
    usa para pagar uno siguiente, asi que no entra en el chequeo.
    """
    g = np.random.default_rng(seed)
    out = {}
    for K in K_list:
        draws = g.choice(X_i_sample, size=(n_boot, K), replace=True)
        cum = np.cumsum(draws, axis=1)
        capital_antes_de_comprar = capital_negocio + np.concatenate(
            [np.zeros((n_boot, 1)), cum[:, :-1]], axis=1
        )
        ruin = (capital_antes_de_comprar.min(axis=1) < coste_examen - _EPS).mean()
        out[K] = {"p_ruin": float(ruin), "E_final_pnl": float(cum[:, -1].mean())}
    return out


def sample_growth_paths(X_i_sample, capital_negocio, k_challenges, n_sample_paths=8, seed=11):
    """
    business_growth_paths.bootstrap_paths (PRD seccion 4.4/7): trayectorias de
    `capital_negocio + cumsum(X_1, X_2, ...)`, re-muestreando CON reemplazo la muestra de
    resultados de challenge del motor -- son escenarios "que podrian pasar", no lo que
    realmente paso una vez. Ver `simulate_calendar_sequences()` para la contraparte sin
    re-muestreo: reordena los tramos de calendario del `trade_file` en vez de sortear `X_i`.
    """
    g = np.random.default_rng(seed)
    draws = g.choice(X_i_sample, size=(n_sample_paths, k_challenges), replace=True)
    cum = capital_negocio + np.cumsum(draws, axis=1)
    paths = np.concatenate([np.full((n_sample_paths, 1), capital_negocio), cum], axis=1)
    return paths.tolist()  # [n_sample_paths][k_challenges + 1]


def _consecutive_days_walking_(config: dict, trades_flat, day_start_idx, counts_por_dia,
                             ordenes_dias_reales, capital_negocio: float, rng=None):
    """
    Nucleo compartido de "caminar secuencias de dias reales encadenando challenges" -- no se llama
    directo desde fuera del modulo. `ordenes_dias_reales` es una lista de secuencias (todas de la misma
    longitud): cada una es la lista de indices de dia real (0..n_real_days-1) a recorrer, EN ESE ORDEN
    EXACTO -- no tiene que coincidir con el orden cronologico original. Dentro de cada dia, los trades
    siempre mantienen su propio orden cronologico (eso no se reordena nunca, solo el orden en que se
    visitan los dias).

    Las S secuencias se caminan EN PARALELO como S corridas de un mismo `_Motor`: cada una es una
    historia de negocio independiente. Al resolverse un challenge (fail_evaluacion, fail_fondeo,
    cierre_deliberado) se "compra" el siguiente solo para esa secuencia y se sigue desde la SIGUIENTE
    posicion de su orden, no se reinicia. Si una secuencia se acaba con un challenge sin resolver, ese
    ultimo challenge queda fuera de `outcomes` (es el caso `aun_activo`, PRD 4.4) -- por construccion,
    solo puede ser el ULTIMO challenge de la cadena el que quede asi.

    Devuelve una lista con un dict de resultados por secuencia, en el mismo orden que la entrada.
    Usado por `simulate_calendar_sequences()`, con ordenes permutados de las divisiones del
    calendario (incluida la permutacion identidad, que reproduce el orden cronologico real).

    `rng`: generador ya seedeado (`seed_margen_flotante` en `simulate_calendar_sequences()`),
    usado UNICAMENTE si `disparo_drawdown_flotante` esta activo en las reglas -- es la unica
    fuente de azar de esta funcion, que sigue siendo deterministica en todo lo demas. Las S secuencias
    comparten ese generador (un sorteo por corrida y por trade que lo necesite), asi que con el drawdown
    flotante activo el resultado de una secuencia depende del conjunto de secuencias caminadas juntas.
    """
    reglas = _Reglas.desde_config(config)
    coste_examen = reglas.coste_examen
    ordenes = np.asarray(ordenes_dias_reales, dtype=np.int64)       # (S, D)
    S, D = ordenes.shape
    motor = _Motor(reglas, trades_flat, day_start_idx, counts_por_dia, S, rng)

    business_capital = [float(capital_negocio)] * S
    path = [[float(capital_negocio)] for _ in range(S)]
    outcomes = [[] for _ in range(S)]
    detalle_challenges = [[] for _ in range(S)]  # por challenge resuelto: dias en cada fase y si tuvo retiro
    trades_omitidos = [0] * S        # trades no ejecutados por el tope diario de consistencia (todos los challenges)
    payouts_diferidos = [0] * S      # retiros no cobrados el dia que se pidieron por consistencia
    tarifas_pagadas = [0.0] * S
    retiros_netos_acumulados = [0.0] * S
    dias_hasta_recupero_tarifas = [None] * S
    tarifas_al_recuperar = [None] * S
    dia_primer_retiro = [None] * S        # dia de la secuencia (1..D) en que se cobra el primer retiro
    challenge_primer_retiro = [None] * S  # posicion en la cadena (1, 2, 3...) del challenge que lo cobra
    challenge_pendiente_de_compra = np.ones(S, dtype=bool)

    for d in range(D):
        for k in np.flatnonzero(challenge_pendiente_de_compra):
            tarifas_pagadas[k] += coste_examen
        challenge_pendiente_de_compra[:] = False
        motor.procesar_dia(ordenes[:, d])
        e = motor.est

        for k in np.flatnonzero(motor.retiro_hoy):
            retiros_netos_acumulados[k] += float(motor.retiro_neto_hoy[k])
            if dia_primer_retiro[k] is None:
                dia_primer_retiro[k] = d + 1
                challenge_primer_retiro[k] = len(detalle_challenges[k]) + 1  # el challenge en curso
            if dias_hasta_recupero_tarifas[k] is None and retiros_netos_acumulados[k] + _EPS >= tarifas_pagadas[k]:
                dias_hasta_recupero_tarifas[k] = d + 1
                tarifas_al_recuperar[k] = tarifas_pagadas[k]

        resueltas = np.flatnonzero(e.resolved)
        for k in resueltas:
            X_i = float(e.cash_out[k]) - coste_examen
            business_capital[k] += X_i
            path[k].append(business_capital[k])
            outcomes[k].append(Resultado(int(e.outcome[k])).etiqueta)
            detalle_challenges[k].append({
                "outcome": Resultado(int(e.outcome[k])).etiqueta,
                "dias_evaluacion": int(e.dias_evaluacion[k]),
                "dias_fondeo": int(e.dias_fondeo[k]),
                "n_payouts": int(e.n_payouts[k]),
                "tuvo_payout": bool(e.n_payouts[k] > 0),
                "X_i": X_i,
                "n_decisiones_margen_flotante": int(e.n_decisiones_margen_flotante[k]),
                "n_decisiones_limite_diario": int(e.n_decisiones_limite_diario[k]),
            })
            trades_omitidos[k] += int(e.omitidos_eval[k] + e.omitidos_fondeo[k])
            payouts_diferidos[k] += int(e.payouts_diferidos[k])
        if len(resueltas):
            motor.reiniciar(e.resolved.copy())  # se "compra" el siguiente challenge, se sigue desde el dia siguiente
            challenge_pendiente_de_compra[resueltas] = True

    # el ultimo challenge de cada secuencia, si queda sin resolver (aun_activo), no entra a `outcomes` ni a
    # `detalle_challenges` -- solo puede ser el ultimo de la cadena (ver docstring). Sus trades omitidos
    # y retiros diferidos SI cuentan en los totales de la cadena.
    e = motor.est
    resultados = []
    for k in range(S):
        resultados.append({
            "path": path[k], "outcomes": outcomes[k], "n_challenges_completados": len(outcomes[k]),
            "n_real_days_usados": D,
            "trades_omitidos_consistencia": trades_omitidos[k] + int(e.omitidos_eval[k] + e.omitidos_fondeo[k]),
            "payouts_diferidos_consistencia": payouts_diferidos[k] + int(e.payouts_diferidos[k]),
            "tarifas_pagadas_usd": tarifas_pagadas[k],
            "retiros_netos_acumulados_usd": retiros_netos_acumulados[k],
            "recupero_tarifas": dias_hasta_recupero_tarifas[k] is not None,
            "dias_hasta_recupero_tarifas": dias_hasta_recupero_tarifas[k],
            "tarifas_pagadas_al_recuperar_usd": tarifas_al_recuperar[k],
            "dia_primer_retiro": dia_primer_retiro[k],
            "challenge_primer_retiro": challenge_primer_retiro[k],
            "detalle_challenges": detalle_challenges[k]})
    return resultados


_MAX_DIVISIONES = 6  # 6! = 720 secuencias -- limite de seguridad, crece factorial (4! = 24 es el uso previsto)


def _split_into_blocks(n_real_days: int, n_divisiones: int) -> list[tuple[int, int]]:
    """
    Reparte los indices de dia real 0..n_real_days-1 en `n_divisiones` tramos contiguos, lo mas
    iguales posible -- nunca parte un dia (cada dia cae entero en un solo tramo). Si no divide
    exacto, los primeros tramos absorben el dia de mas (eleccion arbitraria, pero deterministica).

    Devuelve una lista de `n_divisiones` pares (inicio, fin) [fin excluido], sin huecos ni solapes,
    cubriendo 0..n_real_days completo.
    """
    if n_divisiones < 1:
        raise ValueError(f"n_divisiones debe ser >= 1: {n_divisiones!r}")
    if n_real_days < n_divisiones:
        raise ValueError(
            f"el trade_file tiene {n_real_days} dias de calendario, no alcanza para "
            f"{n_divisiones} divisiones (minimo 1 dia por division)"
        )
    base, resto = divmod(n_real_days, n_divisiones)
    bloques = []
    inicio = 0
    for i in range(n_divisiones):
        tamano = base + (1 if i < resto else 0)
        bloques.append((inicio, inicio + tamano))
        inicio += tamano
    return bloques


def simulate_calendar_sequences(config: dict, trades: list[dict], capital_negocio: float,
                                 n_divisiones: int = 4, *, perdida_real_por_ciclo: float = None,
                                 seed_margen_flotante: int = 0) -> dict:
    """
    Divide el trade_file en `n_divisiones` tramos de calendario iguales y genera las
    `n_divisiones!` permutaciones posibles de esos tramos -- cada permutacion es una "historia de
    negocio" completa: se camina esa secuencia de dias (via `_consecutive_days_walking_()`,
    todas en paralelo) encadenando challenges de principio a fin, sin volver a empezar cuando uno se resuelve. Con
    `n_divisiones=4` (el uso previsto) son 24 secuencias. Crece factorial -- por eso hay un tope
    de seguridad en `_MAX_DIVISIONES` (6! = 720).

    A diferencia de `simulate()` (bootstrap ALEATORIO, cada corrida es UN solo challenge), aqui
    no hay aleatoriedad: son todas las reordenaciones posibles de la MISMA historia real, cada
    una encadenando varios challenges hasta agotar los dias disponibles -- por eso las metricas
    de aqui se calculan agrupando TODOS los challenges de TODAS las secuencias, no una probabilidad
    por corrida. La secuencia con el orden original (0, 1, ..., n_divisiones-1) se marca aparte
    (`es_orden_real`) porque es la unica que no es hipotetica -- es lo que de verdad paso.

    El ultimo challenge de una secuencia, si queda sin resolver al acabarse los dias disponibles,
    es `aun_activo` (PRD 4.4) -- por construccion solo puede ser el ULTIMO de la cadena (si no
    fuera el ultimo, ya se habria resuelto, porque asi es como aparece un "siguiente"). No entra
    en `detalle_challenges` ni en ninguna metrica de dias promedio o probabilidad por challenge;
    solo se cuenta cuantas de las secuencias terminaron asi (`n_secuencias_aun_activo`) -- no se
    reporta como probabilidad, solo como numero (confirmado por el usuario).

    `perdida_real_por_ciclo`: igual que en `simulate()` -- costo de la cobertura con posicion
    espejo en una cuenta real, activa solo en Fondeo, protegiendo el `coste_examen` solo en su
    primera oportunidad de perderse (se paga una vez al completar el primer ciclo, se recupera
    solo si falla antes de completar ninguno). Si se pasa, `metricas` incluye
    `EV_per_challenge_usd_cubierto` junto al normal.

    `seed_margen_flotante`: UNICA fuente de azar de esta funcion -- solo se consume si
    `disparo_drawdown_flotante` esta activo en las reglas (ver `simulate()`); el resto de la
    funcion sigue siendo deterministico (mismos inputs, mismo resultado, para una misma semilla).
    """
    if n_divisiones > _MAX_DIVISIONES:
        raise ValueError(
            f"n_divisiones={n_divisiones} generaria {n_divisiones}! secuencias -- "
            f"tope de seguridad {_MAX_DIVISIONES} ({_MAX_DIVISIONES}! = {math.factorial(_MAX_DIVISIONES)})"
        )

    trades_flat, day_start_idx, calendar_days = build_day_index(trades)
    n_real_days = len(calendar_days)
    counts_por_dia = day_trade_counts(day_start_idx)
    bloques = _split_into_blocks(n_real_days, n_divisiones)
    rng_margen = np.random.default_rng(seed_margen_flotante)

    orden_real = tuple(range(n_divisiones))
    permutaciones = list(itertools.permutations(range(n_divisiones)))
    ordenes = [[dia for idx in permutacion for dia in range(*bloques[idx])] for permutacion in permutaciones]
    # las n_divisiones! secuencias se caminan EN PARALELO (una corrida del motor por secuencia)
    resultados = _consecutive_days_walking_(
        config, trades_flat, day_start_idx, counts_por_dia, ordenes, capital_negocio, rng=rng_margen
    )
    secuencias = []
    for permutacion, resultado in zip(permutaciones, resultados):
        dias_resueltos = sum(c["dias_evaluacion"] + c["dias_fondeo"] for c in resultado["detalle_challenges"])
        secuencias.append({
            "orden_divisiones": list(permutacion),
            "es_orden_real": permutacion == orden_real,
            # dias que quedaron "sueltos" al final: el ultimo challenge nunca alcanzo a resolverse
            "aun_activo": (resultado["n_real_days_usados"] - dias_resueltos) > 0,
            **resultado,
        })

    # ------------------------------------------------------------------ metricas agregadas
    todos = [c for sec in secuencias for c in sec["detalle_challenges"]]
    n_total = len(todos)
    pasaron_eval = [c for c in todos if c["outcome"] in ("fail_fondeo", "cierre_deliberado")]
    fallaron_eval = [c for c in todos if c["outcome"] == "fail_evaluacion"]
    fallaron_fondeo = [c for c in todos if c["outcome"] == "fail_fondeo"]
    cerraron = [c for c in todos if c["outcome"] == "cierre_deliberado"]

    def _media(lista, campo):
        return (sum(c[campo] for c in lista) / len(lista)) if lista else None

    # cobertura opcional con posicion espejo en real (ver docstring de simulate()): protege el
    # coste_examen solo en su primera oportunidad de perderse -- se paga UNA vez (al completar el
    # primer ciclo) y se recupera solo si falla ANTES de completar ninguno.
    if perdida_real_por_ciclo is not None:
        coste_examen = config["coste_examen"]
        cubiertos = [
            c["X_i"]
            + (coste_examen if (c["outcome"] == "fail_fondeo" and c["n_payouts"] == 0) else 0.0)
            - (perdida_real_por_ciclo if c["n_payouts"] >= 1 else 0.0)
            for c in todos
        ]
        ev_cubierto = (sum(cubiertos) / len(cubiertos)) if cubiertos else None
    else:
        ev_cubierto = None

    # dia de la secuencia en que se cobra el primer retiro (no el dia en que se resuelve ese challenge),
    # incluido un retiro cobrado en el ultimo challenge aun sin resolver
    con_retiro = [s for s in secuencias if s["dia_primer_retiro"] is not None]
    dias_primer_retiro = [s["dia_primer_retiro"] for s in con_retiro]
    numero_primer_retiro = [s["challenge_primer_retiro"] for s in con_retiro]

    secuencias_con_recupero = [s for s in secuencias if s["recupero_tarifas"]]
    dias_hasta_recupero = [s["dias_hasta_recupero_tarifas"] for s in secuencias_con_recupero]
    tarifas_al_recuperar = [s["tarifas_pagadas_al_recuperar_usd"] for s in secuencias_con_recupero]

    metricas = {
        "n_secuencias": len(secuencias),
        "n_challenges_total": n_total,
        "p_fail_evaluacion": (len(fallaron_eval) / n_total) if n_total else None,
        "p_fail_fondeo": (len(fallaron_fondeo) / n_total) if n_total else None,
        "p_cierre_deliberado": (len(cerraron) / n_total) if n_total else None,
        "EV_per_challenge_usd": _media(todos, "X_i"),
        "EV_per_challenge_usd_cubierto": ev_cubierto,
        "avg_n_payouts": _media(todos, "n_payouts"),
        "avg_decisiones_margen_flotante": _media(todos, "n_decisiones_margen_flotante"),
        "avg_decisiones_limite_diario": _media(todos, "n_decisiones_limite_diario"),
        "dias_promedio_evaluacion_si_pasa": _media(pasaron_eval, "dias_evaluacion"),
        "dias_promedio_evaluacion_si_falla": _media(fallaron_eval, "dias_evaluacion"),
        "dias_promedio_fondeo_si_falla": _media(fallaron_fondeo, "dias_fondeo"),
        "dias_promedio_fondeo_si_cierra": _media(cerraron, "dias_fondeo"),
        "dias_promedio_hasta_primer_retiro": (sum(dias_primer_retiro) / len(dias_primer_retiro)) if dias_primer_retiro else None,
        "numero_challenge_promedio_primer_retiro": (sum(numero_primer_retiro) / len(numero_primer_retiro)) if numero_primer_retiro else None,
        "p_secuencias_sin_retiro": (len(secuencias) - len(dias_primer_retiro)) / len(secuencias),
        "fraccion_reordenamientos_recupera_tarifas": len(secuencias_con_recupero) / len(secuencias),
        "dias_promedio_hasta_recupero_tarifas": (sum(dias_hasta_recupero) / len(dias_hasta_recupero)) if dias_hasta_recupero else None,
        "dias_medianos_hasta_recupero_tarifas": float(np.median(dias_hasta_recupero)) if dias_hasta_recupero else None,
        "tarifas_promedio_pagadas_al_recupero_usd": (sum(tarifas_al_recuperar) / len(tarifas_al_recuperar)) if tarifas_al_recuperar else None,
        "n_secuencias_aun_activo": sum(1 for sec in secuencias if sec["aun_activo"]),
    }

    return {"secuencias": secuencias, "metricas": metricas}


if __name__ == "__main__":
    # --- config LucidFlex $25K (PRD seccion 8.1), brackets derivados (PRD seccion 3.2) ---
    config = dict(
        A0=25_000.0,
        target_evaluacion=1_250.0, drawdown_evaluacion=1_000.0,
        importe_ganancia_eval=625.0, importe_perdida_eval=1_000.0,   # 1250/2 dias_objetivo ; drawdown_evaluacion
        drawdown_fondeo=1_000.0,
        drawdown_congelamiento_en=26_100.0, drawdown_congelamiento_valor=25_100.0,
        pausa_diaria_dll=600.0,
        ciclos_para_graduar=5,
        target_ciclo=2_000.0, colchon_ciclo=0.0,
        tope_maximo_retiro_fijo=1_000.0, tope_maximo_retiro_pct_ganancia=0.50,
        pct_reparticion_ganancias=0.90,
        dias_minimos_ciclo=5, dias_minimos_ciclo_tipo="rentables",
        importe_ganancia_ciclo=400.0, importe_perdida_ciclo=600.0,   # 2000/5 ; pausa_diaria_dll
        coste_examen=50.0,
    )

    resultados = {}
    for pi in (0.55, 0.62):
        res = simulate(config, pi=pi, trades_per_day=3, seed=1000 + int(pi * 100), n_paths=50_000)
        sample = res.pop("_X_i_sample")
        res["business_risk"] = business_risk(sample, [1, 3, 5, 10, 20, 40], capital_negocio=750.0,
                                             coste_examen=config["coste_examen"])
        resultados[f"pi_{pi}"] = res

    print(json.dumps(resultados, indent=2))