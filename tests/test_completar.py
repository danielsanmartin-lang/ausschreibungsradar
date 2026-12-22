"""Rellenar lo guardado con los ZIP ya descargados (`radar.completar`)."""

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from radar import completar, db
from radar.model import Licitacion

ANTES = "2026-06-01T10:00:00+02:00"
AHORA = "2026-07-01T10:00:00+02:00"


def lic(**kw):
    base = dict(fuente="oeffentlichevergabe", id_externo="8f1c2d3e",
                objeto="Schutz der E-Mail", organo="Stadt Musterstadt",
                valor_estimado=50000, estado="aufgehoben", adjudicatario="Muster GmbH",
                fecha_actualizacion=AHORA)
    base.update(kw)
    return Licitacion(**base)


class ConBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.carpeta = Path(self.tmp.name)
        self.con = db.conectar(self.carpeta / "r.db")
        self.addCleanup(self.con.close)

    def fila(self):
        return self.con.execute("SELECT * FROM licitaciones").fetchone()

    def releer(self, **kw):
        return db.completar_enriquecidos(self.con, completar.ficha_ligera(lic(**kw)))


class TestReglas(ConBase):
    def test_los_grupos_son_todos_los_campos_enriquecidos(self):
        self.assertEqual(len(db.CAMPOS_ENRIQUECIDOS), len(set(db.CAMPOS_ENRIQUECIDOS)))
        self.assertLessEqual(set(db.CAMPOS_ENRIQUECIDOS), set(self.columnas()))

    def columnas(self):
        return [f[1] for f in self.con.execute("PRAGMA table_info(licitaciones)")]

    def test_la_misma_version_rellena_sin_tocar_la_huella_ni_el_historial(self):
        db.guardar(self.con, lic())
        antes = self.fila()
        self.assertTrue(self.releer(num_ofertas=4, peso_precio=60.0))
        f = self.fila()
        self.assertEqual((f["num_ofertas"], f["peso_precio"]), (4, 60.0))
        self.assertEqual(f["huella"], antes["huella"])
        n = self.con.execute("SELECT COUNT(*) FROM licitaciones_versiones").fetchone()[0]
        self.assertEqual(n, 1)

    def test_la_misma_version_no_borra_lo_que_ya_se_sabia(self):
        db.guardar(self.con, lic(num_ofertas=4))
        self.releer(peso_precio=60.0)
        self.assertEqual(self.fila()["num_ofertas"], 4)

    def test_la_misma_version_no_cambia_lo_que_ya_se_sabia(self):
        db.guardar(self.con, lic(nif_adjudicatario="***9760**"))
        self.assertTrue(self.releer(nif_adjudicatario="00000000T", num_ofertas=2))
        f = self.fila()
        self.assertEqual((f["nif_adjudicatario"], f["num_ofertas"]), ("***9760**", 2))

    def test_otra_version_solo_rellena_grupos_vacios(self):
        db.guardar(self.con, lic(peso_precio=60.0))
        self.releer(fecha_actualizacion=ANTES, peso_precio=40.0, peso_tecnico=60.0,
                    prorroga_meses=12)
        f = self.fila()
        self.assertEqual((f["peso_precio"], f["peso_tecnico"]), (60.0, None))
        self.assertEqual(f["prorroga_meses"], 12)

    def test_el_resultado_de_otro_ganador_no_se_copia(self):
        db.guardar(self.con, lic())
        self.assertFalse(self.releer(fecha_actualizacion=ANTES, adjudicatario="Andere AG",
                                     num_ofertas=9, nif_adjudicatario="B1"))
        self.assertIsNone(self.fila()["num_ofertas"])

    def test_el_backfill_tambien_rellena_lo_actualizado_despues_del_zip(self):
        db.guardar(self.con, lic())
        self.assertEqual(db.guardar(self.con, lic(fecha_actualizacion=ANTES, num_ofertas=3)),
                         "anterior")
        self.assertEqual(self.fila()["num_ofertas"], 3)

    def test_el_detalle_por_lote_entra_solo_si_faltaba(self):
        db.guardar(self.con, lic(raw={"lotes": [{"lote": "1"}, {"lote": "2"}]}))
        detalle = [{"lote": "1", "importe": 10}, {"lote": "2", "importe": 20}]
        self.releer(raw={"lotes": [{"lote": "1"}, {"lote": "2"}], "adjudicaciones": detalle})
        self.assertIn('"adjudicaciones"', self.fila()["raw"])
        self.assertFalse(self.releer(raw={"adjudicaciones": detalle[:1]}))

    def test_lo_que_no_esta_en_la_base_no_se_crea(self):
        self.assertFalse(self.releer(num_ofertas=4))
        self.assertIsNone(self.fila())


class TestZips(ConBase):
    """Los periodos que ya se bajaron: `ov_ocds_…` y su `ov_eforms_…`."""

    def zip(self, nombre, ficheros=("a.json",)):
        with zipfile.ZipFile(self.carpeta / nombre, "w") as zf:
            for f in ficheros:
                zf.writestr(f, json.dumps({"de": f}))

    def periodo(self, periodo, ids=("a",)):
        self.zip(f"ov_ocds_{periodo}.zip", [f"{i}.json" for i in ids])
        self.zip(f"ov_eforms_{periodo}.zip", [f"{i}.xml" for i in ids])

    def test_la_version_mas_alta_de_un_anuncio_va_delante(self):
        self.assertEqual(completar.ordenar(["aa-01.json", "leeme.txt", "aa-02.json"]),
                         ["aa-02.json", "aa-01.json"])

    def test_que_zips_se_leen(self):
        for p in ("2025-12", "2026-12", "2026-12-16"):
            self.periodo(p)
        self.zip("ov_ocds_2026-11.zip")                     # sin su eForms no aporta nada
        self.zip("otra_cosa_2026-10.zip")
        self.periodo("2024-01")
        (self.carpeta / "ov_eforms_2024-01.zip").write_bytes(b"cortado")
        nombres = lambda **kw: [r.name for r, _ in completar.zips_en_cache(self.carpeta, **kw)]
        self.assertEqual(nombres(), ["ov_ocds_2026-12-16.zip", "ov_ocds_2026-12.zip",
                                     "ov_ocds_2025-12.zip"])
        self.assertEqual(nombres(anios=[2025]), ["ov_ocds_2025-12.zip"])

    def test_manda_la_version_mas_nueva_de_las_que_no_son_la_guardada(self):
        db.guardar(self.con, lic(fecha_actualizacion="2026-12-01T10:00:00+01:00"))
        self.periodo("2026-06", ["aa-01", "aa-02"])
        versiones = {"aa-02.json": lic(fecha_actualizacion=AHORA, num_ofertas=5),
                     "aa-01.json": lic(fecha_actualizacion=ANTES, num_ofertas=2)}
        with mock.patch("radar.sources.oeffentlichevergabe.parsear_release",
                        lambda datos, **_: versiones[datos["de"]]), \
                mock.patch("radar.sources.eforms.leer", return_value={}):
            r = completar.completar(self.con, cache=self.carpeta, procesos=1)
        self.assertEqual(r, {"zips": 1, "leidas": 2, "escritas": 1})
        self.assertEqual(self.fila()["num_ofertas"], 5)

    def test_un_anuncio_ilegible_no_para_los_demas(self):
        db.guardar(self.con, lic())
        self.periodo("2026-06", ["aa", "bb"])
        def leer(datos):
            if b"bb" in datos:
                raise ValueError("no hay quien lo lea")
            return {}
        with mock.patch("radar.sources.oeffentlichevergabe.parsear_release",
                        lambda datos, **_: lic(num_ofertas=3)), \
                mock.patch("radar.sources.eforms.leer", side_effect=leer):
            r = completar.completar(self.con, cache=self.carpeta, procesos=1)
        self.assertEqual((r["leidas"], r["escritas"]), (1, 1))

    def test_sin_zips_lo_dice(self):
        self.assertEqual(completar.completar(self.con, cache=self.carpeta)["zips"], 0)


if __name__ == "__main__":
    unittest.main()
