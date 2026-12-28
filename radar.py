#!/usr/bin/env python3
"""Ausschreibungsradar – Suche in öffentlichen Ausschreibungen in Deutschland, Österreich,
der Schweiz und den Niederlanden.

Eigenständiges Werkzeug: keine Verbindung zu CRM oder anderen persönlichen Systemen.
Alles liegt in diesem Ordner (SQLite-Datenbank in data/ausschreibungen.db).

    python3 radar.py ingest                    # Neues seit dem letzten Abruf
    python3 radar.py ingest --primera-carga    # neue Installation: holt die Historie
    python3 radar.py ingest --fuente ted:nachbarn   # nur eine Quelle (hier: AT, CH, NL)
    python3 radar.py ingest --backfill 2025    # Historie eines Jahres
    python3 radar.py match                     # wertet die Suchprofile ohne Abruf neu aus
    python3 radar.py clasificar                # ordnet alles neu nach Themen
    python3 radar.py serve                     # App unter http://127.0.0.1:8812
    python3 radar.py export ausschreibungen.csv
    python3 radar.py vencimientos              # Verträge, die bald enden
    python3 radar.py adjudicatarios            # wer diese Aufträge gewinnt
    python3 radar.py programar                 # automatischer Abruf jeden Morgen
    python3 radar.py estado                    # Zahlen und Zustand der Quellen
    python3 radar.py doctor                    # Selbstdiagnose: Ist alles in Ordnung?
"""
# Este docstring es también el final de `radar.py --help`: por eso va en alemán.

from __future__ import annotations

import argparse
import csv
import json
import logging
import sys
import webbrowser
from datetime import date
from pathlib import Path

from radar import categorias, consultas, db, enlaces, pipeline, progreso, rutas, vigilante
from radar.matching import cargar_perfiles, reevaluar, terminos_cambiados

RAIZ = Path(__file__).resolve().parent


def _num(n: float, decimales: int = 0) -> str:
    """Un número como se escribe en Alemania: 1.234.567,8."""
    return f"{n:,.{decimales}f}".translate(str.maketrans(",.", ".,"))


def _cuantos(n: int, uno: str, varios: str) -> str:
    return f"{_num(n)} {uno if n == 1 else varios}"


def _fecha(iso: str | None) -> str:
    """`2026-09-24…` -> `24.09.2026`; lo que no sea una fecha, tal cual."""
    f = (iso or "")[:10]
    return f"{f[8:10]}.{f[5:7]}.{f[:4]}" if len(f) == 10 and f[4] == f[7] == "-" else f


def _log(verboso: bool) -> None:
    # El manejador es el del indicador de progreso: borra la línea de estado
    # antes de escribir para que los mensajes no salgan con restos pegados.
    logging.basicConfig(
        level=logging.DEBUG if verboso else logging.INFO,
        format="%(message)s",
        handlers=[progreso.ManejadorLog(sys.stdout)],
    )


def cmd_ingest(args) -> int:
    from radar import busqueda

    # El cerrojo lo toma la ingesta, no quien la lanza: la tarea programada de cada
    # mañana ejecuta este comando directamente y dos ingestas a la vez se pelean por
    # el bloqueo de escritura de SQLite.
    if not busqueda.adquirir("cli"):
        activa = busqueda.en_marcha() or {}
        print(f"Es läuft bereits ein Abruf (seit {activa.get('iniciada', '?')}). "
              "Ein zweiter wird nicht gestartet.", file=sys.stderr)
        return 1
    progreso.iniciar()
    # Después del indicador, que es de donde saca si la ingesta avanza.
    vigilante.iniciar()
    # Conexión propia para el registro de la búsqueda: `_ingest` abre la suya, y así
    # este apunte no depende de por dónde salga.
    con_registro = db.conectar(args.bd)
    # Lo que no conviene hacer al abrir la aplicación (ver `db.INDICES_DIFERIDOS`). Sobre
    # una base que ya los tiene no cuesta nada.
    if db.faltan_indices_diferidos(con_registro):
        progreso.imprimir("Ein neuer Datenbankindex wird angelegt (einmalig, ein paar Sekunden) …")
        db.crear_indices_diferidos(con_registro)
    # Lo mismo: las fechas de fin estimadas de lo que ya estaba guardado (ver
    # `db.VERSION_FIN_ESTIMADO`). Lo que entra a partir de ahora ya llega con la suya.
    if db.leer_preferencia(con_registro, "version_fin_estimado") != db.VERSION_FIN_ESTIMADO:
        progreso.imprimir("Vertragsenden, die die Quellen nicht veröffentlichen, werden "
                          "geschätzt (einmalig, weniger als eine Minute) …")
        db.rellenar_fin_estimado_si_toca(con_registro)
    registro = db.abrir_busqueda(con_registro, primera_carga=args.primera_carga)
    codigo = 1
    try:
        codigo = _ingest(args)
        return codigo
    except vigilante.Atascada as exc:
        # Lo normal es que la recoja `pipeline.ingerir` y siga con la fuente siguiente.
        # Llega aquí si el atasco está fuera de las fuentes: evaluando perfiles, por
        # ejemplo. Se sale con lo que haya, que ya está guardado.
        progreso.imprimir(f"\nDer Abruf wurde abgebrochen, weil er nicht mehr vorankam: {exc}")
        codigo = vigilante.CODIGO_SALIDA
        return codigo
    finally:
        # Después de evaluar los perfiles: quien pregunte qué ha traído esta búsqueda
        # tiene que encontrar ya sus coincidencias.
        motivo = {0: "completa", vigilante.CODIGO_SALIDA: "atascada"}.get(codigo, "con_errores")
        try:
            db.cerrar_busqueda(con_registro, registro, motivo)
            if not args.primera_carga:
                try:
                    _imprimir_resumen(con_registro)
                except Exception as exc:  # noqa: BLE001 - es un adorno del final
                    logging.getLogger(__name__).debug("Sin resumen: %s", exc)
        finally:
            con_registro.close()
            vigilante.parar()
            progreso.parar()
            busqueda.liberar()


def _imprimir_resumen(con) -> None:
    """Lo mismo que enseña la aplicación al terminar, para la terminal y el registro.

    La tarea de cada mañana y start.command cuentan así lo mismo que la pantalla de
    arranque, con la misma consulta.
    """
    from radar.server import _perfiles_activos

    r = consultas.resumen_novedades(con, "busqueda", perfiles_activos=_perfiles_activos())
    n = r["total"]
    progreso.imprimir(
        "\nErgebnis: " + _cuantos(n, "neue Ausschreibung", "neue Ausschreibungen")
    )
    for p in r["por_perfil"]:
        progreso.imprimir(f"    {p['perfil']}: {p['total']}")
    temas = [t for t in r["por_tematica"] if t["total"]]
    if temas:
        progreso.imprimir("  Unter „Weitere Ausschreibungen“: "
                          + " · ".join(f"{t['nombre']} {t['total']}" for t in temas))


def _evaluar_perfiles(con, perfiles, *, incremental: bool = False) -> None:
    """Reevalúa y cuenta. Se imprime con progreso.imprimir: hay una línea de estado
    viva en la terminal y un print() a secas la dejaría a medio borrar.

    Con `incremental` solo se miran las fichas nuevas o modificadas de verdad. La
    reevaluación puede acabar siendo completa igualmente si los perfiles han cambiado
    —lo decide `reevaluar`—, y entonces se dice por qué: «no ha cambiado nada» y «lo he
    reevaluado todo porque tocaste los términos» son dos cosas distintas.
    """
    progreso.imprimir("\nAuswertung läuft …")
    stats = reevaluar(con, perfiles, incremental=incremental)
    if stats["completa"]:
        progreso.imprimir(
            f"  {_cuantos(stats['evaluadas'], 'Bekanntmachung', 'Bekanntmachungen')} "
            f"ausgewertet · {_num(stats['matches'])} Treffer"
        )
    else:
        progreso.imprimir(
            f"  {_num(stats['evaluadas'])} neue oder geänderte ausgewertet · "
            f"{_num(stats['matches'])} Treffer insgesamt"
        )
    if stats["motivo"]:
        progreso.imprimir(f"  (alles neu ausgewertet: {stats['motivo']})")
    for perfil, n in sorted(stats["por_perfil"].items(), key=lambda x: -x[1]):
        progreso.imprimir(f"    {perfil}: {_num(n)}")

    # Lo nuevo ya se ha clasificado por temática dentro de la pasada de arriba. Esto
    # solo trabaja cuando han cambiado las reglas de las temáticas —una versión nueva
    # del programa—, y entonces tarda alrededor de un minuto.
    if not categorias.al_dia(con):
        progreso.imprimir("\nZuordnung nach Themen läuft (nur dieses Mal, nach dem Update) …")
        clas = categorias.asegurar_al_dia(con)
        if clas:
            _imprimir_temas(clas, progreso.imprimir)

    _enlazar_consultas(con)


def _enlazar_consultas(con) -> None:
    """Qué pliego ha salido de cada consulta o anuncio previo (ver `radar/enlaces.py`).

    Después de evaluar los perfiles, igual que la clasificación: solo trabaja con los
    órganos que han publicado algo desde la última vez, salvo la primera vez —o tras
    cambiar la forma de puntuar—, que recorre todos y tarda menos de un minuto.
    """
    if enlaces.necesita_pasada_completa(con):
        progreso.imprimir("\nMarkterkundungen und Vorinformationen werden mit ihren "
                          "Ausschreibungen verknüpft (nur dieses Mal, ein paar Sekunden) …")
    progreso.fuente(progreso.FUENTE_ERKUNDUNGEN)
    r = enlaces.actualizar(con)
    if r.get("completo"):
        progreso.imprimir(f"  {_num(r['enlazadas'])} von {_num(r['consultas'])} Markterkundungen "
                          "und Vorinformationen mit einer möglichen Ausschreibung verknüpft")


def _imprimir_temas(clas: dict, imprimir) -> None:
    imprimir("  " + _cuantos(clas["clasificadas"], "Bekanntmachung", "Bekanntmachungen")
             + " zugeordnet")
    por = clas["por_categoria"]
    for clave in (*categorias.POR_CLAVE, categorias.RESTO):
        imprimir(f"    {categorias.NOMBRES[clave]}: {_num(por.get(clave, 0))}")


def _aviso_fallidas(fallidas) -> int:
    if fallidas:
        progreso.imprimir(
            "\nQuellen mit Fehler: "
            + ", ".join(consultas.nombre_fuente(f) for f in sorted(set(fallidas)))
            + ". Einzelheiten zeigt „python3 radar.py estado“."
        )
        return 1
    return 0


def _primera_carga(args) -> int:
    """Construye el histórico por etapas, de la más barata a la más cara.

    Existe porque una instalación nueva no puede llegar al histórico por sí sola: sin
    cursor el conector trae una ventana corta de días, y en cuanto se escribe ese cursor
    la ingesta incremental —con razón— solo mira hacia delante. Sin esto, una copia
    recién descomprimida se queda en unas pocas coincidencias para siempre y parece que
    la herramienta no funciona.
    """
    perfiles = cargar_perfiles(args.perfiles)
    con = db.conectar(args.bd)
    etapas = pipeline.ETAPAS_PRIMERA_CARGA
    pedidas = sorted(set(args.etapas)) if args.etapas else list(range(1, len(etapas) + 1))
    fallidas = []

    # Lo que falta se apunta ANTES de empezar, sumado a lo que ya faltaba: lanzar solo la
    # etapa 1 en una base nueva no puede dar por hecha la 2.
    pendientes = set(db.etapas_pendientes(con, len(etapas))) | set(pedidas)
    db.apuntar_etapas_pendientes(con, pendientes)

    for numero in pedidas:
        etapa = etapas[numero - 1]
        # El coste y el detalle no son solo para esta línea impresa: la aplicación los
        # enseña durante toda la etapa, que es lo que distingue «tarda dos horas» de
        # «se ha quedado colgada».
        progreso.etapa(numero, len(etapas), etapa["etiqueta"],
                       etapa["coste"], etapa["detalle"])
        progreso.imprimir(
            f"\n[{numero}/{len(etapas)}] {etapa['etiqueta']}\n"
            f"    {etapa['coste']} · {etapa['detalle']}"
        )
        # `opciones` es lo que distingue una etapa de otra (la ventana de meses), y de ella
        # salen los años que hay que pedir.
        opciones = etapa.get("opciones") or {}
        fuentes = pipeline.construir_fuentes(
            etapa["fuentes"], perfiles, dias_ventana=args.dias, opciones=opciones,
        )
        anios = pipeline.anios_primera_carga(date.today(), opciones.get("meses_atras"))
        resumen = pipeline.ingerir(
            con, fuentes, anios=anios if etapa["historico"] else None
        )
        fallidas_etapa = [f for f, r in resumen.items() if r["error"]]
        fallidas += fallidas_etapa

        # Se reevalúa al final de CADA etapa, no una sola vez al terminar todo: es lo
        # que hace que los contadores de la bandeja suban a la vista mientras el resto
        # sigue descargando por detrás.
        #
        # Incremental, porque cada etapa solo tiene que mirar lo que ella misma acaba de
        # traer: lo de las etapas anteriores ya está evaluado. Evaluándolo todo, cada
        # etapa recorría otra vez la base entera para no cambiar nada.
        #
        # Releyendo el fichero, no con los cargados al empezar: si se guardaron otros
        # mientras tanto, el servidor no los aplicó para no pisarse con esta búsqueda.
        _evaluar_perfiles(con, cargar_perfiles(args.perfiles), incremental=True)

        # Con una fuente caída la etapa sigue pendiente: el histórico de un ZIP que no
        # bajó no lo va a traer ninguna búsqueda diaria, así que se repite la etapa
        # entera la próxima vez que se abra la aplicación.
        if not fallidas_etapa:
            pendientes.discard(numero)
            db.apuntar_etapas_pendientes(con, pendientes)

    if pendientes:
        progreso.imprimir("\nNoch offene Schritte:")
        for n in sorted(pendientes):
            progreso.imprimir(f"  [{n}] {etapas[n - 1]['etiqueta']} – {etapas[n - 1]['coste']}")
        progreso.imprimir(
            "  So holst du sie nach: python3 radar.py ingest --primera-carga --etapas "
            + " ".join(str(n) for n in sorted(pendientes))
        )

    return _aviso_fallidas(fallidas)


# Cuánto tardó la última vez lo que va detrás de la descarga: agrupar, evaluar y enlazar. En
# segundos, y hasta que se haya medido en este equipo, lo que tarda con 588.000 fichas.
CLAVE_SEGUNDOS_FINALES = "segundos_finales"
SEGUNDOS_FINALES = 35.0
# Fichas por segundo cuando hay que recorrerlo todo, medido con esas mismas.
FICHAS_POR_SEGUNDO = 3_100


def _pasadas_completas(con, perfiles) -> int:
    """Cuántas veces habrá que recorrer la base entera después de descargar: una si han
    cambiado los términos, otra si han cambiado las reglas de las temáticas."""
    return int(terminos_cambiados(con, perfiles)) + int(not categorias.al_dia(con))


def _ingest(args) -> int:
    if args.primera_carga:
        return _primera_carga(args)

    perfiles = cargar_perfiles(args.perfiles)
    fuentes = pipeline.construir_fuentes(args.fuente, perfiles, dias_ventana=args.dias)

    anios = None
    if args.backfill:
        anios = sorted({int(a) for parte in args.backfill for a in parte.split(",")})
        progreso.imprimir(f"Historie für {', '.join(map(str, anios))}. Beim ersten Mal kann das dauern.\n")

    con = db.conectar(args.bd)
    pasadas = _pasadas_completas(con, perfiles)
    if not anios:
        fichas = con.execute("SELECT COUNT(*) FROM licitaciones").fetchone()[0]
        progreso.despues(
            float(db.leer_preferencia(con, CLAVE_SEGUNDOS_FINALES) or SEGUNDOS_FINALES)
            + pasadas * fichas / FICHAS_POR_SEGUNDO)
    resumen = pipeline.ingerir(
        con, fuentes, anios=anios, reiniciar_cursor=args.reiniciar_cursor
    )

    # Incremental: esto se ejecuta cada mañana sobre una base que casi no cambia. Con el
    # fichero releído: si se guardaron términos durante la búsqueda, el servidor no los
    # aplicó para no pisarse con ella (ver `/api/perfiles`), y se aplican aquí.
    _evaluar_perfiles(con, cargar_perfiles(args.perfiles), incremental=True)
    # Solo de una búsqueda normal: ni la que no trae nada, que no tiene nada que agrupar, ni
    # la que lo ha recorrido todo dicen lo que tardará la siguiente.
    tardado = progreso.segundos_finales()
    if tardado and not anios and not pasadas and any(
            r["nuevos"] or r["actualizados"] for r in resumen.values()):
        db.escribir_preferencia(con, CLAVE_SEGUNDOS_FINALES, f"{tardado:.1f}")
        con.commit()
    return _aviso_fallidas([f for f, r in resumen.items() if r["error"]])


def cmd_match(args) -> int:
    perfiles = cargar_perfiles(args.perfiles)
    con = db.conectar(args.bd)
    progreso.iniciar()
    try:
        stats = reevaluar(con, perfiles)
    finally:
        progreso.parar()
    print(_cuantos(stats["evaluadas"], "Bekanntmachung", "Bekanntmachungen")
          + f" ausgewertet · {_num(stats['matches'])} Treffer")
    for perfil, n in sorted(stats["por_perfil"].items(), key=lambda x: -x[1]):
        print(f"  {perfil}: {_num(n)}")
    if stats["evaluadas"] == 0:
        print("\nDie Datenbank ist leer. Starte zuerst: python3 radar.py ingest")
    return 0


def cmd_compartir_perfiles(args) -> int:
    """Publica tus términos como los del equipo (ver `radar/perfiles_equipo.py`)."""
    from radar import perfiles_equipo

    try:
        cambiado = perfiles_equipo.compartir()
    except (OSError, ValueError) as exc:
        print(f"Nicht geteilt: {exc}")
        return 1
    if not cambiado:
        print("Die Team-Suchprofile entsprechen schon deinen: Es gibt nichts zu teilen.")
        return 0
    print("Deine Suchprofile stehen jetzt in config/suchprofile.team.json. Dein Team bekommt\n"
          "sie mit der nächsten Version: Lade die Datei ins Repository und veröffentliche ein Release.")
    return 0


def cmd_clasificar(args) -> int:
    con = db.conectar(args.bd)
    progreso.iniciar()
    try:
        clas = categorias.clasificar_todo(con)
    finally:
        progreso.parar()
    _imprimir_temas(clas, print)
    return 0


def cmd_compactar(args) -> int:
    from radar import busqueda

    activa = busqueda.en_marcha()
    if activa:
        print(f"Seit {activa.get('iniciada', '?')} läuft ein Abruf. "
              "Das Komprimieren sperrt die Datenbank ein paar Minuten: Warte, bis er fertig ist.")
        return 1
    con = db.conectar(args.bd)
    try:
        print("Die Datenbank wird komprimiert. Das dauert ein paar Minuten, und solange kann die "
              "App nichts speichern: Am besten schließt du sie vorher.")
        try:
            r = db.compactar(con, args.bd)
        except db.SinEspacioParaCompactar as exc:
            print(f"Nicht komprimiert: {exc}")
            return 1
    finally:
        con.close()
    print(f"Fertig: von {_num(r['antes'] / 1e9, 2)} GB auf {_num(r['despues'] / 1e9, 2)} GB "
          f"({_num((r['antes'] - r['despues']) / 1e6)} MB weniger).")
    if r["pagina"] != db.PAGINA_COMPACTADA:
        print(f"Die App war geöffnet, deshalb blieb es bei Seiten von {r['pagina'] // 1024} KB. "
              "Schließ sie und starte den Befehl noch einmal: Mit Seiten von "
              f"{db.PAGINA_COMPACTADA // 1024} KB wird deutlich mehr Platz frei.")
    return 0


def cmd_serve(args) -> int:
    from radar import server

    con = db.conectar(args.bd)
    total = con.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
    con.close()
    if total == 0:
        print("Hinweis: Es gibt noch keine Treffer. Starte zuerst „python3 radar.py ingest“.\n")

    servidor = server.arrancar(args.puerto, args.bd)
    # La búsqueda cada N horas, desde aquí y no desde la página: con la ventana cerrada
    # la página no tiene hora fiable (ver `radar/automatica.py`).
    from radar import automatica, precalentar

    automatica.iniciar(args.bd or db.BD_POR_DEFECTO, bd=args.bd)
    # Lo que la primera ficha calcularía delante (las bajas del mercado), por detrás.
    precalentar.iniciar(args.bd or db.BD_POR_DEFECTO)
    url = f"http://127.0.0.1:{args.puerto}/"
    print(f"Ausschreibungsradar läuft unter {url}   (Beenden mit Ctrl+C)")
    if not args.sin_navegador:
        webbrowser.open(url)
    try:
        servidor.serve_forever()
    except KeyboardInterrupt:
        print("\nBeendet.")
    finally:
        servidor.server_close()
    return 0


def cmd_export(args) -> int:
    con = db.conectar(args.bd)
    columnas, filas = consultas.csv_legible(*consultas.para_csv(
        con, perfil=args.perfil, estado_revision=args.estado, solo_vivas=not args.todas
    ))
    destino = Path(args.destino)
    with destino.open("w", newline="", encoding="utf-8-sig") as fh:
        escritor = csv.writer(fh)
        escritor.writerow(columnas)
        escritor.writerows(filas)
    print(f"{_cuantos(len(filas), 'Zeile', 'Zeilen')} -> {destino}")
    return 0


def cmd_vencimientos(args) -> int:
    con = db.conectar(args.bd)
    if args.estimar:
        return _estimar_fechas_de_fin(con, args.estimar)
    v = consultas.vencimientos(con, meses=args.meses, limite=args.limite)
    if not v["items"]:
        print(f"In den nächsten {args.meses} Monaten endet kein Vertrag."
              if args.meses != 1 else "Im nächsten Monat endet kein Vertrag.")
        print("Dafür braucht die App die Historie der Zuschläge:")
        print("  python3 radar.py ingest --primera-carga")
        return 0
    print((f"Verträge, die in den nächsten {args.meses} Monaten enden" if args.meses != 1
           else "Verträge, die im nächsten Monat enden") + f" ({_num(v['total'])} insgesamt)\n")
    for it in v["items"]:
        imp = f"{_num(it['importe'])} €" if it["importe"] else "k. A."
        marca = {"estimada": " ~", "aproximada": " ≈"}.get(it["fin_origen"], "  ")
        print(f"  {_fecha(it['fecha_fin'])}{marca}({it['dias_para_vencer']:>4} T)  {imp:>14}  "
              f"{(it['objeto'] or '')[:58]}")
        print(f"{'':16}Bestandsanbieter: {(it['adjudicatario'] or '(nicht veröffentlicht)')[:60]}")
        print(f"{'':16}{(it['organo'] or '')[:70]}")
    print("\n~ geschätztes Datum (Vertragsschluss oder Zuschlagsbekanntmachung + Laufzeit)")
    print("≈ ungefähres Datum (Veröffentlichung + Laufzeit: liegt vor dem echten Vertragsende)")
    print("Ohne veröffentlichte Laufzeit wird nichts geschätzt, und der Vertrag fehlt hier.")
    return 0


def _estimar_fechas_de_fin(con, anios_txt: list[str]) -> int:
    """Relee el histórico de esos años para sacar la formalización y el anuncio de
    adjudicación de lo ya guardado, y recalcula las fechas de fin estimadas.

    Hace falta una vez por base: lo que entra a partir de ahora ya llega con esas fechas.
    No toca ningún otro campo (ver `db.completar_fechas_para_estimar`).
    """
    from radar import busqueda
    from radar.sources.oeffentlichevergabe import FuenteOeffentlicheVergabe

    try:
        anios = sorted({int(a) for t in anios_txt for a in t.split(",") if a.strip()})
    except ValueError:
        print("Jahre bitte als Zahlen angeben: --estimar 2024,2025,2026", file=sys.stderr)
        return 2
    if not busqueda.adquirir("cli"):
        print("Es läuft gerade ein Abruf. Warte, bis er fertig ist.", file=sys.stderr)
        return 1
    try:
        fuente = FuenteOeffentlicheVergabe()
        for anio in anios:
            n = 0
            for lote in _en_lotes(fuente.historico(anio), 2000):
                n += db.completar_fechas_para_estimar(con, lote)
                con.commit()
            print(f"  {anio}: {_cuantos(n, 'Bekanntmachung', 'Bekanntmachungen')} mit Datum von "
                  "Vertragsschluss oder Zuschlag")
        filas = db.rellenar_fin_estimado(con)
        db.escribir_preferencia(con, "version_fin_estimado", db.VERSION_FIN_ESTIMADO)
        con.commit()
    finally:
        busqueda.liberar()
    sin = consultas.vencimientos(con)["sin_fecha_total"]
    print(f"Vertragsenden neu berechnet ({_cuantos(filas, 'Zeile', 'Zeilen')}). Unter "
          f"„Vertragsenden“ {'bleibt' if sin == 1 else 'bleiben'} "
          f"{_cuantos(sin, 'Vorgang', 'Vorgänge')} ohne Datum.")
    return 0


def cmd_completar(args) -> int:
    """Rellena con los ZIP de la caché lo que un radar más viejo no leía."""
    from radar import busqueda, completar

    try:
        anios = sorted({int(a) for t in args.anios for a in t.split(",") if a.strip()})
    except ValueError:
        print("Jahre bitte als Zahlen angeben: completar 2024,2025,2026", file=sys.stderr)
        return 2
    if not busqueda.adquirir("cli"):
        print("Es läuft gerade ein Abruf. Warte, bis er fertig ist.", file=sys.stderr)
        return 1
    con = db.conectar(args.bd)
    try:
        print("Die geladenen ZIP-Dateien werden neu gelesen (mehrere Minuten je Jahr, ohne Download) …")
        r = completar.completar(con, anios=anios, avisar=lambda t: print(t, flush=True))
    finally:
        con.close()
        busqueda.liberar()
    if not r["zips"]:
        print("In data/cache liegen keine passenden ZIP-Dateien. So holst du die Historie:\n"
              "  python3 radar.py ingest --backfill 2024,2025,2026")
        return 1
    print("Fertig: " + _cuantos(r["escritas"], "Bekanntmachung", "Bekanntmachungen") + " ergänzt.")
    return 0


def _en_lotes(iterable, tam: int):
    lote = []
    for x in iterable:
        lote.append(x)
        if len(lote) >= tam:
            yield lote
            lote = []
    if lote:
        yield lote


def cmd_adjudicatarios(args) -> int:
    con = db.conectar(args.bd)
    filas = consultas.competencia(con, limite=args.limite)
    if not filas:
        print("Noch keine Zuschläge in der Datenbank. Versuch es mit:")
        print("  python3 radar.py ingest --primera-carga")
        return 0
    print("Wer diese Aufträge gewinnt\n")
    print(f"{'Aufträge':>9}  {'Auftragswert':>16}  {'Vergabestellen':>14}  Unternehmen")
    for f in filas:
        print(f"{_num(f['contratos']):>9}  {_num(f['importe']):>14} €  {_num(f['organos']):>14}  "
              f"{f['empresa'][:52]}")
    print("\nZuschlagswerte, soweit veröffentlicht; sonst der Auftragswert der Ausschreibung.")
    return 0


def cmd_programar(args) -> int:
    from radar import programar

    if args.desinstalar:
        if programar.desinstalar():
            print(f"Aufgabe entfernt: {programar.PLIST}")
        else:
            print("Es war keine Aufgabe eingerichtet.")
        return 0

    if args.ver:
        e = programar.estado()
        print(f"Eingerichtet: {'ja' if e['instalada'] else 'nein'}"
              f" · in launchd geladen: {'ja' if e['cargada'] else 'nein'}")
        print(f"  Datei: {e['plist']}")
        print(f"  Protokoll: {e['log']}")
        return 0

    # Se avisa antes de escribir: es el único fichero que el proyecto crea fuera
    # de su carpeta.
    print(f"Angelegt wird {programar.PLIST}")
    print(f"für den täglichen Abruf um {args.hora:02d}:{args.minuto:02d} Uhr.")
    print(f"Das Protokoll liegt dann in {programar.LOG}")
    print("Rückgängig machen: python3 radar.py programar --desinstalar\n")
    try:
        ruta = programar.instalar(args.hora, args.minuto)
    except (ValueError, RuntimeError) as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    print(f"Fertig. Aufgabe eingerichtet in {ruta}")
    return 0


def cmd_actualizar(args) -> int:
    """Comprueba si hay versión nueva y, si se pide, la instala.

    `--json` existe para que la aplicación pueda leer el resultado: la pantalla de
    arranque lanza este mismo comando en un proceso aparte, igual que hace con la
    descarga, en lugar de tener su propio camino de ejecución.
    """
    from radar import actualizacion

    if args.solo_comprobar:
        info = actualizacion.comprobar()
        if args.json:
            print(json.dumps(info, ensure_ascii=False))
            return 0 if not info["error"] else 1
        if info["error"]:
            print(f"Prüfung nicht möglich: {info['error']}", file=sys.stderr)
            return 1
        if info["hay_nueva"]:
            print(f"Es gibt eine neue Version: {info['version_nueva']} "
                  f"(installiert ist {info['version_actual']})")
            print("Installieren mit: python3 radar.py actualizar")
        else:
            print(f"Du hast die neueste Version ({info['version_actual']}).")
        return 0

    # El indicador publica en su propio fichero, no en el de la ingesta: es lo que lee la
    # pantalla de arranque mientras instala, y una búsqueda podría estar escribiendo el
    # suyo a la vez.
    progreso.iniciar(estado=actualizacion.PROGRESO)
    try:
        resultado = actualizacion.aplicar()
    finally:
        progreso.parar()
        actualizacion.soltar_cerrojo()
    if args.json:
        print(json.dumps(resultado, ensure_ascii=False))
    else:
        print(resultado["mensaje"])
    return 0 if resultado["ok"] else 1


# Cuatro caracteres las cuatro, para que la columna del mensaje quede alineada.
MARCAS_DIAGNOSTICO = {"ok": "[ok ]", "omitida": "[-- ]", "aviso": "[!! ]", "error": "[ERR]"}


def cmd_doctor(args) -> int:
    """Autodiagnóstico. Aquí solo se pinta: las comprobaciones viven en el módulo.

    Devuelve 1 solo si hay algún error. Los avisos pueden ser decisiones legítimas —no
    tener la tarea diaria, no haber construido el histórico— y si contaran como fallo el
    código de salida no serviría para nada.
    """
    from radar import diagnostico

    comprobaciones = diagnostico.diagnosticar(
        bd=args.bd, perfiles=args.perfiles,
        con_red=args.con_red, integridad=args.integridad,
    )
    fallos = diagnostico.hay_errores(comprobaciones)

    if args.json:
        print(json.dumps(diagnostico.a_json(comprobaciones), ensure_ascii=False))
        return 1 if fallos else 0

    for c in comprobaciones:
        print(f"{MARCAS_DIAGNOSTICO[c.estado]} {c.nombre:23} {c.mensaje}")
        if c.remedio and c.estado != "ok":
            print(f"       → {c.remedio}")

    avisos = sum(1 for c in comprobaciones if c.estado == "aviso")
    errores = sum(1 for c in comprobaciones if c.estado == "error")
    print()
    if errores:
        print(f"{_cuantos(errores, 'Fehler', 'Fehler')} zu beheben, "
              f"{_cuantos(avisos, 'Hinweis', 'Hinweise')}.")
    elif avisos:
        print(f"Nichts kaputt. {_cuantos(avisos, 'Hinweis', 'Hinweise')}, falls es dich "
              "interessiert.")
    else:
        print("Alles in Ordnung.")
    return 1 if fallos else 0


def cmd_estado(args) -> int:
    if args.limpiar_cache:
        cache = rutas.CACHE
        borrados = 0
        # También los `.parcial`: una descarga cortada deja ahí lo que llevaba bajado
        # para poder reanudarla, y con el glob a secas de `*.zip` un resto de 900 MB
        # quedaba invisible en el informe e imborrable desde la herramienta.
        for patron in ("*.zip", "*.zip.parcial*"):
            for f in sorted(cache.glob(patron)):
                tam = f.stat().st_size
                f.unlink()
                borrados += tam
                print(f"  gelöscht: {f.name} ({_num(tam / 1e6)} MB)")
        print(f"{_num(borrados / 1e6)} MB frei geworden." if borrados else "Der Cache war schon leer.")
        return 0

    from radar import busqueda

    con = db.conectar(args.bd)
    # Si hay una ingesta corriendo ahora mismo, su fila de registro está abierta y no
    # debe leerse como una fuente rota.
    r = consultas.resumen(con, en_marcha=busqueda.en_marcha() is not None)
    # Todas las cifras son expedientes agrupados, las mismas que muestra la
    # aplicación. No se lista el total descargado: es un número que no se puede
    # consultar en ninguna vista y solo despista.
    print(f"Treffer              : {_num(r['coincidencias'])}")
    print(f"Nicht abgelaufen     : {_num(r['sin_vencer'])}")
    print(f"Laufend              : {_num(r['en_plazo'])}")
    print(f"Frist in 7 Tagen     : {_num(r['cierran_7_dias'])}")
    print(f"Ungeprüft            : {_num(r['sin_revisar'])}")
    print(f"Beobachtet           : {_num(r['siguiendo'])}")
    print(f"Abgegeben            : {_num(r['presentadas'])}")
    if r["ultima_busqueda"]:
        print(f"Letzter Abruf        : {_fecha(r['ultima_busqueda'])} {r['ultima_busqueda'][11:16]}")

    print("\nNach Suchprofil:")
    for p in r["por_perfil"]:
        print(f"  {p['perfil']:42} {_num(p['total']):>6}  ({_num(p['nuevos'])} ungeprüft)")

    print("\nQuellen:")
    if not r["fuentes"]:
        print("  (noch kein Abruf)")
    for f in r["fuentes"]:
        marca = "..." if f["en_curso"] else ("ok " if f["ok"] else "ERR")
        print(f"  [{marca}] {consultas.nombre_fuente(f['fuente']):28} "
              f"{_fecha(f['iniciado_en'])} {f['iniciado_en'][11:16]}  "
              f"{_num(f['vistos']):>7} gelesen  {_num(f['nuevos']):>6} neu")
        if f["aviso"]:
            print(f"         Achtung: {f['aviso']}")
        if f["error"]:
            print(f"         {f['error'][:160]}")

    # Los ZIP del histórico se guardan para no volver a descargarlos, pero ocupan
    # y nadie los encuentra si no se dicen. La cuenta la hace el diagnóstico, que es el
    # que ya sabe distinguir un ZIP bueno de uno a medias: duplicar el glob aquí es cómo
    # se acaba con dos cifras distintas del mismo disco.
    from radar import diagnostico

    cache = diagnostico.cache_de_historicos()
    if cache.datos.get("ficheros") or cache.datos.get("parciales"):
        print(f"\nArchiv-Cache: {cache.mensaje}")
        if cache.remedio:
            print(f"  {cache.remedio}")
        else:
            print("  Lässt sich ohne Datenverlust löschen: "
                  "python3 radar.py estado --limpiar-cache")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="radar.py",
        description="Radar für öffentliche Ausschreibungen (Security Awareness und E-Mail-Sicherheit).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("--bd", default=None, help="Pfad der Datenbank (Standard: data/ausschreibungen.db)")
    p.add_argument("--perfiles", default=None, help="Pfad der suchprofile.json")
    p.add_argument("-v", "--verboso", action="store_true", help="ausführliche Ausgabe")
    sub = p.add_subparsers(dest="comando", required=True)

    s = sub.add_parser("ingest", help="ruft Bekanntmachungen ab und speichert sie")
    s.add_argument("--fuente", action="append",
                   help=f"mehrfach möglich. Verfügbar: {', '.join(pipeline.FUENTES_DISPONIBLES)}")
    s.add_argument("--backfill", action="append", metavar="JAHR",
                   help="ein oder mehrere Jahre, durch Komma getrennt, z. B. 2024,2025")
    s.add_argument("--primera-carga", action="store_true",
                   help="baut die Historie schrittweise auf, vom kleinsten zum größten "
                        "Schritt. Das braucht eine neue Installation")
    s.add_argument("--etapas", nargs="+", type=int, metavar="N",
                   choices=range(1, len(pipeline.ETAPAS_PRIMERA_CARGA) + 1),
                   help="Schritte von --primera-carga, die laufen sollen (Standard: "
                        "alle). So lässt sich die App nach dem ersten Schritt öffnen, "
                        "während der Rest im Hintergrund lädt")
    s.add_argument("--dias", type=int, default=30,
                   help="Zeitfenster in Tagen für den ersten Abruf bei TED (30)")
    s.add_argument("--reiniciar-cursor", action="store_true",
                   help="vergisst den letzten Stand und fragt das ganze Zeitfenster neu ab "
                        "(nötig nach Änderungen an suchprofile.json oder einem Konnektor)")
    s.set_defaults(func=cmd_ingest)

    s = sub.add_parser("match", help="wertet die Suchprofile auf den vorhandenen Daten neu aus")
    s.set_defaults(func=cmd_match)

    s = sub.add_parser("compartir-perfiles",
                       help="gibt deine Suchprofile ans Team weiter (kommen mit der "
                            "nächsten Version an)")
    s.set_defaults(func=cmd_compartir_perfiles)

    s = sub.add_parser("clasificar",
                       help="ordnet alle vorhandenen Daten neu nach Themen (eine Minute)")
    s.set_defaults(func=cmd_clasificar)

    s = sub.add_parser("completar",
                       help="liest die geladenen ZIP-Dateien neu und ergänzt Angebote, "
                            "Kriterien, Verlängerungen und Kontakte (einmalig)")
    s.add_argument("anios", nargs="*", metavar="JAHR", help="z. B. 2024,2025; ohne Angabe alle")
    s.set_defaults(func=cmd_completar)

    s = sub.add_parser("compactar",
                       help="gibt ungenutzten Speicherplatz der Datenbank frei "
                            "(ein paar Minuten)")
    s.set_defaults(func=cmd_compactar)

    s = sub.add_parser("serve", help="startet die App im Browser")
    s.add_argument("--puerto", type=int, default=8812, help="Port (8812)")
    s.add_argument("--sin-navegador", action="store_true", help="öffnet keinen Browser")
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("export", help="exportiert als CSV")
    s.add_argument("destino", help="Zieldatei")
    s.add_argument("--perfil", help="nur dieses Suchprofil")
    s.add_argument("--estado", choices=db.ESTADOS_REVISION, help="nur dieser Bearbeitungsstatus")
    s.add_argument("--todas", action="store_true", help="auch beendete und vergebene")
    s.set_defaults(func=cmd_export)

    s = sub.add_parser("vencimientos", help="vergebene Verträge, die bald enden")
    s.add_argument("--meses", type=int, default=6, help="Zeitraum in Monaten (6)")
    s.add_argument("--limite", type=int, default=200, help="höchstens so viele Verträge (200)")
    s.add_argument("--estimar", action="append", metavar="JAHR",
                   help="liest die Historie dieser Jahre neu (z. B. 2024,2025,2026) und "
                        "schätzt damit das Vertragsende vorhandener Einträge. Einmalig")
    s.set_defaults(func=cmd_vencimientos)

    # `competencia` era el nombre anterior de la pestaña y del comando. Se mantiene
    # como alias porque está escrito en el README de quien ya lo tenía instalado.
    s = sub.add_parser("adjudicatarios", aliases=["competencia"],
                       help="Rangliste der Auftragnehmer")
    s.add_argument("--limite", type=int, default=20, help="höchstens so viele Unternehmen (20)")
    s.set_defaults(func=cmd_adjudicatarios)

    s = sub.add_parser("programar", help="automatischer Abruf jeden Morgen")
    s.add_argument("--hora", type=int, default=8, help="Stunde (8)")
    s.add_argument("--minuto", type=int, default=30, help="Minute (30)")
    s.add_argument("--desinstalar", action="store_true", help="entfernt die Aufgabe")
    s.add_argument("--ver", action="store_true", help="zeigt nur den Zustand")
    s.set_defaults(func=cmd_programar)

    s = sub.add_parser("estado", help="Zahlen und Zustand der Quellen")
    s.add_argument("--limpiar-cache", action="store_true",
                   help="löscht die ZIP-Dateien der Historie (ohne Datenverlust)")
    s.set_defaults(func=cmd_estado)

    s = sub.add_parser("doctor", help="Selbstdiagnose: Zertifikate, Datenbank, Cache und Aufgabe")
    s.add_argument("--integridad", action="store_true",
                   help="prüft auch, ob die Datenbank beschädigt ist (liest sie "
                        "komplett: fast eine Minute)")
    s.add_argument("--con-red", action="store_true",
                   help="fragt auch beim Bekanntmachungsservice an und sucht eine "
                        "neuere Version auf GitHub")
    s.add_argument("--json", action="store_true",
                   help="Ausgabe für die App, nicht zum Lesen")
    s.set_defaults(func=cmd_doctor)

    s = sub.add_parser("actualizar", help="holt die neueste Version des Programms")
    s.add_argument("--solo-comprobar", action="store_true",
                   help="prüft nur, ob es eine neue Version gibt")
    s.add_argument("--json", action="store_true",
                   help="Ausgabe für die App, nicht zum Lesen")
    s.set_defaults(func=cmd_actualizar)

    args = p.parse_args(argv)
    _log(args.verboso)
    try:
        return args.func(args)
    except FileNotFoundError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"Fehler in der Konfiguration: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
