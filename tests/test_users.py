from __future__ import annotations
import http.client
import json
import os
import sqlite3
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from siesa_payments import web_server
from siesa_payments.application import Application
from siesa_payments.auth import Auth, password_hash
from siesa_payments.database import Database

PASSWORD = 'Test-only-Long-Password-2026'
EMAIL = 'admin@example.test'
OPERATOR = 'operador@example.test'
NEW_PASSWORD = 'Clave-de-la-persona-2026'
SUPERADMIN = 'superadmin@avanzarsoluciones.com'


class UserAccountTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.encoded = password_hash(PASSWORD)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'app.sqlite3'
        self.db = Database('sqlite:///' + str(self.path))

    def tearDown(self):
        self.tmp.cleanup()

    def role(self, email):
        with self.db.transaction() as conn:
            return conn.execute('SELECT role FROM app_users WHERE email=?', (email,)).fetchone()['role']

    def test_the_initial_account_is_administrator(self):
        self.db.initialize()
        auth = Auth(self.db)
        auth.bootstrap(EMAIL, self.encoded)
        self.assertEqual(self.role(EMAIL), 'administrador')
        self.assertEqual(auth.login(EMAIL, PASSWORD)['user']['role'], 'administrador')

    def test_upgrade_adds_roles_and_promotes_only_the_initial_account(self):
        # A database created before roles existed: app_users without role or last_login_at.
        raw = sqlite3.connect(self.path)
        raw.execute("""CREATE TABLE app_users (id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1, created_at BIGINT NOT NULL)""")
        raw.execute("INSERT INTO app_users VALUES('1', ?, ?, 1, 1)", (EMAIL, self.encoded))
        raw.execute("INSERT INTO app_users VALUES('2', ?, '!sso', 1, 2)", (OPERATOR,))
        raw.commit()
        raw.close()
        self.db.initialize()
        self.db.initialize()  # Restarting never fails nor repeats the change.
        auth = Auth(self.db)
        self.assertEqual(self.role(EMAIL), 'contabilidad')  # el antiguo rol «usuario»
        self.assertTrue(auth.ensure_admin(EMAIL))
        self.assertEqual(self.role(EMAIL), 'administrador')
        self.assertEqual(self.role(OPERATOR), 'contabilidad')
        # With an administrator already present nobody else is promoted.
        self.assertFalse(auth.ensure_admin(OPERATOR))
        self.assertEqual(self.role(OPERATOR), 'contabilidad')

    def test_new_users_sign_in_only_with_avanzar_and_appear_in_the_list(self):
        self.db.initialize()
        auth = Auth(self.db)
        auth.bootstrap(EMAIL, self.encoded)
        user = auth.add_user('  Persona@Avanzarsoluciones.com ', NEW_PASSWORD, 'usuario', name='  Ana   María  Pérez ')
        self.assertEqual((user['email'], user['name']), ('persona@avanzarsoluciones.com', 'Ana María Pérez'))
        self.assertIsNone(auth.add_user('persona@avanzarsoluciones.com', NEW_PASSWORD, name='Otra Persona'))
        for email in ('', 'sin-arroba', 'a@b', 'x' * 250 + '@example.test'):
            with self.assertRaises(ValueError):
                auth.add_user(email, NEW_PASSWORD, name='Ana')
        with self.assertRaises(ValueError):
            auth.add_user('otra@avanzarsoluciones.com', NEW_PASSWORD, 'superusuario', name='Ana')
        for name in ('', '   ', 'A', 'x' * 121, 'Ana\x00Pérez', None):
            with self.assertRaisesRegex(ValueError, 'nombre'):
                auth.add_user('otra@avanzarsoluciones.com', NEW_PASSWORD, name=name)
        for password in ('', 'corta', 'x' * 11, 'x' * 257):
            with self.assertRaisesRegex(ValueError, '12 y 256'):
                auth.add_user('otra@avanzarsoluciones.com', password, name='Ana')
        # The new account signs in with its e-mail (any case) and password, never with another one.
        self.assertEqual(auth.login('PERSONA@avanzarsoluciones.com', NEW_PASSWORD)['user']['email'], 'persona@avanzarsoluciones.com')
        self.assertIsNone(auth.login('persona@avanzarsoluciones.com', PASSWORD))
        with self.db.transaction() as conn:
            stored = conn.execute("SELECT password_hash FROM app_users WHERE email='persona@avanzarsoluciones.com'").fetchone()['password_hash']
        self.assertNotIn(NEW_PASSWORD, stored)
        auth.login(EMAIL, PASSWORD)
        users = {item['email']: item for item in auth.list_users()}
        self.assertEqual(set(users), {EMAIL, 'persona@avanzarsoluciones.com'})
        self.assertEqual(users[EMAIL]['access'], 'contrasena')
        self.assertIsNotNone(users[EMAIL]['last_login_at'])
        person = users['persona@avanzarsoluciones.com']
        self.assertEqual(person['name'], 'Ana María Pérez')
        self.assertEqual(users[EMAIL]['name'], '')
        self.assertEqual((person['role'], person['access'], person['active'], person['linked']),
                         ('contabilidad', 'contrasena', True, False))
        self.assertNotIn('password_hash', person)

    def test_set_role_changes_an_existing_account_only(self):
        self.db.initialize()
        auth = Auth(self.db)
        auth.add_user(OPERATOR, NEW_PASSWORD, name='Operador')
        auth.set_role(OPERATOR, 'administrador')
        self.assertEqual(self.role(OPERATOR), 'administrador')
        with self.assertRaisesRegex(ValueError, 'no encontrado'):
            auth.set_role('nadie@example.test', 'usuario')
        with self.assertRaises(ValueError):
            auth.set_role(OPERATOR, 'otro')


    def test_configured_admins_are_promoted_or_created_on_every_start(self):
        self.db.initialize()
        auth = Auth(self.db)
        auth.bootstrap(EMAIL, self.encoded)
        auth.add_user(OPERATOR, NEW_PASSWORD, name='Operador')
        self.assertEqual(auth.promote_admins([OPERATOR, ' ' + SUPERADMIN.upper(), '']), [OPERATOR, SUPERADMIN])
        self.assertEqual((self.role(OPERATOR), self.role(SUPERADMIN)), ('administrador', 'administrador'))
        self.assertEqual(auth.promote_admins([OPERATOR, SUPERADMIN]), [])
        # The created account enters only with Avanzar Services; a deactivated one stays deactivated.
        users = {item['email']: item for item in auth.list_users()}
        self.assertEqual(users[SUPERADMIN]['access'], 'avanzar')
        auth.deactivate_user(OPERATOR)
        auth.set_role(OPERATOR, 'usuario')
        auth.promote_admins([OPERATOR])
        self.assertFalse({item['email']: item for item in auth.list_users()}[OPERATOR]['active'])

    def test_the_portal_superadmin_is_administrator_by_default(self):
        env = {'SIESA_ENV': 'qa', 'SIESA_STATE_FILE': str(self.path.parent / 'state.json'),
               'SIESA_BOOTSTRAP_ADMIN_EMAIL': EMAIL, 'SIESA_BOOTSTRAP_ADMIN_PASSWORD_HASH': self.encoded}
        with patch.dict('os.environ', env):
            os.environ.pop('SIESA_ADMIN_EMAILS', None)
            app = Application(web_server.ROOT, database=self.db, sources=[], background=False)
        self.assertEqual((self.role(EMAIL), self.role(SUPERADMIN)), ('administrador', 'administrador'))
        session = app.auth.sso_session('https://keycloak.example/realms/avanzar', 'sub-super', SUPERADMIN)
        self.assertEqual(session['user']['role'], 'administrador')
        with patch.dict('os.environ', {**env, 'SIESA_ADMIN_EMAILS': ''}):
            Application(web_server.ROOT, database=Database('sqlite:///' + str(self.path.parent / 'otra.sqlite3')),
                        sources=[], background=False)
        with Database('sqlite:///' + str(self.path.parent / 'otra.sqlite3')).transaction() as conn:
            self.assertIsNone(conn.execute('SELECT 1 FROM app_users WHERE email=?', (SUPERADMIN,)).fetchone())


class UsersHTTPTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.encoded = password_hash(PASSWORD)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict('os.environ', {'SIESA_ENV': 'qa', 'SIESA_STATE_FILE': str(self.root / 'state.json'),
            'SIESA_BOOTSTRAP_ADMIN_EMAIL': EMAIL, 'SIESA_BOOTSTRAP_ADMIN_PASSWORD_HASH': self.encoded,
            'SIESA_ADMIN_EMAILS': ''})
        self.env.start()
        db = Database('sqlite:///' + str(self.root / 'app.sqlite3'))
        self.app = Application(web_server.ROOT, database=db, sources=[], background=False)
        # A regular account with a password, only to sign in during the tests.
        self.app.auth.create_user(OPERATOR, PASSWORD)
        self.app_patch = patch.object(web_server, 'APPLICATION', self.app)
        self.app_patch.start()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), web_server.AppHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f'http://127.0.0.1:{self.server.server_port}'

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.app_patch.stop()
        self.env.stop()
        self.tmp.cleanup()

    def request(self, method, path, data=None, cookie='', csrf='', origin=None, raw=None):
        headers = {'Cookie': cookie}
        if origin is not None:
            headers['Origin'] = origin
        if csrf:
            headers['X-CSRF-Token'] = csrf
        body = raw
        if data is not None:
            body = json.dumps(data)
        if body is not None:
            headers['Content-Type'] = 'application/json'
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        result = (response.status, dict(response.getheaders()), response.read())
        conn.close()
        return result

    def login(self, email):
        status, headers, raw = self.request('POST', '/api/auth/login', {'email': email, 'password': PASSWORD}, origin=self.origin)
        self.assertEqual(status, 200)
        return headers['Set-Cookie'].split(';')[0], json.loads(raw)['csrf_token']

    def create(self, cookie, csrf, data):
        data = {'password': NEW_PASSWORD, **data}
        status, _, raw = self.request('POST', '/api/users', data, cookie=cookie, csrf=csrf, origin=self.origin)
        return status, json.loads(raw)

    def test_users_page_and_api_require_login(self):
        status, headers, _ = self.request('GET', '/usuarios')
        self.assertEqual(status, 303)
        self.assertEqual(headers['Location'], '/login?next=%2Fusuarios')
        self.assertEqual(self.request('GET', '/api/users')[0], 401)
        self.assertEqual(self.request('POST', '/api/users', {'email': 'x@example.test'}, origin=self.origin)[0], 401)
        self.assertEqual(self.request('GET', '/users.js')[0], 303)

    def test_administrator_lists_and_creates_users(self):
        cookie, csrf = self.login(EMAIL)
        status, _, raw = self.request('GET', '/api/auth/me', cookie=cookie)
        self.assertEqual(json.loads(raw)['user']['role'], 'administrador')
        status, headers, _ = self.request('GET', '/usuarios', cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        self.assertEqual(self.request('GET', '/users.js', cookie=cookie)[0], 200)

        status, data = self.create(cookie, csrf, {'name': 'Nueva Persona', 'email': 'Nueva@Avanzarsoluciones.com', 'role': 'usuario'})
        self.assertEqual(status, 201)
        self.assertEqual((data['user']['email'], data['user']['name']), ('nueva@avanzarsoluciones.com', 'Nueva Persona'))
        self.assertEqual(self.create(cookie, csrf, {'name': 'La Jefa', 'email': 'jefa@avanzarsoluciones.com', 'role': 'administrador'})[0], 201)
        status, data = self.create(cookie, csrf, {'name': 'Otra', 'email': 'nueva@avanzarsoluciones.com'})
        self.assertEqual(status, 409)
        self.assertIn('ya tiene una cuenta', data['error'])

        status, _, raw = self.request('GET', '/api/users', cookie=cookie)
        self.assertEqual(status, 200)
        users = {item['email']: item for item in json.loads(raw)['users']}
        self.assertEqual(set(users), {EMAIL, OPERATOR, 'nueva@avanzarsoluciones.com', 'jefa@avanzarsoluciones.com'})
        self.assertEqual(users['nueva@avanzarsoluciones.com']['role'], 'contabilidad')
        self.assertEqual(users['nueva@avanzarsoluciones.com']['name'], 'Nueva Persona')
        self.assertEqual(users['jefa@avanzarsoluciones.com']['name'], 'La Jefa')
        self.assertEqual(users['jefa@avanzarsoluciones.com']['role'], 'administrador')
        self.assertEqual(users['nueva@avanzarsoluciones.com']['access'], 'contrasena')
        self.assertNotIn('password_hash', raw.decode())
        self.assertNotIn(NEW_PASSWORD, raw.decode())
        self.assertNotIn('pbkdf2', raw.decode())

    def test_invalid_requests_create_nothing(self):
        cookie, csrf = self.login(EMAIL)
        ok = {'name': 'Ana Pérez', 'email': 'a@example.test'}
        for data in ({**ok, 'email': 'sin-arroba'}, {**ok, 'email': ''}, {**ok, 'role': 'root'}, {**ok, 'email': ['a@example.test']},
                     {**ok, 'role': 1}, {'email': 'a@example.test'}, {**ok, 'name': ''}, {**ok, 'name': 'A'},
                     {**ok, 'name': 'x' * 121}, {**ok, 'name': ['Ana']}, {**ok, 'password': 'corta'},
                     {**ok, 'password': ''}, {**ok, 'password': None}, {**ok, 'password': 12345678901234}, {'password': None}):
            self.assertEqual(self.create(cookie, csrf, data)[0], 400, data)
        for raw in ('[]', 'no es json', 'x' * 2000):
            self.assertEqual(self.request('POST', '/api/users', cookie=cookie, csrf=csrf, origin=self.origin, raw=raw)[0], 400, raw[:20])
        self.assertEqual(len(self.app.auth.list_users()), 2)

    def test_creation_checks_csrf_and_origin(self):
        cookie, csrf = self.login(EMAIL)
        data = {'name': 'Nueva Persona', 'email': 'nueva@avanzarsoluciones.com', 'password': NEW_PASSWORD}
        self.assertEqual(self.request('POST', '/api/users', data, cookie=cookie, origin=self.origin)[0], 403)
        self.assertEqual(self.request('POST', '/api/users', data, cookie=cookie, csrf='otro', origin=self.origin)[0], 403)
        self.assertEqual(self.request('POST', '/api/users', data, cookie=cookie, csrf=csrf, origin='https://evil.example')[0], 403)
        self.assertEqual(len(self.app.auth.list_users()), 2)

    def test_regular_users_cannot_see_or_create_users(self):
        cookie, csrf = self.login(OPERATOR)
        status, _, raw = self.request('GET', '/api/auth/me', cookie=cookie)
        self.assertEqual(json.loads(raw)['user']['role'], 'contabilidad')
        status, headers, _ = self.request('GET', '/usuarios', cookie=cookie)
        self.assertEqual((status, headers['Location']), (303, '/resumen'))
        self.assertEqual(self.request('GET', '/api/users', cookie=cookie)[0], 403)
        status, data = self.create(cookie, csrf, {'name': 'Nueva', 'email': 'nueva@avanzarsoluciones.com', 'role': 'administrador'})
        self.assertEqual(status, 403)
        self.assertEqual(len(self.app.auth.list_users()), 2)
        # The rest of the portal keeps working for them.
        self.assertEqual(self.request('GET', '/resumen', cookie=cookie)[0], 200)

    def test_a_created_user_enters_with_password_and_with_avanzar_services(self):
        cookie, csrf = self.login(EMAIL)
        self.create(cookie, csrf, {'name': 'Nueva Persona', 'email': 'nueva@avanzarsoluciones.com'})
        status, _, raw = self.request('POST', '/api/auth/login', {'email': 'nueva@avanzarsoluciones.com', 'password': NEW_PASSWORD}, origin=self.origin)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['user']['role'], 'contabilidad')
        self.assertEqual(self.request('POST', '/api/auth/login', {'email': 'nueva@avanzarsoluciones.com', 'password': PASSWORD}, origin=self.origin)[0], 401)
        session = self.app.auth.sso_session('https://keycloak.example/realms/avanzar', 'sub-1', 'nueva@avanzarsoluciones.com')
        self.assertEqual(session['user']['role'], 'contabilidad')
        users = {item['email']: item for item in self.app.auth.list_users()}
        self.assertTrue(users['nueva@avanzarsoluciones.com']['linked'])
        self.assertIsNotNone(users['nueva@avanzarsoluciones.com']['last_login_at'])
