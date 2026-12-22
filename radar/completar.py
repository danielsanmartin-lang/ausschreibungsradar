"""Releer los ZIP ya descargados para rellenar lo que un radar viejo no leía.

La versión 2 empezó a leer del eForms cuántas ofertas se presentan, los criterios de
adjudicación, las prórrogas, el contacto de la Vergabestelle y el resultado de cada lote.
Pero solo en lo que entra a partir de ahí: en una base de la 1.x, «¿Cuántos compiten?»
saldría vacío. El dato está en los ZIP de `data/cache`, que ya se habían bajado.

`ingest --backfill` también los relee, pero hace mucho más de lo que hace falta: guarda
cada ficha entera, pide lo que falte y reevalúa. Aquí no se descarga nada, no se crean
fichas y no cambia ninguna coincidencia: solo se rellena (ver `db.completar_enriquecidos`).

Interpretar los anuncios es casi todo el tiempo, así que se reparte entre procesos. Escribe
uno solo, que es como funciona SQLite, y por lotes: mientras corre se puede seguir triando.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import zipfile
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Callable, Iterable

from . import db, rutas

FICHEROS_POR_TAREA = 500
PROCESOS_MAXIMO = 4

# `ov_ocds_2026-03.zip` es un mes entero y `ov_ocds_2026-12-16.zip`, un día.
_NOMBRE_ZIP = re.compile(r"^ov_ocds_(?P<periodo>\d{4}-\d{2}(?:-\d{2})?)\.zip$")


def zips_en_cache(cache: Path | None = None, anios: Iterable[int] = ()) -> list[tuple[Path, Path]]:
    """Los periodos descargados en los dos formatos, del más nuevo al más viejo.

    Hace falta el eForms: es el que trae lo que se viene a rellenar.
    """
    cache = Path(cache or rutas.CACHE)
    anios = {str(a) for a in anios}
    hallados = []
    for ruta in cache.glob("ov_ocds_*.zip"):
        m = _NOMBRE_ZIP.match(ruta.name)
        if not m or (anios and m["periodo"][:4] not in anios):
            continue
        xml = ruta.with_name(f"ov_eforms_{m['periodo']}.zip")
        if xml.exists() and zipfile.is_zipfile(ruta) and zipfile.is_zipfile(xml):
            # «2026-12-16» antes que «2026-12»: los días son lo último que se ha traído.
            hallados.append((m["periodo"], ruta, xml))
    hallados.sort(key=lambda x: (x[0][:7], x[0]), reverse=True)
    return [(ruta, xml) for _, ruta, xml in hallados]


def ordenar(nombres: Iterable[str]) -> list[str]:
    """Los anuncios de un ZIP, con la versión más alta de cada uno por delante.

    El orden importa: un anuncio corregido el mismo día sale dos veces, y de las versiones
    que no son la guardada se queda la primera que se lee.
    """
    return sorted((n for n in nombres if n.lower().endswith(".json")), reverse=True)


def ficha_ligera(lic) -> dict | None:
    """Lo que necesita `db.completar_enriquecidos`, o None si no trae nada que rellenar."""
    d = {c: getattr(lic, c) for c in db.CAMPOS_ENRIQUECIDOS}
    d["documentos"] = lic.documentos_json
    d["adjudicatario_pyme"] = lic.adjudicatario_pyme_int
    raw = lic.raw or {}
    if raw.get("adjudicaciones"):
        d["raw"] = json.dumps(raw, ensure_ascii=False, default=str)
    d = {c: v for c, v in d.items() if v is not None}
    if not d:
        return None
    d.update(fuente=lic.fuente, id_externo=lic.id_externo,
             fecha_actualizacion=lic.fecha_actualizacion, adjudicatario=lic.adjudicatario)
    return d


def _leer(tarea: tuple[str, str, list[str]]) -> list[dict]:
    """En otro proceso: interpreta unos cuantos anuncios de un ZIP."""
    from .sources import eforms
    from .sources.oeffentlichevergabe import parsear_release

    ruta, ruta_xml, nombres = tarea
    fichas = []
    with zipfile.ZipFile(ruta) as zf, zipfile.ZipFile(ruta_xml) as xml:
        for nombre in nombres:
            try:
                extra = eforms.leer(xml.read(f"{Path(nombre).stem}.xml"))
                lic = parsear_release(json.loads(zf.read(nombre)), **extra)
            except (KeyError, ValueError, SyntaxError):  # ET.ParseError es un SyntaxError
                continue
            ficha = ficha_ligera(lic) if lic is not None else None
            if ficha:
                fichas.append(ficha)
    return fichas


def _en_ventana(grupo: ProcessPoolExecutor, procesos: int):
    """Como `grupo.map`, en orden, pero sin adelantarse más de unas tareas.

    `map` las encarga todas de golpe: si leer va más deprisa que escribir, el mes entero
    —decenas de miles de fichas— se acumula en memoria esperando su turno.
    """
    def mapa(funcion, tareas):
        pendientes: deque = deque()
        for tarea in tareas:
            pendientes.append(grupo.submit(funcion, tarea))
            if len(pendientes) >= procesos * 2:
                yield pendientes.popleft().result()
        while pendientes:
            yield pendientes.popleft().result()

    return mapa


def completar(con: sqlite3.Connection, *, cache: Path | None = None, anios: Iterable[int] = (),
              procesos: int | None = None, avisar: Callable[[str], None] = lambda _: None) -> dict:
    """Relee los ZIP y rellena. Devuelve cuántas fichas ha mirado y escrito."""
    zips = zips_en_cache(cache, anios)
    total = {"zips": len(zips), "leidas": 0, "escritas": 0}
    if not zips:
        return total
    if procesos is None:
        procesos = min(PROCESOS_MAXIMO, max(1, (os.cpu_count() or 2) - 1))

    def recorrer(mapa):
        for ruta, xml in zips:
            with zipfile.ZipFile(ruta) as zf:
                nombres = ordenar(zf.namelist())
            tareas = [(str(ruta), str(xml), nombres[i:i + FICHEROS_POR_TAREA])
                      for i in range(0, len(nombres), FICHEROS_POR_TAREA)]
            leidas = escritas = 0
            # Los dos mapas conservan el orden de las tareas, y de él depende qué versión manda.
            for fichas in mapa(_leer, tareas):
                for f in fichas:
                    leidas += 1
                    escritas += db.completar_enriquecidos(con, f)
                con.commit()
            total["leidas"] += leidas
            total["escritas"] += escritas
            periodo = _NOMBRE_ZIP.match(ruta.name)["periodo"]
            avisar(f"  {periodo}: {leidas:,} Bekanntmachungen gelesen, {escritas:,} ergänzt"
                   .replace(",", "."))

    if procesos == 1:
        recorrer(map)
    else:
        with ProcessPoolExecutor(max_workers=procesos) as grupo:
            recorrer(_en_ventana(grupo, procesos))
    return total
