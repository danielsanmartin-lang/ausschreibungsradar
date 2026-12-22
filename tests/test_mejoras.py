"""Pruebas de las mejoras: prórrogas, USt-IdNr. de adjudicatarios, herencia del Bundesland
en TED, búsqueda FTS5 con operadores, alertas ampliadas,
exportación Excel en todas las vistas, desglose de lotes y selector de tema."""

from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

from radar import avisos_cambios, consultas, db, matching, server
from radar.model import Licitacion, parsear_prorroga

MOTIVO = matching.MOTIVO_FUERTE + '"phishing"'


class TestProrroga(unittest.TestCase):
    def test_descarta_negativos(self):
        for texto in ("Keine", "Nein", "entfällt", "Nicht vorgesehen", "Keine Verlängerung"):
            with self.subTest(texto=texto):
                self.assertEqual(parsear_prorroga(texto), (None, None))

    def test_saca_los_meses(self):
        for texto, veces, meses in (
            ("Verlängerungsoption um 24 Monate", None, 24.0),
            ("Der Vertrag kann zweimal um jeweils 12 Monate verlängert werden", None, 24.0),
            ("Option zur Verlängerung um ein weiteres Jahr", None, 12.0),
            ("Zweimalige Verlängerung um jeweils ein Jahr möglich", 2, 24.0),
            ("Laufzeit 24 Monate zzgl. zweimaliger Verlängerung um jeweils 12 Monate", None, 24.0),
            ("Der Vertrag verlängert sich um 12 Monate, wenn er nicht mit einer Frist von "
             "3 Monaten gekündigt wird", None, 12.0),
            ("Verlängerung nach Absprache möglich", None, None),
        ):
            with self.subTest(texto=texto):
                limpio, n = parsear_prorroga(texto, veces)
                self.assertEqual(limpio, texto)
                self.assertEqual(n, meses)


class TestEnriquecidos(unittest.TestCase):
    def test_campos_enriquecidos_no_alteran_la_huella(self):
        base = Licitacion(fuente="oeffentlichevergabe", id_externo="x1", objeto="Phishing",
                          organo="Ayto")
        enriquecida = Licitacion(
            fuente="oeffentlichevergabe", id_externo="x1", objeto="Phishing", organo="Ayto",
            peso_precio=50.0, peso_tecnico=50.0, num_ofertas=4, nif_adjudicatario="B12345678",
            organo_telefono="910000000", organo_email="a@b.es", prorroga_texto="12 meses",
            nivel_admin="Kommune", organo_padre="Stadt", leitweg_id="09162000-001-01",
            documentos=[{"tipo": "PCAP", "nombre": "pcap.pdf", "url": "https://ej/pcap.pdf"}],
        )
        self.assertEqual(base.huella(), enriquecida.huella())


class TestNifCompetidoresYHerenciaTed(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)

    def _insertar(self, **kw):
        base = dict(fuente="oeffentlichevergabe", id_externo="1", objeto="Phishing",
                    organo="Ayuntamiento de Ejemplo", estado="zuschlag",
                    fecha_publicacion="2026-03-01", importe_sin_iva=100_000,
                    importe_adjudicacion=90_000)
        base.update(kw)
        db.guardar(self.con, Licitacion(**base))
        lic_id = self.con.execute("SELECT id FROM licitaciones WHERE fuente = ? AND id_externo = ?",
                                  (base["fuente"], base["id_externo"])).fetchone()[0]
        self.con.execute(
            "INSERT OR IGNORE INTO matches (licitacion_id, perfil, puntuacion, motivo, creado_en)"
            " VALUES (?, 'Awareness', 5.0, ?, '2026-03-01')", (lic_id, MOTIVO),
        )
        self.con.commit()
        return lic_id

    def test_nif_fusiona_variantes_con_nombre_distinto(self):
        self._insertar(id_externo="1", expediente="E1", adjudicatario="ACME CYBER",
                       nif_adjudicatario="DE876543210", clave_grupo="g1")
        self._insertar(id_externo="2", expediente="E2", adjudicatario="ACME CYBERSECURITY DEUTSCHLAND GMBH",
                       nif_adjudicatario="DE876543210", clave_grupo="g2")
        res = consultas.adjudicatarios(self.con)
        self.assertEqual(res["distintos"], 1)
        self.assertEqual(res["items"][0]["contratos"], 2)
        self.assertEqual(res["items"][0]["nifs"], ["DE876543210"])

        ficha = consultas.ficha_competidor(self.con, "ACME CYBER")
        self.assertIsNotNone(ficha)
        self.assertEqual(ficha["cifras"]["ganados"], 2)
        self.assertEqual(ficha["nifs"], ["DE876543210"])

    def test_heredar_bundesland_ted_por_grupo_y_por_organo(self):
        # 1) Mismo clave_grupo que el servicio -> hereda Bayern
        self._insertar(fuente="oeffentlichevergabe", id_externo="p1", clave_grupo="g-comun",
                       organo="Órgano Uno", bundesland="Bayern", nuts="DE212")
        t1 = self._insertar(fuente="ted", id_externo="t1", clave_grupo="g-comun",
                            organo="Organo Uno TED", bundesland=None)
        # 2) Sin grupo común, pero mismo órgano inequívoco -> hereda Hamburg
        self._insertar(fuente="oeffentlichevergabe", id_externo="p2", clave_grupo="g-cat",
                       organo="Freie und Hansestadt Hamburg", bundesland="Hamburg")
        t2 = self._insertar(fuente="ted", id_externo="t2", clave_grupo="g-ted-solo",
                            organo="Freie und Hansestadt Hamburg", bundesland=None)
        # 3) Órgano ambiguo en dos BUNDESLAND -> NO hereda nada
        self._insertar(fuente="oeffentlichevergabe", id_externo="p3", clave_grupo="g-amb1",
                       organo="Entidad Multisede", bundesland="Bayern")
        self._insertar(fuente="oeffentlichevergabe", id_externo="p4", clave_grupo="g-amb2",
                       organo="Entidad Multisede", bundesland="Sachsen")
        t3 = self._insertar(fuente="ted", id_externo="t3", clave_grupo="g-ted-amb",
                            organo="Entidad Multisede", bundesland=None)

        actualizadas = db.heredar_bundesland_ted(self.con)
        self.assertEqual(actualizadas, 2)
        bundesland = lambda i: self.con.execute("SELECT bundesland FROM licitaciones WHERE id = ?", (i,)).fetchone()[0]
        self.assertEqual(bundesland(t1), "Bayern")
        self.assertEqual(bundesland(t2), "Hamburg")
        self.assertIsNone(bundesland(t3))


class TestConsultaFtsAmpliada(unittest.TestCase):
    def test_operadores_y_tolerancia(self):
        self.assertEqual(consultas.consulta_fts('"seguridad gestionada"'), '"seguridad gestionada"')
        self.assertEqual(consultas.consulta_fts("phishing OR smishing"), '"phishing"* OR "smishing"*')
        self.assertEqual(consultas.consulta_fts("ciberseguridad -limpieza"), '"ciberseguridad"* NOT "limpieza"*')
        self.assertEqual(consultas.consulta_fts("-limpieza"), '"limpieza"*')
        self.assertEqual(consultas.consulta_fts("OR phishing OR"), '"phishing"*')
        self.assertEqual(consultas.consulta_fts("300/2026/01033"), '"300 2026 01033"*')

    def test_consulta_real_en_sqlite_fts5(self):
        with tempfile.TemporaryDirectory() as d:
            con = db.conectar(Path(d) / "t.db")
            try:
                db.guardar(con, Licitacion(fuente="oeffentlichevergabe", id_externo="1",
                                           objeto="Campaña phishing corporativo", expediente="EXP-2026/001"))
                db.guardar(con, Licitacion(fuente="oeffentlichevergabe", id_externo="2",
                                           objeto="Campaña phishing y limpieza vial", expediente="EXP-2026/002"))
                db.guardar(con, Licitacion(fuente="oeffentlichevergabe", id_externo="3",
                                           objeto="Protección smishing bancario", expediente="EXP-2026/003"))
                con.commit()
                buscar = lambda q: [r[0] for r in con.execute(
                    "SELECT rowid FROM licitaciones_fts WHERE licitaciones_fts MATCH ?",
                    (consultas.consulta_fts(q),))]
                self.assertEqual(len(buscar("phishing -limpieza")), 1)
                self.assertEqual(len(buscar("phishing OR smishing")), 3)
                self.assertEqual(len(buscar("EXP-2026/001")), 1)
            finally:
                con.close()


class TestAvisosCambiosAmpliados(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)

    def _ficha(self, **kw):
        base = dict(fuente="oeffentlichevergabe", id_externo="1", objeto="Phishing",
                    organo="Ayto", estado="veroeffentlicht", clave_grupo="g",
                    importe_sin_iva=100_000,
                    fecha_publicacion="2026-11-01",
                    fecha_actualizacion="2026-11-01T10:00:00+01:00",
                    fecha_limite_presentacion="2026-12-20T14:00:00+01:00")
        base.update(kw)
        db.guardar(self.con, Licitacion(**base))
        return self.con.execute("SELECT id FROM licitaciones WHERE id_externo = '1'").fetchone()[0]

    def test_desierta_evaluacion_importe_y_cierre_inminente(self):
        hoy_inicio = date(2026, 12, 1)
        lic_id = self._ficha()
        db.fijar_revision(self.con, lic_id, estado="siguiendo")
        avisos_cambios.reconocer(self.con, lic_id, hoy=hoy_inicio)
        self.assertEqual(avisos_cambios.pendientes(self.con, hoy=hoy_inicio), [])

        # Cierre inminente cuando faltan 2 días (18 dic para plazo 20 dic)
        hoy_cerca = date(2026, 12, 18)
        [c] = avisos_cambios.pendientes(self.con, hoy=hoy_cerca)
        self.assertEqual([h["tipo"] for h in c["cambios"]], ["cierre_inminente"])
        self.assertEqual(c["cambios"][0]["dias"], 2)
        avisos_cambios.marcar_vistos(self.con, [c["clave"]], hoy=hoy_cerca)
        self.assertEqual(avisos_cambios.pendientes(self.con, hoy=hoy_cerca), [])

        # Cambio de importe y paso a evaluación
        self._ficha(fecha_actualizacion="2026-12-19T10:00:00+01:00",
                    importe_sin_iva=140_000, estado="in_wertung")
        [c2] = avisos_cambios.pendientes(self.con, hoy=date(2026, 12, 19))
        tipos = [h["tipo"] for h in c2["cambios"]]
        self.assertIn("evaluacion", tipos)
        self.assertIn("importe_cambiado", tipos)
        avisos_cambios.marcar_vistos(self.con, [c2["clave"]], hoy=date(2026, 12, 19))

        # Declarada desierta / resuelta
        self._ficha(fecha_actualizacion="2026-12-22T10:00:00+01:00",
                    importe_sin_iva=140_000, estado="aufgehoben")
        [c3] = avisos_cambios.pendientes(self.con, hoy=date(2026, 12, 22))
        self.assertEqual([h["tipo"] for h in c3["cambios"]], ["resuelta"])


class TestServidorExcelLotesYAnalitica(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.ruta_bd = Path(self.dir.name) / "t.db"
        con = db.conectar(self.ruta_bd)
        try:
            lic = Licitacion(
                fuente="oeffentlichevergabe", id_externo="1", expediente="EXP-1",
                objeto="Programa de phishing y concienciación", organo="Ayto Prueba",
                estado="zuschlag", bundesland="Bayern", nivel_admin="Kommune",
                organo_padre="Ayuntamiento de Prueba", leitweg_id="09162000-001-01",
                organo_telefono="910112233", organo_email="compras@prueba.es",
                importe_sin_iva=120_000, importe_adjudicacion=100_000,
                adjudicatario="SecCorp GmbH", nif_adjudicatario="B11111111",
                fecha_publicacion="2026-03-01", fecha_adjudicacion="2026-05-01",
                duracion_meses=12, prorroga_texto="Prórroga de 12 meses",
                peso_precio=40.0, peso_tecnico=60.0, peso_subjetivo=35.0,
                num_ofertas=3, oferta_mas_baja=95_000, oferta_mas_alta=115_000,
                ofertas_pyme=2, adjudicatario_pyme=True,
                documentos=[{"tipo": "PCAP", "nombre": "PCAP_prueba.pdf", "url": "https://ej/pcap.pdf"}],
                raw={
                    "lotes": [
                        {"lote": "1", "nombre": "Phishing simulado", "descripcion": "Campañas",
                         "cpv": ["72500000"], "importe": "80000"},
                        {"lote": "2", "nombre": "Soporte general", "descripcion": "Otros",
                         "cpv": ["72000000"], "importe": "40000"},
                    ],
                    "adjudicaciones": [
                        {"lote": "1", "adjudicatario": "SecCorp GmbH", "nif_adjudicatario": "B11111111",
                         "importe": "70000", "fecha": "2026-05-01", "num_ofertas": 3},
                    ],
                    "criterios": [
                        {"tipo": "OBJ", "es_precio": True, "peso": 40.0, "descripcion": "Precio"},
                        {"tipo": "SUBJ", "es_precio": False, "peso": 60.0, "descripcion": "Memoria técnica"},
                    ],
                },
            )
            db.guardar(con, lic)
            self.lic_id = con.execute("SELECT id FROM licitaciones").fetchone()[0]
            con.execute(
                "INSERT INTO matches (licitacion_id, perfil, puntuacion, motivo, lotes, importe_lotes, creado_en)"
                " VALUES (?, 'Awareness', 5.0, ?, ?, 80000, '2026-03-01')",
                (self.lic_id, MOTIVO, json.dumps([{"lote": "1", "nombre": "Phishing simulado", "importe": 80000}])),
            )
            db.fijar_revision(con, self.lic_id, estado="siguiendo")
            con.commit()
        finally:
            con.close()

        self.srv = server.arrancar(puerto=0, ruta_bd=self.ruta_bd)
        self.puerto = self.srv.server_address[1]
        self.hilo = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.hilo.start()
        self.addCleanup(self._parar)

    def _parar(self):
        self.srv.shutdown()
        self.srv.server_close()

    def _get(self, ruta):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.puerto}{ruta}") as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()

    def test_endpoints_excel_devuelven_xlsx_validos(self):
        for ruta, hoja_esperada in (
            ("/api/bandeja.xlsx?vivas=0", "Posteingang"),
            ("/api/siguiendo.xlsx", "Laufend"),
            ("/api/organismos.xlsx", "Vergabestellen"),
            ("/api/adjudicatarios.xlsx", "Auftragnehmer"),
        ):
            with self.subTest(ruta=ruta):
                status, ctype, cuerpo = self._get(ruta)
                self.assertEqual(status, 200)
                self.assertIn("spreadsheetml", ctype)
                with zipfile.ZipFile(io.BytesIO(cuerpo)) as zf:
                    wb = zf.read("xl/workbook.xml").decode("utf-8")
                    self.assertIn(hoja_esperada, wb)

    def test_ficha_devuelve_lotes_criterios_documentos_y_filtro_nivel_admin(self):
        status, _, cuerpo = self._get(f"/api/licitacion/{self.lic_id}")
        self.assertEqual(status, 200)
        d = json.loads(cuerpo)
        self.assertEqual(len(d["lotes_detalle"]), 2)
        self.assertTrue(d["lotes_detalle"][0]["encaja"])
        self.assertEqual(d["lotes_detalle"][0]["adjudicatario"], "SecCorp GmbH")
        self.assertEqual(len(d["criterios"]), 2)
        self.assertEqual(d["documentos"][0]["tipo"], "PCAP")
        self.assertEqual(d["organo_telefono"], "910112233")

        # Filtro por nivel_admin
        _, _, b_ok = self._get("/api/bandeja?vivas=0&nivel_admin=Kommune")
        self.assertEqual(json.loads(b_ok)["total"], 1)
        _, _, b_no = self._get("/api/bandeja?vivas=0&nivel_admin=Land")
        self.assertEqual(json.loads(b_no)["total"], 0)

        # Ficha organismo trae contacto, criterios y competencia
        _, _, org_raw = self._get("/api/organismo?nombre=Ayto%20Prueba")
        org = json.loads(org_raw)
        self.assertEqual(org["contacto"]["telefono"], "910112233")
        self.assertEqual(org["contacto"]["nivel_admin"], "Kommune")
        self.assertEqual(org["criterios"]["sabidos"], 1)
        self.assertEqual(org["competencia"]["sabidos"], 1)
        self.assertEqual(org["competencia"]["gana_tecnica"], 1)


if __name__ == "__main__":
    unittest.main()
