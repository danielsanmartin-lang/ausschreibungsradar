"""La lista de términos del equipo: llega a todos y no le quita nada a nadie.

Lo que no puede pasar es lo que el actualizador lleva prometiendo desde el principio
(ver `radar/actualizacion.py`): que una versión nueva le borre a un compañero los
términos que ha afinado él. Lo que sí tiene que pasar es que los nuevos lleguen a todos
sin hacer nada, también a quien ha cambiado los suyos.
"""

import json
import tempfile
import unittest
from pathlib import Path

from radar import matching, perfiles_equipo
from radar.perfiles_equipo import ACTUALIZADO, CREADO, FUNDIDO, Sincronizador


def lista(*terminos: str, **campos) -> str:
    perfil = {
        "nombre": "Concienciación",
        "activo": True,
        "terminos_fuertes": list(terminos),
        "terminos_debiles": ["formacion"],
        "contexto_requerido": ["ciberseguridad"],
        **campos,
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
        self.partida = raiz / "codigo" / "plantilla-vieja.json"
        self.perfiles = raiz / "datos" / "suchprofile.json"
        self.anterior = raiz / "datos" / "suchprofile.vorherige.json"
        self.plantilla.write_text(lista("plantilla"), encoding="utf-8")
        self.partida.write_text(lista("phishing", "viejo"), encoding="utf-8")
        self.equipo.write_text(lista("phishing", "viejo", "v1"), encoding="utf-8")

    def sinc(self, recibe=True) -> Sincronizador:
        return Sincronizador(perfiles=self.perfiles, equipo=self.equipo,
                             plantilla=self.plantilla, partida=self.partida, recibe=recibe)

    def mios(self) -> str:
        return self.perfiles.read_text(encoding="utf-8")

    def perfil(self, n: int = 0) -> dict:
        return matching.documento_interno(json.loads(self.mios()))["perfiles"][n]


class TestQuienNoHaTocadoNada(Base):
    def test_sin_terminos_empieza_con_los_del_equipo(self):
        self.assertEqual(self.sinc().sincronizar(), CREADO)
        self.assertEqual(self.mios(), self.equipo.read_text(encoding="utf-8"))

    def test_con_la_plantilla_recibe_los_del_equipo(self):
        """La de su versión o la de antes: ninguna de las dos es suya."""
        for plantilla in (self.plantilla, self.partida):
            with self.subTest(plantilla.name):
                self.sinc().base.unlink(missing_ok=True)
                self.perfiles.write_text(plantilla.read_text(encoding="utf-8"), encoding="utf-8")
                self.assertEqual(self.sinc().sincronizar(), ACTUALIZADO)
                self.assertEqual(self.mios(), self.equipo.read_text(encoding="utf-8"))

    def test_una_lista_nueva_sustituye_a_la_anterior_del_equipo(self):
        self.sinc().sincronizar()
        self.equipo.write_text(lista("phishing", "v2"), encoding="utf-8")
        self.assertEqual(self.sinc().sincronizar(), ACTUALIZADO)
        self.assertEqual(self.mios(), lista("phishing", "v2"))
        self.assertEqual(self.anterior.read_text(encoding="utf-8"),
                         lista("phishing", "viejo", "v1"), "la de antes queda guardada al lado")

    def test_sin_lista_nueva_no_se_toca_nada(self):
        self.sinc().sincronizar()
        self.assertIsNone(self.sinc().sincronizar())


class TestQuienHaCambiadoLosSuyos(Base):
    def test_recibe_los_nuevos_y_conserva_los_suyos(self):
        suyos = lista("phishing", "viejo", "mio")
        self.perfiles.write_text(suyos, encoding="utf-8")
        self.assertEqual(self.sinc().sincronizar(), FUNDIDO)
        self.assertEqual(self.perfil()["terminos_fuertes"], ["phishing", "viejo", "mio", "v1"])
        self.assertEqual(self.anterior.read_text(encoding="utf-8"), suyos)
        self.assertIsNone(self.sinc().sincronizar(), "una vez por lista")

    def test_lo_que_ha_quitado_no_vuelve(self):
        """Ni en esta lista ni en la siguiente."""
        self.perfiles.write_text(lista("phishing", "mio"), encoding="utf-8")
        self.sinc().sincronizar()
        self.assertEqual(self.perfil()["terminos_fuertes"], ["phishing", "mio", "v1"])
        self.perfiles.write_text(lista("phishing", "mio"), encoding="utf-8")   # quita también v1
        self.equipo.write_text(lista("phishing", "viejo", "v1", "v2"), encoding="utf-8")
        self.assertEqual(self.sinc().sincronizar(), FUNDIDO)
        self.assertEqual(self.perfil()["terminos_fuertes"], ["phishing", "mio", "v2"])

    def test_lo_que_retira_el_equipo_se_le_retira_y_lo_suyo_no(self):
        """«kritis» metía parques de bomberos en la bandeja: quitarlo de la lista y dejarlo
        en la de quien la hubiera cambiado sería arreglarlo solo a medias."""
        self.perfiles.write_text(lista("phishing", "viejo", "mio"), encoding="utf-8")
        self.equipo.write_text(lista("phishing", "v1"), encoding="utf-8")
        self.sinc().sincronizar()
        self.assertEqual(self.perfil()["terminos_fuertes"], ["phishing", "mio", "v1"])

    def test_sus_filtros_no_se_tocan(self):
        self.perfiles.write_text(lista("phishing", activo=False, importe_minimo=5000,
                                       bundesland=["Bayern"]), encoding="utf-8")
        self.equipo.write_text(lista("phishing", "v1", bundesland=["Hessen"]), encoding="utf-8")
        otro = json.loads(self.mios())
        otro["perfiles"].append({"nombre": "Suyo", "terminos_fuertes": ["dmarc"]})
        self.perfiles.write_text(json.dumps(otro), encoding="utf-8")
        self.assertEqual(self.sinc().sincronizar(), FUNDIDO)
        p = self.perfil()
        self.assertEqual((p["activo"], p["importe_minimo"], p["bundesland"]),
                         (False, 5000, ["Bayern"]))
        self.assertIn("v1", p["terminos_fuertes"])
        self.assertEqual(self.perfil(1)["nombre"], "Suyo")

    def test_un_perfil_con_otro_nombre_tambien_los_recibe(self):
        self.perfiles.write_text(lista("phishing", "viejo", nombre="Lo mío"), encoding="utf-8")
        self.sinc().sincronizar()
        self.assertEqual(self.perfil()["nombre"], "Lo mío")
        self.assertIn("v1", self.perfil()["terminos_fuertes"])
        self.assertEqual(len(json.loads(self.mios())["profile"]), 1)

    def test_un_perfil_nuevo_del_equipo_llega_y_uno_borrado_no_vuelve(self):
        def con(*nombres):
            return json.dumps({"perfiles": [{"nombre": n, "terminos_fuertes": [n.lower()]}
                                            for n in nombres]})
        self.partida.write_text(con("A", "B"), encoding="utf-8")
        self.perfiles.write_text(con("A"), encoding="utf-8")
        self.equipo.write_text(con("A", "B", "C"), encoding="utf-8")
        self.sinc().sincronizar()
        self.assertEqual([p["name"] for p in json.loads(self.mios())["profile"]], ["A", "C"])

    def test_un_fichero_roto_no_se_toca(self):
        self.perfiles.write_text('{"perfiles": [', encoding="utf-8")
        with self.assertLogs("radar.perfiles_equipo", level="WARNING"):
            self.assertIsNone(self.sinc().sincronizar())
        self.assertEqual(self.mios(), '{"perfiles": [')


class TestLaDeVerdad(unittest.TestCase):
    """Con los ficheros que se publican: quien viene de la 2.18.0 y cambió los suyos."""

    def test_quien_viene_de_la_2_18_recibe_todos_los_nuevos(self):
        from radar import rutas

        def de(ruta):
            return matching.documento_interno(
                json.loads(Path(ruta).read_text(encoding="utf-8")))["perfiles"]
        partida, equipo = de(perfiles_equipo.PLANTILLA_DE_PARTIDA), de(rutas.PERFILES_EQUIPO)
        suyos = de(perfiles_equipo.PLANTILLA_DE_PARTIDA)
        quitado = suyos[0]["terminos_fuertes"].pop(0)
        suyos[0]["terminos_fuertes"].append("lo suyo")
        fundidos = {p["nombre"]: p for p in perfiles_equipo.fundir(suyos, equipo, partida)}
        for p in equipo:
            for campo in perfiles_equipo.LISTAS:
                faltan = set(p.get(campo) or ()) - set(fundidos[p["nombre"]].get(campo) or ())
                self.assertLessEqual(faltan, {quitado}, (p["nombre"], campo))
        primero = fundidos[suyos[0]["nombre"]]["terminos_fuertes"]
        self.assertIn("lo suyo", primero)
        self.assertNotIn(quitado, primero)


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
        self.assertEqual(self.equipo.read_text(encoding="utf-8"), lista("phishing", "viejo", "v1"))


class TestLaListaDelRepositorio(unittest.TestCase):
    def test_es_valida(self):
        """La que viaja en la próxima versión: si estuviera rota no llegaría a nadie."""
        from radar import rutas

        if not rutas.PERFILES_EQUIPO.exists():
            self.skipTest("todavía no hay lista de equipo")
        self.assertTrue(Sincronizador._valida(rutas.PERFILES_EQUIPO.read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
