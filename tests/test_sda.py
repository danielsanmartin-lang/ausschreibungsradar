"""Dynamische Beschaffungssysteme (DBS): ni concursos ni plazos de 543 días.

Un DBS es una lista abierta de proveedores: publica hasta cuándo admite solicitudes en el
mismo campo que el fin de plazo, y la Bandeja lo enseñaría como un concurso que cierra
dentro de año y medio. Lo que se protege:

- Se reconoce por el campo del eForms y, si no lo hay, por el título, pero no los
  Einzelaufträge que salen de uno, que lo nombran y tienen un plazo de verdad.
- La marca se extiende a todo el expediente (el anuncio de TED puede no decirlo).
- El filtro «Solo vigentes» / «Sin DBS».
- La vista de DBS: los de ciberseguridad que siguen admitiendo empresas, casen o no con los
  perfiles, y por qué está cada uno. Con una regla y no con una lista escrita: la tiene que
  tener quien se instale la app mañana.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from radar import categorias, consultas, db
from radar.model import Licitacion, parece_sda


def dia(desplazamiento: int) -> str:
    return (date.today() + timedelta(days=desplazamiento)).isoformat() + "T12:00:00"


class TestTitulo(unittest.TestCase):
    def test_lo_que_es_un_dbs(self):
        for titulo in (
            "Dynamisches Beschaffungssystem für IT-Dienstleistungen",
            "Einrichtung eines dynamischen Beschaffungssystems für Schulungen",
            "2026-014: Dynamisches Beschaffungssystem Hardware",
            "Aufbau eines dynamischen elektronischen Beschaffungssystems (DBS) Reinigung",
        ):
            with self.subTest(titulo=titulo):
                self.assertTrue(parece_sda(titulo))

    def test_lo_que_es_un_einzelauftrag(self):
        for titulo in (
            "DBS Drucksachen – Einzelauftrag 12",
            "Dynamisches Beschaffungssystem Reinigung, Abruf 3",
            "Schulung Cybersicherheit im Rahmen des dynamischen Beschaffungssystems der Stadt",
            "Lieferung von Stühlen (DBS Büromöbel, Kategorie 6)",
            "Schulungen zur Cybersicherheit",
        ):
            with self.subTest(titulo=titulo):
                self.assertFalse(parece_sda(titulo))

    def test_lo_nombra_mas_adelante_y_dura_mas_de_un_año(self):
        """Un Einzelauftrag no da un año para presentarse."""
        titulo = ("Lieferung von Netzwerktechnik und Monitoren über ein dynamisches "
                  "Beschaffungssystem (DBS)")
        self.assertTrue(parece_sda(titulo, None, dia(0), dia(1460)))
        self.assertFalse(parece_sda(titulo, None, dia(0), dia(30)))
        self.assertFalse(parece_sda("Lieferung von Netzwerktechnik", None, dia(0), dia(1460)))

    def test_la_sigla_sola_necesita_los_plazos(self):
        """«DBS» también es Datenbanksystem: sin saber que admite empresas durante años, no
        se da por bueno."""
        self.assertFalse(parece_sda("DBS IT-Sicherheit"))
        self.assertTrue(parece_sda("DBS IT-Sicherheit", None, dia(0), dia(1460)))

    def test_las_minusculas_no_son_la_sigla(self):
        self.assertFalse(parece_sda("dbs von irgendwas"))

    def test_con_poco_margen_no_basta_el_titulo(self):
        """Un DBS admite solicitudes durante años; un Einzelauftrag, unas semanas."""
        self.assertFalse(parece_sda("DBS IT-Dienstleistungen", None,
                                    "2026-11-01T00:00:00", "2026-11-20T00:00:00"))
        self.assertTrue(parece_sda("DBS IT-Dienstleistungen", None,
                                   "2026-11-01T00:00:00", "2029-11-20T00:00:00"))


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)

    def alta(self, ide, objeto, *, grupo, limite=600, publicada=-20, perfil=True,
             **extra) -> int:
        db.guardar(self.con, Licitacion(
            fuente=extra.pop("fuente", "prueba"), id_externo=ide, objeto=objeto,
            organo="Stadtwerke Musterstadt", fecha_publicacion=dia(publicada), estado="veroeffentlicht",
            fecha_limite_presentacion=dia(limite), clave_grupo=grupo, **extra))
        lic_id = self.con.execute(
            "SELECT id FROM licitaciones WHERE id_externo = ?", (ide,)).fetchone()[0]
        if perfil:
            self.con.execute(
                """INSERT INTO matches (licitacion_id, perfil, puntuacion, motivo, creado_en)
                   VALUES (?, 'Schulung', 3.0, 'prueba', ?)""", (lic_id, db.ahora()))
        self.con.commit()
        return lic_id

    def sda(self, lic_id):
        return self.con.execute("SELECT sda FROM licitaciones WHERE id = ?",
                                (lic_id,)).fetchone()[0]


class TestExpediente(Base):
    def test_se_guarda_y_se_extiende_al_expediente(self):
        placsp = self.alta("p", "Dynamisches Beschaffungssystem Schulungen",
                           grupo="atl")
        lote = self.alta("c", "Zulassung von Anbietern für Schulungen",
                         grupo="atl", fuente="ted")
        otro = self.alta("o", "Zulassung von Anbietern", grupo="otro")
        self.assertEqual(self.sda(placsp), 1)
        self.assertIsNone(self.sda(lote))
        self.assertEqual(db.propagar_sda(self.con), 1)
        self.assertEqual(self.sda(lote), 1)
        self.assertIsNone(self.sda(otro))

    def test_un_no_de_la_fuente_no_se_pisa(self):
        self.alta("p", "DBS IT-Dienstleistungen", grupo="g")
        basado = self.alta("b", "Supportleistungen", grupo="g", sda=False)
        db.propagar_sda(self.con)
        self.assertEqual(self.sda(basado), 0)

    def test_volver_a_verla_igual_no_borra_la_marca_del_expediente(self):
        self.alta("p", "DBS IT-Dienstleistungen", grupo="g")
        lote = self.alta("c", "Zulassung von Anbietern", grupo="g")
        db.propagar_sda(self.con)
        self.alta("c", "Zulassung von Anbietern", grupo="g", perfil=False)
        self.assertEqual(self.sda(lote), 1)

    def test_la_migracion_marca_lo_ya_guardado(self):
        lic_id = self.alta("p", "DBS IT-Dienstleistungen", grupo="g")
        self.con.execute("UPDATE licitaciones SET sda = NULL")
        self.assertEqual(db.marcar_sda(self.con), 1)
        self.assertEqual(self.sda(lic_id), 1)


    def test_la_regla_nueva_se_extiende_solo_desde_lo_recien_marcado(self):
        self.alta("p", "DBS IT-Dienstleistungen", grupo="g")
        lote = self.alta("c", "Zulassung von Anbietern", grupo="g")
        ajeno = self.alta("s", "DBS Reinigung", grupo="h")
        hermano = self.alta("t", "Zulassung Reinigung", grupo="h")
        self.con.execute("UPDATE licitaciones SET sda = NULL WHERE id IN (?, ?, ?)",
                         (lote, hermano, self.con.execute(
                             "SELECT id FROM licitaciones WHERE id_externo = 'p'").fetchone()[0]))
        self.assertEqual(db.marcar_sda(self.con, completa=False), 2)
        self.assertEqual((self.sda(lote), self.sda(ajeno), self.sda(hermano)), (1, 1, None))


class TestVista(Base):
    def vista(self):
        categorias.clasificar_todo(self.con)
        self.con.commit()
        return consultas.sda_vigentes(self.con)

    def test_entra_aunque_no_case_con_ningun_perfil(self):
        self.alta("aena", "Dynamisches Beschaffungssystem Cybersicherheit",
                  grupo="aena", perfil=False)
        self.alta("limpieza", "DBS Gebäudereinigung", grupo="l", perfil=False)
        self.alta("concurso", "Lieferung von Lösungen zur Cybersicherheit", grupo="c",
                  limite=20, perfil=False)
        [it] = self.vista()
        self.assertEqual((it["sda_motivo"], it["estado_revision"], it["admite_hasta"][:10]),
                         ("propio", "nuevo", dia(600)[:10]))
        self.assertEqual(consultas.sda_sin_decidir([it]), 1)
        self.assertEqual(consultas.resumen(self.con)["sda_sin_decidir"], 1)

    def test_los_que_ya_no_admiten_a_nadie_no(self):
        self.alta("x", "DBS Cybersicherheit", grupo="x", limite=-5, publicada=-800,
                  perfil=False)
        self.alta("a", "DBS Cybersicherheit", grupo="a", perfil=False)
        self.con.execute("UPDATE licitaciones SET estado = 'zurueckgezogen' WHERE id_externo = 'a'")
        self.assertEqual(self.vista(), [])

    def test_dice_en_que_parte_esta_la_ciberseguridad(self):
        self.alta("lotes", "DBS Software", grupo="lotes", perfil=False,
                  cpv=["48730000"], raw={"lotes": [{"nombre": "Los 1: Bürosoftware"},
                                                   {"nombre": "Los 4: Software für Cybersicherheit"}]})
        self.alta("lista", "DBS Netzwerktechnik. " + "Kabel und Stecker. " * 12
                  + "-Switches -Ausstattung für Cybersicherheit -Monitore", grupo="lista",
                  perfil=False)
        self.alta("cpv", "DBS Verbrauchsmaterial", grupo="cpv", cpv=["48730000"],
                  perfil=False)
        self.assertEqual([(it["sda_motivo"], it["sda_lotes"]) for it in self.vista()], [
            ("lote", ["Los 4: Software für Cybersicherheit"]),
            ("objeto", ["Ausstattung für Cybersicherheit"]),
            ("cpv", [])])

    def test_un_expediente_sale_una_vez_con_la_ficha_que_trae_el_plazo(self):
        placsp = self.alta("p", "DBS Cybersicherheit", grupo="g", perfil=False)
        ted = self.alta("t", "DBS Cybersicherheit", grupo="g", perfil=False, publicada=-1)
        self.con.execute("UPDATE licitaciones SET fecha_limite_presentacion = NULL"
                         " WHERE id = ?", (ted,))
        self.assertEqual([it["id"] for it in self.vista()], [placsp])

    def test_decidido_deja_de_contar(self):
        lic_id = self.alta("p", "DBS Cybersicherheit", grupo="g", perfil=False)
        db.fijar_revision(self.con, lic_id, estado="siguiendo")
        items = self.vista()
        self.assertEqual((len(items), consultas.sda_sin_decidir(items)), (1, 0))


class TestFiltro(Base):
    def setUp(self):
        super().setUp()
        self.vigente = self.alta("v", "DBS IT-Dienstleistungen", grupo="v")
        self.vencido = self.alta("x", "DBS IT-Dienstleistungen", grupo="x", limite=-5,
                                 publicada=-800)
        self.concurso = self.alta("n", "Schulungen zur Cybersicherheit", grupo="n", limite=20)

    def ids(self, **filtros):
        return {it["id"] for it in consultas.bandeja(self.con, solo_vivas=False,
                                                     **filtros)["items"]}

    def test_solo_sda_vigentes(self):
        self.assertEqual(self.ids(sda="vigentes"), {self.vigente})

    def test_sin_sda(self):
        self.assertEqual(self.ids(sda="sin"), {self.concurso})

    def test_la_tarjeta_sabe_que_es_un_sda(self):
        [it] = consultas.bandeja(self.con, sda="vigentes")["items"]
        self.assertEqual(it["sda"], 1)

    def test_un_valor_raro_se_rechaza(self):
        with self.assertRaises(ValueError):
            self.ids(sda="todos")


if __name__ == "__main__":
    unittest.main()
