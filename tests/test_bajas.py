"""Histórico de bajas por organismo y tipo de servicio (ver `radar/bajas.py`).

Lo que se protege: la mediana por temática con el mercado al lado; el mínimo de
contratos para dar mediana; que los anuncios de PLACSP con varios lotes solo cuenten con
el importe de cada lote (sin él era el primer lote contra el total); y que un expediente
con varios anuncios cuente una vez, con su adjudicación más reciente.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from radar import bajas, consultas, db, precalentar
from radar.model import ESTADO_ADJUDICADA, Licitacion


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)
        bajas._MEMO.clear()
        # Sin búsqueda en marcha, sea cual sea la de la máquina: con una, las bajas usan
        # lo último calculado (ver `TestSinEsperar`).
        parche = mock.patch.object(bajas.busqueda, "en_marcha", return_value=None)
        self.en_marcha = parche.start()
        self.addCleanup(parche.stop)
        self.n = 0

    def alta(self, organo, cats, pres, adj, *, grupo=None, fecha="2026-01-10",
             lotes=None, adjudicaciones=None) -> int:
        self.n += 1
        ide = f"x{self.n}"
        db.guardar(self.con, Licitacion(
            fuente="prueba", id_externo=ide, objeto=f"Contrato {ide}", organo=organo,
            importe_sin_iva=pres, importe_adjudicacion=adj, fecha_adjudicacion=fecha,
            adjudicatario="Empresa", estado=ESTADO_ADJUDICADA, clave_grupo=grupo or ide,
            raw={**({"lotes": lotes} if lotes else {}),
                 **({"adjudicaciones": adjudicaciones} if adjudicaciones else {})}))
        lic_id = self.con.execute(
            "SELECT id FROM licitaciones WHERE id_externo = ?", (ide,)).fetchone()[0]
        for c in cats:
            self.con.execute("INSERT INTO categorias (licitacion_id, categoria) VALUES (?, ?)",
                             (lic_id, c))
        self.con.commit()
        return lic_id


class TestOrganismo(Base):
    def setUp(self):
        super().setUp()
        for adj in (90, 80, 70):  # bajas del 10, 20 y 30 % en ciberseguridad
            self.alta("Ayto", ["ciberseguridad"], 100, adj)
        self.alta("Ayto", ["licencias"], 100, 95)  # una sola en licencias
        for adj in (99, 98, 97):  # el resto del mercado en ciberseguridad
            self.alta("Otro", ["ciberseguridad"], 100, adj)

    def test_por_tematica_y_con_el_mercado(self):
        b = bajas.de_organismo(self.con, "Ayto")
        cyber = next(f for f in b["por_categoria"] if f["categoria"] == "ciberseguridad")
        self.assertEqual((cyber["mediana"], cyber["comparables"]), (20.0, 3))
        self.assertEqual(cyber["mercado"], 6.5, "mediana de 1, 2, 3, 10, 20 y 30")
        self.assertEqual(b["total"]["comparables"], 4)

    def test_con_menos_de_tres_no_hay_mediana(self):
        b = bajas.de_organismo(self.con, "Ayto")
        licencias = next(f for f in b["por_categoria"] if f["categoria"] == "licencias")
        self.assertIsNone(licencias["mediana"])
        self.assertEqual(licencias["comparables"], 1)

    def test_sin_nada_comparable_no_hay_bloque(self):
        self.assertIsNone(bajas.de_organismo(self.con, "Nadie"))

    def test_para_una_licitacion(self):
        b = bajas.para_licitacion(self.con, "Ayto", ["ciberseguridad", "resto"])
        self.assertEqual([f["categoria"] for f in b["por_categoria"]], ["ciberseguridad"])
        self.assertEqual(b["por_categoria"][0]["mediana"], 20.0)
        self.assertEqual(b["organismo"]["mediana"], 15.0, "mediana de 5, 10, 20 y 30")


class TestVariosLotes(Base):
    """Antes de la 2.9.0, PLACSP guardaba el importe del PRIMER lote y se comparaba con el
    presupuesto de todos. Ahora trae el de cada lote (`raw.adjudicaciones`) y se usa."""

    def test_sin_el_importe_de_cada_lote_no_cuentan(self):
        lotes = [{"lote": "1"}, {"lote": "2"}]
        for _ in range(3):
            self.alta("Ayto", ["software"], 1000, 100, lotes=lotes)
        self.assertIsNone(bajas.de_organismo(self.con, "Ayto"))

    def test_con_todos_los_lotes_adjudicados_cuenta_el_total(self):
        lotes = [{"lote": "1"}, {"lote": "2"}]
        for _ in range(3):
            self.alta("Ayto", ["software"], 1000, 900, lotes=lotes, adjudicaciones=[
                {"lote": "1", "adjudicatario": "A", "importe": "500"},
                {"lote": "2", "adjudicatario": "B", "importe": "400"}])
        b = bajas.de_organismo(self.con, "Ayto")
        self.assertEqual((b["total"]["mediana"], b["total"]["comparables"]), (10.0, 3))


class TestParDeBaja(unittest.TestCase):
    """La regla que comparten la Analítica, las fichas y este módulo."""

    def par(self, lotes, adjudicaciones=None, pres=1000.0, adj=900.0):
        raw = {"lotes": lotes, **({"adjudicaciones": adjudicaciones} if adjudicaciones else {})}
        return consultas._par_de_baja(pres, adj, json.dumps(raw))

    def test_un_solo_lote_es_el_par_de_la_fila(self):
        self.assertEqual(consultas._par_de_baja(100, 80, None), (100, 80))

    def test_sin_detalle_por_lote_no_hay_par(self):
        self.assertIsNone(self.par([{"lote": "1"}, {"lote": "2"}]))

    def test_todo_adjudicado_es_el_total(self):
        self.assertEqual(self.par([{"lote": "1"}, {"lote": "2"}], [
            {"lote": "1", "adjudicatario": "A", "importe": "500"},
            {"lote": "2", "adjudicatario": "B", "importe": "350.5"}]), (1000.0, 850.5))

    def test_un_desierto_compara_solo_los_adjudicados_con_su_presupuesto(self):
        self.assertEqual(self.par([{"lote": "1", "importe": 400}, {"lote": "2", "importe": 600}], [
            {"lote": "1", "adjudicatario": "A", "importe": "300"},
            {"lote": "2", "adjudicatario": None, "importe": None}]), (400.0, 300.0))

    def test_un_desierto_sin_presupuestos_por_lote_no_hay_par(self):
        self.assertIsNone(self.par([{"lote": "1"}, {"lote": "2"}], [
            {"lote": "1", "adjudicatario": "A", "importe": "300"}]))

    def test_varias_empresas_en_el_mismo_lote_no_multiplican_su_importe(self):
        """Un acuerdo marco repite el importe del lote en cada adjudicataria."""
        self.assertEqual(self.par([{"lote": "1"}, {"lote": "2"}], [
            {"lote": "1", "adjudicatario": "A", "importe": "500"},
            {"lote": "1", "adjudicatario": "B", "importe": "500"},
            {"lote": "2", "adjudicatario": "C", "importe": "400"}]), (1000.0, 900.0))

    def test_un_raw_ilegible_no_rompe(self):
        self.assertIsNone(consultas._par_de_baja(100, 80, "{no es json"))


class TestQueNoCuenta(Base):

    def test_un_expediente_cuenta_una_vez_con_su_ultima_adjudicacion(self):
        self.alta("Ayto", ["software"], 100, 50, grupo="g", fecha="2025-01-01")
        self.alta("Ayto", ["software"], 100, 90, grupo="g", fecha="2026-01-01")
        b = bajas.de_organismo(self.con, "Ayto")
        self.assertEqual(b["total"]["comparables"], 1)
        bajas_ok = bajas._estadisticas(self.con)["mercado"]["software"]
        self.assertEqual(bajas_ok["comparables"], 1)

    def test_lo_adjudicado_por_lo_mismo_que_se_licito(self):
        for _ in range(3):
            self.alta("Ayto", ["software"], 100, 100)
        self.assertIsNone(bajas.de_organismo(self.con, "Ayto"))



class TestSinEsperar(Base):
    """La primera ficha de la sesión tardaba unos segundos: calculaba las bajas de todo el
    mercado. Ahora se calculan por detrás, y la ficha no espera a un recálculo."""

    def setUp(self):
        super().setUp()
        for adj in (90, 80, 70):
            self.alta("Ayto", ["ciberseguridad"], 100, adj)

    def mediana(self):
        return bajas.para_licitacion(self.con, "Ayto", ["ciberseguridad"])["organismo"]["mediana"]

    def test_precalentar_calcula_una_vez_y_otra_cuando_entra_algo(self):
        self.assertTrue(bajas.precalentar(self.con))
        self.assertFalse(bajas.precalentar(self.con))
        with mock.patch.object(bajas, "_calcular", wraps=bajas._calcular) as calcular:
            self.assertEqual(self.mediana(), 20.0)
        calcular.assert_not_called()
        self.alta("Ayto", ["ciberseguridad"], 100, 60)
        self.assertTrue(bajas.precalentar(self.con))
        self.assertEqual(self.mediana(), 25.0)

    def test_sin_busqueda_la_ficha_ve_lo_ultimo(self):
        self.assertEqual(self.mediana(), 20.0)
        self.alta("Ayto", ["ciberseguridad"], 100, 60)
        self.assertEqual(self.mediana(), 25.0)

    def test_durante_una_busqueda_usa_lo_ultimo_calculado(self):
        self.assertEqual(self.mediana(), 20.0)
        self.alta("Ayto", ["ciberseguridad"], 100, 60)
        self.en_marcha.return_value = {"pid": 1}
        with mock.patch.object(bajas, "_calcular", wraps=bajas._calcular) as calcular:
            self.assertEqual(self.mediana(), 20.0)
        calcular.assert_not_called()
        self.en_marcha.return_value = None
        self.assertEqual(self.mediana(), 25.0, "al acabar, al día")

    def test_durante_una_busqueda_sin_nada_calculado_calcula(self):
        self.en_marcha.return_value = {"pid": 1}
        self.assertEqual(self.mediana(), 20.0)

    def test_no_espera_a_otro_hilo_que_esta_recalculando(self):
        self.assertEqual(self.mediana(), 20.0)
        self.alta("Ayto", ["ciberseguridad"], 100, 60)
        ruta = Path(self.dir.name) / "t.db"
        resultado = []

        def ficha():  # una petición del servidor: su propio hilo y su conexión
            con = db.abrir(ruta)
            try:
                resultado.append(bajas.para_licitacion(
                    con, "Ayto", ["ciberseguridad"])["organismo"]["mediana"])
            finally:
                con.close()

        with bajas._CERROJO:  # otro hilo a medio recalcular
            hilo = threading.Thread(target=ficha)
            hilo.start()
            hilo.join(timeout=5)
            self.assertFalse(hilo.is_alive(), "se ha quedado esperando al cerrojo")
        self.assertEqual(resultado, [20.0])


class TestPrecalentador(Base):
    def setUp(self):
        super().setUp()
        self.alta("Ayto", ["ciberseguridad"], 100, 90)
        self.ruta = Path(self.dir.name) / "t.db"
        self.p = precalentar.Precalentador(self.ruta)
        parche = mock.patch("radar.actualizacion.en_marcha", return_value=None)
        parche.start()
        self.addCleanup(parche.stop)

    def test_calcula_y_despues_no_hace_nada(self):
        self.assertTrue(self.p.tic())
        self.assertFalse(self.p.tic())
        self.alta("Ayto", ["ciberseguridad"], 100, 80)
        self.assertTrue(self.p.tic())

    def test_espera_a_que_acabe_la_busqueda(self):
        """Durante la búsqueda la firma cambia a cada lote: calcular ahí sería tirarlo."""
        self.en_marcha.return_value = {"pid": 1}
        self.assertFalse(self.p.tic())
        self.assertEqual(bajas._MEMO, {})
        self.en_marcha.return_value = None
        self.assertTrue(self.p.tic())

    def test_el_hilo_calcula_al_arrancar_y_para(self):
        self.p.cada = 60
        self.p.iniciar()
        self.addCleanup(self.p.parar)
        for _ in range(100):
            if bajas._MEMO:
                break
            threading.Event().wait(0.05)
        self.assertTrue(bajas._MEMO, "no ha calculado en la primera vuelta")
        self.p.parar()
        self.assertIsNone(self.p._hilo)

    def test_un_fallo_no_para_el_hilo(self):
        self.p.cada = 0.01
        with mock.patch.object(precalentar.bajas, "precalentar",
                               side_effect=[db.sqlite3.OperationalError("database is locked"),
                                            True, False, False, False, False]) as pre:
            self.p.iniciar()
            for _ in range(100):
                if pre.call_count >= 2:
                    break
                threading.Event().wait(0.02)
            self.p.parar()
        self.assertGreaterEqual(pre.call_count, 2)


if __name__ == "__main__":
    unittest.main()
