"""Las temáticas del mercado: en qué estante cae cada licitación.

Tres cosas se protegen aquí.

Las reglas, contra los falsos amigos del alemán: la «Ausfallsicherheit» de un edificio, el
«Netzwerk» de las guarderías, los «Server» que son camareros y el nombre del órgano
regalando la temática.

Que la clasificación viaje con la pasada de los perfiles: lo nuevo y lo modificado se
clasifica sin una segunda lectura de la tabla, y una pasada completa lo reescribe todo.

Y que un cambio de reglas en una versión nueva reclasifique la base entera sola, sin
que haga falta acordarse de lanzar nada.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from radar import categorias, db, matching
from radar.model import Licitacion, normalizar


def temas(texto: str, cpv: str = "") -> list[str]:
    return categorias.clasificar_ficha(normalizar(texto), cpv.split())


class TestReglas(unittest.TestCase):
    def test_lo_que_no_es_it_va_a_resto(self):
        self.assertEqual(temas("Straßenbauarbeiten Ortsdurchfahrt, Neugestaltung Marktplatz", "45233000"),
                         [categorias.RESTO])

    def test_un_cpv_del_grupo_basta(self):
        self.assertEqual(temas("Lieferung", "48760000"),
                         ["ciberseguridad", "licencias"])

    def test_un_termino_basta(self):
        self.assertEqual(temas("Aufbau eines Security Operations Center (SOC) für die Cybersicherheit"),
                         ["ciberseguridad"])

    def test_es_multietiqueta(self):
        t = temas("Microsoft-Lizenzen und Hosting in der Cloud", "48000000")
        self.assertIn("licencias", t)
        self.assertIn("cloud", t)
        self.assertNotIn(categorias.RESTO, t)

    def test_los_compuestos_alemanes_cuentan(self):
        """Un término es el principio de la palabra: «software» no casa en «Fachsoftware»,
        que va aparte, y el guion sí separa."""
        self.assertEqual(temas("Beschaffung einer Fachsoftware für das Bauamt"), ["software"])
        self.assertIn("ciberseguridad", temas("Konzept zur IT-Sicherheit der Kliniken"))
        self.assertIn("licencias", temas("Volumenlizenzen für das Landratsamt"))

    def test_la_ss_y_las_dieresis_dan_igual(self):
        self.assertEqual(temas("KÜNSTLICHE INTELLIGENZ IN DER VERWALTUNG"), ["ia"])
        self.assertEqual(temas("Kunstliche Intelligenz in der Verwaltung"), ["ia"])

    def test_los_prefijos_cpv_son_prefijos(self):
        """72514300 (gestión de instalaciones informáticas) cae en 725: consultoría."""
        self.assertEqual(temas("Leistung", "72514300"), ["consultoria"])

    def test_la_division_72_entera_solo_cuenta_como_codigo_exacto(self):
        """72000000 es «servicios TI» a secas. Como prefijo («72») se tragaría todas las
        temáticas; como código exacto, va a consultoría y no a las demás."""
        self.assertEqual(temas("Leistung", "72000000"), ["consultoria"])

    def test_excluir_manda_sobre_los_terminos(self):
        self.assertEqual(temas("Theaterprojekt gegen Cybermobbing an Schulen"),
                         [categorias.RESTO])

    def test_falsos_amigos(self):
        for texto in (
            "Erhöhung der Ausfallsicherheit der Trinkwasserversorgung",
            "Fachkraft für Arbeitssicherheit",
            "Koordination des Netzwerks Frühe Hilfen",
            "Neubau der Kita Sonnenschein, Los 3 Dachdecker",
            "Unterhaltsreinigung Bundesamt, Dienstgebäude Bonn",
            "Lieferung von Tragkraftspritzen für die Feuerwehr",
            "Erweiterung der Photovoltaikanlage mit Batteriespeicher",
        ):
            with self.subTest(texto=texto):
                self.assertEqual(temas(texto), [categorias.RESTO])

    def test_la_ia_se_reconoce_sin_cpv(self):
        self.assertEqual(temas("Plattform für generative KI"), ["ia"])
        self.assertEqual(temas("KI-gestützter Assistent für Bürgeranfragen"), ["ia"])


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)
        self.perfiles = [matching.Perfil(nombre="Prueba",
                                         terminos_fuertes=["phishing"]).preparar()]

    def guardar(self, n: int, **kw) -> int:
        base = {"fuente": "oeffentlichevergabe", "id_externo": f"x:{n}",
                "objeto": "Neugestaltung Marktplatz", "organo": "Ayuntamiento"}
        base.update(kw)
        db.guardar(self.con, Licitacion(**base))
        self.con.commit()
        return self.con.execute(
            "SELECT id FROM licitaciones WHERE id_externo = ?", (f"x:{n}",)).fetchone()[0]

    def temas_de(self, lic_id: int) -> list[str]:
        return sorted(f[0] for f in self.con.execute(
            "SELECT categoria FROM categorias WHERE licitacion_id = ?", (lic_id,)))


class TestClasificacionEnLaPasada(Base):
    def test_lo_nuevo_se_clasifica_en_la_pasada_incremental(self):
        uno = self.guardar(1)
        dos = self.guardar(2, objeto="Beratung zur Cybersicherheit")
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        self.assertEqual(self.temas_de(uno), [categorias.RESTO])
        self.assertEqual(self.temas_de(dos), ["ciberseguridad"])

    def test_una_ficha_modificada_se_reclasifica_y_no_acumula(self):
        lic = self.guardar(1)
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        self.guardar(1, objeto="Erneuerung der zentralen Firewall")
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        self.assertEqual(self.temas_de(lic), ["ciberseguridad"])

    def test_lo_ya_clasificado_no_se_toca_en_la_incremental(self):
        lic = self.guardar(1)
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        # Se cambia a mano para ver si la pasada lo pisa: no debe, la ficha no ha cambiado.
        self.con.execute("UPDATE categorias SET categoria = 'ia' WHERE licitacion_id = ?",
                         (lic,))
        self.guardar(2)
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        self.assertEqual(self.temas_de(lic), ["ia"])

    def test_una_pasada_completa_lo_reescribe_todo(self):
        lic = self.guardar(1)
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        self.con.execute("UPDATE categorias SET categoria = 'ia' WHERE licitacion_id = ?",
                         (lic,))
        matching.reevaluar(self.con, self.perfiles)
        self.assertEqual(self.temas_de(lic), [categorias.RESTO])

    def test_si_solo_cambian_los_terminos_se_conservan_las_de_antes(self):
        """Clasificar es lo más caro de la pasada, y no depende de los términos."""
        igual, cambiada = self.guardar(1), self.guardar(2)
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        self.con.execute("UPDATE categorias SET categoria = 'ia'")
        self.guardar(2, objeto="Erneuerung der zentralen Firewall")
        nueva = self.guardar(3, objeto="Beratung zur Cybersicherheit")
        otros = [matching.Perfil(nombre="Prueba", terminos_fuertes=["marktplatz"]).preparar()]
        stats = matching.reevaluar(self.con, otros, incremental=True)
        self.assertTrue(stats["completa"], "los términos sí se vuelven a aplicar a todo")
        self.assertEqual(stats["creados"], 1)
        self.assertEqual(self.temas_de(igual), ["ia"], "no ha cambiado: no se recalcula")
        self.assertEqual(self.temas_de(cambiada), ["ciberseguridad"])
        self.assertEqual(self.temas_de(nueva), ["ciberseguridad"])

    def test_y_si_tambien_cambian_las_reglas_se_rehacen_todas(self):
        lic = self.guardar(1)
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        self.con.execute("UPDATE categorias SET categoria = 'ia'")
        db.escribir_preferencia(self.con, categorias.CLAVE_VERSION, "0")
        otros = [matching.Perfil(nombre="Prueba", terminos_fuertes=["smishing"]).preparar()]
        matching.reevaluar(self.con, otros, incremental=True)
        self.assertEqual(self.temas_de(lic), [categorias.RESTO])
        self.assertTrue(categorias.al_dia(self.con))

    def test_una_base_nueva_queda_al_dia_sin_otra_pasada(self):
        """La primera carga lo clasifica todo en la incremental; si no lo apuntara, el
        final de la carga repetiría el trabajo con otra pasada completa."""
        self.guardar(1)
        self.assertFalse(categorias.al_dia(self.con))
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        self.assertTrue(categorias.al_dia(self.con))


class TestCambioDeReglas(Base):
    def test_una_version_nueva_reclasifica_la_base_entera(self):
        lic = self.guardar(1, objeto="Beratung zur Cybersicherheit")
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        self.con.execute("DELETE FROM categorias")
        db.escribir_preferencia(self.con, categorias.CLAVE_VERSION, "0")
        self.con.commit()

        self.assertFalse(categorias.al_dia(self.con))
        resultado = categorias.asegurar_al_dia(self.con)
        self.assertEqual(resultado["clasificadas"], 1)
        self.assertEqual(self.temas_de(lic), ["ciberseguridad"])
        self.assertTrue(categorias.al_dia(self.con))
        self.assertIsNone(categorias.asegurar_al_dia(self.con), "no repite si ya está")

    def test_una_base_vacia_esta_al_dia(self):
        self.assertTrue(categorias.al_dia(self.con))
        self.assertIsNone(categorias.asegurar_al_dia(self.con))

    def test_borrar_una_ficha_se_lleva_su_clasificacion(self):
        lic = self.guardar(1)
        matching.reevaluar(self.con, self.perfiles, incremental=True)
        self.con.execute("DELETE FROM licitaciones WHERE id = ?", (lic,))
        self.assertEqual(self.temas_de(lic), [])


if __name__ == "__main__":
    unittest.main()
