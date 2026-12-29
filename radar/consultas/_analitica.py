"""La Analítica: cada bloque de la pestaña y `analitica()`, que los junta."""

from __future__ import annotations

import sqlite3
from dataclasses import replace
from datetime import date, timedelta

from .. import db, paises
from ..model import ESTADO_ADJUDICADA, ESTADO_ANULADA, ESTADO_PREVIO, ESTADO_RESUELTA
from ._comun import (nombre_de_empresa, _codigos_cpv, _condicion_viva, _divisiones_cpv, _entrada_expedientes,
                     _firma_de_la_base, _GRUPO, _mediana, _mediana_redondeada, _MEMO,
                     _MEMO_MAXIMO, _nombre_procedimiento, _par_de_baja, _RAW_SI_LOTES,
                     Ambito, CPV_DEL_PRODUCTO, DIVISIONES_CPV, ESTADOS_CERRADOS,
                     empresas_en, normalizar_empresa)
from ._bandeja import _tarjetas, fase_de, FASES_CARTERA
from ._empresas import _ranking_empresas
from ._vencimientos import _filas_vencimientos_por_mes, vencimientos_por_mes
from ._quien_repite import bloque_incumbentes


# --- Analítica -------------------------------------------------------------
#
# Los bloques de la pestaña «Analítica». No responden a «qué hay hoy» —eso es la
# bandeja— sino a las preguntas de patrón: cuándo publica este mercado, a cuánto cierra,
# cuánto tarda en decidirse. Salen del histórico.
#
# Tres decisiones gobiernan todo lo que hay aquí abajo, y las tres se pagaron midiendo:
#
# 1. **La entrada por `matches` se escribe, no se confía al planificador.** Con un filtro
#    de fecha en el WHERE, SQLite prefiere `idx_lic_pub` y recorre las 673.755 filas: 40
#    ms frente a 5 ms, y 486 frente a 335 en frío. Por eso todos los bloques arrancan en
#    `_entrada_expedientes()` y el filtro de perfil va DENTRO del subquery de `matches`,
#    donde usa `idx_match_perfil` (5 ms -> 1 ms).
# 2. **Ninguna cifra de dinero total.** `clave_grupo` no deduplica entre fuentes: medido,
#    en la base española 126 expedientes (4,6%) estaban repetidos entre la fuente nacional y
#    TED y arrastraban 1.038 M€, un 9,7% de la suma. Y los cinco mayores importes son el 52,4% del total. Cualquier
#    «importe del mercado» sería un número inventado con cara de dato, así que aquí solo
#    hay medianas, tramos y recuentos.
# 3. **Los tramos y las medianas se calculan en Python** sobre la lista de valores que
#    devuelve UNA consulta, no con una consulta por tramo. Es la misma lección que
#    las ventanas de Vencimientos (una pasada en vez de cuatro), y entrando por `matches` la
#    lista son unos miles de filas: la parte caliente es el disco, no el bucle.


# Por debajo de estos mínimos un bloque NO se pinta: en su lugar la pestaña dice qué
# hacer para tener datos. Una mediana de doce casos presentada como una mediana es peor
# que un hueco, y esa es la doctrina del proyecto (ver `vencimientos`).
MINIMO_MESES_CALENDARIO = 12
MINIMO_COMPARABLES_BAJA = 50
MINIMO_EXPEDIENTES_CICLO = 50

# Tramos de importe del expediente, en euros. Los cortes no son redondos por gusto:
# sobre la base real el 54% de los expedientes cae entre 25.000 y 500.000, que es el
# tamaño de operación que este producto pelea de verdad.
TRAMOS_IMPORTE = (25_000, 100_000, 500_000, 1_000_000)

# Tramos de baja de adjudicación (%) y de días de publicación a adjudicación.
TRAMOS_BAJA = (5, 15, 30, 50)
TRAMOS_CICLO = (30, 60, 90, 180)

# Una baja por encima de esto no es una baja: son escalas distintas comparadas entre sí
# —un lote contra el total del acuerdo marco, una anualidad contra tres años—. Medido:
# 262 de 1.739 expedientes con los dos importes caen aquí, y su mediana es del 78%.
BAJA_MAXIMA_CREIBLE = 50.0

# Fronteras de puntuación. La moda de la base es 3,5 con el 41% de las coincidencias, así
# que 5,0 es la única frontera que separa algo: por encima quedan 77 expedientes, que es
# una lista corta que alguien se puede leer.
PUNTUACION_LISTA_CORTA = 5.0
PUNTUACION_INTERMEDIA = 4.0

MESES_RENOVACION = 6

# Por encima de esto no es un contrato, es un continente: sistemas dinámicos de
# adquisición y acuerdos marco de los que solo se gana un lote suelto. Medido sobre la
# base real: el mayor de los expedientes vivos son 2.646 M€ de un sistema dinámico de
# Racionalización y Centralización, el 86% de todo el dinero abierto de Madrid. Con él
# dentro del gráfico, diecisiete comunidades pintan una barra de un píxel y el reparto
# territorial deja de decir nada. Se dejan fuera de las barras y se enseñan con nombre
# —y con el total de su comunidad—, que es lo mismo que hace el bloque de importes con
# los cinco mayores: el outlier se ve, no se esconde.
IMPORTE_MAXIMO_COMPARABLE = 50_000_000

# Con menos adjudicaciones con importe que esto no se da la mediana de un país: con dos es
# la media de dos contratos y no dice cómo se compra allí.
MINIMO_MEDIANA_PAIS = 5

# Días entre la publicación y el cierre del plazo. Los cortes salen de la propia base:
# la mediana son 20 días y la mitad de los expedientes caen entre 15 y 31, así que un
# corte en 10 y otro en 20 son los que separan «no me da tiempo» de «me da».
TRAMOS_PLAZO = (10, 20, 30, 45)
MINIMO_EXPEDIENTES_PLAZO = 50

# Un plazo de más de un año no es un plazo de presentación: son anuncios previos con la
# fecha del contrato futuro, o erratas de la fuente. Medido: 11 de 1.876.
PLAZO_MAXIMO_CREIBLE = 400

# Cuántas filas se pintan en los dos bloques de nombres propios. Ocho órganos caben en
# una tarjeta sin que haya que hacer scroll dentro de ella.
TOP_ORGANOS = 8
TOP_PROCEDIMIENTOS = 7
TOP_ADJUDICATARIOS = 10


def _rango(desde: str | None, hasta: str | None) -> tuple[str, list]:
    """El HAVING que acota por el mes de PRIMERA publicación del expediente.

    Va en HAVING y no en WHERE porque el mes del expediente es un agregado: un
    expediente «sale» cuando aparece su primer anuncio, no cuando se publica su
    adjudicación. Y de paso fija la semántica del filtro temporal de la pestaña:
    «expedientes que aparecieron por primera vez dentro del rango».

    Acepta también días, 'AAAA-MM-DD', para la comparación con el año anterior: «lo que
    va de año» tiene que medirse contra la misma ventana de días, no contra el año entero.
    """
    trozos, params = [], []
    for valor, operador in ((desde, ">="), (hasta, "<=")):
        if valor:
            trozos.append(f"{'dia' if len(valor) == 10 else 'mes'} {operador} ?")
            params.append(valor)
    return (" HAVING " + " AND ".join(trozos)) if trozos else "", params


def _expedientes(ambito: "Ambito | None", desde: str | None, hasta: str | None,
                 columnas: str = "") -> tuple[str, list]:
    """Un expediente por fila, con su mes, su importe y su puntuación.

    El importe del expediente es el MAYOR de sus anuncios, no el del anuncio más reciente
    que muestra la bandeja. Comparadas las dos opciones sobre los 483 expedientes con más
    de un anuncio, el último anuncio falla en la dirección peligrosa: en un acuerdo marco
    de ocho lotes que va de 195.000 € a 61,2 M€ dejaría pintados 195.000 y el comercial
    no lo abre. El MAX falla en la dirección segura —enseña el total cuando el hueco real
    es un lote— y entonces sí lo abre. El coste de esa decisión es que el euro de este
    bloque no coincide con el de la tarjeta, y por eso la métrica se etiqueta «el mayor
    importe publicado del expediente». Por lo mismo, el desglose de un tramo (ver
    `radar/desglose.py`) pone ese importe al lado de cada tarjeta: sin él, una tarjeta de
    195.000 € dentro del tramo «más de un millón» parecería un error.
    """
    entrada, params = _entrada_expedientes(ambito)
    having, p_rango = _rango(desde, hasta)
    extra = f", {columnas}" if columnas else ""
    sql = (
        f"SELECT {_GRUPO} AS g,"
        " MIN(substr(l.fecha_publicacion, 1, 7)) AS mes,"
        " MIN(substr(l.fecha_publicacion, 1, 10)) AS dia,"
        " MAX(COALESCE(l.importe_adjudicacion, l.importe_referencia)) AS imp,"
        " MAX(mm.punt) AS punt"
        f"{extra}"
        f"{entrada} GROUP BY g{having}"
    )
    return sql, params + p_rango


def _solo_en_rango(ambito: "Ambito | None", desde: str | None,
                   hasta: str | None) -> tuple[str, list]:
    """Acota una consulta por FILAS a los expedientes que están en el rango temporal.

    Los bloques que necesitan dos columnas del mismo anuncio (la baja) o una tabla
    distinta (el ciclo) no pueden agrupar por expediente y filtrar por el `MIN` a la vez,
    así que preguntan por los grupos que sí están dentro. Cuando no hay rango no se añade
    nada: el filtro más barato es el que no se escribe.
    """
    if not desde and not hasta:
        return "", []
    base, params = _expedientes(ambito, desde, hasta)
    return f" AND {_GRUPO} IN (SELECT g FROM ({base}))", params


def _percentil(valores: list, p: int) -> float | None:
    """El percentil `p` de una lista ya ordenada, por el método más simple que hay.

    Sin interpolación a propósito: con dos mil valores la diferencia es de céntimos y un
    percentil interpolado invita a leer precisión que el dato no tiene.
    """
    if not valores:
        return None
    i = min(len(valores) - 1, max(0, int(round(p / 100 * (len(valores) - 1)))))
    return float(valores[i])


def _tramos(valores: list, cortes: tuple) -> list[dict]:
    """Reparte una lista ordenada en tramos. Es una PARTICIÓN: ni pierde ni duplica.

    En un solo recorrido y no con una consulta por tramo, que es la lección de las
    ventanas de Vencimientos (19,2 s -> 0,04 s con cuatro consultas en una).
    """
    salida = [{"desde": 0 if i == 0 else cortes[i - 1],
               "hasta": corte, "expedientes": 0}
              for i, corte in enumerate(cortes)]
    salida.append({"desde": cortes[-1], "hasta": None, "expedientes": 0})
    for v in valores:
        salida[_tramo_de(v, cortes)]["expedientes"] += 1
    return salida


def _tramo_de(v, cortes: tuple) -> int:
    """En qué tramo de `_tramos` cae `v`: el primero cuyo límite superior lo supera, o el
    último, que no tiene límite. Es la regla que comparten la columna y su desglose
    (`radar/desglose.py`): si cada uno repartiera a su manera, pulsar una columna de 12
    podría enseñar 11."""
    for i, corte in enumerate(cortes):
        if v < corte:
            return i
    return len(cortes)


def _corte_de_datos(con) -> str | None:
    """Hasta qué día llegan los datos: la publicación más reciente de TODA la base.

    De toda la base y no de lo que casa con los perfiles, que es lo que hacía antes: el 7
    de noviembre, con la base al día, el calendario decía «oct en curso, datos hasta el 14
    oct», porque lo último que había casado era del 14. Eso no es cuánto mes falta por
    descargar sino cuánto hace que no sale nada de lo tuyo, y dos meses que mezclan las
    dos cosas no se pueden comparar. Lo descargado llega hasta donde llega para todos los
    ámbitos a la vez.

    Lo que viene con fecha de más allá de mañana se ignora: sería una errata de la fuente,
    y una sola bastaría para dar por «en curso» un mes que no ha empezado. Entra por el
    índice de `fecha_publicacion`, así que no cuesta nada.
    """
    return con.execute(
        "SELECT MAX(fecha_publicacion) FROM licitaciones"
        " WHERE fecha_publicacion <= date('now', '+1 day')").fetchone()[0]


# Con menos de esta parte de un mes normal, un mes no cuenta como cargado.
PARTE_DE_UN_MES_NORMAL = 0.25


def _cobertura_desde(con) -> str | None:
    """El primer mes ('AAAA-MM') cargado de verdad: el primero que llega a una parte
    razonable de lo que trae un mes normal.

    La primera publicación a secas no sirve. La carga inicial empieza en enero de 2025,
    pero trae sueltos los anuncios viejos de contratos que siguen vivos: 1.247 de diciembre
    de 2024 y 74 de julio, contra unos 24.000 de cualquier mes de después. Con ellos 2024
    parecía un año con datos, y comparar con él decía que antes no se publicaba nada.

    De toda la base y no del ámbito, por lo mismo que `_corte_de_datos`: lo cargado empieza
    donde empieza para todos, y en un perfil pequeño un mes sin nada es un dato.
    """
    meses = con.execute(
        "SELECT substr(fecha_publicacion, 1, 7) AS mes, COUNT(*) AS n FROM licitaciones"
        " WHERE fecha_publicacion >= ? AND fecha_publicacion <= date('now', '+1 day')"
        " GROUP BY 1 ORDER BY 1", (f"{CUOTA_DESDE}-01",)).fetchall()
    if not meses:
        return None
    normal = _mediana(sorted(f["n"] for f in meses))
    return next(f["mes"] for f in meses if f["n"] >= PARTE_DE_UN_MES_NORMAL * normal)


def _filas_calendario(con, ambito, desde, hasta) -> list:
    """Cada expediente con el mes de su primera publicación: lo que cuenta el calendario y
    lo que enseña el desglose de una de sus columnas."""
    base, params = _expedientes(ambito, desde, hasta)
    return con.execute(
        f"SELECT g, mes FROM ({base}) WHERE mes IS NOT NULL", params).fetchall()


def _bloque_calendario(con, ambito, desde, hasta) -> dict:
    """En qué meses sale el trabajo. El bloque más sólido de la pestaña.

    Medido sobre la base real: diciembre publica 2,4 veces más que agosto (97,5 contra 41
    expedientes de media). Eso es lo que decide cuándo hay que estar preparado, y sale
    del mes de PRIMERA publicación del expediente, no del último anuncio.

    El corte de cobertura sale de `_corte_de_datos` y NO de `date('now')`: si el usuario no
    ingesta durante una semana, el número de días con datos baja solo y la pestaña lo
    confiesa sin que nadie tenga que programarlo.
    """
    cuenta: dict = {}
    for f in _filas_calendario(con, ambito, desde, hasta):
        cuenta[f["mes"]] = cuenta.get(f["mes"], 0) + 1
    meses = [{"mes": m, "expedientes": n} for m, n in sorted(cuenta.items())]
    corte = _corte_de_datos(con)

    por_anio: dict = {}
    for m in meses:
        por_anio.setdefault(m["mes"][:4], {})[m["mes"][5:7]] = m["expedientes"]

    # Un año cuenta para la media solo si están sus doce meses Y no es el año en curso:
    # promediar un diciembre a medias hundiría justo el mes más fuerte.
    anio_en_curso = corte[:4] if corte else None
    completos = sorted(a for a, ms in por_anio.items()
                       if len(ms) == 12 and a != anio_en_curso)
    media = [
        {"mes": f"{i:02d}",
         "media": round(sum(por_anio[a].get(f"{i:02d}", 0) for a in completos)
                        / len(completos), 1)}
        for i in range(1, 13)
    ] if completos else []

    dias_del_mes = dias_con_datos = None
    if corte:
        anio, mes = int(corte[:4]), int(corte[5:7])
        primero = date(anio, mes, 1)
        siguiente = date(anio + 1, 1, 1) if mes == 12 else date(anio, mes + 1, 1)
        dias_del_mes = (siguiente - primero).days
        dias_con_datos = int(corte[8:10])

    return {
        "meses": meses,
        "media_por_mes": media,
        "anios_completos": completos,
        "anio_en_curso": anio_en_curso,
        "mes_en_curso": corte[:7] if corte else None,
        "corte": corte,
        "dias_con_datos": dias_con_datos,
        "dias_del_mes": dias_del_mes,
        "suficiente": len(meses) >= MINIMO_MESES_CALENDARIO,
        "minimo_meses": MINIMO_MESES_CALENDARIO,
    }


def _filas_importes(con, ambito, desde, hasta) -> list:
    """Cada expediente con importe y su mayor importe publicado, de menor a mayor."""
    base, params = _expedientes(ambito, desde, hasta)
    return con.execute(
        f"SELECT g, imp FROM ({base}) WHERE imp IS NOT NULL ORDER BY imp", params).fetchall()


def _bloque_importes(con, ambito, desde, hasta) -> dict:
    """De qué tamaño son estas operaciones de verdad.

    Mediana y tramos, nunca media ni suma: la media son 4.052.863 € contra una mediana de
    169.288 —veinticuatro veces— porque cinco contratos son el 52,4% del total. Y de esos
    cinco, tres son el mismo acuerdo marco repetido en dos fuentes, que es por lo que
    tampoco hay ninguna cifra de dinero agregada en toda la pestaña.

    Los cinco mayores se devuelven CON NOMBRE. Una nota que diga «cuidado, hay outliers»
    no sirve de nada; una lista donde se ve que el 3.º, el 4.º y el 5.º son el mismo
    contrato enseña a desconfiar de las sumas para siempre.
    """
    base, params = _expedientes(ambito, desde, hasta)
    valores = [f["imp"] for f in _filas_importes(con, ambito, desde, hasta)]
    total = con.execute(f"SELECT COUNT(*) FROM ({base})", params).fetchone()[0]

    # Los cinco mayores, a nivel de anuncio y quedándose el primero de cada expediente:
    # así el que se enseña es exactamente el anuncio del que sale el importe del bloque.
    # El LIMIT holgado es el colchón para los expedientes con varios anuncios.
    entrada, p_entrada = _entrada_expedientes(ambito)
    filtro, p_rango = _solo_en_rango(ambito, desde, hasta)
    vistos, mayores = set(), []
    for f in con.execute(
        f"SELECT {_GRUPO} AS g, l.id, l.organo, l.objeto, l.fuente,"
        " COALESCE(l.importe_adjudicacion, l.importe_referencia) AS imp"
        f"{entrada}{filtro}"
        " AND COALESCE(l.importe_adjudicacion, l.importe_referencia) IS NOT NULL"
        " ORDER BY imp DESC, l.id LIMIT 60", p_entrada + p_rango
    ):
        if f["g"] in vistos:
            continue
        vistos.add(f["g"])
        mayores.append({k: f[k] for k in ("id", "organo", "objeto", "fuente", "imp")})
        if len(mayores) == 5:
            break

    return {
        "expedientes": total,
        "con_importe": len(valores),
        "sin_importe": total - len(valores),
        "mediana": _mediana(valores),
        "p25": _percentil(valores, 25),
        "p75": _percentil(valores, 75),
        "tramos": _tramos(valores, TRAMOS_IMPORTE),
        "mayores": mayores,
    }


def _bloque_baja(con, ambito, desde, hasta) -> dict:
    """Cuánto por debajo del presupuesto se están cerrando estos contratos.

    Se compara contra el valor estimado (`valor_estimado`), que en Alemania es la única
    cifra que se publica antes de adjudicar: no hay un presupuesto base aparte. Si alguna
    fuente trajera uno (`importe_sin_iva`), manda él. El valor estimado puede incluir
    prórrogas, así que la baja sale algo más alta que contra un presupuesto base; la
    pantalla dice contra qué se compara. Los dos importes son netos.

    Los dos importes salen SIEMPRE del mismo anuncio. Cruzar el presupuesto de uno con la
    adjudicación de otro es la fábrica de bajas del 90%.

    Y casi la mitad de la muestra no sirve, así que se dice: 346 expedientes repiten el
    presupuesto como precio de adjudicación —la fuente no publicó la cifra— y 262 comparan
    escalas distintas (un lote contra el total, una anualidad contra tres años). Los de
    varios lotes sin el detalle de cada uno se apartan antes (ver `_par_de_baja`).
    """
    filas, por_lotes = _filas_baja_y_descartes(con, ambito, desde, hasta)
    bajas, repetido, escalas, sobrecoste = _clasificar_bajas(
        (f["pres"], f["adj"]) for f in filas)

    def pct(v):
        # Un decimal: la baja se lee «un 14%», no «un 13,884186928780824%».
        return round(v, 1) if v is not None else None

    return {
        "con_ambos_importes": len(filas) + por_lotes,
        "comparables": len(bajas),
        "mediana": pct(_mediana(bajas)),
        "p25": pct(_percentil(bajas, 25)),
        "p75": pct(_percentil(bajas, 75)),
        "tramos": _tramos(bajas, TRAMOS_BAJA),
        "excluidos": [
            {"motivo": "Zuschlagswert gleich dem geschätzten Auftragswert",
             "expedientes": repetido},
            {"motivo": f"nicht vergleichbare Größen (Preisabschlag über "
                       f"{BAJA_MAXIMA_CREIBLE:.0f} %)", "expedientes": escalas},
            {"motivo": "mehrere Lose ohne Einzelwerte", "expedientes": por_lotes},
            {"motivo": "Zuschlag über dem geschätzten Auftragswert", "expedientes": sobrecoste},
        ],
        "suficiente": len(bajas) >= MINIMO_COMPARABLES_BAJA,
        "minimo_comparables": MINIMO_COMPARABLES_BAJA,
    }


def _filas_baja(con, ambito, desde, hasta) -> list:
    """Cada expediente con un par (presupuesto, adjudicación) comparable, los dos del MISMO
    anuncio: el de la adjudicación más reciente (ver `_bloque_baja`). Los de varios lotes
    sin el detalle de cada uno no están (ver `_par_de_baja`)."""
    return _filas_baja_y_descartes(con, ambito, desde, hasta)[0]


def _filas_baja_y_descartes(con, ambito, desde, hasta) -> tuple[list, int]:
    """`_filas_baja` y cuántos expedientes con los dos importes se han apartado por los
    lotes, que la Analítica enseña junto a los demás motivos."""
    entrada, params = _entrada_expedientes(ambito)
    filtro, p_rango = _solo_en_rango(ambito, desde, hasta)
    filas, por_lotes = [], 0
    for f in con.execute(
        "SELECT g, pres, adj, raw_lotes FROM ("
        f"  SELECT {_GRUPO} AS g, COALESCE(l.importe_sin_iva, l.valor_estimado) AS pres,"
        "         l.importe_adjudicacion AS adj,"
        f"         {_RAW_SI_LOTES} AS raw_lotes,"
        f"         ROW_NUMBER() OVER (PARTITION BY {_GRUPO}"
        "                             ORDER BY l.fecha_adjudicacion DESC, l.id DESC) AS rn"
        f"  {entrada}{filtro}"
        "    AND COALESCE(l.importe_sin_iva, l.valor_estimado) > 0"
        "    AND l.importe_adjudicacion > 0"
        ") WHERE rn = 1", params + p_rango
    ):
        par = _par_de_baja(f["pres"], f["adj"], f["raw_lotes"])
        if par is None:
            por_lotes += 1
        else:
            filas.append({"g": f["g"], "pres": par[0], "adj": par[1]})
    return filas, por_lotes


def _baja_de(pres, adj) -> tuple:
    """La baja (%) de un par (presupuesto, adjudicación), o None y el motivo por el que no
    se cuenta: `repetido`, `sobrecoste` o `escalas`."""
    if adj == pres:
        return None, "repetido"
    baja = 100.0 * (pres - adj) / pres
    if baja < 0:
        return None, "sobrecoste"
    if baja > BAJA_MAXIMA_CREIBLE:
        return None, "escalas"
    return baja, None


def _clasificar_bajas(pares) -> tuple[list, int, int, int]:
    """Las bajas creíbles de unos pares (presupuesto, adjudicación), ordenadas, y cuántos
    se han apartado por cada motivo. Lo comparten la Analítica y las fichas, para que la
    baja de un organismo se mida igual que la del mercado."""
    apartados = {"repetido": 0, "escalas": 0, "sobrecoste": 0}
    bajas = []
    for pres, adj in pares:
        baja, motivo = _baja_de(pres, adj)
        if motivo:
            apartados[motivo] += 1
        else:
            bajas.append(baja)
    bajas.sort()
    return bajas, apartados["repetido"], apartados["escalas"], apartados["sobrecoste"]


def _bloque_renovaciones(con, ambito) -> dict:
    """Cuántos contratos se acaban antes de que salga el pliego nuevo.

    Es el momento comercial bueno: cuando el contrato del incumbente se está acabando y
    todavía no hay pliego que discutir. Aquí solo va el RECUENTO —la lista ya existe en la
    pestaña Vencimientos, con su tarjeta y sus botones de ventana—: la Analítica dice
    cuánto hay, Vencimientos dice cuáles. Por eso cuenta las mismas filas que ella
    (`_filas_vencimientos_por_mes`): el botón de esta tarjeta lleva allí.

    Sin importe a propósito: es una suma, y las sumas de esta base arrastran un 10% de
    duplicados entre fuentes. Lo que cuenta aquí son puertas a las que llamar.

    Ignora el rango temporal de la pestaña, porque «vence en seis meses» es de AHORA:
    filtrarlo por «publicados en 2024» daría un número que no significa nada.
    """
    filas = _filas_vencimientos_por_mes(con, ambito, MESES_RENOVACION)
    return {"expedientes": len(filas), "con_incumbente": sum(1 for f in filas if f["inc"]),
            "meses": MESES_RENOVACION, "siempre_a_fecha_de_hoy": True,
            "por_mes": vencimientos_por_mes(con, ambito)}


def _bloque_ciclo(con, ambito, desde, hasta) -> dict:
    """Cuánto tarda una licitación en decidirse, para saber cuándo entra en el forecast.

    Se mide sobre `licitaciones_versiones.fecha_cambio` y NUNCA sobre `detectado_en`: las
    1,5 millones de versiones de esta base tienen todas la misma fecha, porque el
    histórico entró en una sola carga (está explicado en el esquema, `db.ESQUEMA`).

    Tampoco se mide restando las columnas de `licitaciones`: el anuncio de adjudicación es
    una fila propia con su propia `fecha_publicacion`, y esa resta salía negativa en el 38%
    de los casos.

    La adjudicación tiene que ser una TRANSICIÓN (`estado_anterior IS NOT NULL`) y no
    cualquier versión adjudicada. La diferencia es enorme y medida: aceptando cualquiera,
    el 45,3% de los expedientes salía con cero o menos días, porque una ficha que nace ya
    adjudicada —el anuncio de adjudicación publicado como ficha propia— no recorrió nada y
    su primera versión lleva la fecha de la adjudicación. Exigiendo la transición se cae al
    0,1% (1 caso de 981) y la mediana queda en 78 días. Lo que se mide es un recorrido
    observado, no la resta de dos fichas que no se hablan.
    """
    filtro, p_rango = _solo_en_rango(ambito, desde, hasta)
    filas = _recorridos(con, ambito, filtro, p_rango)
    dias = sorted(f["dias"] for f in filas if f["dias"] is not None and f["dias"] > 0)
    return {
        "expedientes": len(dias),
        "descartados_sin_recorrido": len(filas) - len(dias),
        "mediana_dias": round(_mediana(dias)) if dias else None,
        "p25": round(_percentil(dias, 25)) if dias else None,
        "p75": round(_percentil(dias, 75)) if dias else None,
        "tramos": _tramos(dias, TRAMOS_CICLO),
        "suficiente": len(dias) >= MINIMO_EXPEDIENTES_CICLO,
        "minimo_expedientes": MINIMO_EXPEDIENTES_CICLO,
    }


def _recorridos(con, ambito, filtro: str = "", p_filtro: list | None = None) -> list:
    """Días de la publicación a la adjudicación de cada expediente, con las reglas de
    `_bloque_ciclo`. `filtro` acota por filas (un rango, un órgano). La usa también la
    ficha de organismo («Cómo compra»)."""
    entrada, params = _entrada_expedientes(
        ambito, joins=" JOIN licitaciones_versiones v ON v.licitacion_id = l.id")
    return con.execute(
        "SELECT g, CAST(julianday(substr(adj, 1, 10))"
        "          - julianday(substr(pub, 1, 10)) AS INTEGER) AS dias FROM ("
        f"  SELECT {_GRUPO} AS g,"
        "          MIN(CASE WHEN v.estado_anterior IS NULL THEN v.fecha_cambio END) AS pub,"
        f"          MIN(CASE WHEN v.estado = '{ESTADO_ADJUDICADA}'"
        "                    AND v.estado_anterior IS NOT NULL"
        "                   THEN v.fecha_cambio END) AS adj"
        f"  {entrada}{filtro} AND v.fecha_cambio IS NOT NULL"
        "   GROUP BY g"
        ") WHERE pub IS NOT NULL AND adj IS NOT NULL"
        " ORDER BY dias", params + (p_filtro or [])
    ).fetchall()


def _cpv_por_expediente(con, ambito, desde, hasta) -> list:
    """[(g, {códigos CPV de todos sus anuncios})], uno por expediente del rango."""
    base, params = _expedientes(ambito, desde, hasta,
                               columnas="GROUP_CONCAT(l.cpv, ' ') AS cpvs")
    return [(f["g"], {c for c in (f["cpvs"] or "").split() if c})
            for f in con.execute(f"SELECT g, cpvs FROM ({base})", params)]


def _bloque_cpv(con, ambito, desde, hasta) -> dict:
    """En qué epígrafes cae esto, y cuáles son literalmente el producto.

    Es el único bloque que produce una acción sobre la configuración y no sobre un
    cliente: los tres CPV de `CPV_DEL_PRODUCTO` son los que merece la pena vigilar en los
    términos de búsqueda.

    Recuentos absolutos y NINGÚN porcentaje: un expediente tiene 2,05 códigos de media, así
    que los porcentajes sumarían más de 100 y no se pueden apilar en una tarta. El `set`
    por expediente es lo que evita contar tres veces el mismo código cuando el expediente
    tiene tres anuncios.
    """
    divisiones: dict = {}
    codigos: dict = {}
    con_cpv = total = 0
    for _, propios in _cpv_por_expediente(con, ambito, desde, hasta):
        total += 1
        if not propios:
            continue
        con_cpv += 1
        for division in _divisiones_cpv(propios):
            divisiones[division] = divisiones.get(division, 0) + 1
        for codigo in _codigos_cpv(propios):
            codigos[codigo] = codigos.get(codigo, 0) + 1

    return {
        "expedientes": total,
        "con_cpv": con_cpv,
        "sin_cpv": total - con_cpv,
        "divisiones": [
            {"division": d, "nombre": DIVISIONES_CPV.get(d, "Sonstige"), "expedientes": n}
            for d, n in sorted(divisiones.items(), key=lambda x: -x[1])[:6]
        ],
        # Los tres códigos del producto solo tienen sentido mirando los perfiles: en
        # una temática del mercado no son «lo tuyo», y en la de redes saldrían a cero.
        "del_producto": [] if ambito and ambito.mercado else [
            {"codigo": c, "nombre": nombre, "expedientes": codigos.get(c, 0)}
            for c, nombre in CPV_DEL_PRODUCTO.items()
        ],
    }


def _bloque_cartera(con, ambito) -> dict:
    """Si esto es un pipeline o un archivo histórico. Va último, y es el que más importa.

    Un tablero que enseña 2.716 coincidencias y no dice que solo 45 tienen plazo abierto
    es un tablero que engaña. Que lo diga el propio producto es lo que compra credibilidad
    para los otros seis bloques.

    `con_plazo_abierto` usa exactamente las mismas dos condiciones que `_condiciones` con
    `solo_vivas` —estado vivo Y plazo sin vencer— para que cuadre al expediente con el
    contador «abiertas» de la cabecera. Si se separan, la pestaña y la bandeja empiezan a
    contar cosas distintas, que es el fallo que `_condiciones` existe para no repetir.

    Ignora el rango temporal: «con plazo abierto» es de ahora, no de 2024.
    """
    entrada, params = _entrada_expedientes(ambito)
    viva, p_viva = _condicion_viva()
    f = con.execute(
        "SELECT COUNT(*) AS expedientes,"
        "       COUNT(CASE WHEN punt > ? THEN 1 END) AS lista_corta,"
        "       COUNT(CASE WHEN punt > ? AND punt <= ? THEN 1 END) AS intermedios,"
        "       COUNT(CASE WHEN punt <= ? THEN 1 END) AS resto,"
        "       COUNT(CASE WHEN abierta = 1 THEN 1 END) AS con_plazo_abierto,"
        "       COUNT(CASE WHEN abierta = 0 THEN 1 END) AS sin_plazo_abierto,"
        "       COUNT(CASE WHEN consulta = 1 AND imp IS NULL THEN 1 END)"
        "           AS consultas_previas_sin_importe"
        "  FROM ("
        f"   SELECT {_GRUPO} AS g, MAX(mm.punt) AS punt,"
        "          MAX(COALESCE(l.importe_adjudicacion, l.importe_referencia)) AS imp,"
        f"         MAX(CASE WHEN {viva} THEN 1 ELSE 0 END) AS abierta,"
        "          MIN(CASE WHEN l.fuente = 'oeffentlichevergabe:markterkundung' THEN 1 ELSE 0 END)"
        "              AS consulta"
        f"  {entrada} GROUP BY g)",
        # El orden es el de APARICIÓN en el texto, no el lógico: las cuatro fronteras de
        # puntuación del SELECT de fuera, luego los estados vivos —que van dentro del
        # subquery, en la columna `abierta`— y al final el perfil, que entra con `entrada`.
        [PUNTUACION_LISTA_CORTA, PUNTUACION_INTERMEDIA, PUNTUACION_LISTA_CORTA,
         PUNTUACION_INTERMEDIA] + p_viva + params
    ).fetchone()

    # El estado del anuncio más reciente de cada expediente, el mismo criterio que la
    # tarjeta de la bandeja: si se contaran todos los anuncios, un expediente adjudicado
    # aparecería también como publicado.
    estados = [
        {"estado": e["estado"], "expedientes": e["expedientes"]}
        for e in con.execute(
            "SELECT estado, COUNT(*) AS expedientes FROM ("
            "  SELECT l.estado AS estado,"
            f"        ROW_NUMBER() OVER (PARTITION BY {_GRUPO}"
            f"                            ORDER BY l.estado = '{ESTADO_PREVIO}',"
            "                                     l.fecha_publicacion DESC, l.id DESC) AS rn"
            f"  {entrada}"
            ") WHERE rn = 1 GROUP BY estado ORDER BY expedientes DESC", params)
    ]

    datos = {k: f[k] for k in f.keys()}
    datos["estados"] = estados
    # Los tramos de la barra, sumados aquí y no en la interfaz, con el mismo reparto que
    # el filtro `fase` de la bandeja: si cada lado agrupara por su cuenta, pulsar un
    # tramo podría dar otro número.
    fases = {clave: 0 for clave in FASES_CARTERA}
    for e in estados:
        fases[fase_de(e["estado"])] += e["expedientes"]
    datos["fases"] = [{"clave": c, "expedientes": n} for c, n in fases.items()]
    datos["puntuacion_lista_corta"] = PUNTUACION_LISTA_CORTA
    datos["siempre_a_fecha_de_hoy"] = True
    # La frase sale del dato y no escrita a mano: el día que el usuario ingeste a diario
    # durante meses, «esto es un archivo» dejará de ser verdad y tiene que dejar de decirse.
    abiertas = datos["con_plazo_abierto"]
    total = datos["expedientes"] or 1
    datos["es_archivo_historico"] = abiertas / total < 0.05
    return datos


def _reparto_por_comunidad(filas: list, campo: str) -> dict:
    """Reparte una lista de expedientes por comunidad, apartando los macro-contratos.

    Devuelve las dos lecturas a la vez, y a propósito: las barras con los contratos
    comparables, y al pie el total CON los grandes dentro. Dar solo lo primero escondería
    que en los expedientes vivos el 96% del dinero está en cuatro operaciones; dar solo
    lo segundo pintaría un gráfico de una sola barra. Las dos cifras juntas son el dato.
    """
    con_comunidad = [f for f in filas if f["bundesland"]]
    dentro = [f for f in con_comunidad if f[campo] <= IMPORTE_MAXIMO_COMPARABLE]
    fuera = [f for f in con_comunidad if f[campo] > IMPORTE_MAXIMO_COMPARABLE]

    por: dict = {}
    for f in dentro:
        d = por.setdefault(f["bundesland"], {"importe": 0.0, "expedientes": 0})
        d["importe"] += f[campo]
        d["expedientes"] += 1

    # El total de verdad de cada comunidad afectada, macro-contratos incluidos. Va en la
    # tabla de excluidos porque es la cifra que cambia la lectura del gráfico: Madrid
    # pasa de 70,6 M€ en la barra a 3.070,1 M€ reales.
    total_real = {c: v["importe"] for c, v in por.items()}
    for f in fuera:
        total_real[f["bundesland"]] = total_real.get(f["bundesland"], 0.0) + f[campo]

    # El recuento va aparte y SIN umbral. Un recuento no lo distorsiona un contrato
    # grande, así que apartarlo solo escondería licitaciones que existen y a las que se
    # puede ir. Es la diferencia que hace que Madrid diga 14 aquí y 12 en las barras de
    # dinero, y por eso el bloque de número lo explica al pie en lugar de disimularlo.
    cuantos: dict = {}
    for f in con_comunidad:
        cuantos[f["bundesland"]] = cuantos.get(f["bundesland"], 0) + 1

    en_barras = sum(v["importe"] for v in por.values())
    excluido = sum(f[campo] for f in fuera)
    return {
        "recuento": [
            {"bundesland": c, "expedientes": n}
            for c, n in sorted(cuantos.items(), key=lambda x: (-x[1], x[0]))
        ],
        "expedientes_contados": len(con_comunidad),
        "comunidades": [
            {"bundesland": c, "importe": v["importe"], "expedientes": v["expedientes"]}
            for c, v in sorted(por.items(), key=lambda x: -x[1]["importe"])
        ],
        "expedientes": len(dentro),
        "sin_comunidad": len(filas) - len(con_comunidad),
        "excluidos": [
            {"id": f["id"], "bundesland": f["bundesland"], "organo": f["organo"], "objeto": f["objeto"],
             "importe": f[campo], "total_de_su_comunidad": total_real[f["bundesland"]]}
            for f in sorted(fuera, key=lambda x: -x[campo])
        ],
        "importe_maximo": IMPORTE_MAXIMO_COMPARABLE,
        "importe_en_barras": en_barras,
        "importe_excluido": excluido,
        "importe_con_excluidos": en_barras + excluido,
    }


def _bloque_comunidades(con, ambito, desde, hasta) -> dict | None:
    """Dónde se adjudica el dinero, y dónde hay dinero vivo ahora mismo.

    Solo Alemania: los demás países no tienen Bundesländer de estos, y contarlos como «sin
    Bundesland» haría parecer que al dato alemán le faltan. Con otro país elegido no hay
    bloque (None). El reparto entre países es `_bloque_paises`.

    Es el ÚNICO sitio de la pestaña donde se suman importes, y hace falta explicar por
    qué no contradice a los otros bloques. La suma del mercado sería un número inventado
    porque `clave_grupo` no cruza fuentes: un mismo expediente puede estar en la fuente
    alemana y en TED. Pero TED no publica región —no expone ningún campo de territorio usable—, así
    que de cada pareja duplicada la copia de TED cae en «sin comunidad» y no en el total
    de ninguna comunidad. El reparto territorial es, justamente, el único corte de esta
    base que se puede sumar sin contar dos veces lo mismo.

    Lo que sí rompía el gráfico eran los macro-contratos, y de eso se encarga
    `_reparto_por_comunidad` con `IMPORTE_MAXIMO_COMPARABLE`.

    **El importe se agrega en dos niveles, y esto no es un capricho.** Un expediente puede
    llegar en una fila o en una fila POR LOTE. Con un `MAX` a secas, de un contrato de ocho
    lotes se cuenta el lote mayor y se tiran los otros siete; y sumar en bruto tampoco vale,
    porque el mismo lote se republica. Así que `MAX` dentro de cada lote —mata la
    republicación— y `SUMA` entre lotes —recompone el contrato—.

    Una sola consulta para las dos vistas, y el reparto en Python, como todo lo demás
    aquí. El rango temporal se aplica en Python y no con un HAVING porque las dos vistas
    no lo quieren igual: las adjudicaciones son historia y se acotan, y las activas son
    de hoy —un pliego abierto publicado en 2024 sigue abierto hoy— y lo ignoran, igual
    que la cartera y las renovaciones.
    """
    if ambito.land not in (None, paises.ALEMANIA):
        return None
    adjudicadas, activas = _filas_comunidades(con, ambito, desde, hasta)
    datos = {
        "adjudicadas": _reparto_por_comunidad(adjudicadas, "adj"),
        "activas": _reparto_por_comunidad(activas, "pres"),
    }
    datos["activas"]["siempre_a_fecha_de_hoy"] = True
    return datos


def _filas_comunidades(con, ambito, desde, hasta) -> tuple[list, list]:
    """Los expedientes de los dos repartos territoriales: los adjudicados del rango y los
    que tienen dinero en juego hoy. Las reglas están en `_bloque_comunidades`; aquí van
    aparte para que el desglose de una baldosa enseñe exactamente estas filas."""
    if ambito.land not in (None, paises.ALEMANIA):
        return [], []
    filas = _filas_territorio(con, replace(ambito, land=paises.ALEMANIA))
    adjudicadas = [f for f in filas
                   if f["adjudicada"] and f["adj"] is not None and _en_rango(f, desde, hasta)]
    # «No adjudicada» además de «en plazo»: la fuente a veces deja el estado en vivo
    # después de publicar la adjudicación, y ese dinero ya no está en juego.
    activas = [f for f in filas
               if f["abierta"] and not f["adjudicada"] and f["pres"] is not None]
    return adjudicadas, activas


def _en_rango(f, desde, hasta) -> bool:
    """Lo mismo que el HAVING de `_rango`, incluido que un mes NULL no pasa el filtro."""
    if f["mes"] is None:
        return not desde and not hasta
    if desde and f["mes"] < desde:
        return False
    if hasta and f["mes"] > hasta:
        return False
    return True


def _filas_territorio(con, ambito) -> list:
    """Un registro por expediente, con dónde está y su dinero sumado por lotes."""
    entrada, params = _entrada_expedientes(ambito)
    viva, p_viva = _condicion_viva()
    # El orden de los parámetros es el de APARICIÓN en el texto: `viva` va en el SELECT,
    # que se escribe antes del FROM donde entra el perfil. La misma trampa que ya
    # documenta `_bloque_cartera`.
    por_lote = (
        f"SELECT {_GRUPO} AS g, COALESCE(l.lote_num, '') AS lote,"
        " MIN(substr(l.fecha_publicacion, 1, 7)) AS mes,"
        " MAX(l.bundesland) AS bundesland, MAX(l.land) AS land,"
        " MAX(l.importe_adjudicacion) AS adj,"
        " MAX(l.importe_referencia) AS pres,"
        " MAX(l.organo) AS organo,"
        " MAX(l.objeto) AS objeto,"
        " MAX(l.id) AS id,"
        f" MAX(CASE WHEN {viva} THEN 1 ELSE 0 END) AS abierta,"
        " MAX(CASE WHEN l.importe_adjudicacion IS NOT NULL THEN 1 ELSE 0 END) AS adjudicada"
        f"{entrada} GROUP BY g, lote"
    )
    return list(con.execute(
        "SELECT g, MIN(mes) AS mes, MAX(bundesland) AS bundesland,"
        " MAX(land) AS land, SUM(adj) AS adj, SUM(pres) AS pres,"
        " MAX(organo) AS organo, MAX(objeto) AS objeto, MAX(id) AS id,"
        " MAX(abierta) AS abierta, MAX(adjudicada) AS adjudicada"
        f" FROM ({por_lote}) GROUP BY g",
        p_viva + params,
    ))


def _bloque_paises(con, ambito, desde, hasta) -> dict | None:
    """Los cuatro países, uno al lado de otro. Con uno elegido no hay nada que comparar.

    La cuenta de cada país es la de expedientes del rango, así que las cuatro suman la de
    la cabecera. `abiertas` es de hoy, como en el resto de la pestaña. El dinero va como en
    `_bloque_comunidades`: por lotes y con los contratos enormes aparte, que con uno solo de
    3.000 M€ los otros tres países no se verían.
    """
    if ambito.land:
        return None
    por = {clave: {"land": clave, "nombre": nombre, "expedientes": 0, "abiertas": 0,
                   "adjudicados": 0, "_adj": [], "excluidos": 0, "importe_excluido": 0.0}
           for clave, nombre in paises.PAISES.items()}
    for f in _filas_territorio(con, ambito):
        d = por.get(f["land"])
        if d is None:
            continue
        if f["abierta"] and not f["adjudicada"]:
            d["abiertas"] += 1
        if not _en_rango(f, desde, hasta):
            continue
        d["expedientes"] += 1
        if f["adjudicada"] and f["adj"] is not None:
            d["adjudicados"] += 1
            if f["adj"] > IMPORTE_MAXIMO_COMPARABLE:
                d["excluidos"] += 1
                d["importe_excluido"] += f["adj"]
            else:
                d["_adj"].append(f["adj"])
    for d in por.values():
        importes = sorted(d.pop("_adj"))
        d["importe"] = sum(importes)
        d["mediana"] = _mediana(importes) if len(importes) >= MINIMO_MEDIANA_PAIS else None
    return {"paises": sorted(por.values(), key=lambda d: (-d["expedientes"], d["nombre"])),
            "importe_maximo": IMPORTE_MAXIMO_COMPARABLE}


def _bloque_plazo(con, ambito, desde, hasta) -> dict:
    """Cuántos días hay desde que sale el anuncio hasta que se cierra el plazo.

    No es lo mismo que el ciclo: aquél mide cuándo se DECIDE —para el forecast— y éste
    mide cuánto tiempo hay para ESCRIBIR la oferta, que es lo que decide si un expediente
    se puede pelear o ya nació perdido. Medido: la mediana son 20 días.

    Las dos fechas salen del MISMO anuncio, el primero del expediente, por el mismo
    motivo que en la baja: cruzar la publicación de uno con el plazo de otro fabrica
    plazos que nadie tuvo. Aun así quedan 159 expedientes con el plazo antes de la
    publicación —anuncios que repiten un plazo ya vencido— y se cuentan aparte en vez de
    colarlos como ceros, que hundirían la mediana.
    """
    filas = _filas_plazo(con, ambito, desde, hasta)
    dias, ya_vencido, disparatado, ilegible = _clasificar_plazos(
        (f["pub"], f["lim"]) for f in filas)

    excluidos = [
        {"motivo": "Frist bei Veröffentlichung schon abgelaufen", "expedientes": ya_vencido},
        {"motivo": f"über {PLAZO_MAXIMO_CREIBLE} Tage (Vorinformationen)",
         "expedientes": disparatado},
    ]
    if ilegible:
        excluidos.append({"motivo": "unlesbares Datum", "expedientes": ilegible})

    return {
        "con_ambas_fechas": len(filas),
        "expedientes": len(dias),
        "mediana_dias": round(_mediana(dias)) if dias else None,
        "p25": round(_percentil(dias, 25)) if dias else None,
        "p75": round(_percentil(dias, 75)) if dias else None,
        "tramos": _tramos(dias, TRAMOS_PLAZO),
        "excluidos": excluidos,
        "suficiente": len(dias) >= MINIMO_EXPEDIENTES_PLAZO,
        "minimo_expedientes": MINIMO_EXPEDIENTES_PLAZO,
    }


def _procedimientos_por_expediente(con, ambito, desde, hasta) -> list:
    """[(g, procedimiento normalizado o None)], uno por expediente del rango."""
    base, params = _expedientes(ambito, desde, hasta,
                                columnas="MAX(l.procedimiento) AS proc")
    return [(f["g"], _nombre_procedimiento(f["proc"]))
            for f in con.execute(f"SELECT g, proc FROM ({base})", params)]


def _orden_procedimientos(cuenta: dict) -> list:
    """De más a menos expedientes; a igualdad, por nombre. Fija qué cae en «Rest»."""
    return sorted(cuenta.items(), key=lambda x: (-x[1], x[0]))


def _bloque_procedimiento(con, ambito, desde, hasta) -> dict:
    """Por qué puerta se entra: abierto, simplificado, restringido o por invitación.

    Importa porque no todas se pueden pelear igual. En un negociado sin publicidad no se
    puja: o te han invitado o no existes, y verlo contado es lo que dice cuánta parte de
    este mercado no se gana con una oferta sino antes.

    Los nombres se normalizan porque la fuente mezcla el alemán con el inglés, y «Open» y
    «Offenes Verfahren» son el mismo procedimiento partido en dos barras.
    """
    cuenta: dict = {}
    total = sin_dato = 0
    for _, nombre in _procedimientos_por_expediente(con, ambito, desde, hasta):
        total += 1
        if not nombre:
            sin_dato += 1
            continue
        cuenta[nombre] = cuenta.get(nombre, 0) + 1

    orden = _orden_procedimientos(cuenta)
    procedimientos = [{"procedimiento": k, "expedientes": n}
                      for k, n in orden[:TOP_PROCEDIMIENTOS]]
    cola = orden[TOP_PROCEDIMIENTOS:]
    if cola:
        # «Rest» y no «Sonstige»: «Sonstiges …» es un valor que la propia fuente publica, y
        # dos filas con el mismo nombre y distinto significado no las distingue nadie.
        procedimientos.append({"procedimiento": "Rest",
                               "expedientes": sum(n for _, n in cola)})

    return {
        "expedientes": total,
        "sin_dato": sin_dato,
        "distintos": len(cuenta),
        "procedimientos": procedimientos,
    }


def _filas_plazo(con, ambito, desde, hasta) -> list:
    """Cada expediente con la publicación y la fecha límite de su PRIMER anuncio."""
    entrada, params = _entrada_expedientes(ambito)
    filtro, p_rango = _solo_en_rango(ambito, desde, hasta)
    return con.execute(
        "SELECT g, pub, lim FROM ("
        f"  SELECT {_GRUPO} AS g, l.fecha_publicacion AS pub,"
        "          l.fecha_limite_presentacion AS lim,"
        f"        ROW_NUMBER() OVER (PARTITION BY {_GRUPO}"
        "                            ORDER BY l.fecha_publicacion ASC, l.id ASC) AS rn"
        f"  {entrada}{filtro}"
        ") WHERE rn = 1 AND pub IS NOT NULL AND lim IS NOT NULL",
        params + p_rango,
    ).fetchall()


def _plazo_de(pub: str, lim: str) -> tuple:
    """Los días para presentar entre una publicación y su fecha límite, o None y el motivo
    por el que no se cuentan: `ilegible`, `ya_vencido` o `disparatado`."""
    try:
        d = (date.fromisoformat(lim[:10]) - date.fromisoformat(pub[:10])).days
    except ValueError:
        return None, "ilegible"
    if d < 0:
        return None, "ya_vencido"
    if d > PLAZO_MAXIMO_CREIBLE:
        return None, "disparatado"
    return d, None


def _clasificar_plazos(pares) -> tuple[list, int, int, int]:
    """Los días para presentar de unos pares (publicación, fecha límite) del primer
    anuncio de cada expediente, ordenados, y los apartados. Compartida con las fichas."""
    dias: list = []
    apartados = {"ya_vencido": 0, "disparatado": 0, "ilegible": 0}
    for pub, lim in pares:
        d, motivo = _plazo_de(pub, lim)
        if motivo:
            apartados[motivo] += 1
        else:
            dias.append(d)
    dias.sort()
    return dias, apartados["ya_vencido"], apartados["disparatado"], apartados["ilegible"]


def _bloque_organos(con, ambito, desde, hasta) -> dict:
    """Quién compra esto de verdad, y cuáles repiten.

    Se agrupa por NOMBRE y no por `nif_organo`, aunque el NIF parezca lo correcto: 947
    expedientes no traen NIF, así que agrupar por ahí perdería más de lo que junta (865
    nombres distintos frente a 622 NIF, con un tercio de la base fuera).

    El nombre es el del órgano que firma, no el del organismo, así que la misma agencia
    puede salir tres veces con tres firmantes. No se fusiona a mano: inventar una regla
    de nombres parecidos junta cosas que no son la misma, y la pestaña lo advierte en vez
    de arreglarlo por su cuenta.
    """
    base, params = _expedientes(ambito, desde, hasta, columnas="MAX(l.organo) AS organo")
    cuenta: dict = {}
    total = sin_organo = 0
    for f in con.execute(f"SELECT organo FROM ({base})", params):
        total += 1
        nombre = (f["organo"] or "").strip()
        if not nombre:
            sin_organo += 1
            continue
        cuenta[nombre] = cuenta.get(nombre, 0) + 1

    orden = sorted(cuenta.items(), key=lambda x: (-x[1], x[0]))
    return {
        "expedientes": total,
        "sin_organo": sin_organo,
        "distintos": len(cuenta),
        "organos": [{"organo": k, "expedientes": n} for k, n in orden[:TOP_ORGANOS]],
    }


def _bloque_adjudicatarios(con, ambito, desde, hasta) -> dict:
    """Quién gana: las empresas que más expedientes se llevan en este ámbito.

    Es el mismo ranking que la pestaña Adjudicatarios, con dos diferencias que lo hacen
    encajar en la Analítica: respeta el rango temporal —por el mes de primera
    publicación, como el resto de bloques— y cuenta EXPEDIENTES, no anuncios, igual que
    los demás. Un acuerdo marco de ocho lotes ganados por la misma empresa es un
    expediente, y su importe es el mayor publicado, no la suma de los ocho anuncios.

    La agrupación de razones sociales es la de `_ranking_empresas`, compartida con la
    pestaña: si no, «S2 Grupo» saldría con una cifra aquí y otra allí.
    """
    entrada, params = _entrada_expedientes(ambito)
    filtro, p_rango = _solo_en_rango(ambito, desde, hasta)
    filas = con.execute(
        f"SELECT {_GRUPO} AS g, l.id, l.fuente, l.fecha_adjudicacion, l.adjudicatario,"
        " l.nif_adjudicatario,"
        " COALESCE(l.importe_adjudicacion, l.importe_referencia) AS importe, l.organo"
        f"{entrada}{filtro} AND l.adjudicatario IS NOT NULL",
        params + p_rango,
    ).fetchall()
    ranking, distintas = _ranking_empresas(filas, TOP_ADJUDICATARIOS)
    return {
        "expedientes_adjudicados": len({f["g"] for f in filas}),
        "empresas": [
            {"empresa": e["empresa"], "conocida_por": e["conocida_por"],
             "expedientes": e["contratos"], "importe": e["importe"], "organos": e["organos"]}
            for e in ranking
        ],
        "distintas": distintas,
    }


# --- Cuota de mercado, estacionalidad, consultas previas y año anterior ------------


# La cuota se cuenta desde aquí: es lo que cubre el histórico de la carga inicial.
CUOTA_DESDE = 2024
CUOTA_EMPRESAS = 5
ESTACIONALIDAD_ORGANOS = 10
FUENTE_CONSULTAS = "oeffentlichevergabe:markterkundung"
TRAMOS_CONSULTA = (30, 90, 180, 365)
CONSULTAS_ABIERTAS = 10

# La expresión del índice `db.INDICE_CONSULTAS`. Tiene que ser literalmente la misma para
# que SQLite lo use.
EXPEDIENTE_NORMALIZADO = "lower(replace({t}.expediente, ' ', ''))"


def _filas_cuota(con, ambito) -> tuple[list, list]:
    """Los años de la cuota y, de cada expediente adjudicado en ellos, su ganador (el de
    la adjudicación más reciente) ya normalizado en `clave`. Los que no tienen una razón
    social reconocible se quedan fuera, igual en la columna que en su desglose."""
    entrada, params = _entrada_expedientes(ambito)
    crudas = con.execute(
        "SELECT g, id, adjudicatario, imp, anio, fecha FROM ("
        f"  SELECT {_GRUPO} AS g, l.id, l.adjudicatario,"
        "          COALESCE(l.importe_adjudicacion, l.importe_referencia) AS imp,"
        "          substr(COALESCE(l.fecha_adjudicacion, l.fecha_publicacion), 1, 4) AS anio,"
        "          COALESCE(l.fecha_adjudicacion, l.fecha_publicacion) AS fecha,"
        f"         ROW_NUMBER() OVER (PARTITION BY {_GRUPO}"
        "             ORDER BY l.fecha_adjudicacion DESC, l.id DESC) AS rn"
        f"  {entrada} AND l.adjudicatario IS NOT NULL"
        ") WHERE rn = 1", params,
    ).fetchall()
    anios = [str(a) for a in range(CUOTA_DESDE, date.today().year + 1)]
    validos = set(anios)
    claves: dict = {}
    filas = []
    for f in crudas:
        if f["anio"] not in validos:
            continue
        # Con varias ganadoras, el expediente cuenta para cada una y el importe se reparte
        # a partes iguales (ver `empresas_en` y `_ranking_empresas`).
        partes = empresas_en(f["adjudicatario"])
        for nombre in partes:
            if nombre not in claves:
                claves[nombre] = normalizar_empresa(nombre)
            clave = claves[nombre]
            if clave:
                filas.append({**dict(f), "adjudicatario": nombre, "clave": clave,
                              "imp": (f["imp"] or 0) / len(partes)})
    return anios, filas


def _primeras_cuota(filas: list) -> tuple[list, dict]:
    """Las CUOTA_EMPRESAS que más ganan en todos los años juntos, y el total de cada una."""
    total_por: dict = {}
    for f in filas:
        total_por[f["clave"]] = total_por.get(f["clave"], 0) + 1
    return sorted(total_por, key=lambda k: (-total_por[k], k))[:CUOTA_EMPRESAS], total_por


def _bloque_cuota(con, ambito) -> dict:
    """Quién se reparte el mercado, año a año: las cinco empresas que más expedientes
    ganan y el resto, en columnas al 100 %.

    Las cinco son las del TOTAL de esos años, no las de cada uno, para que una empresa no
    cambie de color ni desaparezca de un año al siguiente: el color va con la empresa y
    no con su puesto. El ganador de cada expediente es el de su adjudicación más
    reciente, y el año, el de esa adjudicación (o el de la primera publicación si la
    fuente no la fecha). No depende del rango de la pestaña: una cuota de tres meses no
    dice nada.
    """
    hoy = date.today()
    anios, filas = _filas_cuota(con, ambito)
    nombres: dict = {}
    celdas: dict = {}
    por_anio = {a: 0 for a in anios}
    for f in filas:
        clave = f["clave"]
        nombres.setdefault(clave, set()).add(f["adjudicatario"])
        c = celdas.setdefault((clave, f["anio"]), {"expedientes": 0, "importe": 0.0})
        c["expedientes"] += 1
        c["importe"] += f["imp"] or 0
        por_anio[f["anio"]] += 1

    primeras, total_por = _primeras_cuota(filas)

    def serie(clave):
        datos = []
        for a in anios:
            c = celdas.get((clave, a), {"expedientes": 0, "importe": 0.0})
            datos.append({"anio": a, **c,
                          "cuota": round(100 * c["expedientes"] / por_anio[a], 1)
                          if por_anio[a] else None})
        return datos

    empresas = []
    for clave in primeras:
        datos = serie(clave)
        cuotas = [d["cuota"] for d in datos[-2:]]
        empresas.append({
            "empresa": nombre_de_empresa(nombres[clave]),
            "por_anio": datos,
            # Puntos entre los dos últimos años: «crece» o «se cae» de un vistazo.
            "variacion": round(cuotas[1] - cuotas[0], 1)
                         if len(cuotas) == 2 and None not in cuotas else None,
        })
    otros = []
    for i, a in enumerate(anios):
        n = por_anio[a] - sum(e["por_anio"][i]["expedientes"] for e in empresas)
        otros.append({"anio": a, "expedientes": n,
                      "cuota": round(100 * n / por_anio[a], 1) if por_anio[a] else None})
    ultimo_con_datos = next(
        (i for i in range(len(anios) - 1, -1, -1) if por_anio[anios[i]] > 0), None)
    concentracion_top5 = (
        round(sum(e["por_anio"][ultimo_con_datos]["cuota"] or 0.0 for e in empresas), 1)
        if ultimo_con_datos is not None and empresas else None
    )
    anio_concentracion = anios[ultimo_con_datos] if ultimo_con_datos is not None else None
    return {
        "anios": anios,
        "totales": [{"anio": a, "expedientes": por_anio[a]} for a in anios],
        "empresas": empresas,
        "otros": otros,
        "empresas_distintas": len(total_por),
        "anio_en_curso": str(hoy.year),
        "siempre_desde": CUOTA_DESDE,
        "concentracion_top5": concentracion_top5,
        "anio_concentracion": anio_concentracion,
        "suficiente": sum(por_anio.values()) >= MINIMO_EXPEDIENTES_CICLO,
        "minimo_expedientes": MINIMO_EXPEDIENTES_CICLO,
    }


def _organos_por_expediente(con, ambito, desde, hasta) -> list:
    """[(g, órgano sin espacios a los lados, mes de primera publicación)]."""
    base, params = _expedientes(ambito, desde, hasta, columnas="MAX(l.organo) AS organo")
    return [(f["g"], (f["organo"] or "").strip(), f["mes"])
            for f in con.execute(f"SELECT g, organo, mes FROM ({base})", params)]


def _bloque_estacionalidad(con, ambito, desde, hasta) -> dict:
    """En qué meses publica cada uno de los organismos que más compran.

    El calendario de la pestaña dice cuándo sale el trabajo en general; esto dice cuándo
    hay que llamar a cada uno. Por mes de primera publicación del expediente, sumando los
    años del rango, y con el nombre exacto del órgano, como «Quién compra».
    """
    meses: dict = {}
    for _, nombre, mes in _organos_por_expediente(con, ambito, desde, hasta):
        if not nombre or not mes:
            continue
        meses.setdefault(nombre, [0] * 12)[int(mes[5:7]) - 1] += 1
    primeros = sorted(meses.items(), key=lambda x: (-sum(x[1]), x[0]))[:ESTACIONALIDAD_ORGANOS]
    return {
        "organos": [{"organo": o, "total": sum(m), "meses": m} for o, m in primeros],
        "maximo": max((max(m) for _, m in primeros), default=0),
        "distintos": len(meses),
    }


def _consultas_enlazadas(con) -> list:
    """Cada consulta previa con órgano y expediente, y cuándo salió su licitación, si salió.
    Las reglas del enlace están en `_bloque_consultas`. Necesita `db.INDICE_CONSULTAS`."""
    expediente_c = EXPEDIENTE_NORMALIZADO.format(t="c")
    expediente_l = EXPEDIENTE_NORMALIZADO.format(t="l")
    return con.execute(
        f"""SELECT c.id, substr(c.fecha_publicacion, 1, 10) AS pub,
                   MIN(substr(l.fecha_publicacion, 1, 10)) AS licitada
              FROM licitaciones c
              LEFT JOIN licitaciones l
                ON l.organo = c.organo AND {expediente_l} = {expediente_c}
               AND l.fuente != ? AND l.fecha_publicacion > c.fecha_publicacion
             WHERE c.fuente = ? AND c.organo IS NOT NULL AND c.expediente IS NOT NULL
             GROUP BY c.id""",
        (FUENTE_CONSULTAS, FUENTE_CONSULTAS),
    ).fetchall()


def _dias_de_consultas(filas) -> list:
    """[(id de la consulta, días hasta su licitación)] de las enlazadas con días > 0."""
    salida = []
    for f in filas:
        if not f["licitada"] or not f["pub"]:
            continue
        try:
            d = (date.fromisoformat(f["licitada"]) - date.fromisoformat(f["pub"])).days
        except ValueError:
            continue
        if d > 0:
            salida.append((f["id"], d))
    return salida


def _bloque_consultas(con, ambito) -> dict:
    """Cuánto tarda una consulta preliminar de mercado en convertirse en pliego.

    Es el aviso más temprano que hay: el órgano pregunta al mercado antes de escribir el
    pliego. Solo se enlaza lo SEGURO: misma Vergabestelle, por el nombre (la USt-IdNr.
    solo la rellena la mitad), y mismo Geschäftszeichen, sin mayúsculas ni espacios, con la
    licitación publicada después. Muchas consultas cambian de número al licitarse, así que
    lo enlazado es un «al menos», y se dice.

    El tiempo se mide sobre TODO el mercado y todo el histórico: en un nicho apenas hay
    casos, y lo que se quiere saber es cuánto margen da una consulta en general. Lo que sí
    es del ámbito es la lista de consultas abiertas que todavía no tienen pliego.

    Sin su índice el cruce tarda minutos, así que no se intenta: el índice lo crea la
    próxima búsqueda (ver `db.INDICES_DIFERIDOS`) y hasta entonces el bloque lo dice.
    """
    if not db.hay_indice(con, db.INDICE_CONSULTAS):
        return {"preparando": True}
    filas = _consultas_enlazadas(con)
    total = con.execute("SELECT COUNT(*) FROM licitaciones WHERE fuente = ?",
                        (FUENTE_CONSULTAS,)).fetchone()[0]
    enlazadas = {f["id"] for f in filas if f["licitada"]}
    dias = sorted(d for _, d in _dias_de_consultas(filas))

    # Las del ámbito que siguen abiertas y no tienen pliego todavía. Una consulta sin fecha
    # de cierre cuenta como abierta DIAS_ABIERTA_SIN_PLAZO, que ya va en `_condicion_viva`.
    viva, p_viva = _condicion_viva()
    entrada, p_entrada = _entrada_expedientes(ambito)
    abiertas = [
        f for f in con.execute(
            f"SELECT l.id, {_GRUPO} AS g, l.fecha_publicacion, l.fecha_limite_presentacion"
            f"{entrada} AND l.fuente = ? AND {viva}",
            [*p_entrada, FUENTE_CONSULTAS, *p_viva])
        if f["id"] not in enlazadas
    ]
    abiertas.sort(key=lambda f: (f["fecha_publicacion"] or ""), reverse=True)
    del_ambito = con.execute(
        f"SELECT COUNT(DISTINCT l.id){entrada} AND l.fuente = ?",
        [*p_entrada, FUENTE_CONSULTAS]).fetchone()[0]
    return {
        "consultas": total,
        "con_nif_y_expediente": len(filas),
        "enlazadas": len(enlazadas),
        "con_tiempo": len(dias),
        "mediana_dias": round(_mediana(dias)) if dias else None,
        "p25": round(_percentil(dias, 25)) if dias else None,
        "p75": round(_percentil(dias, 75)) if dias else None,
        "tramos": _tramos(dias, TRAMOS_CONSULTA),
        "del_ambito": del_ambito,
        "abiertas_total": len(abiertas),
        "abiertas": _tarjetas(con, [
            {"id": f["id"], "anuncios": 1, "primera_publicacion": f["fecha_publicacion"]}
            for f in abiertas[:CONSULTAS_ABIERTAS]]),
        "suficiente": len(dias) >= MINIMO_EXPEDIENTES_PLAZO,
        "minimo_expedientes": MINIMO_EXPEDIENTES_PLAZO,
        "siempre_todo_el_mercado": True,
    }


# Cuántos años, contando el actual, entran en la evolución. Nunca antes de `CUOTA_DESDE`:
# la base trae poco de lo anterior, y un 2023 a medias parecería un mercado más pequeño.
EVOLUCION_ANIOS = 3
# Casos para dar la cifra de un trimestre y la de un año. Con menos, el hueco.
MINIMO_TRIMESTRE = 10
MINIMO_COMPARADO = 20
# Lo que solo se sabe al adjudicar no se da de un trimestre hasta que han pasado estos días
# desde que acabó: antes solo se han decidido los rápidos, que no son como los demás.
# Medido en «software»: el último trimestre daba un 76 % de oferta única y una baja del
# 6,9 %, contra el 58 % y el 10,4 % de los que ya habían madurado.
MADURACION = 180
AL_ADJUDICAR = ("baja", "oferta_unica", "ciclo")
# Cuándo una diferencia entre dos años deja de poder ser azar (un 1 %, dos colas).
Z_FIRME = 2.58


def _z_de_rangos(a: list, b: list) -> float:
    """Mann-Whitney entre dos listas ya ordenadas, con la corrección por empates: positivo
    si `a` tiende a ser mayor. Compara las listas enteras y no sus medianas, y no supone
    ninguna forma: los importes van de 3.000 € a 60 M€ y con una prueba de medias
    mandaría el mayor de cada lado."""
    n, m = len(a), len(b)
    if not n or not m:
        return 0.0
    todos = sorted([(v, 0) for v in a] + [(v, 1) for v in b])
    total, suma, empates, i = n + m, 0.0, 0.0, 0
    while i < total:
        j = i
        while j < total and todos[j][0] == todos[i][0]:
            j += 1
        suma += sum(1 for _, lado in todos[i:j] if lado == 0) * (i + j + 1) / 2
        empates += (j - i) ** 3 - (j - i)
        i = j
    varianza = n * m / 12 * ((total + 1) - empates / (total * (total - 1)))
    return (suma - n * (total + 1) / 2) / varianza ** 0.5 if varianza > 0 else 0.0


def _z_de_proporciones(si_a: int, n_a: int, si_b: int, n_b: int) -> float:
    """Cuántas desviaciones separan dos porcentajes."""
    p = (si_a + si_b) / (n_a + n_b)
    error = (p * (1 - p) * (1 / n_a + 1 / n_b)) ** 0.5
    return (si_a / n_a - si_b / n_b) / error if error else 0.0


def _bloque_evolucion(con, ambito, hoy: date) -> dict:
    """Las cifras clave trimestre a trimestre, y las de cada año en la MISMA ventana de
    días: del 1 de enero al día del último dato.

    Comparar enero-octubre contra el año entero haría que todo pareciera caer. La ventana
    acaba en `_corte_de_datos` y no en hoy, por lo mismo que en el calendario: sin
    actualizar en dos semanas, este año parecería peor de lo que va.

    Lo que solo se sabe al adjudicar (`AL_ADJUDICAR`) necesita además que los años se
    miren con la misma perspectiva. De lo publicado este año solo se conocen las
    adjudicaciones que ya han salido, que son las rápidas; del año pasado, todas. Sin
    corregirlo este año siempre saldría más rápido y con menos ofertas, así que de los
    anteriores se cuentan las que ya habían salido tal día como hoy. Las que no publican
    la fecha de adjudicación se cuentan siempre.

    No depende del rango de la pestaña: son siempre los mismos años, para que la curva
    signifique lo mismo se mire lo que se mire.

    Solo se compara con años cargados enteros (`completo`, ver `_cobertura_desde`): de los
    demás va el recuento, pero sin valor y sin que ningún cambio cuente como firme.
    """
    corte = min(_corte_de_datos(con) or hoy.isoformat(), hoy.isoformat())
    anio = hoy.year
    cobertura = _cobertura_desde(con)

    def completo(a: int) -> bool:
        return cobertura is not None and cobertura <= f"{a}-01"

    anios = list(range(max(CUOTA_DESDE, anio - EVOLUCION_ANIOS + 1), anio + 1))
    desde = f"{anios[0]}-01"
    # Si el último dato es del año pasado, de este no hay nada: la ventana sigue siendo la
    # de hoy, y sale vacía.
    dia_corte = corte[5:] if corte[:4] == str(anio) else hoy.isoformat()[5:]

    filas = _filas_competencia(con, ambito, desde, None)
    dias = {f["g"]: f["dia"] for f in filas}
    decidido = {f["g"]: f["dia_adj"] for f in filas if f["dia_adj"]}
    filtro, p_rango = _solo_en_rango(ambito, desde, None)
    valores: dict = {
        "importe": {f["g"]: f["imp"] for f in filas if f["imp"] is not None},
        "baja": {}, "oferta_unica": {f["g"]: int(f["num_ofertas"] == 1) for f in filas
                                     if f["num_ofertas"] is not None and f["num_ofertas"] > 0},
        "ciclo": {f["g"]: f["dias"] for f in _recorridos(con, ambito, filtro, p_rango)
                  if f["dias"] is not None and f["dias"] > 0},
        "plazo": {},
    }
    # El recorrido trae su propio día de adjudicación, que es del que salen sus días.
    for g, d in valores["ciclo"].items():
        if dias.get(g):
            decidido[g] = (date.fromisoformat(dias[g]) + timedelta(days=d)).isoformat()
    for f in _filas_baja(con, ambito, desde, None):
        baja, motivo = _baja_de(f["pres"], f["adj"])
        if motivo is None:
            valores["baja"][f["g"]] = baja
    for f in _filas_plazo(con, ambito, desde, None):
        plazo, motivo = _plazo_de(f["pub"], f["lim"])
        if motivo is None:
            valores["plazo"][f["g"]] = plazo

    def resumir(clave, lista):
        if clave == "oferta_unica":
            return round(100 * sum(lista) / len(lista))
        return round(_mediana(sorted(lista)), 1 if clave == "baja" else 0)

    trimestres = [(a, t) for a in anios for t in range(1, 5)]
    maduro = (hoy - timedelta(days=MADURACION)).isoformat()
    series, comparado = {}, {}
    for clave, por_g in valores.items():
        por_trimestre: dict = {}
        por_anio: dict = {a: [] for a in anios}
        for g, v in por_g.items():
            dia = dias.get(g)
            if dia is None:
                continue
            a = int(dia[:4])
            por_trimestre.setdefault((a, (int(dia[5:7]) + 2) // 3), []).append(v)
            limite = f"{a}-{dia_corte}"
            if a not in por_anio or dia > limite:
                continue
            if clave in AL_ADJUDICAR and decidido.get(g, dia) > limite:
                continue
            por_anio[a].append(v)
        series[clave] = [
            {"trimestre": f"{a}-T{t}", "valor": resumir(clave, por_trimestre[a, t]),
             "n": len(por_trimestre[a, t])}
            for a, t in trimestres
            if len(por_trimestre.get((a, t), ())) >= MINIMO_TRIMESTRE
            and (clave not in AL_ADJUDICAR or f"{a}-{3 * t:02d}-31" <= maduro)
        ]
        este, anterior = sorted(por_anio[anio]), sorted(por_anio.get(anio - 1, ()))
        firme = completo(anio - 1) and len(este) >= MINIMO_COMPARADO \
            and len(anterior) >= MINIMO_COMPARADO and abs(
            _z_de_proporciones(sum(este), len(este), sum(anterior), len(anterior))
            if clave == "oferta_unica" else _z_de_rangos(este, anterior)) >= Z_FIRME
        comparado[clave] = {
            "firme": firme,
            "anios": [{"anio": a, "n": len(v),
                       "valor": resumir(clave, v)
                       if len(v) >= MINIMO_COMPARADO and (a == anio or completo(a)) else None}
                      for a, v in por_anio.items()],
        }

    por_mes = {a: [0] * 12 for a in anios}
    en_ventana = {a: 0 for a in anios}
    for dia in dias.values():
        a = int(dia[:4])
        if a in por_mes:
            por_mes[a][int(dia[5:7]) - 1] += 1
            en_ventana[a] += dia <= f"{a}-{dia_corte}"
    antes, ahora = en_ventana.get(anio - 1, 0), en_ventana[anio]
    comparado["expedientes"] = {
        # Dos recuentos: su diferencia contra la raíz de su suma (Poisson).
        "firme": completo(anio - 1) and antes + ahora > 0
        and abs(ahora - antes) / (antes + ahora) ** 0.5 >= Z_FIRME,
        "anios": [{"anio": a, "n": n, "valor": n if a == anio or completo(a) else None}
                  for a, n in en_ventana.items()],
    }
    return {
        "anio": anio, "desde": desde, "hasta_dia": dia_corte, "corte": corte,
        "trimestres": [f"{a}-T{t}" for a, t in trimestres],
        "series": series, "comparado": comparado,
        "por_mes": [{"anio": a, "meses": m, "completo": completo(a)}
                    for a, m in por_mes.items()],
        "minimo_trimestre": MINIMO_TRIMESTRE, "minimo_comparado": MINIMO_COMPARADO,
        "siempre_los_mismos_anios": True,
    }


def _evolucion(con, ambito, hoy: date) -> dict:
    """`_bloque_evolucion`, recordado aparte: no depende del rango, así que cambiar de
    «2026» a «24 meses» no lo repite."""
    clave = (_firma_de_la_base(con), ambito, "evolucion", hoy)
    if clave not in _MEMO:
        if len(_MEMO) >= _MEMO_MAXIMO:
            _MEMO.clear()
        _MEMO[clave] = _bloque_evolucion(con, ambito, hoy)
    return _MEMO[clave]


TITULARES = 3
# Los próximos meses que cuenta el titular de lo que vence: un pliego se prepara antes de
# que acabe el contrato, y a más de cuatro meses vista todavía no urge.
MESES_VENCE_PRONTO = 4


def _titulares(datos: dict) -> list[dict]:
    """Lo que hay que saber al abrir la pestaña, de más a menos: tres como mucho.

    Solo cifras; la frase la pone la interfaz. Un cambio de un año a otro entra si es
    grande Y si no puede ser azar. Hacen falta las dos cosas: con las 8.500 licitaciones
    de una temática todo es «significativo», y con las 100 de un perfil una mediana se
    mueve un 30 % sin que haya pasado nada.
    """
    salida: list[dict] = []
    comparado = datos["evolucion"]["comparado"]

    def cambio(clave):
        *previos, anterior, este = [None, *comparado[clave]["anios"]][-3:] \
            if len(comparado[clave]["anios"]) >= 2 else [None, None, None]
        if not este or not comparado[clave]["firme"]:
            return None
        return este, anterior, previos[0] if previos else None

    c = cambio("importe")
    if c:
        este, anterior, previo = c
        razon = este["valor"] / anterior["valor"] if anterior["valor"] else 1
        if razon >= 1.25 or razon <= 0.8:
            # Con el año de antes se ve si es una tendencia o si el raro fue el anterior.
            # Medido: 93.000, 165.000 y 80.000 €. «Se han reducido a la mitad» es cierto
            # y engaña: han vuelto a donde estaban.
            vuelve = bool(previo and previo["valor"]
                          and 0.75 <= este["valor"] / previo["valor"] <= 1.33)
            salida.append({"tipo": "importe", "este": este, "anterior": anterior,
                           "previo": previo, "vuelve": vuelve})

    comp = datos["competencia"]
    if comp["suficiente"] and comp["expedientes"] >= 30 and comp["pct_oferta_unica"] >= 30:
        bajas = [b for b in comp["baja_por_ofertas"] if b["baja_mediana"] is not None]
        salida.append({"tipo": "oferta_unica", "pct": comp["pct_oferta_unica"],
                       "expedientes": comp["oferta_unica"], "de": comp["expedientes"],
                       "bajas": bajas})

    meses = datos["renovaciones"]["por_mes"]
    pronto = [m["contratos"] for m in meses[:MESES_VENCE_PRONTO]]
    if sum(pronto) >= 5 and len(meses) > MESES_VENCE_PRONTO:
        i = max(range(len(pronto) - 1), key=lambda k: pronto[k] + pronto[k + 1])
        juntos = pronto[i] + pronto[i + 1]
        # Dos meses de cuatro se llevan la mitad sin que haya ningún pico.
        pico = ({"contratos": juntos, "meses": [meses[i]["mes"], meses[i + 1]["mes"]]}
                if juntos >= 0.6 * sum(pronto) else None)
        salida.append({"tipo": "vencen", "contratos": sum(pronto),
                       "antes_de": meses[MESES_VENCE_PRONTO]["mes"], "pico": pico,
                       "en_total": datos["renovaciones"]["expedientes"],
                       "meses": datos["renovaciones"]["meses"]})

    c = cambio("baja")
    if c and abs(c[0]["valor"] - c[1]["valor"]) >= 2:
        salida.append({"tipo": "baja", "este": c[0], "anterior": c[1]})

    c = cambio("expedientes")
    if c and c[1]["valor"] and abs(c[0]["valor"] / c[1]["valor"] - 1) >= 0.2:
        salida.append({"tipo": "expedientes", "este": c[0], "anterior": c[1]})

    inc = datos["incumbentes"]
    # «Lo normal es que cambie» con 7 de 15 no es lo normal, es una moneda al aire.
    if inc["suficiente"] and abs(2 * inc["repite"] - inc["renovaciones"]) \
            >= Z_FIRME * inc["renovaciones"] ** 0.5:
        salida.append({"tipo": "incumbentes", "repite": inc["repite"],
                       "renovaciones": inc["renovaciones"]})
    return salida[:TITULARES]


def _mezcla_de_criterios(pesos: list[tuple], minimo: int) -> dict:
    """Cuánto pesan el precio, la técnica automática y el juicio de valor, de media.
    `pesos` es (precio, técnico, subjetivo) de cada expediente; los dos últimos pueden faltar.

    La MEDIA de cada criterio y no la mediana: las medias suman 100 y las medianas no. Con
    la mitad de los pliegos sin juicio de valor, la mediana de ese es 0, y al repartir lo
    que quedaba el precio salía al 93 % cuando pesa unos dos tercios.

    Un precio a cero se queda fuera: no es que no cuente, es que el pliego lo publica
    dentro de «criterios evaluables mediante fórmulas» y no hay forma de separarlo. En
    software eran 1.609 de 14.161, casi todos de un sistema dinámico, y bajaban el precio
    del 77 al 68 %.
    """
    mezclas = []
    for precio, tecnico, subjetivo in pesos:
        pp = float(precio)
        if pp <= 0:
            continue
        ps = max(0.0, float(subjetivo or 0.0))
        pt = float(tecnico) if tecnico is not None else max(0.0, 100.0 - pp)
        auto = max(0.0, pt - ps)
        # Sobre 100 en cada expediente: con varios anuncios, el máximo de cada peso puede
        # salir de anuncios distintos y sumar más.
        suma = pp + auto + ps
        if suma > 0:
            mezclas.append((pp / suma, auto / suma, ps / suma))
    salida: dict = {"suficiente": len(mezclas) >= minimo, "expedientes": len(mezclas),
                    "precio": None, "tecnico_auto": None, "subjetivo": None}
    if salida["suficiente"]:
        medias = [100.0 * sum(m[i] for m in mezclas) / len(mezclas) for i in range(3)]
        salida.update(zip(("precio", "tecnico_auto", "subjetivo"),
                          (round(x, 1) for x in medias)))
    return salida


MINIMO_COMPETENCIA = 10
TRAMOS_COMPETENCIA = (
    (1, 1, "1 Angebot"),
    (2, 3, "2–3"),
    (4, 6, "4–6"),
    (7, None, "7 oder mehr"),
)
TRAMOS_DURACION = (6, 12, 24, 36)
DURACION_MAXIMA_CREIBLE = 120
MINIMO_DURACION = 20
MINIMO_DESIERTAS = 20


def _tramo_competencia(n: int) -> int:
    """Índice de tramo (0..3) para el número de ofertas recibidas."""
    if n <= 1:
        return 0
    if n <= 3:
        return 1
    if n <= 6:
        return 2
    return 3


def _filas_competencia(con, ambito, desde, hasta) -> list:
    """Expedientes del rango con su nº de ofertas, rango ofertado, adjudicación y criterios."""
    base, params = _expedientes(
        ambito, desde, hasta,
        columnas="MAX(l.num_ofertas) AS num_ofertas,"
                 " MIN(l.oferta_mas_baja) AS oferta_min,"
                 " MAX(l.oferta_mas_alta) AS oferta_max,"
                 " MAX(l.importe_adjudicacion) AS imp_adj,"
                 " MAX(substr(l.fecha_adjudicacion, 1, 10)) AS dia_adj,"
                 " MAX(l.adjudicatario_pyme) AS pyme,"
                 " MAX(l.peso_precio) AS peso_precio,"
                 " MAX(l.peso_tecnico) AS peso_tecnico,"
                 " MAX(l.peso_subjetivo) AS peso_subjetivo",
    )
    return con.execute(f"SELECT * FROM ({base})", params).fetchall()


def _bloque_competencia(con, ambito, desde, hasta) -> dict:
    """Cuántas ofertas se presentan, mezcla de criterios, dispersión y baja por competencia.

    Por expediente, como el resto de la Analítica.
    """
    filas = _filas_competencia(con, ambito, desde, hasta)
    bajas_por_g: dict = {}
    for fb in _filas_baja(con, ambito, desde, hasta):
        baja_v, motivo = _baja_de(fb["pres"], fb["adj"])
        if motivo is None:
            bajas_por_g[fb["g"]] = baja_v

    ofertas: list[int] = []
    oferta_unica = 0
    tramos = [
        {"etiqueta": etiq, "min": lo, "max": hi, "expedientes": 0}
        for lo, hi, etiq in TRAMOS_COMPETENCIA
    ]
    bajas_tramo: list[list[float]] = [[] for _ in TRAMOS_COMPETENCIA]
    pyme_ganadas = pyme_sabidas = 0
    gana_mas_barato = gana_tecnica = comparables_precio = 0
    pesos_precio: list[float] = []
    pesos: list[tuple] = []
    solo_precio = 0
    tec_bajo_p = [0, 0]   # [gana_tecnica, total] cuando peso_precio < 60
    tec_alto_p = [0, 0]   # [gana_tecnica, total] cuando peso_precio >= 60
    dispersiones: list[float] = []

    for f in filas:
        n = f["num_ofertas"]
        if n is not None and n > 0:
            n_int = int(n)
            ofertas.append(n_int)
            idx_t = _tramo_competencia(n_int)
            tramos[idx_t]["expedientes"] += 1
            if n_int == 1:
                oferta_unica += 1
            if f["g"] in bajas_por_g:
                bajas_tramo[idx_t].append(bajas_por_g[f["g"]])
            if (n_int >= 2 and f["oferta_min"] is not None and f["oferta_min"] > 0
                    and f["oferta_max"] is not None and f["oferta_max"] > f["oferta_min"]):
                dispersiones.append(100.0 * (f["oferta_max"] - f["oferta_min"]) / f["oferta_max"])
        if f["pyme"] is not None:
            pyme_sabidas += 1
            if f["pyme"] == 1:
                pyme_ganadas += 1
        # Solo comparable si hubo al menos 2 ofertas y se conocen adjudicación y oferta mínima.
        if (n is not None and n >= 2
                and f["oferta_min"] is not None and f["oferta_min"] > 0
                and f["imp_adj"] is not None and f["imp_adj"] > 0):
            comparables_precio += 1
            # Margen del 1 % para tolerar redondeos / IVA / céntimos.
            es_barato = f["imp_adj"] <= f["oferta_min"] * 1.01
            if es_barato:
                gana_mas_barato += 1
            else:
                gana_tecnica += 1
            if f["peso_precio"] is not None:
                cubo = tec_bajo_p if f["peso_precio"] < 60 else tec_alto_p
                cubo[1] += 1
                if not es_barato:
                    cubo[0] += 1
        if f["peso_precio"] is not None:
            pp = float(f["peso_precio"])
            pesos_precio.append(pp)
            pesos.append((pp, f["peso_tecnico"], f["peso_subjetivo"]))
            if pp >= 95:
                solo_precio += 1

    ofertas.sort()
    pesos_precio.sort()
    dispersiones.sort()

    criterios_mezcla = _mezcla_de_criterios(pesos, MINIMO_COMPETENCIA)

    baja_por_ofertas = []
    for i, (_, _, etiq) in enumerate(TRAMOS_COMPETENCIA):
        vals = sorted(bajas_tramo[i])
        baja_por_ofertas.append({
            "etiqueta": etiq,
            "comparables": len(vals),
            "baja_mediana": round(_mediana(vals), 1) if len(vals) >= 5 else None,
        })

    tecnica_por_peso = {
        "suficiente": tec_bajo_p[1] >= 5 and tec_alto_p[1] >= 5,
        "precio_bajo": {
            "total": tec_bajo_p[1], "gana_tecnica": tec_bajo_p[0],
            "pct": round(100 * tec_bajo_p[0] / tec_bajo_p[1]) if tec_bajo_p[1] else None,
        },
        "precio_alto": {
            "total": tec_alto_p[1], "gana_tecnica": tec_alto_p[0],
            "pct": round(100 * tec_alto_p[0] / tec_alto_p[1]) if tec_alto_p[1] else None,
        },
    }

    dispersion = {
        "suficiente": len(dispersiones) >= MINIMO_COMPETENCIA,
        "expedientes": len(dispersiones),
        "mediana": round(_mediana(dispersiones), 1) if len(dispersiones) >= MINIMO_COMPETENCIA else None,
        "p25": round(_percentil(dispersiones, 25), 1) if len(dispersiones) >= MINIMO_COMPETENCIA else None,
        "p75": round(_percentil(dispersiones, 75), 1) if len(dispersiones) >= MINIMO_COMPETENCIA else None,
    }

    return {
        "suficiente": len(ofertas) >= MINIMO_COMPETENCIA,
        "minimo": MINIMO_COMPETENCIA,
        "expedientes": len(ofertas),
        "mediana": _mediana_redondeada(ofertas, 1) if len(ofertas) >= MINIMO_COMPETENCIA else None,
        "p25": round(_percentil(ofertas, 25), 1) if len(ofertas) >= MINIMO_COMPETENCIA else None,
        "p75": round(_percentil(ofertas, 75), 1) if len(ofertas) >= MINIMO_COMPETENCIA else None,
        "oferta_unica": oferta_unica,
        "pct_oferta_unica": round(100 * oferta_unica / len(ofertas)) if ofertas else None,
        "tramos": tramos,
        "pyme_ganadas": pyme_ganadas,
        "pyme_sabidas": pyme_sabidas,
        "gana_mas_barato": gana_mas_barato,
        "gana_tecnica": gana_tecnica,
        "comparables_precio": comparables_precio,
        "peso_precio_mediano": _mediana_redondeada(pesos_precio, 1) if len(pesos_precio) >= MINIMO_COMPETENCIA else None,
        "solo_precio": solo_precio,
        "criterios_sabidos": len(pesos_precio),
        "criterios_mezcla": criterios_mezcla,
        "baja_por_ofertas": baja_por_ofertas,
        "tecnica_por_peso": tecnica_por_peso,
        "dispersion": dispersion,
    }


def _filas_niveles_admin(con, ambito, desde, hasta) -> list:
    """[(g, nivel_admin)] de los expedientes del rango."""
    base, params = _expedientes(ambito, desde, hasta, columnas="MAX(l.nivel_admin) AS nivel")
    return [(f["g"], f["nivel"]) for f in con.execute(f"SELECT g, nivel FROM ({base})", params)]


def _bloque_niveles_admin(con, ambito, desde, hasta) -> dict:
    """Reparto de expedientes por nivel de administración (AGE, BUNDESLAND, Local, Universidad…)."""
    cuenta: dict[str, int] = {}
    sin_nivel = 0
    for _, nivel in _filas_niveles_admin(con, ambito, desde, hasta):
        if not nivel:
            sin_nivel += 1
            continue
        cuenta[nivel] = cuenta.get(nivel, 0) + 1
    orden = sorted(cuenta.items(), key=lambda x: (-x[1], x[0]))
    return {
        "con_nivel": sum(cuenta.values()),
        "sin_nivel": sin_nivel,
        "niveles": [{"nivel": k, "expedientes": v} for k, v in orden],
    }


def _duracion_de(dur) -> tuple[float | None, str | None]:
    """Valida una duración en meses, apartando ceros/negativos y valores desproporcionados."""
    if dur is None:
        return None, "sin_dato"
    try:
        v = float(dur)
    except (TypeError, ValueError):
        return None, "sin_dato"
    if v <= 0:
        return None, "no_positiva"
    if v > DURACION_MAXIMA_CREIBLE:
        return None, "disparatada"
    return v, None


def _filas_duracion(con, ambito, desde, hasta) -> list:
    """Expedientes del rango con duración en meses y prórroga."""
    base, params = _expedientes(
        ambito, desde, hasta,
        columnas="MAX(l.duracion_meses) AS dur,"
                 " MAX(l.prorroga_meses) AS pror,"
                 " MAX(CASE WHEN l.prorroga_texto IS NOT NULL OR l.prorroga_meses > 0"
                 "           THEN 1 ELSE 0 END) AS tiene_pror",
    )
    return con.execute(f"SELECT g, dur, pror, tiene_pror FROM ({base})", params).fetchall()


def _bloque_duracion(con, ambito, desde, hasta) -> dict:
    """Cuánto duran los contratos y con qué frecuencia incluyen prórrogas."""
    filas = _filas_duracion(con, ambito, desde, hasta)
    valores: list[float] = []
    prorrogas_m: list[float] = []
    con_prorroga = 0
    no_positiva = disparatada = 0
    for f in filas:
        if f["tiene_pror"]:
            con_prorroga += 1
        if f["pror"] is not None and 0 < float(f["pror"]) <= DURACION_MAXIMA_CREIBLE:
            prorrogas_m.append(float(f["pror"]))
        d, motivo = _duracion_de(f["dur"])
        if motivo == "no_positiva":
            no_positiva += 1
        elif motivo == "disparatada":
            disparatada += 1
        elif d is not None:
            valores.append(d)
    valores.sort()
    prorrogas_m.sort()
    total = len(filas)
    excluidos = []
    if no_positiva:
        excluidos.append({"motivo": "Laufzeit null oder negativ", "expedientes": no_positiva})
    if disparatada:
        excluidos.append({"motivo": f"über {DURACION_MAXIMA_CREIBLE} Monate",
                          "expedientes": disparatada})
    return {
        "expedientes": total,
        "con_duracion": len(valores),
        "mediana_meses": _mediana_redondeada(valores, 1) if valores else None,
        "p25": round(_percentil(valores, 25), 1) if valores else None,
        "p75": round(_percentil(valores, 75), 1) if valores else None,
        "tramos": _tramos(valores, TRAMOS_DURACION),
        "con_prorroga": con_prorroga,
        "pct_prorroga": round(100 * con_prorroga / total) if total else 0,
        "mediana_prorroga_meses": _mediana_redondeada(prorrogas_m, 1) if prorrogas_m else None,
        "excluidos": excluidos,
        "suficiente": len(valores) >= MINIMO_DURACION,
        "minimo_expedientes": MINIMO_DURACION,
    }


def _filas_desiertas(con, ambito, desde, hasta) -> list[dict]:
    """Expedientes cerrados del rango clasificados en adjudicada, desierta o anulada."""
    entrada, p_entrada = _entrada_expedientes(ambito)
    filtro, p_rango = _solo_en_rango(ambito, desde, hasta)
    cerrados_set = set(ESTADOS_CERRADOS) | {ESTADO_ANULADA}
    # Por expediente: último estado según las mismas reglas que `_bloque_cartera`, más
    # adjudicatario e importe máximo de cualquiera de sus anuncios.
    rows = con.execute(
        "SELECT g, estado, adj, imp FROM ("
        f"  SELECT {_GRUPO} AS g,"
        "          FIRST_VALUE(l.estado) OVER ("
        f"            PARTITION BY {_GRUPO}"
        f"            ORDER BY l.estado = '{ESTADO_PREVIO}', l.fecha_publicacion DESC, l.id DESC"
        "          ) AS estado,"
        f"         MAX(l.adjudicatario) OVER (PARTITION BY {_GRUPO}) AS adj,"
        f"         MAX(COALESCE(l.importe_adjudicacion, l.importe_referencia))"
        f"           OVER (PARTITION BY {_GRUPO}) AS imp,"
        f"         ROW_NUMBER() OVER (PARTITION BY {_GRUPO} ORDER BY l.id DESC) AS rn"
        f"  {entrada}{filtro}"
        ") WHERE rn = 1",
        p_entrada + p_rango,
    ).fetchall()
    salida = []
    for f in rows:
        est = f["estado"] or ""
        if est not in cerrados_set:
            continue
        if est == ESTADO_ANULADA:
            clase = "anulada"
        elif est == ESTADO_RESUELTA and not (f["adj"] or "").strip():
            clase = "desierta"
        else:
            clase = "adjudicada"
        salida.append({"g": f["g"], "estado": est, "clase": clase, "imp": f["imp"]})
    return salida


def _bloque_desiertas(con, ambito, desde, hasta) -> dict:
    """Tasa de expedientes cerrados que quedan sin adjudicatario (desiertas/desistidas o anuladas)."""
    filas = _filas_desiertas(con, ambito, desde, hasta)
    adjudicadas = sum(1 for f in filas if f["clase"] == "adjudicada")
    desiertas = sum(1 for f in filas if f["clase"] == "desierta")
    anuladas = sum(1 for f in filas if f["clase"] == "anulada")
    cerrados = len(filas)
    sin_ganador = desiertas + anuladas

    por_tramo = [{"desde": 0 if i == 0 else TRAMOS_IMPORTE[i - 1],
                  "hasta": corte, "cerrados": 0, "sin_ganador": 0, "pct": 0.0}
                 for i, corte in enumerate(TRAMOS_IMPORTE)]
    por_tramo.append({"desde": TRAMOS_IMPORTE[-1], "hasta": None,
                      "cerrados": 0, "sin_ganador": 0, "pct": 0.0})
    for f in filas:
        if f["imp"] is None:
            continue
        t = por_tramo[_tramo_de(f["imp"], TRAMOS_IMPORTE)]
        t["cerrados"] += 1
        if f["clase"] != "adjudicada":
            t["sin_ganador"] += 1
    for t in por_tramo:
        t["pct"] = round(100.0 * t["sin_ganador"] / t["cerrados"], 1) if t["cerrados"] else 0.0

    return {
        "cerrados": cerrados,
        "adjudicadas": adjudicadas,
        "desiertas": desiertas,
        "anuladas": anuladas,
        "sin_ganador": sin_ganador,
        "pct_sin_ganador": round(100.0 * sin_ganador / cerrados, 1) if cerrados else 0.0,
        "por_tramo_importe": por_tramo,
        "suficiente": cerrados >= MINIMO_DESIERTAS,
        "minimo_expedientes": MINIMO_DESIERTAS,
    }


def _bloque_actividad(con, ambito: Ambito) -> dict:
    """Embudo propio del equipo sobre `revisiones` (incluidos descartados)."""
    sub, params = ambito.fichas()
    rows = con.execute(
        f"SELECT {_GRUPO} AS g,"
        " MAX(CASE r.estado"
        "       WHEN 'presentada' THEN 5"
        "       WHEN 'siguiendo' THEN 4"
        "       WHEN 'descartado' THEN 3"
        "       WHEN 'vista' THEN 2"
        "       ELSE 1 END) AS prio,"
        " MAX(CASE WHEN r.estado = 'descartado' THEN r.motivo_descarte END) AS motivo"
        f" FROM ({sub}) mm"
        " JOIN licitaciones l ON l.id = mm.lid"
        " LEFT JOIN revisiones r ON r.licitacion_id = l.id"
        " GROUP BY g",
        params,
    ).fetchall()
    mapa_prio = {5: "presentada", 4: "siguiendo", 3: "descartado", 2: "vista", 1: "nuevo"}
    cuentas = {k: 0 for k in ("nuevo", "vista", "siguiendo", "presentada", "descartado")}
    motivos: dict[str, int] = {}
    for f in rows:
        est = mapa_prio[f["prio"]]
        cuentas[est] += 1
        if est == "descartado":
            mot = (f["motivo"] or "ohne Angabe").strip()
            motivos[mot] = motivos.get(mot, 0) + 1
    return {
        "total": len(rows),
        "estados": [{"clave": k, "expedientes": cuentas[k]}
                    for k in ("presentada", "siguiendo", "vista", "nuevo", "descartado")],
        "motivos_descarte": [
            {"motivo": k, "expedientes": v}
            for k, v in sorted(motivos.items(), key=lambda x: (-x[1], x[0]))
        ],
        "siempre_a_fecha_de_hoy": True,
    }


def _bloque_comparativa_perfiles(con, ambito: Ambito, desde: str | None,
                                 hasta: str | None) -> dict | None:
    """Tabla comparativa entre perfiles (sin filtro de perfil) o referencia vs todos."""
    if ambito.mercado:
        return None
    if ambito.perfil:
        todos = Ambito(land=ambito.land)
        hoy = date.today()
        clave_todos = (_firma_de_la_base(con), todos, desde, hasta, hoy)
        if clave_todos in _MEMO:
            ref_datos = _MEMO[clave_todos]
            ref = {
                "importe_mediano": ref_datos["importes"]["mediana"],
                "baja_mediana": ref_datos["baja"]["mediana"] if ref_datos["baja"]["suficiente"] else None,
                "plazo_mediano": ref_datos["plazo"]["mediana_dias"] if ref_datos["plazo"]["suficiente"] else None,
                "ciclo_mediano": ref_datos["ciclo"]["mediana_dias"] if ref_datos["ciclo"]["suficiente"] else None,
                "ofertas_mediana": ref_datos["competencia"]["mediana"] if ref_datos["competencia"]["suficiente"] else None,
            }
        else:
            baja_t = _bloque_baja(con, todos, desde, hasta)
            plazo_t = _bloque_plazo(con, todos, desde, hasta)
            ciclo_t = _bloque_ciclo(con, todos, desde, hasta)
            comp_t = _bloque_competencia(con, todos, desde, hasta)
            ref = {
                "importe_mediano": _bloque_importes(con, todos, desde, hasta)["mediana"],
                "baja_mediana": baja_t["mediana"] if baja_t["suficiente"] else None,
                "plazo_mediano": plazo_t["mediana_dias"] if plazo_t["suficiente"] else None,
                "ciclo_mediano": ciclo_t["mediana_dias"] if ciclo_t["suficiente"] else None,
                "ofertas_mediana": comp_t["mediana"] if comp_t["suficiente"] else None,
            }
        return {"modo": "referencia", "etiqueta": "alle deine Suchprofile", "referencia": ref}

    perfiles = [r[0] for r in con.execute(
        "SELECT DISTINCT perfil FROM matches ORDER BY perfil")]
    if len(perfiles) < 2:
        return None
    viva, p_viva = _condicion_viva()
    filas = []
    for p in perfiles:
        amb_p = Ambito(perfil=p, land=ambito.land)
        base, p_base = _expedientes(amb_p, desde, hasta)
        n_exp = con.execute(f"SELECT COUNT(*) FROM ({base})", p_base).fetchone()[0]
        if not n_exp:
            continue
        ent, p_ent = _entrada_expedientes(amb_p)
        abiertas = con.execute(
            f"SELECT COUNT(DISTINCT {_GRUPO}) {ent} AND {viva}", p_ent + p_viva).fetchone()[0]
        imp = _bloque_importes(con, amb_p, desde, hasta)
        baja = _bloque_baja(con, amb_p, desde, hasta)
        plazo = _bloque_plazo(con, amb_p, desde, hasta)
        comp = _bloque_competencia(con, amb_p, desde, hasta)
        filas.append({
            "perfil": p,
            "expedientes": n_exp,
            "abiertas": abiertas,
            "importe_mediano": imp["mediana"],
            "baja_mediana": baja["mediana"] if baja["suficiente"] else None,
            "plazo_mediano": plazo["mediana_dias"] if plazo["suficiente"] else None,
            "pct_oferta_unica": comp["pct_oferta_unica"] if comp["suficiente"] else None,
        })
    if len(filas) < 2:
        return None
    filas.sort(key=lambda x: (-x["expedientes"], x["perfil"]))
    return {"modo": "tabla", "perfiles": filas}


def analitica(con: sqlite3.Connection, *, perfil: str | None = None,
              categoria: str | None = None, land: str | None = None,
              desde: str | None = None, hasta: str | None = None) -> dict:
    """Qué patrones tiene este mercado: cuándo publica, a cuánto cierra, contra quién.

    Es la pestaña que contesta a las preguntas que no son «qué hay hoy»: en qué meses hay
    que estar preparado, con qué precio se entra, cuánto tarda una licitación en decidirse
    y en qué epígrafes cae el producto. Sale del histórico, no del pipeline.

    Todo se cuenta por EXPEDIENTE (`clave_grupo`), como `contar()`: a nivel de anuncio los
    mismos datos salen un 19% más altos —2.716 expedientes contra 3.365 anuncios— y ese
    19% no es mercado, son republicaciones y adjudicaciones por lotes del mismo contrato.

    Cada bloque declara su propia cobertura (`con_importe`, `comparables`, `excluidos`,
    `sin_cpv`): los agujeros de esta base son muy distintos según la columna —el 20% de
    las adjudicaciones repite el presupuesto en lugar del precio— y un porcentaje sin
    denominador es peor que no dar el dato.

    `desde` y `hasta` son 'AAAA-MM' y acotan por el mes de PRIMERA publicación del
    expediente. Los bloques de renovaciones y de cartera los ignoran a propósito, porque
    hablan de hoy, y lo dicen con `siempre_a_fecha_de_hoy`.

    Con `categoria` se mira una temática del mercado entera (ver `Ambito`) en lugar de
    lo que traen los perfiles. Entonces no hay cartera: la cartera es tu triaje y tus
    puntuaciones, y de una temática no hay ni lo uno ni lo otro.

    Con `land` se queda en un país. Los Bundesländer solo salen si ese país es Alemania o
    si no se ha elegido ninguno.
    """
    ambito = Ambito.de(perfil, categoria, land)
    hoy = date.today()
    # Con la fecha: la evolución compara «hasta hoy», y mañana es otro día.
    clave = (_firma_de_la_base(con), ambito, desde, hasta, hoy)
    if clave in _MEMO:
        return _MEMO[clave]

    entrada, p_entrada = _entrada_expedientes(ambito)
    filtro, p_rango = _solo_en_rango(ambito, desde, hasta)
    anuncios = con.execute(
        f"SELECT COUNT(*){entrada}{filtro}", p_entrada + p_rango).fetchone()[0]
    base, p_base = _expedientes(ambito, desde, hasta)
    expedientes = con.execute(f"SELECT COUNT(*) FROM ({base})", p_base).fetchone()[0]

    datos = {
        "generado_para": {
            "perfil": ambito.perfil, "categoria": ambito.categoria, "land": ambito.land,
            "ambito": ambito.etiqueta, "mercado": ambito.mercado,
            "desde": desde, "hasta": hasta,
            "expedientes": expedientes, "anuncios": anuncios,
        },
        "calendario": _bloque_calendario(con, ambito, desde, hasta),
        "importes": _bloque_importes(con, ambito, desde, hasta),
        "baja": _bloque_baja(con, ambito, desde, hasta),
        "renovaciones": _bloque_renovaciones(con, ambito),
        "ciclo": _bloque_ciclo(con, ambito, desde, hasta),
        "cpv": _bloque_cpv(con, ambito, desde, hasta),
        "comunidades": _bloque_comunidades(con, ambito, desde, hasta),
        "paises": _bloque_paises(con, ambito, desde, hasta),
        "plazo": _bloque_plazo(con, ambito, desde, hasta),
        "procedimiento": _bloque_procedimiento(con, ambito, desde, hasta),
        "organos": _bloque_organos(con, ambito, desde, hasta),
        "adjudicatarios": _bloque_adjudicatarios(con, ambito, desde, hasta),
        "cartera": None if ambito.mercado else _bloque_cartera(con, ambito),
        "cuota": _bloque_cuota(con, ambito),
        "estacionalidad": _bloque_estacionalidad(con, ambito, desde, hasta),
        "consultas": _bloque_consultas(con, ambito),
        "incumbentes": bloque_incumbentes(con, ambito, desde, hasta),
        "competencia": _bloque_competencia(con, ambito, desde, hasta),
        "niveles_admin": _bloque_niveles_admin(con, ambito, desde, hasta),
        "duracion": _bloque_duracion(con, ambito, desde, hasta),
        "desiertas": _bloque_desiertas(con, ambito, desde, hasta),
        "actividad": None if ambito.mercado else _bloque_actividad(con, ambito),
        "comparativa_perfiles": _bloque_comparativa_perfiles(con, ambito, desde, hasta),
        "evolucion": _evolucion(con, ambito, hoy),
    }

    datos["titulares"] = _titulares(datos)

    if len(_MEMO) >= _MEMO_MAXIMO:
        _MEMO.clear()
    _MEMO[clave] = datos
    return datos
