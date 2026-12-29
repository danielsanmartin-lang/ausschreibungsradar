"""Relicitación esperada: cuándo debería salir el siguiente pliego de un contrato.

Vencimientos dice cuándo acaba un contrato; lo que se quiere saber para llamar al
cliente es cuándo saldrá el pliego que lo renueva, porque es antes de eso cuando todavía
se puede influir en lo que pide. Dos maneras de deducirlo, de más a menos fiable:

1. **Por su historia.** Las renovaciones que ya se han visto (`consultas._sucesiones`:
   mismo órgano, objeto parecido, al menos tres meses después) forman cadenas: este
   contrato renovó a otro, que a su vez renovó a otro. Con dos o más publicaciones se
   sabe cada cuánto licita, y la siguiente se espera a ese mismo intervalo de la última.
   Confianza **alta** con tres o más publicaciones y un ritmo regular; **media** con dos,
   o con un ritmo irregular.
2. **Por el fin del contrato actual**, si no hay historia: el pliego suele salir entre
   seis y dos meses antes de que acabe. Confianza **baja**.

El ritmo no puede adelantarse al contrato que hay en vigor: el Bundesbank adjudicó su correo
hasta mediados de 2029 y salía como pliego con retraso, porque lo había licitado dos veces en
poco tiempo. Si la ventana del ritmo se cierra antes de que se abra la del fin del contrato,
manda la del fin, con confianza baja.

Si el contrato ya tiene renovación publicada no hay nada que esperar: Vencimientos ya
dice «después publicó».

Y un aviso cuando se abre la ventana: al entrar en la app, con el de las adjudicaciones
(ver `avisos_adjudicacion`), «debería salir en las próximas semanas: buen momento para
llamar». Solo de las de confianza alta o media: las de confianza baja son todos los
contratos que vencen, y eso ya es la lista de Vencimientos.
"""

from __future__ import annotations

from datetime import date, timedelta

from . import db
from .model import ESTADO_ANULADA, ESTADO_PREVIO, ESTADO_RESUELTA, ESTADOS_VIVOS

# Cuándo sale el pliego respecto al fin del contrato, si no hay historia: entre seis y
# dos meses antes. Es lo que tarda un expediente en prepararse, publicarse y adjudicarse.
DIAS_ANTES_DEL_FIN = (180, 60)
# El margen de la ventana a cada lado de la fecha esperada: la dispersión de sus
# intervalos, entre un mes y tres.
MARGEN_MINIMO, MARGEN_MAXIMO = 30, 90
# Un ritmo es regular si ningún intervalo se aparta de la mediana más de esto.
DISPERSION_REGULAR = 60
# Se avisa cuando falta esto o menos para que se abra la ventana: tiempo para llamar.
DIAS_AVISO_ANTES = 60
# Una ventana que pasó hace más de esto sin pliego ya no se espera: o se renovó con otro
# título, o se ha prorrogado, o no se va a renovar.
DIAS_RETRASO_MAXIMO = 365
# Los estados en los que un expediente sin adjudicatario no es un contrato: sin resolver o
# anulado. Uno adjudicado que no dice a quién sí lo es: hay contrato y falta el nombre.
ESTADOS_SIN_CONTRATO = ESTADOS_VIVOS | {ESTADO_RESUELTA, ESTADO_ANULADA}

ALTA, MEDIA, BAJA = "alta", "media", "baja"
_MESES = ("Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez")


def _fecha(valor) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def _mes(d: date) -> str:
    return f"{_MESES[d.month - 1]} {d.year}"


def texto_ventana(desde: date, hasta: date) -> str:
    """«Mär–Mai 2027», «Dez 2026–Feb 2027» o «Mär 2027»."""
    if (desde.year, desde.month) == (hasta.year, hasta.month):
        return _mes(desde)
    if desde.year == hasta.year:
        return f"{_MESES[desde.month - 1]}–{_MESES[hasta.month - 1]} {hasta.year}"
    return f"{_mes(desde)}–{_mes(hasta)}"


def _mediana(valores: list[float]) -> float:
    v = sorted(valores)
    mitad = len(v) // 2
    return v[mitad] if len(v) % 2 else (v[mitad - 1] + v[mitad]) / 2


def cadenas(con) -> tuple[dict, set]:
    """({expediente: [fechas de publicación de su cadena, de la más antigua a él]},
    {expedientes que ya tienen renovación publicada}), sobre todos los perfiles."""
    from .consultas import _sucesiones

    anterior: dict = {}
    fecha: dict = {}
    renovados: set = set()
    for p in _sucesiones(con):
        previo, siguiente = p["previo"], p["siguiente"]
        anterior[siguiente["g"]] = previo["g"]
        fecha[previo["g"]] = _fecha(previo["fecha"])
        fecha[siguiente["g"]] = _fecha(siguiente["fecha"])
        renovados.add(previo["g"])
    historia: dict = {}
    for g in fecha:
        fechas, actual, vistos = [], g, set()
        while actual is not None and actual not in vistos:
            vistos.add(actual)
            if fecha.get(actual):
                fechas.append(fecha[actual])
            actual = anterior.get(actual)
        historia[g] = sorted(fechas)
    return historia, renovados


def prediccion(e: dict, historia: dict, renovados: set, hoy: date) -> dict | None:
    """La relicitación esperada de un expediente de Vencimientos, o None."""
    clave = e["clave"]
    if clave in renovados:
        return None
    fin = _fecha(e.get("fecha_fin"))
    por_fin = fin and tuple(fin - timedelta(days=d) for d in DIAS_ANTES_DEL_FIN)
    fechas = historia.get(clave) or []
    if len(fechas) >= 2:
        intervalos = [(b - a).days for a, b in zip(fechas, fechas[1:])]
        mediana = _mediana(intervalos)
        dispersion = max(abs(i - mediana) for i in intervalos)
        margen = int(min(MARGEN_MAXIMO, max(MARGEN_MINIMO, dispersion)))
        esperada = fechas[-1] + timedelta(days=round(mediana))
        desde, hasta = esperada - timedelta(days=margen), esperada + timedelta(days=margen)
        confianza = ALTA if len(fechas) >= 3 and dispersion <= DISPERSION_REGULAR else MEDIA
        veces = ", ".join(_mes(f) for f in fechas[:-1]) + f" und {_mes(fechas[-1])}"
        motivo = f"ausgeschrieben im {veces}"
        if por_fin and por_fin[0] > hasta:
            (desde, hasta), confianza = por_fin, BAJA
            motivo += f", der laufende Vertrag endet aber erst am {fin.strftime('%d.%m.%Y')}"
    elif por_fin:
        (desde, hasta), confianza = por_fin, BAJA
        motivo = f"laut Ende des laufenden Vertrags ({fin.strftime('%d.%m.%Y')})"
    else:
        return None
    if (hoy - hasta).days > DIAS_RETRASO_MAXIMO:
        return None
    return {
        "desde": desde.isoformat(),
        "hasta": hasta.isoformat(),
        "texto": texto_ventana(desde, hasta),
        "confianza": confianza,
        "motivo": motivo,
        # Ya debería haber salido y no ha salido: o está al caer, o se ha prorrogado.
        "retrasada": hasta < hoy,
        "abierta": desde <= hoy <= hasta,
        "dias_para_abrir": (desde - hoy).days,
    }


def anotar(con, expedientes: list[dict], hoy: date | None = None) -> None:
    """Pone `relicitacion` en cada expediente de Vencimientos."""
    if not expedientes:
        return
    hoy = hoy or date.today()
    historia, renovados = cadenas(con)
    for e in expedientes:
        e["relicitacion"] = prediccion(e, historia, renovados, hoy)


def _expedientes(con) -> list[dict]:
    from .consultas import _expedientes_prospeccion, _marcar_renovaciones
    from .consultas._quien_repite import DIAS_MINIMOS_SUCESION

    todos = _expedientes_prospeccion(con, None)
    # Antes de quitar nada: «danach veröffentlicht» mira todo lo del órgano. En «Heute» se
    # propone como posible renovación, así que se le pide lo que a cualquiera de ellas.
    _marcar_renovaciones(todos, DIAS_MINIMOS_SUCESION)
    return [e for e in todos if e["prospeccion"]["estado"] != "descartado"]


def _sin_adjudicar(con, claves: list[str]) -> set[str]:
    """Los expedientes que no son un contrato: nadie dice quién ganó en NINGUNO de sus
    anuncios —case o no con tus perfiles— y el último, dejando aparte los previos, está en
    ESTADOS_SIN_CONTRATO. Muchos pliegos publican hasta cuándo duraría el contrato, y con eso
    uno todavía en plazo salía como que su renovación iba con retraso."""
    anuncios: dict[str, list] = {}
    for tanda in db._por_tandas(claves):
        for f in con.execute(
                "SELECT clave_grupo, id, estado, adjudicatario, fecha_publicacion"
                f" FROM licitaciones WHERE clave_grupo IN ({', '.join('?' * len(tanda))})", tanda):
            anuncios.setdefault(f["clave_grupo"], []).append(f)
    salida = set()
    for clave, lista in anuncios.items():
        ultimo = max(lista, key=lambda a: (a["estado"] != ESTADO_PREVIO,
                                           a["fecha_publicacion"] or "", a["id"]))["estado"]
        if ultimo in ESTADOS_SIN_CONTRATO and not any(
                (a["adjudicatario"] or "").strip() for a in lista):
            salida.add(clave)
    return salida


def _para_avisar(con) -> list[dict]:
    """Los que merecen un aviso: sin los de encaje dudoso, que son un curso de ofimática
    con un módulo de ciberseguridad, ni lo que no se adjudicó, que no tiene a quién le
    acabe nada."""
    from .consultas import en_dudosos

    exps = [e for e in _expedientes(con) if not en_dudosos(e)]
    fuera = _sin_adjudicar(con, [e["clave"] for e in exps if not e["adjudicatario"]])
    return [e for e in exps if e["clave"] not in fuera]


def de_organismo(con, organo: str, hoy: date | None = None) -> list[dict]:
    """Para su ficha: lo que suele licitar con ritmo conocido y cuándo se espera."""
    hoy = hoy or date.today()
    suyos = [e for e in _expedientes(con) if e["organo"] == organo]
    anotar(con, suyos, hoy)
    salida = [{"id": e["id"], "objeto": e["objeto"], **e["relicitacion"]}
              for e in suyos
              if e.get("relicitacion") and e["relicitacion"]["confianza"] != BAJA]
    salida.sort(key=lambda r: r["desde"])
    return salida


# --- El aviso al abrir -------------------------------------------------------------


def pendientes(con, hoy: date | None = None) -> list[dict]:
    """Las relicitaciones de confianza alta o media cuya ventana se abre ya (o en menos
    de DIAS_AVISO_ANTES) y de las que todavía no se ha avisado con esta ventana."""
    hoy = hoy or date.today()
    expedientes = _para_avisar(con)
    anotar(con, expedientes, hoy)
    vistos = {f[0]: f[1] for f in con.execute(
        "SELECT clave, desde FROM avisos_relicitacion")}
    salida = []
    for e in expedientes:
        r = e.get("relicitacion")
        if not r or r["confianza"] == BAJA or r["retrasada"]:
            continue
        if r["dias_para_abrir"] > DIAS_AVISO_ANTES or vistos.get(e["clave"]) == r["desde"]:
            continue
        salida.append({"clave": e["clave"], "id": e["id"], "objeto": e["objeto"],
                       "organo": e["organo"], "adjudicatario": e.get("adjudicatario"),
                       **r})
    salida.sort(key=lambda r: r["desde"])
    return salida


def marcar_vistas(con, claves: list[str] | None = None, hoy: date | None = None) -> int:
    """«OK»: no se vuelve a avisar de esa ventana (sí de la siguiente, si cambia)."""
    pendiente = pendientes(con, hoy)
    if claves is not None:
        elegidas = set(claves)
        pendiente = [r for r in pendiente if r["clave"] in elegidas]
    momento = db.ahora()
    con.executemany(
        """INSERT INTO avisos_relicitacion (clave, desde, visto_en) VALUES (?, ?, ?)
           ON CONFLICT(clave) DO UPDATE SET desde = excluded.desde,
                                            visto_en = excluded.visto_en""",
        [(r["clave"], r["desde"], momento) for r in pendiente])
    return len(pendiente)
