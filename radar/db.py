"""Base de datos SQLite: esquema, migraciones idempotentes y acceso.

Todo vive en un único fichero (`data/ausschreibungen.db` por defecto), sin servidor y sin
credenciales. Cada persona tiene el suyo.

Dos tablas cargan el peso del diseño:

- `licitaciones` guarda el estado ACTUAL de cada licitación, con clave
  `(fuente, id_externo)`.
- `licitaciones_versiones` guarda un snapshot por cada cambio real detectado.
  Esto no es un extra: un anuncio se republica como versión nueva cada vez que se
  corrige, así que sin historial la bandeja mostraría duplicados sin fin. A cambio salen gratis los eventos de
  transición (`veroeffentlicht -> zuschlag`) y saber cuándo vence un contrato para
  llegar a tiempo a la renovación.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import rutas
from .paises import FUENTE_VECINOS, FUENTES_NACIONALES

# La raíz se conserva para lo que de verdad cuelga del código; lo que se ESCRIBE va
# por `rutas`, que sabe distinguir una copia de trabajo de la app empaquetada.
RAIZ = rutas.CODIGO
BD_POR_DEFECTO = rutas.BD

ESQUEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS licitaciones (
    id                        INTEGER PRIMARY KEY,
    fuente                    TEXT NOT NULL,
    id_externo                TEXT NOT NULL,
    expediente                TEXT,
    organo                    TEXT,
    nif_organo                TEXT,
    objeto                    TEXT,
    descripcion               TEXT,
    cpv                       TEXT,
    importe_sin_iva           REAL,
    valor_estimado            REAL,
    importe_referencia        REAL,
    procedimiento             TEXT,
    tipo_contrato             TEXT,
    estado                    TEXT,
    estado_origen             TEXT,
    fecha_publicacion         TEXT,
    fecha_limite_presentacion TEXT,
    fecha_actualizacion       TEXT,
    nuts                      TEXT,
    lugar                     TEXT,
    bundesland                TEXT,
    land                      TEXT NOT NULL DEFAULT 'DE',
    url_detalle               TEXT,
    urls_pliegos              TEXT,
    lote_num                  TEXT,
    lote_desc                 TEXT,
    adjudicatario             TEXT,
    importe_adjudicacion      REAL,
    fecha_adjudicacion        TEXT,
    duracion_meses            REAL,
    fecha_inicio_ejecucion    TEXT,
    fecha_fin_prevista        TEXT,
    id_procedimiento          TEXT,
    clave_grupo               TEXT,
    -- Para estimar el fin cuando la fuente no da con qué calcularlo. Ver COLUMNAS_NUEVAS.
    fecha_formalizacion       TEXT,
    fecha_anuncio_adjudicacion TEXT,
    fecha_fin_estimada        TEXT,
    fin_origen                TEXT,
    fin_base                  TEXT,
    sda                       INTEGER,
    peso_precio               REAL,
    peso_tecnico              REAL,
    peso_subjetivo            REAL,
    num_ofertas               INTEGER,
    oferta_mas_baja           REAL,
    oferta_mas_alta           REAL,
    ofertas_pyme              INTEGER,
    adjudicatario_pyme        INTEGER,
    nif_adjudicatario         TEXT,
    organo_telefono           TEXT,
    organo_email              TEXT,
    organo_web                TEXT,
    organo_perfil_url         TEXT,
    prorroga_texto            TEXT,
    prorroga_meses            REAL,
    nivel_admin               TEXT,
    organo_padre              TEXT,
    leitweg_id                TEXT,
    documentos                TEXT,
    raw                       TEXT,
    huella                    TEXT NOT NULL,
    -- Huella con la que se evaluaron los perfiles la última vez. Ver COLUMNAS_NUEVAS.
    huella_evaluada           TEXT,
    texto_busqueda            TEXT,
    texto_norm                TEXT,
    -- Texto sobre el que corren las reglas: sin el nombre del órgano. Ver COLUMNAS_NUEVAS.
    texto_reglas_norm         TEXT,
    visto_primera_vez         TEXT NOT NULL,
    visto_ultima_vez          TEXT NOT NULL,
    UNIQUE (fuente, id_externo)
);

CREATE INDEX IF NOT EXISTS idx_lic_estado    ON licitaciones (estado);
CREATE INDEX IF NOT EXISTS idx_lic_limite    ON licitaciones (fecha_limite_presentacion);
CREATE INDEX IF NOT EXISTS idx_lic_pub       ON licitaciones (fecha_publicacion);
CREATE INDEX IF NOT EXISTS idx_lic_importe   ON licitaciones (importe_referencia);
CREATE INDEX IF NOT EXISTS idx_lic_fuente    ON licitaciones (fuente);
CREATE INDEX IF NOT EXISTS idx_lic_primera    ON licitaciones (visto_primera_vez);

-- Historial de cambios. Un registro por cada huella distinta vista.
CREATE TABLE IF NOT EXISTS licitaciones_versiones (
    id             INTEGER PRIMARY KEY,
    licitacion_id  INTEGER NOT NULL REFERENCES licitaciones(id) ON DELETE CASCADE,
    huella         TEXT NOT NULL,
    estado         TEXT,
    estado_anterior TEXT,
    importe_referencia REAL,
    adjudicatario  TEXT,
    detectado_en   TEXT NOT NULL,
    -- Cuándo ocurrió el cambio SEGÚN LA FUENTE, que no es cuándo lo vio el radar.
    -- `detectado_en` sirve para auditar la ingesta, pero como fecha del historial
    -- miente: en una carga histórica las ocho republicaciones de un expediente de
    -- 2024 se leen del mismo ZIP en el mismo minuto y las ocho saldrían con la fecha
    -- de hoy. Nullable a propósito: NULL significa «la fuente no publicó ninguna
    -- fecha», y es lo que permite a la interfaz decir «visto el …» en lugar de
    -- colar la fecha de hoy disfrazada de fecha oficial.
    fecha_cambio   TEXT,
    snapshot       TEXT NOT NULL,
    UNIQUE (licitacion_id, huella)
);

CREATE INDEX IF NOT EXISTS idx_ver_lic ON licitaciones_versiones (licitacion_id, detectado_en);

-- Índice de texto completo. `remove_diacritics 2` es lo que hace que buscar "schulungen"
-- o "prufung" encuentre "Prüfung". La ß no es un diacrítico y SQLite no la pliega, y por
-- eso lo que se indexa y lo que se busca pasan antes por `model.plegar_ss()`: sin eso,
-- "massnahmen" no encontraría "Maßnahmen".
--
-- Se guarda el contenido en el propio índice en lugar de usar una tabla
-- contentless: esas no admiten DELETE salvo con `contentless_delete=1`, que pide
-- SQLite 3.43+. Un compañero con un macOS más viejo se lo comería. La copia del
-- texto cuesta unos pocos MB y elimina toda una clase de fallos de sincronía.
CREATE VIRTUAL TABLE IF NOT EXISTS licitaciones_fts USING fts5(
    texto_busqueda,
    tokenize='unicode61 remove_diacritics 2'
);

-- Resultado del matching: qué perfil ha casado y POR QUÉ.
CREATE TABLE IF NOT EXISTS matches (
    id            INTEGER PRIMARY KEY,
    licitacion_id INTEGER NOT NULL REFERENCES licitaciones(id) ON DELETE CASCADE,
    perfil        TEXT NOT NULL,
    puntuacion    REAL NOT NULL,
    motivo        TEXT NOT NULL,
    creado_en     TEXT NOT NULL,
    UNIQUE (licitacion_id, perfil)
);

CREATE INDEX IF NOT EXISTS idx_match_perfil ON matches (perfil, puntuacion DESC);

-- Temática de cada ficha, case o no con los perfiles (ver `radar/categorias.py`).
-- Multietiqueta, y lo que no es IT va a 'resto' en lugar de quedarse sin fila: así
-- filtrar por cualquiera de ellas es la misma búsqueda por índice. Es una tabla aparte
-- y no una columna por la misma razón que `matches`: la Analítica tiene que poder
-- ENTRAR por aquí —unos miles de filas por temática— en lugar de recorrer las 700.000
-- de `licitaciones` para quedarse con unas pocas.
CREATE TABLE IF NOT EXISTS categorias (
    licitacion_id INTEGER NOT NULL REFERENCES licitaciones(id) ON DELETE CASCADE,
    categoria     TEXT NOT NULL,
    PRIMARY KEY (licitacion_id, categoria)
) WITHOUT ROWID;

CREATE INDEX IF NOT EXISTS idx_cat_categoria ON categorias (categoria, licitacion_id);

-- Triaje humano. Se conserva aunque el matching se reevalúe.
CREATE TABLE IF NOT EXISTS revisiones (
    licitacion_id INTEGER PRIMARY KEY REFERENCES licitaciones(id) ON DELETE CASCADE,
    estado        TEXT NOT NULL DEFAULT 'nuevo',
    asignado_a    TEXT,
    notas         TEXT,
    motivo_descarte TEXT,
    actualizado_en TEXT NOT NULL
);

-- Preferencias locales de quien usa la herramienta (última visita, etc.).
CREATE TABLE IF NOT EXISTS preferencias (
    clave  TEXT PRIMARY KEY,
    valor  TEXT,
    actualizado_en TEXT
);

-- Cursor de ingesta por fuente, para no reprocesar lo ya visto.
CREATE TABLE IF NOT EXISTS fuentes_cursor (
    fuente        TEXT PRIMARY KEY,
    cursor        TEXT,
    etag          TEXT,
    actualizado_en TEXT
);

-- Salud de las fuentes: sin esto, "no hay licitaciones" y "el conector está roto"
-- se ven exactamente igual en la bandeja.
CREATE TABLE IF NOT EXISTS ingest_log (
    id           INTEGER PRIMARY KEY,
    fuente       TEXT NOT NULL,
    iniciado_en  TEXT NOT NULL,
    terminado_en TEXT,
    vistos       INTEGER DEFAULT 0,
    nuevos       INTEGER DEFAULT 0,
    actualizados INTEGER DEFAULT 0,
    ok           INTEGER DEFAULT 0,
    error        TEXT,
    -- El dato más reciente que tenía la FUENTE (sin filtrar) cuando se le preguntó. Es lo
    -- que distingue «hoy no hay nada de lo nuestro» de «la fuente está parada». Ver
    -- `consultas.salud`.
    frescura     TEXT
);

CREATE INDEX IF NOT EXISTS idx_ingest_fuente ON ingest_log (fuente, iniciado_en DESC);

-- Una fila por búsqueda (una ejecución de `radar.py ingest`), con el tramo de ids que
-- ha añadido. Es lo que permite decir «esta búsqueda ha traído 12 nuevas» sin
-- adivinarlo por fechas: los ids son monotónicos, así que lo que trajo es justo lo que
-- cae entre `id_desde` (exclusivo) e `id_hasta`. `ingest_log` no sirve para esto: va
-- por fuente, y no dice qué fichas son de qué ejecución.
CREATE TABLE IF NOT EXISTS busquedas (
    id            INTEGER PRIMARY KEY,
    iniciada      TEXT NOT NULL,
    terminada     TEXT,
    id_desde      INTEGER NOT NULL,
    id_hasta      INTEGER,
    primera_carga INTEGER NOT NULL DEFAULT 0,
    motivo        TEXT   -- completa | con_errores | atascada
);

-- Qué licitación ha salido de cada consulta preliminar de mercado (ver `enlaces.py`).
-- Son CANDIDATAS calculadas: se rehacen en cada búsqueda para los órganos que han
-- publicado algo nuevo, así que aquí no se guarda nada que haya decidido una persona.
-- `licitacion_id` es el primer anuncio del expediente posterior a la consulta.
CREATE TABLE IF NOT EXISTS enlaces_consulta (
    consulta_id      INTEGER NOT NULL REFERENCES licitaciones(id) ON DELETE CASCADE,
    licitacion_id    INTEGER NOT NULL REFERENCES licitaciones(id) ON DELETE CASCADE,
    puntuacion       REAL NOT NULL,
    mismo_expediente INTEGER NOT NULL DEFAULT 0,
    palabras         TEXT,
    PRIMARY KEY (consulta_id, licitacion_id)
);

CREATE INDEX IF NOT EXISTS idx_enlace_licitacion ON enlaces_consulta (licitacion_id);

-- Lo que sí decide una persona: «es esta» o «no es esta». Va aparte para que rehacer las
-- candidatas no lo borre.
CREATE TABLE IF NOT EXISTS enlaces_decision (
    consulta_id   INTEGER NOT NULL REFERENCES licitaciones(id) ON DELETE CASCADE,
    licitacion_id INTEGER NOT NULL REFERENCES licitaciones(id) ON DELETE CASCADE,
    decision      TEXT NOT NULL CHECK (decision IN ('si', 'no')),
    decidido_en   TEXT NOT NULL,
    PRIMARY KEY (consulta_id, licitacion_id)
);

-- La prospección de Vencimientos: en qué punto está cada contrato que vence. Por
-- expediente (`clave` es su `clave_grupo`, o el id si no tiene) y no por anuncio, como
-- el triaje. No reutiliza `revisiones`: aquello dice qué hiciste con el PLIEGO cuando
-- salió; esto, si has llamado al cliente para la renovación.
CREATE TABLE IF NOT EXISTS prospeccion (
    clave          TEXT PRIMARY KEY,
    estado         TEXT NOT NULL DEFAULT 'pendiente',
    nota           TEXT,
    actualizado_en TEXT NOT NULL,
    -- «Volver a llamar»: el día (AAAA-MM-DD), y el último día del que ya se avisó al
    -- abrir. Guardar la fecha avisada y no un «sí» hace que cambiarla vuelva a avisar.
    llamar_el      TEXT,
    llamar_avisado TEXT
);

-- Los cambios de lo que sigues que ya se enseñaron en el aviso al abrir. El aviso
-- compara con la última foto y, al pulsar «OK», la pisa: sin esto, lo que cambió ayer no
-- se podía volver a ver. Lo lee la vista «Hoy» (ver `consultas._hoy`). `datos` es lo que
-- se enseñó, en JSON.
CREATE TABLE IF NOT EXISTS cambios_vistos (
    id            INTEGER PRIMARY KEY,
    clave         TEXT NOT NULL,
    licitacion_id INTEGER,
    tipo          TEXT NOT NULL,   -- cambio | adjudicacion
    datos         TEXT NOT NULL,
    visto_en      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cambios_vistos ON cambios_vistos (visto_en);

-- Empresas y organismos favoritos: botones encima de Adjudicatarios y Organismos para
-- tener su ficha a un clic. `clave` es por lo que se reconoce: la razón social
-- normalizada (`consultas.normalizar_empresa`, la misma que junta sus variantes en el
-- ranking) o el nombre exacto del órgano, que es lo que usa su ficha. `nombre` es lo que
-- se enseña en el botón.
CREATE TABLE IF NOT EXISTS favoritos (
    tipo      TEXT NOT NULL CHECK (tipo IN ('empresa', 'organismo')),
    clave     TEXT NOT NULL,
    nombre    TEXT NOT NULL,
    creado_en TEXT NOT NULL,
    PRIMARY KEY (tipo, clave)
);

-- Empresas partner, marcadas a mano desde su ficha o desde Adjudicatarios: las tarjetas
-- que ganó una llevan la etiqueta y la Bandeja y Vencimientos se pueden filtrar por
-- ellas. `clave` es la razón social normalizada, como en `favoritos`, y una UTE en la
-- que entra también cuenta (`consultas.partner_de`).
CREATE TABLE IF NOT EXISTS partners (
    clave     TEXT PRIMARY KEY,
    nombre    TEXT NOT NULL,
    creado_en TEXT NOT NULL
);

-- Qué adjudicación de lo que sigues se ha enseñado ya en el aviso de «Se ha adjudicado
-- algo que sigues» (ver `avisos_adjudicacion`). Por expediente, como `prospeccion`: si
-- el adjudicatario cambia, se vuelve a avisar.
-- Y de qué ventana de relicitación esperada se ha avisado (ver `relicitacion`): si la
-- predicción se mueve a otra ventana, se vuelve a avisar.
CREATE TABLE IF NOT EXISTS avisos_relicitacion (
    clave    TEXT PRIMARY KEY,
    desde    TEXT NOT NULL,
    visto_en TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS avisos_adjudicacion (
    clave         TEXT PRIMARY KEY,
    adjudicatario TEXT NOT NULL,
    visto_en      TEXT NOT NULL
);

-- La última foto enseñada de lo que sigues: plazo, documentos, rectificaciones y si está
-- anulada (ver `avisos_cambios`). Si cambia, se avisa al abrir.
CREATE TABLE IF NOT EXISTS avisos_cambios (
    clave            TEXT PRIMARY KEY,
    plazo            TEXT,
    pliegos          TEXT NOT NULL DEFAULT '[]',
    rectificaciones  TEXT NOT NULL DEFAULT '[]',
    anulada          INTEGER NOT NULL DEFAULT 0,
    estado           TEXT,
    importe          REAL,
    cierre_inminente TEXT,
    visto_en         TEXT NOT NULL
);
"""

# «vista» es lo que deja «Limpiar sin revisar»: ya no cuenta como pendiente, pero sigue en
# la Bandeja y en la Analítica, porque nadie ha decidido que no interese. Es la diferencia
# con «descartado», que sí quita de en medio.
ESTADOS_REVISION = ("nuevo", "vista", "siguiendo", "descartado", "presentada")


def ahora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conectar(ruta: Path | str | None = None) -> sqlite3.Connection:
    """Abre la base y la deja lista: crea lo que falte y aplica las migraciones."""
    ruta = Path(ruta) if ruta else BD_POR_DEFECTO
    ruta.parent.mkdir(parents=True, exist_ok=True)
    con = abrir(ruta)
    con.executescript(ESQUEMA)
    migrar(con)
    return con


def abrir(ruta: Path | str | None = None) -> sqlite3.Connection:
    """Abre una base que ya se preparó con `conectar()`, sin esquema ni migraciones.

    Es la del servidor, que abre una conexión por petición (`ThreadingHTTPServer` da un
    hilo nuevo a cada una). Preparar la base en cada petición no solo era trabajo
    repetido: las migraciones pueden escribir, y escribir exige el cerrojo que una
    búsqueda en marcha tiene tomado. Así, mientras la fuente bajaba a 0,1 MB/s, hasta abrir
    la bandeja esperaba 30 s y acababa en «database is locked». El servidor prepara la
    base una vez al arrancar (`server.arrancar`) y después solo abre.
    """
    ruta = Path(ruta) if ruta else BD_POR_DEFECTO
    con = sqlite3.connect(str(ruta), timeout=30)
    con.row_factory = sqlite3.Row
    # Va por conexión, no se guarda en la base: sin esto no se respetarían las claves
    # ajenas. `journal_mode = WAL`, en cambio, sí queda guardado en el fichero.
    con.execute("PRAGMA foreign_keys = ON")
    # Con WAL, NORMAL no puede corromper la base: lo único que se arriesga en un apagón son
    # las últimas transacciones confirmadas, no la consistencia. A cambio, cada commit deja
    # de esperar a que el disco confirme la escritura, y eso es lo que permite que las
    # pasadas largas (`matching.reevaluar`, `categorias.clasificar_todo`) confirmen lote a
    # lote y suelten la escritura entre medias sin volverse más lentas.
    con.execute("PRAGMA synchronous = NORMAL")
    # 32 MiB de caché de páginas en lugar de los 2 MB por defecto. Se reserva a medida que
    # se usa, así que la conexión de una petición corta no gasta nada; la que se nota es la
    # de una ingesta o una reevaluación, que recorren cientos de miles de filas.
    con.execute("PRAGMA cache_size = -32768")
    return con


# Columnas añadidas después de la primera versión. `CREATE TABLE IF NOT EXISTS` no
# toca una tabla que ya existe, así que sin esto las bases en uso —la de cada
# compañero, con su triaje y sus notas dentro— se quedarían sin los campos nuevos y
# la aplicación fallaría al consultarlos.
COLUMNAS_NUEVAS = {
    "licitaciones": [
        ("duracion_meses", "REAL"),
        ("fecha_inicio_ejecucion", "TEXT"),
        ("fecha_fin_prevista", "TEXT"),
        # El `ocid` del procedimiento, el mismo en todos sus anuncios. Ver `model`.
        ("id_procedimiento", "TEXT"),
        ("clave_grupo", "TEXT"),
        ("texto_busqueda", "TEXT"),
        ("texto_norm", "TEXT"),
        # El texto sobre el que corren las reglas, sin el nombre del organismo
        # contratante. `texto_norm` sí lo lleva, porque la caja de búsqueda tiene que
        # encontrar por órgano; el matcher no, porque «Bundesamt für SICHERHEIT in der
        # Informationstechnik» le regalaba el contexto. El detalle está en
        # `Licitacion.texto_reglas`.
        ("texto_reglas_norm", "TEXT"),
        # Con qué huella se evaluaron los perfiles sobre esta ficha. Es lo único que
        # distingue «modificada de verdad» de «republicada idéntica»: `visto_ultima_vez`
        # no sirve, porque `guardar()` lo toca también en la rama «igual». Sin esta
        # columna, cada ingesta diaria reevaluaba las 673.755 filas de la base —39 s de
        # Python— y emitía 2,7 millones de DELETE contra una tabla `matches` de 3.705.
        ("huella_evaluada", "TEXT"),
        # La fecha de fin estimada cuando la fuente no da con qué calcularla, y con qué se
        # ha estimado. Ver `model.fin_estimado`. Va aparte de `fecha_fin_prevista` para
        # que una fecha estimada no pase nunca por publicada.
        ("fecha_formalizacion", "TEXT"),
        ("fecha_anuncio_adjudicacion", "TEXT"),
        ("fecha_fin_estimada", "TEXT"),
        ("fin_origen", "TEXT"),
        ("fin_base", "TEXT"),
        # 1 si es un sistema dinámico de adquisición: su «fin de plazo» es hasta cuándo
        # admite adhesiones, no un plazo de concurso. Ver `model.parece_sda`.
        ("sda", "INTEGER"),
        # Datos enriquecidos del eForms (criterios, competencia, registro del ganador, contacto,
        # prórrogas, jerarquía administrativa y documentos con nombre real).
        ("peso_precio", "REAL"),
        ("peso_tecnico", "REAL"),
        ("peso_subjetivo", "REAL"),
        ("num_ofertas", "INTEGER"),
        ("oferta_mas_baja", "REAL"),
        ("oferta_mas_alta", "REAL"),
        ("ofertas_pyme", "INTEGER"),
        ("adjudicatario_pyme", "INTEGER"),
        ("nif_adjudicatario", "TEXT"),
        ("organo_telefono", "TEXT"),
        ("organo_email", "TEXT"),
        ("organo_web", "TEXT"),
        ("organo_perfil_url", "TEXT"),
        ("prorroga_texto", "TEXT"),
        ("prorroga_meses", "REAL"),
        ("nivel_admin", "TEXT"),
        ("organo_padre", "TEXT"),
        ("leitweg_id", "TEXT"),
        ("documentos", "TEXT"),
        # El país. Con valor por defecto y no a NULL: todo lo guardado hasta ahora es de
        # Alemania, y así SQLite lo da por puesto sin reescribir medio millón de filas.
        ("land", "TEXT NOT NULL DEFAULT 'DE'"),
    ],
    "avisos_cambios": [
        ("estado", "TEXT"),
        ("importe", "REAL"),
        ("cierre_inminente", "TEXT"),
    ],
    "revisiones": [
        ("motivo_descarte", "TEXT"),
    ],
    # Los lotes que casan de una licitación con varios, y lo que suman: lo que usan la
    # tarjeta («Encaja el lote 3…») y la ordenación por importe. Ver
    # `matching._lotes_que_encajan`.
    "matches": [
        ("lotes", "TEXT"),
        ("importe_lotes", "REAL"),
        # Entró, pero seguramente de rebote: la Bandeja la agrupa aparte. La escribe
        # `matching.reevaluar` (ver `matching._es_dudosa`).
        ("dudosa", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "licitaciones_versiones": [
        ("fecha_cambio", "TEXT"),
    ],
    # «Volver a llamar» en Vencimientos: el día y el último del que se avisó.
    "prospeccion": [
        ("llamar_el", "TEXT"),
        ("llamar_avisado", "TEXT"),
    ],
    # Ver el comentario de la columna en el esquema de `ingest_log`.
    "ingest_log": [
        ("frescura", "TEXT"),
    ],
}


# Índices sobre columnas añadidas después. Van aquí y no en ESQUEMA porque el script
# del esquema se ejecuta antes de la migración, y crear un índice sobre una columna
# que la tabla vieja todavía no tiene aborta el arranque.
INDICES_NUEVOS = (
    "CREATE INDEX IF NOT EXISTS idx_lic_fin   ON licitaciones (fecha_fin_prevista)",
    "CREATE INDEX IF NOT EXISTS idx_lic_grupo ON licitaciones (clave_grupo)",
    # PARCIAL a propósito: solo indexa las filas pendientes de evaluar, que después de
    # cada pasada son cero. Así ocupa nada y convierte el «¿hay algo nuevo?» de cada
    # mañana en una búsqueda por índice en lugar de un recorrido de las 673.755 filas
    # (unos 700 MB de tabla leídos para casi siempre nada).
    #
    # El WHERE de la consulta tiene que ser LITERALMENTE éste: SQLite solo usa un
    # índice parcial cuando su condición coincide con la de la consulta, y comprobado
    # con EXPLAIN QUERY PLAN, escrito como `IS NULL OR <>` el índice no se usa.
    "CREATE INDEX IF NOT EXISTS idx_lic_pendientes ON licitaciones (id) "
    "WHERE huella_evaluada IS NOT huella",
)

# Índices que NO se crean al abrir la base sino en la búsqueda, que corre por detrás.
# Sobre una base real de 4 GB este tarda unos 18 s, y al abrir se crean ANTES de que el
# servidor conteste: la app de macOS espera como mucho 90 s y, si se pasa, se cierra
# matando la creación a medias, que vuelve a empezar en la siguiente apertura. En la
# búsqueda no tapa nada.
INDICE_CONSULTAS = "idx_lic_organo_exp"
INDICE_ADJUDICACION = "idx_lic_importe_adj"
INDICE_ADJUDICATARIO = "idx_lic_adjudicatario"
INDICES_DIFERIDOS = (
    # Para enlazar una Vorinformation con la licitación que sale de ella: mismo nombre de
    # órgano y mismo número de expediente, sin mayúsculas ni espacios. Es un índice de
    # EXPRESIÓN y la consulta tiene que escribir la expresión igual (ver
    # `consultas.EXPEDIENTE_NORMALIZADO`). Sin él, el cruce de las 2.297 consultas con
    # la base entera tardaba minutos.
    f"CREATE INDEX IF NOT EXISTS {INDICE_CONSULTAS} ON licitaciones "
    "(organo, lower(replace(expediente, ' ', '')))",
    # Para encontrar el expediente de una adjudicación de TED por su importe (ver
    # `parejas_ted_por_adjudicacion`). Sin él serían 22 s de recorrido en cada búsqueda;
    # crearlo sobre una base real de 5 GB son 27 s, una vez.
    f"CREATE INDEX IF NOT EXISTS {INDICE_ADJUDICACION} ON licitaciones "
    "(importe_adjudicacion) WHERE importe_adjudicacion IS NOT NULL",
    # Para saber qué ha ganado cada partner, y con qué organismo, en toda la base y no
    # solo en lo que casa con los perfiles (ver `consultas.contratos_de_partners`). Sin él
    # son 25 s de recorrido; con él, medio segundo. Ocupa 23 MB.
    f"CREATE INDEX IF NOT EXISTS {INDICE_ADJUDICATARIO} ON licitaciones "
    "(adjudicatario) WHERE adjudicatario IS NOT NULL",
)


def crear_indices_diferidos(con) -> None:
    for sql in INDICES_DIFERIDOS:
        con.execute(sql)
    con.commit()


def faltan_indices_diferidos(con) -> bool:
    return not all(hay_indice(con, n) for n in (INDICE_CONSULTAS, INDICE_ADJUDICACION,
                                              INDICE_ADJUDICATARIO))


def hay_indice(con, nombre: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type = 'index' AND name = ?",
                       (nombre,)).fetchone() is not None


# Se sube cuando cambia la forma de calcular `clave_grupo`. Al detectar un valor
# distinto al guardado, se recalcula la clave de todas las filas a partir de los
# datos que ya están en la base, sin volver a descargar nada. Así la base de
# cualquier compañero se autocorrige al actualizar.
VERSION_CLAVE_GRUPO = "3"

# Se sube cuando cambia `unir_ted_sin_plazo`. Va aparte de VERSION_CLAVE_GRUPO a
# propósito: subir aquella recalcula la clave de todas las filas y repite la fusión
# entera, dos minutos sobre la base real con la app esperando; esto son 0,6 s.
VERSION_TED_SIN_PLAZO = "1"

# Se sube cuando cambia lo que se guarda en el snapshot de las versiones, para
# recortar de una vez las copias antiguas.
VERSION_SNAPSHOT = "2"

# Se sube cuando hay que rellenar `texto_norm` en las bases que vienen de antes.
VERSION_TEXTO_NORM = "1"

# Igual, para `texto_reglas_norm`. Va en su propia versión y no reusa la de arriba
# porque son dos columnas con dos contenidos distintos: compartir marcador obligaría a
# recalcular las dos cada vez que cambiara cualquiera de ellas, y son cientos de miles.
VERSION_TEXTO_REGLAS = "1"

# Se sube cuando cambia la forma de estimar `fecha_fin_estimada`. Se recalcula desde las
# columnas que ya están en la base, sin descargar nada, y NO al abrir sino al empezar la
# búsqueda (ver `rellenar_fin_estimado_si_toca`), por lo mismo que INDICES_DIFERIDOS:
# encontrar las filas que pueden llevarla es recorrer la tabla entera, 27 s sobre la base
# real de 4 GB con la caché fría, y al abrir la app espera al servidor.
VERSION_FIN_ESTIMADO = "1"

# Se sube cuando cambia `model.parece_sda` o `propagar_sda`: vuelve a marcar los sistemas
# dinámicos de adquisición de lo ya guardado. Barato: los candidatos salen del índice de
# texto completo, no de recorrer la tabla.
VERSION_SDA = "2"

# Igual, para `estimar_fin_por_expediente`.
VERSION_FIN_POR_EXPEDIENTE = "1"

# Se sube cuando cambia la herencia de BUNDESLAND para anuncios de TED (`heredar_bundesland_ted`).
VERSION_BUNDESLAND_TED = "1"

# Los campos que se reescriben aunque la huella no cambie: están fuera de ella (ver
# `model.CAMPOS_FUERA_DE_HUELLA`), y es lo que permite rellenarlos en lo ya guardado
# volviendo a leer los ficheros descargados, sin reevaluar ni versionar nada.
CAMPOS_FIN = ("fecha_formalizacion", "fecha_anuncio_adjudicacion",
              "fecha_fin_estimada", "fin_origen", "fin_base")

# Lo que se sabe del resultado: cuántos se presentaron, a qué precios y quién es el que
# ganó. Solo vale para el ganador del que habla (ver `completar_enriquecidos`).
GRUPO_RESULTADO = ("num_ofertas", "oferta_mas_baja", "oferta_mas_alta",
                   "ofertas_pyme", "adjudicatario_pyme", "nif_adjudicatario")

# Por grupos, porque se rellenan enteros o nada: el peso del precio de una versión con el
# técnico de otra sería un reparto de criterios que no publicó nadie.
GRUPOS_ENRIQUECIDOS = (
    ("peso_precio", "peso_tecnico", "peso_subjetivo"),
    GRUPO_RESULTADO,
    ("organo_telefono", "organo_email", "organo_web", "organo_perfil_url"),
    ("prorroga_texto", "prorroga_meses"),
    ("nivel_admin", "organo_padre", "leitweg_id"),
    ("documentos",),
)
CAMPOS_ENRIQUECIDOS = tuple(c for grupo in GRUPOS_ENRIQUECIDOS for c in grupo)


def rellenar_fin_estimado_si_toca(con: sqlite3.Connection) -> int | None:
    """Rellena las fechas de fin estimadas de lo ya guardado si no se ha hecho con la
    versión actual. None si no tocaba; si no, cuántas filas ha mirado."""
    if leer_preferencia(con, "version_fin_estimado") == VERSION_FIN_ESTIMADO:
        return None
    n = rellenar_fin_estimado(con)
    escribir_preferencia(con, "version_fin_estimado", VERSION_FIN_ESTIMADO)
    con.commit()
    return n


def completar_fechas_para_estimar(con: sqlite3.Connection, licitaciones) -> int:
    """Escribe en lo ya guardado SOLO la formalización y el anuncio de adjudicación.

    Es para releer los ZIP anuales y sacar de ellos esas dos fechas, que antes no se
    leían. Se escribió cuando `ingest --backfill` devolvía a su versión anterior las
    fichas que el feed diario había actualizado después del ZIP (285 de 188.000 en la
    base real); `guardar()` ya no lo hace (ver `_es_anterior`), pero esto sigue siendo lo
    más barato: no reescribe la ficha, no la reevalúa y no versiona nada. Aquí nada más
    se toca, y nunca se borra una fecha que ya estaba.
    """
    filas = [(l.fecha_formalizacion, l.fecha_anuncio_adjudicacion, l.fuente, l.id_externo)
             for l in licitaciones if l.fecha_formalizacion or l.fecha_anuncio_adjudicacion]
    con.executemany(
        "UPDATE licitaciones SET fecha_formalizacion = COALESCE(?, fecha_formalizacion),"
        " fecha_anuncio_adjudicacion = COALESCE(?, fecha_anuncio_adjudicacion)"
        " WHERE fuente = ? AND id_externo = ?", filas)
    return len(filas)


def rellenar_fin_estimado(con: sqlite3.Connection) -> int:
    """Recalcula la fecha de fin estimada de las filas que pueden tenerla (y la quita de
    las que ya no)."""
    from .model import fin_estimado

    filas = con.execute(
        """SELECT id, fecha_fin_prevista, duracion_meses, fecha_formalizacion,
                  fecha_anuncio_adjudicacion, fecha_publicacion, adjudicatario
             FROM licitaciones
            WHERE fecha_fin_prevista IS NULL AND duracion_meses IS NOT NULL
               OR fecha_fin_estimada IS NOT NULL"""
    ).fetchall()
    cambios = [
        (*fin_estimado(f["fecha_fin_prevista"], f["duracion_meses"],
                       f["fecha_formalizacion"], f["fecha_anuncio_adjudicacion"],
                       f["fecha_publicacion"], f["adjudicatario"]), f["id"])
        for f in filas
    ]
    con.executemany(
        "UPDATE licitaciones SET fecha_fin_estimada = ?, fin_origen = ?, fin_base = ?"
        " WHERE id = ?", cambios)
    con.commit()
    return len(cambios)


def rellenar_texto_norm(con: sqlite3.Connection) -> int:
    """Calcula `texto_norm` de las filas que no lo tengan.

    Las bases de la versión 1.x no guardaban `texto_busqueda` en la tabla, solo en el
    índice: se recupera de ahí antes de normalizarlo.
    """
    from .model import normalizar

    con.execute(
        """UPDATE licitaciones SET texto_busqueda =
                  (SELECT f.texto_busqueda FROM licitaciones_fts f
                    WHERE f.rowid = licitaciones.id)
            WHERE texto_busqueda IS NULL""")
    filas = con.execute(
        "SELECT id, texto_busqueda FROM licitaciones WHERE texto_norm IS NULL"
    ).fetchall()
    if filas:
        con.executemany(
            "UPDATE licitaciones SET texto_norm = ? WHERE id = ?",
            [(normalizar(f["texto_busqueda"]), f["id"]) for f in filas],
        )
        con.commit()
    return len(filas)


def rellenar_texto_reglas(con: sqlite3.Connection) -> int:
    """Calcula `texto_reglas_norm` de las filas que no lo tengan.

    Se recompone desde las columnas y no desde `texto_busqueda`, que es de donde
    saldría la tentación: a `texto_busqueda` ya se le ha pegado el nombre del órgano y
    no hay manera fiable de despegárselo —los separadores son saltos de línea y los
    propios objetos de los pliegos traen saltos de línea a puñados—. Las tres columnas
    que hacen falta están en la tabla, así que se leen de ahí.
    """
    from .model import componer_texto_reglas, normalizar

    filas = con.execute(
        "SELECT id, objeto, descripcion, lote_desc FROM licitaciones"
        " WHERE texto_reglas_norm IS NULL"
    ).fetchall()
    if filas:
        con.executemany(
            "UPDATE licitaciones SET texto_reglas_norm = ? WHERE id = ?",
            [
                (normalizar(componer_texto_reglas(f["objeto"], f["descripcion"],
                                                  f["lote_desc"])), f["id"])
                for f in filas
            ],
        )
        con.commit()
    return len(filas)


def recortar_snapshots(con: sqlite3.Connection) -> int:
    """Reduce los snapshots antiguos a los campos que se siguen usando."""
    import json as _json

    filas = con.execute(
        "SELECT id, snapshot FROM licitaciones_versiones WHERE LENGTH(snapshot) > 400"
    ).fetchall()
    cambios = []
    for f in filas:
        try:
            datos = _json.loads(f["snapshot"])
        except (ValueError, TypeError):
            continue
        recortado = {k: datos.get(k) for k in CAMPOS_SNAPSHOT}
        cambios.append((_json.dumps(recortado, ensure_ascii=False), f["id"]))
    if cambios:
        con.executemany(
            "UPDATE licitaciones_versiones SET snapshot = ? WHERE id = ?", cambios
        )
        con.commit()
        con.execute("VACUUM")
    return len(cambios)


def recomputar_claves_grupo(con: sqlite3.Connection) -> int:
    """Recalcula `clave_grupo` con la lógica actual del modelo."""
    from .model import Licitacion

    filas = con.execute(
        "SELECT id, fuente, id_externo, organo, expediente, objeto, id_procedimiento"
        "  FROM licitaciones"
    ).fetchall()
    cambios = []
    for f in filas:
        clave = Licitacion(
            fuente=f["fuente"], id_externo=f["id_externo"], organo=f["organo"],
            expediente=f["expediente"], objeto=f["objeto"],
            id_procedimiento=f["id_procedimiento"],
        ).clave_grupo
        cambios.append((clave, f["id"]))
    con.executemany("UPDATE licitaciones SET clave_grupo = ? WHERE id = ?", cambios)
    con.commit()
    return len(cambios)


def fusionar_grupos_ted(con: sqlite3.Connection) -> dict:
    """Une el anuncio de TED con el del Bekanntmachungsservice de la misma licitación.

    Todo lo que supera el umbral europeo se publica dos veces, y hasta ahora salía
    como dos filas con dos triajes: `clave_grupo` se calcula por fila y se ancla al
    expediente en PLACSP y al título en TED, porque el «expediente» de TED es su
    número de publicación, único por anuncio. La oficina de ciberseguridad del
    Ministerio de Cultura ocupaba dos filas de la bandeja.

    No se puede resolver dentro de `Licitacion._clave_grupo()`: hace falta comparar
    unas filas con otras, así que es un paso de reconciliación sobre la base.

    La clave es **importe exacto + día de cierre**, y el resto de candidatos se
    descartaron midiendo sobre datos reales:

    - El nombre del órgano no vale: la misma licitación aparece como «Consellería de
      Sanidade- SERGAS» en PLACSP y «Servicio Gallego de Salud» en TED.
    - El título tampoco: PLACSP lo publica en catalán y TED traducido al castellano
      («Manteniment integral de la xarxa local» / «Servicio de mantenimiento integral
      de la red local»). Exigir solape textual rechazaba 245 de 629 duplicados reales.

    Dos licitaciones distintas con el mismo importe al céntimo y el mismo día de
    cierre son raras, pero existen: se midieron 10 casos sobre 629, todos con
    importes redondos (400.000, 660.000, 380.000). Por eso, cuando el grupo contiene
    más de un expediente de casa **no se fusiona nada** y se cuenta como ambiguo,
    en vez de elegir uno a ojo.

    Lo que esta regla no puede unir —TED sin importe, o un importe ambiguo— pasa después
    por una segunda, de órgano, día de cierre y título:
    ver `parejas_ted_por_organo`. Y los anuncios de TED sin plazo —previo, adjudicación—
    siguen después a sus hermanos de TED ya unidos: ver `parejas_ted_por_titulo`. La
    adjudicación que no tiene hermano al que seguir se busca por quién ganó y por cuánto:
    ver `parejas_ted_por_adjudicacion`.
    `anuncios_fusionados` cuenta los de las cuatro, `por_organo` los de la segunda,
    `por_titulo` los de la tercera y `por_adjudicacion` los de la cuarta.

    Lo que estaba apuntado por la clave que deja de existir pasa a la nueva: ver
    `_mover_lo_apuntado`.
    """
    apuntado = _anuncios_de_lo_apuntado(con)
    grupos = con.execute(
        """SELECT l.importe_referencia AS importe,
                  substr(l.fecha_limite_presentacion, 1, 10) AS limite,
                  GROUP_CONCAT(DISTINCT CASE WHEN l.fuente LIKE 'oeffentlichevergabe%'
                                             THEN l.clave_grupo END) AS claves_de_casa
             FROM licitaciones l
            WHERE l.importe_referencia IS NOT NULL AND l.importe_referencia > 0
              AND l.fecha_limite_presentacion IS NOT NULL
            GROUP BY importe, limite
           HAVING SUM(l.fuente = 'ted') > 0 AND SUM(l.fuente LIKE 'oeffentlichevergabe%') > 0"""
    ).fetchall()

    cambios: list[tuple[str, float, str]] = []
    ambiguos = 0
    for g in grupos:
        claves = [c for c in (g["claves_de_casa"] or "").split(",") if c]
        if len(claves) != 1:
            ambiguos += 1
            continue
        cambios.append((claves[0], g["importe"], g["limite"]))

    fusionadas = 0
    for clave, importe, limite in cambios:
        cur = con.execute(
            """UPDATE licitaciones SET clave_grupo = ?
                WHERE fuente = 'ted' AND importe_referencia = ?
                  AND substr(fecha_limite_presentacion, 1, 10) = ?
                  AND clave_grupo IS NOT ?""",
            (clave, importe, limite, clave),
        )
        fusionadas += cur.rowcount

    # Después de la primera regla, nunca antes: solo mira lo que esa no ha podido unir.
    parejas, ambiguos_organo = parejas_ted_por_organo(con)
    con.executemany("UPDATE licitaciones SET clave_grupo = ? WHERE id = ?",
                    [(clave, ted_id) for ted_id, clave in parejas])
    fusionadas += len(parejas)

    # Y la última, sobre lo que las dos anteriores ya han unido: los anuncios de TED sin
    # plazo —el previo, el de adjudicación— que se quedaron atrás.
    hermanos, ambiguos_titulo = unir_ted_sin_plazo(con)

    # Las adjudicaciones que siguen sueltas. Las que se unen aquí son a su vez el ancla de
    # sus hermanos —el previo de ese mismo contrato—, así que la anterior se repite.
    adjudicaciones, ambiguos_adjudicacion = parejas_ted_por_adjudicacion(con)
    if adjudicaciones:
        con.executemany("UPDATE licitaciones SET clave_grupo = ? WHERE id = ?",
                        [(clave, ted_id) for ted_id, clave in adjudicaciones])
        mas, ambiguos_titulo = unir_ted_sin_plazo(con)
        hermanos += mas
    fusionadas += hermanos + len(adjudicaciones)
    _mover_lo_apuntado(con, apuntado)
    con.commit()
    return {"grupos": len(cambios), "anuncios_fusionados": fusionadas, "ambiguos": ambiguos,
            "por_organo": len(parejas), "ambiguos_por_organo": ambiguos_organo,
            "por_titulo": hermanos, "ambiguos_por_titulo": ambiguos_titulo,
            "por_adjudicacion": len(adjudicaciones),
            "ambiguos_por_adjudicacion": ambiguos_adjudicacion}


# Lo que se guarda por `clave_grupo` y tiene que seguir al expediente cuando cambia de clave:
# lo que sigues desde Vencimientos y los avisos ya vistos. `avisos_cambios` no: es la foto
# del expediente, y con el que acaba de unirse todo parecería un cambio (los documentos, el
# plazo). Sin foto se hace una nueva sin avisar.
TABLAS_POR_CLAVE = ("prospeccion", "avisos_relicitacion", "avisos_adjudicacion")


def _anuncios_de_lo_apuntado(con: sqlite3.Connection) -> dict[str, list[int]]:
    """Los anuncios de cada clave que sale en `TABLAS_POR_CLAVE`, antes de unir nada."""
    claves = {f[0] for tabla in TABLAS_POR_CLAVE
              for f in con.execute(f"SELECT clave FROM {tabla}")}
    return {clave: [f[0] for f in con.execute(
                "SELECT id FROM licitaciones WHERE clave_grupo = ?", (clave,))]
            for clave in claves}


def _mover_lo_apuntado(con: sqlite3.Connection, antes: dict[str, list[int]]) -> None:
    """Lleva a la clave nueva lo apuntado en un expediente cuyos anuncios se han unido a otro.

    El caso real: el aviso de relicitación de un contrato de INCIBE, ya visto, volvía a
    salir al unirse su adjudicación de TED con la de PLACSP. Y un contrato seguido desde
    Vencimientos dejaba de estarlo. Si el expediente de destino ya tenía lo suyo, manda. Y
    si la clave vieja se queda con algún anuncio —el título de TED se recorta, y los lotes
    de INCIBE la compartían—, conserva también lo suyo.
    """
    for clave, ids in antes.items():
        ahora_en = {f[0] for tanda in _por_tandas(ids) for f in con.execute(
            "SELECT clave_grupo FROM licitaciones"
            f" WHERE id IN ({', '.join('?' * len(tanda))})", tanda)}
        nuevas = ahora_en - {clave, None}
        if not nuevas:
            continue
        for tabla in TABLAS_POR_CLAVE:
            for f in con.execute(f"SELECT * FROM {tabla} WHERE clave = ?", (clave,)).fetchall():
                valores = dict(f)
                con.executemany(
                    f"INSERT OR IGNORE INTO {tabla} ({', '.join(valores)})"
                    f" VALUES ({', '.join('?' * len(valores))})",
                    [tuple({**valores, "clave": nueva}.values()) for nueva in nuevas])
            if clave not in ahora_en:
                con.execute(f"DELETE FROM {tabla} WHERE clave = ?", (clave,))


# Cuánto pueden separarse el anuncio nacional y el de TED que se unen por el título, en días.
# De la licitación a la adjudicación pasan meses; más allá de dos años, el mismo título es ya
# el contrato siguiente.
DIAS_GEMELO_TED = 730


def unir_nacionales_con_ted(con: sqlite3.Connection) -> int:
    """Pone lo de TenderNed y del portal austriaco en el expediente que ya tiene TED.

    Lo que pasa del umbral europeo se publica en los dos sitios, y algún comprador manda a TED
    también lo nacional. Sin esto saldrían dos tarjetas de la misma licitación, y la Auswertung
    la contaría dos veces. Se reconocen, por este orden:

    1. por el número de TED, que TenderNed a veces da;
    2. por el identificador de procedimiento, que en el eForms austriaco es el de TED;
    3. por comprador y título iguales, en el mismo país y con menos de dos años de por medio.

    El tercero es para los «Kerndaten» austriacos, que no traen ninguno de los dos. Si encajan
    dos expedientes de TED no se elige: hay compradores que titulan igual todos sus pedidos.
    No hace commit. Devuelve cuántos anuncios han cambiado de expediente.
    """
    marcas = ", ".join("?" * len(FUENTES_NACIONALES))
    propios = con.execute(
        f"""SELECT id, land, organo, objeto, id_procedimiento, clave_grupo, fecha_publicacion,
                   raw FROM licitaciones WHERE fuente IN ({marcas})""",
        FUENTES_NACIONALES).fetchall()
    if not propios:
        return 0

    por_numero: dict[str, str] = {}
    por_procedimiento: dict[str, str] = {}
    por_titulo: dict[tuple, list] = {}
    for t in con.execute(
            """SELECT id_externo, land, organo, objeto, id_procedimiento, clave_grupo,
                      fecha_publicacion FROM licitaciones
                WHERE fuente = ? AND clave_grupo IS NOT NULL""", (FUENTE_VECINOS,)):
        por_numero[t["id_externo"]] = t["clave_grupo"]
        if t["id_procedimiento"]:
            por_procedimiento[t["id_procedimiento"].lower()] = t["clave_grupo"]
        por_titulo.setdefault(_firma_nacional(t), []).append(t)

    def gemelo(p) -> str | None:
        numero = json.loads(p["raw"] or "{}").get("ted")
        clave = por_numero.get(numero) or por_procedimiento.get(
            (p["id_procedimiento"] or "").lower())
        if clave:
            return clave
        firma = _firma_nacional(p)
        if not all(firma):
            return None
        claves = {t["clave_grupo"] for t in por_titulo.get(firma, ())
                  if _dias_entre(p["fecha_publicacion"], t["fecha_publicacion"]) <= DIAS_GEMELO_TED}
        return claves.pop() if len(claves) == 1 else None

    cambios = [(clave, p["id"]) for p in propios
               if (clave := gemelo(p)) and clave != p["clave_grupo"]]
    if cambios:
        apuntado = _anuncios_de_lo_apuntado(con)
        con.executemany("UPDATE licitaciones SET clave_grupo = ? WHERE id = ?", cambios)
        _mover_lo_apuntado(con, apuntado)
    return len(cambios)


def _firma_nacional(f) -> tuple[str, str, str]:
    from .model import normalizar

    def plano(texto) -> str:
        return re.sub(r"[^a-z0-9]+", " ", normalizar(texto)).strip()
    return (f["land"] or "", plano(f["organo"]), plano(f["objeto"]))


def _dias_entre(a: str | None, b: str | None) -> float:
    try:
        return abs((date.fromisoformat((a or "")[:10]) - date.fromisoformat((b or "")[:10])).days)
    except ValueError:
        return float("inf")


def unir_ted_sin_plazo(con: sqlite3.Connection) -> tuple[int, int]:
    """Aplica `parejas_ted_por_titulo` hasta que no quede nada que unir.

    Una pasada no basta: un anuncio que se une en ella puede ser el ancla de un hermano
    que en esa misma pasada aún no tenía a quién seguir. Medido sobre la base real, la
    segunda pasada une 7 más y la tercera ninguno; el tope es por si algún día no
    converge. Devuelve (unidos, ambiguos de la última pasada). No hace commit.
    """
    unidos, ambiguos = 0, 0
    for _ in range(5):
        parejas, ambiguos = parejas_ted_por_titulo(con)
        if not parejas:
            break
        con.executemany("UPDATE licitaciones SET clave_grupo = ? WHERE id = ?",
                        [(clave, ted_id) for ted_id, clave in parejas])
        unidos += len(parejas)
    return unidos, ambiguos


# Cuánto puede separarse un anuncio de TED sin plazo del de licitación al que se une, en
# días desde la publicación de este. El previo va antes y se publica hasta un año antes
# (el máximo que admite la directiva para reducir plazos con él); la adjudicación va
# después, y dos años bastan para resolver casi cualquier procedimiento.
DIAS_PREVIO_ANTES = 365
DIAS_ADJUDICACION_DESPUES = 730
DIAS_OTRO_ANUNCIO = 365
# Y de otra adjudicación del mismo procedimiento, cuando solo se conoce esa: la de otro
# lote, que se resuelve por las mismas fechas.
DIAS_OTRA_ADJUDICACION = 120


def parejas_ted_por_titulo(con: sqlite3.Connection) -> tuple[list[tuple[int, str]], int]:
    """Los anuncios de TED sin plazo que se quedaron fuera del expediente de su licitación.

    Devuelve `([(id del anuncio, clave_grupo de destino)], ambiguos)` y no escribe nada.

    Las dos reglas de arriba necesitan día de cierre, y un anuncio previo o uno de
    adjudicación no lo tienen. Así que al unir el anuncio de licitación de TED con su
    expediente de PLACSP, sus hermanos de TED —que compartían con él la clave por
    título— se quedaban solos. El caso real: la «Estrategia de Cultura en Alfabetización
    mediática y ciberseguridad» de Castilla-La Mancha, adjudicada en octubre, seguía en
    la Bandeja como abierta por su anuncio previo de junio, «sin plazo» y sin rastro de la
    adjudicación.

    La regla aprovecha lo que ya se sabe: si un anuncio de TED con la MISMA clave por
    título (mismo órgano, mismo título) ya está unido a un expediente de PLACSP o
    Cataluña, el hermano va al mismo expediente. Con dos condiciones:

    - Que esa clave lleve a un único expediente. Un contrato que se licita cada año con el
      mismo título tiene un expediente por año, y entonces no se sabe a cuál va: ambiguo.
    - Que las fechas cuadren con el lugar del anuncio en la vida de un contrato: el previo,
      antes del de licitación (`DIAS_PREVIO_ANTES`); la adjudicación, después
      (`DIAS_ADJUDICACION_DESPUES`). Así no se cuela la adjudicación del contrato anterior
      con el mismo título.

    Si de ese expediente solo hay unida una **adjudicación** (ver
    `parejas_ted_por_adjudicacion`), el orden es el contrario: el anuncio de licitación va
    antes, y lo que se publique después con el mismo título es el contrato siguiente. Sin
    esa distinción, la licitación nueva de cada año habría entrado en el expediente ya
    cerrado del anterior —y heredado su «descartado»—, y medido sobre la base real se
    colaban 15 adjudicaciones de otro año. Un expediente así, si las fechas no cuadran, ni
    siquiera cuenta para decidir que hay más de uno. Y tenga lo que tenga unido, una
    licitación publicada después de su primera adjudicación tampoco es suya.
    """
    from .model import (ESTADO_ADJUDICADA, ESTADO_ANULADA, ESTADO_FORMALIZADA,
                        ESTADO_PREVIO, ESTADO_PUBLICADA, ESTADO_RESUELTA, Licitacion)

    cerrados = {ESTADO_ADJUDICADA, ESTADO_FORMALIZADA, ESTADO_RESUELTA, ESTADO_ANULADA}
    filas = con.execute(
        """SELECT t.id, t.id_externo, t.organo, t.expediente, t.objeto, t.estado,
                  substr(t.fecha_publicacion, 1, 10) AS publicada, t.clave_grupo,
                  EXISTS (SELECT 1 FROM licitaciones h
                           WHERE h.clave_grupo = t.clave_grupo AND h.fuente != 'ted')
                      AS anclado
             FROM licitaciones t
            WHERE t.fuente = 'ted' AND t.clave_grupo IS NOT NULL"""
    ).fetchall()

    def por_titulo(f) -> str:
        return Licitacion(fuente="ted", id_externo=f["id_externo"], organo=f["organo"],
                          expediente=f["expediente"], objeto=f["objeto"]).clave_grupo

    # Clave por título -> {expediente al que ya está unido: (primera publicación de TED,
    # primera adjudicación de TED o None, si lo único que hay unido son adjudicaciones)}.
    destinos: dict[str, dict[str, tuple[str, str | None, bool]]] = {}
    sueltos = []
    for f in filas:
        if f["anclado"]:
            if f["publicada"]:
                d = destinos.setdefault(por_titulo(f), {})
                fecha, adjudicada, solo = d.get(f["clave_grupo"], (f["publicada"], None, True))
                cerrado = f["estado"] in cerrados
                if cerrado:
                    adjudicada = min(adjudicada or f["publicada"], f["publicada"])
                d[f["clave_grupo"]] = (min(fecha, f["publicada"]), adjudicada,
                                       solo and cerrado)
        else:
            sueltos.append(f)

    def cuadra(f, ancla: tuple[str, str | None, bool]) -> bool:
        fecha, adjudicada, solo_adjudicacion = ancla
        if f["estado"] == ESTADO_PUBLICADA and adjudicada and f["publicada"] > adjudicada:
            return False
        try:
            dias = (date.fromisoformat(f["publicada"]) - date.fromisoformat(fecha)).days
        except ValueError:
            return False
        if f["estado"] == ESTADO_PREVIO:
            return -DIAS_PREVIO_ANTES <= dias <= 0
        if solo_adjudicacion:
            if f["estado"] in cerrados:
                return abs(dias) <= DIAS_OTRA_ADJUDICACION
            return -DIAS_OTRO_ANUNCIO <= dias <= 0
        if f["estado"] in cerrados:
            return 0 <= dias <= DIAS_ADJUDICACION_DESPUES
        return abs(dias) <= DIAS_OTRO_ANUNCIO

    parejas: list[tuple[int, str]] = []
    ambiguos = 0
    textos: dict[str, set] = {}
    for f in sueltos:
        if not f["publicada"]:
            continue
        candidatos = {clave: ancla for clave, ancla in destinos.get(por_titulo(f), {}).items()
                      if not ancla[2] or cuadra(f, ancla)}
        if not candidatos:
            continue
        if len(candidatos) > 1:
            ambiguos += 1
            continue
        (clave, ancla), = candidatos.items()
        if cuadra(f, ancla) and _titulo_casa_con_grupo(con, f, clave, textos):
            parejas.append((f["id"], clave))
    return parejas, ambiguos


# Días entre la adjudicación publicada en la fuente nacional y el anuncio de TED. TED puede
# adelantarse unos días a PLACSP y tardar meses. Con el título a favor se admite más que
# sin él, donde solo queda el órgano para confirmar que es el mismo contrato.
DIAS_TED_ANTES_DE_ADJUDICAR = 30
DIAS_TED_TRAS_ADJUDICAR = 365
DIAS_TED_TRAS_ADJUDICAR_SIN_TITULO = 120


def parejas_ted_por_adjudicacion(con: sqlite3.Connection) -> tuple[list[tuple[int, str]], int]:
    """Las adjudicaciones de TED sueltas, con el expediente que dice lo mismo.

    Devuelve `([(id del anuncio, clave_grupo de destino)], ambiguos)` y no escribe nada.

    El anuncio de adjudicación de TED no lleva plazo, y muchas veces no hay de él un
    anuncio de licitación al que seguir: el radar no lo tenía, o el título de uno y otro no
    es igual. Salía en la Bandeja al lado del expediente de PLACSP ya adjudicado, con otro
    triaje. El caso real: el «Lote C» del Banco de España, adjudicado a S2 Grupo por
    387.390 €, dos veces.

    Lo que tienen en común es el resultado: **la misma adjudicataria y el mismo importe de
    adjudicación, al céntimo**. No basta, porque un acuerdo marco reparte contratos iguales
    entre las mismas empresas, así que además:

    - Que el título se parezca (`_titulo_casa_con_grupo`) o que el órgano sea el mismo. Con
      ninguna de las dos, las 5 que salían eran otro contrato. Una sola basta: el órgano se
      escribe distinto en cada sitio y PLACSP abrevia muchos títulos («c.b. oficina apoyo a
      la ciberseguridad en capadr»).
    - Que las fechas cuadren (`DIAS_TED_TRAS_ADJUDICAR`), por los contratos que se repiten
      cada año con la misma empresa y el mismo precio.
    - Que lleve a un único expediente. Si no, no se elige.
    """
    from .consultas import empresas_en, normalizar_empresa

    # Sin el índice, cada anuncio sería un recorrido de la tabla. Lo crea la búsqueda antes
    # de llegar aquí; al abrir una base que aún no lo tiene, esta regla espera a la próxima.
    if not hay_indice(con, INDICE_ADJUDICACION):
        return [], 0

    def empresas(adjudicatario: str) -> set:
        return {normalizar_empresa(e) for e in empresas_en(adjudicatario)} - {None}

    def dia(texto: str | None) -> date | None:
        try:
            return date.fromisoformat((texto or "")[:10])
        except ValueError:
            return None

    sueltas = con.execute(
        """SELECT t.id, t.organo, t.objeto, t.adjudicatario, t.importe_referencia AS importe,
                  t.fecha_publicacion AS publicada
             FROM licitaciones t
            WHERE t.fuente = 'ted' AND t.adjudicatario IS NOT NULL
              AND t.importe_referencia > 0 AND t.clave_grupo IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM licitaciones h
                               WHERE h.clave_grupo = t.clave_grupo AND h.fuente != 'ted')"""
    ).fetchall()
    parejas: list[tuple[int, str]] = []
    ambiguos = 0
    textos: dict[str, set] = {}
    for t in sueltas:
        ganadoras, publicada = empresas(t["adjudicatario"]), dia(t["publicada"])
        if not ganadoras or publicada is None:
            continue
        organo = _organo_comparable(t["organo"])
        destinos = set()
        for c in con.execute(
                """SELECT clave_grupo, organo, adjudicatario,
                          COALESCE(fecha_adjudicacion, fecha_publicacion) AS adjudicada
                     FROM licitaciones
                    WHERE importe_adjudicacion = ? AND fuente != 'ted'
                      AND adjudicatario IS NOT NULL AND clave_grupo IS NOT NULL""",
                (t["importe"],)):
            adjudicada = dia(c["adjudicada"])
            if c["clave_grupo"] in destinos or adjudicada is None:
                continue
            dias = (publicada - adjudicada).days
            if not -DIAS_TED_ANTES_DE_ADJUDICAR <= dias <= DIAS_TED_TRAS_ADJUDICAR:
                continue
            if not ganadoras & empresas(c["adjudicatario"]):
                continue
            if (_titulo_casa_con_grupo(con, t, c["clave_grupo"], textos)
                    or (dias <= DIAS_TED_TRAS_ADJUDICAR_SIN_TITULO and organo
                        and organo == _organo_comparable(c["organo"]))):
                destinos.add(c["clave_grupo"])
        if len(destinos) == 1:
            parejas.append((t["id"], destinos.pop()))
        elif destinos:
            ambiguos += 1
    return parejas, ambiguos


def _titulo_casa_con_grupo(con: sqlite3.Connection, ted, clave: str,
                           cache: dict[str, set]) -> bool:
    """Si el título del anuncio de TED se parece al texto del expediente de destino.

    La misma prueba que `parejas_ted_por_organo` (`UMBRAL_TITULO_TED`), y por lo mismo:
    la regla del importe a veces une dos contratos distintos que coinciden al céntimo y
    en el día de cierre. Sin esta prueba, `parejas_ted_por_titulo` arrastraba ese error a
    los hermanos: medido, la adjudicación de una «consultoría en publicidad» acababa en
    el expediente de un «segmento espacial en banda Ku».
    """
    from .model import titulo_util_ted

    raices_ted = _raices(titulo_util_ted(ted["objeto"])) - _raices(ted["organo"])
    if not raices_ted:
        return False
    if clave not in cache:
        raices: set = set()
        for f in con.execute(
                """SELECT objeto, descripcion, lote_desc FROM licitaciones
                    WHERE clave_grupo = ? AND fuente != 'ted'""", (clave,)):
            raices |= _raices(" ".join(p for p in (f["objeto"], f["descripcion"],
                                                   f["lote_desc"]) if p))
        cache[clave] = raices
    return len(raices_ted & cache[clave]) / len(raices_ted) >= UMBRAL_TITULO_TED


# Raíces que salen en el título de casi cualquier contrato y no dicen cuál es: «Lieferung»,
# «Leistung», «Rahmenvertrag», «Ausschreibung»… Contarlas como coincidencia daría por
# iguales dos contratos que solo comparten ser contratos.
_RAICES_GENERICAS = frozenset((
    "lief", "leis", "dien", "rahm", "vert", "vere", "auft", "auss", "verg", "besc", "durc",
    "erbr", "ausf", "allg", "vers", "proj", "neub", "deut", "sowi", "eine", "bauv",
))

# Qué parte del título de TED tiene que aparecer en el texto del expediente candidato.
# Medido sobre la base real con los 113 anuncios que la regla del órgano encontraba: por
# debajo de la mitad, casi todos eran otro contrato del mismo órgano que cerraba el
# mismo día («Desarrollo de aplicaciones Java» contra unas obras en la sede); de la mitad
# para arriba, casi todos eran el mismo contrato, muchos traducidos del catalán. Subirlo
# a 0,7 para quitar el único error que quedaba costaba ocho parejas buenas.
UMBRAL_TITULO_TED = 0.5


def _raices(texto: str | None) -> set[str]:
    """Las cuatro primeras letras de cada palabra de cinco o más, sin acentos.

    Cuatro letras porque aguantan la flexión y los compuestos del alemán: «Schulung»,
    «Schulungen» y «Schulungsleistungen».
    """
    from .model import normalizar

    return {p[:4] for p in re.findall(r"[a-z0-9]{5,}", normalizar(texto))} - _RAICES_GENERICAS


def _organo_comparable(organo: str | None) -> str:
    """El nombre del órgano sin acentos, espacios ni signos, como en `clave_grupo`."""
    from .model import normalizar

    return re.sub(r"[^a-z0-9]+", "", normalizar(organo))[:40]


def parejas_ted_por_organo(con: sqlite3.Connection) -> tuple[list[tuple[int, str]], int]:
    """Los anuncios de TED que la regla del importe no ha unido, con el grupo al que van.

    Devuelve `([(id del anuncio de TED, clave_grupo de destino)], ambiguos)` y no escribe
    nada, para poder medirla contra una base sin tocarla.

    Hace falta porque TED no siempre publica el importe: la homologación de formación
    del Ens d'Abastament d'Aigua Ter-Llobregat salía dos veces en la Bandeja, el anuncio
    catalán y el de TED en castellano, y su importe en TED es NULL. En la base real, 1.024
    de los 8.472 anuncios de TED no traen importe. Extender la regla del importe a
    `catalunya` no habría unido ninguno —medido: cero—, porque lo que se publica en
    Cataluña también está en las plataformas agregadas de PLACSP y ya comparte grupo con
    él; lo que faltaba era una regla que no dependiera del importe.

    La clave es **mismo órgano + mismo día de cierre + título parecido** contra cualquier
    fuente que no sea TED. El órgano y el día solos no bastan: sobre
    la base real eran 113 parejas y casi la mitad, otro contrato del mismo órgano que
    cerraba el mismo día; de ahí el título (`UMBRAL_TITULO_TED`). Con las tres salen 132
    parejas y 11 ambiguas; revisadas a mano, una sola era otro contrato —dos
    mantenimientos de equipos del mismo hospital que cerraban el mismo día—. Si más de
    un expediente pasa el umbral, no se elige: se cuenta como ambiguo y se deja como
    está, igual que la regla del importe.
    """
    from .model import titulo_util_ted

    pendientes = con.execute(
        """SELECT t.id, t.organo, t.objeto,
                  substr(t.fecha_limite_presentacion, 1, 10) AS dia
             FROM licitaciones t
            WHERE t.fuente = 'ted' AND t.fecha_limite_presentacion IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM licitaciones h
                               WHERE h.clave_grupo = t.clave_grupo AND h.fuente != 'ted')"""
    ).fetchall()
    por_dia: dict[str, list] = {}
    for t in pendientes:
        por_dia.setdefault(t["dia"], []).append(t)

    # Los nombres de órgano se repiten muchísimo —unas 660 fichas cierran cada día, de
    # unos pocos cientos de órganos— y normalizarlos era el 80 % del tiempo.
    comparables: dict = {}

    def organo(nombre):
        if nombre not in comparables:
            comparables[nombre] = _organo_comparable(nombre)
        return comparables[nombre]

    parejas: list[tuple[int, str]] = []
    ambiguos = 0
    for dia, anuncios in por_dia.items():
        try:
            siguiente = (date.fromisoformat(dia) + timedelta(days=1)).isoformat()
        except ValueError:
            continue
        # Por rango y no con `substr(...) = ?`, para que entre por `idx_lic_limite`. Y
        # primero solo el órgano: el texto se lee únicamente de los que pueden ser.
        candidatos: dict[str, list] = {}
        for h in con.execute(
            """SELECT id, organo, clave_grupo FROM licitaciones
                WHERE fecha_limite_presentacion >= ? AND fecha_limite_presentacion < ?
                  AND fuente != 'ted' AND clave_grupo IS NOT NULL""", (dia, siguiente)):
            candidatos.setdefault(organo(h["organo"]), []).append(h)
        for t in anuncios:
            del_organo = candidatos.get(organo(t["organo"]))
            # Sin las palabras del nombre del órgano, que los dos textos comparten por ser
            # del mismo órgano y no por ser el mismo contrato: «Soporte informático a los
            # centros de MC MUTUAL» casaba por «mutual» con una auditoría de MC Mutual.
            raices_ted = _raices(titulo_util_ted(t["objeto"])) - _raices(t["organo"])
            if not del_organo or not raices_ted:
                continue
            ids = [h["id"] for h in del_organo]
            texto_por_clave: dict[str, set] = {}
            for f in con.execute(
                f"""SELECT clave_grupo, objeto, descripcion, lote_desc FROM licitaciones
                     WHERE id IN ({", ".join("?" * len(ids))})""", ids):
                texto = " ".join(p for p in (f["objeto"], f["descripcion"], f["lote_desc"]) if p)
                texto_por_clave.setdefault(f["clave_grupo"], set()).update(_raices(texto))
            buenas = [
                clave for clave, raices in texto_por_clave.items()
                if len(raices_ted & raices) / len(raices_ted) >= UMBRAL_TITULO_TED
            ]
            if len(buenas) == 1:
                parejas.append((t["id"], buenas[0]))
            elif len(buenas) > 1:
                ambiguos += 1
    return parejas, ambiguos


def migrar(con: sqlite3.Connection) -> list[str]:
    """Añade las columnas que falten. Idempotente: se ejecuta en cada arranque."""
    aplicadas = []
    for tabla, columnas in COLUMNAS_NUEVAS.items():
        existentes = {
            f["name"] for f in con.execute(f"PRAGMA table_info({tabla})").fetchall()
        }
        if not existentes:  # la tabla aún no existe; el esquema la crea completa
            continue
        for nombre, tipo in columnas:
            if nombre not in existentes:
                con.execute(f"ALTER TABLE {tabla} ADD COLUMN {nombre} {tipo}")
                aplicadas.append(f"{tabla}.{nombre}")
    for sql in INDICES_NUEVOS:
        con.execute(sql)
    if aplicadas:
        con.commit()

    # Vencimientos dejó de distinguir «contactado» y «reunión»: ahora se sigue o no se
    # sigue, y lo que estaba en marcha pasa a «siguiendo» con su nota intacta.
    # Se mira antes con un SELECT y solo se escribe si queda algo que pasar. Un UPDATE
    # pide el cerrojo de escritura aunque no toque ninguna fila, y con una búsqueda en
    # marcha ese cerrojo puede estar tomado minutos: abrir la base esperaba 30 s y
    # acababa en «database is locked» para no cambiar nada.
    if con.execute("SELECT 1 FROM prospeccion"
                   " WHERE estado IN ('contactado', 'reunion') LIMIT 1").fetchone():
        pasados = con.execute("UPDATE prospeccion SET estado = 'siguiendo'"
                              " WHERE estado IN ('contactado', 'reunion')").rowcount
        con.commit()
        aplicadas.append(f"Vertragsenden: „kontaktiert“ und „Termin“ werden zu „beobachtet“ ({pasados})")

    # Autocorrección de las claves de agrupación cuando cambia su lógica.
    if con.execute("SELECT COUNT(*) FROM licitaciones").fetchone()[0]:
        guardada = leer_preferencia(con, "version_clave_grupo")
        if guardada != VERSION_CLAVE_GRUPO:
            n = recomputar_claves_grupo(con)
            # Después del recálculo por fila, nunca antes: la fusión compara las
            # claves ya calculadas de unas filas con otras.
            fusion = fusionar_grupos_ted(con)
            unir_nacionales_con_ted(con)
            escribir_preferencia(con, "version_clave_grupo", VERSION_CLAVE_GRUPO)
            con.commit()
            aplicadas.append(f"Vorgänge neu gruppiert ({n} Bekanntmachungen)")
            if fusion["anuncios_fusionados"]:
                aplicadas.append(
                    f"TED-Bekanntmachungen ihrem Vorgang zugeordnet "
                    f"({fusion['anuncios_fusionados']})"
                )
            # Detrás del reagrupamiento: los anuncios que acaban de cambiar de grupo
            # tienen que quedarse con el triaje del expediente al que ahora pertenecen.
            heredados = propagar_revisiones_en_grupos(con)
            if heredados:
                aplicadas.append(
                    f"Bearbeitungsstatus auf {heredados} Bekanntmachungen desselben Vorgangs übertragen"
                )

        if leer_preferencia(con, "version_ted_sin_plazo") != VERSION_TED_SIN_PLAZO:
            unidos, _ = unir_ted_sin_plazo(con)
            # Como tras la fusión: lo que entra en un expediente ya triado hereda su
            # triaje, o lo descartado volvería a la Bandeja por el anuncio previo.
            heredados = propagar_revisiones_en_grupos(con) if unidos else 0
            escribir_preferencia(con, "version_ted_sin_plazo", VERSION_TED_SIN_PLAZO)
            con.commit()
            if unidos:
                aplicadas.append(f"Vorinformationen und Zuschläge aus TED ihrem Vorgang "
                                 f"zugeordnet ({unidos}; Status übertragen: {heredados})")

        if leer_preferencia(con, "version_texto_norm") != VERSION_TEXTO_NORM:
            n = rellenar_texto_norm(con)
            escribir_preferencia(con, "version_texto_norm", VERSION_TEXTO_NORM)
            con.commit()
            if n:
                aplicadas.append(f"Suchtext normalisiert ({n} Bekanntmachungen)")

        if leer_preferencia(con, "version_texto_reglas") != VERSION_TEXTO_REGLAS:
            n = rellenar_texto_reglas(con)
            escribir_preferencia(con, "version_texto_reglas", VERSION_TEXTO_REGLAS)
            con.commit()
            if n:
                aplicadas.append(f"Text für die Suchbegriffe berechnet ({n} Bekanntmachungen)")

        version_sda = leer_preferencia(con, "version_sda")
        if version_sda != VERSION_SDA:
            n = marcar_sda(con, completa=version_sda is None)
            escribir_preferencia(con, "version_sda", VERSION_SDA)
            con.commit()
            if n:
                aplicadas.append(f"dynamische Beschaffungssysteme markiert ({n} Bekanntmachungen)")

        if leer_preferencia(con, "version_fin_por_expediente") != VERSION_FIN_POR_EXPEDIENTE:
            n = estimar_fin_por_expediente(con)
            escribir_preferencia(con, "version_fin_por_expediente", VERSION_FIN_POR_EXPEDIENTE)
            con.commit()
            if n:
                aplicadas.append(f"Vertragsende aus der Laufzeit des Vorgangs geschätzt ({n})")

        if leer_preferencia(con, "version_bundesland_ted") != VERSION_BUNDESLAND_TED:
            n = heredar_bundesland_ted(con)
            escribir_preferencia(con, "version_bundesland_ted", VERSION_BUNDESLAND_TED)
            con.commit()
            if n:
                aplicadas.append(f"Bundesland für TED-Bekanntmachungen übernommen ({n})")

        if leer_preferencia(con, "version_snapshot") != VERSION_SNAPSHOT:
            n = recortar_snapshots(con)
            escribir_preferencia(con, "version_snapshot", VERSION_SNAPSHOT)
            con.commit()
            if n:
                aplicadas.append(f"alte Versionen verkleinert ({n})")

    return aplicadas


# --- Escritura -------------------------------------------------------------


CAMPOS = (
    "fuente", "id_externo", "expediente", "organo", "nif_organo", "objeto",
    "descripcion", "cpv", "importe_sin_iva", "valor_estimado", "importe_referencia",
    "procedimiento", "tipo_contrato", "estado", "estado_origen", "fecha_publicacion",
    "fecha_limite_presentacion", "fecha_actualizacion", "nuts", "lugar", "bundesland", "land",
    "url_detalle", "urls_pliegos", "lote_num", "lote_desc", "adjudicatario",
    "importe_adjudicacion", "fecha_adjudicacion", "duracion_meses",
    "fecha_inicio_ejecucion", "fecha_fin_prevista", "id_procedimiento", "clave_grupo",
    "raw", "huella", "texto_busqueda", "texto_norm", "texto_reglas_norm", "sda",
) + CAMPOS_FIN + CAMPOS_ENRIQUECIDOS

# Lo que hace que un cambio merezca una entrada en el historial. Antes se guardaba
# versión con cualquier cambio de huella, y eso incluye retoques de metadatos: al
# añadir campos nuevos al modelo, la primera ingesta habría metido 9.000 versiones
# falsas con `estado_anterior == estado`. El historial cuenta la vida comercial del
# expediente (se publicó, se adjudicó, cambió de importe), no cada corrección de un
# CPV o una URL.
CAMPOS_HISTORIAL = ("estado", "adjudicatario", "importe_referencia", "importe_adjudicacion")


def _instante(valor: str | None) -> datetime | None:
    """`fecha_actualizacion` como instante comparable. None si no hay o no se lee.

    No vale comparar el texto: PLACSP publica `<updated>` con su zona horaria, «+02:00»
    en verano y «+01:00» en invierno, y como cadenas las 09:30+01:00 van delante de las
    10:00+02:00 aunque sean media hora después. Lo que llega sin zona —Cataluña— se toma
    como UTC: dentro de una misma ficha la fuente es siempre la misma, así que las dos
    fechas que se comparan se leen igual.
    """
    if not valor:
        return None
    try:
        instante = datetime.fromisoformat(valor)
    except ValueError:
        return None
    return instante if instante.tzinfo else instante.replace(tzinfo=timezone.utc)


def _es_anterior(llega: str | None, guardada: str | None) -> bool:
    """Si la ficha que llega es una versión ANTERIOR a la que ya está en la base.

    Solo cuando las dos traen fecha y la que llega es estrictamente más antigua. Sin
    fecha en cualquiera de las dos —TED no publica ninguna, y en Cataluña solo la llevan
    las adjudicadas— no hay manera de saber cuál es más nueva, y se escribe como siempre:
    es lo que se hacía y lo que espera cada fuente que no la tiene. Con la misma fecha
    también se escribe, porque entonces lo que cambia es cómo la LEE el radar —un campo
    nuevo en el modelo— y releer los ficheros descargados para rellenarlo es justo lo que
    se busca.
    """
    a, b = _instante(llega), _instante(guardada)
    return a is not None and b is not None and a < b


def guardar(con: sqlite3.Connection, lic) -> str:
    """Inserta o actualiza una licitación. Devuelve 'nueva', 'actualizada', 'igual' o
    'anterior'.

    Solo escribe una versión nueva en el historial cuando la huella cambia, que es
    lo que evita el ruido de las republicaciones de la fuente.

    'anterior' es una ficha MÁS VIEJA que la guardada (ver `_es_anterior`), y no se
    escribe. Pasaba con `ingest --backfill` sobre una base con datos: el ZIP anual del
    año en curso llega hasta el mes pasado, y guardarlo entero devolvía a su versión de
    entonces lo que el feed diario ya había actualizado, con lo que una adjudicación
    podía volver a «publicada». Medido en la base real: 285 de las 188.000 fichas de
    `oeffentlichevergabe` tenían una `fecha_actualizacion` más antigua que la que ya se
    había visto. También cubre el feed diario, que se recorre de la página más nueva a
    la más vieja: si una ficha se republica dos veces en el tramo que se lee, la
    versión vieja llega después de la buena.
    """
    from .model import plegar_ss

    fila = lic.a_fila()
    momento = ahora()

    prev = con.execute(
        f"""SELECT id, huella, fecha_actualizacion, fecha_formalizacion,
                   fecha_anuncio_adjudicacion, {", ".join(CAMPOS_HISTORIAL)}
              FROM licitaciones WHERE fuente = ? AND id_externo = ?""",
        (fila["fuente"], fila["id_externo"]),
    ).fetchone()

    if prev is None:
        columnas = ", ".join(CAMPOS) + ", visto_primera_vez, visto_ultima_vez"
        marcas = ", ".join("?" * (len(CAMPOS) + 2))
        valores = [fila[c] for c in CAMPOS] + [momento, momento]
        cur = con.execute(f"INSERT INTO licitaciones ({columnas}) VALUES ({marcas})", valores)
        lic_id = cur.lastrowid
        con.execute(
            "INSERT INTO licitaciones_fts (rowid, texto_busqueda) VALUES (?, ?)",
            (lic_id, plegar_ss(fila["texto_busqueda"])),
        )
        _guardar_version(con, lic_id, fila, None, momento)
        _heredar_revision(con, lic_id, fila["clave_grupo"])
        return "nueva"

    lic_id = prev["id"]
    # Antes que la rama «igual», y no solo cuando cambia la huella: esa rama reescribe
    # `CAMPOS_FIN`, que están fuera de la huella, y una versión vieja con la misma huella
    # puede no traer todavía la fecha de formalización que la nueva sí trae.
    if _es_anterior(fila["fecha_actualizacion"], prev["fecha_actualizacion"]):
        _completar_desde_anterior(con, lic_id, prev, fila, momento)
        return "anterior"

    if prev["huella"] == fila["huella"]:
        # Todo con COALESCE: un «no lo sé» de esta ficha no borra lo que ya se sabía.
        # `sda`, la marca que le ha extendido otro anuncio del expediente. El fin
        # estimado, el que `estimar_fin_por_expediente` calculó con la duración de otro
        # anuncio: antes se borraba cada vez que volvía a llegar el mismo anuncio, y por
        # eso había que recalcularlo sobre toda la tabla en cada búsqueda. Los tres campos
        # del fin van juntos para que no se mezclen la fecha de una estimación y el origen
        # de otra.
        e = fila["fecha_fin_estimada"]
        extra_sets = ", ".join(f"{c} = COALESCE(?, {c})" for c in CAMPOS_ENRIQUECIDOS)
        extra_vals = [fila[c] for c in CAMPOS_ENRIQUECIDOS]
        con.execute(
            f"""UPDATE licitaciones SET
                   fecha_formalizacion = COALESCE(?, fecha_formalizacion),
                   fecha_anuncio_adjudicacion = COALESCE(?, fecha_anuncio_adjudicacion),
                   fecha_fin_estimada = COALESCE(?, fecha_fin_estimada),
                   fin_origen = CASE WHEN ? IS NULL THEN fin_origen ELSE ? END,
                   fin_base = CASE WHEN ? IS NULL THEN fin_base ELSE ? END,
                   sda = COALESCE(?, sda),
                   {extra_sets},
                   visto_ultima_vez = ?
             WHERE id = ?""",
            [fila["fecha_formalizacion"], fila["fecha_anuncio_adjudicacion"], e,
             e, fila["fin_origen"], e, fila["fin_base"], fila["sda"],
             *extra_vals, momento, lic_id])
        return "igual"

    asignaciones = ", ".join(f"{c} = ?" for c in CAMPOS)
    valores = [fila[c] for c in CAMPOS] + [momento, lic_id]
    con.execute(
        f"UPDATE licitaciones SET {asignaciones}, visto_ultima_vez = ? WHERE id = ?", valores
    )
    con.execute("DELETE FROM licitaciones_fts WHERE rowid = ?", (lic_id,))
    con.execute(
        "INSERT INTO licitaciones_fts (rowid, texto_busqueda) VALUES (?, ?)",
        (lic_id, plegar_ss(fila["texto_busqueda"])),
    )
    # Solo se anota versión si ha cambiado algo con significado comercial.
    if any(prev[c] != fila[c] for c in CAMPOS_HISTORIAL):
        _guardar_version(con, lic_id, fila, prev["estado"], momento)
    return "actualizada"


def completar_enriquecidos(con: sqlite3.Connection, llega: dict) -> bool:
    """Rellena en una ficha YA guardada lo que un radar anterior a la 2.9.0 no leía.

    `llega` es la misma ficha releída de un ZIP: `fuente`, `id_externo`,
    `fecha_actualizacion`, `adjudicatario`, los `CAMPOS_ENRIQUECIDOS` y, si trae el
    resultado de cada lote, `raw`. Devuelve si ha escrito algo. No crea fichas, no toca la
    huella y no versiona: ninguno de estos campos cambia lo que se avisa ni los perfiles.

    - Nunca cambia un dato que ya estaba, ni siquiera con la MISMA versión. Medido: de
      22.944 fichas con datos, 554 los traían distintos en el ZIP, y entre ellos NIF de
      personas que la fuente ya había enmascarado («***9760**») y volvían a salir enteros.
    - Si es la misma versión que la guardada, rellena cada campo que falte. Y su `raw` sustituye al guardado si este no tenía
      el importe de cada lote, que es lo que deja fuera de las bajas a los contratos con
      varios lotes (ver `consultas._comun._par_de_baja`).
    - Si es otra, solo rellena los grupos que estén vacíos enteros. Y el del resultado, solo
      si el ganador es el mismo: el NIF y el número de ofertas de una adjudicación que
      luego se anuló no son los de la buena.
    """
    prev = con.execute(
        f"""SELECT id, fecha_actualizacion, adjudicatario, {", ".join(CAMPOS_ENRIQUECIDOS)}
              FROM licitaciones WHERE fuente = ? AND id_externo = ?""",
        (llega["fuente"], llega["id_externo"]),
    ).fetchone()
    if prev is None:
        return False

    a, b = _instante(llega.get("fecha_actualizacion")), _instante(prev["fecha_actualizacion"])
    misma = a is not None and a == b
    cambios: dict = {}
    for grupo in GRUPOS_ENRIQUECIDOS:
        if not misma:
            if any(prev[c] is not None for c in grupo):
                continue
            if grupo is GRUPO_RESULTADO and llega.get("adjudicatario") != prev["adjudicatario"]:
                continue
        cambios.update((c, llega[c]) for c in grupo
                       if prev[c] is None and llega.get(c) is not None)
    if misma and llega.get("raw"):
        guardado = con.execute("SELECT raw FROM licitaciones WHERE id = ?",
                               (prev["id"],)).fetchone()[0]
        if '"adjudicaciones"' not in (guardado or ""):
            cambios["raw"] = llega["raw"]
    if not cambios:
        return False
    con.execute(f"UPDATE licitaciones SET {', '.join(c + ' = ?' for c in cambios)} WHERE id = ?",
                [*cambios.values(), prev["id"]])
    return True


def _completar_desde_anterior(con, lic_id: int, prev, fila: dict, momento: str) -> None:
    """Lo único que se aprovecha de una versión anterior a la guardada.

    `visto_ultima_vez`, porque la ficha se ha visto. Y las dos fechas de las que sale el
    fin estimado, pero SOLO si la guardada no las tiene: así una relectura del ZIP sigue
    sirviendo para rellenar lo que una versión vieja del radar no leía (como
    `completar_fechas_para_estimar`), sin que la versión vieja borre ni cambie nada. No
    se copian `CAMPOS_FIN` tal cual, como hace la rama «igual»: el fin estimado de una
    versión todavía sin adjudicar es «ninguno», y pisaría el de la buena.

    Y los campos de la 2.9.0 que falten, con las reglas de `completar_enriquecidos`. Sin
    esto, `ingest --backfill` no los rellenaba justo en lo que más se ha movido: las fichas
    que el feed diario actualizó después del ZIP.
    """
    completar_enriquecidos(con, fila)
    nuevas = {
        c: prev[c] or fila[c]
        for c in ("fecha_formalizacion", "fecha_anuncio_adjudicacion")
    }
    if all(nuevas[c] == prev[c] for c in nuevas):
        con.execute("UPDATE licitaciones SET visto_ultima_vez = ? WHERE id = ?",
                    (momento, lic_id))
        return

    from .model import fin_estimado

    g = con.execute(
        "SELECT fecha_fin_prevista, duracion_meses, fecha_publicacion, adjudicatario"
        " FROM licitaciones WHERE id = ?", (lic_id,)).fetchone()
    fin, origen, base = fin_estimado(
        g["fecha_fin_prevista"], g["duracion_meses"], nuevas["fecha_formalizacion"],
        nuevas["fecha_anuncio_adjudicacion"], g["fecha_publicacion"], g["adjudicatario"])
    con.execute(
        "UPDATE licitaciones SET fecha_formalizacion = ?, fecha_anuncio_adjudicacion = ?,"
        " fecha_fin_estimada = ?, fin_origen = ?, fin_base = ?, visto_ultima_vez = ?"
        " WHERE id = ?",
        (nuevas["fecha_formalizacion"], nuevas["fecha_anuncio_adjudicacion"], fin, origen,
         base, momento, lic_id))


# Campos que se conservan en el snapshot de cada versión. Antes se guardaba una
# copia JSON de TODOS los campos, y con 270.000 versiones eran 534 MB —el 46% de la
# base— de datos que la aplicación no lee en ningún sitio: `historial()` solo usa
# estado, adjudicatario, importe y fecha. Se queda lo que puede cambiar y tiene
# significado, que ocupa una décima parte y sigue permitiendo auditar qué pasó.
CAMPOS_SNAPSHOT = (
    "estado", "estado_origen", "fecha_limite_presentacion", "importe_referencia",
    "adjudicatario", "importe_adjudicacion", "fecha_adjudicacion", "fecha_fin_prevista",
)


def _fecha_del_cambio(fila: dict, estado_anterior: str | None) -> str | None:
    """La fecha que la fuente da a este cambio. None si no publica ninguna.

    La primera versión se fecha con `fecha_publicacion`, no con el `<updated>` de la
    republicación: es la fecha que la ficha ya muestra en el campo «Publicada», y
    discrepar de ella por un día se lee como otro error. Las siguientes usan
    `fecha_actualizacion`, que en PLACSP es el `<updated>` del `<entry>` —el momento
    exacto en que se publicó ese cambio— y en Cataluña la fecha de publicación de la
    adjudicación. TED no trae ninguna de las dos, pero allí cada anuncio es una ficha
    propia, así que su `fecha_publicacion` ya es la fecha del cambio.
    """
    if estado_anterior is None:
        return fila["fecha_publicacion"] or fila["fecha_actualizacion"]
    return fila["fecha_actualizacion"] or fila["fecha_publicacion"]


def _guardar_version(con, lic_id: int, fila: dict, estado_anterior: str | None, momento: str) -> None:
    con.execute(
        """INSERT OR IGNORE INTO licitaciones_versiones
           (licitacion_id, huella, estado, estado_anterior, importe_referencia,
            adjudicatario, detectado_en, fecha_cambio, snapshot)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            lic_id,
            fila["huella"],
            fila["estado"],
            estado_anterior,
            fila["importe_referencia"],
            fila["adjudicatario"],
            momento,
            _fecha_del_cambio(fila, estado_anterior),
            json.dumps({k: fila[k] for k in CAMPOS_SNAPSHOT}, ensure_ascii=False),
        ),
    )


# --- Cursores y log --------------------------------------------------------


def leer_cursor(con, fuente: str) -> sqlite3.Row | None:
    return con.execute("SELECT * FROM fuentes_cursor WHERE fuente = ?", (fuente,)).fetchone()


def escribir_cursor(con, fuente: str, cursor: str | None, etag: str | None = None) -> None:
    con.execute(
        """INSERT INTO fuentes_cursor (fuente, cursor, etag, actualizado_en)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(fuente) DO UPDATE SET
             cursor = excluded.cursor,
             etag = excluded.etag,
             actualizado_en = excluded.actualizado_en""",
        (fuente, cursor, etag, ahora()),
    )


def abrir_ingest(con, fuente: str) -> int:
    cur = con.execute(
        "INSERT INTO ingest_log (fuente, iniciado_en) VALUES (?, ?)", (fuente, ahora())
    )
    return cur.lastrowid


def cerrar_ingest(con, log_id: int, *, vistos=0, nuevos=0, actualizados=0, error=None,
                  frescura: str | None = None) -> None:
    con.execute(
        """UPDATE ingest_log SET terminado_en = ?, vistos = ?, nuevos = ?,
                  actualizados = ?, ok = ?, error = ?, frescura = ? WHERE id = ?""",
        (ahora(), vistos, nuevos, actualizados, 0 if error else 1, error, frescura, log_id),
    )


def _max_id(con) -> int:
    return con.execute("SELECT COALESCE(MAX(id), 0) FROM licitaciones").fetchone()[0]


def abrir_busqueda(con, *, primera_carga: bool = False) -> int:
    """Apunta que empieza una búsqueda y desde qué id cuenta lo que traiga."""
    cur = con.execute(
        "INSERT INTO busquedas (iniciada, id_desde, primera_carga) VALUES (?, ?, ?)",
        (ahora(), _max_id(con), 1 if primera_carga else 0),
    )
    con.commit()
    return cur.lastrowid


def cerrar_busqueda(con, busqueda_id: int, motivo: str) -> None:
    """Cierra la fila con el último id que hay ahora: lo de en medio es lo traído.

    Se llama DESPUÉS de evaluar los perfiles, para que cuando alguien pregunte qué trajo
    esta búsqueda las coincidencias ya estén escritas.
    """
    con.execute(
        "UPDATE busquedas SET terminada = ?, id_hasta = ?, motivo = ? WHERE id = ?",
        (ahora(), _max_id(con), motivo, busqueda_id),
    )
    con.commit()


# Las dos marcas de «desde la última vez». Van en `preferencias` como el resto de lo
# que es de quien usa la herramienta.
APERTURA_ACTUAL = "apertura_actual_id"
APERTURA_PREVIA = "apertura_previa_id"
# Cuándo fue esa vez anterior, para poder decir «desde el martes a las 9:30».
APERTURA_PREVIA_EN = "apertura_previa_en"


def rotar_apertura(con) -> int | None:
    """Se entra en la aplicación: lo que había hasta ahora pasa a ser «lo de antes».

    Se guarda el último id que había al entrar la vez anterior (`APERTURA_PREVIA`), y
    «desde la última vez» es todo lo posterior: lo que ha traído la búsqueda al abrir y
    lo que entró mientras la aplicación estaba abierta la vez pasada.

    Solo rota si ha entrado algo desde la última vez. Si no, recargar la página —o abrir
    y cerrar la ventana dos veces seguidas— dejaría «desde la última vez» vacío justo
    cuando no ha cambiado nada que justifique olvidarlo. Devuelve la marca previa.
    """
    actual = _max_id(con)
    guardada = leer_preferencia(con, APERTURA_ACTUAL)
    try:
        guardada_id = int(guardada) if guardada is not None else None
    except ValueError:
        guardada_id = None
    if guardada_id is None or actual > guardada_id:
        if guardada_id is not None:
            cuando = con.execute(
                "SELECT actualizado_en FROM preferencias WHERE clave = ?", (APERTURA_ACTUAL,)
            ).fetchone()
            escribir_preferencia(con, APERTURA_PREVIA, str(guardada_id))
            escribir_preferencia(con, APERTURA_PREVIA_EN, cuando[0] if cuando else None)
        escribir_preferencia(con, APERTURA_ACTUAL, str(actual))
        con.commit()
    previa = leer_preferencia(con, APERTURA_PREVIA)
    try:
        return int(previa) if previa is not None else None
    except ValueError:
        return None


# Las etapas de la carga inicial que faltan por terminar, como lista JSON. La escribe
# `radar.py ingest --primera-carga`: al empezar apunta las que se le piden y quita cada
# una al acabarla sin errores. Así una carga que se corta —se cierra la aplicación, se
# cae la red, se cancela— sigue sabiendo lo que le falta la próxima vez.
ETAPAS_PENDIENTES = "etapas_pendientes"


def etapas_pendientes(con, total: int) -> list[int]:
    """Las etapas de la carga inicial (de 1 a `total`) que quedan por hacer.

    Sin nada apuntado, una base que nunca ha buscado —ni una fila en `ingest_log`— las
    tiene todas pendientes: es la instalación recién descargada. Una base con historia y
    sin nada apuntado es de antes de este registro y ya hizo su carga como fuese; a esa
    no se le pide nada.
    """
    guardada = leer_preferencia(con, ETAPAS_PENDIENTES)
    if guardada is None:
        if con.execute("SELECT 1 FROM ingest_log LIMIT 1").fetchone():
            return []
        return list(range(1, total + 1))
    try:
        return sorted({int(e) for e in json.loads(guardada)} & set(range(1, total + 1)))
    except (TypeError, ValueError):
        return []


def apuntar_etapas_pendientes(con, etapas) -> None:
    escribir_preferencia(con, ETAPAS_PENDIENTES, json.dumps(sorted(set(etapas))))
    con.commit()


def salud_fuentes(con) -> list[dict]:
    filas = con.execute(
        """SELECT l.fuente, l.iniciado_en, l.terminado_en, l.vistos, l.nuevos,
                  l.actualizados, l.ok, l.error
             FROM ingest_log l
             JOIN (SELECT fuente, MAX(id) AS ult FROM ingest_log GROUP BY fuente) u
               ON u.ult = l.id
            ORDER BY l.fuente"""
    ).fetchall()
    return [dict(f) for f in filas]


# --- Triaje ----------------------------------------------------------------


MOTIVOS_DESCARTE = (
    "fuera de nicho",
    "importe bajo",
    "incumbente atado",
    "fuera de plazo",
    "ya presentada por otro",
    "otro",
)

# Lo que decide una persona sobre un expediente. Se copia tal cual entre los
# anuncios del grupo, así que va en un solo sitio.
CAMPOS_REVISION = ("estado", "asignado_a", "notas", "motivo_descarte")


def estimar_fin_por_expediente(con) -> int:
    """Estima el fin de las adjudicaciones sin duración con la de su propio expediente.

    TED publica la duración en el anuncio de licitación y casi nunca en el de
    adjudicación, que es el que trae al ganador. Cada anuncio por separado no tiene con
    qué estimar cuándo acaba el contrato, pero juntos sí: la fecha de la adjudicación de
    uno y la duración del otro. En la base real eran la mayor parte de los expedientes
    adjudicados que Vencimientos dejaba en «Sin fecha de fin»; con los datos
    autonómicos, en cambio, no faltaba ninguna en las comunidades que los publican.

    Se escribe en `fecha_fin_estimada` de la adjudicación, con el origen «estimada» y la
    duración en la base («adjudicacion:2025-03-01:24»), porque la fila no tiene
    `duracion_meses` propio y la tarjeta tiene que poder explicarlo. Se repite después de
    cada búsqueda que trae algo nuevo o cambiado (ver `pipeline`), como `propagar_sda`.
    Hasta la 2.8.0 la rama «igual» de `guardar` lo borraba al volver a llegar el mismo
    anuncio, y había que recalcularlo siempre, aunque no hubiera entrado nada.
    """
    from .model import ORIGEN_FIN_ESTIMADA, _sumar_meses

    # Primero los candidatos y después la duración de su grupo, por el índice de
    # `clave_grupo`: con un GROUP BY de toda la tabla en una subconsulta eran 20 s.
    filas = con.execute(
        """SELECT l.id, l.clave_grupo, l.fecha_adjudicacion, l.fecha_formalizacion,
                  l.fecha_anuncio_adjudicacion, l.fecha_publicacion
             FROM licitaciones l
            WHERE l.adjudicatario IS NOT NULL AND l.duracion_meses IS NULL
              AND l.fecha_fin_prevista IS NULL AND l.fecha_fin_estimada IS NULL
              AND l.clave_grupo IS NOT NULL""").fetchall()
    duraciones: dict = {}
    cambios = []
    for f in filas:
        g = f["clave_grupo"]
        if g not in duraciones:
            duraciones[g] = con.execute(
                "SELECT MAX(duracion_meses) FROM licitaciones"
                " WHERE clave_grupo = ? AND duracion_meses > 0", (g,)).fetchone()[0]
        if not duraciones[g]:
            continue
        f = {**dict(f), "meses": duraciones[g]}
        # La fecha de adjudicación primero: con ella y la duración la fuente habría dado
        # el fin «publicado». Después la formalización, y al final la publicación del
        # propio anuncio, que es el de la adjudicación.
        for nombre, base in (("adjudicacion", f["fecha_adjudicacion"]),
                             ("formalizacion", f["fecha_formalizacion"]),
                             ("anuncio_adjudicacion",
                              f["fecha_anuncio_adjudicacion"] or f["fecha_publicacion"])):
            fin = _sumar_meses(base, f["meses"])
            if fin:
                meses = f["meses"]
                meses = int(meses) if float(meses).is_integer() else round(meses, 1)
                cambios.append((fin, ORIGEN_FIN_ESTIMADA, f"{nombre}:{base[:10]}:{meses}",
                                f["id"]))
                break
    con.executemany("UPDATE licitaciones SET fecha_fin_estimada = ?, fin_origen = ?,"
                    " fin_base = ? WHERE id = ?", cambios)
    return len(cambios)


def marcar_sda(con, *, completa: bool = True) -> int:
    """Marca los SDA de lo ya guardado por su título y extiende la marca al expediente.

    Los candidatos salen del índice de texto completo (instantáneo), no de recorrer la
    tabla: un GLOB sobre 750.000 títulos tarda 20 s al abrir la app. El índice no
    distingue mayúsculas, así que «sda» trae también palabras sueltas en minúsculas; el
    filtro de verdad es `model.parece_sda` sobre el título original.

    `completa=False` extiende la marca solo desde lo que se acaba de marcar. Es lo que toca
    cuando cambia la regla del título: lo que ya estaba marcado ya se extendió, y buscarlo
    otra vez es recorrer la tabla entera (16 s con el disco frío, en la primera apertura
    después de actualizar).
    """
    from .model import parece_sda

    filas = con.execute(
        """SELECT l.id, l.objeto, l.procedimiento, l.sda, l.fecha_publicacion,
                  l.fecha_limite_presentacion FROM licitaciones_fts f
             JOIN licitaciones l ON l.id = f.rowid
            WHERE licitaciones_fts MATCH
                  'dbs OR dps OR (dynamisch* AND beschaffung*)'""").fetchall()
    marcar = [(f["id"],) for f in filas
              if f["sda"] is None and parece_sda(f["objeto"], f["procedimiento"],
                                                 f["fecha_publicacion"],
                                                 f["fecha_limite_presentacion"])]
    con.executemany("UPDATE licitaciones SET sda = 1 WHERE id = ?", marcar)
    if completa:
        return len(marcar) + propagar_sda(con)
    ids = [i for (i,) in marcar]
    extendidas = 0
    for tanda in _por_tandas(ids):
        extendidas += con.execute(
            f"""UPDATE licitaciones SET sda = 1
                 WHERE sda IS NULL AND clave_grupo IN (
                       SELECT clave_grupo FROM licitaciones
                        WHERE id IN ({", ".join("?" * len(tanda))})
                          AND clave_grupo IS NOT NULL)""", tanda).rowcount
    return len(marcar) + extendidas


def propagar_sda(con) -> int:
    """Si un anuncio del expediente es un SDA, lo son todos los que no digan lo contrario.

    El caso de Ter-Llobregat: el anuncio de PLACSP dice «Sistema Dinámico de Adquisición»
    y los lotes de Cataluña y el anuncio de TED del mismo expediente solo dicen
    «Homologación de proveedores». Un «no» de la fuente (`sda = 0`) se respeta.
    """
    return con.execute(
        """UPDATE licitaciones SET sda = 1
            WHERE sda IS NULL AND clave_grupo IN (
                  SELECT clave_grupo FROM licitaciones
                   WHERE sda = 1 AND clave_grupo IS NOT NULL)""").rowcount


def heredar_bundesland_ted(con: sqlite3.Connection) -> int:
    """Asigna Bundesland a los anuncios de TED sin región, con lo que sabe la otra fuente.

    TED no expone un campo NUTS utilizable en su API v3, así que sus anuncios entran con
    `bundesland = NULL`. Se resuelven en dos pasos conservadores (sin inventar nada en casos
    ambiguos):

    1. **Por expediente (`clave_grupo`):** si el anuncio de TED comparte grupo con otro de
       otra fuente que sí tiene `bundesland`, hereda ese Land (y su `nuts`).
    2. **Por órgano conocido:** para los que siguen sin Land, se busca su nombre de
       órgano normalizado (`_organo_comparable`) entre los órganos ya vistos con `bundesland` en
       otras fuentes. Solo se hereda cuando ese órgano aparece con un único Land
       (evitando los órganos federales con varias sedes).
    """
    # Paso 1: por expediente compartido.
    pendientes_grupo = con.execute(
        """SELECT t.id, t.clave_grupo
             FROM licitaciones t
            WHERE t.fuente = 'ted' AND t.bundesland IS NULL AND t.clave_grupo IS NOT NULL"""
    ).fetchall()
    cambios_grupo: list[tuple[str, str | None, int]] = []
    cache_grupo: dict[str, tuple[str | None, str | None]] = {}
    for f in pendientes_grupo:
        g = f["clave_grupo"]
        if g not in cache_grupo:
            h = con.execute(
                """SELECT bundesland, nuts FROM licitaciones
                    WHERE clave_grupo = ? AND bundesland IS NOT NULL
                    ORDER BY CASE WHEN fuente LIKE 'oeffentlichevergabe%' THEN 0 ELSE 1 END, id DESC
                    LIMIT 1""",
                (g,),
            ).fetchone()
            cache_grupo[g] = (h["bundesland"], h["nuts"]) if h else (None, None)
        bundesland, nuts = cache_grupo[g]
        if bundesland:
            cambios_grupo.append((bundesland, nuts, f["id"]))
    if cambios_grupo:
        con.executemany(
            "UPDATE licitaciones SET bundesland = ?, nuts = COALESCE(nuts, ?) WHERE id = ?",
            cambios_grupo,
        )

    # Paso 2: por órgano conocido en otras fuentes con comunidad inequívoca.
    pendientes_organo = con.execute(
        """SELECT id, organo FROM licitaciones
            WHERE fuente = 'ted' AND bundesland IS NULL AND organo IS NOT NULL"""
    ).fetchall()
    if not pendientes_organo:
        return len(cambios_grupo)

    necesarios = {_organo_comparable(f["organo"]) for f in pendientes_organo}
    necesarios.discard("")
    if not necesarios:
        return len(cambios_grupo)

    por_organo: dict[str, set[str]] = {}
    for row in con.execute(
        """SELECT DISTINCT organo, bundesland FROM licitaciones
            WHERE fuente != 'ted' AND bundesland IS NOT NULL AND organo IS NOT NULL"""
    ):
        clave = _organo_comparable(row["organo"])
        if clave in necesarios:
            por_organo.setdefault(clave, set()).add(row["bundesland"])

    cambios_organo: list[tuple[str, int]] = []
    for f in pendientes_organo:
        comunidades = por_organo.get(_organo_comparable(f["organo"]))
        if comunidades and len(comunidades) == 1:
            cambios_organo.append((next(iter(comunidades)), f["id"]))

    if cambios_organo:
        con.executemany("UPDATE licitaciones SET bundesland = ? WHERE id = ?", cambios_organo)
    return len(cambios_grupo) + len(cambios_organo)


def ids_del_grupo(con, lic_id: int) -> list[int]:
    """Los anuncios que la bandeja colapsa en la misma tarjeta que `lic_id`.

    El triaje es del EXPEDIENTE, no del anuncio, y esta función es lo que lo hace
    posible. La bandeja agrupa por `clave_grupo` y muestra solo el anuncio más
    reciente de cada expediente; guardando el triaje únicamente en la fila que se
    tenía delante, el filtro «lo descartado no estorba» quitaba ese anuncio y la
    tarjeta volvía a aparecer con el siguiente del grupo, otra vez «sin revisar».
    Sobre una base real, el 21% de los expedientes con coincidencia (423 de 2.057)
    tienen más de un anuncio, así que no era un caso de laboratorio.

    Las filas sin `clave_grupo` —las que vienen de una versión anterior y aún no se
    han recalculado— se tratan como grupo de una, igual que hace el COALESCE de las
    consultas.
    """
    fila = con.execute(
        "SELECT clave_grupo FROM licitaciones WHERE id = ?", (lic_id,)
    ).fetchone()
    if fila is None or not fila["clave_grupo"]:
        return [lic_id]
    return [
        f["id"]
        for f in con.execute(
            "SELECT id FROM licitaciones WHERE clave_grupo = ? ORDER BY id",
            (fila["clave_grupo"],),
        )
    ]


def _heredar_revision(con, lic_id: int, clave_grupo: str | None) -> bool:
    """Un anuncio nuevo de un expediente ya triado nace con el triaje del expediente.

    Es la otra mitad de `ids_del_grupo`, y sin ella descartar no aguanta la siguiente
    ingesta: la fuente republica el anuncio cuando se corrige o se adjudica, y una
    republicación con `id_externo` distinto es una fila nueva. Llegaría sin triaje y
    devolvería a la bandeja algo que ya se había descartado.

    Solo se hereda lo que ya existe; si nadie ha triado el expediente no se escribe
    nada, para no llenar `revisiones` de filas 'nuevo' que no dicen nada.
    """
    if not clave_grupo:
        return False
    columnas = ", ".join(f"r.{c} AS {c}" for c in CAMPOS_REVISION)
    fila = con.execute(
        f"""SELECT {columnas}
              FROM revisiones r
              JOIN licitaciones l ON l.id = r.licitacion_id
             WHERE l.clave_grupo = ? AND l.id != ?
             ORDER BY r.actualizado_en DESC, r.licitacion_id DESC
             LIMIT 1""",
        (clave_grupo, lic_id),
    ).fetchone()
    if fila is None:
        return False
    con.execute(
        """INSERT OR IGNORE INTO revisiones
             (licitacion_id, estado, asignado_a, notas, motivo_descarte, actualizado_en)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (lic_id, *(fila[c] for c in CAMPOS_REVISION), ahora()),
    )
    return True


def propagar_revisiones_en_grupos(con) -> int:
    """Extiende el triaje a los anuncios del expediente que todavía no lo tienen.

    Hace falta cuando `clave_grupo` cambia DESPUÉS de haber triado: el anuncio de TED
    que hoy se une al expediente de PLACSP que se descartó la semana pasada entró en
    su día con grupo propio y triaje propio (ninguno), así que sin este paso la
    fusión devolvería la tarjeta a la bandeja. Por eso se llama detrás de
    `fusionar_grupos_ted` y de `recomputar_claves_grupo`.

    Nunca sobrescribe una decisión ya tomada: si dos anuncios que se acaban de unir
    estaban uno siguiéndose y otro descartado, se dejan como están en vez de elegir por la
    persona. «Vista» no es una decisión (ver ESTADOS_REVISION), así que ese sí cede: el
    «Lote C» del Banco de España estaba descartado en PLACSP y «visto» en TED, y al
    unirlos seguía en la Bandeja por el de TED. Las notas de cada uno se conservan.
    """
    columnas = ", ".join(f"r.{c} AS {c}" for c in CAMPOS_REVISION)
    cedidos = _ceder_ante_la_decision(con)
    faltantes = con.execute(
        f"""SELECT l.id AS id, {", ".join(f"c.{c}" for c in CAMPOS_REVISION)}
              FROM licitaciones l
              JOIN (
                   SELECT l2.clave_grupo AS clave, {columnas},
                          ROW_NUMBER() OVER (
                              PARTITION BY l2.clave_grupo
                              ORDER BY r.estado IN ('nuevo', 'vista'),
                                       r.actualizado_en DESC, r.licitacion_id DESC
                          ) AS rn
                     FROM revisiones r
                     JOIN licitaciones l2 ON l2.id = r.licitacion_id
                    WHERE l2.clave_grupo IS NOT NULL
                   ) c ON c.clave = l.clave_grupo AND c.rn = 1
             WHERE l.clave_grupo IS NOT NULL
               AND l.id NOT IN (SELECT licitacion_id FROM revisiones)"""
    ).fetchall()
    if not faltantes:
        return cedidos
    momento = ahora()
    antes = con.total_changes
    con.executemany(
        """INSERT OR IGNORE INTO revisiones
             (licitacion_id, estado, asignado_a, notas, motivo_descarte, actualizado_en)
           VALUES (?, ?, ?, ?, ?, ?)""",
        [(f["id"], *(f[c] for c in CAMPOS_REVISION), momento) for f in faltantes],
    )
    con.commit()
    return con.total_changes - antes + cedidos


def _ceder_ante_la_decision(con) -> int:
    """En los expedientes con anuncios decididos y otros en «nuevo» o «vista», estos toman
    la decisión de aquellos. Con decisiones contrarias no se toca nada."""
    por_grupo: dict[str, list] = {}
    for f in con.execute(
            """SELECT r.*, l.clave_grupo AS clave FROM revisiones r
                 JOIN licitaciones l ON l.id = r.licitacion_id
                WHERE l.clave_grupo IS NOT NULL
                ORDER BY r.actualizado_en DESC, r.licitacion_id DESC"""):
        por_grupo.setdefault(f["clave"], []).append(f)
    cambios = []
    for filas in por_grupo.values():
        decididas = [f for f in filas if f["estado"] not in ("nuevo", "vista")]
        if len({f["estado"] for f in decididas}) != 1:
            continue
        d = decididas[0]
        cambios += [(d["estado"], d["motivo_descarte"], d["asignado_a"], d["notas"], ahora(),
                     f["licitacion_id"]) for f in filas if f["estado"] in ("nuevo", "vista")]
    if cambios:
        con.executemany(
            """UPDATE revisiones SET estado = ?, motivo_descarte = ?,
                      asignado_a = COALESCE(asignado_a, ?), notas = COALESCE(notas, ?),
                      actualizado_en = ?
                WHERE licitacion_id = ?""", cambios)
        con.commit()
    return len(cambios)


def _por_tandas(ids, tamano: int = 500):
    """SQLite admite un número limitado de `?` por consulta; se va de 500 en 500."""
    ids = list(ids)
    for i in range(0, len(ids), tamano):
        yield ids[i:i + tamano]


def marcar_vistas(con, ids) -> list[int]:
    """Pasa a «vista» los anuncios de `ids` que sigan sin revisar. Devuelve los cambiados.

    Solo toca lo que está en «nuevo» (o sin fila en `revisiones`, que es lo mismo): lo
    que sigues, lo presentado o lo descartado no se mueve aunque venga en la lista. Las
    notas y el asignado se conservan. Lo que devuelve es lo que hay que pasar a
    `desmarcar_vistas` para deshacerlo.
    """
    cambiados: list[int] = []
    for tanda in _por_tandas(ids):
        marcas = ", ".join("?" * len(tanda))
        cambiados += [
            f["id"] for f in con.execute(
                f"""SELECT l.id FROM licitaciones l
                      LEFT JOIN revisiones r ON r.licitacion_id = l.id
                     WHERE l.id IN ({marcas}) AND COALESCE(r.estado, 'nuevo') = 'nuevo'""",
                tanda,
            )
        ]
    momento = ahora()
    con.executemany(
        """INSERT INTO revisiones (licitacion_id, estado, actualizado_en)
           VALUES (?, 'vista', ?)
           ON CONFLICT(licitacion_id) DO UPDATE SET
             estado = 'vista', actualizado_en = excluded.actualizado_en
           WHERE revisiones.estado = 'nuevo'""",
        [(i, momento) for i in cambiados],
    )
    con.commit()
    return sorted(cambiados)


def desmarcar_vistas(con, ids) -> int:
    """Deshace `marcar_vistas`: vuelve a «nuevo» lo que siga en «vista». Devuelve cuántos.

    Lo que se haya movido entre tanto —lo que pasaste a seguir después de limpiar— se
    queda como lo dejaste: deshacer la limpieza no puede deshacer otra decisión.
    """
    antes = con.total_changes
    momento = ahora()
    for tanda in _por_tandas(ids):
        marcas = ", ".join("?" * len(tanda))
        con.execute(
            f"""UPDATE revisiones SET estado = 'nuevo', actualizado_en = ?
                 WHERE estado = 'vista' AND licitacion_id IN ({marcas})""",
            [momento, *tanda],
        )
    con.commit()
    return con.total_changes - antes


# --- Compactar ---------------------------------------------------------------

CLAVE_ULTIMA_COMPACTACION = "ultima_compactacion"

# Lo que necesita VACUUM de disco libre, en veces el tamaño de la base: escribe una copia
# entera en un temporal y, con WAL, vuelve a pasarla por el `-wal` antes de dejarla en su
# sitio. Con menos, se queda sin sitio a mitad y no compacta nada.
VECES_LIBRE_PARA_COMPACTAR = 2.0


# El tamaño de página con el que se compacta. Una ficha ocupa de media más de un KB y la
# página por defecto es de 4: lo que sobra en cada una no se puede aprovechar, y VACUUM
# solo no lo recupera. Medido sobre la base real (diciembre de 2026): VACUUM con 4 KB, de
# 4,18 a 4,01 GB; con 16 KB, a 3,55 GB, sin ninguna consulta más lenta (la Analítica de
# toda la IT en frío, de 23,7 a 18,9 s).
PAGINA_COMPACTADA = 16384


class SinEspacioParaCompactar(Exception):
    pass


def tamano_en_disco(con) -> int:
    return (con.execute("PRAGMA page_count").fetchone()[0]
            * con.execute("PRAGMA page_size").fetchone()[0])


def compactar(con: sqlite3.Connection, ruta: Path | str | None = None) -> dict:
    """Reescribe la base para devolver al disco lo que ocupa sin usar.

    SQLite no encoge el fichero cuando una fila se reescribe más corta o se borra: deja el
    hueco para reutilizarlo. Con las republicaciones de la fuente —cada actualización
    reescribe la fila entera— la tabla `licitaciones` acumula páginas medio vacías. VACUUM
    la copia entera, prieta, y de paso con páginas de `PAGINA_COMPACTADA`.

    Cambiar el tamaño de página exige salir un momento de WAL, y eso solo se puede sin
    nadie más con la base abierta. Si la aplicación está abierta no se puede: se compacta
    igual con el tamaño que había y se dice (`"pagina"` en el resultado).

    Es una operación de minutos y tiene tomada la escritura todo ese rato, así que no va
    en ninguna migración ni en el arranque: la lanza quien quiere, con `radar.py compactar`.
    """
    ruta = Path(ruta) if ruta else BD_POR_DEFECTO
    antes = tamano_en_disco(con)
    libre = shutil.disk_usage(ruta.parent).free
    if libre < VECES_LIBRE_PARA_COMPACTAR * antes:
        raise SinEspacioParaCompactar(
            f"Dafür müssen rund {VECES_LIBRE_PARA_COMPACTAR * antes / 1e9:.1f} GB frei sein, es "
            f"sind {libre / 1e9:.1f} GB.".replace(".", ","))
    con.commit()
    fuera_de_wal = False
    if con.execute("PRAGMA page_size").fetchone()[0] != PAGINA_COMPACTADA:
        try:
            fuera_de_wal = con.execute(
                "PRAGMA journal_mode = DELETE").fetchone()[0].lower() == "delete"
        except sqlite3.OperationalError:
            pass  # alguien más la tiene abierta: se compacta sin cambiar la página
        if fuera_de_wal:
            con.execute(f"PRAGMA page_size = {PAGINA_COMPACTADA}")
    try:
        con.execute("VACUUM")
    finally:
        if fuera_de_wal:
            # Si esto fallara, el siguiente `conectar()` vuelve a poner WAL (ESQUEMA).
            con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA optimize")
    escribir_preferencia(con, CLAVE_ULTIMA_COMPACTACION, ahora())
    con.commit()
    # Lo que VACUUM ha dejado en el `-wal` pasa a la base y el `-wal` vuelve a cero; si no,
    # el fichero pequeño estaría al lado de otro tan grande como la base vieja. Lo último,
    # para que no quede nada detrás.
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    return {"antes": antes, "despues": tamano_en_disco(con),
            "pagina": con.execute("PRAGMA page_size").fetchone()[0]}


def leer_preferencia(con, clave: str) -> str | None:
    fila = con.execute("SELECT valor FROM preferencias WHERE clave = ?", (clave,)).fetchone()
    return fila["valor"] if fila else None


def escribir_preferencia(con, clave: str, valor: str | None) -> None:
    con.execute(
        """INSERT INTO preferencias (clave, valor, actualizado_en) VALUES (?, ?, ?)
           ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor,
                                            actualizado_en = excluded.actualizado_en""",
        (clave, valor, ahora()),
    )


def fijar_revision(con, lic_id: int, *, estado=None, asignado_a=None, notas=None,
                   motivo_descarte=None) -> list[int]:
    """Actualiza el triaje. Un campo a None significa "déjalo como está".

    Se aplica a todos los anuncios del expediente, no solo a la fila que se tenía
    delante: el motivo está en `ids_del_grupo`. Devuelve los ids tocados.

    Ojo con el UPSERT: aquí los parámetros del UPDATE van aparte de los del
    INSERT a propósito. Usar `excluded.estado` sobre un `VALUES (COALESCE(?,
    'nuevo'))` hacía que guardar solo las notas machacara el estado con 'nuevo',
    porque "no toques el estado" y "ponlo en nuevo" llegaban indistinguibles. Es
    decir: escribir una nota en una licitación que seguías la sacaba del
    seguimiento sin avisar.
    """
    if estado is not None and estado not in ESTADOS_REVISION:
        raise ValueError(
            f"Ungültiger Bearbeitungsstand: {estado}. Erlaubt: {', '.join(ESTADOS_REVISION)}"
        )
    if motivo_descarte is not None and motivo_descarte not in MOTIVOS_DESCARTE:
        raise ValueError(
            f"Ungültiger Ablehnungsgrund: {motivo_descarte}. "
            f"Erlaubt: {', '.join(MOTIVOS_DESCARTE)}"
        )
    momento = ahora()
    ids = ids_del_grupo(con, lic_id)
    con.executemany(
        """INSERT INTO revisiones
             (licitacion_id, estado, asignado_a, notas, motivo_descarte, actualizado_en)
           VALUES (?, COALESCE(?, 'nuevo'), ?, ?, ?, ?)
           ON CONFLICT(licitacion_id) DO UPDATE SET
             estado = COALESCE(?, revisiones.estado),
             asignado_a = COALESCE(?, revisiones.asignado_a),
             notas = COALESCE(?, revisiones.notas),
             motivo_descarte = COALESCE(?, revisiones.motivo_descarte),
             actualizado_en = ?""",
        [
            (i, estado, asignado_a, notas, motivo_descarte, momento,
             estado, asignado_a, notas, motivo_descarte, momento)
            for i in ids
        ],
    )
    return ids
