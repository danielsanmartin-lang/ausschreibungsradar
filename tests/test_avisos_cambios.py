"""Avisos de cambios en lo que sigues: plazo, documentos, rectificaciones y anulación.

PLACSP reescribe la misma ficha con el plazo nuevo y los pliegos corregidos, y antes no
quedaba rastro: una ampliación de plazo pasaba sin que nadie la viera.
"""

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from radar import avisos_cambios, db
from radar.model import ESTADO_ANULADA, ESTADO_PUBLICADA, Licitacion


class Hoy(date):
    """El 1 de diciembre de 2026. Las fechas de estas pruebas son fijas, y con el reloj de
    verdad dejaron de pasar el día que uno de sus plazos quedó a menos de tres días."""

    @classmethod
    def today(cls):
        return date(2026, 12, 1)


class TestAvisosCambios(unittest.TestCase):
    def setUp(self):
        parche = mock.patch.object(avisos_cambios, "date", Hoy)
        parche.start()
        self.addCleanup(parche.stop)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)

    def ficha(self, ide="1", **kw):
        base = dict(fuente="oeffentlichevergabe", id_externo=ide, objeto="Concienciación",
                    organo="Ayto", estado=ESTADO_PUBLICADA, clave_grupo="g",
                    fecha_publicacion="2026-11-01",
                    fecha_actualizacion="2026-11-01T10:00:00+01:00",
                    fecha_limite_presentacion="2026-12-15T14:00:00+01:00",
                    urls_pliegos=["https://ejemplo/pcap.pdf"])
        base.update(kw)
        db.guardar(self.con, Licitacion(**base))
        return self.con.execute("SELECT id FROM licitaciones WHERE id_externo = ?",
                                (ide,)).fetchone()[0]

    def seguir(self, lic_id):
        db.fijar_revision(self.con, lic_id, estado="siguiendo")
        avisos_cambios.reconocer(self.con, lic_id)

    def test_al_seguir_no_avisa_de_lo_que_ya_habia(self):
        self.seguir(self.ficha())
        self.assertEqual(avisos_cambios.pendientes(self.con), [])

    def test_plazo_ampliado_y_documento_nuevo(self):
        self.seguir(self.ficha())
        self.ficha(fecha_actualizacion="2026-12-02T10:00:00+01:00",
                   fecha_limite_presentacion="2026-12-22T14:00:00+01:00",
                   urls_pliegos=["https://ejemplo/pcap.pdf", "https://ejemplo/rectif.pdf"])
        [c] = avisos_cambios.pendientes(self.con)
        tipos = [h["tipo"] for h in c["cambios"]]
        self.assertEqual(tipos, ["plazo_ampliado", "documentos"])
        self.assertEqual(c["cambios"][0]["antes"][:10], "2026-12-15")
        self.assertEqual(c["cambios"][1]["urls"], ["https://ejemplo/rectif.pdf"])

        # «OK»: deja de avisarse hasta el próximo cambio.
        self.assertEqual(avisos_cambios.marcar_vistos(self.con, [c["clave"]]), 1)
        self.assertEqual(avisos_cambios.pendientes(self.con), [])

    def test_cambiar_solo_la_hora_no_avisa(self):
        self.seguir(self.ficha())
        self.ficha(fecha_actualizacion="2026-12-02T10:00:00+01:00",
                   fecha_limite_presentacion="2026-12-15T23:59:00+01:00")
        self.assertEqual(avisos_cambios.pendientes(self.con), [])

    def test_anulada_y_rectificacion_de_ted(self):
        self.seguir(self.ficha())
        self.ficha(fecha_actualizacion="2026-12-02T10:00:00+01:00", estado=ESTADO_ANULADA)
        db.guardar(self.con, Licitacion(
            fuente="ted", id_externo="corr-1", objeto="Concienciación", organo="Ayto",
            clave_grupo="g", estado_origen="corr", fecha_publicacion="2026-11-20"))
        [c] = avisos_cambios.pendientes(self.con)
        self.assertEqual([h["tipo"] for h in c["cambios"]], ["anulada", "rectificacion"])

    def test_lo_seguido_antes_de_la_version_no_avisa_de_golpe(self):
        lic = self.ficha()
        db.fijar_revision(self.con, lic, estado="presentada")   # sin `reconocer`
        self.assertEqual(avisos_cambios.preparar(self.con), 1)
        self.assertEqual(avisos_cambios.preparar(self.con), 0, "no repite")
        self.assertEqual(avisos_cambios.pendientes(self.con), [])
        self.ficha(fecha_actualizacion="2026-12-02T10:00:00+01:00",
                   fecha_limite_presentacion="2026-12-10T14:00:00+01:00")
        [c] = avisos_cambios.pendientes(self.con)
        self.assertEqual(c["cambios"][0]["tipo"], "plazo_adelantado")

    def test_lo_que_ya_no_sigues_no_avisa(self):
        lic = self.ficha()
        self.seguir(lic)
        db.fijar_revision(self.con, lic, estado="descartado", motivo_descarte="otro")
        self.ficha(fecha_actualizacion="2026-12-02T10:00:00+01:00",
                   fecha_limite_presentacion="2026-12-22T14:00:00+01:00")
        self.assertEqual(avisos_cambios.pendientes(self.con), [])


if __name__ == "__main__":
    unittest.main()
