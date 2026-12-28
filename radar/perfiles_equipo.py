"""Los términos de búsqueda del equipo: los nuevos llegan a todos, sin borrar los de nadie.

Cada uno tenía los suyos. La app se repartía con `suchprofile.beispiel.json`, una plantilla
genérica que apenas encuentra nada, y lo que llevaba meses de afinar —las raíces, las
erratas de los pliegos— había que mandarlo aparte y copiarlo a mano en una
carpeta escondida. Y cada cambio posterior, otra vez.

Ahora puede haber una lista del equipo, `config/suchprofile.team.json`, que se versiona y
viaja dentro de la app en cada versión. Quien la mantiene la publica con
`python3 radar.py compartir-perfiles`, que copia la suya, y la siguiente versión se la
lleva a todos. En la app de cada compañero, sin que tenga que hacer nada:

- **Si no ha tocado sus términos** —sigue con la plantilla, o con la última lista del
  equipo que recibió—, se le cambian por la nueva. No hay nada suyo que perder.
- **Si los ha tocado**, se le añade lo que la lista trae de nuevo, se le retira lo que el
  equipo ha retirado y lo suyo se queda como lo dejó. Antes se le preguntaba en la pestaña de términos, y quien no pasaba por allí
  seguía buscando con los viejos sin saberlo.

«De nuevo» se mide contra la última lista que recibió, y para eso se guarda una copia
(`NOMBRE_BASE`). Un término que el equipo ya tenía entonces y que él no tiene lo ha quitado
él: devolvérselo en cada versión sería no dejarle quitar nada. Sus filtros —importe mínimo,
Bundesland, fuentes, si el perfil está activo— tampoco se tocan.

Solo recibe una app empaquetada (ver `rutas.empaquetada`). Una copia de trabajo del
repositorio es la de quien mantiene la lista: ahí `suchprofile.json` es el original y
`suchprofile.team.json` la copia publicada, y recibirla sería pedirle que adoptara su
propia lista de hace una versión.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from . import rutas

log = logging.getLogger(__name__)

# La última lista del equipo que recibió cada uno. Junto a `suchprofile.json`, en sus datos.
NOMBRE_BASE = "suchprofile.team.zuletzt.json"

# Con lo que empezó todo el mundo hasta la 2.18.0, que no llevaba lista del equipo: quien
# todavía no ha recibido ninguna partió de aquí.
PLANTILLA_DE_PARTIDA = Path(__file__).with_name("plantilla-2.18.0.json")

# Lo que se añade a quien ha cambiado los suyos. El resto de campos son filtros suyos.
LISTAS = ("terminos_fuertes", "terminos_debiles", "contexto_requerido", "excluir",
          "terminos_consulta", "cpv_prefijos")

CREADO = "creado"            # no tenía términos y se le han puesto los del equipo
ACTUALIZADO = "actualizado"  # no los había tocado y se le han cambiado por los nuevos
FUNDIDO = "fundido"          # los había tocado y se le han añadido los nuevos


def _perfiles_de(datos) -> list:
    """Los perfiles de un fichero ya leído, con las claves de dentro. En el fichero van en
    alemán (`profile`, `starke_begriffe`…); se admiten también las de antes."""
    from .matching import documento_interno

    if not isinstance(datos, (dict, list)):
        raise ValueError("Die Datei enthält keine Suchprofile.")
    return documento_interno(datos)["perfiles"]


def _iguales(terminos) -> set[str]:
    # Sin quitar espacios: «bsi » y «bsi» son términos distintos (ver `avisos_perfiles`).
    return {str(t).casefold() for t in terminos or ()}


def _el_suyo(partida: dict, propios: list[dict], ocupados: set[str]) -> dict | None:
    """El perfil que salió de `partida` y al que su dueño le ha cambiado el nombre."""
    antes = _iguales(partida.get("terminos_fuertes"))
    for perfil in propios:
        comunes = antes & _iguales(perfil.get("terminos_fuertes"))
        if perfil.get("nombre") not in ocupados and len(comunes) * 2 > len(antes):
            return perfil
    return None


def fundir(propios: list[dict], equipo: list[dict], partida: list[dict]) -> list[dict]:
    """Los perfiles de alguien con lo que ha cambiado de `partida` a `equipo`."""
    salida = [dict(p) for p in propios]
    por_nombre = {p.get("nombre"): p for p in salida}
    de_partida = {p["nombre"]: p for p in partida}
    ocupados = {*de_partida, *(p["nombre"] for p in equipo)}
    for nuevo in equipo:
        antes = de_partida.get(nuevo["nombre"])
        suyo = por_nombre.get(nuevo["nombre"])
        if suyo is None and antes is not None:
            suyo = _el_suyo(antes, salida, ocupados)
        if suyo is None:
            if antes is None:
                salida.append(dict(nuevo))
            continue                        # si el equipo ya lo tenía, es que lo borró él
        for campo in LISTAS:
            tenia = _iguales((antes or {}).get(campo))
            retirados = tenia - _iguales(nuevo.get(campo))
            quedan = [t for t in suyo.get(campo) or () if str(t).casefold() not in retirados]
            conocidos = tenia | _iguales(quedan)
            suyo[campo] = quedan + [t for t in nuevo.get(campo) or ()
                                    if str(t).casefold() not in conocidos]
    return salida


class Sincronizador:
    """Las rutas de una instalación. Los tests crean uno con carpetas temporales."""

    def __init__(self, perfiles: Path | None = None, equipo: Path | None = None,
                 plantilla: Path | None = None, recibe: bool | None = None,
                 partida: Path | None = None):
        self.perfiles = Path(perfiles or rutas.PERFILES)
        self.equipo = Path(equipo or rutas.PERFILES_EQUIPO)
        self.plantilla = Path(plantilla or rutas.PERFILES_PLANTILLA)
        self.partida = Path(partida or PLANTILLA_DE_PARTIDA)
        self.base = self.perfiles.parent / NOMBRE_BASE
        self.recibe = rutas.empaquetada() if recibe is None else recibe

    # --- lectura ------------------------------------------------------------

    @staticmethod
    def _leer(ruta: Path) -> str | None:
        try:
            return ruta.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def _texto_equipo(self) -> str | None:
        texto = self._leer(self.equipo) if self.recibe else None
        return texto if texto is not None and self._valida(texto) else None

    @staticmethod
    def _valida(texto: str) -> bool:
        """Una lista rota no se aplica: se deja a cada uno con la suya."""
        from .matching import validar_perfiles

        try:
            validar_perfiles(_perfiles_de(json.loads(texto)))
        except (ValueError, TypeError, KeyError) as exc:
            log.warning("Die Suchbegriffe des Teams sind ungültig und werden nicht "
                        "übernommen: %s", exc)
            return False
        return True

    def _fundida(self, propio: str, equipo: str) -> str | None:
        """Sus términos con los nuevos del equipo, listos para escribir en su fichero."""
        from .matching import documento_externo, documento_interno

        partida = self._leer(self.base) or self._leer(self.partida)
        try:
            suyo = documento_interno(json.loads(propio))
            perfiles = fundir(suyo["perfiles"], _perfiles_de(json.loads(equipo)),
                              _perfiles_de(json.loads(partida)) if partida else [])
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            log.warning("Die neuen Suchbegriffe des Teams konnten nicht ergänzt werden: %s", exc)
            return None
        texto = json.dumps(documento_externo(perfiles, suyo.get("_ayuda")),
                           ensure_ascii=False, indent=2) + "\n"
        return texto if self._valida(texto) else None

    # --- escritura ----------------------------------------------------------

    @staticmethod
    def _escribir(ruta: Path, texto: str) -> None:
        # A un temporal y se mueve: si falla a medias, el fichero bueno sigue.
        ruta.parent.mkdir(parents=True, exist_ok=True)
        temporal = ruta.with_suffix(".json.tmp")
        temporal.write_text(texto, encoding="utf-8")
        temporal.replace(ruta)

    def sincronizar(self) -> str | None:
        """Lleva la lista del equipo a los términos de esta persona. Devuelve qué ha hecho."""
        equipo = self._texto_equipo()
        if equipo is None or self._leer(self.base) == equipo:
            return None
        if not self.perfiles.exists():
            que, texto = CREADO, equipo
        else:
            propio = self.perfiles.read_text(encoding="utf-8")
            if propio in (self._leer(self.base), self._leer(self.partida),
                          self._leer(self.plantilla)):
                que, texto = ACTUALIZADO, equipo
            else:
                que, texto = FUNDIDO, self._fundida(propio, equipo)
            if texto is None:
                return None
            # La misma copia que deja «Guardar» en la pestaña de términos: si alguien se
            # arrepiente, sus términos de antes están al lado.
            self._escribir(self.perfiles.parent / "suchprofile.vorherige.json", propio)
        self._escribir(self.perfiles, texto)
        # Lo último: si algo falla antes, la próxima vez se vuelve a intentar.
        self._escribir(self.base, equipo)
        log.info("Suchbegriffe mit der Liste des Teams %s.",
                 {CREADO: "angelegt", ACTUALIZADO: "aktualisiert", FUNDIDO: "ergänzt"}[que])
        return que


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
