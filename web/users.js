/* Usuarios: lista y creación de cuentas. Solo para administradores; el servidor lo valida en cada solicitud. */
(() => {
  const page = document.querySelector('#usuarios');
  const form = document.querySelector('#usersForm');
  const button = document.querySelector('#usersCreateButton');
  const formMessage = document.querySelector('#usersFormMessage');
  const message = document.querySelector('#usersMessage');
  const body = document.querySelector('#usersBody');
  const roles = { administrador: 'Administrador', usuario: 'Usuario' };
  let ticket = 0;

  function cell(row, value) {
    const item = document.createElement('td');
    item.textContent = value || '—';
    row.append(item);
    return item;
  }

  function badge(target, label, variant) {
    target.textContent = '';
    const span = document.createElement('span');
    span.className = variant ? 'pildora pildora--' + variant : 'pildora';
    span.textContent = label;
    target.append(span);
  }

  function date(seconds) {
    return seconds ? new Date(seconds * 1000).toLocaleString('es-CO', { dateStyle: 'medium', timeStyle: 'short' }) : '';
  }

  function render(users) {
    body.replaceChildren();
    for (const user of users) {
      const row = document.createElement('tr');
      cell(row, user.name || 'Sin nombre');
      cell(row, user.email);
      badge(cell(row, ''), roles[user.role] || user.role, user.role === 'administrador' ? 'info' : '');
      cell(row, user.access === 'contrasena' ? 'Correo y contraseña' : 'Solo Avanzar Services');
      const state = cell(row, '');
      if (!user.active) badge(state, 'Inactivo', 'novedad');
      else if (user.last_login_at) badge(state, 'Activo', 'ok');
      else badge(state, 'Sin primer ingreso', 'pendiente');
      cell(row, date(user.created_at));
      cell(row, date(user.last_login_at) || 'Nunca');
      body.append(row);
    }
    if (!users.length) {
      const row = document.createElement('tr');
      const empty = cell(row, 'No hay usuarios.');
      empty.className = 'tabla__vacio';
      empty.colSpan = 7;
      body.append(row);
    }
  }

  async function load() {
    const current = ++ticket;
    message.textContent = 'Consultando usuarios…';
    try {
      const data = await api('/api/users');
      if (current !== ticket) return;
      render(data.users);
      message.textContent = `${data.users.length} ${data.users.length === 1 ? 'usuario' : 'usuarios'}.`;
    } catch (error) {
      if (current === ticket) message.textContent = error.message || 'No se pudo consultar los usuarios.';
    }
  }

  function say(text, tone) {
    formMessage.textContent = text;
    formMessage.dataset.tone = tone;
  }

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const name = form.elements.name.value.trim().replace(/\s+/g, ' ');
    const email = form.elements.email.value.trim();
    if (name.length < 2) {
      say('Escribe el nombre de la persona.', 'error');
      form.elements.name.focus();
      return;
    }
    if (!form.elements.email.checkValidity() || !email) {
      say('Escribe un correo válido.', 'error');
      form.elements.email.focus();
      return;
    }
    const password = form.elements.password.value;
    if (password.length < 12) {
      say('La contraseña debe tener mínimo 12 caracteres.', 'error');
      form.elements.password.focus();
      return;
    }
    if (password !== form.elements.confirm.value) {
      say('Las contraseñas no coinciden.', 'error');
      form.elements.confirm.focus();
      return;
    }
    button.disabled = true;
    say('Creando usuario…', '');
    try {
      const data = await api('/api/users', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, email, password, role: form.elements.role.value }),
      });
      say(`Listo: ${data.user.name} ya puede entrar con ${data.user.email} y la contraseña que definiste.`, 'ok');
      form.reset();
      await load();
    } catch (error) {
      say(error.message || 'No se pudo crear el usuario.', 'error');
    } finally {
      button.disabled = false;
    }
  });

  window.addEventListener('portal:page', () => {
    if (!page.hidden) load();
  });
})();
