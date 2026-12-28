"""Orquestación de la ingesta: construir fuentes, recorrerlas y guardar.

Cada fuente se ingiere de forma aislada. Si una falla, se registra el error en
`ingest_log` y se sigue con las demás: perder TED una mañana no debe impedir ver lo
que ha publicado el Bekanntmachungsservice.
"""

from __future__ import annotations

import logging
import queue
import sqlite3
import threading
import zipfile

from . import db, net, progreso, vigilante
from .consultas import nombre_fuente
from .matching import Perfil, terminos_para_consultas
from .sources.oeffentlichevergabe import FuenteOeffentlicheVergabe
from .paises import FUENTE_TENDERNED, FUENTE_USP, FUENTE_VECINOS, FUENTES_VECINOS
from .sources.ted import FuenteTED, FuenteVecinos
from .sources.tenderned import FuenteTenderNed
from .sources.usp import FuenteUSP

log = logging.getLogger(__name__)

# Nombre corto en la CLI -> constructor. Cada entrada recibe los CPV y términos de los
# perfiles (solo los usan las fuentes que filtran en servidor) y un dict de opciones que
# las etapas de la carga inicial rellenan.
CONSTRUCTORES = {
    "oeffentlichevergabe": lambda cpv, terminos, opciones: FuenteOeffentlicheVergabe(
        con_eforms=opciones.get("con_eforms", True),
        meses_atras=opciones.get("meses_atras"),
        dias_ventana=opciones.get("dias_ventana", 30),
    ),
    "ted": lambda cpv, terminos, opciones: FuenteTED(
        cpv, terminos, pais="DEU", dias_ventana=opciones.get("dias_ventana", 30)),
    FUENTE_VECINOS: lambda cpv, terminos, opciones: FuenteVecinos(
        cpv, terminos, meses_atras=opciones.get("meses_atras")),
    FUENTE_TENDERNED: lambda cpv, terminos, opciones: FuenteTenderNed(
        terminos, meses_atras=opciones.get("meses_atras")),
    FUENTE_USP: lambda cpv, terminos, opciones: FuenteUSP(
        terminos, meses_atras=opciones.get("meses_atras")),
}

FUENTES_DISPONIBLES = tuple(CONSTRUCTORES)

# Lo que se ingiere cuando no se pide nada. TED queda FUERA a propósito: desde el
# 25/10/2023 todo lo que supera el umbral europeo pasa por el Bekanntmachungsservice
# (VgV §10a Abs. 5), así que para Alemania TED no aporta registros nuevos y sí obliga a
# reconciliar dos fuentes que se solapan casi del todo. Se mantiene disponible como red
# de seguridad y para comprobar cobertura (`radar.py ingest --fuente ted`).
#
# Lo de Austria, Suiza y los Países Bajos también sale de TED, pero es otra fuente
# (`FuenteVecinos`) y sí entra. TenderNed y el portal austriaco añaden lo que no llega a TED;
# lo que está en los dos se junta después (`db.unir_nacionales_con_ted`).
FUENTES_POR_DEFECTO = ("oeffentlichevergabe", *FUENTES_VECINOS)

# El mismo nombre, dicho para quien no ha visto nunca esta base. El técnico sigue siendo
# el de `fuente.nombre`, que es el que hay que poder buscar en el log; este es el que se
# lee en la pantalla mientras la carga inicial trabaja.
TITULOS_FUENTE = {
    "oeffentlichevergabe": "der Bekanntmachungsservice des Bundes",
    "ted": "das Amtsblatt der Europäischen Union",
    FUENTE_VECINOS: "das EU-Amtsblatt für Österreich, die Schweiz und die Niederlande",
    FUENTE_TENDERNED: "TenderNed, das Vergabeportal der Niederlande",
    FUENTE_USP: "das Unternehmensserviceportal Österreichs",
}

# Meses de histórico que trae la carga inicial. Es la ventana con la que el conector
# recorta los años naturales que se le piden. Quien quiera más tiene `ingest --backfill`.
MESES_HISTORICO = 24

# Etapas de la carga inicial, de la más barata a la más cara. El orden no es estético: la
# primera deja la herramienta usable en minutos, y la que cuesta un rato largo se queda
# corriendo por detrás mientras ya se puede trabajar.
#
# Las DOS piden eForms, aunque sea la mayor parte de la descarga. El export OCDS no trae ni
# el plazo, ni el Geschäftszeichen, ni las ofertas recibidas, y el precio de adjudicación
# solo en el 15 % de los casos (medido: 50 de 314, frente a 231 con el eForms). Hubo una
# versión en la que el histórico iba sin ellos: volvía a pasar por los meses que ya había
# traído la primera etapa y dejaba los plazos a NULL.
ETAPAS_PRIMERA_CARGA = [
    {
        "etiqueta": "Was gerade läuft",
        "fuentes": list(FUENTES_POR_DEFECTO),
        "historico": True,
        "opciones": {"meses_atras": 2, "con_eforms": True},
        "coste": "rund 300 MB Download und ein bis zwei Minuten Verarbeitung",
        "detalle": "der laufende und der vorige Monat: alles, worauf man sich jetzt "
                   "noch bewerben kann",
    },
    {
        "etiqueta": "Zwei Jahre Historie",
        "fuentes": list(FUENTES_POR_DEFECTO),
        "historico": True,
        "opciones": {"meses_atras": MESES_HISTORICO, "con_eforms": True},
        # La descarga la manda la línea de cada uno, y varía dos órdenes de magnitud: por
        # eso no se promete un total de tiempo. El proceso solo depende de la máquina.
        "coste": "rund 3,3 GB Download, die Dauer hängt von deiner Leitung ab, "
                 "und 15 bis 25 Minuten Verarbeitung",
        "detalle": "rund 500.000 Bekanntmachungen; das ist, was Vertragsenden, "
                   "Auftragnehmer und die Auswertung füllt",
    },
]


def anios_primera_carga(hoy, meses: int | None = None) -> list[int]:
    """Los años naturales que hay que pedir para cubrir la ventana. `hoy` se fija en tests.

    Son años NATURALES porque es lo que recorre `ingerir()`; el recorte fino al mes lo
    hace el conector con `meses_atras`: 24 meses contados desde septiembre empiezan en
    octubre de hace dos años, así que hay que pedir tres.
    """
    primero = hoy.year * 12 + (hoy.month - 1) - ((meses or MESES_HISTORICO) - 1)
    return list(range(primero // 12, hoy.year + 1))


def construir_fuentes(nombres: list[str] | None, perfiles: list[Perfil],
                      *, dias_ventana: int = 30, opciones: dict | None = None) -> list:
    """Instancia los conectores pedidos.

    A las fuentes que filtran en servidor (todas menos la alemana) se les pasan los CPV y términos
    de los perfiles para no descargar el continente entero. El filtrado fino se hace
    después en local.

    `opciones` es lo que cada etapa de la carga inicial quiere del conector: la ventana de
    meses y si trae los eForms.
    """
    cpv, terminos = terminos_para_consultas(perfiles)
    opciones = {"dias_ventana": dias_ventana, **(opciones or {})}

    fuentes = []
    for nombre in nombres or FUENTES_POR_DEFECTO:
        constructor = CONSTRUCTORES.get(nombre)
        if constructor is None:
            raise ValueError(
                f"Unbekannte Quelle: {nombre}. Verfügbar: {', '.join(FUENTES_DISPONIBLES)}"
            )
        fuentes.append(constructor(cpv, terminos, opciones))
    return fuentes


def ingerir(con: sqlite3.Connection, fuentes: list, *, anios: list[int] | None = None,
            reiniciar_cursor: bool = False) -> dict:
    """Ejecuta la ingesta. Devuelve un resumen por fuente.

    `reiniciar_cursor` olvida por dónde se quedó la última vez y vuelve a pedir la
    ventana completa. Hace falta cuando cambia la forma de interpretar los datos:
    los registros ya guardados no se reprocesan solos, porque la ingesta
    incremental —con razón— solo pide lo publicado desde la última ejecución.

    Lo escrito se guarda antes de cada descarga, además de cada 2.000 fichas. Las
    fuentes descargan dentro del propio bucle que va guardando, así que sin esto la
    transacción seguía abierta —con el cerrojo de escritura tomado— mientras se
    esperaba a la red, y la bandeja no podía guardar nada durante minutos.
    """
    with net.antes_de_cada_descarga(con.commit):
        return _ingerir(con, fuentes, anios=anios, reiniciar_cursor=reiniciar_cursor)


def _ultimo_guardado(con: sqlite3.Connection, fuente: str) -> str | None:
    """El anuncio más reciente que ya hay de una fuente. Si una búsqueda no ha traído
    ninguno, es contra este contra el que se mide si la fuente ha dejado de publicar.

    Lo normal es que ya lo dejara apuntado la búsqueda anterior. Buscarlo en la tabla son
    veinte segundos con 570.000 anuncios, y eso era todo lo que tardaba el servicio alemán
    en decir que no había nada nuevo. Solo hace falta detrás de una carga del histórico,
    que no apunta nada."""
    anterior = con.execute(
        "SELECT frescura FROM ingest_log WHERE fuente = ? AND ok = 1 ORDER BY id DESC LIMIT 1",
        (fuente,)).fetchone()
    if anterior and anterior[0]:
        return anterior[0]
    return con.execute("SELECT MAX(fecha_publicacion) FROM licitaciones WHERE fuente = ?",
                       (fuente,)).fetchone()[0]


def _ingerir(con: sqlite3.Connection, fuentes: list, *, anios: list[int] | None,
             reiniciar_cursor: bool) -> dict:
    if reiniciar_cursor:
        for fuente in fuentes:
            db.escribir_cursor(con, fuente.nombre, None)
        con.commit()
    # El histórico va de una en una: son ZIP de cientos de megas que se procesan ficha a
    # ficha, y ahí lo que manda es el proceso y no la espera.
    if anios or len(fuentes) < 2:
        resumen = {f.nombre: _una_fuente(con, f, anios) for f in fuentes}
    else:
        resumen = _a_la_vez(con, fuentes)
    _reagrupar(con, resumen)
    return resumen


class _Marcha:
    """Una fuente en curso: su fila de `ingest_log` y lo que va guardando."""

    def __init__(self, con: sqlite3.Connection, fuente):
        self.con, self.fuente = con, fuente
        self.vistos = self.nuevos = self.actualizados = 0
        self.frescura: str | None = None
        self.log_id = db.abrir_ingest(con, fuente.nombre)

    def guardar(self, lic) -> None:
        self.vistos += 1
        estado = db.guardar(self.con, lic)
        self.nuevos += estado == "nueva"
        self.actualizados += estado == "actualizada"

    def cursor(self) -> str | None:
        """Por dónde se quedó la última búsqueda."""
        fila = db.leer_cursor(self.con, self.fuente.nombre)
        return fila["cursor"] if fila else None

    def apuntar(self) -> None:
        """Ha llegado hasta el final: se apunta por dónde va y lo al día que está."""
        nuevo_cursor = self.fuente.cursor_nuevo()
        if nuevo_cursor:
            db.escribir_cursor(self.con, self.fuente.nombre, nuevo_cursor)
        # Lo más reciente que tiene la fuente, sin filtrar por nuestros términos: con eso
        # `consultas.salud` sabe si la fuente está parada. TED no lo da.
        medir = getattr(self.fuente, "frescura", None)
        if medir:
            self.frescura = medir() or _ultimo_guardado(self.con, self.fuente.nombre)

    def cerrar(self, error: str | None) -> dict:
        nombre = self.fuente.nombre
        self.con.commit()
        db.cerrar_ingest(
            self.con, self.log_id, vistos=self.vistos, nuevos=self.nuevos,
            actualizados=self.actualizados, error=error, frescura=self.frescura,
        )
        self.con.commit()
        estado_txt = (f"FEHLER: {error}" if error
                      else f"{self.nuevos} neu, {self.actualizados} aktualisiert")
        log.info("%-28s %6d gelesen · %s", nombre, self.vistos, estado_txt)
        return {"vistos": self.vistos, "nuevos": self.nuevos,
                "actualizados": self.actualizados, "error": error}


def _texto_error(nombre: str, exc: BaseException) -> str:
    """Lo que se apunta de una fuente que no ha terminado. Las demás siguen."""
    if isinstance(exc, vigilante.Atascada):
        # El vigilante ha cortado esta fuente porque llevaba un cuarto de hora sin
        # moverse. Se trata como cualquier otro fallo: se guarda lo que ya había
        # llegado, el cursor no se toca —la próxima búsqueda la retoma— y se sigue
        # con las demás.
        error = f"atascada: {exc}"
        log.error("Quelle %s abgebrochen: %s", nombre, error)
    else:
        error = f"{type(exc).__name__}: {exc}"
        log.error("Quelle %s fehlgeschlagen: %s", nombre, error)
    return error


def _una_fuente(con: sqlite3.Connection, fuente, anios: list[int] | None) -> dict:
    """Trae y guarda una fuente entera, en este mismo hilo."""
    progreso.fuente(fuente.nombre, TITULOS_FUENTE.get(fuente.nombre, fuente.nombre))
    marcha = _Marcha(con, fuente)
    error = None
    try:
        if anios:
            for i, anio in enumerate(anios, 1):
                progreso.tarea(f"Historie {anio} (Jahr {i} von {len(anios)})")
                # Cada año va en su propio try. No todas las fuentes publican todos
                # los años, y con un try único para todos, un 404 en uno se llevaba
                # por delante los que sí existen.
                # Por el mismo motivo se recogen los fallos de fichero y no solo los
                # de red: un ZIP de la caché que no se puede leer —iCloud vacía los
                # ficheros grandes de las carpetas sincronizadas— dejaba los años
                # siguientes sin intentar siquiera.
                try:
                    for lic in fuente.historico(anio):
                        progreso.procesando()
                        marcha.guardar(lic)
                        progreso.fichas(marcha.vistos)
                        if marcha.vistos % 2000 == 0:
                            con.commit()
                            log.info("  %s %s: %d verarbeitet …",
                                     fuente.nombre, anio, marcha.vistos)
                except (net.ErrorRed, zipfile.BadZipFile, OSError) as exc:
                    if isinstance(exc, net.ErrorRed) and exc.codigo == 404:
                        # No es una avería: ese año no existe para esta fuente.
                        # Si se contara como error, una carga inicial que fue bien
                        # acabaría diciendo «alguna fuente ha fallado».
                        log.info("%s: keine Historie für %s veröffentlicht",
                                 fuente.nombre, anio)
                        continue
                    log.warning("%s %s fehlgeschlagen: %s; weiter mit den übrigen Jahren",
                                fuente.nombre, anio, exc)
                    error = error or f"{type(exc).__name__}: {exc}"
                con.commit()
            # También tras el histórico. El conector solo ofrece cursor cuando de
            # verdad ha llegado hasta el último día publicado, así que aquí no queda un
            # hueco entre el histórico y la ingesta diaria; pero solo si entró entero.
            nuevo_cursor = None if error else fuente.cursor_nuevo()
            if nuevo_cursor:
                db.escribir_cursor(con, fuente.nombre, nuevo_cursor)
        else:
            progreso.tarea(TAREA_NOVEDADES)
            for lic in fuente.incremental(marcha.cursor()):
                progreso.procesando()
                marcha.guardar(lic)
                progreso.fichas(marcha.vistos)
                if marcha.vistos % 2000 == 0:
                    con.commit()
            marcha.apuntar()
    except (Exception, vigilante.Atascada) as exc:  # noqa: BLE001 - se aísla la fuente
        error = _texto_error(fuente.nombre, exc)
    return marcha.cerrar(error)


TAREA_NOVEDADES = "Neues seit dem letzten Abruf"

# Fichas descargadas que pueden estar esperando a guardarse. Con tope, para que una fuente
# rápida no se meta entera en memoria si la base va por detrás.
COLA_MAX = 500


def _traer(fuente, cursor: str | None, indicador, cola: queue.Queue, marcha: _Marcha,
           cortada: threading.Event) -> None:
    """El hilo de una fuente: descarga e interpreta, y deja cada ficha en la cola.

    No toca la base. Lo último que deja es el final: None si ha ido bien, o la excepción.
    """
    def dejar(ficha, final=None) -> bool:
        while not cortada.is_set():
            try:
                cola.put((marcha, ficha, final), timeout=0.5)
                return True
            except queue.Full:
                continue
        return False

    final = None
    with progreso.contando_en(indicador):
        try:
            progreso.tarea(TAREA_NOVEDADES)
            for lic in fuente.incremental(cursor):
                progreso.procesando()
                if not dejar(lic):
                    return
        except BaseException as exc:  # noqa: BLE001 - la cuenta el hilo principal
            final = exc
    dejar(None, final)


def _a_la_vez(con: sqlite3.Connection, fuentes: list) -> dict:
    """Trae las novedades de todas las fuentes a la vez, cada una en su hilo.

    Son cuatro servidores distintos y casi todo el tiempo se va en esperarlos: el de USP,
    que se consulta despacio a propósito, tarda más que los otros tres juntos. Además así
    se sabe cuánto queda, que es lo que le falta al más lento; de una en una, de las que no
    habían empezado no se podía decir nada.

    La base la escribe solo este hilo, con lo que los otros van dejando en la cola.
    """
    indicadores = progreso.a_la_vez(
        [(f.nombre, TITULOS_FUENTE.get(f.nombre, f.nombre), nombre_fuente(f.nombre))
         for f in fuentes])
    cola: queue.Queue = queue.Queue(maxsize=COLA_MAX)
    marchas = [_Marcha(con, f) for f in fuentes]
    pendientes = {}
    for marcha, indicador in zip(marchas, indicadores):
        cortada = threading.Event()
        pendientes[marcha] = (indicador, cortada)
        # `daemon`: si el vigilante corta la búsqueda, un hilo que sigue esperando a la red
        # no puede impedir que el proceso termine.
        threading.Thread(target=_traer, name=f"fuente-{marcha.fuente.nombre}", daemon=True,
                         args=(marcha.fuente, marcha.cursor(), indicador, cola, marcha,
                               cortada)).start()
    resultado = {}

    def terminar(marcha: _Marcha, exc: BaseException | None) -> None:
        indicador, cortada = pendientes[marcha]
        error = None
        try:
            if exc is None:
                marcha.apuntar()
        except Exception as fallo:  # noqa: BLE001 - se aísla la fuente
            exc = fallo
        if exc is not None:
            error = _texto_error(marcha.fuente.nombre, exc)
        cortada.set()
        resultado[marcha] = marcha.cerrar(error)
        indicador.acabar(error=bool(error))
        del pendientes[marcha]

    guardadas = 0
    try:
        while pendientes:
            try:
                marcha, ficha, final = cola.get(timeout=0.2)
            except queue.Empty:
                # Toca esperar a la red: se guarda lo escrito, para no tener tomada la
                # escritura mientras (lo mismo que hace `net.antes_de_cada_descarga`).
                con.commit()
                marcha, ficha, final = cola.get()
            if marcha not in pendientes:
                continue  # la que ya se dio por fallida, que había dejado más en la cola
            if ficha is None:
                terminar(marcha, final)
                continue
            try:
                marcha.guardar(ficha)
            except Exception as exc:  # noqa: BLE001 - se aísla la fuente
                terminar(marcha, exc)
                continue
            pendientes[marcha][0].fichas(marcha.vistos)
            guardadas += 1
            if guardadas % 2000 == 0:
                con.commit()
    except vigilante.Atascada as exc:
        # Solo salta cuando no se mueve NINGUNA, así que se cortan todas las que queden.
        for marcha in list(pendientes):
            terminar(marcha, exc)
    finally:
        for _, cortada in pendientes.values():
            cortada.set()
    return {m.fuente.nombre: resultado[m] for m in marchas}


def _reagrupar(con: sqlite3.Connection, resumen: dict) -> None:
    """Lo que solo se puede hacer con todo descargado: comparar unos anuncios con otros.

    Cada paso dice qué hace (`progreso.PASOS_FINALES`): seguidos son medio minuto.
    """
    # Un anuncio de TED y el del servicio alemán del mismo procedimiento solo se pueden
    # reconocer comparándolos entre sí, así que no puede hacerse al guardar cada fila. Va
    # aquí, una vez terminadas todas las fuentes: si se hiciera por fuente, el anuncio de
    # TED que llega antes que su pareja se quedaría suelto hasta la siguiente ingesta.
    # No entra en `resumen`: quien lo consume espera una entrada por fuente con su
    # campo `error` (radar.py lo recorre para decidir el código de salida).
    #
    # Todo esto recorre la tabla entera (fusión de TED, SDA, fin por expediente, triaje
    # heredado), y solo puede cambiar algo si ha entrado o cambiado alguna ficha. Antes
    # corría siempre: 60-68 s de más en cada búsqueda sin novedades, con la escritura
    # tomada, que es lo que hacía esperar a la bandeja.
    if not any(r["nuevos"] or r["actualizados"] for r in resumen.values()):
        log.info("%-28s nichts Neues und nichts geändert: keine neue Gruppierung nötig",
                 "post-proceso")
        con.commit()
        return

    progreso.fuente(progreso.FUENTE_VORGAENGE)
    # Sin ningún anuncio de TED en la base —el caso normal— no hay nada que unir.
    if con.execute("SELECT 1 FROM licitaciones WHERE fuente = 'ted' LIMIT 1").fetchone():
        fusion = db.fusionar_grupos_ted(con)
        if fusion["anuncios_fusionados"]:
            log.info(
                "%-28s %6d Bekanntmachungen ihrem Verfahren zugeordnet, davon %d über Stelle und "
                "Titel und %d über Auftragnehmer und Betrag (%d mehrdeutig, unverändert)",
                "dedup ted", fusion["anuncios_fusionados"], fusion["por_organo"],
                fusion["por_adjudicacion"],
                fusion["ambiguos"] + fusion["ambiguos_por_organo"]
                + fusion["ambiguos_por_adjudicacion"],
            )
        # TED no da el Bundesland: lo hereda de su procedimiento o de su Vergabestelle.
        heredadas = db.heredar_bundesland_ted(con)
        if heredadas:
            log.info("%-28s %6d TED-Bekanntmachungen übernehmen das Bundesland", "bundesland ted", heredadas)
    unidos = db.unir_nacionales_con_ted(con)
    if unidos:
        log.info("%-28s %6d Bekanntmachungen aus TenderNed und USP ihrem TED-Verfahren "
                 "zugeordnet", "dedup national", unidos)
    progreso.fuente(progreso.FUENTE_LAUFZEITEN)
    # También después de la fusión: el anuncio de TED que acaba de entrar en el
    # procedimiento de un DBS pasa a serlo.
    db.propagar_sda(con)
    # Y las adjudicaciones que acaban de entrar en el expediente de su licitación toman
    # de ella la duración para estimar cuándo acaban.
    db.estimar_fin_por_expediente(con)

    # Va después de la fusión, no antes: un anuncio que acaba de entrar en el grupo de
    # un expediente ya triado tiene que heredar ese triaje aquí. Si no, lo descartado
    # reaparecería en la bandeja al día siguiente por la puerta de atrás.
    progreso.fuente(progreso.FUENTE_STATUS)
    heredados = db.propagar_revisiones_en_grupos(con)
    if heredados:
        log.info(
            "%-28s %6d Bekanntmachungen übernehmen den Bearbeitungsstand ihres Vorgangs",
            "triaje por expediente", heredados,
        )

    # Sin esto, lo que escriben `propagar_sda` y `estimar_fin_por_expediente` quedaba en
    # una transacción abierta hasta el final de la evaluación de perfiles, con la
    # escritura tomada todo ese rato.
    con.commit()
