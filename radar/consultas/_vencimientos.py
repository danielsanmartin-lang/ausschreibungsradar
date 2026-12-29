"""Vencimientos: los contratos que acaban y cuándo (fecha publicada o estimada), la
prospección y el calendario de renovaciones.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

from .. import db
from ..matching import encaje_de, ENCAJE_DUDOSO, ORDEN_ENCAJE
from ..model import (normalizar, ORIGEN_FIN_APROXIMADA, ORIGEN_FIN_ESTIMADA,
                     ORIGEN_FIN_PUBLICADA)
from ._comun import (_entrada_expedientes, _GRUPO, _normalizar_busqueda, Ambito,
                     anotar_partners, BASE_FIN_SQL, FIN_SQL, normalizar_empresa,
                     ORIGEN_FIN_SQL)


EN_VENTANA = (
    f"{FIN_SQL} >= date('now')"
    f" AND {FIN_SQL} < date('now', ?, '+1 day')"
)

# Cuánto se fía uno de cada fecha de fin: dentro de un expediente manda la publicada
# sobre la estimada, y la estimada sobre la aproximada, aunque sean más tempranas.
_RANGO_ORIGEN_FIN = {ORIGEN_FIN_PUBLICADA: 0, ORIGEN_FIN_ESTIMADA: 1, ORIGEN_FIN_APROXIMADA: 2}


def _clave_mejor_fin(a) -> tuple:
    """Para `max()`: la fecha más fiable y, a igual fiabilidad, la más tardía."""
    return (-_RANGO_ORIGEN_FIN.get(a["fin_origen"], 3), a["fecha_fin"] or "", a["id"])


# Las ventanas de los botones de Vencimientos, en meses.
VENTANAS_VENCIMIENTO = (3, 6, 12, 24)
# «Vencidos hace poco»: lo que acabó en estos últimos meses. Si nadie ha visto todavía el
# pliego de la renovación, es el cliente más caliente de la lista.
MESES_VENCIDOS = 6
# «Sin fecha de fin»: adjudicaciones de estos últimos años de las que no se sabe ni
# estimar cuándo acaban, porque la fuente no da la duración (o no da ninguna fecha de la
# que partir). No se les inventa una; se listan aparte, de la más antigua a la más
# reciente, que es lo más parecido a «la que antes toca renovar» sin adivinar.
ANIOS_SIN_FECHA = 4
LIMITE_SECCION_PROSPECCION = 100
# «siguiendo» lleva el expediente al apartado «Vencimientos que sigues» de Siguiendo.
ESTADOS_PROSPECCION = ("pendiente", "siguiendo", "descartado")
# Cómo se ordena la ventana: por fecha de fin, o primero lo que mejor encaja (ver
# `matching.encaje_de`) y dentro de eso por fecha. La pantalla abre por encaje.
ORDENES_VENCIMIENTOS = ("fecha", "encaje")


def _expedientes_prospeccion(con: sqlite3.Connection, perfil: str | None,
                             land: str | None = None) -> list[dict]:
    """Un registro por EXPEDIENTE que case con tus perfiles (o con uno), con lo que hace
    falta para prospectar: incumbente, importe, fin y en qué punto está el contacto.

    Por expediente y no por anuncio: un contrato con prórroga publicada son dos anuncios
    con dos fechas de fin, y se le llama una vez. Manda el fin más tardío. Entrando por
    `matches` son unos pocos miles de filas, así que se agrupa en Python.

    El `CROSS JOIN` es lo que obliga a SQLite a entrar por `matches`: con un JOIN normal
    y el `GROUP BY l.id` prefería recorrer las 730.000 licitaciones en orden de id, y la
    pestaña tardaba 17 s en lugar de centésimas.
    """
    filtro, params = ("AND m.perfil = ?", [perfil]) if perfil else ("", [])
    if land:
        filtro += " AND l.land = ?"
        params.append(land)
    filas = con.execute(
        f"""SELECT {_GRUPO} AS clave, l.id, l.objeto, l.organo, l.nif_organo, l.bundesland,
                   l.land,
                   l.fuente, l.url_detalle, l.adjudicatario, l.fecha_adjudicacion,
                   l.duracion_meses, l.fecha_inicio_ejecucion, l.fecha_fin_prevista,
                   {FIN_SQL} AS fecha_fin, {ORIGEN_FIN_SQL} AS fin_origen,
                   {BASE_FIN_SQL} AS fin_base,
                   l.fecha_publicacion, l.expediente, l.cpv, l.tipo_contrato,
                   l.procedimiento, l.descripcion,
                   l.num_ofertas, l.prorroga_texto, l.prorroga_meses,
                   l.organo_telefono, l.organo_email, l.nivel_admin, l.organo_padre,
                   COALESCE(l.importe_adjudicacion, l.importe_referencia) AS importe,
                   group_concat(DISTINCT m.perfil) AS perfil,
                   group_concat(m.motivo, ' || ') AS motivo,
                   COALESCE(r.estado, 'nuevo') AS revision
              FROM matches m
             CROSS JOIN licitaciones l ON l.id = m.licitacion_id
              LEFT JOIN revisiones r ON r.licitacion_id = l.id
             WHERE 1 = 1 {filtro}
             GROUP BY m.licitacion_id""", params).fetchall()

    grupos: dict[str, list[dict]] = {}
    for f in filas:
        grupos.setdefault(f["clave"], []).append(dict(f))
    estados = {f["clave"]: dict(f) for f in con.execute(
        "SELECT clave, estado, nota, actualizado_en, llamar_el FROM prospeccion")}

    salida = []
    for clave, anuncios in grupos.items():
        # El triaje se guarda en todos los anuncios del expediente; con que uno esté
        # descartado, el expediente lo está.
        if any(a["revision"] == "descartado" for a in anuncios):
            continue
        con_fin = [a for a in anuncios if a["fecha_fin"]]
        por_adjudicacion = sorted(
            anuncios, key=lambda a: (a["fecha_adjudicacion"] or "", a["fecha_publicacion"] or "",
                                     a["id"]), reverse=True)
        base = max(con_fin, key=_clave_mejor_fin) if con_fin else por_adjudicacion[0]
        e = dict(base)
        e.pop("revision")
        e.pop("motivo")
        e["clave"] = clave
        # El mejor de sus anuncios: el de adjudicación suele traer solo el título, y el del
        # pliego, los lotes y la descripción.
        e["encaje"] = min((encaje_de(a["objeto"], a["motivo"]) for a in anuncios),
                          key=ORDEN_ENCAJE.__getitem__)
        e["adjudicatario"] = base["adjudicatario"] or next(
            (a["adjudicatario"] for a in por_adjudicacion if a["adjudicatario"]), None)
        for campo_extra in ("num_ofertas", "prorroga_texto", "prorroga_meses",
                            "organo_telefono", "organo_email", "nivel_admin", "organo_padre"):
            if e.get(campo_extra) is None:
                e[campo_extra] = next(
                    (a[campo_extra] for a in por_adjudicacion if a.get(campo_extra) is not None),
                    None,
                )
        e["fecha_adjudicacion"] = por_adjudicacion[0]["fecha_adjudicacion"]
        e["primera_publicacion"] = min(
            (a["fecha_publicacion"] for a in anuncios if a["fecha_publicacion"]), default=None)
        e["perfil"] = ",".join(sorted(
            {p for a in anuncios for p in (a["perfil"] or "").split(",") if p}))
        e["prospeccion"] = estados.get(clave) or {"clave": clave, "estado": "pendiente",
                                                  "nota": None, "actualizado_en": None,
                                                  "llamar_el": None}
        salida.append(e)
    # El incumbente, si es un partner: la renovación se prepara con él, no contra él.
    return anotar_partners(con, salida)


def en_dudosos(e: dict) -> bool:
    """Si un contrato va al apartado de encaje dudoso. Lo que ya has tocado no: seguirlo,
    apuntarle una nota o un día para llamar dice que sí interesa, diga lo que diga la regla."""
    p = e["prospeccion"]
    return (e.get("encaje") == ENCAJE_DUDOSO and p["estado"] != "siguiendo"
            and not p.get("nota") and not p.get("llamar_el"))


def _clave_organo(e: dict) -> str:
    # Por el nombre y no por la USt-IdNr., que solo la rellena la mitad: con ella, un
    # anuncio que la trae y otro que no serían dos Vergabestellen distintas.
    return normalizar(e.get("organo") or "") or e.get("nif_organo") or ""


def _marcar_renovaciones(expedientes: list[dict], dias_minimos: int = 0) -> None:
    """Lo primero que el MISMO órgano ha publicado después, en tus perfiles.

    No se usa para quitar nada de la lista —un órgano con dos contratos distintos en el
    mismo perfil daría falsos «ya renovado»—, sino para decirlo en la tarjeta y que se
    vea de un vistazo si la renovación ya ha salido. Con `dias_minimos`, solo lo publicado
    al menos esos días después: lo de unas semanas más tarde es otro contrato, no la
    renovación de este.
    """
    por_organo: dict[str, list[dict]] = {}
    for e in expedientes:
        if e["primera_publicacion"]:
            por_organo.setdefault(_clave_organo(e), []).append(e)
    for lista in por_organo.values():
        lista.sort(key=lambda e: e["primera_publicacion"])
    for e in expedientes:
        e["renovacion"] = None
        if not e["primera_publicacion"]:
            continue
        perfiles = set(e["perfil"].split(","))
        desde = (date.fromisoformat(e["primera_publicacion"][:10])
                 + timedelta(days=dias_minimos)).isoformat()
        for otro in por_organo.get(_clave_organo(e), []):
            if (otro["primera_publicacion"] > e["primera_publicacion"]
                    and otro["primera_publicacion"][:10] >= desde
                    and perfiles & set(otro["perfil"].split(","))):
                e["renovacion"] = {"id": otro["id"], "objeto": otro["objeto"],
                                   "publicada": otro["primera_publicacion"]}
                break


# Dónde mira el buscador de Vencimientos. Lleva el incumbente y la nota de la llamada,
# que es lo que se busca en una lista de prospección («¿qué le vence a X?», «Marta»).
_CAMPOS_BUSQUEDA_PROSPECCION = ("objeto", "organo", "adjudicatario", "expediente",
                                "descripcion", "cpv")


def _casa_busqueda_prospeccion(e: dict, palabras: list[str]) -> bool:
    """Si el expediente lleva TODAS las palabras buscadas, sin mirar tildes ni mayúsculas,
    en cualquiera de sus campos: «limpieza madrid» casa aunque cada una vaya en uno."""
    texto = _normalizar_busqueda(" ".join(
        [str(e.get(c) or "") for c in _CAMPOS_BUSQUEDA_PROSPECCION]
        + [e["prospeccion"].get("nota") or ""]))
    return all(p in texto for p in palabras)


def vencimientos(con: sqlite3.Connection, *, meses: int = 6, limite: int = 200,
                 perfil: str | None = None, land: str | None = None,
                 ver_descartados: bool = False,
                 q: str | None = None, solo_partners: bool = False, orden: str = "fecha",
                 limite_apartados: int | None = LIMITE_SECCION_PROSPECCION) -> dict:
    """La lista de prospección: contratos ya adjudicados que vencen pronto.

    Es la lista para llamar ANTES de que salga el pliego, cuando el incumbente aún no
    ha renovado. Cuatro apartados:

    - `items`: los que vencen en los próximos `meses`. Con fecha de fin publicada o, si
      la fuente no la da, estimada a partir de la duración (`fin_origen` dice cuál y
      `fin_base` desde qué fecha). Sin duración no hay estimación: van a `sin_fecha`.
    - `vencidos`: los que acabaron en los últimos MESES_VENCIDOS meses.
    - `sin_fecha`: adjudicados en los últimos ANIOS_SIN_FECHA años sin fecha de fin.
    - `dudosos`: los de cualquiera de los tres que entraron solo por términos ambiguos y
      cuyo título no habla de seguridad (ver `matching.encaje_de`). Salen aparte y no
      cuentan en las ventanas: eran 26 de 142, y entre ellos agroturismo y videoasistencia.
      Lo que ya se ha tocado no se aparta nunca (`en_dudosos`).

    `vencidos`, `sin_fecha` y `dudosos` se recortan a `limite_apartados` (None, enteros: la
    exportación los lleva todos).

    Cada uno lleva su estado de prospección (pendiente, siguiendo o descartado). Los
    descartados en la prospección se cuentan pero no se listan, salvo con
    `ver_descartados`.

    `q` filtra los tres apartados y sus recuentos (ver `_casa_busqueda_prospeccion`), y
    `solo_partners` deja los que tiene adjudicados un partner, solo o en UTE. El
    calendario de renovaciones (`por_mes`) no: es la foto del ámbito entero.
    """
    from .. import relicitacion

    if orden not in ORDENES_VENCIMIENTOS:
        raise ValueError(f"Ungültige Sortierung: {orden}. Erlaubt: {', '.join(ORDENES_VENCIMIENTOS)}")
    ambito = Ambito.de(perfil=perfil, land=land)
    expedientes = _expedientes_prospeccion(con, ambito.perfil, ambito.land)
    # Antes de filtrar por texto o por partner: es la foto del ámbito entero.
    por_mes = vencimientos_por_mes(con, ambito, expedientes=expedientes)
    # Las renovaciones se buscan antes de filtrar: «después publicó» tiene que mirar todo
    # lo del órgano, no solo lo que casa con la búsqueda.
    _marcar_renovaciones(expedientes)
    palabras = _normalizar_busqueda(q).split()
    if palabras:
        expedientes = [e for e in expedientes if _casa_busqueda_prospeccion(e, palabras)]
    if solo_partners:
        expedientes = [e for e in expedientes if e["partner"]]
    # Cuándo debería salir el pliego que lo renueva (ver `radar/relicitacion.py`).
    relicitacion.anotar(con, expedientes)

    # Las fronteras las calcula SQLite y no Python, para que sean las mismas fechas que
    # el calendario de renovaciones (`EN_VENTANA`): sumar meses no es trivial en el 31
    # de enero, y dos aritméticas distintas acaban discrepando en un día.
    hoy = con.execute("SELECT date('now')").fetchone()[0]
    ventanas = sorted({*VENTANAS_VENCIMIENTO, int(meses)})
    limites = {m: con.execute("SELECT date('now', ?)", (f"+{m} months",)).fetchone()[0]
               for m in ventanas}
    desde_vencidos = con.execute("SELECT date('now', ?)",
                                 (f"-{MESES_VENCIDOS} months",)).fetchone()[0]
    desde_sin_fecha = con.execute("SELECT date('now', ?)",
                                  (f"-{ANIOS_SIN_FECHA} years",)).fetchone()[0]
    hoy_d = date.fromisoformat(hoy)

    def dias(fin: str) -> int:
        return (date.fromisoformat(fin[:10]) - hoy_d).days

    futuros, vencidos, sin_fecha = [], [], []
    for e in expedientes:
        fin = e["fecha_fin"]
        if fin:
            if fin[:10] >= hoy:
                e["dias_para_vencer"] = dias(fin)
                futuros.append(e)
            elif fin[:10] >= desde_vencidos:
                e["dias_para_vencer"] = dias(fin)
                vencidos.append(e)
        elif e["adjudicatario"] and (e["fecha_adjudicacion"] or e["primera_publicacion"]
                                     or "")[:10] >= desde_sin_fecha:
            sin_fecha.append(e)

    def descartado(e: dict) -> bool:
        return e["prospeccion"]["estado"] == "descartado"

    en_ventana = [e for e in futuros if e["fecha_fin"][:10] <= limites[meses]]
    # Lo descartado en la prospección se cuenta, para poder decir «3 descartados» y
    # ofrecer verlos, pero no se lista.
    ocultos = sum(descartado(e) for e in en_ventana + vencidos + sin_fecha)
    if not ver_descartados:
        futuros = [e for e in futuros if not descartado(e)]
        en_ventana = [e for e in en_ventana if not descartado(e)]
        vencidos = [e for e in vencidos if not descartado(e)]
        sin_fecha = [e for e in sin_fecha if not descartado(e)]

    # Lo que entró de rebote, aparte y fuera de las cuentas.
    dudosos = [e for e in en_ventana + vencidos + sin_fecha if en_dudosos(e)]
    futuros, en_ventana, vencidos, sin_fecha = (
        [e for e in lista if not en_dudosos(e)]
        for lista in (futuros, en_ventana, vencidos, sin_fecha))

    en_ventana.sort(key=lambda e: (ORDEN_ENCAJE[e["encaje"]] if orden == "encaje" else 0,
                                   e["fecha_fin"], -(e["importe"] or 0), e["id"]))
    dudosos.sort(key=lambda e: (e["fecha_fin"] is None, e["fecha_fin"] or "", e["id"]))
    vencidos.sort(key=lambda e: (e["fecha_fin"], e["id"]), reverse=True)
    sin_fecha.sort(key=lambda e: ((e["fecha_adjudicacion"] or e["primera_publicacion"] or ""),
                                  e["id"]))

    return {
        "total": len(en_ventana),
        "importe_total": sum(e["importe"] or 0 for e in en_ventana),
        "meses": meses,
        "perfil": perfil,
        "q": " ".join(palabras) or None,
        "items": en_ventana[:limite],
        # Recuento de cada ventana, para poder comparar de un vistazo sin cambiar de
        # selección una por una. Sale de la misma lista, así que no puede descuadrar.
        "por_ventana": [
            {"meses": m,
             "total": sum(1 for e in futuros if e["fecha_fin"][:10] <= limites[m]),
             "importe": sum(e["importe"] or 0 for e in futuros
                            if e["fecha_fin"][:10] <= limites[m])}
            for m in VENTANAS_VENCIMIENTO
        ],
        "por_mes": por_mes,
        "vencidos": vencidos[:limite_apartados],
        "vencidos_total": len(vencidos),
        "meses_vencidos": MESES_VENCIDOS,
        "sin_fecha": sin_fecha[:limite_apartados],
        "sin_fecha_total": len(sin_fecha),
        "anios_sin_fecha": ANIOS_SIN_FECHA,
        "dudosos": dudosos[:limite_apartados],
        "dudosos_total": len(dudosos),
        "descartados_ocultos": 0 if ver_descartados else ocultos,
    }


def fijar_prospeccion(con: sqlite3.Connection, clave: str, *, estado: str | None = None,
                      nota: str | None = None, llamar_el: str | None = None) -> dict:
    """Apunta en qué punto está la prospección de un expediente.

    `llamar_el` es el día para volver a llamar (AAAA-MM-DD); vacío, lo quita.
    """
    if not clave:
        raise ValueError("Der Schlüssel des Vorgangs fehlt.")
    if estado is not None and estado not in ESTADOS_PROSPECCION:
        raise ValueError(f"Ungültiger Status: {estado}. Erlaubt: {', '.join(ESTADOS_PROSPECCION)}")
    # Cada cambio toca SOLO su columna, en una sola sentencia. Leer la fila y escribirla
    # entera perdía la nota: el servidor atiende cada petición en su hilo, y cambiar el
    # estado justo al terminar de escribir la nota manda las dos a la vez.
    columnas = {k: v for k, v in (("estado", estado), ("nota", nota),
                                  ("llamar_el", llamar_el)) if v is not None}
    if "nota" in columnas:
        columnas["nota"] = columnas["nota"].strip() or None
    if "llamar_el" in columnas:
        dia = columnas["llamar_el"].strip()
        if dia:
            try:
                # Con `strptime`: `fromisoformat` admite más formatos según la versión.
                dia = datetime.strptime(dia, "%Y-%m-%d").date().isoformat()
            except ValueError:
                raise ValueError("Der Tag für den Rückruf muss das Format JJJJ-MM-TT haben.") from None
        columnas["llamar_el"] = dia or None
    if columnas:
        con.execute(
            f"""INSERT INTO prospeccion (clave, estado, nota, llamar_el, actualizado_en)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(clave) DO UPDATE SET
                    {", ".join(f"{c} = excluded.{c}" for c in columnas)},
                    actualizado_en = excluded.actualizado_en""",
            (clave, columnas.get("estado", "pendiente"), columnas.get("nota"),
             columnas.get("llamar_el"), db.ahora()))
        con.commit()
    fila = con.execute("SELECT estado, nota, llamar_el FROM prospeccion WHERE clave = ?",
                       (clave,)).fetchone()
    return {"clave": clave, "estado": fila["estado"] if fila else "pendiente",
            "nota": fila["nota"] if fila else None,
            "llamar_el": fila["llamar_el"] if fila else None}


_NOMBRE_BASE_FIN = {
    "formalizacion": "Vertragsschluss",
    "anuncio_adjudicacion": "Zuschlagsbekanntmachung",
    "publicacion": "Veröffentlichung der Ausschreibung",
}


def _dd_mm_aaaa(iso: str | None) -> str:
    return f"{iso[8:10]}.{iso[5:7]}.{iso[:4]}" if iso and len(iso) >= 10 else ""


def explicar_fin(e: dict) -> str:
    """De dónde sale la fecha de fin de un expediente, en una frase para el Excel."""
    from ..model import _sumar_meses

    fin, origen, dur = e.get("fecha_fin"), e.get("fin_origen"), e.get("duracion_meses")
    if not fin:
        return "Ohne Datum: Die Quelle veröffentlicht keine Vertragslaufzeit"
    meses = f"{round(dur)} {'Monat' if round(dur) == 1 else 'Monate'}" if dur else ""
    if origen == ORIGEN_FIN_PUBLICADA:
        for nombre, base in (("Vertragsbeginn", e.get("fecha_inicio_ejecucion")),
                             ("Zuschlag", e.get("fecha_adjudicacion"))):
            if base and dur and _sumar_meses(base, dur) == fin[:10]:
                return f"{nombre} ({_dd_mm_aaaa(base)}) + {meses}"
        return "Von der Quelle veröffentlicht"
    tipo, _, base = (e.get("fin_base") or "").partition(":")
    texto = f"{_NOMBRE_BASE_FIN.get(tipo, tipo)} ({_dd_mm_aaaa(base)}) + {meses}"
    if origen == ORIGEN_FIN_APROXIMADA:
        texto += (". Liegt um die Dauer des Vergabeverfahrens vor dem echten Vertragsende "
                  "(meist 2–6 Monate)")
    return texto


_ETIQUETA_ORIGEN_FIN = {ORIGEN_FIN_PUBLICADA: "Veröffentlicht", ORIGEN_FIN_ESTIMADA: "Geschätzt",
                        ORIGEN_FIN_APROXIMADA: "Ungefähr"}
_ETIQUETA_ENCAJE = {"claro": "Klar", "posible": "Möglich", "dudoso": "Fraglich"}
_ETIQUETA_SEGUIMIENTO = {"pendiente": "Offen", "siguiendo": "Beobachtet",
                         "descartado": "Verworfen"}


MESES_CALENDARIO_RENOVACIONES = 12
INCUMBENTES_POR_MES = 3


def _filas_vencimientos_por_mes(con, ambito: "Ambito | None", meses: int,
                                expedientes: "list[dict] | None" = None) -> list:
    """Cada expediente que acaba dentro de los próximos `meses`, con su fin (`fin`, el mes;
    `fin_dia`, la fecha) y un incumbente.

    Con tus perfiles sale de los MISMOS expedientes que la lista de Vencimientos, sin los
    de encaje dudoso ni los descartados, que allí van aparte. Tenía su propia consulta y
    la Analítica decía «15 en seis meses» encima de un botón que llevaba a una lista de 9.
    `expedientes` son los de `_expedientes_prospeccion`, si quien llama ya los tiene.

    De una temática del mercado no hay lista ni encaje: se cuenta todo.
    """
    if ambito is None or not ambito.mercado:
        if expedientes is None:
            expedientes = _expedientes_prospeccion(
                con, ambito.perfil if ambito else None, ambito.land if ambito else None)
        hoy, limite = con.execute("SELECT date('now'), date('now', ?)",
                                  (f"+{int(meses)} months",)).fetchone()
        return [
            {"g": e["clave"], "fin": e["fecha_fin"][:7], "fin_dia": e["fecha_fin"][:10],
             "inc": e["adjudicatario"]}
            for e in expedientes
            if e["fecha_fin"] and hoy <= e["fecha_fin"][:10] <= limite
            and e["prospeccion"]["estado"] != "descartado" and not en_dudosos(e)
        ]
    entrada, params = _entrada_expedientes(ambito)
    return [
        {"g": f["g"], "fin": (f["fin_dia"] or "")[:7] or None, "fin_dia": f["fin_dia"],
         "inc": f["inc"]}
        for f in con.execute(
            f"SELECT g, MAX(fin_dia) AS fin_dia, MAX(inc) AS inc FROM ("
            f"  SELECT {_GRUPO} AS g, substr({FIN_SQL}, 1, 10) AS fin_dia,"
            "          l.adjudicatario AS inc"
            f"  {entrada} AND {EN_VENTANA}) GROUP BY g",
            params + [f"+{int(meses)} months"],
        )
    ]


def vencimientos_por_mes(con: sqlite3.Connection, ambito: "Ambito | None" = None,
                         meses: int = MESES_CALENDARIO_RENOVACIONES,
                         expedientes: "list[dict] | None" = None) -> list[dict]:
    """El calendario de renovaciones: cuántos contratos acaban cada uno de los próximos
    meses, y de quién son.

    Uno por EXPEDIENTE, con un solo fin: un contrato con prórroga publicada no vence dos
    veces. Los doce meses salen siempre, también los vacíos, porque un mes sin
    nada que renovar también es una respuesta. Sin suma de importes por el mismo motivo
    que el resto de la Analítica.
    """
    filas = _filas_vencimientos_por_mes(con, ambito, meses, expedientes)
    hoy = date.today()
    calendario = []
    for i in range(meses):
        anio, mes = hoy.year + (hoy.month - 1 + i) // 12, (hoy.month - 1 + i) % 12 + 1
        calendario.append({"mes": f"{anio}-{mes:02d}", "contratos": 0, "_inc": {}})
    por_mes = {c["mes"]: c for c in calendario}
    claves: dict = {}
    for f in filas:
        c = por_mes.get(f["fin"])
        if c is None:
            continue
        c["contratos"] += 1
        if f["inc"]:
            if f["inc"] not in claves:
                claves[f["inc"]] = normalizar_empresa(f["inc"])
            clave = claves[f["inc"]]
            nombre, n = c["_inc"].get(clave, (f["inc"], 0))
            c["_inc"][clave] = (max(nombre, f["inc"], key=len), n + 1)
    for c in calendario:
        orden = sorted(c.pop("_inc").values(), key=lambda x: (-x[1], x[0]))
        c["incumbentes"] = [{"empresa": e, "contratos": n} for e, n in orden[:INCUMBENTES_POR_MES]]
    return calendario
