"""Orquestación de la ingesta.

Lo que se protege aquí es que un fallo parcial no se lleve por delante lo que sí se
puede traer. La carga inicial pide varios años de golpe: con un solo `try` para todos, un
fallo en uno dejaba sin histórico a los que sí existían.
"""

import signal
import sqlite3
import tempfile
import threading
import time
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock

from radar import db, net, pipeline, progreso, vigilante
from radar.matching import Perfil
from radar.model import Licitacion
from radar.sources.oeffentlichevergabe import FuenteOeffentlicheVergabe
from radar.sources.ted import FuenteTED


class FuenteFalsa:
    """Fuente de mentira con un guion por año: licitaciones o excepción."""

    def __init__(self, nombre="falsa", guion=None):
        self.nombre = nombre
        self.guion = guion or {}
        self.anios_pedidos = []

    def historico(self, anio):
        self.anios_pedidos.append(anio)
        guion = self.guion.get(anio, 0)
        if isinstance(guion, Exception):
            raise guion
        for i in range(guion):
            yield Licitacion(fuente=self.nombre, id_externo=f"{anio}-{i}",
                             objeto=f"Concienciación {anio}-{i}", organo="Órgano")

    def incremental(self, cursor):
        return iter(())

    def cursor_nuevo(self):
        return None


class TestBackfillPorAnios(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)

    def _contar(self):
        return self.con.execute("SELECT COUNT(*) FROM licitaciones").fetchone()[0]

    def test_un_anio_sin_zip_publicado_no_es_un_error(self):
        """Un 404 en el histórico es información, no una avería: si contara como
        error, una carga inicial que fue bien acabaría diciendo «alguna fuente ha
        fallado» y el compañero pensaría que hay algo roto."""
        fuente = FuenteFalsa(guion={
            2024: 3,
            2025: net.ErrorRed("no existe", codigo=404),
            2026: 2,
        })
        resumen = pipeline.ingerir(self.con, [fuente], anios=[2024, 2025, 2026])

        self.assertIsNone(resumen["falsa"]["error"])
        self.assertEqual(resumen["falsa"]["vistos"], 5)
        self.assertEqual(self._contar(), 5)
        self.assertEqual(fuente.anios_pedidos, [2024, 2025, 2026])

    def test_un_fallo_de_verdad_no_se_lleva_los_demas_anios(self):
        """Antes, cualquier excepción salía del bucle de años y los que quedaban se
        perdían. Se sigue con ellos, pero la fuente queda marcada."""
        fuente = FuenteFalsa(guion={
            2024: 3,
            2025: net.ErrorRed("timeout tras 4 intentos"),
            2026: 2,
        })
        resumen = pipeline.ingerir(self.con, [fuente], anios=[2024, 2025, 2026])

        self.assertIn("timeout", resumen["falsa"]["error"])
        self.assertEqual(self._contar(), 5)
        self.assertEqual(fuente.anios_pedidos, [2024, 2025, 2026])

    def test_un_zip_ilegible_en_la_cache_no_se_lleva_los_demas_anios(self):
        """Pasó de verdad: iCloud vació un ZIP de la caché dejando el tamaño en el
        directorio, `zipfile` respondió BadZipFile y —al capturarse solo ErrorRed— 2025 y
        2026 se quedaron sin intentar. La fuente entera acabó con 0 fichas."""
        fuente = FuenteFalsa(guion={
            2024: zipfile.BadZipFile("File is not a zip file"),
            2025: 3,
            2026: 2,
        })
        resumen = pipeline.ingerir(self.con, [fuente], anios=[2024, 2025, 2026])

        self.assertIn("BadZipFile", resumen["falsa"]["error"])
        self.assertEqual(self._contar(), 5, "los años buenos tienen que entrar igual")
        self.assertEqual(fuente.anios_pedidos, [2024, 2025, 2026])

    def test_lo_traido_antes_del_fallo_se_conserva(self):
        """El generador puede reventar a mitad de un año; lo ya guardado se queda."""
        class MitadYFallo(FuenteFalsa):
            def historico(self, anio):
                self.anios_pedidos.append(anio)
                yield Licitacion(fuente="falsa", id_externo=f"{anio}-ok",
                                 objeto="Concienciación superviviente", organo="Órgano")
                raise net.ErrorRed("se cortó la descarga")

        resumen = pipeline.ingerir(self.con, [MitadYFallo()], anios=[2024])
        self.assertIsNotNone(resumen["falsa"]["error"])
        self.assertEqual(self._contar(), 1)

    def test_una_fuente_rota_no_impide_la_siguiente(self):
        """Comportamiento de siempre, con una prueba que faltaba: perder TED una
        mañana no debe impedir ver lo que ha publicado el Bekanntmachungsservice."""
        rota = FuenteFalsa("rota", guion={2024: net.ErrorRed("caída")})
        buena = FuenteFalsa("buena", guion={2024: 4})
        resumen = pipeline.ingerir(self.con, [rota, buena], anios=[2024])

        self.assertIsNotNone(resumen["rota"]["error"])
        self.assertIsNone(resumen["buena"]["error"])
        self.assertEqual(resumen["buena"]["vistos"], 4)


class TestCursor(unittest.TestCase):
    """Dónde se queda apuntado que ya está todo traído."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)

    def _cursor(self, **kw):
        fuente = FuenteFalsa(**kw)
        fuente.cursor_nuevo = lambda: "2026-12-20"
        pipeline.ingerir(self.con, [fuente], anios=[2025, 2026])
        fila = db.leer_cursor(self.con, "falsa")
        return fila["cursor"] if fila else None

    def test_un_historico_entero_deja_el_cursor_puesto(self):
        """Si no, la primera búsqueda diaria volvería a pedir días que ya están."""
        self.assertEqual(self._cursor(guion={2025: 1, 2026: 1}), "2026-12-20")

    def test_un_historico_con_un_hueco_no(self):
        self.assertIsNone(self._cursor(guion={2025: net.ErrorRed("se cortó"), 2026: 1}))


class TestPrimeraCarga(unittest.TestCase):
    def test_los_anios_cubren_la_ventana(self):
        hoy = date(2026, 12, 22)
        self.assertEqual(pipeline.anios_primera_carga(hoy, 2), [2026])
        self.assertEqual(pipeline.anios_primera_carga(date(2027, 1, 10), 2), [2026, 2027])
        self.assertEqual(pipeline.anios_primera_carga(hoy), [2025, 2026])
        self.assertEqual(pipeline.anios_primera_carga(date(2026, 9, 1)), [2024, 2025, 2026])


class TestPostProceso(unittest.TestCase):
    """Fusión de TED, SDA, fin por expediente y triaje heredado recorren la tabla entera:
    sin fichas nuevas ni cambiadas no pueden cambiar nada, y costaban un minuto."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)

    def _ingerir(self, fuente):
        from unittest import mock
        with mock.patch.object(db, "propagar_sda", return_value=0) as post, \
                mock.patch.object(db, "fusionar_grupos_ted",
                                  return_value={"anuncios_fusionados": 0}) as fusion:
            pipeline.ingerir(self.con, [fuente], anios=[2026])
        self.fusiones = fusion.call_count
        return post.call_count

    def test_sin_novedades_no_se_reagrupa(self):
        self.assertEqual(self._ingerir(FuenteFalsa(guion={2026: 2})), 1)
        self.assertEqual(self._ingerir(FuenteFalsa(guion={2026: 2})), 0,
                         "las mismas dos fichas otra vez")
        self.assertFalse(self.con.in_transaction)

    def test_sin_anuncios_de_ted_no_hay_nada_que_fundir(self):
        self._ingerir(FuenteFalsa(guion={2026: 2}))
        self.assertEqual(self.fusiones, 0)
        self._ingerir(FuenteFalsa("ted", guion={2026: 1}))
        self.assertEqual(self.fusiones, 1)


class TestConstruirFuentes(unittest.TestCase):
    PERFILES = [Perfil(nombre="p", terminos_fuertes=["sensibilisier"])]

    def test_por_defecto_el_servicio_aleman_y_los_vecinos(self):
        """El TED alemán no: repite lo que ya trae el Bekanntmachungsservice, así que se pide a
        mano o no se pide."""
        aleman, vecinos, *nacionales = pipeline.construir_fuentes(None, self.PERFILES)
        self.assertIsInstance(aleman, FuenteOeffentlicheVergabe)
        self.assertEqual(aleman.nombre, "oeffentlichevergabe")
        self.assertEqual(vecinos.nombre, "ted:nachbarn")
        self.assertEqual([f.nombre for f in nacionales], ["tenderned", "usp"])

    def test_ted_a_peticion(self):
        (f,) = pipeline.construir_fuentes(["ted"], self.PERFILES)
        self.assertIsInstance(f, FuenteTED)

    def test_las_opciones_de_la_etapa_llegan_al_conector(self):
        (f,) = pipeline.construir_fuentes(["oeffentlichevergabe"], self.PERFILES,
                                          opciones={"meses_atras": 2, "con_eforms": False})
        self.assertEqual((f.meses_atras, f.con_eforms), (2, False))

    def test_la_busqueda_de_cada_manana_trae_los_eforms(self):
        (f,) = pipeline.construir_fuentes(["oeffentlichevergabe"], self.PERFILES)
        self.assertTrue(f.con_eforms)

    def test_una_fuente_desconocida_se_dice_con_las_opciones(self):
        for nombre in ("placsp", "euskadi"):
            with self.subTest(nombre=nombre), self.assertRaises(ValueError) as caja:
                pipeline.construir_fuentes([nombre], self.PERFILES)
            self.assertIn("oeffentlichevergabe", str(caja.exception))


class FuenteConGuion:
    """Trae `n` fichas; antes espera a `espera` y al final avisa en `hecha`."""

    def __init__(self, nombre, n=2, espera=None, falla=None):
        self.nombre, self.n, self.espera, self.falla = nombre, n, espera, falla
        self.hecha = threading.Event()
        self.hilo = None

    def incremental(self, cursor):
        self.hilo = threading.get_ident()
        if self.espera is not None and not self.espera.wait(5):
            raise AssertionError("las fuentes van de una en una")
        for i in range(self.n):
            yield Licitacion(fuente=self.nombre, id_externo=str(i),
                             objeto=f"Concienciación {i}", organo="Órgano")
        if self.falla:
            raise self.falla
        self.hecha.set()

    def cursor_nuevo(self):
        return f"cursor-{self.nombre}"


class TestVariasFuentesALaVez(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.bd = Path(self.dir.name) / "t.db"
        self.con = db.conectar(self.bd)
        self.addCleanup(self.con.close)

    def _guardadas(self, fuente):
        return self.con.execute("SELECT COUNT(*) FROM licitaciones WHERE fuente = ?",
                                (fuente,)).fetchone()[0]

    def test_una_lenta_no_hace_esperar_a_las_demas(self):
        """USP tarda más que las otras tres juntas, y se esperaba detrás de ellas."""
        rapida = FuenteConGuion("rapida")
        lenta = FuenteConGuion("lenta", espera=rapida.hecha)
        resumen = pipeline.ingerir(self.con, [lenta, rapida])
        self.assertEqual(list(resumen), ["lenta", "rapida"], "en el orden en que se piden")
        self.assertEqual([r["nuevos"] for r in resumen.values()], [2, 2])
        self.assertNotEqual(lenta.hilo, rapida.hilo)

    def test_la_que_falla_no_se_lleva_a_las_demas(self):
        rota = FuenteConGuion("rota", falla=net.ErrorRed("caída"))
        buena = FuenteConGuion("buena", n=3)
        with self.assertLogs(pipeline.log, "ERROR"):
            resumen = pipeline.ingerir(self.con, [rota, buena])
        self.assertEqual(resumen["rota"]["error"], "ErrorRed: caída")
        self.assertIsNone(resumen["buena"]["error"])
        self.assertEqual((self._guardadas("rota"), self._guardadas("buena")), (2, 3))
        # Sin llegar al final no se apunta por dónde va: la próxima vuelve a pedirlo.
        self.assertIsNone(db.leer_cursor(self.con, "rota"))
        self.assertEqual(db.leer_cursor(self.con, "buena")["cursor"], "cursor-buena")
        ok = dict(self.con.execute("SELECT fuente, ok FROM ingest_log").fetchall())
        self.assertEqual(ok, {"rota": 0, "buena": 1})

    def test_una_ficha_que_no_se_puede_guardar_solo_corta_su_fuente(self):
        guardar = db.guardar

        def falla_una(con, lic):
            if lic.fuente == "mala" and lic.id_externo == "1":
                raise ValueError("ficha imposible")
            return guardar(con, lic)

        with mock.patch.object(db, "guardar", falla_una), \
             self.assertLogs(pipeline.log, "ERROR"):
            resumen = pipeline.ingerir(
                self.con, [FuenteConGuion("mala", n=900), FuenteConGuion("buena", n=900)])
        self.assertIn("ficha imposible", resumen["mala"]["error"])
        self.assertEqual(self._guardadas("mala"), 1)
        self.assertEqual(self._guardadas("buena"), 900)

    def test_mientras_se_espera_a_la_red_la_base_esta_libre(self):
        """Lo mismo que `test_cerrojo` comprueba con una sola fuente."""
        seguir = threading.Event()
        rapida = FuenteConGuion("rapida")
        lenta = FuenteConGuion("lenta", espera=seguir)
        libre = []

        def mirar():
            rapida.hecha.wait(5)
            limite = time.monotonic() + 4
            while time.monotonic() < limite and not libre:
                otra = sqlite3.connect(str(self.bd), timeout=0, isolation_level=None)
                try:
                    otra.execute("BEGIN IMMEDIATE")
                    if otra.execute("SELECT COUNT(*) FROM licitaciones").fetchone()[0] == 2:
                        libre.append(True)
                    otra.execute("ROLLBACK")
                except sqlite3.OperationalError:
                    pass
                finally:
                    otra.close()
                time.sleep(0.05)
            seguir.set()

        h = threading.Thread(target=mirar)
        h.start()
        pipeline.ingerir(self.con, [lenta, rapida])
        h.join()
        self.assertTrue(libre, "lo de la rápida no se guardó mientras se esperaba a la lenta")

    def test_el_atasco_corta_las_que_quedan_y_guarda_lo_demas(self):
        nunca = threading.Event()
        self.addCleanup(nunca.set)
        clavada = FuenteConGuion("clavada", espera=nunca)
        buena = FuenteConGuion("buena")
        principal = threading.get_ident()

        def avisar():
            buena.hecha.wait(5)
            time.sleep(0.6)
            signal.pthread_kill(principal, signal.SIGUSR1)

        def manejador(*_):
            raise vigilante.Atascada("sin avanzar desde hace 15m 00s")

        previo = signal.signal(signal.SIGUSR1, manejador)
        self.addCleanup(signal.signal, signal.SIGUSR1, previo)
        threading.Thread(target=avisar, daemon=True).start()
        with self.assertLogs(pipeline.log, "ERROR"):
            resumen = pipeline.ingerir(self.con, [clavada, buena])
        self.assertTrue(resumen["clavada"]["error"].startswith("atascada"))
        self.assertIsNone(resumen["buena"]["error"])
        self.assertEqual(self._guardadas("buena"), 2)

    def test_mientras_se_reagrupa_se_dice_que_se_hace(self):
        """Era medio minuto con la pantalla parada en la última fuente."""
        pasos = []
        with mock.patch.object(pipeline.progreso, "fuente", side_effect=pasos.append):
            pipeline.ingerir(self.con, [FuenteConGuion("una"), FuenteConGuion("otra")])
            self.assertEqual(pasos, [progreso.FUENTE_VORGAENGE, progreso.FUENTE_LAUFZEITEN,
                                     progreso.FUENTE_STATUS])
            self.assertTrue(set(pasos) <= set(progreso.PASOS_FINALES))
            pasos.clear()
            pipeline.ingerir(self.con, [FuenteConGuion("una"), FuenteConGuion("otra")])
            self.assertEqual(pasos, [], "sin nada nuevo no hay nada que agrupar")


class TestFrescuraSinNovedades(unittest.TestCase):
    """Buscar el anuncio más reciente en la tabla son veinte segundos en la base real."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)
        db.guardar(self.con, Licitacion(fuente="x", id_externo="1", objeto="Uno",
                                        fecha_publicacion="2026-12-20T10:00:00"))

    def _apuntar(self, frescura, error=None):
        db.cerrar_ingest(self.con, db.abrir_ingest(self.con, "x"), frescura=frescura, error=error)

    def test_vale_la_que_apunto_la_busqueda_anterior(self):
        self._apuntar("2026-12-27T12:20:05")
        self._apuntar(None, error="ErrorRed: caída")
        self.assertEqual(pipeline._ultimo_guardado(self.con, "x"), "2026-12-27T12:20:05")

    def test_detras_de_una_carga_del_historico_se_mira_en_la_tabla(self):
        self._apuntar("2026-11-01T12:00:00")
        self._apuntar(None)
        self.assertEqual(pipeline._ultimo_guardado(self.con, "x"), "2026-12-20T10:00:00")


if __name__ == "__main__":
    unittest.main()
