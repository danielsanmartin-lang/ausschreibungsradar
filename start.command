#!/bin/bash
# Doble clic en este fichero: actualiza los datos y abre la bandeja.
cd "$(dirname "$0")" || exit 1

falta_python() {
  echo "Es wurde kein brauchbares Python 3 gefunden, und ohne das startet hier nichts."
  echo
  echo "macOS bringt es nicht immer mit: Seit Catalina gehört Python nicht mehr zum"
  echo "System, auf einem neuen Mac musst du es also installieren. Einmal genügt:"
  echo
  echo "  1. Öffne https://www.python.org/downloads/macos"
  echo "  2. Lade das Installationsprogramm der neuesten Python-3-Version und öffne es."
  echo "  3. Klick dich durch die Installation wie bei jedem anderen Programm."
  echo "  4. Schließ dieses Fenster und öffne start.command noch einmal per Doppelklick."
  echo
  echo "Mit Homebrew reicht: brew install python3"
  echo
  echo "Zum Schließen die Eingabetaste drücken."; read -r; exit 1
}

# No basta con que el comando exista. macOS trae en /usr/bin/python3 un lanzador que
# está ahí aunque Python no lo esté: al invocarlo abre el instalador de las
# herramientas de Xcode y falla. Así que se comprueba que además ARRANCA y que llega
# a la versión mínima, en vez de fiarnos de `command -v`.
if ! command -v python3 >/dev/null 2>&1; then
  falta_python
fi
if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
  version=$(python3 --version 2>&1)
  if [ -n "$version" ] && printf '%s' "$version" | grep -q '^Python 3'; then
    echo "Dein Python ist zu alt ($version); nötig ist 3.9 oder neuer."
    echo "Hol dir die aktuelle Version von https://www.python.org/downloads/macos"
    echo
    echo "Zum Schließen die Eingabetaste drücken."; read -r; exit 1
  fi
  falta_python
fi

echo "== Ausschreibungsradar =="
echo

# ¿Instalación nueva? Importa distinguirlo. Con la base vacía, un `ingest` normal solo
# trae la ventana de los últimos días —unas pocas coincidencias— y deja el cursor en la
# posición de hoy, así que a partir de ahí la ingesta incremental solo mira hacia
# delante y ese hueco no lo rellena nadie. Para eso está la carga inicial.
nuevo=$(python3 - <<'PY'
import sqlite3
from pathlib import Path

bd = Path("data/ausschreibungen.db")
total = 0
if bd.exists():
    try:
        con = sqlite3.connect(f"file:{bd}?mode=ro", uri=True)
        total = con.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
        con.close()
    except sqlite3.Error:
        total = 0
print("si" if total == 0 else "no")
PY
)

if [ "$nuevo" = "si" ]; then
  # Lo que se promete aquí es lo que dicen `pipeline.ETAPAS_PRIMERA_CARGA`.
  echo "Das ist der erste Start. Die Daten werden in zwei Schritten aufgebaut:"
  echo
  echo "  1. Was gerade läuft: der laufende und der vorige Monat, rund 300 MB"
  echo "     Download. Danach öffnet sich die App."
  echo "  2. Zwei Jahre Historie: rund 3,3 GB Download und 15 bis 25 Minuten"
  echo "     Verarbeitung."
  echo
  echo "Wie lange der Download dauert, hängt von deiner Leitung ab. Bricht er ab,"
  echo "wird er mehrmals automatisch neu versucht."
  echo
  echo "Schritt 2 läuft im Hintergrund weiter, während du schon arbeitest: Die App"
  echo "zeigt oben einen Fortschrittsbalken, und neue Ausschreibungen erscheinen"
  echo "von selbst, ohne dass du die Seite neu laden musst."
  echo
  # -u desactiva el buffer de stdout: sin él la línea de estado se queda retenida
  # y vuelve a parecer que no pasa nada.
  python3 -u radar.py ingest --primera-carga --etapas 1 \
    || echo "(In diesem Schritt ist etwas schiefgegangen; die App öffnet mit dem, was da ist.)"
  echo
  echo "Der Rest läuft im Hintergrund weiter."
  python3 - <<'PY'
from radar import busqueda

try:
    datos = busqueda.lanzar(primera_carga=True, etapas=[2])
    print(f"  Download läuft (PID {datos['pid']}). Das Protokoll liegt in data/busqueda.log")
    print("  Du kannst das Terminal schließen: Der Abruf läuft allein weiter.")
except (RuntimeError, OSError) as exc:
    print(f"  Der Start ist fehlgeschlagen: {exc}")
    print("  Du kannst es jederzeit nachholen mit:")
    print("    python3 radar.py ingest --primera-carga --etapas 2")
PY
else
  echo "Neues wird abgerufen. Das kann ein paar Minuten dauern: Manchmal antwortet"
  echo "die Quelle langsam. Solange sich die Zeile unten bewegt, läuft alles; du"
  echo "musst nichts schließen."
  echo
  python3 -u radar.py ingest || echo "(Eine Quelle ist ausgefallen; die App öffnet mit dem, was da ist.)"
fi

echo
python3 -u radar.py serve
