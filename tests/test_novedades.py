"""Las novedades que enseña la pantalla de arranque después de actualizarse.

Lo que se protege: que se sepa cuándo la aplicación acaba de cambiar de versión o se
estrena en una instalación nueva —y solo entonces—, que las notas sean las de las versiones que de verdad se han saltado, y que
lo que llega de GitHub se convierta en bloques de texto y no en HTML.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from radar import db, net, novedades


def release(tag: str, cuerpo: str = "", **kw) -> dict:
    base = {"tag_name": tag, "name": f"{tag} — Algo nuevo", "body": cuerpo,
            "published_at": "2026-10-06T13:10:41Z",
            "html_url": f"https://github.com/x/y/releases/tag/{tag}"}
    base.update(kw)
    return base


LISTA = [release("v1.8.0", "## Novedad\\n\\n- uno"), release("v1.7.0"),
         release("v1.6.0"), release("v1.5.0"),
         release("v1.9.0-rc", prerelease=True), release("v1.7.5", draft=True)]


class TestBloques(unittest.TestCase):
    def test_titulos_puntos_y_parrafos(self):
        b = novedades.bloques(
            "## Otras licitaciones\n\nUna pestaña **nueva** con\ntodo lo demás.\n\n"
            "- Ciberseguridad\n- Cloud y `hosting`\n\n### Arreglado\n1. Un fallo")
        self.assertEqual(b, [
            {"tipo": "titulo", "texto": "Otras licitaciones"},
            {"tipo": "parrafo", "texto": "Una pestaña **nueva** con todo lo demás."},
            {"tipo": "punto", "texto": "Ciberseguridad"},
            {"tipo": "punto", "texto": "Cloud y `hosting`"},
            {"tipo": "titulo", "texto": "Arreglado"},
            {"tipo": "punto", "texto": "Un fallo"},
        ])

    def test_la_linea_del_sha_no_se_ensena(self):
        b = novedades.bloques("Hola.\n\nSHA-256: `" + "a" * 64 + "`")
        self.assertEqual(b, [{"tipo": "parrafo", "texto": "Hola."}])

    def test_los_enlaces_se_quedan_en_su_texto(self):
        b = novedades.bloques("- Ver [la release](https://example.com)")
        self.assertEqual(b, [{"tipo": "punto", "texto": "Ver la release"}])

    def test_la_continuacion_sangrada_va_con_su_punto(self):
        b = novedades.bloques("- **Si usas la app**, se cambia\n  entera por la nueva.")
        self.assertEqual(b, [{"tipo": "punto",
                              "texto": "**Si usas la app**, se cambia entera por la nueva."}])

    def test_sin_notas_no_hay_bloques(self):
        self.assertEqual(novedades.bloques(""), [])
        self.assertEqual(novedades.bloques(None), [])


class TestNotas(unittest.TestCase):
    def notas(self, desde, hasta, lista=LISTA):
        with mock.patch.object(net, "descargar_json", return_value=lista):
            return novedades.notas(desde, hasta)

    def test_solo_las_versiones_saltadas_la_mas_nueva_primero(self):
        n = self.notas("1.6.0", "1.8.0")
        self.assertEqual([v["version"] for v in n["versiones"]], ["1.8.0", "1.7.0"])
        self.assertEqual(n["versiones"][0]["titulo"], "Algo nuevo")
        self.assertEqual(n["versiones"][0]["fecha"], "2026-10-06")
        self.assertIsNone(n["error"])

    def test_ni_borradores_ni_previas(self):
        n = self.notas("1.6.0", "2.0.0")
        self.assertNotIn("1.9.0-rc", [v["version"] for v in n["versiones"]])
        self.assertNotIn("1.7.5", [v["version"] for v in n["versiones"]])

    def test_sin_desde_solo_la_version_a_la_que_se_ha_llegado(self):
        n = self.notas(None, "1.7.0")
        self.assertEqual([v["version"] for v in n["versiones"]], ["1.7.0"])

    def test_se_corta_y_se_dice_cuantas_quedan(self):
        lista = [release(f"v1.{i}.0") for i in range(10)]
        with mock.patch.object(novedades, "MAXIMO_VERSIONES", 3):
            n = self.notas("1.0.0", "1.9.0", lista)
        self.assertEqual([v["version"] for v in n["versiones"]], ["1.9.0", "1.8.0", "1.7.0"])
        self.assertEqual(n["mas_antiguas"], 6)

    def test_sin_red_no_lanza_y_deja_el_enlace(self):
        with mock.patch.object(net, "descargar_json", side_effect=net.ErrorRed("caída")):
            n = novedades.notas("1.6.0", "1.8.0")
        self.assertEqual(n["versiones"], [])
        self.assertTrue(n["error"])
        self.assertTrue(n["url"].endswith("/releases"))


class TestHistorial(unittest.TestCase):
    """«Historial de versiones», al pie de la barra lateral."""

    def setUp(self):
        novedades._memoria_historial.clear()
        self.addCleanup(novedades._memoria_historial.clear)
        parche = mock.patch.object(novedades, "__version__", "1.7.0")
        parche.start()
        self.addCleanup(parche.stop)

    def historial(self, lista=LISTA, **kw):
        with mock.patch.object(net, "descargar_json", return_value=lista) as m:
            return novedades.historial(**kw), m

    def test_todas_las_publicadas_de_la_mas_nueva_a_la_mas_antigua(self):
        h, _ = self.historial()
        self.assertEqual([v["version"] for v in h["versiones"]],
                         ["1.8.0", "1.7.0", "1.6.0", "1.5.0"])
        self.assertEqual(h["versiones"][0]["titulo"], "Algo nuevo")
        self.assertEqual(h["versiones"][0]["bloques"][0]["tipo"], "titulo")

    def test_marca_la_instalada_y_las_que_faltan(self):
        h, _ = self.historial()
        por_version = {v["version"]: v for v in h["versiones"]}
        self.assertTrue(por_version["1.7.0"]["instalada"])
        self.assertTrue(por_version["1.8.0"]["sin_instalar"])
        self.assertFalse(por_version["1.6.0"]["instalada"] or por_version["1.6.0"]["sin_instalar"])
        self.assertEqual(h["version"], "1.7.0")

    def test_se_recuerda_un_rato_para_no_gastar_la_api_de_github(self):
        self.historial(ahora=1000.0)
        _, m = self.historial(ahora=1000.0 + novedades.SEGUNDOS_MEMORIA_HISTORIAL - 1)
        m.assert_not_called()
        _, m = self.historial(ahora=1000.0 + novedades.SEGUNDOS_MEMORIA_HISTORIAL + 1)
        m.assert_called_once()

    def test_sin_red_no_lanza_y_no_se_recuerda_el_fallo(self):
        with mock.patch.object(net, "descargar_json", side_effect=net.ErrorRed("caída")):
            h = novedades.historial(ahora=5.0)
        self.assertEqual(h["versiones"], [])
        self.assertTrue(h["error"])
        self.assertTrue(h["url"].endswith("/releases"))
        h, m = self.historial(ahora=6.0)
        m.assert_called_once()
        self.assertTrue(h["versiones"])


class TestRecienActualizada(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)
        for parche in (
            mock.patch.object(novedades, "__version__", "1.8.0"),
            mock.patch.object(novedades.actualizacion, "RAIZ", Path(self.dir.name)),
            mock.patch.object(novedades.actualizacion, "RESPALDO",
                              Path(self.dir.name) / "data" / "actualizacion" / "anterior"),
            mock.patch.object(novedades.actualizacion, "_resultado", return_value=None),
        ):
            parche.start()
            self.addCleanup(parche.stop)

    def test_una_version_vista_anterior_es_una_actualizacion(self):
        db.escribir_preferencia(self.con, novedades.CLAVE_VISTA, "1.6.0")
        self.assertEqual(novedades.recien_actualizada(self.con),
                         {"desde": "1.6.0", "hasta": "1.8.0"})

    def test_la_misma_version_no(self):
        db.escribir_preferencia(self.con, novedades.CLAVE_VISTA, "1.8.0")
        self.assertIsNone(novedades.recien_actualizada(self.con))

    def test_marcarla_la_da_por_vista(self):
        db.escribir_preferencia(self.con, novedades.CLAVE_VISTA, "1.6.0")
        novedades.marcar_vista(self.con)
        self.assertIsNone(novedades.recien_actualizada(self.con))

    def test_si_ya_estaba_vista_no_escribe_y_no_espera_a_la_busqueda(self):
        """La pantalla de arranque pregunta por las novedades cada vez que se abre, casi
        siempre con una búsqueda escribiendo por detrás. Si volviera a apuntar la misma
        versión, esperaría a que la búsqueda soltara la base: medido, 15 s."""
        db.escribir_preferencia(self.con, novedades.CLAVE_VISTA, "1.8.0")
        self.con.commit()
        # Otra conexión con la escritura tomada, como la de una búsqueda en marcha.
        busqueda = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(busqueda.close)
        busqueda.execute("BEGIN IMMEDIATE")
        self.addCleanup(busqueda.rollback)
        # Con la espera de 30 s de `db.conectar` la prueba tardaría medio minuto en fallar.
        self.con.execute("PRAGMA busy_timeout = 100")
        novedades.marcar_vista(self.con)  # si intentara escribir, «database is locked»
        self.assertIsNone(novedades.recien_actualizada(self.con))

    def test_una_instalacion_nueva_recibe_la_bienvenida_con_su_version(self):
        """Quien la descarga de cero ve las notas de la versión con la que empieza."""
        self.assertEqual(novedades.recien_actualizada(self.con),
                         {"desde": None, "hasta": "1.8.0", "bienvenida": True})

    def test_la_bienvenida_sale_hasta_que_se_pulsa_continuar(self):
        """Quien cierra antes de leerla la vuelve a ver; una vez vista, ya no."""
        self.assertTrue(novedades.recien_actualizada(self.con)["bienvenida"])
        self.assertTrue(novedades.recien_actualizada(self.con)["bienvenida"])
        novedades.marcar_vista(self.con)
        self.assertIsNone(novedades.recien_actualizada(self.con))

    def test_la_primera_actualizacion_se_reconoce_por_el_registro(self):
        """La base viene de una versión que todavía no apuntaba la vista: lo que dice
        que ha habido actualización es el registro del actualizador."""
        resultado = {"ok": True, "version_nueva": "v1.8.0"}
        with mock.patch.object(novedades.actualizacion, "_resultado",
                               return_value=resultado):
            self.assertEqual(novedades.recien_actualizada(self.con),
                             {"desde": None, "hasta": "1.8.0"})

    def test_y_en_la_copia_de_trabajo_se_sabe_desde_cual(self):
        anterior = Path(self.dir.name) / "radar.anterior"
        anterior.mkdir()
        (anterior / "__init__.py").write_text('"""x"""\n\n__version__ = "1.6.0"\n')
        resultado = {"ok": True, "version_nueva": "1.8.0"}
        with mock.patch.object(novedades.actualizacion, "_resultado",
                               return_value=resultado):
            self.assertEqual(novedades.recien_actualizada(self.con)["desde"], "1.6.0")

    def test_aunque_el_respaldo_ya_se_haya_borrado(self):
        """El respaldo se borra en cuanto la versión nueva arranca, antes de que la
        pantalla pregunte: lo que queda es lo que se apuntó al borrarlo."""
        db.escribir_preferencia(self.con, novedades.actualizacion.CLAVE_VERSION_ANTERIOR,
                                "1.6.0")
        resultado = {"ok": True, "version_nueva": "1.8.0"}
        with mock.patch.object(novedades.actualizacion, "_resultado",
                               return_value=resultado):
            self.assertEqual(novedades.recien_actualizada(self.con)["desde"], "1.6.0")

    def test_un_registro_de_otra_version_o_fallido_no_es_una_actualizacion(self):
        """Sin versión vista, lo que no es una actualización a esta es la bienvenida. El
        «sin cambios» es justo lo que deja la primera apertura de una instalación nueva,
        que también pregunta a GitHub."""
        for resultado in ({"ok": True, "version_nueva": "1.7.0"},
                          {"ok": False, "version_nueva": "1.8.0"},
                          {"ok": True, "sin_cambios": True, "version_nueva": "1.8.0"}):
            with self.subTest(resultado=resultado), \
                 mock.patch.object(novedades.actualizacion, "_resultado",
                                   return_value=resultado):
                self.assertTrue(novedades.recien_actualizada(self.con).get("bienvenida"))


if __name__ == "__main__":
    unittest.main()
