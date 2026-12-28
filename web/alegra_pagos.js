/* Módulo de pagos Alegra: hoja «Subir pagos», «Pagos registrados», «Informe» e «Inicio».
   El servidor valida sesión, CSRF, rol y empresa en cada solicitud; aquí solo se muestra. */
(() => {
  const LABELS = { antiguo: 'Alegra Antiguo', lidera: 'Alegra Lidera', alianza: 'Alegra Alianza', prosperar: 'Alegra Prosperar', siesa: 'Siesa Alianza' };
  const ALL_COLUMNS = [
    { key: 'cuenta_bancaria', label: 'Cuenta bancaria', list: 'cuenta_bancaria', width: 190 },
    { key: 'fecha', label: 'Fecha', width: 120, placeholder: 'AAAA-MM-DD' },
    { key: 'contacto', label: 'Contacto', list: 'contacto', width: 230 },
    { key: 'tipo', label: 'Tipo de transacción', fixed: 'tipo', width: 120 },
    { key: 'metodo', label: 'Método de pago', fixed: 'metodo', width: 140 },
    { key: 'centro_costos', label: 'Centro de costos', list: 'centro_costos', width: 150 },
    { key: 'concepto', label: 'Concepto', list: 'concepto', width: 270 },
    { key: 'cantidad', label: 'Cantidad', width: 80, numeric: true, placeholder: '1' },
    { key: 'valor', label: 'Valor', width: 120, numeric: true },
    { key: 'nota', label: 'Nota', width: 180 },
    { key: 'observaciones', label: 'Observaciones', width: 180 },
    { key: 'cliente', label: 'Cliente', fixed: 'cliente', width: 90, nuevo: true, placeholder: 'CREAR' },
    { key: 'tipo_contacto', label: 'Tipo', fixed: 'tipo_contacto', width: 150, nuevo: true },
    { key: 'tipo_identificacion', label: 'Tipo de identificación', fixed: 'tipo_identificacion', width: 230, nuevo: true },
    { key: 'numero_identificacion', label: 'Número de identificación', width: 150, nuevo: true },
    { key: 'nombre', label: 'Nombre', width: 160, nuevo: true },
    { key: 'apellido', label: 'Apellido', width: 160, nuevo: true },
    { key: 'tipo_persona', label: 'Tipo de persona (solo NIT)', fixed: 'tipo_persona', width: 160, nuevo: true },
    { key: 'responsabilidad', label: 'Responsabilidad tributaria (solo NIT)', fixed: 'responsabilidad', width: 230, nuevo: true },
    { key: 'municipio', label: 'Municipio / Departamento', list: 'municipio', width: 210, nuevo: true },
    { key: 'direccion', label: 'Dirección', width: 200, nuevo: true },
  ];
  // «Subir pagos Beta» de Siesa usa solo las 11 columnas del pago (Siesa no crea contactos).
  let COLUMNS = ALL_COLUMNS;
  const target = () => state.company === 'siesa' ? 'Siesa' : 'Alegra';
  const STATUS = { borrador: '', enviando: 'Enviando…', error: 'Rechazado por Alegra', revisar: 'Por revisar' };
  const $ = selector => document.querySelector(selector);
  const moneyFormat = new Intl.NumberFormat('es-CO', { style: 'currency', currency: 'COP', minimumFractionDigits: 0, maximumFractionDigits: 2 });
  const money = value => moneyFormat.format(Number(value || 0));
  const when = seconds => seconds ? new Date(seconds * 1000).toLocaleString('es-CO', { dateStyle: 'medium', timeStyle: 'short' }) : '—';
  const day = iso => iso ? new Date(iso + 'T12:00:00').toLocaleDateString('es-CO', { day: '2-digit', month: 'short', year: 'numeric' }) : '—';

  const state = { company: null, rows: [], catalogs: {}, canSend: false, configured: false, simulated: false, saving: false,
                  dirty: new Set(), localSeq: 0, polling: null, registeredPage: 1, medida: 'valor', report: null };

  async function request(path, options = {}) {
    const auth = window.siesaAuth;
    await auth.ready;
    const post = options.method === 'POST';
    const response = await fetch(path, { credentials: 'same-origin', cache: 'no-store', ...options,
      headers: { Accept: 'application/json', ...(post ? { 'Content-Type': 'application/json', 'X-CSRF-Token': auth.csrf } : {}) } });
    if (response.status === 401) { auth.redirect(); throw new Error('Debes iniciar sesión nuevamente.'); }
    let data;
    try { data = await response.json(); } catch { throw new Error(`El servidor no respondió correctamente (HTTP ${response.status}).`); }
    if (!response.ok || data.ok === false) throw Object.assign(new Error(data.error || `Error HTTP ${response.status}`), { status: response.status });
    return data;
  }
  const api = (company, action, options) => request(`/api/alegra/${company}/${action}`, options);
  const post = (company, action, body = {}) => api(company, action, { method: 'POST', body: JSON.stringify(body) });

  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [name, value] of Object.entries(attrs)) {
      if (value === undefined || value === null || value === false) continue;
      if (name === 'class') node.className = value;
      else if (name === 'text') node.textContent = value;
      else if (name === 'style') Object.assign(node.style, value); // CSSOM: la CSP no permite atributos style
      else if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
      else node.setAttribute(name, value === true ? '' : value);
    }
    node.append(...children.filter(child => child !== null && child !== undefined));
    return node;
  }

  function say(target, text, error = false) {
    target.textContent = text;
    target.classList.toggle('alegra-feedback--error', error);
    target.hidden = !text;
  }

  // ------------------------------------------------------------- catálogos
  async function loadCatalogs(company, force = false) {
    // Se vuelven a pedir cada 10 minutos: el servidor trae de Alegra las cuentas nuevas.
    const cached = state.catalogs[company];
    if (!force && cached && Date.now() - cached.loadedAt < 600000) return cached;
    const data = await api(company, 'catalogos');
    data.loadedAt = Date.now();
    return applyCatalogs(company, data);
  }
  function applyCatalogs(company, data) {
    state.catalogs[company] = data;
    const holder = $('#pagosDatalists');
    holder.querySelectorAll(`[data-company="${company}"]`).forEach(node => node.remove());
    const lists = { ...Object.fromEntries(Object.entries(data.catalogs).map(([kind, items]) => [kind, items.map(item => item.label)])),
                    ...Object.fromEntries(Object.entries(data.fixed).map(([kind, items]) => [`fijo_${kind}`, items.filter(Boolean)])) };
    for (const [kind, values] of Object.entries(lists)) {
      const list = el('datalist', { id: `dl-${company}-${kind}`, 'data-company': company });
      for (const value of values) list.append(el('option', { value }));
      holder.append(list);
    }
    return data;
  }
  const listId = (company, column) => column.list ? `dl-${company}-${column.list}` : column.fixed ? `dl-${company}-fijo_${column.fixed}` : null;

  // ------------------------------------------------------------- hoja «Subir pagos»
  // Funciona como Excel: celda activa, rango seleccionado, atajos de teclado y portapapeles.
  const MIN_ROWS = 50;
  const SAVE_BATCH = 400;
  const grid = { ar: 0, ac: 0, cr: 0, cc: 0, editing: null, original: '', dragging: false, fill: null, undo: [], redo: [] };
  const hasData = row => Boolean(row.id) || Object.values(row.data).some(value => String(value || '').trim());
  // Fila sin datos reales: vacía o solo con la cantidad 1 (el valor por defecto). No muestra alertas ni cuenta como pago.
  const blank = row => !Object.entries(row.data).some(([key, value]) => {
    const text = String(value || '').trim();
    return text && !(key === 'cantidad' && text === '1');
  });
  // Filtro por columna (como «Crear un filtro» de Sheets): { clave de columna: Set de valores visibles }.
  const filters = {};
  const cellValue = (row, key) => String(row.data[key] || '').trim();
  const hidden = row => Object.entries(filters).some(([key, allowed]) => !allowed.has(cellValue(row, key)));
  const locked = row => row.status === 'enviando' || row.status === 'revisar';
  const letter = index => { let text = ''; for (index += 1; index; index = Math.floor((index - 1) / 26)) text = String.fromCharCode(65 + (index - 1) % 26) + text; return text; };
  const widthStyle = column => ({ width: `${column.width}px`, minWidth: `${column.width}px`, maxWidth: `${column.width}px` });

  function renderHead() {
    const thead = $('#pagosHoja thead');
    const pagoCols = COLUMNS.filter(column => !column.nuevo).length;
    // Encabezado limpio: etiquetas de grupo y nombres de columna (el nombre selecciona la columna, como la letra en Excel).
    const groups = el('tr', { class: 'hoja__grupos' },
      el('th', { class: 'hoja__num hoja__esquina', rowspan: '2', title: 'Número de fila y estado', text: 'Estado' }),
      el('th', { class: 'hoja__grupo', colspan: String(pagoCols) }, el('span', { class: 'hoja__grupo-etiqueta', text: 'Pago' })),
      COLUMNS.length > pagoCols ? el('th', { class: 'hoja__grupo hoja__nuevo', colspan: String(COLUMNS.length - pagoCols) },
        el('span', { class: 'hoja__grupo-etiqueta hoja__grupo-etiqueta--nuevo', text: 'Contacto nuevo · solo si en «Cliente» escribes CREAR' })) : null,
      el('th', { class: 'hoja__acciones', rowspan: '2' }));
    const names = el('tr', { class: 'hoja__nombres' });
    COLUMNS.forEach((column, index) => names.append(el('th', { class: `hoja__letra${column.nuevo ? ' hoja__nuevo' : ''}`, 'data-col': String(index),
      style: widthStyle(column), title: `${letter(index)} · ${column.label}`, text: column.label })));
    thead.replaceChildren(groups, names);
    // Ancho fijo por columna (como Excel): lo que se escribe no agranda la celda.
    $('#pagosHoja').style.width = `${COLUMNS.reduce((total, column) => total + column.width, 0) + 78 + 48}px`;
  }

  // Estado de la fila: va en la columna del número (pegada a la izquierda), siempre visible.
  const STATE_ICON = {
    ok: '<path d="M20 6 9 17l-5-5"/>',
    aviso: '<path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/>',
    error: '<circle cx="12" cy="12" r="10"/><path d="m15 9-6 6M9 9l6 6"/>',
    revisar: '<circle cx="12" cy="12" r="10"/><path d="M12 8v4M12 16h.01"/>',
    espera: '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  };
  function rowState(row) {
    if (row.status === 'revisar') return { tone: 'revisar', label: 'Por revisar', detail: row.error || `Confirma en ${target()} si el pago quedó registrado.` };
    if (row.status === 'enviando') return { tone: 'espera', label: 'Enviando…', detail: '' };
    if (blank(row) && row.status !== 'enviando') return null;
    if (!row.id) return { tone: 'espera', label: 'Guardando…', detail: '' };
    if (row.status === 'error') return { tone: 'error', label: `Rechazado por ${target()}`, detail: [row.error, ...row.issues].filter(Boolean).join(' · ') };
    if (row.ready) return { tone: 'ok', label: 'Lista', detail: money(row.total) };
    return { tone: 'aviso', label: 'Con avisos', detail: row.issues.join(' · ') };
  }
  function numCell(row, index) {
    const info = rowState(row);
    const td = el('td', { class: `hoja__num${info ? ` hoja__num--${info.tone}` : ''}` }, el('span', { class: 'hoja__num-n', text: String(index + 1) }));
    if (info) {
      const icon = el('span', { class: `hoja__ico hoja__ico--${info.tone}`, role: 'img', 'aria-label': info.label });
      icon.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${STATE_ICON[info.tone]}</svg>`;
      td.append(icon);
      td.title = [info.label, info.detail].filter(Boolean).join(': ') + (row.contact_created && row.status !== 'revisar' ? ' · Contacto ya creado en Alegra' : '');
    }
    return td;
  }

  function rowClass(row) {
    return `hoja__fila hoja__fila--${row.id ? row.status : 'local'}${row.ready ? ' hoja__fila--lista' : ''}${hidden(row) ? ' hoja__fila--oculta' : ''}`;
  }

  function renderRow(row, index) {
    const tr = el('tr', { 'data-key': row.key, 'data-row': String(index), class: rowClass(row) });
    tr.append(numCell(row, index));
    const creating = (row.data.cliente || '').toUpperCase() === 'CREAR';
    COLUMNS.forEach((column, columnIndex) => {
      const input = el('input', { type: 'text', value: row.data[column.key] || '', list: listId(state.company, column),
        placeholder: column.placeholder || '', 'aria-label': `${column.label}, fila ${index + 1}`, autocomplete: 'off',
        spellcheck: 'false', 'data-col': String(columnIndex), inputmode: column.numeric ? 'decimal' : null, readonly: locked(row),
        class: column.numeric ? 'hoja__input hoja__input--num' : 'hoja__input' });
      tr.append(el('td', { 'data-col': String(columnIndex), style: widthStyle(column),
        class: column.nuevo ? `hoja__nuevo${creating ? '' : ' hoja__nuevo--apagado'}` : '' }, input));
    });
    const actions = el('td', { class: 'hoja__acciones' });
    if (hasData(row)) {
      const remove = el('button', { class: 'boton-icono hoja__borrar', type: 'button', title: 'Eliminar fila', 'aria-label': `Eliminar fila ${index + 1}`, disabled: locked(row), text: '×' });
      remove.addEventListener('click', () => confirmRemove(remove, row));
      actions.append(remove);
    }
    tr.append(actions);
    return tr;
  }

  // Al volver a dibujar se conserva la celda activa y lo que se estaba escribiendo.
  function activeCell() {
    const input = document.activeElement;
    if (!input || !input.classList || !input.classList.contains('hoja__input') || !$('#pagosHoja').contains(input)) return null;
    return { key: input.closest('tr').dataset.key, col: input.dataset.col, value: input.value, start: input.selectionStart, end: input.selectionEnd };
  }
  function restore(active) {
    if (!active) return;
    const input = $(`#pagosHoja tbody tr[data-key="${active.key}"] input[data-col="${active.col}"]`);
    if (!input) return;
    if (grid.editing && input.value !== active.value) input.value = active.value; // conserva lo que se está escribiendo
    input.focus({ preventScroll: true });
    try { input.setSelectionRange(active.start, active.end); } catch { /* sin selección */ }
  }

  function ensureRows() {
    let added = false;
    while (state.rows.length < MIN_ROWS) { state.rows.push(newRow()); added = true; }
    if (hasData(state.rows[state.rows.length - 1])) { state.rows.push(newRow()); added = true; }
    return added;
  }

  function renderRows() {
    ensureRows();
    const active = activeCell();
    $('#pagosHoja tbody').replaceChildren(...state.rows.map(renderRow));
    restore(active);
    paint();
    renderSummary();
  }

  // Actualiza una fila sin reconstruir la tabla (no cierra la lista de sugerencias ni mueve el cursor).
  function refreshRow(row) {
    const tr = $(`#pagosHoja tbody tr[data-key="${row.key}"]`);
    if (!tr) return false;
    const index = state.rows.indexOf(row);
    const fresh = renderRow(row, index);
    tr.className = fresh.className;
    tr.children[COLUMNS.length + 1].replaceWith(fresh.children[COLUMNS.length + 1]);
    const num = tr.firstElementChild, freshNum = fresh.firstElementChild, selected = num.classList.contains('hoja__num--sel');
    num.className = freshNum.className; num.classList.toggle('hoja__num--sel', selected);
    num.title = freshNum.title; num.replaceChildren(...freshNum.childNodes);
    COLUMNS.forEach((column, columnIndex) => {
      const cell = tr.children[columnIndex + 1], input = cell.firstElementChild, value = row.data[column.key] || '';
      cell.className = fresh.children[columnIndex + 1].className;
      input.readOnly = locked(row);
      if (!(grid.editing && input === document.activeElement) && input.value !== value) input.value = value;
    });
    paint();
    renderNotices();
    return true;
  }

  // Panel «Filas por corregir», debajo de la hoja: qué le falta a cada fila y un clic para ir a ella.
  // A qué columna lleva cada aviso (para ir directo a la celda que hay que corregir).
  const plain = text => String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  function issueColumn(issue) {
    const text = plain(issue);
    if (text.includes('ingreso') || text.includes('egreso') || text.includes('tipo de transaccion')) return COLUMNS.findIndex(c => c.key === 'tipo');
    if (text.includes('tercero')) return COLUMNS.findIndex(c => c.key === 'contacto');
    const byLength = COLUMNS.map((column, index) => ({ index, label: plain(column.label) })).sort((x, y) => y.label.length - x.label.length);
    const found = byLength.find(column => text.includes(column.label));
    if (found) return found.index;
    if (text.includes('metodo')) return COLUMNS.findIndex(c => c.key === 'metodo');
    return -1;
  }
  function rowIssues(row, info) {
    if (info.tone === 'aviso') return row.issues.length ? row.issues : ['Revisa los datos de la fila.'];
    if (info.tone === 'error') return [row.error, ...row.issues].filter(Boolean);
    return [info.detail];
  }

  // Panel «Filas por corregir»: cada fila con sus avisos como ítems; clic en un ítem lleva a esa celda.
  function renderNotices() {
    const panel = $('#pagosAvisos');
    if (!panel) return;
    const items = [];
    let total = 0;
    state.rows.forEach((row, index) => {
      const info = rowState(row);
      if (!info || !['aviso', 'error', 'revisar'].includes(info.tone) || hidden(row)) return;
      const issues = rowIssues(row, info);
      total += issues.length;
      const head = el('div', { class: 'pagos-avisos__cabeza-fila' },
        el('button', { class: `pagos-avisos__fila pagos-avisos__fila--${info.tone}`, type: 'button', title: 'Ir a la fila', text: `Fila ${index + 1}`, onclick: () => select(index, 0) }),
        el('span', { class: 'pagos-avisos__estado', text: info.label }),
        el('span', { class: 'pagos-avisos__cuenta', text: `${issues.length} ${issues.length === 1 ? 'aviso' : 'avisos'}` }));
      if (info.tone === 'revisar' && state.canSend) head.append(el('button', { class: 'boton boton--plano boton--sm', type: 'button', text: 'Revisar', onclick: () => openReview(row) }));
      const chips = el('div', { class: 'pagos-avisos__chips' });
      for (const issue of issues) {
        const column = issueColumn(issue);
        chips.append(el('button', { class: `pagos-aviso pagos-aviso--${info.tone}`, type: 'button',
          title: column >= 0 ? `Ir a «${COLUMNS[column].label}» de la fila ${index + 1}` : `Ir a la fila ${index + 1}`,
          onclick: () => select(index, Math.max(0, column)) }, el('span', { class: 'pagos-aviso__punto', 'aria-hidden': 'true' }), el('span', { text: issue })));
      }
      items.push(el('li', { 'data-key': row.key, class: grid.ar === index ? 'pagos-avisos__item pagos-avisos__item--activa' : 'pagos-avisos__item' }, head, chips));
    });
    panel.hidden = !items.length;
    $('#pagosAvisosTitulo').textContent = `${items.length} ${items.length === 1 ? 'fila por corregir' : 'filas por corregir'}`;
    $('#pagosAvisosConteo').textContent = `${total} ${total === 1 ? 'aviso' : 'avisos'}`;
    $('#pagosAvisosLista').replaceChildren(...items);
  }

  function renderSummary() {
    renderNotices();
    const ready = state.rows.filter(row => row.ready);
    const sum = kind => ready.filter(row => row.data.tipo === kind).reduce((total, row) => total + Number(row.total || 0), 0);
    $('#pagosFilas').textContent = String(state.rows.filter(row => !blank(row)).length);
    $('#pagosListas').textContent = String(ready.length);
    $('#pagosIngresos').textContent = money(sum('Ingreso'));
    $('#pagosEgresos').textContent = money(sum('Egreso'));
    $('#pagosConexionEtiqueta').textContent = `Conexión ${target()}`;
    const pill = $('#pagosConexion');
    pill.className = 'pildora ' + (state.simulated ? 'pildora--info' : state.configured ? 'pildora--ok' : 'pildora--pendiente');
    pill.textContent = state.simulated ? 'Simulada (no envía)' : state.configured ? 'Conectada' : 'Pendiente de credenciales';
    pill.title = state.reason || '';
    const reason = $('#pagosConexionMotivo');
    reason.textContent = state.configured ? '' : state.reason;
    reason.hidden = state.configured || !state.reason;
    document.querySelectorAll('#alegra-pagos [data-send-only]').forEach(button => {
      button.hidden = !state.canSend || (button.hasAttribute('data-real-only') && (!state.configured || state.simulated));
    });
    // Con conexión real, Alegra es la fuente oficial; la hoja queda solo mientras no haya credenciales.
    $('#pagosImportarBoton').hidden = !state.canSend || (state.configured && !state.simulated);
    // En Siesa los catálogos salen de Alegra Alianza: no se agregan ni se actualizan desde aquí.
    if (state.company === 'siesa') ['#pagosCuentaBoton', '#pagosAlegraBoton', '#pagosImportarBoton'].forEach(id => { $(id).hidden = true; });
    const send = $('#pagosEnviarBoton');
    const running = Boolean(state.job && state.job.running);
    send.disabled = !state.configured || !ready.length || running || state.saving || state.dirty.size > 0;
    $('#pagosEnviarTexto').textContent = running ? 'Enviando…' : !state.configured ? `Conexión con ${target()} pendiente` : ready.length ? `Enviar ${ready.length} ${ready.length === 1 ? 'pago' : 'pagos'} a ${target()}` : `Enviar a ${target()}`;
    // Barra de envío (abajo de la hoja): qué se va a enviar y por qué el botón está apagado.
    const pending = state.rows.filter(row => !blank(row) && !row.ready && row.status !== 'revisar').length;
    $('#pagosEnvioTitulo').textContent = running ? `Enviando pagos a ${target()}…`
      : ready.length ? `${ready.length} ${ready.length === 1 ? 'pago listo' : 'pagos listos'} para enviar` : 'Ningún pago listo para enviar';
    $('#pagosEnvioDetalle').textContent = !state.configured ? (state.reason || `Falta configurar la conexión con ${target()} de esta empresa.`)
      : state.saving || state.dirty.size ? 'Guardando cambios… el botón se activa cuando termine.'
      : ready.length ? `Ingresos ${money(sum('Ingreso'))} · Egresos ${money(sum('Egreso'))}${pending ? ` · ${pending} ${pending === 1 ? 'fila con avisos no se envía' : 'filas con avisos no se envían'}` : ''}`
      : pending ? `${pending} ${pending === 1 ? 'fila tiene' : 'filas tienen'} avisos: mira «Filas por corregir», aquí arriba.` : 'Llena la hoja: cuando una fila diga «Lista», se puede enviar.';
    $('#pagosEnvioBarra').classList.toggle('pagos-envio--lista', Boolean(ready.length) && !send.disabled);
  }

  function adopt(view, key) {
    return { key: key || view.id, ...view, data: { ...view.data } };
  }

  // Copia de la última tabla por pestaña (sessionStorage: se borra al cerrarla) para mostrarla al instante.
  const snapshotKey = company => `pagosHoja:${company}`;
  function readSnapshot(company) {
    try { return JSON.parse(sessionStorage.getItem(snapshotKey(company)) || 'null'); } catch { return null; }
  }
  function writeSnapshot(company, catalogs, data) {
    try { sessionStorage.setItem(snapshotKey(company), JSON.stringify({ catalogs, data })); } catch { /* sin espacio: se carga normal */ }
  }

  async function loadRows() {
    const company = state.company;
    const snapshot = !state.rows.some(row => row.id) && readSnapshot(company);
    if (snapshot) {
      if (!state.catalogs[company]) applyCatalogs(company, { ...snapshot.catalogs, loadedAt: 0 });
      showRows(company, state.catalogs[company], snapshot.data, true);
    }
    const [catalogs, data] = await Promise.all([loadCatalogs(company), api(company, 'filas')]);
    if (company !== state.company) return;
    writeSnapshot(company, catalogs, data);
    showRows(company, catalogs, data, false);
  }

  function showRows(company, catalogs, data, cached) {
    state.canSend = data.can_send;
    state.configured = data.configured;
    state.simulated = data.simulated;
    state.reason = data.reason || '';
    state.job = data.job;
    // Lo que la persona alcanzó a escribir mientras llegaban los datos no se pierde.
    const local = state.rows.filter(row => !row.id && hasData(row));
    const edited = new Map(state.rows.filter(row => row.id && state.dirty.has(row.key)).map(row => [row.id, row]));
    state.rows = [...data.rows.map(view => edited.get(view.id) || adopt(view)), ...local];
    renderHead();
    renderRows();
    const empty = !catalogs.catalogs.concepto.length && state.company !== 'siesa';
    const message = empty
      ? (state.canSend ? 'Aún no hay catálogos para esta empresa: oprime «Actualizar catálogos desde la hoja» para traer cuentas, conceptos y contactos.' : 'Aún no hay catálogos para esta empresa. Pide a contabilidad que los actualice.')
      : !state.configured ? `Puedes digitar los pagos. El envío a ${target()} se habilita cuando se configure en el servidor${state.reason ? `: ${state.reason}` : '.'}`
      : state.simulated ? `Vista local: el envío es simulado y no registra nada en ${target()}.` : '';
    say($('#pagosMensaje'), message, false);
    if (cached) return;
    if (data.job && data.job.running) watchJob();
    // Si los contactos de esta empresa se están cargando (por ejemplo, tras recargar), muestra el avance.
    showCatalogJob();
    if (state.canSend && state.configured && !state.simulated && !(catalogJobs[company] && catalogJobs[company].polling)) {
      api(company, 'catalogos/estado').then(({ job }) => { if (job.running && company === state.company) watchCatalog(company); }).catch(() => {});
    }
  }

  function markDirty(row) {
    state.dirty.add(row.key);
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(flush, 350);
    renderSummary();
  }

  async function flush() {
    if (state.saving || !state.dirty.size) return;
    const company = state.company;
    const keys = [...state.dirty].slice(0, SAVE_BATCH);
    keys.forEach(key => state.dirty.delete(key));
    const rows = keys.map(key => state.rows.find(row => row.key === key)).filter(Boolean);
    // Una fila guardada que quedó vacía (Supr) se elimina; una fila nueva vacía no se guarda.
    const emptied = rows.filter(row => row.id && !Object.values(row.data).some(value => String(value || '').trim()));
    const toSave = rows.filter(row => !emptied.includes(row) && hasData(row));
    if (!toSave.length && !emptied.length) { renderSummary(); return; }
    state.saving = true;
    renderSummary();
    try {
      for (const row of emptied) {
        await post(company, 'filas/eliminar', { id: row.id }).catch(error => { if (error.status !== 404) throw error; });
        Object.assign(row, { id: null, status: 'borrador', issues: [], ready: false, error: '', total: '' });
        refreshRow(row);
      }
      if (!toSave.length) return;
      const data = await post(company, 'filas', { rows: toSave.map(row => ({ id: row.id || null, data: row.data })) });
      if (toSave.some(row => !row.id)) state.orderDirty = true; // las filas nuevas llegan al final: se guarda el orden de la hoja
      if (company !== state.company) return;
      if (data.blocked) {
        say($('#pagosMensaje'), 'Algunas filas no se guardaron porque se están enviando o esperan revisión. Se recargó la hoja.', true);
        state.rows = [];
        await loadRows();
        return;
      }
      data.rows.forEach((view, index) => {
        const row = toSave[index];
        const position = state.rows.indexOf(row);
        if (position < 0) return;
        const fresh = adopt(view, row.key);
        if (state.dirty.has(row.key)) fresh.data = row.data; // se volvió a editar mientras se guardaba
        Object.keys(row).forEach(name => delete row[name]);
        Object.assign(row, fresh);
        refreshRow(row);
      });
      const notice = $('#pagosMensaje');
      if (/Guardando…$/.test(notice.textContent)) say(notice, notice.textContent.replace('Guardando…', 'Quedaron guardadas.'));
    } catch (error) {
      keys.forEach(key => state.dirty.add(key));
      say($('#pagosMensaje'), `No se pudo guardar: ${error.message}`, true);
    } finally {
      state.saving = false;
      renderSummary();
      if (state.dirty.size) setTimeout(flush, 800);
      else if (state.orderDirty) saveOrder();
    }
  }

  async function saveOrder() {
    if (state.saving || state.dirty.size || !state.orderDirty) return;
    const company = state.company;
    state.orderDirty = false;
    try { await post(company, 'filas/orden', { ids: state.rows.filter(row => row.id).map(row => row.id) }); }
    catch (error) { state.orderDirty = true; say($('#pagosMensaje'), `No se pudo guardar el orden de las filas: ${error.message}`, true); }
  }

  function newRow() {
    state.localSeq += 1;
    return { key: `local-${state.localSeq}`, id: null, data: {}, status: 'borrador', issues: [], ready: false };
  }

  function addRow() {
    state.rows.push(newRow());
    renderRows();
    select(state.rows.length - 1, 0);
  }

  // ---- selección
  const bounds = () => grid.range ? { ...grid.range } : ({ r1: Math.min(grid.ar, grid.cr), r2: Math.max(grid.ar, grid.cr), c1: Math.min(grid.ac, grid.cc), c2: Math.max(grid.ac, grid.cc) });
  const inputAt = (r, c) => { const tr = $('#pagosHoja tbody').children[r]; return tr ? tr.children[c + 1].firstElementChild : null; };
  const positionOf = input => ({ r: Number(input.closest('tr').dataset.row), c: Number(input.dataset.col) });

  function paint() {
    const body = $('#pagosHoja tbody');
    if (!body) return;
    const activeKey = (state.rows[grid.ar] || {}).key;
    document.querySelectorAll('#pagosAvisosLista li').forEach(li => li.classList.toggle('pagos-avisos__item--activa', li.dataset.key === activeKey));
    const { r1, r2, c1, c2 } = bounds();
    body.querySelectorAll('.hoja__sel, .hoja__activa').forEach(node => node.classList.remove('hoja__sel', 'hoja__activa'));
    body.querySelectorAll('.hoja__num--sel').forEach(node => node.classList.remove('hoja__num--sel'));
    for (let r = r1; r <= r2; r += 1) {
      const tr = body.children[r];
      if (!tr) continue;
      tr.firstElementChild.classList.add('hoja__num--sel');
      for (let c = c1; c <= c2; c += 1) if (tr.children[c + 1]) tr.children[c + 1].classList.add('hoja__sel');
    }
    const active = body.children[grid.ar] && body.children[grid.ar].children[grid.ac + 1];
    if (active) active.classList.add('hoja__activa');
    // Controlador de relleno (el cuadrito de la esquina) y la vista previa al arrastrarlo.
    body.querySelectorAll('.hoja__relleno').forEach(node => node.remove());
    body.querySelectorAll('.hoja__previa').forEach(node => node.classList.remove('hoja__previa'));
    const corner = !grid.editing && body.children[r2] && body.children[r2].children[c2 + 1];
    if (corner) corner.append(el('span', { class: 'hoja__relleno', title: 'Arrastra para rellenar (doble clic: hasta el final)' }));
    const extra = fillTarget();
    if (extra) for (let r = extra.r1; r <= extra.r2; r += 1) for (let c = extra.c1; c <= extra.c2; c += 1) {
      const td = body.children[r] && body.children[r].children[c + 1];
      if (td) td.classList.add('hoja__previa');
    }
    document.querySelectorAll('#pagosHoja thead .hoja__letra').forEach(th => {
      const c = Number(th.dataset.col);
      th.classList.toggle('hoja__letra--sel', th.dataset.col !== undefined && c >= c1 && c <= c2);
    });
    $('#pagosHoja').classList.toggle('hoja--editando', Boolean(grid.editing));
  }

  // Selecciona un rango sin mover el scroll (filas o columnas completas, todo).
  function selectRange(ar, ac, cr, cc) {
    grid.ar = ar; grid.ac = ac; grid.cr = cr; grid.cc = cc; grid.editing = null; grid.range = null;
    const input = inputAt(ar, ac);
    if (input && document.activeElement !== input) input.focus({ preventScroll: true });
    paint();
  }
  const lastRow = () => state.rows.length - 1;
  const lastCol = () => COLUMNS.length - 1;

  // ---- controlador de relleno (como arrastrar el cuadrito de Excel)
  function fillTarget() {
    if (!grid.fill || !grid.fill.to) return null;
    const { r1, r2, c1, c2 } = grid.fill.from, { r, c } = grid.fill.to;
    if (r > r2) return { r1: r2 + 1, r2: r, c1, c2, down: true };
    if (c > c2) return { r1, r2, c1: c2 + 1, c2: c, down: false };
    return null;
  }

  const pad = (number, size) => String(number).padStart(size, '0');
  function shiftDate(value, days) {
    let match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
    if (match) {
      const d = new Date(Date.UTC(+match[1], +match[2] - 1, +match[3] + days));
      return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1, 2)}-${pad(d.getUTCDate(), 2)}`;
    }
    match = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(value);
    const d = new Date(Date.UTC(+match[3], +match[2] - 1, +match[1] + days));
    return `${pad(d.getUTCDate(), 2)}/${pad(d.getUTCMonth() + 1, 2)}/${d.getUTCFullYear()}`;
  }
  const dayNumber = value => {
    let m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
    if (m) return Date.UTC(+m[1], +m[2] - 1, +m[3]) / 864e5;
    m = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(value);
    return m ? Date.UTC(+m[3], +m[2] - 1, +m[1]) / 864e5 : NaN;
  };

  // Siguientes `count` valores como Excel: fechas avanzan un día, números con 2+ celdas siguen la serie,
  // un texto que termina en número aumenta («Pago 1» → «Pago 2»); lo demás se repite. Con Ctrl, solo copia.
  function series(values, count, copy) {
    const repeat = () => Array.from({ length: count }, (_, k) => values[k % values.length]);
    if (copy || !values.length || values.some(value => !value)) return repeat();
    const n = values.length;
    if (values.every(value => /^-?\d+(\.\d+)?$/.test(value))) {
      if (n === 1) return repeat();
      const nums = values.map(Number), step = (nums[n - 1] - nums[0]) / (n - 1);
      const decimals = Math.max(...values.map(value => (value.split('.')[1] || '').length));
      return Array.from({ length: count }, (_, k) => (nums[n - 1] + step * (k + 1)).toFixed(decimals));
    }
    const days = values.map(dayNumber);
    if (days.every(value => !Number.isNaN(value))) {
      const step = n === 1 ? 1 : Math.round((days[n - 1] - days[0]) / (n - 1));
      return Array.from({ length: count }, (_, k) => shiftDate(values[n - 1], step * (k + 1)));
    }
    const parts = values.map(value => /^(.*?)(\d+)$/.exec(value));
    if (parts.every(Boolean) && parts.every(part => part[1] === parts[0][1])) {
      const nums = parts.map(part => Number(part[2])), step = n === 1 ? 1 : Math.round((nums[n - 1] - nums[0]) / (n - 1));
      const width = parts[n - 1][2].length;
      return Array.from({ length: count }, (_, k) => parts[0][1] + pad(Math.max(0, nums[n - 1] + step * (k + 1)), width));
    }
    return repeat();
  }

  function applyFill(target, copy) {
    const { r1, r2, c1, c2 } = grid.fill.from;
    const changes = [];
    if (target.down) {
      for (let c = c1; c <= c2; c += 1) {
        const values = [];
        for (let r = r1; r <= r2; r += 1) values.push(state.rows[r].data[COLUMNS[c].key] || '');
        series(values, target.r2 - r2, copy).forEach((value, k) => changes.push({ row: state.rows[r2 + 1 + k], key: COLUMNS[c].key, value }));
      }
    } else {
      for (let r = r1; r <= r2; r += 1) {
        const values = [];
        for (let c = c1; c <= c2; c += 1) values.push(state.rows[r].data[COLUMNS[c].key] || '');
        series(values, target.c2 - c2, copy).forEach((value, k) => changes.push({ row: state.rows[r], key: COLUMNS[c2 + 1 + k].key, value }));
      }
    }
    grid.fill = null;
    setCells(changes);
    selectRange(r1, c1, Math.min(target.r2, lastRow()), Math.min(target.c2, lastCol()));
  }

  // Doble clic en el cuadrito: rellena hacia abajo hasta donde haya datos en la columna vecina.
  function fillToEnd() {
    const from = bounds();
    const filled = (r, c) => c >= 0 && c < COLUMNS.length && Boolean(String(state.rows[r]?.data[COLUMNS[c].key] || '').trim());
    const side = filled(from.r2 + 1, from.c1 - 1) ? from.c1 - 1 : filled(from.r2 + 1, from.c2 + 1) ? from.c2 + 1 : null;
    if (side === null) return;
    let end = from.r2;
    while (end + 1 < state.rows.length && filled(end + 1, side)) end += 1;
    grid.fill = { from };
    applyFill({ r1: from.r2 + 1, r2: end, c1: from.c1, c2: from.c2, down: true }, false);
  }

  const today = () => { const d = new Date(); return `${d.getFullYear()}-${pad(d.getMonth() + 1, 2)}-${pad(d.getDate(), 2)}`; };

  function select(r, c, extend = false) {
    r = Math.max(0, Math.min(r, state.rows.length - 1));
    c = Math.max(0, Math.min(c, COLUMNS.length - 1));
    grid.range = null;
    grid.cr = r; grid.cc = c;
    if (!extend) { grid.ar = r; grid.ac = c; }
    grid.editing = null;
    const input = inputAt(grid.ar, grid.ac);
    if (input && document.activeElement !== input) input.focus({ preventScroll: true });
    const target = inputAt(r, c);
    if (target) target.closest('td').scrollIntoView({ block: 'nearest', inline: 'nearest' });
    if (input) { const end = input.value.length; try { input.setSelectionRange(end, end); } catch { /* */ } }
    paint();
  }

  function startEdit(input, mode) {
    grid.editing = mode;
    grid.original = input.value;
    paint();
  }

  function commit(input) {
    const { r, c } = positionOf(input);
    const row = state.rows[r];
    const value = input.value.trim();
    if (row && !locked(row) && (row.data[COLUMNS[c].key] || '') !== value) setCells([{ row, key: COLUMNS[c].key, value }]);
    grid.editing = null;
  }

  // ---- cambios con deshacer
  function setCells(changes, record = true) {
    const batch = [];
    const touched = new Set();
    for (const { row, key, value } of changes) {
      if (!row || locked(row)) continue;
      const before = row.data[key] || '';
      const after = String(value ?? '').trim();
      if (before === after) continue;
      row.data[key] = after;
      batch.push({ key: row.key, col: key, before, after });
      touched.add(row);
    }
    if (!batch.length) return 0;
    if (record) { grid.undo.push(batch); if (grid.undo.length > 100) grid.undo.shift(); grid.redo = []; }
    const grew = ensureRows();
    touched.forEach(row => { state.dirty.add(row.key); if (!grew) refreshRow(row); });
    if (grew) renderRows();
    clearTimeout(state.saveTimer);
    state.saveTimer = setTimeout(flush, 350);
    renderSummary();
    return batch.length;
  }

  function undo(redo = false) {
    const batch = (redo ? grid.redo : grid.undo).pop();
    if (!batch) return;
    const changes = batch.map(item => ({ row: state.rows.find(row => row.key === item.key), key: item.col, value: redo ? item.after : item.before }));
    setCells(changes, false);
    (redo ? grid.undo : grid.redo).push(batch);
  }

  function rangeCells({ r1, r2, c1, c2 }) {
    const cells = [];
    for (let r = r1; r <= r2; r += 1) {
      if (hidden(state.rows[r])) continue;
      for (let c = c1; c <= c2; c += 1) cells.push({ row: state.rows[r], key: COLUMNS[c].key });
    }
    return cells;
  }
  const clearRange = () => setCells(rangeCells(bounds()).map(cell => ({ ...cell, value: '' })));

  function rangeText() {
    const { r1, r2, c1, c2 } = bounds();
    const lines = [];
    for (let r = r1; r <= r2; r += 1) {
      if (hidden(state.rows[r])) continue;
      const cells = [];
      for (let c = c1; c <= c2; c += 1) cells.push(String((state.rows[r].data[COLUMNS[c].key]) || '').replace(/[\t\r\n]+/g, ' '));
      lines.push(cells.join('\t'));
    }
    return lines.join('\r\n');
  }

  function parseClipboard(text) {
    return text.replace(/\r\n?/g, '\n').replace(/\n$/, '').split('\n').slice(0, 500)
      .map(line => line.split('\t').map(value => value.replace(/^"(.*)"$/s, '$1').replace(/""/g, '"')));
  }

  // Escribe una matriz desde la celda (r, c); crea filas si hace falta y salta las bloqueadas.
  function writeMatrix(matrix, r, c) {
    const changes = [];
    let position = r;
    for (const values of matrix) {
      while (state.rows[position] && locked(state.rows[position])) position += 1;
      if (!state.rows[position]) state.rows.push(newRow());
      values.forEach((value, offset) => { const column = COLUMNS[c + offset]; if (column) changes.push({ row: state.rows[position], key: column.key, value }); });
      position += 1;
    }
    renderRows();
    const count = setCells(changes);
    select(r, c);
    grid.cr = Math.min(state.rows.length - 1, position - 1);
    grid.cc = Math.min(COLUMNS.length - 1, c + Math.max(...matrix.map(values => values.length)) - 1);
    paint();
    return count;
  }

  function onPaste(event) {
    const input = event.target;
    if (!input.classList || !input.classList.contains('hoja__input')) return;
    const text = (event.clipboardData || window.clipboardData).getData('text/plain');
    const matrix = parseClipboard(text);
    const single = matrix.length === 1 && matrix[0].length === 1;
    if (grid.editing && single) return; // dentro de una celda en edición se pega como texto
    event.preventDefault();
    pasteText(text);
  }

  function pasteText(text) {
    const matrix = parseClipboard(text);
    const single = matrix.length === 1 && matrix[0].length === 1;
    const { r1, r2, c1, c2 } = bounds();
    if (single && (r2 > r1 || c2 > c1)) {
      setCells(rangeCells({ r1, r2, c1, c2 }).map(cell => ({ ...cell, value: matrix[0][0] })));
      return;
    }
    writeMatrix(matrix, r1, c1);
    if (matrix.length > 1) say($('#pagosMensaje'), `Se pegaron ${matrix.length} filas. Guardando…`);
  }

  function onCopy(event, cut) {
    const input = event.target;
    if (!input.classList || !input.classList.contains('hoja__input')) return;
    if (grid.editing && input.selectionStart !== input.selectionEnd) return; // copia el texto marcado dentro de la celda
    event.preventDefault();
    event.clipboardData.setData('text/plain', rangeText());
    if (cut) clearRange();
  }

  function lastInDirection(r, c, dr, dc) {
    const filled = (rr, cc) => Boolean(String(state.rows[rr]?.data[COLUMNS[cc]?.key] || '').trim());
    if (dr) { let target = dr > 0 ? state.rows.length - 1 : 0; for (let rr = r + dr; rr >= 0 && rr < state.rows.length; rr += dr) { if (!filled(rr, c)) { target = filled(r + dr, c) ? rr - dr : rr; break; } } return [target, c]; }
    let target = dc > 0 ? COLUMNS.length - 1 : 0; for (let cc = c + dc; cc >= 0 && cc < COLUMNS.length; cc += dc) { if (!filled(r, cc)) { target = filled(r, c + dc) ? cc - dc : cc; break; } } return [r, target];
  }

  function onKey(event) {
    const input = event.target;
    if (!input.classList || !input.classList.contains('hoja__input')) return;
    const { r, c } = positionOf(input);
    const ctrl = event.ctrlKey || event.metaKey;
    const key = event.key;
    const row = state.rows[r];
    const move = (dr, dc, extend = false) => {
      let nr = (extend ? grid.cr : grid.ar) + dr;
      while (dr && state.rows[nr] && hidden(state.rows[nr])) nr += dr;
      if (nr >= state.rows.length && !extend) { state.rows.push(newRow()); renderRows(); }
      select(nr, (extend ? grid.cc : grid.ac) + dc, extend);
    };
    // Enter / Tab dentro de un rango seleccionado recorren solo ese rango (como Excel).
    const step = (dr, dc) => {
      const { r1, r2, c1, c2 } = bounds();
      if (r1 === r2 && c1 === c2) { move(dr, dc); return; }
      let nr = grid.ar, nc = grid.ac;
      if (dc) { nc += dc; if (nc > c2) { nc = c1; nr += 1; } if (nc < c1) { nc = c2; nr -= 1; } if (nr > r2) nr = r1; if (nr < r1) nr = r2; }
      else { nr += dr; if (nr > r2) { nr = r1; nc += 1; } if (nr < r1) { nr = r2; nc -= 1; } if (nc > c2) nc = c1; if (nc < c1) nc = c2; }
      // El rango se conserva mientras la celda activa lo recorre.
      selectRange(nr, nc, nr, nc);
      grid.range = { r1, r2, c1, c2 };
      paint();
    };
    if (event.isComposing) return;
    if (grid.editing) {
      const suggestions = input.list && input.value && (key === 'ArrowDown' || key === 'ArrowUp');
      if (key === 'Escape') { event.preventDefault(); input.value = grid.original; grid.editing = null; paint(); return; }
      if (key === 'Enter' && ctrl) {
        // Ctrl+Enter: escribe el mismo valor en todas las celdas seleccionadas.
        event.preventDefault();
        const value = input.value.trim();
        grid.editing = null;
        setCells(rangeCells(bounds()).map(cell => ({ ...cell, value })));
        paint();
        return;
      }
      if (ctrl && key === ';') { event.preventDefault(); input.setRangeText(today(), input.selectionStart, input.selectionEnd, 'end'); return; }
      if (key === 'Enter' || key === 'Tab') {
        event.preventDefault(); commit(input);
        if (key === 'Tab') step(0, event.shiftKey ? -1 : 1); else step(event.shiftKey ? -1 : 1, 0);
        return;
      }
      if (suggestions) return; // deja abrir la lista de sugerencias
      if (grid.editing === 'enter' && key.startsWith('Arrow')) {
        event.preventDefault(); commit(input);
        move(key === 'ArrowDown' ? 1 : key === 'ArrowUp' ? -1 : 0, key === 'ArrowRight' ? 1 : key === 'ArrowLeft' ? -1 : 0);
        return;
      }
      if (grid.editing === 'edit' && (key === 'ArrowDown' || key === 'ArrowUp')) {
        event.preventDefault(); commit(input); move(key === 'ArrowDown' ? 1 : -1, 0);
      }
      return;
    }
    // Modo de navegación (como Excel antes de escribir).
    if (ctrl && !event.altKey) {
      const lower = key.toLowerCase();
      if (lower === 'z') { event.preventDefault(); undo(event.shiftKey); }
      else if (lower === 'y') { event.preventDefault(); undo(true); }
      else if (lower === 'a') { event.preventDefault(); grid.ar = 0; grid.ac = 0; select(0, 0); grid.cr = state.rows.length - 1; grid.cc = COLUMNS.length - 1; paint(); }
      else if (lower === 'd') {
        // Ctrl+D: rellena hacia abajo con la primera fila del rango (con una sola fila, copia la de arriba).
        event.preventDefault();
        const { r1, r2, c1, c2 } = bounds();
        const source = r2 > r1 ? r1 : r1 - 1;
        if (source >= 0) setCells(rangeCells({ r1: source + 1, r2, c1, c2 }).map(cell => ({ ...cell, value: state.rows[source].data[cell.key] || '' })));
      }
      else if (lower === 'r') {
        // Ctrl+R: rellena hacia la derecha con la primera columna del rango (con una sola columna, copia la de la izquierda).
        event.preventDefault();
        const { r1, r2, c1, c2 } = bounds();
        const source = c2 > c1 ? c1 : c1 - 1;
        if (source >= 0) {
          const changes = [];
          for (let rr = r1; rr <= r2; rr += 1) for (let cc = source + 1; cc <= c2; cc += 1) changes.push({ row: state.rows[rr], key: COLUMNS[cc].key, value: state.rows[rr].data[COLUMNS[source].key] || '' });
          setCells(changes);
        }
      }
      else if (key === ';') {
        // Ctrl+; : fecha de hoy en las celdas seleccionadas.
        event.preventDefault();
        setCells(rangeCells(bounds()).map(cell => ({ ...cell, value: today() })));
      }
      else if (key === "'" || key === '"') {
        // Ctrl+' : copia el valor de la celda de arriba.
        event.preventDefault();
        if (r > 0) setCells([{ row, key: COLUMNS[c].key, value: state.rows[r - 1].data[COLUMNS[c].key] || '' }]);
      }
      else if (key === ' ') {
        // Ctrl+Espacio: selecciona las columnas completas.
        event.preventDefault();
        const { c1, c2 } = bounds();
        selectRange(grid.ar, grid.ac, grid.ar, grid.ac);
        grid.range = { r1: 0, r2: lastRow(), c1, c2 };
        paint();
      }
      else if (key.startsWith('Arrow')) {
        event.preventDefault();
        const [nr, nc] = lastInDirection(event.shiftKey ? grid.cr : grid.ar, event.shiftKey ? grid.cc : grid.ac,
          key === 'ArrowDown' ? 1 : key === 'ArrowUp' ? -1 : 0, key === 'ArrowRight' ? 1 : key === 'ArrowLeft' ? -1 : 0);
        select(nr, nc, event.shiftKey);
      }
      else if (key === 'Home') { event.preventDefault(); select(0, 0, event.shiftKey); }
      else if (key === 'End') { event.preventDefault(); select(Math.max(0, state.rows.filter(hasData).length - 1), COLUMNS.length - 1, event.shiftKey); }
      return; // Ctrl+C, Ctrl+X y Ctrl+V llegan como eventos copy, cut y paste
    }
    const arrows = { ArrowDown: [1, 0], ArrowUp: [-1, 0], ArrowRight: [0, 1], ArrowLeft: [0, -1] };
    if (arrows[key]) { event.preventDefault(); move(...arrows[key], event.shiftKey); return; }
    if (key === 'Enter') { event.preventDefault(); step(event.shiftKey ? -1 : 1, 0); return; }
    if (key === 'Tab') { event.preventDefault(); step(0, event.shiftKey ? -1 : 1); return; }
    if (key === ' ' && event.shiftKey) {
      // Shift+Espacio: selecciona las filas completas.
      event.preventDefault();
      const { r1, r2 } = bounds();
      selectRange(grid.ar, grid.ac, grid.ar, grid.ac);
      grid.range = { r1, r2, c1: 0, c2: lastCol() };
      paint();
      return;
    }
    if (key === 'PageDown' || key === 'PageUp') {
      event.preventDefault();
      const page = Math.max(1, Math.floor(($('#pagosHojaWrap').clientHeight || 600) / 31) - 4);
      const from = event.shiftKey ? grid.cr : grid.ar;
      select(from + (key === 'PageDown' ? page : -page), event.shiftKey ? grid.cc : grid.ac, event.shiftKey);
      return;
    }
    if (key === 'Home') { event.preventDefault(); select(grid.ar, 0, event.shiftKey); return; }
    if (key === 'End') { event.preventDefault(); select(grid.ar, COLUMNS.length - 1, event.shiftKey); return; }
    if (key === 'Delete') { event.preventDefault(); clearRange(); return; }
    if (locked(row)) { if (key.length === 1 || key === 'Backspace' || key === 'F2') event.preventDefault(); return; }
    if (key === 'F2') { event.preventDefault(); startEdit(input, 'edit'); const end = input.value.length; input.setSelectionRange(end, end); return; }
    if (key === 'Backspace') { event.preventDefault(); input.value = ''; startEdit(input, 'enter'); grid.original = row.data[COLUMNS[c].key] || ''; return; }
    if (key.length === 1 && !event.altKey) { input.value = ''; startEdit(input, 'enter'); grid.original = row.data[COLUMNS[c].key] || ''; }
  }


  // ---- menú de clic derecho (como Google Sheets)
  const ICON = {
    cortar: '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M20 4 8.12 15.88M14.47 14.48 20 20M8.12 8.12 12 12"/>',
    copiar: '<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M4 16V5a2 2 0 0 1 2-2h11"/>',
    pegar: '<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>',
    insertar: '<path d="M12 5v14M5 12h14"/>',
    eliminar: '<path d="M3 6h18M8 6V4h8v2M19 6l-1 14H6L5 6M10 11v6M14 11v6"/>',
    borrar: '<path d="M18 6 6 18M6 6l12 12"/>',
    filtro: '<path d="M22 3H2l8 9.46V19l4 2v-8.54z"/>',
    quitar: '<path d="M22 3H2l8 9.46V19l4 2v-8.54zM16 16l5 5M21 16l-5 5"/>',
  };
  const svg = name => `<svg class="icono" viewBox="0 0 24 24" aria-hidden="true">${ICON[name]}</svg>`;
  let menu = null;

  function closeMenu() {
    if (menu) { menu.remove(); menu = null; }
  }

  function openMenu(x, y, column) {
    closeMenu();
    const { r1, r2 } = bounds();
    const n = r2 - r1 + 1, filas = n === 1 ? '1 fila' : `${n} filas`;
    const label = COLUMNS[column] ? COLUMNS[column].label : '';
    const anyFilter = Object.keys(filters).length > 0;
    const items = [
      ['cortar', 'Cortar', 'Ctrl+X', () => copyRange(true)],
      ['copiar', 'Copiar', 'Ctrl+C', () => copyRange(false)],
      ['pegar', 'Pegar', 'Ctrl+V', pasteFromClipboard],
      null,
      ['insertar', `Insertar ${filas} encima`, '', () => insertRows(r1, n)],
      ['insertar', `Insertar ${filas} debajo`, '', () => insertRows(r2 + 1, n)],
      ['eliminar', `Eliminar ${filas}`, '', null, 'confirmar'],
      ['borrar', `Borrar datos de ${n === 1 ? 'la fila' : `las ${n} filas`}`, '', () => clearRows(r1, r2)],
      null,
      ['filtro', `Filtrar por «${label}»`, '', () => openFilter(column)],
      anyFilter ? ['quitar', 'Quitar todos los filtros', '', clearFilters] : undefined,
    ].filter(item => item !== undefined);
    menu = el('div', { class: 'hoja-menu', role: 'menu' });
    for (const item of items) {
      if (!item) { menu.append(el('div', { class: 'hoja-menu__sep', role: 'separator' })); continue; }
      const [icon, text, keys, action, confirm] = item;
      const button = el('button', { class: 'hoja-menu__item', type: 'button', role: 'menuitem' });
      button.innerHTML = svg(icon);
      const name = el('span', { class: 'hoja-menu__txt', text });
      button.append(name, el('kbd', { class: 'hoja-menu__atajo', text: keys }));
      if (confirm) {
        button.classList.add('hoja-menu__item--peligro');
        button.addEventListener('click', () => {
          if (button.dataset.confirm !== '1') { button.dataset.confirm = '1'; name.textContent = `Confirmar: eliminar ${filas}`; return; }
          closeMenu(); deleteRows(r1, r2);
        });
      } else button.addEventListener('click', () => { closeMenu(); action(); });
      menu.append(button);
    }
    menu.opened = Date.now();
    document.body.append(menu);
    const box = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(8, Math.min(x, innerWidth - box.width - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(y, innerHeight - box.height - 8))}px`;
    menu.querySelector('button').focus({ preventScroll: true });
  }

  async function copyRange(cut) {
    try { await navigator.clipboard.writeText(rangeText()); }
    catch { say($('#pagosMensaje'), 'El navegador no dejó copiar desde el menú: usa Ctrl+C.', true); return; }
    if (cut) clearRange();
    say($('#pagosMensaje'), cut ? 'Cortado. Pégalo con Ctrl+V.' : 'Copiado. Pégalo con Ctrl+V (también en Excel).');
    inputAt(grid.ar, grid.ac)?.focus({ preventScroll: true });
  }

  async function pasteFromClipboard() {
    let text;
    try { text = await navigator.clipboard.readText(); }
    catch { say($('#pagosMensaje'), 'El navegador no dejó pegar desde el menú: usa Ctrl+V.', true); return; }
    if (text) pasteText(text);
    inputAt(grid.ar, grid.ac)?.focus({ preventScroll: true });
  }

  function insertRows(at, count) {
    state.rows.splice(at, 0, ...Array.from({ length: count }, newRow));
    state.orderDirty = true;
    renderRows();
    select(at, grid.ac);
    saveOrder();
  }

  function clearRows(r1, r2) {
    const changes = [];
    for (let r = r1; r <= r2; r += 1) for (const column of COLUMNS) changes.push({ row: state.rows[r], key: column.key, value: '' });
    setCells(changes);
  }

  async function deleteRows(r1, r2) {
    const rows = state.rows.slice(r1, r2 + 1).filter(row => !hidden(row));
    const blocked = rows.filter(locked);
    const company = state.company;
    for (const row of rows) {
      if (locked(row)) continue;
      state.dirty.delete(row.key);
      if (row.id) {
        try { await post(company, 'filas/eliminar', { id: row.id }); }
        catch (error) { if (error.status !== 404) { say($('#pagosMensaje'), error.message, true); break; } }
      }
      state.rows = state.rows.filter(item => item !== row);
    }
    if (company !== state.company) return;
    // Lo eliminado no se puede deshacer: se limpia el historial de esas filas.
    const gone = new Set(rows.filter(row => !state.rows.includes(row)).map(row => row.key));
    grid.undo = grid.undo.filter(batch => !batch.some(item => gone.has(item.key)));
    grid.redo = grid.redo.filter(batch => !batch.some(item => gone.has(item.key)));
    renderRows();
    select(Math.min(r1, state.rows.length - 1), grid.ac);
    say($('#pagosMensaje'), (gone.size === 1 ? 'Se eliminó 1 fila.' : `Se eliminaron ${gone.size} filas.`)
      + (blocked.length ? ` ${blocked.length} no se tocaron porque se están enviando o esperan revisión.` : ''));
  }

  // ---- filtro por columna
  let filterBox = null;
  function closeFilter() { if (filterBox) { filterBox.remove(); filterBox = null; } }

  function openFilter(column) {
    closeFilter();
    const key = COLUMNS[column].key;
    const counts = new Map();
    // Las demás columnas filtradas se respetan: solo se listan los valores de las filas que quedan.
    for (const row of state.rows) {
      const others = Object.entries(filters).every(([k, allowed]) => k === key || allowed.has(cellValue(row, k)));
      if (others) counts.set(cellValue(row, key), (counts.get(cellValue(row, key)) || 0) + 1);
    }
    const values = [...counts.keys()].sort((a, b) => (a === '') - (b === '') || a.localeCompare(b, 'es', { numeric: true }));
    const current = filters[key];
    filterBox = el('div', { class: 'hoja-filtro', role: 'dialog', 'aria-label': `Filtrar por ${COLUMNS[column].label}` });
    const search = el('input', { class: 'campo__input hoja-filtro__buscar', type: 'search', placeholder: 'Buscar…', autocomplete: 'off' });
    const list = el('div', { class: 'hoja-filtro__lista' });
    const boxes = values.map(value => {
      const check = el('input', { type: 'checkbox', checked: !current || current.has(value) });
      const line = el('label', { class: 'hoja-filtro__op' }, check, el('span', { text: value || '(vacías)' }), el('small', { text: String(counts.get(value)) }));
      list.append(line);
      return { value, check, line };
    });
    search.addEventListener('input', () => {
      const q = search.value.trim().toLowerCase();
      boxes.forEach(({ value, line }) => { line.hidden = Boolean(q) && !(value || '(vacías)').toLowerCase().includes(q); });
    });
    const all = el('button', { class: 'boton boton--plano boton--sm', type: 'button', text: 'Todos', onclick: () => boxes.forEach(b => { if (!b.line.hidden) b.check.checked = true; }) });
    const none = el('button', { class: 'boton boton--plano boton--sm', type: 'button', text: 'Ninguno', onclick: () => boxes.forEach(b => { if (!b.line.hidden) b.check.checked = false; }) });
    const apply = el('button', { class: 'boton boton--primario boton--sm', type: 'button', text: 'Aceptar', onclick: () => {
      const allowed = new Set(boxes.filter(b => b.check.checked).map(b => b.value));
      if (allowed.size === values.length) delete filters[key]; else filters[key] = allowed;
      closeFilter(); applyFilters();
    } });
    const cancel = el('button', { class: 'boton boton--plano boton--sm', type: 'button', text: 'Cancelar', onclick: closeFilter });
    filterBox.append(el('strong', { class: 'hoja-filtro__titulo', text: `Filtrar «${COLUMNS[column].label}»` }), search,
      el('div', { class: 'hoja-filtro__rapido' }, all, none), list, el('div', { class: 'hoja-filtro__botones' }, cancel, apply));
    document.body.append(filterBox);
    const th = $(`#pagosHoja thead th.hoja__letra[data-col="${column}"]`);
    const rect = th ? th.getBoundingClientRect() : { left: 100, bottom: 100 };
    const box = filterBox.getBoundingClientRect();
    filterBox.style.left = `${Math.max(8, Math.min(rect.left, innerWidth - box.width - 8))}px`;
    filterBox.style.top = `${Math.max(8, Math.min(rect.bottom + 4, innerHeight - box.height - 8))}px`;
    search.focus();
  }

  function clearFilters() {
    Object.keys(filters).forEach(key => delete filters[key]);
    applyFilters();
  }

  function applyFilters() {
    renderRows();
    const active = Object.keys(filters);
    document.querySelectorAll('#pagosHoja thead .hoja__letra[data-col]').forEach(th => {
      th.classList.toggle('hoja__letra--filtro', active.includes(COLUMNS[Number(th.dataset.col)].key));
    });
    const bar = $('#pagosFiltroBarra');
    const visible = state.rows.filter(row => hasData(row) && !hidden(row)).length;
    bar.hidden = !active.length;
    $('#pagosFiltroTexto').textContent = active.length
      ? `Filtro en ${active.map(key => `«${COLUMNS.find(c => c.key === key).label}»`).join(', ')}: se ven ${visible} de ${state.rows.filter(hasData).length} filas.`
      : '';
    if (state.rows[grid.ar] && hidden(state.rows[grid.ar])) {
      const first = state.rows.findIndex(row => !hidden(row));
      if (first >= 0) select(first, grid.ac);
    }
  }

  function bindGrid() {
    const table = $('#pagosHoja');
    const body = table.tBodies[0];
    body.addEventListener('keydown', onKey);
    body.addEventListener('paste', onPaste);
    body.addEventListener('copy', event => onCopy(event, false));
    body.addEventListener('cut', event => onCopy(event, true));
    body.addEventListener('change', event => { if (event.target.classList.contains('hoja__input')) commit(event.target); });
    // Letras de columna, números de fila y la esquina: seleccionan columnas, filas o toda la hoja.
    const pickHeader = (kind, index, extend) => {
      if (grid.editing && document.activeElement && document.activeElement.classList.contains('hoja__input')) commit(document.activeElement);
      const from = extend ? bounds() : null;
      if (kind === 'col') {
        const [c1, c2] = from ? [Math.min(grid.ac, index), Math.max(grid.ac, index)] : [index, index];
        selectRange(from ? grid.ar : 0, from ? grid.ac : index, from ? grid.ar : 0, from ? grid.ac : index);
        grid.range = { r1: 0, r2: lastRow(), c1, c2 };
      } else if (kind === 'row') {
        const [r1, r2] = from ? [Math.min(grid.ar, index), Math.max(grid.ar, index)] : [index, index];
        selectRange(from ? grid.ar : index, from ? grid.ac : 0, from ? grid.ar : index, from ? grid.ac : 0);
        grid.range = { r1, r2, c1: 0, c2: lastCol() };
      } else {
        selectRange(0, 0, 0, 0);
        grid.range = { r1: 0, r2: lastRow(), c1: 0, c2: lastCol() };
      }
      paint();
    };
    table.tHead.addEventListener('mousedown', event => {
      if (event.button !== 0) return;
      const th = event.target.closest('th');
      if (!th) return;
      if (th.classList.contains('hoja__esquina')) { event.preventDefault(); pickHeader('all'); return; }
      if (th.dataset.col === undefined) return;
      event.preventDefault();
      pickHeader('col', Number(th.dataset.col), event.shiftKey);
      grid.dragging = 'col';
      grid.anchor = Number(th.dataset.col);
    });
    table.tHead.addEventListener('mouseover', event => {
      const th = grid.dragging === 'col' && event.target.closest('th.hoja__letra');
      if (!th || th.dataset.col === undefined) return;
      const c = Number(th.dataset.col);
      grid.range = { r1: 0, r2: lastRow(), c1: Math.min(grid.anchor, c), c2: Math.max(grid.anchor, c) };
      paint();
    });
    // Clic derecho en una celda, en el número de fila o en la letra de columna.
    table.addEventListener('contextmenu', event => {
      const td = event.target.closest('td[data-col], td.hoja__num, th.hoja__letra[data-col]');
      if (!td) return;
      event.preventDefault();
      if (grid.editing && document.activeElement && document.activeElement.classList.contains('hoja__input')) commit(document.activeElement);
      const { r1, r2, c1, c2 } = bounds();
      const isHead = td.tagName === 'TH', isNum = td.classList.contains('hoja__num');
      const r = isHead ? grid.ar : Number(td.parentElement.dataset.row);
      const c = isNum ? grid.ac : Number(td.dataset.col);
      // Si se hace clic fuera de lo seleccionado, se selecciona esa celda (o esa fila / columna).
      if (isNum && (r < r1 || r > r2)) pickHeader('row', r, false);
      else if (isHead && (c < c1 || c > c2)) pickHeader('col', c, false);
      else if (!isNum && !isHead && (r < r1 || r > r2 || c < c1 || c > c2)) select(r, c);
      openMenu(event.clientX, event.clientY, c);
    });
    document.addEventListener('mousedown', event => {
      if (menu && !menu.contains(event.target)) closeMenu();
      if (filterBox && !filterBox.contains(event.target)) closeFilter();
    }, true);
    document.addEventListener('keydown', event => {
      if (event.key !== 'Escape' || !(menu || filterBox)) return;
      event.preventDefault(); event.stopPropagation();
      closeMenu(); closeFilter();
      inputAt(grid.ar, grid.ac)?.focus({ preventScroll: true });
    }, true);
    window.addEventListener('scroll', event => { if (menu && Date.now() - menu.opened > 300 && !menu.contains(event.target)) closeMenu(); }, true);
    window.addEventListener('resize', () => { closeMenu(); closeFilter(); });
    $('#pagosFiltroQuitar').addEventListener('click', clearFilters);
    body.addEventListener('mousedown', event => {
      if (event.button !== 0) return;
      if (event.target.classList.contains('hoja__relleno')) {
        // Arrastrar el cuadrito: rellena hacia abajo o a la derecha (con Ctrl solo copia).
        event.preventDefault();
        if (event.detail >= 2) { grid.fill = null; fillToEnd(); return; } // doble clic: hasta el final
        grid.fill = { from: bounds(), to: null };
        return;
      }
      const num = event.target.closest('td.hoja__num');
      if (num) {
        event.preventDefault();
        const r = Number(num.parentElement.dataset.row);
        pickHeader('row', r, event.shiftKey);
        grid.dragging = 'row';
        grid.anchor = r;
        return;
      }
      const input = event.target.closest('td') && event.target.closest('td').querySelector('.hoja__input');
      if (!input || event.button !== 0 || event.target.closest('button')) return;
      const { r, c } = positionOf(input);
      if (grid.editing && r === grid.ar && c === grid.ac) return; // clic dentro de la celda que se edita
      if (grid.editing && document.activeElement && document.activeElement.classList.contains('hoja__input')) commit(document.activeElement);
      if (event.shiftKey) { event.preventDefault(); select(r, c, true); return; }
      grid.dragging = true;
      select(r, c);
      if (event.target !== input) { event.preventDefault(); input.focus({ preventScroll: true }); }
    });
    body.addEventListener('mouseover', event => {
      if (grid.fill) {
        const td = event.target.closest('td[data-col], td.hoja__num');
        if (!td) return;
        grid.fill.to = { r: Number(td.parentElement.dataset.row), c: td.dataset.col === undefined ? grid.fill.from.c2 : Number(td.dataset.col) };
        paint();
        return;
      }
      if (grid.dragging === 'row') {
        const tr = event.target.closest('tr[data-row]');
        if (!tr) return;
        const r = Number(tr.dataset.row);
        grid.range = { r1: Math.min(grid.anchor, r), r2: Math.max(grid.anchor, r), c1: 0, c2: lastCol() };
        paint();
        return;
      }
      if (grid.dragging !== true) return;
      const td = event.target.closest('td[data-col]');
      if (!td) return;
      const r = Number(td.parentElement.dataset.row), c = Number(td.dataset.col);
      if (r === grid.cr && c === grid.cc) return;
      window.getSelection().removeAllRanges();
      select(r, c, true);
    });
    document.addEventListener('mouseup', event => {
      grid.dragging = false;
      if (!grid.fill) return;
      const target = fillTarget();
      if (target) applyFill(target, event.ctrlKey || event.metaKey);
      else { grid.fill = null; paint(); }
    });
    body.addEventListener('dblclick', event => {
      if (event.target.classList.contains('hoja__relleno')) return;
      const input = event.target.closest('.hoja__input');
      if (!input || state.rows[positionOf(input).r] && locked(state.rows[positionOf(input).r])) return;
      startEdit(input, 'edit');
    });
    body.addEventListener('focusin', event => {
      const input = event.target;
      if (!input.classList.contains('hoja__input')) return;
      const { r, c } = positionOf(input);
      if (r !== grid.ar || c !== grid.ac) { grid.ar = grid.cr = r; grid.ac = grid.cc = c; grid.editing = null; paint(); }
    });
    body.addEventListener('focusout', event => {
      if (!body.contains(event.relatedTarget)) { if (grid.editing && event.target.classList.contains('hoja__input')) commit(event.target); grid.editing = null; paint(); }
    });
  }

  // ---- importar un Excel de contabilidad
  function readFile(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
      reader.onerror = () => reject(new Error('No se pudo leer el archivo'));
      reader.readAsDataURL(file);
    });
  }

  async function importFile(file) {
    const notice = $('#pagosMensaje');
    if (!file) return;
    if (file.size > 2_000_000) { say(notice, 'El archivo supera 2 MB. Divídelo en partes más pequeñas.', true); return; }
    const button = $('#pagosImportarExcel');
    button.disabled = true;
    say(notice, `Leyendo «${file.name}»…`);
    try {
      const data = await post(state.company, 'filas/importar', { name: file.name, content: await readFile(file) });
      let start = state.rows.length;
      while (start > 0 && !hasData(state.rows[start - 1])) start -= 1;
      writeMatrix(data.rows.map(row => COLUMNS.map(column => row[column.key] || '')), start, 0);
      const missing = data.missing.length ? ` El archivo no trae estas columnas: ${data.missing.join(', ')}.` : '';
      const order = data.headers ? '' : ' No tenía encabezados: se tomaron las columnas en el orden de la hoja.';
      say(notice, `Se importaron ${data.rows.length} ${data.rows.length === 1 ? 'pago' : 'pagos'} de «${file.name}». Revisa los avisos antes de enviar.${missing}${order} Guardando…`, Boolean(missing));
    } catch (error) {
      say(notice, `No se pudo importar: ${error.message}`, true);
    } finally {
      button.disabled = false;
      $('#pagosArchivo').value = '';
    }
  }

  async function downloadTemplate() {
    try {
      const data = await api(state.company, 'plantilla');
      const bytes = Uint8Array.from(atob(data.content), char => char.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
      const link = el('a', { href: url, download: data.name });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    } catch (error) {
      say($('#pagosMensaje'), `No se pudo descargar la plantilla: ${error.message}`, true);
    }
  }

  function confirmRemove(button, row) {
    if (button.dataset.confirm !== '1') {
      button.dataset.confirm = '1';
      button.textContent = '¿Eliminar?';
      button.classList.add('hoja__borrar--confirmar');
      setTimeout(() => { button.dataset.confirm = ''; button.textContent = '×'; button.classList.remove('hoja__borrar--confirmar'); }, 3000);
      return;
    }
    remove(row);
  }

  async function remove(row) {
    state.dirty.delete(row.key);
    if (row.id) {
      try { await post(state.company, 'filas/eliminar', { id: row.id }); }
      catch (error) { say($('#pagosMensaje'), error.message, true); return; }
    }
    state.rows = state.rows.filter(item => item !== row);
    renderRows();
  }

  // envío
  function openSend() {
    const ready = state.rows.filter(row => row.ready);
    const withIssues = state.rows.filter(row => !blank(row) && !row.ready && row.status !== 'revisar').length;
    const sum = kind => ready.filter(row => row.data.tipo === kind).reduce((total, row) => total + Number(row.total || 0), 0);
    $('#pagosEnviarTitulo').textContent = `Enviar pagos a ${target()}`;
    $('#pagosEnviarNota').textContent = state.company === 'siesa'
      ? 'Las filas con avisos no se envían. Lo que Siesa confirme sale de la hoja y queda en «Pagos registrados» de Siesa Alianza.'
      : 'Las filas con avisos no se envían. Lo que Alegra confirme sale de la hoja y queda en «Pagos registrados».';
    $('#pagosEnviarResumen').textContent = `${ready.length === 1 ? 'Se enviará 1 pago' : `Se enviarán ${ready.length} pagos`} a ${LABELS[state.company]}: `
      + `ingresos ${money(sum('Ingreso'))} y egresos ${money(sum('Egreso'))}.`
      + (withIssues ? ` ${withIssues} ${withIssues === 1 ? 'fila con avisos se queda' : 'filas con avisos se quedan'} sin enviar.` : '')
      + (state.simulated ? ' Vista local: el envío es simulado.' : '');
    $('#pagosEnviarDialog').showModal();
    $('#pagosEnviarCancelar').focus();
  }

  async function confirmSend() {
    const button = $('#pagosEnviarConfirmar');
    button.disabled = true;
    try {
      const data = await post(state.company, 'enviar');
      state.job = data.job;
      $('#pagosEnviarDialog').close();
      watchJob();
    } catch (error) {
      $('#pagosEnviarDialog').close();
      say($('#pagosMensaje'), error.message, true);
    } finally {
      button.disabled = false;
    }
  }

  function showProgress(job) {
    const box = $('#pagosProgreso');
    box.hidden = !job || (!job.running && !job.finished_at);
    if (box.hidden) return;
    $('#pagosProgresoBarra').max = job.total || 1;
    $('#pagosProgresoBarra').value = job.done || 0;
    $('#pagosProgresoTexto').textContent = job.running
      ? `Enviando a ${target()}: ${job.done} de ${job.total}…`
      : `Envío terminado: ${job.ok} registrados, ${job.errors} rechazados y ${job.review} por revisar.`;
  }

  function watchJob() {
    clearTimeout(state.polling);
    const company = state.company;
    const tick = async () => {
      if (company !== state.company) return;
      try {
        const { job } = await api(company, 'envio');
        state.job = job;
        showProgress(job);
        if (job.running) { state.polling = setTimeout(tick, 1500); return; }
        state.rows = state.rows.filter(row => !row.id);
        await loadRows();
        if (job.error) { say($('#pagosMensaje'), job.error, true); return; }
        say($('#pagosMensaje'), `Envío terminado: ${job.ok} ${job.ok === 1 ? 'pago registrado' : 'pagos registrados'} en ${target()}`
          + (job.errors ? `, ${job.errors} rechazados (corrígelos y vuelve a enviar)` : '')
          + (job.review ? `, ${job.review} por revisar en ${target()}` : '') + '.', Boolean(job.errors || job.review));
      } catch (error) {
        state.polling = setTimeout(tick, 4000);
      }
    };
    showProgress(state.job);
    renderSummary();
    tick();
  }

  // revisión de una fila que Alegra no confirmó
  let reviewing = null;
  function openReview(row) {
    reviewing = row;
    $('#pagosRevisionTexto').textContent = `${row.data.contacto || row.data.nombre || 'Pago'} · ${money(row.total)} · ${row.error}`;
    $('#pagosRevisionNumero').value = '';
    $('#pagosRevisionMensaje').textContent = '';
    $('#pagosRevisionDialog').showModal();
  }
  async function resolveReview(action) {
    const message = $('#pagosRevisionMensaje');
    try {
      await post(state.company, 'filas/revision', { id: reviewing.id, action, alegra_id: $('#pagosRevisionNumero').value.trim() });
      $('#pagosRevisionDialog').close();
      state.rows = state.rows.filter(row => !row.id);
      await loadRows();
    } catch (error) {
      message.textContent = error.message;
      message.dataset.tone = 'error';
    }
  }

  // catálogos: agregar cuenta contable e importar desde la hoja
  function openAccount() {
    const form = $('#pagosCuentaForm');
    form.reset();
    $('#pagosCuentaEmpresa').textContent = `Se agrega a ${LABELS[state.company]} y queda disponible de inmediato en las listas.`;
    $('#pagosCuentaMensaje').textContent = '';
    $('#pagosCuentaDialog').showModal();
    form.elements.name.focus();
  }
  async function saveAccount(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const message = $('#pagosCuentaMensaje');
    const name = form.elements.name.value.trim();
    const id = form.elements.id.value.trim();
    if (name.length < 2) { message.textContent = 'Escribe el nombre.'; message.dataset.tone = 'error'; return; }
    if (!/^[1-9]\d{0,11}$/.test(id)) { message.textContent = 'El ID de Alegra debe ser un número.'; message.dataset.tone = 'error'; return; }
    const button = $('#pagosCuentaGuardar');
    button.disabled = true;
    try {
      const { entry } = await post(state.company, 'catalogos', { kind: form.elements.kind.value, name, id });
      $('#pagosCuentaDialog').close();
      await loadCatalogs(state.company, true);
      state.rows = state.rows.filter(row => !row.id);
      await loadRows();
      say($('#pagosMensaje'), `Listo: «${entry.name}» (ID ${entry.id}) quedó en el catálogo de ${LABELS[state.company]}.`);
    } catch (error) {
      message.textContent = error.message;
      message.dataset.tone = 'error';
    } finally {
      button.disabled = false;
    }
  }
  async function importCatalogs(button) {
    button.disabled = true;
    const original = button.textContent;
    button.textContent = 'Leyendo la hoja…';
    try {
      const { counts } = await post(state.company, 'catalogos/importar');
      await loadCatalogs(state.company, true);
      state.rows = state.rows.filter(row => !row.id);
      await loadRows();
      say($('#pagosMensaje'), `Catálogos actualizados desde la hoja: ${counts.cuenta_bancaria} cuentas bancarias, ${counts.concepto} conceptos, `
        + `${counts.contacto} contactos, ${counts.centro_costos} centros de costos y ${counts.municipio} municipios. Las cuentas agregadas aquí se conservan.`);
    } catch (error) {
      say($('#pagosMensaje'), error.message, true);
    } finally {
      button.disabled = false;
      button.textContent = original;
    }
  }

  // Cada empresa tiene su propia carga de contactos: el aviso y el botón solo muestran la de la empresa abierta.
  const catalogJobs = {};

  function showCatalogJob() {
    const job = catalogJobs[state.company];
    const button = $('#pagosAlegraBoton');
    button.disabled = Boolean(job && job.running);
    if (!job) return;
    const base = job.base ? job.base + ' ' : '';
    if (job.running) say($('#pagosMensaje'), job.total ? `${base}Trayendo contactos de Alegra: ${job.done || 0} de ${job.total}…` : `${base}Trayendo contactos de Alegra…`);
    else if (job.shown === false) {
      job.shown = true;
      say($('#pagosMensaje'), job.error ? `${base}${job.error}` : `${base}${job.count} contactos. Las listas ya están actualizadas.`, Boolean(job.error));
    }
  }

  function watchCatalog(company, base = '') {
    const current = catalogJobs[company];
    if (current && current.polling) return;
    catalogJobs[company] = { base, running: true, polling: true };
    showCatalogJob();
    const tick = async () => {
      let job;
      try {
        ({ job } = await api(company, 'catalogos/estado'));
      } catch (error) {
        setTimeout(tick, 4000);
        return;
      }
      Object.assign(catalogJobs[company], job);
      if (job.running) {
        if (company === state.company) showCatalogJob();
        setTimeout(tick, 2000);
        return;
      }
      Object.assign(catalogJobs[company], { running: false, polling: false, shown: false });
      await loadCatalogs(company, true);
      if (company === state.company) {
        state.rows = state.rows.filter(row => !row.id);
        await loadRows();
        showCatalogJob();
      }
    };
    tick();
  }

  async function importAlegra(button) {
    button.disabled = true;
    const company = state.company;
    try {
      const { counts } = await post(company, 'catalogos/alegra');
      await loadCatalogs(company, true);
      watchCatalog(company, `Desde Alegra: ${counts.cuenta_bancaria} cuentas bancarias, ${counts.concepto} conceptos y ${counts.centro_costos} centros de costos.`);
    } catch (error) {
      button.disabled = false;
      say($('#pagosMensaje'), error.message, true);
    }
  }

  // ------------------------------------------------------------- pagos registrados
  async function loadRegistered(page = 1) {
    const company = state.company;
    const form = $('#registradosFiltros');
    const params = new URLSearchParams({ pagina: String(page) });
    for (const name of ['buscar', 'tipo', 'desde', 'hasta']) if (form.elements[name].value) params.set(name, form.elements[name].value);
    const message = $('#registradosMensaje');
    message.textContent = 'Consultando pagos registrados…';
    try {
      const data = await api(company, `registrados?${params}`);
      if (company !== state.company) return;
      state.registeredPage = data.page;
      const body = $('#registradosBody');
      body.replaceChildren(...(data.items.length ? data.items.map(item => el('tr', {},
        el('td', { text: day(item.payment_date) }),
        el('td', {}, el('span', { class: `pildora ${item.kind === 'in' ? 'pildora--ok' : 'pildora--novedad'}`, text: item.kind === 'in' ? 'Ingreso' : 'Egreso' })),
        el('td', { text: (item.contacto || '—') + (item.contact_created ? ' (nuevo)' : '') }),
        el('td', { text: item.concepto || '—' }), el('td', { text: item.cuenta_bancaria || '—' }), el('td', { text: item.metodo || '—' }),
        el('td', { class: 'tabla__num', text: money(item.amount) }),
        el('td', { text: item.simulated ? `${item.alegra_id} (simulado)` : item.alegra_id || '—' }),
        el('td', { text: item.created_by }), el('td', { text: item.sent_by }), el('td', { text: when(item.sent_at) }),
        el('td', {}, el('button', { class: 'boton boton--plano boton--sm', type: 'button', text: 'Ver', onclick: () => openDetail(item.id) }))))
        : [el('tr', {}, el('td', { class: 'tabla__vacio', colspan: '12', text: 'No hay pagos registrados con estos filtros.' }))]));
      message.textContent = `${data.total} ${data.total === 1 ? 'pago registrado' : 'pagos registrados'} en ${LABELS[company]}.`;
      $('#registradosPagina').textContent = `Página ${data.page} de ${data.pages}`;
      $('#registradosAnterior').disabled = data.page <= 1;
      $('#registradosSiguiente').disabled = data.page >= data.pages;
    } catch (error) {
      message.textContent = error.message;
    }
  }

  const ACTIONS = { envio_iniciado: 'Envío iniciado', contacto_creado: 'Contacto creado en Alegra', pago_registrado: 'Pago registrado en Alegra',
                    revision_marcada_registrada: 'Marcado como registrado tras revisar', revision_reintentar: 'Se volvió a intentar' };
  async function openDetail(id) {
    try {
      const { pago } = await api(state.company, `registrados/${id}`);
      const fields = [['Fecha del pago', day(pago.payment_date)], ['Tipo', pago.kind === 'in' ? 'Ingreso' : 'Egreso'], ['Valor', money(pago.amount)],
        ['Contacto', pago.contacto], ['Concepto', pago.concepto], ['Cuenta bancaria', pago.cuenta_bancaria], ['Método de pago', pago.metodo],
        ['Centro de costos', pago.data.centro_costos || '—'], ['Nota', pago.nota || '—'], ['Observaciones', pago.observaciones || '—'],
        ['N.º en Alegra', pago.alegra_id + (pago.simulated ? ' (simulado)' : '')], ['Digitado por', `${pago.created_by} · ${when(pago.created_at)}`],
        ['Enviado por', `${pago.sent_by} · ${when(pago.sent_at)}`]];
      $('#registroDatos').replaceChildren(...fields.flatMap(([name, value]) => [el('dt', { text: name }), el('dd', { text: value || '—' })]));
      $('#registroEventos').replaceChildren(...pago.events.map(event => el('li', { text: `${when(event.occurred_at)} · ${ACTIONS[event.action] || event.action} · ${event.user_email}` })));
      $('#registroTecnico').textContent = JSON.stringify({ enviado: pago.request, respuesta: pago.response }, null, 2);
      $('#registroDialog').showModal();
    } catch (error) {
      $('#registradosMensaje').textContent = error.message;
    }
  }

  // ------------------------------------------------------------- informe
  function compact(value) {
    const number = Number(value || 0);
    if (number >= 1e6) return `$${(number / 1e6).toFixed(1).replace('.', ',')}M`;
    if (number >= 1e3) return `$${Math.round(number / 1e3)}K`;
    return `$${Math.round(number)}`;
  }
  async function loadReport(params = null) {
    const company = state.company;
    const form = $('#informeFiltros');
    const query = params || new URLSearchParams([...new FormData(form)].filter(([, value]) => value));
    try {
      const data = await api(company, `informe?${query}`);
      if (company !== state.company) return;
      state.report = data;
      const cards = data.cards;
      $('#informeTotal').textContent = money(cards.total);
      $('#informeTotalDetalle').textContent = `Ingresos ${money(cards.ingresos.valor)} · Egresos ${money(cards.egresos.valor)}`;
      $('#informeCantidad').textContent = String(cards.count);
      $('#informeCantidadDetalle').textContent = `${cards.ingresos.cantidad} ingresos · ${cards.egresos.cantidad} egresos`;
      $('#informePromedio').textContent = money(cards.average);
      renderBars();
      $('#informeBody').replaceChildren(...data.months.slice().reverse().map(month => el('tr', {},
        el('th', { scope: 'row', text: month.label }),
        el('td', { class: 'tabla__num', text: money(month.ingresos.valor) }), el('td', { class: 'tabla__num', text: String(month.ingresos.cantidad) }),
        el('td', { class: 'tabla__num', text: money(month.egresos.valor) }), el('td', { class: 'tabla__num', text: String(month.egresos.cantidad) }),
        el('td', { class: 'tabla__num', text: money(month.total.valor) }), el('td', { class: 'tabla__num', text: String(month.total.cantidad) }))));
    } catch (error) {
      $('#informeBarras').replaceChildren(el('p', { class: 'history-message', text: error.message }));
    }
  }
  function renderBars() {
    const data = state.report;
    if (!data) return;
    const key = state.medida;
    const value = part => Number(part[key] || 0);
    const max = Math.max(1, ...data.months.map(month => value(month.total)));
    $('#informeBarras').replaceChildren(...data.months.map(month => {
      const total = value(month.total);
      const label = key === 'valor' ? compact(total) : String(total);
      const title = `${month.label}: ingresos ${key === 'valor' ? money(month.ingresos.valor) : month.ingresos.cantidad}, egresos ${key === 'valor' ? money(month.egresos.valor) : month.egresos.cantidad}`;
      return el('div', { class: 'informe-barra', title, role: 'img', 'aria-label': title },
        el('span', { class: 'informe-barra__valor', text: label }),
        el('div', { class: 'informe-barra__pila' },
          el('span', { class: 'informe-barra__in', style: { height: `${(value(month.ingresos) / max) * 100}%` } }),
          el('span', { class: 'informe-barra__out', style: { height: `${(value(month.egresos) / max) * 100}%` } })),
        el('span', { class: 'informe-barra__mes', text: month.label.split(' ')[0] }),
        el('small', { text: month.label.split(' ')[1] }));
    }));
  }

  // ------------------------------------------------------------- inicio
  async function loadHome() {
    const grid = $('#inicioGrid');
    try {
      const data = await request('/api/alegra/inicio');
      const cards = [];
      if (data.siesa) cards.push(el('article', { class: 'inicio-tarjeta inicio-tarjeta--siesa' },
        el('span', { class: 'section-label', text: 'Siesa' }), el('h3', { text: 'Siesa Alianza' }),
        el('p', { text: 'Recibos de caja por otros ingresos.' }),
        el('div', { class: 'inicio-tarjeta__links' }, el('a', { class: 'boton boton--primario boton--sm', href: '/pagos', 'data-nav': '1', text: 'Subir pagos' }))));
      for (const company of data.companies) {
        cards.push(el('article', { class: `inicio-tarjeta inicio-tarjeta--${company.key}` },
          el('span', { class: 'section-label', text: 'Alegra' }), el('h3', { text: company.label }),
          el('dl', { class: 'inicio-tarjeta__datos' },
            el('div', {}, el('dt', { text: 'Por subir' }), el('dd', { text: String(company.pending) })),
            el('div', {}, el('dt', { text: 'Por corregir' }), el('dd', { text: String(company.attention) })),
            el('div', {}, el('dt', { text: 'Registrados' }), el('dd', { text: String(company.registered) }))),
          el('p', { class: 'campo__nota', text: company.simulated ? 'Envío simulado (vista local)' : company.configured ? 'Conectada con Alegra' : 'Conexión con Alegra pendiente' }),
          el('div', { class: 'inicio-tarjeta__links' },
            el('a', { class: 'boton boton--primario boton--sm', href: `/alegra/${company.key}/pagos`, 'data-nav': '1', text: 'Subir pagos' }),
            el('a', { class: 'boton boton--plano boton--sm', href: `/alegra/${company.key}/registrados`, 'data-nav': '1', text: 'Registrados' }),
            el('a', { class: 'boton boton--plano boton--sm', href: `/alegra/${company.key}/informe`, 'data-nav': '1', text: 'Informe' }))));
      }
      grid.replaceChildren(...(cards.length ? cards : [el('p', { class: 'history-message', text: 'Tu usuario no tiene empresas asignadas. Pide acceso a un administrador.' })]));
    } catch (error) {
      grid.replaceChildren(el('p', { class: 'history-message', text: error.message }));
    }
  }

  // ------------------------------------------------------------- enrutamiento
  function onPage() {
    const match = location.pathname === '/siesa/alianza/beta' ? [null, 'siesa', 'pagos']
      : location.pathname.match(/^\/alegra\/(antiguo|lidera|alianza|prosperar)\/(pagos|registrados|informe)$/);
    if (location.pathname === '/inicio') { loadHome(); return; }
    if (!match) return;
    const [, company, view] = match;
    if (company !== state.company) {
      COLUMNS = company === 'siesa' ? ALL_COLUMNS.filter(column => !column.nuevo) : ALL_COLUMNS;
      Object.keys(filters).forEach(key => delete filters[key]);
      clearTimeout(state.polling);
      Object.assign(state, { company, rows: [], dirty: new Set(), job: null, report: null });
      $('#pagosProgreso').hidden = true;
      $('#registradosFiltros').reset();
    }
    if (view === 'pagos') loadRows().catch(error => say($('#pagosMensaje'), error.message, true));
    else if (view === 'registrados') loadRegistered(1);
    else loadReport();
  }

  const years = $('#informeAnio');
  for (let year = new Date().getFullYear(); year >= 2024; year -= 1) years.append(el('option', { value: String(year), text: String(year) }));
  $('#pagosAgregarFila').addEventListener('click', addRow);
  $('#pagosImportarExcel').addEventListener('click', () => $('#pagosArchivo').click());
  $('#pagosArchivo').addEventListener('change', event => importFile(event.target.files[0]));
  $('#pagosPlantilla').addEventListener('click', downloadTemplate);
  bindGrid();
  $('#pagosEnviarBoton').addEventListener('click', openSend);
  $('#pagosEnviarCancelar').addEventListener('click', () => $('#pagosEnviarDialog').close());
  $('#pagosEnviarConfirmar').addEventListener('click', confirmSend);
  $('#pagosCuentaBoton').addEventListener('click', openAccount);
  $('#pagosCuentaCancelar').addEventListener('click', () => $('#pagosCuentaDialog').close());
  $('#pagosCuentaForm').addEventListener('submit', saveAccount);
  $('#pagosImportarBoton').addEventListener('click', event => importCatalogs(event.currentTarget));
  $('#pagosAlegraBoton').addEventListener('click', event => importAlegra(event.currentTarget));
  $('#pagosRevisionCerrar').addEventListener('click', () => $('#pagosRevisionDialog').close());
  $('#pagosRevisionReintentar').addEventListener('click', () => resolveReview('reintentar'));
  $('#pagosRevisionRegistrado').addEventListener('click', () => resolveReview('registrado'));
  $('#registroCerrar').addEventListener('click', () => $('#registroDialog').close());
  $('#registradosFiltros').addEventListener('submit', event => { event.preventDefault(); loadRegistered(1); });
  $('#registradosAnterior').addEventListener('click', () => loadRegistered(state.registeredPage - 1));
  $('#registradosSiguiente').addEventListener('click', () => loadRegistered(state.registeredPage + 1));
  $('#informeFiltros').addEventListener('submit', event => { event.preventDefault(); loadReport(); });
  $('#informeUltimos').addEventListener('click', () => { $('#informeFiltros').reset(); loadReport(new URLSearchParams()); });
  document.querySelectorAll('[data-medida]').forEach(button => button.addEventListener('click', () => {
    state.medida = button.dataset.medida;
    document.querySelectorAll('[data-medida]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    renderBars();
  }));
  // Los enlaces de Inicio navegan sin recargar, como el menú.
  $('#inicioGrid').addEventListener('click', event => {
    const link = event.target.closest('a[data-nav]');
    if (!link || event.button !== 0 || event.ctrlKey || event.metaKey) return;
    const menu = document.querySelector(`#sidebar a[href="${link.getAttribute('href')}"]`);
    if (menu) { event.preventDefault(); menu.click(); }
  });
  window.addEventListener('beforeunload', event => { if (state.dirty.size || state.saving) { event.preventDefault(); event.returnValue = ''; } });
  window.addEventListener('portal:page', onPage);
  window.alegraPagos = { state, COLUMNS, compact };
})();
