"""«Ha cambiado algo de lo que sigues»: plazo movido, documentos nuevos, rectificación,
anulación, declarada desierta, cambio de presupuesto, paso a evaluación o cierre inminente.
Va en el mismo aviso al abrir la app que las adjudicaciones.

Hasta la 2.8.0 nada de esto se registraba: la fuente reescribe la misma ficha con el plazo
nuevo y los pliegos corregidos, y la app solo guarda historial de estado, adjudicatario
e importes (`db.CAMPOS_HISTORIAL`). Una ampliación de plazo —justo lo que decide si da
tiempo a presentarse— pasaba sin que nadie lo viera.

Se compara lo que importa con lo que había la última vez que se enseñó, por expediente
(`clave` = `clave_grupo`, o el id), como `avisos_adjudicacion`:

- plazo: el fin de plazo del anuncio más reciente del expediente que lo publica, sin
  contar la consulta previa (su plazo es otro). Ampliado, adelantado o publicado.
- documentos: las URL de pliegos de todos sus anuncios; las nuevas.
- rectificaciones: anuncios de corrección de TED (`corr`) en el expediente.
- anulación: algún anuncio anulado o desistido.
- resuelta / desierta: el expediente pasa a estado `aufgehoben`.
- evaluación: el expediente pasa a fase de `in_wertung`.
- importe: cambio en el importe de referencia / presupuesto.
- cierre inminente: quedan `DIAS_CIERRE_INMINENTE` (3) días o menos para el cierre de un
  expediente vivo que sigues.

Lo que se sigue desde antes no avisa de golpe: `preparar` apunta la foto actual de lo
que no tiene ninguna (o completa las columnas nuevas), cada vez que arranca el servidor.
Y al empezar a seguir algo, `reconocer` apunta la foto de ese momento: lo estás viendo.
"""

from __future__ import annotations

import json
from datetime import date

from . import db
from .avisos_adjudicacion import _claves_seguidas, _donde, recordar
from .model import (
    ESTADO_ANULADA, ESTADO_EVALUACION, ESTADO_PREVIO, ESTADO_RESUELTA, ESTADOS_VIVOS,
)

# Cuántos días antes del cierre se lanza el recordatorio de cierre inminente.
DIAS_CIERRE_INMINENTE = 3


def _dias_hasta(fecha_iso: str | None, hoy: date) -> int | None:
    if not fecha_iso:
        return None
    try:
        return (date.fromisoformat(fecha_iso[:10]) - hoy).days
    except ValueError:
        return None


def _foto(con, clave: str, hoy: date | None = None) -> dict | None:
    """Lo que se compara del expediente, y la ficha que se enseña."""
    donde, params = _donde(clave)
    filas = con.execute(
        f"""SELECT id, objeto, organo, estado, estado_origen, fecha_limite_presentacion,
                   urls_pliegos, fecha_publicacion, fecha_actualizacion,
                   importe_referencia, importe_sin_iva, valor_estimado
              FROM licitaciones WHERE {donde}
             ORDER BY COALESCE(fecha_actualizacion, fecha_publicacion) DESC, id DESC""",
        params,
    ).fetchall()
    if not filas:
        return None
    plazo = next((f["fecha_limite_presentacion"] for f in filas
                  if f["fecha_limite_presentacion"] and f["estado"] != ESTADO_PREVIO), None)
    pliegos: list[str] = []
    for f in filas:
        try:
            urls = json.loads(f["urls_pliegos"] or "[]")
        except ValueError:
            urls = []
        pliegos += [u for u in urls if isinstance(u, str) and u not in pliegos]
    # La cara: el anuncio que no es la consulta previa, como en `avisos_adjudicacion`.
    cara = next((f for f in filas if f["estado"] != ESTADO_PREVIO), filas[0])
    importe = next(
        (f["importe_referencia"] for f in filas
         if f["importe_referencia"] is not None and f["estado"] != ESTADO_PREVIO),
        cara["importe_referencia"],
    )
    hoy_d = hoy or date.today()
    dias = _dias_hasta(plazo, hoy_d)
    cierre_inminente = (
        plazo[:10]
        if (plazo and cara["estado"] in ESTADOS_VIVOS
            and dias is not None and 0 <= dias <= DIAS_CIERRE_INMINENTE)
        else None
    )
    return {
        "clave": clave,
        "id": cara["id"],
        "objeto": cara["objeto"],
        "organo": cara["organo"],
        "plazo": plazo,
        "pliegos": pliegos,
        "rectificaciones": sorted(str(f["id"]) for f in filas
                                  if (f["estado_origen"] or "").lower() == "corr"),
        "anulada": any(f["estado"] == ESTADO_ANULADA for f in filas),
        "estado": cara["estado"],
        "importe": float(importe) if importe is not None else None,
        "cierre_inminente": cierre_inminente,
    }


def _guardadas(con) -> dict[str, dict]:
    salida = {}
    for f in con.execute(
        "SELECT clave, plazo, pliegos, rectificaciones, anulada, estado, importe, cierre_inminente"
        " FROM avisos_cambios"
    ):
        salida[f["clave"]] = {
            "plazo": f["plazo"],
            "pliegos": json.loads(f["pliegos"] or "[]"),
            "rectificaciones": json.loads(f["rectificaciones"] or "[]"),
            "anulada": bool(f["anulada"]),
            "estado": f["estado"],
            "importe": f["importe"],
            "cierre_inminente": f["cierre_inminente"],
        }
    return salida


def _apuntar(con, fotos: list[dict], *, solo_nuevas: bool = False) -> int:
    momento = db.ahora()
    verbo = "INSERT OR IGNORE" if solo_nuevas else "INSERT OR REPLACE"
    con.executemany(
        f"""{verbo} INTO avisos_cambios
               (clave, plazo, pliegos, rectificaciones, anulada, estado, importe,
                cierre_inminente, visto_en)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [(f["clave"], f["plazo"], json.dumps(f["pliegos"], ensure_ascii=False),
          json.dumps(f["rectificaciones"]), int(f["anulada"]),
          f.get("estado"), f.get("importe"), f.get("cierre_inminente"), momento)
         for f in fotos],
    )
    return len(fotos)


def _dia(fecha: str | None) -> str | None:
    return fecha[:10] if fecha else None


def cambios(antes: dict, ahora: dict, hoy: date | None = None) -> list[dict]:
    """Lo que ha cambiado entre dos fotos, en el orden en que se enseña."""
    salida = []
    if ahora["anulada"] and not antes["anulada"]:
        salida.append({"tipo": "anulada"})
    # Declarada desierta / resuelta (sin estar anulada ya).
    if (antes.get("estado") is not None
            and ahora.get("estado") == ESTADO_RESUELTA
            and antes.get("estado") != ESTADO_RESUELTA
            and not ahora["anulada"]):
        salida.append({"tipo": "resuelta"})
    # Por día: una republicación que solo cambia la hora o la zona horaria no es noticia.
    a, b = _dia(antes["plazo"]), _dia(ahora["plazo"])
    if a and b and a != b:
        salida.append({"tipo": "plazo_ampliado" if b > a else "plazo_adelantado",
                       "antes": antes["plazo"], "ahora": ahora["plazo"]})
    elif b and not a:
        salida.append({"tipo": "plazo_publicado", "ahora": ahora["plazo"]})
    # Cierre inminente (≤ 3 días): solo para expedientes vivos, una vez por fecha límite.
    hoy_d = hoy or date.today()
    dias = _dias_hasta(ahora["plazo"], hoy_d)
    if (ahora.get("estado") in ESTADOS_VIVOS
            and b and dias is not None and 0 <= dias <= DIAS_CIERRE_INMINENTE
            and antes.get("cierre_inminente") != b):
        salida.append({"tipo": "cierre_inminente", "dias": dias, "ahora": ahora["plazo"]})
    # Paso a evaluación.
    if (antes.get("estado") is not None
            and ahora.get("estado") == ESTADO_EVALUACION
            and antes.get("estado") != ESTADO_EVALUACION):
        salida.append({"tipo": "evaluacion"})
    # Cambio de presupuesto / valor estimado.
    imp_antes, imp_ahora = antes.get("importe"), ahora.get("importe")
    if (imp_antes is not None and imp_ahora is not None
            and abs(imp_ahora - imp_antes) >= 1.0):
        salida.append({"tipo": "importe_cambiado", "antes": imp_antes, "ahora": imp_ahora})
    nuevos = [u for u in ahora["pliegos"] if u not in set(antes["pliegos"])]
    if nuevos:
        salida.append({"tipo": "documentos", "n": len(nuevos), "urls": nuevos})
    nuevas = [r for r in ahora["rectificaciones"] if r not in set(antes["rectificaciones"])]
    if nuevas:
        salida.append({"tipo": "rectificacion", "n": len(nuevas)})
    return salida


def pendientes(con, hoy: date | None = None) -> list[dict]:
    """Lo que sigues y ha cambiado desde la última vez que se enseñó.

    Lo que no tiene foto todavía no avisa: la tendrá en cuanto arranque el servidor.
    """
    hoy_d = hoy or date.today()
    guardadas = _guardadas(con)
    salida = []
    for clave in _claves_seguidas(con):
        antes = guardadas.get(clave)
        if antes is None:
            continue
        ahora = _foto(con, clave, hoy=hoy_d)
        if ahora is None:
            continue
        hechos = cambios(antes, ahora, hoy=hoy_d)
        if hechos:
            salida.append({
                "clave": clave, "id": ahora["id"], "objeto": ahora["objeto"],
                "organo": ahora["organo"], "plazo": ahora["plazo"], "cambios": hechos,
            })
    # Lo urgente primero: cierre inminente, plazo movido, anulada o desierta.
    urgentes = ("cierre_inminente", "plazo_ampliado", "plazo_adelantado", "plazo_publicado",
                "anulada", "resuelta")
    salida.sort(key=lambda c: (not any(h["tipo"] in urgentes for h in c["cambios"]),
                               c["plazo"] or ""))
    return salida


def marcar_vistos(con, claves: list[str] | None = None, hoy: date | None = None) -> int:
    """«OK»: se apunta la foto de ahora de lo enseñado. Sin claves, de todo lo pendiente."""
    hoy_d = hoy or date.today()
    elegidas = None if claves is None else set(claves)
    vistos = [c for c in pendientes(con, hoy=hoy_d)
              if elegidas is None or c["clave"] in elegidas]
    # Antes de pisar la foto: después ya no se sabe qué había cambiado.
    recordar(con, "cambio", vistos)
    fotos = [f for f in (_foto(con, c["clave"], hoy=hoy_d) for c in vistos) if f]
    return _apuntar(con, fotos)


def reconocer(con, lic_id: int, hoy: date | None = None) -> int:
    """Al seguir algo: lo estás viendo tal como está ahora."""
    hoy_d = hoy or date.today()
    fotos = [f for f in (_foto(con, c, hoy=hoy_d) for c in _claves_seguidas(con, lic_id)) if f]
    return _apuntar(con, fotos)


def preparar(con, hoy: date | None = None) -> int:
    """La foto de lo que se sigue y aún no tiene ninguna (o le faltan columnas nuevas).
    En cada arranque: es barato (solo lo que sigues) y recoge lo seguido por caminos
    que no pasan por `reconocer`."""
    hoy_d = hoy or date.today()
    guardadas = _guardadas(con)
    fotos_nuevas = [f for f in (_foto(con, c, hoy=hoy_d) for c in _claves_seguidas(con)
                                if c not in guardadas) if f]
    n = _apuntar(con, fotos_nuevas, solo_nuevas=True)
    # Rellenar estado e importe en fotos antiguas (anteriores a esta versión) sin disparar
    # falsos avisos al actualizar.
    actualizaciones = []
    for clave, g in guardadas.items():
        if g.get("estado") is None:
            f = _foto(con, clave, hoy=hoy_d)
            if f:
                actualizaciones.append((f["estado"], f["importe"], clave))
    if actualizaciones:
        con.executemany(
            "UPDATE avisos_cambios SET estado = ?, importe = COALESCE(importe, ?) WHERE clave = ?",
            actualizaciones,
        )
    con.commit()
    return n
