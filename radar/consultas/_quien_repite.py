"""Quién repite: cada contrato y el que lo sucede, para ver quién retiene el contrato y
quién cambia de proveedor.
"""

from __future__ import annotations

from datetime import timedelta

from .. import categorias, db
from ._comun import (_a_fecha, _anuncios_del_ambito, _memo_fichas, _por_expediente, Ambito,
                     empresas_en, normalizar_empresa)
from ._empresas import _enlazar_por_nif


# --- Quién repite: cada contrato y su renovación -------------------------------------
#
# Para saber si un órgano cambia de proveedor, si una empresa retiene a sus clientes o si
# se puede desbancar al incumbente, hace falta emparejar cada contrato con su renovación.
# La fuente no lo dice, así que se deduce: el MISMO órgano, publicado al menos
# DIAS_MINIMOS_SUCESION después, con un objeto PARECIDO —palabras en común, como las
# consultas previas (`enlaces.palabras`)— y, de los candidatos, el más parecido. Cada
# contrato y cada renovación se emparejan una sola vez.
#
# Medido sobre la base real con todos los perfiles: tomar «lo siguiente que publique el
# órgano» emparejaba un software con una formación (LANTIK) y daba que el incumbente
# repite el 33%; exigiendo objeto parecido quedan 53 parejas creíbles y repite el 58%.
# Son pocas, así que cada bloque dice sobre cuántas se calcula y la Analítica no da el
# porcentaje por debajo de MINIMO_SUCESIONES_ANALITICA.


DIAS_MINIMOS_SUCESION = 90
PARECIDO_MINIMO_SUCESION = 0.25
# Lo que sale en casi cualquier objeto y no dice qué se contrata. «Deutschland» y
# «Dienstleistungen» son el principio de cada título de TED, y con ellos dos pliegos
# cualesquiera de TED se parecían.
_VACIAS_SUCESION = frozenset(
    "deutschland dienstleistung dienstleistungen dienste leistung leistungen lieferung"
    " lieferungen lieferleistung lieferleistungen bauleistung bauleistungen beschaffung"
    " vergabe ausschreibung auftrag rahmenvertrag rahmenvereinbarung los lose"
    .split())
MINIMO_SUCESIONES_ANALITICA = 10
TOP_SUCESIONES = 8
# En un órgano con muchos expedientes, las palabras que salen en más de la mitad de ellos
# son su vocabulario de siempre —«formación» en una escuela de formación— y no distinguen
# un contrato de otro. Se apagan, como hace el peso de las consultas previas. Además es lo
# que hace que «toda la IT» no tarde: con ellas, cada expediente de un ministerio se
# comparaba con todos los demás (22 s medidos).
ORGANO_GRANDE_SUCESION = 20


def _ganadores(e: dict, normalizadas: dict | None = None, canonica=lambda c: c) -> dict:
    """Quién se llevó un expediente: {razón social normalizada: el nombre más largo}.

    Puede haber más de una: un expediente por lotes se adjudica a varias empresas.
    `normalizadas` memoriza `normalizar_empresa` por nombre: en toda la IT son decenas de
    miles de anuncios y unos pocos miles de nombres. `canonica` junta las que comparten NIF.
    """
    nombres: dict = {}
    for f in e["adjudicados"]:
        for nombre in empresas_en(f["adjudicatario"]):
            if normalizadas is None:
                clave = normalizar_empresa(nombre)
            else:
                if nombre not in normalizadas:
                    normalizadas[nombre] = normalizar_empresa(nombre)
                clave = normalizadas[nombre]
            clave = clave and canonica(clave)
            if clave and len(nombre) > len(nombres.get(clave, "")):
                nombres[clave] = nombre
    return nombres


def _palabras_objeto(e: dict) -> set:
    from ..enlaces import palabras

    return palabras(" ".join(f["objeto"] or "" for f in e["anuncios_filas"])) - _VACIAS_SUCESION


def _etiquetas_de(con, ambito: Ambito, expedientes: list[dict]) -> dict | None:
    """Con qué perfiles (o temáticas) casa cada expediente, para no tomar por renovación
    de un contrato de formación uno de correo del mismo órgano. Con un solo perfil o una
    sola temática no hace falta: todos comparten la suya."""
    if ambito.perfil or (ambito.categoria and ambito.categoria != categorias.TODA_LA_IT):
        return None
    tabla, campo = ("categorias", "categoria") if ambito.categoria else ("matches", "perfil")
    grupo_de = {f["id"]: e["g"] for e in expedientes for f in e["anuncios_filas"]}
    salida: dict = {}
    for tanda in db._por_tandas(list(grupo_de)):
        marcas = ", ".join("?" * len(tanda))
        for f in con.execute(
                f"SELECT licitacion_id, {campo} FROM {tabla}"
                f" WHERE licitacion_id IN ({marcas})", tanda):
            salida.setdefault(grupo_de[f[0]], set()).add(f[1])
    return salida


def _resumen_sucesion(e: dict, ganadores: dict) -> dict:
    ultimo = next(f for f in e["anuncios_filas"] if f["id"] == e["id"])
    return {
        "id": e["id"],
        # El expediente: lo que encadena una renovación con la siguiente (ver
        # `relicitacion.cadenas`), que `id` no puede porque es solo uno de sus anuncios.
        "g": e["g"],
        "objeto": ultimo["objeto"],
        "fecha": (e["primera_publicacion"] or "")[:10] or None,
        "empresas": [{"clave": c, "nombre": n} for c, n in sorted(ganadores.items())],
    }


def _sucesiones(con, ambito: Ambito | None = None) -> list[dict]:
    """Las parejas contrato → renovación del ámbito (ver arriba).

    `repite` es True si alguna empresa del contrato se lleva también la renovación, False
    si no, y None si la renovación aún no está adjudicada: entonces está en marcha, que
    para quien tiene el contrato es la noticia.
    """
    ambito = ambito or Ambito()

    def calcular():
        expedientes = _por_expediente(_anuncios_del_ambito(con, ambito))
        etiquetas = _etiquetas_de(con, ambito, expedientes)
        por_organo: dict = {}
        for e in expedientes:
            organo = (e["anuncios_filas"][0]["organo"] or "").strip()
            if organo and _a_fecha(e["primera_publicacion"]):
                por_organo.setdefault(organo, []).append(e)

        pares = []
        normalizadas: dict = {}
        # Por NIF, como el ranking: el Estado publica «Fujitsu Technolgy» unas veces y
        # «Technology» otras, y salía que cambiaba de Fujitsu a Fujitsu.
        canonica = _enlazar_por_nif([f for e in expedientes for f in e["adjudicados"]],
                                    normalizadas)
        for organo, lista in por_organo.items():
            if len(lista) < 2:
                continue
            lista.sort(key=lambda e: (e["primera_publicacion"], e["g"]))
            fechas = [_a_fecha(e["primera_publicacion"]) for e in lista]
            ganadores = [_ganadores(e, normalizadas, canonica) for e in lista]
            objetos = [_palabras_objeto(e) for e in lista]
            if len(lista) >= ORGANO_GRANDE_SUCESION:
                frecuencia: dict = {}
                for palabras in objetos:
                    for w in palabras:
                        frecuencia[w] = frecuencia.get(w, 0) + 1
                comunes = {w for w, n in frecuencia.items() if n > len(lista) / 2}
                objetos = [palabras - comunes for palabras in objetos]
            # Solo se comparan los que comparten alguna palabra: el índice da, para cada
            # expediente, cuántas comparte con cada uno de los posteriores.
            indice: dict = {}
            for j, palabras in enumerate(objetos):
                for w in palabras:
                    indice.setdefault(w, []).append(j)
            candidatos = []
            for i, previo in enumerate(lista):
                a = objetos[i]
                if not ganadores[i] or not a:
                    continue
                desde = fechas[i] + timedelta(days=DIAS_MINIMOS_SUCESION)
                comunes_con: dict = {}
                for w in a:
                    for j in indice[w]:
                        if j > i:
                            comunes_con[j] = comunes_con.get(j, 0) + 1
                for j, comunes_n in comunes_con.items():
                    if fechas[j] < desde:
                        continue
                    parecido = comunes_n / (len(a) + len(objetos[j]) - comunes_n)
                    if parecido < PARECIDO_MINIMO_SUCESION:
                        continue
                    siguiente = lista[j]
                    if etiquetas is not None and not (
                            etiquetas.get(previo["g"], set()) & etiquetas.get(siguiente["g"], set())):
                        continue
                    candidatos.append((-parecido, (fechas[j] - fechas[i]).days, i, j))
            # Los más parecidos primero, y a igualdad el más cercano en el tiempo.
            usados_previo: set = set()
            usados_siguiente: set = set()
            for menos_parecido, _, i, j in sorted(candidatos):
                if i in usados_previo or j in usados_siguiente:
                    continue
                usados_previo.add(i)
                usados_siguiente.add(j)
                antes, despues = ganadores[i], ganadores[j]
                pares.append({
                    "organo": organo,
                    "previo": _resumen_sucesion(lista[i], antes),
                    "siguiente": _resumen_sucesion(lista[j], despues),
                    "repite": bool(set(antes) & set(despues)) if despues else None,
                    "parecido": round(-menos_parecido, 2),
                })
        pares.sort(key=lambda p: (p["siguiente"]["fecha"] or "", p["organo"]), reverse=True)
        return pares

    return _memo_fichas(con, ("sucesiones", ambito), calcular)


def _claves(lado: dict) -> set:
    return {e["clave"] for e in lado["empresas"]}


def _retencion_de(pares: list[dict], clave: str | set) -> dict:
    """Para la ficha de competidor: los contratos suyos que se renovaron, si los retuvo,
    y los que ganó a otro. `clave` puede ser el conjunto de sus razones sociales
    normalizadas, unidas por NIF como en el ranking."""
    claves = {clave} if isinstance(clave, str) else set(clave)

    def es_suyo(lado):
        return bool(claves & _claves(lado))

    suyos = [p for p in pares if es_suyo(p["previo"])]
    resueltos = [p for p in suyos if p["repite"] is not None]
    return {
        "resueltos": len(resueltos),
        "retenidos": sum(1 for p in resueltos if es_suyo(p["siguiente"])),
        "conservados": [p for p in resueltos if es_suyo(p["siguiente"])],
        "perdidos": [p for p in resueltos if not es_suyo(p["siguiente"])],
        "ganados_a_otros": [p for p in pares if p["repite"] is not None
                            and es_suyo(p["siguiente"])
                            and not es_suyo(p["previo"])],
        "en_marcha": [p for p in suyos if p["repite"] is None],
    }


def _cambios_de_proveedor(pares: list[dict], organo: str) -> dict:
    """Para la ficha de organismo: sus renovaciones, cuántas repitieron y cuáles no."""
    suyos = [p for p in pares if p["organo"] == organo]
    resueltos = [p for p in suyos if p["repite"] is not None]
    return {
        "resueltos": len(resueltos),
        "repite": sum(1 for p in resueltos if p["repite"]),
        "parejas": resueltos,
        "en_marcha": [p for p in suyos if p["repite"] is None],
    }


def _sucesiones_en_rango(con, ambito: Ambito | None, desde: str | None,
                         hasta: str | None) -> list[dict]:
    """Las parejas cuya renovación se publicó dentro del rango (ver `bloque_incumbentes`)."""
    return [p for p in _sucesiones(con, ambito)
            if (not desde or (p["siguiente"]["fecha"] or "")[:7] >= desde)
            and (not hasta or (p["siguiente"]["fecha"] or "")[:7] <= hasta)]


def bloque_incumbentes(con, ambito: Ambito | None, desde: str | None,
                       hasta: str | None) -> dict:
    """¿Se puede desbancar al incumbente? Para la Analítica.

    El rango se aplica a la renovación (cuándo se publicó la segunda), que es cuando se
    decidió si el incumbente seguía.
    """
    pares = _sucesiones_en_rango(con, ambito, desde, hasta)
    resueltos = [p for p in pares if p["repite"] is not None]
    repite = sum(1 for p in resueltos if p["repite"])

    incumbentes: dict = {}
    for p in resueltos:
        for e in p["previo"]["empresas"]:
            d = incumbentes.setdefault(e["clave"], {"empresa": e["nombre"], "contratos": 0,
                                                    "retenidos": 0})
            d["contratos"] += 1
            d["retenidos"] += 1 if e["clave"] in _claves(p["siguiente"]) else 0
    organos: dict = {}
    for p in resueltos:
        d = organos.setdefault(p["organo"], {"organo": p["organo"], "renovaciones": 0,
                                              "cambios": 0})
        d["renovaciones"] += 1
        d["cambios"] += 0 if p["repite"] else 1
    return {
        "renovaciones": len(resueltos),
        "repite": repite,
        "en_marcha": sum(1 for p in pares if p["repite"] is None),
        "suficiente": len(resueltos) >= MINIMO_SUCESIONES_ANALITICA,
        "minimo": MINIMO_SUCESIONES_ANALITICA,
        "incumbentes": sorted(incumbentes.values(),
                              key=lambda d: (-d["contratos"], -d["retenidos"], d["empresa"])
                              )[:TOP_SUCESIONES],
        "organos_que_cambian": sorted(
            (d for d in organos.values() if d["cambios"]),
            key=lambda d: (-d["cambios"], -d["renovaciones"], d["organo"]))[:TOP_SUCESIONES],
        "ultimas": resueltos[:TOP_SUCESIONES],
    }
