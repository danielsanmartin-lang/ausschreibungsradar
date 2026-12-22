"""Lectura de un anuncio en eForms (el XML), en los campos de nuestro modelo.

El OCDS trae el cuerpo del anuncio, pero no el plazo, ni el Geschäftszeichen, ni cuántas
ofertas se recibieron, ni quién ganó cada lote, ni los criterios, ni las prórrogas. Todo
eso está en el eForms, y es la mitad de lo que hace falta para decidir si se va a por algo
y para saber quién lo tiene ahora.

El servicio mezcla DOS variantes de XML: los eForms-DE nativos (prefijos `cbc:`/`cac:`) y
los relevados desde service.bund.de, que llegan con prefijos numerados (`ns8:`, `ns7:`) y
con menos contenido. Por eso lo primero es quitar los namespaces y trabajar con el nombre
LOCAL de cada etiqueta: un parser atado a los prefijos dejaría la mitad de los plazos en
NULL sin que fallara nada.

Los campos llevan anotado su BT-xxx, que es como los nombra la especificación.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from ..model import _importe, duracion_a_meses, parsear_prorroga

# Un importe de 0, 0,01 o 1 euro es «no lo publico» escrito de otra forma: el formulario
# obliga a poner una cifra. Medido sobre un día, 160 de 830 importes son uno de esos tres.
# Como cifra de verdad, daría bajas del 99 % en la analítica.
IMPORTE_MINIMO_CREIBLE = 1.0

# Hasta aquí se guarda el detalle de los lotes en `raw`: hay anuncios con cientos.
MAX_LOTES_DETALLE = 60
MAX_DESC_LOTE = 400


# --- Limpieza de valores ---------------------------------------------------


def sin_desplazamiento(valor: str | None) -> str | None:
    """`2026-10-15+02:00` -> `2026-10-15`.

    Se quita a propósito, no se conserva. Por dos razones duras: `model._fecha_iso` no
    tiene patrón para `%Y-%m-%d%z` y `datetime.fromisoformat` no traga esa forma por
    debajo de Python 3.11; y mezclar en la misma columna TEXT valores con y sin
    desplazamiento rompe las comparaciones lexicográficas de fechas que hacen las
    consultas. Alemania es un solo huso: se guarda hora de pared.
    """
    if not valor:
        return None
    return re.sub(r"(?:Z|[+-]\d{2}:?\d{2})$", "", valor.strip()) or None


def _ultimo_domingo(anio: int, mes: int) -> datetime:
    dia = datetime(anio, mes, 31, 1, tzinfo=timezone.utc)
    return dia - timedelta(days=(dia.weekday() + 1) % 7)


def hora_berlin(valor: str | None) -> str | None:
    """Un instante en UTC, en la hora de pared de Alemania.

    El OCDS da la firma del contrato en UTC («2026-12-14T23:00:00.000Z»), que en Berlín es
    ya el día 15: quitándole solo la Z, todos los contratos quedaban firmados un día antes.
    El horario de verano se calcula con la regla de la UE —del último domingo de marzo al
    de octubre, a la 01:00 UTC— y no con `zoneinfo`, que en Windows no trae los husos.
    """
    if not valor:
        return None
    v = valor.strip()
    if "T" not in v or not v.endswith("Z"):
        return sin_desplazamiento(v)
    try:
        utc = datetime.fromisoformat(re.sub(r"\.\d+", "", v[:-1])).replace(tzinfo=timezone.utc)
    except ValueError:
        return sin_desplazamiento(v)
    verano = _ultimo_domingo(utc.year, 3) <= utc < _ultimo_domingo(utc.year, 10)
    return (utc + timedelta(hours=2 if verano else 1)).replace(tzinfo=None).isoformat()


def fecha_real(valor: str | None) -> str | None:
    """La fecha, salvo que sea la de relleno del formulario («2000-01-01»)."""
    v = hora_berlin(valor)
    return None if not v or v[:4] <= "2000" else v


def importe_creible(valor) -> float | None:
    v = _importe(valor)
    return v if v is not None and v > IMPORTE_MINIMO_CREIBLE else None


# Lo que se escribe en un campo obligatorio cuando no se quiere rellenar.
_RELLENO = re.compile(
    r"^(?:k(?:eine)?\.?\s*angaben?|keine?|entf[aä]llt|unbekannt|nicht\s+(?:bekannt|vorhanden)|"
    r"n\.?\s*[nab]\.?|na|none|null|[-–.\s/0x]*|(\d)\1*)$", re.IGNORECASE)


def limpio(valor: str | None) -> str | None:
    """El texto, o None si es un relleno: «keine Angabe», «---», «N.N.», «000»…"""
    v = re.sub(r"\s+", " ", valor or "").strip()
    return None if not v or _RELLENO.match(v) else v


def telefono(valor: str | None) -> str | None:
    v = limpio(valor)
    return v if v and len(re.sub(r"\D", "", v)) >= 6 else None


def correo(valor: str | None) -> str | None:
    v = limpio(valor)
    return v if v and re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", v) else None


def web(valor: str | None) -> str | None:
    v = limpio(valor)
    if not v or " " in v or "." not in v or "@" in v:
        return None
    return v if re.match(r"^https?://", v, re.IGNORECASE) else (
        None if ":" in v.split("/")[0] else f"https://{v}")


_UST_ID = re.compile(r"\bDE[\s-]*((?:\d[\s.]*){9})(?![\d])", re.IGNORECASE)
_UST_ID_UE = re.compile(r"^(?:ATU\d{8}|(?:BE|BG|CH|CY|CZ|DK|EE|EL|ES|FI|FR|GB|HR|HU|IE|IT|LT|LU"
                        r"|LV|MT|NL|PL|PT|RO|SE|SI|SK)[0-9A-Z]{8,12})$")


def ust_id(valor: str | None) -> str | None:
    """La USt-IdNr. sin adornos: «USt.-ID DE 329 214 156» -> «DE329214156».

    Solo eso. En el mismo campo la gente escribe el teléfono («t:022894990»), un UUID, el
    número del registro mercantil sin decir de qué juzgado o «keine Angabe», y como esto
    sirve para reconocer que dos nombres son la misma empresa, un número dudoso haría más
    daño que un hueco.
    """
    v = limpio(valor)
    if not v:
        return None
    m = _UST_ID.search(v)
    if m:
        return "DE" + re.sub(r"\D", "", m.group(1))
    junto = re.sub(r"[\s.-]", "", v).upper()
    return junto if _UST_ID_UE.match(junto) else None


# Leitweg-ID: Grobadressierung (01-16 los Länder, 99x la Federación), Feinadressierung
# opcional y dos cifras de control. El prefijo «0204:» es el del esquema en Peppol.
_LEITWEG = re.compile(
    r"(?<![\w-])((?:0[1-9]|1[0-6]|99)\d{0,10}(?:-[0-9A-Za-z]{1,30})?-\d{2})(?![\w])")


def leitweg_id(valor: str | None) -> str | None:
    """La Leitweg-ID de la Vergabestelle, que es a la que hay que facturar."""
    v = limpio(valor)
    m = _LEITWEG.search(v) if v else None
    return m.group(1) if m else None


def num_lote(valor: str | None) -> str | None:
    """`LOT-0003` -> `3`. `LOT-0000` es la forma de decir que no hay lotes."""
    m = re.match(r"^LOT-0*(\d*)$", (valor or "").strip(), re.IGNORECASE)
    if m:
        return m.group(1) or None
    return limpio(valor)


# --- Quién compra ----------------------------------------------------------

# BT-11, la forma jurídica del comprador (`buyer-legal-type`, con las variantes que añade
# la versión alemana), en el nivel que le importa a quien vende.
_BUND = "Bund"
_LAND = "Land"
_KOMMUNE = "Kommune"
_UNTERNEHMEN = "Öffentliches Unternehmen"
_SONSTIGE = "Sonstige Auftraggeber"
NIVELES = {
    "cga": _BUND, "body-pl-cga": _BUND, "oberst-bbeh": _BUND, "omu-bbeh": _BUND,
    "omu-bbeh-niedrig": _BUND, "koerp-oer-bund": _BUND, "anst-oer-bund": _BUND,
    "stift-oer-bund": _BUND,
    "ra": _LAND, "body-pl-ra": _LAND, "oberst-lbeh": _LAND, "omu-lbeh": _LAND,
    "koerp-oer-land": _LAND, "anst-oer-land": _LAND, "stift-oer-land": _LAND,
    "la": _KOMMUNE, "body-pl-la": _KOMMUNE, "kommun-beh": _KOMMUNE,
    "koerp-oer-kommun": _KOMMUNE, "anst-oer-kommun": _KOMMUNE, "stift-oer-kommun": _KOMMUNE,
    "pub-undert": _UNTERNEHMEN, "pub-undert-cga": _UNTERNEHMEN, "pub-undert-ra": _UNTERNEHMEN,
    "pub-undert-la": _UNTERNEHMEN, "spec-rights-entity": _UNTERNEHMEN,
}


def nivel(codigo: str | None) -> str | None:
    c = (codigo or "").strip().lower()
    return NIVELES.get(c, _SONSTIGE) if c else None


# --- El XML ----------------------------------------------------------------


def _t(nodo, ruta: str) -> str | None:
    """El texto del primer elemento de la ruta."""
    if nodo is None:
        return None
    e = nodo.find(ruta)
    return ((e.text or "").strip() or None) if e is not None else None


def _codigo(nodo, ruta: str, lista: str) -> str | None:
    """El código de la ruta que pertenece a esa lista (`listName`)."""
    if nodo is None:
        return None
    for e in nodo.findall(ruta):
        if (e.get("listName") or "") == lista and (e.text or "").strip():
            return e.text.strip()
    return None


def _euros(nodo, ruta: str) -> float | None:
    """El importe, solo si está en euros y no es un relleno.

    La moneda va como atributo. Un número sin su moneda en una columna que después se suma
    y se ordena es la forma más barata de que la analítica mienta.
    """
    e = nodo.find(ruta) if nodo is not None else None
    if e is None or (e.get("currencyID") or "EUR").upper() != "EUR":
        return None
    return importe_creible((e.text or "").strip())


def _entero(valor: str | None) -> int | None:
    try:
        n = int(float(valor)) if valor else None
    except ValueError:
        return None
    # Un dato que se reserva (`FieldsPrivacy`) se publica como -1.
    return n if n is not None and n >= 0 else None


def _plazo(raiz) -> str | None:
    """Hasta cuándo se puede presentar algo: BT-1311 o, si no lo hay, BT-131.

    En los procedimientos con Teilnahmewettbewerb lo primero que vence es la solicitud de
    participación, y es la fecha que cuenta: cuando se abre el plazo de ofertas, quien no
    la presentó ya está fuera. Con varios lotes, la más temprana.
    """
    for periodo in ("ParticipationRequestReceptionPeriod", "TenderSubmissionDeadlinePeriod"):
        fechas = []
        for p in raiz.iter(periodo):
            dia = sin_desplazamiento(_t(p, "EndDate"))
            hora = sin_desplazamiento(_t(p, "EndTime"))
            if dia:
                fechas.append(f"{dia}T{hora}" if hora else dia)
        if fechas:
            return min(fechas)
    return None


def _valor(proyecto) -> float | None:
    """Lo que se espera gastar: BT-27 o, en un acuerdo marco que no lo da, su techo."""
    if proyecto is None:
        return None
    estimado = _euros(proyecto, "RequestedTenderTotal/EstimatedOverallContractAmount")
    if estimado is not None:
        return estimado
    techos = [importe_creible(e.text) for e in proyecto.iter("FrameworkMaximumAmount")
              if (e.get("currencyID") or "EUR").upper() == "EUR"]
    return max((t for t in techos if t is not None), default=None)


def _valor_estimado(raiz, lotes: list, resultado) -> float | None:
    """El del procedimiento entero; si solo lo dan los lotes, la suma.

    El importe adjudicado NO entra aquí: haría que el Preisabschlag comparase una cifra
    consigo misma y diera siempre cero.
    """
    total = _valor(raiz.find("ProcurementProject"))
    if total is not None:
        return total
    por_lote = [_valor(lote.find("ProcurementProject")) for lote in lotes]
    conocidos = [v for v in por_lote if v is not None]
    if conocidos:
        return sum(conocidos) if len(conocidos) == len(por_lote) else None
    return _euros(resultado, "OverallMaximumFrameworkContractsAmount")


_TIPOS_CRITERIO = {"price": "Preis", "cost": "Kosten", "quality": "Qualität"}
# Los pesos que se pueden repartir en porcentaje: tanto por ciento, decimales y puntos
# (exactos o el centro de un rango). Un orden de importancia (`ord-imp`) no es un peso.
_PESOS = {"per-exa", "per-mid", "dec-exa", "dec-mid", "poi-exa", "poi-mid"}


def _criterios(lotes: list) -> dict:
    """BT-539, 540 y 541: los criterios del primer lote que los trae, con su peso en %.

    Los puntos se reparten sobre su total: 60 de 80 puntos son un 75 %, no un 60.
    """
    for lote in lotes:
        criterios, unidades = [], set()
        for c in lote.iter("SubordinateAwardingCriterion"):
            tipo = _t(c, "AwardingCriterionTypeCode")
            if tipo not in _TIPOS_CRITERIO:
                continue
            peso = None
            for p in c.iter("AwardCriterionParameter"):
                unidad = _codigo(p, "ParameterCode", "number-weight")
                if unidad in _PESOS:
                    peso = _importe(_t(p, "ParameterNumeric"))
                    unidades.add(unidad[:3])
            texto = limpio(_t(c, "Name")) or limpio(_t(c, "Description"))
            criterios.append({"tipo": _TIPOS_CRITERIO[tipo], "es_precio": tipo != "quality",
                              "peso": peso, "descripcion": (texto or "")[:200] or None})
        if not criterios:
            continue
        salida = {"criterios": criterios[:12]}
        aviso = " ".join(_t(c, "Description") or "" for c in lote.iter("AwardingCriterion"))
        if all(c["es_precio"] for c in criterios):
            # Solo cuenta el precio, lo digan con un peso o sin él. Salvo que el propio
            # anuncio avise de que hay más criterios en los pliegos.
            if re.search(r"nicht das einzige", aviso, re.IGNORECASE):
                return salida
            salida.update(peso_precio=100.0, peso_tecnico=0.0)
        elif len(unidades) == 1 and all(c["peso"] is not None for c in criterios):
            total = sum(c["peso"] for c in criterios)
            if total > 0:
                precio = sum(c["peso"] for c in criterios if c["es_precio"])
                salida.update(peso_precio=round(100 * precio / total, 1),
                              peso_tecnico=round(100 * (total - precio) / total, 1))
        return salida
    return {}


def _prorroga(lotes: list) -> dict:
    """BT-57 y BT-58: el texto de la Verlängerungsoption y cuántas veces se puede usar."""
    for lote in lotes:
        ext = lote.find("ProcurementProject/ContractExtension")
        if ext is None:
            continue
        veces = _entero(_t(ext, "MaximumNumberNumeric"))
        texto = limpio(_t(ext, "Renewal/Period/Description"))
        if not texto and veces != 0:
            # `OptionsDescription` son las opciones en general —más cantidad, más
            # servicios—: solo cuenta si habla de alargar el contrato.
            opciones = limpio(_t(ext, "OptionsDescription"))
            if opciones and re.search(r"verl[aä]nger", opciones, re.IGNORECASE):
                texto = opciones
        if texto:
            texto, meses = parsear_prorroga(texto[:1000], veces or None)
            if texto:
                return {"prorroga_texto": texto, "prorroga_meses": meses}
        elif veces:
            return {"prorroga_texto": f"Bis zu {veces} Verlängerung{'en' if veces > 1 else ''}"}
    return {}


def _duracion(lotes: list) -> float | None:
    """BT-36: la duración más larga de los lotes, en meses."""
    meses = []
    for lote in lotes:
        e = lote.find("ProcurementProject/PlannedPeriod/DurationMeasure")
        if e is not None:
            meses.append(duracion_a_meses(e.text, e.get("unitCode")))
    return max((m for m in meses if m), default=None)


def _sda(raiz) -> bool | None:
    """BT-766: si es un dynamisches Beschaffungssystem. None si el anuncio no lo dice."""
    codigos = {(e.text or "").strip() for e in raiz.iter("ContractingSystemTypeCode")
               if e.get("listName") == "dps-usage"}
    codigos.discard("")
    return any(c.startswith("dps") for c in codigos) if codigos else None


def _organizaciones(raiz) -> dict:
    salida = {}
    for empresa in raiz.iter("Company"):
        clave = _t(empresa, "PartyIdentification/ID")
        if clave:
            salida[clave] = empresa
    return salida


_KMU = {"micro", "small", "medium"}


def _adjudicaciones(resultado, organizaciones: dict) -> list[dict]:
    """El resultado de cada lote (BG-7): quién gana, por cuánto y contra cuántos.

    El eForms lo reparte en cuatro listas que se señalan unas a otras: el lote
    (`LotResult`), la oferta (`LotTender`), el contrato (`SettledContract`) y quien ofertó
    (`TenderingParty`). Una entrada por oferta ganadora: en un acuerdo marco con veinte
    empresas son veinte del mismo lote.
    """
    if resultado is None:
        return []
    ofertas = {_t(e, "ID"): e for e in resultado.findall("LotTender")}
    contratos = {_t(e, "ID"): e for e in resultado.findall("SettledContract")}
    partes = {_t(e, "ID"): e for e in resultado.findall("TenderingParty")}

    salida = []
    for r in resultado.findall("LotResult"):
        codigo = _t(r, "TenderResultCode")
        cuentas = {}
        for s in r.findall("ReceivedSubmissionsStatistics"):
            cuentas[_t(s, "StatisticsCode")] = _entero(_t(s, "StatisticsNumeric"))
        pymes = cuentas.get("t-sme")
        if pymes is None:
            tamanos = [cuentas[c] for c in ("t-micro", "t-small", "t-med")
                       if cuentas.get(c) is not None]
            pymes = sum(tamanos) if tamanos else None
        base = {
            "lote": num_lote(_t(r, "TenderLot/ID")),
            "resultado": codigo,
            "num_ofertas": cuentas.get("tenders"),
            "oferta_min": _euros(r, "LowerTenderAmount"),
            "oferta_max": _euros(r, "HigherTenderAmount"),
            "ofertas_pyme": pymes,
        }
        vacio = {"adjudicatario": None, "nif_adjudicatario": None, "importe": None,
                 "fecha": None, "formalizacion": None, "pyme_ganadora": None}

        # Ganan las ofertas a las que remite algún contrato. Si el anuncio no enlaza
        # contratos, las del lote que no estén marcadas con un puesto distinto del 1.
        del_lote = [_t(x, "ID") for x in r.findall("LotTender")]
        contrato_de = {}
        for c in (contratos.get(_t(x, "ID")) for x in r.findall("SettledContract")):
            for x in (c.findall("LotTender") if c is not None else ()):
                contrato_de.setdefault(_t(x, "ID"), c)
        ganadoras = [o for o in del_lote if o in contrato_de] or [
            o for o in del_lote
            if o in ofertas and (_t(ofertas[o], "RankCode") or "1") == "1"]
        if codigo not in (None, "selec-w") or not ganadoras:
            salida.append({**vacio, **base})
            continue
        for clave in ganadoras:
            oferta, contrato = ofertas.get(clave), contrato_de.get(clave)
            parte = partes.get(_t(oferta, "TenderingParty/ID"))
            empresas = [organizaciones[i] for i in
                        (_t(x, "ID") for x in (parte.findall("Tenderer") if parte is not None else ()))
                        if i in organizaciones]
            nombres = [n for n in (limpio(_t(e, "PartyName/Name")) for e in empresas) if n]
            nifs = [n for n in (ust_id(_t(e, "PartyLegalEntity/CompanyID")) for e in empresas) if n]
            tamanos = {_t(e, "CompanySizeCode") for e in empresas} - {None}
            formal = fecha_real(_t(contrato, "IssueDate"))
            salida.append({
                **base,
                "adjudicatario": " · ".join(dict.fromkeys(nombres)) or None,
                "nif_adjudicatario": " · ".join(dict.fromkeys(nifs)) or None,
                "importe": _euros(oferta, "LegalMonetaryTotal/PayableAmount"),
                "fecha": fecha_real(_t(contrato, "AwardDate")) or formal,
                "formalizacion": formal,
                "pyme_ganadora": bool(tamanos & _KMU) if tamanos else None,
            })
    return salida


def resumir_adjudicaciones(resultados: list[dict]) -> dict:
    """De todos los resultados, lo que cabe en una ficha.

    - adjudicatario: las ganadoras distintas, en orden, unidas con « · »
      (`consultas.empresas_en` las vuelve a separar para los rankings);
    - importe: por lote el mayor publicado, y la suma de los lotes. Un acuerdo marco con
      veinte empresas en el mismo lote repite el importe del lote en cada resultado, y
      sumarlos lo multiplicaba por veinte;
    - fechas: la primera adjudicación y la primera formalización;
    - competencia: exacta cuando hay un solo lote; con varios se conservan los datos lote
      a lote en `raw["adjudicaciones"]`.
    """
    ganadoras: list[str] = []
    nifs: list[str] = []
    por_lote: dict = {}
    ofertas: dict = {}
    pymes: dict = {}
    for r in resultados:
        for lista, campo in ((ganadoras, "adjudicatario"), (nifs, "nif_adjudicatario")):
            for nombre in (r.get(campo) or "").split(" · "):
                if nombre and nombre not in lista:
                    lista.append(nombre)
        lote = r["lote"]
        if r.get("adjudicatario") and r.get("importe") is not None:
            por_lote[lote] = max(por_lote.get(lote, 0.0), r["importe"])
        if r.get("num_ofertas") is not None:
            ofertas[lote] = max(ofertas.get(lote, 0), r["num_ofertas"])
        if r.get("ofertas_pyme") is not None:
            pymes[lote] = max(pymes.get(lote, 0), r["ofertas_pyme"])
    un_solo_lote = len({r["lote"] for r in resultados}) <= 1

    def primera(campo):
        return min((r[campo] for r in resultados if r.get(campo)), default=None)

    minimos = [r["oferta_min"] for r in resultados if r.get("oferta_min") is not None]
    maximos = [r["oferta_max"] for r in resultados if r.get("oferta_max") is not None]
    de_pyme = {r["pyme_ganadora"] for r in resultados if r.get("pyme_ganadora") is not None}
    return {
        "adjudicatario": " · ".join(ganadoras) or None,
        "nif_adjudicatario": " · ".join(nifs) or None,
        "importe_adjudicacion": sum(por_lote.values()) if por_lote else None,
        "fecha_adjudicacion": primera("fecha"),
        "fecha_formalizacion": primera("formalizacion"),
        "num_ofertas": (round(sum(ofertas.values()) / len(ofertas)) if ofertas else None),
        "oferta_mas_baja": min(minimos) if un_solo_lote and minimos else None,
        "oferta_mas_alta": max(maximos) if un_solo_lote and maximos else None,
        "ofertas_pyme": max(pymes.values()) if un_solo_lote and pymes else None,
        "adjudicatario_pyme": de_pyme.pop() if len(de_pyme) == 1 else None,
    }


def _importe_adjudicado(resultado, adjudicaciones: list[dict]) -> float | None:
    """La suma de los lotes si se sabe la de todos los adjudicados; si no, BT-161, el
    total que declara el anuncio. Una suma a la que le faltan lotes parecería barata."""
    adjudicados = {a["lote"] for a in adjudicaciones if a["adjudicatario"]}
    con_importe = {a["lote"] for a in adjudicaciones
                   if a["adjudicatario"] and a["importe"] is not None}
    suma = resumir_adjudicaciones(adjudicaciones)["importe_adjudicacion"] if adjudicaciones else None
    if suma is not None and adjudicados == con_importe:
        return suma
    return _euros(resultado, "TotalAmount") or suma


def leer(datos: bytes) -> dict:
    """Los campos del anuncio, con los nombres que espera `parsear_release`.

    Solo aparecen los que el XML trae: lo que falta, falta.
    """
    raiz = ET.fromstring(datos)
    for e in raiz.iter():
        if isinstance(e.tag, str):
            e.tag = e.tag.rsplit("}", 1)[-1]

    lotes = raiz.findall("ProcurementProjectLot")
    resultado = next(raiz.iter("NoticeResult"), None)
    organizaciones = _organizaciones(raiz)
    adjudicaciones = _adjudicaciones(resultado, organizaciones)

    comprador = raiz.find("ContractingParty")
    empresa = organizaciones.get(_t(comprador, "Party/PartyIdentification/ID"))
    if empresa is None and comprador is not None:
        empresa = comprador.find("Party")
    registro = _t(empresa, "PartyLegalEntity/CompanyID")

    datos_lotes = {}
    for lote in lotes[:MAX_LOTES_DETALLE]:
        datos_lotes[_t(lote, "ID")] = _valor(lote.find("ProcurementProject"))

    motivos = {(e.text or "").strip() for c in ("Changes", "Change") for cambio in raiz.iter(c)
               for e in cambio.iter("ReasonCode")}
    salida = {
        "plazo": _plazo(raiz),
        # BT-22: el Geschäftszeichen, que es el número de expediente del comprador.
        "expediente": limpio(_t(raiz, "ProcurementProject/ID")),
        "valor_estimado": _valor_estimado(raiz, lotes, resultado),
        "importe_adjudicacion": _importe_adjudicado(resultado, adjudicaciones),
        "adjudicaciones": adjudicaciones,
        "importes_lote": {k: v for k, v in datos_lotes.items() if v is not None},
        "tipo_anuncio": _t(raiz, "NoticeTypeCode"),
        "anulado": "cancel" in motivos,
        "duracion_meses": _duracion(lotes),
        "sda": _sda(raiz),
        "nif_organo": ust_id(registro),
        "leitweg_id": leitweg_id(registro),
        "nivel_admin": nivel(_codigo(comprador, "ContractingPartyType/PartyTypeCode",
                                     "buyer-legal-type")),
        "organo_telefono": telefono(_t(empresa, "Contact/Telephone")),
        "organo_email": correo(_t(empresa, "Contact/ElectronicMail")),
        "organo_web": web(_t(empresa, "WebsiteURI")),
        "organo_perfil_url": web(_t(comprador, "BuyerProfileURI")),
        **_criterios(lotes),
        **_prorroga(lotes),
    }
    return {k: v for k, v in salida.items() if v is not None and v != [] and v != {}}
