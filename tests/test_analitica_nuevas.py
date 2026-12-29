"""Los bloques nuevos de la Analítica y la comparación con el año anterior.

Lo que se protege:

- La cuota de mercado: las cinco primeras y «Otras» suman el total de cada año, y cada
  empresa es la misma en todos los años (el color va con la empresa, no con su puesto).
- La evolución mide la MISMA ventana de días en cada año y con la misma perspectiva, no
  da cifras sin casos, y un cambio solo es titular si es grande y no puede ser azar.
- El enlace de consulta previa a licitación solo junta lo seguro: mismo NIF y mismo
  expediente sin mayúsculas ni espacios, con la licitación después, y entra por su índice.
- El calendario de renovaciones cuenta expedientes, no anuncios.
- El Resumen dice cuántos hubo en el mismo periodo un año antes.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from radar import consultas, db
from radar.matching import MOTIVO_AMBIGUO, MOTIVO_FUERTE
from radar.model import (
    ESTADO_ADJUDICADA, ESTADO_ANULADA, ESTADO_PREVIO, ESTADO_RESUELTA, Licitacion,
)

HOY = date.today()


def hace(dias: int) -> str:
    return (HOY - timedelta(days=dias)).isoformat()


class Base(unittest.TestCase):
    def setUp(self):
        consultas._MEMO.clear()
        self.addCleanup(consultas._MEMO.clear)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.con = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(self.con.close)

    def alta(self, ide, *, perfil="p", grupo=None, **campos) -> int:
        base = dict(fuente="prueba", id_externo=ide, objeto=f"Objeto {ide}", organo="Órgano",
                    estado=ESTADO_ADJUDICADA, fecha_publicacion=hace(100), clave_grupo=grupo or f"g-{ide}")
        base.update(campos)
        db.guardar(self.con, Licitacion(**base))
        lic_id = self.con.execute(
            "SELECT id FROM licitaciones WHERE id_externo = ?", (ide,)).fetchone()[0]
        if perfil:
            self.con.execute(
                "INSERT INTO matches (licitacion_id, perfil, puntuacion, motivo, creado_en)"
                " VALUES (?, ?, 3.0, 'm', ?)", (lic_id, perfil, db.ahora()))
        self.con.commit()
        return lic_id


class TestCuota(Base):
    def test_las_cinco_y_otras_suman_el_total_y_no_cambian_de_un_anio_a_otro(self):
        # Siete empresas en dos años; la A gana más en total aunque en 2025 gane poco.
        # Siempre los dos últimos años, que son los que comparan la variación.
        antes, ahora = str(HOY.year - 1), str(HOY.year)
        reparto = {antes: {"A": 4, "B": 1, "C": 1, "D": 1, "E": 1, "F": 1, "G": 1},
                   ahora: {"A": 1, "B": 3, "C": 2, "D": 1, "E": 1, "F": 2, "G": 0}}
        n = 0
        for anio, empresas in reparto.items():
            for empresa, veces in empresas.items():
                for _ in range(veces):
                    n += 1
                    self.alta(f"x{n}", adjudicatario=f"Empresa {empresa} GMBH",
                              fecha_adjudicacion=f"{anio}-01-02", fecha_publicacion=f"{anio}-01-01")
        c = consultas._bloque_cuota(self.con, consultas.Ambito())
        self.assertEqual(c["anios"][-2:], [antes, ahora])
        self.assertEqual(len(c["empresas"]), 5)
        self.assertEqual(c["empresas"][0]["empresa"], "Empresa A GMBH")
        for i in (len(c["anios"]) - 2, len(c["anios"]) - 1):
            suma = sum(e["por_anio"][i]["expedientes"] for e in c["empresas"])
            suma += c["otros"][i]["expedientes"]
            self.assertEqual(suma, c["totales"][i]["expedientes"])
            self.assertAlmostEqual(
                sum(e["por_anio"][i]["cuota"] for e in c["empresas"]) + c["otros"][i]["cuota"],
                100.0, delta=0.5)
        # Entre los dos últimos años: la A pasa de 4 de 10 a 1 de 10.
        self.assertEqual(c["empresas"][0]["variacion"], -30.0)

    def test_un_expediente_cuenta_una_vez_con_su_ultima_adjudicacion(self):
        self.alta("lote-1", grupo="exp", adjudicatario="Primera GMBH", fecha_adjudicacion="2025-01-01")
        self.alta("lote-2", grupo="exp", adjudicatario="Segunda GMBH", fecha_adjudicacion="2025-02-01")
        c = consultas._bloque_cuota(self.con, consultas.Ambito())
        self.assertEqual(c["empresas_distintas"], 1)
        self.assertEqual(c["empresas"][0]["empresa"], "Segunda GMBH")


# Un día fijo para la evolución: con el de hoy, en enero no habría dónde poner los casos.
DIA = date(2026, 10, 15)


class TestEvolucion(Base):
    def setUp(self):
        super().setUp()
        # Fija desde dónde y hasta dónde llegan los datos.
        for nombre, valor in (("_corte_de_datos", "2026-10-15"), ("_cobertura_desde", "2025-01")):
            p = mock.patch(f"radar.consultas._analitica.{nombre}", return_value=valor)
            p.start()
            self.addCleanup(p.stop)

    def evolucion(self, hoy=DIA):
        return consultas._bloque_evolucion(self.con, consultas.Ambito(), hoy)

    def anio(self, e, clave, anio):
        return next(a for a in e["comparado"][clave]["anios"] if a["anio"] == anio)

    def tanda(self, prefijo, n, importe, **campos):
        for i in range(n):
            self.alta(f"{prefijo}{i}", importe_sin_iva=float(importe + i), **campos)

    def test_misma_ventana_de_dias_en_cada_anio(self):
        self.alta("antes-dentro", fecha_publicacion="2025-01-01")
        self.alta("antes-justo", fecha_publicacion="2025-10-15")
        self.alta("antes-fuera", fecha_publicacion="2025-10-16")
        self.alta("este", fecha_publicacion="2026-01-02")
        e = self.evolucion()
        self.assertEqual(self.anio(e, "expedientes", 2025)["valor"], 2)
        self.assertEqual(self.anio(e, "expedientes", 2026)["valor"], 1)
        # El calendario sí los lleva todos.
        self.assertEqual(sum(next(m["meses"] for m in e["por_mes"] if m["anio"] == 2025)), 3)

    def test_sin_casos_suficientes_no_hay_cifra(self):
        self.tanda("pocos", 9, 1000, fecha_publicacion="2026-02-01")
        e = self.evolucion()
        self.assertEqual(e["series"]["importe"], [])
        self.assertIsNone(self.anio(e, "importe", 2026)["valor"])
        self.tanda("mas", 1, 5000, fecha_publicacion="2026-02-02")
        self.assertEqual([(p["trimestre"], p["n"]) for p in self.evolucion()["series"]["importe"]],
                         [("2026-T1", 10)])

    def test_del_anio_anterior_solo_lo_que_ya_se_sabia_tal_dia(self):
        comun = dict(fecha_publicacion="2025-09-01", num_ofertas=1)
        self.alta("a-tiempo", fecha_adjudicacion="2025-10-10", **comun)
        self.alta("tarde", fecha_adjudicacion="2025-12-20", **comun)
        self.assertEqual(self.anio(self.evolucion(), "oferta_unica", 2025)["n"], 1)

    def test_lo_que_se_sabe_al_adjudicar_espera_a_que_madure_el_trimestre(self):
        for t, dia in (("viejo", "2026-01-10"), ("reciente", "2026-08-10")):
            self.tanda(t, 12, 1000, fecha_publicacion=dia, num_ofertas=1)
        series = self.evolucion()["series"]
        self.assertEqual([p["trimestre"] for p in series["oferta_unica"]], ["2026-T1"])
        self.assertEqual([p["trimestre"] for p in series["importe"]], ["2026-T1", "2026-T3"])

    def test_un_cambio_es_firme_solo_si_no_puede_ser_azar(self):
        self.tanda("a", 30, 100_000, fecha_publicacion="2025-03-01")
        self.tanda("b", 30, 50_000, fecha_publicacion="2026-03-01")
        self.assertTrue(self.evolucion()["comparado"]["importe"]["firme"])
        self.assertAlmostEqual(consultas._z_de_rangos([1, 2, 3], [1, 2, 3]), 0)
        self.assertLess(consultas._z_de_rangos([1, 2], [3, 4]), 0)
        self.assertEqual(consultas._z_de_rangos([5] * 30, [5] * 30), 0)
        self.assertEqual(consultas._z_de_proporciones(0, 20, 0, 20), 0)

    def test_enero_sin_datos_del_anio_no_rompe(self):
        self.alta("viejo", fecha_publicacion="2026-03-01")
        e = self.evolucion(date(2027, 1, 2))
        self.assertEqual(self.anio(e, "expedientes", 2027)["valor"], 0)
        self.assertEqual(self.anio(e, "expedientes", 2026)["valor"], 0)

    def test_no_se_compara_con_un_anio_a_medio_cargar(self):
        """De 2024 hay cuatro sueltos de diciembre: la banda de «entre el peor y el mejor año»
        bajaba a cero de enero a noviembre, como si antes no se publicara nada."""
        self.tanda("a", 30, 100_000, fecha_publicacion="2024-03-01")
        self.tanda("b", 30, 50_000, fecha_publicacion="2025-03-01")
        self.tanda("c", 30, 50_000, fecha_publicacion="2026-03-01")
        e = self.evolucion()
        self.assertEqual({m["anio"]: m["completo"] for m in e["por_mes"]},
                         {2024: False, 2025: True, 2026: True})
        for clave in ("importe", "expedientes"):
            self.assertIsNone(self.anio(e, clave, 2024)["valor"], clave)
            self.assertIsNotNone(self.anio(e, clave, 2025)["valor"], clave)
        # Contra un año incompleto ningún cambio es firme, por grande que sea.
        e = self.evolucion(date(2025, 10, 15))
        self.assertFalse(e["comparado"]["importe"]["firme"])
        self.assertFalse(e["comparado"]["expedientes"]["firme"])

    def test_no_depende_del_rango_y_se_calcula_una_vez(self):
        self.alta("uno", fecha_publicacion=f"{HOY.year}-01-02")
        with mock.patch("radar.consultas._analitica._bloque_evolucion",
                        wraps=consultas._bloque_evolucion) as calcula:
            a = consultas.analitica(self.con, desde=f"{HOY.year}-01")
            b = consultas.analitica(self.con, desde="2024-01")
        self.assertEqual(calcula.call_count, 1)
        self.assertIs(a["evolucion"], b["evolucion"])


class TestCobertura(Base):
    def test_unos_anuncios_sueltos_no_son_un_mes_cargado(self):
        self.assertIsNone(consultas._cobertura_desde(self.con))
        for i in range(2):
            self.alta(f"suelto{i}", fecha_publicacion=f"2024-0{i + 5}-10")
        for mes in ("2025-01", "2025-02", "2025-03"):
            for i in range(12):
                self.alta(f"{mes}-{i}", fecha_publicacion=f"{mes}-10")
        self.assertEqual(consultas._cobertura_desde(self.con), "2025-01")


class TestTitulares(unittest.TestCase):
    def datos(self, importes=(100, 100, 100), firme=False, **cambios):
        quieto = {"firme": False, "anios": []}
        d = {
            "evolucion": {"comparado": {
                "importe": {"firme": firme, "anios": [
                    {"anio": 2024 + i, "valor": v, "n": 50} for i, v in enumerate(importes)]},
                "baja": quieto, "expedientes": quieto}},
            "competencia": {"suficiente": True, "expedientes": 100, "pct_oferta_unica": 10,
                            "oferta_unica": 10, "baja_por_ofertas": []},
            "renovaciones": {"expedientes": 0, "meses": 6, "por_mes": [{"mes": f"2027-{m:02d}", "contratos": 0}
                                         for m in range(1, 13)]},
            "incumbentes": {"suficiente": False},
        }
        d.update(cambios)
        return d

    def tipos(self, *a, **k):
        return [t["tipo"] for t in consultas._titulares(self.datos(*a, **k))]

    def test_sin_nada_que_contar_no_se_inventa(self):
        self.assertEqual(self.tipos(), [])

    def test_el_cambio_tiene_que_ser_grande_y_firme(self):
        self.assertEqual(self.tipos((100, 100, 50)), [])
        self.assertEqual(self.tipos((100, 100, 95), firme=True), [])
        self.assertEqual(self.tipos((100, 100, 50), firme=True), ["importe"])

    def test_distingue_volver_a_lo_de_antes_de_seguir_bajando(self):
        vuelve = lambda *v: consultas._titulares(self.datos(v, firme=True))[0]["vuelve"]
        self.assertTrue(vuelve(82, 157, 80))
        self.assertFalse(vuelve(300, 157, 80))
        self.assertFalse(vuelve(None, 157, 80))

    def test_lo_que_vence_pronto_con_su_pico(self):
        meses = [{"mes": f"2027-{m:02d}", "contratos": n}
                 for m, n in enumerate((9, 9, 3, 7, 10, 10), 1)]
        vence = lambda: consultas._titulares(self.datos(renovaciones={
            "expedientes": 48, "meses": 6, "por_mes": meses}))[0]
        t = vence()
        self.assertEqual((t["contratos"], t["antes_de"]), (28, "2027-05"))
        self.assertEqual(t["pico"], {"contratos": 18, "meses": ["2027-01", "2027-02"]})
        meses[2]["contratos"] = 9
        self.assertIsNone(vence()["pico"])   # 18 de 34: repartido por igual

    def test_lo_normal_al_renovar_no_es_una_moneda_al_aire(self):
        inc = lambda repite, n: {"suficiente": True, "repite": repite, "renovaciones": n}
        self.assertEqual(self.tipos(incumbentes=inc(7, 15)), [])
        self.assertEqual(self.tipos(incumbentes=inc(11, 18)), [])
        self.assertEqual(self.tipos(incumbentes=inc(1049, 2857)), ["incumbentes"])
        self.assertEqual(self.tipos(incumbentes=inc(25, 30)), ["incumbentes"])

    def test_tres_como_mucho(self):
        meses = [{"mes": f"2027-{m:02d}", "contratos": 9} for m in range(1, 13)]
        comp = {"suficiente": True, "expedientes": 100, "pct_oferta_unica": 45,
                "oferta_unica": 45, "baja_por_ofertas": []}
        inc = {"suficiente": True, "repite": 2, "renovaciones": 20}
        self.assertEqual(self.tipos((100, 100, 50), firme=True, competencia=comp, incumbentes=inc,
                                    renovaciones={"expedientes": 54, "meses": 6,
                                                  "por_mes": meses}),
                         ["importe", "oferta_unica", "vencen"])


class TestRangoPorDias(Base):
    def test_el_rango_por_dias_no_rompe_el_de_meses(self):
        self.alta("marzo", fecha_publicacion="2025-03-20")
        base, p = consultas._expedientes(None, "2025-03", "2025-03")
        self.assertEqual(self.con.execute(f"SELECT COUNT(*) FROM ({base})", p).fetchone()[0], 1)
        base, p = consultas._expedientes(None, "2025-03-01", "2025-03-19")
        self.assertEqual(self.con.execute(f"SELECT COUNT(*) FROM ({base})", p).fetchone()[0], 0)


class TestEstacionalidad(Base):
    def test_los_que_mas_publican_mes_a_mes(self):
        for i, mes in enumerate(("2024-03-01", "2025-03-01", "2025-07-01")):
            self.alta(f"a{i}", organo="Mucho", fecha_publicacion=mes)
        self.alta("b", organo="Poco", fecha_publicacion="2025-12-01")
        e = consultas._bloque_estacionalidad(self.con, consultas.Ambito(), None, None)
        self.assertEqual([o["organo"] for o in e["organos"]], ["Mucho", "Poco"])
        self.assertEqual(e["organos"][0]["meses"][2], 2)   # marzo, sumando años
        self.assertEqual(e["organos"][0]["meses"][6], 1)
        self.assertEqual(e["maximo"], 2)


class TestRenovacionesPorMes(Base):
    def test_doce_meses_por_expediente_con_sus_incumbentes(self):
        fin = (HOY.replace(day=1) + timedelta(days=40)).replace(day=15)
        self.alta("a1", grupo="exp", adjudicatario="Incumbente AG", fecha_fin_prevista=fin.isoformat())
        self.alta("a2", grupo="exp", adjudicatario="Incumbente AG", fecha_fin_prevista=fin.isoformat())
        self.alta("b", adjudicatario="Otra GMBH", fecha_fin_prevista=fin.isoformat())
        meses = consultas.vencimientos_por_mes(self.con)
        self.assertEqual(len(meses), 12)
        self.assertEqual(meses[0]["mes"], HOY.strftime("%Y-%m"))
        mes = next(m for m in meses if m["mes"] == fin.strftime("%Y-%m"))
        self.assertEqual(mes["contratos"], 2)
        self.assertEqual({i["empresa"] for i in mes["incumbentes"]}, {"Incumbente AG", "Otra GMBH"})

    def test_la_auswertung_cuenta_lo_mismo_que_la_lista(self):
        """Decía «15 en 6 meses» encima del botón que lleva a una lista de 9: contaba también
        lo de encaje dudoso y lo descartado, que en la lista van aparte."""
        fuerte = MOTIVO_FUERTE + '"sensibilisierung cybersicherheit"'
        ambiguo = MOTIVO_AMBIGUO + '"schulung"'
        fin = hace(-60)
        for ide, motivo in (("claro", fuerte), ("fuera", fuerte), ("tarde", fuerte),
                            ("dudoso", ambiguo)):
            lic = self.alta(ide, adjudicatario="Incumbente AG",
                            objeto="Schulung" if ide == "dudoso"
                            else "Sensibilisierung Cybersicherheit",
                            fecha_fin_prevista=hace(-250) if ide == "tarde" else fin)
            self.con.execute("UPDATE matches SET motivo = ? WHERE licitacion_id = ?", (motivo, lic))
        self.con.commit()

        def cifras():
            lista = consultas.vencimientos(self.con, meses=6)
            r = consultas.analitica(self.con)["renovaciones"]
            self.assertEqual(sum(m["contratos"] for m in r["por_mes"]),
                             sum(m["contratos"] for m in lista["por_mes"]))
            return lista["total"], r["expedientes"], r["con_incumbente"]

        self.assertEqual(consultas.vencimientos(self.con, meses=6)["dudosos_total"], 1)
        self.assertEqual(cifras(), (2, 2, 2))
        # Descartar cuenta al momento, aunque la Analítica se recuerde entre peticiones.
        consultas.fijar_prospeccion(self.con, "g-fuera", estado="descartado")
        self.assertEqual(cifras(), (1, 1, 1))


class TestConsultas(Base):
    def setUp(self):
        super().setUp()
        db.crear_indices_diferidos(self.con)

    def consulta(self, ide, **campos):
        return self.alta(ide, fuente="oeffentlichevergabe:markterkundung", estado=ESTADO_PREVIO, **campos)

    def test_enlaza_lo_seguro_y_nada_mas(self):
        self.consulta("c1", organo="Q1", expediente="Exp 2025/7", fecha_publicacion=hace(200),
                      perfil=None)
        self.alta("l1", fuente="oeffentlichevergabe", organo="Q1", expediente="EXP2025/7",
                  fecha_publicacion=hace(100), perfil=None)
        # Mismo expediente, otra Vergabestelle: no es la misma.
        self.consulta("c2", organo="Q2", expediente="X-1", fecha_publicacion=hace(200),
                      perfil=None)
        self.alta("l2", fuente="oeffentlichevergabe", organo="Q9", expediente="X-1",
                  fecha_publicacion=hace(100), perfil=None)
        # La licitación antes de la consulta tampoco.
        self.consulta("c3", organo="Q3", expediente="Y", fecha_publicacion=hace(50), perfil=None)
        self.alta("l3", fuente="oeffentlichevergabe", organo="Q3", expediente="Y",
                  fecha_publicacion=hace(300), perfil=None)
        c = consultas._bloque_consultas(self.con, consultas.Ambito())
        self.assertEqual((c["consultas"], c["enlazadas"]), (3, 1))
        self.assertEqual(c["mediana_dias"], 100)

    def test_las_abiertas_del_ambito_sin_pliego(self):
        abierta = self.consulta("abierta", organo="Q1", expediente="A",
                                fecha_publicacion=hace(10), fecha_limite_presentacion=hace(-10))
        self.consulta("ya-licitada", organo="Q1", expediente="B",
                      fecha_publicacion=hace(10), fecha_limite_presentacion=hace(-10))
        self.alta("su-pliego", fuente="oeffentlichevergabe", organo="Q1", expediente="b",
                  fecha_publicacion=hace(2), perfil=None)
        c = consultas._bloque_consultas(self.con, consultas.Ambito())
        self.assertEqual([it["id"] for it in c["abiertas"]], [abierta])
        self.assertEqual(c["del_ambito"], 2)

    def test_sin_el_indice_no_se_intenta_y_lo_dice(self):
        """Lo crea la búsqueda; abrir la base no puede tardar 18 s (ver INDICES_DIFERIDOS)."""
        self.con.execute(f"DROP INDEX {db.INDICE_CONSULTAS}")
        self.assertEqual(consultas._bloque_consultas(self.con, consultas.Ambito()),
                         {"preparando": True})
        otra = db.conectar(Path(self.dir.name) / "t.db")
        self.addCleanup(otra.close)
        self.assertFalse(db.hay_indice(otra, db.INDICE_CONSULTAS), "conectar no lo crea")

    def test_el_indice_esta_y_se_usa(self):
        indices = {f[0] for f in self.con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'")}
        self.assertIn(db.INDICE_CONSULTAS, indices)
        plan = " ".join(str(tuple(f)) for f in self.con.execute(
            "EXPLAIN QUERY PLAN SELECT 1 FROM licitaciones c JOIN licitaciones l"
            f" ON l.organo = c.organo"
            f" AND {consultas.EXPEDIENTE_NORMALIZADO.format(t='l')}"
            f" = {consultas.EXPEDIENTE_NORMALIZADO.format(t='c')}"
            " WHERE c.fuente = 'x'"))
        self.assertIn(db.INDICE_CONSULTAS, plan)


class TestResumenUnAnioAntes(Base):
    def test_cuenta_el_mismo_periodo_un_anio_antes(self):
        hace_un_anio = (HOY - timedelta(days=365 + 2)).isoformat()
        self.alta("de-hace-un-anio", fecha_publicacion=hace_un_anio)
        self.alta("de-esta-semana", fecha_publicacion=hace(1))
        r = consultas.resumen_novedades(self.con, "semana")
        self.assertEqual(r["total"], 1)
        self.assertEqual(r["anterior"]["total"], 1)
        self.assertNotIn("anterior", consultas.resumen_novedades(self.con, "busqueda"))


class TestAnaliticaAmpliada(Base):
    def test_competencia_criterios_baja_por_ofertas_y_dispersion(self):
        for i in range(16):
            n_of = 1 if i < 6 else 4
            pres = 100_000.0
            adj = 95_000.0 if n_of == 1 else 80_000.0
            self.alta(
                f"c{i}",
                num_ofertas=n_of,
                oferta_mas_baja=adj if n_of >= 2 else None,
                oferta_mas_alta=96_000.0 if n_of >= 2 else None,
                importe_sin_iva=pres,
                importe_adjudicacion=adj,
                peso_precio=50.0,
                peso_tecnico=50.0,
                peso_subjetivo=20.0,
                fecha_publicacion=hace(20),
            )
        comp = consultas._bloque_competencia(self.con, consultas.Ambito(), None, None)
        self.assertTrue(comp["suficiente"])
        self.assertTrue(comp["criterios_mezcla"]["suficiente"])
        self.assertEqual(comp["criterios_mezcla"]["precio"], 50.0)
        self.assertEqual(comp["criterios_mezcla"]["tecnico_auto"], 30.0)
        self.assertEqual(comp["criterios_mezcla"]["subjetivo"], 20.0)
        bajas = {b["etiqueta"]: b for b in comp["baja_por_ofertas"]}
        self.assertEqual(bajas["1 Angebot"]["baja_mediana"], 5.0)
        self.assertEqual(bajas["4–6"]["baja_mediana"], 20.0)
        self.assertEqual(bajas["2–3"]["baja_mediana"], None)
        self.assertTrue(comp["dispersion"]["suficiente"])
        self.assertIsNotNone(comp["dispersion"]["p25"])

    def test_el_reparto_de_criterios_es_la_media_y_suma_100(self):
        """Con medianas, seis de solo precio y seis mixtos daban al precio más de lo suyo."""
        for i in range(12):
            mixto = i % 2 == 1
            self.alta(f"m{i}", peso_precio=40.0 if mixto else 100.0,
                      peso_tecnico=60.0 if mixto else 0.0,
                      peso_subjetivo=40.0 if mixto else 0.0, fecha_publicacion=hace(20))
        m = consultas._bloque_competencia(
            self.con, consultas.Ambito(), None, None)["criterios_mezcla"]
        self.assertEqual((m["precio"], m["tecnico_auto"], m["subjetivo"]), (70.0, 10.0, 20.0))

    def test_un_precio_a_cero_no_entra_en_el_reparto(self):
        """El pliego lo publica dentro de «evaluables mediante fórmulas»: no es que no cuente."""
        for i in range(24):
            self.alta(f"z{i}", peso_precio=60.0 if i < 12 else 0.0,
                      peso_tecnico=40.0 if i < 12 else 100.0,
                      peso_subjetivo=40.0 if i < 12 else 50.0, fecha_publicacion=hace(20))
        m = consultas._bloque_competencia(
            self.con, consultas.Ambito(), None, None)["criterios_mezcla"]
        self.assertEqual((m["expedientes"], m["precio"], m["subjetivo"]), (12, 60.0, 40.0))

    def test_duracion_y_prorrogas(self):
        for i in range(20):
            self.alta(
                f"d{i}",
                duracion_meses=12.0 if i < 10 else 24.0,
                prorroga_meses=12.0 if i % 2 == 0 else None,
                prorroga_texto="12 meses" if i % 2 == 0 else None,
            )
        self.alta("d-out", duracion_meses=999.0)
        d = consultas._bloque_duracion(self.con, consultas.Ambito(), None, None)
        self.assertTrue(d["suficiente"])
        self.assertEqual(d["con_duracion"], 20)
        self.assertEqual(d["mediana_meses"], 18.0)
        self.assertEqual(d["con_prorroga"], 10)
        self.assertEqual(d["mediana_prorroga_meses"], 12.0)
        self.assertEqual(d["excluidos"][0]["expedientes"], 1)

    def test_desiertas_distingue_anuladas_y_resueltas_sin_ganador(self):
        for i in range(16):
            self.alta(f"adj{i}", estado=ESTADO_ADJUDICADA, adjudicatario="Acme GMBH",
                      importe_sin_iva=50_000)
        for i in range(3):
            self.alta(f"des{i}", estado=ESTADO_RESUELTA, adjudicatario=None,
                      importe_sin_iva=15_000)
        self.alta("res-con-ganador", estado=ESTADO_RESUELTA, adjudicatario="Beta GMBH",
                  importe_sin_iva=50_000)
        for i in range(2):
            self.alta(f"anu{i}", estado=ESTADO_ANULADA, adjudicatario=None,
                      importe_sin_iva=15_000)
        des = consultas._bloque_desiertas(self.con, consultas.Ambito(), None, None)
        self.assertTrue(des["suficiente"])
        self.assertEqual(des["cerrados"], 22)
        self.assertEqual(des["adjudicadas"], 17)
        self.assertEqual(des["desiertas"], 3)
        self.assertEqual(des["anuladas"], 2)
        self.assertEqual(des["sin_ganador"], 5)

    def test_actividad_y_comparativa_perfiles(self):
        id1 = self.alta("a1", perfil="Alfa", importe_sin_iva=40_000)
        self.alta("a2", perfil="Alfa", importe_sin_iva=60_000)
        self.alta("b1", perfil="Beta", importe_sin_iva=120_000)
        db.fijar_revision(self.con, id1, estado="descartado", motivo_descarte="importe bajo")
        self.con.commit()
        act = consultas._bloque_actividad(self.con, consultas.Ambito())
        self.assertEqual(act["total"], 3)
        estados = {e["clave"]: e["expedientes"] for e in act["estados"]}
        self.assertEqual(estados["descartado"], 1)
        self.assertEqual(estados["nuevo"], 2)
        self.assertEqual(act["motivos_descarte"], [{"motivo": "importe bajo", "expedientes": 1}])
        comp_tabla = consultas._bloque_comparativa_perfiles(self.con, consultas.Ambito(), None, None)
        self.assertEqual(comp_tabla["modo"], "tabla")
        self.assertEqual({p["perfil"] for p in comp_tabla["perfiles"]}, {"Alfa", "Beta"})
        comp_ref = consultas._bloque_comparativa_perfiles(
            self.con, consultas.Ambito(perfil="Alfa"), None, None)
        self.assertEqual(comp_ref["modo"], "referencia")
        self.assertIn("importe_mediano", comp_ref["referencia"])
        self.assertIsNone(consultas.analitica(self.con, categoria="ciberseguridad")["actividad"])


if __name__ == "__main__":
    unittest.main()
