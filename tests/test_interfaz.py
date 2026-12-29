"""La interfaz: que el marcado, el JavaScript y la hoja de estilo sigan hablando entre sí.

No hay navegador en las pruebas, así que esto no mira cómo se ve nada. Protege lo que se
rompe en silencio al mover marcado o renombrar una clase:

- Los scripts de `web/js/` buscan los elementos por id. Si un id desaparece de `index.html`, la llamada
  devuelve `null` y la vista entera deja de pintarse, sin error en ninguna prueba.
- Las clases son una API entre `web/js/` y `styles.css` (lo dice la cabecera de la hoja):
  una clase que se genera y no tiene regla sale sin estilo.
- Hay valores que viven en dos sitios a propósito y tienen que coincidir: la franja de
  la barra de título integrada (CSS y Swift) y el ancho a partir del cual la ficha deja
  de caber al lado de la lista (CSS y JavaScript).
- Los scripts son clásicos y comparten el ámbito global, así que el orden de carga
  importa: lo que se ejecuta al cargar va en `inicio.js`, el último (ver `TestScripts`).
"""

import re
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
HTML = (RAIZ / "web" / "index.html").read_text(encoding="utf-8")
# Los scripts, en el orden en que los carga `index.html`.
SCRIPTS = re.findall(r'<script src="/js/([\w-]+\.js)"></script>', HTML)
JS_POR_FICHERO = {n: (RAIZ / "web" / "js" / n).read_text(encoding="utf-8") for n in SCRIPTS}
JS = "\n".join(JS_POR_FICHERO.values())
CSS = (RAIZ / "web" / "styles.css").read_text(encoding="utf-8")
SWIFT = (RAIZ / "macos" / "Radar.swift").read_text(encoding="utf-8")

CSS_SIN_COMENTARIOS = re.sub(r"/\*.*?\*/", "", CSS, flags=re.S)
HTML_SIN_COMENTARIOS = re.sub(r"<!--.*?-->", "", HTML, flags=re.S)

# Clases que la interfaz pone como enganche y no como aspecto: no necesitan regla.
CLASES_SIN_ESTILO = {"principal", "titulo"}


def _clases_del_css() -> set[str]:
    return set(re.findall(r"\.([a-zA-Z][\w-]*)", CSS_SIN_COMENTARIOS))


def _clases_del_js() -> set[str]:
    clases: set[str] = set()
    for m in re.findall(r'class="([^"$]*)"', JS):
        clases |= set(m.split())
    for m in re.findall(r"className\s*=\s*'([^'$]*)'", JS):
        clases |= set(m.split())
    for m in re.findall(r"classList\.(?:add|toggle|remove)\('([^']+)'", JS):
        clases.add(m)
    for m in re.findall(r"\bclase:\s*'([^']+)'", JS):
        clases |= set(m.split())
    # `crear('div', 'col-barra')`, el atajo de las gráficas de la Analítica. Las clases
    # compuestas con `${…}` (`muestra rect ${s.clase}`) aportan su parte fija.
    for m in re.findall(r"\bcrear\('\w+',\s*'([^']*)'", JS):
        clases |= set(m.split())
    for m in re.findall(r"\bcrear\('\w+',\s*`([^`]*)`", JS):
        clases |= set(re.sub(r"\$\{[^}]*\}", " ", m).split())
    return clases


def _funcion(nombre: str) -> str:
    """El cuerpo de una función de nivel superior de la interfaz."""
    return re.split(rf"\nfunction {nombre}\(|\nasync function {nombre}\(", JS)[1].split("\n}\n", 1)[0]


class TestHoy(unittest.TestCase):
    def test_lo_vacio_va_plegado_y_al_final(self):
        self.assertIn("cont.append(...conAlgo, ...vacios)", _funcion("cargarHoy"))
        vacio = _funcion("bloqueHoyVacio")
        self.assertIn("crear('details'", vacio)
        # Las cifras de arriba llevan a su apartado por el id, esté lleno o vacío, y lo abren.
        self.assertIn("el.id = `bloque-${ancla}`", vacio)
        self.assertIn("destino.open = true", _funcion("irAAncla"))

    def test_enlaza_lo_que_se_publico_despues(self):
        self.assertIn("pildoraRenovacion(it.renovacion)", _funcion("filaRelicitacion"))


class TestIds(unittest.TestCase):
    def test_todo_id_que_busca_la_interfaz_existe(self):
        pedidos = set(re.findall(r"\$\('([\w-]+)'\)", JS))
        pedidos |= set(re.findall(r"getElementById\('([\w-]+)'\)", JS))
        # Los que crea la propia interfaz al pintar (la ficha, sobre todo) también valen.
        definidos = set(re.findall(r'\bid="([\w-]+)"', HTML_SIN_COMENTARIOS))
        definidos |= set(re.findall(r'\bid="([\w-]+)"', JS))
        self.assertEqual(sorted(pedidos - definidos), [])

    def test_los_ids_no_se_repiten(self):
        ids = re.findall(r'\bid="([\w-]+)"', HTML_SIN_COMENTARIOS)
        repetidos = sorted({i for i in ids if ids.count(i) > 1})
        self.assertEqual(repetidos, [])


class TestVistas(unittest.TestCase):
    def setUp(self):
        self.en_lateral = re.findall(r'data-vista="([\w-]+)"', HTML_SIN_COMENTARIOS)

    def test_cada_vista_de_la_barra_lateral_tiene_su_seccion_y_su_cabecera(self):
        simbolos = set(re.findall(r'<symbol id="([\w-]+)"', HTML))
        tonos = {c[len("tono-"):] for c in _clases_del_css() if c.startswith("tono-")}
        for vista in self.en_lateral:
            with self.subTest(vista=vista):
                m = re.search(rf'<section id="vista-{vista}"([^>]*)>', HTML)
                self.assertIsNotNone(m, f"falta <section id='vista-{vista}'>")
                atributos = m.group(1)
                self.assertRegex(atributos, r'data-titulo="[^"]+"')
                icono = re.search(r'data-icono="([\w-]+)"', atributos)
                self.assertIsNotNone(icono)
                self.assertIn(icono.group(1), simbolos, "el icono no está en el sprite")
                tono = re.search(r'data-tono="([\w-]+)"', atributos)
                self.assertIsNotNone(tono)
                self.assertIn(tono.group(1), tonos, "el tono no tiene clase en styles.css")

    def test_el_orden_de_los_atajos_es_el_de_la_barra_lateral(self):
        """⌘1…⌘8 van por `VISTAS`; si no coincide con la barra lateral, ⌘3 abriría
        una vista distinta de la tercera que se ve."""
        m = re.search(r"const VISTAS = \[([^\]]+)\]", JS)
        self.assertIsNotNone(m)
        vistas = re.findall(r"'([\w-]+)'", m.group(1))
        self.assertEqual(vistas, self.en_lateral)


class TestEstilos(unittest.TestCase):
    def test_las_clases_que_genera_la_interfaz_tienen_regla(self):
        sin_regla = _clases_del_js() - _clases_del_css() - CLASES_SIN_ESTILO
        self.assertEqual(sorted(sin_regla), [])

    def test_cada_titular_del_servidor_tiene_su_frase(self):
        # El servidor manda el tipo y las cifras; sin su frase, la portada entera no se pinta.
        fuente = (RAIZ / "radar" / "consultas" / "_analitica.py").read_text(encoding="utf-8")
        cuerpo = fuente.split("def _titulares(", 1)[1].split("\ndef ", 1)[0]
        tipos = set(re.findall(r'"tipo": "(\w+)"', cuerpo))
        frases = JS.split("const FRASES = {", 1)[1].split("\n};", 1)[0]
        self.assertTrue(tipos)
        self.assertEqual(tipos, set(re.findall(r"^  (\w+): \(t\) =>", frases, re.M)))

    def test_cada_titular_de_una_ficha_tiene_su_frase_y_su_tarjeta(self):
        fuente = (RAIZ / "radar" / "consultas" / "_fichas.py").read_text(encoding="utf-8")
        cuerpo = fuente.split("def _titular_baja(", 1)[1].split("# --- ", 1)[0]
        frases = JS.split("const FRASES_FICHA = {", 1)[1].split("\n};", 1)[0]
        self.assertEqual(set(re.findall(r'"tipo": "(\w+)"', cuerpo)),
                         set(re.findall(r"^  (\w+): \(t\) =>", frases, re.M)))
        # Al pulsarla baja a una tarjeta: esa tarjeta tiene que existir.
        for ancla in re.findall(r"'(\w+)'(?=\],|\]\),$)", frases, re.M):
            self.assertIn(f"'ficha-{ancla}'", JS)

    def test_al_abrir_una_ficha_se_vacia_la_otra(self):
        # Comparten los id de las tarjetas: con las dos pintadas, las frases no bajaban.
        cuerpo = JS.split("async function cargarFicha()", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("? 'ficha-competidor' : 'ficha-organismo').textContent = ''", cuerpo)

    def test_lo_que_webkit_no_sabe_hacer_y_chrome_si(self):
        """La app es WebKit y las pruebas a mano suelen hacerse en Chrome: esto se escapa."""
        # Un `<button>` no se recorta a dos líneas: el recorte va en el texto de dentro.
        regla = re.search(r"\n\.objeto-texto \{([^}]*)\}", CSS_SIN_COMENTARIOS)
        self.assertIsNotNone(regla)
        self.assertIn("-webkit-line-clamp: 2", regla.group(1))
        self.assertIn("crear('span', 'objeto-texto'", JS)
        # Dentro de un flex, al imprimir corta los renglones entre dos hojas.
        papel = CSS_SIN_COMENTARIOS.split("@media print", 1)[1]
        self.assertRegex(papel, r"\.contratos \{ display: block; \}")
        # Y una gráfica que estaba escondida se imprimía en el primer fotograma.
        self.assertIn("animation: none !important", papel)

    def test_las_clases_del_marcado_tienen_regla(self):
        clases: set[str] = set()
        for m in re.findall(r'class="([^"]*)"', HTML_SIN_COMENTARIOS):
            clases |= set(m.split())
        self.assertEqual(sorted(clases - _clases_del_css() - CLASES_SIN_ESTILO), [])

    def test_los_tokens_usados_fuera_de_la_hoja_existen(self):
        """La interfaz escribe alguno en línea; renombrar el token los dejaría sin color."""
        definidos = set(re.findall(r"(--[\w-]+)\s*:", CSS_SIN_COMENTARIOS))
        usados = set(re.findall(r"var\((--[\w-]+)\)", JS + HTML))
        self.assertEqual(sorted(usados - definidos), [])


class TestLaVentanaYLaWeb(unittest.TestCase):
    """Lo que la web pide a la ventana nativa tiene que estar en lo que la ventana declara
    que sabe hacer. Si no, la web enseña «esta ventana es de una versión anterior» en una
    ventana que sí es la nueva (o al revés: pide algo que nadie atiende, que es lo que le
    pasaba a «Exportar PDF» con la ventana de la 2.3.3)."""

    def test_la_ventana_declara_lo_que_la_web_le_pide(self):
        pedidas = set(re.findall(r"ventanaPuede\('([\w-]+)'\)", JS))
        m = re.search(r"let capacidades = \[([^\]]+)\]", SWIFT)
        self.assertIsNotNone(m)
        declaradas = set(re.findall(r'"([\w-]+)"', m.group(1)))
        self.assertTrue(pedidas)
        self.assertLessEqual(pedidas, declaradas)

    def test_el_menu_atras_llama_a_lo_que_exporta_la_web(self):
        self.assertIn("window.volverAtras && window.volverAtras()", SWIFT)
        self.assertIn("window.volverAtras = volver;", JS)


class TestValoresCompartidos(unittest.TestCase):
    def test_la_franja_de_la_barra_de_titulo_mide_lo_mismo_en_css_y_en_swift(self):
        css = re.search(r"html\.nativa\s*\{\s*--franja:\s*(\d+)px", CSS_SIN_COMENTARIOS)
        swift = re.search(r"arrastre\.heightAnchor\.constraint\(equalToConstant:\s*(\d+)\)",
                          SWIFT)
        self.assertIsNotNone(css)
        self.assertIsNotNone(swift)
        self.assertEqual(css.group(1), swift.group(1))

    def test_la_ficha_flota_con_el_mismo_corte_en_css_y_en_js(self):
        js = re.search(r"matchMedia\('\(max-width:\s*(\d+)px\)'\)", JS)
        self.assertIsNotNone(js)
        self.assertRegex(CSS_SIN_COMENTARIOS,
                         rf"@media \(max-width:\s*{js.group(1)}px\)\s*\{{\s*\.panel\b")


# Lo único que se ejecuta al cargar fuera de `inicio.js`: enganchar eventos a elementos
# que ya están en el marcado, colgar funciones de `window` para la ventana nativa, leer
# preferencias de `localStorage` y el sondeo del estado. Nada de eso llama a un fichero
# posterior. Si una prueba falla aquí, lo nuevo va en `inicio.js`, o se añade a la lista
# después de comprobar que solo usa lo que ya está cargado.
SENTENCIAS_AL_CARGAR = {
    "arranque.js": ["setInterval(mirarSiHaBuscado, SEGUNDOS_ENTRE_MIRADAS * 1000);",
                    "window.verNovedades = async () => {",
                    "window.reiniciarServidorYRecargar = reiniciarServidorYRecargar;"],
    "fichas.js": ["$('analitica-pdf').addEventListener('click', () => {",
                  "for (const tipo of ['organismo', 'competidor']) {",
                  "$('desglose-mas').addEventListener('click', () => cargarDesglose(true));"],
    "otras.js": ["try {"],
    "panel.js": ["FICHA_FLOTANTE.addEventListener('change', () => {",
                 "window.volverAtras = volver;"],
    "vencimientos.js": ["$('vencimientos-perfil').addEventListener('change', () => {",
                        "$('vencimientos-descartados').addEventListener('change', "
                        "() => cargarVencimientos());",
                        "$('vencimientos-q').addEventListener('input', () => {"],
}
DECLARACION = re.compile(r"(?:async function|function|const|let|class)\b")


def _nivel_superior(texto: str) -> list:
    """Las líneas que abren algo a nivel superior: las que empiezan en la columna 0 y no
    son comentario ni el cierre o la continuación de una expresión de varias líneas."""
    return [linea for linea in texto.splitlines()
            if linea and not linea[0].isspace() and linea[0] not in "/}])'`*"]


class TestAlineacion(unittest.TestCase):
    """Lo que hace que las cifras de una fila queden a la misma altura y en su columna."""

    def _regla(self, selector: str) -> str:
        reglas = re.findall(rf"(?:^|\}})\s*{re.escape(selector)}\s*\{{([^}}]*)\}}",
                            CSS_SIN_COMENTARIOS)
        self.assertTrue(reglas, f"no hay regla para {selector}")
        return " ".join(reglas)

    def test_la_cifra_va_abajo_aunque_la_etiqueta_ocupe_dos_lineas(self):
        self.assertRegex(self._regla(".kpi .n"), r"margin-top:\s*auto")

    def test_las_columnas_de_empresas_y_organismos_tienen_ancho_fijo(self):
        for selector in (".fila-empresa .cifras > span:last-child",
                         ".fila-empresa .cifras > span:not(:last-child)",
                         ".fila-organismo .cifras > span"):
            with self.subTest(selector):
                self.assertRegex(self._regla(selector), r"min-width:\s*\d+px")

    def test_la_pildora_no_corta_los_rabos_de_las_letras(self):
        self.assertRegex(self._regla(".pill > span"), r"line-height:\s*20px")


def _luminancia(rgb) -> float:
    canales = [v / 255 for v in rgb]
    canales = [v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4 for v in canales]
    return sum(p * v for p, v in zip((.2126, .7152, .0722), canales))


def _contraste(a, b) -> float:
    a, b = sorted((_luminancia(a), _luminancia(b)), reverse=True)
    return (a + .05) / (b + .05)


class TestContraste(unittest.TestCase):
    """El gris pequeño, en claro: con 2,6:1 no se leían ni las etiquetas de las cifras."""

    CLARO = re.search(r":root\s*\{(.*?)\}", CSS_SIN_COMENTARIOS, re.S).group(1)

    def _color(self, nombre: str, fondo=(255, 255, 255)) -> tuple:
        valor = re.search(rf"--{nombre}:\s*([^;]+);", self.CLARO).group(1).strip()
        if valor.startswith("#"):
            return tuple(int(valor[i:i + 2], 16) for i in (1, 3, 5))
        *rgb, alfa = map(float, re.findall(r"[\d.]+", valor))
        return tuple(c * alfa + f * (1 - alfa) for c, f in zip(rgb, fondo))

    def test_los_grises_pequenos_se_leen_sobre_todos_los_fondos(self):
        lateral = self._color("lateral")
        fondos = {"blanco": (255, 255, 255), "cifras": self._color("relleno"),
                  "barra lateral": lateral, "pestaña activa": self._color("activo"),
                  "relleno en la barra": self._color("relleno", lateral)}
        for gris in ("texto-ter", "texto-grafica"):
            for donde, fondo in fondos.items():
                with self.subTest(gris=gris, donde=donde):
                    self.assertGreaterEqual(_contraste(self._color(gris), fondo), 4.5)

    def test_impreso_es_el_mismo(self):
        self.assertEqual(CSS_SIN_COMENTARIOS.count(
            re.search(r"--texto-ter:[^;]+;", self.CLARO).group(0)), 2)


class TestTextos(unittest.TestCase):
    def test_no_se_pide_nada_en_el_terminal(self):
        """Quien se baja la aplicación no tiene `radar.py`: la historia la carga ella sola."""
        for nombre, texto in JS_POR_FICHERO.items():
            sin_comentarios = re.sub(r"^\s*//.*$", "", texto, flags=re.M)
            self.assertNotRegex(sin_comentarios, r"python3|radar\.py|Terminal", nombre)

    def test_descartar_en_heute_se_puede_deshacer(self):
        cuerpo = _funcion("descartarEnHoy")
        self.assertRegex(cuerpo, r"avisarLote\(`Verworfen: [^`]*`, async")
        self.assertIn("estado: antes", cuerpo)

    def test_la_barra_lateral_cuenta_lo_que_queda_por_mirar(self):
        self.assertIn("$('cuenta-bandeja').textContent = d.por_revisar", JS)


class TestScripts(unittest.TestCase):
    def test_index_carga_todos_los_scripts_y_ninguno_mas(self):
        en_disco = sorted(p.name for p in (RAIZ / "web" / "js").glob("*.js"))
        self.assertEqual(sorted(SCRIPTS), en_disco)
        self.assertEqual(len(SCRIPTS), len(set(SCRIPTS)))
        self.assertFalse((RAIZ / "web" / "app.js").exists())
        self.assertNotIn("app.js", HTML_SIN_COMENTARIOS)

    def test_el_que_arranca_va_el_ultimo(self):
        self.assertEqual(SCRIPTS[-1], "inicio.js")
        self.assertIn("\narrancar();", JS_POR_FICHERO["inicio.js"])

    def test_se_cargan_en_orden_y_sin_defer_ni_modulos(self):
        # El `<script>` en línea de la cabecera (el tema, antes de pintar) no cuenta.
        etiquetas = re.findall(r"<script\s[^>]*src=[^>]*>", HTML_SIN_COMENTARIOS)
        self.assertEqual(len(etiquetas), len(SCRIPTS))
        for etiqueta in etiquetas:
            self.assertNotRegex(etiqueta, r"\b(defer|async|type=)")

    def test_todos_en_modo_estricto(self):
        for nombre, texto in JS_POR_FICHERO.items():
            self.assertTrue(texto.startswith("'use strict';\n"), nombre)

    def test_ningun_nombre_de_nivel_superior_se_declara_dos_veces(self):
        """En el ámbito global compartido, un `const` repetido rompe la carga del segundo
        fichero entero, y una `function` repetida tapa a la primera sin avisar."""
        dueno: dict = {}
        repetidos = []
        for nombre, texto in JS_POR_FICHERO.items():
            for m in re.finditer(r"^(?:async function|function|const|let|class)\s+([\w$]+)",
                                 texto, flags=re.M):
                if m.group(1) in dueno:
                    repetidos.append(f"{m.group(1)}: {dueno[m.group(1)]} y {nombre}")
                dueno.setdefault(m.group(1), nombre)
        self.assertEqual(repetidos, [])

    def test_fuera_de_inicio_solo_se_declara(self):
        for nombre, texto in JS_POR_FICHERO.items():
            if nombre == "inicio.js":
                continue
            with self.subTest(nombre):
                sueltas = [linea for linea in _nivel_superior(texto)
                           if not DECLARACION.match(linea)]
                self.assertEqual(sueltas, SENTENCIAS_AL_CARGAR.get(nombre, []))


if __name__ == "__main__":
    unittest.main()
