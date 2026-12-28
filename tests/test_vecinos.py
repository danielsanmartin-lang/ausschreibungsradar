"""Austria, Suiza y los Países Bajos: de TED a la bandeja y a la Analítica.

Lo que se protege:

- Cada ficha dice su país, y el filtro lo respeta en la bandeja, en la Analítica, en los
  desgloses y en Vencimientos. Lo que ya había en la base es alemán.
- Lo alemán se evalúa como antes: las traducciones solo valen para los vecinos.
- Los Bundesländer solo cuentan lo alemán: lo de fuera no sale como «sin Bundesland».
- Los francos se guardan en euros y con el importe publicado al lado.
- La primera búsqueda trae dos años, las siguientes unos días, y cambiar los términos vuelve
  a pedir los dos años.

El fixture son seis anuncios reales de la Search API v3, con los textos recortados y sin los
correos.
"""

from __future__ import annotations

import json
import re
import sqlite3
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from radar import consultas, db, desglose, idiomas, matching, paises, pipeline
from radar.model import (ESTADO_ADJUDICADA, ESTADO_PREVIO, ESTADO_PUBLICADA, ESTADO_RESUELTA,
                         Licitacion)
from radar.sources import ted

RAIZ = Path(__file__).resolve().parent.parent
AVISOS = json.loads(
    (Path(__file__).parent / "fixtures" / "ted_vecinos.json").read_text(encoding="utf-8"))["notices"]
HOY = date.today()


def hace(dias: int) -> str:
    return (HOY - timedelta(days=dias)).isoformat()


class TestPaises(unittest.TestCase):
    def test_un_pais_desconocido_es_un_error(self):
        self.assertIsNone(paises.validar(""))
        self.assertEqual(paises.validar("AT"), "AT")
        with self.assertRaises(ValueError):
            paises.validar("FR")

    def test_la_interfaz_conoce_los_mismos(self):
        js = (RAIZ / "web" / "js" / "comun.js").read_text(encoding="utf-8")
        linea = re.search(r"const PAISES = \{(.*?)\};", js).group(1)
        self.assertEqual(dict(re.findall(r"([A-Z]{2}): '([^']+)'", linea)), paises.PAISES)


class TestIdiomas(unittest.TestCase):
    def test_cada_termino_trae_sus_equivalentes(self):
        self.assertIn("informatiebeveiliging", idiomas.ampliar(["Informationssicherheit"]))
        self.assertEqual(idiomas.ampliar(["dmarc"]), ["dmarc"])

    def test_el_apostrofo_en_sus_dos_formas(self):
        salida = idiomas.ampliar(["Informationssicherheit"])
        self.assertIn("sécurité de l'information", salida)
        self.assertIn("sécurité de l’information", salida)

    def test_kritis_se_cambia_y_no_se_suma(self):
        """Ancla al principio de palabra: casaría con «kritisch», que en neerlandés es
        cualquier cosa importante."""
        salida = idiomas.ampliar(["kritis", "nis2"])
        self.assertNotIn("kritis", salida)
        self.assertIn("vitale infrastructuur", salida)
        self.assertIn("nis2", salida)


class TestEvaluar(unittest.TestCase):
    PERFIL = matching.Perfil(nombre="p", terminos_fuertes=["informationssicherheit"]).preparar()

    def evaluar(self, texto, fuente, perfil=None):
        return matching.evaluar(perfil or self.PERFIL, texto=texto, cpvs=[], importe=None, bundesland=None,
                                fuente=fuente).casa

    def test_las_traducciones_solo_valen_para_los_vecinos(self):
        texto = "Aanbesteding informatiebeveiliging"
        self.assertTrue(self.evaluar(texto, paises.FUENTE_VECINOS))
        self.assertFalse(self.evaluar(texto, "oeffentlichevergabe"))
        self.assertFalse(self.evaluar(texto, "ted"))

    def test_en_aleman_casa_en_los_dos_sitios(self):
        for fuente in (paises.FUENTE_VECINOS, "oeffentlichevergabe"):
            self.assertTrue(self.evaluar("Beratung Informationssicherheit", fuente))

    def test_training_solo_traduce_schulung_en_los_paises_bajos(self):
        """En Austria es otra palabra: metía los PC de un «Cybercrime Trainingscenter»."""
        perfil = matching.Perfil(nombre="p", terminos_debiles=["schulung"],
                                 contexto_requerido=["cyber"]).preparar()
        def casa(texto, land):
            return matching.evaluar(perfil, texto, [], None, None, paises.FUENTE_VECINOS,
                                    land=land).casa
        self.assertFalse(casa("Beschaffung Cybercrime Trainingscenter", "AT"))
        self.assertTrue(casa("Cyber training medewerkers", "NL"))
        self.assertTrue(casa("Schulung Cyberangriffe", "AT"))
        self.assertTrue(casa("Formation cyber", "CH"))

    def test_un_perfil_de_un_bundesland_no_trae_lo_de_fuera(self):
        perfil = matching.Perfil(nombre="p", terminos_fuertes=["phishing"],
                                 bundesland=["Bayern"]).preparar()
        self.assertFalse(self.evaluar("Phishing", paises.FUENTE_VECINOS, perfil))

    def test_la_huella_de_los_perfiles_no_cambia_con_la_primera_tabla(self):
        """Cambiarla obligaría a cada instalación a reevaluar medio millón de fichas."""
        antes = matching.huella_perfiles([self.PERFIL])
        with mock.patch.object(idiomas, "VERSION_IDIOMAS", "2"):
            self.assertNotEqual(matching.huella_perfiles([self.PERFIL]), antes)


class TestParsear(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lic = {k: ted.parsear_vecino(a) for k, a in AVISOS.items()}

    def test_el_pais_y_la_fuente(self):
        for clave, lic in self.lic.items():
            with self.subTest(clave):
                self.assertEqual(lic.land, clave[:2].upper())
                self.assertEqual(lic.fuente, paises.FUENTE_VECINOS)
                self.assertIsNone(lic.bundesland)
                self.assertTrue(lic.organo and lic.lugar and lic.id_procedimiento)

    def test_un_uuid_no_es_un_numero_de_expediente(self):
        def expediente(v):
            return ted.parsear_vecino({**AVISOS["at_licitacion"],
                                       "internal-identifier-proc": [v]}).expediente
        self.assertEqual(expediente("99dcbf40-0c81-404d-8fe7-56c22d49b7c8"),
                         AVISOS["at_licitacion"]["publication-number"])
        self.assertEqual(expediente("BBG-2026/17"), "BBG-2026/17")

    def test_un_comprador_sin_nombre(self):
        """ÖBB manda «.» de primero, con su nombre detrás o sin él."""
        def organo(nombres, correos=("a.b@OEBB.at",)):
            return ted.parsear_vecino({**AVISOS["at_licitacion"], "buyer-name": {"deu": nombres},
                                       "buyer-email": list(correos)}).organo
        self.assertEqual(organo([".", "ÖBB-Infrastruktur"]), "ÖBB-Infrastruktur")
        self.assertEqual(organo(["."]), "Ohne Namen (oebb.at)")
        self.assertEqual(organo(["R.E.T. N.V."]), "R.E.T. N.V.")
        self.assertIsNone(organo([".."], ()))

    def test_un_canton_no_es_un_land(self):
        self.assertEqual(self.lic["ch_phishing"].nivel_admin, "Regional")
        self.assertEqual(self.lic["at_licitacion"].nivel_admin, "Bund")

    def test_el_titulo_sin_el_prefijo_de_ted(self):
        self.assertEqual(self.lic["ch_phishing"].objeto, "Phishing Plattform")
        sin_titulo = {k: v for k, v in AVISOS["ch_phishing"].items() if k != "title-proc"}
        self.assertNotIn("Schweiz –", ted.parsear_vecino(sin_titulo).objeto)

    def test_los_francos_en_euros_y_el_original_al_lado(self):
        lic = self.lic["ch_premio"]
        self.assertAlmostEqual(lic.importe_adjudicacion,
                               680_000 / paises.UNIDADES_POR_EURO["CHF"], places=2)
        self.assertEqual(lic.raw["importe_original"], {"importe": 680000.0, "moneda": "CHF"})
        self.assertNotIn("importe_original", self.lic["nl_premio_lotes"].raw)

    def test_una_moneda_sin_cambio_no_da_importe(self):
        aviso = {**AVISOS["ch_premio"], "result-value-cur-notice": "NOK", "tender-value-cur": ["NOK"]}
        self.assertIsNone(ted.parsear_vecino(aviso).importe_adjudicacion)

    def test_los_ganadores_suizos_sin_idioma_ni_identificador_interno(self):
        """«DE_X AG» en un anuncio y «FR_X AG» en otro son la misma empresa."""
        lic = self.lic["ch_premio"]
        self.assertTrue(lic.adjudicatario.startswith("Inacta AG · Indema AG"))
        self.assertIsNone(lic.nif_adjudicatario)
        self.assertEqual(self.lic["nl_premio_lotes"].nif_adjudicatario, "82361185 · 71730230")

    def test_un_uno_no_es_un_importe(self):
        aviso = {**AVISOS["nl_licitacion"], "estimated-value-proc": "1",
                 "estimated-value-lot": ["1"], "total-value": 1}
        self.assertIsNone(ted.parsear_vecino(aviso).valor_estimado)

    def test_el_total_de_una_adjudicacion_no_pasa_por_precio(self):
        """En un acuerdo marco `total-value` es el máximo, no lo adjudicado."""
        aviso = {k: v for k, v in AVISOS["nl_premio_lotes"].items()
                 if k not in ("result-value-notice", "tender-value")}
        self.assertIsNone(ted.parsear_vecino(aviso).importe_adjudicacion)

    def test_los_estados(self):
        self.assertEqual(self.lic["ch_phishing"].estado, ESTADO_PUBLICADA)
        self.assertEqual(self.lic["ch_premio"].estado, ESTADO_ADJUDICADA)
        self.assertEqual(self.lic["at_anulada"].estado, ESTADO_RESUELTA)
        consulta = {**AVISOS["nl_licitacion"], "notice-type": "pmc"}
        self.assertEqual(ted.parsear_vecino(consulta).estado, ESTADO_PREVIO)

    def test_un_cambio_de_contrato_no_lleva_fecha_de_adjudicacion(self):
        lic = ted.parsear_vecino({**AVISOS["ch_premio"], "notice-type": "can-modif"})
        self.assertEqual(lic.estado, ESTADO_ADJUDICADA)
        self.assertIsNone(lic.fecha_anuncio_adjudicacion)

    def test_las_ofertas_son_las_del_total_y_por_lote(self):
        """`t-sme` y `t-esubm` son partes de `tenders`, no más ofertas."""
        self.assertEqual(self.lic["nl_premio_lotes"].num_ofertas, 3)

    def test_los_lotes(self):
        self.assertEqual([l["nombre"] for l in self.lic["nl_premio_lotes"].raw["lotes"]],
                         ["Beheer, onderhoud en aanleg", "Webportaal"])

    def test_una_compra_conjunta_es_de_quien_convoca(self):
        aviso = {**AVISOS["nl_licitacion"], "buyer-country": ["BEL", "NLD"]}
        self.assertIsNone(ted.parsear_vecino(aviso), "convoca Bélgica")


class TestFuente(unittest.TestCase):
    HOY = date(2026, 12, 23)

    def fuente(self, terminos=("phishing",), **kw):
        return ted.FuenteVecinos(["80533100"], list(terminos), hoy=self.HOY, **kw)

    def pedir(self, llamada) -> list[dict]:
        """Las peticiones que hace una llamada, con TED contestando que no hay nada."""
        with mock.patch.object(ted.net, "post_json", return_value={"notices": []}) as post:
            list(llamada())
        return [c.args[1] for c in post.call_args_list]

    def test_la_primera_vez_dos_anios_y_un_pais_cada_vez(self):
        f = self.fuente()
        consultas_ = [p["query"] for p in self.pedir(lambda: f.incremental(None))]
        self.assertEqual([re.search(r"buyer-country=(\w+)", q).group(1) for q in consultas_],
                         list(paises.ISO3))
        for q in consultas_:
            self.assertIn("publication-date>=20250101", q)
            self.assertIn("48*", q, "todo el software, case o no con un perfil")
            self.assertIn('FT~"hameçonnage"', q)

    def test_la_primera_vez_se_dice_que_es_solo_una(self):
        f = self.fuente()
        with mock.patch.object(ted.progreso, "tarea") as tarea:
            self.pedir(lambda: f.incremental(None))
            self.assertIn("Österreich (TED, Land 1 von 3, einmalig zwei Jahre)",
                          [c.args[0] for c in tarea.call_args_list])
            tarea.reset_mock()
            self.pedir(lambda: self.fuente().incremental(f.cursor_nuevo()))
            self.assertIn("Schweiz (TED, Land 2 von 3)", [c.args[0] for c in tarea.call_args_list])

    def test_cada_pais_pesa_segun_sus_anuncios(self):
        """Neerlandia tiene más de la mitad: con un tercio por país, la barra se atascaba."""
        with mock.patch.object(ted.progreso, "avance") as avance:
            self.pedir(lambda: self.fuente().incremental(None))
        partes = [c.args[0] / c.args[1] for c in avance.call_args_list]
        self.assertEqual(partes, sorted(partes))
        self.assertEqual(partes[0], 0)
        total = sum(ted.ANUNCIOS_POR_PAIS.values())
        self.assertIn(1 - ted.ANUNCIOS_POR_PAIS["NL"] / total, partes)
        self.assertEqual(set(ted.ANUNCIOS_POR_PAIS), set(paises.ISO3.values()))

    def test_despues_solo_los_ultimos_dias(self):
        f = self.fuente()
        self.pedir(lambda: f.incremental(None))
        cursor = f.cursor_nuevo()
        otra = self.pedir(lambda: self.fuente().incremental(cursor))
        self.assertIn("publication-date>=20261220", otra[0]["query"])

    def test_con_otros_terminos_se_vuelve_a_pedir_todo(self):
        f = self.fuente()
        self.pedir(lambda: f.incremental(None))
        cursor = f.cursor_nuevo()
        otra = self.pedir(lambda: self.fuente(["dmarc"]).incremental(cursor))
        self.assertIn("publication-date>=20250101", otra[0]["query"])

    def test_si_falla_a_medias_no_hay_cursor(self):
        f = self.fuente()
        with mock.patch.object(ted.net, "post_json", side_effect=[{"notices": []}, OSError("x")]):
            with self.assertRaises(OSError):
                list(f.incremental(None))
        self.assertIsNone(f.cursor_nuevo())

    def test_la_carga_inicial_por_anios(self):
        f = self.fuente(meses_atras=24)
        self.assertEqual(self.pedir(lambda: f.historico(2024)), [], "fuera de la ventana")
        q = self.pedir(lambda: f.historico(2025))[0]["query"]
        self.assertIn("publication-date>=20250101", q)
        self.assertIn("publication-date<=20251231", q)
        self.assertIsNone(f.cursor_nuevo(), "falta el año en curso")
        self.pedir(lambda: f.historico(2026))
        self.assertTrue(f.cursor_nuevo())

    def test_con_una_ventana_corta_no_se_da_por_traido_todo(self):
        f = self.fuente(meses_atras=2)
        self.assertIn("publication-date>=20261101", self.pedir(lambda: f.historico(2026))[0]["query"])
        self.assertIsNone(f.cursor_nuevo())

    def test_no_pasa_del_tope_de_campos_por_pagina(self):
        """TED contesta 400 por encima de 10.000 (campos × anuncios)."""
        p = self.pedir(lambda: self.fuente().incremental(None))[0]
        self.assertLessEqual(p["limit"] * len(p["fields"]), 10_000)

    def test_viene_activada(self):
        self.assertIn(paises.FUENTE_VECINOS, pipeline.FUENTES_POR_DEFECTO)
        for etapa in pipeline.ETAPAS_PRIMERA_CARGA:
            self.assertIn(paises.FUENTE_VECINOS, etapa["fuentes"])


@unittest.skipIf(sqlite3.sqlite_version_info < (3, 35), "DROP COLUMN necesita SQLite 3.35")
class TestMigracion(unittest.TestCase):
    def test_lo_que_ya_habia_es_aleman(self):
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "t.db"
            con = db.conectar(ruta)
            db.guardar(con, Licitacion(fuente="oeffentlichevergabe", id_externo="a", objeto="x"))
            con.commit()
            con.execute("ALTER TABLE licitaciones DROP COLUMN land")
            con.commit()
            con.close()
            con = db.conectar(ruta)
            self.addCleanup(con.close)
            self.assertEqual(con.execute("SELECT land FROM licitaciones").fetchone()[0], "DE")


class Base(unittest.TestCase):
    """Dos alemanas (una sin Bundesland), una austriaca, una suiza y una neerlandesa."""

    def setUp(self):
        for memo in (consultas._MEMO, consultas._MEMO_FICHAS, desglose._MEMO):
            memo.clear()
            self.addCleanup(memo.clear)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)
        self.alta("de1", "DE", bundesland="Bayern", importe_adjudicacion=100_000)
        self.alta("de2", "DE", importe_adjudicacion=200_000)
        self.alta("at1", "AT", importe_adjudicacion=300_000)
        self.alta("ch1", "CH", estado=ESTADO_PUBLICADA, adjudicatario=None,
                  fecha_adjudicacion=None, fecha_fin_prevista=None,
                  fecha_limite_presentacion=hace(-20), valor_estimado=50_000)
        self.alta("nl1", "NL", importe_adjudicacion=80_000_000)

    def alta(self, ide, land, **campos) -> int:
        base = dict(
            fuente="oeffentlichevergabe" if land == "DE" else paises.FUENTE_VECINOS, land=land,
            id_externo=ide, objeto=f"Objekt {ide}", organo=f"Stelle {land}",
            estado=ESTADO_ADJUDICADA, adjudicatario=f"Firma {land}", fecha_publicacion=hace(30),
            fecha_adjudicacion=hace(10), fecha_fin_prevista=hace(-60), clave_grupo=f"g-{ide}")
        base.update(campos)
        db.guardar(self.con, Licitacion(**base))
        lic = self.con.execute(
            "SELECT id FROM licitaciones WHERE id_externo = ?", (ide,)).fetchone()[0]
        self.con.execute(
            "INSERT INTO matches (licitacion_id, perfil, puntuacion, motivo, creado_en)"
            " VALUES (?, 'p', 3.0, 'm', ?)", (lic, db.ahora()))
        self.con.commit()
        return lic


class TestFiltro(Base):
    def test_la_bandeja_ensena_todas_y_cada_una_dice_su_pais(self):
        items = consultas.bandeja(self.con, solo_vivas=False)["items"]
        self.assertEqual(sorted(i["land"] for i in items), ["AT", "CH", "DE", "DE", "NL"])

    def test_y_se_puede_quedar_con_uno(self):
        for land, cuantas in (("DE", 2), ("AT", 1), ("CH", 1), ("NL", 1)):
            with self.subTest(land):
                d = consultas.bandeja(self.con, solo_vivas=False, land=land)
                self.assertEqual({i["land"] for i in d["items"]}, {land})
                self.assertEqual(d["total"], cuantas)

    def test_un_pais_que_no_existe_se_dice(self):
        for llamada in (consultas.bandeja, consultas.otras, consultas.analitica,
                        consultas.vencimientos):
            with self.subTest(llamada.__name__), self.assertRaises(ValueError):
                llamada(self.con, land="FR")

    def test_el_resumen_trae_los_cuatro_con_su_cifra(self):
        d = {p["land"]: p["total"] for p in consultas.resumen(self.con)["laender"]}
        self.assertEqual(d, {"DE": 2, "AT": 1, "CH": 1, "NL": 1})

    def test_otras_licitaciones(self):
        self.con.execute("DELETE FROM matches")
        self.con.commit()
        d = consultas.otras(self.con, solo_vivas=False, land="NL")
        self.assertEqual([i["land"] for i in d["items"]], ["NL"])

    def test_otras_no_pierde_ninguna_abierta_por_el_atajo_de_los_indices(self):
        """`_QUIZA_ABIERTAS` solo puede sobrar, nunca faltar: aquí, cada forma de seguir
        abierta y cada forma de no estarlo, con y sin el atajo."""
        self.con.execute("DELETE FROM matches")
        casos = {"hoy": dict(fecha_limite_presentacion=hace(0) + "T10:00:00"),
                 "manana": dict(fecha_limite_presentacion=hace(-1)),
                 "sin_plazo": {}, "sin_fecha": dict(fecha_publicacion=None),
                 "ayer": dict(fecha_limite_presentacion=hace(1)),
                 "vieja": dict(fecha_publicacion=hace(300))}
        ids = {}
        for nombre, campos in casos.items():
            ids[nombre] = self.alta(nombre, "AT", **{
                **dict(estado=ESTADO_PUBLICADA, adjudicatario=None, fecha_adjudicacion=None,
                       fecha_fin_prevista=None), **campos})
        self.con.execute("DELETE FROM matches")
        self.con.commit()
        pedir = lambda: {i["id"] for i in consultas.otras(self.con, land="AT")["items"]}
        con_atajo = pedir()
        with mock.patch.object(consultas._otras, "_DESDE_OTRAS_VIVAS",
                               consultas._otras._DESDE_OTRAS):
            self.assertEqual(con_atajo, pedir())
        self.assertEqual(con_atajo, {ids[k] for k in ("hoy", "manana", "sin_plazo", "sin_fecha")})

    def test_vencimientos(self):
        v = consultas.vencimientos(self.con, meses=6, land="AT")
        self.assertEqual([i["land"] for i in v["items"]], ["AT"])
        self.assertEqual(sum(m["contratos"] for m in v["por_mes"]), 1)

    def test_el_csv_y_el_excel_dicen_el_pais_por_su_nombre(self):
        columnas, filas = consultas.csv_legible(
            *consultas.para_csv(self.con, solo_vivas=False, land="NL"))
        self.assertEqual(filas[0][columnas.index("Land")], "Niederlande")
        self.assertEqual(len(consultas._columnas_bandeja_excel()),
                         len(consultas._fila_bandeja_excel(
                             consultas.bandeja(self.con, solo_vivas=False)["items"][0])))


class TestAnalitica(Base):
    def test_los_bundeslaender_solo_cuentan_lo_aleman(self):
        d = consultas.analitica(self.con)["comunidades"]["adjudicadas"]
        self.assertEqual([c["bundesland"] for c in d["comunidades"]], ["Bayern"])
        self.assertEqual(d["sin_comunidad"], 1, "la alemana sin Bundesland, y no las de fuera")

    def test_con_otro_pais_no_hay_bundeslaender(self):
        self.assertIsNone(consultas.analitica(self.con, land="AT")["comunidades"])
        self.assertIsNotNone(consultas.analitica(self.con, land="DE")["comunidades"])

    def test_los_paises_suman_el_total(self):
        d = consultas.analitica(self.con)
        por = {p["land"]: p for p in d["paises"]["paises"]}
        self.assertEqual(sum(p["expedientes"] for p in por.values()),
                         d["generado_para"]["expedientes"])
        self.assertEqual((por["DE"]["expedientes"], por["DE"]["importe"]), (2, 300_000))
        self.assertEqual((por["CH"]["abiertas"], por["CH"]["adjudicados"]), (1, 0))

    def test_un_contrato_enorme_va_aparte(self):
        [nl] = [p for p in consultas.analitica(self.con)["paises"]["paises"] if p["land"] == "NL"]
        self.assertEqual((nl["adjudicados"], nl["importe"], nl["importe_excluido"]),
                         (1, 0, 80_000_000))

    def test_el_filtro_llega_a_todos_los_bloques(self):
        d = consultas.analitica(self.con, land="AT")
        self.assertEqual(d["generado_para"]["land"], "AT")
        self.assertEqual(d["generado_para"]["expedientes"], 1)
        self.assertEqual([o["organo"] for o in d["organos"]["organos"]], ["Stelle AT"])
        self.assertEqual([e["empresa"] for e in d["adjudicatarios"]["empresas"]], ["Firma AT"])
        self.assertIsNone(d["paises"], "con uno elegido no hay nada que comparar")

    def test_las_listas_y_las_fichas_tambien(self):
        at = consultas.Ambito.de(land="AT")
        self.assertEqual([o["organo"] for o in consultas.organismos(self.con, ambito=at)["items"]],
                         ["Stelle AT"])
        self.assertEqual([e["empresa"] for e in
                          consultas.adjudicatarios(self.con, ambito=at)["items"]], ["Firma AT"])
        self.assertEqual(consultas.contratos_de(self.con, "Firma DE", ambito=at), [])
        self.assertEqual(at.etiqueta, "Alle Suchprofile · Österreich")

    def test_con_una_tematica(self):
        self.con.execute("INSERT INTO categorias (licitacion_id, categoria)"
                         " SELECT id, 'software' FROM licitaciones")
        self.con.commit()
        d = consultas.analitica(self.con, categoria="software", land="NL")
        self.assertEqual(d["generado_para"]["expedientes"], 1)

    def test_el_desglose_cuadra_con_la_cifra(self):
        mes = hace(-60)[:7]
        for land, cuantos in ((None, 4), ("AT", 1), ("DE", 2)):
            with self.subTest(land):
                d = desglose.desglose(self.con, origen="analitica", bloque="renovaciones",
                                      clave=mes, land=land)
                self.assertEqual(d["total"], cuantos)
                self.assertEqual({i["land"] for i in d["items"]} - {land or "AT"},
                                 set() if land else {"DE", "NL"})

    def test_el_desglose_de_un_bundesland_con_otro_pais_esta_vacio(self):
        d = desglose.desglose(self.con, origen="analitica", bloque="comunidades-adjudicadas",
                              clave="Bayern", land="AT")
        self.assertEqual(d["total"], 0)


if __name__ == "__main__":
    unittest.main()
