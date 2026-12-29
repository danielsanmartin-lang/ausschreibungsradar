'use strict';

// --- Los bloques ------------------------------------------------------------------

// El capítulo del detalle que está abierto.
let capituloAnalitica = 'cap-ritmo';

function abrirCapitulo(id) {
  capituloAnalitica = id;
  for (const c of $('analitica').querySelectorAll('.capitulo')) {
    c.hidden = c.id !== id;
    // Colocadas ya, sin esperar al observador del mosaico: al volver de una lista el scroll
    // se devuelve nada más pintar, y con las tarjetas a medio colocar acababa en otro sitio.
    if (!c.hidden) for (const m of c.querySelectorAll('.mosaico')) colocarMosaico(m);
  }
  for (const b of $('analitica').querySelectorAll('[data-capitulo]')) {
    const activo = b.dataset.capitulo === id;
    b.classList.toggle('activo', activo);
    b.setAttribute('aria-pressed', activo ? 'true' : 'false');
  }
}

// Cómo se mira cada reparto por comunidades, si se ha elegido (ver `pintarTerritorio`).
let vistaTerritorio = {};

function indiceTramoMediana(tramos, valor) {
  if (valor === null || valor === undefined || !tramos || !tramos.length) return -1;
  return tramos.findIndex((t) => (t.hasta === null || valor < t.hasta) && valor >= t.desde);
}

// El salto es directo y no suave: medido, el desplazamiento suave de `.cuerpo` no avanza
// en el WebKit de la app y el clic parecía no hacer nada. A cambio, la tarjeta de destino
// se ilumina un momento, que es lo que dice adónde se ha llegado.
function irAAncla(ancla, { esBloque = true } = {}) {
  const destino = $(esBloque ? `bloque-${ancla}` : ancla);
  if (!destino) return;
  const capitulo = destino.closest('.capitulo');
  if (capitulo && capitulo.hidden) abrirCapitulo(capitulo.id);
  if (destino.tagName === 'DETAILS') destino.open = true;  // un apartado vacío de «Heute»
  const cuerpo = $('cuerpo');
  const barra = $('analitica-barra');
  const margen = barra ? barra.offsetHeight + 12 : 16;
  const salto = destino.getBoundingClientRect().top - cuerpo.getBoundingClientRect().top;
  cuerpo.scrollTop += salto - margen;
  if (esBloque) {
    destino.classList.remove('destacado');
    void destino.offsetWidth;  // para que la animación vuelva a empezar si se repite el clic
    destino.classList.add('destacado');
  }
}

// Doce meses de este año sobre la banda de los anteriores. Los años son siempre los mismos,
// mire el periodo que mire la pestaña: con «2026» elegido no habría con qué comparar.
function pintarRitmo(e, d) {
  // Solo años cargados enteros: de 2024 hay cuatro sueltos de diciembre, y con ellos la banda
  // caía a cero de enero a noviembre.
  const previos = e.por_mes.filter((a) => a.anio < e.anio && a.completo && a.meses.some(Boolean));
  const este = e.por_mes.find((a) => a.anio === e.anio).meses;
  const nombrePrevios = previos.map((a) => a.anio).join(' und ');
  const el = bloqueAnalitica('Veröffentlichungen im Jahr', previos.length
    ? `Vorgänge pro Monat ${e.anio}, verglichen mit ${nombrePrevios}`
    : `Vorgänge pro Monat ${e.anio}`, 'calendario');
  const conDatos = e.por_mes.reduce((n, a) => n + a.meses.filter(Boolean).length, 0);
  if (conDatos < d.minimo_meses) return insuficiente(el, `${d.minimo_meses} Monate`, 'Daten');

  // Lo que hay detrás de cada mes: el de TODOS los años del periodo elegido. La lista los
  // separa por año.
  const total = {};
  for (const m of d.meses) total[m.mes.slice(5, 7)] = (total[m.mes.slice(5, 7)] || 0) + m.expedientes;
  // Lo descargado manda, no el calendario: sin actualizar en dos semanas, el mes sin datos
  // no es un cero.
  const mesCorte = Number(e.corte.slice(0, 4)) === e.anio ? Number(e.corte.slice(5, 7)) : 0;
  const aMedias = mesCorte > 0 && d.dias_con_datos < d.dias_del_mes;
  const puntos = MESES_CORTOS.map((mes, i) => {
    const mm = String(i + 1).padStart(2, '0');
    const parcial = aMedias && i + 1 === mesCorte;
    const valor = i < mesCorte ? este[i] : null;
    const antes = previos.map((a) => a.meses[i]);
    return {
      etiqueta: mes,
      titulo: MESES_LARGOS[i][0].toUpperCase() + MESES_LARGOS[i].slice(1),
      valor, parcial,
      min: antes.length ? Math.min(...antes) : null,
      max: antes.length ? Math.max(...antes) : null,
      filas: [
        ...(valor === null ? [] : [{ valor: fmtEntero(valor), clase: 'serie-1',
          nombre: parcial ? `${e.anio}, bis ${fmtFecha(e.corte)}` : String(e.anio) }]),
        ...previos.slice().reverse().map((a) => ({
          valor: fmtEntero(a.meses[i]), nombre: String(a.anio), clase: 'serie-gris' })),
      ],
      alPulsar: total[mm] ? () => irADesglose({
        origen: 'analitica', bloque: 'calendario', clave: mm,
        titulo: 'Veröffentlichungen im Jahr', elemento: MESES_LARGOS[i] }) : null,
      pista: pistaVer(total[mm]),
    };
  });
  el.appendChild(lineas(puntos));
  el.appendChild(leyenda([
    { nombre: String(e.anio), clase: 'serie-1', forma: 'linea' },
    ...(previos.length > 1 ? [{ clase: 'banda',
      nombre: `zwischen schwächstem und stärkstem Jahr (${nombrePrevios})` }] : []),
    ...(previos.length === 1 ? [{ clase: 'serie-gris', forma: 'linea', nombre: nombrePrevios }] : []),
  ]));
  const datos = metodo(el, 'Daten anzeigen');
  if (aMedias) {
    nota(datos, `Der hohle Punkt ist der ${MESES_LARGOS[mesCorte - 1]}. Er läuft noch: Daten gibt es ` +
                `bis ${fmtFecha(e.corte)} (${d.dias_con_datos} von ${d.dias_del_mes} Tagen).`);
  }
  tablaEscueta(datos, puntos.map((p) => [p.titulo,
    p.filas.map((f) => `${f.nombre}: ${f.valor}`).join(' · ') || '—']));
  return el;
}

function pintarImportes(d) {
  const el = bloqueAnalitica('Auftragsgrößen',
    'Wie groß sind diese Aufträge, und was übersehe ich, wenn ich nach Wert filtere?',
    'importes');
  titular(el, fmtImporteCorto(d.mediana),
          `im Median · die Hälfte zwischen ${fmtImporteCorto(d.p25)} und ${fmtImporteCorto(d.p75)}`);
  el.appendChild(columnasDeTramos(d.tramos, fmtImporteCorto, 'Vorgänge',
    (i, t) => irADesglose({ origen: 'analitica', bloque: 'importes', clave: i,
                            titulo: 'Auftragsgrößen',
                            elemento: tituloTramo(t, fmtImporteCorto) }),
    { medianaIndice: indiceTramoMediana(d.tramos, d.mediana) }));
  if (d.mayores.length) {
    const mayores = crear('div', 'bloque-lista');
    mayores.appendChild(crear('h4', '', 'Die fünf größten'));
    tablaEscueta(mayores, d.mayores.map((m) => [
      `${m.organo || '(ohne Vergabestelle)'} — ${(m.objeto || '').slice(0, 70)}`,
      fmtImporteCorto(m.imp), true, () => abrirPanel(m.id),
    ]));
    el.appendChild(mayores);
  }
  const m = metodo(el);
  nota(m, `${d.con_importe.toLocaleString(LOC)} von ` +
          `${d.expedientes.toLocaleString(LOC)} Vorgängen nennen einen Wert; vorgeschrieben ist ` +
          'das nicht. Je Vorgang zählt der höchste veröffentlichte Wert. Durchschnitt und Summe ' +
          'fehlen mit Absicht: Einzelne Großaufträge würden beide weit über den Median ziehen. ' +
          'Deshalb stehen die fünf größten mit Namen da.');
  return el;
}

function pintarBaja(d) {
  const el = bloqueAnalitica('Zu welchem Preis zugeschlagen wird',
    'Wie weit unter dem geschätzten Auftragswert wird zugeschlagen?', 'baja');
  if (!d.suficiente) {
    return insuficiente(el, `${d.minimo_comparables} vergleichbare Zuschläge`, 'Daten');
  }
  conAyuda(titular(el, `${fmtDecimal(d.mediana)} %`,
          `medianer Preisabschlag · über ${d.comparables.toLocaleString(LOC)} Zuschläge`),
    AYUDA_BAJA);
  el.appendChild(columnasDeTramos(d.tramos, (v) => `${v} %`, 'Vorgänge',
    (i, t) => irADesglose({ origen: 'analitica', bloque: 'baja', clave: i,
                            titulo: 'Zu welchem Preis zugeschlagen wird',
                            elemento: tituloTramo(t, (v) => `${v} %`, 'Preisabschlag ') }),
    { medianaIndice: indiceTramoMediana(d.tramos, d.mediana) }));
  // Lo excluido se enseña, no se esconde: es casi la mitad de la muestra.
  const m = metodo(el);
  nota(m, `Von ${d.con_ambos_importes.toLocaleString(LOC)} Vorgängen, die geschätzten ` +
          'Auftragswert und Zuschlagswert nennen, wurden ausgelassen:');
  tablaEscueta(m, d.excluidos.map((e) => [e.motivo, e.expedientes.toLocaleString(LOC), true]));
  nota(m, 'Verglichen wird mit dem geschätzten Auftragswert, denn ein eigenes Budget ohne ' +
          'Optionen wird in Deutschland nicht veröffentlicht. Enthält der Schätzwert ' +
          'Verlängerungen, sieht der Preisabschlag höher aus, als er ist.');
  return el;
}

function pintarPlazo(d) {
  const el = bloqueAnalitica('Wie viel Zeit für das Angebot bleibt',
    'Wenn ich es heute sehe: reicht die Zeit für ein Angebot?', 'plazo');
  if (!d.suficiente) {
    return insuficiente(el, `${d.minimo_expedientes} Vorgänge mit Frist`, 'Daten');
  }
  titular(el, `${d.mediana_dias} ${d.mediana_dias === 1 ? 'Tag' : 'Tage'}`,
          `mediane Frist · die Hälfte zwischen ${d.p25} und ${d.p75}`);
  el.appendChild(columnasDeTramos(d.tramos, (v) => `${v} T`, 'Vorgänge',
    (i, t) => irADesglose({ origen: 'analitica', bloque: 'plazo', clave: i,
                            titulo: 'Wie viel Zeit für das Angebot bleibt',
                            elemento: tituloTramo(t, (v) => `${v} Tage`) }),
    { medianaIndice: indiceTramoMediana(d.tramos, d.mediana_dias) }));
  const m = metodo(el);
  nota(m, `Gemessen an ${d.expedientes.toLocaleString(LOC)} Vorgängen, beide Daten aus ` +
          'derselben Bekanntmachung. Von ' +
          `${d.con_ambas_fechas.toLocaleString(LOC)} mit beiden Daten wurden ` +
          'ausgelassen:');
  tablaEscueta(m, d.excluidos.map((e) => [e.motivo, e.expedientes.toLocaleString(LOC), true]));
  return el;
}

function pintarCiclo(d) {
  const el = bloqueAnalitica('Wann es in den Forecast kommt',
    'Wenn ich es heute veröffentlicht sehe: wann wird entschieden?', 'ciclo');
  if (!d.suficiente) {
    return insuficiente(el, `${d.minimo_expedientes} Vorgänge mit Verlauf`, 'Historie');
  }
  titular(el, `${d.mediana_dias} ${d.mediana_dias === 1 ? 'Tag' : 'Tage'}`,
          `von der Veröffentlichung bis zum Zuschlag · die Hälfte zwischen ${d.p25} und ${d.p75}`);
  el.appendChild(columnasDeTramos(d.tramos, (v) => `${v} T`, 'Vorgänge',
    (i, t) => irADesglose({ origen: 'analitica', bloque: 'ciclo', clave: i,
                            titulo: 'Wann es in den Forecast kommt',
                            elemento: tituloTramo(t, (v) => `${v} Tage`) }),
    { medianaIndice: indiceTramoMediana(d.tramos, d.mediana_dias) }));
  const m = metodo(el);
  nota(m, `Gemessen an ${d.expedientes.toLocaleString(LOC)} Vorgängen, für die die Quelle ` +
          'beide Zeitpunkte mit Datum veröffentlicht hat.');
  return el;
}

function pintarDuracion(d) {
  const el = bloqueAnalitica('Laufzeit und Verlängerungen',
    'Wie lange laufen diese Verträge, und wie oft lassen sie sich verlängern?', 'duracion');
  if (!d || !d.suficiente) {
    return insuficiente(el, `${(d && d.minimo_expedientes) || 20} Vorgänge mit Laufzeit`, 'Daten');
  }
  const medTxt = Number.isInteger(d.mediana_meses)
    ? String(d.mediana_meses) : fmtDecimal(d.mediana_meses, 1);
  titular(el, `${medTxt} ${d.mediana_meses === 1 ? 'Monat' : 'Monate'}`,
          `mediane Laufzeit · die Hälfte zwischen ${fmtDecimal(d.p25, 0)} und ${fmtDecimal(d.p75, 0)} · ${d.pct_prorroga} % mit Verlängerungsoption`);
  el.appendChild(columnasDeTramos(d.tramos, (v) => `${v} Mon.`, 'Vorgänge',
    (i, t) => irADesglose({ origen: 'analitica', bloque: 'duracion', clave: i,
                            titulo: 'Laufzeit und Verlängerungen',
                            elemento: tituloTramo(t, (v) => `${v} Monate`) }),
    { medianaIndice: indiceTramoMediana(d.tramos, d.mediana_meses) }));
  const filas = [
    ['Verträge mit Verlängerungsoption',
      `${d.pct_prorroga} % (${fmtEntero(d.con_prorroga)} von ${fmtEntero(d.expedientes)})`, true],
  ];
  if (d.mediana_prorroga_meses !== null && d.mediana_prorroga_meses !== undefined) {
    filas.push(['Mediane Verlängerung, wenn angegeben',
      `${fmtDecimal(d.mediana_prorroga_meses, Number.isInteger(d.mediana_prorroga_meses) ? 0 : 1)} ${d.mediana_prorroga_meses === 1 ? 'Monat' : 'Monate'}`, true]);
  }
  tablaEscueta(el, filas);
  const m = metodo(el);
  nota(m, `Gemessen an ${fmtEntero(d.con_duracion)} von ${fmtEntero(d.expedientes)} Vorgängen, ` +
          'die eine Laufzeit nennen.');
  if (d.excluidos && d.excluidos.length) {
    tablaEscueta(m, d.excluidos.map((e) => [e.motivo, fmtEntero(e.expedientes), true]));
  }
  return el;
}

function pintarDesiertas(d) {
  const el = bloqueAnalitica('Ohne Zuschlag beendet',
    'Wie viele Verfahren enden ohne Gewinner, und in welchen Größenordnungen?', 'desiertas');
  if (!d || !d.suficiente) {
    return insuficiente(el, `${(d && d.minimo_expedientes) || 20} abgeschlossene Vorgänge`, 'Daten');
  }
  titular(el, `${fmtDecimal(d.pct_sin_ganador)} %`,
          `ohne Zuschlag · ${fmtEntero(d.desiertas)} aufgehoben und ` +
          `${fmtEntero(d.anuladas)} zurückgezogen, von ${fmtEntero(d.cerrados)} abgeschlossenen`);
  const verDesiertas = (clave, elemento) => () => irADesglose({
    origen: 'analitica', bloque: 'desiertas', clave,
    titulo: 'Ohne Zuschlag beendet', elemento });
  el.appendChild(barraApilada([
    { nombre: 'Aufgehoben', valor: d.desiertas, clase: 'serie-2',
      pista: pistaVer(d.desiertas),
      alPulsar: d.desiertas ? verDesiertas('desiertas', 'Aufgehoben') : null },
    { nombre: 'Zurückgezogen', valor: d.anuladas, clase: 'serie-5',
      pista: pistaVer(d.anuladas),
      alPulsar: d.anuladas ? verDesiertas('anuladas', 'Zurückgezogen') : null },
    { nombre: 'Mit Zuschlag oder Vertrag', valor: d.adjudicadas, clase: 'serie-gris' },
  ]));
  const tramosCon = (d.por_tramo_importe || []).filter((t) => t.cerrados > 0);
  if (tramosCon.length) {
    const lista = crear('div', 'bloque-lista');
    lista.appendChild(crear('h4', '', 'Anteil ohne Zuschlag nach Auftragswert'));
    tablaEscueta(lista, d.por_tramo_importe.map((t, i) => [
      tituloTramo(t, fmtImporteCorto),
      t.cerrados ? `${fmtDecimal(t.pct)} % (${fmtEntero(t.sin_ganador)}/${fmtEntero(t.cerrados)})` : '—',
      true,
      t.sin_ganador ? verDesiertas(`tramo:${i}`, `Ohne Zuschlag · ${tituloTramo(t, fmtImporteCorto)}`) : null,
    ]));
    el.appendChild(lista);
  }
  const m = metodo(el);
  nota(m, 'Als „ohne Zuschlag“ zählen zurückgezogene Bekanntmachungen und aufgehobene Verfahren, ' +
          'bei denen keine Bekanntmachung einen Auftragnehmer nennt.');
  return el;
}

function pintarRenovaciones(d, mercado) {
  const el = bloqueAnalitica('Was ausläuft',
    'Wen du anrufen kannst, bevor neu ausgeschrieben wird', 'renovaciones',
    { alcance: 'Ab heute' });
  titular(el, fmtEntero(d.expedientes),
          `in ${d.meses} Monaten · ${fmtEntero(d.con_incumbente)} mit Bestandsanbieter`);
  if (d.por_mes) {
    el.appendChild(calendarioRenovaciones(d.por_mes, (mes) => irADesglose({
      origen: 'analitica', bloque: 'renovaciones', clave: mes, unidad: 'contratos',
      titulo: 'Was ausläuft', elemento: `Vertragsende ${nombreMes(mes)}`,
      periodo: 'Stand heute' }), { cerca: 4 }));
  }
  // Vencimientos solo lista lo de tus perfiles: mandar ahí desde una temática del
  // mercado llevaría a una lista que no cuadra con esta cifra.
  if (!mercado) {
    const enlace = crear('button', 'boton-sec', 'Zur Liste unter „Vertragsenden“');
    enlace.addEventListener('click', () => {
      perfilVencimiento = perfilDe(ambitoAnalitica);
      paisVencimiento = paisDe(ambitoAnalitica);
      $('vencimientos-land').value = paisVencimiento;
      if ($('vencimientos-perfil')) $('vencimientos-perfil').value = perfilVencimiento;
      mostrarVista('vencimientos');
    });
    el.appendChild(enlace);
  }
  if (mercado) nota(el, 'Unter „Vertragsenden“ steht nur, was zu deinen Suchprofilen passt.');
  return el;
}

function pintarCpv(d) {
  const el = bloqueAnalitica('Was genau eingekauft wird',
    'Unter welchen CPV-Codes läuft mein Produkt, und lohnt es, dort zu schärfen?', 'cpv');
  const tope = Math.max(1, ...d.divisiones.map((x) => x.expedientes));
  const verCpv = (codigo, elemento) => irADesglose({
    origen: 'analitica', bloque: 'cpv', clave: codigo, titulo: 'Was genau eingekauft wird',
    elemento });
  for (const x of d.divisiones) {
    // Apilada: «79 Unternehmensdienste und Sicherheit» no cabe en una columna de etiqueta.
    el.appendChild(filaBarra(`${x.division} ${x.nombre}`, 100 * x.expedientes / tope,
                             x.expedientes.toLocaleString(LOC),
                             { apilada: true, pista: pistaVer(x.expedientes),
                               alPulsar: () => verCpv(x.division, `CPV ${x.division} · ${x.nombre}`) }));
  }
  // En una temática del mercado no hay «tu producto»: el servidor manda la lista vacía.
  if (d.del_producto.length) {
    const lista = crear('div', 'bloque-lista');
    lista.appendChild(crear('h4', '', 'Die Codes, die dein Produkt sind'));
    tablaEscueta(lista, d.del_producto.map((x) => [
      `${x.codigo} · ${x.nombre}`, x.expedientes.toLocaleString(LOC), false,
      x.expedientes ? () => verCpv(x.codigo, `CPV ${x.codigo} · ${x.nombre}`) : null,
    ]));
    el.appendChild(lista);
    const boton = crear('button', 'boton-sec', 'Suchbegriffe schärfen');
    boton.addEventListener('click', () => mostrarVista('ajustes'));
    el.appendChild(boton);
  }
  const m = metodo(el);
  nota(m, 'Ein Vorgang hat oft mehrere CPV-Codes. Die Zahlen ergeben zusammen also nicht die ' +
          `Gesamtzahl und lassen sich nicht in Prozent umrechnen. ${d.sin_cpv} ` +
          `${d.sin_cpv === 1 ? 'Vorgang nennt' : 'Vorgänge nennen'} keinen Code.`);
  return el;
}

// Los países, uno al lado de otro. Una tabla y no barras: Alemania tiene diez veces más
// expedientes que los otros tres, y en una barra solo se vería eso. Pulsar un país filtra
// la pestaña entera por él, como los perfiles en «Deine Suchprofile im Vergleich».
function pintarPaises(d) {
  if (d.paises.filter((p) => p.expedientes).length < 2) return null;
  const el = bloqueAnalitica('Die Länder im Vergleich',
    'Wo wird am meisten ausgeschrieben, und wie groß sind die Aufträge?', 'paises');
  const tabla = crear('table', 'tabla-escueta tabla-comparada tabla-perfiles');
  const cabecera = crear('tr');
  for (const [texto, num] of [['Land', false], ['Vorgänge', true], ['Laufend', true],
    ['Vergeben', true], ['Zuschlagswert', true], ['Wert (Med.)', true]]) {
    cabecera.appendChild(crear('th', num ? 'num' : '', texto));
  }
  const thead = crear('thead');
  thead.appendChild(cabecera);
  tabla.appendChild(thead);
  const tbody = crear('tbody');
  for (const p of d.paises) {
    const tr = crear('tr');
    tr.appendChild(crear('td', '', paisConBandera(p.land)));
    for (const texto of [fmtEntero(p.expedientes), fmtEntero(p.abiertas), fmtEntero(p.adjudicados),
                         p.importe ? fmtImporteCorto(p.importe) : '—',
                         p.mediana !== null ? fmtImporteCorto(p.mediana) : '—']) {
      tr.appendChild(crear('td', 'num', texto));
    }
    hacerPulsable(tr, () => {
      ambitoAnalitica = conPais(p.land, ambitoAnalitica);
      mostrarAmbito('analitica', ambitoAnalitica);
      cargarAnalitica();
    });
    tr.title = `Auswertung nach ${nombrePais(p.land)} filtern`;
    tbody.appendChild(tr);
  }
  tabla.appendChild(tbody);
  el.appendChild(tabla);
  nota(el, 'Klick auf ein Land, um die ganze Auswertung danach zu filtern.');
  const m = metodo(el);
  nota(m, 'Aus Deutschland kommen auch kleinere Ausschreibungen, aus den Nachbarländern fast nur ' +
          'EU-weite (TED); kleinere aus Österreich und den Niederlanden nur, wenn sie zu deinen ' +
          'Suchbegriffen passen. Vergleiche deshalb die Zahl der Vorgänge ' +
          'und die Mediane nur mit Vorsicht.');
  const fuera = d.paises.filter((p) => p.excluidos);
  if (fuera.length) {
    nota(m, `Nicht im Zuschlagswert enthalten sind Aufträge über ${fmtImporteCorto(d.importe_maximo)}: ` +
      fuera.map((p) => `${nombrePais(p.land)} ${fmtEntero(p.excluidos)} ` +
        `(${fmtImporteCorto(p.importe_excluido)})`).join(', ') + '.');
  }
  nota(m, '„Laufend“ zählt, was heute offen ist, unabhängig vom gewählten Zeitraum. ' +
          'Franken sind in Euro umgerechnet.');
  return el;
}

// Un Bundesland de los repartos territoriales, a sus expedientes. `bloque` es
// 'comunidades-adjudicadas' o 'comunidades-activas'; lo activo es siempre de hoy.
function verComunidad(bloque, titulo, bundesland) {
  irADesglose({ origen: 'analitica', bloque, clave: bundesland, titulo, elemento: bundesland,
                periodo: bloque === 'comunidades-activas' ? 'Stand heute' : undefined });
}

const textoSinBundesland = (n) => (n === 1
  ? '1 Vorgang nennt kein Bundesland und fehlt in der Verteilung.'
  : `${fmtEntero(n)} Vorgänge nennen kein Bundesland und fehlen in der Verteilung.`);

// Unifica mapa, barras por importe y barras por número en una sola tarjeta con selector.
function pintarTerritorio(d, { titulo, pregunta, ancla, bloque, claveEstado, alcance = '' }) {
  const seg = crear('div', 'segmentos');
  seg.setAttribute('role', 'group');
  seg.setAttribute('aria-label', 'Darstellungsart');
  const cuerpo = crear('div', 'territorio-cuerpo');
  const modos = [
    ['mapa', 'Karte'],
    ['importe', 'Wert'],
    ['recuento', 'Vorgänge'],
  ];

  const pintarModo = (modo) => {
    for (const b of seg.querySelectorAll('button')) {
      const activo = b.dataset.modo === modo;
      b.classList.toggle('activo', activo);
      b.setAttribute('aria-pressed', activo ? 'true' : 'false');
    }
    cuerpo.textContent = '';

    if (modo === 'recuento') {
      if (!d.recuento.length) {
        nota(cuerpo, 'In diesem Zeitraum gibt es keinen Vorgang mit Bundesland.');
        return;
      }
      const tope = Math.max(1, ...d.recuento.map((c) => c.expedientes));
      const caja = crear('div', 'territorio-barras etiquetas-anchas');
      for (const c of d.recuento) {
        caja.appendChild(filaBarra(c.bundesland, 100 * c.expedientes / tope,
                                  c.expedientes.toLocaleString(LOC),
                                  { pista: pistaVer(c.expedientes),
                                    alPulsar: () => verComunidad(bloque, titulo, c.bundesland) }));
      }
      cuerpo.appendChild(caja);
      const m = metodo(cuerpo);
      if (d.excluidos.length) {
        const n = d.excluidos.length;
        const aparta = n === 1
          ? 'einschließlich des Auftrags, der bei „Karte“ und „Wert“ außerhalb der Skala liegt'
          : `einschließlich der ${n} Aufträge, die bei „Karte“ und „Wert“ außerhalb der Skala liegen`;
        nota(m, `Hier zählen alle ${d.expedientes_contados.toLocaleString(LOC)} ` +
                `Vorgänge mit Bundesland, ${aparta}.`);
      }
      nota(m, d.sin_comunidad
        ? textoSinBundesland(d.sin_comunidad)
        : 'Alle Vorgänge des Zeitraums haben ein Bundesland.');
      return;
    }

    if (!d.comunidades.length) {
      nota(cuerpo, 'In diesem Zeitraum gibt es keinen Vorgang mit Bundesland und Wert.');
      return;
    }

    if (modo === 'mapa') {
      const valores = {};
      for (const c of d.comunidades) {
        valores[c.bundesland] = {
          valor: c.importe, n: c.expedientes,
          detalle: `${fmtEntero(c.expedientes)} ${c.expedientes === 1 ? 'Vorgang' : 'Vorgänge'}`,
        };
      }
      cuerpo.appendChild(mapaBaldosas(valores, {
        formato: fmtImporteCorto,
        alPulsar: (bundesland) => verComunidad(bloque, titulo, bundesland),
      }));
    } else {
      const tope = Math.max(1, ...d.comunidades.map((c) => c.importe));
      const caja = crear('div', 'territorio-barras etiquetas-anchas');
      for (const c of d.comunidades) {
        caja.appendChild(filaBarra(c.bundesland, 100 * c.importe / tope,
                                  `${fmtImporteCorto(c.importe)} · ${c.expedientes}`,
                                  { pista: pistaVer(c.expedientes),
                                    alPulsar: () => verComunidad(bloque, titulo, c.bundesland) }));
      }
      cuerpo.appendChild(caja);
    }

    const m = metodo(cuerpo);
    if (d.excluidos.length) {
      const n = d.excluidos.length;
      const uno = n === 1;
      const pct = Math.round(100 * d.importe_excluido / d.importe_con_excluidos);
      nota(cuerpo, `Außerhalb der Skala: ${uno ? 'ein Auftrag' : `${n} Aufträge`} über ` +
                   `${fmtImporteCorto(d.importe_maximo)}. ${uno ? 'Mit ihm' : 'Mit ihnen'} sind es ` +
                   `insgesamt ${fmtImporteCorto(d.importe_con_excluidos)}; ${pct} % des Geldes ` +
                   `stecken ${uno ? 'in diesem Auftrag' : `in diesen ${n}`}.`);
      tablaEscueta(m, d.excluidos.map((e) => [
        `${e.bundesland} · ${(e.objeto || '(ohne Bezeichnung)').slice(0, 55)} — das Land kommt damit ` +
        `auf ${fmtImporteCorto(e.total_de_su_comunidad)}`,
        fmtImporteCorto(e.importe), true, e.id ? () => abrirPanel(e.id) : null,
      ]));
      nota(m, `${uno ? 'Er würde' : 'Sie würden'} die Skala sprengen: So große Werte sind meist ` +
              'Rahmenvereinbarungen oder dynamische Beschaffungssysteme, von denen man ein Los ' +
              `gewinnt. ${uno ? 'Ohne ihn' : 'Ohne sie'} beträgt die Summe ` +
              `${fmtImporteCorto(d.importe_en_barras)}.`);
    } else {
      nota(m, `Verteilt insgesamt: ${fmtImporteCorto(d.importe_con_excluidos)}. Kein ` +
              `Auftrag liegt über ${fmtImporteCorto(d.importe_maximo)}.`);
    }
    if (d.sin_comunidad) {
      nota(m, textoSinBundesland(d.sin_comunidad));
    }
  };

  for (const [clave, texto] of modos) {
    const b = crear('button', '', texto);
    b.type = 'button';
    b.dataset.modo = clave;
    b.addEventListener('click', () => {
      vistaTerritorio[claveEstado] = clave;
      pintarModo(clave);
    });
    seg.appendChild(b);
  }

  const el = bloqueAnalitica(titulo, pregunta, ancla, { alcance, controles: seg });
  el.appendChild(cuerpo);
  // Con tres Bundesländer o menos el mapa son casi todo casillas vacías: mejor la lista.
  pintarModo(vistaTerritorio[claveEstado] || (d.comunidades.length > 3 ? 'mapa' : 'importe'));
  return el;
}

function pintarProcedimiento(d) {
  const el = bloqueAnalitica('Wie eingekauft wird',
    'Durch welche Tür kommt man rein, und wie oft kann man gar nicht bieten?', 'procedimiento');
  el.classList.add('etiquetas-anchas');
  const tope = Math.max(1, ...d.procedimientos.map((x) => x.expedientes));
  for (const x of d.procedimientos) {
    el.appendChild(filaBarra(x.procedimiento, 100 * x.expedientes / tope,
                             x.expedientes.toLocaleString(LOC),
                             { pista: pistaVer(x.expedientes),
                               alPulsar: () => irADesglose({
                                 origen: 'analitica', bloque: 'procedimiento',
                                 clave: x.procedimiento, titulo: 'Wie eingekauft wird',
                                 elemento: x.procedimiento === 'Rest'
                                   ? 'Übrige Verfahrensarten' : x.procedimiento }) }));
  }
  nota(el, 'In einem Verhandlungsverfahren ohne Teilnahmewettbewerb kannst du nicht mitbieten: ' +
           'Entweder du bist eingeladen oder nicht. Dieser Balken ist kein Markt für Angebote, ' +
           'sondern Vertriebsarbeit vor der Ausschreibung.');
  if (d.sin_dato) {
    const m = metodo(el);
    nota(m, d.sin_dato === 1 ? '1 Vorgang nennt keine Verfahrensart.'
      : `${d.sin_dato.toLocaleString(LOC)} Vorgänge nennen keine Verfahrensart.`);
  }
  return el;
}

function pintarOrganos(d, mercado) {
  const el = bloqueAnalitica('Wer einkauft',
    'Welche Vergabestellen wiederholen sich, und wen lohnt es zu besuchen?', 'organos');
  const tope = Math.max(1, ...d.organos.map((x) => x.expedientes));
  for (const x of d.organos) {
    el.appendChild(filaBarra(x.organo, 100 * x.expedientes / tope,
                             x.expedientes.toLocaleString(LOC),
                             { apilada: true,
                               alPulsar: () => abrirFicha('organismo', x.organo, ambitoAnalitica) }));
  }
  const m = metodo(el);
  nota(m, `${d.distintos.toLocaleString(LOC)} verschiedene Vergabestellen haben etwas ` +
          `veröffentlicht, das ${mercado ? 'zu diesem Thema gehört' : 'zu deinen Suchprofilen passt'}. ` +
          'Hier stehen die, die sich am häufigsten wiederholen.');
  // Se advierte en lugar de fusionar: una regla de «nombres parecidos» junta cosas que
  // no son la misma, y aquí el coste de equivocarse lo paga quien coja el teléfono.
  nota(m, 'Die Quelle nennt die Stelle, die zeichnet, nicht die Behörde dahinter. Dieselbe ' +
          'Einrichtung kann also mehrfach mit verschiedenen Stellen auftauchen.');
  return el;
}

function pintarEstacionalidad(d) {
  const el = bloqueAnalitica('Wer wann veröffentlicht',
    'In welchen Monaten schreiben die aktivsten Vergabestellen aus?', 'estacionalidad');
  if (!d.organos.length) {
    nota(el, 'In diesem Zeitraum nennt kein Vorgang eine Vergabestelle.');
    return el;
  }
  el.appendChild(mapaCalor(d.organos, d.maximo, ambitoAnalitica, (organo, i) => irADesglose({
    origen: 'analitica', bloque: 'estacionalidad', clave: String(i + 1).padStart(2, '0'),
    nombre: organo, titulo: `Wann veröffentlicht wird · ${organo}`, elemento: MESES_LARGOS[i] }),
    { mesActual: new Date().getMonth() }));
  const m = metodo(el);
  nota(m, `Die ${d.organos.length} Vergabestellen mit den meisten Vorgängen von insgesamt ` +
          `${fmtEntero(d.distintos)}, nach dem Monat der ersten Veröffentlichung und über alle ` +
          'Jahre des Zeitraums oben. Hervorgehoben ist der aktuelle Monat. Klick auf eine ' +
          'Vergabestelle oder eine Zelle.');
  return el;
}

const SERIES_CUOTA = ['serie-1', 'serie-2', 'serie-3', 'serie-4', 'serie-5'];
// Lo que el servidor entiende por «las que no son ninguna de las cinco» (`desglose.py`).
const OTRAS_EMPRESAS = '*otras*';

function textoVariacion(v, anio) {
  if (v === null || v === undefined) return '';
  if (v === 0) return `= wie ${anio}`;
  return `${v > 0 ? '↑' : '↓'} ${fmtDecimal(Math.abs(v))} Pkt.`;
}

function pintarCuota(d) {
  const el = bloqueAnalitica('Marktanteile',
    'Wer gewinnt jedes Jahr die meisten Vorgänge, wer legt zu und wer verliert?', 'cuota',
    { alcance: `Seit ${d.siempre_desde}` });
  if (!d.suficiente) return insuficiente(el, `${d.minimo_expedientes} Zuschläge`, 'Zuschläge');
  if (d.concentracion_top5 !== null && d.concentracion_top5 !== undefined) {
    const tipoM = d.concentracion_top5 >= 60 ? 'stark konzentriert'
      : d.concentracion_top5 >= 35 ? 'mäßig konzentriert' : 'breit verteilt';
    titular(el, `${fmtDecimal(d.concentracion_top5)} %`,
            `gehen ${d.anio_concentracion} an die fünf größten · Markt ${tipoM}`);
  }
  const fig = crear('div', 'cuota');
  d.anios.forEach((anio, i) => {
    const fila = crear('div', 'cuota-fila');
    fila.appendChild(crear('span', 'anio', anio + (anio === d.anio_en_curso ? '*' : '')));
    const barra = crear('div', 'apilada-barra');
    const partes = [
      ...d.empresas.map((e, k) => ({ nombre: e.empresa, clase: SERIES_CUOTA[k], ...e.por_anio[i] })),
      { nombre: 'Übrige Unternehmen', clase: 'serie-gris', otras: true, ...d.otros[i] },
    ];
    for (const parte of partes) {
      if (!parte.expedientes) continue;
      const seg = crear('span', `apilada-seg ${parte.clase}`);
      seg.style.flexGrow = String(parte.expedientes);
      seg.tabIndex = 0;
      hacerPulsable(seg, () => irADesglose({
        origen: 'analitica', bloque: 'cuota', clave: anio,
        nombre: parte.otras ? OTRAS_EMPRESAS : parte.nombre,
        titulo: 'Marktanteile', elemento: `${parte.nombre} · ${anio}`,
        periodo: `seit ${d.siempre_desde}` }));
      conTooltip(seg, `${parte.nombre} · ${anio}`, [{
        valor: `${fmtDecimal(parte.cuota)} %`,
        nombre: `${fmtEntero(parte.expedientes)} von ${fmtEntero(d.totales[i].expedientes)}` +
                (parte.importe ? ` · ${fmtImporteCorto(parte.importe)}` : ''),
      }], pistaVer(parte.expedientes));
      barra.appendChild(seg);
    }
    fila.appendChild(barra);
    fig.appendChild(fila);
  });
  el.appendChild(fig);

  // La leyenda lleva la cifra del último año escrita, que es lo que da la lectura: tres de
  // los cinco colores no llegan a 3:1 sobre el blanco y no pueden ser lo único que la dé.
  const ultimo = d.anios.length - 1;
  const anterior = d.anios[ultimo - 1];
  const serieTxt = (porAnio) => porAnio
    .filter((a) => a.cuota !== null && a.cuota !== undefined)
    .map((a) => `${a.anio.slice(2)}: ${fmtDecimal(a.cuota, 0)} %`)
    .join(' → ');
  const lista = crear('ul', 'cuota-leyenda');
  d.empresas.forEach((e, k) => {
    const li = crear('li');
    li.appendChild(crear('span', `muestra rect ${SERIES_CUOTA[k]}`));
    const nombre = crear('span', 'apilada-nombre');
    nombre.appendChild(enlaceFicha(nombreEmpresa(e.empresa), 'competidor', e.empresa, ambitoAnalitica));
    li.appendChild(nombre);
    li.appendChild(crear('span', 'cuota-evolucion', serieTxt(e.por_anio)));
    li.appendChild(crear('strong', '', `${fmtDecimal(e.por_anio[ultimo].cuota)} %`));
    li.appendChild(crear('span', 'variacion', textoVariacion(e.variacion, anterior)));
    lista.appendChild(li);
  });
  const li = crear('li');
  li.appendChild(crear('span', 'muestra rect serie-gris'));
  li.appendChild(crear('span', 'apilada-nombre',
    `${fmtEntero(d.empresas_distintas - d.empresas.length)} übrige Unternehmen`));
  li.appendChild(crear('span', 'cuota-evolucion', serieTxt(d.otros)));
  li.appendChild(crear('strong', '', `${fmtDecimal(d.otros[ultimo].cuota)} %`));
  li.appendChild(crear('span', 'variacion', ''));
  lista.appendChild(li);
  el.appendChild(lista);
  nota(el, `Anteil ${d.anios[ultimo]}${d.anios[ultimo] === d.anio_en_curso ? ' (läuft noch, *)' : ''}` +
           ` und Veränderung in Prozentpunkten gegenüber ${anterior}.`);
  const m = metodo(el);
  nota(m, `Vorgänge mit Zuschlag und genanntem Auftragnehmer seit ${d.siempre_desde}, nach dem Jahr ` +
          'des Zuschlags (ohne Datum: nach dem der ersten Veröffentlichung). Die fünf sind die ' +
          'erfolgreichsten über alle Jahre zusammen, damit jede immer dieselbe Farbe behält. ' +
          'Der Zeitraum oben wirkt sich nicht aus: Ein Marktanteil aus drei Monaten sagt nichts.');
  return el;
}

// ¿Se puede desbancar al incumbente? Con las mismas parejas contrato → renovación que las
// fichas (`_sucesiones` en el servidor).
function pintarIncumbentes(d) {
  const el = bloqueAnalitica('Ist der Bestandsanbieter zu schlagen?',
    'Bleibt ein Auftrag beim selben Unternehmen, wenn er neu vergeben wird?', 'incumbentes');
  if (!d.renovaciones) {
    nota(el, 'In diesem Bereich und Zeitraum ist noch keine Neuvergabe erkannt.');
    metodoSucesiones(el);
    return el;
  }
  if (d.suficiente) {
    const pct = Math.round(100 * d.repite / d.renovaciones);
    titular(el, `${pct} %`, `von ${fmtEntero(d.renovaciones)} Neuvergaben gingen an denselben Anbieter`);
    const verParejas = (clave, elemento) => () => irADesglose({
      origen: 'analitica', bloque: 'incumbentes', clave, unidad: 'renovaciones',
      titulo: 'Ist der Bestandsanbieter zu schlagen?', elemento });
    el.appendChild(barraApilada([
      { nombre: 'Bestandsanbieter bleibt', valor: d.repite, clase: 'serie-1',
        pista: pistaVer(d.repite),
        alPulsar: verParejas('repite', 'Gleicher Anbieter wie zuvor') },
      { nombre: 'Anbieter wechselt', valor: d.renovaciones - d.repite, clase: 'serie-gris',
        pista: pistaVer(d.renovaciones - d.repite),
        alPulsar: verParejas('cambia', 'Anbieter gewechselt') },
    ]));
  } else {
    nota(el, `Bisher nur ${d.renovaciones === 1 ? '1 Neuvergabe' : `${fmtEntero(d.renovaciones)} Neuvergaben`} ` +
             `erkannt, davon ${fmtEntero(d.repite)} an denselben Anbieter. Für einen Prozentwert ` +
             `braucht es ${d.minimo}.`);
  }
  if (d.incumbentes.length) {
    el.appendChild(crear('h4', '', 'Bestandsanbieter und wie viele Neuvergaben sie behielten'));
    for (const x of d.incumbentes) {
      el.appendChild(filaBarraProporcion(nombreEmpresa(x.empresa), x.retenidos, x.contratos,
        { titulo: x.empresa, alPulsar: () => abrirFicha('competidor', x.empresa, ambitoAnalitica) }));
    }
  }
  if (d.organos_que_cambian.length) {
    el.appendChild(crear('h4', '', 'Vergabestellen, die am häufigsten den Anbieter wechseln'));
    for (const x of d.organos_que_cambian) {
      el.appendChild(filaBarraProporcion(x.organo, x.cambios, x.renovaciones,
        { alPulsar: () => abrirFicha('organismo', x.organo, ambitoAnalitica) }));
    }
  }
  if (d.en_marcha) {
    nota(el, `${fmtEntero(d.en_marcha)} ${d.en_marcha === 1 ? 'veröffentlichte Neuvergabe ist' : 'veröffentlichte Neuvergaben sind'} noch ohne Zuschlag.`);
  }
  const m = metodoSucesiones(el);
  nota(m, 'Der Zeitraum gilt für die Neuvergabe: Es zählt, wann die zweite Ausschreibung ' +
          'veröffentlicht wurde. Da entschied sich, ob der Bestandsanbieter bleibt.');
  return el;
}

function pintarConsultas(d) {
  const el = bloqueAnalitica('Von der Markterkundung zur Ausschreibung',
    'Wie viel Vorlauf gibt eine Markterkundung, bevor die Ausschreibung kommt?',
    'consultas', { alcance: 'Ganzer Markt' });
  if (d.preparando) {
    nota(el, 'Wird noch vorbereitet: Dafür braucht die Datenbank einen neuen Index, den der ' +
             'nächste Abruf anlegt. Danach steht die Auswertung hier.');
    return el;
  }
  if (d.mediana_dias !== null) {
    titular(el, `${d.mediana_dias} ${d.mediana_dias === 1 ? 'Tag' : 'Tage'}`,
            `im Median · die Hälfte zwischen ${d.p25} und ${d.p75}`);
  }
  if (d.suficiente) {
    el.appendChild(columnasDeTramos(d.tramos, (v) => `${v} T`, 'Markterkundungen',
      (i, t) => irADesglose({ origen: 'analitica', bloque: 'consultas', clave: i,
                              unidad: 'consultas', titulo: 'Von der Markterkundung zur Ausschreibung',
                              elemento: `Vorlauf: ${tituloTramo(t, (v) => `${v} Tage`)}`,
                              periodo: 'ganzer Markt' })));
  }
  nota(el, `Im ganzen Markt ließen sich ${fmtEntero(d.enlazadas)} von ${fmtEntero(d.consultas)} ` +
           'Markterkundungen ihrer Ausschreibung zuordnen. Das ist eine Untergrenze: Viele ' +
           'bekommen für die Ausschreibung ein neues Geschäftszeichen.');
  const m = metodo(el);
  nota(m, 'Zugeordnet wird nur, was sicher ist: gleiche Register-Nr. der Vergabestelle, gleiches ' +
          'Geschäftszeichen (ohne Rücksicht auf Großschreibung und Leerzeichen) und eine später ' +
          'veröffentlichte Ausschreibung. Gemessen wird über die ganze Historie und den ganzen ' +
          'Markt, weil eine einzelne Nische kaum Fälle hat.');

  const titulo = crear('h4', '', d.abiertas_total
    ? `In deinem Bereich offen und noch ohne Ausschreibung: ${fmtEntero(d.abiertas_total)}`
    : 'Keine offene Markterkundung in deinem Bereich');
  el.appendChild(titulo);
  if (d.abiertas.length) {
    const lista = crear('div', 'lista');
    for (const it of d.abiertas) lista.appendChild(tarjeta(it));
    el.appendChild(lista);
  } else {
    nota(el, d.del_ambito === 1
      ? 'Die einzige Markterkundung in deinem Bereich ist beendet oder schon ausgeschrieben.'
      : d.del_ambito
        ? `Von den ${fmtEntero(d.del_ambito)} Markterkundungen in deinem Bereich ist keine mehr offen und ohne Ausschreibung.`
        : 'In diesem Bereich gibt es noch keine Markterkundung.');
  }
  return el;
}

function pintarAdjudicatarios(d) {
  const el = bloqueAnalitica('Wer gewinnt', 'Gewonnene Aufträge und daneben, was sie zusammen wert sind',
    'adjudicatarios');
  if (!d.empresas.length) {
    nota(el, 'In diesem Zeitraum gibt es keinen Zuschlag mit genanntem Auftragnehmer.');
    return el;
  }
  const tope = Math.max(1, ...d.empresas.map((x) => x.expedientes));
  for (const x of d.empresas.slice(0, 6)) {
    el.appendChild(filaBarra(nombreEmpresa(x.empresa), 100 * x.expedientes / tope,
                             fmtEntero(x.expedientes),
                             { apilada: true, titulo: empresaConAlias(x),
                               detalle: x.importe ? fmtImporteCorto(x.importe) : '',
                               filas: [{ valor: fmtEntero(x.expedientes), nombre: `${x.expedientes === 1 ? 'Auftrag' : 'Aufträge'} bei ` + (x.organos === 1
                                 ? 'einer Vergabestelle'
                                 : `${fmtEntero(x.organos)} Vergabestellen`) }],
                               pista: 'Klicken für das Firmenprofil',
                               alPulsar: () => abrirFicha('competidor', x.empresa, ambitoAnalitica) }));
  }
  const boton = crear('button', 'boton-sec', 'Ganze Rangliste ansehen');
  boton.addEventListener('click', () => {
    // El mismo ámbito en la pestaña, para que la lista empiece por estas empresas.
    ambitoAdjudicatarios = ambitoAnalitica;
    mostrarAmbito('adjudicatarios', ambitoAnalitica);
    mostrarVista('adjudicatarios');
  });
  el.appendChild(boton);
  const m = metodo(el);
  nota(m, `${d.distintas.toLocaleString(LOC)} verschiedene Unternehmen teilen sich ` +
          `${d.expedientes_adjudicados.toLocaleString(LOC)} Vorgänge mit Zuschlag. Der Balken ` +
          'zeigt die Zahl der Vorgänge, daneben steht ihr Wert. Gezählt werden Vorgänge, nicht ' +
          'Bekanntmachungen; Schreibvarianten derselben Firma sind zusammengefasst, und je ' +
          'Vorgang gilt der höchste veröffentlichte Wert.');
  return el;
}

// Los estados de la fuente, juntados en cuatro momentos de la vida de un expediente. El
// color sigue al momento y no al puesto: lo abierto es siempre el azul, aunque sea lo que
// menos haya, y lo cerrado va en gris porque es lo que menos se puede trabajar.
// Los tramos de la barra. El reparto lo hace el servidor (`FASES_CARTERA`), que es el
// mismo que usa el filtro `fase` de la bandeja: aquí solo el nombre y el color.
const MOMENTOS = {
  abiertas: { nombre: 'Veröffentlicht oder angekündigt', clase: 'serie-1' },
  evaluacion: { nombre: 'In Wertung', clase: 'serie-2' },
  adjudicadas: { nombre: 'Vergeben oder abgeschlossen', clase: 'serie-gris' },
  otras: { nombre: 'Zurückgezogen oder ohne Status', clase: 'serie-gris-2' },
};

// «in Wertung», y no «in wertung»: en alemán los sustantivos se quedan con su mayúscula.
const minusculaInicial = (texto) => texto.charAt(0).toLowerCase() + texto.slice(1);

// Lleva a la Bandeja con exactamente las fichas de una cifra de «Was heute wirklich
// da ist». Se quitan los demás filtros —texto, comunidad, importe, «ocultar sin plazo»—
// porque si no el número de la lista no sería el que se acaba de pulsar, y el perfil es
// el del ámbito de la Analítica. `solo_casan` deja fuera lo que sigues y ya no casa, que
// el bloque tampoco cuenta.
function irDesdeCartera(etiqueta, params, { vivas = false, orden = null, estado = '' } = {}) {
  kpiActivo = null;
  cierranEnDias = '';
  soloNovedades = false;
  $('tab-novedades').classList.remove('activo');
  ponerConPlazo(false);
  $('q').value = '';
  $('estado').value = estado;
  $('land').value = paisDe(ambitoAnalitica);
  $('bundesland').value = '';
  $('importe_min').value = '';
  ponerMasFiltros();
  const perfil = perfilDe(ambitoAnalitica);
  $('perfil').value = [...$('perfil').options].some((o) => o.value === perfil) ? perfil : '';
  $('vivas').checked = vivas;
  if (orden) $('orden').value = orden;
  filtroAnalitica = { etiqueta, params: { solo_casan: '1', ...params } };
  for (const b of $('kpis').querySelectorAll('button.kpi')) b.classList.remove('activo');
  mostrarVista('bandeja');
  cargarLista();
}

function pintarCartera(d) {
  const el = bloqueAnalitica('Was heute wirklich da ist',
    'Ist das eine Pipeline oder ein historisches Archiv?', 'cartera', { alcance: 'Stand heute' });
  const fila = crear('div', 'cifras-fila');
  const corte = fmtDecimal(d.puntuacion_lista_corta);
  // En el orden en que se trabaja: lo que se puede presentar hoy, primero. Los nombres
  // dicen de qué periodo es cada cifra porque «413 Treffer» se leía como pipeline,
  // y es todo lo que ha casado desde que hay datos, abierto o no.
  const cifras = [
    ['mit laufender Frist', 'Angebot heute noch möglich', d.con_plazo_abierto, 'ojo',
     () => irDesdeCartera('mit laufender Frist', {}, { vivas: true })],
    ['Treffer', 'seit es Daten gibt, laufend oder nicht', d.expedientes, '',
     () => irDesdeCartera('alle Treffer', {})],
    [`über ${corte} Punkte`, 'die mit der besten Passung', d.lista_corta, '',
     () => irDesdeCartera(`über ${corte} Punkte`,
       { puntuacion_min: String(d.puntuacion_lista_corta) }, { orden: 'puntuacion' })],
    ['ohne laufende Frist', 'geschlossen, vergeben oder abgelaufen', d.sin_plazo_abierto, '',
     () => irDesdeCartera('ohne laufende Frist', { cerradas: '1' })],
  ];
  for (const [etiqueta, pie, valor, clase, alPulsar] of cifras) {
    const c = crear('button', `cifra-cartera ${clase}`.trim());
    c.title = 'Diese Ausschreibungen im Posteingang zeigen';
    c.appendChild(crear('span', '', etiqueta));
    c.appendChild(crear('b', '', valor.toLocaleString(LOC)));
    c.appendChild(crear('span', 'pie', pie));
    c.addEventListener('click', alPulsar);
    fila.appendChild(c);
  }
  el.appendChild(fila);

  el.appendChild(barraApilada(d.fases.map((f) => ({
    nombre: MOMENTOS[f.clave].nombre,
    valor: f.expedientes,
    clase: MOMENTOS[f.clave].clase,
    alPulsar: () => irDesdeCartera(minusculaInicial(MOMENTOS[f.clave].nombre), { fase: f.clave }),
  }))));

  // La frase sale del dato: el día que esto sea un pipeline de verdad, dejará de decir
  // que es un archivo.
  const publicadas = (d.fases.find((f) => f.clave === 'abiertas') || {}).expedientes || 0;
  nota(el, d.es_archivo_historico
    ? `Von ${d.expedientes.toLocaleString(LOC)} Treffern ` +
      `${d.con_plazo_abierto === 1 ? 'hat 1' : `haben ${fmtEntero(d.con_plazo_abierto)}`} eine ` +
      'laufende Frist: Das ist vor allem ein historisches Archiv. Sein Wert liegt in den ' +
      'anderen Blöcken, nicht im Abgeben von Angeboten.'
    : `${fmtEntero(d.con_plazo_abierto)} Treffer ${d.con_plazo_abierto === 1 ? 'hat' : 'haben'} ` +
      'eine laufende Frist: Hier gibt es eine lebendige Pipeline, an der du im Posteingang ' +
      'arbeiten kannst.');
  if (publicadas > d.con_plazo_abierto) {
    nota(el, `„${MOMENTOS.abiertas.nombre}“ (${fmtEntero(publicadas)}) ist der Status laut Quelle; ` +
      'als „mit laufender Frist“ zählt davon nur, was noch nicht abgelaufen ist. Klick auf ' +
      'eine Zahl oder einen Abschnitt, um die Ausschreibungen im Posteingang zu sehen.');
  } else {
    nota(el, 'Klick auf eine Zahl oder einen Abschnitt, um die Ausschreibungen im Posteingang zu sehen.');
  }
  const m = metodo(el, 'Nach Status aufschlüsseln');
  if (d.consultas_previas_sin_importe) {
    nota(m, (d.consultas_previas_sin_importe === 1 ? '1 davon ist eine Markterkundung'
      : `${fmtEntero(d.consultas_previas_sin_importe)} davon sind Markterkundungen`) +
      ' ohne veröffentlichten Wert: die Tür vor der Ausschreibung, noch kein Auftrag.');
  }
  tablaEscueta(m, d.estados.map((e) => [nombreEstado(e.estado), e.expedientes.toLocaleString(LOC), true]));
  return el;
}

// Lo que se lee primero: las cifras que responden a cada tarjeta, en una fila. Cada una
// lleva a su tarjeta, que es donde está el porqué.
function pintarCompetencia(d) {
  const el = bloqueAnalitica('Wie viel Wettbewerb es gibt',
    'Wie viele Unternehmen bieten pro Ausschreibung?',
    'competencia');
  if (!d || !d.suficiente) return insuficiente(el,
    `${(d && d.minimo) || 10} Zuschläge mit Zahl der Angebote`, 'Daten');
  const corto = (v) => fmtDecimal(v, Number.isInteger(v) ? 0 : 1);
  titular(el, `${corto(d.mediana)} ${d.mediana === 1 ? 'Angebot' : 'Angebote'}`,
    `im Median · die Hälfte zwischen ${corto(d.p25)} und ${corto(d.p75)} · ${d.pct_oferta_unica} % mit nur einem Angebot`);
  el.appendChild(columnas(d.tramos.map((t, i) => ({
    etiqueta: t.etiqueta, valor: t.expedientes,
    alPulsar: t.expedientes ? () => irADesglose({
      origen: 'analitica', bloque: 'competencia', clave: i,
      titulo: 'Wie viel Wettbewerb es gibt',
      elemento: /Angebot/.test(t.etiqueta) ? t.etiqueta : `${t.etiqueta} Angebote` }) : null,
    pista: pistaVer(t.expedientes),
  })), { serie: 'Vorgänge', etiquetarTodo: true, mostrarPct: true }));

  const filas = [];
  if (d.pyme_sabidas > 0) {
    const pctPyme = Math.round(100 * d.pyme_ganadas / d.pyme_sabidas);
    filas.push(['Zuschläge an KMU',
      `${pctPyme} % (${fmtEntero(d.pyme_ganadas)} von ${fmtEntero(d.pyme_sabidas)})`, true]);
  }
  if (d.dispersion && d.dispersion.suficiente) {
    filas.push(['Abstand zwischen höchstem und niedrigstem Angebot',
      `${fmtDecimal(d.dispersion.mediana)} % (die Hälfte zwischen ${fmtDecimal(d.dispersion.p25)} und ${fmtDecimal(d.dispersion.p75)} %)`, true]);
  }
  if (filas.length) tablaEscueta(el, filas);

  const m = metodo(el);
  nota(m, `Gemessen an ${fmtEntero(d.expedientes)} Vorgängen, die die Zahl der eingegangenen ` +
          'Angebote nennen.');
  return el;
}

function pintarNivelesAdmin(d) {
  const el = bloqueAnalitica('Welche Verwaltungsebene einkauft',
    'Sind es Bund, Länder, Kommunen oder andere öffentliche Auftraggeber?',
    'niveles-admin');
  if (!d || !d.con_nivel) {
    nota(el, 'Noch keine Vorgänge mit erkannter Verwaltungsebene.');
    return el;
  }
  const tope = Math.max(1, ...d.niveles.map((x) => x.expedientes));
  for (const x of d.niveles) {
    const pct = Math.round(100 * x.expedientes / d.con_nivel);
    el.appendChild(filaBarra(x.nivel, 100 * x.expedientes / tope,
      `${fmtEntero(x.expedientes)} (${pct} %)`,
      { apilada: true, pista: pistaVer(x.expedientes),
        alPulsar: () => irADesglose({
          origen: 'analitica', bloque: 'niveles-admin', clave: x.nivel,
          titulo: 'Welche Verwaltungsebene einkauft', elemento: x.nivel }) }));
  }
  const m = metodo(el);
  nota(m, `${fmtEntero(d.con_nivel)} Vorgänge, eingeordnet nach der Art des Auftraggebers` +
          (d.sin_nivel ? ` (${fmtEntero(d.sin_nivel)} ohne Zuordnung).` : '.'));
  return el;
}

const ETIQUETAS_ACTIVIDAD = {
  presentada: { nombre: 'Abgegeben', clase: 'serie-3' },
  siguiendo: { nombre: 'Beobachtet', clase: 'serie-1' },
  vista: { nombre: 'Gesehen', clase: 'serie-4' },
  nuevo: { nombre: 'Ungeprüft', clase: 'serie-2' },
  descartado: { nombre: 'Verworfen', clase: 'serie-gris' },
};

function pintarActividad(d) {
  const el = bloqueAnalitica('Deine Arbeit im Radar',
    'Wie viel vom Markt beobachtest du, wofür gibst du ab, was verwirfst du, und warum?',
    'actividad', { alcance: 'Stand heute' });
  if (!d || !d.total) {
    nota(el, 'In diesem Bereich ist noch nichts bearbeitet.');
    return el;
  }
  titular(el, fmtEntero(d.total), 'Vorgänge insgesamt, Verworfenes eingeschlossen');
  el.appendChild(barraApilada(d.estados.map((s) => ({
    nombre: ETIQUETAS_ACTIVIDAD[s.clave].nombre,
    valor: s.expedientes,
    clase: ETIQUETAS_ACTIVIDAD[s.clave].clase,
    pista: 'Im Posteingang zeigen',
    alPulsar: () => irDesdeCartera(
      ETIQUETAS_ACTIVIDAD[s.clave].nombre.toLowerCase(), {}, { vivas: false, estado: s.clave },
    ),
  }))));
  if (d.motivos_descarte && d.motivos_descarte.length) {
    el.appendChild(crear('h4', '', 'Warum verworfen wird'));
    const tope = Math.max(1, ...d.motivos_descarte.map((x) => x.expedientes));
    for (const x of d.motivos_descarte) {
      el.appendChild(filaBarra(nombreMotivo(x.motivo), 100 * x.expedientes / tope,
        fmtEntero(x.expedientes), { apilada: true }));
    }
  }
  return el;
}

function pintarComparativaPerfiles(d) {
  if (!d || d.modo !== 'tabla' || !d.perfiles || d.perfiles.length < 2) return null;
  const el = bloqueAnalitica('Deine Suchprofile im Vergleich',
    'Welches hat mehr Volumen, größere Aufträge oder weniger Wettbewerb?',
    'comparativa-perfiles');
  const tabla = crear('table', 'tabla-escueta tabla-comparada tabla-perfiles');
  const thead = document.createElement('thead');
  const headTr = document.createElement('tr');
  for (const [txt, num] of [
    ['Suchprofil', false], ['Vorg.', true], ['Laufend', true],
    ['Wert (Med.)', true], ['Abschlag (Med.)', true], ['Frist', true], ['1 Angebot', true],
  ]) {
    headTr.appendChild(ayudaSiBaja(crear('th', num ? 'num' : '', txt), txt));
  }
  thead.appendChild(headTr);
  tabla.appendChild(thead);
  const tbody = document.createElement('tbody');
  for (const p of d.perfiles) {
    const tr = document.createElement('tr');
    tr.appendChild(crear('td', '', p.perfil));
    tr.appendChild(crear('td', 'num', fmtEntero(p.expedientes)));
    tr.appendChild(crear('td', 'num', fmtEntero(p.abiertas)));
    tr.appendChild(crear('td', 'num', fmtImporteCorto(p.importe_mediano)));
    tr.appendChild(crear('td', 'num', p.baja_mediana !== null ? `${fmtDecimal(p.baja_mediana)} %` : '—'));
    tr.appendChild(crear('td', 'num', p.plazo_mediano !== null ? `${p.plazo_mediano} T` : '—'));
    tr.appendChild(crear('td', 'num', p.pct_oferta_unica !== null ? `${p.pct_oferta_unica} %` : '—'));
    hacerPulsable(tr, () => {
      const valor = `perfil:${p.perfil}`;
      if ([...$('analitica-perfil').options].some((o) => o.value === valor)) {
        ambitoAnalitica = conPais(paisDe(ambitoAnalitica), valor);
        mostrarAmbito('analitica', ambitoAnalitica);
        cargarAnalitica();
      }
    });
    tr.title = `Auswertung nach Suchprofil „${p.perfil}“ filtern`;
    tbody.appendChild(tr);
  }
  tabla.appendChild(tbody);
  el.appendChild(tabla);
  nota(el, 'Klick auf ein Suchprofil, um die ganze Auswertung danach zu filtern.');
  return el;
}

// --- La portada -------------------------------------------------------------------
//
// Lo que hay que ver al abrir la pestaña, en una pantalla y media: qué ha pasado
// (titulares), las cuatro cifras que fijan una oferta, cuándo hay trabajo, a cuánto se
// cierra y contra quién. El reparto que hay detrás de cada cifra está en el detalle.

const porcentaje = (v) => `${fmtDecimal(v, Number.isInteger(v) ? 0 : 1)} %`;

// Los dos últimos años de una cifra, si los dos tienen casos bastantes.
function dosAnios(e, clave) {
  const [antes, este] = e.comparado[clave].anios.slice(-2);
  return antes && este && antes.valor !== null && este.valor !== null ? [antes, este] : null;
}

function textoCambioExpedientes(d) {
  const e = d.evolucion;
  const dos = dosAnios(e, 'expedientes');
  // «Lo que va de año» es el único periodo con un «antes» de la misma forma.
  if (d.generado_para.desde !== `${e.anio}-01` || !dos || !dos[0].valor) return '';
  const cambio = Math.round(100 * (dos[1].valor - dos[0].valor) / dos[0].valor);
  const antes = `im gleichen Zeitraum ${dos[0].anio} (${fmtEntero(dos[0].valor)})`;
  return cambio === 0 ? `Genauso viele wie ${antes}.`
    : `${Math.abs(cambio)} % ${cambio > 0 ? 'mehr' : 'weniger'} als ${antes}.`;
}

// Las frases. El servidor dice qué merece un titular y con qué cifras (`_titulares`).
// Cada una: [titular, detalle, tarjeta a la que lleva].
const FRASES = {
  importe: (t) => {
    const [antes, ahora] = [fmtImporteCorto(t.anterior.valor), fmtImporteCorto(t.este.valor)];
    const paso = `Der mediane Auftragswert lag ${t.anterior.anio} bei ${antes} und liegt ${t.este.anio} bei ${ahora}`;
    if (t.vuelve) {
      return [`Die Aufträge sind wieder so groß wie ${t.previo.anio}`,
              `${paso}. ${t.previo.anio} waren es ${fmtImporteCorto(t.previo.valor)}.`, 'importes'];
    }
    return [t.este.valor > t.anterior.valor ? 'Die Aufträge sind größer als vor einem Jahr'
      : 'Die Aufträge sind kleiner als vor einem Jahr', `${paso}.`, 'importes'];
  },
  oferta_unica: (t) => {
    const sola = t.bajas.find((b) => b.etiqueta === '1 Angebot');
    const muchas = t.bajas.find((b) => b.etiqueta === '4–6');
    const deDiez = Math.round(t.pct / 10);
    const cuantos = deDiez !== 5 ? `${deDiez} von 10 Vergaben`
      : t.pct < 50 ? 'fast der Hälfte der Vergaben'
        : t.pct > 50 ? 'mehr als der Hälfte der Vergaben' : 'der Hälfte der Vergaben';
    return [`Bei ${cuantos} bietet nur ein Unternehmen`,
            `${fmtEntero(t.expedientes)} von ${fmtEntero(t.de)} Vorgängen.` + (sola && muchas
              ? ` Dort beträgt der Preisabschlag ${porcentaje(sola.baja_mediana)}, bei 4 bis 6 ` +
                `Angeboten ${porcentaje(muchas.baja_mediana)}.` : ''), 'competencia'];
  },
  vencen: (t) => {
    const mes = (m) => MESES_LARGOS[Number(m.slice(5, 7)) - 1];
    return [t.contratos === 1 ? `Ein Vertrag läuft vor ${mes(t.antes_de)} aus`
      : `${fmtEntero(t.contratos)} Verträge laufen vor ${mes(t.antes_de)} aus`,
            t.pico ? `${fmtEntero(t.pico.contratos)} davon zwischen ${mes(t.pico.meses[0])} und ` +
              `${mes(t.pico.meses[1])}.`
              : `Und ${fmtEntero(t.en_total)} in den nächsten ${t.meses} Monaten.`, 'renovaciones'];
  },
  baja: (t) => [t.este.valor > t.anterior.valor ? 'Die Preisabschläge sind höher als vor einem Jahr'
    : 'Die Preisabschläge sind niedriger als vor einem Jahr',
    `Der mediane Preisabschlag geht von ${porcentaje(t.anterior.valor)} auf ${porcentaje(t.este.valor)}.`, 'baja'],
  expedientes: (t) => {
    const cambio = Math.round(100 * Math.abs(t.este.valor / t.anterior.valor - 1));
    return [`Es wird ${cambio} % ${t.este.valor > t.anterior.valor ? 'mehr' : 'weniger'} ausgeschrieben als vor einem Jahr`,
            `${fmtEntero(t.este.valor)} Vorgänge gegenüber ${fmtEntero(t.anterior.valor)} im ` +
            `gleichen Zeitraum ${t.anterior.anio}.`, 'calendario'];
  },
  incumbentes: (t) => {
    const pct = Math.round(100 * t.repite / t.renovaciones);
    return [pct >= 50 ? 'Bei Neuvergaben bleibt meist der bisherige Anbieter'
      : 'Bei Neuvergaben wechselt meist der Anbieter',
      `Der Bestandsanbieter behielt ${fmtEntero(t.repite)} von ${fmtEntero(t.renovaciones)} ` +
      `Neuvergaben (${pct} %).`, 'incumbentes'];
  },
};

// `prefijo` es el de los id de las tarjetas de una ficha, que conviven con las de aquí.
function pintarTitulares(titulares, frases = FRASES, prefijo = '') {
  if (!titulares.length) return null;
  const caja = crear('div', 'titulares');
  for (const t of titulares) {
    const [frase, detalle, ancla] = frases[t.tipo](t);
    const b = crear('button', 'titular-frase');
    b.type = 'button';
    b.appendChild(crear('strong', '', frase));
    b.appendChild(crear('span', '', detalle));
    b.addEventListener('click', () => irAAncla(prefijo + ancla));
    caja.appendChild(b);
  }
  return caja;
}

// Las cuatro cifras: la del periodo elegido en grande, los dos últimos años en texto y su
// tendencia por trimestres. Sin flechas ni verde y rojo: que baje el importe no es bueno
// ni malo, y un cambio de un trimestre a otro casi siempre es ruido.
function pintarCifrasClave(d) {
  const e = d.evolucion;
  const dias = (v) => `${fmtEntero(v)} ${Math.round(v) === 1 ? 'Tag' : 'Tage'}`;
  const fila = crear('div', 'cifras-clave');
  const cifras = [
    ['Auftragswert (Median)', d.importes.mediana, fmtImporteCorto, 'importe', 'importes', 'importe_mediano'],
    d.baja.suficiente && ['Preisabschlag (Median)', d.baja.mediana, porcentaje, 'baja', 'baja', 'baja_mediana'],
    d.competencia.suficiente && ['Nur ein Angebot', d.competencia.pct_oferta_unica,
      porcentaje, 'oferta_unica', 'competencia', ''],
    d.ciclo.suficiente && ['Bis zum Zuschlag', d.ciclo.mediana_dias, dias, 'ciclo', 'ciclo',
      'ciclo_mediano'],
  ].filter((c) => c && c[1] !== null);
  const deEsteAnio = d.generado_para.desde === `${e.anio}-01`;
  const ref = d.comparativa_perfiles && d.comparativa_perfiles.modo === 'referencia'
    ? d.comparativa_perfiles.referencia : null;
  for (const [etiqueta, valor, formato, clave, ancla, campo] of cifras) {
    const b = crear('button', 'cifra-clave');
    b.type = 'button';
    b.appendChild(ayudaSiBaja(crear('span', 't', etiqueta), etiqueta));
    b.appendChild(crear('span', 'n', formato(valor)));
    const dos = dosAnios(e, clave);
    if (dos) {
      const antes = `${dos[0].anio}: ${formato(dos[0].valor)}`;
      b.appendChild(crear('span', 's', deEsteAnio ? `${antes} im gleichen Zeitraum`
        : `${dos[1].anio}: ${formato(dos[1].valor)} · ${antes}`));
    }
    if (ref && campo && ref[campo] !== null) {
      b.appendChild(crear('span', 's', `alle deine Suchprofile: ${formato(ref[campo])}`));
    }
    const tendencia = chispa(e.series[clave], e.trimestres, formato);
    if (tendencia) b.appendChild(tendencia);
    b.addEventListener('click', () => irAAncla(ancla));
    fila.appendChild(b);
  }
  return fila;
}

function pintarBajaPorOfertas(d) {
  const puntos = d.baja_por_ofertas.filter((b) => b.baja_mediana !== null);
  if (puntos.length < 3) return null;
  // El título dice lo que se ve solo si se ve: con otros datos podría no ser así.
  const sube = puntos[puntos.length - 1].baja_mediana > puntos[0].baja_mediana + 3;
  const el = bloqueAnalitica(sube ? 'Mehr Angebote, höherer Preisabschlag' : 'Preisabschlag nach Zahl der Angebote',
    'Medianer Preisabschlag, je nachdem, wie viele Unternehmen bieten', 'baja-por-ofertas');
  el.appendChild(lineas(puntos.map((b) => ({
    etiqueta: b.etiqueta, pie: `${fmtEntero(b.comparables)} Zuschl.`,
    titulo: b.etiqueta === '1 Angebot' ? 'Ein Angebot' : `${b.etiqueta} Angebote`,
    valor: b.baja_mediana,
    filas: [{ valor: porcentaje(b.baja_mediana), nombre: 'medianer Preisabschlag', clase: 'serie-1' },
            { valor: fmtEntero(b.comparables), nombre: b.comparables === 1 ? 'Zuschlag' : 'Zuschläge' }],
  })), { formato: porcentaje, etiquetarTodo: true, relleno: true }));
  return el;
}

function pintarTipico(d) {
  const el = bloqueAnalitica('Der typische Auftrag',
    'Der Median und der Bereich, in dem die mittlere Hälfte liegt', 'tipico');
  const dias = (v) => `${fmtEntero(v)} ${Math.round(v) === 1 ? 'Tag' : 'Tage'}`;
  const meses = (v) => `${fmtDecimal(v, Number.isInteger(v) ? 0 : 1)} ${v === 1 ? 'Monat' : 'Monate'}`;
  const filas = [
    ['Auftragswert', d.importes, d.importes.mediana, fmtImporteCorto, 'importes'],
    d.baja.suficiente && ['Preisabschlag', d.baja, d.baja.mediana, porcentaje, 'baja'],
    d.plazo.suficiente && ['Angebotsfrist', d.plazo, d.plazo.mediana_dias, dias, 'plazo'],
    d.ciclo.suficiente && ['Bis zum Zuschlag', d.ciclo, d.ciclo.mediana_dias, dias, 'ciclo'],
    d.duracion && d.duracion.suficiente
      && ['Laufzeit', d.duracion, d.duracion.mediana_meses, meses, 'duracion'],
  ].filter((f) => f && f[2] !== null && f[1].p75 !== null);
  if (!filas.length) return null;
  for (const [nombre, b, mediana, formato, ancla] of filas) {
    el.appendChild(tira({ nombre, valor: formato(mediana), p25: b.p25, mediana, p75: b.p75,
                          formato, alPulsar: () => irAAncla(ancla) }));
  }
  return el;
}

function pintarQueDecide(d) {
  const cm = d.criterios_mezcla;
  if (!cm || !cm.suficiente) return null;
  const el = bloqueAnalitica('Was entscheidet',
    `Durchschnittliches Gewicht der Zuschlagskriterien in ${fmtEntero(cm.expedientes)} Ausschreibungen`, 'criterios');
  titular(el, `${Math.round(cm.precio)} %`, 'zählt der Preis');
  el.appendChild(barraApilada([
    { nombre: 'Preis', valor: cm.precio, clase: 'serie-1' },
    { nombre: 'Qualität', valor: cm.tecnico_auto, clase: 'tono-2' },
    { nombre: 'Wertungsspielraum', valor: cm.subjetivo, clase: 'tono-3' },
  ], { soloPct: true }));
  const filas = [];
  if (d.comparables_precio > 0) {
    filas.push(['Es gewinnt nicht das billigste Angebot',
      `${Math.round(100 * d.gana_tecnica / d.comparables_precio)} % ` +
      `(${fmtEntero(d.gana_tecnica)} von ${fmtEntero(d.comparables_precio)})`]);
  }
  if (d.tecnica_por_peso && d.tecnica_por_peso.suficiente) {
    filas.push(['… wenn der Preis unter 60 % zählt', `${d.tecnica_por_peso.precio_bajo.pct} %`]);
    filas.push(['… wenn er 60 % oder mehr zählt', `${d.tecnica_por_peso.precio_alto.pct} %`]);
  }
  if (d.criterios_sabidos > 0) {
    filas.push(['Nur der Preis entscheidet',
      `${fmtEntero(d.solo_precio)} von ${fmtEntero(d.criterios_sabidos)}`]);
  }
  if (filas.length) tablaEscueta(el, filas);
  const m = metodo(el);
  nota(m, 'Durchschnitt statt Median, weil sich die Durchschnitte zu 100 addieren. Das ' +
          'Gewinnerangebot wird mit dem niedrigsten verglichen, sofern es mindestens zwei gab.');
  return el;
}

// Dos tarjetas en una fila, una más ancha que la otra si se pide. Si falta una, la otra se
// queda con el ancho entero; si no caben, una debajo de otra.
function filaPortada(bloques, { desigual = false } = {}) {
  const hay = bloques.filter(Boolean);
  if (!hay.length) return null;
  const fila = crear('div', 'portada-fila');
  if (desigual && hay.length > 1) fila.classList.add('desigual');
  for (const b of hay) fila.appendChild(b);
  return fila;
}

function pintarPortada(d) {
  const portada = crear('div', 'portada');
  const mercado = d.generado_para.mercado;
  for (const parte of [
    pintarTitulares(d.titulares),
    pintarCifrasClave(d),
    filaPortada([pintarRitmo(d.evolucion, d.calendario),
                 pintarRenovaciones(d.renovaciones, mercado)], { desigual: true }),
    filaPortada([pintarBajaPorOfertas(d.competencia), pintarTipico(d)]),
    filaPortada([pintarAdjudicatarios(d.adjudicatarios), pintarQueDecide(d.competencia)]),
  ]) {
    if (parte) portada.appendChild(parte);
  }
  return portada;
}

// Mientras llega el rango nuevo se deja el anterior a la vista, apagado, en lugar de
// vaciar la pestaña: así no salta nada de sitio y se ve qué es lo que va a cambiar.
let pasadaAnalitica = 0;

async function cargarAnalitica() {
  const pasada = ++pasadaAnalitica;
  const rango = rangosAnalitica().find((r) => r.clave === rangoAnalitica);
  const ambito = ambitoAnalitica;
  const cont = $('analitica');
  const habia = cont.querySelector('.bloque') !== null;
  const carga = habia ? null : empezarCarga('analitica', esMercado(ambito)
    ? 'Wird über die Historie berechnet … beim ersten Mal dauert ein Thema ein paar Sekunden'
    : 'Wird über die Historie berechnet …', { tipo: 'analitica' });
  if (habia) cont.classList.add('recargando');

  $('analitica-rango').innerHTML = rangosAnalitica().map((r) =>
    `<button class="ventana ${r.clave === rangoAnalitica ? 'activa' : ''}"
             data-rango="${r.clave}"><div class="t"></div></button>`).join('');
  [...$('analitica-rango').querySelectorAll('.ventana')].forEach((b, i) => {
    b.querySelector('.t').textContent = rangosAnalitica()[i].etiqueta;
    b.addEventListener('click', () => {
      rangoAnalitica = b.dataset.rango;
      cargarAnalitica();
    });
  });

  let d;
  try {
    const p = ponerAmbito(new URLSearchParams({ desde: rango.desde }), ambito);
    d = await (await fetch('/api/analitica?' + p)).json();
  } catch {
    d = { error: 'Die Auswertung konnte nicht geladen werden.' };
  }
  // Si mientras tanto se ha pedido otro rango, esta respuesta ya no es la que se mira.
  if (pasada !== pasadaAnalitica) return;
  if (carga && !carga.terminar()) return;
  cont.classList.remove('recargando');
  cont.textContent = '';
  tooltip().hidden = true;
  $('analitica-resumen').textContent = '';

  if (d.error) {
    cont.appendChild(crear('p', 'vacio', d.error));
    return;
  }
  const g = d.generado_para;
  if (!g.expedientes) {
    cont.innerHTML = g.mercado
      ? `<p class="vacio">Nichts zu diesem Thema in diesem Zeitraum. Nach einem Update
         werden die Themen beim nächsten Abruf berechnet.</p>`
      : `<p class="vacio">Keine Treffer in diesem Zeitraum. ${masDatos(ambitoAnalitica)}</p>`;
    return;
  }

  $('analitica-resumen').innerHTML =
    `<strong>${g.expedientes.toLocaleString(LOC)}</strong> ${g.expedientes === 1 ? 'Vorgang' : 'Vorgänge'} ` +
    `(<span id="an-anuncios"></span> ${g.anuncios === 1 ? 'Bekanntmachung' : 'Bekanntmachungen'}) ` +
    `seit <span id="an-desde"></span><span id="an-pais"></span>` +
    `<span id="an-perfil"></span>.<span id="an-antes"></span>`;
  $('an-anuncios').textContent = g.anuncios.toLocaleString(LOC);
  $('an-desde').textContent = g.desde ? nombreMes(g.desde) : 'dem Anfang';
  // Los perfiles no suman: un 9,5 % de los expedientes casa con dos o más, así que si
  // alguien suma los filtros le sale más que el total.
  $('an-pais').textContent = g.land ? ` · nur ${nombrePais(g.land)}` : '';
  $('an-perfil').textContent = g.mercado
    ? ` · Thema „${nombreTema(g.categoria)}“: der ganze Markt, auch außerhalb deiner Suchprofile`
    : g.perfil
      ? ` · Suchprofil „${g.perfil}“ (manche zählen auch in anderen)`
      : '';

  const cambio = textoCambioExpedientes(d);
  if (cambio) $('an-antes').textContent = ` ${cambio}`;

  cont.appendChild(pintarPortada(d));

  // Y debajo el detalle, un capítulo cada vez: los cuatro seguidos eran veinte tarjetas
  // iguales. Cada capítulo, sus tarjetas en orden; el mosaico las reparte en dos columnas
  // sin huecos (ver `mosaico`). Las de doce meses van a todo el ancho, y por eso al final
  // de su capítulo: en medio partirían el mosaico y dejarían un escalón encima.
  const capitulos = [
    {
      id: 'cap-ritmo',
      titulo: 'Preise und Fristen',
      bloques: [
        pintarImportes(d.importes), pintarBaja(d.baja),
        pintarPlazo(d.plazo), pintarCiclo(d.ciclo),
        d.duracion ? pintarDuracion(d.duracion) : null,
        d.desiertas ? pintarDesiertas(d.desiertas) : null,
      ],
    },
    {
      id: 'cap-territorio',
      titulo: 'Länder und Regionen',
      bloques: [
        d.paises ? aTodoAncho(pintarPaises(d.paises)) : null,
        // Los Bundesländer, solo con Alemania elegida o sin elegir país.
        d.comunidades ? pintarTerritorio(d.comunidades.adjudicadas, {
          titulo: 'Wo in Deutschland Zuschläge erteilt wurden',
          pregunta: 'Wo ist das bereits vergebene Geld gelandet, und wie viele Vorgänge waren es?',
          ancla: 'comunidades-adjudicadas',
          bloque: 'comunidades-adjudicadas',
          claveEstado: 'adjudicadas',
        }) : null,
        d.comunidades ? pintarTerritorio(d.comunidades.activas, {
          titulo: 'Wo in Deutschland noch Geld im Spiel ist',
          pregunta: 'Wo laufen Verfahren, deren Frist noch offen ist?',
          ancla: 'comunidades-activas',
          bloque: 'comunidades-activas',
          claveEstado: 'activas',
          alcance: 'Stand heute',
        }) : null,
      ],
    },
    {
      id: 'cap-actores',
      titulo: 'Einkäufer und Wettbewerb',
      bloques: [
        pintarOrganos(d.organos, g.mercado),
        d.niveles_admin ? pintarNivelesAdmin(d.niveles_admin) : null,
        d.competencia ? pintarCompetencia(d.competencia) : null,
        pintarCpv(d.cpv), pintarProcedimiento(d.procedimiento),
        aTodoAncho(pintarCuota(d.cuota)),
        aTodoAncho(pintarEstacionalidad(d.estacionalidad)),
      ],
    },
    {
      id: 'cap-oportunidad',
      titulo: 'Chancen und Bestand',
      bloques: [
        pintarConsultas(d.consultas), pintarIncumbentes(d.incumbentes),
        d.cartera ? pintarCartera(d.cartera) : null,
        d.actividad ? pintarActividad(d.actividad) : null,
        d.comparativa_perfiles ? pintarComparativaPerfiles(d.comparativa_perfiles) : null,
      ],
    },
  ];

  const cab = crear('div', 'detalle-cab');
  cab.appendChild(crear('h2', '', 'Im Detail'));
  const seg = crear('div', 'segmentos capitulos');
  seg.setAttribute('role', 'group');
  seg.setAttribute('aria-label', 'Kapitel der Detailansicht');
  cab.appendChild(seg);
  cont.appendChild(cab);
  const pintados = [];
  for (const cap of capitulos) {
    const bloques = cap.bloques.filter(Boolean);
    if (!bloques.length) continue;
    const seccion = crear('section', 'capitulo');
    seccion.id = cap.id;
    seccion.appendChild(crear('h2', 'capitulo-titulo', cap.titulo));
    seccion.appendChild(mosaico(bloques));
    cont.appendChild(seccion);
    const btn = crear('button', '', cap.titulo);
    btn.type = 'button';
    btn.dataset.capitulo = cap.id;
    btn.addEventListener('click', () => abrirCapitulo(cap.id));
    seg.appendChild(btn);
    pintados.push(cap.id);
  }
  // El que estaba abierto, para que cambiar de rango o volver de una lista no lo cierre.
  if (pintados.length) {
    abrirCapitulo(pintados.includes(capituloAnalitica) ? capituloAnalitica : pintados[0]);
  }
}
