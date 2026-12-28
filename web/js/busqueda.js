'use strict';

// --- Buscar ahora ----------------------------------------------------------

// El texto del botón va en su propio <span>: el botón lleva dentro un <svg>, y
// asignarle `textContent` al botón entero se llevaba el icono por delante en cuanto
// empezaba la primera búsqueda.
function etiquetaBoton(texto) {
  $('buscar-ahora-txt').textContent = texto;
}

let vigilando = null;
let seVioEnMarcha = false;
let ticsVigilando = 0;

// 8 × 1,5 s: las cifras de la cabecera se refrescan cada 12 segundos mientras carga.
const TICS_POR_REFRESCO = 8;

function fmtBytes(n) {
  const mb = (n || 0) / (1024 * 1024);
  // Por debajo de un mega, en kB: una descarga lenta se pasaba minutos en «0 MB».
  if (mb < 1) return Math.round((n || 0) / 1024) + ' kB';
  return mb >= 1024
    ? (mb / 1024).toFixed(1).replace('.', ',') + ' GB'
    : Math.round(mb) + ' MB';
}

// La misma cadena que `_ritmo()` en progreso.py, para que la terminal y la pantalla no
// digan cifras distintas. `fmtBytes` no sirve aquí: redondea a MB enteros y estas
// descargas van por debajo de 2 MB/s, así que saldrían todas como «1 MB». Y por debajo de
// 1 MB/s, en kB/s: «0,0 MB/s» parece una descarga parada, y no lo está.
function fmtVelocidad(bytesPorS) {
  const kb = Math.round((bytesPorS || 0) / 1024);
  if (kb >= 1024) return (bytesPorS / (1024 * 1024)).toFixed(1).replace('.', ',') + ' MB/s';
  return kb ? `${kb} kB/s` : 'weniger als 1 kB/s';
}

// Mismo formato que la línea de la terminal: 45s, 12m, 1h 39m.
// Qué está pasando, en una frase. La compone `progreso._frase()` en Python y se usa
// tal cual en los tres sitios que lo cuentan —la terminal, la pantalla de arranque y el
// detalle del botón— para que no puedan discrepar. Lo único que se añade aquí es la
// etapa, que solo existe en la carga inicial.
function fraseProgreso(det) {
  if (!det) return 'Die Quellen werden abgefragt …';
  const etapa = det.etapas ? `Schritt ${det.etapa} von ${det.etapas}. ` : '';
  return etapa + (det.frase || det.resumen || 'Der Abruf wird vorbereitet …');
}

// Lo que lleva y lo que queda. Lo que queda lo calcula `progreso._falta_total()`, y no se
// dice hasta que hay con qué: los primeros segundos y en la carga inicial.
function fraseTiempo(det) {
  if (!det || !det.segundos) return '';
  return `Läuft seit ${fmtDuracion(det.segundos)}${det.quedan ? `, ${det.quedan}` : ''}.`;
}

// Porcentaje solo cuando se sabe por dónde va: los días, términos o anuncios que lleva de
// los que tiene, o los bytes si la fuente ha dicho cuánto pesa lo que manda. Si no, barra
// indeterminada: es más honesto que un porcentaje inventado, y al lado está la frase,
// que sí avanza.
function barraProgreso(barra, det) {
  if (det && typeof det.avance === 'number') {
    barra.max = 1;
    barra.value = det.avance;
  } else if (det && (det.fase || '').startsWith('descargando') && det.bytes_total > 0) {
    barra.max = det.bytes_total;
    barra.value = det.bytes;
  } else {
    barra.removeAttribute('value');
  }
}

// Una línea por fuente cuando se descargan a la vez, cada una con su barra, en vez de la
// barra única. El texto lo compone `progreso._detalle()`. Las líneas se reaprovechan de un
// tic al siguiente: rehacerlas reiniciaría la animación de las barras sin porcentaje.
function pintarFuentes(caja, barra, det) {
  const fuentes = (det && det.fuentes) || [];
  caja.hidden = !fuentes.length;
  barra.hidden = Boolean(fuentes.length);
  while (caja.children.length > fuentes.length) caja.lastElementChild.remove();
  fuentes.forEach((f, i) => {
    let fila = caja.children[i];
    if (!fila) {
      fila = crear('li', 'fuente-fila');
      fila.append(crear('span', 'fuente-nombre'), crear('span', 'fuente-detalle'),
                  document.createElement('progress'));
      caja.appendChild(fila);
    }
    const [nombre, detalle, suya] = fila.children;
    fila.dataset.estado = f.estado;
    nombre.textContent = f.titulo;
    detalle.textContent = f.detalle;
    suya.hidden = f.estado !== 'en_marcha';
    suya.setAttribute('aria-label', nombre.textContent);
    barraProgreso(suya, f);
  });
}

function fmtDuracion(segundos) {
  const s = Math.round(segundos || 0);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m`;
  return `${Math.floor(s / 3600)}h ${String(Math.floor((s % 3600) / 60)).padStart(2, '0')}m`;
}

// Aviso de que hay una búsqueda entrando por detrás. Dos formas:
//   - la carga inicial (`detalle.etapas` > 0), con sus etapas y lo que cuesta cada una;
//   - una búsqueda normal, en corto. Antes esta no salía —«ya se cuenta en la cabecera»—,
//     pero desde que la pantalla de arranque deja entrar sin esperar, alguien tiene que
//     decir que sigue buscando y que el resumen llegará al terminar. Mientras la pantalla
//     de arranque está delante no se pinta: lo cuenta ella.
function pintarCarga(det, explicacion) {
  const caja = $('carga');
  if (!det || enArranque) {
    caja.hidden = true;
    return;
  }
  caja.hidden = false;
  $('carga-etapa').closest('label').hidden = !det.etapas;
  if (!det.etapas) {
    $('carga-titulo').textContent = 'Es wird noch nach neuen Ausschreibungen gesucht';
    $('carga-detalle').textContent = explicacion ||
      'Du kannst solange weiterarbeiten: Am Ende steht hier, was neu ist.';
    $('carga-latido').textContent =
      `${det.frase || det.resumen || ''} ${fraseTiempo(det)}`.trim();
    pintarBarraTarea(det);
    return;
  }

  $('carga-titulo').textContent =
    `Die Historie wird geladen · Schritt ${det.etapa} von ${det.etapas}` +
    (det.etiqueta ? ` · ${det.etiqueta}` : '');
  // Qué cubre esta etapa y lo que va a tardar. Decir de antemano que son dos horas es
  // lo que evita que una espera normal se lea como un cuelgue.
  $('carga-detalle').textContent = [
    det.detalle_etapa ? det.detalle_etapa.charAt(0).toUpperCase() + det.detalle_etapa.slice(1) + '.' : '',
    det.coste ? `Aufwand für diesen Schritt: ${det.coste}.` : '',
    'Du kannst solange weiterarbeiten: Die Ausschreibungen erscheinen von selbst.',
  ].filter(Boolean).join(' ');
  // La frase la compone el indicador en Python, para que la terminal y esto cuenten lo
  // mismo. Aquí solo se le añade el reloj, que es lo que demuestra que avanza.
  $('carga-latido').textContent =
    `${det.frase || det.resumen || ''} ${fraseTiempo(det)}`.trim();

  $('carga-etapa-txt').textContent = `Schritt ${det.etapa} von ${det.etapas}`;
  const etapa = $('carga-etapa');
  etapa.max = det.etapas;
  etapa.value = Math.max(0, det.etapa - 1);
  pintarBarraTarea(det);
}

// La barra de lo que se está haciendo ahora mismo: bytes, ficheros del ZIP o nada.
function pintarBarraTarea(det) {
  const barra = $('carga-tarea');
  const txt = $('carga-tarea-txt');
  pintarFuentes($('carga-fuentes'), barra.closest('label'), det);
  const quien = det.titulo || det.fuente || 'wird vorbereitet';
  const descargando = (det.fase || '').startsWith('descargando');
  if (typeof det.avance === 'number') {
    barraProgreso(barra, det);
    txt.textContent = quien;
  } else if (descargando && det.bytes_total > 0) {
    barra.max = det.bytes_total;
    barra.value = det.bytes;
    txt.textContent = `${fmtBytes(det.bytes)} von ${fmtBytes(det.bytes_total)} geladen`;
  } else if (descargando) {
    // La descarga manda sobre el contador de ficheros aunque este traiga números: son
    // los del ZIP del año anterior, y dejarlos pintados es lo que hacía parecer que la
    // aplicación se había quedado clavada al 100%.
    barra.removeAttribute('value');
    txt.textContent =
      `${fmtBytes(det.bytes)} geladen` +
      (det.bytes_por_s ? ` · ${fmtVelocidad(det.bytes_por_s)}` : '') +
      ' — der Server nennt die Größe nicht, daher ohne Prozentangabe';
  } else if (det.subtareas > 0) {
    barra.max = det.subtareas;
    barra.value = det.subtarea;
    txt.textContent = `Datei ${det.subtarea} von ${det.subtareas} im ZIP`;
  } else {
    // Sin total conocido la barra se deja indeterminada: es más honesto que
    // inventarse un porcentaje que no significa nada.
    barra.removeAttribute('value');
    txt.textContent = quien;
  }
}

// Devuelve true si al salir hay una búsqueda corriendo, que es lo que necesita saber
// la pantalla de arranque para decidir si espera o entra directamente.
async function lanzarBusqueda(opciones = {}) {
  const btn = $('buscar-ahora');
  let r, d;
  try {
    r = await fetch('/api/buscar', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(opciones),
    });
    d = await r.json();
  } catch {
    $('ultima-busqueda').textContent = 'Der Radar ist nicht erreichbar';
    return false;
  }
  if (!r.ok) {
    // 409 = ya hay una en marcha; no es un error, solo hay que esperarla. Pasa a
    // diario durante la carga inicial, que dura horas y tiene el cerrojo tomado.
    $('ultima-busqueda').textContent = r.status === 409
      ? 'wird bereits geladen; bitte abwarten'
      : (d.error || 'Der Abruf konnte nicht gestartet werden.');
    if (r.status === 409) {
      vigilarBusqueda();
      return true;
    }
    return false;
  }
  btn.disabled = true;
  etiquetaBoton('Wird gesucht …');
  // Antes de que el vigilante dé su primera vuelta pasa segundo y medio, y un botón
  // que se apaga sin decir nada durante segundo y medio parece un botón roto.
  pintarProgresoBusqueda(null);
  vigilarBusqueda();
  return true;
}

// El detalle debajo del botón de «Términos de búsqueda». Se pinta siempre que hay algo
// en marcha, la haya lanzado el botón o no: si entras ahí mientras corre la carga
// inicial, tiene que decirte por qué el botón está desactivado.
function pintarProgresoBusqueda(det) {
  $('busqueda-progreso').hidden = false;
  $('busqueda-frase').textContent = `${fraseProgreso(det)} ${fraseTiempo(det)}`.trim();
  barraProgreso($('busqueda-barra'), det);
  pintarFuentes($('busqueda-fuentes'), $('busqueda-barra'), det);
}

function ocultarProgresoBusqueda() {
  $('busqueda-progreso').hidden = true;
}

// Devuelve una promesa que se cumple cuando la búsqueda termina, con la bandeja ya
// recargada. La pantalla de arranque la espera; el botón no, que para eso tiene su
// propio detalle debajo. Si ya había un vigilante, se devuelve su misma promesa: dos
// intervalos sobre el mismo estado se pisarían el botón.
let vigilancia = null;

// La última búsqueda de la que esta página ya ha dado cuenta. Con ella se descubren las que
// lanza el servidor y duran menos de lo que se tarda en mirar (ver `mirarSiHaBuscado`).
let busquedaAtendida = null;

// Ha terminado una búsqueda: se recarga lo que se está viendo y se cuenta qué ha traído.
async function trasLaBusqueda(cuando) {
  busquedaAtendida = cuando;
  // Lo primero: si está abierta, es lo que se está mirando.
  if (!$('ventana-busqueda').hidden) pintarVentanaBusqueda();
  await cargarResumen();
  await cargarLista();
  // Si la pantalla de arranque ya no está —se entró sin esperar, o es la búsqueda
  // de «Jetzt suchen»—, nadie más va a contar lo que ha traído.
  if (!enArranque) avisarBusquedaTerminada();
  if (vistaActual === 'resumen') cargarResumenVista();
  if (vistaActual === 'hoy') cargarHoy();
  if (vistaActual === 'sda') cargarSda();
}

function vigilarBusqueda() {
  if (vigilancia) return vigilancia;
  let cumplir;
  vigilancia = new Promise((r) => { cumplir = r; });
  const btn = $('buscar-ahora');
  seVioEnMarcha = false;
  ticsVigilando = 0;
  // Al segundo, como las fechas del servidor, que es esta misma máquina.
  const desde = Math.floor(Date.now() / 1000) * 1000;
  // El aviso de la búsqueda anterior ya no vale: va a haber otro.
  $('busqueda-terminada').hidden = true;

  vigilando = setInterval(async () => {
    let d;
    try {
      d = await (await fetch('/api/busqueda-estado')).json();
    } catch {
      return;  // el servidor puede tardar un instante; se reintenta al siguiente tic
    }
    if (d.en_marcha) {
      seVioEnMarcha = true;
      const det = d.detalle;
      // La última línea del registro cuenta como señal de vida: al principio de una
      // búsqueda la instantánea todavía no existe, pero el registro ya escribe.
      senalDeVida('busqueda', huellaDetalle(det) + (d.progreso || []).slice(-1));
      btn.disabled = true;
      etiquetaBoton(det && det.etapas
        ? `Erstbefüllung (${det.etapa}/${det.etapas})`
        : 'Wird gesucht …');
      pintarCarga(det, d.explicacion);
      pintarProgresoBusqueda(det);
      // De la carga inicial solo se espera aquí la etapa 1, la de unos minutos: sin ella
      // la bandeja de una instalación nueva está vacía. De la 2 en adelante son horas, y
      // esas no se esperan con la aplicación tapada: se entra y las cuenta el aviso de
      // la cabecera, que dice «du kannst solange weiterarbeiten». Si ya está a la vista el
      // resumen con «Weiter», no se toca nada: es quien ha lanzado esas etapas.
      if (enArranque && $('arranque-resumen').hidden) {
        const deHoras = Boolean(det && det.etapas && det.etapa > 1);
        if (cumplirEtapa1 && det && det.etapas) cumplirEtapa1(det);
        if (!deHoras) {
          pintarArranque(det);
          pintarLentitud(det, d.explicacion);
        } else if (!cumplirEtapa1) {
          cerrarArranque();
        }
      }
      // Durante la carga inicial toda la narración vive en el bloque de abajo. Aquí
      // solo el estado corto: antes se pintaba la última línea del log recortada a 90
      // caracteres, que decía lo mismo en jerga y cortada a mitad de palabra.
      if (det && det.etapas) {
        $('ultima-busqueda').textContent =
          `Erstbefüllung läuft · Schritt ${det.etapa} von ${det.etapas}` +
          (det.segundos ? ` · ${fmtDuracion(det.segundos)}` : '');
      } else {
        $('ultima-busqueda').textContent =
          'Abruf läuft' + (det && det.quedan ? ` · ${det.quedan}` : ' …');
      }

      // Solo los contadores, y no la lista: cada etapa de la carga inicial reevalúa
      // los perfiles, así que las cifras van subiendo y es eso lo que hay que poder
      // ver sin recargar. Recargar la lista movería el sitio por donde se va leyendo.
      if (++ticsVigilando % TICS_POR_REFRESCO === 0) cargarResumen();
      return;
    }
    clearInterval(vigilando);
    vigilando = null;
    pintarCarga(null);
    ocultarProgresoBusqueda();
    btn.disabled = false;
    etiquetaBoton('Jetzt suchen');
    // Sin novedades en las fuentes la búsqueda puede durar menos que el primer tic: no se la
    // llega a ver en marcha, y hay que recargar y avisar igual.
    if (seVioEnMarcha || Date.parse(d.ultima_busqueda) >= desde) {
      await trasLaBusqueda(d.ultima_busqueda);
    }
    // Lo último, y después de recargar: quien espera la promesa destapa la bandeja ya
    // con lo que se acaba de traer, no con lo de ayer rellenándose a la vista.
    vigilancia = null;
    cumplir();
    // Se entró sin esperar a la etapa 1 de la carga inicial: nadie más va a lanzar las
    // que faltan. Con la pantalla de arranque delante lo hace ella, después del resumen.
    if (!enArranque) seguirCargaInicial();
  }, 1500);
  return vigilancia;
}
