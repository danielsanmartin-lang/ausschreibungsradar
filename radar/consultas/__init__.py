"""Consultas de lectura para la bandeja, las vistas, la Analítica y las exportaciones.

Se aísla del servidor para poder probarlas sin levantar HTTP.

Hasta la 2.10.0 era un solo fichero de 5.500 líneas. Ahora es un paquete partido por
vistas, pero se usa igual que antes: todo lo que había en `consultas` (también lo
privado, `consultas._x`, que usan `desglose`, `bajas` y las pruebas) se sigue leyendo
desde aquí, porque este fichero lo reexporta. Nadie importa de los submódulos.

Los submódulos van en capas y cada uno solo importa de las de debajo, para que no haya
importaciones circulares:

    0  _comun                                         lo compartido por todas
    1  _bandeja, _empresas, _vencimientos, _quien_repite, _partners
    2  _otras, _siguiendo, _analitica, _sda
    3  _cabecera, _fichas
    4  _lo_nuevo, _exportar, _hoy

Llevan guion bajo porque `bandeja`, `analitica`, `vencimientos`, `otras`, `siguiendo` y
`salud` ya son funciones de `consultas`, y un submódulo con el mismo nombre las taparía.

Lo que se reexporta son los mismos objetos, no copias: `consultas._MEMO.clear()` vacía la
memoria que usa la Analítica. Lo que no funcionaría es reasignar un nombre
(`consultas.X = …`) esperando que lo vea el submódulo que lo usa; para eso, `mock.patch`
sobre el submódulo.
"""

from __future__ import annotations

from . import (_analitica, _bandeja, _cabecera, _comun, _empresas, _exportar, _fichas,
               _hoy, _lo_nuevo, _otras, _partners, _quien_repite, _sda, _siguiendo,
               _vencimientos)

SUBMODULOS = (_comun, _bandeja, _empresas, _vencimientos, _quien_repite, _partners, _otras,
              _siguiendo, _analitica, _sda, _cabecera, _fichas, _lo_nuevo, _exportar, _hoy)


def _reexportar() -> dict:
    """Los nombres de nivel superior de cada submódulo. Si dos submódulos tuvieran el
    mismo nombre con objetos distintos, `consultas.X` dependería del orden de esta lista:
    mejor fallar al importar que devolver el que no era."""
    nombres: dict = {}
    origen: dict = {}
    for modulo in SUBMODULOS:
        for nombre, valor in vars(modulo).items():
            if nombre.startswith("__"):
                continue
            if nombre in nombres and nombres[nombre] is not valor:
                raise ImportError(f"consultas.{nombre} está en {origen[nombre]} y en "
                                  f"{modulo.__name__} con valores distintos")
            nombres.setdefault(nombre, valor)
            origen.setdefault(nombre, modulo.__name__)
    return nombres


globals().update(_reexportar())
