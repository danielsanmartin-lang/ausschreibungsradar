'use strict';

// --- Partners que ya trabajan con el organismo -----------------------------------------
//
// Con quién ir a una licitación: los partners que ya le han ganado contratos a ese
// organismo, y cuáles (ver `radar/consultas/_partners.py`). Una etiqueta en la tarjeta, y la
// lista entera en la ficha de la licitación y en la del organismo.

// «Computacenter Managed Services und Consulting» no cabe en una etiqueta: las dos primeras
// palabras, sin quedarse en un «und».
function partnerCorto(nombre) {
  const palabras = nombreEmpresa(nombre).split(/\s+/);
  let n = 2;
  while (n < palabras.length && PALABRAS_MENUDAS.has(palabras[n - 1].toUpperCase())) n += 1;
  return palabras.slice(0, n).join(' ').replace(/[,;.]+$/, '');
}

function cuentaContratos(p) {
  return `${plural(p.contratos, 'Vertrag', 'Verträge')}` +
    (p.vigentes ? ` (${p.vigentes} laufend)` : '');
}

function pildoraPartnersOrgano(partners) {
  if (!partners || !partners.length) return null;
  const p = pildora(partners.length === 1 ? `${partnerCorto(partners[0].partner)} ist schon hier`
    : `${partners.length} Partner sind schon hier`, { clase: 'partner' });
  conExplicacion(p, partners.length === 1 ? 'Ein Partner arbeitet schon mit dieser Vergabestelle'
    : 'Partner, die schon mit dieser Vergabestelle arbeiten',
  partners.map((x) => `${partnerCorto(x.partner)}: ${cuentaContratos(x)}`).join('. ') +
    '. Öffne den Eintrag, um zu sehen, welche.');
  return p;
}

// La lista de partners con sus contratos. `organo` es el que se mira: los contratos de otro
// órgano de la misma entidad dicen de cuál son.
function pintarPartnersOrgano(cont, partners, organo) {
  for (const p of partners) {
    const caja = crear('div', 'partner-organo');
    const cab = crear('div', 'partner-organo-cab');
    cab.appendChild(enlaceFicha(nombreEmpresa(p.partner), 'competidor', p.partner,
      TEMAS.toda_la_it ? 'categoria:' + TEMAS.toda_la_it.clave : ''));
    const otros = p.contratos - p.aqui;
    cab.appendChild(crear('span', 'partner-organo-cuenta', cuentaContratos(p) +
      (otros && p.aqui ? `, davon ${fmtEntero(otros)} bei anderen Stellen derselben Einrichtung`
        : otros ? ', bei anderen Stellen derselben Einrichtung' : '')));
    caja.appendChild(cab);
    plegable(caja, p.items.map((c) => filaContrato({
      id: c.id, objeto: c.objeto, fecha: c.fecha, cerca: c.vigente,
      partes: [c.organo !== organo && c.organo,
        empresasEn(c.adjudicatario).length > 1 && 'mit anderen Unternehmen',
        c.fecha_fin && `${c.vigente ? 'endet' : 'endete'} am ${fmtFecha(c.fecha_fin)}`],
      pildora: c.vigente ? pildora('laufend', { clase: 'renueva sigue' }) : null,
      cifra: fmtImporteCorto(c.importe),
    })), { tope: 3 });
    cont.appendChild(caja);
  }
}

// En la ficha de una licitación. `partners_organo` es null mientras no se ha creado el
// índice que hace falta para saberlo (lo crea la siguiente búsqueda).
function pintarPartnersPanel(d) {
  const caja = $('p-partners');
  caja.hidden = !d.hay_partners;
  if (caja.hidden) return;
  if (!d.partners_organo) {
    caja.appendChild(crear('p', 'pista', 'Das steht nach dem nächsten Abruf fest.'));
  } else if (!d.partners_organo.length) {
    caja.appendChild(crear('p', 'pista',
      'Von deinen Partnern sind keine Verträge mit dieser Vergabestelle bekannt.'));
  } else {
    pintarPartnersOrgano(caja, d.partners_organo, d.organo);
  }
}

// En la ficha del organismo.
function bloquePartnersOrgano(d) {
  if (!d.partners_organo || !d.partners_organo.length) return null;
  const el = aTodoAncho(bloqueAnalitica('Deine Partner hier',
    'Mit wem antreten? Was sie hier schon gewonnen haben, auch außerhalb deines Themas', 'ficha-partners'));
  pintarPartnersOrgano(el, d.partners_organo, d.organo);
  return el;
}

// --- Contacto y «volver a llamar» ------------------------------------------------------

// El teléfono y el correo del órgano, para llamar sin abrir la ficha. Null si la fuente no
// publica ninguno.
function lineaContacto(it) {
  if (!it.organo_telefono && !it.organo_email) return null;
  const el = crear('div', 'contacto-linea');
  const enlace = (href, texto, titulo) => {
    const a = crear('a', '', texto);
    a.href = href;
    a.title = titulo;
    a.addEventListener('click', (ev) => ev.stopPropagation());
    el.appendChild(a);
  };
  if (it.organo_telefono) {
    enlace(`tel:${it.organo_telefono.replace(/\s+/g, '')}`, it.organo_telefono, 'Anrufen');
  }
  if (it.organo_email) enlace(`mailto:${it.organo_email}`, it.organo_email, 'E-Mail schreiben');
  return el;
}

// La fecha de aquí, y no la de `toISOString`, que a medianoche es la de ayer.
function aISO(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-` +
    String(d.getDate()).padStart(2, '0');
}

const hoyISO = () => aISO(new Date());

// El día para volver a llamar. `alGuardar(dia)` recibe el día apuntado, o '' al quitarlo.
//
// Sin día es un botón y no un campo vacío: WebKit, que es lo que lleva la app de macOS,
// enseña la fecha de hoy en un campo vacío, y parecía que todos los contratos tenían una
// llamada apuntada. Y se guarda con un botón y no al cambiar el campo: tecleando «28», el
// navegador da por bueno el día 2, y en «Heute» guardar vuelve a pintar la lista.
const DIAS_LLAMAR_PROPUESTOS = 7;

function controlLlamar(clave, dia, alGuardar = () => {}) {
  const el = crear('span', 'llamar');
  const boton = (texto, titulo) => {
    const b = crear('button', 'boton-sec', texto);
    b.type = 'button';
    b.title = titulo;
    el.appendChild(b);
    return b;
  };
  const abrir = boton('Wieder anrufen', 'Wähle einen Tag; die App erinnert dich dann beim Öffnen');
  const etiqueta = crear('label', '', 'Wieder anrufen am ');
  const campo = document.createElement('input');
  campo.type = 'date';
  etiqueta.appendChild(campo);
  el.appendChild(etiqueta);
  const guardarDia = boton('Speichern', 'An diesem Tag erinnern');
  const quitar = boton('', '');

  let guardado = dia || '';
  let abierto = Boolean(guardado);
  campo.value = guardado;
  const pintar = () => {
    const toca = Boolean(guardado) && guardado <= hoyISO();
    el.classList.toggle('toca', toca);
    abrir.hidden = abierto;
    etiqueta.hidden = !abierto;
    // A medio teclear el año, el campo da por buenos el 0002 y el 0020.
    guardarDia.hidden = !abierto || campo.value === guardado || campo.value < '2020';
    quitar.hidden = !abierto;
    quitar.textContent = !guardado ? 'Abbrechen' : toca ? 'Schon angerufen' : 'Entfernen';
    quitar.title = !guardado ? 'Keinen Tag vormerken'
      : toca ? 'Aus den offenen Anrufen entfernen' : 'Nicht erinnern';
  };
  const apuntar = async (valor) => {
    if (!(await guardarProspeccion(clave, { llamar_el: valor }))) {
      avisarToast('Der Tag konnte nicht gespeichert werden');
      return;
    }
    guardado = valor;
    campo.value = valor;
    abierto = Boolean(valor);
    pintar();
    cargarResumen();
    alGuardar(valor);
  };
  abrir.addEventListener('click', () => {
    const d = new Date();
    d.setDate(d.getDate() + DIAS_LLAMAR_PROPUESTOS);
    campo.value = aISO(d);
    abierto = true;
    pintar();
    campo.focus();
  });
  campo.addEventListener('input', pintar);
  campo.addEventListener('change', pintar);
  campo.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !guardarDia.hidden) apuntar(campo.value);
  });
  guardarDia.addEventListener('click', () => apuntar(campo.value));
  quitar.addEventListener('click', () => {
    if (guardado) { apuntar(''); return; }
    abierto = false;
    pintar();
  });
  pintar();
  return el;
}

// --- Hoy -------------------------------------------------------------------------------
//
// La pantalla con la que se abre: lo que hay que hacer hoy, sacado de las demás vistas (ver
// `radar/consultas/_hoy.py`). Cada cifra de arriba baja a su apartado.

// Cuánto lleva atrasada una llamada, en la unidad en la que se lee: hasta dos meses, los
// días; hasta dos años, los meses. La fecha exacta está al lado.
function tiempoPasado(dias) {
  if (dias < 60) return plural(dias, 'Tag', 'Tagen');
  const meses = Math.round(dias / 30.44);
  return meses < 24 ? `${meses} Monaten` : `${Math.round(dias / 365.25)} Jahren`;
}

const CUANDO_LLAMAR = (n) => (n === 0 ? 'heute' : n === 1 ? 'morgen'
  : n < 0 ? `seit ${tiempoPasado(-n)} überfällig` : `in ${n} Tagen`);

// Una fila de las de llamar: el contrato, quién lo tiene, el contacto y qué hacer con él.
function filaLlamar(it, { fecha, cerca, pil, partes = [], conDescartar = true }) {
  const fila = filaContrato({
    id: it.id, objeto: it.objeto, fecha, cerca, pildora: pil,
    partes: [it.organo && enlaceFicha(it.organo, 'organismo', it.organo),
      // Al llamar, el país importa; que sea Alemania se da por hecho.
      it.land && it.land !== 'DE' && paisConBandera(it.land),
      it.adjudicatario && (() => {
        const s = crear('span', '', 'aktuell: ');
        s.appendChild(empresasBreves(it.adjudicatario));
        return s;
      })(), ...partes],
    cifra: it.importe ? fmtImporteCorto(it.importe) : '',
  });
  const cuerpo = fila.querySelector('.contrato-cuerpo');
  const partners = pildoraPartnersOrgano(it.partners_organo);
  if (partners) fila.querySelector('.detalle').append(' ', partners);
  if (it.nota) cuerpo.appendChild(crear('p', 'hoy-nota', it.nota));
  const acciones = crear('div', 'hoy-acciones');
  const contacto = lineaContacto(it);
  acciones.appendChild(contacto || crear('span', 'pista', 'Weder Telefon noch E-Mail veröffentlicht'));
  acciones.appendChild(controlLlamar(it.clave, it.llamar_el, () => cargarHoy()));
  if (conDescartar) {
    const b = crear('button', 'boton-sec', 'Verwerfen');
    b.type = 'button';
    b.title = 'Nicht mehr vorschlagen. Unter „Vertragsenden“ holst du es mit „Verworfene anzeigen“ zurück';
    b.addEventListener('click', () => descartarEnHoy(it));
    acciones.appendChild(b);
  }
  cuerpo.appendChild(acciones);
  return fila;
}

// La fila desaparece al pulsar: sin decir qué ha pasado, un clic de más se llevaba un
// contrato sin que se supiera cuál.
async function descartarEnHoy(it) {
  const antes = (it.prospeccion && it.prospeccion.estado) || 'pendiente';
  if (!(await guardarProspeccion(it.clave, { estado: 'descartado' }))) {
    avisarLote('Nicht gespeichert: Der Radar hat nicht geantwortet.');
    return;
  }
  avisarLote(`Verworfen: „${recortar(objetoLegible(it.objeto), 60)}“`, async () => {
    if (!(await guardarProspeccion(it.clave, { estado: antes }))) {
      avisarLote(SIN_DESHACER);
      return;
    }
    avisarToast('Rückgängig gemacht: Der Vertrag steht wieder unter „Heute“.');
    if (vistaActual === 'hoy') cargarHoy();
  });
  cargarHoy();
}

const MES_CORTO = (iso) => MESES_CORTOS[Number(iso.slice(5, 7)) - 1];

// La ventana en la que se espera el pliego, en el hueco del día: «Aug–Okt / 2026».
function ventanaRelicitacion(r) {
  const [a1, a2] = [r.desde.slice(0, 4), r.hasta.slice(0, 4)];
  return [`${MES_CORTO(r.desde)}–${MES_CORTO(r.hasta)}`, a1 === a2 ? a1 : `${a1}–${a2.slice(2)}`];
}

function filaRelicitacion(it) {
  const r = it.relicitacion;
  const fiable = `Zuverlässigkeit ${ETIQUETA_CONFIANZA[r.confianza] || r.confianza}`;
  const pil = pildora(fiable, { clase: 'renueva espera' });
  conExplicacion(pil, fiable, `${r.motivo}. ${TEXTO_CONFIANZA[r.confianza] || ''}`);
  const fila = filaLlamar(it, { fecha: ventanaRelicitacion(r), cerca: !r.retrasada, pil,
    partes: [it.fecha_fin && `endet am ${fmtFecha(it.fecha_fin)}`] });
  // Puede ser la renovación: hay que verlo antes de llamar por un pliego que ya salió.
  if (it.renovacion) fila.querySelector('.detalle').append(' ', pildoraRenovacion(it.renovacion));
  return fila;
}

// Un cambio o una adjudicación de lo que sigues. `visto_en` solo lo lleva lo ya confirmado.
function filaCambio(a) {
  const adjudicada = Boolean(a.adjudicatario);
  return filaContrato({
    id: a.id, objeto: a.objeto, cerca: !a.visto_en,
    fecha: a.visto_en ? a.visto_en.slice(0, 10) : ['neu', ''],
    partes: [adjudicada ? (() => {
      const s = crear('strong', '', 'Zuschlag an ');
      s.appendChild(empresasBreves(a.adjudicatario));
      return s;
    })() : crear('strong', '', textoCambios(a.cambios)), a.organo],
    cifra: adjudicada && a.importe_adjudicacion != null
      ? fmtImporteCorto(a.importe_adjudicacion) : '',
  });
}

function bloqueHoy(titulo, pregunta, ancla, filas, opciones = {}) {
  const el = bloqueAnalitica(titulo, pregunta, ancla);
  plegable(el, filas, { tope: 5, ...opciones });
  return el;
}

// Un apartado sin nada: una línea que se abre con la explicación. Con su tarjeta entera,
// tres vacíos seguidos dejaban los pliegos —lo que sí había que mirar— fuera de la pantalla.
// Conserva el id: la cifra de arriba sigue llevando a él, y al llegar lo abre (`irAAncla`).
function bloqueHoyVacio(titulo, pregunta, ancla, vacio, corto = 'keine') {
  const el = crear('details', 'bloque bloque-plegado');
  el.id = `bloque-${ancla}`;
  const linea = crear('summary');
  linea.append(crear('h3', '', titulo), crear('span', 'bloque-alcance', corto));
  el.append(linea, crear('p', 'pregunta', pregunta));
  nota(el, vacio);
  return el;
}

async function cargarHoy() {
  // Al dar una llamada por hecha se vuelve a pintar: que no salte arriba del todo.
  const altura = $('cuerpo').scrollTop;
  const carga = empezarCarga('hoy');
  let d;
  try {
    d = await pedirJSON('/api/hoy');
  } catch {
    d = null;
  }
  if (!carga.terminar()) return;
  const cont = $('hoy');
  cont.textContent = '';
  if (!d || d.error) {
    cont.appendChild(crear('p', 'vacio', 'Das konnte nicht geladen werden.'));
    return;
  }
  const tocan = d.llamadas.filter((ll) => ll.dias <= 0).length;
  const cambios = [...d.cambios, ...d.adjudicaciones];
  const plazos = d.cierran.length + d.cierran_sin_revisar.length;

  const cifras = crear('div', 'kpis');
  for (const [n, etiqueta, ancla, urgente] of [
    // «Neuvergaben» y no «Neuausschreibungen», que no cabe en la columna más estrecha.
    [tocan, 'Anrufe für heute', 'hoy-llamadas', true],
    [cambios.length, 'neue Änderungen', 'hoy-cambios', true],
    [plazos, `Fristen in ${d.dias_cierran} Tagen`,
      d.cierran.length || !plazos ? 'hoy-cierran' : 'hoy-cierran-ungeprueft', true],
    [d.relicitaciones.length, 'baldige Neuvergaben', 'hoy-caer', false],
    [d.retrasadas.length, 'überfällige Neuvergaben', 'hoy-retraso', false],
    [d.sda_sin_decidir, 'DBS zu entscheiden', '', false],
    [d.por_revisar, 'laufend, ungeprüft', '', false],
  ]) {
    const b = crear('button', urgente && n ? 'kpi urgente' : 'kpi');
    b.type = 'button';
    b.appendChild(crear('div', 'n', fmtEntero(n)));
    b.appendChild(crear('div', 't', etiqueta));
    b.addEventListener('click', () => {
      if (ancla) irAAncla(ancla);
      else if (etiqueta.startsWith('DBS')) mostrarVista('sda');
      else irAPorRevisar();
    });
    cifras.appendChild(b);
  }
  cont.appendChild(cifras);

  // Lo que tiene algo va delante y en este orden; lo vacío, plegado y al final.
  const conAlgo = [];
  const vacios = [];
  const apartado = (titulo, pregunta, ancla, filas, vacio, opciones, corto) => {
    if (filas.length) conAlgo.push(bloqueHoy(titulo, pregunta, ancla, filas, opciones));
    else vacios.push(bloqueHoyVacio(titulo, pregunta, ancla, vacio, corto));
  };

  const despues = d.llamadas_despues
    ? plural(d.llamadas_despues, 'späterer Anruf', 'spätere Anrufe') : '';
  apartado('Vorgemerkte Anrufe',
    'Überfällige, heutige und die der nächsten sieben Tage', 'hoy-llamadas',
    d.llamadas.map((ll) => filaLlamar(ll, { fecha: ll.llamar_el, cerca: ll.dias <= 0,
      pil: pildora(CUANDO_LLAMAR(ll.dias), { clase: `renueva ${ll.dias <= 0 ? 'cambia' : 'espera'}` }),
      conDescartar: false })),
    'Wähle bei „Wieder anrufen“ einen Tag – bei einem Vertrag auf dieser Seite oder unter ' +
    '„Vertragsenden“ –, und du wirst rechtzeitig erinnert.', {}, despues || 'keine');
  if (despues && d.llamadas.length) nota(conAlgo[0], `Dazu ${despues}.`);
  apartado('Was sich bei Beobachtetem geändert hat',
    `Fristen, Unterlagen und Zuschläge der letzten ${d.dias_cambios} Tage`, 'hoy-cambios',
    [...cambios, ...d.recientes].map(filaCambio), 'Nichts in diesem Zeitraum.', {}, 'nichts');
  apartado('Fristen, die bald enden',
    `Beobachtetes und Abgegebenes mit Frist in den nächsten ${d.dias_cierran} Tagen`, 'hoy-cierran',
    d.cierran.map((it) => tarjeta(it)), 'Bei Beobachtetem endet in diesen Tagen keine Frist.',
    { tope: FILAS_A_LA_VISTA, clase: 'lista' });
  // Estos dos solo salen si tienen algo: vacíos no hay nada que explicar.
  if (d.cierran_sin_revisar.length) {
    conAlgo.push(bloqueHoy('Ungeprüft, und die Frist endet bald',
      `Laufende Ausschreibungen mit Frist in den nächsten ${d.dias_cierran} Tagen, die du noch nicht geprüft hast`,
      'hoy-cierran-ungeprueft', d.cierran_sin_revisar.map((it) => tarjeta(it)),
      { tope: FILAS_A_LA_VISTA, clase: 'lista' }));
  }
  if (d.mejores_sin_revisar.length) {
    const mejores = bloqueHoy('Beste ungeprüfte Treffer',
      `Was von den ${plazos ? 'übrigen ' : ''}laufenden Ausschreibungen am besten zu deinen Suchprofilen passt`,
      'hoy-mejores', d.mejores_sin_revisar.map((it) => tarjeta(it)), { clase: 'lista' });
    const todas = crear('button', 'boton-sec',
      `Alle ${fmtEntero(d.por_revisar)} ungeprüften im Posteingang`);
    todas.type = 'button';
    todas.addEventListener('click', irAPorRevisar);
    mejores.appendChild(todas);
    conAlgo.push(mejores);
  }
  apartado('Baldige Neuausschreibungen',
    'Wiederkehrende Verträge, die jetzt oder in den nächsten zwei Monaten neu ausgeschrieben werden müssten: der richtige Moment für einen Anruf',
    'hoy-caer', d.relicitaciones.map(filaRelicitacion), 'Keine in den nächsten zwei Monaten.');
  apartado('Überfällige Neuausschreibungen',
    'Sie hätten schon erscheinen müssen. Entweder kommen sie bald, oder der Vertrag wurde verlängert: ' +
    'Ein Anruf klärt das. Hat die Vergabestelle danach etwas veröffentlicht, sieh zuerst dort nach: ' +
    'Das könnte die Neuausschreibung sein',
    'hoy-retraso', d.retrasadas.map(filaRelicitacion), 'Keine erwartete Neuausschreibung ist überfällig.',
    { tope: 8 });
  cont.append(...conAlgo, ...vacios);
  if (vistaActual === 'hoy') $('cuerpo').scrollTop = altura;
}

// --- Sistemas dinámicos ----------------------------------------------------------------
//
// Los SDA de ciberseguridad que siguen admitiendo empresas (ver `radar/consultas/_sda.py`).
// Lo que se decide es el triaje de siempre: pedir entrar es seguirlo, y estar dentro,
// presentada.

const ESTADOS_SDA = [
  ['nuevo', 'Offen'],
  ['siguiendo', 'Aufnahme beantragen'],
  ['presentada', 'Schon aufgenommen'],
  ['descartado', 'Kein Interesse'],
];

function textoMotivoSda(it) {
  if (it.sda_motivo === 'propio') return 'Speziell für Cybersicherheit.';
  const partes = it.sda_lotes.slice(0, 3).map((l) => `„${recortar(l, 90)}“`).join(', ');
  if (it.sda_motivo === 'lote') {
    return `Cybersicherheit in ${it.sda_lotes.length === 1 ? 'einem Los' : 'mehreren Losen'}: ${partes}.`;
  }
  if (it.sda_motivo === 'objeto') return `Breiter angelegt, umfasst aber ${partes}.`;
  if (it.sda_motivo === 'perfil') return 'Passt zu deinen Suchbegriffen.';
  return 'Eigentlich ein anderes Thema, enthält aber CPV-Codes für Cybersicherheit.';
}

function tarjetaSda(it) {
  const el = tarjeta(it);
  el.querySelector('.principal').appendChild(crear('div', 'lote-encaja', textoMotivoSda(it)));
  const fila = crear('div', 'prospeccion-fila');
  fila.addEventListener('click', (ev) => ev.stopPropagation());
  const grupo = crear('div', 'segmentos');
  grupo.setAttribute('role', 'group');
  grupo.setAttribute('aria-label', 'Was mit diesem System geschehen soll');
  const actual = it.estado_revision === 'vista' ? 'nuevo' : it.estado_revision;
  for (const [valor, texto] of ESTADOS_SDA) {
    const b = crear('button', valor === actual ? 'activo' : '', texto);
    b.setAttribute('aria-pressed', String(valor === actual));
    b.addEventListener('click', async () => {
      if (valor === actual || !(await guardar(it.id, { estado: valor }))) return;
      cargarResumen();
      cargarLista();
      cargarSda();
    });
    grupo.appendChild(b);
  }
  fila.appendChild(grupo);
  el.appendChild(fila);
  return el;
}

async function cargarSda() {
  const altura = $('cuerpo').scrollTop;
  const carga = empezarCarga('sda-lista');
  let d;
  try {
    d = await pedirJSON('/api/sda');
  } catch {
    d = null;
  }
  if (!carga.terminar()) return;
  const cont = $('sda-lista');
  cont.textContent = '';
  if (!d || d.error) {
    cont.appendChild(crear('p', 'vacio', 'Das konnte nicht geladen werden.'));
    return;
  }
  if (!d.items.length) {
    cont.appendChild(crear('p', 'vacio',
      'In deiner Datenbank läuft gerade kein dynamisches Beschaffungssystem für ' +
      'Cybersicherheit. Wenn du die App eben erst installiert hast, erscheinen sie nach der ' +
      'Erstbefüllung.'));
    return;
  }
  const de = (...estados) => d.items.filter((it) => estados.includes(it.estado_revision));
  for (const [titulo, items] of [
    ['Offen', de('nuevo', 'vista')], ['Aufnahme beantragt', de('siguiendo')],
    ['Schon aufgenommen', de('presentada')], ['Kein Interesse', de('descartado')]]) {
    if (!items.length) continue;
    const h = crear('h3', 'grupo-titulo', titulo);
    h.appendChild(crear('span', 'grupo-n', fmtEntero(items.length)));
    const lista = crear('div', 'lista');
    for (const it of items) lista.appendChild(tarjetaSda(it));
    cont.append(h, lista);
  }
  if (vistaActual === 'sda') $('cuerpo').scrollTop = altura;
}
