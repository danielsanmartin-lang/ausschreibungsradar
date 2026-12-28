"""Conector del Bekanntmachungsservice: parseo, troceado y caché.

Las fixtures son descargas REALES del servicio (datos CC0), una por cada caso que el
conector tiene que saber leer. Lo que se protege aquí no es que el parseo funcione —eso
se ve enseguida— sino tres cosas que fallan en silencio:

- que los dos sabores de XML eForms den el plazo (si un cambio de namespaces rompe uno,
  la mitad de las fichas se quedan sin fecha de cierre y nadie ve un error);
- que los ficheros de un ZIP se recorran ORDENADOS, para que la versión 02 no la pise la
  01;
- que un tramo del mes en curso no se guarde en caché como si estuviera cerrado.
"""

import io
import json
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest import mock

from radar import net, progreso
from radar.sources import eforms
from radar.sources.oeffentlichevergabe import FuenteOeffentlicheVergabe, parsear_release

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def casos():
    datos = json.loads((FIXTURES / "ov_ocds_muestra.json").read_text())
    return {c["caso"]: c["payload"] for c in datos["casos"]}


class TestParseo(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.casos = casos()
        cls.lics = {k: parsear_release(v) for k, v in cls.casos.items()}

    def test_ninguna_muestra_real_se_cae(self):
        for nombre, lic in self.lics.items():
            with self.subTest(caso=nombre):
                self.assertIsNotNone(lic)

    def test_apunta_de_que_vorinformation_dice_venir(self):
        """BT-125, para enlazarlas (`radar/enlaces.py`). Con el número de TED no se puede:
        aquí no hay ningún anuncio que se llame así."""
        payload = json.loads(json.dumps(next(iter(self.casos.values()))))
        uuid = "3a9c9e5e-29d0-4894-8647-7f7d7172fec4"
        payload["releases"][0]["relatedProcesses"] = [
            {"relationship": ["planning"], "scheme": "ocid", "identifier": "384770-2026"},
            {"relationship": ["planning"], "scheme": "ocid", "identifier": uuid + "-01"}]
        self.assertEqual(parsear_release(payload).raw["vorinformation"], [uuid])
        payload["releases"][0]["relatedProcesses"].pop()
        self.assertNotIn("vorinformation", parsear_release(payload).raw)

    def test_los_campos_que_decide_un_comercial_en_diez_segundos(self):
        lic = self.lics["tender completo (CPV + documentos + lotes + importe)"]
        self.assertTrue(lic.objeto)
        self.assertTrue(lic.organo)
        self.assertTrue(lic.cpv)
        self.assertTrue(lic.urls_pliegos)
        self.assertTrue(lic.url_detalle.startswith("https://oeffentlichevergabe.de/ui/de/"))
        self.assertEqual(lic.fuente, "oeffentlichevergabe")

    def test_ningun_procedimiento_se_queda_en_ingles(self):
        """`procurementMethodDetails` llega en inglés aunque el resto venga en alemán.
        Un valor sin traducir a la vista es un aviso de que falta un mapeo; peor sería
        traducirlo mal, así que lo que no está en la tabla se deja pasar y salta aquí."""
        ingleses = {"Open", "Restricted", "Negotiated", "Public", "Direct", "Other"}
        for nombre, lic in self.lics.items():
            if not lic.procedimiento:
                continue
            with self.subTest(caso=nombre):
                self.assertNotIn(lic.procedimiento.split()[0], ingleses, lic.procedimiento)

    def test_el_ocid_es_lo_que_agrupa(self):
        lic = self.lics["tender completo (CPV + documentos + lotes + importe)"]
        self.assertTrue(lic.id_procedimiento)
        self.assertIn(
            lic.id_procedimiento.replace("-", "")[-16:].lower(),
            lic.clave_grupo.replace("-", "").lower(),
        )

    def test_una_aufhebung_no_se_da_por_viva(self):
        """`awards[].status == unsuccessful` es una Aufhebung: el procedimiento se anula
        sin adjudicar. Darla por viva manda a alguien a preparar una oferta para algo que
        ya no existe, y son 393 al mes."""
        lic = self.lics["Aufhebung: award unsuccessful"]
        self.assertEqual(lic.estado, "aufgehoben")

    def test_una_vorinformation_es_estado_previo(self):
        self.assertEqual(self.lics["planning / Vorinformation"].estado, "vorinformation")

    def test_un_anuncio_sin_tag_pero_con_contrato_esta_formalizado(self):
        self.assertEqual(self.lics["sin tag (relevado de service.bund.de)"].estado,
                         "vergeben")

    def test_en_un_acuerdo_marco_salen_todas_las_ganadoras(self):
        """Van unidas con « · », que es como las separa `consultas.empresas_en` para los
        rankings. Quedarse con la primera escondía a las otras diecinueve."""
        lic = self.lics["adjudicación con VARIOS proveedores (acuerdo marco)"]
        nombres = lic.adjudicatario.split(" · ")
        self.assertGreater(len(nombres), 1)
        self.assertEqual(len(nombres), len(set(nombres)))

    def test_un_importe_en_otra_moneda_no_se_guarda_como_si_fueran_euros(self):
        """Solo uno de cada 1.788 viene en otra moneda, pero un número sin su moneda en
        una columna que después se suma y se ordena es la forma más barata de que la
        analítica mienta."""
        self.assertIsNone(self.lics["moneda que no es EUR"].valor_estimado)

    def test_el_bundesland_sale_del_lugar_de_ejecucion(self):
        lic = self.lics["tender completo (CPV + documentos + lotes + importe)"]
        self.assertEqual(lic.raw["nuts_origen"], "leistungsort")
        self.assertTrue(lic.bundesland)

    def test_si_no_hay_lugar_de_ejecucion_vale_el_de_la_vergabestelle(self):
        """El cruce del comprador NO puede hacerse solo por `buyer.id`: hay anuncios
        donde eso es el número de registro mercantil («HRB 20680») mientras que en
        `parties` el id es el local del anuncio («ORG-0001»). Cruzando solo por id, el
        comprador no se encontraba y se perdía su NUTS."""
        lic = self.lics["region solo del comprador, no del item"]
        self.assertEqual(lic.raw["nuts_origen"], "vergabestelle")
        self.assertEqual(lic.bundesland, "Nordrhein-Westfalen")

    def test_raw_se_queda_pequeno(self):
        """Volcar el release entero son 5,5 kB por anuncio: sobre dos años de histórico,
        más de 4 GB de base por una decisión de una línea."""
        for nombre, lic in self.lics.items():
            with self.subTest(caso=nombre):
                self.assertLess(len(json.dumps(lic.raw, ensure_ascii=False)), 6000)

    def test_un_payload_vacio_no_revienta(self):
        self.assertIsNone(parsear_release({}))
        self.assertIsNone(parsear_release({"releases": []}))
        self.assertIsNone(parsear_release({"releases": [{"tender": {}}]}))


class TestEForms(unittest.TestCase):
    """El ZIP mezcla dos sabores de XML y hay que leer los dos.

    Los eForms-DE nativos usan prefijos `cbc:`/`cac:`; los relevados desde
    service.bund.de llegan con prefijos numerados (`ns8:`, `ns7:`) y con menos
    contenido. Un parser atado a los prefijos dejaría la mitad de los plazos en NULL sin
    que fallara nada: la bandeja se llenaría de fichas «sin plazo» y parecería que
    Alemania no publica las fechas de cierre.
    """

    def _leer(self, nombre):
        return eforms.leer((FIXTURES / nombre).read_bytes())

    def test_el_plazo_sale_del_eforms_nativo(self):
        self.assertEqual(self._leer("ov_eforms_estandar.xml")["plazo"],
                         "2026-10-20T12:00:00")

    def test_y_tambien_del_relevado_de_service_bund_de(self):
        self.assertEqual(self._leer("ov_eforms_relevado.xml")["plazo"],
                         "2026-10-06T10:00:00")

    def test_la_fecha_y_la_hora_llegan_separadas_y_sin_desplazamiento(self):
        """`EndDate` es `2026-10-20+02:00` y `EndTime` es `12:00:00+02:00`. Se combinan y
        se les quita el desplazamiento: `model._fecha_iso` no tiene patrón para
        `%Y-%m-%d%z`, y mezclar en la misma columna valores con y sin desplazamiento
        rompe las comparaciones de fechas de las consultas."""
        plazo = self._leer("ov_eforms_estandar.xml")["plazo"]
        self.assertNotIn("+", plazo)
        self.assertRegex(plazo, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")

    def test_el_geschaeftszeichen_sale_del_nativo(self):
        """No está en el OCDS: el `tender.id` de ahí es un uuid sintético."""
        self.assertEqual(self._leer("ov_eforms_estandar.xml")["expediente"], "MPE 09/2026")

    def test_el_relevado_no_trae_geschaeftszeichen_y_no_se_inventa(self):
        self.assertIsNone(self._leer("ov_eforms_relevado.xml").get("expediente"))


def zip_ocds(*pares) -> bytes:
    """Un ZIP de mentira con (nombre, objeto) por anuncio."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for nombre, objeto in pares:
            zf.writestr(nombre, json.dumps({"releases": [{
                "id": nombre.rsplit("-", 1)[0], "ocid": "ocds-x-" + nombre.rsplit("-", 1)[0],
                "date": "2026-08-01T00:00:00+02:00", "tag": ["tender"],
                "buyer": {"name": "Vergabestelle"},
                "tender": {"title": objeto},
            }]}))
    return buffer.getvalue()


def zip_eforms() -> bytes:
    """Los dos sabores de XML, con los nombres de los JSON a los que acompañan."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("a-01.xml", (FIXTURES / "ov_eforms_estandar.xml").read_bytes())
        zf.writestr("x-01.xml", (FIXTURES / "ov_eforms_relevado.xml").read_bytes())
    return buffer.getvalue()


class BaseTramos(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.cache = Path(self.dir.name)
        self.pedidos = []

    def _fuente(self, **kwargs):
        kwargs.setdefault("hoy", date(2026, 9, 17))
        kwargs.setdefault("con_eforms", False)
        return FuenteOeffentlicheVergabe(dir_cache=self.cache, **kwargs)

    def _bajar_a_fichero(self, url, destino, **kwargs):
        self.pedidos.append(url)
        destino.parent.mkdir(parents=True, exist_ok=True)
        if "Accept" in (kwargs.get("cabeceras") or {}) and "eforms" in kwargs["cabeceras"]["Accept"]:
            destino.write_bytes(zip_eforms())
        else:
            destino.write_bytes(zip_ocds(("a-01.json", "Awareness-Plattform")))
        return destino

    def _descargar(self, url, **kwargs):
        self.pedidos.append(url)
        return zip_ocds(("b-01.json", "Phishing-Simulation")), {}, 200

    def _consumir(self, generador):
        with mock.patch.object(net, "descargar_a_fichero", self._bajar_a_fichero), \
             mock.patch.object(net, "descargar", self._descargar):
            return list(generador)


class TestCache(BaseTramos):
    def test_un_mes_cerrado_se_baja_una_vez_y_se_reaprovecha(self):
        f = self._fuente()
        self._consumir(f._tramo("pubMonth", "2026-03"))
        self.assertEqual(len(self.pedidos), 1)
        self._consumir(f._tramo("pubMonth", "2026-03"))
        self.assertEqual(len(self.pedidos), 1, "la segunda vez sale de la caché")
        self.assertTrue((self.cache / "ov_ocds_2026-03.zip").exists())

    def test_el_ultimo_dia_que_se_pide_es_ayer(self):
        """No es una precaución nuestra: el servicio devuelve 400 para el día de hoy
        —«The specified pubDay exceeds the allowed range. It must lie in the past»—, así
        que todo lo descargable está cerrado por definición y se puede cachear."""
        f = self._fuente()
        self.assertEqual(f.ultimo_dia, date(2026, 9, 16))
        self._consumir(f.incremental("2026-09-14"))
        self.assertNotIn("2026-09-17", " ".join(self.pedidos))

    def test_el_mes_en_curso_se_pide_dia_a_dia(self):
        """Un mes a medias no se puede cachear entero, pero sus días terminados sí."""
        f = self._fuente(meses_atras=None)
        self._consumir(f.historico(2026))
        de_septiembre = [u for u in self.pedidos if "pubDay=2026-09" in u]
        self.assertEqual(len(de_septiembre), 16, "del 1 al 16; el 17 es hoy y aún no existe")
        self.assertNotIn("pubMonth=2026-09", " ".join(self.pedidos),
                         "el mes a medias no se cachea entero")
        self.assertEqual(len(list(self.cache.glob("ov_ocds_2026-09-*.zip"))), 16)


class TestCursor(BaseTramos):
    def test_el_cursor_se_queda_en_el_ultimo_dia_traido(self):
        """Todos los días que se pueden pedir están cerrados, así que el cursor puede
        avanzar sin miedo: no hay ningún día a medias que haya que volver a pedir."""
        f = self._fuente()
        self._consumir(f.incremental("2026-09-13"))
        self.assertEqual(f.cursor_nuevo(), "2026-09-16")

    def test_pide_desde_el_dia_siguiente_al_cursor(self):
        f = self._fuente()
        self._consumir(f.incremental("2026-09-14"))
        dias = [u.split("=")[-1] for u in self.pedidos]
        self.assertEqual(dias, ["2026-09-15", "2026-09-16"])

    def test_sin_cursor_pide_una_ventana_corta(self):
        """El histórico lo trae `historico()`; la primera ingesta no tiene por qué bajar
        un mes entero para nada."""
        f = self._fuente(dias_primera_vez=3)
        self._consumir(f.incremental(None))
        self.assertEqual([u.split("=")[-1] for u in self.pedidos],
                         ["2026-09-14", "2026-09-15", "2026-09-16"])

    def test_un_cursor_corrupto_no_tumba_la_ingesta(self):
        f = self._fuente(dias_primera_vez=2)
        self._consumir(f.incremental("lo-que-sea"))
        self.assertEqual(len(self.pedidos), 2)


class TestHistoricoPorMeses(BaseTramos):
    def test_un_mes_caido_no_se_lleva_los_otros_once(self):
        """Donde un año es UN fichero, el try del pipeline basta. Aquí un año son doce
        descargas: sin try por mes, una caída en marzo se llevaría de abril a diciembre.
        """
        def falla_en_marzo(url, destino, **kwargs):
            self.pedidos.append(url)
            if "2025-03" in url:
                raise net.ErrorRed("se cortó la conexión")
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(zip_ocds(("a-01.json", "x")))
            return destino

        f = self._fuente()
        with mock.patch.object(net, "descargar_a_fichero", falla_en_marzo):
            fichas = list(f.historico(2025))
        self.assertEqual(len(fichas), 11, "los otros once meses entran igual")

    def test_si_no_entra_ningun_mes_la_fuente_se_marca_como_caida(self):
        def siempre_falla(url, destino, **kwargs):
            raise net.ErrorRed("caída")

        f = self._fuente()
        with mock.patch.object(net, "descargar_a_fichero", siempre_falla):
            with self.assertRaises(net.ErrorRed):
                list(f.historico(2025))

    def test_un_mes_sin_nada_publicado_no_es_una_averia(self):
        def no_existe(url, destino, **kwargs):
            self.pedidos.append(url)
            if "2025-03" in url:
                raise net.ErrorRed("no hay nada", codigo=404)
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(zip_ocds(("a-01.json", "x")))
            return destino

        f = self._fuente()
        with mock.patch.object(net, "descargar_a_fichero", no_existe):
            fichas = list(f.historico(2025))
        self.assertEqual(len(fichas), 11)

    def test_un_anio_fuera_de_la_ventana_devuelve_cero_y_NO_lanza(self):
        """Si lanzara, el pipeline marcaría la fuente entera como fallida por pedir un
        año que sencillamente no se quiere."""
        f = self._fuente(meses_atras=24)
        self.assertEqual(self._consumir(f.historico(2020)), [])
        self.assertEqual(self.pedidos, [])

    def test_la_ventana_recorta_dentro_del_anio(self):
        """`meses_atras=24` desde septiembre de 2026 empieza en octubre de 2024."""
        f = self._fuente(meses_atras=24)
        self._consumir(f.historico(2024))
        meses = sorted(u.split("=")[-1] for u in self.pedidos)
        self.assertEqual(meses, ["2024-10", "2024-11", "2024-12"])

    def test_no_se_piden_meses_futuros(self):
        f = self._fuente(meses_atras=None)
        self._consumir(f.historico(2026))
        self.assertNotIn("2026-10", " ".join(self.pedidos))


class TestOrdenDeLosFicheros(BaseTramos):
    def test_la_version_02_no_la_pisa_la_01(self):
        """Medido: 126 uuids aparecen con varias versiones dentro de un mismo ZIP
        mensual. Con el orden de archivo, la 01 puede procesarse DESPUÉS de la 02: la
        última escritura gana y en la base queda la versión vieja, con su estado y su
        plazo obsoletos, y con la huella «correcta» según esa versión vieja, así que no
        se vuelve a corregir nunca."""
        def desordenado(url, destino, **kwargs):
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(zip_ocds(("x-02.json", "corregido"),
                                         ("x-01.json", "original")))
            return destino

        f = self._fuente()
        with mock.patch.object(net, "descargar_a_fichero", desordenado):
            fichas = list(f._tramo("pubMonth", "2026-03"))
        self.assertEqual([l.objeto for l in fichas], ["original", "corregido"],
                         "la última en procesarse tiene que ser la versión más alta")


class TestProgreso(BaseTramos):
    def test_la_barra_sabe_cuantos_ficheros_van_de_cuantos(self):
        f = self._fuente()
        with mock.patch.object(progreso, "subtarea") as subtarea:
            self._consumir(f._tramo("pubMonth", "2026-03"))
        llamadas = [c.args for c in subtarea.call_args_list]
        self.assertIn((0, 0), llamadas, "se resetea antes de descargar")
        self.assertIn((1, 1), llamadas, "y luego cuenta con total conocido")

    def test_la_busqueda_de_cada_dia_sabe_cuantos_dias_le_quedan(self):
        """El servicio no dice cuánto pesa lo que manda, pero los días sí se saben."""
        f = self._fuente(con_eforms=True)
        with mock.patch.object(progreso, "avance") as avance:
            self._consumir(f.incremental("2026-09-14"))
        self.assertEqual(len({c.args[1] for c in avance.call_args_list}), 1, "el total, fijo")
        hechos = [c.args[0] for c in avance.call_args_list]
        self.assertEqual(hechos[0], 0)
        self.assertEqual(hechos, sorted(hechos), "la barra no puede ir hacia atrás")
        # Mientras baja se cuenta con lo que suele pesar cada fichero.
        self.assertTrue(any(c.kwargs["parte"] and c.kwargs["bytes_tipicos"]
                            for c in avance.call_args_list))

    def test_en_la_carga_del_historico_no_se_calcula(self):
        f = self._fuente()
        with mock.patch.object(progreso, "avance") as avance:
            self._consumir(f._tramo("pubMonth", "2026-03"))
        avance.assert_not_called()


class TestCruceDeFormatos(BaseTramos):
    def test_se_cruza_por_nombre_de_fichero(self):
        """Los nombres coinciden exactamente entre los dos formatos —comprobado sobre un
        día entero: 1.180 y 1.180, cero huérfanos— así que no hay que interpretar ids."""
        f = self._fuente(con_eforms=True)
        (lic,) = self._consumir(f._tramo("pubDay", "2026-09-16"))
        self.assertEqual(lic.expediente, "MPE 09/2026")
        self.assertEqual(lic.fecha_limite_presentacion, "2026-10-20T12:00:00")
        self.assertEqual(len(self.pedidos), 2, "uno por formato")

    def test_sin_eforms_la_ficha_sale_igual_pero_sin_plazo(self):
        def solo_ocds(url, destino, **kwargs):
            if "eforms" in kwargs["cabeceras"]["Accept"]:
                raise net.ErrorRed("caído")
            return self._bajar_a_fichero(url, destino)

        f = self._fuente(con_eforms=True)
        with mock.patch.object(net, "descargar_a_fichero", solo_ocds), \
             self.assertLogs("radar.sources.oeffentlichevergabe", "WARNING"):
            (lic,) = list(f._tramo("pubDay", "2026-09-16"))
        self.assertEqual(lic.objeto, "Awareness-Plattform")
        self.assertIsNone(lic.fecha_limite_presentacion)

    def test_la_frescura_es_la_del_anuncio_mas_reciente(self):
        f = self._fuente()
        self.assertIsNone(f.frescura())
        self._consumir(f._tramo("pubDay", "2026-09-16"))
        self.assertEqual(f.frescura()[:10], "2026-08-01")


class TestImportesDelEForms(unittest.TestCase):
    """El OCDS trae importe en el 9 % de los anuncios y el eForms en el 19 %: leerlo aquí
    duplica la cobertura, medido sobre un día entero. El 79 % restante no lo publica en
    ningún sitio, y eso no es un fallo sino el mercado: en Alemania no hay obligación
    general de publicar el valor estimado."""

    def _leer(self, nombre):
        return eforms.leer((FIXTURES / nombre).read_bytes())

    def test_lo_que_declara_el_eforms_se_recoge(self):
        datos = self._leer("ov_eforms_estandar.xml")
        alguno = datos.get("valor_estimado") or datos.get("importe_adjudicacion")
        self.assertTrue(alguno is None or alguno > 0)

    def test_el_ocds_manda_sobre_el_eforms(self):
        """El de fuera solo RELLENA: el OCDS es la fuente normalizada."""
        payload = {"releases": [{
            "id": "x", "ocid": "ocds-x", "date": "2026-09-01T00:00:00+02:00",
            "tag": ["tender"], "buyer": {"name": "V"},
            "tender": {"title": "t", "value": {"amount": 1000.0, "currency": "EUR"}},
        }]}
        lic = parsear_release(payload, valor_estimado=999999.0)
        self.assertEqual(lic.valor_estimado, 1000.0)

    def test_pero_lo_rellena_cuando_el_ocds_no_lo_trae(self):
        payload = {"releases": [{
            "id": "x", "ocid": "ocds-x", "date": "2026-09-01T00:00:00+02:00",
            "tag": ["tender"], "buyer": {"name": "V"}, "tender": {"title": "t"},
        }]}
        lic = parsear_release(payload, valor_estimado=250000.0)
        self.assertEqual(lic.valor_estimado, 250000.0)

    @staticmethod
    def _con_valor(importe, moneda="EUR"):
        return eforms.leer(f"""<ContractNotice><ProcurementProject><RequestedTenderTotal>
            <EstimatedOverallContractAmount currencyID="{moneda}">{importe}</EstimatedOverallContractAmount>
            </RequestedTenderTotal></ProcurementProject></ContractNotice>""".encode())

    def test_una_moneda_que_no_es_euro_se_descarta(self):
        self.assertEqual(self._con_valor(50000)["valor_estimado"], 50000)
        self.assertNotIn("valor_estimado", self._con_valor(50000, "USD"))

    def test_un_importe_de_relleno_no_es_un_importe(self):
        """El formulario obliga a poner una cifra, y quien no la quiere publicar escribe 0,
        0,01 o 1. En un día, 160 de 830 importes eran uno de esos tres."""
        for relleno in ("0", "0.01", "1.00"):
            with self.subTest(importe=relleno):
                self.assertNotIn("valor_estimado", self._con_valor(relleno))
        payload = {"releases": [{"id": "x", "tag": ["tender"], "tender": {
            "title": "t", "value": {"amount": 1, "currency": "EUR"}}}]}
        self.assertIsNone(parsear_release(payload).valor_estimado)


def aviso(cuerpo: str, raiz: str = "ContractNotice") -> dict:
    return eforms.leer(f"<{raiz}>{cuerpo}</{raiz}>".encode())


def lote(cuerpo: str, numero: str = "LOT-0001") -> str:
    return f"<ProcurementProjectLot><ID>{numero}</ID>{cuerpo}</ProcurementProjectLot>"


class TestPlazo(unittest.TestCase):
    def test_con_teilnahmewettbewerb_manda_la_solicitud_de_participacion(self):
        """Lo primero que vence es el Teilnahmeantrag: cuando se abre el plazo de ofertas,
        quien no lo presentó ya está fuera."""
        datos = aviso(lote("""<TenderingProcess>
            <TenderSubmissionDeadlinePeriod><EndDate>2027-03-01+01:00</EndDate>
              <EndTime>12:00:00+01:00</EndTime></TenderSubmissionDeadlinePeriod>
            <ParticipationRequestReceptionPeriod><EndDate>2027-01-25+01:00</EndDate>
              <EndTime>10:00:00+01:00</EndTime></ParticipationRequestReceptionPeriod>
            </TenderingProcess>"""))
        self.assertEqual(datos["plazo"], "2027-01-25T10:00:00")

    def test_con_varios_lotes_el_mas_temprano(self):
        def con(dia):
            return (f"<TenderingProcess><TenderSubmissionDeadlinePeriod><EndDate>{dia}</EndDate>"
                    "</TenderSubmissionDeadlinePeriod></TenderingProcess>")
        datos = aviso(lote(con("2027-02-10")) + lote(con("2027-02-03"), "LOT-0002"))
        self.assertEqual(datos["plazo"], "2027-02-03")


class TestCriterios(unittest.TestCase):
    @staticmethod
    def _criterio(tipo, peso=None, unidad="per-exa"):
        parametro = "" if peso is None else f"""<UBLExtensions><AwardCriterionParameter>
            <ParameterCode listName="number-weight">{unidad}</ParameterCode>
            <ParameterNumeric>{peso}</ParameterNumeric></AwardCriterionParameter></UBLExtensions>"""
        return (f"<SubordinateAwardingCriterion>{parametro}"
                f"<AwardingCriterionTypeCode>{tipo}</AwardingCriterionTypeCode>"
                f"<Name>{tipo}</Name></SubordinateAwardingCriterion>")

    def _leer(self, *criterios):
        return aviso(lote("<TenderingTerms><AwardingTerms><AwardingCriterion>"
                          + "".join(criterios)
                          + "</AwardingCriterion></AwardingTerms></TenderingTerms>"))

    def test_porcentajes(self):
        datos = self._leer(self._criterio("price", 40), self._criterio("quality", 60))
        self.assertEqual((datos["peso_precio"], datos["peso_tecnico"]), (40, 60))

    def test_los_puntos_se_reparten_sobre_su_total(self):
        datos = self._leer(self._criterio("cost", 20, "poi-exa"),
                           self._criterio("quality", 60, "poi-exa"))
        self.assertEqual((datos["peso_precio"], datos["peso_tecnico"]), (25, 75))

    def test_solo_el_precio_es_un_cien_por_cien_aunque_no_lleve_peso(self):
        self.assertEqual(self._leer(self._criterio("price"))["peso_precio"], 100)

    def test_un_orden_de_importancia_no_es_un_peso(self):
        datos = self._leer(self._criterio("price", 1, "ord-imp"),
                           self._criterio("quality", 2, "ord-imp"))
        self.assertNotIn("peso_precio", datos)
        self.assertEqual(len(datos["criterios"]), 2)


RESULTADO = """<UBLExtensions><NoticeResult>
  <TotalAmount currencyID="EUR">300000</TotalAmount>
  <LotResult><ID>RES-0001</ID><TenderResultCode>selec-w</TenderResultCode>
    <LotTender><ID>TEN-0001</ID></LotTender><LotTender><ID>TEN-0002</ID></LotTender>
    <LowerTenderAmount currencyID="EUR">90000</LowerTenderAmount>
    <ReceivedSubmissionsStatistics><StatisticsCode>tenders</StatisticsCode>
      <StatisticsNumeric>4</StatisticsNumeric></ReceivedSubmissionsStatistics>
    <ReceivedSubmissionsStatistics><StatisticsCode>t-sme</StatisticsCode>
      <StatisticsNumeric>3</StatisticsNumeric></ReceivedSubmissionsStatistics>
    <SettledContract><ID>CON-0001</ID></SettledContract>
    <TenderLot><ID>LOT-0001</ID></TenderLot></LotResult>
  <LotResult><ID>RES-0002</ID><TenderResultCode>clos-nw</TenderResultCode>
    <TenderLot><ID>LOT-0002</ID></TenderLot></LotResult>
  <LotTender><ID>TEN-0001</ID><LegalMonetaryTotal>
    <PayableAmount currencyID="EUR">100000</PayableAmount></LegalMonetaryTotal>
    <TenderingParty><ID>TPA-0001</ID></TenderingParty></LotTender>
  <LotTender><ID>TEN-0002</ID><LegalMonetaryTotal>
    <PayableAmount currencyID="EUR">150000</PayableAmount></LegalMonetaryTotal>
    <TenderingParty><ID>TPA-0002</ID></TenderingParty></LotTender>
  <SettledContract><ID>CON-0001</ID><IssueDate>2026-12-01+01:00</IssueDate>
    <LotTender><ID>TEN-0001</ID></LotTender></SettledContract>
  <TenderingParty><ID>TPA-0001</ID><Tenderer><ID>ORG-0002</ID></Tenderer>
    <Tenderer><ID>ORG-0003</ID></Tenderer></TenderingParty>
  <TenderingParty><ID>TPA-0002</ID><Tenderer><ID>ORG-0004</ID></Tenderer></TenderingParty>
</NoticeResult><Organizations>
  <Organization><Company><CompanySizeCode>small</CompanySizeCode>
    <PartyIdentification><ID>ORG-0002</ID></PartyIdentification>
    <PartyName><Name>Alpha GmbH</Name></PartyName>
    <PartyLegalEntity><CompanyID>USt.-ID DE 329 214 156</CompanyID></PartyLegalEntity></Company></Organization>
  <Organization><Company><PartyIdentification><ID>ORG-0003</ID></PartyIdentification>
    <PartyName><Name>Beta AG</Name></PartyName>
    <PartyLegalEntity><CompanyID>keine Angabe</CompanyID></PartyLegalEntity></Company></Organization>
  <Organization><Company><PartyIdentification><ID>ORG-0004</ID></PartyIdentification>
    <PartyName><Name>Verlierer KG</Name></PartyName></Company></Organization>
</Organizations></UBLExtensions><NoticeTypeCode>can-standard</NoticeTypeCode>"""


class TestResultado(unittest.TestCase):
    """Quién gana cada lote, por cuánto y contra cuántos: cuatro listas que se señalan."""

    def setUp(self):
        self.datos = aviso(RESULTADO, "ContractAwardNotice")

    def test_gana_quien_tiene_contrato_y_no_todo_el_que_oferto(self):
        uno, dos = self.datos["adjudicaciones"]
        self.assertEqual(uno["adjudicatario"], "Alpha GmbH · Beta AG", "una Bietergemeinschaft")
        self.assertEqual(uno["nif_adjudicatario"], "DE329214156")
        self.assertEqual((uno["num_ofertas"], uno["ofertas_pyme"]), (4, 3))
        self.assertTrue(uno["pyme_ganadora"])
        self.assertEqual((uno["lote"], uno["importe"], uno["formalizacion"]),
                         ("1", 100000, "2026-12-01"))
        self.assertIsNone(dos["adjudicatario"])

    def test_el_importe_es_el_de_los_lotes_adjudicados(self):
        self.assertEqual(self.datos["importe_adjudicacion"], 100000)

    def test_llega_entero_a_la_ficha(self):
        payload = {"releases": [{"id": "x", "ocid": "ocds-x", "tag": ["award"],
                                 "date": "2026-12-16T00:00:00+01:00", "contracts": [{"id": "c"}],
                                 "tender": {"title": "t"}}]}
        lic = parsear_release(payload, **self.datos)
        self.assertEqual(lic.estado, "vergeben")
        self.assertEqual(lic.adjudicatario, "Alpha GmbH · Beta AG")
        self.assertEqual(lic.fecha_formalizacion[:10], "2026-12-01")
        self.assertEqual(len(lic.raw["adjudicaciones"]), 2)

    def test_todos_los_lotes_cerrados_sin_ganador_es_una_aufhebung(self):
        payload = {"releases": [{"id": "x", "tag": ["award"], "tender": {"title": "t"}}]}
        sin = [a for a in self.datos["adjudicaciones"] if a["resultado"] == "clos-nw"]
        self.assertEqual(parsear_release(payload, adjudicaciones=sin).estado, "aufgehoben")


class TestAnulacion(unittest.TestCase):
    PAYLOAD = {"releases": [{"id": "x", "tag": ["tender"], "tender": {"title": "t"}}]}

    def test_una_correccion_que_cancela_retira_el_anuncio(self):
        datos = aviso("<Changes><ChangeReason><ReasonCode>cancel</ReasonCode></ChangeReason></Changes>")
        self.assertEqual(parsear_release(self.PAYLOAD, **datos).estado, "zurueckgezogen")

    def test_una_correccion_cualquiera_no(self):
        datos = aviso("<Changes><ChangeReason><ReasonCode>cor-buy</ReasonCode></ChangeReason></Changes>")
        self.assertEqual(parsear_release(self.PAYLOAD, **datos).estado, "veroeffentlicht")

    def test_terminated_indicator_no_es_una_cancelacion(self):
        """BT-756 dice que se cierra la convocatoria abierta con una Vorinformation. En un
        día real 47 adjudicaciones correctas lo llevaban a `true`."""
        datos = aviso("<TenderingProcess><TerminatedIndicator>true</TerminatedIndicator>"
                      "</TenderingProcess>", "ContractAwardNotice")
        self.assertFalse(datos["anulado"])


class TestLimpieza(unittest.TestCase):
    def test_ust_id(self):
        for crudo in ("DE329214156", "DE 811335517", "USt.-ID DE329214156",
                      "UStID. DE309397839", "DE-129515865", "USt-ID: DE 158 840 613"):
            with self.subTest(crudo=crudo):
                self.assertRegex(eforms.ust_id(crudo), r"^DE\d{9}$")
        for basura in ("keine Angabe", "---", "N.N.", "000", "999999", "entfällt", "t:022894990",
                       "0a9ea480-08e4-4ab6-bf12-d722d0ad54b6", "05515-03004-07", "K. Angaben"):
            with self.subTest(basura=basura):
                self.assertIsNone(eforms.ust_id(basura))

    def test_leitweg_id(self):
        for crudo, bueno in (("0204: 991-1405-10", "991-1405-10"), ("08-A9866-40",) * 2,
                             ("05515-03004-07",) * 2, ("991-02380-92",) * 2):
            with self.subTest(crudo=crudo):
                self.assertEqual(eforms.leitweg_id(crudo), bueno)
        for basura in ("DE164242157", "022894990", "0a9ea480-08e4-4ab6-bf12-d722d0ad54b6",
                       "HRB 19047 B", "06151 12-6603"):
            with self.subTest(basura=basura):
                self.assertIsNone(eforms.leitweg_id(basura))

    def test_la_firma_en_utc_es_el_dia_siguiente_en_berlin(self):
        """El OCDS da «2026-12-14T23:00:00.000Z» para un contrato firmado el 15."""
        self.assertEqual(eforms.hora_berlin("2026-12-14T23:00:00.000Z"), "2026-12-15T00:00:00")
        self.assertEqual(eforms.hora_berlin("2026-07-14T22:00:00Z"), "2026-07-15T00:00:00")
        self.assertEqual(eforms.hora_berlin("2026-12-15+01:00"), "2026-12-15")

    def test_la_fecha_de_relleno_del_formulario_no_es_una_fecha(self):
        self.assertIsNone(eforms.fecha_real("2000-01-01+01:00"))

    def test_numero_de_lote(self):
        self.assertEqual(eforms.num_lote("LOT-0003"), "3")
        self.assertIsNone(eforms.num_lote("LOT-0000"), "es la forma de decir que no hay lotes")


class TestProrrogaYDuracion(unittest.TestCase):
    def test_la_verlaengerungsoption_con_sus_veces(self):
        datos = aviso(lote("""<ProcurementProject><PlannedPeriod>
            <DurationMeasure unitCode="MONTH">24</DurationMeasure></PlannedPeriod>
            <ContractExtension><MaximumNumberNumeric>2</MaximumNumberNumeric><Renewal><Period>
            <Description>Zweimalige Verlängerung um jeweils 12 Monate</Description>
            </Period></Renewal></ContractExtension></ProcurementProject>"""))
        self.assertEqual(datos["duracion_meses"], 24)
        self.assertEqual(datos["prorroga_meses"], 24)

    def test_cero_veces_no_es_una_prorroga(self):
        datos = aviso(lote("""<ProcurementProject><ContractExtension>
            <MaximumNumberNumeric>0</MaximumNumberNumeric></ContractExtension></ProcurementProject>"""))
        self.assertNotIn("prorroga_texto", datos)


class TestDbs(unittest.TestCase):
    @staticmethod
    def _con(codigo):
        return aviso(lote("<TenderingProcess><ContractingSystem><ContractingSystemTypeCode "
                          f'listName="dps-usage">{codigo}</ContractingSystemTypeCode>'
                          "</ContractingSystem></TenderingProcess>"))

    def test_lo_dice_el_anuncio(self):
        self.assertTrue(self._con("dps-list")["sda"])
        self.assertFalse(self._con("none")["sda"])
        self.assertNotIn("sda", aviso(""), "si no lo dice, decide el título")


if __name__ == "__main__":
    unittest.main()
