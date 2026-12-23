'use strict';

// --- Términos de búsqueda --------------------------------------------------

// Las listas de términos se editan como texto, una por línea: es lo más simple sin
// saber JSON, y el orden no importa.
const CAMPOS_TERMINOS = [
  ['terminos_fuertes', 'Eindeutige Begriffe',
   'reichen allein für einen Treffer (Phishing, DMARC, Awareness-Plattform …)'],
  ['terminos_debiles', 'Mehrdeutige Begriffe',
   'zählen nur zusammen mit dem Kontext unten (Schulung, Sensibilisier …)'],
  ['contexto_requerido', 'Erforderlicher Kontext',
   'was bestätigt, dass es um Sicherheit geht (IT-Sicherheit, Ransomware …)'],
  ['excluir', 'Ausschlüsse',
   'stechen alles andere (Cybermobbing, Wachdienst …)'],
  ['terminos_consulta', 'Wonach in den Nachbarländern gesucht wird',
   'TED, TenderNed und USP filtern auf dem eigenen Server; keine allgemeinen Wörter'],
  ['cpv_prefijos', 'CPV-Codes',
   'geben Punkte, nehmen aber nie allein auf'],
];

let perfilesOriginales = null;

// --- Búsqueda automática y avisos -------------------------------------------
//
// Al final de «Términos de búsqueda». Lo guarda el servidor, que es quien busca, y lo
// lee la ventana de macOS antes de poner un aviso.

function pintarAutomatica(d) {
  $('auto-intervalo').value = String(d.intervalo_min);
  $('auto-avisos').checked = Boolean(d.avisos);
  $('auto-sonido').checked = Boolean(d.sonido);
  $('auto-sonido').disabled = !d.avisos;
  const partes = [];
  if (d.ultima_iniciada) partes.push(`Letzter Abruf: ${fmtFechaHora(d.ultima_iniciada)}.`);
  if (!d.intervalo_min) {
    partes.push('Kein automatischer Abruf: nur beim Öffnen der App, mit „Jetzt suchen“ und mit der morgendlichen Aufgabe, falls du sie eingerichtet hast.');
  } else if (d.proxima) {
    partes.push(`Nächster: gegen ${new Date(d.proxima).toLocaleTimeString(LOC, { hour: '2-digit', minute: '2-digit' })} Uhr.`);
  } else if (!d.activa) {
    // Sin planificador: `start.command` de una versión vieja o RADAR_SIN_AUTOMATICA.
    partes.push('Auf diesem Server läuft kein automatischer Abruf.');
  }
  if (!ventanaNativa() && d.avisos) {
    partes.push('Mitteilungen mit Ton kommen von der Mac-App, im Browser gibt es keine.');
  }
  $('auto-cuando').textContent = partes.join(' ');
}

async function cargarAutomatica() {
  try {
    pintarAutomatica(await pedirJSON('/api/preferencias'));
  } catch {
    $('auto-cuando').textContent = 'Der Stand des automatischen Abrufs konnte nicht gelesen werden.';
  }
}

async function guardarAutomatica(cambio) {
  $('auto-aviso').textContent = '';
  let r, d;
  try {
    r = await fetch('/api/preferencias', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(cambio),
    });
    d = await r.json();
  } catch {
    $('auto-aviso').textContent = 'Speichern nicht möglich.';
    return;
  }
  if (!r.ok) {
    $('auto-aviso').textContent = d.error || 'Speichern nicht möglich.';
    return;
  }
  pintarAutomatica(d);
  // El aviso de «guardado» va y viene: lo que importa es lo que dice la línea de arriba.
  $('auto-aviso').textContent = 'Gespeichert.';
  setTimeout(() => { $('auto-aviso').textContent = ''; }, 2500);
}

async function cargarAjustes() {
  cargarAutomatica();
  const carga = empezarCarga('lista-perfiles');
  let d;
  try {
    d = await (await fetch('/api/perfiles')).json();
  } catch {
    if (carga.terminar()) {
      $('lista-perfiles').innerHTML =
        '<p class="vacio">Die Suchbegriffe konnten nicht geladen werden.</p>';
    }
    return;
  }
  if (!carga.terminar()) return;

  perfilesOriginales = JSON.parse(JSON.stringify(d.perfiles));
  pintarAvisoEquipo(d.equipo_pendiente);

  $('consejos').innerHTML = '<ul>' + [
    '<b>Nutze Wortstämme, keine ganzen Wörter.</b> „sensibilisier“ deckt Sensibilisierung, sensibilisieren und Sensibilisierungsmaßnahme ab.',
    '<b>Deutsch schreibt zusammen, und ein Begriff greift nur am Wortanfang.</b> „sicherheit“ findet dank Bindestrich „IT-Sicherheit“, aber nicht „Informationssicherheit“; „schulung“ findet „Schulungskonzept“, aber nicht „Mitarbeiterschulung“. Solche Komposita einzeln eintragen.',
    '<b>Begriffe aus mehreren Wörtern doppelt eintragen,</b> mit Leerzeichen und mit Bindestrich: „social engineering“ findet „Social-Engineering“ nicht.',
    '<b>Umlaute und ß sind egal.</b> „Maßnahmen“ = „Massnahmen“ und „Prüfung“ = „Prufung“. Nur die Schreibweise mit e („Pruefung“) zählt als eigenes Wort.',
    '<b>Leerzeichen zählen.</b> „bsi “ mit Leerzeichen am Ende sucht das Kürzel als ganzes Wort; ohne Leerzeichen ist es ein Wortstamm.',
    '<b>Lass die Tippfehler drin.</b> „phising“ mit einem s steht so in veröffentlichten Unterlagen. Und Englisch bleibt englisch: „Awareness“ und „Phishing“ werden nicht übersetzt.',
    '<b>Klick auf „Vorschau“, bevor du speicherst.</b> Sie sagt dir, wie viele Ausschreibungen mit den neuen Begriffen dazukommen und wegfallen.',
  ].map((t) => `<li>${t}</li>`).join('') + '</ul>';

  const cont = $('lista-perfiles');
  cont.innerHTML = '';
  d.perfiles.forEach((p, i) => {
    const caja = document.createElement('section');
    caja.className = 'perfil-caja';
    caja.dataset.indice = i;
    caja.innerHTML = `
      <header>
        <h3></h3>
        <label class="check"><input type="checkbox" data-campo="activo" ${p.activo ? 'checked' : ''}> aktiv</label>
        <span class="campo-num">Mindestwert
          <input type="number" data-campo="importe_minimo" min="0" step="1000"
                 placeholder="kein Mindestwert"> €</span>
      </header>
      <div class="campos">
        ${CAMPOS_TERMINOS.map(([clave, titulo, ayuda]) => `
          <div class="campo-term">
            <label><b>${titulo}</b><br>${ayuda}</label>
            <textarea data-campo="${clave}" spellcheck="false"></textarea>
          </div>`).join('')}
      </div>`;
    // Lo que escribe cada uno —y lo que llega en los términos del equipo— va por el DOM y
    // no dentro de la plantilla: un término con «</textarea>» o «<» rompería el HTML.
    caja.querySelector('h3').textContent = p.nombre;
    caja.querySelector('[data-campo="importe_minimo"]').value = p.importe_minimo ?? '';
    for (const [clave] of CAMPOS_TERMINOS) {
      caja.querySelector(`textarea[data-campo="${clave}"]`).value = (p[clave] || []).join('\n');
    }
    cont.appendChild(caja);
  });
  $('previsualizacion').hidden = true;
  $('ajustes-aviso').textContent = '';
}

// La lista de términos del equipo llega con cada versión. Si no habías tocado los tuyos
// se aplica sola; si los habías cambiado, se pregunta aquí: ver qué cambiaría, usarla o
// quedarte con los tuyos (ver radar/perfiles_equipo.py).
function pintarAvisoEquipo(pendiente) {
  const caja = $('aviso-equipo');
  caja.hidden = !pendiente;
  if (!pendiente) return;
  caja.innerHTML = `
    <p><strong>Es gibt neue Suchbegriffe vom Team.</strong> Sie wurden nicht von selbst
      übernommen, weil du deine geändert hast. Wenn du sie verwendest, bleiben deine gesichert in
      <code>suchprofile.vorherige.json</code>.</p>
    <div class="botones">
      <button class="boton-sec" data-accion="previsualizar">Vorschau</button>
      <button class="boton-pri" data-accion="aplicar">Team-Suchprofil verwenden</button>
      <button class="boton-sec" data-accion="descartar">Meine behalten</button>
    </div>
    <div class="resultado" hidden></div>`;
  caja.querySelectorAll('button').forEach((b) =>
    b.addEventListener('click', () => decidirEquipo(b.dataset.accion)));
}

const fraseCambio = (d) => `${plural(d.entran, 'kommt', 'kommen')} dazu, ` +
  `${plural(d.salen, 'fällt', 'fallen')} weg`;

async function decidirEquipo(accion) {
  const caja = $('aviso-equipo');
  const resultado = caja.querySelector('.resultado');
  caja.querySelectorAll('button').forEach((b) => { b.disabled = true; });
  resultado.hidden = false;
  resultado.textContent = accion === 'descartar' ? 'Wird gespeichert …'
    : 'Wird über alle geladenen Daten berechnet …';
  let r, d;
  try {
    r = await fetch('/api/perfiles-equipo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ accion }),
    });
    d = await r.json();
  } catch {
    d = { error: 'Der Radar ist nicht erreichbar.' };
  } finally {
    caja.querySelectorAll('button').forEach((b) => { b.disabled = false; });
  }
  if (!r || !r.ok) {
    resultado.textContent = d.error || 'Das hat nicht geklappt.';
    return;
  }
  if (accion === 'previsualizar') {
    resultado.innerHTML =
      `Mit dem Team-Suchprofil wären es statt <strong>${d.antes.toLocaleString(LOC)}</strong> ` +
      `<strong>${d.despues.toLocaleString(LOC)}</strong> Treffer ` +
      `(${fraseCambio(d)}).`;
    return;
  }
  if (accion === 'aplicar') {
    await cargarAjustes();
    $('ajustes-aviso').textContent = d.pendiente
      ? 'Team-Suchprofil gespeichert · gilt, sobald der laufende Abruf fertig ist'
      : `Team-Suchprofil übernommen · ${d.coincidencias.toLocaleString(LOC)} Treffer`;
    await cargarResumen();
    await cargarLista();
    return;
  }
  caja.hidden = true;
}

// --- Términos que quizá faltan ------------------------------------------------
//
// Añadir solo escribe el término en su caja, como si lo hubieras tecleado: quien decide es
// «Speichern & anwenden», y antes se puede ver qué cambiaría.

async function cargarSugerencias() {
  const cont = $('lista-sugerencias');
  const btn = $('buscar-sugerencias');
  btn.disabled = true;
  cont.textContent = '';
  cont.appendChild(crear('p', 'pista', 'Wird mit dem verglichen, was draußen bleibt … etwa zehn Sekunden.'));
  let d;
  try {
    const r = await fetch('/api/sugerencias-terminos');
    d = await r.json();
  } catch {
    d = { error: 'Der Radar ist nicht erreichbar.' };
  } finally {
    btn.disabled = false;
  }
  cont.textContent = '';
  if (d.error) {
    cont.appendChild(crear('p', 'pista', d.error));
    return;
  }
  if (!d.perfiles.length) {
    cont.appendChild(crear('p', 'pista', 'Kein Vorschlag: Außerhalb des Posteingangs gibt es nichts Ähnliches.'));
    return;
  }
  for (const p of d.perfiles) {
    cont.appendChild(crear('h4', '', p.perfil));
    for (const s of p.sugerencias) cont.appendChild(pintarSugerencia(p.perfil, s));
  }
}

function pintarSugerencia(perfil, s) {
  const el = crear('div', 'sugerencia');
  el.appendChild(crear('p', 'sugerencia-terminos', s.terminos.map((t) => `„${t}“`).join(' · ')));
  const n = (v) => plural(v, 'Vorgang', 'Vorgänge');
  el.appendChild(crear('p', 'pista', `Bringt ${n(s.entran)}, ${s.entran === 1 ? 'den' : 'die'} du heute nicht siehst · ` +
    (s.tipo === 'variante' ? `andere Schreibweisen von „${s.origen}“`
      : `kommt in ${plural(s.dentro, 'deiner Treffer', 'deiner Treffer')} vor`)));

  const lista = crear('ul');
  for (const e of s.ejemplos) {
    const li = crear('li');
    li.append(enlaceObjeto(recortar(e.objeto, 110), e.id), crear('p', 'pista',
      [e.organo, e.importe_referencia ? fmtImporteCorto(e.importe_referencia) : '',
        fmtFecha(e.fecha_publicacion)].filter(Boolean).join(' · ')));
    lista.appendChild(li);
  }
  el.appendChild(lista);

  const botones = crear('div', 'botones');
  const boton = (texto, alPulsar) => {
    const b = crear('button', 'boton-sec', texto);
    b.type = 'button';
    b.addEventListener('click', alPulsar);
    botones.appendChild(b);
  };
  const anadir = (campo, donde) => {
    anadirTerminos(perfil, campo, s.terminos);
    el.textContent = '';
    el.appendChild(crear('p', 'pista', `Eingetragen unter „${donde}“: ${s.terminos.join(', ')}. ` +
      'Es fehlt noch „Speichern & anwenden“.'));
  };
  boton('Hinzufügen', () => anadir('terminos_fuertes', 'Eindeutige Begriffe'));
  if (s.entran_ambiguo) {
    boton(`Als mehrdeutig hinzufügen (${s.entran_ambiguo})`,
      () => anadir('terminos_debiles', 'Mehrdeutige Begriffe'));
  }
  boton('Passt nicht', async () => {
    try {
      const r = await fetch('/api/sugerencias-terminos', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ perfil, terminos: s.terminos }),
      });
      if (!r.ok) throw new Error();
      el.remove();
    } catch {
      $('ajustes-aviso').textContent = 'Es konnte nicht gespeichert werden, dass der Vorschlag nicht passt.';
    }
  });
  el.appendChild(botones);
  return el;
}

function anadirTerminos(perfil, campo, terminos) {
  const i = perfilesOriginales.findIndex((p) => p.nombre === perfil);
  const area = $('lista-perfiles').querySelector(
    `.perfil-caja[data-indice="${i}"] textarea[data-campo="${campo}"]`);
  const lineas = area.value.split('\n').filter((l) => l.trim() !== '');
  area.value = [...lineas, ...terminos.filter((t) => !lineas.includes(t))].join('\n');
}

function leerAjustes() {
  // Los espacios de los extremos NO se recortan: hay términos que los llevan a
  // propósito para casar una palabra suelta. «bsi » con espacio busca la sigla BSI;
  // recortado a «bsi» es una raíz y casa también en «bsig». (Nunca en medio de una
  // palabra, porque el matcher ancla a principio de palabra: ver `patron()`.) Solo se
  // descartan las líneas vacías y el retorno de carro.
  const lineas = (t) => t
    .split('\n')
    .map((s) => s.replace(/\r/g, ''))
    .filter((s) => s.trim() !== '');
  return [...$('lista-perfiles').querySelectorAll('.perfil-caja')].map((caja) => {
    const original = perfilesOriginales[Number(caja.dataset.indice)];
    // Se parte del original para no perder campos que la pantalla no muestra
    // (fuentes, bundesland) en lugar de reescribir el perfil desde cero.
    const p = { ...original };
    p.activo = caja.querySelector('[data-campo="activo"]').checked;
    const imp = caja.querySelector('[data-campo="importe_minimo"]').value.trim();
    p.importe_minimo = imp === '' ? null : Number(imp);
    for (const [clave] of CAMPOS_TERMINOS) {
      p[clave] = lineas(caja.querySelector(`[data-campo="${clave}"]`).value);
    }
    return p;
  });
}

function avisoDeAlcance(perfiles) {
  // Las fuentes de los vecinos filtran en su servidor: un término nuevo en
  // terminos_consulta o un CPV nuevo no trae nada de allí hasta volver a preguntarles. La
  // fuente principal no filtra.
  const cambiado = perfiles.some((p, i) => {
    const o = perfilesOriginales[i] || {};
    return JSON.stringify(p.terminos_consulta || []) !== JSON.stringify(o.terminos_consulta || [])
        || JSON.stringify(p.cpv_prefijos || []) !== JSON.stringify(o.cpv_prefijos || []);
  });
  return cambiado;
}

async function previsualizarAjustes() {
  const perfiles = leerAjustes();
  const caja = $('previsualizacion');
  const btn = $('previsualizar');
  // Recorrer todo lo descargado tarda un par de segundos: sin este aviso parece
  // que el botón no ha hecho nada.
  caja.hidden = false;
  caja.textContent = 'Wird über alle geladenen Daten berechnet …';
  btn.disabled = true;
  let r, d;
  try {
    r = await fetch('/api/perfiles', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ perfiles, previsualizar: true }),
    });
    d = await r.json();
  } finally {
    btn.disabled = false;
  }
  if (!r.ok) {
    caja.innerHTML = `<strong>Speichern nicht möglich:</strong> ${d.error}`;
    return;
  }
  const lista = (titulo, items) => items.length
    ? `<h4>${titulo}</h4><ul>${items.map((x) =>
        `<li>${(x.objeto || '').slice(0, 95)} — ${x.organo || ''}</li>`).join('')}</ul>`
    : '';
  const avisos = (d.avisos || []).length
    ? `<h4>Zu beachten</h4><ul>${
        d.avisos.map((a) => `<li>${a}</li>`).join('')}</ul>`
    : '';
  caja.innerHTML =
    `Statt <strong>${d.antes.toLocaleString(LOC)}</strong> wären es ` +
    `<strong>${d.despues.toLocaleString(LOC)}</strong> Treffer ` +
    `(${fraseCambio(d)}).` +
    avisos +
    lista('Beispiele für neu aufgenommene', d.muestra_entran) +
    lista('Beispiele für wegfallende', d.muestra_salen);
}

async function guardarAjustes() {
  const perfiles = leerAjustes();
  const hayQueRebuscar = avisoDeAlcance(perfiles);
  const r = await fetch('/api/perfiles', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ perfiles }),
  });
  const d = await r.json();
  if (!r.ok) {
    $('ajustes-aviso').textContent = d.error;
    return;
  }
  // Con una búsqueda en marcha el servidor guarda pero no reevalúa: lo hace la propia
  // búsqueda al terminar, con estos términos (ver `/api/perfiles`).
  $('ajustes-aviso').textContent = d.pendiente
    ? 'Gespeichert · gilt, sobald der laufende Abruf fertig ist'
    : `Gespeichert · ${d.coincidencias.toLocaleString(LOC)} Treffer`;
  perfilesOriginales = JSON.parse(JSON.stringify(perfiles));
  await cargarResumen();
  // Y la lista, no solo los contadores: «Speichern & anwenden» acaba de reevaluar todo lo
  // descargado, así que la bandeja de detrás es la de los términos viejos. Antes había
  // que cambiar de pestaña y tocar un filtro para verla al día.
  await cargarLista();

  if (hayQueRebuscar) {
    const caja = $('previsualizacion');
    caja.hidden = false;
    // Sin botón: el TED alemán no pasa por «Jetzt suchen» (`FUENTES_POR_DEFECTO` en
    // pipeline.py), las de los vecinos se dan cuenta solas (la huella de su cursor), y
    // volver a pedir un año a la fuente principal, que no filtra, no traería nada nuevo.
    caja.innerHTML =
      '<strong>Du hast geändert, wonach in den Nachbarländern gesucht wird.</strong> Für den ' +
      'Bekanntmachungsservice gilt die Änderung schon, denn dort wird alles geladen und hier ' +
      'gefiltert. Für Österreich, die Schweiz und die Niederlande holt der nächste Abruf die ' +
      'letzten zwei Jahre mit den neuen Begriffen noch einmal; das dauert ein paar Minuten. ' +
      'Wenn du TED zusätzlich für Deutschland nutzt, frag es im Terminal neu ab: ' +
      '<code>python3 radar.py ingest --fuente ted --reiniciar-cursor --dias 365</code>';
  }
}
