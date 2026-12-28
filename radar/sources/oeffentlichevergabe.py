"""Conector del Bekanntmachungsservice (oeffentlichevergabe.de).

Es el servicio del Beschaffungsamt del Ministerio del Interior alemán y, a efectos
prácticos, la única fuente que hace falta: desde el 25/10/2023 publicar ahí es
obligatorio por encima del umbral europeo (VgV §10a Abs. 5), y por debajo llegan además
las plataformas de los Länder —DTVP, evergabe-online, subreport, RIB, vergabe.nrw,
Autobahn, Deutsche Bahn— y el relevo de service.bund.de. No hay que escribir un conector
por región, que es lo que sí exige España.

La API es un único endpoint que devuelve **un ZIP con un fichero por anuncio**:

    GET /api/notice-exports?pubDay=2026-09-15
    GET /api/notice-exports?pubMonth=2026-08

El formato se elige por cabecera `Accept` y NO por parámetro de la URL; sin la cabecera
correcta contesta 406 (con la lista de tipos aceptables en el cuerpo, que es una ayuda
real). No admite rangos de fechas —`pubDayFrom` da 400— ni filtrar por CPV en servidor:
se descarga todo y se filtra en local.

**Se leen dos formatos, y no es por gusto.** El OCDS trae el cuerpo normalizado de los
anuncios, pero NO la fecha límite (medido: 0 de 857 en un día), ni el número de ofertas,
ni los criterios, ni las prórrogas, ni quién ganó cada lote. Todo eso está en el XML
eForms, que se lee en `eforms.py`; medido sobre un día de 1.180 anuncios, el plazo está en
todas las licitaciones (565 de 565) y el resultado por lote en 571 de 599 adjudicaciones.
Con `con_eforms` desactivado se baja solo el OCDS y esos campos quedan vacíos.

Los nombres de fichero coinciden exactamente entre los dos formatos —comprobado sobre un
día entero: 857 y 857, cero huérfanos—, así que el cruce es por nombre y no hay que
interpretar ids.
"""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterator

from .. import net, progreso, rutas
from ..model import (
    ESTADO_ADJUDICADA, ESTADO_ANULADA, ESTADO_DESCONOCIDO, ESTADO_EVALUACION,
    ESTADO_FORMALIZADA, ESTADO_PREVIO, ESTADO_PUBLICADA, ESTADO_RESUELTA, Licitacion,
    duracion_a_meses,
)
from . import eforms
from .base import bundesland_desde_nuts
from .eforms import (
    fecha_real, hora_berlin, importe_creible, limpio, num_lote, resumir_adjudicaciones,
)

log = logging.getLogger(__name__)

BASE = "https://oeffentlichevergabe.de/api/notice-exports"
FICHA = "https://oeffentlichevergabe.de/ui/de/search/details?noticeId="

# El formato va por `Accept`. Sin esto: 406.
ACEPTA = {
    "ocds": "application/vnd.bekanntmachungsservice.ocds.zip+zip",
    "eforms": "application/vnd.bekanntmachungsservice.eforms.zip+zip",
}

# `procurementMethodDetails` llega EN INGLÉS aunque todo lo demás venga en alemán. Se
# traduce aquí, en el conector, y no en las consultas: así sale ya en alemán en la
# bandeja, en la ficha y en la analítica, en vez de solo en el gráfico. El original queda
# igualmente guardado en `estado_origen`.
#
# Los tres últimos son de bajo umbral (UVgO / VOB/A) y su nombre legal exacto está por
# contrastar contra la lista de códigos de eForms (BT-105). Mientras tanto, lo que no
# esté en esta tabla se deja pasar en inglés a propósito: un valor en inglés a la vista es
# un aviso de que falta un mapeo; uno mal traducido es una mentira silenciosa.
PROCEDIMIENTOS = {
    "open": "Offenes Verfahren",
    "restricted": "Nichtoffenes Verfahren",
    "restricted tender": "Beschränkte Ausschreibung",
    "public announcement": "Öffentliche Ausschreibung",
    "negotiated with prior publication of a call for competition / "
    "competitive with negotiation": "Verhandlungsverfahren mit Teilnahmewettbewerb",
    "negotiated without prior call for competition":
        "Verhandlungsverfahren ohne Teilnahmewettbewerb",
    "competitive dialogue": "Wettbewerblicher Dialog",
    "innovation partnership": "Innovationspartnerschaft",
    "negotiated award with public participation competition":
        "Verhandlungsvergabe mit Teilnahmewettbewerb",
    "direct award with public participation competition":
        "Beschränkte Ausschreibung mit Teilnahmewettbewerb",
    "other single stage procedure": "Sonstiges einstufiges Verfahren",
    "other multiple stage procedure": "Sonstiges mehrstufiges Verfahren",
    "direct award": "Direktauftrag",
    "restricted tender with public participation competition":
        "Beschränkte Ausschreibung mit Teilnahmewettbewerb",
    "restricted procurement with prior call for competition":
        "Beschränkte Vergabe mit Teilnahmewettbewerb",
    "restricted procurement without prior call for competition":
        "Beschränkte Vergabe ohne Teilnahmewettbewerb",
    "competitive tendering (article 5(3) of regulation 1370/2007)":
        "Wettbewerbliches Vergabeverfahren (Art. 5 Abs. 3 VO 1370/2007)",
}

TIPOS_CONTRATO = {
    "works": "Bauleistungen",
    "services": "Dienstleistungen",
    "supplies": "Lieferleistungen",
    "goods": "Lieferleistungen",
}

# Tope de enlaces que se guardan por anuncio. Medido: la media es 0,8 documentos, pero hay
# anuncios con 136. `urls_pliegos` ya era la columna de texto más pesada de la base
# española (530 B por fila), y una lista de 136 URLs de portal no ayuda a nadie a decidir.
MAX_PLIEGOS = 5

# Tope de caracteres de la descripción. Medido sobre 22.892 anuncios: la mediana son 128
# caracteres y la media 537, pero la cola llega a 16.571 y el 8 % pasa de 1.500. El texto
# se guarda tres veces —`descripcion`, `texto_reglas_norm` y el contenido del índice
# FTS5—, así que la cola larga se paga multiplicada. A 2.000 se recorta el 5 % de los
# anuncios y se corta la cola: un término del perfil que solo aparezca a partir del
# carácter 2.000 de un pliego no es la señal que busca esta herramienta.
MAX_DESCRIPCION = 2000

# Tope del texto de los lotes juntos. Un anuncio con treinta lotes concatena las treinta
# descripciones, y medido sobre una semana real el peor llegaba a 156.773 caracteres
# (p50=297, p95=4.034). Eso se paga TRES veces —en `lote_desc`, en `texto_reglas_norm` y
# dentro del índice FTS5—, así que la cola larga multiplica. A 4.000 se recorta el 5 % de
# los anuncios con lotes y se corta la cola de raíz.
MAX_LOTES = 4000

# Tope de resultados por lote en `raw`: los acuerdos marco grandes pasan de cien.
MAX_ADJUDICACIONES = 120


def _hoy_berlin() -> date:
    """El día de hoy en Alemania, no en el portátil de quien lanza esto.

    Importa porque la caché guarda para siempre los tramos ya CERRADOS. Con el Mac en
    otro huso, «hoy» en local puede ser un día que en Berlín todavía no ha terminado, y
    entonces se cachearía un día incompleto y no se volvería a pedir nunca. Es la misma
    clase de fallo que tenía el ZIP del año en curso de PLACSP, con otra cara.
    """
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Europe/Berlin")).date()
    except Exception:  # noqa: BLE001 - sin base de datos de husos (tzdata), se usa local
        return date.today()


def _recortar(texto: str | None, tope: int) -> str | None:
    """Corta por el último espacio antes del tope, para no partir una palabra."""
    if not texto:
        return None
    if len(texto) <= tope:
        return texto
    return texto[:tope].rsplit(" ", 1)[0] + "…"


def _texto_lote(lote: dict) -> str:
    partes = [lote.get("title"), lote.get("description")]
    return " · ".join(p for p in partes if p)


def _importe_eur(valor: dict | None) -> float | None:
    """El importe solo si está en euros.

    Medido: de 1.788 anuncios con importe, uno venía en USN. Es una rareza, pero guardar
    un número sin su moneda en una columna que después se suma y se ordena es la forma
    más barata de que la analítica mienta.
    """
    if not valor or valor.get("amount") is None:
        return None
    if (valor.get("currency") or "EUR").upper() != "EUR":
        return None
    return importe_creible(valor["amount"])


def _estado(release: dict) -> str:
    """El estado del procedimiento, deducido del `tag` y de los `awards`.

    `tender.status` NO se usa porque el servicio no lo publica: comprobado sobre los
    22.892 anuncios de un mes, viene vacío en todos.

    Lo que sí hay es un `tag` OCDS y, en las adjudicaciones, el estado de cada `award`.
    Un `unsuccessful` es una *Aufhebung* —el procedimiento se anula sin adjudicar— y son
    393 al mes: darlas por vivas sería el peor fallo posible aquí, porque manda a alguien
    a preparar una oferta para algo que ya no existe.

    Deliberadamente NO se deduce «en valoración» comparando el plazo con hoy. El estado
    entra en `huella()` y en `CAMPOS_HISTORIAL`, así que cada re-ingesta de un anuncio
    cuyo plazo acaba de pasar escribiría una versión en el historial que no corresponde a
    ningún cambio en origen. La bandeja ya sabe filtrar por plazo; que lo haga la vista.
    """
    tags = set(release.get("tag") or [])
    if "planning" in tags:
        return ESTADO_PREVIO

    premios = release.get("awards") or []
    estados = {a.get("status") for a in premios if a.get("status")}
    if premios and estados == {"unsuccessful"}:
        return ESTADO_RESUELTA
    # Un anuncio de resultado en el que todavía no hay nada decidido.
    if premios and estados == {"pending"} and not release.get("contracts"):
        return ESTADO_EVALUACION
    if release.get("contracts"):
        return ESTADO_FORMALIZADA
    if premios or "award" in tags:
        return ESTADO_ADJUDICADA
    if "tender" in tags:
        return ESTADO_PUBLICADA
    # Sin `tag` y sin adjudicación. Comprobado contra el eForms del mismo día: son
    # ContractNotice con plazo de presentación, o sea licitaciones vivas.
    if not tags:
        return ESTADO_PUBLICADA
    return ESTADO_DESCONOCIDO


def _comprador(release: dict) -> tuple[str | None, dict]:
    """Nombre del comprador y su ficha completa de `parties`.

    `buyer` en OCDS es solo una referencia (id y nombre); la entrada de `parties` con rol
    `buyer` es la que trae dirección y NUTS. Y se prefiere el comprador a
    `procuringEntity`: la central de compras que tramita el expediente no es quien compra,
    y para vender importa quién compra.
    """
    ref = release.get("buyer") or {}
    compradores = [p for p in (release.get("parties") or [])
                   if "buyer" in (p.get("roles") or [])]
    if compradores:
        # El rol manda; el id solo desempata cuando hay más de un comprador. Y se mira
        # tanto `id` como `identifier.id` porque NO siempre son la misma cosa: hay
        # anuncios donde `buyer.id` es el número de registro mercantil («HRB 20680»)
        # mientras que en `parties` el id es el local del anuncio («ORG-0001»). Cruzando
        # solo por `id`, el comprador no se encontraba y se perdía su NUTS, que es de
        # donde sale el Bundesland cuando el lugar de ejecución no lo trae.
        elegido = compradores[0]
        if len(compradores) > 1 and ref.get("id"):
            claves = {ref.get("id"), (ref.get("identifier") or {}).get("id")}
            elegido = next(
                (p for p in compradores
                 if p.get("id") in claves or (p.get("identifier") or {}).get("id") in claves),
                elegido,
            )
        return elegido.get("name") or ref.get("name"), elegido
    # Sin entrada en `parties` queda la referencia, que a veces trae dirección propia.
    if ref.get("address"):
        return ref.get("name"), ref
    entidad = (release.get("tender") or {}).get("procuringEntity") or {}
    return ref.get("name") or entidad.get("name"), {}


def _adjudicaciones(release: dict) -> list[dict]:
    """El resultado de cada lote según el OCDS, cuando no se ha podido leer del eForms.

    Trae menos: ni las ofertas recibidas ni el tamaño de la empresa. Y a quién se adjudicó
    solo está en `awards[].suppliers[]` en el 14 % de los casos (medido sobre 5.818): lo
    normal es que el `award` traiga el lote, la fecha y el estado, y que la empresa esté en
    `parties` con el rol `supplier`, sin decir de qué lote. Quedándose solo con lo primero,
    Auftragnehmer se llenaba al 3 % y parecía que Alemania no publica quién gana.
    """
    contratos = {c.get("awardID"): c for c in release.get("contracts") or []}
    salida = []
    for premio in release.get("awards") or []:
        contrato = contratos.get(premio.get("id")) or {}
        nombres = [n for n in (limpio(p.get("name")) for p in premio.get("suppliers") or []) if n]
        importe = _importe_eur(premio.get("value"))
        formal = fecha_real(contrato.get("dateSigned"))
        salida.append({
            "lote": num_lote((premio.get("relatedLots") or [None])[0]),
            "resultado": premio.get("status"),
            "adjudicatario": " · ".join(dict.fromkeys(nombres)) or None,
            "nif_adjudicatario": None,
            "importe": importe if importe is not None else _importe_eur(contrato.get("value")),
            "fecha": fecha_real(premio.get("date")) or formal,
            "formalizacion": formal,
            "num_ofertas": None, "oferta_min": None, "oferta_max": None,
            "ofertas_pyme": None, "pyme_ganadora": None,
        })
    return salida


def _proveedores(release: dict) -> list[str]:
    """Las empresas adjudicatarias que da `parties`, sin saber de qué lote es cada una."""
    return list(dict.fromkeys(
        n for n in (limpio(p.get("name")) for p in release.get("parties") or []
                    if "supplier" in (p.get("roles") or [])) if n))


def _documentos(urls: list[str]) -> list[dict]:
    """Los enlaces con el nombre del portal, que es lo que distingue uno de otro: el
    servicio no publica el título de los documentos."""
    salida = []
    for url in urls:
        host = re.sub(r"^www\.", "", re.sub(r"^\w+://", "", url).split("/")[0].split(":")[0])
        salida.append({"tipo": "Vergabeunterlagen",
                       "nombre": f"Vergabeunterlagen auf {host}" if host else None, "url": url})
    return salida


def _vorinformationen(release: dict) -> list[str]:
    """BT-125: de qué Vorinformation dice venir el anuncio, si la señala con su id.

    También se publica con el número de TED («384770-2026»), pero con eso no se puede
    encontrar aquí el anuncio al que se refiere.
    """
    salida = []
    for otro in release.get("relatedProcesses") or []:
        m = re.match(r"^([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(?:-\d+)?$",
                     str(otro.get("identifier") or "").strip().lower())
        if m and "planning" in (otro.get("relationship") or []) and m.group(1) not in salida:
            salida.append(m.group(1))
    return salida


def _detalle_lotes(tender: dict, importes: dict) -> list[dict]:
    """Cada lote por separado, para saber cuál encaja y a cuánto sale (ver
    `matching.lotes_que_casan`). Solo si hay más de uno."""
    lotes = tender.get("lots") or []
    if len(lotes) < 2:
        return []
    cpv: dict[str, list[str]] = {}
    for item in tender.get("items") or []:
        clases = [item.get("classification") or {}, *(item.get("additionalClassifications") or [])]
        for c in clases:
            if (c.get("scheme") or "").upper() == "CPV" and c.get("id"):
                lista = cpv.setdefault(item.get("relatedLot"), [])
                if c["id"] not in lista:
                    lista.append(c["id"])
    salida = []
    for lote in lotes[:eforms.MAX_LOTES_DETALLE]:
        importe = _importe_eur(lote.get("value"))
        salida.append({
            "lote": num_lote(lote.get("id")),
            "nombre": lote.get("title"),
            "descripcion": _recortar(lote.get("description"), eforms.MAX_DESC_LOTE),
            "cpv": cpv.get(lote.get("id"), []),
            "importe": importe if importe is not None else importes.get(lote.get("id")),
        })
    return salida


def parsear_release(payload: dict, **extra) -> Licitacion | None:
    """Traduce un fichero OCDS del servicio a una `Licitacion`.

    `extra` es lo que `eforms.leer` ha sacado del XML del mismo anuncio, cuando se ha
    descargado. En lo que dan los dos —el valor estimado, el contacto— manda el OCDS, que
    es la fuente normalizada, y el eForms solo RELLENA. En el resultado manda el eForms,
    que es el único que dice qué empresa ganó cada lote y contra cuántas.

    Todo se pasa al CONSTRUCTOR y no se asigna después, porque asignar después se salta
    `__post_init__` y con él la normalización de fechas y el cálculo de
    `fecha_fin_prevista`.
    """
    releases = payload.get("releases") or []
    if not releases:
        return None
    r = releases[0]
    t = r.get("tender") or {}
    if not r.get("id"):
        return None

    organo, ficha_comprador = _comprador(r)

    cpv: list[str] = []
    nuts = lugar = None
    for item in t.get("items") or []:
        clas = item.get("classification") or {}
        if (clas.get("scheme") or "").upper() == "CPV" and clas.get("id"):
            cpv.append(clas["id"])
        for otra in item.get("additionalClassifications") or []:
            if (otra.get("scheme") or "").upper() == "CPV" and otra.get("id"):
                cpv.append(otra["id"])
        direccion = item.get("deliveryAddress") or {}
        nuts = nuts or direccion.get("region")
        lugar = lugar or direccion.get("locality")
    # El 89 % de los anuncios trae la región en el lugar de ejecución; en un 3 % solo
    # está la del comprador, y un 7 % no trae ninguna.
    origen_nuts = "leistungsort"
    if not nuts:
        direccion = ficha_comprador.get("address") or {}
        nuts = direccion.get("region")
        lugar = lugar or direccion.get("locality")
        origen_nuts = "vergabestelle" if nuts else "ninguno"

    lotes = t.get("lots") or []
    inicios, finales, duraciones = [], [], []
    for lote in lotes:
        periodo = lote.get("contractPeriod") or {}
        if periodo.get("startDate"):
            inicios.append(periodo["startDate"])
        if periodo.get("endDate"):
            finales.append(periodo["endDate"])
        if periodo.get("durationInDays"):
            duraciones.append(periodo["durationInDays"])

    resultados = extra.get("adjudicaciones") or []
    if not any(a["adjudicatario"] or a["num_ofertas"] is not None for a in resultados):
        resultados = _adjudicaciones(r) or resultados
    resumen = resumir_adjudicaciones(resultados)
    if extra.get("importe_adjudicacion") is not None:
        resumen["importe_adjudicacion"] = extra["importe_adjudicacion"]
    if not resumen["adjudicatario"]:
        resumen["adjudicatario"] = " · ".join(_proveedores(r)) or None

    procedimiento = t.get("procurementMethodDetails")
    descripcion = _recortar(t.get("description"), MAX_DESCRIPCION)

    estado = _estado(r)
    # El eForms lo dice sin rodeos: `clos-nw` es que el lote se cerró sin ganador, y
    # `open-nw`, que todavía no lo hay. Solo si lo dicen TODOS los lotes.
    codigos = {a["resultado"] for a in extra.get("adjudicaciones") or []}
    if codigos == {"clos-nw"}:
        estado = ESTADO_RESUELTA
    elif codigos == {"open-nw"}:
        estado = ESTADO_EVALUACION
    if extra.get("anulado"):
        estado = ESTADO_ANULADA
    publicado = hora_berlin(r.get("date"))
    urls = list(dict.fromkeys(
        d["url"] for d in (t.get("documents") or []) if d.get("url")))[:MAX_PLIEGOS]

    contacto = ficha_comprador.get("contactPoint") or (r.get("buyer") or {}).get("contactPoint") or {}
    registro = ficha_comprador.get("id") or (r.get("buyer") or {}).get("id")
    previas = _vorinformationen(r)
    detalle_lotes = _detalle_lotes(t, extra.get("importes_lote") or {})
    return Licitacion(
        # Las Markterkundungen (Vorinformationen) van con sufijo de fuente propio, igual
        # que el radar español separa las consultas preliminares. Sirve para tener un
        # perfil deliberadamente amplio aplicado SOLO a ellas: son pocas —147 de 22.892
        # en un mes— y en esa fase todavía se puede influir en el pliego, así que ahí
        # compensa verlo todo. Con una fuente única no se puede acotar y ese perfil
        # amplio inundaría la bandeja.
        fuente=("oeffentlichevergabe:markterkundung" if estado == ESTADO_PREVIO
                else "oeffentlichevergabe"),
        # El uuid del ANUNCIO, sin el número de versión: así la versión 02 actualiza la
        # fila de la 01 en vez de crear otra.
        id_externo=r["id"],
        id_procedimiento=r.get("ocid"),
        # El Geschäftszeichen solo está en el eForms, y solo en los anuncios eForms-DE
        # nativos: los relevados desde service.bund.de llegan sin él (medido: 150/150
        # frente a 0/150). Sin él la agrupación no sufre, porque va por `ocid`.
        expediente=extra.get("expediente"),
        organo=organo,
        nif_organo=eforms.ust_id(registro) or extra.get("nif_organo"),
        leitweg_id=eforms.leitweg_id(registro) or extra.get("leitweg_id"),
        nivel_admin=extra.get("nivel_admin"),
        organo_telefono=eforms.telefono(contacto.get("telephone")) or extra.get("organo_telefono"),
        organo_email=eforms.correo(contacto.get("email")) or extra.get("organo_email"),
        organo_web=eforms.web(contacto.get("url")) or extra.get("organo_web"),
        organo_perfil_url=extra.get("organo_perfil_url"),
        objeto=t.get("title"),
        descripcion=descripcion,
        cpv=cpv,
        # Solo hay una cifra publicada y es el valor estimado; no hay presupuesto base
        # separado como en España. Y solo aparece en el 10 % de los anuncios.
        valor_estimado=_importe_eur(t.get("value")) or extra.get("valor_estimado"),
        procedimiento=PROCEDIMIENTOS.get((procedimiento or "").strip().lower(), procedimiento),
        tipo_contrato=TIPOS_CONTRATO.get(t.get("mainProcurementCategory")),
        estado=estado,
        estado_origen=" ".join(sorted(r.get("tag") or [])) or None,
        fecha_publicacion=publicado,
        fecha_limite_presentacion=extra.get("plazo"),
        fecha_actualizacion=publicado,
        nuts=nuts,
        lugar=lugar,
        bundesland=bundesland_desde_nuts(nuts),
        url_detalle=FICHA + r["id"],
        urls_pliegos=urls,
        documentos=_documentos(urls),
        lote_num=num_lote(lotes[0].get("id")) if len(lotes) == 1 else None,
        lote_desc=_recortar(" \n".join(filter(None, (_texto_lote(l) for l in lotes))),
                            MAX_LOTES),
        **resumen,
        # Solo cuando el anuncio es el del resultado: es la base para estimar cuándo acaba
        # un contrato del que no se publica la fecha (ver `model.fin_estimado`).
        fecha_anuncio_adjudicacion=(
            publicado if estado in (ESTADO_ADJUDICADA, ESTADO_FORMALIZADA) else None),
        # El eForms da la duración en la unidad en que se escribió («48 MONTH»); el OCDS la
        # convierte a días.
        duracion_meses=(extra.get("duracion_meses")
                        or (duracion_a_meses(max(duraciones), "DAY") if duraciones else None)),
        fecha_inicio_ejecucion=fecha_real(min(inicios)) if inicios else None,
        fecha_fin_prevista=fecha_real(max(finales)) if finales else None,
        sda=extra.get("sda"),
        peso_precio=extra.get("peso_precio"),
        peso_tecnico=extra.get("peso_tecnico"),
        prorroga_texto=extra.get("prorroga_texto"),
        prorroga_meses=extra.get("prorroga_meses"),
        # Mínimo a conciencia. Volcar el release entero son 5,5 kB por anuncio: sobre dos
        # años de histórico, más de 4 GB de base por una decisión de una línea.
        raw={
            "version": payload.get("version"),
            "tag": r.get("tag"),
            "nuts_origen": origen_nuts,
            **({"tipo_anuncio": extra["tipo_anuncio"]} if extra.get("tipo_anuncio") else {}),
            **({"vorinformation": previas} if previas else {}),
            **({"criterios": extra["criterios"]} if extra.get("criterios") else {}),
            **({"lotes": detalle_lotes} if detalle_lotes else {}),
            # El detalle por lote, cuando la ficha no lo puede contar entero.
            **({"adjudicaciones": resultados[:MAX_ADJUDICACIONES]}
               if len(resultados) > 1 else {}),
        },
    )


# Cómo se reparte el rato que lleva un día entre bajar sus dos ficheros y leerlos, y lo que
# pesan los de un día laborable (diciembre de 2026). El servicio no dice el tamaño de lo que
# manda, y con esto se puede decir cuánto queda.
PARTE_DESCARGA = {"ocds": 0.2, "eforms": 0.4}
BYTES_TIPICOS = {"ocds": 1_700_000, "eforms": 4_500_000}


class FuenteOeffentlicheVergabe:
    """Conector del Bekanntmachungsservice.

    La unidad de trabajo es el **día cerrado**, y de ahí cuelga todo el diseño: el export
    de un día que ya terminó no vuelve a cambiar nunca, así que se puede guardar en caché
    para siempre. Con eso desaparece entera la clase de fallo del ZIP que se reescribe a
    diario y que, reaprovechado, hace creer que un periodo está completo cuando le faltan
    semanas.

    Y resulta que el propio servicio lo impone: pedir el día de HOY devuelve un 400 con
    «The specified pubDay exceeds the allowed range. It must lie in the past». O sea que
    todo lo que se puede descargar está, por definición, cerrado. Por eso el último día
    que se pide es siempre ayer —en hora de Berlín, no la del portátil— y no hay ninguna
    rama sin caché.
    """

    nombre = "oeffentlichevergabe"

    def __init__(self, *, con_eforms: bool = True, meses_atras: int | None = None,
                 dias_ventana: int = 30, dias_primera_vez: int = 7,
                 dir_cache: Path | None = None, hoy: date | None = None) -> None:
        self.con_eforms = con_eforms
        self.meses_atras = meses_atras
        self.dias_ventana = dias_ventana
        self.dias_primera_vez = dias_primera_vez
        self.dir_cache = Path(dir_cache) if dir_cache else rutas.CACHE
        self._hoy = hoy
        self._cursor_nuevo: str | None = None
        self._ultimo_publicado: str | None = None
        # En la búsqueda de cada día, cuántos días van y cuántos son.
        self._dias: tuple[int, int] | None = None

    # -- utilidades -------------------------------------------------------------------

    @property
    def hoy(self) -> date:
        return self._hoy or _hoy_berlin()

    @property
    def ultimo_dia(self) -> date:
        """Ayer. Hoy todavía no existe para el servicio: contesta 400."""
        return self.hoy - timedelta(days=1)

    def cursor_nuevo(self) -> str | None:
        return self._cursor_nuevo

    def frescura(self) -> str | None:
        """La fecha del anuncio más reciente de los que ha traído esta ingesta.

        Con eso `consultas.salud` distingue una búsqueda sin novedades de una fuente que
        lleva días sin publicar. None si no ha llegado ninguno: entonces `pipeline` mira el
        último que hay guardado.
        """
        return self._ultimo_publicado

    def _url(self, parametro: str, valor: str) -> str:
        return f"{BASE}?{parametro}={valor}"

    def _avance(self, del_dia: float, formato: str | None = None) -> None:
        """`del_dia`, de 0 a 1, es lo hecho del día en curso; `formato`, lo que se baja."""
        if self._dias:
            van, son = self._dias
            progreso.avance(van + del_dia, son, parte=PARTE_DESCARGA.get(formato, 0.0),
                            bytes_tipicos=BYTES_TIPICOS.get(formato, 0))

    def _traer(self, parametro: str, valor: str, formato: str) -> Path:
        """Descarga un tramo y lo deja en la caché. Todo lo descargable está cerrado.

        Devuelve el fichero y no su contenido: el eForms de un mes son unos 150 MB."""
        destino = self.dir_cache / f"ov_{formato}_{valor}.zip"
        if destino.exists() and zipfile.is_zipfile(destino):
            return destino
        # Resetear los contadores antes de cada descarga: sin esto la barra se queda
        # enseñando «fichero 1398 de 1398» al 100% durante toda la descarga siguiente,
        # que desde fuera se ve igual que una aplicación colgada.
        progreso.subtarea(0, 0)
        self._avance(PARTE_DESCARGA["ocds"] if formato == "eforms" else 0.0, formato)
        net.descargar_a_fichero(self._url(parametro, valor), destino,
                                cabeceras={"Accept": ACEPTA[formato]})
        return destino

    def _abrir_eforms(self, parametro: str, valor: str) -> zipfile.ZipFile | None:
        if not self.con_eforms:
            return None
        try:
            return zipfile.ZipFile(self._traer(parametro, valor, "eforms"))
        except (net.ErrorRed, zipfile.BadZipFile, OSError) as exc:
            # Sin plazos se puede vivir —la ficha sale sin fecha de cierre—; sin el cuerpo
            # no. Así que esto avisa y sigue en vez de tumbar el tramo.
            log.warning("%s: Die eForms von %s ließen sich nicht laden (%s)",
                        self.nombre, valor, exc)
            return None

    def _leer_eforms(self, zf: zipfile.ZipFile | None, nombre: str) -> dict:
        """Lo que el eForms del mismo anuncio sabe y el OCDS no. Un XML ilegible no se
        lleva la ficha por delante."""
        if zf is None:
            return {}
        try:
            return eforms.leer(zf.read(f"{Path(nombre).stem}.xml"))
        except KeyError:
            return {}
        except (ET.ParseError, zipfile.BadZipFile, ValueError) as exc:
            log.warning("%s: unlesbares eForms in %s: %s", self.nombre, nombre, exc)
            return {}

    def _tramo(self, parametro: str, valor: str) -> Iterator[Licitacion]:
        """Un día o un mes: descarga, cruza con el eForms si toca, y va soltando fichas."""
        ocds = self._traer(parametro, valor, "ocds")
        xml = self._abrir_eforms(parametro, valor)
        try:
            with zipfile.ZipFile(ocds) as zf:
                # ORDENADOS. Un mismo anuncio aparece en el mismo ZIP con la versión 01 y la
                # 02 —medido: 126 casos en un mes— y con el orden de archivo la 01 puede
                # procesarse después de la 02. La última escritura gana, así que en la base
                # quedaría la versión vieja, con su estado y su plazo obsoletos, y con la
                # huella «correcta» según esa versión vieja: no se volvería a corregir.
                nombres = sorted(n for n in zf.namelist() if n.lower().endswith(".json"))
                progreso.subtarea(0, len(nombres))
                bajado = sum(PARTE_DESCARGA.values())
                for i, nombre in enumerate(nombres, 1):
                    progreso.subtarea(i, len(nombres))
                    self._avance(bajado + (1 - bajado) * i / len(nombres))
                    try:
                        payload = json.loads(zf.read(nombre))
                    except (json.JSONDecodeError, KeyError) as exc:
                        log.warning("%s: %s unlesbar (%s)", self.nombre, nombre, exc)
                        continue
                    lic = parsear_release(payload, **self._leer_eforms(xml, nombre))
                    if lic is None:
                        continue
                    if (lic.fecha_publicacion or "") > (self._ultimo_publicado or ""):
                        self._ultimo_publicado = lic.fecha_publicacion
                    yield lic
        finally:
            if xml is not None:
                xml.close()

    # -- el contrato de `Fuente` -------------------------------------------------------

    def incremental(self, cursor: str | None) -> Iterator[Licitacion]:
        """Los días publicados desde el cursor, ambos incluidos.

        No hay ventana de solape hacia atrás: una corrección se publica como una versión
        nueva en SU día, no en el del anuncio original, así que mirar solo hacia delante
        no pierde nada.
        """
        ultimo = self.ultimo_dia
        try:
            desde = date.fromisoformat(cursor) + timedelta(days=1) if cursor else None
        except (TypeError, ValueError):
            desde = None
        if desde is None:
            # Una ventana corta a propósito: el histórico lo trae `historico()`, y la
            # primera ingesta no tiene por qué bajar un mes entero para nada.
            desde = ultimo - timedelta(days=self.dias_primera_vez - 1)

        dia = desde
        while dia <= ultimo:
            van, son = (dia - desde).days, (ultimo - desde).days + 1
            self._dias = van, son
            progreso.tarea(f"Neues vom {dia.isoformat()}",
                           f"Tag {van + 1} von {son}" if son > 1 else "")
            yield from self._tramo("pubDay", dia.isoformat())
            self._cursor_nuevo = dia.isoformat()
            dia += timedelta(days=1)

    def historico(self, anio: int) -> Iterator[Licitacion]:
        """Un año, mes a mes.

        La captura de errores va **por mes y no por año**, al revés que en una fuente
        donde un año es un solo fichero. Aquí un año son doce descargas: con un try por
        año, una caída en marzo se llevaría por delante de abril a diciembre. Solo se
        propaga el fallo si no se ha podido traer NINGÚN mes, que es cuando de verdad hay
        que marcar la fuente como caída.
        """
        meses = self._meses_de(anio)
        if not meses:
            # Un año enteramente fuera de la ventana no es un error: no se pide y ya.
            # Si lanzara, el pipeline marcaría la fuente como fallida.
            return

        fallos, exitos = [], 0
        for i, mes in enumerate(meses, 1):
            progreso.tarea(f"Historie {anio} · Monat {i} von {len(meses)} ({mes})")
            try:
                if mes == self.hoy.strftime("%Y-%m"):
                    # El mes en curso no está cerrado, así que su `pubMonth` se quedaría
                    # cacheado a medias para siempre. Se pide día a día: cada día
                    # terminado sí es definitivo.
                    yield from self._dias_del_mes_en_curso()
                else:
                    yield from self._tramo("pubMonth", mes)
                exitos += 1
            except (net.ErrorRed, zipfile.BadZipFile, OSError) as exc:
                if isinstance(exc, net.ErrorRed) and exc.codigo == 404:
                    log.info("%s: nichts veröffentlicht in %s", self.nombre, mes)
                    exitos += 1
                    continue
                log.warning("%s: %s fehlgeschlagen (%s); weiter mit den übrigen Monaten",
                            self.nombre, mes, exc)
                fallos.append(mes)
        if fallos and not exitos:
            raise net.ErrorRed(
                f"Kein Monat von {anio} ließ sich laden: {', '.join(fallos)}"
            )
        # Si este año llega hasta el mes en curso, el histórico ha traído TODO lo
        # publicado hasta ayer, así que puede dejar el cursor puesto. En una fuente donde
        # el histórico tiene fecha de corte esto sería mentira —quedaría un hueco entre el
        # corte y hoy que no traería nadie—, pero aquí el histórico y la incremental
        # hablan la misma unidad, el día, y el último mes se pide día a día.
        if not fallos and meses and meses[-1] == self.hoy.strftime("%Y-%m"):
            self._cursor_nuevo = self.ultimo_dia.isoformat()

    def _dias_del_mes_en_curso(self) -> Iterator[Licitacion]:
        ultimo = self.ultimo_dia
        dia = self.hoy.replace(day=1)
        while dia <= ultimo:
            yield from self._tramo("pubDay", dia.isoformat())
            dia += timedelta(days=1)

    def _meses_de(self, anio: int) -> list[str]:
        """Los meses de ese año que caen dentro de la ventana y no son futuros."""
        hoy = self.hoy
        limite = None
        if self.meses_atras:
            # `meses_atras=24` desde septiembre de 2026 -> desde octubre de 2024.
            total = hoy.year * 12 + (hoy.month - 1) - (self.meses_atras - 1)
            limite = (total // 12, total % 12 + 1)
        meses = []
        for mes in range(1, 13):
            if (anio, mes) > (hoy.year, hoy.month):
                break
            if limite and (anio, mes) < limite:
                continue
            meses.append(f"{anio:04d}-{mes:02d}")
        return meses
