"""Qué licitación ha salido de cada Markterkundung y de cada Vorinformation.

Una Vorinformation es el aviso más temprano que hay: la Vergabestelle anuncia que va a
sacar algo, o pregunta al mercado antes de escribir el pliego. Lo que interesa después es
saber cuándo sale ese pliego, y por tres caminos se puede saber:

- **Lo dice el anuncio.** El eForms tiene un campo para señalar la Vorinformation de la que
  viene (BT-125), y el servicio lo publica en `relatedProcesses`. Es seguro, pero lo
  rellena una minoría, y a veces con el número de TED, que aquí no sirve para encontrarla.
- **Mismo Geschäftszeichen** de la misma Vergabestelle, sin mayúsculas ni espacios.
- **Misma Vergabestelle y objeto parecido.** Lo que ha licitado en los dos años siguientes,
  comparando las palabras del objeto. Las palabras pesan según lo raras que son EN ESA
  VERGABESTELLE: para un hospital, «Lieferung» no dice nada y «Ultraschallgerät», mucho.

Los umbrales vienen de la aplicación española de la que sale esta, donde se midieron
revisando a mano 2.310 consultas: de 0,65 para arriba acertaban unas 13 de cada 14; entre
0,5 y 0,65, unas 4 de cada 5; por debajo de 0,5, la mitad. Con datos alemanes no se han
vuelto a medir. Por debajo de 0,5 no se guarda nada, y lo que queda se enseña con su nivel
(«segura», «probable», «posible») y con un «es esta / no es esta» para que lo cierre una
persona.

Se agrupa por el NOMBRE de la Vergabestelle y no por su número: la USt-IdNr. o la
Leitweg-ID solo las rellena la mitad.

El cálculo es incremental. La primera vez recorre todas las Vergabestellen que tienen
alguna; después, en cada búsqueda, solo las que han publicado algo nuevo.
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from datetime import date, timedelta

from . import db
from .model import ESTADO_PREVIO, normalizar

FUENTE_CONSULTAS = "oeffentlichevergabe:markterkundung"

# Se sube cuando cambia la forma de puntuar: la búsqueda siguiente lo rehace todo. Las
# decisiones de las personas («es esta», «no es esta») van en otra tabla y no se tocan.
VERSION = "de-1"
CLAVE_VERSION = "enlaces_version"
CLAVE_HASTA = "enlaces_hasta_id"

# Cuánto después de la consulta puede salir su pliego. Las medianas medidas están en
# meses, pero hay consultas de equipamiento científico que tardan año y medio.
DIAS_VENTANA = 730

UMBRAL = 0.5
UMBRAL_PROBABLE = 0.65
# El de los anuncios previos: por debajo acierta la mitad (ver arriba).
UMBRAL_PREVIO = UMBRAL_PROBABLE
# Compartir un CPV de cinco cifras suma algo, pero poco: casi todo lo que contrata un
# mismo órgano cae en los mismos tres o cuatro CPV.
PLUS_CPV = 0.1
CANDIDATAS = 3
PALABRAS_EXPLICACION = 6

# Las palabras que salen en cualquier consulta o pliego y no distinguen uno de otro. Las
# de cada órgano —su nombre, su ciudad— no hace falta listarlas: las apaga el peso.
VACIAS = frozenset("""
    der die das den dem des ein eine einer eines einem einen und oder fur mit von vom zu zum
    zur im in ins am an auf aus bei bis durch gegen nach uber um unter vor als wie sowie bzw
    inkl incl einschliesslich gemass sind ist wird werden soll sollen kann nicht auch dass
    vorinformation markterkundung marktkonsultation markterkundungsverfahren interessenbekundung
    interessenbekundungsverfahren ausschreibung vergabe vergabeverfahren verfahren bekanntmachung
    auftrag auftragnehmer auftraggeber leistung leistungen rahmenvertrag rahmenvereinbarung
    lieferung dienstleistung dienstleistungen geplante geplanten beabsichtigt vorgesehen los lose
""".split())

NIVELES = ("confirmada", "segura", "probable", "posible")
# Los que se dan por buenos para decir «ya se ha licitado» sin matices.
NIVELES_FIRMES = ("confirmada", "segura", "probable")


def palabras(texto: str | None) -> set[str]:
    return {
        w for w in re.findall(r"[a-z0-9]+", normalizar(texto))
        if len(w) > 2 and w not in VACIAS and not w.isdigit()
    }


def _expediente(valor: str | None) -> str:
    # La misma normalización que el índice `idx_lic_nif_exp`.
    return (valor or "").lower().replace(" ", "")


def _cpvs(valor: str | None) -> set[str]:
    return {c[:5] for c in (valor or "").split() if len(c) >= 5}


def es_previa(f) -> bool:
    """Si una ficha es de las que anuncian un pliego que todavía no existe: una consulta
    Markterkundung o una Vorinformation. Vale una fila o un diccionario."""
    return f["fuente"] == FUENTE_CONSULTAS or f["estado"] == ESTADO_PREVIO


def _es_previa_sql(alias: str) -> str:
    """La misma condición que `es_previa`, para una consulta."""
    return f"({alias}.fuente = '{FUENTE_CONSULTAS}' OR {alias}.estado = '{ESTADO_PREVIO}')"


# --- Cálculo -----------------------------------------------------------------


def necesita_pasada_completa(con: sqlite3.Connection) -> bool:
    return (db.hay_indice(con, db.INDICE_CONSULTAS)
            and db.leer_preferencia(con, CLAVE_VERSION) != VERSION)


def actualizar(con: sqlite3.Connection, *, completo: bool = False) -> dict:
    """Rehace las candidatas de los órganos que han cambiado desde la última vez.

    Necesita el índice de órgano y expediente (`db.INDICE_CONSULTAS`): sin él, cada órgano
    es un recorrido de la tabla entera. Lo crea la búsqueda antes de llegar aquí; si no
    está, no se intenta y se dice.
    """
    if not db.hay_indice(con, db.INDICE_CONSULTAS):
        return {"preparando": True}

    completo = completo or db.leer_preferencia(con, CLAVE_VERSION) != VERSION
    maximo = con.execute("SELECT COALESCE(MAX(id), 0) FROM licitaciones").fetchone()[0]
    if completo:
        con.execute("DELETE FROM enlaces_consulta")
        organos = [f[0] for f in con.execute(
            "SELECT DISTINCT l.organo FROM licitaciones l"
            f" WHERE {_es_previa_sql('l')} AND l.organo IS NOT NULL")]
    else:
        desde = int(db.leer_preferencia(con, CLAVE_HASTA) or 0)
        organos = [f[0] for f in con.execute(
            f"""SELECT DISTINCT l.organo FROM licitaciones l
                WHERE l.id > ? AND l.organo IS NOT NULL
                  AND EXISTS (SELECT 1 FROM licitaciones c
                               WHERE c.organo = l.organo AND {_es_previa_sql('c')})""",
            (desde,))]

    consultas = enlazadas = 0
    for organo in organos:
        c, e = _enlazar_organo(con, organo)
        consultas += c
        enlazadas += e
    db.escribir_preferencia(con, CLAVE_HASTA, str(maximo))
    db.escribir_preferencia(con, CLAVE_VERSION, VERSION)
    con.commit()
    return {"completo": completo, "organos": len(organos), "consultas": consultas,
            "enlazadas": enlazadas}


def _vorinformationen(raw: str | None) -> list[str]:
    """Los anuncios de los que este dice venir (BT-125), con su id en el servicio."""
    if not raw or '"vorinformation"' not in raw:
        return []
    try:
        return json.loads(raw).get("vorinformation") or []
    except ValueError:
        return []


def _enlazar_organo(con: sqlite3.Connection, organo: str) -> tuple[int, int]:
    filas = con.execute(
        """SELECT id, fuente, id_externo, estado, expediente, objeto, descripcion, cpv,
                  fecha_publicacion, clave_grupo, raw
             FROM licitaciones WHERE organo = ?""", (organo,)).fetchall()
    # Los expedientes que ya tienen pliego. Uno que solo tiene su anuncio previo no es una
    # licitación que haya salido de nada, y un previo que comparte expediente con su pliego
    # ya va en la misma tarjeta: no hay nada que enlazar.
    con_pliego = {f["clave_grupo"] or str(f["id"]) for f in filas if not es_previa(f)}
    consultas = [f for f in filas if es_previa(f) and f["fecha_publicacion"]
                 and (f["fuente"] == FUENTE_CONSULTAS
                      or (f["clave_grupo"] or str(f["id"])) not in con_pliego)]
    if not consultas:
        return 0, 0

    # Un expediente es UNA candidata, aunque tenga cinco anuncios. Lo representa su
    # primer anuncio, que es el que no cambia cuando llegan los siguientes: las
    # decisiones de las personas se guardan contra ese id.
    grupos: dict[str, dict] = {}
    for f in filas:
        if f["fuente"] == FUENTE_CONSULTAS or not f["fecha_publicacion"]:
            continue
        clave = f["clave_grupo"] or str(f["id"])
        if clave not in con_pliego:
            continue
        g = grupos.get(clave)
        if g is None:
            g = grupos[clave] = {"id": f["id"], "pub": f["fecha_publicacion"],
                                 "objeto": f["objeto"], "exps": set(), "cpv": set(),
                                 "viene_de": set()}
        elif (f["fecha_publicacion"], f["id"]) < (g["pub"], g["id"]):
            g.update(id=f["id"], pub=f["fecha_publicacion"], objeto=f["objeto"])
        if f["expediente"]:
            g["exps"].add(_expediente(f["expediente"]))
        g["cpv"] |= _cpvs(f["cpv"])
        g["viene_de"].update(_vorinformationen(f["raw"]))
    for g in grupos.values():
        g["palabras"] = palabras(g["objeto"])

    df = Counter(w for g in grupos.values() for w in g["palabras"])
    total = len(grupos) + 1
    pesos: dict[str, float] = {}

    def peso(w: str) -> float:
        p = pesos.get(w)
        if p is None:
            p = pesos[w] = (math.log((total + 1) / (df.get(w, 0) + 1)) + 0.5) ** 2
        return p

    for g in grupos.values():
        g["norma"] = math.sqrt(sum(peso(w) for w in g["palabras"]))

    ids = [c["id"] for c in consultas]
    for tanda in db._por_tandas(ids):
        con.execute(f"DELETE FROM enlaces_consulta WHERE consulta_id IN "
                    f"({', '.join('?' * len(tanda))})", tanda)

    enlazadas = 0
    for c in consultas:
        tc = palabras(c["objeto"]) | palabras(c["descripcion"])
        norma_c = math.sqrt(sum(peso(w) for w in tc))
        exp_c = _expediente(c["expediente"])
        cpv_c = _cpvs(c["cpv"])
        umbral = UMBRAL if c["fuente"] == FUENTE_CONSULTAS else UMBRAL_PREVIO
        try:
            limite = (date.fromisoformat(c["fecha_publicacion"][:10])
                      + timedelta(days=DIAS_VENTANA)).isoformat()
        except ValueError:
            continue

        candidatas = []
        for g in grupos.values():
            if not (g["pub"] > c["fecha_publicacion"] and g["pub"][:10] <= limite):
                continue
            mismo = c["id_externo"] in g["viene_de"] or (bool(exp_c) and exp_c in g["exps"])
            comunes = tc & g["palabras"]
            parecido = 0.0
            if comunes and norma_c and g["norma"]:
                parecido = sum(peso(w) for w in comunes) / (norma_c * g["norma"])
                if cpv_c & g["cpv"]:
                    parecido += PLUS_CPV
            if mismo or parecido >= umbral:
                explicacion = sorted(comunes, key=lambda w: (-peso(w), w))[:PALABRAS_EXPLICACION]
                candidatas.append((mismo, round(parecido, 3), g["id"], ", ".join(explicacion)))

        candidatas.sort(key=lambda x: (x[0], x[1]), reverse=True)
        for mismo, parecido, lic_id, explicacion in candidatas[:CANDIDATAS]:
            con.execute(
                """INSERT OR REPLACE INTO enlaces_consulta
                       (consulta_id, licitacion_id, puntuacion, mismo_expediente, palabras)
                   VALUES (?, ?, ?, ?, ?)""",
                (c["id"], lic_id, parecido, int(mismo), explicacion))
        enlazadas += bool(candidatas)
    return len(consultas), enlazadas


# --- Lectura -----------------------------------------------------------------


def _nivel(mismo: int, puntuacion: float | None, decision: str | None) -> str:
    if decision == "si":
        return "confirmada"
    if mismo:
        return "segura"
    return "probable" if (puntuacion or 0) >= UMBRAL_PROBABLE else "posible"


def _todas(con: sqlite3.Connection, consulta_id: int | None = None) -> list[dict]:
    """Candidatas y confirmaciones, con la decisión de cada una.

    Lo confirmado a mano entra aunque el cálculo ya no lo proponga —porque se cambió la
    puntuación o el objeto del pliego—: lo que decide una persona no lo deshace un número.

    Se comprueba que siga siendo una consulta o un anuncio previo: si la Vergabestelle
    reescribe la ficha con el pliego ya publicado, ella misma es la licitación.
    """
    filtro_e = filtro_d = ""
    params: list = []
    if consulta_id is not None:
        filtro_e, filtro_d = " AND e.consulta_id = ?", " AND d.consulta_id = ?"
        params = [consulta_id, consulta_id]
    filas = con.execute(
        f"""SELECT e.consulta_id, e.licitacion_id, e.puntuacion, e.mismo_expediente,
                   e.palabras, d.decision, c.fuente AS fuente_consulta
              FROM enlaces_consulta e
              JOIN licitaciones c ON c.id = e.consulta_id AND {_es_previa_sql('c')}
              LEFT JOIN enlaces_decision d
                ON d.consulta_id = e.consulta_id AND d.licitacion_id = e.licitacion_id
             WHERE 1{filtro_e}
            UNION ALL
            SELECT d.consulta_id, d.licitacion_id, NULL, 0, NULL, d.decision, c.fuente
              FROM enlaces_decision d
              JOIN licitaciones c ON c.id = d.consulta_id AND {_es_previa_sql('c')}
             WHERE d.decision = 'si'{filtro_d}
               AND NOT EXISTS (SELECT 1 FROM enlaces_consulta e
                                WHERE e.consulta_id = d.consulta_id
                                  AND e.licitacion_id = d.licitacion_id)""",
        params).fetchall()
    salida = []
    for f in filas:
        d = dict(f)
        d["nivel"] = _nivel(d["mismo_expediente"], d["puntuacion"], d["decision"])
        salida.append(d)
    salida.sort(key=lambda d: (NIVELES.index(d["nivel"]), -(d["puntuacion"] or 0),
                               d["licitacion_id"]))
    return salida


def _tipo(fuente: str) -> str:
    """Cómo se llama en pantalla lo que hubo antes del pliego."""
    return "consulta" if fuente == FUENTE_CONSULTAS else "previo"


def _mejor_de(enlaces: list[dict]) -> dict | None:
    """El enlace que vale de una consulta: el confirmado, o la mejor candidata no
    rechazada. `enlaces` ya viene ordenado."""
    for e in enlaces:
        if e["decision"] != "no":
            return e
    return None


def mejores(con: sqlite3.Connection) -> dict[int, dict]:
    """El enlace que vale de cada consulta. La tabla es pequeña —como mucho tres filas
    por consulta— así que se lee entera en lugar de afinar la consulta para cada uso."""
    por_consulta: dict[int, list[dict]] = {}
    for e in _todas(con):
        por_consulta.setdefault(e["consulta_id"], []).append(e)
    salida = {}
    for cid, lista in por_consulta.items():
        mejor = _mejor_de(lista)
        if mejor:
            salida[cid] = mejor
    return salida


def _grupo_de(con: sqlite3.Connection, lic_id: int) -> list[sqlite3.Row]:
    """Los anuncios del expediente de una licitación, del más reciente al primero."""
    fila = con.execute("SELECT clave_grupo FROM licitaciones WHERE id = ?",
                       (lic_id,)).fetchone()
    if fila is None:
        return []
    if fila["clave_grupo"] is None:
        return con.execute("SELECT * FROM licitaciones WHERE id = ?", (lic_id,)).fetchall()
    return con.execute(
        """SELECT * FROM licitaciones WHERE clave_grupo = ?
            ORDER BY fecha_publicacion DESC, id DESC""", (fila["clave_grupo"],)).fetchall()


def _resumen(con: sqlite3.Connection, lic_id: int) -> dict | None:
    """Lo que se enseña de un expediente enlazado. Se abre su anuncio más reciente,
    como en la bandeja; la fecha es la de su primera publicación."""
    anuncios = _grupo_de(con, lic_id)
    if not anuncios:
        return None
    ultimo = anuncios[0]
    return {
        "id": ultimo["id"],
        "objeto": ultimo["objeto"],
        "organo": ultimo["organo"],
        "estado": ultimo["estado"],
        "fuente": ultimo["fuente"],
        "publicada": min((a["fecha_publicacion"] for a in anuncios
                          if a["fecha_publicacion"]), default=None),
        "fecha_limite_presentacion": ultimo["fecha_limite_presentacion"],
        "importe": ultimo["importe_referencia"],
        "adjudicatario": next((a["adjudicatario"] for a in anuncios if a["adjudicatario"]),
                              None),
        "importe_adjudicacion": next((a["importe_adjudicacion"] for a in anuncios
                                      if a["adjudicatario"]), None),
    }


def busca_pliego(con: sqlite3.Connection, f) -> bool:
    """Si la ficha de `f` tiene que decir si se ha licitado ya.

    Las del Bekanntmachungsservice, siempre. Las de TED, solo si se les ha podido buscar
    pliego y no lo tienen en su propio expediente: en las demás, «todavía no» sería mentira.
    """
    if f["fuente"] == FUENTE_CONSULTAS:
        return True
    return (es_previa(f) and bool(f["organo"])
            and all(es_previa(a) for a in _grupo_de(con, f["id"])))


def pliego_de(con: sqlite3.Connection, consulta_id: int) -> dict | None:
    """El pliego que ha salido de una consulta o un anuncio previo, si se sabe con firmeza
    (`NIVELES_FIRMES`): lo que se enseña en su tarjeta de Siguiendo."""
    mejor = _mejor_de(_todas(con, consulta_id))
    if mejor is None or mejor["nivel"] not in NIVELES_FIRMES:
        return None
    ficha = _resumen(con, mejor["licitacion_id"])
    return ficha and {**ficha, "licitacion_id": mejor["licitacion_id"], "nivel": mejor["nivel"]}


def de_consulta(con: sqlite3.Connection, consulta_id: int) -> dict:
    """Las licitaciones que pueden haber salido de una consulta, para su ficha."""
    if not db.hay_indice(con, db.INDICE_CONSULTAS) and not con.execute(
            "SELECT 1 FROM enlaces_consulta LIMIT 1").fetchone():
        return {"preparando": True, "candidatas": []}
    enlaces = _todas(con, consulta_id)
    if any(e["decision"] == "si" for e in enlaces):
        enlaces = [e for e in enlaces if e["decision"] == "si"]
    candidatas = []
    for e in enlaces:
        ficha = _resumen(con, e["licitacion_id"])
        if ficha:
            candidatas.append({**ficha, "licitacion_id": e["licitacion_id"],
                               "nivel": e["nivel"], "decision": e["decision"],
                               "puntuacion": e["puntuacion"], "palabras": e["palabras"]})
    return {"preparando": False, "candidatas": candidatas}


def de_licitacion(con: sqlite3.Connection, lic_id: int) -> list[dict]:
    """Las consultas y los anuncios previos de los que sale esta licitación.

    Solo las que la tienen como enlace QUE VALE: una consulta con tres candidatas no se
    anuncia en las tres.
    """
    ids_grupo = {a["id"] for a in _grupo_de(con, lic_id)}
    if not ids_grupo:
        return []
    salida = []
    for cid, e in mejores(con).items():
        if e["licitacion_id"] not in ids_grupo:
            continue
        c = con.execute(
            "SELECT id, fuente, objeto, organo, fecha_publicacion, fecha_limite_presentacion"
            " FROM licitaciones WHERE id = ?", (cid,)).fetchone()
        if c:
            salida.append({**dict(c), "tipo": _tipo(c["fuente"]),
                           "licitacion_id": e["licitacion_id"],
                           "nivel": e["nivel"], "decision": e["decision"]})
    salida.sort(key=lambda d: d["fecha_publicacion"] or "")
    return salida


def anotar(con: sqlite3.Connection, items: list[dict]) -> list[dict]:
    """Pone en cada tarjeta lo que hace falta para sus píldoras.

    - En una consulta o un anuncio previo, `licitada`: el nivel de su enlace, si lo tiene.
    - En una licitación, `consulta_previa`: el nivel del enlace con la consulta o el
      anuncio previo del que sale, si sale de alguno, y `tipo_previa`, cuál de los dos.
    """
    if not items:
        return items
    try:
        validos = mejores(con)
    except sqlite3.OperationalError:
        # Una base abierta en solo lectura que todavía no tiene las tablas nuevas.
        return items
    if not validos:
        return items
    grupos_enlazados: dict[str, dict] = {}
    ids = list({e["licitacion_id"] for e in validos.values()})
    por_id: dict[int, dict] = {}
    for e in validos.values():
        otro = por_id.get(e["licitacion_id"])
        if otro is None or NIVELES.index(e["nivel"]) < NIVELES.index(otro["nivel"]):
            por_id[e["licitacion_id"]] = e
    for tanda in db._por_tandas(ids):
        for f in con.execute(
                "SELECT id, COALESCE(clave_grupo, CAST(id AS TEXT)) AS g FROM licitaciones"
                f" WHERE id IN ({', '.join('?' * len(tanda))})", tanda):
            grupos_enlazados[f["g"]] = por_id[f["id"]]
    for it in items:
        e = validos.get(it["id"])
        if e:
            it["licitada"] = e["nivel"]
            continue
        e = grupos_enlazados.get(it.get("clave_grupo") or str(it["id"]))
        if e:
            it["consulta_previa"] = e["nivel"]
            it["tipo_previa"] = _tipo(e["fuente_consulta"])
    return items


def licitadas_desde(con: sqlite3.Connection, marca: int | None,
                    estados: tuple[str, ...]) -> int:
    """Consultas y anuncios previos que sigues cuyo pliego ha aparecido después de `marca`
    (la última visita). Es lo que suma al número del icono de la aplicación: el aviso que
    se quiere de ellos es «ya ha salido el pliego»."""
    if marca is None:
        return 0
    try:
        validos = mejores(con)
    except sqlite3.OperationalError:
        return 0
    if not validos:
        return 0
    seguidas = {f[0] for f in con.execute(
        f"""SELECT r.licitacion_id FROM revisiones r
             JOIN licitaciones l ON l.id = r.licitacion_id
            WHERE {_es_previa_sql('l')} AND r.estado IN ({', '.join('?' * len(estados))})""",
        estados)}
    return sum(1 for cid, e in validos.items()
               if cid in seguidas and e["nivel"] in NIVELES_FIRMES
               and e["licitacion_id"] > marca)


def decidir(con: sqlite3.Connection, consulta_id: int, licitacion_id: int,
            decision: str | None) -> None:
    """«Es esta» (`si`), «no es esta» (`no`) o deshacer (`None`)."""
    fila = con.execute("SELECT fuente, estado FROM licitaciones WHERE id = ?",
                       (consulta_id,)).fetchone()
    if fila is None or not es_previa(fila):
        raise ValueError("Das ist weder eine Markterkundung noch eine Vorinformation.")
    if con.execute("SELECT 1 FROM licitaciones WHERE id = ?",
                   (licitacion_id,)).fetchone() is None:
        raise ValueError("Diese Ausschreibung gibt es nicht.")
    if decision is None:
        con.execute("DELETE FROM enlaces_decision WHERE consulta_id = ? AND licitacion_id = ?",
                    (consulta_id, licitacion_id))
    elif decision in ("si", "no"):
        if decision == "si":
            # Una consulta acaba en un pliego: confirmar uno quita la confirmación de otro.
            con.execute("DELETE FROM enlaces_decision WHERE consulta_id = ? AND decision = 'si'",
                        (consulta_id,))
        con.execute(
            """INSERT OR REPLACE INTO enlaces_decision
                   (consulta_id, licitacion_id, decision, decidido_en)
               VALUES (?, ?, ?, ?)""", (consulta_id, licitacion_id, decision, db.ahora()))
    else:
        raise ValueError("Ungültige Entscheidung.")
    con.commit()
