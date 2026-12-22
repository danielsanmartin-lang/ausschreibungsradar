"""«Se ha adjudicado algo que sigues»: el aviso que sale al abrir la app.

Una licitación que sigues (o en la que te has presentado) cierra el plazo y, semanas o
meses después, alguien la gana. La ficha ya lo enseñaba en «Siguiendo» (ver
`consultas.siguiendo`), pero había que ir a mirarlo. Ahora, al abrir la app, sale un
aviso con cada adjudicación nueva —quién ganó y por cuánto— que se quita con «OK».

Por expediente (`clave` = su `clave_grupo`, o el id si no tiene), igual que el triaje: el
adjudicatario puede llegar en otro anuncio del mismo expediente (la formalización, una
corrección) o en el mismo, actualizado. Por eso no sirve una marca de «el último id
visto»: muchas adjudicaciones llegan sin id nuevo. Se apunta qué adjudicatario se ha
enseñado ya de cada expediente; si cambia (una corrección, una adjudicación anulada y
vuelta a hacer), se vuelve a avisar.

Lo que ya estaba adjudicado cuando se instaló esta versión no se avisa: se apunta como
visto la primera vez (`preparar`), como hace `automatica.preparar_marca` con las
búsquedas. Y quien sigue algo que ya estaba adjudicado lo está viendo en ese momento: se
apunta como visto al seguirlo (`reconocer`).
"""

from __future__ import annotations

import json
from datetime import date, timedelta

from . import db
from .model import ESTADO_PREVIO

PREF_PREPARADO = "avisos_adjudicacion_preparados"
ESTADOS_SEGUIDOS = ("siguiendo", "presentada")


def _claves_seguidas(con, lic_id: int | None = None) -> list[str]:
    """Los expedientes con alguno de sus anuncios en «siguiendo» o «presentada»."""
    marcas = ",".join("?" * len(ESTADOS_SEGUIDOS))
    sql = f"""SELECT DISTINCT COALESCE(l.clave_grupo, CAST(l.id AS TEXT))
                FROM revisiones r JOIN licitaciones l ON l.id = r.licitacion_id
               WHERE r.estado IN ({marcas})"""
    params: list = list(ESTADOS_SEGUIDOS)
    if lic_id is not None:
        sql += " AND l.id = ?"
        params.append(lic_id)
    return [f[0] for f in con.execute(sql, params)]


def _donde(clave: str) -> tuple[str, tuple]:
    if clave.isdigit():
        # Sin `clave_grupo`, la clave es el id. Un `clave_grupo` nunca es solo cifras
        # (lleva el órgano delante), así que no se confunden.
        return "(id = ? AND clave_grupo IS NULL)", (int(clave),)
    return "clave_grupo = ?", (clave,)


def _adjudicacion(con, clave: str) -> dict | None:
    """Quién ganó el expediente y la ficha que se enseña. La misma elección de anuncio
    que `consultas._adjudicacion`: el de la adjudicación más reciente."""
    donde, params = _donde(clave)
    fila = con.execute(
        f"""SELECT id, adjudicatario, importe_adjudicacion, fecha_adjudicacion
              FROM licitaciones
             WHERE {donde} AND adjudicatario IS NOT NULL AND trim(adjudicatario) != ''
             ORDER BY fecha_adjudicacion IS NULL, fecha_adjudicacion DESC,
                      fecha_publicacion DESC, id DESC
             LIMIT 1""",
        params,
    ).fetchone()
    if not fila:
        return None
    # Título y organismo del anuncio que no es la consulta previa, si lo hay: es el que
    # tiene el título bueno.
    cara = con.execute(
        f"""SELECT id, objeto, organo, importe_referencia
              FROM licitaciones WHERE {donde}
             ORDER BY estado = '{ESTADO_PREVIO}', fecha_publicacion DESC, id DESC LIMIT 1""",
        params,
    ).fetchone()
    return {
        "clave": clave,
        "id": cara["id"],
        "objeto": cara["objeto"],
        "organo": cara["organo"],
        "importe_referencia": cara["importe_referencia"],
        "adjudicatario": fila["adjudicatario"].strip(),
        "importe_adjudicacion": fila["importe_adjudicacion"],
        "fecha_adjudicacion": fila["fecha_adjudicacion"],
    }


def _vistos(con) -> dict[str, str]:
    return {f[0]: f[1] for f in con.execute(
        "SELECT clave, adjudicatario FROM avisos_adjudicacion")}


def _apuntar(con, adjudicaciones: list[dict]) -> int:
    momento = db.ahora()
    con.executemany(
        """INSERT INTO avisos_adjudicacion (clave, adjudicatario, visto_en) VALUES (?, ?, ?)
           ON CONFLICT(clave) DO UPDATE SET adjudicatario = excluded.adjudicatario,
                                            visto_en = excluded.visto_en""",
        [(a["clave"], a["adjudicatario"], momento) for a in adjudicaciones],
    )
    return len(adjudicaciones)


# --- Lo ya enseñado ------------------------------------------------------------------
#
# Al pulsar «OK» el aviso se olvida: la adjudicación queda apuntada y la foto de los
# cambios, pisada. La vista «Hoy» enseña también lo de los últimos días, y sale de aquí.

# Cuánto se guarda. La vista mira dos semanas; el resto es margen.
DIAS_RECORDADOS = 60


def recordar(con, tipo: str, avisos: list[dict]) -> None:
    """Guarda lo que se acaba de confirmar. `tipo`: «cambio» o «adjudicacion»."""
    con.execute("DELETE FROM cambios_vistos WHERE visto_en < ?",
                ((date.today() - timedelta(days=DIAS_RECORDADOS)).isoformat(),))
    con.executemany(
        "INSERT INTO cambios_vistos (clave, licitacion_id, tipo, datos, visto_en)"
        " VALUES (?, ?, ?, ?, ?)",
        [(a["clave"], a["id"], tipo, json.dumps(a, ensure_ascii=False), db.ahora())
         for a in avisos])


def recientes(con, dias: int) -> list[dict]:
    """Lo confirmado en los últimos `dias`, lo último primero. Los cierres inminentes no:
    a los pocos días ya han cerrado, y lo que cierra tiene su propio bloque."""
    salida = []
    for f in con.execute(
            "SELECT tipo, datos, visto_en FROM cambios_vistos WHERE visto_en >= ?"
            " ORDER BY visto_en DESC, id DESC",
            ((date.today() - timedelta(days=dias)).isoformat(),)):
        aviso = {**json.loads(f["datos"]), "tipo": f["tipo"], "visto_en": f["visto_en"]}
        if f["tipo"] == "cambio":
            aviso["cambios"] = [c for c in aviso["cambios"] if c["tipo"] != "cierre_inminente"]
            if not aviso["cambios"]:
                continue
        salida.append(aviso)
    return salida


def pendientes(con) -> list[dict]:
    """Las adjudicaciones de lo que sigues que todavía no se han enseñado."""
    vistos = _vistos(con)
    salida = []
    for clave in _claves_seguidas(con):
        adj = _adjudicacion(con, clave)
        if adj and vistos.get(clave) != adj["adjudicatario"]:
            salida.append(adj)
    salida.sort(key=lambda a: a.get("fecha_adjudicacion") or "", reverse=True)
    return salida


def marcar_vistas(con, claves: list[str] | None = None) -> int:
    """«OK»: lo enseñado deja de avisarse. Sin claves, todo lo pendiente.

    Se apunta el adjudicatario que hay AHORA, no el que tenía la pantalla: si entre
    medias ha cambiado, se avisará de eso la próxima vez... salvo que haya cambiado en
    estos segundos, caso que no merece una consulta aparte.
    """
    pendiente = pendientes(con)
    if claves is not None:
        elegidas = set(claves)
        pendiente = [a for a in pendiente if a["clave"] in elegidas]
    recordar(con, "adjudicacion", pendiente)
    return _apuntar(con, pendiente)


def reconocer(con, lic_id: int) -> int:
    """Al seguir algo ya adjudicado: lo estás viendo, no hace falta avisarte luego."""
    hechas = [a for a in (_adjudicacion(con, c) for c in _claves_seguidas(con, lic_id)) if a]
    return _apuntar(con, hechas)


def preparar(con) -> int:
    """La primera vez, lo ya adjudicado cuenta como visto: se avisa de lo que llegue."""
    if db.leer_preferencia(con, PREF_PREPARADO) is not None:
        return 0
    # Sin `recordar`: lo que se ganó antes de instalar la app no ha cambiado estos días.
    n = _apuntar(con, pendientes(con))
    db.escribir_preferencia(con, PREF_PREPARADO, db.ahora())
    con.commit()
    return n
