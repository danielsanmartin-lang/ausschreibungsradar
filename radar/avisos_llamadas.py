"""«Hoy toca volver a llamar»: el día que se apunta en un contrato de Vencimientos.

Quien llama a un organismo antes de que salga el pliego casi nunca acaba en esa llamada:
«llámame en marzo». Hasta ahora eso iba en la nota, que no avisa. El día se guarda en
`prospeccion.llamar_el`; cuando llega, sale en el aviso al abrir la app (una vez por
fecha: `llamar_avisado` guarda la que ya se enseñó) y se queda en la vista «Hoy» hasta que
se marca la llamada como hecha o se cambia el día.

Se lee por la clave del expediente y no a través de los perfiles: si se cambian los
términos y el contrato deja de casar, la llamada sigue apuntada.
"""

from __future__ import annotations

from datetime import date, timedelta

from .avisos_adjudicacion import _donde
from .model import ESTADO_PREVIO

# Con cuántos días de adelanto sale en la vista «Hoy».
DIAS_VISTA = 7


def _ficha(con, clave: str) -> dict | None:
    """El contrato al que hay que llamar: su anuncio más reciente, y el contacto y el
    adjudicatario del primero de sus anuncios que los traiga."""
    donde, params = _donde(clave)
    filas = con.execute(
        f"""SELECT id, objeto, organo, land, organo_telefono, organo_email, adjudicatario
              FROM licitaciones WHERE {donde}
             ORDER BY estado = '{ESTADO_PREVIO}', fecha_publicacion DESC, id DESC""", params).fetchall()
    if not filas:
        return None
    ficha = dict(filas[0])
    for campo in ("organo_telefono", "organo_email", "adjudicatario"):
        ficha[campo] = next((f[campo] for f in filas if f[campo]), None)
    return ficha


def _apuntadas(con, hasta: date) -> list[dict]:
    salida = []
    for f in con.execute(
            """SELECT clave, estado, nota, llamar_el, llamar_avisado FROM prospeccion
                WHERE llamar_el IS NOT NULL AND llamar_el <= ? AND estado != 'descartado'
                ORDER BY llamar_el, clave""", (hasta.isoformat(),)).fetchall():
        ficha = _ficha(con, f["clave"])
        if ficha:
            salida.append({**ficha, **dict(f)})
    return salida


def proximas(con, dias: int = DIAS_VISTA, hoy: date | None = None) -> list[dict]:
    """Las llamadas atrasadas, las de hoy y las de los próximos `dias`, con `dias` a cada
    una (negativos, los que lleva de retraso)."""
    hoy = hoy or date.today()
    salida = _apuntadas(con, hoy + timedelta(days=dias))
    for ll in salida:
        ll["dias"] = (date.fromisoformat(ll["llamar_el"]) - hoy).days
    return salida


def para_hoy(con, hoy: date | None = None) -> int:
    """Cuántas tocan ya: la cifra de «Hoy» en la barra lateral."""
    return con.execute(
        """SELECT COUNT(*) FROM prospeccion
            WHERE llamar_el <= ? AND estado != 'descartado'""",
        ((hoy or date.today()).isoformat(),)).fetchone()[0]


def pendientes(con, hoy: date | None = None) -> list[dict]:
    """Las que tocan ya y de las que no se ha avisado con esa fecha."""
    return [ll for ll in proximas(con, 0, hoy) if ll["llamar_avisado"] != ll["llamar_el"]]


def marcar_vistas(con, claves: list[str] | None = None, hoy: date | None = None) -> int:
    """«OK»: no se vuelve a avisar de esa fecha. Si se cambia el día, sí."""
    elegidas = [ll for ll in pendientes(con, hoy) if claves is None or ll["clave"] in set(claves)]
    con.executemany("UPDATE prospeccion SET llamar_avisado = ? WHERE clave = ?",
                    [(ll["llamar_el"], ll["clave"]) for ll in elegidas])
    return len(elegidas)
