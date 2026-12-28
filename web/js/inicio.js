'use strict';

// --- Eventos ---------------------------------------------------------------

llenarPaises();

let debounce;
$('q').addEventListener('input', () => {
  clearTimeout(debounce);
  debounce = setTimeout(() => cargarLista(), 300);
});
for (const id of ['perfil', 'estado', 'land', 'bundesland', 'importe_min', 'orden', 'vivas']) {
  $(id).addEventListener('change', () => {
    // Tocar un filtro a mano deja de corresponder a ningún contador de la cabecera.
    if (id !== 'orden') {
      kpiActivo = null;
      cierranEnDias = '';
      sinVencidas = '';
      for (const b of $('kpis').querySelectorAll('button.kpi')) b.classList.remove('activo');
    } else {
      try {
        localStorage.setItem(ORDEN_BANDEJA, $('orden').value);
      } catch { /* sin almacén, volverá al de fábrica al recargar */ }
    }
    cargarLista();
  });
}
// «Mehr Filter»: como los de la barra, tocarlos apaga el contador de la cabecera. Los dos
// de texto esperan a que se deje de escribir, como la búsqueda.
function alCambiarMasFiltros() {
  kpiActivo = null;
  cierranEnDias = '';
  sinVencidas = '';
  for (const b of $('kpis').querySelectorAll('button.kpi')) b.classList.remove('activo');
  pintarBotonMasFiltros();
  cargarLista();
}
let debounceMasFiltros;
for (const [param, id] of MAS_FILTROS) {
  if (param === 'organo' || param === 'empresa') {
    $(id).addEventListener('input', () => {
      clearTimeout(debounceMasFiltros);
      debounceMasFiltros = setTimeout(alCambiarMasFiltros, 300);
    });
  } else {
    $(id).addEventListener('change', alCambiarMasFiltros);
  }
}
$('mas-filtros-boton').addEventListener('click', () => abrirMasFiltros($('mas-filtros').hidden));
$('mas-filtros-quitar').addEventListener('click', () => {
  ponerMasFiltros();
  alCambiarMasFiltros();
});
// No quita el contador activo: ocultar lo que no tiene plazo se suma a cualquiera de ellos.
$('con-plazo').addEventListener('change', () => {
  ponerConPlazo($('con-plazo').checked);
  cargarLista();
});
$('limpiar-abrir').addEventListener('click', abrirLimpiar);
$('limpiar-cancelar').addEventListener('click', () => { $('limpiar').hidden = true; });
$('lote-deshacer').addEventListener('click', deshacerLimpieza);
$('lote-cerrar').addEventListener('click', () => { $('lote-aviso').hidden = true; });
$('mas').addEventListener('click', () => cargarLista(false));
$('dudosas-mas').addEventListener('click', () => cargarDudosas(false));
// El clic llega antes de que se abra o se cierre: es lo que ha elegido quien pulsa, y no lo
// que se abre solo porque arriba no haya nada.
$('dudosas-titulo').addEventListener('click', () => { dudosasAbiertas = !$('dudosas').open; });
$('dudosas').addEventListener('toggle', () => {
  if ($('dudosas').open && dudosasTotal && !dudosasPedidas) cargarDudosas();
});
$('cerrar').addEventListener('click', cerrarCajon);
$('panel-fondo').addEventListener('click', cerrarCajon);
for (const b of document.querySelectorAll('.tab[data-vista]')) {
  b.addEventListener('click', () => mostrarVista(b.dataset.vista));
}
alCambiarAmbito('analitica', (ambito) => {
  ambitoAnalitica = ambito;
  cargarAnalitica();
});
// «Nur von Partnern» en Vencimientos (los partners se marcan en Adjudicatarios).
$('vencimientos-partners').addEventListener('change', () => cargarVencimientos());
$('vencimientos-land').addEventListener('change', () => {
  paisVencimiento = $('vencimientos-land').value;
  cargarVencimientos();
});
$('vencimientos-orden').addEventListener('change', () => {
  try {
    localStorage.setItem(ORDEN_VENCIMIENTOS, $('vencimientos-orden').value);
  } catch { /* sin almacén, volverá al de fábrica al recargar */ }
  cargarVencimientos();
});
alCambiarAmbito('adjudicatarios', (ambito) => {
  ambitoAdjudicatarios = ambito;
  cargarAdjudicatarios();
});
alCambiarAmbito('organismos', (ambito) => {
  ambitoOrganismos = ambito;
  cargarOrganismos();
});
let debounceOrganismos;
$('organismos-q').addEventListener('input', () => {
  clearTimeout(debounceOrganismos);
  debounceOrganismos = setTimeout(() => cargarOrganismos(), 250);
});
let debounceAdjudicatarios;
$('adjudicatarios-q').addEventListener('input', () => {
  clearTimeout(debounceAdjudicatarios);
  debounceAdjudicatarios = setTimeout(() => cargarAdjudicatarios(), 250);
});
// Cambiar el ámbito de una ficha es mirar la misma con otros ojos, no ir a otra: no se
// apila en «Volver».
for (const tipo of ['organismo', 'competidor']) {
  alCambiarAmbito(tipo, (ambito) => {
    if (!fichaActual) return;
    fichaActual = { ...fichaActual, ambito };
    cargarFicha();
  });
}
$('atras').addEventListener('click', volver);
// El botón «atrás» de los ratones que lo tienen, como en el navegador.
document.addEventListener('mouseup', (e) => {
  if (e.button === 3) {
    e.preventDefault();
    volver();
  }
});
let debounceOtras;
$('otras-q').addEventListener('input', () => {
  clearTimeout(debounceOtras);
  debounceOtras = setTimeout(() => cargarOtras(), 300);
});
for (const id of ['otras-land', 'otras-bundesland', 'otras-tipo', 'otras-importe', 'otras-orden', 'otras-vivas',
                  'otras-descartadas']) {
  $(id).addEventListener('change', () => cargarOtras());
}
$('otras-mas').addEventListener('click', () => cargarOtras(false));
$('buscar-ahora').addEventListener('click', () => lanzarBusqueda());
$('arranque-entrar').addEventListener('click', cerrarArranque);
$('arranque-sin-esperar').addEventListener('click', cerrarArranque);
$('arranque-continuar').addEventListener('click', continuarArranque);
$('adjudicadas-ok').addEventListener('click', cerrarAdjudicaciones);
$('terminada-ver').addEventListener('click', () => {
  $('busqueda-terminada').hidden = true;
  periodoResumen = 'busqueda';
  mostrarVista('resumen');
});
$('terminada-cerrar').addEventListener('click', () => { $('busqueda-terminada').hidden = true; });
$('ultima-busqueda').addEventListener('click', abrirVentanaBusqueda);
$('ventana-busqueda-cerrar').addEventListener('click', cerrarVentanaBusqueda);
// Pulsando fuera de la caja también se cierra: no hay nada que confirmar.
$('ventana-busqueda').addEventListener('click', (e) => {
  if (e.target === e.currentTarget) cerrarVentanaBusqueda();
});
$('buscar-sugerencias').addEventListener('click', () => cargarSugerencias());
$('previsualizar').addEventListener('click', () => previsualizarAjustes());
$('auto-intervalo').addEventListener('change', (e) =>
  guardarAutomatica({ intervalo_min: Number(e.target.value) }));
$('auto-avisos').addEventListener('change', (e) => guardarAutomatica({ avisos: e.target.checked }));
$('auto-sonido').addEventListener('change', (e) => guardarAutomatica({ sonido: e.target.checked }));
$('guardar-perfiles').addEventListener('click', () => guardarAjustes());

// Tema (Automatisch / Hell / Dunkel), guardado en localStorage.
const TEMA_APP = 'tema-app';
const TEMAS_CICLO = ['auto', 'claro', 'oscuro'];
const TEMAS_META = {
  auto: { ico: '#ico-tema', txt: 'Auto', titulo: 'Darstellung: automatisch wie macOS (zum Wechseln klicken)' },
  claro: { ico: '#ico-sol', txt: 'Hell', titulo: 'Darstellung: hell (zum Wechseln klicken)' },
  oscuro: { ico: '#ico-luna', txt: 'Dunkel', titulo: 'Darstellung: dunkel (zum Wechseln klicken)' },
};
function aplicarTema(valor) {
  const limpio = valor === 'claro' || valor === 'oscuro' ? valor : 'auto';
  if (limpio === 'auto') delete document.documentElement.dataset.tema;
  else document.documentElement.dataset.tema = limpio;
  $('tema-app').value = limpio;
  const meta = TEMAS_META[limpio];
  if ($('tema-rapido-ico')) $('tema-rapido-ico').setAttribute('href', meta.ico);
  if ($('tema-rapido-txt')) $('tema-rapido-txt').textContent = meta.txt;
  if ($('tema-rapido')) $('tema-rapido').title = meta.titulo;
  try { localStorage.setItem(TEMA_APP, limpio); } catch { /* sin almacén */ }
}
try {
  aplicarTema(localStorage.getItem(TEMA_APP) || 'auto');
} catch {
  aplicarTema('auto');
}
$('tema-app').addEventListener('change', (e) => aplicarTema(e.target.value));
$('tema-rapido').addEventListener('click', () => {
  const actual = $('tema-app').value || 'auto';
  const sig = TEMAS_CICLO[(TEMAS_CICLO.indexOf(actual) + 1) % TEMAS_CICLO.length];
  aplicarTema(sig);
});
$('cuerpo').addEventListener('scroll', () => {
  const cab = document.querySelector('.vista-cabecera');
  if (cab) cab.classList.toggle('con-scroll', $('cuerpo').scrollTop > 4);
}, { passive: true });
$('tab-novedades').addEventListener('click', async () => {
  soloNovedades = !soloNovedades;
  $('tab-novedades').classList.toggle('activo', soloNovedades);
  mostrarVista('bandeja');
  await cargarLista();
  if (!soloNovedades) {
    // Al salir del filtro se marca la visita: lo visto deja de ser novedad.
    await fetch('/api/visita', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
    cargarResumen();
  }
});
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    // Escribiendo una nota, Escape sale del campo (y se guarda al salir) en vez de
    // cerrar la ficha; con el aviso de adjudicaciones delante, es de ese aviso. Y con la
    // ventana de la última búsqueda, la cierra a ella y no a la ficha de debajo.
    const t = e.target;
    if (t && (t.tagName === 'TEXTAREA' || t.isContentEditable)) {
      t.blur();
    } else if (!$('adjudicadas') || $('adjudicadas').hidden) {
      if ($('ventana-busqueda').hidden) cerrarCajon();
      else cerrarVentanaBusqueda();
    }
  }
  // ⌘[ es «Atrás» en todas las apps de Mac. En la ventana nativa lo sirve el menú Ver
  // (`Radar.swift`), que llama a `volverAtras`; esto es para el navegador y las ventanas
  // de antes de la 2.4.1.
  if ((e.metaKey || e.ctrlKey) && e.key === '[') {
    e.preventDefault();
    volver();
  }
  // ⌘1…⌘9 cambian de vista en el orden de la barra lateral, como en Zepo Desk. Con la
  // pantalla de arranque delante no: todavía no hay nada a lo que ir.
  if ((e.metaKey || e.ctrlKey) && /^[1-9]$/.test(e.key) && !enArranque) {
    e.preventDefault();
    mostrarVista(VISTAS[Number(e.key) - 1]);
    return;
  }
  // ↑ / ↓ (y j / k) para recorrer la lista de licitaciones con la ficha al lado.
  if (!enArranque && (!$('adjudicadas') || $('adjudicadas').hidden) && $('ventana-busqueda').hidden
      && !e.metaKey && !e.ctrlKey && !e.altKey
      && (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'j' || e.key === 'k')) {
    const t = e.target;
    if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) {
      return;
    }
    const sec = $('vista-' + vistaActual);
    // Las de un apartado plegado no: se saltaría a tarjetas que no se ven.
    const tarjetas = (sec ? [...sec.querySelectorAll('.tarjeta[data-id]')] : [])
      .filter((el) => !el.closest('details:not([open])'));
    if (!tarjetas.length) return;
    const paso = (e.key === 'ArrowDown' || e.key === 'j') ? 1 : -1;
    const idx = tarjetas.findIndex((el) => el.classList.contains('seleccionada'));
    const destino = idx === -1
      ? (paso > 0 ? 0 : tarjetas.length - 1)
      : Math.max(0, Math.min(tarjetas.length - 1, idx + paso));
    e.preventDefault();
    const elegida = tarjetas[destino];
    elegida.scrollIntoView({ block: 'nearest' });
    abrirPanel(Number(elegida.dataset.id));
  }
});

try {
  $('con-plazo').checked = localStorage.getItem(CON_PLAZO) === '1';
} catch { /* sin almacén, se enseña todo, que es lo de fábrica */ }
try {
  const guardado = localStorage.getItem(ORDEN_BANDEJA);
  if (guardado && [...$('orden').options].some((o) => o.value === guardado)) {
    $('orden').value = guardado;
  }
} catch { /* sin almacén se abre con el de fábrica, que es lo correcto */ }

try {
  if (localStorage.getItem(ORDEN_VENCIMIENTOS) === 'fecha') $('vencimientos-orden').value = 'fecha';
} catch { /* sin almacén, por encaje */ }

// Dentro de la app de macOS la barra de título va integrada: la clase deja libre la franja
// de arriba, que es la que la ventana usa para arrastrarse (ver `html.nativa` en styles.css).
if (ventanaNativa()) document.documentElement.classList.add('nativa');
pintarCabecera('hoy');
$('filtros').hidden = true;
// La versión, al pie de la barra lateral. No sale a internet: es la que ejecuta el servidor.
pedirJSON('/api/actualizacion/estado')
  .then((e) => { if (e && e.version) $('version-app').textContent = `Version ${e.version}`; })
  .catch(() => {});

// La bandeja se pinta por detrás de la pantalla de arranque, con lo que ya haya en la
// base, para que al destaparla no haya que esperar a nada más.
cargarResumen();
cargarHoy();
cargarLista();
cargarTemas();
// Y `arrancar()` decide qué pasa delante: instalar la versión nueva si la hay, y
// después buscar lo nuevo y esperarlo, engancharse a la carga que ya venía de antes
// —start.command lanza las etapas caras en segundo plano y abre la aplicación acto
// seguido— o entrar directamente.
arrancar();
