"""Lo común a los portales nacionales de los vecinos: buscar por términos y leer fichas.

TenderNed y el portal austriaco funcionan igual: un buscador que devuelve una lista y una
ficha aparte por anuncio. Aquí va cuándo se pregunta y desde qué día; cada conector pone cómo.

A diferencia de `FuenteVecinos`, solo se pide lo de los perfiles y no todo el mercado de TI:
cada ficha es una petición más a un portal que no está pensado para descargarlo entero.
"""

from __future__ import annotations

import hashlib
import logging
import time
from datetime import date, timedelta
from typing import Iterator

from .. import net, progreso
from ..model import Licitacion

log = logging.getLogger(__name__)

# Los mismos dos años que TED y que la carga inicial de Alemania.
MESES = 24


class FuentePorTerminos:
    """El cursor es el de `FuenteVecinos`: el día y una huella de lo que se preguntó. Si
    cambian los términos, se vuelve a pedir la ventana entera."""

    nombre = ""
    titulo = ""          # lo que se lee mientras trabaja
    solape = 3           # días que se vuelven a pedir en cada búsqueda
    pausa_ficha = 0.0    # segundos entre fichas
    # Lo que tarda cada petición, en segundos y medido. Con eso se calcula lo que queda.
    coste_busqueda = 0.35
    coste_ficha = 0.35

    def __init__(self, terminos: list[str], *, meses_atras: int | None = None,
                 hoy: date | None = None):
        self.terminos = terminos
        # Solo la carga inicial dice cuántos meses quiere; con `--backfill`, el año entero.
        self.recorta = meses_atras is not None
        self.meses_atras = meses_atras or MESES
        self.hoy = hoy or date.today()
        self._cursor_nuevo: str | None = None
        self._buscado = 0.0

    def _avance_busqueda(self, n: int, total: int, encontrados: int) -> None:
        """Va por la búsqueda `n` de `total`. Las fichas de lo encontrado hasta ahora ya
        cuentan como trabajo pendiente: al terminar de buscar hay que pedirlas."""
        progreso.peticiones_sueltas()
        self._buscado = total * self.coste_busqueda
        progreso.avance((n - 1) * self.coste_busqueda,
                        self._buscado + encontrados * self.coste_ficha)

    # Lo que pone cada portal.
    def _buscar(self, desde: date, hasta: date) -> dict[str, object]:
        """Lo que encuentra el buscador: {identificador: lo que haga falta para la ficha}."""
        raise NotImplementedError

    def _ficha(self, ide: str, resumen) -> Licitacion | None:
        raise NotImplementedError

    @property
    def _huella(self) -> str:
        return hashlib.sha256("|".join(sorted(self.terminos)).encode("utf-8")).hexdigest()[:12]

    def _inicio_de_la_ventana(self) -> date:
        mes = self.hoy.year * 12 + (self.hoy.month - 1) - (self.meses_atras - 1)
        return date(mes // 12, mes % 12 + 1, 1)

    def _consultar(self, desde: date, hasta: date) -> Iterator[Licitacion]:
        progreso.tarea(self.titulo)
        if not self.terminos:
            return
        encontrados = self._buscar(desde, hasta)
        log.info("%s: %d Bekanntmachungen seit %s", self.nombre, len(encontrados), desde)
        ilegibles = 0
        for n, (ide, resumen) in enumerate(encontrados.items(), 1):
            corta = f"Bekanntmachung {n} von {len(encontrados)}"
            progreso.tarea(f"{self.titulo}, {corta}", corta)
            progreso.avance(self._buscado + (n - 1) * self.coste_ficha,
                            self._buscado + len(encontrados) * self.coste_ficha)
            if self.pausa_ficha and n > 1:
                time.sleep(self.pausa_ficha)
            try:
                lic = self._ficha(ide, resumen)
            except net.ErrorRed as exc:
                # Retirada entre la lista y la ficha: se pierde esa, no las demás.
                if exc.codigo not in (404, 410):
                    raise
                log.info("%s: %s ist nicht mehr abrufbar", self.nombre, ide)
                continue
            if lic is None:
                ilegibles += 1
                continue
            yield lic
        # Una ficha suelta puede venir rota; que lo estén casi todas es que el portal ha
        # cambiado, y callarlo sería decir cada día que no hay nada nuevo.
        if ilegibles > 5 and ilegibles > len(encontrados) / 2:
            raise ValueError(f"{self.nombre}: {ilegibles} von {len(encontrados)} "
                             "Bekanntmachungen nicht lesbar, das Format hat sich geändert")

    def incremental(self, cursor: str | None) -> Iterator[Licitacion]:
        desde = self._inicio_de_la_ventana()
        dia, _, huella = (cursor or "").partition("|")
        if huella == self._huella:
            try:
                desde = date.fromisoformat(dia) - timedelta(days=self.solape)
            except ValueError:
                pass
        yield from self._consultar(desde, self.hoy)
        self._cursor_nuevo = f"{self.hoy.isoformat()}|{self._huella}"

    def historico(self, anio: int) -> Iterator[Licitacion]:
        """Un año. La carga inicial pide tres seguidos para sus 24 meses, y aquí la ventana
        va entera con el último: preguntar cada término tres veces no traería nada más."""
        if self.recorta:
            if anio != self.hoy.year:
                return
            yield from self._consultar(self._inicio_de_la_ventana(), self.hoy)
            if self.meses_atras >= MESES:
                self._cursor_nuevo = f"{self.hoy.isoformat()}|{self._huella}"
        elif anio <= self.hoy.year:
            yield from self._consultar(date(anio, 1, 1), min(date(anio, 12, 31), self.hoy))

    def cursor_nuevo(self) -> str | None:
        return self._cursor_nuevo
