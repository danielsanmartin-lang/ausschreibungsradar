"""Calcular por detrás lo que, si no, calcularía delante la primera ficha que se abre.

Al abrir una licitación, la ficha enseña cuánto rebaja ese organismo y el mercado (ver
`bajas.py`). Para eso hay que pasar por las bajas de toda la IT, unos 70.000 expedientes:
5 s nada más abrir la aplicación, con el disco en frío. Se guardan hasta que entra algo
nuevo, así que lo pagaba la primera ficha de cada sesión y la primera después de cada
búsqueda.

Taparlo con la pantalla de arranque no basta: en esa misma pantalla corre la búsqueda,
que mete licitaciones y tira lo calculado. Así que un hilo mira cada poco si la base ha
cambiado y, cuando ha cambiado y no hay ninguna búsqueda ni actualización en marcha,
recalcula. Mirar cuesta un milisegundo (`bajas._firma`); recalcular, lo de arriba, una vez
por búsqueda. Mientras tanto la ficha usa lo último que hay (`bajas._estadisticas`).

Lo lanza `radar.py serve`, que es lo que arranca la aplicación. No descarga nada, así que
no lo apaga `RADAR_SIN_AUTOMATICA`.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from pathlib import Path

from . import bajas, busqueda, db

log = logging.getLogger(__name__)

# Cada cuánto se mira si hay algo que recalcular. La primera vuelta es al arrancar.
CADA_SEGUNDOS = 15.0


class Precalentador:
    def __init__(self, ruta_bd: Path | str, *, cada: float = CADA_SEGUNDOS):
        self.ruta_bd = ruta_bd
        self.cada = cada
        self._parada = threading.Event()
        self._hilo: threading.Thread | None = None

    def iniciar(self) -> None:
        if self._hilo is not None:
            return
        self._parada.clear()
        self._hilo = threading.Thread(target=self._bucle, name="precalentar", daemon=True)
        self._hilo.start()

    def parar(self) -> None:
        self._parada.set()
        if self._hilo is not None:
            self._hilo.join(timeout=1.0)
        self._hilo = None

    def _bucle(self) -> None:
        while True:
            try:
                self.tic()
            except (sqlite3.Error, OSError) as exc:
                # Una base ocupada o un disco que falla no pueden parar el hilo: se vuelve
                # a intentar en la siguiente vuelta, y si no, la ficha calcula como antes.
                log.warning("Die Preisabschläge ließen sich nicht vorab berechnen: %s", exc)
            except Exception:  # noqa: BLE001 - lo mismo con cualquier otro fallo
                log.exception("Die Vorabberechnung der Preisabschläge ist fehlgeschlagen")
            if self._parada.wait(self.cada):
                return

    def tic(self) -> bool:
        """Una vuelta. True si ha recalculado."""
        from . import actualizacion

        if busqueda.en_marcha() is not None or actualizacion.en_marcha() is not None:
            return False
        con = db.abrir(self.ruta_bd)
        try:
            return bajas.precalentar(con)
        finally:
            con.close()


_ACTUAL: Precalentador | None = None


def iniciar(ruta_bd: Path | str) -> Precalentador:
    """Arranca el precálculo de este proceso. Lo llama `radar.py serve`."""
    global _ACTUAL
    if _ACTUAL is None:
        _ACTUAL = Precalentador(ruta_bd)
        _ACTUAL.iniciar()
    return _ACTUAL
