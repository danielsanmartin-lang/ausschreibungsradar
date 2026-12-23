"""Empresas y organismos: favoritos, el ranking de adjudicatarios y de competencia, los
contratos de una empresa y los motivos de descarte.
"""

from __future__ import annotations

import sqlite3

from .. import categorias, db
from ._comun import (_GRUPO, _entrada_expedientes, _normalizar_busqueda, Ambito, empresas_en,
                     nombre_de_empresa, normalizar_empresa)


# --- Favoritos ----------------------------------------------------------------------
#
# Empresas y organismos que se quieren tener a mano. Van en la base, como el triaje: son
# decisiones de quien usa la herramienta y tienen que sobrevivir a reinstalar la app.


TIPOS_FAVORITO = ("empresa", "organismo")


def clave_favorito(tipo: str, nombre: str | None) -> str | None:
    if tipo == "empresa":
        return normalizar_empresa(nombre)
    return (nombre or "").strip() or None


def favoritos(con: sqlite3.Connection) -> dict:
    """Los favoritos de cada tipo, por orden alfabético, que es como se buscan."""
    salida: dict = {t: [] for t in TIPOS_FAVORITO}
    for f in con.execute(
            "SELECT tipo, clave, nombre FROM favoritos ORDER BY nombre COLLATE NOCASE"):
        salida[f["tipo"]].append({"nombre": f["nombre"], "clave": f["clave"]})
    return salida


def claves_favoritas(con: sqlite3.Connection, tipo: str) -> set[str]:
    return {f[0] for f in con.execute("SELECT clave FROM favoritos WHERE tipo = ?", (tipo,))}


def fijar_favorito(con: sqlite3.Connection, tipo: str, nombre: str, favorito: bool) -> dict:
    """Añade o quita un favorito. Devuelve todos, para repintar los botones de una vez."""
    if tipo not in TIPOS_FAVORITO:
        raise ValueError(f"Ungültiger Typ: {tipo}. Erlaubt: {', '.join(TIPOS_FAVORITO)}")
    clave = clave_favorito(tipo, nombre)
    if not clave:
        raise ValueError("Der Name fehlt.")
    if favorito:
        con.execute(
            """INSERT INTO favoritos (tipo, clave, nombre, creado_en) VALUES (?, ?, ?, ?)
               ON CONFLICT(tipo, clave) DO UPDATE SET nombre = excluded.nombre""",
            (tipo, clave, nombre.strip(), db.ahora()))
    else:
        con.execute("DELETE FROM favoritos WHERE tipo = ? AND clave = ?", (tipo, clave))
    con.commit()
    return favoritos(con)


# --- Partners -----------------------------------------------------------------------
#
# Marcados a mano: no hay de dónde sacarlos. Fuera se les conoce por el nombre comercial
# y aquí salen por la razón social, y muchos no ganan nada que se vea en la base: quien
# los conoce es quien los marca.


def partners(con: sqlite3.Connection) -> list[dict]:
    """Los partners por orden alfabético, como los favoritos."""
    return [{"nombre": f["nombre"], "clave": f["clave"]} for f in con.execute(
        "SELECT clave, nombre FROM partners ORDER BY nombre COLLATE NOCASE")]


def fijar_partner(con: sqlite3.Connection, nombre: str, partner: bool) -> list[dict]:
    """Marca o desmarca una empresa como partner. Devuelve todos, para repintar."""
    clave = normalizar_empresa(nombre)
    if not clave:
        raise ValueError("Der Name fehlt.")
    if partner:
        con.execute(
            """INSERT INTO partners (clave, nombre, creado_en) VALUES (?, ?, ?)
               ON CONFLICT(clave) DO UPDATE SET nombre = excluded.nombre""",
            (clave, nombre.strip(), db.ahora()))
    else:
        con.execute("DELETE FROM partners WHERE clave = ?", (clave,))
    con.commit()
    return partners(con)


def _fichas_del_ambito(ambito: Ambito | None) -> tuple[str, list]:
    """Las fichas sobre las que se hace el ranking, una vez cada una.

    Sin ámbito son las que casan con algún perfil, como fue siempre la pestaña. Se
    deduplica aquí y no con un `GROUP BY l.id` sobre el cruce porque, además, es lo que
    decide por dónde entra la consulta (ver `competencia`).
    """
    if ambito in (None, Ambito()):
        return "SELECT DISTINCT licitacion_id AS lid FROM matches", []
    sub, params = ambito.fichas()
    return f"SELECT lid FROM ({sub})", params


def _emparejar_nifs(adjudicatario: str | None, nif_adjudicatario: str | None) -> list[tuple[str, str | None]]:
    """Devuelve `[(empresa, nif_o_None), ...]` emparejando nombres y NIFs cuando cuadran."""
    nombres = empresas_en(adjudicatario)
    if not nombres:
        return []
    nifs = empresas_en(nif_adjudicatario) if nif_adjudicatario else []
    if len(nifs) == len(nombres):
        return list(zip(nombres, nifs))
    if len(nombres) == 1 and len(nifs) == 1:
        return [(nombres[0], nifs[0])]
    return [(n, None) for n in nombres]


def _enlazar_por_nif(filas, claves: dict[str, str | None]):
    """Las razones sociales normalizadas que comparten NIF/CIF, unidas: `canonica(clave)`.

    Es transitivo: si «A» y «A (marca B)» comparten un NIF, cuentan como una sola empresa
    aunque la mayoría de los anuncios de cada una no traiga NIF. Lo usan el ranking y la
    ficha de la empresa, que si agruparan distinto darían cifras distintas: la ficha solo
    sumaba los anuncios con el NIF y TAISA tenía 353 expedientes en la lista y 8 en ella.
    `claves` memoriza `normalizar_empresa` por nombre y se rellena aquí.
    """
    nif_a_clave: dict[str, str] = {}
    clave_a_canonica: dict[str, str] = {}

    def canonica(c: str) -> str:
        while clave_a_canonica.get(c, c) != c:
            c = clave_a_canonica[c]
        return c

    for f in filas:
        nif_raw = f["nif_adjudicatario"] if "nif_adjudicatario" in f.keys() else None
        if not nif_raw:
            continue
        for nombre, nif in _emparejar_nifs(f["adjudicatario"], nif_raw):
            if not nif:
                continue
            if nombre not in claves:
                claves[nombre] = normalizar_empresa(nombre)
            c = claves[nombre]
            if not c:
                continue
            prev = nif_a_clave.get(nif)
            if prev is None:
                nif_a_clave[nif] = c
            else:
                cp, cc = canonica(prev), canonica(c)
                if cp != cc:
                    # Preferimos la clave más larga como representante canónico.
                    ganador, perdedor = (cp, cc) if len(cp) >= len(cc) else (cc, cp)
                    clave_a_canonica[perdedor] = ganador
    return canonica


def _ranking_empresas(filas, limite: int | None) -> tuple[list[dict], int]:
    """Agrupa por empresa —con sus variantes de razón social y NIF/CIF— y ordena.

    Lo comparten la pestaña Adjudicatarios y el bloque «Quién gana» de la Analítica: si
    cada uno agrupara a su manera, la misma empresa saldría con dos cifras distintas.
    Si dos variantes distintas comparten NIF/CIF (`nif_adjudicatario`), se fusionan en la
    misma empresa aunque hayan cambiado de denominación o usen abreviaturas.
    """
    claves: dict[str, str | None] = {}
    filas_lista = list(filas)
    canonica = _enlazar_por_nif(filas_lista, claves)

    agrupado: dict[str, dict] = {}
    for f in filas_lista:
        nif_raw = f["nif_adjudicatario"] if "nif_adjudicatario" in f.keys() else None
        pares = _emparejar_nifs(f["adjudicatario"], nif_raw)
        # Con varias ganadoras, el contrato cuenta para cada una y el importe se reparte a
        # partes iguales: la fila no dice cuánto se llevó cada cual, y dárselo entero a
        # todas multiplicaría el mercado.
        importe = (f["importe"] or 0) / len(pares) if pares else 0
        g = f["g"] if "g" in f.keys() else None
        for nombre, nif in pares:
            if nombre not in claves:
                # Memorizado: en toda la IT son decenas de miles de filas y unos pocos
                # miles de nombres, y cada normalización son veinte expresiones regulares.
                claves[nombre] = normalizar_empresa(nombre)
            clave = claves[nombre]
            if not clave:
                continue
            clave = canonica(clave)
            entrada = agrupado.setdefault(
                clave, {"empresa": nombre, "contratos": 0, "importe": 0.0,
                        "organos": set(), "variantes": set(), "nifs": set(), "_importes": {},
                        "_organo_g": {}}
            )
            if g is None:
                entrada["contratos"] += 1
                entrada["importe"] += importe
            else:
                # Por expediente: un contrato de ocho lotes ganados por la misma empresa
                # es UN contrato, y su importe es el mayor publicado, no la suma de
                # anuncios.
                previo = entrada["_importes"].get(g)
                if previo is None:
                    entrada["contratos"] += 1
                entrada["_importes"][g] = max(previo or 0, importe)
            if g is None:
                if f["organo"]:
                    entrada["organos"].add(f["organo"])
            else:
                # Por expediente, el órgano de su adjudicación más reciente, como la ficha
                # de la empresa: sus anuncios pueden traer el nombre escrito de dos formas
                # y contarían como dos organismos.
                orden = (f["fecha_adjudicacion"] or "", f["id"]) if "id" in f.keys() else ("", 0)
                previo_o = entrada["_organo_g"].get(g)
                if previo_o is None or orden > previo_o[0]:
                    entrada["_organo_g"][g] = (orden, f["organo"])
            entrada["variantes"].add(nombre)
            if nif:
                entrada["nifs"].add(nif)

    salida = []
    for datos in agrupado.values():
        # La variante más larga, que suele ser la razón social completa, salvo una UTE.
        datos["empresa"] = nombre_de_empresa(datos["variantes"])
        organo_g = datos.pop("_organo_g")
        datos["organos"] = len(datos["organos"] | {o for _, o in organo_g.values() if o})
        datos["nifs"] = sorted(datos["nifs"])
        importes = datos.pop("_importes")
        if importes:
            datos["importe"] = sum(importes.values())
        datos.pop("variantes")
        salida.append(datos)
    salida.sort(key=lambda d: (-d["contratos"], -d["importe"]))
    return salida[:limite], len(salida)


def competencia(con: sqlite3.Connection, *, ambito: Ambito | None = None,
                limite: int = 20) -> list[dict]:
    """Quién se está llevando estos contratos y por cuánto.

    Sale gratis del historial y probablemente vale más que las alertas de lo nuevo:
    dice contra quién se compite, a qué precios y en qué organismos.

    En la aplicación esto es la pestaña «Adjudicatarios» (`/api/adjudicatarios`); el
    nombre de aquí se quedó del original y no lo ve nadie desde fuera. Con `ambito` se
    mira un perfil concreto o una temática del mercado en lugar de todos los perfiles.
    """
    return adjudicatarios(con, ambito=ambito, limite=limite)["items"]


# Buscando, con menos de estas empresas en el ámbito elegido se mira también en «Toda la
# IT», y de allí se enseñan como mucho LIMITE_OTRO_AMBITO. Con más, lo buscado ya está.
UMBRAL_BUSCAR_FUERA = 5
LIMITE_OTRO_AMBITO = 5


def adjudicatarios(con: sqlite3.Connection, *, ambito: Ambito | None = None,
                   q: str | None = None, limite: int = 20,
                   buscar_fuera: bool = True) -> dict:
    """El ranking de `competencia`, con buscador y con cuántas empresas hay.

    La pestaña Organismos tenía buscador y Adjudicatarios no, y el ranking enseña las
    treinta primeras: una empresa con dos contratos no había forma de encontrarla. Se
    busca sin acentos ni mayúsculas, como en Organismos, sobre el nombre que se enseña
    y sobre la razón social ya normalizada, para que «s2 grupo slu» encuentre «S2 GRUPO
    SOLUCIONES DE SEGURIDAD, S.L.U.». El puesto y las cifras son los del ranking entero:
    buscar filtra, no recalcula.

    Si lo buscado sale poco o nada en el ámbito elegido, se busca también en «Toda la IT»
    y lo que solo está allí va en `otro_ambito` (`total`: cuántas). El ámbito por defecto
    son tus perfiles, y una empresa que gana sobre todo fuera de ellos parecía no existir:
    «TRC» traía TRC BAT y una UTE de un CSIRT, y no TRC Informática, con 111
    adjudicaciones de IT. Sin nada en ninguno de los dos, `otro_ambito` va igual, con
    `total` 0, para poder decirlo. Solo con pocos resultados, porque cuesta un segundo; y
    en toda la base no se busca: son 17 s, y lo que no es IT no es competencia.
    """
    # Entra por `_entrada_expedientes`, la de la ficha de la empresa y del «Quién gana» de
    # la Analítica, y cuenta EXPEDIENTES (`g`). Antes contaba anuncios y no quitaba lo
    # descartado: un expediente con un anuncio por lote salía aquí como varios
    # contratos, y S2 Grupo tenía 11 en la lista y 8 al abrir su ficha. Esa entrada
    # deduplica la licitación que casa con dos perfiles y parte de `matches`, no de las
    # cientos de miles de filas de `licitaciones` (4,6 s -> 0,03 s, ver `contratos_de`).
    entrada, params = _entrada_expedientes(ambito)
    filas = con.execute(
        f"""SELECT {_GRUPO} AS g, l.id, l.fecha_adjudicacion, l.adjudicatario,
                  l.nif_adjudicatario,
                  COALESCE(l.importe_adjudicacion, l.importe_referencia) AS importe,
                  l.organo
             {entrada} AND l.adjudicatario IS NOT NULL""",
        params,
    ).fetchall()
    # Sin tope: el número de anuncios no lo es de empresas. Un acuerdo marco tiene varias, y
    # con ese tope 9 adjudicaciones suizas enseñaban 9 empresas de 19.
    todas, distintas = _ranking_empresas(filas, None)
    buscado = _normalizar_busqueda(q)
    clave_buscada = normalizar_empresa(q) if buscado else None
    elegidas = [
        e for e in todas
        if not buscado or buscado in _normalizar_busqueda(e["empresa"])
        or (clave_buscada and clave_buscada in (normalizar_empresa(e["empresa"]) or ""))
    ]
    salida = {"total": len(elegidas), "distintos": distintas, "items": elegidas[:limite]}
    en_toda_la_it = ambito is not None and ambito.categoria == categorias.TODA_LA_IT
    if (buscado and buscar_fuera and not en_toda_la_it
            and len(elegidas) < UMBRAL_BUSCAR_FUERA):
        it = Ambito.de(categoria=categorias.TODA_LA_IT, land=ambito.land if ambito else None)
        # Todas las que casan, no las primeras: hay que quitar las que ya salen aquí.
        fuera = adjudicatarios(con, ambito=it, q=q, limite=10_000,
                               buscar_fuera=False)["items"]
        aqui = {normalizar_empresa(e["empresa"]) for e in elegidas}
        solo_fuera = [e for e in fuera if normalizar_empresa(e["empresa"]) not in aqui]
        if solo_fuera or not elegidas:
            salida["otro_ambito"] = {"categoria": categorias.TODA_LA_IT,
                                     "nombre": it.etiqueta, "total": len(solo_fuera),
                                     "items": solo_fuera[:LIMITE_OTRO_AMBITO]}
    return salida


def contratos_de(con: sqlite3.Connection, empresa: str, *,
                 ambito: Ambito | None = None, limite: int = 60) -> list[dict]:
    """Contratos de un adjudicatario, agrupando sus variantes de razón social.

    El filtro fino tiene que hacerse en Python porque la agrupación de razones
    sociales no se puede expresar en SQL. Traer las 99.000 filas adjudicadas de la
    tabla entera para descartarlas aquí tardaba 2,2 segundos; entrando por
    `matches` —o por `categorias`, con una temática— baja a milisegundos, porque son
    unos cientos de filas.

    Se probó además a acotar con un `LIKE` sobre el nombre, y era un error: el LIKE
    va contra la columna sin normalizar, que lleva acentos ("INFORMACIÓN"), mientras
    el término salía de la clave ya normalizada. Perdía variantes de la misma
    empresa y el desglose no cuadraba con el ranking.
    """
    clave = normalizar_empresa(empresa)
    if not clave:
        return []

    sub, params = _fichas_del_ambito(ambito)
    filas = con.execute(
        f"""SELECT l.id, l.objeto, l.organo, l.adjudicatario, l.fecha_adjudicacion,
                  l.fecha_fin_prevista, l.url_detalle,
                  COALESCE(l.importe_adjudicacion, l.importe_referencia) AS importe
             FROM licitaciones l
            WHERE l.adjudicatario IS NOT NULL
              AND l.id IN ({sub})
            ORDER BY l.fecha_adjudicacion DESC, l.id ASC""",
        params,
    ).fetchall()
    salida = [dict(f) for f in filas
              if any(normalizar_empresa(p) == clave for p in empresas_en(f["adjudicatario"]))]
    return salida[:limite]


def motivos_descarte(con: sqlite3.Connection) -> list[dict]:
    """Por qué se descarta, para afinar los perfiles con datos en vez de a ojo.

    Cuenta expedientes, como el resto de la aplicación. El triaje se guarda en todos
    los anuncios del expediente (ver `db.ids_del_grupo`), así que contar filas de
    `revisiones` diría "4 descartadas por importe bajo" donde hubo una sola decisión
    sobre una licitación con cuatro anuncios.
    """
    return [
        dict(f)
        for f in con.execute(
            f"""SELECT motivo, COUNT(*) AS total FROM (
                    SELECT COALESCE(r.motivo_descarte, '(ohne Grund)') AS motivo,
                           {_GRUPO} AS g
                      FROM revisiones r
                      JOIN licitaciones l ON l.id = r.licitacion_id
                     WHERE r.estado = 'descartado'
                     GROUP BY g, motivo
                )
                GROUP BY motivo ORDER BY total DESC"""
        )
    ]
