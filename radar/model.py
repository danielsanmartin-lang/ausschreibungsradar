"""Modelo normalizado de una licitación, común a todas las fuentes.

Cada conector traduce su formato nativo (OCDS y eForms del Bekanntmachungsservice, JSON
de TED) a esta misma forma. Los campos son los que un comercial necesita para decidir en diez
segundos si merece la pena, más lo necesario para detectar cambios de estado.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, field, asdict
from datetime import date, datetime

# Estados normalizados del PROCEDIMIENTO (no del triaje humano, que vive en
# `db.ESTADOS_REVISION`). Cada fuente tiene su propia nomenclatura y se mapea a estos.
#
# Los valores son ASCII y en minúsculas a propósito: viajan como parámetro de consulta
# desde la interfaz, se comparan en SQL y se pintan crudos en la ficha y en la analítica.
# Una diéresis ahí no aporta nada y sí da problemas.
ESTADO_PREVIO = "vorinformation"        # Vorinformation / Markterkundung
ESTADO_PUBLICADA = "veroeffentlicht"    # en plazo o pendiente de resolver
ESTADO_EVALUACION = "in_wertung"        # cerrado el plazo, en valoración
ESTADO_ADJUDICADA = "zuschlag"          # hay adjudicación
ESTADO_FORMALIZADA = "vergeben"         # contrato firmado
ESTADO_RESUELTA = "aufgehoben"          # Aufhebung: se anula sin adjudicar
ESTADO_ANULADA = "zurueckgezogen"       # el anuncio se retira
ESTADO_DESCONOCIDO = "unbekannt"

ESTADOS_VIVOS = {ESTADO_PREVIO, ESTADO_PUBLICADA, ESTADO_EVALUACION}


def _texto(valor) -> str | None:
    if valor is None:
        return None
    s = re.sub(r"\s+", " ", str(valor)).strip()
    return s or None


def _fecha_iso(valor) -> str | None:
    """Normaliza a ISO-8601. Acepta date, datetime y las variantes de las fuentes."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, datetime):
        return valor.isoformat()
    if isinstance(valor, date):
        return valor.isoformat()
    s = str(valor).strip()
    if not s:
        return None
    # Con milisegundos: 2026-03-13T13:00:00.000 · TED/eForms: 2026-03-13T13:00:00+01:00
    s = s.replace("Z", "+00:00")
    for patron in (
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S%z",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
        "%Y-%m-%d",
        "%d/%m/%Y",
    ):
        try:
            return datetime.strptime(s, patron).isoformat()
        except ValueError:
            continue
    try:  # último recurso: el parser flexible de la stdlib
        return datetime.fromisoformat(s).isoformat()
    except ValueError:
        return None


def plegar_ss(texto: str | None) -> str:
    """`Maßnahmen` -> `Massnahmen`. Lo que hace comparable la ß en FTS5.

    `normalizar()` ya lo hace por su cuenta con `casefold()`, pero el índice de texto
    completo no pasa por ahí: se alimenta del texto crudo y lo tokeniza SQLite con
    `unicode61 remove_diacritics 2`, que pliega las diéresis pero no la ß, porque no es
    un diacrítico sino una letra. Se aplica a los dos lados —a lo que se indexa y a lo
    que se busca— para que sigan siendo simétricos.
    """
    if not texto:
        return ""
    return texto.replace("ß", "ss").replace("ẞ", "SS")


def normalizar(texto: str | None) -> str:
    """Minúsculas sin diéresis y con la ß plegada, para que 'Maßnahmen' == 'Massnahmen'.

    Vive aquí, y no en el motor de reglas, porque el resultado se guarda con cada
    licitación: normalizar sobre la marcha costaba 8,7 segundos por cada evaluación
    de los perfiles sobre 127.000 registros, y era el 100% del tiempo.

    `casefold()` en lugar de `lower()` no es cosmético: es lo único que pliega la ß. El
    NFD se lleva las diéresis —`ä`→`a`, `ü`→`u`— porque son marcas combinables, pero la
    ß es un carácter propio y sin descomposición, así que con `lower()` sobrevive y
    `Maßnahmen` y `Massnahmen` quedan como dos términos distintos. Las dos grafías
    circulan en pliegos reales (Suiza y Austria escriben siempre `ss`), y además un
    título en mayúsculas escribe `MASSNAHMEN`, que es la tercera. Sin esto habría que
    listar cada término con ß por duplicado, para siempre, y el día que a alguien se le
    olvidara se perderían anuncios sin que saltara nada.

    Lo que NO se hace es mapear `ü`→`ue`: rompería la simetría, porque quien escribiera
    `Prufung` en un perfil dejaría de casar con `Prüfung`. Eso es transliteración de
    teclado, no un diacrítico, y el Bekanntmachungsservice publica UTF-8 con las
    diéresis correctas.
    """
    if not texto:
        return ""
    descompuesto = unicodedata.normalize("NFD", texto.casefold())
    sin_acentos = "".join(c for c in descompuesto if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", sin_acentos)


def componer_texto_reglas(objeto: str | None, descripcion: str | None,
                          lote_desc: str | None) -> str:
    """El texto sobre el que corren las reglas (ver `Licitacion.texto_reglas`).

    Vive fuera de la clase porque `db.rellenar_texto_reglas` lo recompone desde las
    columnas de la base y tiene que salir idéntico.
    """
    return " \n".join(p for p in (objeto, descripcion, lote_desc) if p)


# Dynamische Beschaffungssysteme (DBS); por dentro, `sda`. Un DBS no es un pliego con plazo:
# es una lista abierta de proveedores admitidos a la que se puede pedir entrar mientras esté
# vigente, y la fecha que publica en el campo del plazo es el fin de esa vigencia. Sin
# distinguirlo, la bandeja enseñaba «cierra dentro de 543 días» como si fuera un concurso.
#
# La señal buena es la del eForms (`ContractingSystemTypeCode[dps-usage]`, BT-766, ver
# `sources/oeffentlichevergabe.py`), que la trae casi siempre. Para lo que llega sin eForms
# o por TED queda el título, y solo si EMPIEZA por el DBS: «Dynamisches Beschaffungssystem
# für IT-Dienstleistungen», «Einrichtung eines dynamischen Beschaffungssystems…». Los
# Einzelaufträge que salen de uno también lo nombran, pero detrás de lo que compran, y esos
# sí tienen un plazo de verdad.
_SDA_SIGLA = re.compile(r"\b(?:dbs|dps)\b")
_SDA_TEXTO = re.compile(
    r"\bdynamisch\w* (?:elektronisch\w* )?beschaffungs ?system\w*"
    r"|\bdynamic purchasing system")
# Lo único que puede ir delante: verbos de crear el sistema, artículos y el número del
# procedimiento («2026-014:», «ZV-2025/14 -»).
_SDA_DELANTE = frozenset("""
    einrichtung errichtung aufbau etablierung einfuhrung betrieb schaffung verlangerung
    neuauflage fortfuhrung bekanntmachung ausschreibung teilnahmewettbewerb zulassung
    aufnahme und zur zum fur in das die der des dem den ein eine eines einem einen einer
    neues neuen neuer offenes offenen eu weites europaweites von eu
""".split())
# Lo que delata un Einzelauftrag aunque el título empiece por el DBS: «DBS Drucksachen –
# Einzelauftrag 12», «Dynamisches Beschaffungssystem Reinigung, Abruf 3».
_SDA_BASADO = re.compile(
    r"\b(einzel(?:auftr|abruf|vergabe|ausschreib|wettbewerb)|abruf|miniwettbewerb"
    r"|konkret|innerhalb|auf (?:der )?(?:grundlage|basis))|\bkategorie \d")
# Un DBS admite solicitudes durante años; un Einzelauftrag, unas semanas. Con menos margen
# que esto entre publicación y fin de plazo, el título solo no basta.
DIAS_MINIMOS_SDA = 90
# Cuántos caracteres detrás del DBS se mira si dice «Einzelauftrag», «Kategorie 2»…
VENTANA_BASADO_SDA = 40
# Con un año o más de plazo, basta con que el título nombre el DBS en cualquier sitio:
# ningún Einzelauftrag admite ofertas durante un año.
DIAS_SDA_SEGURO = 365
_SDA_SIGLA_MAYUSCULAS = re.compile(r"\b(?:DBS|DPS)\b")


def parece_sda(objeto: str | None, procedimiento: str | None = None,
               publicacion: str | None = None, limite: str | None = None) -> bool:
    """Si el título dice que la ficha ES un dynamisches Beschaffungssystem."""
    if not objeto:
        return False
    if procedimiento and "einzelauftrag" in normalizar(procedimiento):
        return False
    margen = None
    if publicacion and limite:
        try:
            margen = (datetime.fromisoformat(limite[:10])
                      - datetime.fromisoformat(publicacion[:10])).days
        except ValueError:
            margen = None
        if margen is not None and margen < DIAS_MINIMOS_SDA:
            return False
    norm = normalizar(objeto)
    if (margen is not None and margen >= DIAS_SDA_SEGURO
            and (_SDA_TEXTO.search(norm) or _SDA_SIGLA_MAYUSCULAS.search(objeto))):
        return True
    m = _SDA_TEXTO.search(norm)
    if m is None:
        # La sigla sola no basta: «DBS» también es Datenbanksystem, y sin el margen de
        # arriba no hay nada que lo aclare.
        return False
    sigla = _SDA_SIGLA.search(norm)
    if sigla and _SDA_SIGLA_MAYUSCULAS.search(objeto) and sigla.start() < m.start():
        m = sigla
    # Lo de «Einzelauftrag» solo cerca del DBS: el propio DBS puede acabar explicando que de
    # él saldrán Einzelaufträge.
    if _SDA_BASADO.search(norm[:m.end() + VENTANA_BASADO_SDA]):
        return False
    delante = re.findall(r"[a-z0-9]+", norm[:m.start()])
    return all(p in _SDA_DELANTE or any(c.isdigit() for c in p) for p in delante)


def titulo_util_ted(titulo: str | None) -> str:
    """Quita el prefijo genérico de los títulos de TED.

    TED titula «Deutschland – <etiqueta del CPV> – <título real>», y los dos primeros
    tramos son idénticos en cientos de anuncios. Usar el título completo para
    agrupar fusionaba licitaciones que no tienen nada que ver: se midieron 247
    grupos con objetos distintos metidos en el mismo saco, lo que **ocultaba**
    licitaciones de la bandeja. Peor que un duplicado.
    """
    if not titulo:
        return ""
    tramos = [t.strip() for t in re.split(r"\s+[–—-]\s+", titulo) if t.strip()]
    if len(tramos) >= 3:
        return " ".join(tramos[2:])
    if len(tramos) == 2:
        return tramos[1]
    return titulo.strip()


def duracion_a_meses(valor, unidad: str | None) -> float | None:
    """Convierte una duración a meses. La unidad NO es opcional interpretarla.

    El eForms usa `unitCode` con `MONTH`, `DAY`, `WEEK` y `YEAR`, y el OCDS da días. Un «48»
    sin mirar la unidad son cuatro años o mes y medio, así que si la unidad no se
    reconoce se asume meses —de largo la más frecuente— y nunca días.
    """
    if valor in (None, ""):
        return None
    try:
        n = float(str(valor).strip().replace(",", "."))
    except ValueError:
        return None
    if n <= 0:
        return None
    u = (unidad or "").strip().upper()
    if u in ("DAY", "DAYS", "D", "TAG", "TAGE"):
        return round(n / 30.44, 2)
    if u in ("ANN", "YEAR", "YEARS", "Y", "A", "JAHR", "JAHRE"):
        return n * 12
    if u in ("WEE", "WEEK", "WEEKS", "W", "WOCHE", "WOCHEN"):
        return round(n / 4.35, 2)
    return n  # MON / MONTH / desconocida


def _sumar_meses(fecha_iso: str | None, meses: float | None) -> str | None:
    if not fecha_iso or not meses:
        return None
    try:
        base = datetime.fromisoformat(fecha_iso).date()
    except ValueError:
        try:
            base = date.fromisoformat(fecha_iso[:10])
        except ValueError:
            return None
    total = base.month - 1 + int(round(meses))
    anio = base.year + total // 12
    # Hay pliegos con duraciones imposibles (120.000 meses, una errata de unidades): sin
    # esto, `date()` revienta y la ficha entera se daba por ilegible y no se guardaba.
    if not 1 <= anio <= 9999:
        return None
    mes = total % 12 + 1
    dia = min(base.day, [31, 29 if anio % 4 == 0 and (anio % 100 != 0 or anio % 400 == 0)
                         else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31][mes - 1])
    return date(anio, mes, dia).isoformat()


# De dónde sale la fecha de fin que usa Vencimientos, de más a menos fiable.
# «publicada» no se guarda: es la de `fecha_fin_prevista`, y las consultas la nombran así.
ORIGEN_FIN_PUBLICADA = "publicada"    # la fuente la da, o adjudicación/inicio + duración
ORIGEN_FIN_ESTIMADA = "estimada"      # formalización o anuncio de adjudicación + duración
ORIGEN_FIN_APROXIMADA = "aproximada"  # publicación de la licitación + duración
# Lo que se deriva de otros campos o solo sirve para estimar la fecha de fin. Fuera de la
# huella: si entrara, la primera vez que se volviera a ver cada licitación pasaría a
# «actualizada» y se re-evaluarían cientos de miles de filas por un dato que no cambia
# nada de lo que se avisa.
CAMPOS_FUERA_DE_HUELLA = frozenset({
    "fecha_formalizacion", "fecha_anuncio_adjudicacion",
    "fecha_fin_estimada", "fin_origen", "fin_base",
    # Si es un sistema dinámico de adquisición: un dato nuevo que no cambia la licitación.
    "sda",
    # Datos enriquecidos del eForms (criterios, competencia, registro del ganador, contacto,
    # prórrogas, jerarquía administrativa y documentos nombrados). Fuera de la huella
    # para poder rellenarlos en lo ya guardado sin disparar reevaluaciones ni versiones.
    "peso_precio", "peso_tecnico", "peso_subjetivo",
    "num_ofertas", "oferta_mas_baja", "oferta_mas_alta",
    "ofertas_pyme", "adjudicatario_pyme",
    "nif_adjudicatario",
    "organo_telefono", "organo_email", "organo_web", "organo_perfil_url",
    "prorroga_texto", "prorroga_meses",
    "nivel_admin", "organo_padre", "leitweg_id",
    "documentos",
    # El país de un anuncio no cambia nunca, y dentro cambiaría la huella de toda la base.
    "land",
})


_RE_PRORROGA_NO = re.compile(
    r"^\s*(?:-+|nein\b|kein(?:e|er|en)?\b|nicht\s+(?:vorgesehen|zutreffend|anwendbar)|entf[aä]llt"
    r"|ohne\s+verl[aä]ngerung|n\.?\s?a\.?$|0\s*(?:monat|jahr))",
    re.IGNORECASE,
)
# Los números pequeños van escritos con letra más veces que con cifra: «um ein weiteres
# Jahr», «zweimal um jeweils zwölf Monate».
_NUMEROS_DE = {
    "ein": 1, "eine": 1, "einem": 1, "einen": 1, "eines": 1, "einer": 1, "zwei": 2, "drei": 3,
    "vier": 4, "fünf": 5, "sechs": 6, "sieben": 7, "acht": 8, "neun": 9, "zehn": 10,
    "elf": 11, "zwölf": 12, "achtzehn": 18, "vierundzwanzig": 24,
}
_NUM = r"(\d+(?:[.,]\d+)?|" + "|".join(sorted(_NUMEROS_DE, key=len, reverse=True)) + r")"
# «um 12, 12 Monate», «um ein weiteres Jahr», «zwei (2) Jahre».
_RELLENO = r"\s*(?:\(\w+\)\s*)?(?:weiter\w*\s+|volle\w*\s+|zus[aä]tzliche\w*\s+)?"
_RE_PRORROGA_ANIOS = re.compile(r"\b" + _NUM + _RELLENO + r"(?:kalender|vertrags|schul)?jahre?s?n?\b", re.IGNORECASE)
_RE_PRORROGA_MESES = re.compile(r"\b" + _NUM + _RELLENO + r"(?:kalender)?monat(?:e|en|s)?\b", re.IGNORECASE)
_RE_PRORROGA_DIAS = re.compile(r"\b" + _NUM + _RELLENO + r"(?:kalender)?tag(?:e|en|s)?\b", re.IGNORECASE)
# «zweimal», «2 mal», «2-malig», «drei Verlängerungen», «bis zu 2 Optionen».
_RE_PRORROGA_VECES = re.compile(
    r"\b" + _NUM + r"[\s-]*(?:x\b|mal(?:s|ig\w*)?\b|(?:\w+\s+){0,2}(?:option|verl[aä]ngerung)\w*)", re.IGNORECASE)
_RE_PRORROGA_CADA = re.compile(r"\b(?:jeweils|je)\b", re.IGNORECASE)
_RE_PRORROGA_TOTAL = re.compile(r"\b(?:insgesamt|gesamt)\b", re.IGNORECASE)
_RE_PRORROGA_CLAVE = re.compile(r"verl[aä]nger|option", re.IGNORECASE)
_RE_FRASES = re.compile(r"(?<=[.;!?])\s+(?=[A-ZÄÖÜ])|\n+")
# Plazos que no son la duración de la prórroga: «3 Monate vor Vertragsende», «mit einer
# Frist von 6 Monaten».
_RE_PREAVISO = re.compile(
    r"\b(?:frist\s+von\s+)?" + _NUM + _RELLENO + r"(?:jahr|monat|tag|woche)\w*\s+(?:vor\b|vorher|zuvor|zum\s+ende)"
    r"|\bfrist\s+von\s+(?:\w+\s+)?" + _NUM + _RELLENO + r"(?:jahr|monat|tag|woche)\w*", re.IGNORECASE)


def _numero_de(texto: str) -> float:
    letra = _NUMEROS_DE.get(texto.lower())
    return float(letra if letra is not None else texto.replace(",", "."))


def _duraciones(texto: str) -> list[float]:
    """Las duraciones que aparecen, en meses. Los días solo si no hay otra cosa."""
    largas = [_numero_de(x) * 12 for x in _RE_PRORROGA_ANIOS.findall(texto)]
    largas += [_numero_de(x) for x in _RE_PRORROGA_MESES.findall(texto)]
    return largas or [_numero_de(x) / 30.44 for x in _RE_PRORROGA_DIAS.findall(texto)]


def parsear_prorroga(texto: str | None, veces: int | None = None) -> tuple[str | None, float | None]:
    """Limpia el texto de la Verlängerungsoption y saca los meses máximos si aparecen.

    Descarta respuestas negativas («keine», «nein», «entfällt»). En Alemania lo normal es
    «zweimal um jeweils 12 Monate», así que además de la duración hay que contar las veces;
    `veces` es el `MaximumNumberNumeric` del eForms (BT-58), que manda sobre el texto.

    Solo se leen las frases que hablan de verlängern u Option: el campo suele traer también
    la duración base («Die Laufzeit beträgt 24 Monate zzgl. …»), y sumarla como prórroga
    daría contratos que no vencen nunca. Y ante la duda, None: es una cifra sobre la que
    alguien decide cuándo llamar.
    """
    limpio = _texto(texto)
    if not limpio or _RE_PRORROGA_NO.search(limpio):
        return None, None
    # «Laufzeit 24 Monate zzgl. zweimaliger Verlängerung um jeweils 12 Monate»: lo que va
    # antes de «zzgl.» o «zuzüglich» es la duración base.
    texto_util = re.split(r"\bzzgl\.?|\bzuz[uü]glich\b", limpio, maxsplit=1, flags=re.IGNORECASE)[-1]
    frases = [f for f in _RE_FRASES.split(texto_util) if _RE_PRORROGA_CLAVE.search(f)]
    # Un texto corto sin la palabra («2 x 12 Monate») también vale: el campo ya es ese.
    util = " ".join(frases) or (texto_util if len(texto_util) <= 60 else "")
    # Fuera los números que cuentan otra cosa: los plazos de preaviso.
    util = _RE_PREAVISO.sub(" ", util)
    # Si hay duraciones detrás de «Verlängerung», son esas: lo de delante es la duración
    # base («Basislaufzeit von zwei Jahren mit der Verlängerungsoption um 12 Monate»). Si
    # no las hay, valen las de delante («um ein weiteres Jahr zu verlängern»).
    clave = _RE_PRORROGA_CLAVE.search(util)
    duraciones = (_duraciones(util[clave.start():]) if clave else []) or _duraciones(util)
    if not duraciones:
        return limpio, None
    # Con una sola prórroga, la primera cifra es la suya; las siguientes suelen ser el total
    # del contrato («um 24 Monate, maximale Gesamtlaufzeit 48 Monate»).
    meses = duraciones[0] if veces == 1 else max(duraciones)
    if not _RE_PRORROGA_TOTAL.search(util):
        en_texto = [int(_numero_de(x)) for x in _RE_PRORROGA_VECES.findall(util)]
        en_texto = [n for n in en_texto if 1 <= n <= 10]
        repeticiones = veces if veces and 1 <= veces <= 10 else (en_texto[0] if en_texto else 1)
        # Con varias veces y sin «jeweils» no se sabe si la cifra es de cada una o del total.
        if repeticiones > 1 and (_RE_PRORROGA_CADA.search(util) or min(duraciones) <= 12):
            # Con dos cifras distintas la grande ya es el total («jeweils ein Jahr, maximal
            # 4 Jahre»); con una sola hay que multiplicarla.
            if len(set(duraciones)) == 1:
                meses = meses * repeticiones
    meses = round(meses, 2)
    # Más de quince años no es una prórroga: es un número mal leído.
    if meses < 1 or meses > 180:
        meses = None
    return limpio, meses


def fin_estimado(fin_prevista: str | None, duracion_meses: float | None,
                 formalizacion: str | None, anuncio_adjudicacion: str | None,
                 publicacion: str | None, adjudicatario: str | None
                 ) -> tuple[str | None, str | None, str | None]:
    """La fecha de fin estimada: (fecha, origen, base), o tres None si no hace falta o no
    se puede.

    Solo cuando no hay `fecha_fin_prevista` —publicada, o adjudicación/inicio más
    duración—: entonces se estima a partir de la duración y, por este orden, la
    formalización del contrato, el anuncio de adjudicación o, como último recurso y SOLO
    si ya hay adjudicatario, la publicación de la licitación. Esta última se adelanta a la
    real lo que tarde la adjudicación (meses), que en prospección es el lado bueno del
    error: se llama antes de tiempo, no tarde. La base va con su nombre delante
    («formalizacion:2025-12-31») para poder explicarlo en la tarjeta.
    """
    if fin_prevista or not duracion_meses:
        return None, None, None
    candidatas = (
        ("formalizacion", formalizacion, ORIGEN_FIN_ESTIMADA),
        ("anuncio_adjudicacion", anuncio_adjudicacion, ORIGEN_FIN_ESTIMADA),
        ("publicacion", publicacion if adjudicatario else None, ORIGEN_FIN_APROXIMADA),
    )
    for nombre, base, origen in candidatas:
        fin = _sumar_meses(base, duracion_meses)
        if fin:
            return fin, origen, f"{nombre}:{base[:10]}"
    return None, None, None


def _importe(valor) -> float | None:
    if valor is None or valor == "":
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    s = str(valor).strip().replace("€", "").replace(" ", "")
    if not s:
        return None
    # "1.234.567,89" (es) frente a "1234567.89" (fuentes en formato máquina)
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def normalizar_cpv(valor) -> list[str]:
    """Devuelve códigos CPV de 8 dígitos, sin el dígito de control tras el guion."""
    if not valor:
        return []
    bruto = valor if isinstance(valor, (list, tuple, set)) else re.split(r"[;,\s|]+", str(valor))
    salida: list[str] = []
    for item in bruto:
        if not item:
            continue
        m = re.search(r"(\d{8})", str(item))
        if m and m.group(1) not in salida:
            salida.append(m.group(1))
    return salida


@dataclass
class Licitacion:
    """Una licitación (o un lote de una licitación) ya normalizada."""

    fuente: str
    id_externo: str

    expediente: str | None = None
    organo: str | None = None
    nif_organo: str | None = None
    objeto: str | None = None
    descripcion: str | None = None
    cpv: list[str] = field(default_factory=list)

    importe_sin_iva: float | None = None
    valor_estimado: float | None = None
    procedimiento: str | None = None
    tipo_contrato: str | None = None
    estado: str = ESTADO_DESCONOCIDO
    estado_origen: str | None = None

    fecha_publicacion: str | None = None
    fecha_limite_presentacion: str | None = None
    fecha_actualizacion: str | None = None

    nuts: str | None = None
    lugar: str | None = None
    bundesland: str | None = None
    # El país de quien compra, con dos letras (ver `paises.PAISES`).
    land: str = "DE"

    url_detalle: str | None = None
    urls_pliegos: list[str] = field(default_factory=list)

    lote_num: str | None = None
    lote_desc: str | None = None

    adjudicatario: str | None = None
    importe_adjudicacion: float | None = None
    fecha_adjudicacion: str | None = None

    # Para saber cuándo vence el contrato del incumbente y llegar antes de que se
    # renueve. `fecha_fin_prevista` queda a None si no hay forma de saberlo: más vale
    # no tener el dato que tener uno inventado sobre el que llamar a un cliente.
    duracion_meses: float | None = None
    fecha_inicio_ejecucion: str | None = None
    fecha_fin_prevista: str | None = None

    # Identificador del PROCEDIMIENTO, que no cambia entre los anuncios que genera: la
    # licitación, sus correcciones y la adjudicación llevan el mismo. El
    # Bekanntmachungsservice lo publica como `ocid` y es un identificador de verdad, así
    # que agrupar sale exacto en vez de por heurística sobre el expediente y el título.
    id_procedimiento: str | None = None
    clave_grupo: str | None = None

    # Cuando la fuente no da con qué calcular `fecha_fin_prevista`, estas dos fechas
    # permiten estimarla: la de formalización del contrato y la de
    # publicación del anuncio de adjudicación.
    fecha_formalizacion: str | None = None
    fecha_anuncio_adjudicacion: str | None = None
    # La fecha estimada, solo cuando no hay `fecha_fin_prevista`, que no cambia de
    # significado: va aparte para que una fecha estimada nunca pase por publicada.
    # `fin_origen` es ORIGEN_FIN_ESTIMADA o _APROXIMADA y `fin_base`, la fecha de la que
    # parte la estimación con su nombre delante. Ver `fin_estimado`.
    fecha_fin_estimada: str | None = None
    fin_origen: str | None = None
    fin_base: str | None = None
    # Si es un sistema dinámico de adquisición, cuando la fuente lo dice: True (lo es),
    # False (no lo es: p. ej. un contrato basado en uno) o None (no lo dice; entonces
    # decide el título, ver `parece_sda`).
    sda: bool | None = None

    # Criterios de adjudicación (pesos porcentuales 0..100).
    peso_precio: float | None = None
    peso_tecnico: float | None = None
    peso_subjetivo: float | None = None

    # Competencia real en la adjudicación (eForms LotResult).
    num_ofertas: int | None = None
    oferta_mas_baja: float | None = None
    oferta_mas_alta: float | None = None
    ofertas_pyme: int | None = None
    adjudicatario_pyme: bool | None = None

    # USt-IdNr. o número de registro del adjudicatario (o varios unidos con ' · ').
    nif_adjudicatario: str | None = None

    # Contacto directo del órgano contratante.
    organo_telefono: str | None = None
    organo_email: str | None = None
    organo_web: str | None = None
    organo_perfil_url: str | None = None

    # Prórrogas previstas en el contrato.
    prorroga_texto: str | None = None
    prorroga_meses: float | None = None

    # Jerarquía administrativa y nivel de poder adjudicador.
    nivel_admin: str | None = None
    organo_padre: str | None = None
    leitweg_id: str | None = None

    # Documentos nombrados y tipados: [{"tipo": "Vergabeunterlagen"|..., "nombre": ..., "url": ...}].
    documentos: list[dict] = field(default_factory=list)

    raw: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.expediente = _texto(self.expediente)
        self.organo = _texto(self.organo)
        self.nif_organo = _texto(self.nif_organo)
        self.objeto = _texto(self.objeto)
        self.descripcion = _texto(self.descripcion)
        self.procedimiento = _texto(self.procedimiento)
        self.tipo_contrato = _texto(self.tipo_contrato)
        self.lugar = _texto(self.lugar)
        self.lote_desc = _texto(self.lote_desc)
        self.adjudicatario = _texto(self.adjudicatario)
        self.cpv = normalizar_cpv(self.cpv)
        self.importe_sin_iva = _importe(self.importe_sin_iva)
        self.valor_estimado = _importe(self.valor_estimado)
        self.importe_adjudicacion = _importe(self.importe_adjudicacion)
        self.fecha_publicacion = _fecha_iso(self.fecha_publicacion)
        self.fecha_limite_presentacion = _fecha_iso(self.fecha_limite_presentacion)
        self.fecha_actualizacion = _fecha_iso(self.fecha_actualizacion)
        self.fecha_adjudicacion = _fecha_iso(self.fecha_adjudicacion)
        self.fecha_inicio_ejecucion = _fecha_iso(self.fecha_inicio_ejecucion)
        self.fecha_fin_prevista = _fecha_iso(self.fecha_fin_prevista)
        self.urls_pliegos = [u for u in dict.fromkeys(self.urls_pliegos or []) if u]
        self.nif_adjudicatario = _texto(self.nif_adjudicatario)
        self.organo_telefono = _texto(self.organo_telefono)
        self.organo_email = _texto(self.organo_email)
        self.organo_web = _texto(self.organo_web)
        self.organo_perfil_url = _texto(self.organo_perfil_url)
        self.nivel_admin = _texto(self.nivel_admin)
        self.organo_padre = _texto(self.organo_padre)
        self.leitweg_id = _texto(self.leitweg_id)
        self.oferta_mas_baja = _importe(self.oferta_mas_baja)
        self.oferta_mas_alta = _importe(self.oferta_mas_alta)
        if self.prorroga_texto:
            limpio, meses_p = parsear_prorroga(self.prorroga_texto)
            self.prorroga_texto = limpio
            if self.prorroga_meses is None:
                self.prorroga_meses = meses_p
        if self.documentos:
            vistos_u = set()
            limpios = []
            for doc in self.documentos:
                if isinstance(doc, dict) and doc.get("url") and doc["url"] not in vistos_u:
                    vistos_u.add(doc["url"])
                    limpios.append({
                        "tipo": _texto(doc.get("tipo")) or "Dokument",
                        "nombre": _texto(doc.get("nombre")) or _texto(doc.get("tipo")) or "Dokument",
                        "url": doc["url"],
                    })
            self.documentos = limpios

        # Si la fuente no publica fecha de fin, se deduce del inicio (o, en su
        # defecto, de la adjudicación) más la duración.
        if not self.fecha_fin_prevista and self.duracion_meses:
            arranque = self.fecha_inicio_ejecucion or self.fecha_adjudicacion
            self.fecha_fin_prevista = _sumar_meses(arranque, self.duracion_meses)

        self.fecha_formalizacion = _fecha_iso(self.fecha_formalizacion)
        self.fecha_anuncio_adjudicacion = _fecha_iso(self.fecha_anuncio_adjudicacion)
        self.fecha_fin_estimada, self.fin_origen, self.fin_base = fin_estimado(
            self.fecha_fin_prevista, self.duracion_meses, self.fecha_formalizacion,
            self.fecha_anuncio_adjudicacion, self.fecha_publicacion, self.adjudicatario)

        if not self.clave_grupo:
            self.clave_grupo = self._clave_grupo()

    def _clave_grupo(self) -> str:
        """Agrupa los anuncios de un mismo expediente a lo largo de su vida.

        Una licitación genera varios anuncios (licitación, corrección, adjudicación
        por lotes) y cada uno es un registro distinto.

        Cuando la fuente publica un identificador de procedimiento se usa ese y se acabó
        la heurística: es el caso del Bekanntmachungsservice, que da el `ocid`. Si no lo
        hay se cae al expediente, y en TED al título, porque su «expediente» es el número
        de publicación y es único por anuncio.
        """
        organo = re.sub(r"[^a-z0-9]+", "", (self.organo or "").lower())[:40]
        if self.id_procedimiento:
            ancla = re.sub(r"[^a-z0-9]+", "", self.id_procedimiento.lower())[:64]
        elif self.fuente.startswith("ted"):
            ancla = re.sub(r"[^a-z0-9]+", "", titulo_util_ted(self.objeto).lower())[:80]
        else:
            ancla = re.sub(r"[^a-z0-9]+", "", (self.expediente or self.objeto or "").lower())[:40]
        if not ancla:
            return f"{self.fuente}:{self.id_externo}"
        return f"{organo}|{ancla}"

    @property
    def clave(self) -> str:
        return f"{self.fuente}:{self.id_externo}"

    @property
    def texto_busqueda(self) -> str:
        """Lo que se indexa en FTS5, para la caja de búsqueda libre de la bandeja.

        Lleva el expediente y el nombre del órgano a propósito: buscar «Stadt Köln» o un número de expediente es exactamente lo que se espera de una
        caja de búsqueda. Lo que NO puede llevarlos es el texto sobre el que corren las
        reglas; para eso está `texto_reglas`.
        """
        partes = [self.objeto, self.descripcion, self.lote_desc, self.expediente, self.organo]
        return " \n".join(p for p in partes if p)

    @property
    def texto_reglas(self) -> str:
        """Sobre lo que corre el motor de reglas: el CONTRATO, no quién lo saca.

        El nombre de la Vergabestelle se queda fuera a propósito. El BSI es el «Bundesamt
        für SICHERHEIT in der Informationstechnik» y hay Akademien, Schulungszentren y
        Institute für Weiterbildung que sacan sillas y limpieza: con el nombre dentro,
        regalaba el término débil, el contexto requerido, o los dos. En la versión española,
        una de cada cuatro coincidencias entraba solo por eso.

        El Geschäftszeichen también se queda fuera: es un código, y lo que casara dentro de
        él sería casualidad, no señal.
        """
        return componer_texto_reglas(self.objeto, self.descripcion, self.lote_desc)

    @property
    def importe_referencia(self) -> float | None:
        """El importe más representativo disponible, para filtrar por tamaño."""
        for valor in (self.valor_estimado, self.importe_sin_iva, self.importe_adjudicacion):
            if valor:
                return valor
        return None

    def huella(self) -> str:
        """Hash del contenido relevante: si cambia, es una versión nueva.

        Deliberadamente NO incluye `fecha_actualizacion` ni `raw`. Un anuncio se republica
        como versión nueva cada vez que se toca cualquier cosa, y sin esto el equipo
        recibiría la misma alerta ocho veces por la misma licitación.
        """
        relevante = {
            k: v
            for k, v in asdict(self).items()
            if k not in {"raw", "fecha_actualizacion"} | CAMPOS_FUERA_DE_HUELLA
        }
        serializado = json.dumps(relevante, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha256(serializado.encode("utf-8")).hexdigest()

    @property
    def documentos_json(self) -> str | None:
        return json.dumps(self.documentos, ensure_ascii=False) if self.documentos else None

    @property
    def adjudicatario_pyme_int(self) -> int | None:
        return None if self.adjudicatario_pyme is None else int(bool(self.adjudicatario_pyme))

    def a_fila(self) -> dict:
        d = asdict(self)
        d["cpv"] = " ".join(self.cpv)
        d["urls_pliegos"] = json.dumps(self.urls_pliegos, ensure_ascii=False)
        d["documentos"] = self.documentos_json
        d["adjudicatario_pyme"] = self.adjudicatario_pyme_int
        d["raw"] = json.dumps(self.raw, ensure_ascii=False, default=str)
        d["huella"] = self.huella()
        d["texto_busqueda"] = self.texto_busqueda
        # Los dos ya normalizados: `texto_norm` lo usa la búsqueda libre y
        # `texto_reglas_norm` el motor de reglas. Normalizar en la ingesta y no en cada
        # evaluación es lo que permite pasarle `ya_normalizado=True` a `evaluar()`.
        d["texto_norm"] = normalizar(self.texto_busqueda)
        d["texto_reglas_norm"] = normalizar(self.texto_reglas)
        d["importe_referencia"] = self.importe_referencia
        d["sda"] = self.es_sda
        return d

    @property
    def es_sda(self) -> int | None:
        """1 si es un SDA, 0 si la fuente dice que no, None si no se sabe (ver `parece_sda`).

        None y no 0 cuando ni la fuente ni el título lo dicen: así `db.propagar_sda` puede
        extenderle la marca de otro anuncio del mismo expediente sin pisar un «no» de la
        fuente.
        """
        if self.sda is not None:
            return int(self.sda)
        return 1 if parece_sda(self.objeto, self.procedimiento, self.fecha_publicacion,
                               self.fecha_limite_presentacion) else None
