"""Partners: empresas marcadas a mano, con su etiqueta en las tarjetas y sus filtros.

Lo que se protege:

- Que un partner se reconozca con cualquiera de sus razones sociales y dentro de una
  Bietergemeinschaft («ARGE TRC Bürotechnik GmbH - Grupalia GmbH»), pero no por media
  palabra: «TRC» no es «TRC BAT».
- Que la etiqueta llegue a las tarjetas de la Bandeja y de Vencimientos, y que el filtro
  de cada una deje solo lo de partners, con el contador cuadrando con la lista.
- Que el endpoint valide, y que la lista de Adjudicatarios distinga a la empresa marcada
  (su botón la desmarca) de la ARGE que la lleva dentro (solo la etiqueta).
- Que la empresa se enseñe con su razón social y no con la de una ARGE que comparte su
  USt-IdNr.: al marcarla como partner se guardaba la ARGE.
"""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from radar import consultas, db, server
from radar.model import ESTADO_ADJUDICADA, Licitacion

TRC = "TRC BÜROTECHNIK GmbH"
ARGE_TRC = "ARGE TRC Bürotechnik GmbH - Grupalia GmbH"
UST_KIEL, UST_JENA = "DE123456789", "DE987654321"


def dia(desplazamiento: int) -> str:
    return (date.today() + timedelta(days=desplazamiento)).isoformat()


class TestReconocer(unittest.TestCase):
    PARTNERS = [(consultas.normalizar_empresa(TRC), "Trc Bürotechnik")]

    def test_con_cualquier_razon_social_y_dentro_de_una_arge(self):
        for nombre in ("Trc Bürotechnik, GmbH", "TRC BUROTECHNIK GMBH & CO. KG", ARGE_TRC,
                       "Bietergemeinschaft TRC Bürotechnik / Grupalia",
                       "Andere AG · TRC Bürotechnik GmbH"):
            self.assertEqual(consultas.partner_de(nombre, self.PARTNERS), "Trc Bürotechnik",
                             nombre)

    def test_no_por_media_palabra(self):
        for nombre in ("TRC BAT GmbH", "Electrc Bürotechnik GmbH", "Bürotechnik TRC GmbH", None, ""):
            self.assertIsNone(consultas.partner_de(nombre, self.PARTNERS), nombre)
        self.assertIsNone(consultas.partner_de(TRC, []))

    def test_el_nombre_de_la_empresa_no_es_el_de_su_arge(self):
        variantes = ["ARGE Deutsche Telekom Security GmbH / Computacenter AG & Co. oHG",
                     "Deutsche Telekom Security GmbH"]
        self.assertEqual(consultas.nombre_de_empresa(variantes), variantes[1])
        # Si solo hay ARGE, la ARGE: algo hay que enseñar.
        self.assertEqual(consultas.nombre_de_empresa([ARGE_TRC]), ARGE_TRC)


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
        self.alta("trc", adjudicatario=TRC, fin=60)
        self.alta("arge", adjudicatario=ARGE_TRC, fin=90)
        self.alta("bat", adjudicatario="TRC BAT GmbH", fin=30)
        self.alta("otra", adjudicatario="Andere Firma AG", fin=45)

    def alta(self, ide, *, adjudicatario, fin) -> int:
        db.guardar(self.con, Licitacion(
            fuente="prueba", id_externo=ide, objeto=f"Objeto {ide}", organo="Órgano",
            estado=ESTADO_ADJUDICADA, fecha_publicacion=dia(-200) + "T10:00:00",
            fecha_adjudicacion=dia(-150), fecha_fin_prevista=dia(fin), clave_grupo=f"g-{ide}",
            adjudicatario=adjudicatario, importe_adjudicacion=10_000.0))
        lic_id = self.con.execute(
            "SELECT id FROM licitaciones WHERE id_externo = ?", (ide,)).fetchone()[0]
        self.con.execute(
            "INSERT INTO matches (licitacion_id, perfil, puntuacion, motivo, creado_en)"
            " VALUES (?, 'p', 3.0, 'm', ?)", (lic_id, db.ahora()))
        self.con.commit()
        return lic_id


class TestPartners(Base):
    def test_marcar_y_desmarcar_con_cualquier_variante(self):
        self.assertEqual(consultas.fijar_partner(self.con, "Trc Bürotechnik AG", True),
                         [{"nombre": "Trc Bürotechnik AG", "clave": "trc burotechnik"}])
        # Con otra variante no se duplica: se renombra.
        self.assertEqual(len(consultas.fijar_partner(self.con, TRC, True)), 1)
        self.assertEqual(consultas.fijar_partner(self.con, "trc burotechnik gmbh & co kg", False), [])
        with self.assertRaises(ValueError):
            consultas.fijar_partner(self.con, "  ", True)

    def test_la_bandeja_lleva_la_etiqueta_y_filtra(self):
        consultas.fijar_partner(self.con, TRC, True)
        todos = consultas.bandeja(self.con, solo_vivas=False)["items"]
        etiquetas = {it["objeto"]: it["partner"] for it in todos}
        self.assertEqual(etiquetas, {"Objeto trc": TRC, "Objeto arge": TRC,
                                     "Objeto bat": None, "Objeto otra": None})
        filtros = dict(solo_vivas=False, partner=True)
        r = consultas.bandeja(self.con, **filtros)
        self.assertEqual(sorted(it["objeto"] for it in r["items"]),
                         ["Objeto arge", "Objeto trc"])
        self.assertEqual(r["total"], consultas.contar(self.con, **filtros))

    def test_sin_partners_el_filtro_no_deja_nada(self):
        r = consultas.bandeja(self.con, solo_vivas=False, partner=True)
        self.assertEqual((r["total"], r["items"]), (0, []))

    def test_vencimientos_lleva_la_etiqueta_y_filtra(self):
        consultas.fijar_partner(self.con, TRC, True)
        v = consultas.vencimientos(self.con, meses=6)
        self.assertEqual({it["objeto"]: it["partner"] for it in v["items"]},
                         {"Objeto trc": TRC, "Objeto arge": TRC,
                          "Objeto bat": None, "Objeto otra": None})
        v = consultas.vencimientos(self.con, meses=6, solo_partners=True)
        self.assertEqual(sorted(it["objeto"] for it in v["items"]), ["Objeto arge", "Objeto trc"])
        # El calendario de renovaciones es la foto del ámbito entero, como con `q`.
        self.assertEqual(v["por_mes"],
                         consultas.vencimientos(self.con, meses=6)["por_mes"])


class TestConQuePartnerIr(Base):
    """Los partners que ya trabajan con un organismo, y con qué contratos."""

    def setUp(self):
        super().setUp()
        consultas._MEMO_PARTNERS.clear()
        self.addCleanup(consultas._MEMO_PARTNERS.clear)
        for sql in db.INDICES_DIFERIDOS:
            self.con.execute(sql)
        self.con.commit()
        consultas.fijar_partner(self.con, TRC, True)

    def ganado(self, ide, organo, nif, *, fin=100, adjudicatario=TRC, clave=None):
        db.guardar(self.con, Licitacion(
            fuente="prueba", id_externo=ide, objeto=f"Contrato {ide}", organo=organo,
            nif_organo=nif, estado=ESTADO_ADJUDICADA, fecha_publicacion=dia(-90) + "T10:00:00",
            fecha_adjudicacion=dia(-60), fecha_fin_prevista=dia(fin),
            clave_grupo=clave or f"g-{ide}", adjudicatario=adjudicatario,
            importe_adjudicacion=5_000.0))
        self.con.commit()

    def test_cuenta_lo_del_organo_y_lo_de_la_misma_entidad(self):
        """También lo que no casa con ningún perfil: da igual de qué fuera el contrato."""
        self.ganado("a", "Stadt Kiel", UST_KIEL)
        self.ganado("b", "Stadtwerke Kiel", UST_KIEL, fin=-5)
        self.ganado("c", "Stadt Jena", UST_JENA)
        [p] = consultas.partners_del_organo(self.con, "Stadt Kiel", UST_KIEL)
        self.assertEqual((p["partner"], p["contratos"], p["aqui"], p["vigentes"]),
                         (TRC, 2, 1, 1))
        self.assertEqual({c["objeto"] for c in p["items"]}, {"Contrato a", "Contrato b"})

    def test_solo_una_ust_idnr_junta_organismos(self):
        """Los demás números que llegan en ese campo se repiten entre organismos que no
        tienen nada que ver: el HRB es de cada juzgado, y hay rellenos."""
        for i, numero in enumerate(("0", "HRB 20680", "HRB 123456 B", "991-12345-67",
                                    "123456789", "STADTKOELN")):
            with self.subTest(numero):
                self.ganado(f"n{i}", "Stadt Kiel", numero)
                self.assertEqual(
                    consultas.partners_del_organo(self.con, "Stadt Jena", numero), [])

    def test_la_ust_idnr_vale_con_espacios_y_puntos(self):
        self.ganado("a", "Stadt Kiel", "DE 123 456 789")
        [p] = consultas.partners_del_organo(self.con, "Stadtwerke Kiel", "de123.456.789")
        self.assertEqual((p["contratos"], p["aqui"]), (1, 0))

    def test_sin_ust_idnr_se_mira_por_el_nombre(self):
        self.ganado("a", "Stadt Kiel", "HRB 20680")
        [p] = consultas.partners_del_organo(self.con, "STADT KIEL", None)
        self.assertEqual((p["contratos"], p["aqui"]), (1, 1))

    def test_un_expediente_cuenta_una_vez_y_el_que_se_mira_ninguna(self):
        self.ganado("a", "Stadt Kiel", UST_KIEL, clave="g")
        self.ganado("a2", "Stadt Kiel", UST_KIEL, clave="g")
        [p] = consultas.partners_del_organo(self.con, "Stadt Kiel")
        self.assertEqual(p["contratos"], 1)
        self.assertEqual(consultas.partners_del_organo(self.con, "Stadt Kiel",
                                                       excluir="g"), [])

    def test_varios_partners_en_una_arge(self):
        consultas.fijar_partner(self.con, "Grupalia GmbH", True)
        self.ganado("u", "Stadt Kiel", UST_KIEL, adjudicatario=ARGE_TRC)
        self.assertEqual({p["partner"] for p in consultas.partners_del_organo(
            self.con, "Stadt Kiel")}, {TRC, "Grupalia GmbH"})

    def test_la_tarjeta_lleva_cuantos_y_no_la_lista(self):
        self.ganado("a", "Stadt Kiel", UST_KIEL)
        items = [{"id": 0, "organo": "Stadt Kiel", "nif_organo": UST_KIEL},
                 {"id": 0, "organo": "Stadt Jena", "nif_organo": None}]
        consultas.anotar_partners_organo(self.con, items)
        self.assertEqual([len(i["partners_organo"]) for i in items], [1, 0])
        self.assertNotIn("items", items[0]["partners_organo"][0])

    def test_sin_el_indice_no_se_sabe_y_sin_partners_no_hay(self):
        self.con.execute(f"DROP INDEX {db.INDICE_ADJUDICATARIO}")
        self.assertIsNone(consultas.partners_del_organo(self.con, "Órgano"))
        consultas.fijar_partner(self.con, TRC, False)
        self.assertEqual(consultas.partners_del_organo(self.con, "Órgano"), [])

    def test_la_forma_juridica_no_hace_otra_empresa(self):
        partners = [(consultas.normalizar_empresa(TRC), TRC)]
        for nombre in ("TRC Bürotechnik UG (haftungsbeschränkt)",
                       "TRC BÜROTECHNIK GESELLSCHAFT MIT BESCHRÄNKTER HAFTUNG",
                       "TRC Bürotechnik GmbH & Co. KG"):
            with self.subTest(nombre):
                self.assertEqual(consultas.partner_de(nombre, partners), TRC)


class TestPorHttp(Base):
    def setUp(self):
        super().setUp()
        self.servidor = server.arrancar(0, self.bd)
        self.puerto = self.servidor.server_address[1]
        threading.Thread(target=self.servidor.serve_forever, daemon=True).start()
        self.addCleanup(self.servidor.server_close)
        self.addCleanup(self.servidor.shutdown)

    def pedir(self, ruta, cuerpo=None):
        datos = None if cuerpo is None else json.dumps(cuerpo).encode()
        peticion = urllib.request.Request(
            f"http://127.0.0.1:{self.puerto}{ruta}", data=datos,
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(peticion, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as exc:
            with exc:
                return exc.code, json.loads(exc.read())

    def test_marcar_por_http_y_lo_que_dicen_la_lista_y_la_ficha(self):
        self.assertEqual(self.pedir("/api/partners"), (200, {"items": []}))
        codigo, d = self.pedir("/api/partners", {"nombre": TRC, "partner": True})
        self.assertEqual((codigo, [p["nombre"] for p in d["items"]]), (200, [TRC]))

        filas = {e["empresa"]: e for e in self.pedir("/api/adjudicatarios")[1]["items"]}
        self.assertEqual((filas[TRC]["partner"], filas[TRC]["con_partner"]), (True, TRC))
        self.assertEqual((filas[ARGE_TRC]["partner"], filas[ARGE_TRC]["con_partner"]),
                         (False, TRC))
        self.assertEqual(filas["TRC BAT GmbH"]["con_partner"], None)

        codigo, ficha = self.pedir("/api/competidor?empresa=Trc%20Burotechnik%20GmbH")
        self.assertEqual((codigo, ficha["partner"]), (200, True))
        codigo, ficha = self.pedir("/api/competidor?empresa=TRC%20BAT%20GmbH")
        self.assertEqual((codigo, ficha["partner"]), (200, False))

        codigo, d = self.pedir("/api/bandeja?vivas=0&partner=1")
        self.assertEqual((codigo, d["total"]), (200, 2))
        codigo, d = self.pedir("/api/vencimientos?meses=6&partners=1")
        self.assertEqual((codigo, len(d["items"])), (200, 2))

    def test_el_endpoint_valida(self):
        self.assertEqual(self.pedir("/api/partners", {"nombre": TRC, "partner": "sí"})[0], 400)
        self.assertEqual(self.pedir("/api/partners", {"nombre": " ", "partner": True})[0], 400)


if __name__ == "__main__":
    unittest.main()
