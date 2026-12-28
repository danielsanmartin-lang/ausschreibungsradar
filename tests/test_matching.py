"""Casos reales verificados contra la fuente. Son el criterio de aceptación:
si estos dejan de pasar, el filtro se ha roto o se ha vuelto ruidoso.

Los positivos con nombre propio salen del Bekanntmachungsservice; los negativos, de
medir el filtro sobre los 22.892 anuncios de un mes entero y mirar qué colaba.
"""
import unittest

from radar import matching
from radar.model import normalizar
from radar.matching import (MOTIVO_AMBIGUO, MOTIVO_CONTEXTO, MOTIVO_FUERTE, cargar_perfiles,
                            encaje_de, evaluar, patron, prefijo_cpv)

# (debe_casar, texto, cpv, importe, fuente, etiqueta)
CASOS = [
    # --- Deben entrar ---------------------------------------------------------------
    (True, "Awareness-Plattform",
     ["72200000"], None, "oeffentlichevergabe",
     "IT-Dienstleistungszentrum des Saarlandes: diana real de agosto"),
    (True, "Projekt 1009: KI-Detektion und -abwehr von Phishing-Emails (KIDAP)",
     ["72000000"], None, "oeffentlichevergabe",
     "BSI, anti-phishing con DMARC y DKIM en el pliego"),
    (True, "Einführung von DMARC, DKIM und SPF für die E-Mail-Infrastruktur des Landes",
     ["72500000"], 250000, "oeffentlichevergabe", "protección del correo"),
    (True, "Secure E-Mail Gateway als Schutz vor Phishing und Schadsoftware",
     ["48730000"], 400000, "oeffentlichevergabe", "pasarela de correo"),
    (True, "Sensibilisierungsmaßnahmen im Bereich Cybersicherheit für die Beschäftigten",
     ["79416000"], 90000, "oeffentlichevergabe", "débil + contexto"),
    (True, "Sensibilisierungsmassnahmen im Bereich Cybersicherheit für die Beschäftigten",
     ["79416000"], 90000, "oeffentlichevergabe", "la misma con ss en vez de ß"),
    (True, "SENSIBILISIERUNGSMASSNAHMEN IM BEREICH CYBERSICHERHEIT",
     ["79416000"], 90000, "oeffentlichevergabe", "y la misma en mayúsculas"),
    (True, "Schulungen zur IT-Sicherheit für Mitarbeitende der Stadtverwaltung",
     ["80500000"], 60000, "oeffentlichevergabe", "el guion hace de límite de palabra"),
    (True, "E-Learning-Plattform Informationssicherheit nach BSI IT-Grundschutz",
     ["80533100"], 120000, "oeffentlichevergabe", "e-learning + IT-Grundschutz"),
    (True, "Security Awareness Training für Beschäftigte",
     [], 45000, "oeffentlichevergabe", "sin CPV: el texto se basta"),
    (True, "Rahmenvertrag Schulungen: Awareness-Schulung IT-Sicherheit, Brandschutz "
           "und Erste Hilfe",
     ["80500000"], 300000, "oeffentlichevergabe",
     "Sammelausschreibung: por esto `ausschluss` va casi vacío"),
    (True, "Beratung zu Ausfallsicherheit und Phishing-Simulationen",
     ["72500000"], 80000, "oeffentlichevergabe",
     "excluir «ausfallsicherheit» se habría llevado este acierto"),
    (True, "Virtuelle Poststelle: Signatur- und Verschlüsselungsgateway für E-Mail "
           "nach BSI TR",
     ["72500000"], 500000, "oeffentlichevergabe",
     "«poststelle» NO puede estar en ausschluss: aquí es producto"),

    # --- NO deben entrar: falsos positivos medidos sobre un mes entero ---------------
    (False, "Absicherung des Bahnübergangs an der B27",
     [], 800000, "oeffentlichevergabe",
     "«bsi» dentro de «Absicherung»: 208 falsos positivos sin el ancla de palabra"),
    (False, "Erhöhung der Ausfallsicherheit der Serverlandschaft",
     ["72500000"], 400000, "oeffentlichevergabe", "resiliencia, no ciberseguridad"),
    (False, "Fachkraft für Arbeitssicherheit und Gesundheitsschutz",
     ["71317200"], 200000, "oeffentlichevergabe", "prevención de riesgos laborales"),
    (False, "Prüfung nach Betriebssicherheitsverordnung",
     [], 60000, "oeffentlichevergabe", "seguridad industrial"),
    (False, "Hochwassersicherheit der Deichanlagen",
     ["45240000"], 2000000, "oeffentlichevergabe", "diques"),
    (False, "Gruppenschulung für Pflegekräfte",
     ["80500000"], 50000, "oeffentlichevergabe", "formación sanitaria"),
    (False, "Trinkwasser-Hygieneschulung nach TrinkwV",
     ["80500000"], 30000, "oeffentlichevergabe", "higiene del agua"),
    (False, "Beschulung von Kindern mit Förderbedarf",
     ["80500000"], 400000, "oeffentlichevergabe", "escolarización"),
    (False, "Schulung in Microsoft Excel und Office-Anwendungen",
     ["80533100"], 45000, "oeffentlichevergabe",
     "el CPV de formación informática NO vale como contexto"),
    (False, "Kampagne zur Verkehrssicherheit an Schulen",
     ["79341000"], 150000, "oeffentlichevergabe", "seguridad vial"),
    (False, "Fortbildung zum Brandschutzhelfer",
     ["80500000"], 40000, "oeffentlichevergabe", "protección contra incendios"),
    (False, "Schulungen zur Datenschutz-Grundverordnung für Beschäftigte",
     ["80500000"], 70000, "oeffentlichevergabe",
     "por esto «datenschutz» no está en el contexto: es formación RGPD, no producto"),
    (False, "Bewachungsdienstleistungen für Liegenschaften, Kontakt per E-Mail an die "
           "Poststelle",
     ["79713000"], 5000000, "oeffentlichevergabe",
     "vigilantes: el débil «e-mail» con el contexto «schutz» colaría sin el ausschluss"),
    (False, "Postdienstleistungen: Briefpost, Frankierung und Kurierdienst",
     ["64110000"], 900000, "oeffentlichevergabe", "servicio postal"),
    (False, "Lieferung von Microsoft 365 Lizenzen",
     ["48000000"], 300000, "oeffentlichevergabe", "licencias, sin señal de seguridad"),
    # Estos se publicaron y no entraban en ningún perfil: faltaba esa forma de escribirlo.
    (True, "Redesign E-Mail Security",
     ["72000000"], None, "oeffentlichevergabe", "Security en inglés, con espacio"),
    (True, "Landkreis Northeim - Einführung einer E-Mail-Security-Lösung",
     ["48000000"], None, "oeffentlichevergabe", "Security en inglés, con guion"),
    (True, "Verlängerung Trend Micro Softwarekomponenten - Trend AI Email Security",
     ["48000000"], None, "oeffentlichevergabe", "Email sin guion"),
    (True, "Ersatzbeschaffung Email Sicherheitssystem",
     ["48000000"], None, "oeffentlichevergabe", "Email Sicherheit, en dos palabras"),
    (True, "Lieferung von Mailschutz-Software für Exchange für die Polizei Sachsen",
     ["48000000"], None, "oeffentlichevergabe", "Mailschutz"),
    (True, "Zentrales Mailverschlüsselungsgateway",
     ["48000000"], None, "oeffentlichevergabe", "cifrado de correo en una palabra"),
    (True, "Verlängerung und Erweiterung Proof Point Lizenzen",
     ["48000000"], None, "oeffentlichevergabe", "solo la marca, y mal escrita"),
    (True, "Verlängerung NoSpam Proxy Lizenzen",
     ["48000000"], None, "oeffentlichevergabe", "solo la marca"),
    (True, "Digitale Lerninhalte zu den Themen Datenschutz und Informationssicherheit",
     ["80500000"], None, "oeffentlichevergabe", "formación que no dice Schulung"),
    (True, "Vergabe von Seminaren und Webinaren für die Themenbereiche Informationssicherheit",
     ["80500000"], None, "oeffentlichevergabe", "seminarios"),
    (True, "Awareness tool privacy & security ROC MN",
     ["80500000"], None, "oeffentlichevergabe", "Awareness Tool, sin guion"),
    (True, "Schulung zu Deepfakes und CEO-Fraud",
     ["80500000"], None, "oeffentlichevergabe", "deepfake"),
    (False, "Awareness-Team für den Bremer Freimarkt",
     ["79710000"], None, "oeffentlichevergabe", "awareness de fiestas: por eso no va suelto"),
    (False, "Trainings für Führungskräfte",
     ["80500000"], None, "oeffentlichevergabe", "formación sin seguridad"),
    # Y estos entraban sin tener nada que ver: 81 expedientes en dos años.
    (True, "Sophos SF SW Virtual Email Protection",
     ["48000000"], None, "oeffentlichevergabe", "Email Protection"),
    (True, "Schulung der KRITIS-Beauftragten",
     ["80500000"], None, "oeffentlichevergabe", "la sigla sí es contexto"),
    (False, "Neubau Feuerwache mit Schulungsräumen, ausgelegt als kritische Infrastruktur",
     ["71000000"], None, "oeffentlichevergabe", "«kritisch» no es la sigla KRITIS"),
    (False, "Seminar: Deeskalationstraining und Verhalten in kritischen Situationen",
     ["80500000"], None, "oeffentlichevergabe", "ídem"),
    (False, "Instandsetzung Tunnel BiMi & NiHa",
     ["45000000"], None, "oeffentlichevergabe", "BIMI que es un túnel de Linz"),
    (False, "Bereitstellung von Jamming- und Spoofing-Daten",
     ["73000000"], None, "oeffentlichevergabe", "spoofing de satélites"),
    (True, "Schutz vor Spoofing und Phishing im Mailverkehr",
     ["48000000"], None, "oeffentlichevergabe", "spoofing del correo"),
    (False, "Lieferung Elektrobusse inkl. Bediener- und Sicherheitsschulungen gemäß DGUV",
     ["34100000"], None, "oeffentlichevergabe", "seguridad laboral"),
    (True, "Bereitstellung eines LMS inkl. E-Trainings zur Informationssicherheit",
     ["80500000"], None, "oeffentlichevergabe", "E-Training"),
    (False, "Neubau Ausbildungszentrum mit technischen Trainingsräumen nach BSI-Richtlinien",
     ["71000000"], None, "oeffentlichevergabe", "«training» suelto traía obras"),
    (False, "Sicherheitstraining nach HEAT (Hostile Environment Awareness Training)",
     ["80550000"], None, "oeffentlichevergabe", "awareness de zonas de guerra"),
    (False, "Sozialpädagogische Familienhilfe SPF im Landkreis",
     ["85311300"], 600000, "oeffentlichevergabe", "SPF que no es el del correo"),
    (False, "Prävention von Cybermobbing an Schulen",
     ["80000000"], 80000, "oeffentlichevergabe",
     "lo único que justifica tener `ausschluss`"),
]


class TestMatching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # El ejemplo y no `suchprofile.json`: el segundo es de cada uno y no se versiona.
        cls.perfiles = cargar_perfiles(matching.PERFILES_EJEMPLO)

    def test_casos_reales(self):
        """Corre SIEMPRE, también en integración continua.

        En el radar español estos casos se saltaban cuando no había un perfil propio, y
        como el fichero afinado no se versiona, en la práctica no se ejecutaban nunca: el
        criterio de aceptación de la herramienta estaba apagado. Aquí el ejemplo que
        viaja en el repositorio es el perfil alemán de verdad, así que cada cambio en
        `patron()`, en `evaluar()` o en los términos ve enseguida si se ha cargado una de
        las dianas."""
        for esperado, texto, cpv, importe, fuente, etiqueta in CASOS:
            with self.subTest(caso=etiqueta):
                aciertos = [
                    (p.nombre, evaluar(p, texto, cpv, importe, None, fuente))
                    for p in self.perfiles
                ]
                casa = [(n, r) for n, r in aciertos if r.casa]
                if esperado:
                    self.assertTrue(casa, f"debía casar y no casó: {etiqueta}")
                else:
                    self.assertFalse(
                        casa,
                        f"no debía casar: {etiqueta} -> "
                        + "; ".join(f"{n}: {r.motivo}" for n, r in casa),
                    )

    def test_todo_match_explica_su_motivo(self):
        """Sin traza no se puede afinar el ruido."""
        for esperado, texto, cpv, importe, fuente, etiqueta in CASOS:
            if not esperado:
                continue
            for p in self.perfiles:
                r = evaluar(p, texto, cpv, importe, None, fuente)
                if r.casa:
                    with self.subTest(caso=etiqueta, perfil=p.nombre):
                        self.assertTrue(r.motivo.strip(), "motivo vacío")
                        self.assertGreater(r.puntuacion, 0)

    def test_los_terminos_casan_a_principio_de_palabra_pero_siguen_siendo_raices(self):
        """Las dos mitades del contrato de `patron()`, que se contrapesan.

        Anclar solo el INICIO no es un detalle de implementación: cerrar también el
        final con `\\b` haría fallar la segunda mitad de estos casos, que es el diseño
        de raíces del que depende media configuración.
        """
        # En alemán el ancla de inicio hace un trabajo que en castellano no hacía: la
        # palabra que discrimina va al FINAL del compuesto sólido, y ahí es justo donde
        # están los falsos amigos. Medido: el 13 % de las apariciones de «sicherheit» y
        # el 9 % de las de «schulung» están dentro de un compuesto, y todas son ruido.
        no_casa = [("sicherheit", "erhohung der ausfallsicherheit"),
                   ("sicherheit", "fachkraft fur arbeitssicherheit"),
                   ("sicherheit", "prufung nach betriebssicherheitsverordnung"),
                   ("schulung", "gruppenschulung fur pflegekrafte"),
                   ("schulung", "beschulung von kindern"),
                   ("bsi ", "absicherung des bahnubergangs"),
                   ("spf ", "sozialpadagogische familienhilfe spfim landkreis")]
        for termino, texto in no_casa:
            with self.subTest(termino=termino, texto=texto):
                self.assertIsNone(patron(termino).search(texto),
                                  "casa dentro de otra palabra")

        # Y lo que sí tiene que seguir casando: el guion es un límite de palabra gratis,
        # y en cabeza de compuesto la raíz sigue creciendo hacia la derecha.
        casa = [("sicherheit", "konzept zur it-sicherheit"),
                ("sicherheit", "beratung cyber-sicherheit"),
                ("schulung", "awareness-schulung fur mitarbeitende"),
                ("schulung", "schulungskonzept fur die verwaltung"),
                ("cyber", "cybersicherheit im landesnetz"),
                ("cyber", "abwehr von cyberangriffen"),
                ("sensibilisier", "sensibilisierungsmassnahmen fur beschaftigte"),
                ("informationssicherheit", "informationssicherheitsmanagementsystem"),
                ("phishing", "spear-phishing-simulation"),
                ("bsi ", "nach bsi it-grundschutz")]
        for termino, texto in casa:
            with self.subTest(termino=termino, texto=texto):
                self.assertIsNotNone(patron(termino).search(texto),
                                     "la raíz debería seguir casando")

    def test_los_cpv_se_comparan_como_familia_no_como_codigo_exacto(self):
        """`cpv_praefixe` se declara con ceros de relleno y debe acotar la familia.

        Con la comparación literal, "72500000" solo casaba consigo mismo y la oficina
        de ciberseguridad (72514300) no recibía puntos del grupo 725 al que pertenece.
        """
        self.assertEqual(prefijo_cpv("72500000"), "725")
        self.assertEqual(prefijo_cpv("80533100"), "805331")
        self.assertEqual(prefijo_cpv("48730000"), "4873")
        self.assertEqual(prefijo_cpv("72514300"), "725143")
        # Nunca por debajo de dos dígitos: "3" acotaría media taxonomía, mientras que
        # "30" es exactamente la división que declara 30000000.
        self.assertEqual(prefijo_cpv("30000000"), "30")
        self.assertEqual(prefijo_cpv("72"), "72")

        self.assertTrue("72514300".startswith(prefijo_cpv("72500000")))
        self.assertFalse("72514300".startswith("72500000"), "el bug original")
        # Y no debe colarse una familia distinta.
        self.assertFalse("80533100".startswith(prefijo_cpv("72500000")))

    def test_la_criba_no_descarta_ningun_termino(self):
        """Quita los que llevan otro dentro, y tiene que seguir dejando pasar todos."""
        for p in self.perfiles:
            p.preparar()
            for termino in p.terminos_fuertes + p.terminos_debiles:
                with self.subTest(perfil=p.nombre, termino=termino):
                    self.assertTrue(p._criba.search(normalizar(f"RV {termino} 2027")))

    def test_perfiles_bien_formados(self):
        for p in self.perfiles:
            with self.subTest(perfil=p.nombre):
                self.assertTrue(p.terminos_fuertes or p.terminos_debiles,
                                "un perfil sin términos acepta o rechaza todo")
                if p.terminos_debiles:
                    self.assertTrue(
                        p.contexto_requerido,
                        "los términos ambiguos necesitan contexto o generan ruido",
                    )


class TestEncaje(unittest.TestCase):
    """Cuánto se fía uno de una coincidencia, por dónde está la señal."""

    AMBIGUO = (MOTIVO_AMBIGUO + '"schulung", "sensibilisier" · ' + MOTIVO_CONTEXTO
               + '"cybersicherheit", "cyber" · relevanter Auftragswert')
    FUERTE = MOTIVO_FUERTE + '"security awareness" · ' + AMBIGUO

    def test_claro_si_lo_dice_el_titulo(self):
        self.assertEqual(encaje_de("Security Awareness Training für Beschäftigte", self.FUERTE),
                         "claro")
        self.assertEqual(encaje_de("Schulungen zur Cybersicherheit", self.AMBIGUO), "claro")

    def test_posible_si_el_termino_esta_fuera_del_titulo(self):
        self.assertEqual(encaje_de("Verlängerung von Softwarelizenzen", self.FUERTE), "posible")
        self.assertEqual(encaje_de("Beratung Cybersicherheit", self.AMBIGUO), "posible")

    def test_dudoso_si_solo_hay_terminos_ambiguos(self):
        self.assertEqual(encaje_de("Durchführung von Schulungen in der Landwirtschaft",
                                   self.AMBIGUO), "dudoso")

    def test_awareness_en_el_titulo_no_es_dudoso(self):
        """Dos contratos de «Awareness-Maßnahme» quedaban fuera de la lista de llamadas de
        Vertragsenden: la seguridad solo se nombraba en la descripción."""
        motivo = (MOTIVO_AMBIGUO + '"awareness", "schulung" · ' + MOTIVO_CONTEXTO
                  + '"informationssicherheit"')
        self.assertEqual(encaje_de("EU-weite Ausschreibung einer Rahmenvereinbarung für eine "
                                   "Awareness-Maßnahme", motivo), "posible")
        self.assertEqual(encaje_de("Schulungen für die Landwirtschaft", motivo), "dudoso")

    def test_solo_cuenta_el_principio_del_titulo(self):
        largo = "Hausnotrufdienst für ältere Menschen. " + "Umfang. " * 30
        self.assertEqual(encaje_de(largo + "Schulungen zur Cybersicherheit", self.AMBIGUO),
                         "dudoso")

    def test_las_cunas_de_radio_no_son_formacion(self):
        for titulo in (
            "Mediaschaltung für die Security-Awareness-Kampagne des Landes",
            "Schaltung von Anzeigen: Security Awareness und Cybersicherheit",
            "Radiospots zur Sensibilisierung für Cybersicherheit",
        ):
            with self.subTest(titulo):
                self.assertEqual(encaje_de(titulo, self.FUERTE), "dudoso")
        # Salvo que sea justo lo que se busca.
        self.assertEqual(encaje_de("Mediaschaltung 2027", MOTIVO_FUERTE + '"mediaschaltung"'),
                         "claro")

    def test_un_motivo_que_no_se_entiende_no_aparta_nada(self):
        for motivo in ("m", "", None):
            self.assertEqual(encaje_de("Agrartourismus", motivo), "claro")

    def test_lee_el_motivo_que_escribe_evaluar(self):
        """Las frases del motivo se escriben en un sitio y se leen en otro: si alguien
        cambia una, esto es lo que lo dice."""
        p = matching.Perfil(nombre="P", terminos_fuertes=["phishing"],
                            terminos_debiles=["schulung"],
                            contexto_requerido=["cybersicherheit"]).preparar()
        texto = "Lieferung von Lizenzen, inkl. Phishing und Schulung zur Cybersicherheit"
        motivo = evaluar(p, texto, [], None, None).motivo
        self.assertEqual(encaje_de(texto, motivo), "claro")
        self.assertEqual(encaje_de("Lieferung von Lizenzen", motivo), "posible")


if __name__ == "__main__":
    unittest.main()
