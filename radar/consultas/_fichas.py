"""Las fichas de organismo y de competidor, y la lista de organismos."""

from __future__ import annotations

import re
import sqlite3
from datetime import date

from .. import db
from ._comun import (_a_fecha, _anuncios_del_ambito, _GRUPO, _importe, _mediana_redondeada,
                     _memo_fichas, _nombre_procedimiento, _normalizar_busqueda,
                     _por_expediente, _es_ute, Ambito, conocida_por, empresas_en,
                     nombre_de_empresa, normalizar_empresa)
from ._bandeja import _tarjetas
from ._empresas import _enlazar_por_nif, _nifs_de_cada_una, _ranking_empresas
from ._vencimientos import _clave_mejor_fin
from ._quien_repite import (_cambios_de_proveedor, _ganadores, _retencion_de, _sucesiones,
                            TOP_SUCESIONES)
from ._analitica import (_clasificar_bajas, _clasificar_plazos, _mezcla_de_criterios,
                         _recorridos, _z_de_rangos, TITULARES, TOP_PROCEDIMIENTOS, Z_FIRME)


# --- Fichas de organismo y de competidor ---------------------------------------------
#
# Lo que la Analítica cuenta del mercado entero, contado de UN órgano o de UNA empresa:
# a quién se le vende, contra quién se compite. Con las mismas reglas —por expediente, la
# baja de un solo anuncio, el plazo del primero— y el mismo ámbito, porque la ficha de un
# organismo que contradijera a la pestaña de al lado no serviría de nada.


# Cuánto hacia delante miran las renovaciones de una ficha. Más que los seis meses de la
# Analítica: de un solo órgano hay pocas, y lo útil es ver qué le cae este año y el que
# viene para preparar la visita.
MESES_RENOVACION_FICHA = 24
LIMITE_EXPEDIENTES_FICHA = 100
TOP_FICHA = 10
# De un solo órgano hay pocos pliegos con los criterios publicados: con cinco ya se dice
# cuánto pesa el precio, y la tarjeta dice sobre cuántos.
MINIMO_CRITERIOS_FICHA = 5


def _cifras_de(expedientes: list[dict]) -> dict:
    """Las cifras de cabecera de una ficha: las mismas de la Analítica, en pequeño."""
    importes = sorted(e["imp"] for e in expedientes if e["imp"] is not None)
    bajas = _clasificar_bajas(e["baja"] for e in expedientes if e["baja"])[0]
    plazos = _clasificar_plazos(e["plazo"] for e in expedientes if e["plazo"])[0]
    return {
        "expedientes": len(expedientes),
        "abiertos": sum(1 for e in expedientes if e["viva"]),
        "adjudicados": sum(1 for e in expedientes if e["adjudicados"]),
        "importe_mediano": _mediana_redondeada(importes),
        "baja_mediana": _mediana_redondeada(bajas, 1),
        "baja_comparables": len(bajas),
        "plazo_mediano": _mediana_redondeada(plazos),
        "plazo_expedientes": len(plazos),
    }


def _vencen(anuncios, meses: int = MESES_RENOVACION_FICHA) -> list[dict]:
    """Contratos adjudicados que terminan en los próximos `meses`, uno por expediente."""
    hoy = date.today()
    tope = date(hoy.year + (hoy.month - 1 + meses) // 12, (hoy.month - 1 + meses) % 12 + 1,
                min(hoy.day, 28))
    elegidos: dict = {}
    for f in anuncios:
        fin = _a_fecha(f["fecha_fin"])
        if not f["adjudicatario"] or fin is None or not (hoy <= fin < tope):
            continue
        previo = elegidos.get(f["g"])
        if previo is None or _clave_mejor_fin(f) > _clave_mejor_fin(previo):
            elegidos[f["g"]] = f
    return sorted(
        ({"id": f["id"], "objeto": f["objeto"], "organo": f["organo"],
          "adjudicatario": f["adjudicatario"], "importe": _importe(f),
          "fecha_fin": f["fecha_fin"], "fin_origen": f["fin_origen"], "fin_base": f["fin_base"],
          "duracion_meses": f["duracion_meses"],
          "dias_para_vencer": (_a_fecha(f["fecha_fin"]) - hoy).days}
         for f in elegidos.values()),
        key=lambda v: (v["fecha_fin"], v["id"]),
    )


def _por_mes_del_anio(expedientes: list[dict]) -> list[dict]:
    """En qué meses del año publica: los doce, sumando los años que haya."""
    cuenta = [0] * 12
    for e in expedientes:
        if e["mes"]:
            cuenta[int(e["mes"][5:7]) - 1] += 1
    return [{"mes": i + 1, "expedientes": n} for i, n in enumerate(cuenta)]


def organismos(con: sqlite3.Connection, *, ambito: Ambito | None = None,
               q: str | None = None, limite: int = 200) -> dict:
    """Los órganos que compran en este ámbito, de más a menos expedientes.

    La identidad es el nombre exacto, como en «Quién compra» de la Analítica, y por lo
    mismo que allí (ver `_bloque_organos`): sin NIF en 947 expedientes, juntar por NIF
    perdería más de lo que junta.
    """
    ambito = ambito or Ambito()

    def calcular():
        cuenta: dict = {}
        for e in _por_expediente(_anuncios_del_ambito(con, ambito)):
            nombre = (e["anuncios_filas"][0]["organo"] or "").strip()
            if not nombre:
                continue
            o = cuenta.setdefault(nombre, {"organo": nombre, "expedientes": 0,
                                           "abiertos": 0, "adjudicados": 0, "ultimo": None,
                                           "nivel_admin": None, "organo_padre": None})
            o["expedientes"] += 1
            o["abiertos"] += 1 if e["viva"] else 0
            o["adjudicados"] += 1 if e["adjudicados"] else 0
            if not o["nivel_admin"]:
                o["nivel_admin"] = next((f["nivel_admin"] for f in e["anuncios_filas"] if f["nivel_admin"]), None)
            if not o["organo_padre"]:
                o["organo_padre"] = next((f["organo_padre"] for f in e["anuncios_filas"] if f["organo_padre"]), None)
            if e["primera_publicacion"] and (o["ultimo"] or "") < e["primera_publicacion"]:
                o["ultimo"] = e["primera_publicacion"]
        return sorted(cuenta.values(), key=lambda o: (-o["expedientes"], o["organo"]))

    todos = _memo_fichas(con, ("organismos", ambito), calcular)
    buscado = _normalizar_busqueda(q)
    elegidos = [o for o in todos
                if not buscado or buscado in _normalizar_busqueda(o["organo"])]
    return {"total": len(elegidos), "distintos": len(todos), "items": elegidos[:limite],
            "ambito": ambito.etiqueta}


def _expedientes_de_organismo(con, nombre: str, ambito: Ambito) -> tuple[list, list]:
    """Los anuncios de un órgano en el ámbito y sus expedientes. Los comparten la ficha y
    el desglose de sus gráficos, así que una columna y su lista no pueden discrepar."""
    def calcular():
        anuncios = _anuncios_del_ambito(con, ambito, " AND l.organo = ?", (nombre,))
        return anuncios, _por_expediente(anuncios)

    return _memo_fichas(con, ("expedientes-organismo", nombre, ambito), calcular)


def _expedientes_de_competidor(con, clave: str, ambito: Ambito) -> tuple[list, list, set, list]:
    """Los anuncios que ha ganado una empresa (por razón social normalizada o mismo NIF)
    en el ámbito, sus expedientes, sus razones sociales normalizadas y sus NIF. Compartidos
    por la ficha y el desglose."""
    def calcular():
        todos = _anuncios_del_ambito(con, ambito, " AND l.adjudicatario IS NOT NULL")
        # Las razones sociales que son ella se unen por NIF/CIF como en el ranking de
        # Adjudicatarios (`_enlazar_por_nif`), no solo los anuncios que traen su NIF:
        # la mayoría no lo trae.
        normalizadas: dict = {}
        nifs = _nifs_de_cada_una(todos, normalizadas)
        canonica = _enlazar_por_nif(todos, normalizadas, nifs)
        suya = canonica(clave)
        es: dict = {}

        def es_nombre(nombre):
            if nombre not in es:
                if nombre not in normalizadas:
                    normalizadas[nombre] = normalizar_empresa(nombre)
                c = normalizadas[nombre]
                es[nombre] = bool(c) and canonica(c) == suya
            return es[nombre]

        def es_ella(f):
            return any(es_nombre(n) for n in empresas_en(f["adjudicatario"]))

        anuncios = [f for f in todos if es_ella(f)]
        claves_suyas = {clave} | {normalizadas[n] for n, si in es.items() if si}
        nifs_suyos = sorted({n for c in claves_suyas for n in nifs.get(c, ())})
        return anuncios, _por_expediente(anuncios), claves_suyas, nifs_suyos

    return _memo_fichas(con, ("expedientes-competidor", clave, ambito), calcular)


def _adjudicacion_de(e: dict) -> tuple:
    """El anuncio con la adjudicación más reciente de un expediente ganado, y el año en el
    que cuenta: el de esa adjudicación o, si no se fechó, el de la primera publicación."""
    ultima = max(e["anuncios_filas"], key=lambda f: (f["fecha_adjudicacion"] or "", f["id"]))
    anio = (ultima["fecha_adjudicacion"] or e["primera_publicacion"] or "")[:4] or None
    return ultima, anio


def ficha_organismo(con: sqlite3.Connection, nombre: str, *,
                    ambito: Ambito | None = None) -> dict | None:
    """Todo lo que se sabe de un órgano en este ámbito. None si no tiene expedientes."""
    from .. import bajas, relicitacion  # importan de aquí: a nivel de módulo, circular

    ambito = ambito or Ambito()

    def calcular():
        anuncios, expedientes = _expedientes_de_organismo(con, nombre, ambito)
        if not expedientes:
            return None
        recientes = sorted(expedientes, key=lambda e: (e["primera_publicacion"] or "", e["g"]),
                           reverse=True)
        ranking, distintas = _ranking_empresas(
            [{"g": f["g"], "adjudicatario": f["adjudicatario"],
              "nif_adjudicatario": f["nif_adjudicatario"], "fuente": f["fuente"],
              "importe": _importe(f), "organo": f["organo"]}
             for f in anuncios if f["adjudicatario"]],
            TOP_FICHA)
        anios = sorted({e["mes"][:4] for e in expedientes if e["mes"]})
        # Contacto y jerarquía del órgano (del anuncio más reciente que los traiga).
        recientes_anuncios = sorted(
            anuncios, key=lambda f: (f["fecha_publicacion"] or "", f["id"]), reverse=True
        )
        primero_con = lambda col: next((f[col] for f in recientes_anuncios if f[col]), None)  # noqa: E731
        contacto = {
            "telefono": primero_con("organo_telefono"),
            "email": primero_con("organo_email"),
            "web": primero_con("organo_web"),
            "perfil_url": primero_con("organo_perfil_url"),
            "leitweg_id": primero_con("leitweg_id"),
            "nivel_admin": primero_con("nivel_admin"),
            "organo_padre": primero_con("organo_padre"),
        }
        # Criterios y competencia de este organismo (por expediente). Los tres pesos, del
        # mismo anuncio: de anuncios distintos podrían no sumar 100.
        pesos = [(f["peso_precio"], f["peso_tecnico"], f["peso_subjetivo"]) for f in (
            next((f for f in e["anuncios_filas"] if f["peso_precio"]), None)
            for e in expedientes) if f is not None]
        ofertas_org = sorted(
            n for n in (
                max((f["num_ofertas"] for f in e["anuncios_filas"] if f["num_ofertas"] and f["num_ofertas"] > 0), default=None)
                for e in expedientes
            ) if n is not None
        )
        gana_barato = gana_tecnica = comp_precio = 0
        for e in expedientes:
            n_of = max((f["num_ofertas"] for f in e["anuncios_filas"] if f["num_ofertas"]), default=0)
            omin = min((f["oferta_mas_baja"] for f in e["anuncios_filas"] if f["oferta_mas_baja"] and f["oferta_mas_baja"] > 0), default=None)
            iadj = max((f["importe_adjudicacion"] for f in e["anuncios_filas"] if f["importe_adjudicacion"] and f["importe_adjudicacion"] > 0), default=None)
            if n_of >= 2 and omin and iadj:
                comp_precio += 1
                if iadj <= omin * 1.01:
                    gana_barato += 1
                else:
                    gana_tecnica += 1

        mercado = _mercado(con, ambito)
        datos = {
            "organo": nombre,
            "ambito": ambito.etiqueta,
            "nifs": sorted({f["nif_organo"] for f in anuncios if f["nif_organo"]}),
            "comunidades": sorted({f["bundesland"] for f in anuncios if f["bundesland"]}),
            "contacto": contacto,
            "criterios": {
                "sabidos": len(pesos),
                "mezcla": _mezcla_de_criterios(pesos, MINIMO_CRITERIOS_FICHA),
                "solo_precio": sum(1 for p in pesos if p[0] >= 95),
            },
            "competencia": {
                "sabidos": len(ofertas_org),
                "mediana_ofertas": _mediana_redondeada(ofertas_org, 1) if len(ofertas_org) >= 3 else None,
                "oferta_unica": sum(1 for n in ofertas_org if n == 1),
                "gana_mas_barato": gana_barato,
                "gana_tecnica": gana_tecnica,
                "comparables_precio": comp_precio,
            },
            "cifras": _cifras_de(expedientes),
            "meses": _por_mes_del_anio(expedientes),
            "desde": anios[0] if anios else None,
            "hasta": anios[-1] if anios else None,
            "adjudicatarios": {"empresas": ranking, "distintas": distintas},
            "vencen": _vencen(anuncios),
            "meses_vencen": MESES_RENOVACION_FICHA,
            "abiertos": _tarjetas(con, [e for e in recientes if e["viva"]]),
            "anteriores": _tarjetas(
                con, [e for e in recientes if not e["viva"]][:LIMITE_EXPEDIENTES_FICHA]),
            "anteriores_total": sum(1 for e in expedientes if not e["viva"]),
            "proveedor": _cambios_de_proveedor(_sucesiones(con, ambito), nombre),
            "como_compra": _como_compra(con, ambito, nombre, expedientes),
            # Por temática y con el mercado al lado. Siempre sobre toda la IT, sea cual
            # sea el ámbito: la baja de un organismo en ciberseguridad no depende de qué
            # perfiles tengas. Ver `radar/bajas.py`.
            "bajas": bajas.de_organismo(con, nombre),
            # Lo que suele licitar con un ritmo conocido y cuándo se espera lo siguiente.
            # De lo que casa con tus perfiles, como Vencimientos.
            "relicitaciones": relicitacion.de_organismo(con, nombre),
            "baja_mercado": mercado["precio"]["baja_mediana"],
        }
        datos["titulares"] = _titulares_organismo(datos, _firme_frente_a(
            expedientes, mercado)["baja"])
        return datos

    return _memo_fichas(con, ("organismo", nombre, ambito), calcular)


def ficha_competidor(con: sqlite3.Connection, empresa: str, *,
                     ambito: Ambito | None = None) -> dict | None:
    """Lo que ha ganado una empresa en este ámbito, juntando sus razones sociales.

    La identidad es `normalizar_empresa`, la del ranking de Adjudicatarios: «S2 Grupo»
    tiene que salir aquí con los mismos contratos que allí.
    """
    clave = normalizar_empresa(empresa)
    if not clave:
        return None
    ambito = ambito or Ambito()

    def calcular():
        anuncios, expedientes, claves_suyas, nifs_emp = _expedientes_de_competidor(
            con, clave, ambito)
        if not anuncios:
            return None

        def es_suya(nombre):
            return normalizar_empresa(nombre) in claves_suyas

        # Las razones sociales de ESTA empresa, no el campo `adjudicatario` entero: en un
        # expediente por lotes trae a todas las ganadoras unidas con « · » o «||», y como
        # título se coge la variante más larga, la ficha se titulaba con la lista entera.
        veces: dict = {}
        for f in anuncios:
            for n in empresas_en(f["adjudicatario"]):
                if es_suya(n):
                    veces[n] = veces.get(n, 0) + 1
        variantes = sorted(veces) or [empresa]
        titulo = nombre_de_empresa(variantes)

        # Lo que le toca de cada expediente. Si lo ganó junto a otras, el anuncio no dice
        # cuánto se llevó cada una y se reparte a partes iguales, como el ranking de
        # Adjudicatarios: dárselo entero sumaba a S2 Grupo 7,5 M€ en la ficha y 2,5 M€ en
        # la lista. De cada expediente cuenta el anuncio que más le da.
        suyo: dict = {}
        for f in anuncios:
            importe = _importe(f)
            if importe is None:
                continue
            ganadoras = max(1, len(empresas_en(f["adjudicatario"])))
            previo = suyo.get(f["g"])
            if previo is None or importe / ganadoras > previo[0]:
                suyo[f["g"]] = (importe / ganadoras, ganadoras - 1)

        por_anio: dict = {}
        por_bundesland: dict = {}
        por_organo: dict = {}
        contratos = []
        for e in expedientes:
            ultima, anio = _adjudicacion_de(e)
            imp, con_otras = suyo.get(e["g"], (0, 0))
            for destino, llave in ((por_anio, anio), (por_bundesland, ultima["bundesland"]),
                                   (por_organo, ultima["organo"])):
                if not llave:
                    continue
                d = destino.setdefault(llave, {"expedientes": 0, "importe": 0.0})
                d["expedientes"] += 1
                d["importe"] += imp
            contratos.append({
                "id": ultima["id"], "objeto": ultima["objeto"], "organo": ultima["organo"],
                "bundesland": ultima["bundesland"], "fecha_adjudicacion": ultima["fecha_adjudicacion"],
                "fecha_fin_prevista": ultima["fecha_fin_prevista"],
                "importe": suyo[e["g"]][0] if e["g"] in suyo else None,
                "importe_expediente": e["imp"], "con_otras": con_otras,
            })
        contratos.sort(key=lambda c: (c["fecha_adjudicacion"] or "", c["id"]), reverse=True)
        bajas = _clasificar_bajas(e["baja"] for e in expedientes if e["baja"])[0]

        def lista(d, nombre):
            return sorted(({nombre: k, **v} for k, v in d.items()),
                          key=lambda x: (-x["expedientes"], -x["importe"], x[nombre]))

        mercado = _mercado(con, ambito)
        organos = {(e["anuncios_filas"][0]["organo"] or "").strip() for e in expedientes}

        datos = {
            "empresa": titulo,
            "conocida_por": conocida_por(veces, titulo),
            "variantes": variantes,
            "nifs": nifs_emp,
            "ambito": ambito.etiqueta,
            "cifras": {
                "ganados": len(expedientes),
                "importe": sum(v for v, _ in suyo.values()),
                "baja_mediana": _mediana_redondeada(bajas, 1),
                "baja_comparables": len(bajas),
                "organismos": len(por_organo),
                "comunidades": len(por_bundesland),
            },
            "por_anio": sorted(({"anio": k, **v} for k, v in por_anio.items()),
                               key=lambda x: x["anio"]),
            "comunidades": lista(por_bundesland, "bundesland"),
            "organismos": lista(por_organo, "organo")[:TOP_FICHA],
            "vencen": _vencen(anuncios),
            "meses_vencen": MESES_RENOVACION_FICHA,
            "contratos": contratos[:LIMITE_EXPEDIENTES_FICHA],
            "contratos_total": len(contratos),
            "donde_te_gano": _donde_te_gano(con, claves_suyas, expedientes),
            "retencion": _retencion_de(_sucesiones(con, ambito), claves_suyas),
            "precio": {"empresa": _precio_y_tamano(expedientes), "mercado": mercado["precio"]},
            "rivales": _rivales_y_socios(mercado, claves_suyas, organos - {""}),
        }
        datos["titulares"] = _titulares_competidor(datos, _firme_frente_a(expedientes, mercado))
        return datos

    return _memo_fichas(con, ("competidor", clave, ambito), calcular)


# --- Los titulares de una ficha --------------------------------------------------------
#
# Lo mismo que en la Analítica (`_titulares`): aquí solo cifras, la frase la pone la
# interfaz (`FRASES_FICHA`), y nada se presenta como una diferencia si puede ser azar.

# De qué parte del total se dice que «depende» de un cliente o de un proveedor.
PARTE_QUE_MANDA = 0.4


def _firme_frente_a(expedientes: list[dict], mercado: dict) -> dict:
    """Si el importe y la baja de estos expedientes se apartan de los del mercado más de lo
    que se apartaría un puñado cualquiera."""
    importes = sorted(e["imp"] for e in expedientes if e["imp"] is not None)
    bajas = _clasificar_bajas(e["baja"] for e in expedientes if e["baja"])[0]
    suyas = {"importe": importes, "baja": bajas}
    return {k: len(v) >= 5 and abs(_z_de_rangos(sorted(v), mercado["muestras"][k])) >= Z_FIRME
            for k, v in suyas.items()}


def _titular_baja(suya: float | None, mercado: float | None, firme: bool) -> list[dict]:
    if not firme or suya is None or mercado is None or abs(suya - mercado) < 2:
        return []
    return [{"tipo": "baja_mercado", "suya": suya, "mercado": mercado}]


def _titular_vencen(datos: dict) -> list[dict]:
    if not datos["vencen"]:
        return []
    primero = datos["vencen"][0]
    return [{"tipo": "vencen", "contratos": len(datos["vencen"]), "meses": datos["meses_vencen"],
             "fecha": primero["fecha_fin"], "organo": primero["organo"],
             "adjudicatario": primero["adjudicatario"]}]


def _titulares_competidor(datos: dict, firme: dict) -> list[dict]:
    """Lo que hay que saber de una empresa antes de competir con ella: tres como mucho."""
    # Uno que vence es un contrato; varios son una razón para llamar. Con uno, al final.
    vencen = _titular_vencen(datos)
    salida = vencen if len(datos["vencen"]) > 1 else []
    ella, mercado = datos["precio"]["empresa"], datos["precio"]["mercado"]
    salida += _titular_baja(ella["baja_mediana"], mercado["baja_mediana"], firme["baja"])
    r = datos["retencion"]
    if r["resueltos"] >= 3:
        salida.append({"tipo": "retiene", "retenidos": r["retenidos"], "de": r["resueltos"]})
    c = datos["cifras"]
    mayor = max(datos["organismos"], key=lambda x: x["importe"], default=None)
    if mayor and c["ganados"] >= 5 and c["organismos"] > 1 \
            and mayor["importe"] >= PARTE_QUE_MANDA * c["importe"] > 0:
        salida.append({"tipo": "cliente", "organo": mayor["organo"], "importe": mayor["importe"],
                       "pct": round(100 * mayor["importe"] / c["importe"])})
    if firme["importe"] and mercado["importe_mediano"]:
        razon = ella["importe_mediano"] / mercado["importe_mediano"]
        if razon >= 1.5 or razon <= 0.67:
            salida.append({"tipo": "tamano", "suyo": ella["importe_mediano"],
                           "mercado": mercado["importe_mediano"]})
    if not salida or salida[0]["tipo"] != "vencen":
        salida += vencen
    return salida[:TITULARES]


def _titulares_organismo(datos: dict, baja_firme: bool) -> list[dict]:
    """Lo que hay que saber de un órgano antes de llamarle: tres como mucho."""
    salida: list[dict] = []
    if datos["abiertos"]:
        plazos = sorted(a["fecha_limite_presentacion"] for a in datos["abiertos"]
                        if a.get("fecha_limite_presentacion"))
        salida.append({"tipo": "abiertos", "expedientes": len(datos["abiertos"]),
                       "cierra": plazos[0] if plazos else None})
    fiables = [r for r in datos["relicitaciones"] if r["confianza"] != "baja"]
    if fiables:
        # La que ya debería haber salido, y si no, la que antes toca.
        r = min(fiables, key=lambda r: (not (r["retrasada"] or r["abierta"]), r["desde"]))
        salida.append({"tipo": "proximo", "objeto": r["objeto"], "cuando": r["texto"],
                       "ya": bool(r["retrasada"] or r["abierta"])})
    comp = datos["competencia"]
    if comp["sabidos"] >= 10 and 2 * comp["oferta_unica"] >= comp["sabidos"]:
        salida.append({"tipo": "oferta_unica", "expedientes": comp["oferta_unica"],
                       "de": comp["sabidos"]})
    p = datos["proveedor"]
    if p["resueltos"] >= 3:
        salida.append({"tipo": "proveedor", "repite": p["repite"], "de": p["resueltos"]})
    empresas, adjudicados = datos["adjudicatarios"]["empresas"], datos["cifras"]["adjudicados"]
    if empresas and adjudicados >= 5 and datos["adjudicatarios"]["distintas"] > 1 \
            and empresas[0]["contratos"] >= PARTE_QUE_MANDA * adjudicados:
        salida.append({"tipo": "dominante", "empresa": empresas[0]["empresa"],
                       "contratos": empresas[0]["contratos"], "de": adjudicados})
    salida += _titular_baja(datos["cifras"]["baja_mediana"], datos["baja_mercado"], baja_firme)
    salida += _titular_vencen(datos)
    return salida[:TITULARES]


# --- Lo que va en las fichas además de lo de siempre ----------------------------------


def _procedimiento_de(e: dict) -> str | None:
    for f in e["anuncios_filas"]:
        nombre = _nombre_procedimiento(f["procedimiento"])
        if nombre:
            return nombre
    return None


def _reparto_procedimientos(expedientes: list[dict]) -> list[dict]:
    cuenta: dict = {}
    for e in expedientes:
        nombre = _procedimiento_de(e)
        if nombre:
            cuenta[nombre] = cuenta.get(nombre, 0) + 1
    total = sum(cuenta.values())
    return [{"procedimiento": k, "expedientes": n, "pct": round(100 * n / total)}
            for k, n in sorted(cuenta.items(), key=lambda x: (-x[1], x[0]))][:TOP_PROCEDIMIENTOS]


def _precio_y_tamano(expedientes: list[dict]) -> dict:
    """Importe mediano, baja mediana y por qué procedimiento, de unos expedientes ya
    adjudicados. Lo mismo para la empresa que para el mercado, para poder ponerlos al lado."""
    importes = sorted(e["imp"] for e in expedientes if e["imp"] is not None)
    bajas = _clasificar_bajas(e["baja"] for e in expedientes if e["baja"])[0]
    return {
        "expedientes": len(expedientes),
        "importe_mediano": _mediana_redondeada(importes),
        "importes": len(importes),
        "baja_mediana": _mediana_redondeada(bajas, 1),
        "baja_comparables": len(bajas),
        "procedimientos": _reparto_procedimientos(expedientes),
    }


def _mercado(con, ambito: Ambito) -> dict:
    """Lo que las fichas de competidor comparan con el mercado del mismo ámbito: el precio
    y el tamaño de lo adjudicado, y quién gana en cada órgano. Se calcula una vez por
    ámbito, no una por ficha."""
    def calcular():
        adjudicados = [e for e in _por_expediente(_anuncios_del_ambito(con, ambito))
                       if e["adjudicados"]]
        ganan: dict = {}
        nombres: dict = {}
        for e in adjudicados:
            organo = (e["anuncios_filas"][0]["organo"] or "").strip()
            for clave, nombre in _ganadores(e).items():
                ganan.setdefault(organo, {}).setdefault(clave, 0)
                ganan[organo][clave] += 1
                if len(nombre) > len(nombres.get(clave, "")):
                    nombres[clave] = nombre
        return {
            "precio": _precio_y_tamano(adjudicados), "ganan": ganan, "nombres": nombres,
            "canonica": _enlazar_por_nif([f for e in adjudicados for f in e["adjudicados"]], {}),
            # Las listas enteras, para saber si alguien se aparta de ellas de verdad.
            "muestras": {
                "importe": sorted(e["imp"] for e in adjudicados if e["imp"] is not None),
                "baja": sorted(_clasificar_bajas(
                    e["baja"] for e in adjudicados if e["baja"])[0]),
            },
        }

    return _memo_fichas(con, ("mercado", ambito), calcular)


def _rivales_y_socios(mercado: dict, clave: str | set, organos: set) -> dict:
    """Quién más gana en los órganos donde gana ella, y en qué UTE aparece.

    `clave` puede ser el conjunto de sus razones sociales: con una sola, la otra forma
    de su nombre («Técnicos Asociados Informática» frente a «… (TAISA)») salía como su
    propia rival. Las rivales se juntan por NIF, que Fujitsu salía dos veces («Technology»
    y «Technolgy»); las UTE no, que a veces llevan el NIF de una de sus socias."""
    import re

    claves = {clave} if isinstance(clave, str) else set(clave)
    patron = re.compile(r"(^|\s)(?:" + "|".join(map(re.escape, sorted(claves))) + r")(\s|$)")
    rivales: dict = {}
    for organo in organos:
        for otra, n in mercado["ganan"].get(organo, {}).items():
            if otra in claves or patron.search(otra):
                continue
            d = rivales.setdefault(mercado["canonica"](otra),
                                   {"nombres": set(), "organos": set(), "expedientes": 0})
            d["nombres"].add(mercado["nombres"][otra])
            d["organos"].add(organo)
            d["expedientes"] += n
    socios: dict = {}
    for organo_ganan in mercado["ganan"].values():
        for otra, n in organo_ganan.items():
            if otra not in claves and patron.search(otra) and _es_ute(mercado["nombres"][otra]):
                d = socios.setdefault(otra, {"empresa": mercado["nombres"][otra], "expedientes": 0})
                d["expedientes"] += n
    return {
        "rivales": sorted(({"empresa": nombre_de_empresa(sorted(d["nombres"])),
                            "organismos": len(d["organos"]), "expedientes": d["expedientes"]}
                           for d in rivales.values()),
                          key=lambda d: (-d["organismos"], -d["expedientes"], d["empresa"])
                          )[:TOP_SUCESIONES],
        "socios": sorted(socios.values(), key=lambda d: (-d["expedientes"], d["empresa"])),
    }


def _donde_te_gano(con, clave: str | set, expedientes_suyos: list[dict]) -> dict:
    """Lo que has presentado y se llevó ella, y lo que descartaste por «incumbente atado»
    en órganos donde ella ya tenía un contrato de antes.

    No depende del ámbito: tu triaje es tuyo en todos. Lo de «incumbente atado» es una
    aproximación —que tuviera un contrato anterior en ese órgano no prueba que fuera el de
    ese pliego— y la pantalla lo dice.
    """
    suyas = {clave} if isinstance(clave, str) else set(clave)
    filas = con.execute(
        f"""SELECT l.id, {_GRUPO} AS g, l.objeto, l.organo, l.adjudicatario,
                   l.fecha_publicacion, r.estado, r.motivo_descarte
              FROM revisiones r JOIN licitaciones l ON l.id = r.licitacion_id
             WHERE r.estado = 'presentada'
                OR (r.estado = 'descartado' AND r.motivo_descarte = 'incumbente atado')"""
    ).fetchall()
    grupos: dict = {}
    for f in filas:
        grupos.setdefault(f["g"], []).append(f)

    suyos_por_organo: dict = {}
    for e in expedientes_suyos:
        organo = (e["anuncios_filas"][0]["organo"] or "").strip()
        fecha = e["primera_publicacion"] or ""
        if organo and (organo not in suyos_por_organo or fecha < suyos_por_organo[organo]):
            suyos_por_organo[organo] = fecha

    presentadas = ganadas = 0
    le_gano, atado = [], []
    for anuncios in grupos.values():
        primero = min(anuncios, key=lambda f: (f["fecha_publicacion"] or "9999", f["id"]))
        ultimo = max(anuncios, key=lambda f: (f["fecha_publicacion"] or "", f["id"]))
        item = {"id": ultimo["id"], "objeto": ultimo["objeto"], "organo": ultimo["organo"],
                "fecha": (primero["fecha_publicacion"] or "")[:10] or None}
        if primero["estado"] == "presentada":
            claves = {normalizar_empresa(n) for f in anuncios
                      for n in empresas_en(f["adjudicatario"])}
            claves.discard(None)
            if claves:
                presentadas += 1
                if suyas & claves:
                    ganadas += 1
                    le_gano.append(item)
        else:
            organo = (primero["organo"] or "").strip()
            desde = suyos_por_organo.get(organo)
            if desde is not None and desde < (primero["fecha_publicacion"] or ""):
                atado.append(item)
    orden = lambda i: (i["fecha"] or "", i["id"])  # noqa: E731
    return {
        "presentadas_adjudicadas": presentadas,
        "ganadas_por_ella": ganadas,
        "le_gano": sorted(le_gano, key=orden, reverse=True),
        "incumbente_atado": sorted(atado, key=orden, reverse=True),
    }


def _como_compra(con, ambito: Ambito, nombre: str, expedientes: list[dict]) -> dict:
    """Para la ficha de organismo: por qué procedimiento, cuánto duran sus contratos,
    cuánto tarda en adjudicar, si divide en lotes y sus consultas previas abiertas."""
    duraciones = sorted(
        d for d in (max((f["duracion_meses"] or 0 for f in e["anuncios_filas"]), default=0)
                    for e in expedientes) if d > 0)
    dias = sorted(f["dias"] for f in _recorridos(con, ambito, " AND l.organo = ?", [nombre])
                  if f["dias"] is not None and f["dias"] > 0)

    # Los lotes: el Bekanntmachungsservice los lleva en `raw` cuando hay más de uno, y un
    # `lote_num` es justo lo contrario: el anuncio de un solo lote. TED no lo dice, así que
    # se cuenta sobre los que sí lo podrían decir.
    ids = {f["id"]: e["g"] for e in expedientes for f in e["anuncios_filas"]
           if (f["fuente"] or "").startswith("oeffentlichevergabe")}
    con_lotes: set = set()
    for tanda in db._por_tandas(list(ids)):
        marcas = ", ".join("?" * len(tanda))
        for f in con.execute(
                f"""SELECT id FROM licitaciones WHERE id IN ({marcas})
                     AND COALESCE(json_array_length(json_extract(raw, '$.lotes')), 0) > 1""",
                tanda):
            con_lotes.add(ids[f[0]])
    sabidos = len(set(ids.values()))

    consultas = [e for e in expedientes if e["viva"] and any(
        f["fuente"] == "oeffentlichevergabe:markterkundung" for f in e["anuncios_filas"])]
    return {
        "procedimientos": _reparto_procedimientos(expedientes),
        "duracion_mediana": _mediana_redondeada(duraciones),
        "duraciones": len(duraciones),
        "dias_adjudicar": _mediana_redondeada(dias),
        "recorridos": len(dias),
        "con_lotes": len(con_lotes),
        "lotes_sabidos": sabidos,
        "consultas_abiertas": [
            {"id": e["id"], "objeto": next(f["objeto"] for f in e["anuncios_filas"]
                                           if f["id"] == e["id"]),
             "fecha": (e["primera_publicacion"] or "")[:10] or None}
            for e in sorted(consultas, key=lambda e: e["primera_publicacion"] or "", reverse=True)],
    }
