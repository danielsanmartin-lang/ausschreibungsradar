'use strict';

// --- Pantalla de arranque --------------------------------------------------
//
// Al abrir la aplicación se hacen dos cosas, en este orden, y ninguna se puede saltar:
//
//   1. Instalar la versión nueva del programa, si la hay. Primero, porque la búsqueda
//      tiene que correr ya con el código nuevo, y porque instalar reinicia la
//      aplicación: buscar antes sería buscar para nada.
//   2. Traer lo publicado desde la última vez. Antes esto no lo hacía nadie y había que
//      acordarse de pulsar «Jetzt suchen».
//
// Lo que se ve mientras tanto es el progreso de verdad —la misma frase que escribe la
// terminal—, no un «cargando» fijo.
//
// Hay dos salidas manuales, y las dos aparecen solo cuando hacen falta: cuando la
// búsqueda pasa de dos minutos —va lenta, se explica por qué y se recomienda esperar,
// ver `pintarLentitud()`— y cuando algo deja de dar señales de vida, ver
// `vigilarCuelgue()`. Hay además dos casos en los que no se espera, porque no son
// saltarse nada:
//   - la carga inicial larga (la etapa 2, dos años de histórico) no se espera aquí: se
//     entra y la narra el aviso de la cabecera, que dice «du kannst schon arbeiten». La etapa
//     1, la de unos minutos, sí: es la que llena una instalación nueva;
//   - si ya se buscó hace menos de diez minutos no se vuelve a buscar: la búsqueda ya
//     está hecha, y abrir y cerrar la ventana no debería costar un minuto cada vez.
//     La versión, en cambio, se comprueba siempre: es una sola pregunta a GitHub.

let enArranque = true;

// Cuánto vale una búsqueda antes de repetirla, en minutos. Lo que se publique en diez
// minutos no justifica esperar otro minuto delante de una pantalla de espera.
const MINUTOS_FRESCO = 10;

// Cuánto sin ninguna señal de vida antes de ofrecer la salida. Tres minutos y no
// menos: se esperan hasta dos minutos en cada intento de conexión antes de reintentar, y
// eso es lentitud, no un cuelgue. Por encima de eso, lo que no
// contesta no va a contestar.
const SIN_SENALES_MS = 3 * 60 * 1000;

let ultimaSenal = Date.now();
let ultimaHuella = '';

function cerrarArranque() {
  if (!enArranque) return;
  enArranque = false;
  $('arranque').hidden = true;
  // Se entra: lo que hay ahora pasa a ser «la última vez» para la próxima. Sin esperar
  // la respuesta, y sin quejarse si no llega: lo peor que pasa es que la próxima vez
  // «Seit dem letzten Mal» cuente un poco de más.
  fetch('/api/resumen/apertura', { method: 'POST',
    headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
  // Si la búsqueda sigue por detrás, que lo diga la cabecera desde ya y no al siguiente
  // tic del vigilante.
  if (vigilando) estadoBusqueda().then((d) => d && d.en_marcha && pintarCarga(d.detalle, d.explicacion));
  // Ya dentro: si algo de lo que sigues se ha adjudicado, o se acerca una relicitación,
  // se dice ahora.
  avisarAdjudicaciones();
}

// --- Avisos al entrar ----------------------------------------------------------
//
// Al entrar (y al terminar una búsqueda con la app abierta), un diálogo con:
// - las llamadas apuntadas para hoy en Vencimientos (ver `radar/avisos_llamadas.py`);
// - cada licitación que sigues o en la que te has presentado y tiene adjudicatario
//   nuevo: quién ganó y por cuánto (ver `radar/avisos_adjudicacion.py`);
// - las relicitaciones esperadas cuya ventana se abre: el momento de llamar al cliente
//   antes de que salga el pliego (ver `radar/relicitacion.py`);
// - lo que sigues y ha cambiado: plazo ampliado o adelantado, documentos nuevos,
//   rectificación o anulación (ver `radar/avisos_cambios.py`).
// Solo se quita con «OK», que apunta lo enseñado en el servidor para no volver a avisar.
// Pulsar un elemento con ficha hace lo mismo que «OK» y abre esa ficha.

// Lo que hay en pantalla, para apuntarlo al pulsar «OK»; null si no está abierto.
let avisosEnPantalla = null;

function itemAviso(que, quien, linea, clase = 'gano', id = null) {
  const li = document.createElement('li');
  li.append(crear('span', 'que', que || 'Ausschreibung ohne Titel'),
            crear('span', 'quien', quien || ''), crear('span', clase, linea));
  if (id != null) {
    li.classList.add('con-ficha');
    li.tabIndex = 0;
    li.title = 'Details öffnen (schließt den Hinweis wie „OK“)';
    const abrir = () => { cerrarAdjudicaciones(); abrirPanel(id); };
    li.addEventListener('click', abrir);
    li.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); abrir(); }
    });
  }
  return li;
}

// Lo que ha cambiado de un expediente que sigues, en una línea.
function textoCambios(cambios) {
  return cambios.map((c) => {
    if (c.tipo === 'anulada') return 'Zurückgezogen';
    if (c.tipo === 'resuelta') return 'Aufgehoben, ohne Zuschlag beendet';
    if (c.tipo === 'cierre_inminente') {
      if (c.dias === 0) return 'Frist endet heute';
      if (c.dias === 1) return 'Frist endet morgen';
      return `Frist endet in ${c.dias} Tagen (${fmtFecha(c.ahora)})`;
    }
    if (c.tipo === 'plazo_ampliado') {
      return `Frist verlängert: vom ${fmtFecha(c.antes)} auf den ${fmtFecha(c.ahora)}`;
    }
    if (c.tipo === 'plazo_adelantado') {
      return `Frist vorgezogen: vom ${fmtFecha(c.antes)} auf den ${fmtFecha(c.ahora)}`;
    }
    if (c.tipo === 'plazo_publicado') return `Angebotsfrist steht fest: ${fmtFecha(c.ahora)}`;
    if (c.tipo === 'evaluacion') return 'Jetzt in Wertung';
    if (c.tipo === 'importe_cambiado') {
      return `Auftragswert geändert: von ${fmtImporte(c.antes)} auf ${fmtImporte(c.ahora)}`;
    }
    if (c.tipo === 'documentos') {
      return c.n === 1 ? 'Eine neue Vergabeunterlage'
        : `${c.n} neue Vergabeunterlagen`;
    }
    if (c.tipo === 'rectificacion') {
      return c.n === 1 ? 'Berichtigung veröffentlicht'
        : `${c.n} Berichtigungen veröffentlicht`;
    }
    return '';
  }).filter(Boolean).join(' · ');
}

async function avisarAdjudicaciones() {
  if (avisosEnPantalla || enArranque) return;
  let r;
  try {
    r = await pedirJSON('/api/avisos-al-abrir');
  } catch {
    return;
  }
  const adj = (r && r.adjudicaciones) || [];
  const reli = (r && r.relicitaciones) || [];
  const camb = (r && r.cambios) || [];
  const llam = (r && r.llamadas) || [];
  // Dos llamadas casi a la vez (entrar y terminar la búsqueda): solo pinta la primera.
  if (![adj, reli, camb, llam].some((l) => l.length) || avisosEnPantalla || enArranque) return;
  avisosEnPantalla = { adjudicaciones: adj.map((a) => a.clave),
                       relicitaciones: reli.map((a) => a.clave),
                       cambios: camb.map((a) => a.clave),
                       llamadas: llam.map((a) => a.clave) };
  const titulos = [];
  if (llam.length) {
    titulos.push(llam.length === 1 ? 'Heute steht ein Anruf an' : `Heute stehen ${llam.length} Anrufe an`);
  }
  if (camb.length) {
    titulos.push(camb.length === 1 ? 'Eine beobachtete Ausschreibung hat sich geändert'
      : `${camb.length} beobachtete Ausschreibungen haben sich geändert`);
  }
  if (adj.length) {
    titulos.push(adj.length === 1 ? 'Zuschlag bei einer beobachteten Ausschreibung'
      : `Zuschlag bei ${adj.length} beobachteten Ausschreibungen`);
  }
  if (reli.length) {
    titulos.push(reli.length === 1 ? 'Eine Neuausschreibung steht bevor'
      : `${reli.length} Neuausschreibungen stehen bevor`);
  }
  $('adjudicadas-titulo').textContent = titulos.join(' · ');
  const lista = $('adjudicadas-lista');
  lista.textContent = '';
  // Con más de un tipo de aviso, cada uno con su encabezado.
  const varios = [adj, reli, camb, llam].filter((l) => l.length).length > 1;
  if (llam.length && varios) lista.appendChild(crear('li', 'seccion', 'Anrufe für heute'));
  for (const a of llam) {
    lista.appendChild(itemAviso(a.objeto,
      [a.organo, a.organo_telefono, a.organo_email].filter(Boolean).join(' · '),
      `Wieder anrufen am ${fmtFecha(a.llamar_el)}` + (a.nota ? `: ${a.nota}` : ''),
      'cuando', a.id));
  }
  // Primero lo que cambia en lo que sigues: un plazo que se mueve es lo más urgente.
  if (camb.length && varios) lista.appendChild(crear('li', 'seccion', 'Änderungen bei Beobachtetem'));
  for (const c of camb) {
    lista.appendChild(itemAviso(c.objeto, c.organo, textoCambios(c.cambios), 'cambio', c.id));
  }
  if (adj.length && varios) lista.appendChild(crear('li', 'seccion', 'Zuschläge'));
  for (const a of adj) {
    lista.appendChild(itemAviso(a.objeto, a.organo, `Zuschlag an ${a.adjudicatario}`
      + (a.importe_adjudicacion != null ? ` für ${fmtImporte(a.importe_adjudicacion)}` : '')
      + (a.fecha_adjudicacion ? ` · ${fmtFecha(a.fecha_adjudicacion)}` : ''), 'gano', a.id));
  }
  if (reli.length && varios) lista.appendChild(crear('li', 'seccion', 'Anstehende Neuausschreibungen'));
  for (const a of reli) {
    const cuando = a.abierta ? `Müsste jetzt erscheinen (${a.texto})`
      : `Erwartet: ${a.texto}`;
    lista.appendChild(itemAviso(a.objeto,
      [a.organo, a.adjudicatario ? `aktuell: ${a.adjudicatario}` : ''].filter(Boolean).join(' · '),
      `${cuando}. Guter Zeitpunkt für einen Anruf. ` +
        `Zuverlässigkeit ${ETIQUETA_CONFIANZA[a.confianza] || a.confianza}: ${a.motivo}.`,
      'cuando'));
  }
  $('adjudicadas').hidden = false;
  // Que se lea desde el título: enfocar «OK» sin más bajaba hasta el final de la lista.
  $('adjudicadas').scrollTop = 0;
  $('adjudicadas-ok').focus({ preventScroll: true });
}

function cerrarAdjudicaciones() {
  if (!avisosEnPantalla) return;
  const vistos = avisosEnPantalla;
  avisosEnPantalla = null;
  $('adjudicadas').hidden = true;
  // Sin esperar: si no llegara, lo peor es que la próxima vez se vuelva a avisar.
  fetch('/api/avisos-al-abrir/vistos', { method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(vistos) }).catch(() => {});
}

// A partir de cuánto se dice que la búsqueda va lenta y se ofrece entrar. Dos minutos:
// una búsqueda normal con las fuentes contestando bien tarda alrededor de uno.
const LENTA_TRAS_S = 120;

function pintarLentitud(det, explicacion) {
  const lenta = Boolean(det && det.segundos >= LENTA_TRAS_S) && $('arranque-colgado').hidden;
  $('arranque-lenta').hidden = !lenta;
  if (lenta) {
    $('arranque-lenta-porque').textContent = explicacion ||
      'Das amtliche Portal antwortet manchmal sehr langsam. Was schon angekommen ist, ' +
      'bleibt gespeichert.';
  }
}

// Algo ha cambiado en lo que se está esperando: bytes, fase, fichas, versión. Se
// compara la huella y no el hecho de haber contestado, porque un proceso atascado sigue
// dejando su última instantánea en disco y el servidor la sirve igual de bien.
function senalDeVida(quien, huella) {
  const nueva = `${quien}|${huella}`;
  if (nueva === ultimaHuella) return;
  ultimaHuella = nueva;
  ultimaSenal = Date.now();
  $('arranque-colgado').hidden = true;
}

// Sin `segundos`, que cambia en cada instantánea aunque no se mueva nada más: con él,
// una descarga clavada parecería viva para siempre.
function huellaDetalle(det) {
  if (!det) return '';
  // Con varias a la vez, los campos de arriba son los de una sola: si esa se para y las
  // demás siguen, no está colgada.
  const fuentes = (det.fuentes || []).map((f) => [f.estado, f.fase, f.bytes, f.fichas]);
  return [det.etapa, det.fuente, det.tarea, det.fase, det.bytes, det.paginas,
          det.fichas, det.subtarea, ...fuentes].join('·');
}

// Por reloj y no por los tics de ningún vigilante: si lo que falla es el propio
// servidor, las peticiones fallan sin contar nada y esto tiene que seguir mirando.
function vigilarCuelgue() {
  const reloj = setInterval(() => {
    if (!enArranque) {
      clearInterval(reloj);
      return;
    }
    const callado = Date.now() - ultimaSenal;
    if (callado < SIN_SENALES_MS) return;
    $('arranque-colgado-txt').textContent =
      `Seit ${fmtDuracion(callado / 1000)} kommt kein Lebenszeichen: Offenbar hängt etwas ` +
      'fest. Du kannst mit dem arbeiten, was schon da ist; beim nächsten Öffnen der App ' +
      'wird es erneut versucht.';
    $('arranque-colgado').hidden = false;
    // Una sola salida a la vista: dos botones de entrar con textos distintos confunden.
    $('arranque-lenta').hidden = true;
  }, 5000);
}

function pasoArranque(texto) {
  $('arranque-paso').textContent = texto;
}

function pintarArranque(det) {
  // En la primera vez, qué trae la etapa y lo que cuesta, con el texto de
  // `pipeline.ETAPAS_PRIMERA_CARGA`: es lo que convierte unos minutos de espera en algo
  // que se entiende.
  if (det && det.etapas && det.etiqueta && !$('arranque-explica').hidden) {
    $('arranque-explica-etapa').textContent =
      `Gerade: „${det.etiqueta}“ – ${det.coste || 'ein paar Minuten'}.`;
  }
  $('arranque-frase').textContent = fraseProgreso(det);
  barraProgreso($('arranque-barra'), det);
  pintarFuentes($('arranque-fuentes'), $('arranque-barra'), det);
  $('arranque-tiempo').textContent = fraseTiempo(det);
}

function buscadoHaceMenosDe(iso, minutos) {
  if (!iso) return false;
  const cuando = new Date(iso);
  if (isNaN(cuando)) return false;
  return (Date.now() - cuando.getTime()) < minutos * 60 * 1000;
}

const dormir = (ms) => new Promise((r) => setTimeout(r, ms));

async function pedirJSON(url, opciones) {
  return (await fetch(url, opciones)).json();
}

async function estadoBusqueda() {
  try {
    return await pedirJSON('/api/busqueda-estado');
  } catch {
    return null;
  }
}

// --- Paso 1: la versión ------------------------------------------------------

// Las fases que no son descarga no tienen frase propia en `progreso._frase()`, que
// está pensado para las fuentes de datos. Para estas cuatro se dice aquí.
const FRASES_ACTUALIZACION = {
  comprobando: 'GitHub wird nach der neuesten Version gefragt.',
  verificando: 'Es wird geprüft, ob der Download der veröffentlichten Version entspricht.',
  descomprimiendo: 'Die neue App wird entpackt.',
  sustituyendo: 'Die neue Version wird eingesetzt. Die bisherige bleibt daneben gesichert.',
};

function pintarInstalacion(det) {
  const propia = det && FRASES_ACTUALIZACION[det.fase];
  if (propia) {
    $('arranque-frase').textContent = propia;
    barraProgreso($('arranque-barra'), null);
  } else {
    pintarArranque(det);
    if (!det) $('arranque-frase').textContent = 'Installation wird vorbereitet …';
  }
}

// El motivo va en la cabecera y no en un diálogo: no hay nada que decidir, solo que
// saber por qué se sigue en la versión de antes.
function avisarVersionNoInstalada(version, mensaje) {
  const caja = $('aviso-version');
  caja.hidden = false;
  caja.innerHTML = '<p><strong></strong> <span class="pista"></span></p>';
  caja.querySelector('strong').textContent =
    `Version ${version} konnte nicht installiert werden.`;
  caja.querySelector('.pista').textContent =
    (mensaje || 'Ein Grund wurde nicht genannt.') +
    ' Beim nächsten Öffnen der App wird es erneut versucht.';
}

// Devuelve true si la aplicación se está reiniciando con la versión nueva: entonces no
// hay que seguir con nada más, esta página está a punto de desaparecer.
async function instalarVersionNueva() {
  pasoArranque('Schritt 1 von 2 · Programmversion');
  $('arranque-titulo').textContent = 'Suche nach einer neuen Version';
  pintarInstalacion({ fase: 'comprobando' });

  let info;
  try {
    info = await pedirJSON('/api/actualizacion');
  } catch {
    return false;  // sin servidor no hay nada que instalar; lo dirá la bandeja
  }
  // Se guarda para el resumen del final, que dice en qué versión estás y si es la
  // última: es la misma pregunta a GitHub, no hace falta repetirla.
  infoVersion = info;
  // Sin red o sin releases no se puede instalar nada. No es saltarse el paso: es que
  // no ha habido respuesta, y quedarse aquí esperándola no la va a traer.
  if (!info.hay_nueva) return false;

  const version = info.version_nueva;
  versionAnterior = info.version_actual;
  const tienes = `Installiert ist Version ${info.version_actual}.`;
  $('arranque-titulo').textContent = `Version ${version} wird installiert`;
  $('arranque-tiempo').textContent = tienes;
  let lanzada;
  try {
    lanzada = await pedirJSON('/api/actualizacion', { method: 'POST' });
  } catch {
    lanzada = { ok: false, mensaje: 'Der Radar antwortet nicht.' };
  }
  if (!lanzada.ok) {
    avisarVersionNoInstalada(version, lanzada.mensaje);
    return false;
  }

  let resultado = null;
  while (enArranque) {
    await dormir(1000);
    let e;
    try {
      e = await pedirJSON('/api/actualizacion/estado');
    } catch {
      continue;  // un tic sin contestar no es un cuelgue; muchos seguidos, sí
    }
    senalDeVida('version', `${e.en_marcha}|${huellaDetalle(e.detalle)}`);
    if (e.en_marcha) {
      pintarInstalacion(e.detalle);
      if (!$('arranque-tiempo').textContent) $('arranque-tiempo').textContent = tienes;
      continue;
    }
    resultado = e.resultado;
    break;
  }
  if (!enArranque) return false;

  // `sin_cambios` es que otra ventana la instaló mientras tanto: no hay nada que
  // avisar, y el reinicio ya lo hará quien la instaló.
  if (!resultado || !resultado.ok || resultado.sin_cambios) {
    if (!resultado || !resultado.sin_cambios) {
      avisarVersionNoInstalada(version, resultado && resultado.mensaje);
    }
    return false;
  }

  $('arranque-titulo').textContent = `Neustart mit Version ${version}`;
  $('arranque-frase').textContent =
    'Installiert. Die App öffnet sich gleich von selbst wieder; deine Datenbank, dein ' +
    'Bearbeitungsstatus und deine Suchbegriffe bleiben unverändert.';
  barraProgreso($('arranque-barra'), null);
  $('arranque-tiempo').textContent = '';
  return reiniciarConVersion(version, resultado.app_nueva);
}

// El puente con la ventana de macOS, si la hay. En el navegador no existe.
// Lo que sabe hacer la ventana nativa. Lo declara ella al cargar la página
// (`window.radarVentana`, ver `Radar.swift`); las de antes de la 2.4.1 no declaran nada.
function ventanaPuede(capacidad) {
  const v = window.radarVentana;
  return Boolean(v && Array.isArray(v.puede) && v.puede.includes(capacidad));
}

function ventanaNativa() {
  return window.webkit && window.webkit.messageHandlers &&
    window.webkit.messageHandlers.radar;
}

// El número del icono de la aplicación en el Dock: lo mismo que «N neue» de la barra
// lateral, más las consultas previas que sigues cuyo pliego ha salido. Lo pone la ventana
// de macOS; en el navegador no hay icono al que ponérselo.
let ultimaInsignia = null;
function avisarIcono(n) {
  const nativa = ventanaNativa();
  const numero = Math.max(0, Number(n) || 0);
  if (!nativa || numero === ultimaInsignia) return;
  ultimaInsignia = numero;
  nativa.postMessage({ accion: 'insignia', numero });
}

// Con la aplicación abierta todo el día, quien busca cada N horas es el servidor
// (`radar/automatica.py`), no esta página: con la ventana cerrada WebKit ralentiza los
// temporizadores de una página que no se ve. Aquí solo se está atento a dos cosas:
//   - si hay una búsqueda en marcha que nadie está vigilando —la ha lanzado el servidor,
//     la tarea de las mañanas o `start.command`—, se vigila, para que la cabecera cuente
//     cómo va y al terminar salga «Abruf fertig: N neue Ausschreibungen». Si ha empezado y
//     terminado entre dos miradas, se cuenta igual;
//   - cada pocos minutos se refrescan las cifras y el número del icono.
// Nada de esto corre con la pantalla de arranque delante: ahí ya se está esperando.
const SEGUNDOS_ENTRE_MIRADAS = 60;
const MIRADAS_POR_REFRESCO = 5;
let miradas = 0;
async function mirarSiHaBuscado() {
  if (enArranque || vigilancia) return;
  const d = await estadoBusqueda();
  if (d && d.en_marcha) {
    vigilarBusqueda();
    return;
  }
  if (d && d.ultima_busqueda) {
    if (busquedaAtendida === null) busquedaAtendida = d.ultima_busqueda;
    if (d.ultima_busqueda !== busquedaAtendida) {
      await trasLaBusqueda(d.ultima_busqueda);
      return;
    }
  }
  if (++miradas % MIRADAS_POR_REFRESCO === 0) cargarResumen();
}
setInterval(mirarSiHaBuscado, SEGUNDOS_ENTRE_MIRADAS * 1000);

// Lo llama la ventana de macOS al pulsar el aviso de «N neue Ausschreibungen»: la
// Bandeja con solo lo nuevo, que es lo que el aviso acaba de contar.
window.verNovedades = async () => {
  if (enArranque) return;
  await cargarResumen();
  soloNovedades = true;
  $('tab-novedades').classList.add('activo');
  mostrarVista('bandeja');
  await cargarLista();
};

async function reiniciarConVersion(version, appNueva) {
  const nativa = ventanaNativa();
  if (appNueva) {
    // La app empaquetada: el cambio de un bundle por otro solo lo puede hacer la
    // ventana, cerrándose. Si no hay ventana —no debería pasar: esa copia no tiene
    // start.command— se dice y se sigue.
    if (nativa) {
      nativa.postMessage({ accion: 'instalar-app', ruta: appNueva, version });
      return true;
    }
    avisarVersionNoInstalada(version,
      `Sie liegt fertig geladen unter ${appNueva}, aber nur die macOS-App kann sie ` +
      'einsetzen.');
    return false;
  }
  if (nativa) {
    // Copia de trabajo dentro de la ventana: ella rehace el .app con el código nuevo y
    // se vuelve a abrir. Si no puede rehacerse, llama a `reiniciarServidorYRecargar()`.
    nativa.postMessage({ accion: 'reiniciar', version });
    return true;
  }
  await reiniciarServidorYRecargar();
  return true;
}

// La versión que ejecutaba el servidor antes de instalar. Es con lo que se sabe que el
// reinicio ha terminado: cuando el servidor deja de decir esta.
let versionAnterior = null;

// Reinicia el proceso de Python (mismo PID, código nuevo) y recarga esta página cuando
// el servidor ya es otro. Es el camino del navegador, y el de reserva de la ventana de
// macOS cuando no consigue rehacerse.
//
// Se espera a que deje de ser la versión vieja, no a que sea la nueva: la etiqueta
// puede llevar «v» delante o no, y una versión futura podría no tener siquiera este
// endpoint —un 404 también dice que ya no es el servidor de antes—.
async function reiniciarServidorYRecargar() {
  try {
    await fetch('/api/reiniciar', { method: 'POST' });
  } catch { /* si ya se está reiniciando, no contesta: es lo esperado */ }
  for (;;) {
    await dormir(1000);
    let r;
    try {
      r = await fetch('/api/actualizacion/estado');
    } catch {
      continue;  // todavía arrancando
    }
    if (r.status === 404) break;
    let e;
    try {
      e = await r.json();
    } catch {
      continue;
    }
    if (e.version !== versionAnterior) break;
  }
  location.reload();
}
window.reiniciarServidorYRecargar = reiniciarServidorYRecargar;

// --- Novedades tras actualizar ---------------------------------------------
//
// Cuando la aplicación se reabre con una versión nueva, la pantalla de arranque lo dice
// y enseña qué ha cambiado desde la que se tenía, mientras el paso 2 sigue buscando
// debajo. Al terminar no se cierra sola: espera a «Weiter», porque hay algo que leer
// y quitarlo de delante en mitad de una frase es peor que no haberlo puesto.

// Texto con `**negrita**` y `` `código` `` —lo que conservan las notas de la release—
// pintado con `textContent`, trozo a trozo. Las notas vienen de GitHub y no se
// interpretan como HTML.
function textoConFormato(el, texto) {
  for (const trozo of String(texto).split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
    if (!trozo) continue;
    let nodo;
    if (trozo.startsWith('**') && trozo.endsWith('**') && trozo.length > 4) {
      nodo = document.createElement('strong');
      nodo.textContent = trozo.slice(2, -2);
    } else if (trozo.startsWith('`') && trozo.endsWith('`') && trozo.length > 2) {
      nodo = document.createElement('code');
      nodo.textContent = trozo.slice(1, -1);
    } else {
      nodo = document.createTextNode(trozo);
    }
    el.appendChild(nodo);
  }
  return el;
}

function enlaceExterno(url, texto) {
  const a = document.createElement('a');
  a.href = url;
  a.target = '_blank';
  a.rel = 'noopener noreferrer';
  a.textContent = texto;
  return a;
}

function subtituloNovedades(n, buscando) {
  if (n.bienvenida) {
    return 'Das steckt in der Version, mit der du startest' +
      (buscando ? '; während du liest, läuft darunter schon die Erstbefüllung.' : '.');
  }
  return (n.desde ? `Du hattest Version ${n.desde}. Das ist seitdem neu` :
                    'Das ist neu in dieser Version') +
    (buscando ? '; während du liest, sucht der Radar darunter weiter nach Ausschreibungen.' : '.');
}

// Tras una actualización, o la primera vez que se abre (`bienvenida`): en las dos se
// cuenta qué trae la versión, y en las dos «Weiter» la da por vista.
// Una versión con sus notas: número, título, fecha y los bloques que ya ha preparado el
// servidor (`novedades.bloques`). La usan la pantalla de arranque y el historial.
function seccionVersion(v) {
  const sec = document.createElement('section');
  sec.className = 'novedades-version';
  const h = document.createElement('h3');
  const num = document.createElement('span');
  num.className = 'novedades-num';
  num.textContent = `v${v.version}`;
  h.appendChild(num);
  if (v.titulo) h.appendChild(document.createTextNode(' ' + v.titulo));
  sec.appendChild(h);
  if (v.fecha) {
    const f = document.createElement('p');
    f.className = 'novedades-fecha';
    f.textContent = 'veröffentlicht am ' + fmtFecha(v.fecha);
    sec.appendChild(f);
  }
  let ul = null;
  for (const b of v.bloques || []) {
    if (b.tipo === 'punto') {
      if (!ul) {
        ul = document.createElement('ul');
        sec.appendChild(ul);
      }
      ul.appendChild(textoConFormato(document.createElement('li'), b.texto));
      continue;
    }
    ul = null;
    const el = document.createElement(b.tipo === 'titulo' ? 'h4' : 'p');
    sec.appendChild(textoConFormato(el, b.texto));
  }
  return sec;
}

// --- Historial de versiones ------------------------------------------------
//
// Al pie de la barra lateral: todas las versiones publicadas, con sus notas. La que tienes
// instalada va marcada, y si hay una más nueva sin instalar se dice, con la forma de
// traerla: se instala sola al abrir la aplicación.
async function cargarVersiones() {
  const carga = empezarCarga('lista-versiones');
  $('versiones-estado').textContent = '';
  let d;
  try {
    d = await pedirJSON('/api/historial-versiones');
  } catch {
    d = { versiones: [], error: 'Der Radar antwortet nicht.' };
  }
  if (!carga.terminar()) return;
  const lista = $('lista-versiones');
  lista.textContent = '';

  const estado = $('versiones-estado');
  const pendientes = (d.versiones || []).filter((v) => v.sin_instalar);
  estado.textContent = d.version ? `Installiert ist Version ${d.version}.` : '';
  if (pendientes.length) {
    estado.textContent += (pendientes.length === 1 ? ' Eine neuere Version ist noch nicht installiert'
      : ` ${pendientes.length} neuere Versionen sind noch nicht installiert`) +
      ': Beim nächsten Öffnen der App aktualisiert sie sich von selbst.';
  }

  if (!(d.versiones || []).length) {
    const p = crear('p', 'vacio',
      (d.error ? 'Die Versionen lassen sich gerade nicht abrufen. ' : '') + 'Du findest sie auf der ');
    if (d.url) p.appendChild(enlaceExterno(d.url, 'Versionsseite'));
    p.appendChild(document.createTextNode('.'));
    lista.appendChild(p);
    return;
  }
  for (const v of d.versiones) {
    const sec = seccionVersion(v);
    if (v.instalada || v.sin_instalar) {
      sec.classList.add(v.instalada ? 'instalada' : 'sin-instalar');
      sec.querySelector('h3').appendChild(
        pildora(v.instalada ? 'installiert' : 'nicht installiert',
                { clase: v.instalada ? 'version-tuya' : 'version-nueva' }));
    }
    lista.appendChild(sec);
  }
}

function pintarNovedades(n) {
  $('arranque-caja').classList.add('con-novedades');
  $('arranque-novedades').hidden = false;
  $('novedades-titulo').textContent = n.bienvenida
    ? `Willkommen beim Ausschreibungsradar · Version ${n.hasta}`
    : `Aktualisiert auf Version ${n.hasta}`;
  $('novedades-sub').textContent = subtituloNovedades(n, true);

  const lista = $('novedades-lista');
  lista.textContent = '';
  for (const v of n.versiones || []) lista.appendChild(seccionVersion(v));

  // Sin red no hay notas, pero la actualización sí ha ocurrido: se dice y se enlaza.
  const pie = document.createElement('p');
  pie.className = 'pista novedades-pie';
  if (!(n.versiones || []).length) {
    pie.textContent = (n.error ? 'Die Neuigkeiten lassen sich gerade nicht abrufen. ' : '') +
      'Du findest sie auf der ';
    pie.appendChild(enlaceExterno(n.url, 'Versionsseite'));
    pie.appendChild(document.createTextNode('.'));
  } else if (n.mas_antiguas) {
    pie.textContent = `Dazu ${n.mas_antiguas} ältere ` +
      `${n.mas_antiguas === 1 ? 'Version' : 'Versionen'} auf der `;
    pie.appendChild(enlaceExterno(n.url, 'Versionsseite'));
    pie.appendChild(document.createTextNode('.'));
  }
  if (pie.textContent) lista.appendChild(pie);
}

// Las dos cosas han terminado: se dice qué ha traído la búsqueda y en qué versión
// estás, y se espera a «Weiter». Antes esto solo pasaba tras una actualización y el
// resto de las veces la pantalla se iba sola: se entraba sin saber si había algo nuevo.
//
// `conLicitaciones` es false cuando no hay búsqueda que resumir (la carga inicial, o
// sin servidor): entonces solo sale si hay novedades de versión que leer.
async function mostrarResumenArranque(n, conLicitaciones) {
  pasoArranque('Schritt 1 und 2 abgeschlossen');
  if (n && n.actualizada) $('novedades-sub').textContent = subtituloNovedades(n, false);
  $('arranque-titulo').textContent = primeraVez ? 'Dein Radar ist startklar' : 'Alles bereit';
  // Fuera lo que era del progreso: dejarlo vacío seguiría ocupando su hueco.
  for (const id of ['arranque-frase', 'arranque-barra', 'arranque-fuentes', 'arranque-tiempo',
                    'arranque-explica']) {
    $(id).hidden = true;
  }
  $('arranque-colgado').hidden = true;
  $('arranque-lenta').hidden = true;

  const cuerpo = $('arranque-resumen-cuerpo');
  cuerpo.textContent = '';
  if (conLicitaciones) {
    let r = null;
    try {
      r = await pedirJSON('/api/resumen-novedades?periodo=busqueda');
    } catch { /* sin resumen se entra igual: la bandeja ya está al día */ }
    if (r && !r.error) cuerpo.appendChild(bloqueResumen(r, { compacto: true }));
  }
  if (primeraVez) {
    // Lo lanza `seguirCargaInicial()` en cuanto esta pantalla está a la vista: se dice
    // ya, para que al entrar el aviso de la cabecera no pille por sorpresa.
    const p = document.createElement('p');
    p.className = 'pista';
    p.textContent = 'Im Hintergrund geht es jetzt mit zwei Jahren Historie weiter: rund 3,3 GB ' +
      'vom Bekanntmachungsservice. Je nach Leitung dauert das von einer halben Stunde bis zu ' +
      'ein paar Stunden. Du kannst schon arbeiten: Neue Einträge erscheinen von selbst, und ' +
      'oben siehst du den Fortschritt.';
    cuerpo.appendChild(p);
  }
  if (!enArranque) return;  // se ha entrado mientras se pedía el resumen
  $('arranque-version').textContent = textoVersion(n);
  $('arranque-resumen').hidden = false;
  $('arranque-continuar').focus();
}

// Solo es la versión la que se marca como vista al pulsarlo; quien cierra la aplicación
// antes vuelve a ver las novedades la próxima vez.
async function continuarArranque() {
  $('arranque-continuar').disabled = true;
  // Sin esperar la respuesta. Apuntarlo es una escritura, y la primera vez se pulsa con
  // la etapa 2 de la carga inicial ya escribiendo por detrás: medido, «Weiter» se
  // quedaba varios segundos sin hacer nada esperando su turno. Si no llega a apuntarse,
  // las novedades se vuelven a enseñar la próxima vez: no pasa nada.
  if (novedadesArranque && novedadesArranque.actualizada) {
    fetch('/api/novedades/vistas', { method: 'POST',
      headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
  }
  cerrarArranque();
}

// --- Paso 2: las licitaciones ------------------------------------------------
//
// En una instalación nueva el paso 2 es la carga inicial, la misma que hace
// `start.command`: la etapa 1 («Was gerade läuft», el mes en curso y el anterior) aquí
// delante, y la 2 («Zwei Jahre Historie») por detrás al entrar. Una búsqueda normal en una
// base vacía trae solo los últimos días, y en cuanto escribe el cursor ya no mira atrás:
// quien descargara la aplicación se quedaría con unas pocas licitaciones para siempre. Qué
// falta lo dice `etapas_pendientes`, que apunta la propia carga.

// Que esta apertura está haciendo la carga inicial: cambia los títulos y el resumen.
let primeraVez = false;
// Las etapas que esta sesión ya ha lanzado. Una que falla sigue pendiente, y sin esto se
// relanzaría en bucle; así se reintenta la próxima vez que se abra la aplicación.
const etapasLanzadas = new Set();
// Se lo pasa el vigilante a cada tic de la carga inicial, para ver cuándo pasa de la
// etapa 1 a la 2 en el mismo proceso: es lo que hace `--primera-carga` lanzado a mano
// sin `--etapas`. Solo cuenta si antes se ha visto la 1, para que la instantánea que
// dejó una carga anterior no dé la etapa por terminada antes de empezar.
let cumplirEtapa1 = null;

function esperarEtapa1() {
  let vista = false;
  const pasa = new Promise((r) => {
    cumplirEtapa1 = (det) => {
      if (det.etapa === 1) vista = true;
      else if (vista) r();
    };
  });
  return Promise.race([vigilarBusqueda(), pasa]).finally(() => { cumplirEtapa1 = null; });
}

function pintarPrimeraVez() {
  primeraVez = true;
  pasoArranque('Schritt 2 von 2 · Erstbefüllung');
  $('arranque-titulo').textContent = 'Erster Start: Dein Radar wird vorbereitet';
  $('arranque-explica').hidden = false;
}

// Devuelve true si hay una búsqueda que resumir al terminar: la que se acaba de hacer,
// la que ya estaba en marcha, o una de hace menos de diez minutos que se reutiliza.
async function buscarLoNuevo() {
  pasoArranque('Schritt 2 von 2 · neue Ausschreibungen');
  $('arranque-tiempo').textContent = '';
  let d = await estadoBusqueda();
  if (!d) return false;  // sin servidor no hay nada que esperar; que lo cuente la bandeja

  if (d.en_marcha && d.detalle && d.detalle.etapas) {
    if (d.detalle.etapa > 1) return false;  // el histórico, que tarda: no se espera
    pintarPrimeraVez();
    etapasLanzadas.add(1);
    await esperarEtapa1();
    return true;
  }

  // Ya hay una corriendo: la tarea programada de la mañana, un `start.command`, u otra
  // ventana. Se espera a esa en lugar de pedir otra, que el cerrojo rechazaría.
  if (d.en_marcha) {
    $('arranque-titulo').textContent = 'Ein laufender Abruf wird noch abgeschlossen';
    await vigilarBusqueda();
    return true;
  }

  const pendientes = d.etapas_pendientes || [];
  if (pendientes.includes(1) && !etapasLanzadas.has(1)) {
    pintarPrimeraVez();
    pintarArranque(null);
    etapasLanzadas.add(1);
    if (!(await lanzarBusqueda({ primera_carga: true, etapas: [1] }))) return false;
    await esperarEtapa1();
    return true;
  }
  if (buscadoHaceMenosDe(d.ultima_busqueda, MINUTOS_FRESCO)) return true;
  // Quedaron etapas de una vez anterior (se cerró la aplicación a medias): se terminan
  // por detrás al entrar, con `seguirCargaInicial()`, en lugar de una búsqueda normal: el
  // histórico llega hasta ayer, que es lo último que publica la fuente, así que ya trae lo
  // que traería ella.
  if (pendientes.length) return false;

  $('arranque-titulo').textContent = 'Suche nach neuen Ausschreibungen';
  pintarArranque(null);
  if (await lanzarBusqueda()) {
    await vigilarBusqueda();
    return true;
  }
  return false;
}

// Lo que contestó /api/novedades al abrir: si la versión es nueva y desde cuál se venía.
let novedadesArranque = null;

async function arrancar() {
  vigilarCuelgue();

  // En paralelo y sin esperarla: si la versión es nueva, sus novedades se pintan en
  // cuanto llegan, mientras los dos pasos siguen su curso.
  const novedades = pedirJSON('/api/novedades').catch(() => null);
  novedades.then((n) => {
    novedadesArranque = n;
    if (n && n.actualizada && enArranque) pintarNovedades(n);
  });

  // Una búsqueda que ya venía corriendo se deja terminar antes de instalar: el
  // actualizador se niega a cambiar el código por debajo de una ingesta, y con razón.
  // El histórico no, que tarda mucho más: ese se engancha directamente y la versión
  // nueva se instalará la próxima vez.
  const d = await estadoBusqueda();
  if (!d) {
    cerrarArranque();
    return;
  }
  // La etapa 1 sí se espera, en el paso 2: es la que llena una instalación nueva.
  const cargaInicial = d.en_marcha && d.detalle && d.detalle.etapas && d.detalle.etapa > 1;
  if (cargaInicial) {
    vigilarBusqueda();
    cerrarArranque();
    return;
  }
  if (d.en_marcha && !(d.detalle && d.detalle.etapas)) {
    pasoArranque('Zuerst');
    $('arranque-titulo').textContent = 'Ein laufender Abruf wird noch abgeschlossen';
    await vigilarBusqueda();
  }

  if (enArranque && await instalarVersionNueva()) return;
  const hayBusqueda = enArranque ? await buscarLoNuevo() : false;
  const n = await novedades;
  // Se ha entrado sin esperar, o la carga inicial ya ha destapado la aplicación: el
  // resumen lo dará el aviso de la cabecera cuando la búsqueda termine.
  if (!enArranque) return;
  // No se cierra sola: se enseña qué ha traído la búsqueda y la versión, y se espera a
  // «Weiter». Sin búsqueda que resumir, solo si hay novedades de versión que leer.
  if (hayBusqueda || (n && n.actualizada)) await mostrarResumenArranque(n, hayBusqueda);
  else cerrarArranque();
  await seguirCargaInicial();
}

// Lanza por detrás las etapas de la carga inicial que falten, si no hay nada en marcha.
// Se llama al terminar el arranque —con el resumen ya a la vista, para que el vigilante
// no lo cierre— y al terminar una búsqueda que corría por detrás.
async function seguirCargaInicial() {
  const d = await estadoBusqueda();
  if (!d || d.en_marcha) return;
  const resto = (d.etapas_pendientes || []).filter((e) => !etapasLanzadas.has(e));
  if (!resto.length) return;
  resto.forEach((e) => etapasLanzadas.add(e));
  await lanzarBusqueda({ primera_carga: true, etapas: resto });
}
