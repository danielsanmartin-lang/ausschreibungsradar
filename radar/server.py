"""Servidor local: sirve la bandeja y una pequeña API JSON.

Usa `http.server` de la biblioteca estándar a propósito. No hay dependencias que
instalar, no hay build, no hay cuentas: un compañero clona la carpeta y arranca.

Escucha solo en 127.0.0.1. No es un servicio multiusuario ni pretende serlo.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import re
import sqlite3
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import (automatica, avisos_adjudicacion, avisos_cambios, avisos_llamadas, bajas, busqueda, categorias,
               consultas, db, desglose, enlaces, pipeline, relicitacion, rutas)
from .db import ESTADOS_REVISION
from .sources.base import NUTS1_BUNDESLAND

log = logging.getLogger(__name__)

RAIZ = rutas.CODIGO
WEB = rutas.WEB

# Los meses que acepta /api/analitica. Se comprueba la forma porque el valor acaba en una
# comparación de texto contra `substr(fecha, 1, 7)`: '2024' o '24-01' no fallarían, solo
# devolverían un conjunto distinto sin decir nada.
_ES_MES = re.compile(r"^\d{4}-\d{2}$")

TIPOS = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}

# El cuerpo más grande que se acepta en un POST. Lo más grande que manda la interfaz es
# `suchprofile.json` entero (unos 11 KB) o la lista de ids de «Limpiar sin revisar» al
# deshacer (unos miles de ids, 10–25 KB): un mega deja cuarenta veces de margen. Sin
# tope, un `Content-Length` enorme hacía que `rfile.read()` intentara reservarlo entero,
# y uno negativo leía hasta que se cerrara la conexión.
MAXIMO_CUERPO = 1_000_000


def _es_bloqueo(exc: sqlite3.OperationalError) -> bool:
    """¿Es «la base está ocupada» y no un error de la consulta?

    Las rutas que buscan con FTS5 capturan `OperationalError` para decir «búsqueda no
    válida» cuando la sintaxis no cuadra, pero «database is locked» también lo es, y
    salía como un 400 que culpaba a lo escrito en la caja. Ese se deja subir hasta
    `_atender`, que responde 503 y la interfaz sabe reintentar.
    """
    texto = str(exc).lower()
    return "locked" in texto or "busy" in texto


def _perfiles_activos() -> list[str]:
    """Los nombres de los perfiles marcados como activos, o [] si no se pueden leer.

    Es para el desplegable de la bandeja: un perfil recién activado que todavía no ha
    casado con nada no está en `matches`, así que sin esto no aparecería hasta que
    entrara la primera licitación por él —y quien lo acaba de activar lo lee como que
    no se ha guardado—.

    Se traga cualquier error a propósito: la cabecera es lo primero que se pinta, y un
    `suchprofile.json` a medio editar no puede dejar la aplicación sin contadores. Quien sí
    tiene que protestar es `/api/perfiles`, que es donde se edita.
    """
    from .matching import leer_fichero_perfiles

    try:
        datos = leer_fichero_perfiles()
    except (OSError, ValueError):
        return []
    return [
        p["nombre"] for p in datos.get("perfiles", [])
        if isinstance(p, dict) and p.get("nombre") and p.get("activo", True)
    ]


def _filtros_bandeja(params: dict) -> dict:
    """Los filtros de la bandeja tal como llegan en la URL. Los comparten la lista y el
    CSV, para que «Exportar CSV» baje exactamente lo que se ve."""
    return dict(
        perfil=params.get("perfil") or None,
        estado_revision=params.get("estado") or None,
        solo_vivas=params.get("vivas", "1") == "1",
        bundesland=params.get("bundesland") or None,
        land=params.get("land") or None,
        fuente=params.get("fuente") or None,
        importe_min=float(params["importe_min"]) if params.get("importe_min") else None,
        cierran_en_dias=(
            int(params["cierran_en_dias"]) if params.get("cierran_en_dias") else None
        ),
        busqueda=params.get("q") or None,
        solo_novedades=params.get("novedades") == "1",
        con_plazo=params.get("con_plazo") == "1",
        sin_vencidas=params.get("sin_vencidas") == "1",
        # Los de «Qué tengo de verdad hoy» (Analítica).
        solo_casan=params.get("solo_casan") == "1",
        puntuacion_min=(
            float(params["puntuacion_min"]) if params.get("puntuacion_min") else None
        ),
        cerradas=params.get("cerradas") == "1",
        fase=params.get("fase") or None,
        # Los de «Más filtros». Las fechas y el CPV los valida `_condiciones`.
        organo=params.get("organo") or None,
        empresa=params.get("empresa") or None,
        cpv=params.get("cpv") or None,
        procedimiento=params.get("procedimiento") or None,
        publicada_desde=params.get("publicada_desde") or None,
        publicada_hasta=params.get("publicada_hasta") or None,
        importe_max=float(params["importe_max"]) if params.get("importe_max") else None,
        sda=params.get("sda") or None,
        nivel_admin=params.get("nivel_admin") or None,
        partner=params.get("partner") == "1",
        orden=params.get("orden", consultas.ORDEN_POR_DEFECTO),
    )


def _construir_lotes_detalle(raw: dict, lotes_encajan: list[dict]) -> list[dict]:
    """Combina los lotes del anuncio (`raw['lotes']`), sus adjudicaciones por lote
    (`raw['adjudicaciones']`) y cuáles encajan con los perfiles (`lotes_encajan`)."""
    lotes = raw.get("lotes") or []
    adjs = raw.get("adjudicaciones") or []
    if not lotes and not adjs:
        return []
    encajan_nums = {str(le.get("lote")) for le in (lotes_encajan or []) if le.get("lote") is not None}
    encajan_nombres = {(le.get("nombre") or "").strip().lower() for le in (lotes_encajan or []) if le.get("nombre")}
    por_lote_adj: dict[str, list[dict]] = {}
    for a in adjs:
        clave = str(a.get("lote")) if a.get("lote") is not None else ""
        por_lote_adj.setdefault(clave, []).append(a)

    salida: list[dict] = []
    if lotes:
        for l in lotes:
            num = str(l.get("lote")) if l.get("lote") is not None else ""
            nombre = l.get("nombre")
            encaja = (
                (bool(num) and num in encajan_nums)
                or (bool(nombre) and nombre.strip().lower() in encajan_nombres)
            )
            res = por_lote_adj.get(num) or []
            ganadores = list(dict.fromkeys(r["adjudicatario"] for r in res if r.get("adjudicatario")))
            nifs = list(dict.fromkeys(r["nif_adjudicatario"] for r in res if r.get("nif_adjudicatario")))
            imp_adj = None
            for r in res:
                if r.get("importe") is not None:
                    try:
                        imp_adj = float(r["importe"])
                        break
                    except (TypeError, ValueError):
                        pass
            imp_lic = None
            if l.get("importe") is not None:
                try:
                    imp_lic = float(l["importe"])
                except (TypeError, ValueError):
                    pass
            num_of = next((r["num_ofertas"] for r in res if r.get("num_ofertas") is not None), None)
            fecha_adj = next((r["fecha"] for r in res if r.get("fecha")), None)
            salida.append({
                "lote": l.get("lote"),
                "nombre": nombre,
                "descripcion": l.get("descripcion"),
                "cpv": l.get("cpv") or [],
                "importe": imp_lic,
                "encaja": encaja,
                "adjudicatario": " · ".join(ganadores) or None,
                "nif_adjudicatario": " · ".join(nifs) or None,
                "importe_adjudicacion": imp_adj,
                "fecha_adjudicacion": fecha_adj,
                "num_ofertas": num_of,
            })
    else:
        for a in adjs:
            imp_adj = None
            if a.get("importe") is not None:
                try:
                    imp_adj = float(a["importe"])
                except (TypeError, ValueError):
                    pass
            salida.append({
                "lote": a.get("lote"),
                "nombre": None,
                "descripcion": None,
                "cpv": [],
                "importe": None,
                "encaja": str(a.get("lote")) in encajan_nums if a.get("lote") is not None else False,
                "adjudicatario": a.get("adjudicatario"),
                "nif_adjudicatario": a.get("nif_adjudicatario"),
                "importe_adjudicacion": imp_adj,
                "fecha_adjudicacion": a.get("fecha"),
                "num_ofertas": a.get("num_ofertas"),
            })
    return salida


class Manejador(BaseHTTPRequestHandler):
    server_version = "ausschreibungsradar"
    ruta_bd: Path = db.BD_POR_DEFECTO
    _local = threading.local()

    # --- utilidades ---------------------------------------------------------

    @property
    def con(self) -> sqlite3.Connection:
        # Una conexión por hilo: sqlite3 no admite compartirlas entre hilos. Con
        # `ThreadingHTTPServer` cada petición trae su hilo, así que en la práctica es una
        # por petición. Por eso se abre con `db.abrir()` y no con `db.conectar()`: la base
        # ya la dejó preparada `arrancar()`, y preparar es lo que podía quedarse esperando
        # a una búsqueda en marcha.
        if getattr(self._local, "con", None) is None:
            self._local.con = db.abrir(self.ruta_bd)
        return self._local.con

    def finish(self) -> None:
        try:
            super().finish()
        finally:
            con = getattr(self._local, "con", None)
            if con is not None:
                self._local.con = None
                con.close()

    def _json(self, datos, codigo: int = 200) -> None:
        cuerpo = json.dumps(datos, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(cuerpo)

    def _error(self, mensaje: str, codigo: int = 400) -> None:
        self._json({"error": mensaje}, codigo)

    def _descarga(self, cuerpo: bytes, tipo: str, nombre: str) -> None:
        """Una descarga. Con `attachment`, que es lo que hace que la ventana de macOS la
        guarde en Descargas en lugar de intentar enseñarla (ver `Radar.swift`)."""
        self.send_response(200)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Disposition", f'attachment; filename="{nombre}"')
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(cuerpo)

    def _csv(self, columnas: list, filas: list, nombre: str) -> None:
        """Una descarga CSV."""
        buffer = io.StringIO()
        escritor = csv.writer(buffer)
        escritor.writerow(columnas)
        escritor.writerows(filas)
        cuerpo = buffer.getvalue().encode("utf-8-sig")  # BOM para que Excel respete acentos
        self._descarga(cuerpo, "text/csv; charset=utf-8", nombre)

    def _estatico(self, ruta: str) -> None:
        nombre = "index.html" if ruta in ("/", "") else ruta.lstrip("/")
        destino = (WEB / nombre).resolve()
        # Nada de servir fuera de web/. Comparando rutas y no texto: con `startswith`,
        # `/../web.anterior/app.js` —la copia que deja el actualizador— pasaba el filtro.
        if not destino.is_relative_to(WEB.resolve()) or not destino.is_file():
            self.send_error(404, "Nicht gefunden")
            return
        cuerpo = destino.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", TIPOS.get(destino.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(cuerpo)))
        # `no-store` también aquí, y no solo en las respuestas JSON. Sin ninguna cabecera
        # de caché el navegador aplica su heurística y se queda con los scripts viejos: el
        # día que alguien pulsa «Actualizar ahora», el código nuevo entra en disco, el
        # servidor arranca con él y la pantalla sigue siendo la de antes. Actualizar y no
        # notarlo es peor que no actualizar. Son unos pocos ficheros pequeños servidos
        # desde el propio equipo, así que releerlos no cuesta nada medible.
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(cuerpo)

    def log_message(self, formato, *args):  # silencia el log por petición
        log.debug(formato, *args)

    # --- guardas ------------------------------------------------------------

    def _peticion_ajena(self) -> bool:
        """¿Viene de fuera de la propia aplicación?

        El servidor solo escucha en 127.0.0.1, pero eso no basta: cualquier web abierta en
        el navegador puede mandarle un POST (un formulario o un `fetch` en `text/plain` no
        necesitan permiso previo) y reescribir los términos, lanzar la actualización o
        marcarlo todo como visto. Y con «DNS rebinding», un dominio que pasa a apuntar a
        127.0.0.1 podría hasta leer las respuestas.

        - `Host` tiene que ser el nuestro: eso para el rebinding, que llega con el nombre
          del dominio ajeno.
        - `Origin`, si viene, también: los navegadores lo mandan en todo POST entre
          sitios. Sin `Origin` (el lanzador de macOS, curl) se acepta.

        No se exige `Content-Type`: el lanzador de macOS ya instalado manda su POST de
        reinicio sin cabeceras, y lo que protege es `Origin`.
        """
        puerto = self.server.server_address[1]
        propios = {f"127.0.0.1:{puerto}", f"localhost:{puerto}", f"[::1]:{puerto}"}
        if (self.headers.get("Host") or "").strip().lower() not in propios:
            return True
        origen = (self.headers.get("Origin") or "").strip().lower().rstrip("/")
        return bool(origen) and origen not in {f"http://{h}" for h in propios}

    def _atender(self, metodo) -> None:
        if self._peticion_ajena():
            self.send_error(403, "Nur aus der App selbst erlaubt")
            return
        try:
            metodo()
        except sqlite3.OperationalError as exc:
            # «database is locked»: una búsqueda tiene tomada la escritura más de los 30 s
            # que espera la conexión. Antes el hilo moría sin responder y la pantalla daba
            # el cambio por guardado; ahora lo dice y se puede reintentar.
            log.warning("Datenbank belegt bei %s: %s", self.path, exc)
            try:
                self._error("Die Datenbank ist gerade mit einem Abruf beschäftigt. "
                            "Versuch es in ein paar Sekunden noch einmal.", 503)
            except OSError:
                pass

    # --- rutas --------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802
        self._atender(self._get)

    def do_POST(self) -> None:  # noqa: N802
        self._atender(self._post)

    def _get(self) -> None:
        partes = urlparse(self.path)
        params = {k: v[0] for k, v in parse_qs(partes.query).items()}

        if partes.path == "/api/resumen":
            self._json(consultas.resumen(
                self.con,
                en_marcha=busqueda.en_marcha() is not None,
                perfiles_activos=_perfiles_activos(),
            ))

        elif partes.path == "/api/bandeja":
            try:
                datos = consultas.bandeja(
                    self.con, **_filtros_bandeja(params),
                    limite=min(int(params.get("limite", 200)), 1000),
                    offset=int(params.get("offset", 0)),
                )
                consultas.anotar_partners_organo(self.con, datos["items"])
                self._json(datos)
            except sqlite3.OperationalError as exc:
                if _es_bloqueo(exc):
                    raise
                # Típico: sintaxis de FTS5 inválida en la caja de búsqueda.
                self._error(f"Ungültige Suche: {exc}")
            except ValueError as exc:
                self._error(str(exc))

        elif partes.path == "/api/bandeja/opciones":
            # Lo que ofrecen los desplegables de «Más filtros».
            self._json(consultas.opciones_bandeja(self.con))

        elif partes.path == "/api/siguiendo":
            datos = consultas.siguiendo(self.con)
            consultas.anotar_partners_organo(self.con, datos["en_plazo"])
            self._json(datos)

        elif partes.path == "/api/avisos-al-abrir":
            # El diálogo al entrar: lo que sigues y se ha adjudicado desde el último «OK»,
            # y las relicitaciones esperadas cuya ventana se abre.
            self._json({
                "adjudicaciones": avisos_adjudicacion.pendientes(self.con),
                "relicitaciones": relicitacion.pendientes(self.con),
                # Plazo movido, documentos nuevos, rectificación o anulación.
                "cambios": avisos_cambios.pendientes(self.con),
                # «Volver a llamar» de un contrato de Vencimientos, el día que toca.
                "llamadas": avisos_llamadas.pendientes(self.con),
            })

        elif partes.path == "/api/hoy":
            self._json(consultas.hoy(self.con))

        elif partes.path == "/api/sda":
            # Los sistemas dinámicos de ciberseguridad que siguen admitiendo empresas.
            items = consultas.anotar_partners_organo(self.con, consultas.sda_vigentes(self.con))
            self._json({"items": items, "sin_decidir": consultas.sda_sin_decidir(items)})

        elif partes.path == "/api/otras":
            elegidas = [c for c in (params.get("categorias") or "").split(",") if c]
            try:
                self._json(consultas.otras(
                    self.con,
                    categorias_elegidas=elegidas,
                    busqueda=params.get("q") or None,
                    solo_vivas=params.get("vivas", "1") == "1",
                    bundesland=params.get("bundesland") or None,
                    land=params.get("land") or None,
                    tipo=params.get("tipo") or None,
                    importe_min=float(params["importe_min"]) if params.get("importe_min") else None,
                    estado_revision=params.get("estado") or None,
                    orden=params.get("orden", consultas.ORDEN_POR_DEFECTO),
                    limite=min(int(params.get("limite", 100)), 1000),
                    offset=int(params.get("offset", 0)),
                ))
            except sqlite3.OperationalError as exc:
                if _es_bloqueo(exc):
                    raise
                self._error(f"Ungültige Suche: {exc}")
            except ValueError as exc:
                self._error(str(exc))

        elif partes.path == "/api/categorias":
            # Lo que necesita la pestaña para pintar sus chips y sus desplegables sin
            # tener que saberse de memoria las temáticas ni las comunidades.
            self._json({
                "categorias": [{"clave": c.clave, "nombre": c.nombre}
                               for c in categorias.CATEGORIAS],
                "resto": {"clave": categorias.RESTO,
                          "nombre": categorias.NOMBRES[categorias.RESTO]},
                "toda_la_it": {"clave": categorias.TODA_LA_IT,
                               "nombre": categorias.NOMBRES[categorias.TODA_LA_IT]},
                "bundesland": sorted(NUTS1_BUNDESLAND.values()),
                "tipos": list(consultas.TIPOS_CONTRATO) + ["otros"],
            })

        elif partes.path == "/api/vencimientos":
            try:
                meses = max(1, min(int(params.get("meses", 6)), 60))
            except ValueError:
                return self._error("Ungültige Anzahl von Monaten.")
            try:
                self._json(consultas.vencimientos(
                    self.con, meses=meses, perfil=params.get("perfil") or None,
                    land=params.get("land") or None,
                    ver_descartados=params.get("descartados") == "1",
                    q=params.get("q") or None, solo_partners=params.get("partners") == "1",
                    orden=params.get("orden") or "fecha"))
            except ValueError as exc:
                self._error(str(exc))

        elif partes.path == "/api/adjudicatarios":
            try:
                limite = max(1, min(int(params.get("limite", 25)), 200))
            except ValueError:
                return self._error("Ungültiges Limit.")
            try:
                ambito = consultas.Ambito.de(params.get("perfil"), params.get("categoria"),
                                             params.get("land"))
            except ValueError as exc:
                return self._error(str(exc))
            datos = consultas.adjudicatarios(self.con, ambito=ambito, limite=limite,
                                             q=params.get("q") or None)
            favoritas = consultas.claves_favoritas(self.con, "empresa")
            partners = consultas.claves_partner(self.con)

            claves_partner = {c for c, _ in partners}

            # `partner`: es ella, y el botón de la fila la desmarca. `con_partner`: el partner
            # que lleva dentro, aunque sea una UTE, que es lo que dice la etiqueta.
            def marcar(items):
                return [{**it,
                         "favorito": consultas.normalizar_empresa(it["empresa"]) in favoritas,
                         "partner": consultas.normalizar_empresa(it["empresa"]) in claves_partner,
                         "con_partner": consultas.partner_de(it["empresa"], partners)}
                        for it in items]

            datos["items"] = marcar(datos["items"])
            if "otro_ambito" in datos:
                datos["otro_ambito"]["items"] = marcar(datos["otro_ambito"]["items"])
            self._json(datos)

        elif partes.path == "/api/favoritos":
            self._json(consultas.favoritos(self.con))

        elif partes.path == "/api/partners":
            self._json({"items": consultas.partners(self.con)})

        elif partes.path == "/api/contratos-empresa":
            empresa = params.get("empresa")
            if not empresa:
                return self._error("Das Unternehmen fehlt.")
            try:
                ambito = consultas.Ambito.de(params.get("perfil"), params.get("categoria"),
                                             params.get("land"))
            except ValueError as exc:
                return self._error(str(exc))
            self._json({"items": consultas.contratos_de(self.con, empresa, ambito=ambito)})

        elif partes.path in ("/api/organismos", "/api/organismo", "/api/competidor"):
            try:
                ambito = consultas.Ambito.de(params.get("perfil"), params.get("categoria"),
                                             params.get("land"))
            except ValueError as exc:
                return self._error(str(exc))
            if partes.path == "/api/organismos":
                datos = consultas.organismos(self.con, ambito=ambito, q=params.get("q") or None)
                favoritos = consultas.claves_favoritas(self.con, "organismo")
                datos["items"] = [{**it, "favorito": it["organo"] in favoritos}
                                  for it in datos["items"]]
                return self._json(datos)
            if partes.path == "/api/organismo":
                nombre = params.get("nombre")
                if not nombre:
                    return self._error("Der Name fehlt.")
                ficha = consultas.ficha_organismo(self.con, nombre, ambito=ambito)
                quien = "dieser Vergabestelle"
            else:
                empresa = params.get("empresa")
                if not empresa:
                    return self._error("Das Unternehmen fehlt.")
                ficha = consultas.ficha_competidor(self.con, empresa, ambito=ambito)
                quien = "diesem Unternehmen"
            if ficha is None:
                # 404 y no una ficha vacía: la pantalla lo dice, y sugiere cambiar el ámbito.
                return self._error(f"Keine Vorgänge zu {quien} in „{ambito.etiqueta}“.", 404)
            # Aparte de la ficha, que va en caché: marcar o desmarcar no la invalida.
            tipo = "organismo" if partes.path == "/api/organismo" else "empresa"
            nombre = ficha.get("organo") if tipo == "organismo" else ficha.get("empresa")
            extra = {"favorito": consultas.clave_favorito(tipo, nombre)
                     in consultas.claves_favoritas(self.con, tipo)}
            if tipo == "organismo":
                # Los partners que ya trabajan con él, con sus contratos: de toda la base,
                # sea cual sea el ámbito que se mire.
                extra["partners_organo"] = consultas.partners_del_organo(
                    self.con, nombre, ficha.get("nifs"))
            if tipo == "empresa":
                # Exacta, y no «hay un partner dentro»: el botón de la ficha marca o desmarca
                # esta empresa, y la ficha de una UTE con un partner no es la del partner.
                extra["partner"] = consultas.normalizar_empresa(nombre) in {
                    c for c, _ in consultas.claves_partner(self.con)}
            self._json({**ficha, **extra})

        elif partes.path == "/api/motivos-descarte":
            self._json({"items": consultas.motivos_descarte(self.con)})

        elif partes.path == "/api/analitica":
            # `desde` y `hasta` son 'AAAA-MM' y los pone la propia pestaña con sus tres
            # botones de rango, así que se validan por forma: un mes mal escrito llegaría
            # a un `substr(fecha, 1, 7) >= ?` y devolvería silenciosamente otra cosa.
            for clave in ("desde", "hasta"):
                valor = params.get(clave)
                if valor and not _ES_MES.match(valor):
                    return self._error(f"{clave} muss das Format 'JJJJ-MM' haben.")
            try:
                self._json(consultas.analitica(
                    self.con,
                    perfil=params.get("perfil") or None,
                    categoria=params.get("categoria") or None,
                    land=params.get("land") or None,
                    desde=params.get("desde") or None,
                    hasta=params.get("hasta") or None,
                ))
            except ValueError as exc:
                self._error(str(exc))

        elif partes.path == "/api/desglose":
            # Los expedientes de una barra, una baldosa o una celda de un gráfico. Con el
            # ámbito y el rango del gráfico de origen, que los pone la propia pantalla.
            for clave in ("desde", "hasta"):
                valor = params.get(clave)
                if valor and not _ES_MES.match(valor):
                    return self._error(f"{clave} muss das Format 'JJJJ-MM' haben.")
            try:
                self._json(desglose.desglose(
                    self.con,
                    origen=params.get("origen") or "",
                    bloque=params.get("bloque") or "",
                    clave=params.get("clave") or None,
                    nombre=params.get("nombre") or None,
                    perfil=params.get("perfil") or None,
                    categoria=params.get("categoria") or None,
                    land=params.get("land") or None,
                    desde=params.get("desde") or None,
                    hasta=params.get("hasta") or None,
                    limite=int(params.get("limite", desglose.LIMITE)),
                    offset=int(params.get("offset", 0)),
                ))
            except ValueError as exc:
                self._error(str(exc))

        elif partes.path == "/api/perfiles":
            from .matching import leer_fichero_perfiles

            try:
                datos = leer_fichero_perfiles()
            except (OSError, ValueError) as exc:
                return self._error(f"suchprofile.json konnte nicht gelesen werden: {exc}", 500)
            from .perfiles_equipo import PENDIENTE, Sincronizador

            self._json({
                "perfiles": datos.get("perfiles", []),
                "ayuda": datos.get("_ayuda", []),
                "motivos_descarte": list(db.MOTIVOS_DESCARTE),
                # Hay una lista nueva del equipo y no se ha aplicado sola porque estos
                # términos son tuyos: la pestaña pregunta.
                "equipo_pendiente": Sincronizador().situacion() == PENDIENTE,
            })

        elif partes.path == "/api/sugerencias-terminos":
            # Lo parecido que no entra, con los términos GUARDADOS (ver `sugerencias`).
            # Unos diez segundos: se pide con un botón, no al abrir la pestaña.
            from .matching import cargar_perfiles
            from .sugerencias import sugerir

            try:
                perfiles = cargar_perfiles()
            except (OSError, ValueError) as exc:
                return self._error(f"suchprofile.json konnte nicht gelesen werden: {exc}", 500)
            self._json({"perfiles": sugerir(self.con, perfiles)})

        elif partes.path == "/api/busqueda-estado":
            activa = busqueda.en_marcha()
            detalle = busqueda.detalle_progreso() if activa else None
            ultima = consultas._ultima_busqueda(self.con)
            self._json({
                "en_marcha": activa is not None,
                "iniciada": (activa or {}).get("iniciada"),
                "progreso": busqueda.ultimas_lineas() if activa else [],
                # Etapa, fase, bytes y ficheros: es lo que pinta la barra. La
                # aplicación distingue una carga inicial de una búsqueda normal por
                # `detalle.etapas`, que solo es > 0 en la primera.
                "detalle": detalle,
                # Por qué tarda, en palabras: la enseña la pantalla de arranque
                # cuando la búsqueda se alarga.
                "explicacion": busqueda.explicar_lentitud(detalle, ultima) if activa else None,
                "ultima_busqueda": ultima,
                # Lo que le falta a la carga inicial. Con la 1 pendiente la pantalla de
                # arranque la hace antes de entrar; el resto va por detrás.
                "etapas_pendientes": db.etapas_pendientes(
                    self.con, len(pipeline.ETAPAS_PRIMERA_CARGA)),
            })

        elif partes.path == "/api/preferencias":
            # Búsqueda automática y avisos: lo que se elige al final de «Términos de
            # búsqueda», con la hora de la última búsqueda y la de la siguiente.
            self._json(automatica.estado(self.con))

        elif partes.path == "/api/avisos":
            # Lo pregunta la ventana de macOS cada minuto para poner el aviso con sonido
            # (`Radar.swift`). Barato a propósito: casi siempre no hay búsquedas nuevas.
            self._json(automatica.avisos_pendientes(
                self.con, perfiles_activos=_perfiles_activos()))

        elif partes.path == "/api/resumen-novedades":
            try:
                self._json(consultas.resumen_novedades(
                    self.con,
                    params.get("periodo") or "busqueda",
                    perfiles_activos=_perfiles_activos(),
                ))
            except ValueError as exc:
                self._error(str(exc))

        elif partes.path == "/api/actualizacion":
            # Sale a internet, así que puede tardar unos segundos y puede fallar; por eso
            # `comprobar()` devuelve el error dentro y no como excepción: quedarse sin
            # red un rato no debe estropear la pantalla.
            from . import actualizacion

            self._json(actualizacion.comprobar())

        elif partes.path == "/api/novedades":
            # Lo pregunta la pantalla de arranque nada más abrirse. Si esta versión ya
            # se había estrenado —lo normal—, se apunta y no hay nada que contar. Si es
            # nueva, se apunta cuando se pulse «Continuar» (POST de abajo): quien cierra
            # la aplicación antes de leerlo vuelve a verlo la próxima vez.
            from . import __version__, novedades

            info = novedades.recien_actualizada(self.con)
            if not info:
                novedades.marcar_vista(self.con)
                return self._json({"actualizada": False, "version": __version__})
            self._json({"actualizada": True, **info,
                        **novedades.notas(info["desde"], info["hasta"])})

        elif partes.path == "/api/historial-versiones":
            # «Historial de versiones», al pie de la barra lateral: las notas de todas
            # las releases publicadas.
            from . import novedades

            self._json(novedades.historial())

        elif partes.path == "/api/actualizacion/estado":
            # No sale a internet: lee el progreso que va dejando en disco la instalación
            # y dice qué versión ejecuta este servidor. Lo pregunta la pantalla de
            # arranque cada segundo, así que tiene que ser barato.
            from . import actualizacion

            self._json(actualizacion.estado())

        elif partes.path.startswith("/api/licitacion/"):
            try:
                lic_id = int(partes.path.rsplit("/", 1)[-1])
            except ValueError:
                return self._error("Ungültige id.")
            # Se une con matches y revisiones: el panel necesita el motivo del
            # match y el estado de triaje, no solo los campos de la licitación.
            fila = self.con.execute(
                """SELECT l.*,
                          (SELECT group_concat(perfil, ' + ') FROM matches
                            WHERE licitacion_id = l.id) AS perfil,
                          (SELECT group_concat(motivo, '  ||  ') FROM matches
                            WHERE licitacion_id = l.id) AS motivo,
                          (SELECT MAX(puntuacion) FROM matches
                            WHERE licitacion_id = l.id) AS puntuacion,
                          (SELECT MAX(lotes) FROM matches
                            WHERE licitacion_id = l.id) AS lotes_encajan,
                          (SELECT MAX(importe_lotes) FROM matches
                            WHERE licitacion_id = l.id) AS importe_lotes,
                          COALESCE(r.estado, 'nuevo') AS estado_revision,
                          r.asignado_a, r.notas
                     FROM licitaciones l
                     LEFT JOIN revisiones r ON r.licitacion_id = l.id
                    WHERE l.id = ?""",
                (lic_id,),
            ).fetchone()
            if fila is None:
                return self._error("Bekanntmachung nicht gefunden.", 404)
            d = dict(fila)
            d["cpv"] = (d.get("cpv") or "").split()
            d["urls_pliegos"] = json.loads(d.get("urls_pliegos") or "[]")
            try:
                d["documentos"] = json.loads(d.get("documentos") or "[]")
            except (ValueError, TypeError):
                d["documentos"] = []
            try:
                raw_dict = json.loads(d.get("raw") or "{}")
                if not isinstance(raw_dict, dict):
                    raw_dict = {}
            except (ValueError, TypeError):
                raw_dict = {}
            d.pop("raw", None)
            d["lotes_encajan"] = consultas._lotes_encajan(d.get("lotes_encajan"))
            d["lotes_detalle"] = _construir_lotes_detalle(raw_dict, d["lotes_encajan"])
            d["criterios"] = raw_dict.get("criterios") or []
            # Lo que se publicó en otra moneda (Suiza): los importes de la ficha van en euros.
            d["importe_original"] = raw_dict.get("importe_original")

            # Si falta algún dato enriquecido en este anuncio (p. ej. un anuncio de TED o
            # una adjudicación sin los criterios/contacto/lotes del pliego), lo heredamos
            # de otro anuncio del mismo expediente (`clave_grupo`).
            if d.get("clave_grupo"):
                hermanos = self.con.execute(
                    """SELECT raw, documentos, peso_precio, peso_tecnico, peso_subjetivo,
                              num_ofertas, oferta_mas_baja, oferta_mas_alta,
                              ofertas_pyme, adjudicatario_pyme, nif_adjudicatario,
                              organo_telefono, organo_email, organo_web, organo_perfil_url,
                              prorroga_texto, prorroga_meses, nivel_admin, organo_padre, leitweg_id
                         FROM licitaciones
                        WHERE clave_grupo = ? AND id != ?
                        ORDER BY CASE WHEN fuente LIKE 'oeffentlichevergabe%' THEN 0 ELSE 1 END, id DESC""",
                    (d["clave_grupo"], lic_id),
                ).fetchall()
                for h in hermanos:
                    for campo in (
                        "peso_precio", "peso_tecnico", "peso_subjetivo",
                        "num_ofertas", "oferta_mas_baja", "oferta_mas_alta",
                        "ofertas_pyme", "adjudicatario_pyme", "nif_adjudicatario",
                        "organo_telefono", "organo_email", "organo_web", "organo_perfil_url",
                        "prorroga_texto", "prorroga_meses", "nivel_admin", "organo_padre", "leitweg_id",
                    ):
                        if d.get(campo) is None and h[campo] is not None:
                            d[campo] = h[campo]
                    if not d["documentos"] and h["documentos"]:
                        try:
                            d["documentos"] = json.loads(h["documentos"])
                        except (ValueError, TypeError):
                            pass
                    if (not d["lotes_detalle"] or not d["criterios"]) and h["raw"]:
                        try:
                            hraw = json.loads(h["raw"])
                        except (ValueError, TypeError):
                            hraw = {}
                        if isinstance(hraw, dict):
                            if not d["lotes_detalle"]:
                                d["lotes_detalle"] = _construir_lotes_detalle(hraw, d["lotes_encajan"])
                            if not d["criterios"] and hraw.get("criterios"):
                                d["criterios"] = hraw["criterios"]

            d["historial"] = consultas.historial(self.con, lic_id)
            d["categorias"] = consultas.categorias_de(self.con, lic_id)
            # Cuánto rebaja este organismo en lo que es esta licitación, y el mercado.
            d["bajas"] = bajas.para_licitacion(self.con, d.get("organo"), d["categorias"])
            # Si llegó ya adjudicada y sin plazo, el panel lo explica (ver
            # `consultas.anotar_llego_cerrada`): la misma regla que la tarjeta.
            consultas.anotar_llego_cerrada(self.con, [d])
            # Si la ganó un partner, la ficha y cada lote lo dicen, como la tarjeta.
            consultas.anotar_partners(self.con, [d, *d["lotes_detalle"]])
            # Con quién ir: los partners que ya trabajan con este organismo y sus contratos.
            # Sin contar este expediente, que si lo ganó uno ya lo dice la línea de arriba.
            d["partners_organo"] = consultas.partners_del_organo(
                self.con, d.get("organo"), d.get("nif_organo"),
                excluir=d.get("clave_grupo") or str(lic_id))
            d["hay_partners"] = bool(consultas.claves_partner(self.con))
            # De una consulta o un anuncio previo, qué pliego ha salido; de un pliego, de
            # cuál viene. Ver `enlaces.py`.
            if enlaces.busca_pliego(self.con, d):
                d["licitaciones_de_la_consulta"] = enlaces.de_consulta(self.con, lic_id)
            else:
                d["consultas_previas"] = enlaces.de_licitacion(self.con, lic_id)
            self._json(d)

        elif partes.path == "/api/export.csv":
            # Los mismos filtros que la lista: antes se quedaba con seis y el CSV traía
            # más filas de las que se veían (sin comunidad, importe mínimo ni «cierran en»).
            try:
                columnas, filas = consultas.csv_legible(
                    *consultas.para_csv(self.con, **_filtros_bandeja(params)))
            except sqlite3.OperationalError as exc:
                if _es_bloqueo(exc):
                    raise
                return self._error(f"Ungültige Suche: {exc}")
            except ValueError as exc:
                return self._error(str(exc))
            self._csv(columnas, filas, "ausschreibungen.csv")

        elif partes.path == "/api/bandeja.xlsx":
            try:
                cuerpo = consultas.bandeja_excel(self.con, **_filtros_bandeja(params))
            except sqlite3.OperationalError as exc:
                if _es_bloqueo(exc):
                    raise
                return self._error(f"Ungültige Suche: {exc}")
            except ValueError as exc:
                return self._error(str(exc))
            self._descarga(
                cuerpo, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                f"posteingang-{date.today().isoformat()}.xlsx")

        elif partes.path == "/api/siguiendo.xlsx":
            cuerpo = consultas.siguiendo_excel(self.con)
            self._descarga(
                cuerpo, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                f"beobachtet-{date.today().isoformat()}.xlsx")

        elif partes.path == "/api/organismos.xlsx":
            try:
                ambito = consultas.Ambito.de(params.get("perfil"), params.get("categoria"),
                                             params.get("land"))
            except ValueError as exc:
                return self._error(str(exc))
            cuerpo = consultas.organismos_excel(self.con, ambito=ambito, q=params.get("q") or None)
            self._descarga(
                cuerpo, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                f"vergabestellen-{date.today().isoformat()}.xlsx")

        elif partes.path == "/api/adjudicatarios.xlsx":
            try:
                ambito = consultas.Ambito.de(params.get("perfil"), params.get("categoria"),
                                             params.get("land"))
            except ValueError as exc:
                return self._error(str(exc))
            cuerpo = consultas.adjudicatarios_excel(self.con, ambito=ambito, q=params.get("q") or None)
            self._descarga(
                cuerpo, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                f"auftragnehmer-{date.today().isoformat()}.xlsx")

        elif partes.path == "/api/vencimientos.xlsx":
            try:
                meses = max(1, min(int(params.get("meses", 6)), 60))
            except ValueError:
                return self._error("Ungültige Anzahl von Monaten.")
            try:
                cuerpo = consultas.prospeccion_excel(
                    self.con, meses=meses, perfil=params.get("perfil") or None,
                    land=params.get("land") or None,
                    ver_descartados=params.get("descartados") == "1",
                    q=params.get("q") or None, solo_partners=params.get("partners") == "1",
                    orden=params.get("orden") or "fecha")
            except ValueError as exc:
                return self._error(str(exc))
            self._descarga(
                cuerpo, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                f"vertragsenden-{meses}-monate-{date.today().isoformat()}.xlsx")

        else:
            self._estatico(partes.path)

    def _post(self) -> None:
        partes = urlparse(self.path)
        try:
            longitud = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._error("Ungültige Content-Length.")
        if longitud < 0:
            return self._error("Ungültige Content-Length.")
        if longitud > MAXIMO_CUERPO:
            # Sin leerlo: lo que se quiere evitar es precisamente cargarlo en memoria. Y se
            # cierra la conexión, porque lo que no se ha leído sigue en el socket.
            self.close_connection = True
            return self._error(
                f"Die Anfrage ist zu groß ({longitud:,} Bytes; erlaubt sind höchstens "
                f"{MAXIMO_CUERPO:,}).".replace(",", "."), 413)
        try:
            cuerpo = json.loads(self.rfile.read(longitud) or b"{}")
        except (ValueError, json.JSONDecodeError):
            return self._error("Ungültiges JSON.")
        if not isinstance(cuerpo, dict):
            return self._error("Ungültiges JSON.")

        if partes.path == "/api/actualizacion":
            # Se ejecuta la CLI en un proceso aparte, no `aplicar()` aquí dentro: quien
            # sustituye el código no puede ser el proceso que está ejecutando ese código.
            # Es el mismo razonamiento que hace que la búsqueda se lance por CLI. Y no se
            # espera a que termine: la pantalla de arranque va preguntando por
            # /api/actualizacion/estado para poder contar cómo va.
            from . import actualizacion

            self._json(actualizacion.lanzar())
            return

        if partes.path == "/api/resumen/apertura":
            # Se entra en la aplicación: lo de hasta ahora pasa a ser «la última vez».
            return self._json({"ok": True, "previa": db.rotar_apertura(self.con)})

        if partes.path == "/api/novedades/vistas":
            from . import novedades

            novedades.marcar_vista(self.con)
            return self._json({"ok": True})

        if partes.path == "/api/reiniciar":
            # Tras instalar una versión nueva en la copia de trabajo, este proceso sigue
            # teniendo la vieja en memoria. Se contesta primero y se reinicia después,
            # desde otro hilo, para que la respuesta llegue a salir.
            from . import actualizacion

            self._json({"ok": True})
            threading.Thread(target=actualizacion.reiniciar_servidor, daemon=True).start()
            return

        if partes.path == "/api/revision":
            try:
                lic_id = int(cuerpo["licitacion_id"])
            except (KeyError, ValueError, TypeError):
                return self._error("licitacion_id fehlt.")
            estado = cuerpo.get("estado")
            if estado is not None and estado not in ESTADOS_REVISION:
                return self._error(
                    f"Ungültiger Status: {estado}. Erlaubt: {', '.join(ESTADOS_REVISION)}"
                )
            try:
                ids = db.fijar_revision(
                    self.con, lic_id,
                    estado=estado,
                    asignado_a=cuerpo.get("asignado_a"),
                    notas=cuerpo.get("notas"),
                    motivo_descarte=cuerpo.get("motivo_descarte"),
                )
            except ValueError as exc:
                return self._error(str(exc))
            if estado in avisos_adjudicacion.ESTADOS_SEGUIDOS:
                # Si ya estaba adjudicada, lo estás viendo ahora: no se avisa luego. Y su
                # plazo y documentos de ahora son la referencia de los avisos de cambios.
                avisos_adjudicacion.reconocer(self.con, lic_id)
                avisos_cambios.reconocer(self.con, lic_id)
            self.con.commit()
            # Los anuncios del expediente que han cambiado: la bandeja los actualiza en
            # su sitio en lugar de recargarse entera.
            self._json({"ok": True, "ids": list(ids or [lic_id])})

        elif partes.path == "/api/avisos-al-abrir/vistos":
            # «OK» en el diálogo: lo enseñado deja de avisarse.
            listas = {k: cuerpo.get(k) for k in ("adjudicaciones", "relicitaciones", "cambios",
                                                 "llamadas")}
            for k, v in listas.items():
                if v is not None and not (isinstance(v, list)
                                          and all(isinstance(c, str) for c in v)):
                    return self._error(f"{k} muss eine Liste von Texten sein.")
            n = 0
            if listas["adjudicaciones"]:
                n += avisos_adjudicacion.marcar_vistas(self.con, listas["adjudicaciones"])
            if listas["relicitaciones"]:
                n += relicitacion.marcar_vistas(self.con, listas["relicitaciones"])
            if listas["cambios"]:
                n += avisos_cambios.marcar_vistos(self.con, listas["cambios"])
            if listas["llamadas"]:
                n += avisos_llamadas.marcar_vistas(self.con, listas["llamadas"])
            self.con.commit()
            self._json({"ok": True, "vistos": n})

        elif partes.path == "/api/enlace":
            # «Es esta» / «no es esta» sobre la licitación que ha salido de una consulta
            # previa. `decision: null` deshace.
            try:
                consulta_id = int(cuerpo["consulta_id"])
                licitacion_id = int(cuerpo["licitacion_id"])
            except (KeyError, ValueError, TypeError):
                return self._error("consulta_id und licitacion_id fehlen.")
            try:
                enlaces.decidir(self.con, consulta_id, licitacion_id, cuerpo.get("decision"))
            except ValueError as exc:
                return self._error(str(exc))
            self._json({"ok": True})

        elif partes.path == "/api/prospeccion":
            # En qué punto está la prospección de un contrato que vence (Vencimientos).
            for campo in ("nota", "llamar_el"):
                if not isinstance(cuerpo.get(campo), (str, type(None))):
                    return self._error(f"{campo} muss ein Text sein.")
            try:
                fila = consultas.fijar_prospeccion(
                    self.con, str(cuerpo.get("clave") or ""),
                    estado=cuerpo.get("estado"), nota=cuerpo.get("nota"),
                    llamar_el=cuerpo.get("llamar_el"))
            except ValueError as exc:
                return self._error(str(exc))
            self._json({"ok": True, **fila})

        elif partes.path == "/api/revision/lote":
            # «Limpiar sin revisar…»: pasa a «vista» un criterio entero de una vez. Devuelve
            # los ids, que son lo que la pantalla manda de vuelta si se pulsa «Deshacer».
            try:
                hecho = consultas.limpiar_sin_revisar(self.con, cuerpo.get("criterio") or "")
            except ValueError as exc:
                return self._error(str(exc))
            self._json({"ok": True, **hecho})

        elif partes.path == "/api/revision/lote/deshacer":
            ids = cuerpo.get("ids")
            if not isinstance(ids, list):
                return self._error("ids muss eine Liste von Zahlen sein.")
            try:
                ids = [int(i) for i in ids]
            except (TypeError, ValueError):
                return self._error("ids muss eine Liste von Zahlen sein.")
            self._json({"ok": True, "deshechas": db.desmarcar_vistas(self.con, ids)})

        elif partes.path == "/api/sugerencias-terminos":
            from .sugerencias import descartar

            nombre, terminos = cuerpo.get("perfil"), cuerpo.get("terminos")
            if (not isinstance(nombre, str) or not isinstance(terminos, list)
                    or not terminos or not all(isinstance(t, str) for t in terminos)):
                return self._error("Suchprofil oder Begriffe fehlen.")
            descartar(self.con, nombre, terminos)
            self._json({"ok": True})

        elif partes.path == "/api/perfiles-equipo":
            # La lista nueva del equipo, cuando no se aplicó sola: verla, usarla o
            # quedarse con la tuya (ver `perfiles_equipo`).
            from .matching import cargar_perfiles, previsualizar, reevaluar, validar_perfiles
            from .perfiles_equipo import Sincronizador

            sinc = Sincronizador()
            accion = cuerpo.get("accion")
            del_equipo = sinc.perfiles_del_equipo()
            if del_equipo is None:
                return self._error("Es gibt keine Team-Suchprofile, die übernommen werden könnten.")
            if accion == "previsualizar":
                return self._json(previsualizar(self.con, validar_perfiles(del_equipo)))
            if accion == "descartar":
                sinc.descartar()
                return self._json({"ok": True})
            if accion != "aplicar":
                return self._error("accion muss previsualizar, aplicar oder descartar sein.")
            try:
                sinc.aplicar()
            except OSError as exc:
                return self._error(f"suchprofile.json konnte nicht geschrieben werden: {exc}", 500)
            if busqueda.en_marcha() is not None:
                # Ver el comentario de `/api/perfiles`.
                return self._json({"ok": True, "pendiente": True})
            stats = reevaluar(self.con, cargar_perfiles())
            self._json({"ok": True, "coincidencias": stats["matches"],
                        "por_perfil": stats["por_perfil"]})

        elif partes.path == "/api/perfiles":
            from .matching import guardar_perfiles, previsualizar, reevaluar, validar_perfiles

            perfiles_json = cuerpo.get("perfiles")
            solo_previsualizar = bool(cuerpo.get("previsualizar"))
            try:
                validados = validar_perfiles(perfiles_json)
            except (ValueError, TypeError) as exc:
                return self._error(str(exc))

            if solo_previsualizar:
                # Nada se escribe: solo se dice qué cambiaría.
                return self._json(previsualizar(self.con, validados))

            try:
                guardar_perfiles(perfiles_json)
            except OSError as exc:
                return self._error(f"suchprofile.json konnte nicht geschrieben werden: {exc}", 500)

            if busqueda.en_marcha() is not None:
                # Con una búsqueda en marcha no se reevalúa aquí. Si se hacía, la búsqueda
                # —que había cargado los términos al empezar— reevaluaba al terminar con los
                # VIEJOS y deshacía el cambio en la bandeja; y la pasada completa de aquí
                # retenía la escritura ~40 s, más de lo que la búsqueda espera, así que esa
                # fuente acababa en error. La búsqueda relee el fichero antes de evaluar
                # (`radar._evaluar_perfiles`), así que los nuevos se aplican al terminar.
                return self._json({"ok": True, "pendiente": True})

            stats = reevaluar(self.con, validados)
            self._json({
                "ok": True,
                "coincidencias": stats["matches"],
                "por_perfil": stats["por_perfil"],
            })

        elif partes.path == "/api/buscar":
            etapas = cuerpo.get("etapas")
            if etapas is not None:
                if not isinstance(etapas, list):
                    return self._error("etapas muss eine Liste von Zahlen sein.")
                try:
                    etapas = [int(e) for e in etapas]
                except (TypeError, ValueError):
                    return self._error("etapas muss eine Liste von Zahlen sein.")
                if not all(1 <= e <= len(pipeline.ETAPAS_PRIMERA_CARGA) for e in etapas):
                    return self._error(
                        f"etapas liegt außerhalb des Bereichs (1–{len(pipeline.ETAPAS_PRIMERA_CARGA)})."
                    )
            try:
                datos = busqueda.lanzar(
                    reiniciar_cursor=bool(cuerpo.get("reiniciar_cursor")),
                    dias=cuerpo.get("dias"),
                    primera_carga=bool(cuerpo.get("primera_carga")),
                    etapas=etapas,
                    # La base de ESTE servidor. Sin esto, un `serve --bd otra.db` buscaba
                    # en la base por defecto y la pantalla enseñaba otra.
                    bd=None if self.ruta_bd == db.BD_POR_DEFECTO else self.ruta_bd,
                )
            except RuntimeError as exc:
                # 409: no es un error del usuario, es que ya se está haciendo.
                return self._error(str(exc), 409)
            except OSError as exc:
                return self._error(f"Der Abruf konnte nicht gestartet werden: {exc}", 500)
            self._json({"ok": True, **datos})

        elif partes.path == "/api/favoritos":
            if not isinstance(cuerpo.get("favorito"), bool):
                return self._error("favorito muss true oder false sein.")
            try:
                self._json(consultas.fijar_favorito(
                    self.con, str(cuerpo.get("tipo") or ""), str(cuerpo.get("nombre") or ""),
                    cuerpo["favorito"]))
            except ValueError as exc:
                self._error(str(exc))

        elif partes.path == "/api/partners":
            if not isinstance(cuerpo.get("partner"), bool):
                return self._error("partner muss true oder false sein.")
            try:
                self._json({"items": consultas.fijar_partner(
                    self.con, str(cuerpo.get("nombre") or ""), cuerpo["partner"])})
            except ValueError as exc:
                self._error(str(exc))

        elif partes.path == "/api/preferencias":
            try:
                self._json(automatica.fijar_preferencias(self.con, cuerpo))
            except ValueError as exc:
                self._error(str(exc))

        elif partes.path == "/api/avisos/entregados":
            # Después de enseñar el aviso (o de decidir que no había nada que enseñar),
            # para no volver a avisar de las mismas búsquedas.
            try:
                hasta = int(cuerpo["hasta"])
            except (KeyError, TypeError, ValueError):
                return self._error("hasta fehlt.")
            self._json({"ok": True, "marca": automatica.marcar_entregados(self.con, hasta)})

        elif partes.path == "/api/cancelar-busqueda":
            self._json({"ok": busqueda.cancelar()})

        elif partes.path == "/api/visita":
            # Marca "he visto lo de hasta ahora": lo que llegue después cuenta como
            # novedad. Se llama al pulsar el contador, no al abrir la página, para
            # que abrir la bandeja sin mirar nada no borre las novedades.
            ultimo = self.con.execute(
                "SELECT COALESCE(MAX(id), 0) FROM licitaciones"
            ).fetchone()[0]
            db.escribir_preferencia(self.con, "ultima_visita_id", str(ultimo))
            db.escribir_preferencia(self.con, "ultima_visita", db.ahora())
            self.con.commit()
            self._json({"ok": True, "marca": ultimo})
        else:
            self._error("Pfad nicht gefunden.", 404)


def arrancar(puerto: int = 8812, ruta_bd: Path | None = None) -> ThreadingHTTPServer:
    Manejador.ruta_bd = ruta_bd or db.BD_POR_DEFECTO
    # Se prepara la base aquí, una vez, antes de atender a nadie: esquema y migraciones.
    # Las peticiones solo abren (`Manejador.con`).
    con = db.conectar(Manejador.ruta_bd)
    try:
        # Desde aquí se avisa de lo que llegue, no del histórico (ver `automatica`).
        automatica.preparar_marca(con)
        # Y de las adjudicaciones de lo que sigues, igual: las que ya había no se avisan.
        avisos_adjudicacion.preparar(con)
        # Y de los cambios: la foto de lo seguido que todavía no tiene ninguna.
        avisos_cambios.preparar(con)
        # Si se viene de instalar una versión, ya ha demostrado que arranca: fuera el
        # respaldo. Solo con la base de esta instalación —la de las pruebas, o una abierta
        # con `--bd`, no son dueñas de lo que haya apartado el actualizador— y sin que un
        # fallo aquí impida abrir la aplicación: se reintenta en el siguiente arranque.
        if Path(Manejador.ruta_bd).resolve() == Path(db.BD_POR_DEFECTO).resolve():
            from . import actualizacion
            try:
                actualizacion.limpiar_respaldo(con)
            except (OSError, sqlite3.Error) as exc:
                log.warning("Die Sicherung des Updates ließ sich nicht aufräumen: %s", exc)
    finally:
        con.close()
    servidor = ThreadingHTTPServer(("127.0.0.1", puerto), Manejador)
    return servidor
