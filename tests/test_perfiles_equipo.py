"""La lista de términos del equipo: llega a todos y no pisa a nadie.

Lo que no puede pasar es lo que el actualizador lleva prometiendo desde el principio
(ver `radar/actualizacion.py`): que una versión nueva le borre a un compañero los
términos que ha afinado él. Lo que sí tiene que pasar es que quien no los ha tocado
reciba los buenos sin hacer nada.
"""

import json
import tempfile
import unittest
from pathlib import Path

from radar import perfiles_equipo
from radar.perfiles_equipo import ACTUALIZADO, CREADO, PENDIENTE, Sincronizador


def lista(*terminos: str) -> str:
    perfil = {
        "nombre": "Concienciación",
        "activo": True,
        "terminos_fuertes": list(terminos),
        "terminos_debiles": ["formacion"],
        "contexto_requerido": ["ciberseguridad"],
    }
    return json.dumps({"perfiles": [perfil]}, ensure_ascii=False, indent=2) + "\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        raiz = Path(self.dir.name)
        (raiz / "codigo").mkdir()
        (raiz / "datos").mkdir()
        self.equipo = raiz / "codigo" / "suchprofile.team.json"
        self.plantilla = raiz / "codigo" / "suchprofile.beispiel.json"
        self.perfiles = raiz / "datos" / "suchprofile.json"
        self.plantilla.write_text(lista("plantilla"), encoding="utf-8")
        self.equipo.write_text(lista("phishing", "v1"), encoding="utf-8")

    def sinc(self, recibe=True) -> Sincronizador:
        return Sincronizador(perfiles=self.perfiles, equipo=self.equipo,
                             plantilla=self.plantilla, recibe=recibe)

    def mios(self) -> str:
        return self.perfiles.read_text(encoding="utf-8")


class TestQuienNoHaTocadoNada(Base):
    def test_sin_terminos_empieza_con_los_del_equipo(self):
        self.assertEqual(self.sinc().sincronizar(), CREADO)
        self.assertEqual(self.mios(), lista("phishing", "v1"))

    def test_con_la_plantilla_recibe_los_del_equipo(self):
        """Es el compañero que instaló una versión de antes: la plantilla no es suya."""
        self.perfiles.write_text(lista("plantilla"), encoding="utf-8")
        self.assertEqual(self.sinc().sincronizar(), ACTUALIZADO)
        self.assertEqual(self.mios(), lista("phishing", "v1"))

    def test_una_lista_nueva_sustituye_a_la_anterior_del_equipo(self):
        self.sinc().sincronizar()
        self.equipo.write_text(lista("phishing", "v2"), encoding="utf-8")
        self.assertEqual(self.sinc().sincronizar(), ACTUALIZADO)
        self.assertEqual(self.mios(), lista("phishing", "v2"))
        self.assertEqual(
            (self.perfiles.parent / "suchprofile.vorherige.json").read_text(encoding="utf-8"),
            lista("phishing", "v1"), "la de antes queda guardada al lado")

    def test_sin_lista_nueva_no_se_toca_nada(self):
        self.sinc().sincronizar()
        self.assertIsNone(self.sinc().sincronizar())


class TestQuienHaCambiadoLosSuyos(Base):
    def setUp(self):
        super().setUp()
        self.sinc().sincronizar()
        self.perfiles.write_text(lista("phishing", "v1", "mio"), encoding="utf-8")
        self.equipo.write_text(lista("phishing", "v2"), encoding="utf-8")

    def test_no_se_le_pisan(self):
        self.assertEqual(self.sinc().sincronizar(), PENDIENTE)
        self.assertEqual(self.mios(), lista("phishing", "v1", "mio"))

    def test_si_los_usa_recibe_los_del_equipo(self):
        self.assertTrue(self.sinc().aplicar())
        self.assertEqual(self.mios(), lista("phishing", "v2"))
        self.assertIsNone(self.sinc().situacion())

    def test_si_se_queda_los_suyos_no_se_le_vuelve_a_preguntar(self):
        self.assertTrue(self.sinc().descartar())
        self.assertIsNone(self.sinc().situacion())
        self.assertEqual(self.mios(), lista("phishing", "v1", "mio"))
        # Hasta la siguiente lista, que sí se le pregunta.
        self.equipo.write_text(lista("phishing", "v3"), encoding="utf-8")
        self.assertEqual(self.sinc().situacion(), PENDIENTE)


class TestLoQueNoRecibe(Base):
    def test_la_copia_de_trabajo_no_recibe(self):
        """En el repositorio, `suchprofile.json` es el original de quien mantiene la lista."""
        self.perfiles.write_text(lista("plantilla"), encoding="utf-8")
        self.assertIsNone(self.sinc(recibe=False).sincronizar())
        self.assertEqual(self.mios(), lista("plantilla"))

    def test_una_lista_del_equipo_rota_no_se_aplica(self):
        self.perfiles.write_text(lista("plantilla"), encoding="utf-8")
        self.equipo.write_text('{"perfiles": [', encoding="utf-8")
        with self.assertLogs("radar.perfiles_equipo", level="WARNING"):
            self.assertIsNone(self.sinc().sincronizar())
        self.assertEqual(self.mios(), lista("plantilla"))


class TestCompartir(Base):
    def test_copia_tus_terminos_a_la_lista_del_equipo(self):
        self.perfiles.write_text(lista("phishing", "nuevo"), encoding="utf-8")
        self.assertTrue(perfiles_equipo.compartir(self.perfiles, self.equipo))
        self.assertEqual(self.equipo.read_text(encoding="utf-8"), lista("phishing", "nuevo"))
        self.assertFalse(perfiles_equipo.compartir(self.perfiles, self.equipo),
                         "la segunda vez no hay nada que compartir")

    def test_no_comparte_una_lista_rota(self):
        self.perfiles.write_text('{"perfiles": []}', encoding="utf-8")
        with self.assertLogs("radar.perfiles_equipo", level="WARNING"), \
             self.assertRaises(ValueError):
            perfiles_equipo.compartir(self.perfiles, self.equipo)
        self.assertEqual(self.equipo.read_text(encoding="utf-8"), lista("phishing", "v1"))


class TestLaListaDelRepositorio(unittest.TestCase):
    def test_es_valida(self):
        """La que viaja en la próxima versión: si estuviera rota no llegaría a nadie."""
        from radar import rutas

        if not rutas.PERFILES_EQUIPO.exists():
            self.skipTest("todavía no hay lista de equipo")
        self.assertTrue(Sincronizador._valida(rutas.PERFILES_EQUIPO.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
