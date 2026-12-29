"""Relicitación esperada (ver `radar/relicitacion.py`).

Lo que se protege: la ventana sale del ritmo con el que el órgano ha licitado lo mismo
(confianza alta con tres veces regulares, media con dos) o, sin historia, del fin del
contrato (baja); el ritmo no se adelanta a un contrato con años por delante; lo ya
renovado no se predice; y el aviso al entrar sale una vez por ventana y solo para confianza
alta o media.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from radar import db, relicitacion
from radar.relicitacion import ALTA, BAJA, MEDIA, prediccion, texto_ventana

HOY = date(2026, 12, 5)


def e(clave, fin=None):
    return {"clave": clave, "fecha_fin": fin}


class TestPrediccion(unittest.TestCase):
    def test_tres_veces_al_anio_es_confianza_alta(self):
        historia = {"g": [date(2024, 3, 10), date(2025, 3, 5), date(2026, 3, 12)]}
        r = prediccion(e("g"), historia, set(), HOY)
        self.assertEqual(r["confianza"], ALTA)
        self.assertEqual(r["texto"], "Feb–Apr 2027")
        self.assertIn("Mär 2024, Mär 2025 und Mär 2026", r["motivo"])

    def test_dos_veces_es_confianza_media(self):
        historia = {"g": [date(2024, 6, 1), date(2026, 6, 1)]}
        r = prediccion(e("g"), historia, set(), HOY)
        self.assertEqual(r["confianza"], MEDIA)
        self.assertEqual(r["texto"], "Mai–Jun 2028")

    def test_un_ritmo_irregular_baja_a_media(self):
        historia = {"g": [date(2022, 1, 1), date(2022, 6, 1), date(2025, 1, 1)]}
        self.assertEqual(prediccion(e("g"), historia, set(), HOY)["confianza"], MEDIA)

    def test_sin_historia_por_el_fin_del_contrato(self):
        r = prediccion(e("g", fin="2027-12-31"), {}, set(), HOY)
        self.assertEqual(r["confianza"], BAJA)
        self.assertEqual((r["desde"], r["hasta"]), ("2027-07-04", "2027-11-01"))

    def test_un_contrato_con_anios_por_delante_manda_sobre_el_ritmo(self):
        """El correo del Bundesbank: adjudicado hasta 2029, y salía con retraso."""
        historia = {"g": [date(2025, 7, 1), date(2025, 12, 4)]}
        self.assertTrue(prediccion(e("g"), historia, set(), HOY)["retrasada"])
        r = prediccion(e("g", fin="2029-06-22"), historia, set(), HOY)
        self.assertEqual((r["confianza"], r["desde"], r["hasta"], r["retrasada"]),
                         (BAJA, "2028-12-24", "2029-04-23", False))
        self.assertIn("ausgeschrieben im Jul 2025 und Dez 2025", r["motivo"])
        self.assertIn("endet aber erst am 22.06.2029", r["motivo"])

    def test_si_las_dos_ventanas_se_tocan_manda_el_ritmo(self):
        historia = {"g": [date(2025, 2, 1), date(2026, 2, 1)]}
        sin_fin = prediccion(e("g"), historia, set(), HOY)
        # El pliego de un contrato que acaba en mayo saldría entre noviembre y marzo; y uno
        # ya acabado no retrasa nada.
        for fin in ("2027-05-25", "2026-06-01"):
            with self.subTest(fin):
                self.assertEqual(prediccion(e("g", fin=fin), historia, set(), HOY), sin_fin)

    def test_lo_ya_renovado_no_se_predice(self):
        historia = {"g": [date(2024, 3, 1), date(2025, 3, 1)]}
        self.assertIsNone(prediccion(e("g", fin="2027-01-01"), historia, {"g"}, HOY))

    def test_sin_nada_no_se_inventa(self):
        self.assertIsNone(prediccion(e("g"), {}, set(), HOY))

    def test_una_ventana_muy_pasada_ya_no_se_espera(self):
        historia = {"g": [date(2020, 3, 1), date(2021, 3, 1)]}
        self.assertIsNone(prediccion(e("g"), historia, set(), HOY))

    def test_texto_de_la_ventana(self):
        self.assertEqual(texto_ventana(date(2026, 12, 1), date(2027, 2, 1)), "Dez 2026–Feb 2027")
        self.assertEqual(texto_ventana(date(2027, 3, 1), date(2027, 3, 20)), "Mär 2027")


class TestAviso(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)
        exps = [
            {"clave": "pronto", "id": 1, "objeto": "Concienciación", "organo": "Ayto",
             "adjudicatario": "Ciber", "fecha_fin": None, "prospeccion": {"estado": "pendiente"}},
            {"clave": "lejos", "id": 2, "objeto": "Phishing", "organo": "Ayto",
             "adjudicatario": None, "fecha_fin": None, "prospeccion": {"estado": "pendiente"}},
            {"clave": "baja", "id": 3, "objeto": "Formación", "organo": "Ayto",
             "adjudicatario": None, "fecha_fin": "2027-03-01",
             "prospeccion": {"estado": "pendiente"}},
        ]
        historia = {"pronto": [date(2025, 1, 20), date(2026, 1, 20)],
                    "lejos": [date(2025, 11, 1), date(2026, 11, 1)]}
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(relicitacion, "_expedientes",
                          side_effect=lambda con: [dict(x) for x in exps]).start()
        mock.patch.object(relicitacion, "cadenas", return_value=(historia, set())).start()

    def test_avisa_de_lo_que_se_abre_pronto_y_no_de_la_confianza_baja(self):
        self.assertEqual([r["clave"] for r in relicitacion.pendientes(self.con, HOY)],
                         ["pronto"])

    def test_ok_no_vuelve_a_avisar_de_la_misma_ventana(self):
        self.assertEqual(relicitacion.marcar_vistas(self.con, ["pronto"], HOY), 1)
        self.assertEqual(relicitacion.pendientes(self.con, HOY), [])


if __name__ == "__main__":
    unittest.main()
