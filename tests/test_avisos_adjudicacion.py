"""«Se ha adjudicado algo que sigues»: el aviso al abrir la app.

Lo que se protege:

- Avisa de lo que sigues o has presentado cuando llega el adjudicatario, venga en otro
  anuncio del expediente o en el mismo, actualizado (sin id nuevo).
- No avisa de lo que no sigues, ni de lo que ya estaba adjudicado al instalar la versión,
  ni de lo que seguiste ya adjudicado (lo estabas viendo).
- «OK» lo quita y no vuelve; vuelve si cambia el adjudicatario.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from radar import avisos_adjudicacion as avisos
from radar import db, server
from radar.model import ESTADO_ADJUDICADA, ESTADO_PUBLICADA, Licitacion


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.bd = Path(self.dir.name) / "t.db"
        self.con = db.conectar(self.bd)
        self.addCleanup(self.con.close)

    def alta(self, ide, *, grupo, revision=None, **extra) -> int:
        db.guardar(self.con, Licitacion(
            fuente="prueba", id_externo=ide, objeto=f"Concienciación {ide}",
            organo="Ayuntamiento de Prueba", fecha_publicacion="2026-09-01T12:00:00",
            estado=extra.pop("estado", ESTADO_PUBLICADA), clave_grupo=grupo, **extra))
        lic_id = self.con.execute(
            "SELECT id FROM licitaciones WHERE id_externo = ?", (ide,)).fetchone()[0]
        if revision:
            db.fijar_revision(self.con, lic_id, estado=revision)
        self.con.commit()
        return lic_id

    def adjudicar(self, ide, empresa, importe=None):
        """La adjudicación que llega actualizando el mismo anuncio, sin id nuevo."""
        self.con.execute(
            """UPDATE licitaciones SET adjudicatario = ?, importe_adjudicacion = ?,
                      fecha_adjudicacion = '2026-11-20', estado = 'zuschlag'
                WHERE id_externo = ?""", (empresa, importe, ide))
        self.con.commit()

    def claves(self):
        return [a["clave"] for a in avisos.pendientes(self.con)]


class TestQueSeAvisa(Base):
    def test_avisa_cuando_se_adjudica_lo_que_sigues(self):
        self.alta("a", grupo="g-a", revision="siguiendo")
        avisos.preparar(self.con)
        self.assertEqual(self.claves(), [])
        self.adjudicar("a", "Ciber GmbH", 48000.0)
        [aviso] = avisos.pendientes(self.con)
        self.assertEqual(aviso["adjudicatario"], "Ciber GmbH")
        self.assertEqual(aviso["importe_adjudicacion"], 48000.0)
        self.assertEqual(aviso["objeto"], "Concienciación a")

    def test_avisa_si_llega_en_otro_anuncio_del_expediente(self):
        self.alta("pliego", grupo="g", revision="presentada")
        avisos.preparar(self.con)
        self.alta("formalizacion", grupo="g", estado=ESTADO_ADJUDICADA,
                  adjudicatario="Otra AG", importe_adjudicacion=10.0)
        self.assertEqual(self.claves(), ["g"])

    def test_no_avisa_de_lo_que_no_sigues(self):
        self.alta("vista", grupo="g-v", revision="vista")
        self.alta("descartada", grupo="g-d", revision="descartado")
        self.alta("nada", grupo="g-n")
        avisos.preparar(self.con)
        for ide in ("vista", "descartada", "nada"):
            self.adjudicar(ide, "X")
        self.assertEqual(self.claves(), [])

    def test_lo_ya_adjudicado_al_instalar_no_se_avisa(self):
        self.alta("vieja", grupo="g", revision="siguiendo")
        self.adjudicar("vieja", "Antigua GmbH")
        self.assertEqual(avisos.preparar(self.con), 1)
        self.assertEqual(self.claves(), [])
        self.assertEqual(avisos.preparar(self.con), 0, "solo la primera vez")

    def test_sin_grupo_la_clave_es_el_id(self):
        lic_id = self.alta("suelta", grupo=None)
        self.con.execute("UPDATE licitaciones SET clave_grupo = NULL WHERE id = ?", (lic_id,))
        db.fijar_revision(self.con, lic_id, estado="siguiendo")
        avisos.preparar(self.con)
        self.adjudicar("suelta", "Suelta GmbH")
        self.assertEqual(self.claves(), [str(lic_id)])


class TestOK(Base):
    def setUp(self):
        super().setUp()
        self.alta("a", grupo="g-a", revision="siguiendo")
        self.alta("b", grupo="g-b", revision="siguiendo")
        avisos.preparar(self.con)
        self.adjudicar("a", "Ciber GmbH")
        self.adjudicar("b", "Phish AG")

    def test_ok_lo_quita_y_no_vuelve(self):
        self.assertEqual(avisos.marcar_vistas(self.con, ["g-a"]), 1)
        self.assertEqual(self.claves(), ["g-b"], "solo lo enseñado")
        avisos.marcar_vistas(self.con)
        self.assertEqual(self.claves(), [])

    def test_vuelve_si_cambia_el_adjudicatario(self):
        avisos.marcar_vistas(self.con)
        self.adjudicar("a", "Corrección GmbH")
        self.assertEqual(self.claves(), ["g-a"])


class TestPorLaAPI(Base):
    """El camino de la pantalla: seguir algo ya adjudicado no avisa; «OK» por POST."""

    def setUp(self):
        super().setUp()
        avisos.preparar(self.con)
        self.srv = server.arrancar(puerto=0, ruta_bd=self.bd)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def pedir(self, ruta, cuerpo=None):
        datos = None if cuerpo is None else json.dumps(cuerpo).encode()
        peticion = urllib.request.Request(self.url + ruta, data=datos,
                                          headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(peticion) as r:
            return json.loads(r.read())

    def test_seguir_algo_ya_adjudicado_no_avisa(self):
        lic_id = self.alta("ya", grupo="g-ya", estado=ESTADO_ADJUDICADA, adjudicatario="Ya GmbH")
        self.pedir("/api/revision", {"licitacion_id": lic_id, "estado": "siguiendo"})
        self.assertEqual(self.pedir("/api/avisos-al-abrir")["adjudicaciones"], [])

    def test_ok_por_la_api(self):
        self.alta("a", grupo="g-a", revision="siguiendo")
        self.adjudicar("a", "Ciber GmbH", 1000.0)
        [aviso] = self.pedir("/api/avisos-al-abrir")["adjudicaciones"]
        self.assertEqual(aviso["clave"], "g-a")
        self.assertEqual(self.pedir("/api/avisos-al-abrir/vistos",
                                    {"adjudicaciones": ["g-a"]})["vistos"], 1)
        self.assertEqual(self.pedir("/api/avisos-al-abrir")["adjudicaciones"], [])


if __name__ == "__main__":
    unittest.main()
