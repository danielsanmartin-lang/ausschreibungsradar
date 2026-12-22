"""El proyecto tiene que compilar e importarse con el Python mínimo (3.9).

Lo que se protege: que una sintaxis o una anotación que solo entiende un Python nuevo no
llegue a los compañeros. En la 2.12.0 se coló una barra invertida dentro de una f-string,
que es válida desde Python 3.12: las pruebas pasaban en el Python 3.14 del equipo de
desarrollo y la aplicación no habría arrancado con el 3.9 que trae macOS. Lo cazó la CI
(el job de 3.9), pero ya con el PR abierto.

`ast.parse(..., feature_version=(3, 9))` no sirve: no detecta ni ese caso, ni las
comillas iguales anidadas de una f-string, ni `str | None` en una anotación que se
evalúa. Lo único fiable es un Python 3.9 de verdad, así que esta prueba busca uno en el
equipo —el de las herramientas de desarrollo de Apple, `/usr/bin/python3`, es 3.9— y le
pide que compile todo el proyecto e importe sus módulos. Tarda menos de un segundo. Si no
hay ninguno, se salta; y si la suite ya corre con el mínimo, la prueba es la propia suite.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from radar.diagnostico import VERSION_MINIMA_PYTHON

RAIZ = Path(__file__).resolve().parent.parent
MINIMO = "%d.%d" % VERSION_MINIMA_PYTHON

# Lo que corre con el Python mínimo: compila cada fichero en memoria (no deja .pyc) y, si
# todo compila, importa los módulos de `radar` y de `tests`, que es lo que caza una
# anotación como `str | None` en un fichero sin `from __future__ import annotations`.
COMPROBAR = r"""
import importlib, os, pkgutil, sys
errores = []
rutas = ["radar.py"]
for base in ("radar", "tests", "herramientas"):
    for raiz, carpetas, ficheros in os.walk(base):
        carpetas[:] = [c for c in carpetas if c != "__pycache__"]
        rutas += [os.path.join(raiz, f) for f in sorted(ficheros) if f.endswith(".py")]
for ruta in rutas:
    try:
        with open(ruta, encoding="utf-8") as fichero:
            compile(fichero.read(), ruta, "exec")
    except SyntaxError as exc:
        errores.append("%s:%s: %s" % (ruta, exc.lineno, exc.msg))
if not errores:
    import radar, tests
    for paquete in (radar, tests):
        for modulo in pkgutil.walk_packages(paquete.__path__, paquete.__name__ + "."):
            try:
                importlib.import_module(modulo.name)
            except Exception as exc:
                errores.append("%s: %s: %s" % (modulo.name, type(exc).__name__, exc))
print("\n".join(errores))
sys.exit(1 if errores else 0)
"""


def _version(interprete: str) -> str | None:
    try:
        salida = subprocess.run(
            [interprete, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    return salida.stdout.strip() if salida.returncode == 0 else None


def _hay_herramientas_de_apple() -> bool:
    """En un Mac sin las herramientas de desarrollo, `/usr/bin/python3` es un señuelo
    que abre una ventana ofreciendo instalarlas: no se toca."""
    try:
        return subprocess.run(["xcode-select", "-p"], capture_output=True,
                              timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def python_minimo() -> str | None:
    """Un intérprete con la versión mínima, o None si en este equipo no hay ninguno."""
    nombre = f"python{MINIMO}"
    candidatos = [shutil.which(nombre), f"/opt/homebrew/bin/{nombre}",
                  f"/usr/local/bin/{nombre}"]
    if sys.platform != "darwin" or _hay_herramientas_de_apple():
        candidatos.append("/usr/bin/python3")
    for candidato in dict.fromkeys(c for c in candidatos if c and os.path.exists(c)):
        if _version(candidato) == MINIMO:
            return candidato
    return None


class TestPythonMinimo(unittest.TestCase):
    def test_compila_e_importa_con_el_python_minimo(self):
        if sys.version_info[:2] == VERSION_MINIMA_PYTHON:
            self.skipTest(f"la suite ya corre con Python {MINIMO}")
        interprete = python_minimo()
        if interprete is None:
            self.skipTest(f"no hay Python {MINIMO} en este equipo (la CI lo prueba)")
        r = subprocess.run(
            [interprete, "-c", COMPROBAR], cwd=RAIZ, capture_output=True, text=True,
            timeout=120, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(
            r.returncode, 0,
            f"Con Python {MINIMO} ({interprete}) no compila o no se importa:\n"
            f"{r.stdout}{r.stderr}")


if __name__ == "__main__":
    unittest.main()
