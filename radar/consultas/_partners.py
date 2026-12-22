"""Con qué partner ir: qué partners trabajan ya con el organismo de una licitación.

Un partner que ya le ha ganado contratos a ese organismo lo conoce por dentro: es con quien
tiene sentido presentarse. Se busca en TODA la base y no solo en lo que casa con los
perfiles: lo que un integrador tiene con un ayuntamiento suele ser la red, el puesto de
trabajo o la telefonía, nada que case con «Awareness».
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from datetime import date

from .. import db
from ..model import normalizar
from ._comun import _GRUPO, _palabras_empresa, claves_partner, FIN_SQL, partners_de

# Lo de cada juego de partners, hasta que cambie la base: son medio segundo, y lo piden la
# Bandeja, cada ficha y Vencimientos.
_MEMO_PARTNERS: dict = {}
# Solo una USt-IdNr. identifica de verdad: dos letras de país y de 8 a 12 caracteres. Lo
# demás que llega en ese campo —un «HRB 20680», que se repite en cada juzgado, un número
# interno, un relleno («0», «-»)— juntaría a organismos que no tienen nada que ver.
# El «HRB 123456 B» de Berlín, sin espacios, también encajaría: se descarta aparte.
_UST_IDNR = re.compile(r"(?!HR[AB])[A-Z]{2}[0-9A-Z]{8,12}")


def ust_idnr(valor: str | None) -> str | None:
    """El identificador, sin espacios ni puntos, si tiene forma de USt-IdNr.; si no, None."""
    limpio = re.sub(r"[\s.\-/]", "", valor or "").upper()
    # Tiene que llevar cifras: «STADTKOELN» también son dos letras y ocho caracteres.
    return limpio if _UST_IDNR.fullmatch(limpio) and re.search(r"\d{2}", limpio) else None


def _firma_partners(con, partners: list) -> tuple:
    """Lo que tiene que cambiar para volver a mirar: los partners, o que haya terminado otra
    búsqueda (una adjudicación puede llegar sobre una ficha que ya estaba, sin id nuevo)."""
    return (con.execute("PRAGMA database_list").fetchone()[2], tuple(partners),
            *con.execute("SELECT (SELECT MAX(id) FROM licitaciones),"
                         "       (SELECT MAX(id) FROM busquedas),"
                         "       (SELECT MAX(terminada) FROM busquedas)").fetchone())


def _nombres_con_partner(con, partners: list) -> dict[str, list[str]]:
    """{adjudicatario tal como se publica: los partners que lleva}, de toda la base.

    Son 180.000 nombres distintos y normalizarlos uno a uno cuesta 3 s: se quitan las
    tildes de todos de una vez (0,2 s) y solo se miran de verdad los que contienen todas
    las palabras de algún partner.
    """
    nombres = [f[0] for f in con.execute(
        "SELECT DISTINCT adjudicatario FROM licitaciones WHERE adjudicatario IS NOT NULL")]
    junto = "\n".join(" ".join(n.splitlines()) for n in nombres).lower()
    llanos = "".join(c for c in unicodedata.normalize("NFD", junto)
                     if unicodedata.category(c) != "Mn").split("\n")
    palabras = [_palabras_empresa(clave).split() for clave, _ in partners]
    claves: dict = {}
    salida = {}
    for nombre, llano in zip(nombres, llanos):
        if any(all(p in llano for p in grupo) for grupo in palabras):
            suyos = partners_de(nombre, partners, claves)
            if suyos:
                salida[nombre] = suyos
    return salida


def contratos_de_partners(con: sqlite3.Connection) -> list[dict] | None:
    """Cada expediente que ha ganado un partner, solo o en UTE, una vez por partner.

    None si todavía no se puede saber: hace falta un índice que crea la primera búsqueda
    (`db.INDICES_DIFERIDOS`), y sin él serían 25 s de recorrido con la pantalla esperando.
    """
    partners = claves_partner(con)
    if not partners:
        return []
    if not db.hay_indice(con, db.INDICE_ADJUDICATARIO):
        return None
    firma = _firma_partners(con, partners)
    if firma in _MEMO_PARTNERS:
        return _MEMO_PARTNERS[firma]["contratos"]

    con_partner = _nombres_con_partner(con, partners)
    por_expediente: dict[tuple, dict] = {}
    hoy = date.today().isoformat()
    for tanda in db._por_tandas(list(con_partner)):
        for f in con.execute(
                f"""SELECT l.id, {_GRUPO} AS clave, l.objeto, l.organo, l.nif_organo,
                           l.adjudicatario, l.fecha_adjudicacion, l.fecha_publicacion,
                           COALESCE(l.importe_adjudicacion, l.importe_referencia) AS importe,
                           {FIN_SQL} AS fecha_fin
                      FROM licitaciones l
                     WHERE l.adjudicatario IN ({", ".join("?" * len(tanda))})""", tanda):
            for partner in con_partner[f["adjudicatario"]]:
                d = {**dict(f), "partner": partner,
                     "fecha": (f["fecha_adjudicacion"] or f["fecha_publicacion"] or "")[:10],
                     "vigente": bool(f["fecha_fin"] and f["fecha_fin"][:10] >= hoy)}
                previo = por_expediente.get((partner, d["clave"]))
                if previo is None or (d["fecha"], d["id"]) > (previo["fecha"], previo["id"]):
                    por_expediente[(partner, d["clave"])] = d
    contratos = sorted(por_expediente.values(), key=lambda d: (d["fecha"], d["id"]),
                       reverse=True)

    por_organo: dict[str, list[dict]] = {}
    por_nif: dict[str, list[dict]] = {}
    for d in contratos:
        por_organo.setdefault(normalizar(d["organo"] or ""), []).append(d)
        nif = ust_idnr(d["nif_organo"])
        if nif:
            por_nif.setdefault(nif, []).append(d)
    _MEMO_PARTNERS.clear()
    _MEMO_PARTNERS[firma] = {"contratos": contratos, "por_organo": por_organo,
                             "por_nif": por_nif}
    return contratos


def partners_del_organo(con: sqlite3.Connection, organo: str | None,
                        nif: str | list | None = None, *, excluir: str | None = None,
                        con_contratos: bool = True) -> list[dict] | None:
    """Los partners que ya trabajan con un organismo, el que más contratos tiene primero.

    Cuentan los del mismo órgano y los de otros órganos con su misma USt-IdNr. —dos
    servicios del mismo ayuntamiento—. `aqui` dice cuántos son del mismo órgano, porque ese
    número puede ser muy grande: el de un Land lo comparten todos sus ministerios.
    `excluir` es la clave del expediente que se mira.
    """
    if contratos_de_partners(con) is None:
        return None
    guardado = next(iter(_MEMO_PARTNERS.values()), None)
    if not guardado or not claves_partner(con):
        return []
    propio = normalizar(organo or "")
    nifs = {ust_idnr(n) for n in ([nif] if isinstance(nif, str) else (nif or []))} - {None}
    suyos = {(d["partner"], d["clave"]): d
             for lista in ([guardado["por_organo"].get(propio, [])] if propio else [])
             + [guardado["por_nif"].get(n, []) for n in nifs]
             for d in lista if d["clave"] != excluir}
    grupos: dict[str, list[dict]] = {}
    for d in suyos.values():
        grupos.setdefault(d["partner"], []).append(d)
    salida = []
    for partner, lista in grupos.items():
        lista.sort(key=lambda d: (d["fecha"], d["id"]), reverse=True)
        g = {"partner": partner, "contratos": len(lista),
             "aqui": sum(normalizar(d["organo"] or "") == propio for d in lista),
             "vigentes": sum(d["vigente"] for d in lista), "ultimo": lista[0]["fecha"] or None}
        if con_contratos:
            g["items"] = [{k: d[k] for k in ("id", "objeto", "organo", "adjudicatario",
                                             "importe", "fecha", "fecha_fin", "vigente")}
                          for d in lista]
        salida.append(g)
    salida.sort(key=lambda g: (-g["vigentes"], -g["contratos"], g["partner"]))
    return salida


def anotar_partners_organo(con: sqlite3.Connection, items: list[dict]) -> list[dict]:
    """Pone en cada tarjeta `partners_organo`, para la etiqueta «NTT DATA ya trabaja aquí»."""
    if not claves_partner(con) or not items:
        return items
    for it in items:
        it["partners_organo"] = partners_del_organo(
            con, it.get("organo"), it.get("nif_organo"),
            excluir=it.get("clave_grupo") or it.get("clave") or str(it["id"]),
            con_contratos=False)
    return items
