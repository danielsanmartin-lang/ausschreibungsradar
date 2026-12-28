"""TenderNed y el portal austriaco (USP): lo que no llega a TED.

Lo que se protege:

- De TenderNed solo entra lo nacional, y con su estado, su plazo y sus palabras clave.
- Los dos formatos de ficha del USP se leen, y el ganador no se inventa.
- Lo que está también en TED acaba en el mismo expediente, con su triaje; dos contratos
  distintos con el mismo título, no.
- La primera búsqueda trae dos años, la siguiente unos días, y cambiar los términos vuelve a
  pedir los dos años. Una ficha retirada no tumba la búsqueda; un formato nuevo, sí.

Los fixtures son fichas reales, recortadas y sin correos, teléfonos ni nombres de contacto.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from radar import consultas, db, matching, net, paises, pipeline
from radar.model import ESTADO_ADJUDICADA, ESTADO_PREVIO, ESTADO_PUBLICADA, ESTADO_RESUELTA, Licitacion
from radar.sources import tenderned, usp

FIXTURES = Path(__file__).parent / "fixtures"
CONSULTA, LICITACION, ADJUDICACION = json.loads(
    (FIXTURES / "tenderned.json").read_text(encoding="utf-8"))["publicaties"]
KERNDATEN = (FIXTURES / "usp_kerndaten.html").read_text(encoding="utf-8")
EFORMS = (FIXTURES / "usp_eforms.html").read_text(encoding="utf-8")
SIN_NUMEROS = (FIXTURES / "usp_eforms_ohne_nummern.html").read_text(encoding="utf-8")


class TestTenderNed(unittest.TestCase):
    def test_una_consulta_de_mercado(self):
        lic = tenderned.parsear(CONSULTA)
        self.assertEqual((lic.fuente, lic.land, lic.estado), ("tenderned", "NL", ESTADO_PREVIO))
        self.assertEqual(lic.organo, "Veiligheidsregio Kennemerland")
        self.assertEqual(lic.fecha_limite_presentacion, "2026-09-25T23:59:59")
        self.assertEqual(lic.cpv, ["80500000", "72222300"])
        self.assertEqual(lic.url_detalle, "https://www.tenderned.nl/aankondigingen/overzicht/438178")
        self.assertIn("phishing", lic.texto_reglas.lower(), "las palabras clave van a las reglas")

    def test_la_licitacion_y_su_adjudicacion_son_un_expediente(self):
        abierta, cerrada = tenderned.parsear(LICITACION), tenderned.parsear(ADJUDICACION)
        self.assertEqual((abierta.estado, cerrada.estado), (ESTADO_PUBLICADA, ESTADO_ADJUDICADA))
        self.assertEqual(abierta.clave_grupo, cerrada.clave_grupo)
        self.assertEqual(abierta.procedimiento, "Offenes Verfahren")
        self.assertIsNone(cerrada.fecha_limite_presentacion)

    def test_terminada_antes_de_tiempo(self):
        self.assertEqual(tenderned.parsear({**LICITACION, "isVroegtijdigBeeindigd": True}).estado,
                         ESTADO_RESUELTA)

    def test_sin_titulo_no_hay_ficha(self):
        self.assertIsNone(tenderned.parsear({"publicatieId": 1}))

    def test_las_palabras_van_juntas_y_las_frases_de_una_en_una(self):
        f = tenderned.FuenteTenderNed([])
        f.terminos = ["phishing", "dmarc", "it-beveiliging", "veilig mailen"]
        self.assertEqual(f._consultas(), ["phishing dmarc", '"it-beveiliging"', '"veilig mailen"'])

    def test_busca_tambien_en_neerlandes(self):
        self.assertIn("informatiebeveiliging",
                      tenderned.FuenteTenderNed(["informationssicherheit"]).terminos)

    def test_solo_lo_nacional_y_todas_las_paginas(self):
        paginas = [{"content": [{"publicatieId": 1, "europees": False},
                                {"publicatieId": 2, "europees": True}], "totalPages": 2},
                   {"content": [{"publicatieId": 3, "europees": False}], "totalPages": 2}]
        f = tenderned.FuenteTenderNed([])
        f.terminos = ["phishing"]
        with mock.patch.object(net, "descargar_json", side_effect=paginas) as red:
            self.assertEqual(list(f._buscar(date(2026, 1, 1), date(2026, 2, 1))), ["1", "3"])
        self.assertEqual(red.call_count, 2)


class TestUSP(unittest.TestCase):
    def test_los_kerndaten(self):
        lic = usp.parsear_kerndaten("k1", KERNDATEN, "2025-10-08")
        self.assertEqual((lic.fuente, lic.land, lic.estado), ("usp", "AT", ESTADO_ADJUDICADA))
        self.assertEqual((lic.adjudicatario, lic.importe_adjudicacion), ("SoSafe SE", 69_586.08))
        self.assertEqual((lic.expediente, lic.cpv, lic.num_ofertas), ("2025_119", ["48931000"], 3))
        self.assertEqual(lic.procedimiento, "Direktauftrag")
        self.assertEqual(lic.fecha_formalizacion, "2025-10-08T00:00:00")
        self.assertIn("tender-detail?object=k1", lic.url_detalle)

    def test_el_eforms(self):
        lic = usp.parsear_eforms("e1", EFORMS, "2026-12-17")
        self.assertEqual((lic.estado, lic.adjudicatario, lic.importe_adjudicacion),
                         (ESTADO_ADJUDICADA, "SoSafe", 123_288.34))
        self.assertEqual(lic.id_procedimiento, "f362b28d-4b9a-400c-a151-f6bb58c7f2c2")
        self.assertEqual((lic.nuts, lic.lugar), ("AT130", "Wien"))
        self.assertIn("notice-detail?object=e1", lic.url_detalle)

    def test_las_etiquetas_de_la_otra_version_del_formulario(self):
        lic = usp.parsear_eforms("e2", SIN_NUMEROS, "2026-10-06")
        self.assertEqual((lic.organo, lic.adjudicatario),
                         ("Oö. Landes-Feuerwehrverband", "Kontron Technologies GmbH"))

    def test_un_ganador_que_no_se_puede_saber_no_se_inventa(self):
        campos = [("", "Bieter", "ORG-7")] + [
            ("Organisationen", "Offizielle Bezeichnung", n) for n in ("Stadt", "Eine", "Andere")]
        self.assertEqual(usp._ganadores(campos, ["Stadt (ORG-1234)"]), [])
        self.assertEqual(usp._ganadores(campos[:3], ["Stadt (ORG-1234)"]), ["Eine"])

    def test_dos_ganadores_por_su_numero(self):
        campos = [("", "Bieter", "ORG-0003"), ("", "Bieter", "ORG-0002")] + [
            ("Organisationen", "Offizielle Bezeichnung", n) for n in ("Stadt", "Eine", "Andere")]
        self.assertEqual(usp._ganadores(campos, ["Stadt (ORG-0001)"]), ["Andere", "Eine"])

    def test_fechas_e_importes(self):
        self.assertEqual(usp._fecha("27.11.2025, 11:00 Uhr UTC+01:00"), "2025-11-27T11:00:00")
        self.assertEqual(usp._fecha("31.12.2028, 00:00 Uhr UTC+01:00"), "2028-12-31")
        self.assertEqual(usp._fecha("2026-12-15+01:00"), "2026-12-15")
        self.assertIsNone(usp._fecha("offen"))
        self.assertEqual(usp._importe("1.234.567,89 €"), 1_234_567.89)
        self.assertEqual(usp._importe("123288.34"), 123_288.34)

    def test_una_pagina_que_no_es_una_ficha(self):
        for leer in (usp.parsear_kerndaten, usp.parsear_eforms):
            self.assertIsNone(leer("x", "<html><body><h1>Fehler</h1></body></html>", None))

    def test_cada_ficha_por_su_ruta(self):
        f = usp.FuenteUSP(["phishing"])
        with mock.patch.object(net, "descargar", return_value=(b"", {}, 200)) as red:
            f._ficha("k", ["t", "o", "2025-10-08", None, "k", False])
            f._ficha("e", ["t", "o", "2026-12-17", None, "e", True])
        rutas = [urlsplit(c.args[0]).path.rsplit("/", 1)[1] for c in red.call_args_list]
        self.assertEqual(rutas, ["tender-detail", "notice-detail"])

    def test_todas_las_paginas_y_sin_atosigar(self):
        fila = lambda ide: ["t", "o", "2026-01-01", None, ide, True]
        respuestas = [{"recordsFiltered": 101, "data": [fila("a")]},
                      {"recordsFiltered": 101, "data": [fila("b")]},
                      {"recordsFiltered": 1, "data": [fila("a")]}]
        with mock.patch.object(net, "descargar_json", side_effect=respuestas) as red, \
                mock.patch.object(usp.time, "sleep") as dormir:
            r = usp.FuenteUSP(["phishing", "dmarc"])._buscar(date(2026, 1, 1), date(2026, 2, 1))
        self.assertEqual(list(r), ["a", "b"])
        self.assertEqual([c.args[0] for c in dormir.call_args_list], [0.5, 1.0])
        self.assertEqual([parse_qs(urlsplit(c.args[0]).query)["start"] for c in red.call_args_list],
                         [["0"], ["100"], ["0"]])


class FuenteDePrueba(usp.FuentePorTerminos):
    nombre, titulo = "prueba", "Test"

    def __init__(self, *a, fichas=None, **k):
        super().__init__(*a, **k)
        self.pedido, self.fichas = [], fichas or {}

    def _buscar(self, desde, hasta):
        self.pedido.append((desde, hasta))
        return self.fichas

    def _ficha(self, ide, resumen):
        if isinstance(resumen, Exception):
            raise resumen
        return resumen


class TestCuandoSePregunta(unittest.TestCase):
    HOY = date(2026, 12, 23)

    def fuente(self, terminos=("phishing",), **k):
        return FuenteDePrueba(list(terminos), hoy=self.HOY, **k)

    def test_la_primera_dos_anios_y_despues_unos_dias(self):
        f = self.fuente()
        list(f.incremental(None))
        self.assertEqual(f.pedido, [(date(2025, 1, 1), self.HOY)])
        g = self.fuente()
        list(g.incremental(f.cursor_nuevo()))
        self.assertEqual(g.pedido, [(date(2026, 12, 20), self.HOY)])

    def test_cambiar_los_terminos_vuelve_a_pedirlo_todo(self):
        f = self.fuente()
        list(f.incremental(None))
        g = self.fuente(["phishing", "dmarc"])
        list(g.incremental(f.cursor_nuevo()))
        self.assertEqual(g.pedido[0][0], date(2025, 1, 1))

    def test_la_carga_inicial_pregunta_una_vez_por_los_tres_anios(self):
        f = self.fuente(meses_atras=24)
        for anio in (2024, 2025, 2026):
            list(f.historico(anio))
        self.assertEqual(f.pedido, [(date(2025, 1, 1), self.HOY)])
        self.assertTrue(f.cursor_nuevo())

    def test_dos_meses_no_son_todo(self):
        f = self.fuente(meses_atras=2)
        list(f.historico(2026))
        self.assertEqual(f.pedido[0][0], date(2026, 11, 1))
        self.assertIsNone(f.cursor_nuevo())

    def test_un_anio_pedido_a_mano(self):
        f = self.fuente()
        list(f.historico(2023))
        self.assertEqual(f.pedido, [(date(2023, 1, 1), date(2023, 12, 31))])

    def test_sin_terminos_no_se_pregunta(self):
        f = self.fuente([])
        self.assertEqual(list(f.incremental(None)), [])
        self.assertEqual(f.pedido, [])

    def test_una_ficha_retirada_no_tumba_la_busqueda(self):
        f = self.fuente(fichas={"a": net.ErrorRed("x", codigo=404), "b": "ficha"})
        self.assertEqual(list(f.incremental(None)), ["ficha"])

    def test_un_fallo_de_red_si_y_el_cursor_no_avanza(self):
        f = self.fuente(fichas={"a": net.ErrorRed("x", codigo=500)})
        with self.assertRaises(net.ErrorRed):
            list(f.incremental(None))
        self.assertIsNone(f.cursor_nuevo())

    def test_un_formato_nuevo_es_un_error(self):
        f = self.fuente(fichas={str(n): None for n in range(8)})
        with self.assertRaises(ValueError):
            list(f.incremental(None))
        self.assertIsNone(f.cursor_nuevo())
        g = self.fuente(fichas={"a": None, "b": "ficha"})
        self.assertEqual(list(g.incremental(None)), ["ficha"], "una suelta no")


class TestCuantoLleva(unittest.TestCase):
    """De aquí sale el tiempo restante: ninguna de estas dice cuánto pesa lo que manda."""

    def test_las_busquedas_y_despues_las_fichas(self):
        fila = lambda ide: ["t", "o", "2026-01-01", None, ide, True]
        respuestas = [{"recordsFiltered": 2, "data": [fila("a"), fila("b")]},
                      {"recordsFiltered": 0, "data": []}]
        f = usp.FuenteUSP(["phishing", "dmarc"], hoy=date(2026, 12, 23))
        with mock.patch.object(net, "descargar_json", side_effect=respuestas), \
                mock.patch.object(usp.time, "sleep"), \
                mock.patch.object(f, "_ficha", return_value="ficha"), \
                mock.patch.object(usp.progreso, "avance") as avance:
            list(f.incremental(None))
        partes = [c.args[0] / c.args[1] for c in avance.call_args_list]
        self.assertEqual(partes[0], 0)
        self.assertEqual(partes, sorted(partes), "la barra no puede ir hacia atrás")
        self.assertEqual(len(partes), 4, "dos búsquedas y dos fichas")
        self.assertLess(partes[-1], 1, "la última ficha todavía se está pidiendo")


class TestMismoExpedienteQueTed(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)

    def alta(self, fuente, ide, **campos) -> int:
        base = dict(land="AT", organo="Land Wien", objeto="Security Awareness Training",
                    fecha_publicacion="2026-03-01")
        db.guardar(self.con, Licitacion(fuente=fuente, id_externo=ide, **{**base, **campos}))
        return self.con.execute("SELECT id FROM licitaciones WHERE fuente = ? AND id_externo = ?",
                                (fuente, ide)).fetchone()[0]

    def ted(self, ide="100-2026", **campos) -> int:
        return self.alta(paises.FUENTE_VECINOS, ide, **{"id_procedimiento": f"uuid-{ide}", **campos})

    def juntos(self, a, b) -> bool:
        return self.clave(a) == self.clave(b)

    def clave(self, ide):
        return self.con.execute("SELECT clave_grupo FROM licitaciones WHERE id = ?",
                                (ide,)).fetchone()[0]

    def test_por_el_numero_de_ted(self):
        t = self.ted(land="NL", organo="Otro nombre", objeto="Otro título")
        n = self.alta("tenderned", "1", land="NL", id_procedimiento="tenderned-9",
                      raw={"ted": "100-2026"})
        self.assertEqual(db.unir_nacionales_con_ted(self.con), 1)
        self.assertTrue(self.juntos(t, n))
        self.assertEqual(db.unir_nacionales_con_ted(self.con), 0, "la segunda vez no hay nada")

    def test_por_el_identificador_aunque_el_comprador_se_escriba_distinto(self):
        t = self.ted(organo="Stadt Wien")
        u = self.alta("usp", "1", organo="Magistrat Wien", objeto="Otro", id_procedimiento="UUID-100-2026")
        db.unir_nacionales_con_ted(self.con)
        self.assertTrue(self.juntos(t, u))

    def test_por_comprador_y_titulo(self):
        t = self.ted(organo="LAND  WIEN", objeto="Security-Awareness-Training")
        u = self.alta("usp", "1", id_procedimiento="kd 1")
        db.unir_nacionales_con_ted(self.con)
        self.assertTrue(self.juntos(t, u))

    def test_lo_que_solo_se_parece_no_se_une(self):
        self.ted()
        for caso, campos in {"otro comprador": dict(organo="Land Tirol"),
                             "otro país": dict(land="NL"),
                             "otro título": dict(objeto="Security Awareness Training 2"),
                             "el contrato siguiente": dict(fecha_publicacion="2029-03-01")}.items():
            with self.subTest(caso):
                self.alta("usp", caso, id_procedimiento=f"kd {caso}", **campos)
                self.assertEqual(db.unir_nacionales_con_ted(self.con), 0)

    def test_si_encajan_dos_no_se_elige(self):
        self.ted("100-2026")
        self.ted("200-2026")
        self.alta("usp", "1", id_procedimiento="kd 1")
        self.assertEqual(db.unir_nacionales_con_ted(self.con), 0)

    def test_lo_descartado_no_vuelve_cuando_ted_llega_despues(self):
        u = self.alta("usp", "1", id_procedimiento="kd 1")
        self.con.execute("INSERT INTO revisiones (licitacion_id, estado, actualizado_en)"
                         " VALUES (?, 'descartado', ?)", (u, db.ahora()))
        t = self.ted()
        db.unir_nacionales_con_ted(self.con)
        db.propagar_revisiones_en_grupos(self.con)
        self.assertEqual(self.con.execute("SELECT estado FROM revisiones WHERE licitacion_id = ?",
                                          (t,)).fetchone()[0], "descartado")

    def test_y_lo_hace_la_busqueda(self):
        class Fuente:
            def __init__(self, nombre, lic):
                self.nombre, self.lic = nombre, lic

            def incremental(self, cursor):
                yield self.lic

            def cursor_nuevo(self):
                return None
        lic = dict(land="AT", organo="Land Wien", objeto="Phishing", fecha_publicacion="2026-03-01")
        pipeline.ingerir(self.con, [
            Fuente("ted:nachbarn", Licitacion(fuente="ted:nachbarn", id_externo="1-2026",
                                              id_procedimiento="u", **lic)),
            Fuente("usp", Licitacion(fuente="usp", id_externo="1", id_procedimiento="kd", **lic))])
        self.assertEqual(self.con.execute(
            "SELECT COUNT(DISTINCT clave_grupo) FROM licitaciones").fetchone()[0], 1)


class TestEnLaAplicacion(unittest.TestCase):
    def test_vienen_activadas_y_despues_de_ted(self):
        self.assertEqual(pipeline.FUENTES_POR_DEFECTO[1:], ("ted:nachbarn", "tenderned", "usp"))
        for etapa in pipeline.ETAPAS_PRIMERA_CARGA:
            self.assertEqual(tuple(etapa["fuentes"]), pipeline.FUENTES_POR_DEFECTO)
        fuentes = pipeline.construir_fuentes(None, [], opciones={"meses_atras": 2})
        self.assertEqual([f.nombre for f in fuentes], list(pipeline.FUENTES_POR_DEFECTO))
        self.assertEqual([f.meses_atras for f in fuentes[2:]], [2, 2])

    def test_todas_tienen_nombre(self):
        js = (Path(__file__).parent.parent / "web" / "js" / "comun.js").read_text(encoding="utf-8")
        for fuente in paises.FUENTES_VECINOS:
            with self.subTest(fuente):
                self.assertIn(fuente, pipeline.TITULOS_FUENTE)
                self.assertIn(fuente, consultas.NOMBRE_FUENTE)
                self.assertIn(fuente, consultas.FUENTES_BANDEJA)
                self.assertRegex(js, rf"\n  '?{fuente}'?: '")

    def test_los_terminos_en_neerlandes_valen_para_tenderned(self):
        with tempfile.TemporaryDirectory() as d:
            con = db.conectar(Path(d) / "t.db")
            self.addCleanup(con.close)
            db.guardar(con, Licitacion(fuente="tenderned", id_externo="1", land="NL",
                                       objeto="Training informatiebeveiliging"))
            con.commit()
            matching.reevaluar(con, [matching.Perfil(nombre="p",
                                                     terminos_fuertes=["informationssicherheit"])])
            self.assertEqual(con.execute("SELECT COUNT(*) FROM matches").fetchone()[0], 1)

    def test_otras_con_pais_ensena_las_de_todas_sus_fuentes(self):
        with tempfile.TemporaryDirectory() as d:
            con = db.conectar(Path(d) / "t.db")
            self.addCleanup(con.close)
            for fuente in paises.FUENTES_VECINOS:
                db.guardar(con, Licitacion(fuente=fuente, id_externo="1", land="NL", objeto=fuente))
            con.commit()
            self.assertEqual({i["objeto"] for i in consultas.otras(
                con, land="NL", solo_vivas=False)["items"]}, set(paises.FUENTES_VECINOS))


if __name__ == "__main__":
    unittest.main()
