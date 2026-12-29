"""Guardas del servidor local y respuestas que la pantalla necesita para no mentir.

- Cualquier web abierta en el navegador podía mandar un POST al puerto local (reescribir
  los términos, lanzar la actualización): ahora se exige nuestro `Host` y, si viene,
  nuestro `Origin`.
- `/../web.anterior/app.js` se servía: el filtro de estáticos comparaba texto.
- Con la base ocupada por una búsqueda, el hilo moría sin responder y la pantalla daba el
  cambio por guardado.
- Guardar términos durante una búsqueda acababa deshecho por la propia búsqueda.
- Al abrir la pantalla llegan veinte peticiones de golpe, y las que no cabían en la cola se
  cortaban: sin uno de sus scripts, la aplicación se quedaba a medio cargar.
"""

import http.client
import json
import re
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from radar import busqueda, consultas, db, matching, server
from radar.model import ESTADO_PUBLICADA, Licitacion


class TestServidor(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        ruta = Path(self.dir.name) / "t.db"
        con = db.conectar(ruta)
        for i in (1, 2):
            db.guardar(con, Licitacion(
                fuente="prueba", id_externo=str(i), objeto=f"Concienciación ACME GmbH {i}",
                organo="Ayuntamiento X", estado=ESTADO_PUBLICADA, expediente="EXP-2024/001",
                fecha_publicacion="2026-12-01"))
        con.commit()
        con.close()
        self.servidor = server.arrancar(0, ruta)
        self.puerto = self.servidor.server_address[1]
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)

    def pedir(self, metodo, ruta, cuerpo=None, cabeceras=None):
        c = http.client.HTTPConnection("127.0.0.1", self.puerto, timeout=10)
        self.addCleanup(c.close)
        datos = None if cuerpo is None else json.dumps(cuerpo).encode()
        # `skip_host` para poder mandar un Host ajeno; si no se da, el nuestro.
        c.putrequest(metodo, ruta, skip_host=True, skip_accept_encoding=True)
        todas = {"Host": f"127.0.0.1:{self.puerto}", **(cabeceras or {})}
        if datos is not None:
            todas["Content-Length"] = str(len(datos))
        for k, v in todas.items():
            c.putheader(k, v)
        c.endheaders(datos)
        r = c.getresponse()
        cuerpo = r.read()
        try:
            return r.status, json.loads(cuerpo)
        except ValueError:
            return r.status, None

    def test_un_host_ajeno_no_entra(self):
        """DNS rebinding: el dominio ajeno llega con su nombre en `Host`."""
        codigo, _ = self.pedir("GET", "/api/resumen", cabeceras={"Host": "malo.example:80"})
        self.assertEqual(codigo, 403)

    def test_un_post_desde_otra_web_no_entra(self):
        codigo, _ = self.pedir("POST", "/api/revision", {"licitacion_id": 1, "estado": "siguiendo"},
                               {"Origin": "https://malo.example", "Content-Type": "text/plain"})
        self.assertEqual(codigo, 403)

    def test_desde_la_propia_pagina_si(self):
        codigo, d = self.pedir("POST", "/api/revision", {"licitacion_id": 1, "estado": "siguiendo"},
                               {"Origin": f"http://localhost:{self.puerto}",
                                "Content-Type": "application/json"})
        self.assertEqual(codigo, 200)

    def test_el_lanzador_de_macos_sin_cabeceras_si(self):
        """El lanzador ya instalado manda su POST sin `Origin` ni `Content-Type`."""
        codigo, _ = self.pedir("POST", "/api/revision", {"licitacion_id": 1, "notas": "x"})
        self.assertEqual(codigo, 200)

    def test_no_sirve_carpetas_hermanas_de_web(self):
        codigo, _ = self.pedir("GET", "/../web.anterior/app.js")
        self.assertEqual(codigo, 404)

    def test_sirve_cada_script_de_la_interfaz_como_javascript(self):
        """Los scripts viven en `web/js/`: una subcarpeta, con su tipo y sin caché."""
        html = (server.WEB / "index.html").read_text(encoding="utf-8")
        rutas = re.findall(r'<script src="(/js/[\w-]+\.js)"></script>', html)
        self.assertTrue(rutas)
        for ruta in rutas:
            with self.subTest(ruta):
                c = http.client.HTTPConnection("127.0.0.1", self.puerto, timeout=10)
                self.addCleanup(c.close)
                c.request("GET", ruta)
                r = c.getresponse()
                r.read()
                self.assertEqual(r.status, 200)
                self.assertTrue(r.getheader("Content-Type").startswith("application/javascript"))
                self.assertEqual(r.getheader("Cache-Control"), "no-store")

    def test_la_revision_devuelve_los_anuncios_tocados(self):
        """Los dos anuncios son del mismo expediente: la bandeja actualiza los dos."""
        codigo, d = self.pedir("POST", "/api/revision", {"licitacion_id": 1, "estado": "descartado",
                                                         "motivo_descarte": "otro"})
        self.assertEqual(codigo, 200)
        self.assertEqual(sorted(d["ids"]), [1, 2])

    def test_base_ocupada_responde_503(self):
        with mock.patch.object(db, "fijar_revision",
                               side_effect=sqlite3.OperationalError("database is locked")):
            codigo, d = self.pedir("POST", "/api/revision",
                                   {"licitacion_id": 1, "estado": "siguiendo"})
        self.assertEqual(codigo, 503)
        self.assertIn("mit einem Abruf beschäftigt", d["error"])

    def test_base_ocupada_en_la_bandeja_no_culpa_a_la_busqueda(self):
        """Antes salía 400 «Ungültige Suche: database is locked»."""
        with mock.patch.object(consultas, "bandeja",
                               side_effect=sqlite3.OperationalError("database is locked")):
            codigo, d = self.pedir("GET", "/api/bandeja?q=ciber")
        self.assertEqual(codigo, 503)
        self.assertIn("mit einem Abruf beschäftigt", d["error"])

    def test_la_sintaxis_fts_invalida_sigue_siendo_400(self):
        with mock.patch.object(consultas, "bandeja",
                               side_effect=sqlite3.OperationalError('fts5: syntax error near "("')):
            codigo, d = self.pedir("GET", "/api/bandeja?q=(")
        self.assertEqual(codigo, 400)
        self.assertIn("Ungültige Suche", d["error"])

    def test_un_cuerpo_demasiado_grande_se_rechaza_sin_leerlo(self):
        codigo, d = self.pedir("POST", "/api/revision",
                               cabeceras={"Content-Length": str(server.MAXIMO_CUERPO + 1)})
        self.assertEqual(codigo, 413)
        self.assertIn("zu groß", d["error"])

    def test_un_content_length_negativo_se_rechaza(self):
        codigo, d = self.pedir("POST", "/api/revision", cabeceras={"Content-Length": "-1"})
        self.assertEqual(codigo, 400)

    def test_los_terminos_caben_de_sobra_en_el_tope(self):
        perfiles = [{"nombre": f"P{i}", "terminos_fuertes": [f"término {j}" for j in range(200)]}
                    for i in range(10)]
        self.assertLess(len(json.dumps({"perfiles": perfiles}).encode()) * 10,
                        server.MAXIMO_CUERPO)
        with mock.patch.object(busqueda, "en_marcha", return_value={"pid": 1}), \
                mock.patch.object(matching, "validar_perfiles", return_value=[]), \
                mock.patch.object(matching, "guardar_perfiles"):
            codigo, _ = self.pedir("POST", "/api/perfiles", {"perfiles": perfiles})
        self.assertEqual(codigo, 200)

    def test_solo_limpia_el_respaldo_con_la_base_de_la_instalacion(self):
        """Las pruebas —y quien abre otra base con `--bd`— no pueden borrar lo que el
        actualizador apartó en la instalación de verdad."""
        from radar import actualizacion
        otra = Path(self.dir.name) / "otra.db"
        with mock.patch.object(actualizacion, "limpiar_respaldo") as limpiar:
            server.arrancar(0, otra).server_close()
            limpiar.assert_not_called()
            with mock.patch.object(db, "BD_POR_DEFECTO", otra):
                server.arrancar(0, otra).server_close()
            limpiar.assert_called_once()

    def test_busqueda_con_puntos_y_guiones(self):
        for q in ("S.L.", "EXP-2024/001", "ciber-seguridad", "Ayto.%20de%20X"):
            with self.subTest(q=q):
                codigo, d = self.pedir("GET", f"/api/bandeja?q={q}&estado=")
                self.assertEqual(codigo, 200, d)

    def test_terminos_durante_una_busqueda_se_aplican_al_terminar(self):
        perfiles = [{"nombre": "P", "terminos_fuertes": ["phishing"]}]
        with mock.patch.object(busqueda, "en_marcha", return_value={"pid": 1}), \
                mock.patch.object(matching, "validar_perfiles", return_value=[]), \
                mock.patch.object(matching, "guardar_perfiles") as guardar, \
                mock.patch.object(matching, "reevaluar") as reevaluar:
            codigo, d = self.pedir("POST", "/api/perfiles", {"perfiles": perfiles})
        self.assertEqual(codigo, 200)
        self.assertTrue(d["pendiente"])
        guardar.assert_called_once()
        reevaluar.assert_not_called()


    def test_sugerencias_de_terminos(self):
        perfiles = [matching.Perfil("P", terminos_fuertes=["phishing"])]
        with mock.patch.object(matching, "cargar_perfiles", return_value=perfiles):
            self.assertEqual(self.pedir("GET", "/api/sugerencias-terminos"),
                             (200, {"perfiles": []}))
        ruta = "/api/sugerencias-terminos"
        self.assertEqual(self.pedir("POST", ruta, {"perfil": "P", "terminos": ["x"]})[0], 200)
        for malo in ({}, {"perfil": "P"}, {"perfil": "P", "terminos": "x"},
                     {"perfil": "P", "terminos": [1]}):
            self.assertEqual(self.pedir("POST", ruta, malo)[0], 400)


class TestCola(unittest.TestCase):
    def test_las_peticiones_que_llegan_de_golpe_esperan_su_turno(self):
        """Se conectan todas ANTES de que el servidor atienda a nadie, que es el peor caso y
        no depende de lo rápida que sea la máquina."""
        with tempfile.TemporaryDirectory() as d:
            servidor = server.arrancar(0, Path(d) / "t.db")
            self.addCleanup(servidor.server_close)
            puerto = servidor.server_address[1]
            clientes = []
            for _ in range(40):
                c = http.client.HTTPConnection("127.0.0.1", puerto, timeout=5)
                self.addCleanup(c.close)
                c.request("GET", "/js/comun.js")
                clientes.append(c)
            threading.Thread(target=servidor.serve_forever, daemon=True).start()
            self.addCleanup(servidor.shutdown)
            for c in clientes:
                self.assertEqual(c.getresponse().status, 200)


class TestConsultaFts(unittest.TestCase):
    def test_lo_que_fallaba(self):
        casos = {
            "S.L.": '"S L"*',
            "EXP-2024/001": '"EXP 2024 001"*',
            "ciber-seguridad": '"ciber seguridad"*',
            "Ayto. de Madrid": '"Ayto"* "de"* "Madrid"*',
            '"abc': '"abc"*',
            ":::": None,
            "": None,
        }
        for texto, esperado in casos.items():
            with self.subTest(texto=texto):
                self.assertEqual(consultas.consulta_fts(texto), esperado)


if __name__ == "__main__":
    unittest.main()
