"""Términos que quizá le faltan a un perfil, sacados de lo parecido que no entra.

Lo que no entra no se ve: un perfil que busca «security awareness» y no «awareness-training
für die informationssicherheit» no avisa de lo que se pierde. Esto lo busca entre lo que el
radar ya ha clasificado como IT y ningún perfil ha cogido, por dos caminos:

- **Variantes.** Las dos palabras con peso de un término fuerte de varias —«schutz» y
  «e-mail»— unidas de otra manera: «schutz der e-mail», «schutz von e-mails». Salen
  juntas, como una sola sugerencia.
- **Palabras afines.** Las que se repiten en lo que entra por un término fuerte y casi no
  salen en el resto del mercado IT: marcas («proofpoint») y jerga («relay»). Solo se aprende
  de los términos FUERTES: con los ambiguos, un curso de hostelería que casó por
  «schulung» enseñaba a buscar restaurantes.

Son propuestas y no cambian nada. Cada una lleva cuántos expedientes entrarían de verdad
—pasando por las mismas reglas que la Bandeja, exclusiones e importe mínimo incluidos— y
ejemplos, y se añade o se descarta en «Suchbegriffe».
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import replace

from . import db
from .categorias import RESTO
from .matching import MOTIVO_FUERTE, Perfil, evaluar, patron, solo_activos

CLAVE_DESCARTADAS = "sugerencias_descartadas"

# Cada camino con su tope: si no, un perfil con muchas variantes tapaba las marcas.
MAX_FAMILIAS = 6
MAX_AFINES = 4
MAX_VARIANTES = 6
EJEMPLOS = 3

# Una palabra afín tiene que salir en tres expedientes de los que entran, en al menos uno
# de cada cinco en total, y traer dos nuevos. Medido con el perfil del correo: por debajo
# de ahí empiezan «electronico», «antivirus» y «tallafocs».
MINIMO_DENTRO = 3
MINIMO_PROPORCION = 0.2
MINIMO_ENTRAN = 2
# Y un tercio de lo que traería tiene que hablar del tema del perfil.
MINIMO_DEL_TEMA = 0.34
LARGO_MINIMO = 4

# Hasta cuántas palabras puede haber entre las dos de una variante.
HUECO = 3

VACIAS = frozenset("""
    der die das den dem des ein eine einer eines einem einen und oder sowie bzw fur mit von vom
    zu zum zur im in ins am an auf aus bei bis durch gegen nach uber um unter vor als wie
    ist sind wird werden nicht auch
    the of and for to in
""".split())

_PALABRA = re.compile(r"\w[\w\-]*")
_TRAMO = re.compile(r"[\w\- ]+")


def _utiles(texto: str) -> list[str]:
    return [p for p in _PALABRA.findall(texto) if p not in VACIAS]


def _frases(texto: str) -> set[str]:
    """Las palabras y parejas de palabras del texto, tal como están escritas.

    Solo parejas separadas por un espacio: el término se compara literalmente, y una
    pareja con una coma en medio no casaría con nada.
    """
    salida = set()
    for tramo in _TRAMO.findall(texto):
        palabras = tramo.split(" ")
        for i, p in enumerate(palabras):
            if len(p) < LARGO_MINIMO or p in VACIAS or not p[0].isalpha():
                continue
            salida.add(p)
            if i + 1 < len(palabras):
                q = palabras[i + 1]
                if len(q) >= LARGO_MINIMO and q not in VACIAS and q[0].isalpha():
                    salida.add(f"{p} {q}")
    return salida


def _familias(perfil: Perfil) -> dict[tuple[str, str], str]:
    """{(schutz, e-mail): «schutz der e-mail»} de los términos fuertes de varias palabras.

    La segunda es la que más se repite detrás en el perfil: «schutz ausgehender e-mails» va
    de «e-mails», y con la que toca por orden se proponía «schutz ausgehender».
    """
    frases = [(t.strip(), _utiles(t.strip())) for t in perfil.terminos_fuertes]
    veces = Counter(p for _, u in frases for p in set(u[1:]))
    familias: dict[tuple[str, str], str] = {}
    for termino, utiles in frases:
        if len(utiles) < 2:
            continue
        segunda = max(utiles[1:], key=lambda p: veces[p])   # a igualdad, la primera
        if min(len(utiles[0]), len(segunda)) >= LARGO_MINIMO:
            familias.setdefault((utiles[0], segunda), termino)
    return familias


def descartadas(con: sqlite3.Connection) -> set[tuple[str, str]]:
    try:
        return {tuple(x) for x in json.loads(db.leer_preferencia(con, CLAVE_DESCARTADAS) or "[]")}
    except (ValueError, TypeError):
        return set()


def descartar(con: sqlite3.Connection, perfil: str, terminos: list[str]) -> None:
    """No volver a proponer estos términos para este perfil."""
    todas = descartadas(con) | {(perfil, t) for t in terminos}
    db.escribir_preferencia(con, CLAVE_DESCARTADAS,
                            json.dumps(sorted(todas), ensure_ascii=False))
    con.commit()


def sugerir(con: sqlite3.Connection, perfiles: list[Perfil]) -> list[dict]:
    """[{perfil, sugerencias: [...]}] de los perfiles activos que tengan alguna."""
    perfiles = solo_activos(perfiles)
    # Todo lo de IT de una vez: son unas 90.000 fichas y se miran para cada perfil.
    fichas = con.execute(
        """SELECT l.id, COALESCE(l.clave_grupo, 'id:' || l.id) AS g,
                  COALESCE(l.texto_reglas_norm, '') AS texto, l.cpv, l.importe_referencia,
                  l.bundesland, l.fuente, l.land
             FROM licitaciones l
            WHERE l.id IN (SELECT licitacion_id FROM categorias WHERE categoria <> ?)
               OR l.id IN (SELECT licitacion_id FROM matches)""", (RESTO,)).fetchall()
    grupo = {f["id"]: f["g"] for f in fichas}
    # Lo que ya está en la Bandeja por cualquier perfil no es un hueco, y lo que alguien
    # descartó por «fuera de nicho» no enseña qué buscar.
    en_bandeja: set[str] = set()
    fuertes: dict[str, set[str]] = defaultdict(set)
    for m in con.execute("SELECT licitacion_id, perfil, motivo FROM matches"):
        g = grupo.get(m["licitacion_id"])
        if g is None:       # la ha metido una búsqueda después de leer las fichas
            continue
        en_bandeja.add(g)
        if MOTIVO_FUERTE in m["motivo"]:
            fuertes[m["perfil"]].add(g)
    rechazados = {
        grupo[r["licitacion_id"]] for r in con.execute(
            "SELECT licitacion_id FROM revisiones WHERE estado = 'descartado'")
        if r["licitacion_id"] in grupo
    }
    fuera = [f for f in fichas if f["g"] not in en_bandeja and f["g"] not in rechazados]
    no_repetir = descartadas(con)

    salida = []
    for perfil in perfiles:
        dentro = [f for f in fichas if f["g"] in fuertes[perfil.nombre] - rechazados]
        propias = _sin_repetir(_variantes(perfil, fuera, no_repetir)
                               + _afines(perfil, dentro, fuera, no_repetir))
        propias = ([s for s in propias if s["tipo"] == "variante"][:MAX_FAMILIAS]
                   + [s for s in propias if s["tipo"] == "afin"][:MAX_AFINES])
        if propias:
            for s in propias:
                s["ejemplos"] = _ejemplos(con, s.pop("_ids"))
            salida.append({"perfil": perfil.nombre, "sugerencias": propias})
    return salida


def _entrarian(perfil: Perfil, terminos: list[str], fichas, *, ambiguos: bool = False) -> dict:
    """{expediente: [ids]} de lo que entraría con esos términos y sus reglas de siempre."""
    campo = "terminos_debiles" if ambiguos else "terminos_fuertes"
    probado = replace(perfil, **{campo: [*getattr(perfil, campo), *terminos]}).preparar()
    entran: dict[str, list[int]] = defaultdict(list)
    for f in fichas:
        if evaluar(probado, f["texto"], (f["cpv"] or "").split(), f["importe_referencia"],
                   f["bundesland"], f["fuente"], ya_normalizado=True, land=f["land"]).casa:
            entran[f["g"]].append(f["id"])
    return entran


def _sugerencia(perfil: Perfil, terminos: list[str], fichas, **extra) -> dict:
    entran = _entrarian(perfil, terminos, fichas)
    return {
        "terminos": terminos,
        "entran": len(entran),
        # Como ambiguo solo entra con contexto: es la salida para una marca que vende
        # también otras cosas («barracuda» hace correo, copias de seguridad y cortafuegos).
        "entran_ambiguo": (len(_entrarian(perfil, terminos, fichas, ambiguos=True))
                           if perfil.contexto_requerido else 0),
        "_ids": [i for ids in entran.values() for i in ids],
        "_grupos": set(entran),
        **extra,
    }


def _variantes(perfil: Perfil, fuera, no_repetir) -> list[dict]:
    salida = []
    for (a, b), origen in _familias(perfil).items():
        # La segunda palabra crece hacia la derecha, como los términos: «e-mail» también
        # es «e-mails». La primera va entera.
        forma = re.compile(rf"(?<!\w){re.escape(a)}(?: [\w\-]+){{0,{HUECO}}}? {re.escape(b)}")
        cuenta: Counter = Counter()
        fichas = []
        for f in fuera:
            if a not in f["texto"] or b not in f["texto"]:
                continue
            halladas = {h for h in forma.findall(f["texto"])
                        if (perfil.nombre, h) not in no_repetir
                        # «schutz und e-mail» son dos cosas, no otra forma de decir una.
                        and h.split()[-2] not in ("und", "oder", "sowie", "bzw")
                        and sum(p not in VACIAS for p in h.split()) <= 3}
            if halladas:
                cuenta.update(halladas)
                fichas.append(f)
        terminos = [t for t, _ in cuenta.most_common(MAX_VARIANTES)]
        if not terminos:
            continue
        s = _sugerencia(perfil, terminos, fichas, tipo="variante", origen=origen)
        if s["entran"]:
            salida.append(s)
    salida.sort(key=lambda s: -s["entran"])
    return salida


def _afines(perfil: Perfil, dentro, fuera, no_repetir) -> list[dict]:
    en_dentro: dict[str, set[str]] = defaultdict(set)
    for f in dentro:
        for frase in _frases(f["texto"]):
            en_dentro[frase].add(f["g"])
    ya = [p for p in map(patron, [*perfil.terminos_fuertes, *perfil.terminos_debiles]) if p]
    # «awareness» suelto acompaña siempre a «security awareness», pero no propone nada: es un
    # trozo de lo que ya se busca.
    trozos = {p for t in perfil.terminos_fuertes for p in _utiles(t)}
    candidatas = {
        t for t, grupos in en_dentro.items()
        if len(grupos) >= MINIMO_DENTRO and not trozos.issuperset(t.split())
        and (perfil.nombre, t) not in no_repetir
        and not any(p.search(t) for p in ya)
    }
    if not candidatas:
        return []
    en_fuera: dict[str, set[str]] = defaultdict(set)
    fichas: dict[str, list] = defaultdict(list)
    for f in fuera:
        for t in _frases(f["texto"]) & candidatas:
            en_fuera[t].add(f["g"])
            fichas[t].append(f)

    # De qué va el perfil, para separar «proofpoint», que casi siempre sale junto a
    # «correo», de «gateway», que también es un codificador de vídeo.
    tema = [p for p in map(patron, [*perfil.terminos_debiles,
                                    *{b for _, b in _familias(perfil)}]) if p]
    salida = []
    for t in candidatas:
        si, no = len(en_dentro[t]), len(en_fuera[t])
        if no < MINIMO_ENTRAN or si / (si + no) < MINIMO_PROPORCION:
            continue
        s = _sugerencia(perfil, [t], fichas[t], tipo="afin", dentro=si)
        if s["entran"] < MINIMO_ENTRAN:
            continue
        ids = set(s["_ids"])
        textos = [f["texto"] for f in fichas[t] if f["id"] in ids]
        del_tema = sum(any(p.search(x) for p in tema) for x in textos) / len(textos)
        s["_peso"] = s["entran"] * si / (si + no) * del_tema
        if del_tema >= MINIMO_DEL_TEMA:
            salida.append(s)
    # Lo que traería, ponderado por lo propia que es la palabra de este perfil y por
    # cuánto de lo que entraría habla de lo mismo. Solo por lo propia ganaban las que traen
    # dos («prevention») a las que traen ocho («proofpoint»).
    salida.sort(key=lambda s: (-s["_peso"], len(s["terminos"][0]), s["terminos"][0]))
    for s in salida:
        del s["_peso"]
    return salida


def _sin_repetir(sugerencias: list[dict]) -> list[dict]:
    """Quita la que no trae ningún expediente que no traiga ya otra anterior."""
    vistos: set[str] = set()
    salida = []
    for s in sugerencias:
        grupos = s.pop("_grupos")
        if grupos <= vistos:
            continue
        vistos |= grupos
        salida.append(s)
    return salida


def _ejemplos(con: sqlite3.Connection, ids: list[int]) -> list[dict]:
    """Los más recientes, uno por expediente."""
    salida, vistos = [], set()
    marcas = ", ".join("?" * len(ids[:900]))
    for f in con.execute(
            f"""SELECT id, COALESCE(clave_grupo, 'id:' || id) AS g, objeto, organo,
                       importe_referencia, fecha_publicacion
                  FROM licitaciones WHERE id IN ({marcas})
                 ORDER BY fecha_publicacion DESC""", ids[:900]):
        if f["g"] in vistos:
            continue
        vistos.add(f["g"])
        salida.append({c: f[c] for c in
                       ("id", "objeto", "organo", "importe_referencia", "fecha_publicacion")})
        if len(salida) == EJEMPLOS:
            break
    return salida
