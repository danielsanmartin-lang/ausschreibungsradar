"""La vista «Hoy» y lo que la alimenta: a quién volver a llamar y qué ha cambiado.

Lo que se protege:

- El día de «Volver a llamar» se guarda aparte de la nota y del estado, avisa una vez por
  fecha al abrir y se queda en la vista hasta que se quita.
- Lo que se confirma con «OK» en el aviso de cambios se puede seguir viendo unos días.
- La vista enseña los pliegos que van con retraso con la misma regla que el aviso, sin los
  de encaje dudoso ni los que ya tienen día para llamar.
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

from radar import avisos_adjudicacion, avisos_cambios, avisos_llamadas, consultas, db, server
from radar.matching import MOTIVO_AMBIGUO, MOTIVO_CONTEXTO, MOTIVO_FUERTE
from radar.model import ESTADO_ADJUDICADA, ESTADO_PUBLICADA, ESTADO_RESUELTA, Licitacion

HOY = date.today()
FUERTE = MOTIVO_FUERTE + '"sensibilisierung cybersicherheit"'


def dia(desplazamiento: int) -> str:
    return (HOY + timedelta(days=desplazamiento)).isoformat()


class Base(unittest.TestCase):
    def setUp(self):
        for memo in (consultas._MEMO, consultas._MEMO_FICHAS, consultas._MEMO_PARTNERS):
            memo.clear()
            self.addCleanup(memo.clear)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.bd = Path(self.dir.name) / "t.db"
        self.con = db.conectar(self.bd)
        self.addCleanup(self.con.close)

    def alta(self, clave, *, motivo=FUERTE, **kw) -> int:
        base = dict(fuente="prueba", id_externo=clave, clave_grupo=clave, organo="Ayto",
                    objeto="Servicio de concienciación en ciberseguridad", estado=ESTADO_ADJUDICADA,
                    adjudicatario="Incumbente GMBH", fecha_publicacion=dia(-400) + "T10:00:00",
                    fecha_adjudicacion=dia(-350))
        base.update(kw)
        db.guardar(self.con, Licitacion(**base))
        lic_id = self.con.execute("SELECT id FROM licitaciones WHERE id_externo = ?",
                                  (clave,)).fetchone()[0]
        self.con.execute(
            "INSERT OR REPLACE INTO matches (licitacion_id, perfil, puntuacion, motivo,"
            " creado_en) VALUES (?, 'p', 3.0, ?, ?)", (lic_id, motivo, db.ahora()))
        self.con.commit()
        return lic_id


class TestLlamadas(Base):
    def test_el_dia_no_pisa_la_nota_ni_el_estado(self):
        consultas.fijar_prospeccion(self.con, "k", nota="Con Ana", estado="siguiendo")
        p = consultas.fijar_prospeccion(self.con, "k", llamar_el=dia(3))
        self.assertEqual((p["estado"], p["nota"], p["llamar_el"]),
                         ("siguiendo", "Con Ana", dia(3)))
        p = consultas.fijar_prospeccion(self.con, "k", nota="Con Luis")
        self.assertEqual(p["llamar_el"], dia(3))
        self.assertIsNone(consultas.fijar_prospeccion(self.con, "k", llamar_el="")["llamar_el"])

    def test_un_dia_que_no_es_un_dia_se_rechaza(self):
        for malo in ("mañana", "2027-02-30", "27/02/2027", "20270227"):
            with self.subTest(malo), self.assertRaises(ValueError):
                consultas.fijar_prospeccion(self.con, "k", llamar_el=malo)

    def test_salen_las_atrasadas_las_de_hoy_y_las_de_la_semana(self):
        for clave, cuando in (("atras", -2), ("hoy", 0), ("semana", 7), ("lejos", 8)):
            self.alta(clave)
            consultas.fijar_prospeccion(self.con, clave, llamar_el=dia(cuando))
        self.assertEqual([(ll["clave"], ll["dias"]) for ll in avisos_llamadas.proximas(self.con)],
                         [("atras", -2), ("hoy", 0), ("semana", 7)])
        self.assertEqual(avisos_llamadas.para_hoy(self.con), 2)
        self.assertEqual(consultas.resumen(self.con)["llamadas_hoy"], 2)
        self.assertEqual(consultas.hoy(self.con)["llamadas_despues"], 1)

    def test_avisa_una_vez_por_fecha(self):
        self.alta("k")
        consultas.fijar_prospeccion(self.con, "k", llamar_el=dia(0))
        self.assertEqual([ll["clave"] for ll in avisos_llamadas.pendientes(self.con)], ["k"])
        self.assertEqual(avisos_llamadas.marcar_vistas(self.con, ["k"]), 1)
        self.assertEqual(avisos_llamadas.pendientes(self.con), [])
        # Leer el aviso no es llamar: en la vista sigue.
        self.assertEqual(len(avisos_llamadas.proximas(self.con)), 1)
        # Con otra fecha vuelve a avisar.
        consultas.fijar_prospeccion(self.con, "k", llamar_el=dia(-1))
        self.assertEqual(len(avisos_llamadas.pendientes(self.con)), 1)

    def test_lo_descartado_no_se_llama(self):
        self.alta("k")
        consultas.fijar_prospeccion(self.con, "k", llamar_el=dia(0))
        consultas.fijar_prospeccion(self.con, "k", estado="descartado")
        self.assertEqual(avisos_llamadas.proximas(self.con), [])
        self.assertEqual(avisos_llamadas.para_hoy(self.con), 0)

    def test_sigue_apuntada_aunque_el_contrato_deje_de_casar(self):
        self.alta("k", organo_telefono="910000000")
        consultas.fijar_prospeccion(self.con, "k", llamar_el=dia(0))
        self.con.execute("DELETE FROM matches")
        [ll] = avisos_llamadas.proximas(self.con)
        self.assertEqual(ll["organo_telefono"], "910000000")

    def test_el_contacto_sale_del_anuncio_que_lo_trae(self):
        self.alta("k", organo_email="compras@ayto.example")
        db.guardar(self.con, Licitacion(
            fuente="ted", id_externo="k-ted", clave_grupo="k", objeto="Awareness",
            estado=ESTADO_ADJUDICADA, fecha_publicacion=dia(-10)))
        consultas.fijar_prospeccion(self.con, "k", llamar_el=dia(0))
        [ll] = avisos_llamadas.proximas(self.con)
        self.assertEqual((ll["objeto"], ll["organo_email"]),
                         ("Awareness", "compras@ayto.example"))


class TestCambiosRecientes(Base):
    def seguida(self, **kw):
        base = dict(estado=ESTADO_PUBLICADA, adjudicatario=None, fecha_adjudicacion=None,
                    fecha_publicacion=dia(-20) + "T10:00:00",
                    fecha_actualizacion=dia(-20) + "T10:00:00",
                    fecha_limite_presentacion=dia(20) + "T14:00:00")
        base.update(kw)
        return self.alta("k", **base)

    def test_lo_confirmado_se_sigue_viendo(self):
        lic_id = self.seguida()
        db.fijar_revision(self.con, lic_id, estado="siguiendo")
        avisos_cambios.reconocer(self.con, lic_id)
        self.seguida(fecha_actualizacion=dia(-1) + "T10:00:00",
                     fecha_limite_presentacion=dia(40) + "T14:00:00")
        h = consultas.hoy(self.con)
        self.assertEqual((len(h["cambios"]), h["recientes"]), (1, []))

        avisos_cambios.marcar_vistos(self.con)
        h = consultas.hoy(self.con)
        self.assertEqual(h["cambios"], [])
        [r] = h["recientes"]
        self.assertEqual((r["tipo"], r["id"], r["cambios"][0]["tipo"]),
                         ("cambio", lic_id, "plazo_ampliado"))

    def test_una_adjudicacion_confirmada_tambien(self):
        lic_id = self.seguida()
        db.fijar_revision(self.con, lic_id, estado="siguiendo")
        self.seguida(estado=ESTADO_ADJUDICADA, adjudicatario="Ganadora AG",
                     fecha_actualizacion=dia(-1) + "T10:00:00", fecha_adjudicacion=dia(-1))
        self.assertEqual(len(consultas.hoy(self.con)["adjudicaciones"]), 1)
        avisos_adjudicacion.marcar_vistas(self.con)
        [r] = consultas.hoy(self.con)["recientes"]
        self.assertEqual((r["tipo"], r["adjudicatario"]), ("adjudicacion", "Ganadora AG"))

    def test_lo_viejo_se_olvida(self):
        aviso = {"clave": "k", "id": 1, "adjudicatario": "X"}
        avisos_adjudicacion.recordar(self.con, "adjudicacion", [aviso])
        self.con.execute("UPDATE cambios_vistos SET visto_en = ?", (dia(-15) + "T10:00:00",))
        self.assertEqual(avisos_adjudicacion.recientes(self.con, 14), [])
        self.con.execute("UPDATE cambios_vistos SET visto_en = ?", (dia(-90) + "T10:00:00",))
        avisos_adjudicacion.recordar(self.con, "adjudicacion", [aviso])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM cambios_vistos").fetchone()[0], 1)


class TestRetrasadas(Base):
    def claves(self):
        h = consultas.hoy(self.con)
        return sorted(e["clave"] for e in h["retrasadas"])

    def test_el_contrato_en_vigor_que_ya_tenia_que_haber_salido(self):
        # Acaba en tres semanas, y el pliego sale meses antes: va con retraso.
        self.alta("vigor", fecha_fin_prevista=dia(20))
        self.alta("acabado", fecha_fin_prevista=dia(-60))
        self.alta("dudoso", fecha_fin_prevista=dia(20), objeto="Cursos de agroturismo",
                  motivo=f'{MOTIVO_AMBIGUO}"schulung" · {MOTIVO_CONTEXTO}"cyber"')
        self.assertEqual(self.claves(), ["vigor"])
        # Con día para llamar pasa a las llamadas, y no sale dos veces.
        consultas.fijar_prospeccion(self.con, "vigor", llamar_el=dia(2))
        h = consultas.hoy(self.con)
        self.assertEqual((h["retrasadas"], [ll["clave"] for ll in h["llamadas"]]),
                         ([], ["vigor"]))

    def test_lo_que_no_se_adjudico_no_va_con_retraso(self):
        self.alta("vigor", fecha_fin_prevista=dia(20))
        for clave, estado in (("anulada", ESTADO_RESUELTA), ("abierta", ESTADO_PUBLICADA)):
            self.alta(clave, fecha_fin_prevista=dia(20), estado=estado, adjudicatario=None,
                      fecha_adjudicacion=None)
        # Adjudicada sin decir a quién sí es un contrato: solo falta el nombre.
        self.alta("sin_nombre", fecha_fin_prevista=dia(20), adjudicatario=None)
        self.assertEqual(self.claves(), ["sin_nombre", "vigor"])

    def test_dice_lo_que_el_organo_publico_despues(self):
        self.alta("vigor", fecha_fin_prevista=dia(20))
        # A las dos semanas del contrato no se renueva nada: eso es otro contrato.
        self.alta("paralelo", objeto="Betrieb des Portals", fecha_publicacion=dia(-385))
        # Con otro título: si se parecieran, sería su renovación y ya no se esperaría nada.
        nueva = self.alta("nueva", objeto="Lizenzen für Virenschutz", estado=ESTADO_PUBLICADA,
                          adjudicatario=None,
                          fecha_adjudicacion=None, fecha_publicacion=dia(-5) + "T10:00:00")
        # Aunque la hayas descartado en Vencimientos: haber salido, ha salido.
        consultas.fijar_prospeccion(self.con, "nueva", estado="descartado")
        [e] = [e for e in consultas.hoy(self.con)["retrasadas"] if e["clave"] == "vigor"]
        self.assertEqual(e["renovacion"]["id"], nueva)

    def test_descartarlo_lo_quita(self):
        self.alta("vigor", fecha_fin_prevista=dia(20))
        consultas.fijar_prospeccion(self.con, "vigor", estado="descartado")
        self.assertEqual(self.claves(), [])


class TestCierran(Base):
    def test_solo_lo_que_sigues_y_cierra_pronto(self):
        for clave, plazo, estado in (("pronto", 5, "siguiendo"), ("tarde", 60, "siguiendo"),
                                     ("sin_mirar", 5, None), ("presentada", 3, "presentada")):
            lic_id = self.alta(clave, estado=ESTADO_PUBLICADA, adjudicatario=None,
                               fecha_adjudicacion=None,
                               fecha_limite_presentacion=dia(plazo) + "T23:00:00")
            if estado:
                db.fijar_revision(self.con, lic_id, estado=estado)
        h = consultas.hoy(self.con)
        self.assertEqual([it["dias_restantes"] for it in h["cierran"]], [3, 5])
        self.assertEqual([it["id_externo"] for it in h["cierran_sin_revisar"]], ["sin_mirar"])


class TestSinRevisar(Base):
    def abierta(self, clave, plazo, puntos=3.0, *, dudosa=0, **kw):
        lic_id = self.alta(clave, estado=ESTADO_PUBLICADA, adjudicatario=None,
                           fecha_adjudicacion=None, fecha_publicacion=dia(-5) + "T10:00:00",
                           fecha_limite_presentacion=dia(plazo) + "T23:00:00", **kw)
        self.con.execute("UPDATE matches SET puntuacion = ?, dudosa = ? WHERE licitacion_id = ?",
                         (puntos, dudosa, lic_id))
        self.con.commit()
        return lic_id

    def nombres(self, bloque):
        return [it["id_externo"] for it in consultas.hoy(self.con)[bloque]]

    def test_lo_que_cierra_pronto_sin_mirar_y_lo_que_mejor_encaja(self):
        self.abierta("cierra-despues", 9, 9.0)
        self.abierta("cierra-antes", 2, 1.0)
        for i in range(7):
            self.abierta(f"mejor{i}", 40, 8.0 - i)
        self.assertEqual(self.nombres("cierran_sin_revisar"), ["cierra-antes", "cierra-despues"])
        # Las cinco mejores, sin repetir la de 9 puntos, que ya sale arriba.
        self.assertEqual(self.nombres("mejores_sin_revisar"), [f"mejor{i}" for i in range(5)])

    def test_ni_dudosas_ni_sistemas_dinamicos_ni_lo_ya_mirado(self):
        self.abierta("dudosa", 5, dudosa=1)
        self.abierta("sda", 5, sda=True)
        db.fijar_revision(self.con, self.abierta("vista", 5), estado="vista")
        db.fijar_revision(self.con, self.abierta("descartada", 40), estado="descartado")
        self.assertEqual(self.nombres("cierran_sin_revisar"), [])
        self.assertEqual(self.nombres("mejores_sin_revisar"), [])

    def test_el_numero_de_la_barra_es_lo_que_queda_por_mirar(self):
        """Con lo vencido decía 618, y solo 47 se podían mirar todavía."""
        self.abierta("en-plazo", 20)
        self.abierta("vencida", -20)
        r = consultas.resumen(self.con)
        self.assertEqual((r["por_revisar"], r["sin_revisar"]), (1, 2))
        self.assertEqual(consultas.hoy(self.con)["por_revisar"], r["por_revisar"])


class TestPorHTTP(Base):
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

    def test_apuntar_avisar_y_dar_por_vista(self):
        self.alta("k", fecha_fin_prevista=dia(20))
        codigo, p = self.pedir("/api/prospeccion", {"clave": "k", "llamar_el": dia(0)})
        self.assertEqual((codigo, p["llamar_el"]), (200, dia(0)))
        self.assertEqual(self.pedir("/api/hoy")[1]["llamadas"][0]["clave"], "k")
        self.assertEqual(len(self.pedir("/api/avisos-al-abrir")[1]["llamadas"]), 1)
        self.pedir("/api/avisos-al-abrir/vistos", {"llamadas": ["k"]})
        self.assertEqual(self.pedir("/api/avisos-al-abrir")[1]["llamadas"], [])

    def test_lo_que_no_vale_es_un_400(self):
        for cuerpo in ({"clave": "k", "llamar_el": "mañana"}, {"clave": "k", "llamar_el": 7}):
            with self.subTest(cuerpo):
                self.assertEqual(self.pedir("/api/prospeccion", cuerpo)[0], 400)
        self.assertEqual(self.pedir("/api/vencimientos?orden=color")[0], 400)

    def test_los_sistemas_dinamicos(self):
        self.assertEqual(self.pedir("/api/sda"), (200, {"items": [], "sin_decidir": 0}))


if __name__ == "__main__":
    unittest.main()
