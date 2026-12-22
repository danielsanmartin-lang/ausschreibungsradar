#!/usr/bin/env python3
"""Regenera config/certs/ca-bundle.pem desde el almacén de CAs de Mozilla.

El bundle empaquetado envejece: las CAs se renuevan y se retiran. Ejecuta esto
una o dos veces al año, o cuando una fuente empiece a dar CERTIFICATE_VERIFY_FAILED.

    pip install --upgrade certifi
    python3 herramientas/regenerar_ca_bundle.py

Comprueba que las dos raíces de Let's Encrypt, con las que se firman
oeffentlichevergabe.de y su API, siguen presentes y aborta si falta alguna, porque su
ausencia rompe la descarga de forma silenciosa.
"""

from __future__ import annotations

import datetime
import hashlib
import pathlib
import ssl
import sys

RAIZ = pathlib.Path(__file__).resolve().parent.parent
DESTINO = RAIZ / "config" / "certs" / "ca-bundle.pem"

# Deben coincidir con radar/net.py: HUELLAS_ESPERADAS
RAICES = {
    "96bcec06264976f37460779acf28c5a7cfe8a3c0aae11a8ffcee05c0bddf08c6": "ISRG Root X1",
    "69729b8e15a86efc177a57afb7171dfc64add28c2fca8cf1507e34453ccb1470": "ISRG Root X2",
}


def huellas(texto: str) -> set[str]:
    ini_m, fin_m = "-----BEGIN CERTIFICATE-----", "-----END CERTIFICATE-----"
    res, pos = set(), 0
    while (ini := texto.find(ini_m, pos)) != -1:
        fin = texto.find(fin_m, ini)
        if fin == -1:
            break
        fin += len(fin_m)
        res.add(hashlib.sha256(ssl.PEM_cert_to_DER_cert(texto[ini:fin] + "\n")).hexdigest())
        pos = fin
    return res


def main() -> int:
    try:
        import certifi
    except ImportError:
        print("certifi fehlt. Installiere es mit: pip install certifi", file=sys.stderr)
        return 1

    contenido = pathlib.Path(certifi.where()).read_text(encoding="utf-8")
    presentes = huellas(contenido)

    faltan = [n for fp, n in RAICES.items() if fp not in presentes]
    if faltan:
        print(
            "ABGEBROCHEN: Im Mozilla-Zertifikatsspeicher fehlen diese Stammzertifikate:\n  - "
            + "\n  - ".join(faltan)
            + "\nOhne sie scheitert die Verbindung zu oeffentlichevergabe.de. "
            "Das Bundle bleibt unverändert.",
            file=sys.stderr,
        )
        return 1

    version = getattr(certifi, "__version__", "n/d")
    cabecera = (
        "# Bundle de CAs raíz para ausschreibungsradar.\n"
        "#\n"
        "# Origen: almacén de CAs de Mozilla (paquete certifi). Las raíces que no pueden\n"
        "# faltar son las de Let's Encrypt, que firman oeffentlichevergabe.de:\n"
        "#   - ISRG Root X1\n"
        "#   - ISRG Root X2\n"
        "#\n"
        "# Se empaqueta completo a propósito: los intérpretes de Python instalados\n"
        "# desde python.org suelen venir SIN raíces cargadas, así que depender del\n"
        "# almacén del sistema haría que la herramienta funcionase en un Mac y no en\n"
        "# otro. Con este fichero el comportamiento es idéntico en cualquier equipo.\n"
        "#\n"
        f"# Generado: {datetime.date.today().isoformat()}  ·  certifi {version}\n"
        "# Regenerar: python3 herramientas/regenerar_ca_bundle.py\n\n"
    )
    DESTINO.write_text(cabecera + contenido, encoding="utf-8")
    n = contenido.count("-----BEGIN CERTIFICATE-----")
    print(f"OK · {DESTINO.relative_to(RAIZ)} · {n} Zertifikate · {DESTINO.stat().st_size // 1024} KB")
    print("Geprüfte Stammzertifikate: " + ", ".join(RAICES.values()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
