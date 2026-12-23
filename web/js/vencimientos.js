'use strict';

// --- Vencimientos ----------------------------------------------------------

let mesesVencimiento = 6;
let perfilVencimiento = '';
let paisVencimiento = '';
// El orden elegido, entre una apertura y otra. De fábrica, lo que mejor encaja primero.
const ORDEN_VENCIMIENTOS = 'orden-vencimientos';

// --- Siguiendo -----------------------------------------------------------------
//
// Lo que sigues y lo presentado, en tres grupos. Las de los dos primeros son tarjetas de la
// Bandeja: abren la misma ficha, y «ganó X» ya sale cuando el expediente está adjudicado.
// El tercero son los contratos que sigues desde Vencimientos, con su tarjeta de allí.
async function cargarSiguiendo() {
  const carga = empezarCarga('siguiendo-en-plazo');
  $('siguiendo-vencidas').textContent = '';
  $('siguiendo-vencimientos').textContent = '';
  $('siguiendo-n-plazo').textContent = '';
  $('siguiendo-n-vencidas').textContent = '';
  $('siguiendo-n-vencimientos').textContent = '';
  let d;
  try {
    d = await pedirJSON('/api/siguiendo');
  } catch {
    if (carga.terminar()) {
      $('siguiendo-en-plazo').innerHTML = '<p class="vacio">Konnte nicht geladen werden.</p>';
    }
    return;
  }
  if (!carga.terminar()) return;
  pintarGrupoSiguiendo('siguiendo-en-plazo', 'siguiendo-n-plazo', d.en_plazo,
    'Nichts von dem, was du beobachtest, hat gerade eine laufende Frist.', false);
  pintarGrupoSiguiendo('siguiendo-vencidas', 'siguiendo-n-vencidas', d.vencidas,
    'Von dem, was du beobachtest, ist noch nichts abgelaufen.', true);
  const contratos = d.vencimientos || [];
  $('siguiendo-n-vencimientos').textContent =
    contratos.length ? contratos.length.toLocaleString(LOC) : '';
  const lista = $('siguiendo-vencimientos');
  if (!contratos.length) {
    lista.appendChild(crear('p', 'vacio',
      'Keine Verträge. Klick bei „Vertragsenden“ auf „Beobachten“, um einen hierher zu holen.'));
  }
  for (const it of contratos) lista.appendChild(tarjetaProspecto(it, tipoProspecto(it)));
}

// El apartado de una tarjeta de prospección suelta, por sus días: lo que hace falta en
// Siguiendo, donde se mezclan los que vencen, los vencidos y los que no tienen fecha.
function tipoProspecto(it) {
  if (it.dias_para_vencer == null) return 'sin-fecha';
  return it.dias_para_vencer < 0 ? 'vencido' : 'vence';
}

// Qué ha sido del pliego que salió de una consulta o un anuncio previo que sigues.
function textoPliego(p) {
  if (p.adjudicatario) {
    return `Ausschreibung ging an ${p.adjudicatario.slice(0, 38)}`
      + (p.importe_adjudicacion ? ` · ${fmtImporte(p.importe_adjudicacion)}` : '');
  }
  const limite = p.fecha_limite_presentacion;
  if (limite && new Date(limite) >= new Date()) return `Ausschreibung läuft bis ${fmtFecha(limite)}`;
  return `ausgeschrieben am ${fmtFecha(p.publicada)}`;
}

function pintarGrupoSiguiendo(idLista, idCifra, items, vacio, cerradas) {
  $(idCifra).textContent = items.length ? items.length.toLocaleString(LOC) : '';
  const cont = $(idLista);
  if (!items.length) {
    cont.appendChild(crear('p', 'vacio', vacio));
    return;
  }
  for (const it of items) {
    const el = tarjeta(it);
    // De lo cerrado, lo que se quiere saber es quién se lo llevó y por cuánto. «an X»
    // ya lo pinta la tarjeta; aquí se le añade el importe, o se dice que todavía no se
    // sabe, en el mismo sitio: detrás del plazo.
    const ganador = el.querySelector('.pill.incumbente');
    // Una consulta o un anuncio previo no se adjudican: de ellos se espera el pliego.
    const previa = it.estado === 'vorinformation' || it.fuente === 'oeffentlichevergabe:markterkundung';
    if (it.pliego) {
      const p = pildora(textoPliego(it.pliego), {
        clase: it.pliego.adjudicatario ? 'incumbente' : 'licitada',
        titulo: `${it.pliego.objeto || 'Ohne Bezeichnung'}. Zu öffnen in der Detailansicht unter „Schon ausgeschrieben?“.` });
      const enlace = el.querySelector('.pill.licitada');
      if (enlace) enlace.after(p);
      else el.querySelector('.meta').appendChild(p);
    } else if (ganador && it.importe_adjudicacion) {
      ganador.lastChild.textContent += ` · ${fmtImporte(it.importe_adjudicacion)}`;
    } else if (cerradas && !it.adjudicatario) {
      const pendiente = pildora(previa ? 'noch keine Ausschreibung bekannt' : 'Zuschlag steht aus');
      const plazo = el.querySelector('.pill.plazo-vencido, .pill.plazo-pronto, .pill.plazo-ok');
      if (plazo) plazo.after(pendiente);
      else el.querySelector('.meta').appendChild(pendiente);
    }
    cont.appendChild(el);
  }
}

async function cargarVencimientos() {
  const meses = mesesVencimiento;
  const carga = empezarCarga('lista-vencimientos', 'Wird geladen …', { tipo: 'lista' });
  // Los botones de ventana y el total se borran también: son del plazo anterior y
  // dejarlos mientras carga el nuevo es peor que no mostrar nada.
  $('ventanas').innerHTML = '';
  $('total-ventana').textContent = '';
  llenarPerfilVencimientos();
  // Sus propios parámetros y no `query()`, que lleva dentro los filtros de la Bandeja.
  const q = $('vencimientos-q').value.trim();
  const params = (extra = {}) => {
    const p = new URLSearchParams({ meses });
    if (perfilVencimiento) p.set('perfil', perfilVencimiento);
    if (paisVencimiento) p.set('land', paisVencimiento);
    if (q) p.set('q', q);
    for (const [k, v] of Object.entries(extra)) if (v) p.set(k, v);
    return p.toString();
  };
  const marcas = () => ({
    descartados: $('vencimientos-descartados').checked ? '1' : '',
    partners: $('vencimientos-partners').checked ? '1' : '',
    orden: $('vencimientos-orden').value,
  });
  $('vencimientos-exportar').href = '/api/vencimientos.xlsx?' + params(marcas());

  const cont = $('lista-vencimientos');
  let d;
  try {
    d = await pedirJSON('/api/vencimientos?' + params(marcas()));
  } catch {
    if (carga.terminar()) {
      cont.innerHTML = '<p class="vacio">Die Vertragsenden konnten nicht geladen werden.</p>';
    }
    return;
  }
  if (!carga.terminar()) return;

  // Botones de ventana con su recuento e importe, para comparar de un vistazo.
  $('ventanas').innerHTML = (d.por_ventana || []).map((v) =>
    `<button class="ventana ${v.meses === meses ? 'activa' : ''}" data-meses="${v.meses}">
       <div class="n">${v.total.toLocaleString(LOC)}</div>
       <div class="t">${v.meses} Monate</div>
       <div class="imp">${fmtImporte(v.importe)}</div>
     </button>`
  ).join('');
  for (const b of $('ventanas').querySelectorAll('.ventana')) {
    b.addEventListener('click', () => {
      mesesVencimiento = Number(b.dataset.meses);
      cargarVencimientos();
    });
  }

  // El calendario de los doce meses que vienen, encima de la lista: de un vistazo, qué
  // meses vienen cargados y de quién son los contratos.
  const calendario = $('calendario-vencimientos');
  calendario.textContent = '';
  if ((d.por_mes || []).some((m) => m.contratos)) {
    const bloque = bloqueAnalitica('Kalender der Vertragsenden',
      'In welchen Monaten läuft viel aus? Gezählt je Vorgang: Ein verlängerter Vertrag zählt nur einmal.');
    bloque.appendChild(calendarioRenovaciones(d.por_mes, (mes) => irADesglose({
      origen: 'vencimientos', bloque: 'meses', clave: mes, unidad: 'contratos',
      titulo: 'Kalender der Vertragsenden', elemento: `Vertragsende ${nombreMes(mes)}`,
      periodo: [perfilVencimiento && `Suchprofil „${perfilVencimiento}“`,
                nombrePais(paisVencimiento)].filter(Boolean).join(' · ') })));
    calendario.appendChild(bloque);
  }

  const vencen = d.total === 1 ? 'Vertrag läuft' : 'Verträge laufen';
  const soloPartners = $('vencimientos-partners').checked;
  $('total-ventana').innerHTML =
    `<strong>${d.total.toLocaleString(LOC)}</strong> ${vencen} in den nächsten ` +
    `${meses} Monaten aus, zusammen <strong>${fmtImporte(d.importe_total)}</strong>` +
    (soloPartners ? ', nur von Partnern' : '') +
    (q ? ', Suche: <strong></strong>.' : '.');
  // El texto buscado va por textContent: lo ha escrito el usuario y no es HTML.
  if (q) $('total-ventana').querySelector('strong:last-child').textContent = `„${q}“`;
  if (d.descartados_ocultos) {
    $('total-ventana').appendChild(document.createTextNode(
      ` ${plural(d.descartados_ocultos, 'verworfener Vertrag ist', 'verworfene Verträge sind')} ausgeblendet.`));
  }
  if (d.dudosos_total) {
    $('total-ventana').appendChild(document.createTextNode(
      ` ${plural(d.dudosos_total, 'Vertrag', 'Verträge')} mit fraglicher Passung ` +
      `${d.dudosos_total === 1 ? 'zählt hier nicht mit und steht' : 'zählen hier nicht mit und stehen'} ` +
      'gesondert am Ende.'));
  }

  if (!d.items.length && (q || soloPartners)) {
    const que = [soloPartners && 'von einem Partner', q && `mit „${q}“`]
      .filter(Boolean).join(' ');
    cont.appendChild(crear('p', 'vacio',
      `In den nächsten ${meses} Monaten läuft nichts ${que} aus. Versuch es mit einem längeren Zeitraum.`));
  } else if (!d.items.length && paisVencimiento) {
    cont.appendChild(crear('p', 'vacio',
      `In den nächsten ${meses} Monaten läuft in diesem Land nichts aus, was zu deinen Suchprofilen passt.`));
  } else if (!d.items.length) {
    cont.innerHTML = `<p class="vacio">In den nächsten ${meses} Monaten läuft nichts aus.
      Dafür braucht es ältere Zuschläge, also Historie:
      <code>python3 radar.py ingest --primera-carga</code></p>`;
  } else {
    for (const it of d.items) cont.appendChild(tarjetaProspecto(it, 'vence'));
  }

  pintarApartadoProspeccion('prospeccion-vencidos', d.vencidos, d.vencidos_total,
    `In den letzten ${d.meses_vencidos} Monaten abgelaufen`,
    'Schon zu Ende. Hat die Vergabestelle noch nicht neu ausgeschrieben, ist jetzt der ' +
    'Moment für den Anruf: Entweder sie bereitet es vor, oder sie hat verlängert.', 'vencido');
  pintarApartadoProspeccion('prospeccion-sin-fecha', d.sin_fecha, d.sin_fecha_total,
    'Ohne Enddatum',
    `In den letzten ${d.anios_sin_fecha} Jahren vergeben, aber ohne veröffentlichte Laufzeit: ` +
    'Das Ende lässt sich nicht einmal schätzen, also steht hier auch keins. Sortiert vom ' +
    'ältesten Zuschlag zum neuesten.',
    'sin-fecha');
  pintarApartadoProspeccion('prospeccion-dudosos', d.dudosos, d.dudosos_total,
    'Fragliche Passung',
    'Nur über Wörter gefunden, die auf vieles passen („Schulung“, „E-Mail“ …), und im Titel ' +
    'geht es nicht um Sicherheit. Wenn dich einer interessiert, beobachte ihn oder gib ihm ' +
    'eine Notiz oder einen Anruftag, dann rückt er in die Liste oben.', null);
}

// El desplegable de perfiles de Vencimientos. Los perfiles salen del último resumen,
// como los de la Bandeja; se rehace solo si han cambiado.
function llenarPerfilVencimientos() {
  const sel = $('vencimientos-perfil');
  const firma = JSON.stringify(ultimosPerfiles);
  if (sel.dataset.firma === firma) return;
  sel.dataset.firma = firma;
  sel.textContent = '';
  sel.appendChild(new Option('Alle deine Suchprofile', ''));
  for (const p of ultimosPerfiles) sel.appendChild(new Option(p, p));
  sel.value = ultimosPerfiles.includes(perfilVencimiento) ? perfilVencimiento : '';
}

function pintarApartadoProspeccion(idCaja, items, total, titulo, pista, tipo) {
  const caja = $(idCaja);
  const lista = caja.querySelector('.lista');
  lista.textContent = '';
  caja.hidden = !items || !items.length;
  if (caja.hidden) return;
  caja.querySelector('.apartado-titulo').textContent =
    `${titulo} · ${total.toLocaleString(LOC)}`;
  caja.querySelector('.apartado-pista').textContent =
    pista + (total > items.length ? ` Hier stehen die ersten ${items.length}, in der Excel-Datei alle.` : '');
  for (const it of items) lista.appendChild(tarjetaProspecto(it, tipo || tipoProspecto(it)));
}

// «Beobachten» lleva el contrato a Siguiendo, a su grupo de contratos.
const ESTADOS_PROSPECCION = [
  ['pendiente', 'Offen'],
  ['siguiendo', 'Beobachten'],
  ['descartado', 'Verwerfen'],
];

// De dónde sale una fecha de fin que no publica la fuente. `fin_base` llega como
// «formalizacion:2025-12-31». Para la publicada no hay nada que explicar: null.
const BASE_FIN = {
  adjudicacion: ['Zuschlag', 'Zuschlag am'],
  formalizacion: ['Vertragsschluss', 'Vertragsschluss am'],
  anuncio_adjudicacion: ['Zuschlagsbekanntmachung', 'Zuschlag veröffentlicht am'],
  publicacion: ['Veröffentlichung', 'Ausschreibung veröffentlicht am'],
};
function explicacionFin(it) {
  if (!it.fin_origen || it.fin_origen === 'publicada' || !it.fin_base) return null;
  // La duración puede venir en la propia base («adjudicacion:2025-03-01:24») cuando es
  // la de otro anuncio del expediente (ver `db.estimar_fin_por_expediente`).
  const [tipo, fecha, mesesBase] = it.fin_base.split(':');
  const [corto, largo] = BASE_FIN[tipo] || [tipo, 'Ausgangsdatum:'];
  const durac = it.duracion_meses || (mesesBase ? Number(mesesBase) : null);
  const meses = durac ? Math.round(durac) : null;
  const duracion = meses ? ` + ${meses} ${meses === 1 ? 'Monat' : 'Monate'}` : '';
  const aproximada = it.fin_origen === 'aproximada';
  return {
    aproximada,
    corto: `${aproximada ? 'ungefähr' : 'geschätzt'} · ${corto}${duracion}`,
    largo: `${aproximada ? 'Ungefähres' : 'Geschätztes'} Datum: Die Quelle nennt kein ` +
      `Vertragsende. ${largo} ${fmtFecha(fecha)}, veröffentlichte Laufzeit: ${meses || '?'} ` +
      `${meses === 1 ? 'Monat' : 'Monate'}.` +
      (aproximada ? ' Das echte Ende liegt eher später, weil der Zuschlag meist erst ' +
        '2–6 Monate nach der Ausschreibung kommt.' : ''),
  };
}

// Cuándo debería salir el pliego que lo renueva (ver `radar/relicitacion.py`):
// «Neuausschreibung Mär–Mai 2027 · Zuverlässigkeit hoch», con el porqué al pasar el ratón.
const TEXTO_CONFIANZA = {
  alta: 'Mindestens dreimal in regelmäßigem Abstand ausgeschrieben.',
  media: 'Erst zweimal ausgeschrieben oder in unregelmäßigem Abstand.',
  baja: 'Ohne Vorgeschichte: abgeleitet aus dem Ende des laufenden Vertrags, denn neu ' +
        'ausgeschrieben wird meist sechs bis zwei Monate vorher.',
};
function pildoraRelicitacion(r) {
  if (!r) return null;
  const confianza = ETIQUETA_CONFIANZA[r.confianza] || r.confianza;
  const texto = r.retrasada
    ? `Neuausschreibung erwartet für ${r.texto}: steht noch aus`
    : r.abierta
      ? `Neuausschreibung jetzt erwartet (${r.texto}) · Zuverlässigkeit ${confianza}`
      : `Neuausschreibung erwartet ${r.texto} · Zuverlässigkeit ${confianza}`;
  const clase = `relicitacion confianza-${r.confianza}${r.abierta ? ' abierta' : ''}`;
  return pildora(texto, { clase, ico: 'ico-reloj',
    titulo: `Warum: ${r.motivo}. ${TEXTO_CONFIANZA[r.confianza] || ''}` +
      (r.retrasada ? ' Vielleicht kommt sie bald, der Vertrag wurde verlängert oder sie ' +
        'lief unter einem anderen Titel.' : '') });
}

// La píldora que dice que una fecha de fin es estimada y por qué. Null si es publicada.
function pildoraOrigenFin(it) {
  const e = explicacionFin(it);
  if (!e) return null;
  return pildora(e.corto, { clase: e.aproximada ? 'fin-estimado fin-aproximado' : 'fin-estimado',
                            titulo: e.largo });
}

// Una tarjeta de la prospección: el contrato, su incumbente y, debajo, en qué punto está
// la llamada. `tipo` es el apartado: «vence», «vencido» o «sin-fecha».
function tarjetaProspecto(it, tipo) {
  const p = it.prospeccion || { estado: 'pendiente' };
  const el = document.createElement('article');
  el.className = `tarjeta prospecto pros-${p.estado}`;
  el.dataset.id = it.id;
  el.innerHTML = `
    <div class="principal">
      <h3></h3>
      <div class="organo"></div>
    </div>
    <div class="derecha"></div>
    <div class="meta"></div>
    <div class="prospeccion-fila"></div>`;
  el.querySelector('h3').textContent = it.objeto || '(ohne Bezeichnung)';
  if (it.organo) el.querySelector('.organo').appendChild(enlaceFicha(it.organo, 'organismo', it.organo));
  const contacto = lineaContacto(it);
  if (contacto) el.querySelector('.principal').appendChild(contacto);

  const derecha = el.querySelector('.derecha');
  const dias = crear('div', 'dias');
  if (tipo === 'sin-fecha') {
    dias.innerHTML = '<small>ohne Datum</small>';
  } else {
    const n = Math.abs(it.dias_para_vencer);
    if (tipo === 'vencido') dias.classList.add('vencido');
    else if (it.dias_para_vencer <= 90) dias.classList.add('pronto');
    dias.appendChild(crear('span', '', n.toLocaleString(LOC)));
    dias.appendChild(crear('small', '', (n === 1 ? 'Tag' : 'Tage') + (tipo === 'vencido' ? ' her' : '')));
  }
  derecha.appendChild(dias);

  const meta = el.querySelector('.meta');
  // Una ARGE de seis razones sociales no cabe y se recorta: el nombre entero, al pasar el ratón.
  const incumbente = pildora('Bestandsanbieter: ', { clase: 'incumbente', titulo: it.adjudicatario || '' });
  incumbente.lastChild.appendChild(it.adjudicatario
    ? enlacesEmpresas(it.adjudicatario)
    : document.createTextNode('nicht veröffentlicht'));
  meta.appendChild(incumbente);
  if (it.partner) meta.appendChild(pildoraPartner(it.partner));
  meta.appendChild(pildora(fmtImporte(it.importe), { clase: 'importe' }));
  if (it.fecha_fin) {
    meta.appendChild(pildora(`${tipo === 'vencido' ? 'endete' : 'endet'} am ` +
                             fmtFecha(it.fecha_fin), { ico: 'ico-calendario' }));
    const origen = pildoraOrigenFin(it);
    if (origen) meta.appendChild(origen);
  } else if (it.fecha_adjudicacion) {
    meta.appendChild(pildora(`Zuschlag am ${fmtFecha(it.fecha_adjudicacion)}`,
                             { ico: 'ico-calendario' }));
  }
  // Si la fecha es estimada, la duración ya va en su píldora.
  if (it.duracion_meses && !explicacionFin(it)) {
    meta.appendChild(pildora(`Laufzeit ${plural(it.duracion_meses, 'Monat', 'Monate')}`));
  }
  if (it.prorroga_texto) {
    const pTxt = it.prorroga_meses
      ? `Verlängerung bis ${Math.round(it.prorroga_meses)} Mon.`
      : 'Verlängerung möglich';
    meta.appendChild(pildora(pTxt, { clase: 'prorroga', titulo: `Verlängerung: ${it.prorroga_texto}` }));
  }
  if (it.num_ofertas !== null && it.num_ofertas !== undefined && it.num_ofertas > 0) {
    meta.appendChild(pildora(
      it.num_ofertas === 1 ? '1 Angebot · wenig Wettbewerb' : `${it.num_ofertas} Angebote`,
      { clase: it.num_ofertas === 1 ? 'ofertas-baja' : 'ofertas',
        titulo: it.num_ofertas === 1
          ? 'Zuschlag bei nur einem Angebot'
          : `${it.num_ofertas} Angebote eingegangen` },
    ));
  }
  for (const perfil of (it.perfil || '').split(',').filter(Boolean)) {
    meta.appendChild(pildora(perfil, { clase: 'perfil' }));
  }
  if (it.encaje === 'posible') {
    const e = pildora('Passung möglich', { clase: 'encaje' });
    conExplicacion(e, 'Passung möglich',
      'Deine Begriffe stehen in der Beschreibung oder in einem Los, der Titel handelt aber ' +
      'von etwas anderem. Sieh vor dem Anruf hinein.');
    meta.appendChild(e);
  }
  if (it.land) meta.appendChild(pildoraPais(it.land));
  if (it.bundesland) meta.appendChild(pildora(it.bundesland));
  // Lo primero que el mismo órgano ha publicado después en tus perfiles: puede ser la
  // renovación —y entonces ya no hay que llamar, hay que presentarse— o algo distinto.
  const reli = pildoraRelicitacion(it.relicitacion);
  if (reli) meta.appendChild(reli);
  if (it.renovacion) {
    const r = pildora(`danach veröffentlicht: ${(it.renovacion.objeto || '').slice(0, 48)}`, {
      clase: 'renovacion', ico: 'ico-destello',
      titulo: `Am ${fmtFecha(it.renovacion.publicada)}. Das könnte die Neuausschreibung sein: Öffne sie, um es zu prüfen.` });
    r.addEventListener('click', (ev) => { ev.stopPropagation(); abrirPanel(it.renovacion.id); });
    meta.appendChild(r);
  }

  // En qué punto está la llamada. Va dentro de la tarjeta, que al pulsarla abre la ficha:
  // los controles paran el clic para no abrirla al cambiar de estado.
  const fila = el.querySelector('.prospeccion-fila');
  fila.addEventListener('click', (ev) => ev.stopPropagation());
  const grupo = crear('div', 'segmentos');
  grupo.setAttribute('role', 'group');
  grupo.setAttribute('aria-label', 'Stand der Akquise');
  for (const [valor, texto] of ESTADOS_PROSPECCION) {
    const b = crear('button', valor === p.estado ? 'activo' : '', texto);
    b.setAttribute('aria-pressed', String(valor === p.estado));
    b.addEventListener('click', async () => {
      if (await guardarProspeccion(it.clave, { estado: valor })) {
        // Seguir o dejar de seguir cambia el número de «Siguiendo» en la barra lateral.
        if (valor === 'siguiendo' || p.estado === 'siguiendo') cargarResumen();
        p.estado = valor;
        // En Siguiendo, dejar de seguir la saca de su grupo.
        if (vistaActual === 'siguiendo') {
          if (valor !== 'siguiendo') cargarSiguiendo();
          return;
        }
        // Descartar la saca de la lista; lo demás solo cambia la tarjeta.
        if (valor === 'descartado' && !$('vencimientos-descartados').checked) {
          cargarVencimientos();
          return;
        }
        for (const otro of grupo.querySelectorAll('button')) {
          otro.classList.toggle('activo', otro === b);
          otro.setAttribute('aria-pressed', String(otro === b));
        }
        el.className = `tarjeta prospecto pros-${valor}`;
      }
    });
    grupo.appendChild(b);
  }
  fila.appendChild(grupo);
  fila.appendChild(controlLlamar(it.clave, p.llamar_el, (dia) => { p.llamar_el = dia; }));
  const nota = document.createElement('input');
  nota.type = 'text';
  nota.className = 'nota-prospeccion';
  nota.placeholder = 'Notiz: mit wem du gesprochen hast, was dabei herauskam …';
  nota.value = p.nota || '';
  let guardada = nota.value;
  const guardarNota = async () => {
    if (nota.value === guardada) return;
    if (await guardarProspeccion(it.clave, { nota: nota.value })) {
      guardada = nota.value;
      nota.classList.add('guardada');
      setTimeout(() => nota.classList.remove('guardada'), 1200);
    }
  };
  nota.addEventListener('blur', guardarNota);
  nota.addEventListener('keydown', (ev) => { if (ev.key === 'Enter') nota.blur(); });
  fila.appendChild(nota);

  el.addEventListener('click', () => abrirPanel(it.id));
  return el;
}

async function guardarProspeccion(clave, cambios) {
  try {
    const r = await pedirJSON('/api/prospeccion', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ clave, ...cambios }),
    });
    return !r.error;
  } catch {
    return false;
  }
}

$('vencimientos-perfil').addEventListener('change', () => {
  perfilVencimiento = $('vencimientos-perfil').value;
  cargarVencimientos();
});
$('vencimientos-descartados').addEventListener('change', () => cargarVencimientos());
let debounceVencimientos;
$('vencimientos-q').addEventListener('input', () => {
  clearTimeout(debounceVencimientos);
  debounceVencimientos = setTimeout(() => cargarVencimientos(), 300);
});
