"""Las exportaciones: el CSV de la bandeja y los Excel de cada vista."""

from __future__ import annotations

import sqlite3

from .. import paises
from ..model import (ESTADO_ADJUDICADA, ESTADO_ANULADA, ESTADO_DESCONOCIDO, ESTADO_EVALUACION,
                     ESTADO_FORMALIZADA, ESTADO_PREVIO, ESTADO_PUBLICADA, ESTADO_RESUELTA)
from ._comun import Ambito
from ._bandeja import bandeja, FUENTES_BANDEJA
from ._empresas import adjudicatarios
from ._vencimientos import (_dd_mm_aaaa, _ETIQUETA_ENCAJE, _ETIQUETA_ORIGEN_FIN,
                            _ETIQUETA_SEGUIMIENTO,
                            explicar_fin, vencimientos)
from ._siguiendo import siguiendo
from ._fichas import organismos

# Los valores internos que acaban en una celda, como los llama la pantalla.
_ETIQUETA_ESTADO = {
    ESTADO_PREVIO: "Vorinformation", ESTADO_PUBLICADA: "Veröffentlicht",
    ESTADO_EVALUACION: "In Wertung", ESTADO_ADJUDICADA: "Zuschlag erteilt",
    ESTADO_FORMALIZADA: "Vertrag geschlossen", ESTADO_RESUELTA: "Aufgehoben",
    ESTADO_ANULADA: "Zurückgezogen", ESTADO_DESCONOCIDO: "Unbekannt",
}
_ETIQUETA_REVISION = {"nuevo": "Ungeprüft", "vista": "Gesehen", "siguiendo": "Beobachtet",
                      "descartado": "Verworfen", "presentada": "Abgegeben"}
_ETIQUETA_CONFIANZA = {"alta": "Hoch", "media": "Mittel", "baja": "Niedrig"}


def _legible(etiquetas: dict, valor):
    """La etiqueta del valor, o el valor tal cual si no está en la lista."""
    return etiquetas.get(valor, valor)


def _columnas_prospeccion():
    from ..excel import ENLACE, ENTERO, EUROS, FECHA, Columna

    return [
        Columna("Endet am", FECHA, 11), Columna("Tage", ENTERO, 7),
        Columna("Art des Enddatums", ancho=14), Columna("So berechnet", ancho=46),
        Columna("Passung", ancho=9),
        Columna("Gegenstand", ancho=60), Columna("Beschreibung", ancho=60),
        Columna("Vergabestelle", ancho=40), Columna("Register-Nr. der Vergabestelle", ancho=16),
        Columna("Land", ancho=13), Columna("Bundesland", ancho=20), Columna("Bestandsanbieter", ancho=36),
        Columna("Auftragswert (€)", EUROS, 14), Columna("Laufzeit (Monate)", ENTERO, 9),
        Columna("Verlängerung", ancho=26), Columna("Angebote", ENTERO, 9),
        Columna("Zuschlag am", FECHA, 11), Columna("Erste Veröffentlichung", FECHA, 12),
        Columna("Geschäftszeichen", ancho=18), Columna("Auftragsart", ancho=17),
        Columna("Verfahrensart", ancho=22), Columna("CPV", ancho=14),
        Columna("Suchprofil", ancho=20), Columna("Quelle", ancho=22),
        Columna("Telefon der Vergabestelle", ancho=18),
        Columna("E-Mail der Vergabestelle", ancho=28),
        Columna("Danach von der Vergabestelle veröffentlicht", ancho=40),
        Columna("Neuausschreibung erwartet", ancho=18), Columna("Sicherheit", ancho=10),
        Columna("Begründung", ancho=40),
        Columna("Bearbeitung", ancho=11), Columna("Wieder anrufen am", FECHA, 13),
        Columna("Notiz", ancho=30),
        Columna("Bekanntmachung", ENLACE, 40),
    ]


def _fila_prospeccion(e: dict) -> list:
    renovacion = e.get("renovacion") or {}
    return [
        e.get("fecha_fin"), e.get("dias_para_vencer"),
        _ETIQUETA_ORIGEN_FIN.get(e.get("fin_origen"), ""), explicar_fin(e),
        _ETIQUETA_ENCAJE.get(e.get("encaje"), ""),
        e["objeto"], e.get("descripcion"), e["organo"], e.get("nif_organo"),
        paises.PAISES.get(e.get("land")), e["bundesland"],
        e["adjudicatario"], round(e["importe"], 2) if e["importe"] else None,
        round(e["duracion_meses"]) if e["duracion_meses"] else None,
        e.get("prorroga_texto"), e.get("num_ofertas"),
        e["fecha_adjudicacion"], e.get("primera_publicacion"), e.get("expediente"),
        e.get("tipo_contrato"), e.get("procedimiento"), e.get("cpv"),
        e["perfil"].replace(",", " · "), _legible(FUENTES_BANDEJA, e["fuente"]),
        e.get("organo_telefono"), e.get("organo_email"),
        (f"{renovacion['objeto']} ({_dd_mm_aaaa(renovacion.get('publicada'))})"
         if renovacion.get("objeto") else None),
        *((r["texto"], _legible(_ETIQUETA_CONFIANZA, r["confianza"]), r["motivo"]) if (r := e.get("relicitacion"))
          else (None, None, None)),
        _ETIQUETA_SEGUIMIENTO.get(e["prospeccion"]["estado"], e["prospeccion"]["estado"]),
        e["prospeccion"].get("llamar_el"), e["prospeccion"]["nota"], e["url_detalle"],
    ]


def prospeccion_excel(con: sqlite3.Connection, *, meses: int = 6, perfil: str | None = None,
                      land: str | None = None,
                      ver_descartados: bool = False, q: str | None = None,
                      solo_partners: bool = False, orden: str = "fecha") -> bytes:
    """La lista de Vencimientos en un `.xlsx`: la ventana elegida, lo vencido hace poco, lo
    que no tiene fecha y lo de encaje dudoso, cada cosa en su hoja y entera, sin el recorte
    de la pantalla.
    Con `q` o `solo_partners`, solo lo que se ve en pantalla."""
    from ..excel import Hoja, libro

    v = vencimientos(con, meses=meses, perfil=perfil, land=land, limite=100_000,
                     ver_descartados=ver_descartados, q=q, solo_partners=solo_partners,
                     orden=orden, limite_apartados=None)
    columnas = _columnas_prospeccion()
    hojas = [
        Hoja(f"Enden in {meses} Monat{'' if meses == 1 else 'en'}", columnas,
             [_fila_prospeccion(e) for e in v["items"]]),
        Hoja(f"Abgelaufen ({v['meses_vencidos']} Monate)", columnas,
             [_fila_prospeccion(e) for e in v["vencidos"]]),
        Hoja("Ohne Datum", columnas, [_fila_prospeccion(e) for e in v["sin_fecha"]]),
        Hoja("Fragliche Passung", columnas, [_fila_prospeccion(e) for e in v["dudosos"]]),
    ]
    return libro(hojas)


def para_csv(con: sqlite3.Connection, **filtros) -> tuple[list[str], list[list]]:
    filtros.setdefault("limite", 100000)
    datos = bandeja(con, **filtros)
    # Las dos partes de la lista, en el mismo orden que la pantalla: `sort` es estable.
    datos["items"].sort(key=lambda it: it["dudosa"])
    columnas = [
        "perfil", "dudosa", "puntuacion", "estado_revision", "dias_restantes", "organo", "objeto",
        "importe_referencia", "fecha_limite_presentacion", "fecha_publicacion", "estado",
        "procedimiento", "land", "bundesland", "expediente", "cpv", "fuente", "url_detalle", "motivo",
        "adjudicatario", "notas",
    ]
    filas = []
    for item in datos["items"]:
        filas.append([
            " ".join(item[c]) if isinstance(item.get(c), list) else item.get(c, "")
            for c in columnas
        ])
    return columnas, filas


_CABECERAS_CSV = {
    "perfil": "Suchprofil", "dudosa": "Passung", "puntuacion": "Punkte", "estado_revision": "Bearbeitungsstatus",
    "dias_restantes": "Tage bis Fristende", "organo": "Vergabestelle", "objeto": "Gegenstand",
    "importe_referencia": "Auftragswert (€)", "fecha_limite_presentacion": "Angebotsfrist",
    "fecha_publicacion": "Veröffentlicht am", "estado": "Status",
    "procedimiento": "Verfahrensart", "land": "Land", "bundesland": "Bundesland",
    "expediente": "Geschäftszeichen", "cpv": "CPV", "fuente": "Quelle",
    "url_detalle": "Bekanntmachung", "motivo": "Warum dieser Treffer",
    "adjudicatario": "Auftragnehmer", "notas": "Notizen",
}
_VALORES_CSV = {"dudosa": {True: "fraglich", False: ""}, "estado_revision": _ETIQUETA_REVISION, "estado": _ETIQUETA_ESTADO,
                "fuente": FUENTES_BANDEJA, "land": paises.PAISES}


def csv_legible(columnas: list[str], filas: list[list]) -> tuple[list[str], list[list]]:
    """Lo que devuelve `para_csv`, con las cabeceras y los valores internos como los llama
    la pantalla. Aparte, para que quien use `para_csv` busque las columnas por su clave."""
    mapas = [_VALORES_CSV.get(c, {}) for c in columnas]
    return ([_CABECERAS_CSV.get(c, c) for c in columnas],
            [[_legible(m, v) if m else v for m, v in zip(mapas, fila)] for fila in filas])


def _criterios_texto(item: dict) -> str:
    pp, pt = item.get("peso_precio"), item.get("peso_tecnico")
    if pp is None and pt is None:
        return ""
    partes = []
    if pp is not None:
        partes.append(f"Preis {round(pp)} %")
    if pt is not None and pt > 0:
        partes.append(f"Qualität {round(pt)} %")
    return " · ".join(partes)


def _columnas_bandeja_excel():
    from ..excel import ENLACE, ENTERO, EUROS, FECHA, Columna

    return [
        Columna("Suchprofil", ancho=22), Columna("Bearbeitungsstatus", ancho=14),
        Columna("Tage bis Fristende", ENTERO, 10), Columna("Angebotsfrist", FECHA, 12),
        Columna("Veröffentlicht am", FECHA, 12), Columna("Gegenstand", ancho=56),
        Columna("Vergabestelle", ancho=38), Columna("Verwaltungsebene", ancho=22),
        Columna("Land", ancho=13), Columna("Bundesland", ancho=20), Columna("Auftragswert (€)", EUROS, 14),
        Columna("Zuschlagskriterien", ancho=24), Columna("Angebote", ENTERO, 9),
        Columna("Status", ancho=17), Columna("Verfahrensart", ancho=22),
        Columna("Geschäftszeichen", ancho=18), Columna("CPV", ancho=16),
        Columna("Auftragnehmer", ancho=30), Columna("Zuschlagswert (€)", EUROS, 15),
        Columna("Verlängerung", ancho=24), Columna("Quelle", ancho=22),
        Columna("Warum dieser Treffer", ancho=36), Columna("Notizen", ancho=30),
        Columna("Bekanntmachung", ENLACE, 40),
    ]


def _fila_bandeja_excel(it: dict) -> list:
    imp = it.get("importe_lotes") if it.get("importe_lotes") is not None else it.get("importe_referencia")
    return [
        (it.get("perfil") or "").replace(",", " · "),
        _legible(_ETIQUETA_REVISION, it.get("estado_revision")),
        it.get("dias_restantes"),
        it.get("fecha_limite_presentacion"),
        it.get("primera_publicacion") or it.get("fecha_publicacion"),
        it.get("objeto"),
        it.get("organo"),
        it.get("nivel_admin"),
        paises.PAISES.get(it.get("land")),
        it.get("bundesland"),
        round(imp, 2) if imp else None,
        _criterios_texto(it),
        it.get("num_ofertas"),
        _legible(_ETIQUETA_ESTADO, it.get("estado")),
        it.get("procedimiento"),
        it.get("expediente"),
        " ".join(it.get("cpv") or []) if isinstance(it.get("cpv"), list) else it.get("cpv"),
        it.get("adjudicatario"),
        round(it["importe_adjudicacion"], 2) if it.get("importe_adjudicacion") else None,
        it.get("prorroga_texto"),
        _legible(FUENTES_BANDEJA, it.get("fuente")),
        it.get("motivo"),
        it.get("notas"),
        it.get("url_detalle"),
    ]


def bandeja_excel(con: sqlite3.Connection, **filtros) -> bytes:
    """Exporta la Bandeja con los mismos filtros aplicados en un `.xlsx` nativo: la lista en
    una hoja y las dudosas en otra, como en pantalla. Entre las dos están todas."""
    from ..excel import Hoja, libro

    filtros.setdefault("limite", 100_000)
    datos = bandeja(con, **filtros)
    return libro([
        Hoja(nombre, _columnas_bandeja_excel(),
             [_fila_bandeja_excel(it) for it in datos["items"] if it["dudosa"] == dudosa])
        for nombre, dudosa in (("Posteingang", False), ("Fragliche Passung", True))
    ])


def siguiendo_excel(con: sqlite3.Connection) -> bytes:
    """Exporta «Siguiendo» en un `.xlsx` con tres hojas: en plazo, cerradas y vencimientos."""
    from ..excel import Hoja, libro

    s = siguiendo(con)
    cols_lic = _columnas_bandeja_excel()
    cols_ven = _columnas_prospeccion()
    return libro([
        Hoja("Laufend", cols_lic, [_fila_bandeja_excel(it) for it in s["en_plazo"]]),
        Hoja("Abgelaufen oder beendet", cols_lic, [_fila_bandeja_excel(it) for it in s["vencidas"]]),
        Hoja("Beobachtete Vertragsenden", cols_ven, [_fila_prospeccion(e) for e in s["vencimientos"]]),
    ])


def organismos_excel(con: sqlite3.Connection, *, ambito: Ambito | None = None,
                     q: str | None = None) -> bytes:
    """Exporta el ranking de Organismos filtrado a `.xlsx`."""
    from ..excel import ENTERO, FECHA, Columna, Hoja, libro

    d = organismos(con, ambito=ambito, q=q, limite=100_000)
    cols = [
        Columna("Vergabestelle", ancho=46), Columna("Übergeordnete Stelle", ancho=34),
        Columna("Verwaltungsebene", ancho=24), Columna("Vorgänge", ENTERO, 12),
        Columna("Laufend", ENTERO, 10), Columna("Mit Zuschlag", ENTERO, 12),
        Columna("Letzte Veröffentlichung", FECHA, 14),
    ]
    filas = [
        [o["organo"], o.get("organo_padre"), o.get("nivel_admin"),
         o["expedientes"], o["abiertos"], o["adjudicados"], o.get("ultimo")]
        for o in d["items"]
    ]
    return libro([Hoja("Vergabestellen", cols, filas)])


def adjudicatarios_excel(con: sqlite3.Connection, *, ambito: Ambito | None = None,
                         q: str | None = None) -> bytes:
    """Exporta el ranking de Adjudicatarios filtrado a `.xlsx`."""
    from ..excel import ENTERO, EUROS, Columna, Hoja, libro

    d = adjudicatarios(con, ambito=ambito, q=q, limite=100_000)
    cols = [
        Columna("Unternehmen", ancho=46), Columna("Auch bekannt als", ancho=30),
        Columna("Register-Nr.", ancho=16),
        Columna("Aufträge", ENTERO, 11), Columna("Auftragswert (€)", EUROS, 15),
        Columna("Verschiedene Vergabestellen", ENTERO, 14),
    ]
    filas = [
        [e["empresa"], e.get("conocida_por"), " · ".join(e.get("nifs") or []),
         e["contratos"], round(e["importe"], 2) if e.get("importe") else None,
         e["organos"]]
        for e in d["items"]
    ]
    return libro([Hoja("Auftragnehmer", cols, filas)])
