'use strict';

const POR_PAGINA = 100;
let offset = 0;
let ultimoTotal = 0;
let ultimoTotalSinFiltros = 0;
// Las de «Fragliche Passung», al final de la Bandeja: cuántas hay con los filtros de ahora
// (van contadas en `ultimoTotal`) y cuántas se han pedido ya.
let dudosasTotal = 0;
let dudosasOffset = 0;

const $ = (id) => document.getElementById(id);

// El formato de números, fechas e importes de toda la interfaz.
const LOC = 'de-DE';

const eur = new Intl.NumberFormat(LOC, {
  style: 'currency', currency: 'EUR', maximumFractionDigits: 0,
});

function fmtImporte(v) {
  return (v === null || v === undefined) ? 'kein Wert angegeben' : eur.format(v);
}

function fmtFecha(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (isNaN(d)) return iso.slice(0, 10);
  // Numérica y no con el mes abreviado: es la forma alemana de siempre, y ocupa menos.
  return d.toLocaleDateString(LOC, { day: '2-digit', month: '2-digit', year: 'numeric' });
}

// --- Ayuda al pasar el ratón -----------------------------------------------
//
// La baja («Preisabschlag») sale en el panel, las fichas y la Analítica. Un solo texto para
// todos los sitios, para que no digan cosas distintas. Se mide contra el valor estimado: en
// Alemania no se publica un presupuesto de licitación.
const AYUDA_BAJA = 'Preisabschlag: wie weit der Zuschlag unter dem geschätzten Auftragswert ' +
  'liegt. 15 % Abschlag heißt: Zuschlag zu 85 % des geschätzten Werts. Angegeben ist der ' +
  'Median: Bei der Hälfte der Aufträge war der Abschlag höher, bei der anderen Hälfte ' +
  'niedriger.';

// Subrayado punteado y cursor de ayuda: lo que avisa de que hay explicación. Va en la
// etiqueta y no en el botón entero, que sigue siendo un botón.
function conAyuda(el, texto) {
  el.title = texto;
  el.classList.add('con-ayuda');
  return el;
}

// Las etiquetas que hablan de bajas («Preisabschlag (Median)», «Medianer Abschlag»,
// «Preisabschläge von…») llevan la ayuda. Así las tablas y las cifras clave no tienen que
// saber qué fila la necesita.
function ayudaSiBaja(el, texto) {
  return /\b(?:preis)?abschl[aä]g/i.test(texto || '') ? conAyuda(el, AYUDA_BAJA) : el;
}

// --- Etiquetas de valores internos --------------------------------------------
//
// Lo que manda el servidor son claves (viajan en las consultas y se comparan en SQL); aquí
// se dice cómo se lee cada una cuando se pinta tal cual.
const ETIQUETA_REVISION = {
  nuevo: 'ungeprüft',
  vista: 'gesehen',
  siguiendo: 'beobachtet',
  presentada: 'abgegeben',
  descartado: 'verworfen',
};
const ETIQUETA_CONFIANZA = { alta: 'hoch', media: 'mittel', baja: 'niedrig' };
const ETIQUETA_FUENTE = {
  oeffentlichevergabe: 'Bekanntmachungsservice',
  'oeffentlichevergabe:markterkundung': 'Markterkundung',
  ted: 'TED',
  'ted:nachbarn': 'TED',
  tenderned: 'TenderNed',
  usp: 'USP',
};

// --- Países ----------------------------------------------------------------
//
// Los mismos que `radar/paises.py` (lo comprueba un test). «Land» es el país y
// «Bundesland» lo de dentro de Alemania: por eso los desplegables dicen «Alle Länder» y
// «Alle Bundesländer».
const PAISES = { DE: 'Deutschland', AT: 'Österreich', CH: 'Schweiz', NL: 'Niederlande' };
const nombrePais = (clave) => PAISES[clave] || clave || '';
// La bandera son las dos letras del código en «indicadores regionales».
const bandera = (clave) => (/^[A-Z]{2}$/.test(clave || '')
  ? String.fromCodePoint(...[...clave].map((l) => 0x1F1E6 + l.charCodeAt(0) - 65)) : '');
const paisConBandera = (clave) => `${bandera(clave)} ${nombrePais(clave)}`.trim();

// Todos los desplegables de país menos el de la Bandeja, que lleva sus cifras y lo llena
// `cargarResumen`.
function llenarPaises() {
  for (const sel of document.querySelectorAll('select.selector-land')) {
    sel.add(new Option('Alle Länder', ''));
    for (const clave of Object.keys(PAISES)) sel.add(new Option(paisConBandera(clave), clave));
  }
}

// Con un país que no es Alemania no hay Bundesland que elegir: se vacía y se apaga, que si
// no la combinación daría una lista vacía sin decir por qué.
function ajustarBundesland(idLand, idBundesland) {
  const land = $(idLand).value;
  const fuera = Boolean(land) && land !== 'DE';
  if (fuera) $(idBundesland).value = '';
  $(idBundesland).disabled = fuera;
}

// --- Aviso de carga --------------------------------------------------------

// Con histórico en la base, algunas consultas recorren cientos de miles de filas y
// la pestaña tarda en pintarse. Antes no se avisaba de nada y, peor, el contenedor
// se vaciaba DESPUÉS de recibir los datos: durante esos segundos seguía en pantalla
// el contenido de la pestaña anterior y la aplicación parecía congelada.
//
// Tres detalles son los que hacen que el aviso ayude en vez de estorbar:
//   - el contenedor se vacía ANTES de pedir los datos, no después;
//   - el aviso no se pinta hasta pasados 150 ms, para que una consulta rápida no
//     provoque un parpadeo;
//   - cada contenedor lleva número de pasada, y la respuesta que llega tarde
//     —porque ya se ha cambiado de pestaña o de ventana— se descarta en lugar de
//     pintarse encima de lo que se está mirando.
const RETARDO_CARGANDO = 150;
const pasadas = new Map();

function pintarEsqueleto(cont, texto, tipo) {
  cont.textContent = '';
  if (tipo === 'lista') {
    const caja = document.createElement('div');
    caja.className = 'esqueleto-lista';
    for (let i = 0; i < 5; i++) {
      const t = document.createElement('div');
      t.className = 'esqueleto-tarjeta';
      t.innerHTML = '<div class="esqueleto-linea"></div>' +
        '<div class="esqueleto-linea esqueleto-corta"></div>';
      caja.appendChild(t);
    }
    cont.appendChild(caja);
    return;
  }
  if (tipo === 'analitica') {
    const caja = document.createElement('div');
    caja.className = 'esqueleto-analitica';
    caja.innerHTML =
      '<div class="esqueleto-kpis">' +
        '<div class="esqueleto-kpi"></div>'.repeat(5) +
      '</div>' +
      '<div class="esqueleto-bloque"></div>' +
      '<div class="esqueleto-bloque"></div>';
    const p = document.createElement('p');
    p.className = 'pista esqueleto-txt';
    p.textContent = texto;
    caja.appendChild(p);
    cont.appendChild(caja);
    return;
  }
  const p = document.createElement('p');
  p.className = 'cargando';
  p.textContent = texto;
  cont.appendChild(p);
}

function empezarCarga(idContenedor, texto = 'Wird geladen …', { tipo = '' } = {}) {
  const cont = $(idContenedor);
  const pasada = (pasadas.get(idContenedor) || 0) + 1;
  pasadas.set(idContenedor, pasada);

  cont.innerHTML = '';
  cont.setAttribute('aria-busy', 'true');
  const temporizador = setTimeout(() => {
    if (pasadas.get(idContenedor) === pasada) {
      pintarEsqueleto(cont, texto, tipo);
    }
  }, RETARDO_CARGANDO);

  // `terminar()` devuelve false si esta carga ya está pisada por otra posterior:
  // quien llama tiene que abandonar sin pintar.
  return {
    terminar() {
      clearTimeout(temporizador);
      if (pasadas.get(idContenedor) !== pasada) return false;
      cont.removeAttribute('aria-busy');
      cont.innerHTML = '';
      return true;
    },
  };
}

let soloNovedades = false;
let cierranEnDias = '';
// El otro filtro que solo pone un contador: «sin vencer» deja fuera lo vencido.
let sinVencidas = '';
let kpiActivo = 'en_plazo';
// El filtro que pone una cifra de «Qué tengo de verdad hoy» (Analítica): `{ etiqueta,
// params }`. No tiene control propio en la barra de filtros, así que se dice en «Filtrando
// por» con su botón para quitarlo.
let filtroAnalitica = null;

// Cada contador de la cabecera y el filtro que aplica. Tiene que coincidir con lo
// que calcula consultas.resumen() o el número volvería a no cuadrar con la lista.
// «nicht abgelaufen» no cuenta lo de plazo vencido: con ello decía 412 donde quedaban 101
// que todavía se podían mirar. Se llamaba «coincidencias», y la lista de debajo decía «15 de
// 412 coincidencias»: la misma palabra para dos cifras. «Treffer» es ahora solo el total, el
// de «alle anzeigen». Lo que sigues ya no tiene contador aquí: tiene su vista.
const KPIS = [
  { clave: 'en_plazo', etiqueta: 'laufend', filtro: { vivas: '1' } },
  { clave: 'cierran_7_dias', etiqueta: 'Frist ≤ 7 Tage', clase: 'urgente',
    filtro: { vivas: '1', cierran_en_dias: '7' } },
  { clave: 'sin_vencer', etiqueta: 'nicht abgelaufen',
    filtro: { vivas: '0', sin_vencidas: '1' } },
  { clave: 'sin_revisar', etiqueta: 'ungeprüft', filtro: { vivas: '0', estado: 'nuevo' } },
];

function fmtFechaHora(iso) {
  if (!iso) return '—';
  const d = new Date(iso);
  if (isNaN(d)) return iso.slice(0, 16).replace('T', ' ');
  return d.toLocaleString(LOC, {
    day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit',
  });
}

// «heute um 03:00 Uhr», «gestern um 20:02 Uhr», «am 24. Dez. um 02:10 Uhr»: para lo que
// acaba de pasar, que con la fecha entera obliga a pensar qué día es hoy. De lo que solo
// se sabe el día, sin hora.
function fmtCuando(iso, ahora = new Date()) {
  const soloDia = /^\d{4}-\d{2}-\d{2}$/.test(iso || '');
  const d = new Date(soloDia ? `${iso}T00:00` : iso);
  if (!iso || isNaN(d)) return '';
  const medianoche = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate());
  // Redondeado: el día del cambio de hora tiene 23 o 25 horas.
  const dias = Math.round((medianoche(ahora) - medianoche(d)) / 864e5);
  const fecha = { day: 'numeric', month: 'short' };
  if (d.getFullYear() !== ahora.getFullYear()) fecha.year = 'numeric';
  const dia = dias === 0 ? 'heute' : dias === 1 ? 'gestern'
    : 'am ' + d.toLocaleDateString('de-DE', fecha);
  if (soloDia) return dia;
  const hora = d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
  return `${dia} um ${hora} Uhr`;
}

// "57 von 668 Treffern" en lugar de "57 Ausschreibungen": responde solo a la pregunta
// de por qué no salen todas. Aparte de `cargarLista` porque el triaje en su sitio
// (`aplicarTriajeEnListas`) lo rehace sin volver a pedir la lista.
function pintarContador() {
  const totalTxt = ultimoTotal.toLocaleString(LOC);
  $('contador').textContent = ultimoTotal === ultimoTotalSinFiltros
    ? `${totalTxt} Treffer`
    : `${totalTxt} von ${ultimoTotalSinFiltros.toLocaleString(LOC)} Treffern`;
  if (!dudosasTotal) return;
  // Van plegadas al final: sin decirlo aquí, la cifra no cuadraría con lo que se ve.
  $('contador').appendChild(document.createTextNode(', davon '));
  const b = crear('button', 'quitar-filtros', `${dudosasTotal.toLocaleString(LOC)} mit fraglicher Passung`);
  b.type = 'button';
  b.title = 'Am Ende der Liste zeigen';
  b.addEventListener('click', verDudosas);
  $('contador').appendChild(b);
}

function filtros() {
  return {
    q: $('q').value.trim(),
    perfil: $('perfil').value,
    estado: $('estado').value,
    land: $('land').value,
    bundesland: $('bundesland').value,
    importe_min: $('importe_min').value,
    orden: $('orden').value,
    vivas: $('vivas').checked ? '1' : '0',
    novedades: soloNovedades ? '1' : '',
    cierran_en_dias: cierranEnDias,
    sin_vencidas: sinVencidas,
    con_plazo: $('con-plazo').checked ? '1' : '',
    ...valoresMasFiltros(),
    ...(filtroAnalitica ? filtroAnalitica.params : {}),
  };
}
