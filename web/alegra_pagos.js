/* Módulo de pagos Alegra: hoja «Subir pagos», «Pagos registrados», «Informe» e «Inicio».
   El servidor valida sesión, CSRF, rol y empresa en cada solicitud; aquí solo se muestra. */
(() => {
  const LABELS = { antiguo: 'Alegra Antiguo', lidera: 'Alegra Lidera', alianza: 'Alegra Alianza', prosperar: 'Alegra Prosperar' };
  const COLUMNS = [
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
  function renderHead() {
    const thead = $('#pagosHoja thead');
    const pagoCols = COLUMNS.filter(column => !column.nuevo).length;
    const groups = el('tr', { class: 'hoja__grupos' },
      el('th', { class: 'hoja__num', rowspan: '2', text: '#' }),
      el('th', { colspan: String(pagoCols), text: 'Pago' }),
      el('th', { class: 'hoja__nuevo', colspan: String(COLUMNS.length - pagoCols), text: 'Contacto nuevo · solo si en «Cliente» escribes CREAR' }),
      el('th', { class: 'hoja__estado', rowspan: '2', text: 'Estado' }),
      el('th', { class: 'hoja__acciones', rowspan: '2' }));
    const names = el('tr');
    for (const column of COLUMNS) names.append(el('th', { class: column.nuevo ? 'hoja__nuevo' : '', style: { minWidth: `${column.width}px` }, text: column.label }));
    thead.replaceChildren(groups, names);
  }

  function statusCell(row) {
    const td = el('td', { class: 'hoja__estado' });
    const cell = el('div', { class: 'hoja__estado-caja' });
    td.append(cell);
    if (row.status === 'revisar') {
      cell.append(el('span', { class: 'pildora pildora--pendiente', text: 'Por revisar' }),
        el('small', { text: row.error }),
        state.canSend ? el('button', { class: 'boton boton--plano boton--sm', type: 'button', text: 'Revisar', onclick: () => openReview(row) }) : null);
    } else if (row.status === 'enviando') {
      cell.append(el('span', { class: 'pildora pildora--info', text: 'Enviando…' }));
    } else if (!row.id) {
      cell.append(el('span', { class: 'pildora', text: 'Sin guardar' }));
    } else if (row.status === 'error') {
      cell.append(el('span', { class: 'pildora pildora--novedad', text: STATUS.error }), el('small', { text: row.error }));
      if (row.issues.length) cell.append(el('small', { text: row.issues.join(' · ') }));
    } else if (row.ready) {
      cell.append(el('span', { class: 'pildora pildora--ok', text: 'Lista' }), el('small', { text: money(row.total) }));
    } else {
      cell.append(el('span', { class: 'pildora pildora--pendiente', text: 'Con avisos' }), el('small', { text: row.issues.join(' · ') }));
    }
    if (row.contact_created && row.status !== 'revisar') cell.append(el('small', { text: 'Contacto ya creado en Alegra' }));
    return td;
  }

  function renderRow(row, index) {
    const locked = row.status === 'enviando' || row.status === 'revisar';
    const tr = el('tr', { 'data-key': row.key, class: `hoja__fila hoja__fila--${row.id ? row.status : 'local'}${row.ready ? ' hoja__fila--lista' : ''}` });
    tr.append(el('td', { class: 'hoja__num', text: String(index + 1) }));
    const creating = (row.data.cliente || '').toUpperCase() === 'CREAR';
    COLUMNS.forEach((column, columnIndex) => {
      const input = el('input', { type: 'text', value: row.data[column.key] || '', list: listId(state.company, column),
        placeholder: column.placeholder || '', 'aria-label': `${column.label}, fila ${index + 1}`, autocomplete: 'off',
        'data-column': String(columnIndex), inputmode: column.numeric ? 'decimal' : null, disabled: locked,
        class: column.numeric ? 'hoja__input hoja__input--num' : 'hoja__input' });
      input.addEventListener('change', () => { row.data[column.key] = input.value.trim(); markDirty(row); });
      input.addEventListener('paste', event => onPaste(event, row, columnIndex));
      input.addEventListener('keydown', event => onKey(event, index, columnIndex));
      const cell = el('td', { class: column.nuevo ? `hoja__nuevo${creating ? '' : ' hoja__nuevo--apagado'}` : '' }, input);
      tr.append(cell);
    });
    tr.append(statusCell(row));
    const remove = el('button', { class: 'boton-icono hoja__borrar', type: 'button', title: 'Eliminar fila', 'aria-label': `Eliminar fila ${index + 1}`, disabled: locked, text: '×' });
    remove.addEventListener('click', () => confirmRemove(remove, row));
    tr.append(el('td', { class: 'hoja__acciones' }, remove));
    return tr;
  }

  function renderRows() {
    const body = $('#pagosHoja tbody');
    if (!state.rows.length) {
      body.replaceChildren(el('tr', {}, el('td', { class: 'tabla__vacio', colspan: String(COLUMNS.length + 3),
        text: 'No hay pagos por subir. Oprime «+ Agregar fila» o pega filas desde Excel.' })));
    } else {
      body.replaceChildren(...state.rows.map(renderRow));
    }
    renderSummary();
  }

  function renderSummary() {
    const ready = state.rows.filter(row => row.ready);
    const sum = kind => ready.filter(row => row.data.tipo === kind).reduce((total, row) => total + Number(row.total || 0), 0);
    $('#pagosFilas').textContent = String(state.rows.length);
    $('#pagosListas').textContent = String(ready.length);
    $('#pagosIngresos').textContent = money(sum('Ingreso'));
    $('#pagosEgresos').textContent = money(sum('Egreso'));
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
    const send = $('#pagosEnviarBoton');
    const running = Boolean(state.job && state.job.running);
    send.disabled = !state.configured || !ready.length || running || state.saving || state.dirty.size > 0;
    send.textContent = running ? 'Enviando…' : state.configured ? `Enviar a Alegra (${ready.length}) →` : 'Conexión con Alegra pendiente';
  }

  function adopt(view, key) {
    return { key: key || view.id, ...view, data: { ...view.data } };
  }

  async function loadRows() {
    const company = state.company;
    const [catalogs, data] = await Promise.all([loadCatalogs(company), api(company, 'filas')]);
    if (company !== state.company) return;
    state.canSend = data.can_send;
    state.configured = data.configured;
    state.simulated = data.simulated;
    state.reason = data.reason || '';
    state.job = data.job;
    const local = state.rows.filter(row => !row.id && Object.values(row.data).some(Boolean));
    state.rows = [...data.rows.map(view => adopt(view)), ...local];
    renderHead();
    renderRows();
    const empty = !catalogs.catalogs.concepto.length;
    const message = empty
      ? (state.canSend ? 'Aún no hay catálogos para esta empresa: oprime «Actualizar catálogos desde la hoja» para traer cuentas, conceptos y contactos.' : 'Aún no hay catálogos para esta empresa. Pide a contabilidad que los actualice.')
      : !state.configured ? 'Puedes digitar los pagos. El envío a Alegra se habilita cuando se configuren las credenciales de esta empresa.'
      : state.simulated ? 'Vista local: el envío es simulado y no registra nada en Alegra.' : '';
    say($('#pagosMensaje'), message, false);
    if (data.job && data.job.running) watchJob();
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
    const keys = [...state.dirty];
    state.dirty.clear();
    const rows = keys.map(key => state.rows.find(row => row.key === key)).filter(Boolean);
    if (!rows.length) return;
    state.saving = true;
    renderSummary();
    try {
      const data = await post(company, 'filas', { rows: rows.map(row => ({ id: row.id || null, data: row.data })) });
      if (company !== state.company) return;
      if (data.blocked) {
        say($('#pagosMensaje'), 'Algunas filas no se guardaron porque se están enviando o esperan revisión. Se recargó la hoja.', true);
        state.rows = [];
        await loadRows();
        return;
      }
      data.rows.forEach((view, index) => {
        const row = rows[index];
        const position = state.rows.indexOf(row);
        if (position >= 0) state.rows[position] = adopt(view, row.key);
      });
      renderRows();
      const notice = $('#pagosMensaje');
      if (/Guardando…$/.test(notice.textContent)) say(notice, notice.textContent.replace('Guardando…', 'Quedaron guardadas.'));
    } catch (error) {
      keys.forEach(key => state.dirty.add(key));
      say($('#pagosMensaje'), `No se pudo guardar: ${error.message}`, true);
    } finally {
      state.saving = false;
      renderSummary();
      if (state.dirty.size) setTimeout(flush, 800);
    }
  }

  function newRow() {
    state.localSeq += 1;
    return { key: `local-${state.localSeq}`, id: null, data: { cantidad: '1' }, status: 'borrador', issues: [], ready: false };
  }

  function addRow() {
    state.rows.push(newRow());
    renderRows();
    const inputs = $('#pagosHoja tbody').lastElementChild.querySelectorAll('input');
    if (inputs[0]) inputs[0].focus();
  }

  function onPaste(event, row, columnIndex) {
    const text = (event.clipboardData || window.clipboardData).getData('text/plain');
    if (!/[\t\n]/.test(text.replace(/\r?\n$/, ''))) return;
    event.preventDefault();
    const lines = text.replace(/\r/g, '').replace(/\n$/, '').split('\n').slice(0, 500);
    let position = state.rows.indexOf(row);
    for (const line of lines) {
      let target = state.rows[position];
      if (!target || target.status === 'enviando' || target.status === 'revisar') {
        target = newRow();
        state.rows.splice(position, 0, target);
      }
      line.split('\t').forEach((value, offset) => {
        const column = COLUMNS[columnIndex + offset];
        if (column) target.data[column.key] = value.trim();
      });
      state.dirty.add(target.key);
      position += 1;
    }
    renderRows();
    say($('#pagosMensaje'), `Se pegaron ${lines.length} ${lines.length === 1 ? 'fila' : 'filas'}. Guardando…`);
    flush();
  }

  function onKey(event, rowIndex, columnIndex) {
    const moves = { Enter: [1, 0], ArrowDown: [1, 0], ArrowUp: [-1, 0] };
    const move = moves[event.key];
    if (!move || event.altKey || (event.key !== 'Enter' && event.target.list && event.target.value)) return;
    const target = $('#pagosHoja tbody').children[rowIndex + move[0]];
    const input = target && target.querySelector(`input[data-column="${columnIndex + move[1]}"]`);
    if (input) { event.preventDefault(); input.focus(); }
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
    const withIssues = state.rows.filter(row => !row.ready && row.status !== 'revisar').length;
    const sum = kind => ready.filter(row => row.data.tipo === kind).reduce((total, row) => total + Number(row.total || 0), 0);
    $('#pagosEnviarResumen').textContent = `Se enviarán ${ready.length} ${ready.length === 1 ? 'pago' : 'pagos'} a ${LABELS[state.company]}: `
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
      ? `Enviando a Alegra: ${job.done} de ${job.total}…`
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
        say($('#pagosMensaje'), `Envío terminado: ${job.ok} ${job.ok === 1 ? 'pago registrado' : 'pagos registrados'} en Alegra`
          + (job.errors ? `, ${job.errors} rechazados (corrígelos y vuelve a enviar)` : '')
          + (job.review ? `, ${job.review} por revisar en Alegra` : '') + '.', Boolean(job.errors || job.review));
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

  async function importAlegra(button) {
    button.disabled = true;
    const company = state.company;
    try {
      const { counts } = await post(company, 'catalogos/alegra');
      await loadCatalogs(company, true);
      const base = `Desde Alegra: ${counts.cuenta_bancaria} cuentas bancarias, ${counts.concepto} conceptos y ${counts.centro_costos} centros de costos.`;
      say($('#pagosMensaje'), `${base} Trayendo contactos…`);
      const tick = async () => {
        const { job } = await api(company, 'catalogos/estado');
        if (job.running) {
          say($('#pagosMensaje'), `${base} Trayendo contactos: ${job.done} de ${job.total || '…'}…`);
          setTimeout(tick, 2000);
          return;
        }
        button.disabled = false;
        await loadCatalogs(company, true);
        if (company === state.company) {
          state.rows = state.rows.filter(row => !row.id);
          await loadRows();
        }
        say($('#pagosMensaje'), job.error ? `${base} ${job.error}` : `${base} ${job.count} contactos. Las listas ya están actualizadas.`, Boolean(job.error));
      };
      tick();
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
        el('div', { class: 'inicio-tarjeta__links' }, el('a', { class: 'boton boton--primario boton--sm', href: '/resumen', 'data-nav': '1', text: 'Abrir resumen' }))));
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
    const match = location.pathname.match(/^\/alegra\/(antiguo|lidera|alianza|prosperar)\/(pagos|registrados|informe)$/);
    if (location.pathname === '/inicio') { loadHome(); return; }
    if (!match) return;
    const [, company, view] = match;
    if (company !== state.company) {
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
