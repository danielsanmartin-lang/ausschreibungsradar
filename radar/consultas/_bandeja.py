"""La Bandeja: sus filtros (también los de «Más filtros»), la lista y sus contadores, las
fichas que llegaron cerradas, «Limpiar lo sin revisar» y el historial de un expediente.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date

from .. import db, enlaces, paises
from ..model import (ESTADO_ADJUDICADA, ESTADO_EVALUACION, ESTADO_FORMALIZADA,
                     ESTADO_PREVIO, ESTADO_PUBLICADA, ESTADO_RESUELTA, ESTADOS_VIVOS)
from ._comun import (nombre_de_empresa, _CERRADOS_SQL, _codigos_cpv, _condicion_viva, _DESDE_BANDEJA,
                     _dias_desde, _dias_restantes, _divisiones_cpv, _ENTRADA_BANDEJA,
                     _entrada_expedientes, _firma_de_la_base, _GRUPO, _marca_visita,
                     _MEMO_FICHAS, _MEMO_FICHAS_MAXIMO, _nombre_procedimiento,
                     _normalizar_busqueda, _PLAZO_SIN_VENCER, _SEPARADORES_EMPRESAS,
                     _VISIBLE, Ambito, CPV_DEL_PRODUCTO, DIAS_NUEVA, DIVISIONES_CPV,
                     ESTADOS_CERRADOS, ESTADOS_PROTEGIDOS, anotar_partners, claves_partner,
                     normalizar_empresa, ORDEN_POR_DEFECTO, ORDENES, partner_de)


_RE_PALABRA = re.compile(r"\w+", re.UNICODE)
_RE_TOKENS_FTS = re.compile(r'-?"[^"]*"|\S+')


def consulta_fts(texto: str | None) -> str | None:
    """Lo escrito en la caja de búsqueda, convertido en una consulta FTS5 que no falla.

    Tolera códigos de expediente con guiones/barras/puntos («EXP-2024/001», «e.V.»,
    «ciber-seguridad»), comillas sin cerrar y símbolos sueltos sin lanzar errores de
    sintaxis, a la vez que admite operadores útiles:

    - Frase exacta entre comillas cerradas: `"seguridad gestionada"` -> `"seguridad gestionada"`
    - Alternativa explícita `OR`: `phishing OR smishing` -> `"phishing"* OR "smishing"*`
    - Exclusión con guion delante (si hay al menos un término positivo):
      `ciberseguridad -limpieza` -> `"ciberseguridad"* NOT "limpieza"*`
    - Trozos normales con signos internos (`EXP-2024/001`): frase con prefijo `"EXP 2024 001"*`
    """
    if not texto:
        return None
    tokens = _RE_TOKENS_FTS.findall(texto)
    # Secuencia estructurada de elementos: ("OR",) o ("TERM", expr) o ("NOT", expr).
    elementos: list[tuple[str, str]] = []
    for tok in tokens:
        if tok == "OR":
            elementos.append(("OR", "OR"))
            continue
        if tok in ("AND", "NOT"):
            # Palabras reservadas de FTS5 sin sentido como operador explícito aquí:
            # se tratan como literales solo si no son ruido; si alguien escribe
            # «ciber AND datos», `AND` es implícito en FTS5 así que ignorarlo funciona mejor.
            continue
        es_neg = tok.startswith("-") and len(tok) > 1
        cuerpo = tok[1:] if es_neg else tok
        es_frase_exacta = len(cuerpo) >= 2 and cuerpo.startswith('"') and cuerpo.endswith('"')
        palabras = _RE_PALABRA.findall(cuerpo)
        if not palabras:
            continue
        expr = '"' + " ".join(palabras) + ('"' if es_frase_exacta else '"*')
        elementos.append(("NOT" if es_neg else "TERM", expr))

    if not any(tipo == "TERM" for tipo, _ in elementos):
        # Si solo había negaciones (p. ej. «-algo» suelto), FTS5 no permite NOT sin
        # término positivo: lo tratamos como búsqueda literal de «algo».
        positivos = [expr for tipo, expr in elementos if tipo == "NOT"]
        return " ".join(positivos) or None

    salida: list[str] = []
    positivos_vistos = False
    pendientes_not: list[str] = []
    i = 0
    while i < len(elementos):
        tipo, expr = elementos[i]
        if tipo == "OR":
            # `OR` solo tiene sentido entre dos términos positivos.
            if salida and salida[-1] != "OR":
                # Busca si viene otro TERM a continuación (no fin ni otro OR ni NOT).
                if i + 1 < len(elementos) and elementos[i + 1][0] == "TERM":
                    salida.append("OR")
        elif tipo == "TERM":
            salida.append(expr)
            positivos_vistos = True
        elif tipo == "NOT":
            if positivos_vistos:
                salida.append(f"NOT {expr}")
            else:
                pendientes_not.append(expr)
        i += 1
    for expr in pendientes_not:
        salida.append(f"NOT {expr}")
    return " ".join(salida) or None


# --- Dudosas -------------------------------------------------------------------------
#
# Lo que entró seguramente de rebote (`matches.dudosa`, ver `matching._es_dudosa`) sale en
# la Bandeja agrupado al final. Se decide por EXPEDIENTE y sin mirar los filtros: con que
# un anuncio o un perfil lo dé por bueno, lo es, y no cambia de grupo al filtrar. Tampoco
# lo es lo que ya se ha tocado —seguirlo, descartarlo, una nota—: eso ya lo ha decidido
# alguien. «Vista» no cuenta, que es lo que pone «Ungeprüfte aufräumen».
#
# No resta de ninguna cifra: los contadores, «57 de 668» y lo que se abre desde la Analítica
# cuentan los dos grupos, y la pantalla dice cuántas hay en el segundo.
DUDOSAS_APARTE = "aparte"  # la lista, sin ellas; el total, con ellas
DUDOSAS_SOLO = "solo"
_DUDOSAS_SIN = "sin"

_ES_DUDOSA = f"""{_GRUPO} NOT IN (
        SELECT {_GRUPO} FROM matches m CROSS JOIN licitaciones l ON l.id = m.licitacion_id
         WHERE m.dudosa = 0
        UNION
        SELECT {_GRUPO} FROM revisiones r CROSS JOIN licitaciones l ON l.id = r.licitacion_id
         WHERE r.estado NOT IN ('nuevo', 'vista') OR COALESCE(r.notas, '') != ''
            OR COALESCE(r.asignado_a, '') != '')"""


def _condiciones(
    con: sqlite3.Connection,
    *,
    perfil: str | None = None,
    estado_revision: str | None = None,
    solo_vivas: bool = True,
    cierran_en_dias: int | None = None,
    bundesland: str | None = None,
    land: str | None = None,
    fuente: str | None = None,
    importe_min: float | None = None,
    busqueda: str | None = None,
    solo_novedades: bool = False,
    con_plazo: bool = False,
    sin_vencidas: bool = False,
    solo_casan: bool = False,
    puntuacion_min: float | None = None,
    cerradas: bool = False,
    fase: str | None = None,
    organo: str | None = None,
    empresa: str | None = None,
    cpv: str | None = None,
    procedimiento: str | None = None,
    publicada_desde: str | None = None,
    publicada_hasta: str | None = None,
    importe_max: float | None = None,
    sda: str | None = None,
    nivel_admin: str | None = None,
    partner: bool = False,
    por_lote: bool = False,
    dudosas: str | None = None,
) -> tuple[list[str], list]:
    """Construye el WHERE de la bandeja. Lo comparten la lista y los contadores.

    Los siete últimos son los de «Más filtros» (ver `_condiciones_mas_filtros`).

    Los cuatro últimos son los de «Qué tengo de verdad hoy» (Analítica): cada cifra y
    cada tramo de su barra llevan a la bandeja con exactamente esas fichas, y para que
    el número cuadre se calculan con la misma entrada que el bloque
    (`_entrada_expedientes`), no con una parecida. `solo_casan` deja fuera lo que sigues
    sin que case ya con ningún perfil, que el bloque no cuenta.

    Está extraído a propósito: los contadores de la cabecera tenían sus propias
    consultas y acabaron contando otra cosa que la lista (decían 945 sin revisar
    donde la lista mostraba 57). Con un solo sitio donde se deciden los filtros,
    no pueden volver a divergir.
    """
    where = ["1=1"]
    params: list = []

    if perfil:
        where.append("m.perfil = ?")
        params.append(perfil)
    if estado_revision:
        where.append("COALESCE(r.estado, 'nuevo') = ?")
        params.append(estado_revision)
    else:
        # Por defecto, lo descartado no estorba.
        where.append("COALESCE(r.estado, 'nuevo') != 'descartado'")
    if solo_vivas:
        # "Abierta" son dos condiciones, no una: que el estado siga vivo Y que el
        # plazo no haya pasado. Hay licitaciones catalanas en estado "publicada"
        # con fecha límite de hace cuatro años; filtrar solo por estado las colaba. Y
        # lo que no publica fecha límite caduca a los DIAS_ABIERTA_SIN_PLAZO.
        marcas = ", ".join("?" * len(ESTADOS_VIVOS))
        where.append(f"l.estado IN ({marcas})")
        params.extend(sorted(ESTADOS_VIVOS))
        where.append(_PLAZO_SIN_VENCER)
    if cierran_en_dias is not None:
        where.append(
            "substr(l.fecha_limite_presentacion, 1, 10) "
            "BETWEEN date('now') AND date('now', ?)"
        )
        params.append(f"+{int(cierran_en_dias)} day")
    if con_plazo:
        # «Ocultar sin plazo»: lo que no publica fecha límite no se puede preparar con
        # calendario, y en una base real son casi la cuarta parte de lo sin revisar.
        where.append("l.fecha_limite_presentacion IS NOT NULL")
    if sin_vencidas:
        # La mitad del plazo de `solo_vivas`, sin la del estado: lo que publica fecha y ya
        # la ha pasado fuera, y lo que no publica fecha se queda mientras no tenga más de
        # DIAS_ABIERTA_SIN_PLAZO. Es lo que cuenta el contador «sin vencer», que con lo
        # vencido decía 412 donde había 101 que todavía se podían mirar.
        where.append(_PLAZO_SIN_VENCER)
    if bundesland:
        where.append("l.bundesland = ?")
        params.append(bundesland)
    # Un país que no existe es un error y no «sin resultados»: lo dice quien valida.
    if paises.validar(land):
        where.append("l.land = ?")
        params.append(land)
    if fuente:
        # Exacta: `oeffentlichevergabe` es el principio de `oeffentlichevergabe:markterkundung`,
        # y son dos opciones distintas del desplegable, cada una con su cifra.
        where.append("l.fuente = ?")
        params.append(fuente)
    importe = _IMPORTE_POR_LOTE if por_lote else "l.importe_referencia"
    if importe_min:
        where.append(f"{importe} >= ?")
        params.append(importe_min)
    consulta = consulta_fts(busqueda)
    if consulta:
        where.append(
            "l.id IN (SELECT rowid FROM licitaciones_fts WHERE licitaciones_fts MATCH ?)"
        )
        params.append(consulta)
    if solo_novedades:
        marca = _marca_visita(con)
        if marca is not None:
            where.append("l.id > ?")
            params.append(marca)
    if solo_casan:
        where.append("m.licitacion_id IS NOT NULL")
    if dudosas == DUDOSAS_SOLO:
        where.append(_ES_DUDOSA)
    elif dudosas == _DUDOSAS_SIN:
        where.append(f"NOT ({_ES_DUDOSA})")
    elif dudosas:
        raise ValueError(f"dudosas muss '{DUDOSAS_APARTE}' oder '{DUDOSAS_SOLO}' sein.")
    if puntuacion_min is not None:
        # Estricto, como `lista_corta` en la cartera: «más de 5,0».
        where.append("m.puntuacion > ?")
        params.append(float(puntuacion_min))
    if cerradas or fase:
        # Por expediente, no por anuncio: el subquery tiene su propio `l` y devuelve los
        # grupos que cumplen; fuera solo se mira si el de la fila está entre ellos.
        entrada, p_entrada = _entrada_expedientes(Ambito.de(perfil=perfil))
        if cerradas:
            # Ningún anuncio del expediente está en plazo: es «coincidencias» menos «con
            # plazo abierto», con las mismas dos condiciones (`_condicion_viva`).
            viva, p_viva = _condicion_viva()
            where.append(f"{_GRUPO} NOT IN (SELECT {_GRUPO} {entrada} AND {viva})")
            params.extend(p_entrada + p_viva)
        if fase:
            # El estado del anuncio más reciente del expediente: el de la barra.
            cond, p_fase = _condicion_fase(fase)
            where.append(
                f"{_GRUPO} IN (SELECT g FROM ("
                f"  SELECT {_GRUPO} AS g, l.estado AS estado,"
                f"         ROW_NUMBER() OVER (PARTITION BY {_GRUPO}"
                f"                             ORDER BY l.estado = '{ESTADO_PREVIO}',"
                "                                      l.fecha_publicacion DESC, l.id DESC) AS rn"
                f"  {entrada}) WHERE rn = 1 AND {cond})")
            params.extend(p_entrada + p_fase)

    _condiciones_mas_filtros(
        con, where, params, organo=organo, empresa=empresa, cpv=cpv,
        procedimiento=procedimiento, publicada_desde=publicada_desde,
        publicada_hasta=publicada_hasta, importe_max=importe_max, sda=sda,
        nivel_admin=nivel_admin, partner=partner, importe=importe)
    return where, params


# --- «Más filtros» de la Bandeja ----------------------------------------------------
#
# Organismo, empresa, CPV, procedimiento, fechas, importe máximo y fuente. Lo que entra en
# la Bandeja es poco —en la base real, 548 anuncios con 255 órganos y 283 empresas—, así
# que los nombres se resuelven en Python sobre los que hay y viajan a SQLite como una
# lista JSON (`json_each`): una sola variable, sin el tope de 999 de los SQLite viejos.


# El nombre de cada fuente en el desplegable. Las que no están aquí salen con su clave.
FUENTES_BANDEJA = {
    "oeffentlichevergabe": "Bekanntmachungsservice",
    "oeffentlichevergabe:markterkundung": "Markterkundungen",
    "ted": "TED",
    **paises.NOMBRES_VECINOS,
}


def _valores_de_la_bandeja(con, columna: str) -> list[str]:
    """Los valores distintos de una columna entre lo que puede salir en la Bandeja."""
    return [f[0] for f in con.execute(
        f"SELECT DISTINCT l.{columna} FROM licitaciones l"
        f" WHERE {_ENTRADA_BANDEJA} AND l.{columna} IS NOT NULL")]


def _organos_que_casan(con, texto: str) -> list[str]:
    """Los órganos cuyo nombre contiene el texto, sin mirar tildes ni mayúsculas: con
    «diputación foral de bizkaia» salen todos sus firmantes."""
    buscado = _normalizar_busqueda(texto)
    return [o for o in _valores_de_la_bandeja(con, "organo")
            if buscado in _normalizar_busqueda(o)]


def _empresas_que_casan(con, texto: str) -> list[str]:
    """Las razones sociales de una empresa: las que contienen el texto, o cuya razón
    social normalizada (`normalizar_empresa`, la de las fichas y el ranking) contiene la
    de lo escrito. «S2 Grupo» trae sus tres variantes."""
    buscado = _normalizar_busqueda(texto)
    clave = normalizar_empresa(texto)
    salida = []
    for nombre in _valores_de_la_bandeja(con, "adjudicatario"):
        if buscado in _normalizar_busqueda(nombre):
            salida.append(nombre)
        elif clave and clave in (normalizar_empresa(nombre) or ""):
            salida.append(nombre)
    return salida


def _empresas_partner(con) -> list[str]:
    """Las adjudicatarias de la Bandeja que son un partner o una UTE con uno dentro."""
    partners = claves_partner(con)
    claves: dict = {}
    return [n for n in _valores_de_la_bandeja(con, "adjudicatario")
            if partner_de(n, partners, claves)]


def _procedimientos_crudos(con, nombre: str) -> list[str]:
    """Los valores tal como los publica la fuente que se pintan como `nombre`:
    «Offenes Verfahren» trae también «Open»."""
    return [p for p in _valores_de_la_bandeja(con, "procedimiento")
            if _nombre_procedimiento(p) == nombre]


def _en_lista(where: list, params: list, columna: str, valores: list) -> None:
    if not valores:
        # Nada casa con lo escrito: lista vacía, que es la respuesta, y no un error.
        where.append("1=0")
        return
    where.append(f"{columna} IN (SELECT value FROM json_each(?))")
    params.append(json.dumps(valores, ensure_ascii=False))


def _es_dia(valor: str) -> bool:
    try:
        return len(valor) == 10 and date.fromisoformat(valor) is not None
    except ValueError:
        return False


# El importe con el que la Bandeja filtra: el de los lotes que encajan, si de la
# licitación solo encajan algunos lotes, o el de la licitación. Solo donde la consulta
# une `matches` como `m` (la Bandeja y su contador): «Otras» no tiene coincidencias.
_IMPORTE_POR_LOTE = "COALESCE(m.importe_lotes, l.importe_referencia)"

# Valores del filtro de sistemas dinámicos de adquisición. «vigentes»: los SDA que aún
# admiten adhesiones (fin de plazo sin pasar, o sin fecha). No se mira el estado: un
# SDA consta como adjudicado en cuanto admite a los primeros, y sigue abierto a los demás.
SDA_VIGENTES = "vigentes"
SDA_SIN = "sin"


def _condiciones_mas_filtros(con, where: list, params: list, *, organo, empresa, cpv,
                             procedimiento, publicada_desde, publicada_hasta,
                             importe_max, sda=None, nivel_admin=None, partner=False,
                             importe="l.importe_referencia") -> None:
    """Añade a `where` los de «Más filtros». Todos van por anuncio, como los de siempre,
    salvo las fechas, que van por expediente: «publicada» es la PRIMERA publicación, la de
    la píldora de la tarjeta y la de la Analítica, y la adjudicación de un pliego de 2024
    publicada este año no lo convierte en uno de este año."""
    if organo and organo.strip():
        _en_lista(where, params, "l.organo", _organos_que_casan(con, organo))
    if empresa and empresa.strip():
        _en_lista(where, params, "l.adjudicatario", _empresas_que_casan(con, empresa))
    if partner:
        # Lo que ganó un partner: como el de empresa, con los nombres ya resueltos.
        _en_lista(where, params, "l.adjudicatario", _empresas_partner(con))
    if cpv:
        if not (cpv.isdigit() and len(cpv) in (2, 8)):
            raise ValueError("Der CPV muss eine Abteilung (2 Ziffern) oder ein Code (8 Ziffern) sein.")
        # Con un espacio delante de cada código, para que «72» no case con «172…».
        where.append("(' ' || COALESCE(l.cpv, '')) LIKE ?")
        params.append(f"% {cpv}%")
    if procedimiento:
        _en_lista(where, params, "l.procedimiento", _procedimientos_crudos(con, procedimiento))
    if importe_max is not None:
        where.append(f"{importe} <= ?")
        params.append(float(importe_max))
    # Sistemas dinámicos de adquisición (ver `model.parece_sda`): los SDA vigentes, o
    # todo menos los SDA. La marca es igual en todo el expediente (`db.propagar_sda`), así que
    # filtrar por anuncio no parte ninguna tarjeta.
    if sda == SDA_VIGENTES:
        where.append("l.sda = 1 AND (l.fecha_limite_presentacion IS NULL"
                     " OR substr(l.fecha_limite_presentacion, 1, 10) >= date('now'))")
    elif sda == SDA_SIN:
        where.append("COALESCE(l.sda, 0) = 0")
    elif sda:
        raise ValueError(f"sda muss '{SDA_VIGENTES}' oder '{SDA_SIN}' sein.")
    if nivel_admin:
        where.append("l.nivel_admin = ?")
        params.append(nivel_admin)
    for valor, nombre in ((publicada_desde, "publicada_desde"),
                          (publicada_hasta, "publicada_hasta")):
        if valor and not _es_dia(valor):
            raise ValueError(f"{nombre} muss das Format 'JJJJ-MM-TT' haben.")
    if publicada_desde or publicada_hasta:
        having, p_having = [], []
        if publicada_desde:
            having.append("MIN(substr(l.fecha_publicacion, 1, 10)) >= ?")
            p_having.append(publicada_desde)
        if publicada_hasta:
            having.append("MIN(substr(l.fecha_publicacion, 1, 10)) <= ?")
            p_having.append(publicada_hasta)
        where.append(
            f"{_GRUPO} IN (SELECT {_GRUPO} FROM licitaciones l WHERE {_ENTRADA_BANDEJA}"
            f" GROUP BY {_GRUPO} HAVING {' AND '.join(having)})")
        params.extend(p_having)


def opciones_bandeja(con: sqlite3.Connection) -> dict:
    """Lo que ofrecen los desplegables y las sugerencias de «Más filtros», cada cosa con
    cuántos expedientes de la Bandeja tiene (sin lo descartado, que no se ve si no se
    pide).

    En CPV, procedimiento y fuente ese número es exactamente el que da la lista al
    elegirlo. En órganos y empresas solo ordena las sugerencias: el filtro busca el texto
    DENTRO del nombre, así que «Telefónica Soluciones» trae también los lotes que ganó
    junto a otras («A · B · Telefónica…»), y eso es más de lo que se cuenta aquí. Por eso
    se juntan las variantes —mayúsculas en los órganos, razones sociales en las empresas,
    como en el ranking— y la pantalla no pinta el número de esas dos.
    """
    clave = (_firma_de_la_base(con), "opciones-bandeja")
    if clave in _MEMO_FICHAS:
        return _MEMO_FICHAS[clave]

    filas = con.execute(
        f"""SELECT {_GRUPO} AS g, l.organo, l.adjudicatario, l.procedimiento, l.cpv, l.fuente,
                   l.nivel_admin
              FROM licitaciones l LEFT JOIN revisiones r ON r.licitacion_id = l.id
             WHERE {_ENTRADA_BANDEJA} AND COALESCE(r.estado, 'nuevo') != 'descartado'"""
    ).fetchall()

    def agrupar(claves_de):
        """{clave: {"g": expedientes, "nombres": {variante: expedientes}}}."""
        grupos: dict = {}
        for f in filas:
            for clave_, nombre in claves_de(f):
                if not clave_:
                    continue
                d = grupos.setdefault(clave_, {"g": set(), "nombres": {}})
                d["g"].add(f["g"])
                d["nombres"].setdefault(nombre, set()).add(f["g"])
        return grupos

    def lista(grupos, elegir=lambda nombres: max(nombres, key=lambda n: (len(nombres[n]), n))):
        salida = []
        for d in grupos.values():
            nombre = elegir(d["nombres"])
            salida.append({"valor": nombre, "nombre": nombre, "expedientes": len(d["g"])})
        return sorted(salida, key=lambda x: (-x["expedientes"], x["nombre"]))

    normalizadas: dict = {}

    def empresas_de(f):
        for parte in _SEPARADORES_EMPRESAS.split(f["adjudicatario"] or ""):
            parte = parte.strip()
            if parte not in normalizadas:
                normalizadas[parte] = normalizar_empresa(parte) if parte else None
            yield normalizadas[parte], parte

    def codigos(f):
        return set((f["cpv"] or "").split())

    def con_nombre(grupos, nombre):
        return [{"valor": c, "nombre": nombre(c), "expedientes": len(d["g"])}
                for c, d in sorted(grupos.items(), key=lambda x: (-len(x[1]["g"]), x[0]))]

    divisiones = agrupar(lambda f: [(d, d) for d in _divisiones_cpv(codigos(f))])
    del_producto = agrupar(lambda f: [(c, c) for c in _codigos_cpv(codigos(f))
                                      if c in CPV_DEL_PRODUCTO])
    datos = {
        "organos": lista(agrupar(lambda f: [(_normalizar_busqueda(f["organo"]),
                                              (f["organo"] or "").strip())])),
        # La variante más larga, como el ranking: suele ser la razón social completa.
        "empresas": lista(agrupar(empresas_de), elegir=nombre_de_empresa),
        "procedimientos": lista(agrupar(lambda f: [(_nombre_procedimiento(f["procedimiento"]),
                                                     _nombre_procedimiento(f["procedimiento"]))])),
        "cpv": con_nombre(divisiones, lambda d: f"{d} · {DIVISIONES_CPV.get(d, 'Sonstige')}")
               + con_nombre(del_producto, lambda c: f"{c} · {CPV_DEL_PRODUCTO[c]}"),
        "fuentes": con_nombre(agrupar(lambda f: [(f["fuente"], f["fuente"])]),
                              lambda v: FUENTES_BANDEJA.get(v, v)),
        "niveles_admin": con_nombre(
            agrupar(lambda f: [(f["nivel_admin"], f["nivel_admin"])]),
            lambda v: v,
        ),
    }
    if len(_MEMO_FICHAS) >= _MEMO_FICHAS_MAXIMO:
        _MEMO_FICHAS.clear()
    _MEMO_FICHAS[clave] = datos
    return datos


# Los tramos de la barra de «Qué tengo de verdad hoy», por el estado del último anuncio
# de cada expediente. `otras` es todo lo demás: anuladas, sin estado conocido o sin estado.
FASES_CARTERA = {
    "abiertas": (ESTADO_PUBLICADA, ESTADO_PREVIO),
    "evaluacion": (ESTADO_EVALUACION,),
    "adjudicadas": (ESTADO_ADJUDICADA, ESTADO_FORMALIZADA, ESTADO_RESUELTA),
    "otras": (),
}


def fase_de(estado: str | None) -> str:
    for clave, estados in FASES_CARTERA.items():
        if estado in estados:
            return clave
    return "otras"


def _condicion_fase(fase: str) -> tuple[str, list]:
    if fase not in FASES_CARTERA:
        raise ValueError(f"Ungültige Phase: {fase}. Erlaubt: {', '.join(FASES_CARTERA)}")
    if fase != "otras":
        estados = list(FASES_CARTERA[fase])
        return f"estado IN ({', '.join('?' * len(estados))})", estados
    conocidos = [e for v in FASES_CARTERA.values() for e in v]
    return f"COALESCE(estado, '') NOT IN ({', '.join('?' * len(conocidos))})", conocidos


def contar(con: sqlite3.Connection, **filtros) -> int:
    """Cuántos expedientes cumplen esos filtros. La misma unidad que la lista."""
    where, params = _condiciones(con, **filtros)
    return con.execute(
        f"""SELECT COUNT(*) FROM (
                SELECT {_GRUPO} AS g
                  {_DESDE_BANDEJA}
                 WHERE {_VISIBLE} AND {" AND ".join(where)}
                 GROUP BY g
            )""",
        [*ESTADOS_PROTEGIDOS, *params],
    ).fetchone()[0]


def bandeja(
    con: sqlite3.Connection,
    *,
    perfil: str | None = None,
    estado_revision: str | None = None,
    solo_vivas: bool = True,
    cierran_en_dias: int | None = None,
    bundesland: str | None = None,
    land: str | None = None,
    fuente: str | None = None,
    importe_min: float | None = None,
    busqueda: str | None = None,
    solo_novedades: bool = False,
    con_plazo: bool = False,
    sin_vencidas: bool = False,
    solo_casan: bool = False,
    puntuacion_min: float | None = None,
    cerradas: bool = False,
    fase: str | None = None,
    organo: str | None = None,
    empresa: str | None = None,
    cpv: str | None = None,
    procedimiento: str | None = None,
    publicada_desde: str | None = None,
    publicada_hasta: str | None = None,
    importe_max: float | None = None,
    sda: str | None = None,
    nivel_admin: str | None = None,
    partner: bool = False,
    dudosas: str | None = None,
    orden: str = ORDEN_POR_DEFECTO,
    limite: int = 200,
    offset: int = 0,
) -> dict:
    """Licitaciones que han casado con algún perfil, con su estado de triaje.

    Y también lo que sigues o has presentado aunque ya no case: ver
    `ESTADOS_PROTEGIDOS`.

    Cada una dice si es `dudosa`. Con `dudosas="aparte"` la lista no las trae, `total` las
    sigue contando y `dudosas_total` dice cuántas son; `dudosas="solo"` trae solo esas. Sin
    nada, salen todas en el orden pedido.
    """
    filtros = dict(
        perfil=perfil, estado_revision=estado_revision, solo_vivas=solo_vivas,
        cierran_en_dias=cierran_en_dias, bundesland=bundesland, land=land, fuente=fuente,
        importe_min=importe_min, busqueda=busqueda, solo_novedades=solo_novedades,
        con_plazo=con_plazo, sin_vencidas=sin_vencidas, solo_casan=solo_casan,
        puntuacion_min=puntuacion_min, cerradas=cerradas, fase=fase,
        organo=organo, empresa=empresa, cpv=cpv, procedimiento=procedimiento,
        publicada_desde=publicada_desde, publicada_hasta=publicada_hasta,
        importe_max=importe_max, sda=sda, nivel_admin=nivel_admin, partner=partner,
        por_lote=True,
    )
    de_la_lista = _DUDOSAS_SIN if dudosas == DUDOSAS_APARTE else dudosas
    where, params = _condiciones(con, **filtros, dudosas=de_la_lista)
    orden_sql = ORDENES.get(orden, ORDENES[ORDEN_POR_DEFECTO])

    # Dos agrupaciones encadenadas, cada una arreglando un problema distinto:
    #
    # 1. `GROUP BY l.id` — una licitación puede casar con varios perfiles y el JOIN
    #    devolvía una fila por cada uno, así que salía repetida mientras `total`
    #    contaba licitaciones distintas. Eso descuadraba también la paginación,
    #    porque `offset` avanza contando filas.
    # 2. `PARTITION BY clave_grupo` — una misma licitación genera varios anuncios a
    #    lo largo de su vida (licitación, corrección, adjudicación por lotes) y cada
    #    uno es un registro: LANTIK aparecía dos veces y CSIRT Canarias cuatro. Se
    #    queda el anuncio más reciente de cada expediente, con el número de anuncios
    #    del grupo para poder decirlo en la tarjeta. El anuncio previo va el último
    #    aunque sea más reciente: una licitación fechada el día de su primer anuncio
    #    puede ser anterior al previo de TED, y la tarjeta enseñaría «sin plazo» de un
    #    contrato ya licitado. Mismo orden en el filtro de fase y en sus cifras.
    sql = f"""
        SELECT l.*, {_ES_DUDOSA} AS dudosa FROM (
            SELECT l.*,
                   group_concat(DISTINCT m.perfil) AS perfil,
                   MAX(m.puntuacion) AS puntuacion,
                   group_concat(m.motivo, '  ||  ') AS motivo,
                   MAX(m.lotes) AS lotes_encajan,
                   MAX(m.importe_lotes) AS importe_lotes,
                   COALESCE(MAX(m.importe_lotes), l.importe_referencia) AS importe_orden,
                   COALESCE(r.estado, 'nuevo') AS estado_revision,
                   r.asignado_a, r.notas, r.motivo_descarte,
                   CASE
                     -- Cerrada sin plazo: con lo vencido, no con «sin plazo», y con la
                     -- publicación haciendo de cierre, para que lo adjudicado esta
                     -- semana quede arriba dentro de lo vencido.
                     WHEN l.fecha_limite_presentacion IS NULL
                          AND l.estado IN ({_CERRADOS_SQL})
                       THEN MIN(-1, COALESCE(
                              CAST(julianday(substr(l.fecha_publicacion, 1, 10))
                                   - julianday('now') AS INTEGER), -99999))
                     WHEN l.fecha_limite_presentacion IS NULL THEN 9999
                     ELSE CAST(julianday(substr(l.fecha_limite_presentacion, 1, 10))
                               - julianday('now') AS INTEGER)
                   END AS orden_urgencia,
                   COUNT(*) OVER (PARTITION BY {_GRUPO}) AS anuncios,
                   MIN(l.fecha_publicacion) OVER (PARTITION BY {_GRUPO})
                       AS primera_publicacion,
                   ROW_NUMBER() OVER (
                       PARTITION BY {_GRUPO}
                       ORDER BY l.estado = '{ESTADO_PREVIO}',
                                l.fecha_publicacion DESC, l.id DESC
                   ) AS _rn
              {_DESDE_BANDEJA}
             WHERE {_VISIBLE} AND {" AND ".join(where)}
             GROUP BY l.id
        ) l
         WHERE _rn = 1
         ORDER BY {orden_sql}
         LIMIT ? OFFSET ?
    """
    filas = con.execute(
        sql, [*ESTADOS_PROTEGIDOS, *params, limite, offset]
    ).fetchall()

    aparte = dudosas == DUDOSAS_APARTE
    total = contar(con, **filtros, dudosas=None if aparte else dudosas)
    dudosas_total = contar(con, **filtros, dudosas=DUDOSAS_SOLO) if aparte else None

    # Cuántas habría sin los filtros del usuario, para poder decir "57 de 668" y
    # que se entienda por qué no salen todas.
    total_sin_filtros = contar(con, solo_vivas=False)

    items = enlaces.anotar(con, [_preparar_item(dict(f)) for f in filas])
    anotar_llego_cerrada(con, items)
    anotar_partners(con, items)
    return {"total": total, "total_sin_filtros": total_sin_filtros,
            "dudosas_total": dudosas_total, "items": items}


def _lotes_encajan(texto: str | None) -> list[dict]:
    """Los lotes que encajan, tal como los guarda `matching._lotes_que_encajan`."""
    try:
        lotes = json.loads(texto) if texto else []
    except json.JSONDecodeError:
        return []
    return lotes if isinstance(lotes, list) else []


def _preparar_item(d: dict) -> dict:
    """Una fila de la bandeja tal como la pinta la tarjeta. La usan también las fichas."""
    d["cpv"] = (d.get("cpv") or "").split()
    try:
        d["urls_pliegos"] = json.loads(d.get("urls_pliegos") or "[]")
    except json.JSONDecodeError:
        d["urls_pliegos"] = []
    try:
        d["documentos"] = json.loads(d.get("documentos") or "[]")
    except (json.JSONDecodeError, TypeError):
        d["documentos"] = []
    d.pop("raw", None)
    d.pop("texto_busqueda", None)
    d["lotes_encajan"] = _lotes_encajan(d.get("lotes_encajan"))
    d["dudosa"] = bool(d.get("dudosa"))
    d["dias_restantes"] = _dias_restantes(d.get("fecha_limite_presentacion"))
    # «Nueva» se decide aquí y no en la interfaz: la regla vive en un sitio, y así
    # el CSV y la pantalla no pueden discrepar sobre qué es reciente.
    dias = _dias_desde(d.get("primera_publicacion"))
    d["dias_desde_publicacion"] = dias
    d["es_nueva"] = dias is not None and 0 <= dias <= DIAS_NUEVA
    return d


# --- Fichas que llegaron cerradas ---------------------------------------------
#
# Fichas que el radar recibió ya adjudicadas (o resueltas, o formalizadas) y sin fecha
# límite en ningún anuncio de su expediente. Nunca fueron una oportunidad para presentarse
# desde aquí: sirven para saber quién ganó y cuándo vence. Se calcula al consultar, con
# los datos de la ficha, y no se guarda: una ficha nueva así sale marcada sin hacer nada,
# y si después llega el anuncio de licitación con su plazo, la marca se va sola.
#
# El motivo es para explicarlo en la interfaz, y el orden importa: va primero lo que dice
# por qué no hubo plazo público, después lo que dice por qué el radar no lo tiene.


# Los contratos derivados de una Rahmenvereinbarung no se publican en Alemania con un
# procedimiento propio, ni hay una central de compras a la que reconocer por su número: hoy
# el motivo `acuerdo_marco` no sale nunca. Se queda la regla por si una fuente lo trae.
PROCEDIMIENTOS_ACUERDO_MARCO: tuple = ()
NIFS_CENTRALIZACION: tuple = ()
PROCEDIMIENTO_NEGOCIADO_SIN_PUBLICIDAD = "Verhandlungsverfahren ohne Teilnahmewettbewerb"
# Todos los que se adjudican sin un llamamiento público (ver `PROCEDIMIENTOS` en
# `sources/oeffentlichevergabe.py`).
PROCEDIMIENTOS_SIN_LLAMAMIENTO = (PROCEDIMIENTO_NEGOCIADO_SIN_PUBLICIDAD,
                                  "Beschränkte Vergabe ohne Teilnahmewettbewerb",
                                  "Direktauftrag")


def _motivo_llego_cerrada(f, vista_viva: bool) -> str:
    if (f["procedimiento"] in PROCEDIMIENTOS_ACUERDO_MARCO
            or f["nif_organo"] in NIFS_CENTRALIZACION):
        return "acuerdo_marco"
    if f["procedimiento"] in PROCEDIMIENTOS_SIN_LLAMAMIENTO:
        return "negociado"
    if (f["fuente"] or "").startswith("ted"):
        return "ted"
    if vista_viva:
        return "vista_viva"
    return "generico"


def anotar_llego_cerrada(con: sqlite3.Connection, items: list[dict]) -> list[dict]:
    """Pone en cada tarjeta `llego_cerrada`: `{"motivo": …}` si llegó cerrada (ver
    arriba), o `None`. Si la lleva, quita «Nueva»: no es una oportunidad nueva.

    Lee de la base lo que necesita, y no de la tarjeta: cada pestaña monta las suyas con
    columnas distintas, y así la regla es la misma en todas.
    """
    for it in items:
        it["llego_cerrada"] = None
    ids = [it["id"] for it in items if it.get("id") is not None]
    if not ids:
        return items

    candidatas: dict[int, sqlite3.Row] = {}
    for tanda in db._por_tandas(ids):
        for f in con.execute(
                f"""SELECT id, estado, procedimiento, fuente, nif_organo, clave_grupo
                      FROM licitaciones
                     WHERE id IN ({", ".join("?" * len(tanda))})
                       AND fecha_limite_presentacion IS NULL
                       AND estado IN ({", ".join("?" * len(ESTADOS_CERRADOS))})""",
                [*tanda, *ESTADOS_CERRADOS]):
            candidatas[f["id"]] = f
    if not candidatas:
        return items

    # Los demás anuncios de cada expediente: si alguno trae plazo, es una licitación
    # normal que ya venció; si alguno se vio vivo, el radar no la recibió cerrada.
    def grupo(f) -> str:
        return f["clave_grupo"] or str(f["id"])

    ids_por_grupo: dict[str, set[int]] = {grupo(f): {f["id"]} for f in candidatas.values()}
    con_plazo: set[str] = set()
    vivas: set[str] = set()
    claves = [f["clave_grupo"] for f in candidatas.values() if f["clave_grupo"]]
    for tanda in db._por_tandas(sorted(set(claves))):
        for f in con.execute(
                f"""SELECT id, clave_grupo, estado,
                           fecha_limite_presentacion IS NOT NULL AS plazo
                      FROM licitaciones
                     WHERE clave_grupo IN ({", ".join("?" * len(tanda))})""", tanda):
            ids_por_grupo[f["clave_grupo"]].add(f["id"])
            if f["plazo"]:
                con_plazo.add(f["clave_grupo"])
            if f["estado"] in ESTADOS_VIVOS:
                vivas.add(f["clave_grupo"])
    grupo_de = {i: g for g, ids_g in ids_por_grupo.items() for i in ids_g}
    vivos = sorted(ESTADOS_VIVOS)
    for tanda in db._por_tandas(sorted(grupo_de)):
        for f in con.execute(
                f"""SELECT DISTINCT licitacion_id FROM licitaciones_versiones
                     WHERE licitacion_id IN ({", ".join("?" * len(tanda))})
                       AND estado IN ({", ".join("?" * len(vivos))})""",
                [*tanda, *vivos]):
            vivas.add(grupo_de[f["licitacion_id"]])

    for it in items:
        f = candidatas.get(it.get("id"))
        if f is None or grupo(f) in con_plazo:
            continue
        it["llego_cerrada"] = {"motivo": _motivo_llego_cerrada(f, grupo(f) in vivas)}
        it["es_nueva"] = False
    return items


# --- Limpiar lo sin revisar ----------------------------------------------------
#
# Con una base real se acumulan cientos de expedientes «sin revisar» que nadie va a
# mirar uno a uno: 410, de los que 311 tenían el plazo vencido, 96 no publicaban fecha y
# solo 3 estaban en plazo. «Limpiar sin revisar…» los pasa a «vista» de una vez.


CRITERIOS_LIMPIEZA = ("vencidas", "sin_fecha", "todas")


def _sin_revisar_por_expediente(con) -> list[dict]:
    """Cada expediente sin revisar de la Bandeja, con su plazo: `vencidas`, `sin_fecha` o
    `en_plazo`.

    Se decide por EXPEDIENTE y con la fecha límite mayor de TODOS sus anuncios, casen o
    no con un perfil: una corrección que amplía el plazo manda sobre el anuncio original
    aunque su texto ya no case. Es la misma unidad que el contador «sin revisar», así que
    el reparto suma lo que dice el contador.

    Un expediente sin fecha límite que ya está cerrado (ver ESTADOS_CERRADOS) y no tiene
    ningún anuncio vivo cuenta como `vencidas`, no como `sin_fecha`: el momento de
    presentarse, si lo hubo, ya pasó.
    """
    vivos = ", ".join(f"'{e}'" for e in sorted(ESTADOS_VIVOS))
    filas = con.execute(
        f"""SELECT clave, id,
                   CASE WHEN limite IS NULL AND cerrada AND NOT viva THEN 'vencidas'
                        WHEN limite IS NULL THEN 'sin_fecha'
                        WHEN limite < date('now') THEN 'vencidas'
                        ELSE 'en_plazo' END AS plazo
              FROM (
                   SELECT e.clave, e.id,
                          COALESCE(
                              (SELECT MAX(substr(l2.fecha_limite_presentacion, 1, 10))
                                 FROM licitaciones l2 WHERE l2.clave_grupo = e.clave),
                              e.limite) AS limite,
                          COALESCE(
                              (SELECT MAX(l2.estado IN ({vivos}))
                                 FROM licitaciones l2 WHERE l2.clave_grupo = e.clave),
                              e.viva) AS viva,
                          COALESCE(
                              (SELECT MAX(l2.estado IN ({_CERRADOS_SQL}))
                                 FROM licitaciones l2 WHERE l2.clave_grupo = e.clave),
                              e.cerrada) AS cerrada
                     FROM (
                          SELECT {_GRUPO} AS g, MAX(l.clave_grupo) AS clave, MIN(l.id) AS id,
                                 MAX(substr(l.fecha_limite_presentacion, 1, 10)) AS limite,
                                 MAX(l.estado IN ({vivos})) AS viva,
                                 MAX(l.estado IN ({_CERRADOS_SQL})) AS cerrada
                            {_DESDE_BANDEJA}
                           WHERE {_VISIBLE} AND COALESCE(r.estado, 'nuevo') = 'nuevo'
                           GROUP BY g
                     ) e
              )""",
        list(ESTADOS_PROTEGIDOS),
    ).fetchall()
    return [dict(f) for f in filas]


def sin_revisar_por_plazo(con) -> dict:
    cuenta = {"vencidas": 0, "sin_fecha": 0, "en_plazo": 0}
    for f in _sin_revisar_por_expediente(con):
        cuenta[f["plazo"]] += 1
    return cuenta


def limpiar_sin_revisar(con, criterio: str) -> dict:
    """Pasa a «vista» los expedientes sin revisar que cumplan `criterio`.

    `vencidas` son las de plazo vencido (y las cerradas sin plazo, ver
    `_sin_revisar_por_expediente`), `sin_fecha` las que no publican fecha límite y
    `todas`, todas las sin revisar. Se escribe en todos los anuncios de cada expediente,
    como cualquier triaje (ver `db.ids_del_grupo`), y solo en los que siguen en «nuevo»:
    lo que sigues o has presentado no se toca. Devuelve los ids, que son lo que necesita
    `db.desmarcar_vistas` para deshacerlo.
    """
    if criterio not in CRITERIOS_LIMPIEZA:
        raise ValueError(
            f"Ungültiges Kriterium: {criterio}. Erlaubt: {', '.join(CRITERIOS_LIMPIEZA)}"
        )
    elegidos = [f for f in _sin_revisar_por_expediente(con)
                if criterio == "todas" or f["plazo"] == criterio]
    # Por `clave_grupo` cuando la hay, que usa su índice; los anuncios sin grupo son
    # expedientes de un solo anuncio. Pasar por el COALESCE de `_GRUPO` recorrería la
    # base entera.
    claves = [f["clave"] for f in elegidos if f["clave"]]
    ids = [f["id"] for f in elegidos if not f["clave"]]
    for tanda in db._por_tandas(claves):
        marcas = ", ".join("?" * len(tanda))
        ids += [r[0] for r in con.execute(
            f"SELECT id FROM licitaciones WHERE clave_grupo IN ({marcas})", tanda)]
    cambiados = db.marcar_vistas(con, ids)
    return {"expedientes": len(elegidos), "ids": cambiados}


def historial(con: sqlite3.Connection, licitacion_id: int) -> list[dict]:
    """Las versiones de una licitación, en el orden en que ocurrieron.

    Se ordena por la fecha de la fuente y no por `detectado_en`, que en el histórico
    es la misma para todas. El desempate por `id` no es decorativo: la fuente publica
    fechas sin hora, y dos cambios del mismo día empatarían dejando el orden a merced
    del planificador de SQLite.
    """
    return [
        dict(f)
        for f in con.execute(
            """SELECT estado, estado_anterior, importe_referencia, adjudicatario,
                      detectado_en, fecha_cambio
                 FROM licitaciones_versiones
                WHERE licitacion_id = ?
                ORDER BY COALESCE(fecha_cambio, detectado_en), id""",
            (licitacion_id,),
        )
    ]


def _tarjetas(con, expedientes: list[dict]) -> list[dict]:
    """Los expedientes con el formato de la bandeja, para pintarlos con la misma tarjeta.

    Se enseña el anuncio más reciente de cada uno, como en la bandeja.
    """
    if not expedientes:
        return []
    por_id = {e["id"]: e for e in expedientes}
    filas = []
    for tanda in db._por_tandas(list(por_id)):
        marcas = ", ".join("?" * len(tanda))
        filas += con.execute(
            f"""SELECT l.*, COALESCE(r.estado, 'nuevo') AS estado_revision,
                       r.asignado_a, r.notas, r.motivo_descarte,
                       (SELECT group_concat(DISTINCT m.perfil) FROM matches m
                         WHERE m.licitacion_id = l.id) AS perfil
                  FROM licitaciones l LEFT JOIN revisiones r ON r.licitacion_id = l.id
                 WHERE l.id IN ({marcas})""", tanda).fetchall()
    items = []
    for f in filas:
        d = dict(f)
        e = por_id[d["id"]]
        d["anuncios"] = e["anuncios"]
        d["primera_publicacion"] = e["primera_publicacion"]
        items.append(_preparar_item(d))
    orden = {e["id"]: i for i, e in enumerate(expedientes)}
    return anotar_partners(con, enlaces.anotar(con, sorted(items, key=lambda d: orden[d["id"]])))
