'use strict';

// --- Adjudicatarios --------------------------------------------------------

// --- Ámbito: perfiles o temática del mercado --------------------------------
//
// Analítica y Adjudicatarios se pueden mirar sobre lo que traen tus perfiles —lo de
// siempre— o sobre una temática entera del mercado, case o no con ellos. El valor del
// desplegable lleva el tipo delante («perfil:…», «categoria:…») porque un perfil se
// puede llamar como una temática y son dos preguntas distintas.

// Las temáticas las dice el servidor (`/api/categorias`), no este fichero: viven en
// `radar/categorias.py`, y una lista copiada aquí acabaría desfasada.
let TEMAS = { categorias: [], resto: null, toda_la_it: null, bundesland: [] };
let ultimosPerfiles = [];

function nombreTema(clave) {
  if (TEMAS.resto && clave === TEMAS.resto.clave) return TEMAS.resto.nombre;
  if (TEMAS.toda_la_it && clave === TEMAS.toda_la_it.clave) return TEMAS.toda_la_it.nombre;
  const c = TEMAS.categorias.find((x) => x.clave === clave);
  return c ? c.nombre : clave;
}

async function cargarTemas() {
  try {
    TEMAS = await (await fetch('/api/categorias')).json();
  } catch { /* sin temáticas, los selectores ofrecen solo los perfiles */ }
  llenarAmbitos();
  pintarChipsTemas();
  llenarSelect($('otras-bundesland'), TEMAS.bundesland.map((c) => [c, c]));
}

// Los dos desplegables de ámbito, con dos grupos. Se construyen con `Option` y no con
// cadenas: el nombre de un perfil lo escribe quien usa la herramienta.
function llenarAmbitos() {
  for (const sel of [$('analitica-perfil'), $('adjudicatarios-ambito'), $('organismos-ambito'),
                     $('organismo-ambito'), $('competidor-ambito')]) {
    const firma = JSON.stringify([ultimosPerfiles, TEMAS.categorias]);
    if (sel.dataset.firma === firma) continue;
    sel.dataset.firma = firma;
    const elegido = sel.value;
    sel.textContent = '';
    const perfiles = document.createElement('optgroup');
    perfiles.label = 'Deine Suchprofile';
    perfiles.appendChild(new Option('Alle Suchprofile', ''));
    for (const p of ultimosPerfiles) perfiles.appendChild(new Option(p, 'perfil:' + p));
    sel.appendChild(perfiles);
    if (TEMAS.categorias.length) {
      // «Resto» no se ofrece: son cientos de miles de fichas de obras y limpieza, la primera
      // vez tardaría decenas de segundos y no dice nada del mercado IT.
      const mercado = document.createElement('optgroup');
      mercado.label = 'Markt nach Thema';
      if (TEMAS.toda_la_it) {
        mercado.appendChild(new Option(TEMAS.toda_la_it.nombre,
                                       'categoria:' + TEMAS.toda_la_it.clave));
      }
      for (const c of TEMAS.categorias) {
        mercado.appendChild(new Option(c.nombre, 'categoria:' + c.clave));
      }
      sel.appendChild(mercado);
    }
    sel.value = [...sel.options].some((o) => o.value === elegido) ? elegido : '';
  }
}

// El país va dentro del mismo valor y delante, «land:AT|perfil:X»: el ámbito pasa de la
// Analítica a las fichas, a los desgloses y a sus enlaces, y como dato aparte bastaría con
// olvidarlo en un salto para que la lista no cuadrase con el número pulsado.
const _PAIS_AMBITO = /^land:([A-Z]{2})\|/;
const paisDe = (valor) => (_PAIS_AMBITO.exec(valor || '') || [])[1] || '';
const sinPais = (valor) => (valor || '').replace(_PAIS_AMBITO, '');
const conPais = (land, valor) => (land ? `land:${land}|${sinPais(valor)}` : sinPais(valor));

// «perfil:X» → perfil=X, «categoria:Y» → categoria=Y, «» → nada (todos los perfiles).
function ponerAmbito(params, valor) {
  if (paisDe(valor)) params.set('land', paisDe(valor));
  const resto = sinPais(valor);
  const i = resto.indexOf(':');
  if (i > 0) params.set(resto.slice(0, i), resto.slice(i + 1));
  return params;
}

const esMercado = (valor) => sinPais(valor).startsWith('categoria:');
const perfilDe = (valor) => (sinPais(valor).startsWith('perfil:') ? sinPais(valor).slice(7) : '');

// La historia la carga la aplicación sola al abrirse (`seguirCargaInicial`), así que no hay
// nada que mandar hacer: ni un comando de Terminal, que quien solo tiene la aplicación no
// puede usar, ni un botón.
const HISTORIA_SOLA = 'Fehlt noch ältere Historie, lädt die App sie beim Öffnen von selbst nach.';

// Qué decir cuando no hay casos. Con un país elegido la historia ya está cargada: lo que
// falta son expedientes de ESE país en ese ámbito.
function masDatos(valor) {
  if (!paisDe(valor)) return HISTORIA_SOLA;
  return esMercado(valor)
    ? 'Mehr Daten gibt es mit „Alle Länder“.'
    : 'Mehr Daten gibt es mit „Alle Länder“ oder mit einem Thema statt der Suchprofile.';
}

// Los dos desplegables de cada vista con ámbito: el de perfiles y temáticas, y el del país.
const selectoresAmbito = (vista) =>
  [$(vista === 'analitica' ? 'analitica-perfil' : `${vista}-ambito`), $(`${vista}-land`)];

function mostrarAmbito(vista, valor) {
  const [ambito, land] = selectoresAmbito(vista);
  ambito.value = sinPais(valor);
  land.value = paisDe(valor);
}

function alCambiarAmbito(vista, hacer) {
  const [ambito, land] = selectoresAmbito(vista);
  for (const sel of [ambito, land]) {
    sel.addEventListener('change', () => hacer(conPais(land.value, ambito.value)));
  }
}

let ambitoAdjudicatarios = '';

async function cargarAdjudicatarios() {
  const carga = empezarCarga('lista-adjudicatarios', 'Wird geladen …', { tipo: 'lista' });
  const cont = $('lista-adjudicatarios');
  $('adjudicatarios-contador').textContent = '';
  const q = $('adjudicatarios-q').value.trim();
  const pExp = ponerAmbito(new URLSearchParams(), ambitoAdjudicatarios);
  if (q) pExp.set('q', q);
  $('adjudicatarios-exportar').href = '/api/adjudicatarios.xlsx?' + pExp;
  let d;
  try {
    const p = ponerAmbito(new URLSearchParams({ limite: 30 }), ambitoAdjudicatarios);
    if (q) p.set('q', q);
    const r = await fetch('/api/adjudicatarios?' + p);
    d = await r.json();
  } catch {
    if (carga.terminar()) {
      cont.innerHTML = '<p class="vacio">Die Auftragnehmer konnten nicht geladen werden.</p>';
    }
    return;
  }
  if (!carga.terminar()) return;

  if (d.error) {
    cont.innerHTML = '<p class="vacio"></p>';
    cont.firstChild.textContent = d.error;
    return;
  }
  // Como en Organismos: cuántas hay y, buscando, de cuántas. El ranking enseña las 30
  // primeras, y sin decirlo parecía que no había más.
  const n = (x) => x.toLocaleString(LOC);
  $('adjudicatarios-contador').textContent =
    (d.total === d.distintos ? `${n(d.total)} Unternehmen` : `${n(d.total)} von ${n(d.distintos)} Unternehmen`)
    + (d.items.length < d.total ? ` · die ${n(d.items.length)} mit den meisten Aufträgen` : '');
  if (!d.items.length) {
    if (q && (d.distintos || d.otro_ambito)) {
      pintarOtroAmbito(cont, d.otro_ambito);
      return;
    }
    cont.appendChild(crear('p', 'vacio', paisDe(ambitoAdjudicatarios)
      ? `Keine Zuschläge aus diesem Land in dieser Auswahl. ${masDatos(ambitoAdjudicatarios)}`
      : `Noch keine Zuschläge in der Datenbank. ${masDatos(ambitoAdjudicatarios)}`));
    return;
  }

  for (const e of d.items) cont.appendChild(filaEmpresa(e, ambitoAdjudicatarios));
  if (d.otro_ambito && d.otro_ambito.total) pintarOtroAmbito(cont, d.otro_ambito, true);
}

// Una empresa del ranking. Abre su ficha con el ámbito en que se contó: si no, la ficha
// de una empresa de cloud enseñaría solo lo que casa con los perfiles y no cuadraría con
// su cifra.
function filaEmpresa(e, ambito) {
  const el = document.createElement('article');
  el.className = 'tarjeta fila-empresa';
  el.innerHTML = `
    <div>
      <h3></h3>
      <div class="organo">${e.organos === 1 ? '1 Vergabestelle' : `${fmtEntero(e.organos)} verschiedene Vergabestellen`}</div>
    </div>
    <div class="cifras">
      <span><b>${fmtEntero(e.contratos)}</b> ${e.contratos === 1 ? 'Auftrag' : 'Aufträge'}</span>
      <span><b>${fmtImporte(e.importe)}</b></span>
    </div>`;
  el.querySelector('h3').textContent = e.empresa;
  if (e.conocida_por) el.querySelector('h3').after(crear('div', 'conocida-por', tambienConocida(e)));
  el.prepend(botonEstrella('empresa', e.empresa, e.favorito));
  // Una ARGE con un partner dentro lleva la etiqueta; el botón es para marcar a la empresa.
  if (e.con_partner && !e.partner) {
    el.querySelector('.organo').append(' · ', pildoraPartner(e.con_partner));
  }
  const marca = crear('button', 'marca-partner');
  alternarPartner(marca, e.empresa, e.partner, ['Partner', '✓ Partner']);
  el.querySelector('.cifras').prepend(marca);
  el.addEventListener('click', () => abrirFicha('competidor', e.empresa, ambito));
  return el;
}

// Buscar no se queda corto: si en tus perfiles sale poco o nada, el servidor ha mirado
// también en «Toda la IT» (`otro_ambito`, con las que solo están allí). Una empresa que
// gana fuera de tus perfiles parecía no existir. Sin `otro_ambito` y sin nada es que ya se miraba Toda la IT.
// `hayAqui`: debajo de las que sí salen en este ámbito.
function pintarOtroAmbito(cont, otro, hayAqui = false) {
  const aviso = crear('div', 'otro-ambito');
  cont.appendChild(aviso);
  const fueraDeIT = 'Vielleicht gewinnt es außerhalb der IT (Schulung, Rechtsberatung, Bau …); ' +
    'das deckt diese Liste nicht ab.';
  if (!otro) {
    aviso.appendChild(crear('p', '', `Kein Unternehmen mit diesem Namen in diesem Bereich. ${fueraDeIT}`));
    return;
  }
  if (!otro.total) {
    aviso.appendChild(crear('p', '',
      `Kein Unternehmen mit diesem Namen, weder in diesem Bereich noch unter „${otro.nombre}“. ${fueraDeIT}`));
    return;
  }
  const n = otro.total;
  aviso.appendChild(crear('p', '', hayAqui
    ? `Unter „${otro.nombre}“ gibt es ${n === 1 ? 'ein weiteres' : `${fmtEntero(n)} weitere`} ` +
      `Unternehmen mit diesem Namen, ${n === 1 ? 'das' : 'die'} in diesem Bereich ` +
      `${n === 1 ? 'fehlt' : 'fehlen'}:`
    : `In diesem Bereich gibt es keins mit diesem Namen, unter „${otro.nombre}“ ` +
      `${n === 1 ? 'eins' : fmtEntero(n)}:`));
  const valor = conPais(paisDe(ambitoAdjudicatarios), 'categoria:' + otro.categoria);
  const b = crear('button', 'boton-sec', `Liste unter „${otro.nombre}“ ansehen`);
  b.addEventListener('click', () => {
    mostrarAmbito('adjudicatarios', valor);
    $('adjudicatarios-ambito').dispatchEvent(new Event('change'));
  });
  aviso.appendChild(b);
  for (const e of otro.items) cont.appendChild(filaEmpresa(e, valor));
}

// --- Favoritos -------------------------------------------------------------------
//
// Empresas y organismos marcados con la estrella: una fila de botones encima de cada
// listado, y cada uno abre su ficha con el ámbito del listado. Los guarda el servidor.

let favoritosActuales = { empresa: [], organismo: [] };
const FAVORITOS = {
  empresa: { cont: 'adjudicatarios-favoritos', ficha: 'competidor',
             ambito: () => ambitoAdjudicatarios,
             vacio: 'Klick auf ☆ neben einem Unternehmen, dann ist es hier mit einem Klick erreichbar.' },
  organismo: { cont: 'organismos-favoritos', ficha: 'organismo',
               ambito: () => ambitoOrganismos,
               vacio: 'Klick auf ☆ neben einer Vergabestelle, dann ist sie hier mit einem Klick erreichbar.' },
};

async function cargarFavoritos() {
  try {
    favoritosActuales = await pedirJSON('/api/favoritos');
  } catch { /* sin favoritos se ve el listado igual */ }
  pintarFavoritos('empresa');
  pintarFavoritos('organismo');
}

function pintarFavoritos(tipo) {
  const conf = FAVORITOS[tipo];
  const cont = $(conf.cont);
  cont.innerHTML = '';
  cont.appendChild(crear('span', 'favoritos-titulo', '★ Favoriten'));
  const lista = favoritosActuales[tipo] || [];
  if (!lista.length) {
    cont.appendChild(crear('span', 'pista', conf.vacio));
    return;
  }
  for (const f of lista) {
    const b = crear('button', 'favorito', f.nombre);
    b.title = `Details öffnen: ${f.nombre}`;
    b.addEventListener('click', () => abrirFicha(conf.ficha, f.nombre, conf.ambito()));
    cont.appendChild(b);
  }
}

async function cambiarFavorito(tipo, nombre, favorito) {
  const r = await fetch('/api/favoritos', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ tipo, nombre, favorito }),
  });
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || 'Der Favorit konnte nicht gespeichert werden.');
  favoritosActuales = d;
  pintarFavoritos(tipo);
}

// La estrella de cada fila. No abre la ficha: la fila sí.
function botonEstrella(tipo, nombre, activo) {
  const b = crear('button', 'estrella');
  let marcado = Boolean(activo);
  const pintar = () => {
    b.textContent = marcado ? '★' : '☆';
    b.classList.toggle('activa', marcado);
    b.setAttribute('aria-pressed', marcado ? 'true' : 'false');
    b.title = marcado ? 'Aus Favoriten entfernen' : 'Zu Favoriten hinzufügen';
    b.setAttribute('aria-label', `${b.title}: ${nombre}`);
  };
  pintar();
  b.addEventListener('click', async (e) => {
    e.stopPropagation();
    try {
      await cambiarFavorito(tipo, nombre, !marcado);
      marcado = !marcado;
      pintar();
      avisarToast(marcado ? 'Zu Favoriten hinzugefügt' : 'Aus Favoriten entfernt');
    } catch { /* se queda como estaba, que es la verdad */ }
  });
  return b;
}

// --- Partners --------------------------------------------------------------------
//
// Empresas partner, marcadas a mano: en cada fila de Adjudicatarios y en la cabecera de
// su ficha. Una fila de botones encima del listado, como la de favoritos, abre su ficha
// en «Toda la IT»: los partners ganan sobre todo fuera de tus perfiles, y es ahí donde
// se ve dónde ganan y con quién pierden. Las tarjetas que ganó uno llevan la etiqueta, y
// la Bandeja y Vencimientos se pueden filtrar por ellos.

let partnersActuales = [];

async function cargarPartners() {
  try {
    partnersActuales = (await pedirJSON('/api/partners')).items;
  } catch { /* sin la lista se ve el listado igual */ }
  pintarPartners();
}

const ambitoPartners = () => (TEMAS.toda_la_it ? 'categoria:' + TEMAS.toda_la_it.clave : '');

function pintarPartners() {
  const cont = $('adjudicatarios-partners');
  cont.innerHTML = '';
  cont.appendChild(crear('span', 'favoritos-titulo partners-titulo', 'Partner'));
  if (!partnersActuales.length) {
    cont.appendChild(crear('span', 'pista',
      'Klick auf „Partner“ neben einem Unternehmen oder in seinem Profil, dann steht es hier und du siehst, wo es gewinnt.'));
    return;
  }
  for (const p of partnersActuales) {
    const b = crear('button', 'favorito', p.nombre);
    b.title = `Details über die gesamte IT öffnen: ${p.nombre}`;
    b.addEventListener('click', () => abrirFicha('competidor', p.nombre, ambitoPartners()));
    cont.appendChild(b);
  }
}

async function cambiarPartner(nombre, partner) {
  const r = await fetch('/api/partners', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ nombre, partner }),
  });
  const d = await r.json();
  if (!r.ok) throw new Error(d.error || 'Der Partner konnte nicht gespeichert werden.');
  partnersActuales = d.items;
  pintarPartners();
}

// Un botón que marca o desmarca a la empresa. `textos`: [sin marcar, marcado]. No abre
// la ficha, aunque esté dentro de una fila que sí la abre.
function alternarPartner(b, nombre, activo, textos) {
  let marcado = Boolean(activo);
  const pintar = () => {
    b.textContent = marcado ? textos[1] : textos[0];
    b.classList.toggle('activa', marcado);
    b.setAttribute('aria-pressed', marcado ? 'true' : 'false');
    b.title = marcado ? `Nicht mehr als Partner führen: ${nombre}` : `Als Partner markieren: ${nombre}`;
  };
  pintar();
  b.hidden = false;
  b.onclick = async (ev) => {
    ev.stopPropagation();
    try {
      await cambiarPartner(nombre, !marcado);
      marcado = !marcado;
      pintar();
      avisarToast(marcado ? 'Als Partner markiert' : 'Nicht mehr als Partner geführt');
    } catch { /* se queda como estaba, que es la verdad */ }
  };
}

// El botón de la cabecera de la ficha. `nombre` es el de la ficha y no el pulsado: en la
// de una empresa, la razón social más larga de las que se juntan.
function pintarFavoritoFicha(tipoFicha, nombre, activo) {
  const tipo = tipoFicha === 'organismo' ? 'organismo' : 'empresa';
  const b = $(`${tipoFicha}-favorito`);
  let marcado = Boolean(activo);
  const pintar = () => {
    b.textContent = marcado ? '★ In Favoriten' : '☆ Zu Favoriten';
    b.classList.toggle('activa', marcado);
    b.setAttribute('aria-pressed', marcado ? 'true' : 'false');
  };
  pintar();
  b.hidden = false;
  b.onclick = async () => {
    try {
      await cambiarFavorito(tipo, nombre, !marcado);
      marcado = !marcado;
      pintar();
      avisarToast(marcado ? 'Zu Favoriten hinzugefügt' : 'Aus Favoriten entfernt');
    } catch { /* se queda como estaba */ }
  };
}

// --- Exportar PDF ----------------------------------------------------------------
//
// La Analítica y las fichas de organismo y de competidor se exportan imprimiendo la
// propia página con la hoja de impresión de `styles.css`. En la app de macOS lo hace la
// ventana (pregunta dónde guardar y deja el PDF); en el navegador, su diálogo de imprimir,
// donde está «Als PDF sichern».

function trozoNombre(texto) {
  return (texto || '').replace(/[\/:*?"<>|]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 70);
}

function exportarPdf(partes, cabecera) {
  const hoy = new Date();
  const fecha = `${hoy.getFullYear()}-${String(hoy.getMonth() + 1).padStart(2, '0')}-` +
    String(hoy.getDate()).padStart(2, '0');
  $('impresion-cabecera').textContent = ['Ausschreibungsradar', ...cabecera,
    `exportiert am ${hoy.toLocaleDateString(LOC, { day: 'numeric', month: 'long', year: 'numeric' })}`]
    .filter(Boolean).join(' · ');
  tooltip().hidden = true;
  const nombre = [...partes.map(trozoNombre).filter(Boolean), fecha].join(' - ') + '.pdf';
  const nativa = ventanaNativa();
  if (!nativa) {
    window.print();
    return;
  }
  // Una ventana de antes de la 2.4 recibe el mensaje y no hace nada. Pasaba con la copia
  // de Aplicaciones que usa el código del repositorio: el código era el nuevo y la
  // ventana, la vieja. Desde la 2.4.1 la ventana dice qué sabe hacer.
  if (!ventanaPuede('pdf')) {
    avisarLote('Dieses App-Fenster stammt aus einer älteren Version und kann keine PDFs ' +
      'speichern. Beende es mit ⌘Q und öffne es neu, dann ist es aktuell.');
    return;
  }
  nativa.postMessage({ accion: 'pdf', nombre });
}

function textoAmbito(vista) {
  const [ambito, land] = selectoresAmbito(vista);
  const op = ambito.options[ambito.selectedIndex];
  return [op && op.textContent.trim(), nombrePais(land.value)].filter(Boolean).join(' · ');
}

$('analitica-pdf').addEventListener('click', () => {
  const rango = rangosAnalitica().find((r) => r.clave === rangoAnalitica);
  const ambito = textoAmbito('analitica');
  exportarPdf(['Auswertung', ambito, rango && rango.etiqueta],
    ['Auswertung', `Bereich: ${ambito}`, rango && `Zeitraum: ${rango.etiqueta}`]);
});
for (const tipo of ['organismo', 'competidor']) {
  $(`${tipo}-pdf`).addEventListener('click', () => {
    if (!fichaActual) return;
    const ambito = textoAmbito(tipo);
    exportarPdf([tipo === 'organismo' ? 'Vergabestelle' : 'Wettbewerber', $('vista-titulo').textContent],
      [tipo === 'organismo' ? 'Vergabestelle' : 'Wettbewerber', $('vista-titulo').textContent,
       `Bereich: ${ambito}`]);
  });
}

// --- Organismos -------------------------------------------------------------------

let ambitoOrganismos = '';

async function cargarOrganismos() {
  const carga = empezarCarga('lista-organismos', esMercado(ambitoOrganismos)
    ? 'Wird geladen … beim ersten Mal dauert ein Thema ein paar Sekunden' : 'Wird geladen …',
    { tipo: 'lista' });
  const cont = $('lista-organismos');
  $('organismos-contador').textContent = '';
  let d;
  try {
    const p = ponerAmbito(new URLSearchParams(), ambitoOrganismos);
    const q = $('organismos-q').value.trim();
    if (q) p.set('q', q);
    $('organismos-exportar').href = '/api/organismos.xlsx?' + p;
    d = await pedirJSON('/api/organismos?' + p);
  } catch {
    if (carga.terminar()) cont.appendChild(crear('p', 'vacio', 'Die Vergabestellen konnten nicht geladen werden.'));
    return;
  }
  if (!carga.terminar()) return;
  if (d.error) {
    cont.appendChild(crear('p', 'vacio', d.error));
    return;
  }
  $('organismos-contador').textContent = d.total === d.distintos
    ? plural(d.total, 'Vergabestelle', 'Vergabestellen')
    : `${fmtEntero(d.total)} von ${plural(d.distintos, 'Vergabestelle', 'Vergabestellen')}`;
  if (!d.items.length) {
    cont.appendChild(crear('p', 'vacio', 'Keine Vergabestelle mit diesem Namen in diesem Bereich.'));
    return;
  }
  for (const o of d.items) {
    const el = crear('article', 'tarjeta fila-organismo');
    el.appendChild(botonEstrella('organismo', o.organo, o.favorito));
    const izq = crear('div');
    izq.appendChild(crear('h3', '', o.organo));
    const subOrg = [
      o.nivel_admin,
      o.organo_padre && o.organo_padre !== o.organo ? o.organo_padre : '',
      o.ultimo ? `letzter Vorgang: ${fmtFecha(o.ultimo)}` : '',
    ].filter(Boolean).join(' · ');
    izq.appendChild(crear('div', 'organo', subOrg));
    el.appendChild(izq);
    const cifras = crear('div', 'cifras');
    for (const [n, t] of [[o.expedientes, o.expedientes === 1 ? 'Vorgang' : 'Vorgänge'],
                          [o.abiertos, 'laufend'], [o.adjudicados, 'vergeben']]) {
      const span = crear('span');
      span.appendChild(crear('b', '', n.toLocaleString(LOC)));
      span.appendChild(document.createTextNode(' ' + t));
      cifras.appendChild(span);
    }
    el.appendChild(cifras);
    el.addEventListener('click', () => abrirFicha('organismo', o.organo, ambitoOrganismos));
    cont.appendChild(el);
  }
}

// --- Fichas de organismo y de competidor ---------------------------------------------
//
// Las mismas piezas que la Analítica, sobre un solo órgano o una sola empresa: las cifras
// en fila, columnas para lo que tiene orden y barras para los rankings. Todo nombre de
// órgano o de empresa lleva a su propia ficha, y «Volver» deshace el camino.

let pasadaFicha = 0;

async function cargarFicha() {
  const f = fichaActual;
  if (!f) return;
  const pasada = ++pasadaFicha;
  const id = `ficha-${f.tipo}`;
  // La otra ficha se vacía: sus tarjetas llevan los mismos id, y al pulsar una frase de
  // esta se iba a la de aquella, que está escondida. Al volver a ella se pinta de nuevo.
  $(f.tipo === 'organismo' ? 'ficha-competidor' : 'ficha-organismo').textContent = '';
  mostrarAmbito(f.tipo, f.ambito);
  $(`${f.tipo}-favorito`).hidden = true;
  $('competidor-partner').hidden = true;
  $('vista-titulo').textContent = f.tipo === 'competidor' ? nombreEmpresa(f.nombre) : f.nombre;
  $('vista-sub').textContent = '';
  const carga = empezarCarga(id, esMercado(f.ambito)
    ? 'Wird berechnet … beim ersten Mal dauert ein Thema ein paar Sekunden' : 'Wird berechnet …');
  let d;
  try {
    const p = ponerAmbito(new URLSearchParams(
      f.tipo === 'organismo' ? { nombre: f.nombre } : { empresa: f.nombre }), f.ambito);
    d = await pedirJSON(`/api/${f.tipo}?` + p);
  } catch {
    if (carga.terminar()) $(id).appendChild(crear('p', 'vacio', 'Die Details konnten nicht geladen werden.'));
    return;
  }
  if (pasada !== pasadaFicha || !carga.terminar()) return;
  tooltip().hidden = true;
  const cont = $(id);
  if (d.error) {
    cont.appendChild(crear('p', 'vacio', `${d.error} Versuch es mit einem anderen Bereich im Menü oben.`));
    return;
  }
  pintarFavoritoFicha(f.tipo, f.tipo === 'organismo' ? d.organo : d.empresa, d.favorito);
  if (f.tipo === 'competidor') {
    alternarPartner($('competidor-partner'), d.empresa, d.partner,
                    ['Als Partner markieren', '✓ Partner']);
  }
  if (f.tipo === 'organismo') pintarFichaOrganismo(cont, d, f.ambito);
  else pintarFichaCompetidor(cont, d, f.ambito);
  // Ya, sin esperar a su observador: al volver, el scroll se devuelve nada más pintar.
  for (const m of cont.querySelectorAll('.mosaico')) colocarMosaico(m);
}

// «Los 3 passt · Awareness · 85.000 € (von insgesamt 2,1 Mio. €)». Con varios,
// «Lose 3 und 5 passen · 125.000 € (von insgesamt 2,1 Mio. €)». Null si no hay.
function textoLotesEncajan(it) {
  const lotes = it.lotes_encajan || [];
  if (!lotes.length) return null;
  const total = it.importe_referencia
    ? ` (von insgesamt ${fmtImporteCorto(it.importe_referencia)})` : '';
  const importe = it.importe_lotes != null ? ` · ${fmtImporte(it.importe_lotes)}` : '';
  // Algunos órganos numeran los lotes con un id interno («501466»): eso no es un número
  // de lote que nadie vaya a buscar en el pliego.
  const numero = (l) => /^\d{1,3}$/.test(String(l.lote || '').trim());
  if (lotes.length === 1) {
    const l = lotes[0];
    const nombre = (l.nombre || '').replace(/^\s*(?:fach|teil)?los\s*\d+\s*[:.\-–]?\s*/i, '')
      .replace(/[\s.;,]+$/, '');
    const cual = numero(l) ? `Los ${l.lote}` : 'Ein Los';
    return `${cual} passt${nombre ? ` · ${nombre.slice(0, 90)}` : ''}${importe}${total}`;
  }
  if (!lotes.every(numero)) return `${lotes.length} Lose passen${importe}${total}`;
  const nums = lotes.map((l) => l.lote);
  const lista = nums.length > 2
    ? `${nums.slice(0, -1).join(', ')} und ${nums[nums.length - 1]}` : nums.join(' und ');
  return `Lose ${lista} passen${importe}${total}`;
}

// Para preparar el precio: cuánto rebaja este organismo en lo que es esta licitación, y
// el mercado al lado. Con pocos contratos suyos no se da su mediana, pero sí la del
// mercado, que sigue siendo una referencia.
function pintarBajasPanel(b) {
  const caja = $('p-bajas');
  const lineas = lineasBajas(b);
  if (!lineas.length) return;
  const ul = caja.querySelector('ul');
  for (const t of lineas) ul.appendChild(crear('li', '', t));
  caja.hidden = false;
}

// Las frases de «Preisabschläge dieser Vergabestelle», aparte para que «Copiar ficha» lleve las mismas.
function lineasBajas(b) {
  if (!b) return [];
  const pct = (v) => `${fmtDecimal(v)} %`;
  const linea = (f, nombre) => {
    const suyo = f.mediana !== null
      ? `${nombre}: Preisabschlag im Median ${pct(f.mediana)} (${plural(f.comparables, 'Auftrag', 'Aufträge')})`
      : `${nombre}: ${f.comparables
        ? `nur ${plural(f.comparables, 'vergleichbarer Auftrag', 'vergleichbare Aufträge')}, zu wenig für einen eigenen Wert`
        : 'kein vergleichbarer Auftrag'}`;
    return f.mercado !== null ? `${suyo}; im Markt ${pct(f.mercado)}.` : `${suyo}.`;
  };
  const lineas = [];
  if (b.organismo.mediana !== null) lineas.push(linea(b.organismo, 'Gesamte IT'));
  for (const f of b.por_categoria) {
    if (f.mediana !== null || f.mercado !== null) lineas.push(linea(f, f.nombre));
  }
  return lineas;
}

// --- Las piezas de una ficha -------------------------------------------------------
//
// Con el mismo aspecto que la portada de la Analítica: qué hay que saber en tres frases,
// cuatro cifras con el mercado al lado y, debajo, las tarjetas. Las listas van en filas de
// fecha, objeto e importe, y plegadas: enteras eran seis mil píxeles por ficha.

// Una mediana de dos casos no es una mediana: por debajo de tres no se enseña.
const MINIMO_MEDIANA_FICHA = 3;
const FILAS_A_LA_VISTA = 6;

// Las cuatro cifras. Cada una: { etiqueta, valor, pie, frente? }, y con `frente`
// ({ suyo, mercado }) una barra con la raya del mercado.
function cifrasFicha(cifras) {
  const fila = crear('div', 'cifras-clave');
  for (const c of cifras.filter(Boolean).slice(0, 4)) {
    const el = crear('div', 'cifra-clave fija');
    el.appendChild(ayudaSiBaja(crear('span', 't', c.etiqueta), c.etiqueta));
    el.appendChild(crear('span', 'n', c.valor));
    if (c.pie) el.appendChild(crear('span', 's', c.pie));
    if (c.frente) {
      const { suyo, mercado } = c.frente;
      el.appendChild(carrilFrente(suyo, mercado, 1.25 * Math.max(suyo, mercado)));
    }
    fila.appendChild(el);
  }
  return fila;
}

// Enseña las primeras filas y un botón con cuántas hay. Al imprimir salen todas (ver
// `.plegada` en la hoja de impresión): en el papel no hay botón que pulsar.
function plegable(el, filas, { tope = FILAS_A_LA_VISTA, clase = 'contratos' } = {}) {
  // «larga»: en el PDF puede partirse entre dos hojas (ver la hoja de impresión).
  const lista = crear('div', filas.length > 10 ? 'plegada larga' : 'plegada');
  if (clase) lista.classList.add(clase);
  filas.forEach((f, i) => { f.hidden = i >= tope; lista.appendChild(f); });
  el.appendChild(lista);
  if (filas.length <= tope) return lista;
  const b = crear('button', 'boton-sec');
  let abierta = false;
  const pintar = () => {
    b.textContent = abierta ? 'Weniger anzeigen' : `Alle ${fmtEntero(filas.length)} anzeigen`;
    b.setAttribute('aria-expanded', abierta ? 'true' : 'false');
  };
  b.type = 'button';
  b.addEventListener('click', () => {
    abierta = !abierta;
    filas.forEach((f, i) => { f.hidden = !abierta && i >= tope; });
    pintar();
  });
  pintar();
  el.appendChild(b);
  return lista;
}

// El objeto sin el prefijo de TED («Deutschland – Schulungsdienste – …»), que se comía la
// primera línea de cada fila. El entero sigue en la ficha de la licitación.
function objetoLegible(texto) {
  const limpio = (texto || '').replace(/\s+/g, ' ').trim();
  const sin = limpio.match(/^Deutschland\s+[–-]\s+[^–]{3,140}?\s+[–-]\s+(.{12,})$/);
  const objeto = (sin ? sin[1] : limpio).replace(/\.(\s\.)+/g, '.').replace(/[\s.;,]+$/, '');
  return objeto || '(ohne Bezeichnung)';
}

// El objeto de un contrato, que abre la ficha de la licitación.
function enlaceObjeto(texto, id) {
  // El texto, dentro: WebKit —la ventana de la app— no recorta a dos líneas un botón.
  const b = crear('button', 'enlace-ficha objeto');
  b.appendChild(crear('span', 'objeto-texto', objetoLegible(texto)));
  b.title = texto || '';
  b.addEventListener('click', () => abrirPanel(id));
  return b;
}

// Una empresa por su nombre legible, enlazada con el entero.
function enlaceEmpresa(nombre, ambito) {
  return enlaceFicha(nombreEmpresa(nombre), 'competidor', nombre, ambito);
}

// Las adjudicatarias de un contrato: dos como mucho y cuántas más. Un acuerdo marco puede
// tener veinticinco, y escritas todas ocupaban media pantalla.
function empresasBreves(texto, ambito) {
  const frag = document.createDocumentFragment();
  const todas = empresasEn(texto);
  todas.slice(0, 2).forEach((e, i) => {
    if (i) frag.append(', ');
    frag.appendChild(enlaceEmpresa(e, ambito));
  });
  if (todas.length > 2) {
    const mas = crear('span', '', ` und ${todas.length - 2} weitere`);
    mas.title = todas.slice(2).map(nombreEmpresa).join(', ');
    frag.appendChild(mas);
  }
  return frag;
}

// Una fila de lista: el día en grande a la izquierda, el objeto con su detalle, y la cifra.
// `fecha` es ISO, o [arriba, abajo] ya escrito; `partes`, trozos que se separan con « · ».
function filaContrato({ id, objeto, fecha, partes = [], cifra = '', tituloCifra = '',
                        pildora: pil = null, cerca = false }) {
  const fila = crear('div', 'contrato');
  const cuando = crear('div', cerca ? 'contrato-fecha cerca' : 'contrato-fecha');
  let [arriba, abajo] = Array.isArray(fecha) ? fecha : ['—', ''];
  if (typeof fecha === 'string' && fecha) {
    arriba = `${Number(fecha.slice(8, 10))}. ${MESES_CORTOS[Number(fecha.slice(5, 7)) - 1]}`;
    abajo = fecha.slice(0, 4);
  }
  cuando.appendChild(crear('strong', '', arriba));
  cuando.appendChild(crear('span', '', abajo));
  fila.appendChild(cuando);
  const cuerpo = crear('div', 'contrato-cuerpo');
  cuerpo.appendChild(enlaceObjeto(objeto, id));
  const det = crear('div', 'detalle');
  partes.filter(Boolean).forEach((p, i) => {
    if (i) det.append(' · ');
    det.append(p);
  });
  if (pil) det.append(partes.length ? ' ' : '', pil);
  if (det.childNodes.length) cuerpo.appendChild(det);
  fila.appendChild(cuerpo);
  const c = crear('span', 'cifra', cifra);
  if (tituloCifra) c.title = tituloCifra;
  fila.appendChild(c);
  return fila;
}

// Un ranking de nombres largos: [{ nombre, titulo?, parte, detalle, valor, alPulsar }].
function ranking(el, items) {
  const tope = Math.max(1, ...items.map((x) => x.parte));
  return plegable(el, items.map((x) => filaBarra(x.nombre, 100 * x.parte / tope, x.valor,
    { apilada: true, detalle: x.detalle, titulo: x.titulo || x.nombre, filas: x.filas,
      alPulsar: x.alPulsar })), { clase: '' });
}

// Con su punto, si no lo trae ya: «… e. V.» y «Lieferung von…» acababan en dos.
const fraseFinal = (texto) => (/[.…]$/.test(texto) ? texto : `${texto}.`);
const plural = (n, uno, varios) => `${fmtEntero(n)} ${n === 1 ? uno : varios}`;

// Las frases de arriba, como `FRASES` en la Analítica: el servidor dice cuáles y con qué
// cifras (`_titulares_competidor`, `_titulares_organismo`).
const FRASES_FICHA = {
  vencen: (t) => [t.contratos === 1 ? 'Ein Vertrag läuft bald aus'
    : `${fmtEntero(t.contratos)} Verträge laufen in den nächsten ${t.meses} Monaten aus`,
    `${t.contratos === 1 ? 'Er endet' : 'Der erste endet'} am ${fmtFecha(t.fecha)}: ` +
    fraseFinal(fichaActual.tipo === 'competidor' ? t.organo
      : empresasEn(t.adjudicatario).slice(0, 2).map(nombreEmpresa).join(', ')), 'vencen'],
  baja_mercado: (t) => [t.suya < t.mercado
    ? (fichaActual.tipo === 'competidor' ? 'Gewinnt fast ohne Preiskampf' : 'Vergibt mit geringem Preisabschlag')
    : (fichaActual.tipo === 'competidor' ? 'Gewinnt über den Preis' : 'Drückt den Preis stärker als andere'),
    `Medianer Preisabschlag ${porcentaje(t.suya)}, im Markt ${porcentaje(t.mercado)}.`,
    fichaActual.tipo === 'competidor' ? 'procedimiento' : 'bajas'],
  retiene: (t) => [`Hat ${fmtEntero(t.retenidos)} von ${fmtEntero(t.de)} Neuvergaben behalten`,
    t.retenidos === t.de ? 'Bisher hat ihm niemand bei der Neuvergabe einen Auftrag abgenommen.'
      : `Bei der Neuvergabe verloren: ${fmtEntero(t.de - t.retenidos)}. Dort ist es zu schlagen.`, 'renueva'],
  cliente: (t) => [`Ein einziger Kunde macht ${t.pct} % des Volumens aus`,
    `${t.organo}: ${fmtImporteCorto(t.importe)}.`, 'clientes'],
  tamano: (t) => [t.suyo > t.mercado ? 'Setzt auf große Aufträge' : 'Setzt auf kleine Aufträge',
    `Der mediane Auftrag liegt bei ${fmtImporteCorto(t.suyo)}, im Markt bei ` +
    `${fmtImporteCorto(t.mercado)}.`, 'anios'],
  abiertos: (t) => [t.expedientes === 1 ? 'Eine Ausschreibung läuft'
    : `${fmtEntero(t.expedientes)} Ausschreibungen laufen`,
    t.cierra ? `${t.expedientes === 1 ? 'Die Frist endet' : 'Die erste Frist endet'} am ${fmtFecha(t.cierra)}.`
      : 'Keine Frist veröffentlicht.', 'abiertos'],
  proximo: (t) => [t.ya ? 'Eine Ausschreibung steht kurz bevor' : `Als Nächstes erwartet: ${t.cuando}`,
    fraseFinal(recortar(objetoLegible(t.objeto), 90)) + (t.ya ? ` Erwartet war: ${t.cuando}.` : ''), 'proximo'],
  oferta_unica: (t) => [`Bei ${fmtEntero(t.expedientes)} von ${fmtEntero(t.de)} hat nur ein Unternehmen geboten`,
    'Mitbieten ist hier schon die halbe Miete.', 'decide'],
  proveedor: (t) => (2 * t.repite >= t.de
    ? [`Bleibt bei ${fmtEntero(t.repite)} von ${fmtEntero(t.de)} Neuvergaben beim selben Anbieter`,
       'Wer schon drin ist, bekommt den Auftrag meist wieder.', 'renueva']
    : [`Wechselt bei ${fmtEntero(t.de - t.repite)} von ${fmtEntero(t.de)} Neuvergaben den Anbieter`,
       'Der laufende Vertrag sichert den nächsten nicht.', 'renueva']),
  dominante: (t) => ['Ein Unternehmen gewinnt einen großen Teil',
    `${nombreEmpresa(t.empresa)}: ${fmtEntero(t.contratos)} von ${fmtEntero(t.de)} Zuschlägen.`, 'gana'],
};

// --- Tarjetas compartidas por las dos fichas ---------------------------------------

// Los contratos que vencen: con el incumbente enlazado, que es la llamada que se hace.
// `suya` en la de competidor: allí el incumbente ya se sabe y lo que cambia es el órgano.
function bloqueVencen(d, ambito, pregunta, suya = false) {
  if (!d.vencen.length) return null;
  const el = bloqueAnalitica('Was ausläuft', pregunta, 'ficha-vencen',
    { alcance: `${d.meses_vencen} Monate` });
  plegable(el, d.vencen.map((v) => {
    const otras = empresasEn(v.adjudicatario).length - 1;
    return filaContrato({
      id: v.id, objeto: v.objeto, fecha: v.fecha_fin, cerca: v.dias_para_vencer <= 180,
      partes: suya
        ? [v.organo && enlaceFicha(v.organo, 'organismo', v.organo, ambito),
           otras > 0 && `mit ${plural(otras, 'weiteren Unternehmen', 'weiteren Unternehmen')}`]
        : [empresasBreves(v.adjudicatario, ambito)],
      cifra: fmtImporteCorto(v.importe), tituloCifra: fmtImporte(v.importe),
      pildora: pildoraOrigenFin(v),
    });
  }));
  return el;
}

// Las renovaciones las empareja el servidor (`_sucesiones`): mismo órgano, objeto parecido
// y publicada al menos tres meses después. Aquí solo se cuentan y se enlazan.
function empresasDe(lado, ambito) {
  const frag = document.createDocumentFragment();
  lado.empresas.slice(0, 2).forEach((e, i) => {
    if (i) frag.append(', ');
    frag.appendChild(enlaceEmpresa(e.nombre, ambito));
  });
  if (lado.empresas.length > 2) frag.append(` und ${lado.empresas.length - 2} weitere`);
  return frag;
}

// Una renovación: el contrato nuevo, quién lo tenía y quién lo tiene. Si sigue la misma
// empresa se escribe una vez: «Sothis → Sothis» no dice nada. En la ficha de la empresa
// (`lado`), solo la otra: quién se lo quitó o a quién se lo ganó.
function filaRenovacion(p, estado, ambito, conOrgano, lado = 'los dos') {
  let quien = crear('span', '');
  if (lado === 'ninguno') {
    quien = null;
  } else if (lado === 'previo') {
    quien.append('bisher ', empresasDe(p.previo, ambito));
  } else if (lado === 'siguiente') {
    quien.append('jetzt ', empresasDe(p.siguiente, ambito));
  } else if (p.repite) {
    quien.append('weiterhin ', empresasDe(p.siguiente, ambito));
  } else {
    quien.append(p.siguiente.empresas.length ? 'von ' : 'aktuell ', empresasDe(p.previo, ambito));
    if (p.siguiente.empresas.length) quien.append(' zu ', empresasDe(p.siguiente, ambito));
  }
  return filaContrato({
    id: p.siguiente.id, objeto: p.siguiente.objeto, fecha: p.siguiente.fecha,
    partes: [conOrgano && enlaceFicha(p.organo, 'organismo', p.organo, ambito), quien],
    pildora: pildora(estado[0], { clase: `renueva ${estado[1]}` }),
  });
}

function metodoSucesiones(el) {
  const m = metodo(el);
  nota(m,
    'Die Quelle sagt nicht, welcher Vertrag welchen ablöst. Es wird also abgeleitet: dieselbe ' +
    'Vergabestelle, mindestens drei Monate später veröffentlicht und ein ähnlicher Titel ' +
    '(gemeinsame Wörter). Genommen wird der ähnlichste Kandidat, und jeder Vertrag wird nur ' +
    'einmal zugeordnet. Das ist eine Näherung: Zwei ähnliche Aufträge derselben Vergabestelle ' +
    'sind nicht immer dieselbe Leistung.');
  return m;
}

// `grupos` es [[parejas, [texto de la píldora, clase], lado], …].
function listaRenovaciones(el, grupos, ambito, conOrgano) {
  const filas = grupos.flatMap(([pares, ...resto]) => pares.map((p) => [p, ...resto]))
    .sort((a, b) => (b[0].siguiente.fecha || '').localeCompare(a[0].siguiente.fecha || ''));
  if (filas.length) {
    plegable(el, filas.map(([p, estado, lado]) => filaRenovacion(p, estado, ambito, conOrgano, lado)),
             { tope: 5 });
  }
}

// --- La ficha de competidor ---------------------------------------------------------

function bloqueRetencion(d, ambito) {
  const r = d.retencion;
  if (!r.resueltos && !r.ganados_a_otros.length && !r.en_marcha.length) return null;
  const el = bloqueAnalitica('Wenn neu vergeben wird', 'Behält es den Auftrag oder verliert es ihn?',
    'ficha-renueva');
  if (r.resueltos) {
    titular(el, `${fmtEntero(r.retenidos)} von ${fmtEntero(r.resueltos)}`,
      r.resueltos === 1 ? 'Neuvergabe behalten' : 'Neuvergaben behalten');
    if (r.retenidos && r.perdidos.length) {
      el.appendChild(barraApilada([
        { nombre: 'Behalten', valor: r.retenidos, clase: 'serie-1' },
        { nombre: 'Verloren', valor: r.perdidos.length, clase: 'serie-gris' }]));
    }
  }
  listaRenovaciones(el, [[r.conservados, ['behalten', 'sigue'], 'ninguno'],
    [r.perdidos, ['verloren', 'cambia'], 'siguiente'],
    [r.ganados_a_otros, ['abgenommen', 'gana'], 'previo'],
    [r.en_marcha, ['noch ohne Zuschlag', 'espera'], 'ninguno']], ambito, true);
  metodoSucesiones(el);
  return el;
}

function bloqueProcedimientos(d) {
  const { empresa, mercado } = d.precio;
  const procs = new Map(mercado.procedimientos.map((x) => [x.procedimiento, { mercado: x.pct }]));
  for (const x of empresa.procedimientos) {
    procs.set(x.procedimiento, { ...procs.get(x.procedimiento), suyo: x.pct, n: x.expedientes });
  }
  const filas = [...procs.entries()].sort((a, b) => (b[1].suyo ?? -1) - (a[1].suyo ?? -1)
    || (b[1].mercado ?? -1) - (a[1].mercado ?? -1));
  if (!filas.length) return null;
  const el = bloqueAnalitica('Durch welche Tür es kommt',
    'Verfahrensart der gewonnenen Aufträge im Vergleich zum Markt', 'ficha-procedimiento');
  el.appendChild(leyendaFrente('dieses Unternehmen'));
  const tope = Math.max(1, ...filas.flatMap(([, x]) => [x.suyo ?? 0, x.mercado ?? 0]));
  for (const [nombre, x] of filas) {
    el.appendChild(filaFrente({ nombre, suyo: x.suyo ?? null, mercado: x.mercado ?? null, tope,
      detalle: x.n ? plural(x.n, 'Auftrag', 'Aufträge') : '',
      formato: (v) => `${v} %`, quien: 'der gewonnenen Aufträge' }));
  }
  nota(metodo(el), `„Markt“ sind alle Zuschläge im selben Bereich (${plural(mercado.expedientes, 'Vorgang', 'Vorgänge')}), ` +
    'auch bei Auftragswert und Preisabschlag oben. Ein Median braucht mindestens ' +
    `${MINIMO_MEDIANA_FICHA} Fälle. Ein höherer Preisabschlag als im Markt heißt: Es bietet günstiger an.`);
  return el;
}

function bloqueRivales(d, ambito) {
  const { rivales, socios } = d.rivales;
  if (!rivales.length && !socios.length) return null;
  const el = bloqueAnalitica('Rivalen und Bietergemeinschaften',
    'Wer sonst bei seinen Kunden gewinnt, und mit wem es gemeinsam bietet', 'ficha-rivales');
  if (rivales.length) {
    ranking(el, rivales.map((x) => ({
      nombre: nombreEmpresa(x.empresa), titulo: x.empresa, parte: x.organismos,
      detalle: plural(x.expedientes, 'Auftrag', 'Aufträge'),
      valor: plural(x.organismos, 'gemeinsamer Kunde', 'gemeinsame Kunden'),
      alPulsar: () => abrirFicha('competidor', x.empresa, ambito) })));
  }
  if (socios.length) {
    el.appendChild(crear('h4', '', 'Bietergemeinschaften, in denen es vorkommt'));
    tablaEscueta(el, socios.map((x) => [nombreEmpresa(x.empresa),
      plural(x.expedientes, 'Auftrag', 'Aufträge'), false,
      () => abrirFicha('competidor', x.empresa, ambito)]));
  }
  nota(metodo(el), '„Gemeinsame Kunden“ sind Vergabestellen, bei denen beide in diesem Bereich etwas ' +
    'gewonnen haben. Bietergemeinschaften sind Auftragnehmer, deren Name dieses Unternehmen ' +
    'enthält und als Bietergemeinschaft oder ARGE bezeichnet ist.');
  return el;
}

// Solo si hay algo que contar: a quien no marca lo que presenta le salía siempre vacía.
function bloqueDondeTeGano(d, ambito) {
  const t = d.donde_te_gano;
  if (!t.presentadas_adjudicadas && !t.incumbente_atado.length) return null;
  const el = bloqueAnalitica('Wo es dich geschlagen hat', 'Welche deiner Angebote hat es überholt?',
    'ficha-te-gano');
  if (t.presentadas_adjudicadas) {
    titular(el, `${fmtEntero(t.ganadas_por_ella)} von ${fmtEntero(t.presentadas_adjudicadas)}`,
      'deiner Angebote, über die schon entschieden ist');
  }
  for (const [titulo, items] of [['Ging an dieses Unternehmen', t.le_gano],
    ['Verworfen mit „Bestandsanbieter gesetzt“, wo es schon einen Vertrag hatte', t.incumbente_atado]]) {
    if (!items.length) continue;
    el.appendChild(crear('h4', '', titulo));
    plegable(el, items.map((x) => filaContrato({ id: x.id, objeto: x.objeto, fecha: x.fecha,
      partes: [enlaceFicha(x.organo || '(ohne Vergabestelle)', 'organismo', x.organo, ambito)] })));
  }
  nota(metodo(el), 'Grundlage ist dein Bearbeitungsstatus, über alle Bereiche. „Bestandsanbieter gesetzt“ ' +
    'ist eine Näherung: Ein früherer Vertrag bei dieser Vergabestelle beweist nicht, dass es ' +
    'um denselben Auftrag ging.');
  return el;
}

function bloqueAdjudicaciones(d, ambito) {
  const el = aTodoAncho(bloqueAnalitica('Gewonnene Aufträge',
    'Vom neuesten zum ältesten', 'ficha-contratos'));
  plegable(el, d.contratos.map((x) => filaContrato({
    id: x.id, objeto: x.objeto, fecha: x.fecha_adjudicacion || ['—', 'ohne Datum'],
    partes: [enlaceFicha(x.organo || '(ohne Vergabestelle)', 'organismo', x.organo, ambito), x.bundesland,
             x.con_otras && `mit ${plural(x.con_otras, 'weiteren Unternehmen', 'weiteren Unternehmen')}`],
    cifra: fmtImporte(x.importe),
    tituloCifra: x.con_otras
      ? `Sein Anteil: gemeinsam mit ${plural(x.con_otras, 'weiteren Unternehmen', 'weiteren Unternehmen')} gewonnen, `
        + `zu gleichen Teilen gerechnet. Gesamter Auftrag: ${fmtImporte(x.importe_expediente)}.` : '',
  })), { tope: 8 });
  if (d.contratos_total > d.contratos.length) {
    nota(el, `Dazu ${plural(d.contratos_total - d.contratos.length, 'älterer Auftrag', 'ältere Aufträge')}.`);
  }
  if (d.variantes.length > 1) nota(metodo(el, 'Zusammengefasste Firmennamen'), d.variantes.join(' · '));
  return el;
}

function pintarFichaCompetidor(cont, d, ambito) {
  const nombre = nombreEmpresa(d.empresa);
  $('vista-titulo').textContent = nombre;
  $('vista-sub').textContent = [
    nombre !== d.empresa ? d.empresa : '',
    tambienConocida(d),
    d.nifs && d.nifs.length ? `Register-Nr. ${d.nifs.join(', ')}` : '',
    `Bereich: ${d.ambito}`,
  ].filter(Boolean).join(' · ');
  const c = d.cifras;
  const { empresa, mercado } = d.precio;
  const hay = (x, campo, n) => x[n] >= MINIMO_MEDIANA_FICHA && x[campo] !== null;
  const frente = (campo, n) => (hay(mercado, campo, n)
    ? { suyo: empresa[campo], mercado: mercado[campo] } : null);

  const arriba = pintarTitulares(d.titulares, FRASES_FICHA, 'ficha-');
  if (arriba) cont.appendChild(arriba);
  cont.appendChild(cifrasFicha([
    { etiqueta: 'Gewonnene Aufträge', valor: fmtEntero(c.ganados),
      pie: `bei ${plural(c.organismos, 'Vergabestelle', 'Vergabestellen')}` +
        (c.comunidades ? ` in ${plural(c.comunidades, 'Bundesland', 'Bundesländern')}` : '') },
    { etiqueta: 'Zuschlagswert', valor: fmtImporteCorto(c.importe),
      pie: 'nur sein Anteil, wenn gemeinsam gewonnen' },
    hay(empresa, 'importe_mediano', 'importes') && {
      etiqueta: 'Auftragswert (Median)', valor: fmtImporteCorto(empresa.importe_mediano),
      pie: hay(mercado, 'importe_mediano', 'importes')
        ? `im Markt ${fmtImporteCorto(mercado.importe_mediano)}` : '',
      frente: frente('importe_mediano', 'importes') },
    hay(empresa, 'baja_mediana', 'baja_comparables') && {
      etiqueta: 'Preisabschlag (Median)', valor: porcentaje(empresa.baja_mediana),
      pie: hay(mercado, 'baja_mediana', 'baja_comparables')
        ? `im Markt ${porcentaje(mercado.baja_mediana)}` : '',
      frente: frente('baja_mediana', 'baja_comparables') },
  ]));

  const anios = bloqueAnalitica('Jahr für Jahr', 'Gewinnt es mehr oder weniger als früher?', 'ficha-anios');
  anios.appendChild(columnas(d.por_anio.map((a) => ({
    etiqueta: a.anio, valor: a.expedientes,
    titulo: `${a.anio} · ${fmtImporteCorto(a.importe)}`,
    alPulsar: () => irADesglose({
      origen: 'competidor', bloque: 'anios', clave: a.anio, nombre: d.empresa,
      titulo: 'Jahr für Jahr', elemento: `Gewonnen ${a.anio}` }),
    pista: pistaVer(a.expedientes),
  })), { serie: 'gewonnene Vorgänge', etiquetarTodo: true }));
  nota(anios, 'Nach dem Jahr des Zuschlags; fehlt es, nach dem der ersten Veröffentlichung.');

  const donde = bloqueAnalitica('Wo es gewinnt', 'In welchen Bundesländern holt es die Aufträge?');
  if (!d.comunidades.length) {
    nota(donde, 'Kein Zuschlag mit veröffentlichtem Bundesland.');
  } else {
    const valores = {};
    for (const x of d.comunidades) {
      valores[x.bundesland] = { valor: x.expedientes, n: x.expedientes,
                          detalle: fmtImporteCorto(x.importe) };
    }
    donde.appendChild(mapaBaldosas(valores, { alPulsar: (bundesland) => irADesglose({
      origen: 'competidor', bloque: 'comunidades', clave: bundesland, nombre: d.empresa,
      titulo: 'Wo es gewinnt', elemento: `Gewonnen: ${bundesland}` }) }));
  }
  // Con otro país elegido no hay Bundesländer que repartir.
  const fuera = paisDe(ambito) && paisDe(ambito) !== 'DE';
  cont.appendChild(fuera ? anios : filaPortada([anios, donde]));

  const clientes = bloqueAnalitica('Wem es verkauft', 'Welche Vergabestellen erteilen ihm die meisten Zuschläge?',
    'ficha-clientes');
  ranking(clientes, d.organismos.map((x) => ({
    nombre: x.organo, parte: x.expedientes, detalle: fmtImporteCorto(x.importe),
    valor: fmtEntero(x.expedientes),
    filas: [{ valor: plural(x.expedientes, 'Auftrag', 'Aufträge') },
            { valor: fmtImporteCorto(x.importe), nombre: 'sein Anteil' }],
    alPulsar: () => abrirFicha('organismo', x.organo, ambito) })));
  if (c.organismos > d.organismos.length) {
    nota(clientes, `Insgesamt ${fmtEntero(c.organismos)} verschiedene Vergabestellen.`);
  }

  cont.appendChild(mosaico([
    bloqueVencen(d, ambito, 'Die Gelegenheit, ihm den Auftrag abzunehmen: Ruf an, bevor neu ausgeschrieben wird', true),
    clientes,
    bloqueRetencion(d, ambito), bloqueRivales(d, ambito),
    bloqueProcedimientos(d), bloqueDondeTeGano(d, ambito),
    bloqueAdjudicaciones(d, ambito),
  ]));
}

// --- La ficha de organismo ------------------------------------------------------------

// Cómo llamarle, en una línea y no en una tarjeta de formulario.
function tiraContacto(d) {
  const c = d.contacto || {};
  const caja = crear('div', 'contacto-tira');
  const dato = (etiqueta, nodo) => {
    const p = crear('div', 'contacto-dato');
    p.appendChild(crear('span', 'contacto-etiqueta', etiqueta));
    p.append(nodo);
    caja.appendChild(p);
  };
  const enlace = (href, texto) => {
    const a = crear('a', '', texto);
    a.href = href;
    return a;
  };
  if (c.telefono) dato('Telefon', enlace(`tel:${c.telefono.replace(/\s+/g, '')}`, c.telefono));
  if (c.email) dato('E-Mail', enlace(`mailto:${c.email}`, c.email));
  if (c.web) dato('Website', enlaceExterno(c.web, c.web.replace(/^https?:\/\/(www\.)?|\/$/g, '')));
  if (c.perfil_url) dato('Beschafferprofil', enlaceExterno(c.perfil_url, 'Öffnen'));
  if (c.leitweg_id) dato('Leitweg-ID', crear('span', '', c.leitweg_id));
  return caja.childNodes.length ? caja : null;
}

// Lo que licita con un ritmo conocido: la próxima vez que se espera.
function bloqueProximo(d) {
  const items = d.relicitaciones || [];
  if (!items.length) return null;
  const el = bloqueAnalitica('Was als Nächstes kommen dürfte',
    'Was sie regelmäßig ausschreibt, und wann es wieder so weit ist', 'ficha-proximo');
  const mes = (f) => MESES_CORTOS[Number(f.slice(5, 7)) - 1];
  plegable(el, items.map((r) => {
    const [a1, a2] = [r.desde.slice(0, 4), r.hasta.slice(0, 4)];
    const ya = r.retrasada || r.abierta;
    return filaContrato({
      id: r.id, objeto: r.objeto, cerca: ya,
      fecha: a1 === a2 ? [`${mes(r.desde)}–${mes(r.hasta)}`, a1]
        : [`${mes(r.desde)}–${mes(r.hasta)}`, `${a1}–${a2.slice(2)}`],
      partes: [r.motivo],
      pildora: pildora(r.retrasada ? 'überfällig' : r.abierta ? 'jetzt fällig'
        : `Zuverlässigkeit ${ETIQUETA_CONFIANZA[r.confianza] || r.confianza}`, { clase: `renueva ${ya ? 'cambia' : 'espera'}` }),
    });
  }), { tope: 4 });
  return el;
}

function bloqueProveedor(d, ambito) {
  const p = d.proveedor;
  if (!p.resueltos && !p.en_marcha.length) return null;
  const el = bloqueAnalitica('Wenn neu vergeben wird', 'Bleibt sie beim selben Unternehmen oder wechselt sie?',
    'ficha-renueva');
  if (p.resueltos) {
    titular(el, `${fmtEntero(p.repite)} von ${fmtEntero(p.resueltos)}`,
      p.resueltos === 1 ? 'Neuvergabe an dasselbe Unternehmen' : 'Neuvergaben an dasselbe Unternehmen');
    if (p.repite && p.repite < p.resueltos) {
      el.appendChild(barraApilada([
        { nombre: 'Bleibt', valor: p.repite, clase: 'serie-1' },
        { nombre: 'Wechselt', valor: p.resueltos - p.repite, clase: 'serie-gris' }]));
    }
  }
  listaRenovaciones(el, [[p.parejas.filter((x) => x.repite), ['gleicher Anbieter', 'sigue']],
    [p.parejas.filter((x) => !x.repite), ['Anbieterwechsel', 'cambia']],
    [p.en_marcha, ['noch ohne Zuschlag', 'espera']]], ambito, false);
  metodoSucesiones(el);
  return el;
}

function bloqueComoCompra(d) {
  const c = d.como_compra;
  const filas = [];
  if (c.duraciones >= MINIMO_MEDIANA_FICHA) {
    filas.push(['Laufzeit der Verträge', plural(c.duracion_mediana, 'Monat', 'Monate')]);
  }
  if (c.recorridos >= MINIMO_MEDIANA_FICHA) {
    filas.push(['Von der Veröffentlichung bis zum Zuschlag', plural(c.dias_adjudicar, 'Tag', 'Tage')]);
  }
  if (c.lotes_sabidos) {
    filas.push(['Teilt in Lose auf', `${fmtEntero(c.con_lotes)} von ${fmtEntero(c.lotes_sabidos)}`]);
  }
  if (!filas.length && !c.procedimientos.length) return null;
  const el = bloqueAnalitica('Wie sie einkauft',
    'Mit welcher Verfahrensart, wie lange die Verträge laufen und wie schnell sie entscheidet', 'ficha-compra');
  const tope = Math.max(1, ...c.procedimientos.map((x) => x.expedientes));
  for (const x of c.procedimientos) {
    el.appendChild(filaBarra(x.procedimiento, 100 * x.expedientes / tope, `${x.pct} %`,
      { apilada: true, detalle: plural(x.expedientes, 'Vorgang', 'Vorgänge'),
        filas: [{ valor: plural(x.expedientes, 'Vorgang', 'Vorgänge'), nombre: `${x.pct} %` }],
        pista: pistaVer(x.expedientes),
        alPulsar: () => irADesglose({
          origen: 'organismo', bloque: 'procedimiento', clave: x.procedimiento,
          nombre: d.organo, titulo: 'Wie sie einkauft', elemento: x.procedimiento }) }));
  }
  if (filas.length) tablaEscueta(el, filas);
  nota(metodo(el), `Ein Median braucht mindestens ${MINIMO_MEDIANA_FICHA} Vorgänge. Die Tage bis zum ` +
    'Zuschlag werden wie in der Auswertung gemessen, anhand des veröffentlichten ' +
    'Statuswechsels. Bei den Losen zählen nur Vorgänge, deren Bekanntmachung dazu etwas sagt.');
  return el;
}

function bloqueConsultas(d) {
  const abiertas = d.como_compra.consultas_abiertas;
  if (!abiertas.length) return null;
  const el = bloqueAnalitica('Offene Markterkundungen',
    'Das früheste Signal: Sie fragt den Markt, bevor sie ausschreibt', 'ficha-consultas');
  plegable(el, abiertas.map((x) => filaContrato({ id: x.id, objeto: x.objeto, fecha: x.fecha })));
  return el;
}

function bloqueQueDecide(d) {
  const { criterios: cr, competencia: cp } = d;
  if (!cr.mezcla.suficiente && !cp.sabidos) return null;
  const el = bloqueAnalitica('Was entscheidet',
    'Wie stark der Preis zählt und wie viele Unternehmen bieten', 'ficha-decide');
  if (cr.mezcla.suficiente) {
    titular(el, `${Math.round(cr.mezcla.precio)} %`,
      `zählt der Preis, Durchschnitt aus ${plural(cr.mezcla.expedientes, 'Ausschreibung', 'Ausschreibungen')}`);
    el.appendChild(barraApilada([
      { nombre: 'Preis', valor: cr.mezcla.precio, clase: 'serie-1' },
      { nombre: 'Qualität', valor: cr.mezcla.tecnico_auto, clase: 'tono-2' },
      { nombre: 'Wertungsspielraum', valor: cr.mezcla.subjetivo, clase: 'tono-3' },
    ], { soloPct: true }));
  }
  const filas = [];
  if (cp.mediana_ofertas !== null) {
    filas.push(['Angebote pro Vorgang (Median)', fmtDecimal(cp.mediana_ofertas,
      Number.isInteger(cp.mediana_ofertas) ? 0 : 1)]);
  }
  if (cp.sabidos) {
    filas.push(['Nur ein Angebot', `${fmtEntero(cp.oferta_unica)} von ${fmtEntero(cp.sabidos)}`]);
  }
  if (cp.comparables_precio) {
    filas.push(['Es gewinnt nicht das billigste Angebot',
      `${fmtEntero(cp.gana_tecnica)} von ${fmtEntero(cp.comparables_precio)}`]);
  }
  if (cr.mezcla.suficiente) {
    filas.push(['Nur der Preis entscheidet',
      `${fmtEntero(cr.solo_precio)} von ${fmtEntero(cr.sabidos)}`]);
  }
  if (filas.length) tablaEscueta(el, filas);
  return el;
}

// Histórico de bajas por tipo de servicio (ver `radar/bajas.py`): lo que rebaja este
// organismo en cada temática, con el mercado de esa temática al lado.
function bloqueBajas(d) {
  const b = d.bajas;
  const filas = b ? [b.total, ...b.por_categoria].filter((f) => f.mediana !== null) : [];
  if (!filas.length) return null;
  const el = bloqueAnalitica('Preisabschläge nach Leistungsart',
    'Wie weit unter dem geschätzten Auftragswert sie zuschlägt, verglichen mit dem Markt', 'ficha-bajas',
    { alcance: 'Gesamte IT' });
  conAyuda(el.querySelector('h3'), AYUDA_BAJA);
  el.appendChild(leyendaFrente('diese Vergabestelle'));
  const tope = Math.max(1, ...filas.flatMap((f) => [f.mediana, f.mercado ?? 0]));
  for (const f of filas) {
    el.appendChild(filaFrente({ nombre: f.nombre, suyo: f.mediana, mercado: f.mercado, tope,
      detalle: plural(f.comparables, 'Auftrag', 'Aufträge'), formato: porcentaje,
      quien: 'diese Vergabestelle' }));
  }
  nota(metodo(el), 'Preisabschlag = wie weit der Zuschlag unter dem geschätzten Auftragswert liegt, im ' +
    `Median. Es braucht mindestens ${b.minimo} Aufträge; Leistungsarten mit weniger fehlen. ` +
    'Ein Vorgang zählt bei jeder Leistungsart, zu der er gehört. Ausgelassen sind Zuschläge ' +
    'genau zum Schätzwert oder darüber, Abschläge über 50 % (meist Einheitspreise) und ' +
    'Bekanntmachungen mit mehreren Losen, die nicht zu jedem Los einen Wert nennen. Gilt ' +
    'immer für die gesamte IT, egal welcher Bereich oben gewählt ist.');
  return el;
}

function bloqueExpedientes(d, ambito) {
  if (!d.anteriores.length) return null;
  const el = aTodoAncho(bloqueAnalitica('Frühere Vorgänge',
    'Was nicht mehr läuft, vom neuesten zum ältesten', 'ficha-expedientes'));
  plegable(el, d.anteriores.map((x) => filaContrato({
    id: x.id, objeto: x.objeto, fecha: x.fecha_publicacion || ['—', 'ohne Datum'],
    partes: [x.adjudicatario && empresasBreves(x.adjudicatario, ambito), x.procedimiento],
    pildora: x.adjudicatario ? null : pildora('kein Auftragnehmer veröffentlicht', { clase: 'renueva espera' }),
    cifra: fmtImporte(x.importe_adjudicacion || x.importe_sin_iva || x.valor_estimado || x.importe),
  })), { tope: 8 });
  if (d.anteriores_total > d.anteriores.length) {
    nota(el, `Dazu ${plural(d.anteriores_total - d.anteriores.length, 'älterer Vorgang', 'ältere Vorgänge')}.`);
  }
  return el;
}

function pintarFichaOrganismo(cont, d, ambito) {
  const cto = d.contacto || {};
  $('vista-sub').textContent = [
    cto.nivel_admin || '',
    cto.organo_padre && cto.organo_padre !== d.organo ? cto.organo_padre : '',
    d.nifs.length ? `Register-Nr. ${d.nifs.join(', ')}` : '',
    d.comunidades.join(', '),
    `Bereich: ${d.ambito}`,
  ].filter(Boolean).join(' · ');
  const c = d.cifras;
  const comp = d.competencia;
  const periodo = !d.desde ? '' : d.desde === d.hasta ? `, ${d.desde}` : `, seit ${d.desde}`;
  for (const parte of [
    pintarTitulares(d.titulares, FRASES_FICHA, 'ficha-'),
    cifrasFicha([
      { etiqueta: 'Vorgänge', valor: fmtEntero(c.expedientes),
        pie: `${fmtEntero(c.abiertos)} laufend · ${fmtEntero(c.adjudicados)} vergeben` },
      { etiqueta: 'Auftragswert (Median)', valor: fmtImporteCorto(c.importe_mediano),
        pie: 'je Vorgang der höchste veröffentlichte Wert' },
      c.baja_comparables >= MINIMO_MEDIANA_FICHA && {
        etiqueta: 'Preisabschlag (Median)', valor: porcentaje(c.baja_mediana),
        pie: d.baja_mercado !== null ? `im Markt ${porcentaje(d.baja_mercado)}`
          : `aus ${fmtEntero(c.baja_comparables)} vergleichbaren Zuschlägen`,
        frente: d.baja_mercado !== null
          ? { suyo: c.baja_mediana, mercado: d.baja_mercado } : null },
      comp.sabidos >= MINIMO_MEDIANA_FICHA && {
        etiqueta: 'Nur ein Angebot',
        valor: `${Math.round(100 * comp.oferta_unica / comp.sabidos)} %`,
        pie: `${fmtEntero(comp.oferta_unica)} von ${fmtEntero(comp.sabidos)} Zuschlägen` },
      c.plazo_expedientes >= MINIMO_MEDIANA_FICHA && {
        etiqueta: 'Angebotsfrist', valor: plural(c.plazo_mediano, 'Tag', 'Tage'), pie: 'im Median' },
    ]),
    tiraContacto(d),
  ]) {
    if (parte) cont.appendChild(parte);
  }

  if (d.abiertos.length) {
    const abiertos = bloqueAnalitica('Was gerade läuft', 'Wofür kannst du heute ein Angebot abgeben?',
      'ficha-abiertos');
    plegable(abiertos, d.abiertos.map((it) => tarjeta(it)), { clase: 'lista' });
    cont.appendChild(abiertos);
  }

  const meses = bloqueAnalitica('Wann sie veröffentlicht',
    `In welchen Monaten schreibt sie aus? Nach dem Monat der ersten Veröffentlichung${
      d.desde && d.desde !== d.hasta ? `, ${d.desde} bis ${d.hasta}` : periodo}`);
  meses.appendChild(columnas(d.meses.map((m) => ({
    etiqueta: MESES_CORTOS[m.mes - 1], valor: m.expedientes,
    alPulsar: m.expedientes ? () => irADesglose({
      origen: 'organismo', bloque: 'meses', clave: String(m.mes).padStart(2, '0'),
      nombre: d.organo, titulo: 'Wann sie veröffentlicht', elemento: MESES_LARGOS[m.mes - 1] }) : null,
    pista: d.desde !== d.hasta ? `${pistaVer(m.expedientes)}, nach Jahren` : pistaVer(m.expedientes),
  })), { serie: 'Vorgänge', etiquetarTodo: true }));

  const gana = bloqueAnalitica('Wer hier gewinnt', 'Wer bekommt die Zuschläge, und wie oft?',
    'ficha-gana');
  const { empresas, distintas } = d.adjudicatarios;
  if (!empresas.length) {
    nota(gana, 'Kein Zuschlag mit genanntem Auftragnehmer.');
  } else {
    ranking(gana, empresas.map((e) => ({
      nombre: nombreEmpresa(e.empresa), titulo: empresaConAlias(e), parte: e.contratos,
      detalle: fmtImporteCorto(e.importe), valor: fmtEntero(e.contratos),
      filas: [{ valor: plural(e.contratos, 'Auftrag', 'Aufträge') },
              { valor: fmtImporteCorto(e.importe), nombre: 'insgesamt' }],
      alPulsar: () => abrirFicha('competidor', e.empresa, ambito) })));
    if (distintas > empresas.length) {
      nota(gana, `Insgesamt ${fmtEntero(distintas)} verschiedene Unternehmen.`);
    }
  }
  nota(metodo(gana), 'Als Vergabestelle zählt, wer zeichnet, so wie es die Quelle veröffentlicht: Dieselbe ' +
    'Behörde kann mehrfach vorkommen, einmal je zeichnender Stelle.');

  const partners = bloquePartnersOrgano(d);
  if (partners) cont.appendChild(partners);

  // En mosaico, como el detalle de la Analítica: dos columnas sin los huecos de las filas.
  cont.appendChild(mosaico([
    meses, bloqueProximo(d),
    gana, bloqueVencen(d, ambito, 'Welche Verträge enden und wer sie gerade hat'),
    bloqueConsultas(d), bloqueProveedor(d, ambito),
    bloqueQueDecide(d), bloqueComoCompra(d), bloqueBajas(d),
    bloqueExpedientes(d, ambito),
  ]));
}

// --- Desglose: de una barra a sus expedientes ----------------------------------------
//
// Cada columna, baldosa, celda o barra de un gráfico lleva a los expedientes que cuenta,
// en una pantalla propia y con «Volver» al gráfico, a la misma altura. La lista la arma el
// servidor con la MISMA función que el gráfico (`radar/desglose.py`): el número de arriba es
// el del tooltip que se acaba de ver, no uno parecido. Por eso no se manda a la Bandeja:
// no sabe filtrar por mes, tramo, CPV ni empresa, y con una temática no tiene esas fichas.

const LIMITE_DESGLOSE = 100;

// De dónde se viene: qué pestaña queda resaltada y cómo se llama en la cabecera. Las
// fichas se llaman como su órgano o su empresa.
const ORIGENES_DESGLOSE = {
  analitica: { padre: 'analitica', nombre: 'Auswertung' },
  organismo: { padre: 'organismos' },
  competidor: { padre: 'adjudicatarios' },
  vencimientos: { padre: 'vencimientos', nombre: 'Vertragsenden' },
};

// Cómo se lee cada `unidad`: [una, varias].
const NOMBRE_UNIDAD = { expedientes: ['Vorgang', 'Vorgänge'], contratos: ['Vertrag', 'Verträge'],
                        consultas: ['Markterkundung', 'Markterkundungen'],
                        renovaciones: ['Neuvergabe', 'Neuvergaben'] };

// `d`: { origen, bloque, clave, nombre?, titulo (del gráfico), elemento (lo pulsado),
// unidad? ('expedientes'), periodo? }. El ámbito y el rango los pone el sitio de origen,
// que es el que ha pintado el número: con otros, la lista no cuadraría con él.
function irADesglose(d) {
  let ambito = '';
  let desde = '';
  let periodo = d.periodo || '';
  if (d.origen === 'analitica') {
    ambito = ambitoAnalitica;
    const rango = rangosAnalitica().find((r) => r.clave === rangoAnalitica);
    desde = rango.desde;
    if (d.periodo === undefined) periodo = rango.etiqueta;
  } else if (d.origen === 'vencimientos') {
    ambito = conPais(paisVencimiento, perfilVencimiento ? `perfil:${perfilVencimiento}` : '');
  } else if (fichaActual) {
    ambito = fichaActual.ambito;
  }
  const origen = ORIGENES_DESGLOSE[d.origen];
  mostrarVista('desglose', { ficha: {
    tipo: 'desglose', nombre: `${d.titulo} · ${d.elemento}`, ambito, padre: origen.padre,
    desglose: { origen: d.origen, bloque: d.bloque, clave: String(d.clave),
                nombre: d.nombre || '', desde },
    textos: { de: origen.nombre || d.nombre, titulo: d.titulo, elemento: d.elemento,
              unidad: d.unidad || 'expedientes', periodo },
  } });
}

// La cifra que mete a cada expediente en lo pulsado, que no siempre es la de su tarjeta: el
// importe de un tramo es el MAYOR publicado del expediente, y la tarjeta enseña el del
// último anuncio.
function textoDato(x) {
  if (!x) return '';
  if (x.unidad === 'eur') {
    return `${x.texto}: ${fmtImporte(x.valor)}` + (x.fecha ? ` · ${fmtFecha(x.fecha)}` : '');
  }
  if (x.unidad === 'pct') return `${fmtDecimal(x.valor)} % ${x.texto}`;
  if (x.unidad === 'dias') {
    return `${fmtEntero(x.valor)} ${x.valor === 1 ? x.texto.replace(/^Tage/, 'Tag') : x.texto}`;
  }
  if (x.fecha) return `${x.texto} am ${fmtFecha(x.fecha)}`;
  return x.texto || '';
}

function textoGrupo(g) {
  if (/^\d{4}$/.test(g.clave)) return `aus ${g.clave}`;
  if (g.clave === 'dentro') return 'auf der Karte und in den Balken nach Wert';
  if (g.clave === 'fuera') return 'über 50 Mio. € (nur in den Balken nach Anzahl)';
  return g.titulo || g.clave;
}

let pasadaDesglose = 0;
let desgloseCargados = 0;
let desgloseGrupo;

async function cargarDesglose(mas = false) {
  const f = fichaActual;
  if (!f || f.tipo !== 'desglose') return;
  const x = f.desglose;
  const t = f.textos;
  const pasada = mas ? pasadaDesglose : ++pasadaDesglose;
  const cont = $('lista-desglose');
  $('vista-titulo').textContent = t.elemento.charAt(0).toUpperCase() + t.elemento.slice(1);
  $('vista-sub').textContent = [`${t.de} › ${t.titulo}`, t.periodo].filter(Boolean).join(' · ');
  if (!mas) {
    desgloseCargados = 0;
    desgloseGrupo = undefined;
    $('desglose-resumen').textContent = '';
    $('desglose-mas').hidden = true;
  }
  const carga = mas ? null : empezarCarga('lista-desglose', esMercado(f.ambito)
    ? 'Wird gesucht … beim ersten Mal dauert ein Thema ein paar Sekunden' : 'Wird gesucht …',
    { tipo: 'lista' });
  const p = ponerAmbito(new URLSearchParams({
    origen: x.origen, bloque: x.bloque, clave: x.clave,
    offset: desgloseCargados, limite: LIMITE_DESGLOSE,
  }), f.ambito);
  if (x.nombre) p.set('nombre', x.nombre);
  if (x.desde) p.set('desde', x.desde);
  let d;
  try {
    d = await pedirJSON('/api/desglose?' + p);
  } catch {
    if (pasada === pasadaDesglose && (!carga || carga.terminar())) {
      cont.appendChild(crear('p', 'vacio', 'Die Liste konnte nicht geladen werden.'));
    }
    return;
  }
  if (pasada !== pasadaDesglose || (carga && !carga.terminar())) return;
  tooltip().hidden = true;
  if (d.error) {
    cont.appendChild(crear('p', 'vacio', d.error));
    return;
  }
  if (!mas) {
    $('vista-sub').textContent = [`${t.de} › ${t.titulo}`, `Bereich: ${d.ambito}`, t.periodo]
      .filter(Boolean).join(' · ');
    pintarResumenDesglose(d, t);
    if (!d.items.length) cont.appendChild(crear('p', 'vacio', 'Hier ist nichts mehr: Die Datenbank hat sich geändert, seit die Grafik gezeichnet wurde.'));
  }
  const titulos = Object.fromEntries(d.grupos.map((g) => [g.clave, g]));
  for (const it of d.items) {
    if (it.grupo !== desgloseGrupo) {
      desgloseGrupo = it.grupo;
      const g = titulos[it.grupo];
      if (g && g.titulo) {
        const cab = crear('h4', 'desglose-grupo', g.titulo);
        cab.appendChild(crear('span', 'desglose-grupo-n', fmtEntero(g.total)));
        cont.appendChild(cab);
      }
    }
    pintarItemDesglose(cont, it, f.ambito);
  }
  desgloseCargados += d.items.length;
  $('desglose-mas').hidden = !d.hay_mas;
}

function pintarResumenDesglose(d, t) {
  const r = $('desglose-resumen');
  r.textContent = '';
  r.appendChild(crear('strong', '', fmtEntero(d.total)));
  r.appendChild(document.createTextNode(
    ` ${(NOMBRE_UNIDAD[t.unidad] || NOMBRE_UNIDAD.expedientes)[d.total === 1 ? 0 : 1]}`));
  if (d.grupos.length > 1) {
    r.appendChild(document.createTextNode(
      ': ' + d.grupos.map((g) => `${fmtEntero(g.total)} ${textoGrupo(g)}`).join(', ')));
  }
  r.appendChild(document.createTextNode('.'));
}

// Cada cosa con su tarjeta de siempre: la de la Bandeja, la de Vencimientos (con
// «Beobachten») o la fila de una renovación, con el contrato de antes y el de ahora.
function pintarItemDesglose(cont, it, ambito) {
  if (it.forma === 'pareja') {
    let lista = cont.lastElementChild;
    if (!lista || !lista.classList.contains('contratos')) {
      lista = crear('div', 'contratos');
      cont.appendChild(lista);
    }
    const estado = it.repite === null ? ['noch ohne Zuschlag', 'espera']
      : it.repite ? ['gleicher Anbieter', 'sigue'] : ['Anbieterwechsel', 'cambia'];
    lista.appendChild(filaRenovacion(it, estado, ambito, true));
    return;
  }
  const el = it.forma === 'prospecto' ? tarjetaProspecto(it, tipoProspecto(it)) : tarjeta(it);
  const texto = it.forma === 'prospecto' ? '' : textoDato(it.dato);
  if (texto) {
    const detalle = it.dato.detalle;
    const pista = detalle
      ? `geschätzt ${fmtImporte(detalle.presupuesto)} → Zuschlag ${fmtImporte(detalle.adjudicado)}`
      : 'Deshalb gehört der Vorgang zu dem, was du in der Grafik angeklickt hast';
    el.querySelector('.meta').prepend(pildora(texto, { clase: 'dato-desglose', titulo: pista }));
  }
  cont.appendChild(el);
}

$('desglose-mas').addEventListener('click', () => cargarDesglose(true));
