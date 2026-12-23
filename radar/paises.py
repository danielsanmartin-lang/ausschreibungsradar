"""Los países de la aplicación: Alemania y los tres vecinos que lleva el mismo equipo.

Va aparte porque lo necesitan el conector (que habla con los códigos de tres letras de
TED), las consultas (que filtran por el de dos letras guardado en `licitaciones.land`) y
la pantalla (que lo enseña en alemán).
"""

from __future__ import annotations

ALEMANIA = "DE"

# El orden es el de los desplegables.
PAISES = {
    "DE": "Deutschland",
    "AT": "Österreich",
    "CH": "Schweiz",
    "NL": "Niederlande",
}

# Con qué nombre se guarda lo de los vecinos. No es «ted» a propósito: con ese nombre, la
# base intenta unir cada anuncio con el del servicio alemán y le busca un Bundesland (ver
# `db.fusionar_grupos_ted` y `db.heredar_bundesland_ted`), y aquí no hay ni lo uno ni lo
# otro. Aparte, así cada uno lleva su propio cursor.
FUENTE_VECINOS = "ted:nachbarn"

# Los portales nacionales: lo que se publica en un solo país, casi todo por debajo del umbral
# europeo, y que por tanto no está en TED. Suiza no tiene el suyo aquí: en simap.ch, de
# nuestros temas, apenas había nada que no trajera ya TED.
FUENTE_TENDERNED = "tenderned"
FUENTE_USP = "usp"
FUENTES_NACIONALES = (FUENTE_TENDERNED, FUENTE_USP)

# Todas las de los vecinos.
FUENTES_VECINOS = (FUENTE_VECINOS, *FUENTES_NACIONALES)

# Cómo se llaman en las listas, los desplegables y el Excel.
NOMBRES_VECINOS = {
    FUENTE_VECINOS: "TED (Österreich, Schweiz, Niederlande)",
    FUENTE_TENDERNED: "TenderNed (Niederlande)",
    FUENTE_USP: "USP (Österreich)",
}

# TED usa ISO 3166 de tres letras.
ISO3 = {"AUT": "AT", "CHE": "CH", "NLD": "NL"}

# Cuántas unidades de cada moneda son un euro. Todo lo que se suma, se ordena o se filtra
# está en euros, y Suiza publica en francos: sin convertir, o se pierde el importe o se
# hace pasar un franco por un euro. Es un cambio FIJO, el del BCE del 22-12-2026, y no el
# de cada día: con uno que se mueve, el importe de una ficha cambiaría sin que nadie la
# haya tocado. El original se guarda en `raw["importe_original"]` y la ficha lo enseña.
UNIDADES_POR_EURO = {"EUR": 1.0, "CHF": 0.9247}


def validar(land: str | None) -> str | None:
    """El código tal cual, None si no viene ninguno. ValueError si no es de los nuestros."""
    if not land:
        return None
    if land not in PAISES:
        raise ValueError(f"Unbekanntes Land: {land}")
    return land


def es_vecino(fuente: str | None) -> bool:
    return fuente in FUENTES_VECINOS
