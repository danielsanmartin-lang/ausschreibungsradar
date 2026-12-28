"""Conector del Unternehmensserviceportal (USP), el buscador oficial de licitaciones de Austria.

Reúne lo que todos los compradores públicos austriacos están obligados a publicar, también por
debajo del umbral europeo y las adjudicaciones directas, que no llegan a TED. Sin registro.

- Lista: GET …/public/api/tenderlist?q=…&fromdate=…&start=0&length=100, JSON. Es la que usa
  su propia web, que se limita a una búsqueda por segundo y una página cada medio: aquí igual.
- Ficha: HTML. Hay dos formatos, y los dos siguen ahí:
  - `tender-detail`: los «Kerndaten», lo publicado hasta el 30-9-2026.
  - `notice-detail`: el eForms, desde el 1-10-2026.
- Varias palabras se buscan con Y, y las comillas no hacen frase.

El eForms trae el mismo identificador de procedimiento que TED. Los Kerndaten no traen
ninguno, y para saber si ya está hay que comparar comprador y título (`db.unir_nacionales_con_ted`).
"""

from __future__ import annotations

import re
import time
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlencode

from .. import net, progreso
from ..model import (ESTADO_ADJUDICADA, ESTADO_DESCONOCIDO, ESTADO_PREVIO, ESTADO_PUBLICADA,
                     ESTADO_RESUELTA, Licitacion, duracion_a_meses, normalizar)
from ..paises import FUENTE_USP
from . import eforms
from .por_terminos import FuentePorTerminos
from .ted import MAX_DESCRIPCION, MAX_LOTES, _numero_registro, _recortar

WEB = "https://ausschreibungen.usp.gv.at/at.gv.bmdw.eproc-p/public/"
POR_PAGINA = 100
PAUSA_BUSQUEDA = 1.0
PAUSA_PAGINA = 0.5

# Por el principio y ya normalizado; el orden importa.
_PROCEDIMIENTOS = (
    ("offenes verfahren", "Offenes Verfahren"),
    ("nicht offenes verfahren ohne", "Beschränkte Vergabe ohne Teilnahmewettbewerb"),
    ("nicht offenes verfahren", "Nichtoffenes Verfahren"),
    ("nichtoffenes verfahren", "Nichtoffenes Verfahren"),
    ("verhandlungsverfahren ohne", "Verhandlungsverfahren ohne Teilnahmewettbewerb"),
    ("verhandlungsverfahren mit", "Verhandlungsverfahren mit Teilnahmewettbewerb"),
    ("verhandlungsverfahren", "Verhandlungsverfahren"),
    ("direktvergabe mit", "Direktvergabe mit vorheriger Bekanntmachung"),
    ("direktvergabe", "Direktauftrag"),
    ("wettbewerblicher dialog", "Wettbewerblicher Dialog"),
)
_TIPOS_CONTRATO = (("dienstleistung", "Dienstleistungen"), ("liefer", "Lieferleistungen"),
                   ("bau", "Bauleistungen"))
_NIVEL_EFORMS = (("zentrale regierung", "cga"), ("regional", "ra"), ("lokale", "la"),
                 ("offentliches unternehmen", "pub-undert"))

# Quien revisa el procedimiento o publica por cuenta de otro: salen en la lista de
# organizaciones del eForms, y no son el ganador.
_NO_ES_GANADOR = re.compile(r"verwaltungsgericht|vergabekontroll|einkaufsmanagement", re.IGNORECASE)


class _Lector(HTMLParser):
    """La ficha como una lista de (qué es, texto): `h1` a `h3`, `dt`, `dd`, `p` y `seccion`."""

    _HOJAS = frozenset(("h1", "h2", "h3", "dt", "dd", "p"))

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.trozos: list[tuple[str, str]] = []
        self._que: str | None = None
        self._cierra: str | None = None
        self._texto: list[str] = []

    def handle_starttag(self, tag, attrs):
        if self._que:
            return
        if tag in self._HOJAS:
            self._que = self._cierra = tag
        elif tag == "a" and dict(attrs).get("data-bs-toggle") == "collapse":
            self._que, self._cierra = "seccion", "a"

    def handle_data(self, data):
        if self._que:
            self._texto.append(data)

    def handle_endtag(self, tag):
        if self._que and tag == self._cierra:
            self.trozos.append((self._que, re.sub(r"\s+", " ", "".join(self._texto)).strip()))
            self._que, self._texto = None, []


def _leer(html: str) -> tuple[str | None, str, list[tuple[str, str, str]]]:
    """(título, subtítulo, [(sección, etiqueta, valor)]). Lo que no lleva etiqueta —el nombre
    de una empresa, la descripción— va con «h3» o «p» en su lugar."""
    lector = _Lector()
    lector.feed(html)
    titulo, subtitulo, seccion, etiqueta = None, "", "", None
    campos = []
    for que, texto in lector.trozos:
        if que == "h1":
            titulo = titulo or texto or None
        elif titulo is None:
            continue   # la cabecera de la página
        elif que == "h2":
            if texto.startswith("Disclaimer"):
                break
            subtitulo = subtitulo or texto
        elif que == "seccion":
            seccion = texto
        elif que == "dt":
            etiqueta = texto.rstrip(": ")
        elif que == "dd" and etiqueta:
            campos.append((seccion, etiqueta, texto))
        elif que in ("h3", "p") and texto:
            campos.append((seccion, que, texto))
    return titulo, subtitulo, campos


def _todos(campos, etiqueta: str, seccion: str = "") -> list[str]:
    return [v for s, e, v in campos if e == etiqueta and v and s.startswith(seccion)]


def _uno(campos, etiqueta: str, seccion: str = "") -> str | None:
    return next(iter(_todos(campos, etiqueta, seccion)), None)


def _por_principio(valor: str | None, tabla) -> str | None:
    v = normalizar(valor)
    return next((nombre for principio, nombre in tabla if v.startswith(principio)), None)


def _fecha(valor: str | None) -> str | None:
    """«27.11.2025, 11:00 Uhr UTC+01:00» y «2026-12-15+01:00», en ISO."""
    m = re.match(r"(\d{2})\.(\d{2})\.(\d{4})(?:, (\d{2}:\d{2}))?", valor or "")
    if m:
        dia = f"{m[3]}-{m[2]}-{m[1]}"
        # La medianoche es que no se ha puesto hora.
        return f"{dia}T{m[4]}:00" if m[4] and m[4] != "00:00" else dia
    m = re.match(r"\d{4}-\d{2}-\d{2}", valor or "")
    return m[0] if m else None


def _importe(valor: str | None) -> float | None:
    v = re.sub(r"[^\d.,]", "", valor or "")
    if "," in v:
        v = v.replace(".", "").replace(",", ".")
    return eforms.importe_creible(v)


def _cpv(campos, *etiquetas) -> list[str]:
    return [m for e in etiquetas for v in _todos(campos, e) for m in re.findall(r"\b\d{8}\b", v)]


def _duracion(valor: str | None) -> float | None:
    m = re.match(r"(\d+) (Tag|Woche|Monat|Jahr)", valor or "")
    unidad = {"Tag": "DAY", "Woche": "WEEK", "Monat": "MONTH", "Jahr": "YEAR"}
    return duracion_a_meses(m[1], unidad[m[2]]) if m else None


def _entero(valor: str | None) -> int | None:
    return int(valor) if (valor or "").isdigit() and int(valor) > 0 else None


def parsear_kerndaten(ide: str, html: str, publicada: str | None) -> Licitacion | None:
    """Lo publicado hasta el 30-9-2026."""
    titulo, clase, campos = _leer(html)
    organo = _uno(campos, "h3", "Auftraggeber")
    if not titulo or not organo:
        return None
    adjudicada = clase.startswith("Bekanntgabe")
    estado = (ESTADO_ADJUDICADA if adjudicada
              else ESTADO_PREVIO if "Vorinformation" in clase
              else ESTADO_PUBLICADA if clase.startswith("Bekanntmachung") else ESTADO_DESCONOCIDO)
    # ÖBB y ASFINAG ponen dos números separados por una barra, a veces con uno vacío.
    numero = eforms.limpio(" / ".join(
        n.strip() for n in (_uno(campos, "Geschäftszahl", "Auftraggeber") or "").split("|")
        if n.strip()))
    tipo = _por_principio(_uno(campos, "Art des Auftrags"), _TIPOS_CONTRATO)
    valor = _importe(_uno(campos, "Auftragswert bzw. Wertumfang"))
    ganadores = list(dict.fromkeys(_todos(campos, "h3", "Auftragnehmer")))
    registros = dict.fromkeys(filter(None, map(
        _numero_registro, _todos(campos, "Stammzahl", "Auftragnehmer"))))
    lugar = re.match(r"(AT\w*) / (.+)", _uno(campos, "Erfüllungsort") or "")
    unterlagen = (_uno(campos, "Ausschreibungsunterlagen")
                  or _uno(campos, "Auschreibungsunterlagen"))   # así, con errata, en las previas
    # El plazo de cumplimiento es el fin del contrato solo en los servicios: en un suministro
    # es el día en que se entrega.
    fin = _fecha(_uno(campos, "In Aussicht genommener Erfüllungszeitpunkt"))
    return Licitacion(
        fuente=FUENTE_USP,
        land="AT",
        id_externo=ide,
        # No hay identificador de procedimiento, y el número de expediente solo no vale: en lo
        # que se compra por un acuerdo marco es el del acuerdo, y juntaría contratos distintos
        # del mismo comprador. Con el título delante, la licitación y su adjudicación se juntan.
        id_procedimiento=f"kd {numero or ''} {titulo}",
        expediente=numero,
        organo=organo,
        nivel_admin=("Bund" if _uno(campos, "Vollziehungsbereich des Auftraggebers") == "Bund"
                     else None),
        organo_email=eforms.correo(_uno(campos, "E-Mail", "Auftraggeber")),
        organo_telefono=eforms.telefono(_uno(campos, "Telefon", "Auftraggeber")),
        objeto=titulo,
        descripcion=_recortar(" \n".join(_todos(campos, "p", "Angaben zur")), MAX_DESCRIPCION),
        cpv=_cpv(campos, "CPV Hauptteil", "CPV Zusatzteil"),
        importe_adjudicacion=valor if adjudicada else None,
        procedimiento=_por_principio(_uno(campos, "Bezeichnung der Verfahrensart"),
                                     _PROCEDIMIENTOS),
        tipo_contrato=tipo,
        estado=estado,
        estado_origen=clase,
        fecha_publicacion=publicada,
        fecha_limite_presentacion=None if adjudicada else _fecha(_uno(campos, "Schlusstermin")),
        nuts=lugar[1] if lugar else None,
        lugar=lugar[2] if lugar and lugar[1] != "AT" else None,
        url_detalle=f"{WEB}tender-detail?" + urlencode({"object": ide}),
        documentos=([{"tipo": "Vergabeunterlagen", "nombre": "Vergabeunterlagen",
                      "url": unterlagen}] if (unterlagen or "").startswith("http") else []),
        adjudicatario=" · ".join(ganadores) or None,
        nif_adjudicatario=" · ".join(registros) or None,
        num_ofertas=_entero(_uno(campos, "Anzahl der eingegangenen Angebote")),
        fecha_formalizacion=_fecha(_uno(campos, "Tag des Vertragsabschlusses")),
        fecha_anuncio_adjudicacion=publicada if adjudicada else None,
        duracion_meses=_duracion(_uno(campos, "Laufzeit des Vertrages")),
        fecha_fin_prevista=fin if tipo == "Dienstleistungen" else None,
    )


def _ganadores(campos, compradores: list[str]) -> list[str]:
    """Quién ha ganado, en el eForms del portal.

    El anuncio dice «Bieter: ORG-0002» y al final enseña las organizaciones sin su número.
    Cuando van numeradas en orden basta con contar, y se comprueba con el comprador, que trae
    las dos cosas. Si no, valen las que no son ni comprador ni tribunal, siempre que salgan
    tantas como ofertantes. Ante la duda, ninguna: un ganador inventado es peor que un hueco.
    """
    nombres = _todos(campos, "Offizielle Bezeichnung")
    pedidos = list(dict.fromkeys(
        _todos(campos, "Bieter")
        or _todos(campos, "Organisation, die diese Rolle ausfüllt", "Ergebnis")))
    if not pedidos:
        return []

    def por_numero(org: str) -> str | None:
        n = int(re.sub(r"\D", "", org) or 0)
        return nombres[n - 1] if 0 < n <= len(nombres) else None

    con_numero = [re.match(r"(.+) \((ORG-\d+)\)$", c) for c in compradores]
    if con_numero and all(m and por_numero(m[2]) == m[1] for m in con_numero):
        elegidos = [por_numero(p) for p in pedidos]
        if all(elegidos):
            return list(dict.fromkeys(elegidos))
    suyos = {m[1] for m in con_numero if m}
    resto = list(dict.fromkeys(
        n for n in nombres if n not in suyos and not _NO_ES_GANADOR.search(n)))
    return resto if len(resto) == len(pedidos) else []


def parsear_eforms(ide: str, html: str, publicada: str | None) -> Licitacion | None:
    """Lo publicado desde el 1-10-2026."""
    titulo, procedimiento, campos = _leer(html)
    # Según la versión del formulario, el comprador va con una etiqueta o con la otra.
    compradores = (_todos(campos, "Beschaffer")
                   or _todos(campos, "Organisation, die diese Rolle ausfüllt"))
    if not titulo or not compradores:
        return None
    organo = re.sub(r" \(ORG-\d+\)$", "", compradores[0])
    forma = _uno(campos, "Formulartyp") or ""
    adjudicada = forma.startswith("Ergebnis") or "Direktvergabe" in forma
    estado = (ESTADO_ADJUDICADA if adjudicada
              else ESTADO_PUBLICADA if forma.startswith("Wettbewerb")
              else ESTADO_PREVIO if forma.startswith(("Planung", "Konsultation"))
              else ESTADO_DESCONOCIDO)
    resultados = _todos(campos, "Status der Preisträgerauswahl")
    if adjudicada and resultados and not any("Gewinner ermittelt" in r and "kein" not in r.lower()
                                             for r in resultados):
        estado = ESTADO_RESUELTA

    descripcion = _uno(campos, "Beschreibung", "Verfahren")
    textos_lote = dict.fromkeys(v for s, e, v in campos
                                if s.startswith("Los") and e == "Titel")
    # Dos etiquetas iguales seguidas: una con el día y otra con la hora.
    limite = next((v for e in ("Frist für den Eingang der Angebote",
                               "Frist für den Eingang der Teilnahmeanträge")
                   if (v := _todos(campos, e))), [])
    dia, hora = _fecha(limite[0]) if limite else None, None
    if dia and len(limite) > 1 and (m := re.match(r"\d{2}:\d{2}", limite[1])):
        hora = m[0]
    nuts = re.match(r"(.+) \((AT\w*)\)$",
                    _uno(campos, "Land, Gliederung (NUTS)", "Verfahren")
                    or _uno(campos, "Land, Gliederung (NUTS)", "Los") or "")
    ganadores = _ganadores(campos, compradores) if estado == ESTADO_ADJUDICADA else []
    directa = "Direktvergabe" in (
        _uno(campos, "Rechtsgrundlage des Verfahrens ohne Kennung (Beschreibung)") or "")
    ofertas = [_entero(b) for a, b in zip(
        _todos(campos, "Art der eingegangenen Einreichungen"),
        _todos(campos, "Anzahl der eingegangenen Angebote oder Teilnahmeanträge"))
        if a == "Angebote"]
    return Licitacion(
        fuente=FUENTE_USP,
        land="AT",
        id_externo=ide,
        id_procedimiento=_uno(campos, "Kennung des Verfahrens"),
        expediente=eforms.limpio(_uno(campos, "Interne Kennung", "Verfahren")),
        organo=organo,
        nivel_admin=_nivel(_uno(campos, "Rechtsform des Erwerbers")),
        objeto=titulo,
        descripcion=_recortar(descripcion, MAX_DESCRIPCION),
        lote_desc=_recortar(" \n".join(t for t in textos_lote if t not in (titulo, descripcion)),
                            MAX_LOTES),
        cpv=_cpv(campos, "Haupteinstufung", "Zusätzliche Einstufung"),
        valor_estimado=_importe(_uno(campos, "Geschätzter Wert ohne MwSt.")),
        importe_adjudicacion=(_importe(_uno(
            campos, "Wert aller in dieser Bekanntmachung vergebenen Verträge"))
            if estado == ESTADO_ADJUDICADA else None),
        procedimiento=("Direktauftrag" if directa
                       else _por_principio(procedimiento, _PROCEDIMIENTOS) or procedimiento or None),
        tipo_contrato=_por_principio(_uno(campos, "Art des Auftrags"), _TIPOS_CONTRATO),
        estado=estado,
        estado_origen=_uno(campos, "Unterart der Bekanntmachung"),
        fecha_publicacion=publicada,
        fecha_limite_presentacion=(None if adjudicada or not dia
                                   else f"{dia}T{hora}:00" if hora else dia),
        nuts=nuts[2] if nuts else None,
        lugar=nuts[1] if nuts else None,
        url_detalle=f"{WEB}notice-detail?" + urlencode({"object": ide}),
        adjudicatario=" · ".join(ganadores) or None,
        num_ofertas=next(filter(None, ofertas), None) if len(ofertas) == 1 else None,
        fecha_formalizacion=_fecha(_uno(campos, "Datum des Vertragsabschlusses")),
        fecha_anuncio_adjudicacion=publicada if estado == ESTADO_ADJUDICADA else None,
        fecha_inicio_ejecucion=_fecha(_uno(campos, "Datum des Beginns")),
        # «Laufzeit» sale sin unidad («480»): sin saber si son días o meses, no se usa.
    )


def _nivel(forma: str | None) -> str | None:
    codigo = _por_principio(forma, _NIVEL_EFORMS)
    nivel = eforms.nivel(codigo) if codigo else None
    # «Land» se leería como el país (ver `ted._NIVEL_FUERA`).
    return "Regional" if nivel == "Land" else nivel


class FuenteUSP(FuentePorTerminos):
    nombre = FUENTE_USP
    titulo = "Österreich (USP)"
    # Alguna ficha aparece con fecha de unos días antes.
    solape = 7
    pausa_ficha = 0.4
    coste_busqueda = 1.1
    coste_ficha = 0.65

    def _buscar(self, desde: date, hasta: date) -> dict[str, list]:
        encontrados: dict[str, list] = {}
        for n, termino in enumerate(self.terminos, 1):
            corta = f"Suchbegriff {n} von {len(self.terminos)}"
            progreso.tarea(f"{self.titulo}, {corta}", corta)
            self._avance_busqueda(n, len(self.terminos), len(encontrados))
            if n > 1:
                time.sleep(PAUSA_BUSQUEDA)
            inicio = 0
            while True:
                progreso.pagina()
                r = net.descargar_json(f"{WEB}api/tenderlist?" + urlencode({
                    "q": termino, "fromdate": desde.isoformat(), "todate": hasta.isoformat(),
                    "start": inicio, "length": POR_PAGINA, "draw": 1,
                    "orderColumn": 2, "orderDir": "desc"}))
                for fila in r["data"]:
                    encontrados[fila[4]] = fila
                inicio += POR_PAGINA
                if inicio >= r["recordsFiltered"] or not r["data"]:
                    break
                time.sleep(PAUSA_PAGINA)
        return encontrados

    def _ficha(self, ide: str, resumen) -> Licitacion | None:
        # La fila dice en la sexta columna si es eForms, y en la tercera cuándo se publicó.
        es_eforms, publicada = bool(resumen[5]), resumen[2]
        ruta = "notice-detail?" if es_eforms else "tender-detail?"
        cuerpo, _, _ = net.descargar(f"{WEB}{ruta}" + urlencode({"object": ide}))
        leer = parsear_eforms if es_eforms else parsear_kerndaten
        return leer(ide, cuerpo.decode("utf-8", "replace"), publicada)
