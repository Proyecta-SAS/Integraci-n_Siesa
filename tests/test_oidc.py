from __future__ import annotations

import base64
import hashlib
import http.client
import json
import secrets
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlparse

from siesa_payments import web_server
from siesa_payments.application import Application
from siesa_payments.auth import COOKIE, Auth, password_hash
from siesa_payments.database import Database
from siesa_payments.oidc import (SHA256_DIGEST_INFO, STATE_COOKIE, AccessDenied, OIDCClient, OIDCConfig,
                                 OIDCError, SSOLogin, b64url_encode, verify_rs256)

ISSUER = 'https://keycloak.example.test/realms/avanzar-dev'
CLIENT_ID = 'siesa-integracion'
SECRET = 'test-only-secret:with/special'
PORTAL = 'https://services.example.test/?abrir=SIESA'
EMAIL = 'persona@avanzar.example'
ADMIN_PASSWORD = 'Test-only-Long-Password-2026'


def _probable_prime(bits):
    while True:
        candidate = secrets.randbits(bits) | (1 << (bits - 1)) | (1 << (bits - 2)) | 1
        if all(candidate % p for p in (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37)) and _miller_rabin(candidate):
            return candidate


def _miller_rabin(n, rounds=24):
    d, r = n - 1, 0
    while d % 2 == 0:
        d, r = d // 2, r + 1
    for _ in range(rounds):
        x = pow(secrets.randbelow(n - 3) + 2, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(r - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _rsa_key():
    e = 65537
    while True:
        p, q = _probable_prime(1024), _probable_prime(1024)
        phi = (p - 1) * (q - 1)
        if p != q and phi % e and (p * q).bit_length() == 2048:
            return p * q, e, pow(e, -1, phi)


KEY = _rsa_key()
OTHER_KEY = _rsa_key()


def sign(header, claims, key=KEY):
    n, _e, d = key
    head = b64url_encode(json.dumps(header).encode())
    body = b64url_encode(json.dumps(claims).encode())
    size = (n.bit_length() + 7) // 8
    payload = SHA256_DIGEST_INFO + hashlib.sha256(f'{head}.{body}'.encode()).digest()
    encoded = b'\x00\x01' + b'\xff' * (size - len(payload) - 3) + b'\x00' + payload
    signature = pow(int.from_bytes(encoded, 'big'), d, n).to_bytes(size, 'big')
    return f'{head}.{body}.{b64url_encode(signature)}'


def jwk(key, kid):
    n, e, _d = key
    return {'kty': 'RSA', 'kid': kid, 'use': 'sig', 'alg': 'RS256',
            'n': b64url_encode(n.to_bytes((n.bit_length() + 7) // 8, 'big')),
            'e': b64url_encode(e.to_bytes(3, 'big'))}


class FakeKeycloak:
    """In-memory Keycloak: discovery, JWKS and token endpoint. No network."""

    def __init__(self):
        self.requests = []
        self.codes = {}
        self.overrides = {}
        self.header = {'alg': 'RS256', 'kid': 'k1', 'typ': 'JWT'}
        self.key = KEY
        self.keys = [jwk(KEY, 'k1')]

    def __call__(self, url, data, headers):
        self.requests.append((url, data, headers))
        if url == ISSUER + '/.well-known/openid-configuration':
            return {'issuer': ISSUER, 'authorization_endpoint': ISSUER + '/protocol/openid-connect/auth',
                    'token_endpoint': ISSUER + '/protocol/openid-connect/token',
                    'jwks_uri': ISSUER + '/protocol/openid-connect/certs'}
        if url.endswith('/certs'):
            return {'keys': self.keys}
        if url.endswith('/token'):
            form = parse_qs(data.decode())
            code = form['code'][0]
            person = self.codes.pop(code)
            assert hashlib.sha256(form['code_verifier'][0].encode()).digest() == base64.urlsafe_b64decode(
                person['challenge'] + '=' * (-len(person['challenge']) % 4)), 'PKCE'
            claims = {'iss': ISSUER, 'aud': CLIENT_ID, 'azp': CLIENT_ID, 'sub': person['sub'],
                      'email': person['email'], 'email_verified': True, 'nonce': person['nonce'],
                      'iat': int(time.time()), 'exp': int(time.time()) + 300}
            claims.update(self.overrides)
            return {'id_token': sign(self.header, claims, self.key), 'access_token': 'unused'}
        raise AssertionError(url)

    def authorize(self, authorization_url, sub, email):
        """Simulate the user signing in at Keycloak; returns the callback query."""
        params = {k: v[0] for k, v in parse_qs(urlparse(authorization_url).query).items()}
        code = secrets.token_urlsafe(16)
        self.codes[code] = {'sub': sub, 'email': email, 'nonce': params['nonce'], 'challenge': params['code_challenge']}
        return urlencode({'state': params['state'], 'code': code, 'session_state': 'x'})


def config():
    return OIDCConfig(ISSUER, CLIENT_ID, SECRET, 'https://siesa.example.test/auth/callback', PORTAL)


class IdTokenValidationTests(TestCase):
    def setUp(self):
        self.keycloak = FakeKeycloak()
        self.client = OIDCClient(config(), fetch=self.keycloak)
        self.claims = {'iss': ISSUER, 'aud': CLIENT_ID, 'sub': 'abc', 'email': EMAIL, 'email_verified': True,
                       'nonce': 'n-1', 'iat': int(time.time()), 'exp': int(time.time()) + 300}

    def token(self, header=None, key=KEY, **changes):
        claims = {**self.claims, **changes}
        claims = {k: v for k, v in claims.items() if v is not ...}
        return sign(header or {'alg': 'RS256', 'kid': 'k1'}, claims, key)

    def test_valid_token(self):
        self.assertEqual(self.client.validate_id_token(self.token(), 'n-1')['sub'], 'abc')
        self.assertTrue(self.client.validate_id_token(self.token(aud=[CLIENT_ID, 'account'], azp=CLIENT_ID), 'n-1'))

    def test_rejections(self):
        cases = {
            'firma de otra llave': self.token(key=OTHER_KEY),
            'alg none': self.token(header={'alg': 'none', 'kid': 'k1'}),
            'alg HS256': self.token(header={'alg': 'HS256', 'kid': 'k1'}),
            'iss distinto': self.token(iss=ISSUER + '/'),
            'aud distinto': self.token(aud='siesa-dev'),
            'aud multiple sin azp': self.token(aud=[CLIENT_ID, 'account']),
            'expirado': self.token(exp=int(time.time()) - 120),
            'sin exp': self.token(exp=...),
            'iat futuro': self.token(iat=int(time.time()) + 3600),
            'nonce distinto': self.token(nonce='otro'),
            'sin sub': self.token(sub=''),
            'kid desconocido': self.token(header={'alg': 'RS256', 'kid': 'zz'}),
        }
        for label, token in cases.items():
            with self.subTest(label), self.assertRaises(OIDCError):
                self.client.validate_id_token(token, 'n-1')
        token = self.token()
        head, body, signature = token.split('.')
        tampered = b64url_encode(json.dumps({**self.claims, 'sub': 'admin'}).encode())
        with self.assertRaises(OIDCError):
            self.client.validate_id_token(f'{head}.{tampered}.{signature}', 'n-1')

    def test_email_must_be_verified(self):
        for value in (False, 'true', ...):
            with self.subTest(value), self.assertRaises(AccessDenied):
                self.client.validate_id_token(self.token(email_verified=value), 'n-1')

    def test_issuer_from_discovery_must_match(self):
        fetch = lambda url, data, headers: {'issuer': 'https://evil.example', 'authorization_endpoint': 'https://a',
                                            'token_endpoint': 'https://a', 'jwks_uri': 'https://a'}
        with self.assertRaises(OIDCError):
            OIDCClient(config(), fetch=fetch).authorization_url('s', 'n', 'v' * 64)

    def test_jwks_is_refreshed_after_key_rotation_but_not_on_every_unknown_kid(self):
        self.client.validate_id_token(self.token(), 'n-1')
        self.keycloak.keys = [jwk(OTHER_KEY, 'k2')]
        with patch.object(self.client, 'now', return_value=time.time() + 61):
            self.client.validate_id_token(self.token(header={'alg': 'RS256', 'kid': 'k2'}, key=OTHER_KEY), 'n-1')
        certs = len([r for r in self.keycloak.requests if r[0].endswith('/certs')])
        for _ in range(3):
            with self.assertRaises(OIDCError):
                self.client.validate_id_token(self.token(header={'alg': 'RS256', 'kid': 'k9'}), 'n-1')
        self.assertEqual(certs, len([r for r in self.keycloak.requests if r[0].endswith('/certs')]))

    def test_small_keys_are_rejected(self):
        self.assertFalse(verify_rs256(b'x', b'\x01' * 64, (1 << 511) + 1, 65537))


class SSOHTTPTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.encoded = password_hash(ADMIN_PASSWORD)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env = patch.dict('os.environ', {'SIESA_ENV': 'qa', 'SIESA_STATE_FILE': str(self.root / 'state.json'),
            'SIESA_BOOTSTRAP_ADMIN_EMAIL': 'admin', 'SIESA_BOOTSTRAP_ADMIN_PASSWORD_HASH': self.encoded,
            'PORTAL_RETURN_URL': PORTAL})
        self.env.start()
        self.db = Database('sqlite:///' + str(self.root / 'app.sqlite3'))
        self.app = Application(web_server.ROOT, database=self.db, sources=[], background=False)
        self.keycloak = FakeKeycloak()
        self.app.sso = SSOLogin(self.db, self.app.auth, OIDCClient(config(), fetch=self.keycloak))
        self.app_patch = patch.object(web_server, 'APPLICATION', self.app)
        self.app_patch.start()
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), web_server.AppHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.app_patch.stop()
        self.env.stop()
        self.tmp.cleanup()

    def request(self, path, cookie=''):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        conn.request('GET', path, headers={'Cookie': cookie})
        response = conn.getresponse()
        result = response.status, response.headers, response.read()
        conn.close()
        return result

    def start(self, path='/portal/login'):
        status, headers, _ = self.request(path)
        self.assertEqual(status, 303)
        cookies = headers.get_all('Set-Cookie')
        self.assertEqual(len(cookies), 1)
        self.assertIn(f'{STATE_COOKIE}=', cookies[0])
        self.assertIn('Path=/auth/callback', cookies[0])
        self.assertIn('HttpOnly', cookies[0])
        return headers['Location'], cookies[0].split(';')[0]

    def sign_in(self, sub='sub-1', email=EMAIL, path='/portal/login'):
        location, state_cookie = self.start(path)
        query = self.keycloak.authorize(location, sub, email)
        return self.request('/auth/callback?' + query, cookie=state_cookie)

    def test_portal_login_end_to_end(self):
        self.app.auth.authorize_sso_user(EMAIL)
        location, state_cookie = self.start()
        params = parse_qs(urlparse(location).query)
        self.assertTrue(location.startswith(ISSUER + '/protocol/openid-connect/auth?'))
        self.assertEqual(params['client_id'], [CLIENT_ID])
        self.assertEqual(params['code_challenge_method'], ['S256'])
        self.assertEqual(params['redirect_uri'], ['https://siesa.example.test/auth/callback'])
        self.assertIn('openid', params['scope'][0])
        query = self.keycloak.authorize(location, 'sub-1', EMAIL)
        status, headers, _ = self.request('/auth/callback?' + query, cookie=state_cookie)
        self.assertEqual(status, 303)
        self.assertEqual(headers['Location'], PORTAL)
        cookies = headers.get_all('Set-Cookie')
        session = next(c for c in cookies if c.startswith(COOKIE + '='))
        self.assertIn('SameSite=Lax', session)
        self.assertTrue(any(c.startswith(STATE_COOKIE + '=') and 'Max-Age=0' in c for c in cookies))
        _url, _data, token_headers = next(r for r in self.keycloak.requests if r[0].endswith('/token'))
        expected = base64.b64encode(b'siesa-integracion:test-only-secret%3Awith%2Fspecial').decode()
        self.assertEqual(token_headers['Authorization'], 'Basic ' + expected)
        status, _, raw = self.request('/api/auth/me', cookie=session.split(';')[0])
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)['user']['email'], EMAIL)
        # The same state can never be used twice.
        status, _, _ = self.request('/auth/callback?' + query, cookie=state_cookie)
        self.assertEqual(status, 400)

    def test_destination_is_fixed_and_never_taken_from_the_url(self):
        self.app.auth.authorize_sso_user(EMAIL)
        location, state_cookie = self.start('/auth/sso?next=https://evil.example')
        query = self.keycloak.authorize(location, 'sub-1', EMAIL)
        status, headers, _ = self.request('/auth/callback?' + query + '&next=https://evil.example', cookie=state_cookie)
        self.assertEqual((status, headers['Location']), (303, '/resumen'))

    def test_state_must_belong_to_the_same_browser(self):
        self.app.auth.authorize_sso_user(EMAIL)
        location, _ = self.start()
        query = self.keycloak.authorize(location, 'sub-1', EMAIL)
        _, other_cookie = self.start()
        self.assertEqual(self.request('/auth/callback?' + query)[0], 400)
        location, _ = self.start()
        query = self.keycloak.authorize(location, 'sub-1', EMAIL)
        self.assertEqual(self.request('/auth/callback?' + query, cookie=other_cookie)[0], 400)

    def test_unauthorized_person_is_denied_and_nothing_is_created(self):
        status, headers, body = self.sign_in()
        self.assertEqual(status, 403)
        self.assertIn('Acceso denegado', body.decode())
        self.assertFalse(any(c.startswith(COOKIE + '=') for c in headers.get_all('Set-Cookie')))
        with self.db.transaction() as conn:
            self.assertIsNone(conn.execute('SELECT 1 FROM app_users WHERE email=?', (EMAIL,)).fetchone())

    def test_unverified_email_is_denied(self):
        self.app.auth.authorize_sso_user(EMAIL)
        self.keycloak.overrides = {'email_verified': False}
        self.assertEqual(self.sign_in()[0], 403)

    def test_identity_is_linked_by_subject_after_first_login(self):
        self.app.auth.authorize_sso_user(EMAIL)
        self.assertEqual(self.sign_in('sub-1', EMAIL)[0], 303)
        # Later the e-mail changes in Keycloak: the subject still identifies the person.
        self.assertEqual(self.sign_in('sub-1', 'nuevo@avanzar.example')[0], 303)
        # Another Keycloak account with the same e-mail cannot take over the linked account.
        self.assertEqual(self.sign_in('sub-2', EMAIL)[0], 403)
        # The username is never used to identify the person.
        self.keycloak.overrides = {'preferred_username': 'admin'}
        self.assertEqual(self.sign_in('sub-3', 'otro@avanzar.example')[0], 403)

    def test_deactivated_user_loses_access_and_sessions(self):
        self.app.auth.authorize_sso_user(EMAIL)
        _, headers, _ = self.sign_in()
        session = next(c for c in headers.get_all('Set-Cookie') if c.startswith(COOKIE + '=')).split(';')[0]
        self.app.auth.deactivate_user(EMAIL)
        self.assertEqual(self.request('/api/auth/me', cookie=session)[0], 401)
        self.assertEqual(self.sign_in()[0], 403)

    def test_sso_only_accounts_cannot_use_the_password_form(self):
        self.app.auth.authorize_sso_user(EMAIL)
        self.assertIsNone(Auth(self.db).login(EMAIL, '!sso'))
        self.assertIsNotNone(Auth(self.db).login('admin', ADMIN_PASSWORD))

    def test_portal_may_frame_the_pages(self):
        self.app.auth.authorize_sso_user(EMAIL)
        _, headers, _ = self.sign_in()
        session = next(c for c in headers.get_all('Set-Cookie') if c.startswith(COOKIE + '=')).split(';')[0]
        status, headers, _ = self.request('/resumen', cookie=session)
        self.assertEqual(status, 200)
        self.assertIn('frame-ancestors https://services.example.test;', headers['Content-Security-Policy'])
        _, headers, _ = self.request('/login')
        self.assertIn('frame-ancestors https://services.example.test;', headers['Content-Security-Policy'])
        with patch.dict('os.environ', {'PORTAL_RETURN_URL': ''}):
            _, headers, _ = self.request('/login')
            self.assertIn("frame-ancestors 'none'", headers['Content-Security-Policy'])

    def test_options_and_unconfigured_routes(self):
        self.assertTrue(json.loads(self.request('/api/auth/options')[2])['sso'])
        self.app.sso = None
        self.assertFalse(json.loads(self.request('/api/auth/options')[2])['sso'])
        for path in ('/portal/login', '/auth/sso', '/auth/callback?state=x'):
            self.assertEqual(self.request(path)[0], 404, path)


class OIDCConfigTests(TestCase):
    def test_incomplete_configuration_disables_sso(self):
        with patch.dict('os.environ', {'OIDC_ISSUER': ISSUER, 'OIDC_CLIENT_ID': CLIENT_ID,
                                       'OIDC_CLIENT_SECRET': '', 'OIDC_REDIRECT_URI': 'https://x/auth/callback'}):
            self.assertIsNone(OIDCConfig.from_env())

    def test_insecure_urls_are_rejected(self):
        with patch.dict('os.environ', {'OIDC_ISSUER': 'http://keycloak.example.test/realms/a', 'OIDC_CLIENT_ID': CLIENT_ID,
                                       'OIDC_CLIENT_SECRET': 's', 'OIDC_REDIRECT_URI': 'https://x/auth/callback'}):
            with self.assertRaises(ValueError):
                OIDCConfig.from_env()
