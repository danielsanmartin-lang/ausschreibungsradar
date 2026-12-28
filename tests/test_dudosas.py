"""Lo que entra de rebote, agrupado aparte en la Bandeja (`matching._es_dudosa`).

Lo que se protege:

- No se pierde ninguna: entre la lista y el grupo están todas, una sola vez, con cualquier
  filtro; los contadores no cambian y las exportaciones las llevan todas.
- Las buenas que la regla del título daba por dudosas se quedan arriba. Los textos salen de
  licitaciones reales de diciembre de 2026.
- Lo que alguien ya ha tocado —seguirlo, una nota— no se aparta, y un expediente no se
  parte: con que un anuncio o un perfil lo dé por bueno, va entero arriba.
"""

from __future__ import annotations

import csv
import io
import itertools
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from radar import consultas, db, matching, server
from radar.matching import evaluar
from radar.model import Licitacion, componer_texto_reglas

RELLENO = "Der Auftrag umfasst Lieferung, Installation und Inbetriebnahme der Anlage. " * 5
PERFILES = {p.nombre: p for p in matching.cargar_perfiles(
    Path(matching.__file__).parents[1] / "config" / "suchprofile.team.json")}
AWARENESS = PERFILES["Security Awareness und Phishing"]
CORREO = PERFILES["E-Mail-Sicherheit"]


class TestRegla(unittest.TestCase):
    def dudosa(self, titulo, descripcion, perfil=AWARENESS, **kw) -> bool:
        res = evaluar(perfil, componer_texto_reglas(titulo, descripcion, None), [], None, None,
                      titulo=titulo, **kw)
        self.assertTrue(res.casa, f"tiene que entrar igualmente: {res.motivo}")
        return res.dudosa

    def test_la_formacion_del_programa_que_se_compra(self):
        for titulo, descripcion in (
            ("Einführung eines neuen Krankenhausinformationssystems (KIS)",
             "Migration und Schulung der Anwender. " + RELLENO
             + "Der Betrieb erfolgt nach den Vorgaben der Informationssicherheit."),
            ("Beschaffung einer neuen XDR-Lösung",
             "Stärkung der Cyber-Resilienz der Universität. Der Leistungsumfang umfasst "
             "insbesondere die XDR-Plattform, erforderliche Software-Komponenten und Lizenzen, "
             "ggf. Managed Services, Einführungs-, Support-, Schulungs- und Dokumentation"),
            ("Erneuerung der Steuerungstechnik an der Leitzentrale",
             "Schulung des Bedien- und Betriebspersonals, Fortschreibung der Strukturanalyse und "
             "Umsetzung der Maßnahmen entsprechend den Anforderungen aus dem IT-Sicherheitskonzept"),
        ):
            with self.subTest(titulo):
                self.assertTrue(self.dudosa(titulo, descripcion))

    def test_un_termino_inequivoco_nunca_es_dudoso(self):
        self.assertFalse(self.dudosa("Rahmenvertrag IT", RELLENO + "Phishing-Simulationen"))

    def test_juntas_en_el_texto(self):
        self.assertFalse(self.dudosa(
            "Rahmenvertrag Dienstleistungen",
            RELLENO + "Durchführung von Schulungen der Beschäftigten zur Informationssicherheit"))

    def test_awareness_vale_a_mas_distancia_que_schulung(self):
        """Rijnland, DIG-19102: el apoyo al programa de awareness, a 176 caracteres."""
        titulo = "I&D - Securitydiensten (DIG-19102)"
        texto = ("ondersteuning en advisering bij informatiebeveiliging en privacy, zowel op "
                 "gebied van OT als IT, waaronder: - Het geven van advies en ondersteunen van "
                 "afgebakende opdrachten - Het kunnen ondersteunen van ons {} programma")
        self.assertFalse(self.dudosa(titulo, texto.format("awareness"), fuente="tenderned",
                                     land="NL"))
        self.assertTrue(self.dudosa(titulo, texto.format("opleiding"), fuente="tenderned",
                                    land="NL"))

    def test_si_el_titulo_ya_es_una_formacion_o_habla_de_seguridad(self):
        lejos = "Schulung der Anwender. " + RELLENO + "Vorgaben der Informationssicherheit."
        for titulo in ("WBT-Kontingent (08/PE/2025)", "RV IT-Grundqualifizierung",
                       "IT-Notfallübungen", "Beschaffung von Schulungen",
                       "Kompetenzzentrum für Cybersicherheit in der Wirtschaft"):
            with self.subTest(titulo):
                self.assertFalse(self.dudosa(titulo, lejos))

    def test_un_titulo_cortado(self):
        """El tema del contrato, más allá de lo que se mira del título."""
        titulo = ("EU-weite Ausschreibung über den Abschluss einer Rahmenvereinbarung für "
                  + "verschiedene Einrichtungen des Landes und seiner Kommunen " * 4
                  + "zur Sensibilisierung und Schulung zum Thema Informationssicherheit")
        self.assertGreater(titulo.index("Sensibilisierung"), matching.LARGO_TITULO_ENCAJE)
        self.assertFalse(self.dudosa(titulo, None))

    def test_los_ambiguos_del_correo_usan_el_margen_largo(self):
        cerca = "Betrieb der Mailserver. " + RELLENO[:180] + " Schutz vor Schadsoftware"
        self.assertFalse(self.dudosa("Rahmenvertrag Rechenzentrum", cerca, CORREO))
        self.assertTrue(self.dudosa("Rahmenvertrag Rechenzentrum",
                                    cerca.replace(" Schutz", RELLENO + " Schutz"), CORREO))


def perfil(nombre="P", **campos) -> matching.Perfil:
    return matching.Perfil(**{**dict(
        nombre=nombre, terminos_fuertes=["phishing"], terminos_debiles=["schulung"],
        contexto_requerido=["cybersicherheit"], excluir=["bauarbeiten"]), **campos}).preparar()


LEJOS = "Schulung der Anwender. " + RELLENO + "Vorgaben der Cybersicherheit."


class Base(unittest.TestCase):
    def setUp(self):
        for memo in (consultas._MEMO, consultas._MEMO_FICHAS):
            memo.clear()
            self.addCleanup(memo.clear)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.bd = Path(self.dir.name) / "t.db"
        self.con = db.conectar(self.bd)
        self.addCleanup(self.con.close)

    def alta(self, ide, descripcion=LEJOS, *, objeto=None, grupo=None, **campos) -> int:
        db.guardar(self.con, Licitacion(**{**dict(
            fuente="oeffentlichevergabe", id_externo=ide, objeto=objeto or f"Projekt {ide}",
            descripcion=descripcion, organo="Stadt Musterstadt", estado="veroeffentlicht",
            fecha_publicacion="2026-11-01", fecha_limite_presentacion="2099-01-01",
            clave_grupo=grupo or f"g-{ide}"), **campos}))
        self.con.commit()
        return self.con.execute("SELECT id FROM licitaciones WHERE id_externo = ?",
                                (ide,)).fetchone()[0]

    def evaluar(self, *perfiles):
        matching.reevaluar(self.con, list(perfiles) or [perfil()])

    def grupos(self, **filtros):
        """(lista de arriba, dudosas), por título, comprobando que cuadran con el total."""
        filtros.setdefault("solo_vivas", False)
        todo = consultas.bandeja(self.con, **filtros)
        arriba = consultas.bandeja(self.con, dudosas="aparte", **filtros)
        abajo = consultas.bandeja(self.con, dudosas="solo", **filtros)
        a, b = ([it["objeto"] for it in r["items"]] for r in (arriba, abajo))
        self.assertEqual(sorted(a + b), sorted(it["objeto"] for it in todo["items"]), filtros)
        self.assertEqual(arriba["total"], todo["total"], "el total cuenta los dos grupos")
        self.assertEqual(arriba["total"], consultas.contar(self.con, **filtros))
        self.assertEqual((arriba["dudosas_total"], abajo["total"]), (len(b), len(b)))
        self.assertEqual({it["objeto"] for it in todo["items"] if it["dudosa"]}, set(b))
        return sorted(a), sorted(b)


class TestBandeja(Base):
    def test_se_reparten_y_no_se_pierde_ninguna(self):
        for i in range(12):
            self.alta(f"{i:02}", LEJOS if i % 3 else "Phishing-Simulation",
                      organo="Stadt A" if i % 2 else "Stadt B",
                      fecha_limite_presentacion=None if i % 4 == 0 else "2099-01-01",
                      importe_sin_iva=10_000 * i or None)
        self.evaluar()
        arriba, abajo = self.grupos()
        self.assertEqual((len(arriba), len(abajo)), (4, 8))
        for organo, con_plazo, minimo, vivas in itertools.product(
                (None, "Stadt A"), (False, True), (None, 50_000), (False, True)):
            self.grupos(organo=organo, con_plazo=con_plazo, importe_min=minimo, solo_vivas=vivas)

    def test_por_paginas_salen_todas_una_vez(self):
        for i in range(9):
            self.alta(f"{i}", LEJOS if i % 2 else "Phishing")
        self.evaluar()
        for grupo, esperadas in (("aparte", 5), ("solo", 4)):
            vistas = [it["id"] for o in range(0, 10, 2) for it in consultas.bandeja(
                self.con, dudosas=grupo, limite=2, offset=o)["items"]]
            self.assertEqual((len(vistas), len(set(vistas))), (esperadas, esperadas))

    def test_lo_que_se_ha_tocado_no_se_aparta(self):
        ids = {n: self.alta(n) for n in ("nueva", "vista", "seguida", "presentada", "nota")}
        self.evaluar()
        for n, estado in (("vista", "vista"), ("seguida", "siguiendo"),
                          ("presentada", "presentada")):
            db.fijar_revision(self.con, ids[n], estado=estado)
        db.fijar_revision(self.con, ids["nota"], notas="Anrufen")
        self.con.commit()
        self.assertEqual(self.grupos(), (["Projekt nota", "Projekt presentada", "Projekt seguida"],
                                         ["Projekt nueva", "Projekt vista"]))
        db.fijar_revision(self.con, ids["nota"], notas="")
        self.con.commit()
        self.assertIn("Projekt nota", self.grupos()[1], "al borrar la nota vuelve")

    def test_un_expediente_no_se_parte(self):
        self.alta("pliego", "Schulung zur Cybersicherheit", grupo="g", objeto="Rahmenvertrag",
                  fecha_publicacion="2026-10-01")
        self.alta("adjudicacion", grupo="g", objeto="Rahmenvertrag",
                  fecha_publicacion="2026-11-01")
        self.evaluar()
        self.assertEqual(self.grupos(), (["Rahmenvertrag"], []))
        # Tampoco al filtrar por algo que solo cumple el anuncio dudoso.
        self.assertEqual(self.grupos(publicada_desde="2026-01-01"), (["Rahmenvertrag"], []))

    def test_con_que_un_perfil_la_de_por_buena(self):
        self.alta("a", LEJOS + " Phishing")
        dudoso = perfil("Solo ambiguos", terminos_fuertes=[])
        self.evaluar(perfil("Con fuertes"), dudoso)
        self.assertEqual(self.grupos(), (["Projekt a"], []))
        self.assertEqual(self.grupos(perfil="Solo ambiguos"), (["Projekt a"], []))
        self.evaluar(dudoso)
        self.assertEqual(self.grupos(), ([], ["Projekt a"]))

    def test_un_lote_la_saca_de_dudosas(self):
        """El lote «Schulung» de un contrato cuyo título ya dice de qué va lleva las dos
        palabras juntas, aunque en el anuncio entero estén a varios lotes de distancia."""
        def lote(n, nombre, descripcion=None):
            return {"lote": str(n), "nombre": nombre, "descripcion": descripcion, "cpv": [],
                    "importe": None}
        lotes = [lote(1, "Hardware", RELLENO), lote(2, "Schulung der Beschäftigten",
                                                    "Themen: Cybersicherheit im Alltag")]
        self.alta("con", None, lote_desc=LEJOS, raw={"lotes": lotes})
        self.alta("sin", None, lote_desc=LEJOS,
                  raw={"lotes": [lotes[0], lote(2, "Schulung", RELLENO + "Cybersicherheit")]})
        self.evaluar()
        self.assertEqual(self.grupos(), (["Projekt con"], ["Projekt sin"]))

    def test_al_cambiar_el_texto_cambia_de_grupo(self):
        self.alta("a")
        self.evaluar()
        self.assertEqual(self.grupos(), ([], ["Projekt a"]))
        self.alta("a", "Schulung zur Cybersicherheit")
        matching.reevaluar(self.con, [perfil()], incremental=True)
        self.assertEqual(self.grupos(), (["Projekt a"], []))

    def test_una_base_de_antes_no_aparta_nada_hasta_evaluarla(self):
        self.alta("a")
        self.evaluar()
        self.con.execute("ALTER TABLE matches DROP COLUMN dudosa") if self._sabe_quitar() else \
            self.skipTest("este SQLite no quita columnas")
        db.migrar(self.con)
        self.assertEqual(self.grupos(), (["Projekt a"], []))

    def _sabe_quitar(self) -> bool:
        import sqlite3
        return sqlite3.sqlite_version_info >= (3, 35)


class TestExportar(Base):
    def setUp(self):
        super().setUp()
        self.alta("dudosa", fecha_publicacion="2026-11-02")
        self.alta("buena", "Phishing", fecha_publicacion="2026-11-01")
        self.evaluar()

    def test_el_csv_las_lleva_todas_y_dice_cual_es_cual(self):
        columnas, filas = consultas.csv_legible(*consultas.para_csv(self.con))
        i, j = columnas.index("Gegenstand"), columnas.index("Passung")
        self.assertEqual([(f[i], f[j]) for f in filas],
                         [("Projekt buena", ""), ("Projekt dudosa", "fraglich")])

    def test_el_excel_tiene_una_hoja_para_cada_grupo(self):
        with zipfile.ZipFile(io.BytesIO(consultas.bandeja_excel(self.con))) as z:
            nombres = z.read("xl/workbook.xml").decode()
            hojas = [z.read(f"xl/worksheets/sheet{n}.xml").decode() for n in (1, 2)]
        self.assertLess(nombres.index("Posteingang"), nombres.index("Fragliche Passung"))
        for hoja, si, no in ((hojas[0], "buena", "dudosa"), (hojas[1], "dudosa", "buena")):
            self.assertIn(f"Projekt {si}", hoja)
            self.assertNotIn(f"Projekt {no}", hoja)

    def test_la_ruta(self):
        srv = server.arrancar(0, self.bd)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def pedir(ruta):
            with urllib.request.urlopen(base + ruta, timeout=5) as r:
                return r.read()
        d = json.loads(pedir("/api/bandeja?dudosas=aparte"))
        self.assertEqual((d["total"], d["dudosas_total"], [it["objeto"] for it in d["items"]]),
                         (2, 1, ["Projekt buena"]))
        d = json.loads(pedir("/api/bandeja?dudosas=solo"))
        self.assertEqual([it["objeto"] for it in d["items"]], ["Projekt dudosa"])
        filas = list(csv.reader(io.StringIO(pedir("/api/export.csv").decode("utf-8-sig")),
                                delimiter=";"))
        self.assertEqual(len(filas), 3)
        with self.assertRaises(urllib.error.HTTPError) as error:
            pedir("/api/bandeja?dudosas=quizas")
        self.assertEqual(error.exception.code, 400)
        error.exception.close()


if __name__ == "__main__":
    unittest.main()
