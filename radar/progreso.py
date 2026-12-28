"""Indicador de actividad en la terminal: qué está haciendo la ingesta ahora.

Por qué existe: la ingesta se pasa la mayor parte del tiempo esperando a que
conteste el servidor —timeout de 120 s y hasta cuatro intentos por URL, con esperas
de 2, 4 y 8 s entre medias— y durante ese rato no imprimía absolutamente nada.
Desde fuera es indistinguible de un cuelgue, y quien lanza start.command acaba
matando con Ctrl+C una descarga que iba bien.

El módulo no cambia lo que hace la ingesta: solo la cuenta en voz alta. Lo hace
desde un hilo aparte que repinta cada 100 ms, porque los tramos mudos son
justamente aquellos en los que el hilo principal está bloqueado leyendo de un
socket y no puede imprimir nada por su cuenta.

Con terminal (stdout es un TTY) pinta una sola línea que se sobrescribe:

    ⠹ Schritt 2/2 · oeffentlichevergabe · August 2026 (Monat 2 von 24) · descargando 84,2 MB/133,0 MB (63%) mit 1,4 MB/s · 2.950 Datensätze · 1m 12s

Cuando la salida es un fichero —la tarea de cada mañana escribe en
data/ingest.log— no hay repintado posible, así que suelta una línea cada 30 s.
El registro queda legible y además dice en qué punto exacto se atascó.

Todas las funciones son inocuas si nadie ha llamado a `iniciar()`: los módulos
de red y el pipeline las invocan siempre, y en los tests o en `radar.py match`
simplemente no hacen nada.
"""

from __future__ import annotations

import itertools
import json
import logging
import math
import os
import shutil
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from pathlib import Path

from . import rutas

RAIZ = rutas.CODIGO

RUEDA = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
INTERVALO_PINTADO = 0.1   # s entre repintados cuando hay terminal
INTERVALO_LOG = 30.0      # s entre líneas sueltas cuando la salida es un fichero
INTERVALO_ESTADO = 1.0    # s entre instantáneas escritas a disco
BORRAR_LINEA = "\r\x1b[K"

# La velocidad es la de los últimos segundos y no la media desde el principio: con la
# media, una descarga que se para sigue diciendo «1,2 MB/s» durante minutos.
VENTANA_VELOCIDAD = 15.0  # s que se miran hacia atrás
ENTRE_MUESTRAS = 0.5      # s entre apuntes de cuánto se lleva
# Si entre dos peticiones pasa más que esto, la segunda empieza a medir de cero: en medio
# se ha estado leyendo un ZIP, y ese rato no es de la conexión.
PAUSA_NUESTRA = 5.0
# A partir de cuánto sin recibir un solo byte se dice, en vez de dar una velocidad.
SILENCIO = 10.0
# Antes de esto no se dice cuánto queda: con un segundo de muestra sale cualquier cosa.
MUESTRA_MINIMA = 2.0

# La ingesta y el servidor son procesos distintos, así que los contadores en memoria
# no le sirven a la aplicación: se publica una instantánea aquí y el servidor la lee.
# Es lo que permite que la carga inicial se vea avanzar en la pantalla mientras la
# base sigue creciendo por detrás.
ESTADO = rutas.DIR_DATOS / "progreso.json"


def _miles(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _tam(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.0f} kB"
    return f"{n / (1024 * 1024):.1f} MB".replace(".", ",")


def _dur(segundos: float) -> str:
    s = int(segundos)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m {s % 60:02d}s"
    return f"{s // 3600}h {(s % 3600) // 60:02d}m"


def _ritmo(bytes_por_s: float) -> str:
    """En MB por segundo, y por debajo de 1 MB/s en kB por segundo.

    Con un decimal en los megas porque sin él todas las descargas de menos de 2 MB/s se
    quedarían en «1 MB/s». Y en kB cuando va despacio porque «0,0 MB/s» parece parada
    cuando sigue bajando. Lo mismo hace `fmtVelocidad()` en busqueda.js.
    """
    kb = round(bytes_por_s / 1024)
    if kb >= 1024:
        return f"{bytes_por_s / (1024 * 1024):.1f} MB/s".replace(".", ",")
    return f"{kb} kB/s" if kb else "weniger als 1 kB/s"


def _quedan(segundos: float) -> str:
    """Lo que falta, redondeado: es una estimación, y los segundos exactos bailarían."""
    if segundos < 10:
        return "noch wenige Sekunden"
    if segundos <= 50:
        return f"noch etwa {math.ceil(segundos / 10) * 10} s"
    if segundos < 90 * 60:
        return f"noch etwa {max(1, round(segundos / 60))} min"
    return f"noch etwa {round(segundos / 3600)} h"


# Las FASES son marcadores, no texto. Se comparan por prefijo aquí, en `net.py` y en
# `web/js/` (que decide con ellas si pinta barra de descarga o barra indeterminada).
# Traducirlas no da un error: deja la barra de descarga muerta y nadie se entera. Por eso
# van como constantes y en un idioma que ya no se toca.
FASE_CONECTANDO = "conectando"
FASE_RECONECTANDO = "reconectando"
FASE_DESCARGANDO = "descargando"
FASE_REANUDANDO = "descargando, reanudando"
FASE_ZIP = "leyendo el zip"
FASE_FALLO = "falló el intento"
FASE_PROCESANDO = "procesando"
FASES_DE_ESPERA = (FASE_FALLO, FASE_RECONECTANDO)

# Lo que se anuncia como «fuente» cuando ya no se descarga nada y se trabaja con la base, y
# cómo se cuenta. Los tres primeros no decían nada: durante medio minuto la pantalla seguía
# en la última fuente («das Unternehmensserviceportal Österreichs») como si tardara ella.
FUENTE_VORGAENGE = "Verfahren werden zusammengeführt"
FUENTE_LAUFZEITEN = "Vertragsenden werden berechnet"
FUENTE_STATUS = "Bearbeitungsstand wird übertragen"
FUENTE_EVALUANDO = "Auswertung läuft"
FUENTE_TEMAS = "Themen werden zugeordnet"
FUENTE_ERKUNDUNGEN = "Markterkundungen werden verknüpft"
PASOS_FINALES = {
    FUENTE_VORGAENGE: "Die neuen Bekanntmachungen werden ihren Verfahren zugeordnet",
    FUENTE_LAUFZEITEN: "Es wird berechnet, wann die Verträge enden",
    FUENTE_STATUS: "Dein Bearbeitungsstand wird auf neue Bekanntmachungen desselben "
                   "Verfahrens übertragen",
    FUENTE_EVALUANDO: "Das Neue wird mit deinen Suchbegriffen verglichen",
    FUENTE_TEMAS: "Die Ausschreibungen werden nach Themen geordnet",
    FUENTE_ERKUNDUNGEN: "Es wird gesucht, welche Ausschreibung aus welcher Markterkundung "
                        "entstanden ist",
}


# Cómo se dice cada una en la línea de la terminal. La más larga va delante: «descargando,
# reanudando» también empieza por «descargando».
_FASES_LEGIBLES = (
    (FASE_REANUDANDO, "Download wird fortgesetzt"),
    (FASE_DESCARGANDO, "Download"),
    (FASE_CONECTANDO, "verbinde"),
    (FASE_RECONECTANDO, "verbinde neu"),
    (FASE_ZIP, "ZIP wird gelesen"),
    (FASE_FALLO, "fehlgeschlagen, Versuch"),
    (FASE_PROCESANDO, "Verarbeitung"),
)


def _fase_legible(fase: str) -> str:
    for marca, texto in _FASES_LEGIBLES:
        if fase.startswith(marca):
            return texto + fase[len(marca):]
    return fase


class _Indicador:
    """Estado compartido entre el hilo que trabaja y el hilo que lo cuenta."""

    def __init__(self) -> None:
        # Reentrante: el manejador de logging borra la línea con el cerrojo ya
        # tomado por `imprimir()`.
        self._cerrojo = threading.RLock()
        self._parada = threading.Event()
        self._hilo: threading.Thread | None = None
        self._salida = sys.stdout
        self._tty = False
        self._pintada = False
        self._mudo = False
        self._rueda = itertools.cycle(RUEDA)

        self._inicio = 0.0
        self._ultimo_log = 0.0
        self._ultimo_estado = 0.0
        self._estado: Path | None = None
        self._etapa = 0
        self._etapas = 0
        self._etiqueta = ""
        self._coste = ""
        self._detalle_etapa = ""
        self._fuente = ""
        self._titulo = ""
        self._rotulo = ""
        self._tarea = ""
        self._fase = ""
        # Desde cuándo se miden los bytes, para poder dar la velocidad. Sin ella, una
        # descarga sin `Content-Length` no tiene ninguna señal de vida: ni porcentaje, ni
        # ficheros, ni fichas. Solo los MB, y no se sabe si suben.
        self._t_bytes = 0.0
        # Contadores del camino caliente (uno por ficha procesada): se leen y
        # escriben sin cerrojo a propósito. Asignar un int es atómico y no
        # merece la pena pagar un lock 130.000 veces por una cifra decorativa.
        self._paginas = 0
        self._bytes = 0
        # Los bytes que han llegado de verdad por la red, que no son los mismos que `_bytes`
        # cuando una descarga se reanuda: allí `_bytes` arranca con lo que ya había en el
        # `.parcial` para que la barra no vuelva a cero, y repartir esos 1,2 GB heredados
        # entre los tres segundos que lleva el intento nuevo daba «400 MB/s». Tampoco
        # vuelven a cero en cada petición: TED, TenderNed y USP hacen decenas de peticiones
        # pequeñas, que por separado acaban antes de que haya nada que medir.
        self._bytes_medidos = 0
        self._bytes_total = 0
        # Cuánto se llevaba en cada momento reciente, de donde sale la velocidad, y cuándo
        # llegó el último trozo. El doble de lo que cabe en la ventana, para que siempre
        # haya un apunte anterior a ella.
        self._muestras: deque = deque(
            maxlen=int(2 * VENTANA_VELOCIDAD / ENTRE_MUESTRAS))
        self._ultimo_byte = 0.0
        self._fichas = 0
        self._subtarea = 0
        self._subtareas = 0
        # Cuánto trabajo lleva hecho la fuente y cuánto tiene en total (ver `avance`), y
        # desde cuándo. De ahí salen el porcentaje y lo que queda.
        self._hecho = 0.0
        self._trabajo = 0.0
        self._t_avance = 0.0
        self._bajando = (0.0, 0)
        self._sueltas = False
        self._tarea_corta = ""
        # Lo que se tardará con todo descargado, y cuándo se empezó con ello.
        self._despues = 0.0
        self._t_final = 0.0
        # Un indicador por fuente cuando se descargan a la vez (ver `a_la_vez`). En cada
        # uno, `_acabada` dice cómo ha terminado: None mientras sigue, «bien» o «error».
        self._hijas: list[_Indicador] = []
        self._acabada: str | None = None
        # Cuándo cambió por última vez algo de lo que cuenta: bytes, fichas, fase... Es lo
        # que distingue «va lento» de «se ha quedado clavado», y lo que mira el vigilante
        # (`vigilante.py`). El reloj de `segundos` no entra: avanza aunque nada se mueva.
        self._huella: tuple = ()
        self._ultimo_avance = 0.0

    # -- ciclo de vida ----------------------------------------------------

    def iniciar(self, salida=None, estado: Path | None = ESTADO) -> None:
        """Arranca el hilo que pinta. Se puede llamar dos veces sin romper nada."""
        if os.environ.get("RADAR_SIN_PROGRESO"):
            return
        with self._cerrojo:
            if self._hilo is not None:
                return
            self._estado = Path(estado) if estado else None
            self._salida = salida or sys.stdout
            try:
                self._tty = self._salida.isatty()
            except (AttributeError, ValueError):
                self._tty = False
            self._inicio = time.monotonic()
            self._ultimo_log = self._inicio
            self._ultimo_estado = 0.0  # que el primer tic publique ya
            self._ultimo_avance = self._inicio
            self._huella = ()
            self._despues = self._t_final = 0.0
            self._mudo = False
            self._parada.clear()
            self._hilo = threading.Thread(
                target=self._bucle, name="progreso", daemon=True
            )
            self._hilo.start()

    def parar(self) -> None:
        hilo = self._hilo
        self._parada.set()
        if hilo is not None:
            hilo.join(timeout=1.0)
        with self._cerrojo:
            self.limpiar()
            # La instantánea se borra al terminar: si se quedara, la aplicación
            # mostraría la barra de la carga anterior mientras la siguiente todavía
            # no ha escrito la suya.
            if self._estado is not None:
                self._estado.unlink(missing_ok=True)
            self._hilo = None
            self._fuente = ""
            self._titulo = ""
            self._tarea = ""
            self._fase = ""
            self._etapa = self._etapas = 0
            self._etiqueta = self._coste = self._detalle_etapa = ""

    @property
    def activo(self) -> bool:
        return self._hilo is not None

    # -- lo que reporta quien trabaja -------------------------------------

    def etapa(self, numero: int, total: int, etiqueta: str = "",
              coste: str = "", detalle: str = "") -> None:
        """Etapa de la carga inicial: «2 de 2, Zwei Jahre Historie».

        Es lo único que da una idea de cuánto queda en total, porque el avance dentro
        de una fuente no dice nada de las que vienen después.

        `coste` y `detalle` son los textos que ya describen cada etapa en
        `ETAPAS_PRIMERA_CARGA` («rund 3,3 GB Download…»). Se guardan
        para que la aplicación pueda decir que la espera es larga *por diseño*: es la
        diferencia entre parecer colgada y parecer ocupada.
        """
        with self._cerrojo:
            self._etapa = numero
            self._etapas = total
            self._etiqueta = etiqueta
            self._coste = coste
            self._detalle_etapa = detalle

    def fuente(self, nombre: str, titulo: str = "") -> None:
        """Empieza una fuente nueva: reinicia los contadores de esta etapa.

        `titulo` es el nombre de la fuente en alemán, para la interfaz;
        `nombre` es el técnico, que es el que sirve para buscar en el log.
        """
        with self._cerrojo:
            self._fuente = nombre
            self._titulo = titulo
            self._tarea = ""
            self._fase = ""
            self._paginas = 0
            self._bytes = 0
            self._bytes_medidos = 0
            self._bytes_total = 0
            self._fichas = 0
            self._subtarea = 0
            self._subtareas = 0
            self._hecho = self._trabajo = self._t_avance = 0.0
            self._bajando = (0.0, 0)
            self._sueltas = False
            self._tarea_corta = ""
            self._muestras.clear()
            self._t_bytes = self._ultimo_byte = 0.0
            self._hijas = []
            if nombre in PASOS_FINALES and not self._t_final:
                self._t_final = time.monotonic()

    def a_la_vez(self, fuentes: list[tuple[str, str, str]]) -> list[_Indicador]:
        """Empiezan varias fuentes a la vez: un indicador para cada una, en ese orden.

        De cada una, su nombre técnico, cómo se dice en una frase y cómo se titula su línea.

        Cada uno lo mueve el hilo de su fuente (ver `contando_en`), y este los junta: en la
        terminal, en la frase y en la instantánea. Dura hasta la siguiente `fuente()`.
        """
        hijas = []
        for nombre, titulo, rotulo in fuentes:
            hija = _Indicador()
            hija.fuente(nombre, titulo)
            hija._inicio = self._inicio
            hija._rotulo = rotulo
            hijas.append(hija)
        with self._cerrojo:
            self.fuente("mehrere Quellen")
            self._hijas = hijas
        return hijas

    def acabar(self, *, error: bool = False) -> None:
        """Esta fuente, de las que van a la vez, ha terminado."""
        self._acabada = "error" if error else "bien"

    def tarea(self, texto: str, corta: str = "") -> None:
        """Qué trozo de la fuente se está haciendo: «Historie 2025 (Jahr 2 von 3)».

        Sin esto, la etapa más larga —dos años de histórico— se ve
        desde fuera como una sola cosa interminable, sin manera de saber por dónde va.
        `corta` es lo mismo sin repetir la fuente, para su línea cuando van varias a la vez.
        """
        self._tarea = texto
        self._tarea_corta = corta

    def avance(self, hecho: float, total: float, *, parte: float = 0.0,
               bytes_tipicos: int = 0) -> None:
        """Por dónde va la fuente: `hecho` de `total`, en la unidad que sea.

        Es de donde sale lo que queda. Aquí no se puede sacar de los bytes, como en el radar
        español: el Bekanntmachungsservice no dice cuánto pesa lo que manda, y las demás
        fuentes son decenas de peticiones pequeñas. Lo que sí se sabe es cuántos días,
        términos o anuncios faltan. La estimación es buena si la unidad es proporcional al
        tiempo, así que quien mezcla cosas que tardan distinto cuenta en segundos esperados.

        `parte` es lo que vale el fichero que se está bajando ahora y `bytes_tipicos` lo que
        suele pesar: con eso se avanza también durante la descarga.
        """
        if not self._t_avance or hecho < self._hecho:
            self._t_avance = time.monotonic()
        self._hecho, self._trabajo = hecho, total
        self._bajando = (parte, bytes_tipicos)

    def despues(self, segundos: float) -> None:
        """Lo que se tardará con todo ya descargado, para que lo que queda lo cuente."""
        self._despues = max(0.0, segundos)

    def segundos_finales(self) -> float | None:
        """Lo que se lleva trabajando con todo descargado. None si no ha hecho falta."""
        return time.monotonic() - self._t_final if self._t_final else None

    def fase(self, texto: str) -> None:
        self._fase = texto

    def subtarea(self, indice: int, total: int) -> None:
        """Avance dentro de una tarea cuyo tamaño se conoce: fichero N de M del ZIP."""
        self._subtarea = indice
        self._subtareas = total

    def procesando(self) -> None:
        """Marca 'procesando' sin tocar nada si ya lo estaba (camino caliente)."""
        if self._fase != FASE_PROCESANDO:
            self._fase = FASE_PROCESANDO

    def pagina(self) -> None:
        self._paginas += 1

    def fichas(self, n: int) -> None:
        self._fichas = n

    def bytes_totales(self, n: int | None) -> None:
        self._bytes_total = n or 0

    def sumar_bytes(self, n: int) -> None:
        self._bytes += n
        self._bytes_medidos += n
        ahora = time.monotonic()
        self._ultimo_byte = ahora
        if not self._muestras or ahora - self._muestras[-1][0] >= ENTRE_MUESTRAS:
            self._muestras.append((ahora, self._bytes_medidos))

    def reiniciar_bytes(self, heredados: int = 0) -> None:
        """Nueva petición: el contador vuelve a `heredados`, las páginas no.

        `heredados` son los bytes que una descarga reanudada ya trae en el `.parcial`.
        Cuentan para la barra —si no, reanudar al 95% la haría volver a cero y
        parecería que se empieza otra vez— pero NO para la velocidad, que se mide
        aparte: ver `_bytes_medidos`.
        """
        ahora = time.monotonic()
        self._bytes = heredados
        self._bytes_total = 0
        if not self._t_bytes or ahora - self._ultimo_byte > PAUSA_NUESTRA:
            self._bytes_medidos = 0
            self._muestras.clear()
            self._t_bytes = ahora
        self._ultimo_byte = ahora

    def _velocidad(self) -> float:
        """Bytes por segundo en los últimos `VENTANA_VELOCIDAD` segundos. 0 si aún no hay
        qué medir o si ha dejado de llegar.

        El medio segundo de guarda evita la cifra absurda del primer tic, cuando el
        primer trozo de un mega se ha leído en milésimas.

        Se mide sobre `_bytes_medidos` y no sobre `_bytes` justamente por las
        reanudaciones: lo que ya estaba en disco no se ha descargado ahora.
        """
        if self._sueltas or not self._bytes_medidos or not self._t_bytes:
            return 0.0
        ahora = time.monotonic()
        if ahora - self._t_bytes <= 0.5 or self._callada():
            return 0.0
        # Desde el último apunte anterior a la ventana; si no lo hay, desde el principio.
        # `tuple` copia de una vez: el hilo que descarga sigue apuntando mientras tanto.
        desde, habia = self._t_bytes, 0
        for cuando, llevaba in tuple(self._muestras):
            if cuando > ahora - VENTANA_VELOCIDAD:
                break
            desde, habia = cuando, llevaba
        return max(0.0, (self._bytes_medidos - habia) / (ahora - desde))

    def peticiones_sueltas(self) -> None:
        """Esta fuente se consulta con muchas peticiones de unos pocos kB. Casi todo es
        esperar la respuesta, así que de velocidad saldría «1 kB/s» yendo todo bien."""
        self._sueltas = True

    def _callada(self) -> float:
        """Segundos que lleva la descarga sin recibir nada, si ya son como para decirlo."""
        if not self._ultimo_byte or not self._fase.startswith(
                (FASE_DESCARGANDO, FASE_CONECTANDO, FASE_RECONECTANDO)):
            return 0.0
        callada = time.monotonic() - self._ultimo_byte
        return callada if callada >= SILENCIO else 0.0

    def _hecho_ahora(self) -> float:
        parte, tipicos = self._bajando
        if not parte or not tipicos:
            return self._hecho
        return self._hecho + parte * min(1.0, self._bytes / tipicos)

    def _fraccion(self) -> float | None:
        """De 0 a 1, por dónde va. None si no se sabe cuánto hay."""
        if self._trabajo:
            return min(1.0, self._hecho_ahora() / self._trabajo)
        if self._bytes_total and self._fase.startswith(FASE_DESCARGANDO):
            return min(1.0, self._bytes / self._bytes_total)
        return None

    def _falta(self) -> float | None:
        """Segundos que le quedan a esta fuente. None si todavía no se puede decir."""
        if self._trabajo:
            # En la carga inicial cada fuente cuenta por años: lo que queda de uno no es lo
            # que queda.
            if self._etapas:
                return None
            lleva, hecho = time.monotonic() - self._t_avance, self._hecho_ahora()
            if lleva < MUESTRA_MINIMA or hecho <= 0:
                return None
            return lleva * max(0.0, self._trabajo - hecho) / hecho
        vel = self._velocidad()
        if (not vel or self._bytes_total <= self._bytes
                or not self._fase.startswith(FASE_DESCARGANDO)):
            return None
        return (self._bytes_total - self._bytes) / vel

    def _falta_total(self) -> float | None:
        """Segundos hasta que acabe la búsqueda: la fuente a la que más le queda, y lo que
        viene después de descargar. None si alguna no lo sabe todavía."""
        if self._etapas:
            return None
        if self._fuente in PASOS_FINALES:
            propia = self._falta()
            if propia is not None:
                return propia
            resto = self._t_final + self._despues - time.monotonic()
            # Si se pasa de lo previsto, mejor callar que seguir con «wenige Sekunden».
            return max(0.0, resto) if self._despues and resto > -SILENCIO else None
        faltan = [h for h in self._hijas if not h._acabada] if self._hijas else [self]
        segundos = [h._falta() for h in faltan]
        if None in segundos:
            return None
        return max(segundos, default=0.0) + self._despues

    def _huella_fuente(self) -> tuple:
        return (self._fuente, self._tarea, self._fase, self._paginas, self._bytes,
                self._fichas, self._subtarea, self._acabada)

    def _anotar_avance(self, ahora: float) -> None:
        """Si algo de lo que cuenta ha cambiado desde el último tic, eso es avanzar.

        Se compara en el tic y no en cada `sumar_bytes()` porque esos son el camino
        caliente: una tupla cada décima de segundo no se nota; una por trozo de 64 kB, sí.
        """
        huella = (self._etapa, *self._huella_fuente(),
                  *(h._huella_fuente() for h in self._hijas))
        if huella != self._huella:
            self._huella = huella
            self._ultimo_avance = ahora

    def sin_avance(self) -> float:
        """Segundos desde el último avance. 0 si no hay indicador en marcha."""
        hilo = self._hilo
        if hilo is None or not hilo.is_alive():
            # Sin hilo nadie anota el avance, y la cifra solo crecería: mejor no decir
            # nada que acusar de atasco a una ingesta que no se está mirando.
            return 0.0
        return max(0.0, time.monotonic() - self._ultimo_avance)

    # -- pintado ----------------------------------------------------------

    def limpiar(self) -> None:
        """Borra la línea de estado para que otro pueda escribir donde estaba."""
        with self._cerrojo:
            if self._pintada and self._tty:
                self._salida.write(BORRAR_LINEA)
                self._salida.flush()
                self._pintada = False

    def imprimir(self, texto: str = "") -> None:
        """print() que no se pisa con la línea de estado."""
        with self._cerrojo:
            self.limpiar()
            print(texto, file=self._salida, flush=True)

    def _resumen(self) -> str:
        partes = []
        if self._etapas:
            partes.append(f"Schritt {self._etapa}/{self._etapas}")
        if self._hijas:
            listas = [h for h in self._hijas if h._acabada]
            if listas:
                partes.append(f"{len(listas)} von {len(self._hijas)} Quellen fertig")
            partes += [f"{h._fuente}: {h._detalle()}" for h in self._hijas if not h._acabada]
        else:
            partes += self._partes_fuente()
        partes.append(_dur(time.monotonic() - self._inicio))
        falta = self._falta_total()
        if falta is not None:
            partes.append(_quedan(falta))
        return " · ".join(partes)

    def _partes_fuente(self) -> list[str]:
        partes = [self._fuente or "Vorbereitung"]
        if self._tarea:
            partes.append(self._tarea)
        if self._paginas:
            partes.append(f"S. {self._paginas}")
        if self._fase:
            fase = _fase_legible(self._fase)
            if self._bytes and self._fase.startswith(FASE_DESCARGANDO):
                if self._bytes_total:
                    pct = 100 * self._bytes / self._bytes_total
                    fase += f" {_tam(self._bytes)}/{_tam(self._bytes_total)} ({pct:.0f}%)"
                else:
                    fase += f" {_tam(self._bytes)}"
                vel = self._velocidad()
                if vel:
                    fase += f" mit {_ritmo(vel)}"
                if self._callada():
                    fase += f", seit {_dur(self._callada())} kommt nichts an"
            partes.append(fase)
        if self._trabajo:
            partes.append(f"{100 * (self._fraccion() or 0):.0f}%")
        if self._subtareas:
            partes.append(f"Datei {self._subtarea}/{self._subtareas}")
        if self._fichas:
            partes.append(f"{_miles(self._fichas)} Datensätze")
        return partes

    def _descargado(self) -> str:
        """«3,1 MB von 13,0 MB (24%) · 320 kB/s · noch etwa 40 s»."""
        partes = [_tam(self._bytes)]
        if self._bytes_total:
            pct = 100 * self._bytes / self._bytes_total
            partes[0] += f" von {_tam(self._bytes_total)} ({pct:.0f}%)"
        vel, falta, callada = self._velocidad(), self._falta(), self._callada()
        if vel:
            partes.append(_ritmo(vel))
        if falta is not None:
            partes.append(_quedan(falta))
        if callada:
            partes.append(f"seit {_dur(callada)} kommt nichts an")
        return " · ".join(partes)

    def _marcha(self) -> str:
        """«41% · 320 kB/s · noch etwa 20 s», para las fuentes que cuentan su `avance`."""
        partes = [f"{100 * (self._fraccion() or 0):.0f}%"]
        vel, falta = self._velocidad(), self._falta()
        # Leyendo un ZIP que ya está en el disco no hay velocidad que dar.
        if vel and not self._leyendo_zip():
            partes.append(_ritmo(vel))
        if falta is not None:
            partes.append(_quedan(falta))
        return " · ".join(partes)

    def _leyendo_zip(self) -> bool:
        return bool(self._subtareas) and self._fase == FASE_PROCESANDO

    def _detalle(self) -> str:
        """Lo de una fuente en pocas palabras, para su línea cuando van varias a la vez."""
        fichas = "1 Datensatz" if self._fichas == 1 else f"{_miles(self._fichas)} Datensätze"
        if self._acabada == "error":
            return "fehlgeschlagen, wird beim nächsten Abruf wiederholt"
        if self._acabada:
            return f"fertig, {fichas} gelesen" if self._fichas else "fertig, nichts Neues"
        if self._fase.startswith(FASE_FALLO):
            return "unterbrochen" + self._fase[len(FASE_FALLO):]
        if self._callada():
            return f"seit {_dur(self._callada())} kommt nichts an"
        if self._trabajo:
            return " · ".join(filter(None, [self._tarea_corta, self._marcha()]))
        if self._fase.startswith(FASE_DESCARGANDO):
            return self._descargado()
        if self._fichas and not self._fase.startswith((FASE_CONECTANDO, FASE_RECONECTANDO)):
            return f"{fichas} gelesen"
        return "wartet auf Antwort"

    def _frase_a_la_vez(self) -> str:
        """La frase cuando van varias. Lo de cada una va aparte, en su línea."""
        faltan = [h for h in self._hijas if not h._acabada]
        listas = len(self._hijas) - len(faltan)
        if not faltan:
            return "Das Geladene wird gespeichert."
        if len(faltan) == 1:
            return faltan[0]._frase() + (f" Die anderen {listas} Quellen sind fertig."
                                         if listas > 1 else "")
        vel = sum(h._velocidad() for h in faltan if not h._leyendo_zip())
        ritmo = f", zusammen mit {_ritmo(vel)}" if vel else ""
        cuenta = ""
        if listas:
            cuenta = (f" {listas} von {len(self._hijas)} "
                      f"{'ist' if listas == 1 else 'sind'} schon fertig.")
        return f"Neues aus {len(faltan)} Quellen wird gleichzeitig geladen{ritmo}.{cuenta}"

    def _frase(self) -> str:
        """Lo mismo que `_resumen()`, en alemán llano y para la interfaz.

        Se compone aquí y no en el JavaScript por la misma razón que `resumen`: que la
        terminal y la aplicación cuenten lo mismo. La línea de la terminal se recorta al
        ancho disponible y tiene que ser telegráfica; esta no, y es la que responde a la
        única pregunta que se hace quien mira la pantalla diez minutos: ¿esto sigue vivo
        y qué está haciendo?

        Todas las frases tienen la forma «Qué se está haciendo: sobre qué». Es a
        propósito y no es pereza: mete el nombre de la fuente y el de la tarea como
        aposición, así que no hay que declinarlos ni buscarles el artículo correcto. La
        versión española contraía «de el» en «del» a mano y eso, con nombres alemanes,
        habría producido mezclas del tipo «Descargando der Bekanntmachungsservice».
        """
        if self._hijas:
            return self._frase_a_la_vez()
        if self._fuente in PASOS_FINALES:
            # En la carga inicial detrás de esta etapa vienen otras, con más que bajar.
            hecho = ("Für diesen Schritt ist alles heruntergeladen" if self._etapas
                     else "Alles ist heruntergeladen")
            leidas = f" — {_miles(self._fichas)} Datensätze" if self._fichas else ""
            if self._trabajo:
                leidas = (f" — {_miles(self._fichas)} von {_miles(int(self._trabajo))} "
                          "Datensätzen")
            return f"{hecho}. {PASOS_FINALES[self._fuente]}{leidas}."
        quien = self._titulo or self._fuente or "die Quellen"
        qué = f"{self._tarea} · {quien}" if self._tarea else quien

        # Las que hacen decenas de peticiones cambian de fase varias veces por segundo: con
        # una frase por fase, lo que se leía era un parpadeo.
        if self._trabajo and not self._fase.startswith(FASES_DE_ESPERA):
            return f"Wird geladen: {qué} — {self._marcha()}."

        # Se compara por PREFIJO y no por igualdad: la fase de una descarga reanudada es
        # «descargando, reanudando», y con un `==` se colaba hasta la rama de los
        # registros y decía que estaba leyendo fichas mientras bajaba el ZIP.
        if self._fase.startswith(FASE_DESCARGANDO):
            detalle = self._descargado()
            if "reanudando" in self._fase:
                # Decirlo importa: quien vio cortarse la descarga no entiende por qué la
                # barra sale ya casi llena si nadie le cuenta que se está reanudando.
                frase = f"Download wird fortgesetzt: {qué} — {detalle}."
            else:
                frase = f"Wird geladen: {qué} — {detalle}."
            if self._fichas:
                frase += f" Bereits {_miles(self._fichas)} Datensätze aus dieser Quelle."
            return frase
        # Los reintentos dejaron de ser un parpadeo el día que las descargas grandes
        # empezaron a reintentar: estas fases pueden estar en pantalla minutos, y sin
        # rama propia caían en la de los registros, que no viene a cuento.
        if self._fase.startswith((FASE_CONECTANDO, FASE_RECONECTANDO)):
            return f"Verbindung zum Server wird aufgebaut: {qué}."
        if self._fase.startswith(FASE_FALLO):
            return f"Der Download wurde unterbrochen, neuer Versuch läuft: {qué}."
        if self._fase == FASE_ZIP:
            return f"Archiv wird geöffnet: {qué}."
        if self._subtareas:
            return (f"Datensätze werden einzeln gelesen: {qué} — Datei "
                    f"{self._subtarea} von {self._subtareas} · "
                    f"{_miles(self._fichas)} gelesen.")
        if self._fichas:
            return f"Datensätze werden gelesen: {qué} — {_miles(self._fichas)} gelesen."
        return f"Wird vorbereitet: {qué}."

    # -- instantánea para la aplicación -----------------------------------

    def instantanea(self) -> dict:
        """Lo que se publica a disco. Se llama con el cerrojo tomado.

        Cuando van varias fuentes a la vez, los campos de siempre son los de la primera
        que no ha terminado, y lo de cada una va en `fuentes`.
        """
        if self._hijas:
            una = next((h for h in self._hijas if not h._acabada), self._hijas[-1])
            return {
                **una.instantanea(),
                "etapa": self._etapa, "etapas": self._etapas, "etiqueta": self._etiqueta,
                "coste": self._coste, "detalle_etapa": self._detalle_etapa,
                "segundos": round(time.monotonic() - self._inicio, 1),
                "sin_avance": round(self.sin_avance(), 1),
                "resumen": self._resumen(),
                "frase": self._frase(),
                **self._lo_que_queda(),
                "fuentes": [{
                    "nombre": h._fuente,
                    "titulo": h._rotulo,
                    "estado": h._acabada or "en_marcha",
                    "fase": h._fase,
                    "bytes": h._bytes,
                    "bytes_total": h._bytes_total,
                    "fichas": h._fichas,
                    "avance": h._fraccion(),
                    "detalle": h._detalle(),
                } for h in self._hijas],
            }
        return {
            "etapa": self._etapa,
            "etapas": self._etapas,
            "etiqueta": self._etiqueta,
            "coste": self._coste,
            "detalle_etapa": self._detalle_etapa,
            "fuente": self._fuente,
            "titulo": self._titulo,
            "tarea": self._tarea,
            "fase": self._fase,
            "paginas": self._paginas,
            "bytes": self._bytes,
            "bytes_total": self._bytes_total,
            "bytes_por_s": round(self._velocidad()),
            "avance": self._fraccion(),
            "subtarea": self._subtarea,
            "subtareas": self._subtareas,
            "fichas": self._fichas,
            "segundos": round(time.monotonic() - self._inicio, 1),
            # Cuánto lleva sin moverse nada. Con esto la aplicación puede decir «va
            # lento» o «parece atascada» sin adivinarlo comparando instantáneas.
            "sin_avance": round(self.sin_avance(), 1),
            # El mismo texto que se ve en la terminal, para que la aplicación no
            # tenga que recomponerlo y las dos cuenten lo mismo.
            "resumen": self._resumen(),
            # Y la versión en castellano llano, que es la que se lee en pantalla.
            "frase": self._frase(),
            **self._lo_que_queda(),
        }

    def _lo_que_queda(self) -> dict:
        """Lo que queda de la búsqueda entera, en segundos y dicho. None si no se sabe."""
        falta = self._falta_total()
        return {"quedan_s": None if falta is None else round(falta),
                "quedan": None if falta is None else _quedan(falta)}

    def _publicar(self) -> None:
        """Escribe la instantánea de forma atómica.

        Con el cerrojo tomado. El `replace` sobre un temporal del mismo directorio es
        lo que evita que el servidor lea un JSON a medio escribir; sin él, la barra
        parpadearía a cero cada vez que coincidieran lectura y escritura.
        """
        if self._estado is None:
            return
        tmp = self._estado.with_suffix(self._estado.suffix + ".tmp")
        try:
            self._estado.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(self.instantanea()), encoding="utf-8")
            tmp.replace(self._estado)
        except OSError:
            # No poder publicar el progreso no es motivo para tumbar una ingesta que
            # va bien; en la terminal se sigue viendo.
            tmp.unlink(missing_ok=True)

    def _bucle(self) -> None:
        while not self._parada.is_set():
            try:
                self._tic()
            except (OSError, ValueError):
                # La terminal se ha cerrado debajo. Callar es mejor que reventar
                # la ingesta por no poder pintar una línea decorativa. Pero solo se deja
                # de PINTAR: el hilo sigue, porque también es el que anota el avance y
                # publica la instantánea. Si muriera aquí, el vigilante vería la ingesta
                # parada para siempre y la abortaría por haber cerrado una ventana.
                self._mudo = True
            # Sin terminal basta con despertarse una vez por segundo: quien
            # decide si toca escribir es `_tic` comparando contra INTERVALO_LOG.
            self._parada.wait(
                INTERVALO_PINTADO if self._tty else min(1.0, INTERVALO_LOG)
            )

    def _tic(self) -> None:
        with self._cerrojo:
            if not self._fuente:
                return

            # Se publica pase lo que pase con la terminal: cuando la ingesta corre en
            # segundo plano no hay terminal que mirar, y es justo entonces cuando la
            # aplicación necesita la instantánea.
            ahora = time.monotonic()
            self._anotar_avance(ahora)
            if ahora - self._ultimo_estado >= INTERVALO_ESTADO:
                self._ultimo_estado = ahora
                self._publicar()

            if self._mudo:
                return

            if self._tty:
                # Se recorta al ancho de la terminal: si la línea envuelve, el \r
                # vuelve al principio de la última fila y deja basura pegada.
                ancho = shutil.get_terminal_size((80, 24)).columns
                linea = f"{next(self._rueda)} {self._resumen()}"[: max(ancho - 1, 20)]
                self._salida.write(f"{BORRAR_LINEA}{linea}")
                self._salida.flush()
                self._pintada = True
                return

            if ahora - self._ultimo_log >= INTERVALO_LOG:
                self._ultimo_log = ahora
                print(f"  ... {self._resumen()}", file=self._salida, flush=True)


_IND = _Indicador()


class ManejadorLog(logging.StreamHandler):
    """StreamHandler que borra la línea de estado antes de escribir.

    Sin esto, cada `log.info` se mezcla con el indicador y deja restos de la
    línea anterior colgando al final del mensaje.
    """

    def emit(self, record: logging.LogRecord) -> None:
        with _IND._cerrojo:
            _IND.limpiar()
            super().emit(record)


# El indicador de cada hilo. La capa de red y los conectores cuentan lo que hacen sin
# saber en qué hilo están: con varias fuentes a la vez, lo suyo va al indicador de su
# fuente, y en el hilo principal, al de siempre.
_HILO = threading.local()


@contextmanager
def contando_en(indicador: _Indicador):
    """Lo que cuente este hilo aquí dentro va a `indicador` (ver `a_la_vez`)."""
    _HILO.indicador = indicador
    try:
        yield
    finally:
        _HILO.indicador = None


def _en_su_hilo(metodo: str):
    def llamar(*args, **kwargs):
        indicador = getattr(_HILO, "indicador", None) or _IND
        return getattr(indicador, metodo)(*args, **kwargs)
    llamar.__name__ = metodo
    llamar.__doc__ = getattr(_Indicador, metodo).__doc__
    return llamar


# Fachada del módulo: el resto del código llama a estas y no al objeto.
iniciar = _IND.iniciar
parar = _IND.parar
etapa = _IND.etapa
a_la_vez = _IND.a_la_vez
despues = _IND.despues
segundos_finales = _IND.segundos_finales
instantanea = _IND.instantanea
sin_avance = _IND.sin_avance
limpiar = _IND.limpiar
imprimir = _IND.imprimir
# Las que llama quien descarga, que puede ser el hilo de una fuente.
fuente = _en_su_hilo("fuente")
avance = _en_su_hilo("avance")
tarea = _en_su_hilo("tarea")
fase = _en_su_hilo("fase")
subtarea = _en_su_hilo("subtarea")
procesando = _en_su_hilo("procesando")
pagina = _en_su_hilo("pagina")
fichas = _en_su_hilo("fichas")
bytes_totales = _en_su_hilo("bytes_totales")
sumar_bytes = _en_su_hilo("sumar_bytes")
peticiones_sueltas = _en_su_hilo("peticiones_sueltas")
reiniciar_bytes = _en_su_hilo("reiniciar_bytes")
