"""Histórico de bajas: cuánto rebaja cada organismo, por tipo de servicio.

La ficha del organismo ya daba una «baja mediana», pero mezclada: un ayuntamiento que
compra licencias a precio de catálogo y adjudica consultoría con un 25 % de baja salía
con un 12 % que no sirve para ninguna de las dos ofertas. Aquí va desglosada por las
temáticas de `radar/categorias.py` y al lado de la del mercado en esa misma temática,
que es la pregunta que se hace uno al preparar el precio: «¿este organismo aprieta más
o menos que el resto en lo mío?».

Las mismas reglas que la Analítica y las fichas: la mediana y nunca la media; fuera los
pares que no son una baja (adjudicado = licitado, sobrecostes, y más de un 50 %, que suelen
ser precios unitarios o un lote contra el total; `consultas._clasificar_bajas`); y los
anuncios con varios lotes en `raw` solo cuentan si traen el importe de cada lote
(`consultas._par_de_baja`, donde está el porqué).

Por expediente, como todo lo demás: de cada uno, el par de la adjudicación más reciente
(la misma elección que `consultas._por_expediente`), y cuenta en cada temática que tenga
alguno de sus anuncios.

Una pasada sobre toda la IT (unos 70.000 expedientes: 5 s con el disco en frío, nada más
abrir la aplicación, y 0,7 s con la base ya leída) da a la vez el mercado y todos los
organismos, y se guarda hasta que entra algo nuevo en la base. Esa pasada la pagaba la
primera ficha que se abría, y se notaba. Ahora la hace por detrás `precalentar` (lo lanza
`radar.py serve`), y mientras se busca o se recalcula la ficha usa la última que hay: unas
pocas licitaciones nuevas no mueven una mediana de 70.000.
"""

from __future__ import annotations

import threading

from . import busqueda, categorias
from .consultas import _RAW_SI_LOTES, _clasificar_bajas, _mediana_redondeada, _par_de_baja

# Con menos expedientes que esto no se da mediana: con dos, la «mediana» es la media de
# dos contratos. El mismo umbral que la ficha (MINIMO_MEDIANA_FICHA en web/js/fichas.js).
MINIMO_COMPARABLES = 3
TODA_LA_IT = categorias.TODA_LA_IT

_MEMO: dict = {}
_CERROJO = threading.Lock()


def _firma(con) -> tuple:
    """Cambia cuando entra una licitación o cambia una adjudicación (que deja versión).
    No con el triaje: las bajas no dependen de lo que hayas descartado."""
    return tuple(con.execute(
        "SELECT (SELECT MAX(id) FROM licitaciones),"
        "       (SELECT MAX(id) FROM licitaciones_versiones),"
        "       (SELECT valor FROM preferencias WHERE clave = ?)",
        (categorias.CLAVE_VERSION,)).fetchone())


def _pares(con) -> dict:
    """{expediente: (organo, {temáticas}, (presupuesto, adjudicación, raw_lotes))}.

    El presupuesto es el valor estimado: en Alemania no se publica un presupuesto base
    aparte, y la baja se mide contra lo único que hay.

    `raw_lotes` solo viene en los anuncios con varios lotes, y lo resuelve `_calcular`."""
    claves = list(categorias.POR_CLAVE)
    marcas = ", ".join("?" * len(claves))
    expedientes: dict = {}
    elegido: dict = {}
    for g, lid, organo, cat, pres, adj, fecha, raw_lotes in con.execute(
        f"""SELECT COALESCE(l.clave_grupo, CAST(l.id AS TEXT)), l.id, l.organo,
                   c.categoria, COALESCE(l.importe_sin_iva, l.valor_estimado),
                   l.importe_adjudicacion,
                   l.fecha_adjudicacion, {_RAW_SI_LOTES}
              FROM categorias c JOIN licitaciones l ON l.id = c.licitacion_id
             WHERE c.categoria IN ({marcas})
               AND COALESCE(l.importe_sin_iva, l.valor_estimado) > 0
               AND l.importe_adjudicacion > 0""",
        claves,
    ):
        organo_actual, cats, par = expedientes.get(g, (organo, set(), None))
        cats.add(cat)
        orden = (fecha or "", -lid)
        if par is None or orden > elegido[g]:
            elegido[g] = orden
            organo_actual, par = organo, (pres, adj, raw_lotes)
        expedientes[g] = (organo_actual, cats, par)
    return expedientes


def _resumen(pares: list) -> dict:
    bajas = _clasificar_bajas(pares)[0]
    return {"mediana": _mediana_redondeada(bajas, 1) if len(bajas) >= MINIMO_COMPARABLES
            else None, "comparables": len(bajas)}


def _calcular(con) -> dict:
    mercado: dict = {}
    organismos: dict = {}
    for organo, cats, crudo in _pares(con).values():
        par = _par_de_baja(*crudo)
        if par is None:
            continue
        de_organo = organismos.setdefault(organo, {})
        for clave in (TODA_LA_IT, *cats):
            mercado.setdefault(clave, []).append(par)
            de_organo.setdefault(clave, []).append(par)
    return {
        "mercado": {k: _resumen(v) for k, v in mercado.items()},
        "organismos": {o: {k: _resumen(v) for k, v in d.items()}
                       for o, d in organismos.items() if o},
    }


def _calcular_si_falta(con, firma: tuple) -> dict:
    with _CERROJO:
        if firma not in _MEMO:
            datos = _calcular(con)
            _MEMO.clear()
            _MEMO[firma] = datos
        return _MEMO[firma]


def _estadisticas(con) -> dict:
    """Las de la base tal como está, salvo en dos casos en que vale la última que hay:
    mientras una búsqueda va metiendo licitaciones (la firma cambia a cada lote, y cada
    ficha recalcularía) y mientras otro hilo ya está recalculando (esperarlo es justo la
    espera que se quiere quitar). En los dos, en cuanto acaba se pone al día sola."""
    firma = _firma(con)
    vigente = _MEMO.get(firma)
    if vigente is not None:
        return vigente
    anterior = next(iter(_MEMO.values()), None)
    if anterior is not None and (_CERROJO.locked() or busqueda.en_marcha() is not None):
        return anterior
    return _calcular_si_falta(con, firma)


def precalentar(con) -> bool:
    """Calcula ya lo que si no calcularía la próxima ficha. True si ha tenido que
    calcular; False si ya estaba al día."""
    firma = _firma(con)
    if firma in _MEMO:
        return False
    _calcular_si_falta(con, firma)
    return True


def _fila(clave: str, del_organismo: dict | None, mercado: dict) -> dict:
    return {
        "categoria": clave,
        "nombre": categorias.NOMBRES.get(clave, clave) if clave != TODA_LA_IT
                  else "Gesamte IT",
        "mediana": (del_organismo or {}).get("mediana"),
        "comparables": (del_organismo or {}).get("comparables", 0),
        "mercado": mercado.get(clave, {}).get("mediana"),
    }


def de_organismo(con, organo: str) -> dict | None:
    """Para la ficha: la baja del organismo en toda la IT y en cada temática, con la del
    mercado al lado. None si no tiene ningún expediente comparable."""
    stats = _estadisticas(con)
    suyo = stats["organismos"].get(organo)
    if not suyo or not suyo.get(TODA_LA_IT, {}).get("comparables"):
        return None
    temas = [_fila(k, suyo[k], stats["mercado"]) for k in categorias.POR_CLAVE if k in suyo]
    temas.sort(key=lambda f: -f["comparables"])
    return {"total": _fila(TODA_LA_IT, suyo[TODA_LA_IT], stats["mercado"]),
            "por_categoria": temas, "minimo": MINIMO_COMPARABLES}


def para_licitacion(con, organo: str | None, temas: list[str]) -> dict | None:
    """Para la ficha de una licitación: cómo rebaja ese organismo en lo que es ella.

    Las temáticas de la licitación aunque el organismo no tenga ahí bastantes contratos:
    la del mercado sirve igual de referencia. None si no hay nada que decir.
    """
    temas = [t for t in temas if t in categorias.POR_CLAVE]
    stats = _estadisticas(con)
    suyo = (stats["organismos"].get(organo) or {}) if organo else {}
    filas = [_fila(t, suyo.get(t), stats["mercado"]) for t in temas]
    total = _fila(TODA_LA_IT, suyo.get(TODA_LA_IT), stats["mercado"])
    if total["mediana"] is None and not any(f["mediana"] or f["mercado"] for f in filas):
        return None
    return {"organismo": total, "por_categoria": filas, "minimo": MINIMO_COMPARABLES}
