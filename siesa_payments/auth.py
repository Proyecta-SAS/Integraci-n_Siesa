"""Password authentication, opaque server-side sessions and CSRF validation."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from http.cookies import SimpleCookie
from uuid import uuid4

from .database import Database
from .oidc import AccessDenied

COOKIE = "siesa_session"
SESSION_SECONDS = 8 * 60 * 60
ITERATIONS = 600_000
ADMIN = "administrador"
ACCOUNTING = "contabilidad"
DATA_ENTRY = "digitador"
ROLES = (ADMIN, ACCOUNTING, DATA_ENTRY)
# Modules a user can be given access to. "*" (the default) means all of them.
COMPANIES = ("siesa_alianza", "antiguo", "lidera", "alianza", "prosperar")


def role_of(value) -> str:
    """Current role name; the former "usuario" role is "contabilidad"."""
    return ACCOUNTING if value == "usuario" else value


def normalize_companies(value) -> str:
    """Stored form of the modules a user can open: "*" or a sorted comma list."""
    if value in (None, "*", ["*"]):
        return "*"
    if isinstance(value, str):
        value = [item for item in value.split(",") if item.strip()]
    if not isinstance(value, (list, tuple)) or not all(isinstance(item, str) for item in value):
        raise ValueError("Empresas no validas")
    items = sorted({item.strip() for item in value})
    if not items or any(item not in COMPANIES for item in items):
        raise ValueError("Selecciona al menos una empresa valida")
    return "*" if set(items) == set(COMPANIES) else ",".join(items)


def company_list(stored) -> list[str]:
    return list(COMPANIES) if not stored or stored == "*" else [item for item in str(stored).split(",") if item in COMPANIES]


def can_open(session, company: str) -> bool:
    """Administrators open every module; other accounts only their assigned ones."""
    return bool(session) and (role_of(session.get("role")) == ADMIN or company in company_list(session.get("companies", "*")))


def can_send(session, company: str) -> bool:
    """Sending to Alegra or Siesa and editing catalogs: contabilidad and administrators."""
    return can_open(session, company) and role_of(session.get("role")) in (ADMIN, ACCOUNTING)


def password_hash(password: str) -> str:
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError("La contraseña debe tener entre 12 y 256 caracteres")
    salt = secrets.token_bytes(24)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, ITERATIONS)
    return f"pbkdf2_sha256${ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, iterations, salt, expected = encoded.split("$")
        if algorithm != "pbkdf2_sha256" or int(iterations) != ITERATIONS or len(password) > 256:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(iterations))
        return hmac.compare_digest(actual, bytes.fromhex(expected))
    except (ValueError, TypeError, AttributeError):
        return False


def normalize_email(email: str) -> str:
    value = str(email).strip().lower()
    if len(value) > 254 or not (re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", value) or re.fullmatch(r"[a-z0-9._-]{3,64}", value)):
        raise ValueError("Usuario o correo no valido")
    return value


def normalize_name(name) -> str:
    """Person's name as shown in the user module: single spaces, 2 to 120 printable characters."""
    value = " ".join(str(name or "").split())
    if not 2 <= len(value) <= 120 or not value.isprintable():
        raise ValueError("Escribe el nombre de la persona (entre 2 y 120 caracteres)")
    return value


def digest_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Auth:
    def __init__(self, database: Database):
        self.db = database
        # Unknown accounts perform the same password work as existing accounts.
        self.dummy = password_hash(secrets.token_urlsafe(32))

    def bootstrap(self, email: str, encoded: str) -> bool:
        if not email or not encoded:
            return False
        email = normalize_email(email)
        if not re.fullmatch(r"pbkdf2_sha256\$600000\$[a-f0-9]{48}\$[a-f0-9]{64}", encoded):
            raise ValueError("Hash inicial no valido")
        with self.db.transaction() as conn:
            # Bootstrap is deliberately one-time: restarting never resets users.
            if conn.execute("SELECT id FROM app_users LIMIT 1").fetchone():
                return False
            conn.execute("INSERT INTO app_users(id,email,password_hash,created_at,role) VALUES(?,?,?,?,?) ON CONFLICT(email) DO NOTHING",
                         (uuid4().hex, email, encoded, int(time.time()), ADMIN))
            return True

    def ensure_admin(self, email: str) -> bool:
        """Make the initial account administrator while there is no active administrator.

        Accounts created before roles existed all start as "usuario"; this keeps the
        user module reachable after the upgrade without promoting anyone else.
        """
        if not email:
            return False
        email = normalize_email(email)
        with self.db.transaction() as conn:
            if conn.execute("SELECT 1 FROM app_users WHERE role=? AND active=1 LIMIT 1", (ADMIN,)).fetchone():
                return False
            user = conn.execute("SELECT id FROM app_users WHERE email=? AND active=1", (email,)).fetchone()
            if not user:
                return False
            conn.execute("UPDATE app_users SET role=? WHERE id=?", (ADMIN, user["id"]))
            return True

    def promote_admins(self, emails) -> list[str]:
        """Make these accounts administrators on every start (SIESA_ADMIN_EMAILS).

        An account that does not exist yet is created to sign in with Avanzar Services;
        a deactivated one stays deactivated. Returns the e-mails that changed.
        """
        changed = []
        for raw in emails:
            if not str(raw).strip():
                continue
            email = normalize_email(raw)
            with self.db.transaction() as conn:
                user = conn.execute("SELECT id,role FROM app_users WHERE email=?", (email,)).fetchone()
                if not user:
                    # "!sso" is not a valid PBKDF2 hash: this account signs in only with Avanzar Services.
                    conn.execute("INSERT INTO app_users(id,email,password_hash,created_at,role) VALUES(?,?,?,?,?)",
                                 (uuid4().hex, email, "!sso", int(time.time()), ADMIN))
                    changed.append(email)
                elif user["role"] != ADMIN:
                    conn.execute("UPDATE app_users SET role=? WHERE id=?", (ADMIN, user["id"]))
                    changed.append(email)
        return changed

    def set_role(self, email: str, role: str) -> None:
        email = normalize_email(email)
        role = role_of(role)
        if role not in ROLES:
            raise ValueError("Rol no valido")
        # The transaction turns any exception into DatabaseUnavailable: decide inside, raise after.
        with self.db.transaction() as conn:
            user = conn.execute("SELECT id FROM app_users WHERE email=?", (email,)).fetchone()
            if user:
                conn.execute("UPDATE app_users SET role=? WHERE id=?", (role, user["id"]))
        if not user:
            raise ValueError("Usuario no encontrado")

    def update_access(self, user_id, role, companies, *, actor_id):
        """Change the role and modules of an account (user module). Returns the stored values."""
        role = role_of(role)
        if role not in ROLES:
            raise ValueError("Rol no valido")
        companies = normalize_companies(companies)
        if user_id == actor_id and role != ADMIN:
            raise ValueError("No puedes quitarte el rol de administrador")
        with self.db.transaction() as conn:
            user = conn.execute("SELECT id FROM app_users WHERE id=?", (user_id,)).fetchone()
            if user:
                conn.execute("UPDATE app_users SET role=?, companies=? WHERE id=?", (role, companies, user_id))
        if not user:
            raise ValueError("Usuario no encontrado")
        return {"role": role, "companies": company_list(companies)}

    def add_user(self, email, password, role=ACCOUNTING, *, name, companies="*"):
        """Create, from the user module, an account with name, e-mail and password.

        It signs in at /login with e-mail and password and, if the person has an
        Avanzar Services account with that verified e-mail, also with Avanzar.
        Returns None when the e-mail already has an account.
        """
        name = normalize_name(name)
        try:
            email = normalize_email(email)
        except ValueError:
            raise ValueError("Escribe un correo valido") from None
        if "@" not in email:
            raise ValueError("Escribe un correo valido")
        role = role_of(role)
        if role not in ROLES:
            raise ValueError("Rol no valido")
        companies = normalize_companies(companies)
        with self.db.transaction() as conn:
            exists = conn.execute("SELECT 1 FROM app_users WHERE email=?", (email,)).fetchone()
        if exists:
            return None
        encoded = password_hash(password)  # Validates 12 to 256 characters.
        user = {"id": uuid4().hex, "email": email, "name": name, "role": role, "created_at": int(time.time()),
                "companies": company_list(companies)}
        with self.db.transaction() as conn:
            # Checked again: another request may have created it while hashing.
            if conn.execute("SELECT 1 FROM app_users WHERE email=?", (email,)).fetchone():
                return None
            conn.execute("INSERT INTO app_users(id,email,password_hash,created_at,role,name,companies) VALUES(?,?,?,?,?,?,?)",
                         (user["id"], email, encoded, user["created_at"], role, name, companies))
        return user

    def list_users(self):
        with self.db.transaction() as conn:
            rows = conn.execute("""SELECT u.id,u.email,u.name,u.role,u.companies,u.active,u.created_at,u.last_login_at,u.password_hash,
                EXISTS(SELECT 1 FROM user_identities i WHERE i.user_id=u.id) AS linked
                FROM app_users u ORDER BY u.email""").fetchall()
        return [{"id": row["id"], "email": row["email"], "name": row["name"], "role": role_of(row["role"]),
                 "companies": company_list(row["companies"]), "active": bool(row["active"]),
                 "created_at": row["created_at"], "last_login_at": row["last_login_at"],
                 "access": "contrasena" if row["password_hash"].startswith("pbkdf2_sha256$") else "avanzar",
                 "linked": bool(row["linked"])} for row in rows]

    def create_user(self, email, password):
        email = normalize_email(email)
        encoded = password_hash(password)
        with self.db.transaction() as conn:
            if conn.execute("SELECT id FROM app_users WHERE email=?", (email,)).fetchone():
                raise ValueError("El usuario ya existe")
            conn.execute("INSERT INTO app_users(id,email,password_hash,created_at,role) VALUES(?,?,?,?,?)",
                         (uuid4().hex, email, encoded, int(time.time()), ACCOUNTING))

    def has_users(self):
        with self.db.transaction() as conn:
            return bool(conn.execute("SELECT id FROM app_users WHERE active=1 LIMIT 1").fetchone())

    def reset_password(self, email, encoded):
        email = normalize_email(email)
        if not re.fullmatch(r"pbkdf2_sha256\$600000\$[a-f0-9]{48}\$[a-f0-9]{64}", encoded):
            raise ValueError("Hash de contrasena no valido")
        with self.db.transaction() as conn:
            user = conn.execute("SELECT id FROM app_users WHERE email=? AND active=1", (email,)).fetchone()
            if not user:
                raise ValueError("Usuario administrador no encontrado")
            conn.execute("UPDATE app_users SET password_hash=? WHERE id=?", (encoded, user["id"]))
            conn.execute("DELETE FROM app_sessions WHERE user_id=?", (user["id"],))
            conn.execute("DELETE FROM login_failures WHERE account_key=?", (digest_token(email),))

    def login(self, email: str, password: str):
        now = int(time.time())
        email = str(email).strip().lower()[:254]
        account_key = digest_token(email)
        with self.db.transaction() as conn:
            failed = conn.execute("SELECT * FROM login_failures WHERE account_key=?", (account_key,)).fetchone()
            if failed and failed["failures"] >= 5 and now - failed["window_started"] < 900:
                return None
            user = conn.execute("SELECT * FROM app_users WHERE email=?", (email,)).fetchone()
            valid = verify_password(password, user["password_hash"] if user else self.dummy)
            if not user or not user["active"] or not valid:
                conn.execute("""INSERT INTO login_failures(account_key,failures,window_started) VALUES(?,1,?)
                    ON CONFLICT(account_key) DO UPDATE SET
                    failures=CASE WHEN excluded.window_started-login_failures.window_started<900 THEN login_failures.failures+1 ELSE 1 END,
                    window_started=CASE WHEN excluded.window_started-login_failures.window_started<900 THEN login_failures.window_started ELSE excluded.window_started END""",
                    (account_key, now))
                return None
            conn.execute("DELETE FROM login_failures WHERE account_key=?", (account_key,))
            return self._open_session(conn, user)

    @staticmethod
    def _open_session(conn, user):
        now = int(time.time())
        conn.execute("DELETE FROM app_sessions WHERE expires_at<=?", (now,))
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        conn.execute("INSERT INTO app_sessions(token_hash,user_id,csrf_token,expires_at,created_at) VALUES(?,?,?,?,?)",
                     (digest_token(token), user["id"], csrf, now + SESSION_SECONDS, now))
        conn.execute("UPDATE app_users SET last_login_at=? WHERE id=?", (now, user["id"]))
        return {"token": token, "csrf_token": csrf, "user": {"id": user["id"], "email": user["email"], "role": role_of(user["role"])}}

    def sso_session(self, issuer: str, subject: str, email):
        """Open a session for a validated Keycloak identity.

        The identity is always resolved by issuer + subject. The verified e-mail is only
        used the first time, to link an existing, active Siesa account; no account or
        permission is ever created here.
        """
        # The transaction wraps any exception as DatabaseUnavailable, so a denial is
        # decided inside (returning None) and raised only after it closes.
        with self.db.transaction() as conn:
            session = self._sso_session(conn, issuer, subject, email)
        if session is None:
            raise AccessDenied("Tu cuenta de Avanzar no tiene acceso a Siesa. Solicita la autorizacion al administrador.")
        return session

    def _sso_session(self, conn, issuer, subject, email):
        link = conn.execute("SELECT user_id FROM user_identities WHERE issuer=? AND subject=?", (issuer, subject)).fetchone()
        if link:
            user = conn.execute("SELECT * FROM app_users WHERE id=?", (link["user_id"],)).fetchone()
        else:
            try:
                email = normalize_email(email or "")
            except ValueError:
                return None
            user = conn.execute("SELECT * FROM app_users WHERE email=?", (email,)).fetchone()
            if not user or not user["active"]:
                return None
            # One Keycloak identity per account: an e-mail reused by another
            # subject never takes over an account that is already linked.
            if conn.execute("SELECT 1 FROM user_identities WHERE issuer=? AND user_id=?", (issuer, user["id"])).fetchone():
                return None
            conn.execute("INSERT INTO user_identities(issuer,subject,user_id,created_at) VALUES(?,?,?,?)",
                         (issuer, subject, user["id"], int(time.time())))
        if not user or not user["active"]:
            return None
        return self._open_session(conn, user)

    def authorize_sso_user(self, email):
        """Authorize an Avanzar account (by its e-mail) without a local password."""
        email = normalize_email(email)
        if "@" not in email:
            raise ValueError("Use el correo de la cuenta Avanzar")
        with self.db.transaction() as conn:
            user = conn.execute("SELECT id FROM app_users WHERE email=?", (email,)).fetchone()
            if user:
                conn.execute("UPDATE app_users SET active=1 WHERE id=?", (user["id"],))
                return False
            # "!" is not a valid PBKDF2 hash, so this account can never use the password form.
            conn.execute("INSERT INTO app_users(id,email,password_hash,created_at,role) VALUES(?,?,?,?,?)",
                         (uuid4().hex, email, "!sso", int(time.time()), ACCOUNTING))
            return True

    def deactivate_user(self, email):
        email = normalize_email(email)
        with self.db.transaction() as conn:
            user = conn.execute("SELECT id FROM app_users WHERE email=?", (email,)).fetchone()
            if not user:
                raise ValueError("Usuario no encontrado")
            conn.execute("UPDATE app_users SET active=0 WHERE id=?", (user["id"],))
            conn.execute("DELETE FROM app_sessions WHERE user_id=?", (user["id"],))

    def session(self, cookie_header: str):
        try:
            cookie = SimpleCookie()
            cookie.load(cookie_header or "")
            token = cookie[COOKIE].value if COOKIE in cookie else ""
            if not re.fullmatch(r"[A-Za-z0-9_-]{40,64}", token):
                return None
        except Exception:
            return None
        with self.db.transaction() as conn:
            row = conn.execute("""SELECT s.token_hash,s.csrf_token,u.id,u.email,u.name,u.role,u.companies FROM app_sessions s
                JOIN app_users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires_at>? AND u.active=1""",
                (digest_token(token), int(time.time()))).fetchone()
        if not row:
            return None
        session = dict(row)
        session["role"] = role_of(session["role"])
        return session

    def logout(self, session):
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM app_sessions WHERE token_hash=?", (session["token_hash"],))

    @staticmethod
    def valid_csrf(session, token):
        return bool(session and isinstance(token, str) and hmac.compare_digest(session["csrf_token"], token))
