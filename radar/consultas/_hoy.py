"""La vista «Hoy»: lo que hay que hacer, en vez de lo que hay.

La app abría en la Bandeja, que ordena por plazo: en la base real, un solo expediente
abierto, y era un SDA de 2022. Lo que decide el día está repartido por las demás vistas, y
esto lo junta: a quién hay que llamar, qué se espera que salga ya, qué ha cambiado en lo
que sigues, qué cierra pronto y qué merece mirarse de lo que aún no has mirado. No calcula
nada propio: cada bloque sale de la misma función que su vista, para que las dos digan lo
mismo.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from .. import avisos_adjudicacion, avisos_cambios, avisos_llamadas
from ._bandeja import bandeja, contar, DUDOSAS_APARTE, SDA_SIN
from ._comun import ESTADOS_PROTEGIDOS
from ._partners import anotar_partners_organo
from ._sda import sda_sin_decidir, sda_vigentes
from ._siguiendo import _novedades

# Lo que cierra en estos días: lo que sigues y lo que está sin mirar.
DIAS_CIERRAN = 14
# De lo que está sin mirar, cuántas de las que mejor encajan.
MEJORES_SIN_REVISAR = 5
# Cuánto se queda a la vista un cambio después de haber pulsado «OK» en el aviso.
DIAS_CAMBIOS = 14


def _relicitaciones_de_hoy(con, hoy: date) -> tuple[list[dict], list[dict]]:
    """(las que se abren ya, las que van con retraso), con su contacto.

    La misma regla que el aviso al abrir (`relicitacion.pendientes`), sin olvidar lo que ya
    se enseñó: que se haya leído el aviso no quiere decir que se haya llamado. Lo que tiene
    día para volver a llamar no sale: ya está decidido cuándo.

    De confianza baja —solo el fin del contrato menos unos meses— entran las que van con
    retraso y tienen el contrato todavía en vigor: el pliego tenía que haber salido y no ha
    salido, y al incumbente le quedan semanas. Con las de contrato ya
    acabado serían 70 en vez de 18, y la mayoría de hace medio año.
    """
    from .. import relicitacion

    expedientes = [e for e in relicitacion._para_avisar(con)
                   if not e["prospeccion"].get("llamar_el")]
    relicitacion.anotar(con, expedientes, hoy)
    ahora, retrasadas = [], []
    for e in expedientes:
        r = e.get("relicitacion")
        if not r:
            continue
        baja = r["confianza"] == relicitacion.BAJA
        if r["retrasada"]:
            if not baja or (e["fecha_fin"] or "")[:10] >= hoy.isoformat():
                retrasadas.append(e)
        elif not baja and r["dias_para_abrir"] <= relicitacion.DIAS_AVISO_ANTES:
            ahora.append(e)
    # Primero lo que se sabe con más seguridad; dentro de eso, lo que se espera antes. De
    # las retrasadas, la más reciente: la que lleva dos años sin salir puede no salir nunca.
    orden = {relicitacion.ALTA: 0, relicitacion.MEDIA: 1}
    ahora.sort(key=lambda e: (orden.get(e["relicitacion"]["confianza"], 2),
                              e["relicitacion"]["desde"], e["id"]))
    retrasadas.sort(key=lambda e: (e["relicitacion"]["hasta"], e["id"]), reverse=True)
    retrasadas.sort(key=lambda e: orden.get(e["relicitacion"]["confianza"], 2))
    anotar_partners_organo(con, ahora + retrasadas)
    return ahora, retrasadas


def _sin_revisar(con) -> tuple[list[dict], list[dict]]:
    """(las que cierran en `DIAS_CIERRAN`, las que mejor encajan de las demás) de lo que
    está en plazo y nadie ha mirado.

    La vista solo miraba los plazos de lo que sigues, y decía «0 plazos en 14 días» con
    seis licitaciones en la Bandeja a punto de cerrar: quien aún no sigue nada es a quien
    más falta le hace. Las dos listas no repiten ninguna.

    Sin las dudosas, que en la Bandeja van aparte, y sin los sistemas dinámicos: lo suyo no
    es un plazo para presentarse, y tienen su propia cifra.
    """
    comun = dict(estado_revision="nuevo", solo_vivas=True, sda=SDA_SIN,
                 dudosas=DUDOSAS_APARTE)
    cierran = bandeja(con, **comun, cierran_en_dias=DIAS_CIERRAN, orden="urgencia",
                      limite=100)["items"]
    vistas = {it["id"] for it in cierran}
    mejores = bandeja(con, **comun, orden="puntuacion",
                      limite=MEJORES_SIN_REVISAR + len(vistas))["items"]
    return cierran, [it for it in mejores if it["id"] not in vistas][:MEJORES_SIN_REVISAR]


def hoy(con: sqlite3.Connection, dia: date | None = None) -> dict:
    """Todo lo que enseña la vista, en una sola llamada."""
    dia = dia or date.today()
    ahora, retrasadas = _relicitaciones_de_hoy(con, dia)
    cierran = [it for estado in ESTADOS_PROTEGIDOS
               for it in bandeja(con, estado_revision=estado, solo_vivas=True,
                                 cierran_en_dias=DIAS_CIERRAN, limite=100)["items"]]
    cierran.sort(key=lambda it: (it["dias_restantes"] or 0, it["id"]))
    cierran_sin_revisar, mejores = _sin_revisar(con)
    sistemas = sda_vigentes(con)
    return {
        "llamadas": avisos_llamadas.proximas(con, hoy=dia),
        "llamadas_despues": con.execute(
            "SELECT COUNT(*) FROM prospeccion WHERE llamar_el > date(?, ?)"
            " AND estado != 'descartado'",
            (dia.isoformat(), f"+{avisos_llamadas.DIAS_VISTA} days")).fetchone()[0],
        "relicitaciones": ahora,
        "retrasadas": retrasadas,
        # Lo que aún no se ha confirmado con «OK» y lo de las dos últimas semanas.
        "cambios": avisos_cambios.pendientes(con, hoy=dia),
        "adjudicaciones": avisos_adjudicacion.pendientes(con),
        "recientes": avisos_adjudicacion.recientes(con, DIAS_CAMBIOS),
        "dias_cambios": DIAS_CAMBIOS,
        "cierran": cierran,
        "cierran_sin_revisar": cierran_sin_revisar,
        "dias_cierran": DIAS_CIERRAN,
        "mejores_sin_revisar": mejores,
        "sda_sin_decidir": sda_sin_decidir(sistemas),
        "sda_total": len(sistemas),
        "novedades": _novedades(con),
        "por_revisar": contar(con, solo_vivas=True, estado_revision="nuevo"),
    }
