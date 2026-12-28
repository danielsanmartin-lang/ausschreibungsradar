"""Empresas y organismos: favoritos, el ranking de adjudicatarios y de competencia, los
contratos de una empresa y los motivos de descarte.
"""

from __future__ import annotations

import sqlite3

from .. import categorias, db
from ._comun import (_GRUPO, _entrada_expedientes, _normalizar_busqueda, _palabras_empresa,
                     Ambito, conocida_por, empresas_en, nombre_de_empresa,
                     normalizar_empresa)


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


# De las fuentes, la única que da los números de varias ganadoras en el mismo orden que sus
# nombres. Contrastado con los anuncios de una sola ganadora: aquí cuadran 994 pares de
# 1.019; en TED, 315 de 535. TED manda dos listas y cada una lleva su orden.
FUENTE_EN_ORDEN = "oeffentlichevergabe"


def _emparejar_nifs(adjudicatario: str | None, nif_adjudicatario: str | None,
                    fuente: str | None = None) -> list[tuple[str, str | None]]:
    """Devuelve `[(empresa, nif_o_None), ...]`, con el NIF solo si se sabe de quién es."""
    nombres = empresas_en(adjudicatario)
    nifs = empresas_en(nif_adjudicatario)
    if len(nifs) == len(nombres) and (
            len(nombres) == 1 or (fuente or "").startswith(FUENTE_EN_ORDEN)):
        return list(zip(nombres, nifs))
    return [(n, None) for n in nombres]


def _pares_de(f) -> list[tuple[str, str | None]]:
    """`_emparejar_nifs` de una fila, que puede no traer el NIF o la fuente."""
    columnas = f.keys()
    return _emparejar_nifs(f["adjudicatario"],
                           f["nif_adjudicatario"] if "nif_adjudicatario" in columnas else None,
                           f["fuente"] if "fuente" in columnas else None)


def _primera_palabra(clave: str) -> str:
    return _palabras_empresa(clave).split()[0]


def _nifs_de_cada_una(filas, claves: dict[str, str | None]) -> dict[str, set[str]]:
    """Los NIF de cada razón social normalizada, sin los que se han colado de otra empresa.

    Quien publica a veces escribe el de otra: SVA tiene 169 anuncios y uno lleva el de
    virtual7. Como los NIF juntan empresas, ese uno las sumaba a las dos, y encadenando
    errores así la primera de «Toda la IT» era una empresa croata con los contratos de
    Bechtle, Cancom y otras 150. Un NIF es de la que más lo usa. A otra se le cree si es el
    de la mayoría de sus anuncios —ha cambiado de nombre— o si las dos empiezan igual, como
    las filiales de Bechtle.

    `claves` memoriza `normalizar_empresa` por nombre y se rellena aquí.
    """
    veces: dict[str, dict[str, int]] = {}
    for f in filas:
        for nombre, nif in _pares_de(f):
            if not nif:
                continue
            if nombre not in claves:
                claves[nombre] = normalizar_empresa(nombre)
            if claves[nombre]:
                suyos = veces.setdefault(claves[nombre], {})
                suyos[nif] = suyos.get(nif, 0) + 1
    total = {clave: sum(suyos.values()) for clave, suyos in veces.items()}
    duena: dict[str, tuple] = {}
    for clave, suyos in veces.items():
        for nif, n in suyos.items():
            duena[nif] = max(duena.get(nif, (0,)), (n, n / total[clave], clave))
    return {clave: {nif for nif, n in suyos.items()
                    if duena[nif][2] == clave or 2 * n > total[clave]
                    or _primera_palabra(duena[nif][2]) == _primera_palabra(clave)}
            for clave, suyos in veces.items()}


def _enlazar_por_nif(filas, claves: dict[str, str | None],
                     nifs: dict[str, set[str]] | None = None):
    """Las razones sociales normalizadas que comparten NIF/CIF, unidas: `canonica(clave)`.

    Es transitivo: si «A» y «A (marca B)» comparten un NIF, cuentan como una sola empresa
    aunque la mayoría de los anuncios de cada una no traiga NIF. Lo usan el ranking y la
    ficha de la empresa, que si agruparan distinto darían cifras distintas: la ficha solo
    sumaba los anuncios con el NIF y TAISA tenía 353 expedientes en la lista y 8 en ella.
    `claves` memoriza `normalizar_empresa` por nombre y se rellena aquí. `nifs`: los de
    `_nifs_de_cada_una`, si ya se han calculado.
    """
    if nifs is None:
        nifs = _nifs_de_cada_una(filas, claves)
    nif_a_clave: dict[str, str] = {}
    clave_a_canonica: dict[str, str] = {}

    def canonica(c: str) -> str:
        while clave_a_canonica.get(c, c) != c:
            c = clave_a_canonica[c]
        return c

    for c, suyos in nifs.items():
        for nif in sorted(suyos):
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


def _ranking_empresas(filas, limite: int | None, casa=None) -> tuple[list[dict], int]:
    """Agrupa por empresa —con sus variantes de razón social y NIF/CIF— y ordena.

    Lo comparten la pestaña Adjudicatarios y el bloque «Quién gana» de la Analítica: si
    cada uno agrupara a su manera, la misma empresa saldría con dos cifras distintas.
    Si dos variantes distintas comparten NIF/CIF (`nif_adjudicatario`), se fusionan en la
    misma empresa aunque hayan cambiado de denominación o usen abreviaturas.

    `casa(nombre)`: solo las que tienen alguna razón social que lo cumple. El segundo valor
    es cuántas hay sin ese filtro.
    """
    claves: dict[str, str | None] = {}
    filas_lista = list(filas)
    nifs = _nifs_de_cada_una(filas_lista, claves)
    canonica = _enlazar_por_nif(filas_lista, claves, nifs)

    agrupado: dict[str, dict] = {}
    for f in filas_lista:
        ganadoras = empresas_en(f["adjudicatario"])
        # Con varias ganadoras, el contrato cuenta para cada una y el importe se reparte a
        # partes iguales: la fila no dice cuánto se llevó cada cual, y dárselo entero a
        # todas multiplicaría el mercado.
        importe = (f["importe"] or 0) / len(ganadoras) if ganadoras else 0
        g = f["g"] if "g" in f.keys() else None
        for nombre in ganadoras:
            if nombre not in claves:
                # Memorizado: en toda la IT son decenas de miles de filas y unos pocos
                # miles de nombres, y cada normalización son veinte expresiones regulares.
                claves[nombre] = normalizar_empresa(nombre)
            propia = claves[nombre]
            if not propia:
                continue
            clave = canonica(propia)
            entrada = agrupado.setdefault(
                clave, {"empresa": nombre, "contratos": 0, "importe": 0.0,
                        "organos": set(), "variantes": {}, "nifs": set(), "_importes": {},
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
            entrada["variantes"][nombre] = entrada["variantes"].get(nombre, 0) + 1
            entrada["nifs"] |= nifs.get(propia, set())

    salida = []
    for datos in agrupado.values():
        variantes = datos.pop("variantes")
        if casa and not any(casa(v) for v in variantes):
            continue
        # La variante más larga, que suele ser la razón social completa, salvo una UTE.
        datos["empresa"] = nombre_de_empresa(variantes)
        datos["conocida_por"] = (conocida_por(variantes, datos["empresa"], casa)
                                 if len(variantes) > 1 else None)
        organo_g = datos.pop("_organo_g")
        datos["organos"] = len(datos["organos"] | {o for _, o in organo_g.values() if o})
        datos["nifs"] = sorted(datos["nifs"])
        importes = datos.pop("_importes")
        if importes:
            datos["importe"] = sum(importes.values())
        salida.append(datos)
    salida.sort(key=lambda d: (-d["contratos"], -d["importe"]))
    return salida[:limite], len(agrupado)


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
    busca sin acentos ni mayúsculas, como en Organismos, en todas sus razones sociales y no
    solo en la que se enseña —Cancom sale como «Kapsch BusinessCom GmbH»—, y también en la
    ya normalizada, para que «s2 grupo slu» encuentre «S2 GRUPO SOLUCIONES DE SEGURIDAD,
    S.L.U.». Con cuál ha casado lo dice `conocida_por`. El puesto y las cifras son los del ranking entero:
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
        f"""SELECT {_GRUPO} AS g, l.id, l.fuente, l.fecha_adjudicacion, l.adjudicatario,
                  l.nif_adjudicatario,
                  COALESCE(l.importe_adjudicacion, l.importe_referencia) AS importe,
                  l.organo
             {entrada} AND l.adjudicatario IS NOT NULL""",
        params,
    ).fetchall()
    # Sin tope: el número de anuncios no lo es de empresas. Un acuerdo marco tiene varias, y
    # con ese tope 9 adjudicaciones suizas enseñaban 9 empresas de 19.
    buscado = _normalizar_busqueda(q)
    clave_buscada = normalizar_empresa(q) if buscado else None

    def casa(nombre):
        return buscado in _normalizar_busqueda(nombre) or bool(
            clave_buscada and clave_buscada in (normalizar_empresa(nombre) or ""))

    elegidas, distintas = _ranking_empresas(filas, None, casa if buscado else None)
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
