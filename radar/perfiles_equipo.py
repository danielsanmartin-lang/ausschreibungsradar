"""Los términos de búsqueda del equipo: los mismos para todos, sin pisar a nadie.

Cada uno tenía los suyos. La app se repartía con `suchprofile.beispiel.json`, una plantilla
genérica que apenas encuentra nada, y lo que llevaba meses de afinar —las raíces, las
erratas de los pliegos— había que mandarlo aparte y copiarlo a mano en una
carpeta escondida. Y cada cambio posterior, otra vez.

Ahora puede haber una lista del equipo, `config/suchprofile.team.json`, que se versiona y
viaja dentro de la app en cada versión. No se distribuye por defecto: si no está, aquí no
pasa nada y cada uno sigue con la suya. Quien la mantiene la publica con
`python3 radar.py compartir-perfiles`, que copia la suya, y la siguiente versión se la
lleva a todos. En la app de cada compañero:

- **Si no ha tocado sus términos** —sigue con la plantilla, o con la última lista del
  equipo que recibió—, se le cambian solos por la nueva. No hay nada suyo que perder.
- **Si los ha tocado**, no se sobrescriben: la pestaña «Términos de búsqueda» le avisa
  de que hay una lista nueva del equipo, le deja ver qué cambiaría y elegir entre
  usarla o quedarse con la suya. Lo que decida vale hasta la siguiente lista.

Solo recibe una app empaquetada (ver `rutas.empaquetada`). Una copia de trabajo del
repositorio es la de quien mantiene la lista: ahí `suchprofile.json` es el original y
`suchprofile.team.json` la copia publicada, y recibirla sería pedirle que adoptara su
propia lista de hace una versión.

Para saber si alguien ha tocado sus términos se guardan dos huellas: la de la última
lista del equipo que se le aplicó o que decidió no usar (`equipo`, para no volver a
preguntar por la misma) y la de la última que de verdad se escribió en su fichero
(`aplicado`). Si su fichero sigue teniendo esa segunda huella, no lo ha cambiado desde
entonces. Quedarse con los suyos NO la toca: si la apuntara, la siguiente lista del
equipo le pisaría sin preguntar los términos que acaba de decidir conservar.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

from . import rutas

log = logging.getLogger(__name__)

# Dónde se apunta lo último aplicado o descartado. Junto a `suchprofile.json`, en los datos
# de cada uno: es estado de esa persona, no del programa.
NOMBRE_ESTADO = "suchprofile.team.status.json"

CREADO = "creado"            # no tenía términos y se le han puesto los del equipo
ACTUALIZADO = "actualizado"  # no los había tocado y se le han cambiado solos
PENDIENTE = "pendiente"      # los ha tocado: decide él desde la pestaña de términos


def _huella(texto: str) -> str:
    return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:16]


def _perfiles_de(datos) -> list:
    """Los perfiles de un fichero ya leído, con las claves de dentro. En el fichero van en
    alemán (`profile`, `starke_begriffe`…); se admiten también las de antes."""
    from .matching import documento_interno

    if not isinstance(datos, (dict, list)):
        raise ValueError("Die Datei enthält keine Suchprofile.")
    return documento_interno(datos)["perfiles"]


class Sincronizador:
    """Las rutas de una instalación. Los tests crean uno con carpetas temporales."""

    def __init__(self, perfiles: Path | None = None, equipo: Path | None = None,
                 plantilla: Path | None = None, recibe: bool | None = None):
        self.perfiles = Path(perfiles or rutas.PERFILES)
        self.equipo = Path(equipo or rutas.PERFILES_EQUIPO)
        self.plantilla = Path(plantilla or rutas.PERFILES_PLANTILLA)
        self.estado_ruta = self.perfiles.parent / NOMBRE_ESTADO
        self.recibe = rutas.empaquetada() if recibe is None else recibe

    # --- lectura ------------------------------------------------------------

    def _texto_equipo(self) -> str | None:
        if not self.recibe or not self.equipo.exists():
            return None
        try:
            texto = self.equipo.read_text(encoding="utf-8")
        except OSError:
            return None
        return texto if self._valida(texto) else None

    @staticmethod
    def _valida(texto: str) -> bool:
        """Una lista del equipo rota no se aplica: se deja a cada uno con la suya."""
        from .matching import validar_perfiles

        try:
            validar_perfiles(_perfiles_de(json.loads(texto)))
        except (ValueError, TypeError, KeyError) as exc:
            log.warning("Die Suchbegriffe des Teams sind ungültig und werden nicht "
                        "übernommen: %s", exc)
            return False
        return True

    def _estado(self) -> dict:
        try:
            return json.loads(self.estado_ruta.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _sin_tocar(self, propio: str, estado: dict) -> bool:
        if estado.get("aplicado") == _huella(propio):
            return True
        try:
            return propio == self.plantilla.read_text(encoding="utf-8")
        except OSError:
            return False

    def situacion(self) -> str | None:
        """Qué haría `sincronizar()` ahora, sin escribir nada."""
        equipo = self._texto_equipo()
        if equipo is None:
            return None
        estado = self._estado()
        if estado.get("equipo") == _huella(equipo):
            return None
        if not self.perfiles.exists():
            return CREADO
        propio = self.perfiles.read_text(encoding="utf-8")
        if propio == equipo:
            return None
        return ACTUALIZADO if self._sin_tocar(propio, estado) else PENDIENTE

    def perfiles_del_equipo(self) -> list[dict] | None:
        equipo = self._texto_equipo()
        if equipo is None:
            return None
        return _perfiles_de(json.loads(equipo))

    # --- escritura ----------------------------------------------------------

    def _apuntar(self, equipo: str, *, aplicado: bool) -> None:
        estado = self._estado()
        estado["equipo"] = _huella(equipo)
        if aplicado:
            estado["aplicado"] = _huella(equipo)
        self.estado_ruta.parent.mkdir(parents=True, exist_ok=True)
        self.estado_ruta.write_text(json.dumps(estado) + "\n", encoding="utf-8")

    def aplicar(self) -> bool:
        """Pone la lista del equipo en `suchprofile.json`, con copia de la anterior."""
        equipo = self._texto_equipo()
        if equipo is None:
            return False
        self.perfiles.parent.mkdir(parents=True, exist_ok=True)
        if self.perfiles.exists():
            # La misma copia que deja «Guardar» en la pestaña de términos: si alguien se
            # arrepiente, sus términos de antes están al lado.
            (self.perfiles.parent / "suchprofile.vorherige.json").write_text(
                self.perfiles.read_text(encoding="utf-8"), encoding="utf-8")
        temporal = self.perfiles.with_suffix(".json.tmp")
        temporal.write_text(equipo, encoding="utf-8")
        temporal.replace(self.perfiles)
        self._apuntar(equipo, aplicado=True)
        return True

    def descartar(self) -> bool:
        """Se queda con los suyos: no se vuelve a preguntar hasta la próxima lista."""
        equipo = self._texto_equipo()
        if equipo is None or not self.perfiles.exists():
            return False
        self._apuntar(equipo, aplicado=False)
        return True

    def sincronizar(self) -> str | None:
        """Aplica la lista del equipo si no pisa nada. Devuelve qué ha pasado.

        `PENDIENTE` no escribe: es la pestaña de términos la que pregunta.
        """
        que = self.situacion()
        if que in (CREADO, ACTUALIZADO) and self.aplicar():
            log.info("Suchbegriffe mit der Liste des Teams %s.",
                     "angelegt" if que == CREADO else "aktualisiert")
            return que
        return que if que == PENDIENTE else None


def compartir(origen: Path | None = None, destino: Path | None = None) -> bool:
    """Publica tus términos como los del equipo. Devuelve si ha cambiado algo.

    Copia `suchprofile.json` a `suchprofile.team.json`; llegan a los demás con la siguiente
    versión del programa. Se valida antes, igual que al guardar desde la pantalla: una
    lista rota que llegara a todos no se aplicaría en ninguna parte.
    """
    origen = Path(origen or rutas.PERFILES)
    destino = Path(destino or rutas.PERFILES_EQUIPO)
    texto = origen.read_text(encoding="utf-8")
    if not Sincronizador._valida(texto):
        raise ValueError(f"{origen} enthält keine gültigen Suchprofile.")
    if destino.exists() and destino.read_text(encoding="utf-8") == texto:
        return False
    destino.write_text(texto, encoding="utf-8")
    return True
