"""Siguiendo: lo que sigues o has presentado, en sus tres grupos."""

from __future__ import annotations

from datetime import date

from .. import enlaces
from ._comun import _marca_visita, _preferencia, ESTADOS_PROTEGIDOS
from ._bandeja import bandeja, contar
from ._vencimientos import _expedientes_prospeccion, _marcar_renovaciones


# --- Siguiendo -------------------------------------------------------------------
#
# Lo que sigues o has presentado, en su propia vista y en tres grupos: lo que todavía está
# en plazo, lo que ya no —de eso interesa sobre todo quién se lo llevó— y los contratos
# que sigues desde Vencimientos para llegar antes de la renovación, que van aparte porque
# no son pliegos con plazo sino contratos en curso.


def _clave_expediente(it: dict) -> str:
    return it.get("clave_grupo") or str(it["id"])


def _siguiendo_en_plazo(con) -> int:
    """Cuántos de «Siguiendo» siguen en plazo: su grupo «En plazo» más los contratos que
    sigues desde Vencimientos y aún no han vencido (o no se sabe cuándo vencen)."""
    return (sum(contar(con, solo_vivas=True, estado_revision=e) for e in ESTADOS_PROTEGIDOS)
            + _vencimientos_seguidos_vigentes(con))


def _vencimientos_seguidos_vigentes(con) -> int:
    """Los expedientes en «siguiendo» de Vencimientos que no han vencido todavía (o de
    los que no se sabe cuándo vencen). Con la misma lista que su grupo, para que el
    número y el grupo no puedan discrepar; sin nada seguido no se calcula nada."""
    if not con.execute("SELECT 1 FROM prospeccion WHERE estado = 'siguiendo' LIMIT 1").fetchone():
        return 0
    hoy = con.execute("SELECT date('now')").fetchone()[0]
    return sum(1 for e in _expedientes_prospeccion(con, None)
               if e["prospeccion"]["estado"] == "siguiendo"
               and (not e["fecha_fin"] or e["fecha_fin"][:10] >= hoy))


def vencimientos_seguidos(con) -> list[dict]:
    """Los expedientes que sigues desde Vencimientos, con su fecha de fin y su nota.

    Primero los que tienen fecha, del que vence antes al que vence después (los ya
    vencidos, arriba: son los más urgentes); al final, los que no tienen fecha.
    """
    expedientes = _expedientes_prospeccion(con, None)
    _marcar_renovaciones(expedientes)
    hoy = date.fromisoformat(con.execute("SELECT date('now')").fetchone()[0])
    seguidos = [e for e in expedientes if e["prospeccion"]["estado"] == "siguiendo"]
    for e in seguidos:
        e["dias_para_vencer"] = ((date.fromisoformat(e["fecha_fin"][:10]) - hoy).days
                                 if e["fecha_fin"] else None)
    seguidos.sort(key=lambda e: (e["fecha_fin"] is None, e["fecha_fin"] or "", e["id"]))
    return seguidos


def _adjudicacion(con, it: dict) -> dict | None:
    """Quién ganó el expediente, mirando todos sus anuncios y no solo el que se enseña.

    La tarjeta enseña el anuncio más reciente, y no siempre es el que trae el ganador: una
    corrección o un anuncio de formalización sin adjudicatario puede llegar después.
    """
    if it.get("clave_grupo"):
        donde, valor = "clave_grupo = ?", it["clave_grupo"]
    else:
        donde, valor = "id = ?", it["id"]
    fila = con.execute(
        f"""SELECT adjudicatario, importe_adjudicacion, fecha_adjudicacion
              FROM licitaciones
             WHERE {donde} AND adjudicatario IS NOT NULL
             ORDER BY fecha_adjudicacion IS NULL, fecha_adjudicacion DESC,
                      fecha_publicacion DESC, id DESC
             LIMIT 1""",
        (valor,),
    ).fetchone()
    return dict(fila) if fila else None


def siguiendo(con) -> dict:
    """Lo que sigues y lo presentado, en «en plazo» y «plazo vencido o cerradas».

    «En plazo» es la misma regla que el contador «abiertas» (estado vivo y plazo sin
    vencer, o sin fecha y de los últimos DIAS_ABIERTA_SIN_PLAZO), ordenado por lo que
    cierra antes. El resto, de la fecha límite más reciente a la más antigua, con el
    adjudicatario cuando se conoce.
    """
    en_plazo: list[dict] = []
    todas: list[dict] = []
    for estado in ESTADOS_PROTEGIDOS:
        en_plazo += bandeja(con, estado_revision=estado, solo_vivas=True, limite=1000)["items"]
        todas += bandeja(con, estado_revision=estado, solo_vivas=False, limite=1000)["items"]
    contratos = vencimientos_seguidos(con)
    # Lo que se sigue desde Vencimientos sale solo en su grupo, aunque también se haya
    # seguido su pliego en el triaje: es un contrato en curso, no un plazo vencido.
    de_vencimientos = {e["clave"] for e in contratos}
    vivos = {_clave_expediente(it) for it in en_plazo}
    vencidas = [it for it in todas if _clave_expediente(it) not in vivos
                and _clave_expediente(it) not in de_vencimientos]

    en_plazo.sort(key=lambda it: (it["dias_restantes"] is None, it["dias_restantes"] or 0))
    vencidas.sort(key=lambda it: it.get("fecha_limite_presentacion") or "", reverse=True)
    for it in vencidas:
        ganador = _adjudicacion(con, it)
        if ganador:
            it.update(ganador)
    # De una consulta o un anuncio previo lo que se espera es su pliego, no una adjudicación
    # propia: si ya ha salido, la tarjeta dice qué ha sido de él.
    for it in (*en_plazo, *vencidas):
        if it.get("licitada") in enlaces.NIVELES_FIRMES:
            it["pliego"] = enlaces.pliego_de(con, it["id"])
    return {"en_plazo": en_plazo, "vencidas": vencidas, "vencimientos": contratos,
            "total": len(en_plazo) + len(vencidas) + len(contratos)}


def _ultima_busqueda(con) -> str | None:
    """Cuándo terminó la última búsqueda que fue bien, para poder mostrarla.

    La búsqueda entera, y no la descarga de su última fuente: evaluar los perfiles viene
    después y puede llevar un par de minutos, y la barra lateral decía 09:26 donde el
    resumen que se abre al pulsarla dice 09:28. `ingest_log` cubre lo que `busquedas` no
    tiene: la que acabó con alguna fuente rota y las de antes de que existiera esa tabla.
    """
    fila = con.execute(
        """SELECT MAX(cuando) AS cuando FROM (
               SELECT MAX(terminado_en) AS cuando FROM ingest_log WHERE ok = 1
               UNION ALL
               SELECT MAX(terminada) FROM busquedas WHERE motivo = 'completa')"""
    ).fetchone()
    return fila["cuando"] if fila else None


def _ultima_visita(con) -> str | None:
    return _preferencia(con, "ultima_visita")


def _novedades(con) -> int:
    """Coincidencias que han entrado después de la última visita."""
    marca = _marca_visita(con)
    if marca is None:
        return 0
    return con.execute(
        """SELECT COUNT(DISTINCT l.id)
             FROM licitaciones l
             JOIN matches m ON m.licitacion_id = l.id
             LEFT JOIN revisiones r ON r.licitacion_id = l.id
            WHERE l.id > ?
              AND COALESCE(r.estado, 'nuevo') != 'descartado'""",
        (marca,),
    ).fetchone()[0]
