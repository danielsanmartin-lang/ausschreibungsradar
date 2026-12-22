"""El fin de un contrato con la duración de un anuncio y la adjudicación de otro.

TED publica la duración en el anuncio de licitación y al ganador en el de adjudicación;
ninguno de los dos, solo, dice cuándo acaba el contrato. Ver
`db.estimar_fin_por_expediente`.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from radar import consultas, db
from radar.model import Licitacion


class TestFinPorExpediente(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)

    def alta(self, ide, **kw) -> int:
        db.guardar(self.con, Licitacion(fuente="ted", id_externo=ide, objeto="Concienciación",
                                        organo="Ayto", clave_grupo="g", **kw))
        lic_id = self.con.execute("SELECT id FROM licitaciones WHERE id_externo = ?",
                                  (ide,)).fetchone()[0]
        self.con.execute("""INSERT INTO matches (licitacion_id, perfil, puntuacion, motivo,
                            creado_en) VALUES (?, 'P', 3, 'x', ?)""", (lic_id, db.ahora()))
        return lic_id

    def test_junta_la_duracion_de_uno_con_la_adjudicacion_del_otro(self):
        self.alta("cn", estado="veroeffentlicht", fecha_publicacion="2025-01-10", duracion_meses=24)
        adj = self.alta("can", estado="zuschlag", fecha_publicacion="2025-04-01",
                        adjudicatario="Ciber GmbH", fecha_adjudicacion="2025-03-20")
        self.assertEqual(db.estimar_fin_por_expediente(self.con), 1)
        fila = self.con.execute("SELECT fecha_fin_estimada, fin_origen, fin_base"
                                " FROM licitaciones WHERE id = ?", (adj,)).fetchone()
        self.assertEqual(tuple(fila), ("2027-03-20", "estimada", "adjudicacion:2025-03-20:24"))
        [e] = consultas._expedientes_prospeccion(self.con, None)
        self.assertEqual(e["fecha_fin"], "2027-03-20")
        self.assertEqual(e["adjudicatario"], "Ciber GmbH")
        self.assertEqual(db.estimar_fin_por_expediente(self.con), 0, "no repite")

    def test_volver_a_ver_el_mismo_anuncio_no_lo_borra(self):
        """La rama «igual» de `guardar` reescribía el fin con el NULL del anuncio, y había
        que recalcularlo sobre toda la tabla en cada búsqueda aunque no entrara nada."""
        self.alta("cn", estado="veroeffentlicht", fecha_publicacion="2025-01-10", duracion_meses=24)
        kw = dict(estado="zuschlag", fecha_publicacion="2025-04-01",
                  adjudicatario="Ciber GmbH", fecha_adjudicacion="2025-03-20")
        adj = self.alta("can", **kw)
        db.estimar_fin_por_expediente(self.con)
        resultado = db.guardar(self.con, Licitacion(
            fuente="ted", id_externo="can", objeto="Concienciación", organo="Ayto",
            clave_grupo="g", **kw))
        self.assertEqual(resultado, "igual")
        fila = self.con.execute("SELECT fecha_fin_estimada, fin_origen FROM licitaciones"
                                " WHERE id = ?", (adj,)).fetchone()
        self.assertEqual(tuple(fila), ("2027-03-20", "estimada"))

    def test_sin_duracion_en_el_expediente_no_se_inventa(self):
        self.alta("can", estado="zuschlag", adjudicatario="X", fecha_adjudicacion="2025-03-20")
        self.assertEqual(db.estimar_fin_por_expediente(self.con), 0)


if __name__ == "__main__":
    unittest.main()
