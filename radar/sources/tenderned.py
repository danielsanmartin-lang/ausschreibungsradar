"""Conector de TenderNed, el portal de contratación de los Países Bajos.

Usa la API JSON con la que funciona su propia web, sin registro. Los datos son CC0, pero no
está documentada y puede cambiar sin aviso: por eso un cambio de formato acaba en error
(`FuentePorTerminos._consultar`) y no en «nada nuevo».

- Lista: GET …/v2/publicaties?search=…&publicatieDatumVanaf=…&size=100&page=0
- Ficha: GET …/v2/publicaties/{id}
- Varias palabras sueltas se buscan con O; entre comillas, como frase. El guion separa
  palabras: «it-beveiliging» sin comillas trae todo lo que lleve «it».

**Solo se guarda lo nacional.** Lo europeo se publica también en TED, de donde ya viene
(`FuenteVecinos`). Medido con los términos de la aplicación en dos años: de los
procedimientos europeos, los únicos de nuestros temas que no estaban eran contrataciones de
personal. Lo nacional son sobre todo consultas de mercado (Marktconsultaties), que avisan
meses antes del concurso.
"""

from __future__ import annotations

import re
from datetime import date
from urllib.parse import urlencode

from .. import idiomas, net, progreso
from ..model import (ESTADO_ADJUDICADA, ESTADO_DESCONOCIDO, ESTADO_PREVIO, ESTADO_PUBLICADA,
                     ESTADO_RESUELTA, Licitacion)
from ..paises import FUENTE_TENDERNED
from . import eforms
from .por_terminos import FuentePorTerminos
from .ted import MAX_DESCRIPCION, _UUID, _recortar

API = "https://www.tenderned.nl/papi/tenderned-rs-tns/v2/publicaties"
WEB = "https://www.tenderned.nl/aankondigingen/overzicht/"
POR_PAGINA = 100

# `formType`, el mismo del eForms.
ESTADOS = {
    "consultation": ESTADO_PREVIO,
    "planning": ESTADO_PREVIO,
    "competition": ESTADO_PUBLICADA,
    "result": ESTADO_ADJUDICADA,
    # Se avisa de que se va a contratar a alguien concreto: ya no se puede ofertar.
    "dir-awa-pre": ESTADO_ADJUDICADA,
}

PROCEDIMIENTOS = {
    "OPE": "Offenes Verfahren",
    "NOP": "Nichtoffenes Verfahren",
    "OMB": "Verhandlungsverfahren mit Teilnahmewettbewerb",
    "OZB": "Verhandlungsverfahren ohne Teilnahmewettbewerb",
    "CCD": "Wettbewerblicher Dialog",
    "APM": "Sonstiges mehrstufiges Verfahren",
}

TIPOS_CONTRATO = {"D": "Dienstleistungen", "L": "Lieferleistungen", "W": "Bauleistungen"}


def _codigo(ficha: dict, campo: str) -> str:
    valor = ficha.get(campo)
    return str(valor.get("code") or "") if isinstance(valor, dict) else ""


def parsear(ficha: dict) -> Licitacion | None:
    """Una ficha nacional. None si no trae lo mínimo para enseñarla."""
    ide, titulo = ficha.get("publicatieId"), ficha.get("aanbestedingNaam")
    if not ide or not titulo:
        return None
    estado = ESTADOS.get(ficha.get("formType"), ESTADO_DESCONOCIDO)
    if ficha.get("isVroegtijdigBeeindigd") is True:
        estado = ESTADO_RESUELTA
    adjudicada = estado == ESTADO_ADJUDICADA
    publicada = str(ficha.get("publicatieDatum") or "")[:10] or None

    # Las palabras clave las escribe el comprador y van a las reglas: «phishing» sale ahí
    # más veces que en la descripción.
    claves = [str(ficha[f"trefwoord{n}"]).strip(" .\"") for n in range(1, 6)
              if ficha.get(f"trefwoord{n}")]
    descripcion = _recortar(ficha.get("opdrachtBeschrijving"), MAX_DESCRIPCION) or ""
    if claves:
        descripcion += f"\n\nTrefwoorden: {', '.join(claves)}"

    referencia = eforms.limpio(str(ficha.get("referentieNummer") or ""))
    kenmerk = ficha.get("kenmerk")
    nuts = (ficha.get("nutsCodes") or [{}])[0]
    return Licitacion(
        fuente=FUENTE_TENDERNED,
        land="NL",
        id_externo=str(ide),
        # El número de TenderNed es el mismo en todos los anuncios de una licitación.
        id_procedimiento=f"tenderned-{kenmerk}" if kenmerk else None,
        expediente=(referencia if referencia and not _UUID.match(referencia)
                    else f"TN{kenmerk or ide}"),
        organo=ficha.get("opdrachtgeverNaam"),
        objeto=titulo,
        descripcion=descripcion.strip() or None,
        cpv=[c.get("code") for c in ficha.get("cpvCodes") or []],
        procedimiento=PROCEDIMIENTOS.get(_codigo(ficha, "procedureCode")),
        tipo_contrato=TIPOS_CONTRATO.get(_codigo(ficha, "typeOpdrachtCode")),
        estado=estado,
        estado_origen=ficha.get("typePublicatie"),
        fecha_publicacion=publicada,
        # En una adjudicación viene el plazo de la licitación, que ya pasó.
        fecha_limite_presentacion=None if adjudicada else ficha.get("sluitingsDatum"),
        nuts=nuts.get("code"),
        lugar=nuts.get("omschrijving"),
        url_detalle=f"{WEB}{ide}",
        fecha_anuncio_adjudicacion=publicada if adjudicada else None,
        fecha_inicio_ejecucion=ficha.get("aanvangOpdrachtDatum"),
        fecha_fin_prevista=ficha.get("voltooiingOpdrachtDatum"),
        # Algunos compradores mandan a TED también lo nacional: con esto se reconocen
        # (`db.unir_nacionales_con_ted`).
        raw={"ted": ficha["pbNummerTed"]} if ficha.get("pbNummerTed") else {},
    )


class FuenteTenderNed(FuentePorTerminos):
    nombre = FUENTE_TENDERNED
    titulo = "Niederlande (TenderNed)"

    def __init__(self, terminos: list[str], **opciones):
        super().__init__(idiomas.ampliar(terminos, "NL"), **opciones)

    def _consultas(self) -> list[str]:
        """Las palabras sueltas caben juntas en una petición; las frases van de una en una."""
        sueltas = [t for t in self.terminos if re.fullmatch(r"\w+", t)]
        frases = [f'"{t}"' for t in self.terminos if t not in sueltas]
        return ([" ".join(sueltas)] if sueltas else []) + frases

    def _buscar(self, desde: date, hasta: date) -> dict[str, dict]:
        encontrados: dict[str, dict] = {}
        consultas = self._consultas()
        for n, consulta in enumerate(consultas, 1):
            corta = f"Suchanfrage {n} von {len(consultas)}"
            progreso.tarea(f"{self.titulo}, {corta}", corta)
            self._avance_busqueda(n, len(consultas), len(encontrados))
            pagina = 0
            while True:
                progreso.pagina()
                r = net.descargar_json(f"{API}?" + urlencode({
                    "search": consulta, "publicatieDatumVanaf": desde.isoformat(),
                    "publicatieDatumTot": hasta.isoformat(),
                    "size": POR_PAGINA, "page": pagina}))
                for p in r["content"]:
                    if p["europees"] is False:
                        encontrados[str(p["publicatieId"])] = p
                pagina += 1
                if pagina >= r["totalPages"]:
                    break
        return encontrados

    def _ficha(self, ide: str, resumen) -> Licitacion | None:
        return parsear(net.descargar_json(f"{API}/{ide}"))
