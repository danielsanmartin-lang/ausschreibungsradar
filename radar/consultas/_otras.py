"""Otras licitaciones: lo que queda fuera de los perfiles, con sus propios filtros."""

from __future__ import annotations

import json
import sqlite3

from .. import categorias, enlaces, paises
from ._comun import (_dias_desde, _dias_restantes, _GRUPO, _marcas_protegidos, anotar_partners,
                     DIAS_ABIERTA_SIN_PLAZO, DIAS_NUEVA, ESTADOS_PROTEGIDOS, ORDEN_POR_DEFECTO, ORDENES)
from ._bandeja import _condiciones, anotar_llego_cerrada


# --- Otras licitaciones -------------------------------------------------------


# Lo que la pestaña «Otras licitaciones» deja fuera: todo lo que ya está en la Bandeja.
#
# Por EXPEDIENTE y no por ficha. Un expediente puede tener un anuncio que casa con un
# perfil y otro que no —la corrección, un lote—: medido, 65 fichas sin coincidencia
# viven dentro de 421 expedientes que sí la tienen. Excluyendo por ficha, el mismo
# contrato saldría en las dos pestañas.
#
# Y lo que sigues o has presentado tampoco, aunque no case: también está en la Bandeja
# (ver `ESTADOS_PROTEGIDOS`). Es lo que convierte «Siguiendo» en esta pestaña en «pásalo
# a mi Bandeja», sin un botón aparte.
_FUERA_DE_LA_BANDEJA = (
    f"{_GRUPO} NOT IN (SELECT COALESCE(l2.clave_grupo, CAST(l2.id AS TEXT))"
    "                  FROM matches m2 JOIN licitaciones l2 ON l2.id = m2.licitacion_id)"
    f" AND COALESCE(r.estado, 'nuevo') NOT IN ({_marcas_protegidos})"
)

_DESDE_OTRAS = """FROM licitaciones l
              LEFT JOIN revisiones r ON r.licitacion_id = l.id"""

# Lo que PUEDE seguir abierto, sacado solo de los índices de fechas: un conjunto que contiene
# todo lo que deja pasar `_PLAZO_SIN_VENCER`, que sigue en el WHERE y es el que decide.
# Entrando por el estado había que leer 378.000 fichas, una a una y con su `raw`, para
# quedarse con 15.000: con dos años de historia, un minuto por abrir la pestaña.
_QUIZA_ABIERTAS = f"""(
    SELECT id FROM licitaciones WHERE fecha_limite_presentacion >= date('now')
    UNION
    SELECT id FROM (SELECT id FROM licitaciones WHERE fecha_limite_presentacion IS NULL
                    INTERSECT
                    SELECT id FROM licitaciones
                     WHERE fecha_publicacion IS NULL
                        OR fecha_publicacion >= date('now', '-{DIAS_ABIERTA_SIN_PLAZO} day')))"""

_DESDE_OTRAS_VIVAS = f"""FROM {_QUIZA_ABIERTAS} v
              CROSS JOIN licitaciones l ON l.id = v.id
              LEFT JOIN revisiones r ON r.licitacion_id = l.id"""

# El tipo de contrato llega como «Dienstleistungen», «Lieferleistungen» o «Bauleistungen»,
# y alguna fuente los mezcla, así que se filtra por raíces. Un contrato mixto sale en los
# dos tipos, que es justo lo que hay que ver de él.
TIPOS_CONTRATO = {
    "servicios": ("%Dienstleist%",),
    "suministros": ("%Liefer%",),
    "obras": ("%Bau%",),
}

# La urgencia de `ORDENES` desempata por puntuación, que aquí no existe: queda a NULL
# para todas y el desempate pasa al `l.id` final. «Mejor puntuación» no se ofrece.
ORDENES_OTRAS = {k: v for k, v in ORDENES.items() if k != "puntuacion"}
# «Otras» no pasa por `matches`: ahí no hay lotes que encajen, cuenta la licitación entera.
ORDENES_OTRAS["importe"] = "l.importe_referencia DESC, l.id ASC"


def _condiciones_otras(con, *, categorias_elegidas, tipo, **filtros) -> tuple[list, list]:
    """El WHERE de la pestaña: el de la Bandeja más las temáticas y el tipo."""
    where, params = _condiciones(con, **filtros)
    if filtros.get("land") and filtros["land"] != paises.ALEMANIA:
        # No quita ninguna: los vecinos vienen todos de esas fuentes. Pero `fuente` tiene índice
        # y `land` no, y con lo cerrado incluido son 14.000 fichas en vez de toda la base.
        where.append(f"l.fuente IN ({', '.join('?' * len(paises.FUENTES_VECINOS))})")
        params.extend(paises.FUENTES_VECINOS)
    if categorias_elegidas:
        trozos = []
        it = [c for c in categorias_elegidas if c != categorias.RESTO]
        if it:
            trozos.append("l.id IN (SELECT licitacion_id FROM categorias"
                          f" WHERE categoria IN ({', '.join('?' * len(it))}))")
            params.extend(it)
        if categorias.RESTO in categorias_elegidas:
            # «Lo que no es IT» y no «lo que lleva la etiqueta resto»: son lo mismo, pero
            # la lista de lo IT tiene 84.000 fichas y la del resto 620.000, y SQLite
            # materializa la lista entera antes de mirar la primera fila.
            todas = list(categorias.POR_CLAVE)
            trozos.append("l.id NOT IN (SELECT licitacion_id FROM categorias"
                          f" WHERE categoria IN ({', '.join('?' * len(todas))}))")
            params.extend(todas)
        where.append("(" + " OR ".join(trozos) + ")")
    if tipo in TIPOS_CONTRATO:
        patrones = TIPOS_CONTRATO[tipo]
        where.append("(" + " OR ".join("l.tipo_contrato LIKE ?" for _ in patrones) + ")")
        params.extend(patrones)
    elif tipo == "otros":
        todos = [p for ps in TIPOS_CONTRATO.values() for p in ps]
        where.append("NOT (" + " OR ".join("COALESCE(l.tipo_contrato, '') LIKE ?"
                                           for _ in todos) + ")")
        params.extend(todos)
    return [_FUERA_DE_LA_BANDEJA, *where], [*ESTADOS_PROTEGIDOS, *params]


def otras(
    con: sqlite3.Connection,
    *,
    categorias_elegidas: list[str] | None = None,
    busqueda: str | None = None,
    solo_vivas: bool = True,
    bundesland: str | None = None,
    land: str | None = None,
    tipo: str | None = None,
    importe_min: float | None = None,
    estado_revision: str | None = None,
    orden: str = ORDEN_POR_DEFECTO,
    limite: int = 100,
    offset: int = 0,
) -> dict:
    """Lo que el radar descarga y no casa con ningún perfil, ordenado por temáticas.

    Es casi toda la base —695.000 expedientes—, así que la consulta no puede tener la
    forma de `bandeja()`, que arrastra `l.*` por las funciones de ventana: con el
    histórico entero eso ordenaría gigas de `raw` para enseñar cien tarjetas. Aquí se
    hace en dos pasos. El primero decide qué expedientes y en qué orden con las cuatro
    columnas que hacen falta; el segundo trae la ficha completa solo de los cien de la
    página.

    Devuelve además `por_categoria`: cuántos expedientes de cada temática cumplen el
    resto de filtros, para poner la cifra en cada chip.
    """
    categorias_elegidas = [c for c in (categorias_elegidas or [])
                           if c in categorias.POR_CLAVE or c == categorias.RESTO]
    filtros = dict(estado_revision=estado_revision, solo_vivas=solo_vivas, bundesland=bundesland, land=land,
                   importe_min=importe_min, busqueda=busqueda)
    where, params = _condiciones_otras(
        con, categorias_elegidas=categorias_elegidas, tipo=tipo, **filtros)
    orden_sql = ORDENES_OTRAS.get(orden, ORDENES_OTRAS[ORDEN_POR_DEFECTO])
    entrada = _DESDE_OTRAS_VIVAS if solo_vivas else _DESDE_OTRAS

    filas = con.execute(
        f"""WITH f AS (
                SELECT l.id, {_GRUPO} AS g, l.fecha_publicacion, l.importe_referencia,
                       l.fecha_limite_presentacion
                  {entrada}
                 WHERE {" AND ".join(where)}
            )
            SELECT * FROM (
                SELECT f.id, f.importe_referencia, NULL AS puntuacion,
                       CASE
                         WHEN f.fecha_limite_presentacion IS NULL THEN 9999
                         ELSE CAST(julianday(substr(f.fecha_limite_presentacion, 1, 10))
                                   - julianday('now') AS INTEGER)
                       END AS orden_urgencia,
                       COUNT(*) OVER (PARTITION BY g) AS anuncios,
                       MIN(f.fecha_publicacion) OVER (PARTITION BY g) AS primera_publicacion,
                       ROW_NUMBER() OVER (
                           PARTITION BY g ORDER BY f.fecha_publicacion DESC, f.id DESC
                       ) AS _rn
                  FROM f
            ) l
            WHERE _rn = 1
            ORDER BY {orden_sql}
            LIMIT ? OFFSET ?""",
        [*params, limite, offset],
    ).fetchall()

    total = con.execute(
        f"SELECT COUNT(DISTINCT {_GRUPO}) {entrada} WHERE {' AND '.join(where)}",
        params,
    ).fetchone()[0]

    # Las cifras de los chips: los mismos filtros, menos el de temática. Solo cuando el
    # conjunto es manejable —lo abierto, o una búsqueda—: con el histórico entero son
    # 780.000 filas de `categorias` cruzadas una a una con su ficha, ocho segundos para
    # poner números en unos botones. Entonces los chips salen sin cifra.
    por_categoria = None
    if solo_vivas or busqueda:
        where_sin, params_sin = _condiciones_otras(
            con, categorias_elegidas=None, tipo=tipo, **filtros)
        por_categoria = {
            f["categoria"]: f["total"]
            for f in con.execute(
                f"""SELECT c.categoria, COUNT(DISTINCT {_GRUPO}) AS total
                      {entrada}
                      JOIN categorias c ON c.licitacion_id = l.id
                     WHERE {" AND ".join(where_sin)}
                     GROUP BY c.categoria""",
                params_sin,
            )
        }

    ids = [f["id"] for f in filas]
    completas = _fichas_completas(con, ids)
    items = []
    for f in filas:
        d = completas[f["id"]]
        d["anuncios"] = f["anuncios"]
        d["primera_publicacion"] = f["primera_publicacion"]
        d["dias_restantes"] = _dias_restantes(d.get("fecha_limite_presentacion"))
        dias = _dias_desde(f["primera_publicacion"])
        d["dias_desde_publicacion"] = dias
        d["es_nueva"] = dias is not None and 0 <= dias <= DIAS_NUEVA
        items.append(d)

    return {
        "total": total,
        "items": anotar_partners(con, anotar_llego_cerrada(con, enlaces.anotar(con, items))),
        "por_categoria": por_categoria,
        "clasificacion_pendiente": not categorias.al_dia(con),
    }


def _fichas_completas(con: sqlite3.Connection, ids: list[int]) -> dict[int, dict]:
    """La ficha de cada id, como la tarjeta de la bandeja la espera, con sus temáticas."""
    if not ids:
        return {}
    marcas = ", ".join("?" * len(ids))
    salida: dict[int, dict] = {}
    for f in con.execute(
        f"""SELECT l.*, COALESCE(r.estado, 'nuevo') AS estado_revision,
                   r.asignado_a, r.notas, r.motivo_descarte
              FROM licitaciones l LEFT JOIN revisiones r ON r.licitacion_id = l.id
             WHERE l.id IN ({marcas})""",
        ids,
    ):
        d = dict(f)
        d["cpv"] = (d.get("cpv") or "").split()
        try:
            d["urls_pliegos"] = json.loads(d.get("urls_pliegos") or "[]")
        except json.JSONDecodeError:
            d["urls_pliegos"] = []
        for columna in ("raw", "texto_busqueda", "texto_norm", "texto_reglas_norm"):
            d.pop(columna, None)
        d["perfil"] = None
        d["categorias"] = []
        salida[d["id"]] = d
    for f in con.execute(
        f"SELECT licitacion_id, categoria FROM categorias WHERE licitacion_id IN ({marcas})",
        ids,
    ):
        salida[f["licitacion_id"]]["categorias"].append(f["categoria"])
    orden = {c: i for i, c in enumerate([*categorias.POR_CLAVE, categorias.RESTO])}
    for d in salida.values():
        d["categorias"].sort(key=lambda c: orden.get(c, 99))
    return salida


def categorias_de(con: sqlite3.Connection, licitacion_id: int) -> list[str]:
    """Las temáticas de una ficha, en el orden en que se enseñan los chips."""
    orden = {c: i for i, c in enumerate([*categorias.POR_CLAVE, categorias.RESTO])}
    return sorted(
        (f[0] for f in con.execute(
            "SELECT categoria FROM categorias WHERE licitacion_id = ?", (licitacion_id,))),
        key=lambda c: orden.get(c, 99),
    )
