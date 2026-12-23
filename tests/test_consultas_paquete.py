"""`radar.consultas` es un paquete desde la 2.10.0; antes era un solo fichero.

Lo que se protege aquí es que el cambio no se note desde fuera y que no se rompa con el
tiempo: todo nombre que tenía el módulo viejo se sigue leyendo como `consultas.X` (y es el
mismo objeto que usa el submódulo), los submódulos solo importan hacia abajo, y cada uno
trae lo que usa. Esto último es lo que más importa: un nombre que se queda sin importar
no da error al cargar, sino un `NameError` el día que alguien pasa por ese camino.
"""

import ast
import builtins
import types
import unittest
from pathlib import Path

from radar import consultas

PAQUETE = Path(consultas.__file__).resolve().parent

# La capa de cada submódulo: solo puede importar de capas más bajas.
CAPAS = {
    "_comun": 0,
    "_bandeja": 1, "_empresas": 1, "_vencimientos": 1, "_partners": 1,
    "_otras": 2, "_siguiendo": 2, "_quien_repite": 2, "_sda": 2,
    "_analitica": 3,
    "_cabecera": 4, "_fichas": 4,
    "_lo_nuevo": 5, "_exportar": 5, "_hoy": 5,
}

# Todo lo que tenía `radar/consultas.py` en la 2.10.0 antes de partirlo, privado incluido:
# `desglose`, `bajas`, `relicitacion` y las pruebas leen `consultas._x`. Se puede añadir;
# quitar uno es romper a quien lo usaba.
NOMBRES = """
    ANIOS_SIN_FECHA Ambito BAJA_MAXIMA_CREIBLE BASE_FIN_SQL CONSULTAS_ABIERTAS
    CPV_DEL_PRODUCTO CRITERIOS_LIMPIEZA CUOTA_DESDE CUOTA_EMPRESAS
    DIAS_ABIERTA_SIN_PLAZO DIAS_MINIMOS_SUCESION DIAS_NUEVA DIAS_PERIODO DIVISIONES_CPV
    EN_VENTANA ESTACIONALIDAD_ORGANOS ESTADOS_CERRADOS ESTADOS_PROSPECCION
    ESTADOS_PROTEGIDOS ESTADOS_VIVOS ESTADO_ADJUDICADA ESTADO_ANULADA ESTADO_EVALUACION
    ESTADO_FORMALIZADA ESTADO_PREVIO ESTADO_PUBLICADA ESTADO_RESUELTA
    EXPEDIENTE_NORMALIZADO FASES_CARTERA FIN_SQL FUENTES_BANDEJA FUENTE_CONSULTAS
    IMPORTE_MAXIMO_COMPARABLE INCUMBENTES_POR_MES ITEMS_RESUMEN LIMITE_EXPEDIENTES_FICHA
    LIMITE_SECCION_PROSPECCION MESES_CALENDARIO_RENOVACIONES MESES_RENOVACION
    MESES_RENOVACION_FICHA MESES_VENCIDOS MINIMO_COMPARABLES_BAJA MINIMO_COMPETENCIA
    MINIMO_EXPEDIENTES_CICLO MINIMO_EXPEDIENTES_PLAZO MINIMO_MESES_CALENDARIO
    MINIMO_SUCESIONES_ANALITICA NIFS_CENTRALIZACION NOMBRE_FUENTE ORDENES ORDENES_OTRAS
    ORDEN_POR_DEFECTO ORGANO_GRANDE_SUCESION ORIGEN_FIN_APROXIMADA ORIGEN_FIN_ESTIMADA
    ORIGEN_FIN_PUBLICADA ORIGEN_FIN_SQL PARECIDO_MINIMO_SUCESION PERIODOS_RESUMEN
    PLAZO_MAXIMO_CREIBLE PROCEDIMIENTOS_ACUERDO_MARCO PROCEDIMIENTOS_NORMALIZADOS
    PROCEDIMIENTO_NEGOCIADO_SIN_PUBLICIDAD PUNTUACION_INTERMEDIA PUNTUACION_LISTA_CORTA
    SDA_SIN SDA_VIGENTES TIPOS_CONTRATO TIPOS_FAVORITO TOP_ADJUDICATARIOS TOP_FICHA
    TOP_ORGANOS TOP_PROCEDIMIENTOS TOP_SUCESIONES TRAMOS_BAJA TRAMOS_CICLO
    TRAMOS_CONSULTA TRAMOS_IMPORTE TRAMOS_PLAZO UMBRAL_DIAS_PARADA VENTANAS_VENCIMIENTO
    _CAMPOS_BUSQUEDA_PROSPECCION _CERRADOS_SQL _DESDE_BANDEJA _DESDE_OTRAS
    _DESDE_OTRAS_VIVAS _QUIZA_ABIERTAS
    _ENTRADA_BANDEJA _ETIQUETA_ORIGEN_FIN _ETIQUETA_SEGUIMIENTO _FUERA_DE_LA_BANDEJA
    _GRUPO _IMPORTE_POR_LOTE _MEMO _MEMO_FICHAS _MEMO_FICHAS_MAXIMO _MEMO_MAXIMO
    _MESES_CORTOS _MOTIVOS _NOMBRE_BASE_FIN _PLAZO_SIN_VENCER _RANGO_ORIGEN_FIN
    _RAW_SI_LOTES _RE_HTTP _RE_PALABRA _RE_TOKENS_FTS _SEPARADORES_EMPRESAS _SUFIJOS
    _TEMATICAS_IT _VACIAS_SUCESION _VISIBLE _a_fecha _adjudicacion _adjudicacion_de
    _anuncios_del_ambito _baja_de _bloque_adjudicatarios _bloque_baja _bloque_calendario
    _bloque_cartera _bloque_ciclo _bloque_competencia _bloque_comunidades
    _bloque_consultas _bloque_cpv _bloque_cuota _bloque_estacionalidad _bloque_importes
    _bloque_niveles_admin _bloque_organos _bloque_plazo _bloque_procedimiento
    _bloque_renovaciones _cambios_de_proveedor _casa_busqueda_prospeccion _cifras_de
    _clasificar_bajas _clasificar_plazos _clave_expediente _clave_mejor_fin
    _clave_organo _claves _codigos_cpv _columnas_bandeja_excel _columnas_prospeccion
    _como_compra _condicion_fase _condicion_viva _condiciones
    _condiciones_mas_filtros _condiciones_otras _consultas_enlazadas _corte_de_datos
    _cpv_por_expediente _criterios_texto _dd_mm_aaaa _dias_de_consultas _dias_desde
    _dias_restantes _divisiones_cpv _donde_te_gano _emparejar_nifs _empresas_que_casan
    _en_lista _entrada_expedientes _es_dia _es_ute _etiquetas_de _expedientes
    _expedientes_de_competidor _expedientes_de_organismo _expedientes_prospeccion
    _fallos_de_busqueda _fichas_completas _fichas_del_ambito _fila_bandeja_excel
    _fila_prospeccion _filas_baja _filas_baja_y_descartes _filas_calendario
    _filas_comunidades _filas_cuota _filas_importes _filas_plazo
    _filas_vencimientos_por_mes _filtro_ventana _firma_de_la_base _ganadores _importe
    _importe_lote _instante _lotes_encajan _marca_visita _marcar_renovaciones
    _marcas_protegidos _mediana _mediana_redondeada _memo_fichas _mercado
    _motivo_llego_cerrada _nombre_procedimiento _normalizar_busqueda _novedades
    _orden_procedimientos _organos_por_expediente _organos_que_casan _palabras_objeto
    _par_de_baja _parada _percentil _plazo_de _por_expediente _por_mes_del_anio
    _precio_y_tamano _preferencia _preparar_item _primeras_cuota _procedimiento_de
    _procedimientos_crudos _procedimientos_por_expediente _rango _ranking_empresas
    _recorridos _reparto_por_comunidad _reparto_procedimientos _resumen_de_ventana
    _resumen_sucesion _retencion_de _rivales_y_socios _siguiendo_en_plazo
    _sin_revisar_por_expediente _solo_en_rango _sucesiones _sucesiones_en_rango
    _tarjetas _total_un_anio_antes _tramo_de _tramos _ultima_busqueda _ultima_visita
    _valores_de_la_bandeja _vencen _vencimientos_seguidos_vigentes _ventana
    adjudicatarios adjudicatarios_excel analitica annotations anotar_llego_cerrada
    bandeja bandeja_excel bloque_incumbentes categorias categorias_de clave_favorito
    claves_favoritas cobertura competencia consulta_fts contar contratos_de dataclass
    date datetime db empresas_en enlaces explicar_fallo explicar_fin fase_de favoritos
    ficha_competidor ficha_organismo fijar_favorito fijar_prospeccion historial json
    limpiar_sin_revisar motivos_descarte nombre_fuente normalizar normalizar_empresa
    novedades_entre opciones_bandeja organismos organismos_excel otras para_csv
    prospeccion_excel re resumen resumen_novedades salud siguiendo siguiendo_excel
    sin_revisar_por_plazo sqlite3 timedelta ultima_busqueda_terminada vencimientos
    vencimientos_por_mes vencimientos_seguidos
""".split()


def _arbol(nombre: str) -> ast.Module:
    return ast.parse((PAQUETE / f"{nombre}.py").read_text(encoding="utf-8"))


def _ligados(arbol: ast.AST) -> set:
    """Todo nombre que el fichero define en algún sitio: a nivel de módulo, como argumento,
    variable local, de bucle, de comprensión, de `except … as` o de `import`."""
    nombres = set()
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Name) and isinstance(nodo.ctx, (ast.Store, ast.Del)):
            nombres.add(nodo.id)
        elif isinstance(nodo, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            nombres.add(nodo.name)
        elif isinstance(nodo, ast.arg):
            nombres.add(nodo.arg)
        elif isinstance(nodo, ast.ExceptHandler) and nodo.name:
            nombres.add(nodo.name)
        elif isinstance(nodo, (ast.Import, ast.ImportFrom)):
            nombres |= {(a.asname or a.name).split(".")[0] for a in nodo.names}
    return nombres


class TestElPaquete(unittest.TestCase):
    def test_ya_no_hay_fichero_suelto(self):
        self.assertFalse((PAQUETE.parent / "consultas.py").exists())
        self.assertEqual(PAQUETE.name, "consultas")

    def test_los_submodulos_son_los_de_las_capas(self):
        en_disco = {p.stem for p in PAQUETE.glob("_*.py") if p.stem != "__init__"}
        self.assertEqual(en_disco, set(CAPAS))
        self.assertEqual({m.__name__.rsplit(".", 1)[1] for m in consultas.SUBMODULOS},
                         set(CAPAS))

    def test_todo_nombre_del_modulo_viejo_sigue_ahi(self):
        self.assertEqual(len(NOMBRES), len(set(NOMBRES)))
        faltan = [n for n in NOMBRES if not hasattr(consultas, n)]
        self.assertEqual(faltan, [])

    def test_lo_reexportado_es_el_mismo_objeto(self):
        """Si fuera una copia, `consultas._MEMO.clear()` no vaciaría la memoria de verdad."""
        for modulo in consultas.SUBMODULOS:
            for nombre, valor in vars(modulo).items():
                if not nombre.startswith("__"):
                    self.assertIs(getattr(consultas, nombre), valor,
                                  f"{modulo.__name__}.{nombre}")
        self.assertIs(consultas._MEMO, consultas._comun._MEMO)

    def test_ningun_submodulo_tapa_una_funcion(self):
        """`consultas.bandeja` es la función; el submódulo es `consultas._bandeja`."""
        for nombre in ("bandeja", "analitica", "vencimientos", "otras", "siguiendo",
                       "resumen", "salud"):
            self.assertIsInstance(getattr(consultas, nombre), types.FunctionType, nombre)
        for nombre in CAPAS:
            self.assertIsInstance(getattr(consultas, nombre), types.ModuleType, nombre)


class TestLosSubmodulos(unittest.TestCase):
    def test_solo_importan_hacia_abajo(self):
        for nombre, capa in CAPAS.items():
            for nodo in ast.walk(_arbol(nombre)):
                if isinstance(nodo, ast.ImportFrom) and nodo.level == 1:
                    with self.subTest(nombre, importa=nodo.module):
                        self.assertIn(nodo.module, CAPAS)
                        self.assertLess(CAPAS[nodo.module], capa)

    def test_lo_de_fuera_del_paquete_se_importa_con_dos_puntos(self):
        """`from .bajas import …` dentro de una función funcionaba en `consultas.py`; dentro
        del paquete buscaría `radar.consultas.bajas`, que no existe, y fallaría solo al
        pasar por esa función."""
        for nombre in CAPAS:
            for nodo in ast.walk(_arbol(nombre)):
                if isinstance(nodo, ast.ImportFrom) and nodo.level == 1:
                    self.assertTrue(nodo.module and nodo.module.startswith("_"),
                                    f"{nombre}: from .{nodo.module or ''} import …")

    def test_cada_uno_trae_lo_que_usa(self):
        conocidos = set(dir(builtins))
        for nombre in CAPAS:
            arbol = _arbol(nombre)
            ligados = _ligados(arbol)
            leidos = {n.id for n in ast.walk(arbol)
                      if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
            with self.subTest(nombre):
                self.assertEqual(sorted(leidos - ligados - conocidos), [])

    def test_todos_aplazan_las_anotaciones(self):
        """Python 3.9: sin esto, `str | None` en una firma falla al importar."""
        for nombre in CAPAS:
            arbol = _arbol(nombre)
            primero = arbol.body[1] if isinstance(arbol.body[0], ast.Expr) else arbol.body[0]
            with self.subTest(nombre):
                self.assertIsInstance(primero, ast.ImportFrom)
                self.assertEqual(primero.module, "__future__")


if __name__ == "__main__":
    unittest.main()
