'use strict';

// --- Otras licitaciones ----------------------------------------------------
//
// Lo que el radar descarga y no casa con ningún perfil. Es casi toda la base, así que
// arranca acotado —solo lo abierto— y se ordena por temáticas, que son chips de
// selección múltiple: ninguno elegido es «todas».
//
// La primera vez, sin nada guardado, arranca con las temáticas IT marcadas y no con
// todas: con todas, nueve de cada diez fichas son «Resto» y la pestaña se abría con agua
// y protectoras de animales (11.030 abiertas contra 1.217 de IT en la base real). Quien
// quiera el resto lo marca, o desmarca todas.

const TEMAS_OTRAS = 'temas-otras';
let otrasOffset = 0;
let otrasTotal = 0;

function pintarContadorOtras() {
  const total = otrasTotal.toLocaleString(LOC);
  const partes = [];
  if (otrasTemas.size) partes.push([...otrasTemas].map(nombreTema).join(' + '));
  if ($('otras-vivas').checked) partes.push('nur laufende');
  if ($('otras-descartadas').checked) partes.push('verworfene');
  $('otras-contador').textContent =
    `${total} ${otrasTotal === 1 ? 'Ausschreibung' : 'Ausschreibungen'} außerhalb deiner Suchprofile` +
    (partes.length ? ` · ${partes.join(' · ')}` : '');
}
let otrasTemas = new Set();
let otrasTemasDeFabrica = true;
try {
  const guardado = localStorage.getItem(TEMAS_OTRAS);
  if (guardado !== null) {
    otrasTemas = new Set(JSON.parse(guardado));
    otrasTemasDeFabrica = false;
  }
} catch { /* sin almacén se abre con las de fábrica, las IT */ }

// Los chips se crean una vez y luego solo cambian su cifra y su estado. Rehacerlos en
// cada carga movería el foco de quien está navegando con el teclado.
function pintarChipsTemas() {
  const cont = $('otras-temas');
  const todos = [...TEMAS.categorias, ...(TEMAS.resto ? [TEMAS.resto] : [])];
  if (otrasTemasDeFabrica && TEMAS.categorias.length) {
    otrasTemas = new Set(TEMAS.categorias.map((c) => c.clave));
    otrasTemasDeFabrica = false;
  }
  cont.textContent = '';
  for (const c of todos) {
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'chip-tema' + (c.clave === (TEMAS.resto || {}).clave ? ' resto' : '');
    b.dataset.tema = c.clave;
    b.setAttribute('aria-pressed', otrasTemas.has(c.clave) ? 'true' : 'false');
    const t = document.createElement('span');
    t.textContent = c.nombre;
    const n = document.createElement('span');
    n.className = 'n';
    b.append(t, n);
    b.addEventListener('click', () => {
      if (otrasTemas.has(c.clave)) otrasTemas.delete(c.clave);
      else otrasTemas.add(c.clave);
      b.setAttribute('aria-pressed', otrasTemas.has(c.clave) ? 'true' : 'false');
      try {
        localStorage.setItem(TEMAS_OTRAS, JSON.stringify([...otrasTemas]));
      } catch { /* sin almacén, la elección dura lo que la ventana */ }
      cargarOtras();
    });
    cont.appendChild(b);
  }
  // Quitar lo elegido que ya no existe: una temática renombrada en una versión nueva
  // dejaría un filtro invisible que nadie puede desmarcar.
  for (const clave of [...otrasTemas]) {
    if (!todos.some((c) => c.clave === clave)) otrasTemas.delete(clave);
  }
}

function cifrasChips(porCategoria) {
  for (const b of $('otras-temas').querySelectorAll('.chip-tema')) {
    const n = porCategoria ? (porCategoria[b.dataset.tema] || 0) : null;
    b.querySelector('.n').textContent = n === null ? '' : n.toLocaleString(LOC);
  }
}

function queryOtras(extra = {}) {
  const p = new URLSearchParams({
    q: $('otras-q').value.trim(),
    categorias: [...otrasTemas].join(','),
    land: $('otras-land').value,
    bundesland: $('otras-bundesland').value,
    tipo: $('otras-tipo').value,
    importe_min: $('otras-importe').value,
    orden: $('otras-orden').value,
    vivas: $('otras-vivas').checked ? '1' : '0',
    estado: $('otras-descartadas').checked ? 'descartado' : '',
    ...extra,
  });
  for (const [k, v] of [...p.entries()]) if (!v) p.delete(k);
  return p.toString();
}

let cargandoMasOtras = false;

async function cargarOtras(reset = true) {
  ajustarBundesland('otras-land', 'otras-bundesland');
  // Ver `cargandoMas`: lo mismo para «Mehr laden» de esta pestaña.
  if (!reset && cargandoMasOtras) return;
  const carga = reset
    ? empezarCarga('otras-lista', $('otras-vivas').checked
        ? 'Wird geladen …'
        : 'Wird geladen … Mit den abgeschlossenen sind es Hunderttausende, das kann ein paar Sekunden dauern',
      { tipo: 'lista' })
    : null;
  const pasada = pasadas.get('otras-lista');
  if (reset) otrasOffset = 0;
  else cargandoMasOtras = true;

  let d;
  try {
    const r = await fetch('/api/otras?' + queryOtras({ limite: POR_PAGINA, offset: otrasOffset }));
    d = await r.json();
  } catch {
    if (carga ? carga.terminar() : pasadas.get('otras-lista') === pasada) {
      $('otras-contador').textContent = 'Die Liste konnte nicht geladen werden.';
    }
    return;
  } finally {
    if (!reset) cargandoMasOtras = false;
  }
  if (carga ? !carga.terminar() : pasadas.get('otras-lista') !== pasada) return;

  if (d.error) {
    $('otras-contador').textContent = d.error;
    $('otras-mas').hidden = true;
    return;
  }

  // Sin cifra cuando el servidor no las ha calculado —con las cerradas y sin búsqueda
  // serían ocho segundos solo para esto—, en vez de enseñar ceros que no lo son.
  if (reset) cifrasChips(d.por_categoria);

  const aviso = $('otras-aviso');
  aviso.hidden = !d.clasificacion_pendiente;
  aviso.textContent = d.clasificacion_pendiente
    ? 'Die Themen werden beim nächsten Abruf zum ersten Mal berechnet; das dauert etwa eine ' +
      'Minute. Bis dahin findet der Themenfilter möglicherweise nichts.'
    : '';

  const frag = document.createDocumentFragment();
  for (const it of d.items) frag.appendChild(tarjeta(it));
  $('otras-lista').appendChild(frag);

  otrasTotal = d.total;
  pintarContadorOtras();

  $('otras-vacio').hidden = d.total !== 0;
  if (d.total === 0) {
    $('otras-vacio').textContent = $('otras-vivas').checked
      ? 'Nichts Laufendes mit diesen Filtern. Schalte „Nur laufende“ aus, um mehr zu sehen.'
      : 'Nichts mit diesen Filtern.';
  }
  otrasOffset += d.items.length;
  $('otras-mas').hidden = otrasOffset >= d.total;
}
