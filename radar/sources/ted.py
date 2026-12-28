"""Conector de TED (Tenders Electronic Daily), la publicación oficial de la UE.

Usa la Search API v3, que no requiere autenticación. Detalles que cuestan tiempo
descubrir y que conviene no volver a averiguar:

- Endpoint: POST https://api.ted.europa.eu/v3/notices/search
- El parámetro `scope` REDUCE la lista de campos admitidos (con `scope: ACTIVE`
  casi todos dan HTTP 400). Se omite a propósito.
- No existe parámetro `sort`; el orden se controla acotando `publication-date`.
- Las fechas en expert search van sin guiones: `publication-date>=20240101`.
- `notice-title` y `buyer-name` son diccionarios por idioma (`deu`, `eng`, ...) y
  sus valores son listas.
- Máximo 250 resultados por página y 15.000 por consulta.

TED se solapa casi del todo con el Bekanntmachungsservice, que es quien le envía lo de
encima del umbral europeo. Por eso viene desactivado: se mantiene como red de seguridad y
para comprobar la cobertura (`radar.py ingest --fuente ted`).

Eso vale para Alemania. Para **Austria, Suiza y los Países Bajos** TED es la fuente, no el
respaldo: es el único sitio donde los tres publican con el mismo formato. De eso se
encarga `FuenteVecinos`, que sí viene activada. Lo que no llega al umbral europeo no está
en TED, y por tanto tampoco aquí.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, timedelta
from typing import Callable, Iterator

from .. import idiomas, net, progreso
from ..model import (
    ESTADO_ADJUDICADA, ESTADO_DESCONOCIDO, ESTADO_EVALUACION, ESTADO_PREVIO,
    ESTADO_PUBLICADA, ESTADO_RESUELTA, Licitacion, duracion_a_meses, titulo_util_ted,
)
from ..paises import FUENTE_VECINOS, ISO3, PAISES, UNIDADES_POR_EURO
from . import eforms
from .base import bundesland_desde_nuts

log = logging.getLogger(__name__)

URL = "https://api.ted.europa.eu/v3/notices/search"
POR_PAGINA = 250
MAX_CAMPOS_POR_PAGINA = 10_000
MAX_RESULTADOS = 15000

CAMPOS = [
    "publication-number", "notice-identifier", "notice-title", "description-proc",
    "description-lot", "buyer-name", "buyer-country", "classification-cpv",
    "publication-date", "dispatch-date", "deadline-receipt-request", "procedure-type",
    "contract-nature", "notice-type", "total-value", "estimated-value-proc",
    "estimated-value-cur-proc", "winner-name", "winner-decision-date", "links",
    # Duración: viene por lote y en listas paralelas valor/unidad. Solo la trae
    # alrededor del 25% de los avisos, así que es un extra, no algo con lo que contar.
    "duration-period-value-lot", "duration-period-unit-lot",
]


# Lo que se pide además para los vecinos. Para Alemania sobra: lo da el servicio alemán.
CAMPOS_VECINOS = CAMPOS + [
    # El mismo en todos los anuncios de un procedimiento: es lo que los agrupa sin heurística.
    "procedure-identifier", "internal-identifier-proc",
    "title-proc", "identifier-lot", "title-lot",
    "total-value-cur", "result-value-notice", "result-value-cur-notice",
    "tender-value", "tender-value-cur",
    "estimated-value-lot", "estimated-value-cur-lot",
    "winner-identifier", "winner-selection-status", "contract-conclusion-date",
    "received-submissions-type-code", "received-submissions-type-val",
    "contract-duration-start-date-lot", "contract-duration-end-date-lot",
    "buyer-city", "buyer-email", "buyer-internet-address", "buyer-country-sub",
    "buyer-legal-type", "document-url-lot",
]


def _duracion(aviso: dict) -> float | None:
    """Duración del contrato en meses, la más larga de sus lotes.

    `duration-period-value-lot` y `duration-period-unit-lot` son listas paralelas, una
    entrada por lote. Se toma la mayor porque es la que marca cuándo queda libre el
    contrato. Cuando falta la unidad se asume meses: es la unidad de la gran mayoría
    de los avisos, y asumir días convertiría un contrato de 2 años en 24 días.
    """
    valores = aviso.get("duration-period-value-lot")
    if not valores:
        return None
    if not isinstance(valores, list):
        valores = [valores]
    unidades = aviso.get("duration-period-unit-lot") or []
    if not isinstance(unidades, list):
        unidades = [unidades]

    meses = []
    for i, valor in enumerate(valores):
        unidad = unidades[i] if i < len(unidades) else (unidades[0] if unidades else None)
        convertido = duracion_a_meses(valor, unidad)
        if convertido:
            meses.append(convertido)
    return max(meses) if meses else None

# TED responde en inglés aunque se pidan los textos en alemán. Se traduce lo que
# se muestra en la bandeja para no mezclar idiomas en la misma columna.
PROCEDIMIENTOS = {
    "open": "Offenes Verfahren",
    "restricted": "Nichtoffenes Verfahren",
    "neg-w-call": "Verhandlungsverfahren mit Teilnahmewettbewerb",
    "neg-wo-call": "Verhandlungsverfahren ohne Teilnahmewettbewerb",
    "comp-dial": "Wettbewerblicher Dialog",
    "innovation": "Innovationspartnerschaft",
    "comp-tend": "Wettbewerbliches Vergabeverfahren (Art. 5 Abs. 3 VO 1370/2007)",
    "oth-mult": "Sonstiges mehrstufiges Verfahren",
    "oth-single": "Sonstiges einstufiges Verfahren",
    "negotiated": "Verhandlungsverfahren",
}

TIPOS_CONTRATO = {
    "services": "Dienstleistungen",
    "supplies": "Lieferleistungen",
    "works": "Bauleistungen",
    "combined": "Gemischt",
}


def _traducir(valor: str | None, tabla: dict) -> str | None:
    if not valor:
        return None
    partes = [tabla.get(p.strip(), p.strip()) for p in valor.split(" · ")]
    return " · ".join(dict.fromkeys(partes))


# notice-type -> estado normalizado. Los tipos de TED son muchos; se agrupan por
# prefijo, que es lo que distingue anuncio previo / licitación / adjudicación.
def _estado(notice_type: str | None) -> str:
    if not notice_type:
        return ESTADO_DESCONOCIDO
    t = notice_type.lower()
    # `pmc` es la consulta preliminar de mercado; los Países Bajos publican muchas.
    if t.startswith(("pin", "pmc")) or "prior" in t:
        return ESTADO_PREVIO
    if t.startswith("can") or "award" in t or t.startswith("car"):
        return ESTADO_ADJUDICADA
    if t.startswith("cn") or t.startswith("subco") or "competition" in t:
        return ESTADO_PUBLICADA
    return ESTADO_DESCONOCIDO


def _idioma(valor, preferidos=("deu", "eng")) -> str | None:
    """Extrae texto de los campos multilingües de TED."""
    if valor is None:
        return None
    if isinstance(valor, str):
        return valor
    if isinstance(valor, list):
        # dict.fromkeys deduplica manteniendo el orden: contract-nature llega a
        # veces como ["services", "services"] y se mostraba "services · services".
        unicos = list(dict.fromkeys(str(v) for v in valor if v))
        return " · ".join(unicos) or None
    if isinstance(valor, dict):
        for clave in preferidos:
            if valor.get(clave):
                return _idioma(valor[clave], preferidos)
        for v in valor.values():
            texto = _idioma(v, preferidos)
            if texto:
                return texto
    return None


def _primero(valor):
    if isinstance(valor, list):
        return valor[0] if valor else None
    return valor


def construir_consulta(
    *, cpv: list[str], terminos: list[str], desde: date | None, pais: str = "DEU",
    hasta: date | None = None,
) -> str:
    """Consulta en la sintaxis de expert search de TED.

    Se pregunta por CPV **o** por texto libre a propósito: en este nicho el CPV
    está mal puesto la mayoría de las veces, así que restringir solo por CPV
    perdería la mayor parte de lo interesante.
    """
    partes = [f"(buyer-country={pais})"]
    if desde:
        partes.append(f"(publication-date>={desde.strftime('%Y%m%d')})")
    if hasta:
        partes.append(f"(publication-date<={hasta.strftime('%Y%m%d')})")

    alternativas = []
    if cpv:
        alternativas.append(f"(classification-cpv IN ({' '.join(cpv)}))")
    if terminos:
        ors = " OR ".join(f'FT~"{t}"' for t in terminos)
        alternativas.append(f"({ors})")
    if alternativas:
        partes.append("(" + " OR ".join(alternativas) + ")")

    return " AND ".join(partes)


def parsear_aviso(aviso: dict) -> Licitacion | None:
    numero = aviso.get("publication-number")
    if not numero:
        return None

    enlaces = aviso.get("links") or {}
    url_detalle = None
    if isinstance(enlaces, dict):
        html = enlaces.get("html") or {}
        if isinstance(html, dict):
            url_detalle = html.get("DEU") or html.get("ENG") or next(iter(html.values()), None)
    if not url_detalle:
        url_detalle = f"https://ted.europa.eu/de/notice/-/detail/{numero}"

    pdfs = []
    if isinstance(enlaces, dict) and isinstance(enlaces.get("pdf"), dict):
        pdf = enlaces["pdf"].get("DEU") or enlaces["pdf"].get("ENG")
        if pdf:
            pdfs.append(pdf)

    nuts = None  # TED no expone place-performance en los campos admitidos de v3

    return Licitacion(
        fuente="ted",
        id_externo=numero,
        # El número de publicación (p.ej. 580823-2024) es la referencia que sirve
        # para buscar el aviso; `notice-identifier` es un UUID interno.
        expediente=numero,
        organo=_idioma(aviso.get("buyer-name")),
        objeto=_idioma(aviso.get("notice-title")),
        descripcion=_idioma(aviso.get("description-proc")) or _idioma(aviso.get("description-lot")),
        cpv=aviso.get("classification-cpv") or [],
        importe_sin_iva=aviso.get("total-value"),
        valor_estimado=_primero(aviso.get("estimated-value-proc")),
        procedimiento=_traducir(_idioma(aviso.get("procedure-type")), PROCEDIMIENTOS),
        tipo_contrato=_traducir(_idioma(aviso.get("contract-nature")), TIPOS_CONTRATO),
        estado=_estado(aviso.get("notice-type")),
        estado_origen=aviso.get("notice-type"),
        fecha_publicacion=(aviso.get("publication-date") or "").split("+")[0].rstrip("Z") or None,
        fecha_limite_presentacion=_primero(aviso.get("deadline-receipt-request")),
        nuts=nuts,
        bundesland=bundesland_desde_nuts(nuts),
        url_detalle=url_detalle,
        urls_pliegos=pdfs,
        adjudicatario=_idioma(aviso.get("winner-name")),
        fecha_adjudicacion=_primero(aviso.get("winner-decision-date")),
        duracion_meses=_duracion(aviso),
        raw={
            "notice_type": aviso.get("notice-type"),
            "notice_identifier": _idioma(aviso.get("notice-identifier")),
        },
    )


def _paginar(consulta: str, campos: list[str],
             avisar: Callable[[int, int], None]) -> Iterator[dict]:
    """Los avisos de una consulta, página a página. A `avisar` se le dice con cada una
    cuántos van y cuántos son."""
    # TED no deja pasar de 10.000 «campos por página» (campos × anuncios) y contesta 400.
    por_pagina = min(POR_PAGINA, MAX_CAMPOS_POR_PAGINA // len(campos))
    pagina, traidos = 1, 0
    while True:
        progreso.pagina()
        respuesta = net.post_json(
            URL,
            {
                "query": consulta,
                "fields": campos,
                "limit": por_pagina,
                "page": pagina,
                "onlyLatestVersions": True,
            },
        )
        avisos = respuesta.get("notices") or []
        total = respuesta.get("totalNoticeCount", 0)
        if pagina == 1:
            log.info("TED: %d passende Bekanntmachungen", total)
            if total > MAX_RESULTADOS:
                log.warning(
                    "TED liefert %d Bekanntmachungen, abrufbar sind höchstens %d: "
                    "Grenze das Zeitfenster oder die Begriffe ein.",
                    total, MAX_RESULTADOS,
                )
        if not avisos:
            return
        avisar(traidos + len(avisos), min(total, MAX_RESULTADOS))
        yield from avisos
        traidos += len(avisos)
        if traidos >= min(total, MAX_RESULTADOS):
            return
        pagina += 1


class FuenteTED:
    nombre = "ted"

    def __init__(self, cpv: list[str], terminos: list[str], *, pais: str = "DEU",
                 dias_ventana: int = 30):
        self.cpv = cpv
        self.terminos = terminos
        self.pais = pais
        self.dias_ventana = dias_ventana
        self._cursor_nuevo: str | None = None

    def _consultar(self, desde: date | None, hasta: date | None = None) -> Iterator[Licitacion]:
        consulta = construir_consulta(
            cpv=self.cpv, terminos=self.terminos, desde=desde, hasta=hasta, pais=self.pais
        )
        log.info("TED: %s", consulta)
        progreso.avance(0, 1)
        for aviso in _paginar(consulta, CAMPOS, progreso.avance):
            lic = parsear_aviso(aviso)
            if lic is not None:
                yield lic

    def incremental(self, cursor: str | None) -> Iterator[Licitacion]:
        if cursor:
            try:
                desde = date.fromisoformat(cursor) - timedelta(days=3)  # solape de seguridad
            except ValueError:
                desde = date.today() - timedelta(days=self.dias_ventana)
        else:
            desde = date.today() - timedelta(days=self.dias_ventana)
        self._cursor_nuevo = date.today().isoformat()
        yield from self._consultar(desde)

    def historico(self, anio: int) -> Iterator[Licitacion]:
        # Solo el año en curso llega hasta hoy. Con uno anterior, dar por puesto el cursor
        # dejaría sin traer lo publicado entre ese año y la última búsqueda.
        if anio == date.today().year:
            self._cursor_nuevo = date.today().isoformat()
        yield from self._consultar(date(anio, 1, 1), date(anio, 12, 31))

    def cursor_nuevo(self) -> str | None:
        return self._cursor_nuevo


# --- Austria, Suiza y los Países Bajos ----------------------------------------------

# Meses que se piden la primera vez. Los mismos que la carga inicial de Alemania
# (`pipeline.MESES_HISTORICO`), para que las estadísticas de los cuatro países cubran lo
# mismo. Medido: unas 60 páginas y dos o tres minutos.
MESES_VECINOS = 24

# Los anuncios de cada país en esos dos años (28/12/2026). Hasta que no se pregunta por él
# no se sabe cuántos tiene, y sin esto no se podría decir cuánto queda.
ANUNCIOS_POR_PAIS = {"AT": 3651, "CH": 2575, "NL": 7688}

# Un importe por debajo de esto es relleno: hay compradores neerlandeses que ponen «1»
# porque el formulario obliga a escribir algo.
IMPORTE_MINIMO = 100


# Topes de texto, los mismos que en el conector alemán y por lo mismo: el texto se guarda
# tres veces (en la ficha, para las reglas y en el índice de búsqueda).
MAX_DESCRIPCION = 2000
MAX_LOTES = 4000


def _recortar(texto: str | None, tope: int) -> str | None:
    if not texto or len(texto) <= tope:
        return texto or None
    return texto[:tope].rsplit(" ", 1)[0] + "…"


def _cpv_de_ti() -> list[str]:
    """Los CPV de las temáticas de TI, como los quiere TED: `72*` para una rama entera."""
    from ..categorias import CATEGORIAS

    prefijos = {p for c in CATEGORIAS for p in c.cpv_prefijos}
    exactos = {e for c in CATEGORIAS for e in c.cpv_exactos}
    # «48» ya incluye «4873»: repetirlo solo alarga la consulta.
    ramas = sorted(p for p in prefijos if not any(p != o and p.startswith(o) for o in prefijos))
    return [p if len(p) == 8 else f"{p}*" for p in ramas] + sorted(exactos)


def _lista(valor) -> list:
    if valor is None:
        return []
    return valor if isinstance(valor, list) else [valor]


def _en_un_idioma(valor, cuantos: int | None = None) -> list[str]:
    """Los textos de un campo multilingüe en UN idioma: alemán, inglés o el que haya.

    Suiza repite el anuncio en alemán y en francés, y juntarlos duplicaría lotes y
    ganadores. Con `cuantos` solo vale un idioma que traiga exactamente esos, que es lo que
    permite emparejarlos con otra lista.
    """
    if not isinstance(valor, dict):
        return [str(v) for v in _lista(valor) if v]
    orden = [i for i in ("deu", "eng") if i in valor] + [i for i in valor if i not in ("deu", "eng")]
    for idioma in orden:
        textos = [str(v) for v in _lista(valor[idioma]) if v]
        if textos and (cuantos is None or len(textos) == cuantos):
            return textos
    return []


def _dinero(valor, moneda) -> tuple[float | None, dict | None]:
    """(importe en euros, original). El original solo si venía en otra moneda.

    De una moneda que no está en `UNIDADES_POR_EURO` no se da importe: como en el conector
    alemán, un número sin saber qué es hace mentir a todo lo que se suma después.
    """
    v = eforms.importe_creible(_primero(valor))
    if v is None or v < IMPORTE_MINIMO:
        return None, None
    codigo = (_primero(moneda) or "EUR").upper()
    cambio = UNIDADES_POR_EURO.get(codigo)
    if cambio is None:
        return None, None
    if codigo == "EUR":
        return v, None
    return round(v / cambio, 2), {"importe": v, "moneda": codigo}


def _suma(valores, monedas) -> tuple[float | None, dict | None]:
    """La suma de una lista por lotes, solo si TODOS traen importe y es la misma moneda.
    A una suma a la que le faltan lotes le sobra credibilidad."""
    valores, distintas = _lista(valores), set(_lista(monedas))
    importes = [eforms.importe_creible(v) for v in valores]
    if not importes or len(distintas) > 1 or any(v is None or v < IMPORTE_MINIMO for v in importes):
        return None, None
    return _dinero(sum(importes), list(distintas))


# «Land», el nivel del Bundesland, no existe en un cantón ni en una provincia neerlandesa, y
# al lado del país de la ficha se leería como el país.
_NIVEL_FUERA = {"Land": "Regional"}

# simap publica el nombre con el idioma delante: «DE_MTF Solutions AG» en un anuncio y
# «FR_MTF Solutions AG» en otro. Lo llevan casi todos los ganadores suizos.
_IDIOMA_DELANTE = re.compile(r"^(?:DE|FR|IT|EN)_(?=\S)")
_UUID = re.compile(r"^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$", re.IGNORECASE)


def _numero_registro(valor) -> str | None:
    """El número de registro de una empresa, o None si no lo es. simap pone el identificador
    interno de la ficha, y otros «0» o «unbekannt»: como con esto se juntan las variantes de
    un nombre, uno falso juntaría empresas distintas."""
    v = eforms.limpio(str(valor or ""))
    return v if v and not _UUID.match(v) and len(re.sub(r"\D", "", v)) >= 5 else None


def _expediente(aviso: dict) -> str | None:
    """El número de expediente del comprador. TenderNed pone a menudo un UUID suyo, que no
    sirve para preguntar por la licitación: mejor entonces el número del anuncio en TED."""
    v = eforms.limpio(_primero(aviso.get("internal-identifier-proc")))
    return v if v and not _UUID.match(v) else None


def _comprador(aviso: dict) -> str | None:
    """El primer nombre de comprador que diga algo.

    ÖBB, los ferrocarriles austriacos, pone «.» de primero y su nombre detrás, o solo el
    «.»: entonces lo único que lo identifica es el dominio del correo.
    """
    for nombre in _en_un_idioma(aviso.get("buyer-name")):
        if sum(c.isalpha() for c in nombre) >= 2 and nombre.strip().lower() != "n/a":
            return nombre
    for correo in _lista(aviso.get("buyer-email")):
        _, arroba, dominio = str(correo).strip().lower().rpartition("@")
        if arroba and dominio:
            return f"Ohne Namen ({dominio})"
    return None


def _ofertas_recibidas(aviso: dict) -> int | None:
    """Ofertas por lote, de media. TED da una lista de tipos y otra de cantidades; el tipo
    `tenders` es el total y los demás (pymes, electrónicas…) son partes de él."""
    tipos = _lista(aviso.get("received-submissions-type-code"))
    cuantas = _lista(aviso.get("received-submissions-type-val"))
    if len(tipos) != len(cuantas):
        return None
    por_lote = [int(float(n)) for t, n in zip(tipos, cuantas) if t == "tenders" and float(n) > 0]
    return round(sum(por_lote) / len(por_lote)) if por_lote else None


def _lotes(aviso: dict, cpv: list) -> list[dict]:
    """Los lotes con la misma forma que los del conector alemán, si hay más de uno."""
    ids = _lista(aviso.get("identifier-lot"))
    if len(ids) < 2:
        return []
    titulos = _en_un_idioma(aviso.get("title-lot"), len(ids))
    descripciones = _en_un_idioma(aviso.get("description-lot"), len(ids))
    importes = _lista(aviso.get("estimated-value-lot"))
    monedas = _lista(aviso.get("estimated-value-cur-lot"))
    if not titulos and not descripciones:
        return []
    salida = []
    for i, lote in enumerate(ids[:eforms.MAX_LOTES_DETALLE]):
        importe = None
        if len(importes) == len(ids):
            importe, _ = _dinero(importes[i], monedas[i] if len(monedas) == len(ids)
                                 else _primero(monedas))
        salida.append({
            "lote": eforms.num_lote(lote),
            "nombre": titulos[i] if titulos else None,
            "descripcion": (descripciones[i][:eforms.MAX_DESC_LOTE] if descripciones else None),
            # TED no dice de qué lote es cada CPV: valen los del anuncio.
            "cpv": [],
            "importe": importe,
        })
    return salida


def parsear_vecino(aviso: dict) -> Licitacion | None:
    """Un anuncio de Austria, Suiza o los Países Bajos. None si no es de ninguno.

    El país es el del PRIMER comprador, que es quien convoca. Las compras conjuntas de las
    instituciones europeas llevan doce, y salían como neerlandesas porque una de ellas es
    Europol.
    """
    numero = aviso.get("publication-number")
    land = ISO3.get(_primero(aviso.get("buyer-country")))
    if not numero or not land:
        return None
    base = parsear_aviso(aviso)

    tipo = (aviso.get("notice-type") or "").lower()
    # `veat` avisa de que se va a contratar a alguien concreto sin concurso: ya hay ganador.
    de_resultado = tipo.startswith(("can", "veat"))
    estado = ESTADO_ADJUDICADA if de_resultado else base.estado
    # Lo que ha pasado con cada lote, con los mismos códigos que el eForms alemán.
    resultados = set(_lista(aviso.get("winner-selection-status")))
    if resultados == {"clos-nw"}:
        estado = ESTADO_RESUELTA
    elif resultados == {"open-nw"}:
        estado = ESTADO_EVALUACION

    titulo = next(iter(_en_un_idioma(aviso.get("title-proc"))), None) or titulo_util_ted(base.objeto)
    descripcion = (next(iter(_en_un_idioma(aviso.get("description-proc"))), None)
                   or " \n".join(dict.fromkeys(_en_un_idioma(aviso.get("description-lot")))))
    textos_lote = dict.fromkeys(
        _en_un_idioma(aviso.get("title-lot")) + _en_un_idioma(aviso.get("description-lot")))
    lote_desc = " \n".join(t for t in textos_lote if t not in (titulo, descripcion))

    estimado, original = _dinero(aviso.get("estimated-value-proc"),
                                 aviso.get("estimated-value-cur-proc"))
    if estimado is None:
        estimado, original = _suma(aviso.get("estimated-value-lot"),
                                   aviso.get("estimated-value-cur-lot"))
    adjudicado = None
    if de_resultado:
        adjudicado, orig_adj = _dinero(aviso.get("result-value-notice"),
                                       aviso.get("result-value-cur-notice"))
        if adjudicado is None:
            adjudicado, orig_adj = _suma(aviso.get("tender-value"), aviso.get("tender-value-cur"))
        original = orig_adj or original
    elif estimado is None:
        # En un anuncio de licitación, `total-value` es el valor estimado. En uno de
        # resultado puede ser el máximo de un acuerdo marco, y ahí no se usa.
        estimado, original = _dinero(aviso.get("total-value"), aviso.get("total-value-cur"))

    nivel = eforms.nivel(_primero(aviso.get("buyer-legal-type")))
    ganadores = list(dict.fromkeys(
        _IDIOMA_DELANTE.sub("", n) for n in _en_un_idioma(aviso.get("winner-name"))
    )) if de_resultado else []
    registros = filter(None, map(_numero_registro, _lista(aviso.get("winner-identifier"))))
    lotes = _lotes(aviso, base.cpv)
    ids_lote = _lista(aviso.get("identifier-lot"))
    procedimiento = _primero(aviso.get("procedure-identifier"))
    documentos = list(dict.fromkeys(_lista(aviso.get("document-url-lot"))))[:5]

    return Licitacion(
        fuente=FUENTE_VECINOS,
        land=land,
        id_externo=numero,
        id_procedimiento=procedimiento,
        expediente=_expediente(aviso) or numero,
        organo=_comprador(aviso),
        nivel_admin=_NIVEL_FUERA.get(nivel, nivel),
        organo_email=eforms.correo(_primero(aviso.get("buyer-email"))),
        organo_web=eforms.web(_primero(aviso.get("buyer-internet-address"))),
        objeto=titulo,
        descripcion=_recortar(descripcion, MAX_DESCRIPCION),
        lote_num=eforms.num_lote(ids_lote[0]) if len(ids_lote) == 1 else None,
        lote_desc=_recortar(lote_desc, MAX_LOTES),
        cpv=base.cpv,
        valor_estimado=estimado,
        importe_adjudicacion=adjudicado,
        procedimiento=base.procedimiento,
        tipo_contrato=base.tipo_contrato,
        estado=estado,
        estado_origen=base.estado_origen,
        fecha_publicacion=base.fecha_publicacion,
        fecha_limite_presentacion=None if de_resultado else base.fecha_limite_presentacion,
        nuts=_primero(aviso.get("buyer-country-sub")),
        lugar=next(iter(_en_un_idioma(aviso.get("buyer-city"))), None),
        url_detalle=base.url_detalle,
        urls_pliegos=base.urls_pliegos,
        documentos=[{"tipo": "Vergabeunterlagen", "nombre": "Vergabeunterlagen", "url": u}
                    for u in documentos if str(u).startswith("http")],
        adjudicatario=" · ".join(ganadores) or None,
        nif_adjudicatario=" · ".join(dict.fromkeys(registros)) or None if ganadores else None,
        num_ofertas=_ofertas_recibidas(aviso) if de_resultado else None,
        fecha_adjudicacion=(eforms.fecha_real(_primero(aviso.get("winner-decision-date")))
                            if de_resultado else None),
        fecha_formalizacion=(eforms.fecha_real(_primero(aviso.get("contract-conclusion-date")))
                             if de_resultado else None),
        # `can-modif` avisa de un cambio en un contrato que ya estaba adjudicado: su fecha
        # no es la del Zuschlag, y con ella «Bis zum Zuschlag» saldría de años.
        fecha_anuncio_adjudicacion=(base.fecha_publicacion if estado == ESTADO_ADJUDICADA
                                    and tipo != "can-modif" else None),
        duracion_meses=base.duracion_meses,
        fecha_inicio_ejecucion=min(
            filter(None, map(eforms.fecha_real,
                             _lista(aviso.get("contract-duration-start-date-lot")))), default=None),
        fecha_fin_prevista=max(
            filter(None, map(eforms.fecha_real,
                             _lista(aviso.get("contract-duration-end-date-lot")))), default=None),
        raw={
            **base.raw,
            **({"importe_original": original} if original else {}),
            **({"lotes": lotes} if lotes else {}),
        },
    )


class FuenteVecinos:
    """Las licitaciones de TI y de los perfiles de Austria, Suiza y los Países Bajos.

    A diferencia del servicio alemán, TED filtra en su servidor, así que hay que decirle
    qué se quiere. Se pide lo de los perfiles —en los cuatro idiomas— y, además, TODO el
    mercado de TI: los CPV de las temáticas de `radar/categorias.py`. Sin eso, «Weitere
    Ausschreibungen» y las estadísticas por tema dirían que en Austria apenas se compra
    informática.

    El cursor lleva detrás una huella de lo que se preguntó («2026-12-23|a1b2c3»). Si
    cambian los términos, se vuelve a pedir la ventana entera: lo publicado antes con el
    término nuevo no lo traería ninguna búsqueda posterior, y aquí la ventana entera son
    unos minutos.
    """

    nombre = FUENTE_VECINOS

    def __init__(self, cpv: list[str], terminos: list[str], *, meses_atras: int | None = None,
                 hoy: date | None = None):
        self.cpv = list(dict.fromkeys([*_cpv_de_ti(), *cpv]))
        self.terminos = idiomas.ampliar(terminos)
        # Solo la carga inicial dice cuántos meses quiere; con `--backfill`, el año entero.
        self.recorta = meses_atras is not None
        self.meses_atras = meses_atras or MESES_VECINOS
        self.hoy = hoy or date.today()
        self._cursor_nuevo: str | None = None

    @property
    def _huella(self) -> str:
        crudo = "|".join([*sorted(self.cpv), *sorted(self.terminos)])
        return hashlib.sha256(crudo.encode("utf-8")).hexdigest()[:12]

    def _inicio_de_la_ventana(self) -> date:
        mes = self.hoy.year * 12 + (self.hoy.month - 1) - (self.meses_atras - 1)
        return date(mes // 12, mes % 12 + 1, 1)

    def _consultar(self, desde: date, hasta: date | None = None, *,
                   aviso_espera: str = "") -> Iterator[Licitacion]:
        # Un país cada vez: el tope de 15.000 resultados es por consulta, y así se puede
        # decir por cuál va.
        for n, (iso3, land) in enumerate(ISO3.items(), 1):
            progreso.tarea(f"{PAISES[land]} (TED, Land {n} von {len(ISO3)}{aviso_espera})",
                           f"{PAISES[land]}{aviso_espera}")
            antes = sum(ANUNCIOS_POR_PAIS[p] for p in list(ISO3.values())[:n - 1])

            def avisar(van: int, son: int, antes=antes, suyos=ANUNCIOS_POR_PAIS[land]) -> None:
                progreso.avance(antes + suyos * van / max(son, 1),
                                sum(ANUNCIOS_POR_PAIS.values()))

            avisar(0, 1)
            consulta = construir_consulta(cpv=self.cpv, terminos=self.terminos,
                                          desde=desde, hasta=hasta, pais=iso3)
            log.info("TED %s: %s", land, consulta)
            for aviso in _paginar(consulta, CAMPOS_VECINOS, avisar):
                lic = parsear_vecino(aviso)
                # Una compra conjunta sale en la consulta de cada país; se queda con el suyo.
                if lic is not None and lic.land == land:
                    yield lic

    def incremental(self, cursor: str | None) -> Iterator[Licitacion]:
        desde = self._inicio_de_la_ventana()
        # Los dos años son un par de minutos con la pantalla de arranque delante, y solo la
        # primera vez: se dice, para que no parezca que se ha atascado ni que será siempre así.
        espera = ", einmalig zwei Jahre"
        dia, _, huella = (cursor or "").partition("|")
        if huella == self._huella:
            try:
                desde = date.fromisoformat(dia) - timedelta(days=3)  # solape de seguridad
                espera = ""
            except ValueError:
                pass
        yield from self._consultar(desde, aviso_espera=espera)
        self._cursor_nuevo = f"{self.hoy.isoformat()}|{self._huella}"

    def historico(self, anio: int) -> Iterator[Licitacion]:
        """Un año, recortado a la ventana de meses cuando la pide la carga inicial."""
        inicio = self._inicio_de_la_ventana()
        desde = max(date(anio, 1, 1), inicio) if self.recorta else date(anio, 1, 1)
        if desde > min(date(anio, 12, 31), self.hoy):
            return
        yield from self._consultar(desde, date(anio, 12, 31))
        # Sin cursor si la ventana era más corta que la normal: faltaría lo de antes.
        if anio == self.hoy.year and self.recorta and self.meses_atras >= MESES_VECINOS:
            self._cursor_nuevo = f"{self.hoy.isoformat()}|{self._huella}"

    def cursor_nuevo(self) -> str | None:
        return self._cursor_nuevo
