'use strict';

// --- Resumen de lo nuevo ------------------------------------------------------
//
// Lo mismo en tres sitios —la pantalla de arranque, el aviso de la cabecera cuando una
// búsqueda termina por detrás y la pestaña «Überblick»— y con la misma consulta
// (`consultas.resumen_novedades`), para que no puedan dar cifras distintas.

// Los dos primeros cuentan lo que ha ENTRADO en el radar; los tres de calendario, lo
// PUBLICADO en ese plazo. La etiqueta larga es la que lo dice.
const PERIODOS = [
  { clave: 'busqueda', etiqueta: 'Letzter Abruf' },
  { clave: 'visita', etiqueta: 'Seit dem letzten Mal' },
  { clave: 'semana', etiqueta: 'Letzte 7 Tage' },
  { clave: 'mes', etiqueta: 'Letzte 30 Tage' },
  { clave: 'trimestre', etiqueta: 'Letzte 90 Tage' },
];
let periodoResumen = 'busqueda';

// Lo que contestó GitHub en el paso 1 del arranque. La pestaña lo reutiliza para su pie
// en lugar de volver a preguntar.
let infoVersion = null;

function cuantas(n) {
  return n === 1 ? '1 neue Ausschreibung' : `${n.toLocaleString(LOC)} neue Ausschreibungen`;
}

function sinV(version) {
  return String(version || '').replace(/^v/i, '');
}

// En qué versión estás y si es la última. `n` es lo de /api/novedades al abrir (puede no
// estar); `infoVersion`, lo que dijo GitHub.
function textoVersion(n) {
  const actual = sinV((infoVersion && infoVersion.version_actual) ||
                      (n && (n.hasta || n.version)));
  if (!actual) return '';
  // La que corre es más nueva que la última de GitHub: una versión montada desde la copia
  // de trabajo antes de publicarla. Decir «es la última publicada» sería mentir.
  const publicada = infoVersion && !infoVersion.error && sinV(infoVersion.version_nueva);
  if (publicada && publicada !== actual && !infoVersion.hay_nueva) {
    return `Version ${actual}, noch nicht auf GitHub veröffentlicht (dort ist ${publicada} die neueste).`;
  }
  if (n && n.actualizada) return `Version ${actual}: gerade installiert und auf dem neuesten Stand.`;
  if (!infoVersion) return `Version ${actual}.`;
  if (infoVersion.error) {
    return `Version ${actual}. Ob es eine neuere gibt, ließ sich nicht prüfen: ` +
      `${infoVersion.error}`;
  }
  if (infoVersion.hay_nueva) {
    return `Version ${actual}. Die neuere Version ${sinV(infoVersion.version_nueva)} konnte ` +
      'nicht installiert werden; beim nächsten Öffnen der App wird es erneut versucht.';
  }
  return `Version ${actual} · auf dem neuesten Stand (auf GitHub geprüft).`;
}

// De cuándo es lo que se cuenta, en una línea.
function cuandoResumen(r) {
  if (r.periodo === 'busqueda') {
    if (!r.busqueda) return '';
    const que = r.busqueda.primera_carga ? 'aus dem Laden der Historie' : 'aus dem Abruf';
    return `${que} vom ${fmtFechaHora(r.busqueda.terminada)}`;
  }
  if (r.periodo === 'visita') {
    return r.desde ? `seit deinem letzten Besuch am ${fmtFechaHora(r.desde)}` : 'seit dem letzten Mal';
  }
  return `veröffentlicht seit dem ${fmtFecha(r.desde)}`;
}

function textoFallos(r) {
  const fallos = (r.busqueda && r.busqueda.fallos) || [];
  if (!fallos.length) return '';
  const cortadas = fallos.filter((f) => (f.error || '').startsWith('atascada'));
  const nombres = [...new Set(fallos.map((f) => f.nombre || f.fuente))].join(', ');
  return (cortadas.length
    ? `Der Abruf wurde abgebrochen, weil er zu lange stillstand (${nombres}).`
    : `Nicht jede Quelle hat richtig geantwortet (${nombres}).`) +
    ' Was fehlt, holt der nächste Abruf nach.';
}

// Lo último que había de cada fuente. Sin esto, una búsqueda en la que no ha entrado nada
// parece que no se ha hecho.
function publicacionDe(r) {
  return (r.busqueda && r.busqueda.publicacion) || [];
}

function bloquePublicacion(r) {
  const fuentes = publicacionDe(r);
  if (!fuentes.length) return null;
  const caja = crear('div', 'resumen-publicacion');
  // Al servicio alemán se le pide todo; a las demás fuentes, solo lo nuestro: su última
  // fecha no dice cuándo publicaron por última vez, y hay que contarlo.
  const conFiltro = fuentes.some((f) => f.filtrada)
    ? ' (außerhalb Deutschlands nur IT und deine Suchbegriffe)' : '';
  caja.appendChild(crear('p', 'pista', (fuentes.some((f) => f.nueva)
    ? 'Neueste Bekanntmachung je Quelle'
    : 'Seit dem vorigen Abruf ist nichts dazugekommen. Neueste Bekanntmachung je Quelle') +
    `${conFiltro}:`));
  const ul = crear('ul', 'resumen-fuentes');
  for (const f of fuentes) {
    const li = crear('li');
    li.append(crear('span', '', f.nombre), crear('span', '', fmtCuando(f.publicado)));
    ul.appendChild(li);
  }
  caja.appendChild(ul);
  return caja;
}

// El bloque con las cifras. `compacto` es para la pantalla de arranque, donde no cabe
// más que lo esencial; la pestaña añade debajo la lista de expedientes.
function bloqueResumen(r, { compacto = false } = {}) {
  const caja = document.createElement('div');
  caja.className = compacto ? 'resumen compacto' : 'resumen';

  const total = document.createElement('p');
  total.className = 'resumen-total';
  if (r.sin_datos) {
    total.textContent = r.periodo === 'busqueda'
      ? 'Bisher ist kein Abruf verzeichnet.'
      : 'Bisher ist kein früherer Besuch verzeichnet.';
    caja.appendChild(total);
    const p = document.createElement('p');
    p.className = 'pista';
    p.textContent = r.periodo === 'busqueda'
      ? 'Sobald der nächste fertig ist, erscheint er hier.'
      : 'Ab dem nächsten Öffnen siehst du hier, was in der Zwischenzeit dazugekommen ist.';
    caja.appendChild(p);
    return caja;
  }
  const n = document.createElement('strong');
  n.textContent = r.total ? cuantas(r.total) : 'Keine neuen Ausschreibungen';
  total.appendChild(n);
  caja.appendChild(total);

  const cuando = cuandoResumen(r);
  if (cuando) {
    const p = document.createElement('p');
    p.className = 'pista resumen-cuando';
    p.textContent = cuando + (r.total ? ', in deinem Posteingang:' : '.');
    caja.appendChild(p);
  }
  // Con algo al lado se lee mejor: «12 diese Woche» dice poco si no se sabe si es mucho.
  if (r.anterior) {
    caja.appendChild(crear('p', 'pista resumen-cuando',
      `Im selben Zeitraum vor einem Jahr: ${r.anterior.total.toLocaleString(LOC)}.`));
  }

  if (r.total) {
    const ul = document.createElement('ul');
    ul.className = 'resumen-perfiles';
    for (const pf of r.por_perfil) {
      const li = document.createElement('li');
      if (!pf.total) li.className = 'cero';
      const nom = document.createElement('span');
      nom.textContent = pf.perfil;
      const cif = document.createElement('strong');
      cif.textContent = pf.total.toLocaleString(LOC);
      li.append(nom, cif);
      ul.appendChild(li);
    }
    caja.appendChild(ul);
  }

  const temas = (r.por_tematica || []).filter((t) => t.total);
  const pt = document.createElement('p');
  pt.className = 'pista resumen-temas';
  pt.textContent = temas.length
    ? 'Unter „Weitere Ausschreibungen“: ' +
      temas.map((t) => `${t.nombre} ${t.total.toLocaleString(LOC)}`).join(' · ')
    : 'Nichts Neues in den IT-Themen unter „Weitere Ausschreibungen“.';
  caja.appendChild(pt);

  const publicacion = bloquePublicacion(r);
  if (publicacion) caja.appendChild(publicacion);

  const fallos = textoFallos(r);
  if (fallos) {
    const pf = document.createElement('p');
    pf.className = 'resumen-fallos';
    pf.textContent = fallos;
    caja.appendChild(pf);
  }
  return caja;
}

// La búsqueda ha terminado con la aplicación abierta: se dice arriba qué ha traído.
async function avisarBusquedaTerminada() {
  let r;
  try {
    r = await pedirJSON('/api/resumen-novedades?periodo=busqueda');
  } catch {
    return;
  }
  if (!r || r.error || r.sin_datos) return;
  $('terminada-titulo').textContent = r.total
    ? `Abruf fertig: ${cuantas(r.total)}`
    : 'Abruf fertig: keine neuen Ausschreibungen in deinem Posteingang';
  const perfiles = r.por_perfil.filter((p) => p.total)
    .map((p) => `${p.perfil} ${p.total.toLocaleString(LOC)}`).join(' · ');
  const temas = (r.por_tematica || []).some((t) => t.total);
  let detalle = perfiles;
  if (temas) {
    detalle += (detalle ? '; auch' : 'Auch') +
      ' unter „Weitere Ausschreibungen“ gibt es Neues';
  }
  if (detalle) detalle += '.';
  // Sin nada nuevo, por qué: la fuente principal sigue como estaba.
  const principal = publicacionDe(r).find((f) => f.fuente === 'oeffentlichevergabe');
  if (!detalle && principal && !principal.nueva) {
    detalle = `Neueste Bekanntmachung im ${principal.nombre}: ${fmtCuando(principal.publicado)}.`;
  }
  $('terminada-detalle').textContent = [detalle, textoFallos(r)].filter(Boolean).join(' ');
  $('busqueda-terminada').hidden = false;
  avisarAdjudicaciones();
}

// La ventana de «letzter Abruf», en la barra lateral: el resumen que salió al abrir, que
// después de «Weiter» no se podía volver a ver. Se pide cada vez, y si está abierta
// cuando termina otra búsqueda se repinta (ver `trasLaBusqueda`): nunca enseña una vieja.
async function pintarVentanaBusqueda() {
  const partes = [];
  try {
    const r = await pedirJSON('/api/resumen-novedades?periodo=busqueda');
    if (r.error) throw new Error(r.error);
    partes.push(bloqueResumen(r, { compacto: true }));
    if (vigilando) {
      partes.push(crear('p', 'pista',
        'Gerade läuft ein neuer Abruf. Sobald er fertig ist, steht hier, was er gebracht hat.'));
    }
  } catch {
    partes.push(crear('p', 'vacio', 'Der Überblick konnte nicht geladen werden.'));
  }
  $('ventana-busqueda-cuerpo').replaceChildren(...partes);
}

async function abrirVentanaBusqueda() {
  if (enArranque) return;
  await pintarVentanaBusqueda();
  $('ventana-busqueda').hidden = false;
  $('ventana-busqueda-cerrar').focus();
}

function cerrarVentanaBusqueda() {
  $('ventana-busqueda').hidden = true;
  $('ultima-busqueda').focus();
}

function pintarPeriodos() {
  const cont = $('resumen-periodos');
  cont.textContent = '';
  for (const per of PERIODOS) {
    const b = document.createElement('button');
    b.className = 'ventana' + (per.clave === periodoResumen ? ' activa' : '');
    const t = document.createElement('div');
    t.className = 't';
    t.textContent = per.etiqueta;
    b.appendChild(t);
    b.addEventListener('click', () => {
      periodoResumen = per.clave;
      cargarResumenVista();
    });
    cont.appendChild(b);
  }
}

async function cargarResumenVista() {
  pintarPeriodos();
  $('resumen-lista').textContent = '';
  const carga = empezarCarga('resumen-cuerpo');
  let r;
  try {
    r = await pedirJSON('/api/resumen-novedades?periodo=' + periodoResumen);
  } catch {
    if (carga.terminar()) {
      $('resumen-cuerpo').innerHTML = '<p class="vacio">Der Überblick konnte nicht geladen werden.</p>';
    }
    return;
  }
  if (!carga.terminar()) return;
  if (r.error) {
    const p = document.createElement('p');
    p.className = 'vacio';
    p.textContent = r.error;
    $('resumen-cuerpo').appendChild(p);
    return;
  }
  $('resumen-cuerpo').appendChild(bloqueResumen(r));

  const frag = document.createDocumentFragment();
  for (const it of r.items || []) frag.appendChild(tarjeta(it));
  $('resumen-lista').appendChild(frag);
  if (r.total > (r.items || []).length) {
    const p = document.createElement('p');
    p.className = 'pista';
    p.textContent = `Gezeigt werden die ${r.items.length} neuesten von ${r.total.toLocaleString(LOC)}; ` +
      'der Rest liegt im Posteingang.';
    $('resumen-lista').appendChild(p);
  }
  pintarVersionPie();
}

// La versión, también aquí: es lo otro que se enseña al abrir, y quien entró sin esperar
// no lo ha visto. Una sola pregunta a GitHub por sesión.
async function pintarVersionPie() {
  if (!infoVersion) {
    try {
      infoVersion = await pedirJSON('/api/actualizacion');
    } catch { /* sin respuesta se dice solo la versión */ }
  }
  $('resumen-version').textContent = textoVersion(novedadesArranque);
}
