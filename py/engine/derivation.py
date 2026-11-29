"""
Challenge_Engine — validacion y combinacion de la config (PRD secciones 3.1 y 3.2).

La config que consume el motor se arma con dos entidades que se guardan por separado
(persistence.py) y se combinan al correr:

  * reglas de la firma: lo que define la firma/cuenta (A0, targets, drawdowns, retiros,
    consistencia...). Valen para cualquier sistema.
  * sistema: lo que define el trader -- el tamano de cada trade en USD (importes por trade) y
    cuantos ciclos decide operar antes de cerrar (`ciclos_para_graduar`, una politica del negocio,
    no una regla de la firma).

Lo unico que se deriva es `target_ciclo`, a partir de las reglas; no se persiste, se calcula al
cargar para que nunca quede desactualizado.
"""

REGLAS_REQUERIDAS = [
    "A0", "target_evaluacion", "drawdown_evaluacion", "coste_examen",
    "drawdown_fondeo", "colchon_ciclo", "tope_maximo_retiro_fijo",
    "pct_reparticion_ganancias",
]

# campos que existieron antes: renombrados, o eliminados por no tener efecto en el motor
CAMPOS_OBSOLETOS = {
    "dias_minimos_operativa": "ahora se llama dias_minimos_ciclo",
    "dias_minimos_tipo": "ahora se llama dias_minimos_ciclo_tipo",
    "dias_maximos_operativa": "eliminado: el motor no lo aplica",
    "dias_minimos_evaluacion": "eliminado: el motor no lo aplica",
    "dias_maximos_evaluacion": "eliminado: el motor no lo aplica",
}

IMPORTES_SISTEMA = [
    "importe_ganancia_eval", "importe_perdida_eval",
    "importe_ganancia_ciclo", "importe_perdida_ciclo",
]

CAMPOS_SISTEMA = IMPORTES_SISTEMA + ["ciclos_para_graduar"]


def validar_reglas(raw: dict) -> dict:
    """
    raw: reglas de la firma tal como las llena el usuario (PRD 3.1). Campos opcionales (vacio/0
    si no aplican): drawdown_congelamiento_en / _valor, pausa_diaria_dll (Fondeo),
    pausa_diaria_dll_evaluacion (mecanica separada, ver PRD 3.1), consistencia_pct_evaluacion /
    consistencia_pct_fondeo (umbral 0-1 de la regla de consistencia por fase; vacio = no aplica),
    tope_maximo_retiro_pct_ganancia.

    disparo_drawdown_flotante (bool, opcional, default False): el riesgo de la firma vigila el
    equity flotante durante el trade, no solo el balance ya cerrado (confirmado para Lucid) --
    cubre dos mecanicas con el mismo campo: el drawdown de la cuenta (un trade ganador cuyo margen
    disponible ya era menor que lo que arriesgaba se resortea) y pausa_diaria_dll / _evaluacion
    (un trade perdedor cuya perdida completa pasaria el limite diario se capa al margen diario
    restante). El trade_file solo trae el resultado final de cada trade, no la ruta de precio
    intermedia -- ver challenge_engine_sim.simulate().

    Dias minimos del ciclo de Fondeo (opcionales, se validan juntos):
      dias_minimos_ciclo vacio/0 -> sin minimo; entonces dias_minimos_ciclo_tipo y
        ganancia_minima_dia_rentable deben quedar vacios.
      dias_minimos_ciclo > 0     -> hay que elegir dias_minimos_ciclo_tipo ("rentables" |
        "cualquiera"), sin valor por defecto: cambia el resultado y no se decide por omision.
      ganancia_minima_dia_rentable (opcional, USD) solo aplica con tipo "rentables".

    Devuelve las reglas normalizadas, listas para persistir (sin campos del sistema ni derivados).
    """
    faltantes = [f for f in REGLAS_REQUERIDAS if raw.get(f) in (None, "")]
    if faltantes:
        raise ValueError(f"faltan campos obligatorios de las reglas: {', '.join(faltantes)}")

    obsoletos = [f"{c} ({motivo})" for c, motivo in CAMPOS_OBSOLETOS.items() if c in raw]
    if obsoletos:
        raise ValueError("estas reglas usan campos obsoletos, guardalas como version nueva desde el "
                         "formulario: " + "; ".join(obsoletos))

    del_sistema = [c for c in CAMPOS_SISTEMA if c in raw]
    if del_sistema:
        raise ValueError(f"estos campos pertenecen al sistema, no a las reglas de la firma: {', '.join(del_sistema)}")

    tipo_drawdown = raw.get("tipo_drawdown") or "eod_trailing"
    if tipo_drawdown not in ("estatico", "eod_trailing"):
        raise ValueError(f"tipo_drawdown invalido: {tipo_drawdown!r} (debe ser 'estatico' o 'eod_trailing')")

    reglas = {k: v for k, v in raw.items() if k != "target_ciclo"}
    reglas["tipo_drawdown"] = tipo_drawdown

    dias = raw.get("dias_minimos_ciclo") or 0
    tipo = raw.get("dias_minimos_ciclo_tipo") or None
    ganancia_min = raw.get("ganancia_minima_dia_rentable") or None
    if not isinstance(dias, (int, float)) or dias < 0:
        raise ValueError(f"dias_minimos_ciclo debe ser un numero >= 0 (vacio = sin minimo): {dias!r}")
    if ganancia_min is not None and (not isinstance(ganancia_min, (int, float)) or ganancia_min < 0):
        raise ValueError(f"ganancia_minima_dia_rentable debe ser un monto positivo en USD: {ganancia_min!r}")
    if dias == 0:
        if tipo is not None:
            raise ValueError("dias_minimos_ciclo_tipo no aplica sin dias_minimos_ciclo: deja el tipo vacio o define los dias")
        if ganancia_min is not None:
            raise ValueError("ganancia_minima_dia_rentable no aplica sin dias_minimos_ciclo: deja el campo vacio o define los dias")
    else:
        if tipo not in ("rentables", "cualquiera"):
            raise ValueError("con dias_minimos_ciclo hay que elegir dias_minimos_ciclo_tipo: 'rentables' o 'cualquiera'")
        if ganancia_min is not None and tipo != "rentables":
            raise ValueError("ganancia_minima_dia_rentable solo aplica con dias_minimos_ciclo_tipo = 'rentables'")
    reglas["dias_minimos_ciclo"] = dias
    reglas["dias_minimos_ciclo_tipo"] = tipo
    reglas["ganancia_minima_dia_rentable"] = ganancia_min
    reglas["pausa_diaria_dll"] = raw.get("pausa_diaria_dll") or None
    reglas["pausa_diaria_dll_evaluacion"] = raw.get("pausa_diaria_dll_evaluacion") or None
    reglas["disparo_drawdown_flotante"] = bool(raw.get("disparo_drawdown_flotante") or False)
    for campo in ("consistencia_pct_evaluacion", "consistencia_pct_fondeo"):
        umbral = raw.get(campo) or None
        if umbral is not None and not (0 < umbral <= 1):
            raise ValueError(f"{campo} debe estar entre 0 (exclusivo) y 1, o vacio si no aplica: {umbral!r}")
        reglas[campo] = umbral
    return reglas


def derivar_reglas(reglas: dict) -> dict:
    """Lo que se calcula a partir de las reglas: target_ciclo (PRD 3.1) = colchon + ganancia minima
    para que el retiro llegue al tope."""
    tope_fijo = reglas["tope_maximo_retiro_fijo"]
    tope_pct = reglas.get("tope_maximo_retiro_pct_ganancia") or None
    colchon_ciclo = reglas["colchon_ciclo"]
    target_ciclo = colchon_ciclo + (max(tope_fijo, tope_fijo / tope_pct) if tope_pct else tope_fijo)
    return {"target_ciclo": target_ciclo}


def validar_sistema(raw: dict) -> dict:
    """
    raw: los 4 importes por trade en USD (obligatorios y positivos: lo que gana / pierde un trade
    del sistema en Evaluacion y en Fondeo) y `ciclos_para_graduar` (opcional: el negocio cierra la
    cuenta al completar el ciclo N-1; vacio = no aplica cierre deliberado).
    """
    faltantes = [f for f in IMPORTES_SISTEMA if raw.get(f) in (None, "")]
    if faltantes:
        raise ValueError(f"faltan campos obligatorios del sistema: {', '.join(faltantes)}")
    for f in IMPORTES_SISTEMA:
        if not isinstance(raw[f], (int, float)) or raw[f] <= 0:
            raise ValueError(f"{f} debe ser un monto positivo en USD: {raw[f]!r}")
    otros = [k for k in raw if k not in CAMPOS_SISTEMA]
    if otros:
        raise ValueError(f"estos campos no pertenecen al sistema: {', '.join(otros)}")
    sistema = {f: raw[f] for f in IMPORTES_SISTEMA}
    sistema["ciclos_para_graduar"] = raw.get("ciclos_para_graduar") or None
    return sistema


def combinar(reglas: dict, sistema: dict) -> tuple[dict, list[str]]:
    """
    Arma la config plana que consume el motor (reglas + derivado + sistema) y los avisos de la
    combinacion. Los avisos NO bloquean la corrida: senalan combinaciones raras que pueden ser
    intencionales pero que suelen indicar un desajuste entre el sistema y las reglas.
    """
    reglas = validar_reglas(reglas)      # tambien al cargar: detecta reglas guardadas con campos obsoletos
    sistema = validar_sistema(sistema)
    config = {**reglas, **derivar_reglas(reglas), **sistema}
    avisos = []
    if sistema["importe_perdida_eval"] >= reglas["drawdown_evaluacion"]:
        avisos.append("importe_perdida_eval >= drawdown_evaluacion: una sola perdida falla la Evaluacion.")
    if sistema["importe_ganancia_eval"] >= reglas["target_evaluacion"]:
        avisos.append("importe_ganancia_eval >= target_evaluacion: un solo trade ganador pasa la Evaluacion.")
    if sistema["importe_perdida_ciclo"] >= reglas["drawdown_fondeo"]:
        avisos.append("importe_perdida_ciclo >= drawdown_fondeo: una sola perdida falla Fondeo desde la cuenta nueva.")
    if sistema["importe_ganancia_ciclo"] >= config["target_ciclo"]:
        avisos.append("importe_ganancia_ciclo >= target_ciclo: un solo trade ganador completa el target del ciclo.")
    return config, avisos
