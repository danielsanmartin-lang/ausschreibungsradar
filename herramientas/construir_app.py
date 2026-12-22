#!/usr/bin/env python3
"""Monta «Ausschreibungsradar.app» desde macos/Radar.swift y macos/icono.svg.

    python3 herramientas/construir_app.py

No hace falta Xcode: basta con las Command Line Tools, que es lo que trae cualquier Mac
donde alguien haya escrito `git` una vez. Un `.app` no es un formato: es una carpeta con
un `Info.plist`, un binario y un icono dentro, y eso se monta con la biblioteca estándar.

    --prefabricar   además, copia el binario recién compilado a macos/prefabricado/,
                    que es de donde lo saca quien NO tiene las herramientas. Se hace al
                    publicar una versión, no en cada compilación.
    --forzar        recompila aunque el .app ya esté en la versión correcta.
    --zip           deja un «Ausschreibungsradar X.Y.Z.zip» para adjuntar a la
                    release, y dice su SHA-256 (que NO va en las notas: ver
                    `comprimir_para_release`).

Quien no tenga `swiftc` no necesita nada de esto: el script usa el binario prefabricado
del repositorio y monta el bundle igual.

Sobre la firma: se firma *ad hoc* (`codesign -s -`), que es lo máximo que se puede hacer
sin una cuenta de Apple Developer. Basta para el Mac donde se compila. A un compañero que
lo descargue de GitHub, macOS le pedirá confirmación la primera vez; el README lo cuenta.
"""

from __future__ import annotations

import argparse
import hashlib
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
FUENTE = RAIZ / "macos" / "Radar.swift"
ICONO_SVG = RAIZ / "macos" / "icono.svg"
PREFABRICADO = RAIZ / "macos" / "prefabricado"
DESTINO = RAIZ / "Ausschreibungsradar.app"

IDENTIFICADOR = "app.zepo.ausschreibungsradar"
EJECUTABLE = "ausschreibungsradar"
# 13.0 y no la del Mac donde se compila: el SDK de las Command Line Tools es el de la
# última versión de macOS, y sin fijar esto el bundle diría que necesita un sistema
# recién salido y no arrancaría en el Mac de un compañero.
MINIMO_MACOS = "13.0"

# Lo que se copia DENTRO del bundle, en Contents/Resources. Es lo que convierte la app
# en un solo fichero: un compañero recibe el .app y nada más, lo arrastra a Aplicaciones
# y funciona. Antes el código tenía que estar al lado, así que había que mandarle la
# carpeta entera y explicarle que no separara las cosas.
#
# Es una lista blanca y no «todo menos data/» por lo mismo que `REEMPLAZABLES` en el
# actualizador: con una lista de exclusiones, cualquier carpeta nueva del repositorio se
# colaría dentro del bundle sin que nadie lo hubiera decidido.
DENTRO_DEL_BUNDLE = (
    "radar",
    "radar.py",
    "web",
    "config/certs",
    "config/suchprofile.beispiel.json",
    # Lo abre el menú «Hilfe».
    "README.md",
    # La lista del equipo, que se publica a propósito con `radar.py compartir-perfiles`.
    # `config/suchprofile.json`, el fichero de trabajo de cada uno, NO entra nunca.
    "config/suchprofile.team.json",
)

# De lo anterior, lo que puede faltar sin que la app deje de montarse. La lista del equipo
# solo existe cuando alguien la ha compartido; sin ella se arranca con la plantilla.
OPCIONALES = ("config/suchprofile.team.json",)

# Lo que NO se copia aunque cuelgue de las carpetas de arriba.
NO_COPIAR = ("__pycache__", ".DS_Store", ".pyc")


# Los diez que pide `iconutil`. Cada tamaño en normal y en @2x salvo los extremos.
TAMANOS_ICONO = [
    ("icon_16x16", 16), ("icon_16x16@2x", 32),
    ("icon_32x32", 32), ("icon_32x32@2x", 64),
    ("icon_128x128", 128), ("icon_128x128@2x", 256),
    ("icon_256x256", 256), ("icon_256x256@2x", 512),
    ("icon_512x512", 512), ("icon_512x512@2x", 1024),
]


def version_del_proyecto() -> str:
    """Lee `__version__` de radar/__init__.py sin importar el paquete.

    Se lee la línea en lugar de importar por el mismo motivo que lo hace
    `actualizacion._version_del_arbol()`: no hace falta ejecutar nada para saber un
    número, y así este script no depende de que el paquete importe limpiamente.

    Es la ÚNICA fuente de la versión. El `CFBundleShortVersionString` se genera de aquí
    en cada compilación justamente para que no puedan separarse: una app que dice 1.3.0
    en «Acerca de» sobre un código 1.4.0 es una pista falsa el día que algo falle.
    """
    init = RAIZ / "radar" / "__init__.py"
    for linea in init.read_text(encoding="utf-8").splitlines():
        if linea.startswith("__version__"):
            return linea.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit(f"__version__ nicht gefunden in {init}")


def hay(programa: str) -> bool:
    return shutil.which(programa) is not None


def hay_compilador() -> bool:
    """¿`swiftc` existe Y arranca?

    No basta con `which`, y es la misma trampa que documenta `start.command` para
    Python: macOS trae `/usr/bin/swiftc` en cualquier Mac, esté o no instalado el
    compilador. Si no lo está, ese fichero es un lanzador que abre el instalador de las
    herramientas de Apple y falla.

    Con solo `which` se intentaba compilar en el Mac de un compañero que no las tiene,
    la compilación fallaba y el script abortaba —sin llegar nunca a usar el binario
    prefabricado, que existe precisamente para ese caso—. Así que se comprueba
    ejecutándolo.
    """
    if not hay("swiftc"):
        return False
    r = subprocess.run(["swiftc", "--version"], capture_output=True, text=True)
    return r.returncode == 0


def _correr(orden: list[str], que: str) -> None:
    r = subprocess.run(orden, capture_output=True, text=True)
    if r.returncode != 0:
        detalle = (r.stderr or r.stdout or "").strip()
        raise SystemExit(f"Fehlgeschlagen – {que}:\n{detalle[:2000]}")


def construir_icono(destino: Path) -> None:
    """SVG -> .icns con solo `sips` e `iconutil`, que vienen con macOS.

    Así el icono se versiona como texto —se puede revisar en un diff— en lugar de como
    diez PNG binarios, y no hace falta ninguna herramienta de diseño para retocarlo.
    """
    if not (hay("sips") and hay("iconutil")):
        raise SystemExit("`sips` und `iconutil` fehlen; die App lässt sich nur unter "
                         "macOS bauen.")

    conjunto = destino.parent / "Radar.iconset"
    if conjunto.exists():
        shutil.rmtree(conjunto)
    conjunto.mkdir(parents=True)
    for nombre, px in TAMANOS_ICONO:
        _correr(["sips", "-s", "format", "png",
                 "--resampleHeightWidth", str(px), str(px),
                 str(ICONO_SVG), "--out", str(conjunto / f"{nombre}.png")],
                f"Symbol auf {px} px rastern")
    _correr(["iconutil", "-c", "icns", str(conjunto), "-o", str(destino)],
            ".icns-Datei packen")
    shutil.rmtree(conjunto)


def compilar(destino: Path, universal: bool = True) -> str:
    """Compila el shell. Devuelve qué se ha hecho, para poder contarlo.

    Universal (Intel + Apple Silicon) para que sirva en el Mac de cualquier compañero:
    dos pasadas de `swiftc` y `lipo` para unirlas. Si la pasada de Intel falla —el SDK
    de las Command Line Tools no siempre trae todas las bibliotecas de compatibilidad
    para x86_64— se sigue con solo la arquitectura de este Mac y se dice, en lugar de
    romper la compilación por una arquitectura que quizá nadie necesite.
    """
    tmp = destino.parent / "_arq"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        hechas = []
        for arco in ("arm64", "x86_64"):
            if not universal and arco != "arm64":
                continue
            salida = tmp / arco
            r = subprocess.run(
                ["swiftc", "-O", "-target", f"{arco}-apple-macos{MINIMO_MACOS}",
                 str(FUENTE), "-o", str(salida)],
                capture_output=True, text=True,
            )
            if r.returncode == 0:
                hechas.append(salida)
            elif arco == "arm64":
                raise SystemExit(f"Kompilieren fehlgeschlagen:\n{(r.stderr or '')[:2000]}")

        if len(hechas) > 1:
            _correr(["lipo", "-create", *map(str, hechas), "-output", str(destino)],
                    "beide Architekturen zusammenführen")
            return "universell kompiliert (arm64 + x86_64)"
        shutil.copy2(hechas[0], destino)
        return "nur für arm64 kompiliert (ohne x86_64)"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def copiar_el_programa(recursos: Path) -> list[str]:
    """Mete el código en Contents/Resources. Devuelve qué ha entrado.

    Los datos NO van aquí y no pueden ir: dentro de un .app no se escribe —puede estar
    en /Applications, puede estar firmado, y la actualización lo sustituye entero—. De
    eso se encarga `radar/rutas.py`, que al ver que el código está dentro de un bundle
    manda la base y los perfiles a ~/Library/Application Support.
    """
    metidos = []
    for rel in DENTRO_DEL_BUNDLE:
        origen = RAIZ / rel
        if not origen.exists():
            if rel in OPCIONALES:
                continue
            raise SystemExit(f"{rel} fehlt, muss aber in der App enthalten sein.")
        destino = recursos / rel
        destino.parent.mkdir(parents=True, exist_ok=True)
        if origen.is_dir():
            shutil.copytree(
                origen, destino,
                ignore=shutil.ignore_patterns(*NO_COPIAR),
            )
        else:
            shutil.copy2(origen, destino)
        metidos.append(rel)
    return metidos


def escribir_plist(contents: Path, version: str) -> None:
    plist = {
        "CFBundleName": "Ausschreibungsradar",
        "CFBundleDisplayName": "Ausschreibungsradar",
        "CFBundleIdentifier": IDENTIFICADOR,
        "CFBundleExecutable": EJECUTABLE,
        "CFBundleIconFile": "AppIcon",
        "CFBundlePackageType": "APPL",
        # Sin esto macOS da por hecho que la app está en inglés, y el panel de guardar el
        # PDF sale con «Save As» y «Cancel» en un Mac en alemán.
        "CFBundleDevelopmentRegion": "de",
        "CFBundleLocalizations": ["de"],
        "CFBundleShortVersionString": version,
        "CFBundleVersion": version,
        "LSMinimumSystemVersion": MINIMO_MACOS,
        "LSApplicationCategoryType": "public.app-category.business",
        "NSHighResolutionCapable": True,
        # Sin esto la ventana sale en blanco y no hay ningún error: App Transport
        # Security bloquea HTTP, y el servidor del proyecto es HTTP en 127.0.0.1 a
        # propósito —no es un servicio de red, es un proceso hablando consigo mismo—.
        "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},
        # Una sola ventana y sin documentos: que no salga en «Abrir con».
        "LSUIElement": False,
        "NSSupportsAutomaticTermination": False,
        "NSSupportsSuddenTermination": False,
    }
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
    (contents / "PkgInfo").write_text("APPL????", encoding="utf-8")


def comprimir_para_release(version: str) -> Path:
    """Deja un .zip del .app listo para adjuntar a la release. Devuelve su ruta.

    Se usa `ditto` y no `zip` porque es la herramienta de macOS para esto: conserva los
    enlaces simbólicos y los metadatos del bundle. Un `.app` comprimido con `zip -r` a
    secas puede llegar al otro lado sin poder abrirse.

    Se imprime también el SHA-256 del fichero, que este sí es estable: lo subes tú.

    ⚠️ Pero NO lo pongas en las notas de la release. La versión 1.0.0 de este radar barre
    el cuerpo de la release buscando cualquier palabra de 64 dígitos hexadecimales, y la
    compara con el `zipball_url` —el zip del código fuente, que GitHub genera al vuelo
    desde el tag—, no con este adjunto. Un hash en las notas deja a quien siga en esa
    versión sin poder actualizar. Y no hace falta: el actualizador de ahora comprueba la
    app contra el `digest` que calcula GitHub al subir el adjunto.
    """
    destino = RAIZ / f"Ausschreibungsradar {version}.zip"
    destino.unlink(missing_ok=True)
    if not hay("ditto"):
        raise SystemExit("`ditto` fehlt; das Programm gehört zu macOS.")
    _correr(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent",
             str(DESTINO), str(destino)], "App zippen")
    return destino


def version_instalada() -> str | None:
    plist = DESTINO / "Contents" / "Info.plist"
    if not plist.exists():
        return None
    try:
        return plistlib.loads(plist.read_bytes()).get("CFBundleShortVersionString")
    except Exception:
        return None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Baut die macOS-App.")
    p.add_argument("--prefabricar", action="store_true",
                   help="kopiert das kompilierte Binary nach macos/prefabricado/ "
                        "(vor einer Veröffentlichung)")
    p.add_argument("--forzar", action="store_true",
                   help="baut neu, auch wenn die App schon die richtige Version hat")
    p.add_argument("--solo-arm64", action="store_true",
                   help="lässt die Intel-Variante aus")
    p.add_argument("--zip", action="store_true",
                   help="legt ein ZIP der App für die Veröffentlichung an")
    args = p.parse_args(argv)

    if sys.platform != "darwin":
        print("Die App lässt sich nur unter macOS bauen.", file=sys.stderr)
        return 1

    version = version_del_proyecto()
    if not args.forzar and version_instalada() == version:
        print(f"„{DESTINO.name}“ hat bereits Version {version}. "
              "Mit --forzar wird trotzdem neu gebaut.")
        return 0

    if DESTINO.exists():
        shutil.rmtree(DESTINO)
    contents = DESTINO / "Contents"
    macos = contents / "MacOS"
    recursos = contents / "Resources"
    macos.mkdir(parents=True)
    recursos.mkdir(parents=True)

    notas = []

    # El binario: compilarlo si se puede, y si no, el del repositorio.
    binario = macos / EJECUTABLE
    compilado = False
    if hay_compilador():
        try:
            notas.append(compilar(binario, universal=not args.solo_arm64))
            compilado = True
        except SystemExit as exc:
            # Si la compilación falla habiendo prefabricado, se usa ese y se dice: es
            # mejor una app que funciona con el binario del repositorio que ninguna.
            if not (PREFABRICADO / EJECUTABLE).exists():
                raise
            notas.append(f"Kompilieren fehlgeschlagen ({str(exc)[:120]}); "
                         "das vorkompilierte Binary wird verwendet")
        if compilado and args.prefabricar:
            PREFABRICADO.mkdir(parents=True, exist_ok=True)
            shutil.copy2(binario, PREFABRICADO / EJECUTABLE)
            notas.append("Binary nach macos/prefabricado/ kopiert")
    if not compilado:
        listo = PREFABRICADO / EJECUTABLE
        if not listo.exists():
            print("Dieser Mac kann kein Swift kompilieren, und ein vorkompiliertes "
                  "Binary fehlt.\nDie App lässt sich so nicht bauen.\n\n"
                  "Möglichkeiten:\n"
                  "  · Installiere einmalig die Befehlszeilenwerkzeuge von Apple:\n"
                  "        xcode-select --install\n"
                  "  · Oder nimm start.command: Das tut dasselbe, nur ohne eigenes "
                  "Fenster.",
                  file=sys.stderr)
            return 1
        shutil.copy2(listo, binario)
        if "vorkompiliert" not in " ".join(notas):
            notas.append("vorkompiliertes Binary verwendet (dieser Mac kann kein Swift "
                         "kompilieren)")
    binario.chmod(0o755)

    construir_icono(recursos / "AppIcon.icns")
    metidos = copiar_el_programa(recursos)
    notas.append("enthalten: " + ", ".join(metidos))
    escribir_plist(contents, version)

    # Firma ad hoc. Sin ella, macOS mata el proceso al abrirlo en algunos equipos y el
    # mensaje que sale no dice que sea por la firma.
    if hay("codesign"):
        _correr(["codesign", "--force", "--sign", "-", str(DESTINO)], "App signieren")
        notas.append("ad hoc signiert")

    if args.zip:
        paquete = comprimir_para_release(version)
        sha = hashlib.sha256(paquete.read_bytes()).hexdigest()
        notas.append(f"gezippt: {paquete.name} "
                     f"({paquete.stat().st_size // 1024} KB)")
        notas.append(f"SHA-256: {sha} (nicht in die Release-Notes schreiben)")

    print(f"OK · {DESTINO.name} · Version {version}")
    for n in notas:
        print(f"  · {n}")
    tam = sum(f.stat().st_size for f in DESTINO.rglob("*") if f.is_file()) // 1024
    print(f"\n{tam} KB, das Programm ist enthalten: Du kannst die App in den Ordner "
          "„Programme“\nziehen, zippen und verschicken. Der andere Mac braucht nur "
          "Python 3.9 oder neuer.\n\n"
          "Persönliche Daten (Datenbank, Bearbeitungsstatus, Suchbegriffe) liegen in\n"
          "~/Library/Application Support/Ausschreibungsradar, nicht in der App.\n")
    if "config/suchprofile.team.json" in metidos:
        print("Das Team-Suchprofil (config/suchprofile.team.json) ist enthalten: Wer die "
              "App\nöffnet, startet mit diesen Suchbegriffen.")
    else:
        print("Ein Team-Suchprofil gibt es noch nicht: Wer die App öffnet, startet mit "
              "der\nVorlage (config/suchprofile.beispiel.json). So gibst du deine "
              "Suchbegriffe weiter:\n"
              "  python3 radar.py compartir-perfiles")
    aviso = aviso_terminos_sin_compartir()
    if aviso:
        print(f"\n{aviso}")
    return 0


def aviso_terminos_sin_compartir() -> str | None:
    """Si tus términos han cambiado desde la última vez que los compartiste.

    Lo que viaja es `suchprofile.team.json`, no tu `suchprofile.json`: si se te olvida
    compartirlos, los compañeros reciben la lista de la vez anterior. Se avisa y no se
    copia solo porque publicar tus términos para todos tiene que ser una decisión.
    """
    propio = RAIZ / "config" / "suchprofile.json"
    equipo = RAIZ / "config" / "suchprofile.team.json"
    if not propio.exists() or not equipo.exists():
        return None
    if propio.read_text(encoding="utf-8") == equipo.read_text(encoding="utf-8"):
        return None
    return ("Achtung: Deine Suchbegriffe (config/suchprofile.json) weichen vom "
            "Team-Suchprofil ab.\nWenn das Team deine bekommen soll, führ vor der "
            "Veröffentlichung das hier aus:\n"
            "  python3 radar.py compartir-perfiles")


if __name__ == "__main__":
    raise SystemExit(main())
