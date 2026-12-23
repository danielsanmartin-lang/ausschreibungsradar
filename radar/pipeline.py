"""Orquestación de la ingesta: construir fuentes, recorrerlas y guardar.

Cada fuente se ingiere de forma aislada. Si una falla, se registra el error en
`ingest_log` y se sigue con las demás: perder TED una mañana no debe impedir ver lo
que ha publicado el Bekanntmachungsservice.
"""

from __future__ import annotations

import logging
import sqlite3
import zipfile

from . import db, net, progreso, vigilante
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
    ninguno, es contra este contra el que se mide si la fuente ha dejado de publicar."""
    return con.execute("SELECT MAX(fecha_publicacion) FROM licitaciones WHERE fuente = ?",
                       (fuente,)).fetchone()[0]


def _ingerir(con: sqlite3.Connection, fuentes: list, *, anios: list[int] | None,
             reiniciar_cursor: bool) -> dict:
    resumen = {}

    for fuente in fuentes:
        progreso.fuente(fuente.nombre, TITULOS_FUENTE.get(fuente.nombre, fuente.nombre))
        if reiniciar_cursor:
            db.escribir_cursor(con, fuente.nombre, None)
            con.commit()
        log_id = db.abrir_ingest(con, fuente.nombre)
        vistos = nuevos = actualizados = 0
        error = None
        frescura = None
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
                            vistos += 1
                            progreso.procesando()
                            progreso.fichas(vistos)
                            estado = db.guardar(con, lic)
                            nuevos += estado == "nueva"
                            actualizados += estado == "actualizada"
                            if vistos % 2000 == 0:
                                con.commit()
                                log.info("  %s %s: %d verarbeitet …",
                                         fuente.nombre, anio, vistos)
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
                progreso.tarea("Neues seit dem letzten Abruf")
                cursor_fila = db.leer_cursor(con, fuente.nombre)
                cursor = cursor_fila["cursor"] if cursor_fila else None
                for lic in fuente.incremental(cursor):
                    vistos += 1
                    progreso.procesando()
                    progreso.fichas(vistos)
                    estado = db.guardar(con, lic)
                    nuevos += estado == "nueva"
                    actualizados += estado == "actualizada"
                    if vistos % 2000 == 0:
                        con.commit()
                nuevo_cursor = fuente.cursor_nuevo()
                if nuevo_cursor:
                    db.escribir_cursor(con, fuente.nombre, nuevo_cursor)
                # Lo más reciente que tiene la fuente, sin filtrar por nuestros términos:
                # con eso `consultas.salud` sabe si la fuente está parada. TED no lo da.
                medir = getattr(fuente, "frescura", None)
                if medir:
                    frescura = medir() or _ultimo_guardado(con, fuente.nombre)
        except Exception as exc:  # noqa: BLE001 - se aísla la fuente a propósito
            error = f"{type(exc).__name__}: {exc}"
            log.error("Quelle %s fehlgeschlagen: %s", fuente.nombre, error)
        except vigilante.Atascada as exc:
            # El vigilante ha cortado esta fuente porque llevaba un cuarto de hora sin
            # moverse. Se trata como cualquier otro fallo: se guarda lo que ya había
            # llegado, el cursor no se toca —la próxima búsqueda la retoma— y se sigue
            # con las demás.
            error = f"atascada: {exc}"
            log.error("Quelle %s abgebrochen: %s", fuente.nombre, error)

        con.commit()
        db.cerrar_ingest(
            con, log_id, vistos=vistos, nuevos=nuevos, actualizados=actualizados, error=error,
            frescura=frescura,
        )
        con.commit()
        resumen[fuente.nombre] = {
            "vistos": vistos, "nuevos": nuevos, "actualizados": actualizados, "error": error
        }
        estado_txt = f"FEHLER: {error}" if error else f"{nuevos} neu, {actualizados} aktualisiert"
        log.info("%-28s %6d gelesen · %s", fuente.nombre, vistos, estado_txt)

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
        return resumen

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
    # También después de la fusión: el anuncio de TED que acaba de entrar en el
    # procedimiento de un DBS pasa a serlo.
    db.propagar_sda(con)
    # Y las adjudicaciones que acaban de entrar en el expediente de su licitación toman
    # de ella la duración para estimar cuándo acaban.
    db.estimar_fin_por_expediente(con)

    # Va después de la fusión, no antes: un anuncio que acaba de entrar en el grupo de
    # un expediente ya triado tiene que heredar ese triaje aquí. Si no, lo descartado
    # reaparecería en la bandeja al día siguiente por la puerta de atrás.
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
    return resumen
