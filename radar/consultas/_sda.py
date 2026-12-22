"""Los sistemas dinámicos de adquisición (SDA) de ciberseguridad que siguen admitiendo
empresas.

Un SDA no es un concurso: es una lista de proveedores en la que se puede pedir entrar
mientras esté vigente, años a veces. Los contratos que salen de él solo los ven los que ya
están dentro. Por eso importan, y por eso no se veían: en la Bandeja solo entra lo que casa
con los perfiles, y uno de «suministros y soluciones de ciberseguridad» no nombra ni la
concienciación ni el correo.

No es una lista escrita a mano: sale de la base de cada uno con la misma regla, así que la
tienen todos los que instalan la app, y un SDA nuevo aparece solo en cuanto se publica.
Entran los que siguen vigentes y son de la temática «Ciberseguridad» (`categorias.py`), y
los que casan con algún perfil.

Lo que se decide —pedir entrar, ya dentro, descartado— es el triaje de siempre
(`revisiones`): seguirlo lo lleva a Siguiendo, con sus avisos de cambios.
"""

from __future__ import annotations

import json
import re
import sqlite3

from .. import categorias
from ..matching import LARGO_TITULO_ENCAJE
from ..model import ESTADO_ANULADA, normalizar
from ._bandeja import _tarjetas
from ._comun import _GRUPO

TEMATICA_SDA = "ciberseguridad"
# Por qué está en la lista, de lo que más dice a lo que menos.
SDA_PROPIO, SDA_LOTE, SDA_OBJETO = "propio", "lote", "objeto"
SDA_PERFIL, SDA_CPV = "perfil", "cpv"
_ORDEN_MOTIVO = {m: i for i, m in enumerate(
    (SDA_PROPIO, SDA_LOTE, SDA_OBJETO, SDA_PERFIL, SDA_CPV))}
# Los trozos de un objeto que es una lista: «-Switches -Equipamiento de ciberseguridad».
_TROZOS = re.compile(r"\s[-–•·]\s?|[.;:,\n]")


def _anuncios_sda(con) -> dict[str, list]:
    """{clave: sus anuncios}, de los expedientes SDA vigentes de la temática o de un perfil.

    El `CROSS JOIN` obliga a entrar por la temática y por `matches`, unos miles de filas: sin
    él, SQLite podía recorrer la tabla entera buscando `sda = 1`, que no tiene índice.
    """
    claves = {f[0] for f in con.execute(
        f"""SELECT {_GRUPO} FROM (
                SELECT licitacion_id AS lid FROM categorias WHERE categoria = ?
                UNION SELECT licitacion_id FROM matches) x
             CROSS JOIN licitaciones l ON l.id = x.lid
             WHERE l.sda = 1""", (TEMATICA_SDA,))}
    grupos: dict[str, list] = {}
    for clave in claves:
        donde, valor = (("l.clave_grupo = ?", clave) if not clave.isdigit()
                        else ("l.id = ? AND l.clave_grupo IS NULL", int(clave)))
        filas = con.execute(
            f"""SELECT l.id, l.estado, l.objeto, l.descripcion, l.cpv, l.raw,
                       l.fecha_publicacion, l.fecha_limite_presentacion,
                       EXISTS (SELECT 1 FROM matches m WHERE m.licitacion_id = l.id) AS casa
                  FROM licitaciones l WHERE {donde}
                 ORDER BY l.fecha_publicacion DESC, l.id DESC""", (valor,)).fetchall()
        grupos[clave] = filas
    return grupos


def _por_que(anuncios) -> dict:
    """Qué tiene de ciberseguridad: el título, unos lotes o partes concretas (en `lotes`),
    tus perfiles o un CPV.

    El título es su principio: algunas plataformas meten en él la lista entera de lo que
    compran, y el de «material de red y televisores» de Navantia, que nombra un «Equipamiento
    de ciberseguridad» en la línea catorce, no es un SDA de ciberseguridad.
    """
    regla = categorias.POR_CLAVE[TEMATICA_SDA]
    if any(regla.casa(normalizar((a["objeto"] or "")[:LARGO_TITULO_ENCAJE]), [])
           for a in anuncios):
        return {"motivo": SDA_PROPIO, "lotes": []}
    lotes: list[str] = []
    for a in anuncios:
        try:
            datos = json.loads(a["raw"] or "{}")
        except ValueError:
            continue
        for lote in (datos.get("lotes") if isinstance(datos, dict) else None) or []:
            nombre = " ".join(str(lote.get("nombre") or lote.get("descripcion") or "").split())
            if nombre and nombre not in lotes and regla.casa(normalizar(nombre), []):
                lotes.append(nombre)
        if lotes:
            break
    if lotes:
        return {"motivo": SDA_LOTE, "lotes": lotes}
    for a in anuncios:
        partes = [" ".join(t.split()) for t in _TROZOS.split(a["objeto"] or "")]
        partes = [t for t in dict.fromkeys(partes) if t and regla.casa(normalizar(t), [])]
        if partes:
            return {"motivo": SDA_OBJETO, "lotes": partes}
    if any(a["casa"] for a in anuncios):
        return {"motivo": SDA_PERFIL, "lotes": []}
    return {"motivo": SDA_CPV, "lotes": []}


def sda_vigentes(con: sqlite3.Connection) -> list[dict]:
    """Los SDA de ciberseguridad abiertos, como tarjetas de la Bandeja, con `sda_motivo`,
    `sda_lotes` y `admite_hasta`.

    Primero los que son de ciberseguridad por su título; después, los que la tienen en
    algún lote. Dentro de cada grupo, el que antes deja de admitir empresas.
    """
    hoy = con.execute("SELECT date('now')").fetchone()[0]
    expedientes = []
    for anuncios in _anuncios_sda(con).values():
        if any(a["estado"] == ESTADO_ANULADA for a in anuncios):
            continue
        hasta = max((a["fecha_limite_presentacion"] or "" for a in anuncios), default="")
        if hasta[:10] < hoy:
            continue
        publicadas = [a["fecha_publicacion"] for a in anuncios if a["fecha_publicacion"]]
        # La ficha que se enseña es la que dice hasta cuándo: un anuncio posterior de TED
        # sin fecha dejaría la tarjeta en «sin plazo».
        cara = next(a for a in anuncios if a["fecha_limite_presentacion"] == hasta)
        expedientes.append({"id": cara["id"], "anuncios": len(anuncios), "hasta": hasta,
                            "primera_publicacion": min(publicadas, default=None),
                            **_por_que(anuncios)})
    por_id = {e["id"]: e for e in expedientes}
    expedientes.sort(key=lambda e: (_ORDEN_MOTIVO[e["motivo"]], e["hasta"], e["id"]))
    items = _tarjetas(con, expedientes)
    for it in items:
        e = por_id[it["id"]]
        it.update(sda_motivo=e["motivo"], sda_lotes=e["lotes"], admite_hasta=e["hasta"])
    return items


def sda_sin_decidir(items: list[dict]) -> int:
    """Los que nadie ha mirado: ni seguidos, ni dentro, ni descartados."""
    return sum(it["estado_revision"] in ("nuevo", "vista") for it in items)
