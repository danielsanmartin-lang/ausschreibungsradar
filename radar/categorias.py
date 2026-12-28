"""Temáticas del mercado: en qué cae cada licitación, case o no con los perfiles.

Los perfiles contestan «¿esto es para mí?» y por eso son estrechos a propósito: de medio
millón de fichas casan unos cientos. Pero el radar descarga TODO lo que se publica, y
el resto del mercado IT —la ciberseguridad en sentido amplio, el cloud, la IA, las
redes— estaba dentro de la base sin que hubiera por dónde verlo. Esto lo ordena en
temáticas para la pestaña «Weitere Ausschreibungen» y para poder mirar la Analítica y los
Adjudicatarios de cada una.

Las temáticas son del programa y no de cada usuario, a diferencia de los perfiles: no
hay negocio de nadie en saber que 48730000 es software de seguridad. Por eso viven
aquí, versionadas, y no en `suchprofile.json`.

Las reglas son más simples que las de los perfiles, y es deliberado. Una ficha entra
en una temática si lleva un CPV del grupo O si nombra un término propio de ella, y
`excluir` manda sobre las dos cosas. No hay términos débiles ni contexto: aquí no se
decide si algo merece la atención de un comercial, solo en qué estante se coloca, y
equivocarse de estante cuesta mucho menos que perderse un contrato.

Es multietiqueta —un centro de datos con licencias de virtualización es hardware, licencias y
cloud a la vez— y lo que no cae en ninguna va a `resto`, que se guarda explícitamente
para que filtrar por él sea una búsqueda por índice como cualquier otra.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field

from . import progreso
from .db import escribir_preferencia, leer_preferencia
from .matching import _casan, _preparar_terminos, prefijo_cpv
from .model import normalizar

# Se sube cada vez que cambian las reglas de abajo. Al detectar un valor distinto al
# guardado, `asegurar_al_dia` reclasifica la base entera: las fichas ya clasificadas no
# se enteran solas de que un término nuevo ahora las abarca.
VERSION_CATEGORIAS = "de-1"
CLAVE_VERSION = "version_categorias"

RESTO = "resto"
# La unión de todas las temáticas IT. No se guarda: se calcula al consultar.
TODA_LA_IT = "it"

LOTE = 5_000


@dataclass
class Categoria:
    clave: str
    nombre: str
    cpv_prefijos: tuple[str, ...] = ()
    # Códigos que solo cuentan enteros. 72000000 es la división completa de servicios
    # TI —«consultoría, desarrollo de software, Internet y apoyo»— y como prefijo
    # («72») se tragaría todas las demás temáticas.
    cpv_exactos: tuple[str, ...] = ()
    terminos: tuple[str, ...] = ()
    excluir: tuple[str, ...] = ()
    _prefijos: tuple[str, ...] = field(default=(), init=False, repr=False)
    _terminos: list = field(default_factory=list, init=False, repr=False)
    _excluir: list = field(default_factory=list, init=False, repr=False)

    def preparar(self) -> "Categoria":
        self._prefijos = tuple(prefijo_cpv(p) for p in self.cpv_prefijos)
        self._terminos = _preparar_terminos(list(self.terminos))
        self._excluir = _preparar_terminos(list(self.excluir))
        return self

    def casa(self, texto: str, cpvs: list[str]) -> bool:
        if self._excluir and next(_casan(self._excluir, texto), None):
            return False
        if self._prefijos and any(c.startswith(self._prefijos) for c in cpvs):
            return True
        if self.cpv_exactos and any(c in self.cpv_exactos for c in cpvs):
            return True
        return bool(self._terminos) and next(_casan(self._terminos, texto), None) is not None


# Los términos siguen las reglas de los perfiles (ver `matching.patron`): son RAÍCES,
# ancladas solo a principio de palabra, y un espacio final exige además fin de palabra
# —«ki » no debe casar dentro de «kita»—. Van normalizados, sin diéresis y con «ss».
#
# El principio de palabra es lo que obliga a repetir en alemán: «software» casa en
# «Softwarepflege» pero no en «Fachsoftware», que va aparte. A cambio, el guion es límite
# de palabra, así que «sicherheit» no hace falta partirla en «IT-Sicherheit».
#
# Se buscan sobre `texto_reglas_norm`, que NO lleva el nombre del órgano: sin eso, todo
# lo que contrata el Bundesamt für Sicherheit in der Informationstechnik sería
# ciberseguridad, aunque fuera la limpieza de su sede.
CATEGORIAS: list[Categoria] = [
    Categoria(
        "ciberseguridad", "Cybersicherheit",
        # Software de seguridad (4873: de ficheros, de datos…), antivirus (4876) y
        # desarrollo de software de seguridad (72212730).
        cpv_prefijos=("4873", "4876", "72212730"),
        terminos=(
            "cyber", "it-sicherheit", "it sicherheit", "it-security", "it security",
            "informationssicherheit", "datensicherheit", "netzwerksicherheit",
            "e-mail-sicherheit", "e-mail-security", "email-sicherheit", "endpoint security",
            "endpoint-security", "endpoint protection", "endpoint-protection",
            "endpoint detection", "sicherheitsuberprufung der it", "it-grundschutz",
            "bsi-grundschutz", "grundschutz-", "isms ", "iso 27001", "iso/iec 27001",
            "nis2", "nis-2", "kritis", "security operations cent", "security operation cent",
            "soc as a service", "soc-dienst", "siem ", "siem-", "penetrationstest",
            "penetration test", "penetration-test", "pentest", "red teaming", "firewall",
            "antivirus", "virenschutz", "malware", "schadsoftware", "ransomware", "phishing",
            "security awareness", "security-awareness", "ddos", "edr ", "xdr ", "mdr ",
            "schwachstellenscan", "schwachstellenmanagement", "schwachstellen-management",
            "schwachstellenanalyse", "incident response", "incident-response",
            "multi-faktor", "multifaktor", "mehrfaktor-auth", "zwei-faktor", "2-faktor",
            "identity and access", "identity & access", "identity-management",
            "identitatsmanagement", "identitats- und", "privileged access",
            "informationssicherheitsbeauftragt", "zero trust", "zero-trust",
        ),
        excluir=("cybermobbing", "cyber-mobbing", "cybergrooming", "cyber-grooming"),
    ),
    Categoria(
        "cloud", "Cloud und Hosting",
        # Alojamiento web (72415), proveedores de aplicaciones —SaaS— (72416) y
        # almacenamiento de datos (72317).
        cpv_prefijos=("72415", "72416", "72317"),
        terminos=(
            "cloud", "hybrid-cloud", "multi-cloud", "multicloud", "saas ", "saas-", "iaas ",
            "iaas-", "paas ", "paas-", "software as a service", "software-as-a-service",
            "infrastructure as a service", "infrastructure-as-a-service",
            "platform as a service", "platform-as-a-service", "hosting", "webhosting",
            "serverhosting", "azure", "amazon web services", "aws ", "aws-", "openstack",
            "google workspace", "microsoft 365", "microsoft-365", "m365", "office 365",
            "office-365", "kubernetes",
        ),
    ),
    Categoria(
        "ia", "KI und Daten",
        # No hay un CPV de inteligencia artificial: solo se puede reconocer por el texto.
        terminos=(
            "kunstliche intelligenz", "kunstlicher intelligenz", "kunstlichen intelligenz",
            "ki-gestutzt", "ki gestutzt", "ki-basiert", "ki basiert", "ki-losung",
            "ki-system", "ki-plattform", "ki-anwendung", "ki-assisten", "ki-modell",
            "ki-werkzeug", "ki-tool", "ki-agent", "generative ki", "generativer ki",
            "maschinelles lernen", "maschinellem lernen", "machine learning",
            "machine-learning", "deep learning", "deep-learning", "neuronale netz",
            "large language model", "sprachmodell", "chatbot", "voicebot",
            "virtueller assistent", "spracherkennung", "bilderkennung", "big data", "big-data",
            "business intelligence", "business-intelligence", "bi-system", "bi-plattform",
            "data warehouse", "data-warehouse", "datawarehouse", "data lake", "data-lake",
            "data science", "data-science", "data analytics", "data-analytics",
            "datenanalyse", "datenplattform", "dateninfrastruktur", "data governance",
            "data-governance", "robotic process automation", "rpa ", "rpa-",
        ),
    ),
    Categoria(
        "software", "Softwareentwicklung und Fachverfahren",
        # 7221 programación de software empaquetado, 7223 desarrollo a medida, 7224
        # análisis y programación de sistemas, 7226 servicios relacionados con el
        # software y 72413 diseño de sitios web.
        cpv_prefijos=("7221", "7223", "7224", "7226", "72413"),
        terminos=(
            "software", "individualsoftware", "standardsoftware", "fachsoftware",
            "verwaltungssoftware", "branchensoftware", "planungssoftware",
            "fachverfahren", "it-fachverfahren", "fachanwendung", "webanwendung",
            "web-anwendung", "webapplikation", "web-applikation", "webbasierte",
            "app-entwicklung", "anwendungsentwicklung", "mobile app", "smartphone-app",
            "webportal", "web-portal", "onlineportal", "online-portal", "internetauftritt",
            "internetprasenz", "website", "webseite", "webdesign", "content-management",
            "content management", "typo3", "erp-", "erp ", "crm-", "crm ", "sap s/4", "sap-",
            "s/4hana", "dokumentenmanagement", "dokumenten-management", "dms ", "dms-",
            "e-akte", "eakte", "elektronische akte", "elektronischen akte",
            "campus-management", "campusmanagement", "krankenhausinformationssystem",
            "krankenhaus-informationssystem", "geoinformationssystem", "geo-informationssystem",
            "onlinezugangsgesetz", "ozg-", "lernplattform", "lernmanagement",
            "lern-management", "ticketsystem", "ticket-system", "datenbanksystem",
        ),
    ),
    Categoria(
        "licencias", "Softwarelizenzen",
        # La división 48 entera: paquetes de software y sistemas de información.
        cpv_prefijos=("48",),
        terminos=(
            "softwarelizenz", "software-lizenz", "lizenzen fur software", "lizenzen der software",
            "lizenzen fur die software", "lizenzverlangerung", "lizenzmanagement",
            "lizenz-management", "volumenlizenz", "microsoft-lizenz", "microsoft lizenz",
            "oracle-lizenz", "oracle lizenz", "vmware-lizenz", "vmware lizenz",
            "adobe-lizenz", "adobe lizenz", "sap-lizenz", "sap lizenz", "esri-lizenz",
            "citrix-lizenz", "enterprise agreement", "lizenzen und wartung",
            "lizenzen und support", "softwaresubskription", "software-subskription",
            "subscription-lizenz",
        ),
    ),
    Categoria(
        "hardware", "Hardware und Rechenzentrum",
        # Equipos informáticos (302), servidores (4882 —el CPV los mete en la división
        # del software—) y mantenimiento y reparación de equipos (5031, 5032).
        cpv_prefijos=("302", "4882", "5031", "5032"),
        terminos=(
            "it-hardware", "hardware", "serverhardware", "server-hardware", "server ",
            "servern ", "serversystem", "server-system", "serverinfrastruktur",
            "server-infrastruktur", "storage", "speichersystem", "datenspeicher",
            "rechenzentrum", "rechenzentren", "rechenzentrums", "virtualisierung",
            "servervirtualisierung", "hyperconverged", "hyperkonvergent", "hyper-converged",
            "arbeitsplatzrechner", "it-arbeitsplatz", "arbeitsplatz-pc", "computer ",
            "notebook", "laptop", "convertible", "tablets", "ipad", "mobile endgerat",
            "mobilen endgerat", "thin client", "thin-client", "thinclient", "docking",
            "monitore", "interaktive display", "interaktiven display", "interaktive tafel",
            "interaktiven tafel", "digitale tafel", "digitalen tafel", "multifunktionsgerat",
            "druckerinfrastruktur", "drucker ", "druck- und kopier", "backup",
            "datensicherung", "hochleistungsrechner", "hpc-", "gpu-",
        ),
    ),
    Categoria(
        "redes", "Netzwerk und Telekommunikation",
        # Aparatos de transmisión (322), redes (324), equipos de telecomunicaciones y
        # de telefonía (3252, 3255), servicios de telecomunicaciones (642), servicios
        # de red informática (727), su mantenimiento (5033) y el cableado (45314).
        cpv_prefijos=("322", "324", "3252", "3255", "642", "727", "5033", "45314"),
        terminos=(
            # «Netzwerk» a secas no: también lo son las redes de guarderías y de clústeres.
            # Ni «Telekommunikationsanlagen», que es una partida de cualquier obra.
            "netzwerktechnik", "netzwerkkomponente", "netzwerkinfrastruktur",
            "netzwerk-infrastruktur", "netzwerkverkabelung", "netzwerkhardware",
            "netzwerkswitch", "it-netzwerk", "datennetz", "datenverkabelung", "wlan", "w-lan",
            "wifi", "wi-fi", "lan-", "sd-wan", "wan-", "router ", "access point",
            "access-point", "telekommunikationsdienst", "telekommunikationsleistung",
            "telekommunikationsdienstleistung", "telekommunikationssystem", "telefonanlage",
            "telefonie", "tk-anlage", "tk-system", "voip", "ip-telefonie", "mobilfunk",
            "mobilfunkvertrag", "internetanschluss", "internetanbindung", "internetzugang",
            "breitband", "glasfaser", "richtfunk", "digitalfunk", "5g-", "5g ",
            "unified communication", "videokonferenz",
        ),
    ),
    Categoria(
        "consultoria", "IT-Beratung und Support",
        # Consultoría de hardware (721), de sistemas (7222), servicios de sistemas y
        # apoyo (7225), servicios de datos (723), servicios informáticos (725), apoyo
        # informático (726), auditoría y pruebas (728) y copia y catalogación (729).
        cpv_prefijos=("721", "7222", "7225", "723", "725", "726", "728", "729"),
        cpv_exactos=("72000000",),
        terminos=(
            "it-dienstleist", "it dienstleist", "it-beratung", "it-consulting", "it-support",
            "it-service", "it-betrieb", "it-betreuung", "it-outsourcing", "it-infrastruktur",
            "it-projekt", "it-architekt", "it-strategie", "it-unterstutzung", "it-leistung",
            "it-personal", "it-system", "edv-dienstleist", "edv-betreuung", "edv-support",
            "edv-technik", "edv-anlage", "service desk", "service-desk", "servicedesk",
            "help desk", "help-desk", "helpdesk", "user help", "first-level-support",
            "first level support", "second-level-support", "second level support",
            "1st level", "1st-level", "2nd level", "2nd-level", "systemadministration",
            "system-administration", "managed service", "managed-service",
            "digitalisierungsberatung", "vor-ort-support", "anwendersupport",
        ),
    ),
]

for _c in CATEGORIAS:
    _c.preparar()

POR_CLAVE = {c.clave: c for c in CATEGORIAS}

# Las que se pueden pedir en la Analítica y en Adjudicatarios: las IT y su unión. El
# resto son nueve de cada diez fichas —obras, limpieza, suministros— y analizarlas cuesta
# decenas de segundos para no decir nada del mercado que interesa aquí.
AMBITOS_ANALITICA = (TODA_LA_IT, *POR_CLAVE)

NOMBRES = {**{c.clave: c.nombre for c in CATEGORIAS}, RESTO: "Übrige Ausschreibungen",
           TODA_LA_IT: "Gesamte IT"}

# Criba: una sola alternancia con los literales DESNUDOS de todas las temáticas, como
# la de los perfiles (ver `Perfil.preparar`). Nueve de cada diez fichas no son IT, y
# así esas se despachan con una búsqueda en C en lugar de ocho.
_CRIBA = re.compile("|".join(sorted(
    {re.escape(normalizar(t).strip()) for c in CATEGORIAS for t in c.terminos},
    key=len, reverse=True,
)))
_TODOS_LOS_PREFIJOS = tuple(p for c in CATEGORIAS for p in c._prefijos)
_TODOS_LOS_EXACTOS = frozenset(e for c in CATEGORIAS for e in c.cpv_exactos)


def clasificar_ficha(texto: str, cpvs: list[str]) -> list[str]:
    """Las temáticas de una ficha. `texto` ya normalizado (`texto_reglas_norm`)."""
    if not (_CRIBA.search(texto)
            or any(c.startswith(_TODOS_LOS_PREFIJOS) for c in cpvs)
            or any(c in _TODOS_LOS_EXACTOS for c in cpvs)):
        return [RESTO]
    claves = [c.clave for c in CATEGORIAS if c.casa(texto, cpvs)]
    return claves or [RESTO]


def borrar(con: sqlite3.Connection, ids: list[int]) -> None:
    """Retira la clasificación de unas fichas antes de volver a escribirla."""
    if ids:
        con.executemany("DELETE FROM categorias WHERE licitacion_id = ?",
                        [(i,) for i in ids])


def escribir(con: sqlite3.Connection, filas: list[tuple[int, str]]) -> None:
    if filas:
        con.executemany(
            "INSERT OR IGNORE INTO categorias (licitacion_id, categoria) VALUES (?, ?)",
            filas,
        )


def clasificar_todo(con: sqlite3.Connection) -> dict:
    """Reclasifica la base entera y deja constancia de con qué reglas se hizo.

    No toca `licitaciones`: lo nuevo y lo modificado se clasifica dentro de la pasada
    incremental de los perfiles (`matching.reevaluar`), que ya sabe qué fichas han
    cambiado. Así no hace falta una segunda huella por fila, que en la primera pasada
    habría reescrito los 3,9 GB de la tabla solo para apuntarla.
    """
    progreso.fuente(progreso.FUENTE_TEMAS)
    progreso.fase("Themen werden angewendet")
    # Lote a lote y confirmando cada uno, no `DELETE FROM categorias` y un solo commit al
    # final: eso retenía la escritura el minuto entero y cualquier triaje que se guardara
    # mientras tanto acababa en «database is locked». Ver `matching.reevaluar`.
    vistas = 0
    a_clasificar = con.execute("SELECT COUNT(*) FROM licitaciones").fetchone()[0]
    ultimo = -1
    while True:
        # Página a página, sin dejar ningún cursor abierto mientras se confirma: ver
        # `matching._paginas`, que explica por qué eso acaba en «database is locked».
        filas = con.execute(
            "SELECT id, COALESCE(texto_reglas_norm, '') AS texto, cpv FROM licitaciones"
            " WHERE id > ? ORDER BY id LIMIT ?", (ultimo, LOTE)).fetchall()
        if not filas:
            break
        ultimo = filas[-1]["id"]
        progreso.avance(vistas, a_clasificar)
        lote: list[tuple[int, str]] = []
        for fila in filas:
            vistas += 1
            progreso.fichas(vistas)
            lote.extend((fila["id"], c)
                        for c in clasificar_ficha(fila["texto"], (fila["cpv"] or "").split()))
        borrar(con, [f["id"] for f in filas])
        escribir(con, lote)
        con.commit()
    escribir_preferencia(con, CLAVE_VERSION, VERSION_CATEGORIAS)
    con.commit()
    return {"clasificadas": vistas, "por_categoria": recuento(con)}


def al_dia(con: sqlite3.Connection) -> bool:
    """¿Está la base clasificada con las reglas de esta versión?

    Una base vacía está al día: no hay nada que clasificar, y la primera ficha que
    entre lo hará por la pasada incremental.
    """
    if leer_preferencia(con, CLAVE_VERSION) == VERSION_CATEGORIAS:
        return True
    return con.execute("SELECT 1 FROM licitaciones LIMIT 1").fetchone() is None


def asegurar_al_dia(con: sqlite3.Connection) -> dict | None:
    """Reclasifica todo si las reglas han cambiado desde la última vez. Si no, nada."""
    if al_dia(con):
        if leer_preferencia(con, CLAVE_VERSION) != VERSION_CATEGORIAS:
            escribir_preferencia(con, CLAVE_VERSION, VERSION_CATEGORIAS)
            con.commit()
        return None
    return clasificar_todo(con)


def recuento(con: sqlite3.Connection) -> dict[str, int]:
    return {
        f[0]: f[1]
        for f in con.execute(
            "SELECT categoria, COUNT(*) FROM categorias GROUP BY categoria")
    }
