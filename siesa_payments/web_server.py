from __future__ import annotations

import argparse
import json
import mimetypes
import os
from http.cookies import SimpleCookie
from dataclasses import asdict, replace
from decimal import Decimal
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from . import __version__
from .config import MappingConfig, RuntimeConfig, load_env_file
from .flow import decide_flow
from .jobs import SendJobs
from .source import iter_payments
from .state import SyncState
from .sync import PaymentSyncService, SendCooldownError
from .validation import PaymentValidator
from .application import Application
from .auth import ADMIN, COOKIE, SESSION_SECONDS, can_open, can_send, company_list
from .database import DatabaseUnavailable
from .alegra import AlegraError
from .alegra_pagos import PagosError
from .siesa_hoja import SiesaHoja
import re
from .oidc import STATE_COOKIE, STATE_COOKIE_PATH, LOGIN_SECONDS, AccessDenied, OIDCError, frame_ancestors
from html import escape


ALEGRA_API = re.compile(r"^/api/alegra/(antiguo|lidera|alianza|prosperar|siesa)/([a-z/0-9]+)$")
ALEGRA_PAGE = re.compile(r"^(/alegra/(antiguo|lidera|alianza|prosperar)/(pagos|registrados|informe)|/siesa/alianza/beta)$")
# Activadores Make (mientras se migra): clave del activador -> empresa del permiso.
ACTIVATOR_COMPANY = {"alegra_antiguo": "antiguo", "alegra_lidera": "lidera", "alegra_alianza": "alianza", "alegra_prosperar": "prosperar"}
SIESA_READ = {"/api/history", "/api/status", "/api/sync/job", "/api/payments", "/api/preflight", "/api/audit"}
SIESA_WRITE = {"/api/sync/dry-run", "/api/sync/send"}

ROOT = Path(__file__).resolve().parent.parent
WEB_ROOT = ROOT / "web"
ACTIVATORS_FILE = ROOT / "config" / "siesa_activators.json"
SEND_JOBS = SendJobs()
APPLICATION: Application | None = None
REQUIRED_SEND_ENV = (
    "SIESA_F_CIA",
    "SIESA_ID_CO",
    "SIESA_ID_CAJA",
    "SIESA_ID_COBRADOR",
    "SIESA_ID_FE",
    "SIESA_ID_MEDIO_PAGO_CONSIGNACION",
    "SIESA_ID_BANCO",
    "SIESA_NRO_CUENTA",
    "SIESA_DOCTO_BANCO_CG",
)
CROSS_FIELD_ENV = (
    ("cross_document_type", "SIESA_TIPO_DOCTO_CRUCE"),
    ("cross_document_number", "SIESA_CONSEC_DOCTO_CRUCE"),
    ("cross_installment", "SIESA_NRO_CUOTA_CRUCE"),
    ("cross_co", "SIESA_ID_CO_CRUCE"),
    ("cross_un", "SIESA_ID_UN_CRUCE"),
    ("cross_branch", "SIESA_SUCURSAL_DOCTO_CRUCE"),
    ("cross_auxiliary", "SIESA_AUXILIAR_DOCTO_CRUCE"),
)


def _activator_config(activator: str) -> dict[str, Any]:
    key = activator.strip().lower()
    data = json.loads(ACTIVATORS_FILE.read_text(encoding="utf-8"))
    definition = data.get("activators", {}).get(key)
    if not isinstance(definition, dict) or not definition.get("csv_export_url"):
        raise ValueError(f"activador no configurado: {activator}")
    return {"key": key, **definition}


def _activator_file(path: Path, activator: str) -> Path:
    if activator == "alianza":
        return path
    return path.with_name(f"{path.stem}_{activator}{path.suffix}")


def _runtime_for_request(dry_run: bool, activator: str = "alianza") -> RuntimeConfig:
    load_env_file(ROOT / ".env", override=True)
    runtime = RuntimeConfig.from_env()
    definition = _activator_config(activator)
    return replace(
        runtime,
        dry_run=dry_run,
        input_csv=None,
        sheets_csv_url=str(definition["csv_export_url"]),
        state_file=_activator_file(runtime.state_file, str(definition["key"])),
        log_file=_activator_file(runtime.log_file, str(definition["key"])),
    )


def _redacted_runtime(runtime: RuntimeConfig, activator: str = "alianza") -> dict[str, Any]:
    definition = _activator_config(activator)
    missing_send_env = [name for name in REQUIRED_SEND_ENV if not os.getenv(name)]
    application_mode = _receipt_application_mode()
    missing_cross_env = (
        []
        if _uses_other_income_mode()
        else [env_name for _field_name, env_name in CROSS_FIELD_ENV if not os.getenv(env_name)]
    )
    cooldown = PaymentSyncService(runtime, MappingConfig.load(runtime.mapping_file)).send_cooldown_status()
    return {
        "version": __version__,
        "activator": {
            "key": definition["key"],
            "label": definition.get("label", definition["key"]),
            "sheet_name": definition.get("sheet_name", ""),
        },
        "environment": runtime.environment,
        "application_mode": application_mode,
        "dry_run": runtime.dry_run,
        "allow_send": runtime.allow_send,
        "send_cooldown_minutes": runtime.send_cooldown_minutes,
        "request_timeout_seconds": runtime.siesa_request_timeout_seconds,
        "source": "input_csv" if runtime.input_csv else "google_sheets_csv" if runtime.sheets_csv_url else "missing",
        "input_csv": runtime.input_csv,
        "sheets_csv_url_configured": bool(runtime.sheets_csv_url),
        "sheets_writeback_enabled": runtime.sheets_writeback_enabled,
        "sheets_writeback_configured": bool(runtime.sheets_webhook_url and runtime.sheets_webhook_token),
        "mapping_file": str(runtime.mapping_file),
        "hub_base_url": runtime.hub_base_url,
        "connector_url_configured": bool(runtime.siesa_connector_url),
        "connector_id": runtime.hub_connector_id,
        "operation": runtime.hub_operation,
        "id_compania_configured": bool(runtime.siesa_id_compania),
        "id_ecosistema_configured": bool(runtime.siesa_id_ecosistema),
        "connikey_configured": bool(runtime.siesa_connikey),
        "connitoken_configured": bool(runtime.siesa_connitoken),
        "client_id_configured": bool(runtime.siesa_client_id),
        "client_secret_configured": bool(runtime.siesa_client_secret),
        "missing_send_env": missing_send_env,
        "cross_fallback_configured": not missing_cross_env,
        "missing_cross_env": missing_cross_env,
        "ready_to_send": bool(
            runtime.siesa_connector_url
            and runtime.siesa_connikey
            and runtime.siesa_connitoken
            and runtime.siesa_id_compania
            and not missing_send_env
        ),
        "send_unlocked": bool(runtime.allow_send),
        "cooldown": cooldown,
        "can_send_now": bool(runtime.allow_send and not cooldown["cooldown_active"]),
    }


def _receipt_application_mode() -> str:
    value = os.getenv("SIESA_RECIBO_FLUJO") or os.getenv("SIESA_RECEIPT_MODE") or "cartera"
    return value.strip().lower().replace(" ", "_")


def _uses_other_income_mode() -> bool:
    return _receipt_application_mode() in {
        "otros_ingresos",
        "otro_ingreso",
        "anticipo",
        "anticipo_por_identificar",
    }


def _cross_status(payment: Any) -> tuple[bool, str]:
    if _uses_other_income_mode():
        return True, "otros_ingresos"

    sheet_count = 0
    env_count = 0
    for field_name, env_name in CROSS_FIELD_ENV:
        if getattr(payment, field_name):
            sheet_count += 1
        elif os.getenv(env_name):
            env_count += 1
        else:
            return False, "missing"
    if sheet_count == len(CROSS_FIELD_ENV):
        return True, "sheet"
    if env_count == len(CROSS_FIELD_ENV):
        return True, "env"
    return True, "mixed"


def _siesa_cross_document(payment: Any) -> str:
    if _uses_other_income_mode():
        auxiliary = os.getenv("SIESA_AUXILIAR_OTRO_ING", "28050505")
        return f"Otro ingreso {auxiliary}"

    document_type = payment.cross_document_type
    number = payment.cross_document_number
    installment = payment.cross_installment
    if not number:
        return payment.cross_document
    return "-".join(part for part in [document_type, number, installment] if part)


def _siesa_cross_auxiliary(payment: Any) -> str:
    if _uses_other_income_mode():
        return os.getenv("SIESA_AUXILIAR_OTRO_ING", "28050505")

    return payment.cross_auxiliary or os.getenv("SIESA_AUXILIAR_DOCTO_CRUCE", "")


def inspect_rows(limit: int | None = None, activator: str = "alianza") -> dict[str, Any]:
    runtime = _runtime_for_request(dry_run=True, activator=activator)
    mapping = MappingConfig.load(runtime.mapping_file)
    validator = PaymentValidator(mapping.required_transaction_type)
    state = SyncState(runtime.state_file)
    rows = []
    for payment in iter_payments(runtime.input_csv, runtime.sheets_csv_url, mapping):
        issues = validator.validate(payment)
        flow = decide_flow(payment)
        flow_key = "otros_ingresos_28050505" if _uses_other_income_mode() else flow.key
        cross_ready, cross_source = _cross_status(payment)
        key = payment.idempotency_key()
        duplicate_of = payment.duplicate_of
        already_sent = state.contains(key)
        unconfirmed = bool(state.get("uncertain_receipts", {}).get(key))
        row_issues = [asdict(issue) for issue in issues]
        if not cross_ready:
            row_issues.append(
                {
                    "row": payment.source_row,
                    "field": "cross_document",
                    "message": "faltan datos del documento aplicado",
                }
            )
        rows.append(
            {
                "source_row": payment.source_row,
                "flow": flow_key,
                "identity_number": payment.identity_number,
                "cross_document": _siesa_cross_document(payment),
                "sheet_cross_document": payment.cross_document,
                "cross_auxiliary": _siesa_cross_auxiliary(payment),
                "cross_ready": cross_ready,
                "cross_source": cross_source,
                "customer": " ".join(part for part in [payment.first_name, payment.last_name] if part).strip()
                or payment.contact,
                "payment_date": payment.payment_date.isoformat(),
                "method": payment.payment_method,
                "amount": str(payment.amount),
                "note": payment.note,
                "duplicate_of": duplicate_of,
                "possible_duplicate": duplicate_of is not None,
                "already_sent": already_sent,
                "unconfirmed": unconfirmed,
                "valid": not issues,
                "ready": not issues and cross_ready and not already_sent and not unconfirmed,
                "issues": row_issues,
            }
        )
        if limit is not None and len(rows) >= limit:
            break
    return {"runtime": _redacted_runtime(runtime, activator), "count": len(rows), "rows": rows}


def preflight(limit: int | None = None, activator: str = "alianza") -> dict[str, Any]:
    inspected = inspect_rows(limit=limit, activator=activator)
    rows = inspected["rows"]
    total_amount = Decimal("0")
    ready_rows = []
    invalid_rows = []
    missing_cross_rows = []
    for row in rows:
        if row["ready"]:
            ready_rows.append(row["source_row"])
            total_amount += Decimal(row["amount"])
        elif not row["valid"] or not row["cross_ready"] or row["unconfirmed"]:
            invalid_rows.append(row["source_row"])
        if not row["cross_ready"]:
            missing_cross_rows.append(row["source_row"])

    runtime = inspected["runtime"]
    return {
        **inspected,
        "preflight": {
            "ready": bool(runtime["ready_to_send"] and rows and not invalid_rows),
            "send_unlocked": runtime["send_unlocked"],
            "rows_checked": len(rows),
            "ready_rows": len(ready_rows),
            "already_sent_rows": [row["source_row"] for row in rows if row["already_sent"]],
            "duplicate_rows": [row["source_row"] for row in rows if row["duplicate_of"]],
            "invalid_rows": invalid_rows,
            "missing_cross_rows": missing_cross_rows,
            "total_ready_amount": str(total_amount),
            "next_step": (
                "activar SIESA_ALLOW_SEND=true solo durante la ventana controlada"
                if runtime["ready_to_send"] and rows and not invalid_rows and not runtime["send_unlocked"]
                else "corregir configuracion o filas antes de enviar"
            ),
        },
    }


def _audit_events(
    limit: int = 25, event_type: str | None = None, activator: str = "alianza"
) -> list[dict[str, Any]]:
    runtime = _runtime_for_request(dry_run=True, activator=activator)
    path = runtime.log_file
    if not path.exists():
        return []

    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        status = event.get("status")
        if event_type and status != event_type:
            continue
        events.append(
            {
                "status": status,
                "timestamp": event.get("timestamp"),
                "source_row": event.get("source_row"),
                "identity_number": event.get("identity_number"),
                "amount": event.get("amount"),
                "payment_date": event.get("payment_date"),
                "siesa_status_code": event.get("siesa_status_code"),
                "siesa_response": event.get("siesa_response"),
                "possible_duplicate": event.get("possible_duplicate", False),
                "duplicate_of": event.get("duplicate_of"),
                "message": event.get("message"),
            }
        )
    return events[-limit:]


def run_sync(send: bool, source_row: int | None = None, activator: str = "alianza",
             on_progress: Callable[[dict[str, Any]], None] | None = None,
             runtime: RuntimeConfig | None = None) -> dict[str, Any]:
    runtime = runtime or _runtime_for_request(dry_run=not send, activator=activator)
    if send and not runtime.allow_send:
        raise PermissionError("envio bloqueado: configure SIESA_ALLOW_SEND=true para crear recibos")
    mapping = MappingConfig.load(runtime.mapping_file)
    result = PaymentSyncService(runtime, mapping).sync(
        dry_run=not send,
        source_rows={source_row} if source_row is not None else None,
        on_progress=on_progress,
    )
    return {
        "runtime": _redacted_runtime(runtime, activator),
        "mode": "send" if send else "dry_run",
        "source_row": source_row,
        "result": asdict(result),
    }


def start_send(source_row: int | None = None, activator: str = "alianza") -> dict[str, Any]:
    runtime = _runtime_for_request(dry_run=False, activator=activator)
    if not runtime.allow_send:
        raise PermissionError("envio bloqueado: configure SIESA_ALLOW_SEND=true para crear recibos")
    return SEND_JOBS.start(
        runtime.state_file, activator,
        lambda progress: run_sync(True, source_row, activator, on_progress=progress, runtime=runtime),
    )


def _source_row_from_query(parsed: Any) -> int | None:
    value = parse_qs(parsed.query).get("source_row", [None])[0]
    if value is None:
        return None
    source_row = int(value)
    if source_row < 2:
        raise ValueError("source_row debe ser una fila de datos (2 o mayor)")
    return source_row


def _optional_limit(params: dict[str, list[str]]) -> int | None:
    """Return a positive explicit limit, or no limit when it is omitted."""
    raw_value = params.get("limit", [None])[0]
    if raw_value is None or raw_value.strip().lower() in {"", "0", "all"}:
        return None
    limit = int(raw_value)
    if limit < 1:
        raise ValueError("limit debe ser un entero positivo, 0 o all")
    return limit


def _activator_from_query(parsed: Any) -> str:
    return parse_qs(parsed.query).get("activator", ["alianza"])[0]


class AppHandler(BaseHTTPRequestHandler):
    def _app(self) -> Application:
        if APPLICATION is None:
            raise DatabaseUnavailable("La aplicacion aun no esta preparada")
        return APPLICATION

    def _redirect(self, target, cookies=()):
        self.send_response(HTTPStatus.SEE_OTHER.value)
        self.send_header("Location", target)
        self.send_header("Cache-Control", "no-store")
        for cookie in cookies:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _same_origin(self):
        origin = urlparse(self.headers.get("Origin", ""))
        return origin.scheme in {"http", "https"} and origin.netloc.lower() == self.headers.get("Host", "").lower()

    def _require_user(self, parsed, *, write=False):
        session = self._app().auth.session(self.headers.get("Cookie", ""))
        if not session:
            if parsed.path.startswith("/api/"):
                self._json({"ok": False, "error": "Debes iniciar sesion"}, status=HTTPStatus.UNAUTHORIZED)
            else:
                from urllib.parse import urlencode
                allowed = {"/inicio", "/resumen", "/resultados", "/pagos", "/integracion", "/historico", "/alegra", "/configuracion", "/usuarios"}
                target = parsed.path if parsed.path in allowed or ALEGRA_PAGE.match(parsed.path) else "/inicio"
                self._redirect("/login?" + urlencode({"next": target}))
            return None
        if write and (not self._same_origin() or not self._app().auth.valid_csrf(session, self.headers.get("X-CSRF-Token", ""))):
            self._json({"ok": False, "error": "Solicitud no autorizada; recarga la pagina"}, status=HTTPStatus.FORBIDDEN)
            return None
        return session

    def _is_admin(self, session):
        """Only administrators manage users; the answer is the same for every other account."""
        if session.get("role") == ADMIN:
            return True
        self._json({"ok": False, "error": "Solo un administrador puede gestionar usuarios"}, status=HTTPStatus.FORBIDDEN)
        return False

    def _forbid(self, message="No tienes permiso para esta acción"):
        self._json({"ok": False, "error": message}, status=HTTPStatus.FORBIDDEN)

    def _hoja(self, company):
        """La hoja de cada empresa Alegra o la de «Subir pagos Beta» de Siesa Alianza («siesa»)."""
        app = self._app()
        if company != "siesa":
            return app.pagos
        if getattr(app, "siesa_hoja", None) is None:
            app.siesa_hoja = SiesaHoja(app.db, app.pagos, runtime_factory=lambda send: _runtime_for_request(dry_run=not send))
        return app.siesa_hoja

    def _alegra_get(self, session, company, action, parsed):
        """GET del módulo de pagos Alegra; True si la ruta existe."""
        pagos = self._hoja(company)
        params = {key: values[0] for key, values in parse_qs(parsed.query).items()}
        company_access = "siesa_alianza" if company == "siesa" else company
        if not can_open(session, company_access):
            self._forbid("No tienes acceso a esta empresa")
            return True
        if action == "filas":
            self._json({"ok": True, **pagos.drafts(company), "can_send": can_send(session, company_access)})
        elif action == "catalogos":
            self._json({"ok": True, **pagos.catalogs(company)})
        elif action == "envio":
            self._json({"ok": True, "job": pagos.job(company)})
        elif action == "plantilla":
            self._json({"ok": True, **pagos.template(company)})
        elif action == "catalogos/estado":
            self._json({"ok": True, "job": pagos.catalog_job(company)})
        elif action == "registrados":
            self._json({"ok": True, **pagos.registered(company, params)})
        elif action.startswith("registrados/") and re.fullmatch(r"registrados/[a-f0-9]{32}", action):
            self._json({"ok": True, "pago": pagos.registered_detail(company, action.split("/")[1])})
        elif action == "informe":
            self._json({"ok": True, **pagos.report(company, params)})
        elif action == "conexion":
            if not can_send(session, company_access):
                self._forbid()
            else:
                self._json({"ok": True, **pagos.check_connection(company)})
        else:
            return False
        return True

    def _alegra_post(self, session, company, action):
        pagos, user = self._hoja(company), session["email"]
        company_access = "siesa_alianza" if company == "siesa" else company
        if not can_open(session, company_access):
            self._forbid("No tienes acceso a esta empresa")
            return True
        sender_only = {"enviar", "catalogos", "catalogos/importar", "catalogos/alegra", "filas/revision"}
        if action in sender_only and not can_send(session, company_access):
            self._forbid("Solo contabilidad o un administrador pueden hacer esto")
            return True
        if action == "enviar":
            self._json({"ok": True, "job": pagos.start_send(company, user)}, status=HTTPStatus.ACCEPTED)
            return True
        if action == "catalogos/importar":
            self._json({"ok": True, "counts": pagos.import_catalogs(company, user)})
            return True
        if action == "catalogos/alegra":
            self._json({"ok": True, "counts": pagos.import_from_alegra(company, user)}, status=HTTPStatus.ACCEPTED)
            return True
        data = self._json_body(3_000_000 if action == "filas/importar" else 2_000_000 if action == "filas"
                               else 200_000 if action == "filas/orden" else 4096)
        if data is None:
            return True
        if action == "filas":
            self._json({"ok": True, **pagos.save_drafts(company, data.get("rows"), user)})
        elif action == "filas/importar":
            self._json({"ok": True, **pagos.parse_import(company, data.get("name", ""), data.get("content", ""), user)})
        elif action == "filas/orden":
            self._json({"ok": True, **pagos.reorder_drafts(company, data.get("ids"), user)})
        elif action == "filas/eliminar":
            self._json({"ok": True, **pagos.delete_draft(company, str(data.get("id", "")), user)})
        elif action == "filas/revision":
            self._json({"ok": True, **pagos.resolve_review(company, str(data.get("id", "")), data.get("action"), user,
                                                             data.get("alegra_id", ""))})
        elif action == "catalogos":
            entry = pagos.add_catalog_entry(company, data.get("kind", "concepto"), data.get("name"), data.get("id"), user)
            self._json({"ok": True, "entry": entry}, status=HTTPStatus.CREATED)
        else:
            return False
        return True

    def _update_access(self, session):
        if not self._is_admin(session):
            return
        data = self._json_body(2048)
        if data is None:
            return
        try:
            result = self._app().auth.update_access(str(data.get("id", "")), data.get("role"), data.get("companies"),
                                                    actor_id=session["id"])
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        self._json({"ok": True, **result})

    def _json_body(self, limit):
        """JSON object of a same-origin request (already checked by _require_user), or None."""
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= limit or self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                raise ValueError()
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError()
            return data
        except (ValueError, UnicodeError):
            self._json({"ok": False, "error": "Solicitud no válida"}, status=HTTPStatus.BAD_REQUEST)
            return None

    def _create_user(self, session):
        if not self._is_admin(session):
            return
        data = self._json_body(1024)
        if data is None:
            return
        email, name, password = data.get("email"), data.get("name"), data.get("password")
        role = data.get("role", "contabilidad")
        if not all(isinstance(value, str) for value in (email, name, password, role)):
            self._json({"ok": False, "error": "Solicitud no válida"}, status=HTTPStatus.BAD_REQUEST)
            return
        try:
            user = self._app().auth.add_user(email, password, role, name=name, companies=data.get("companies", "*"))
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
            return
        if user is None:
            self._json({"ok": False, "error": "Ese correo ya tiene una cuenta en Siesa"}, status=HTTPStatus.CONFLICT)
            return
        self._json({"ok": True, "user": user}, status=HTTPStatus.CREATED)

    def _login(self):
        if not self._same_origin() or self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            self._json({"ok": False, "error": "Solicitud no autorizada"}, status=HTTPStatus.FORBIDDEN)
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= 8192:
                raise ValueError()
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError()
        except (ValueError, UnicodeError):
            self._json({"ok": False, "error": "Datos de acceso no validos"}, status=HTTPStatus.BAD_REQUEST)
            return
        auth = self._app().auth
        result = auth.login(data.get("email", ""), data.get("password", ""))
        if not result:
            self._json({"ok": False, "error": "Usuario o contraseña incorrectos. Si agotaste los intentos, espera 15 minutos."}, status=HTTPStatus.UNAUTHORIZED)
            return
        previous = auth.session(self.headers.get("Cookie", ""))
        if previous:
            auth.logout(previous)
        self._json({"ok": True, "user": result["user"], "csrf_token": result["csrf_token"]},
                   headers={"Set-Cookie": self._session_cookie(result["token"], SESSION_SECONDS)})

    def _session_cookie(self, token, max_age, name=COOKIE, path="/"):
        cookie = SimpleCookie()
        cookie[name] = token
        cookie[name]["path"] = path
        cookie[name]["httponly"] = True
        # Lax works inside the portal iframe: portal and Siesa share avanzarsoluciones.com (same site).
        cookie[name]["samesite"] = "Lax"
        cookie[name]["max-age"] = max_age
        if os.getenv("SIESA_ENV", "qa").lower() in {"prod", "production"}:
            cookie[name]["secure"] = True
        return cookie.output(header="").strip()

    def _sso_page(self, status, title, message):
        body = (f'<!doctype html><html lang="es"><head><meta charset="utf-8">'
                f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(title)}</title>'
                f'<link rel="stylesheet" href="/styles.css"></head><body class="app-ui"><main class="acceso">'
                f'<section class="acceso__tarjeta"><h1 class="bloque__titulo">{escape(title)}</h1>'
                f'<p class="bloque__sub">{escape(message)}</p>'
                f'<p class="login-help"><a href="/login">Volver al inicio de sesion</a></p></section></main></body></html>').encode()
        self.send_response(status.value)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", self._csp())
        self.send_header("Set-Cookie", self._session_cookie("", 0, STATE_COOKIE, STATE_COOKIE_PATH))
        self.end_headers()
        self.wfile.write(body)

    def _portal_logout(self):
        """Local logout for the Avanzar Services global sign-out (integration guide, step 5).

        GET without CSRF on purpose: the portal loads this URL in a hidden iframe,
        where no session-bound token is available, so it must work with only the
        cookie and respond the same when there is no session. It deletes only the
        local session; closing Keycloak's is the portal's job (no redirect here).
        """
        auth = self._app().auth
        session = auth.session(self.headers.get("Cookie", ""))
        if session:
            auth.logout(session)
        body = ('<!doctype html><html lang="es"><head><meta charset="utf-8"><title>Sesion cerrada</title></head>'
                '<body><p>La sesion de Siesa quedo cerrada.</p></body></html>').encode()
        self.send_response(HTTPStatus.OK.value)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", self._csp())
        self.send_header("Set-Cookie", self._session_cookie("", 0))
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _csp():
        return ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
                f"frame-ancestors {frame_ancestors()}; base-uri 'self'; form-action 'self'")

    def _sso_begin(self, destination):
        sso = self._app().sso
        if sso is None or (destination == "portal" and not sso.config.portal_return_url):
            self._sso_page(HTTPStatus.NOT_FOUND, "Ingreso con Avanzar no disponible",
                           "El inicio de sesion con Avanzar Services aun no esta configurado.")
            return
        try:
            url, browser = sso.begin(destination)
        except OIDCError as exc:
            self._sso_page(HTTPStatus.BAD_GATEWAY, "No fue posible iniciar sesion", str(exc))
            return
        self._redirect(url, [self._session_cookie(browser, LOGIN_SECONDS, STATE_COOKIE, STATE_COOKIE_PATH)])

    def _sso_callback(self, parsed):
        sso = self._app().sso
        if sso is None:
            self._sso_page(HTTPStatus.NOT_FOUND, "Ingreso con Avanzar no disponible",
                           "El inicio de sesion con Avanzar Services aun no esta configurado.")
            return
        try:
            result, destination = sso.complete(parse_qs(parsed.query), self.headers.get("Cookie", ""))
        except AccessDenied as exc:
            self._sso_page(HTTPStatus.FORBIDDEN, "Acceso denegado", str(exc))
            return
        except OIDCError as exc:
            self._sso_page(HTTPStatus.BAD_REQUEST, "No fue posible iniciar sesion", str(exc))
            return
        auth = self._app().auth
        previous = auth.session(self.headers.get("Cookie", ""))
        if previous:
            auth.logout(previous)
        self._redirect(sso.destination_url(destination), [
            self._session_cookie(result["token"], SESSION_SECONDS),
            self._session_cookie("", 0, STATE_COOKIE, STATE_COOKIE_PATH),
        ])

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        try:
            activator = _activator_from_query(parsed)
            if parsed.path == "/health":
                if APPLICATION is not None:
                    APPLICATION.db.ping()
                self._json({"ok": True, "service": "activadores-siesa", "version": __version__})
                return
            if parsed.path == "/portal/login":
                self._sso_begin("portal")
                return
            if parsed.path == "/auth/sso":
                self._sso_begin("siesa")
                return
            if parsed.path == "/auth/callback":
                self._sso_callback(parsed)
                return
            if parsed.path == "/api/auth/options":
                self._json({"ok": True, "sso": self._app().sso is not None})
                return
            if parsed.path == "/logout":
                self._portal_logout()
                return
            public = {"/login", "/login.html", "/login.js", "/styles.css", "/logo_avanzar_mark.svg", "/assets/avanzar-logo-color.svg"}
            if parsed.path in public:
                self._static("/login.html" if parsed.path == "/login" else parsed.path)
                return
            session = self._require_user(parsed)
            if not session:
                return
            if parsed.path == "/api/auth/me":
                self._json({"ok": True, "user": {"id": session["id"], "email": session["email"], "name": session.get("name") or "",
                            "role": session["role"], "companies": company_list(session.get("companies")) if session["role"] != ADMIN
                            else company_list("*")}, "csrf_token": session["csrf_token"]})
                return
            if parsed.path == "/api/users":
                if self._is_admin(session):
                    self._json({"ok": True, "users": self._app().auth.list_users()})
                return
            if parsed.path == "/usuarios" and session["role"] != ADMIN:
                self._redirect("/resumen")
                return
            if parsed.path == "/api/alegra/inicio":
                keys = [key for key in ("antiguo", "lidera", "alianza", "prosperar") if can_open(session, key)]
                self._json({"ok": True, "companies": self._app().pagos.overview(keys), "siesa": can_open(session, "siesa_alianza")})
                return
            match = ALEGRA_API.match(parsed.path)
            if match and self._alegra_get(session, match.group(1), match.group(2), parsed):
                return
            if parsed.path in SIESA_READ and not can_open(session, "siesa_alianza"):
                self._forbid("No tienes acceso a Siesa")
                return
            if parsed.path == "/api/alegra/status":
                self._json(self._app().alegra.status())
                return
            if parsed.path == "/api/history":
                params = parse_qs(parsed.query)
                source = params.get("source", ["all"])[0]
                if source != "all":
                    _activator_config(source)
                result = self._app().ledger.query(activator=None if source == "all" else source, page=int(params.get("page", ["1"])[0]),
                    search=params.get("search", [""])[0], status=params.get("status", [""])[0],
                    duplicate_only=params.get("duplicates", ["0"])[0] == "1")
                self._json({"ok": True, **result, "last_synced_at": self._app().archive.last_success, "sync_error": self._app().archive.error})
                return
            if parsed.path == "/api/status":
                self._json({"ok": True, "runtime": _redacted_runtime(_runtime_for_request(dry_run=True, activator=activator), activator)})
                return
            if parsed.path == "/api/sync/job":
                runtime = _runtime_for_request(dry_run=True, activator=activator)
                self._json({"ok": True, "job": SEND_JOBS.status(runtime.state_file)})
                return
            if parsed.path == "/api/payments":
                params = parse_qs(parsed.query)
                limit = _optional_limit(params)
                self._json({"ok": True, **inspect_rows(limit=limit, activator=activator)})
                return
            if parsed.path == "/api/preflight":
                params = parse_qs(parsed.query)
                limit = _optional_limit(params)
                self._json({"ok": True, **preflight(limit=limit, activator=activator)})
                return
            if parsed.path == "/api/audit":
                params = parse_qs(parsed.query)
                limit = int(params.get("limit", ["25"])[0])
                event_type = params.get("event", [None])[0]
                self._json({"ok": True, "events": _audit_events(limit=limit, event_type=event_type, activator=activator)})
                return
            self._static(parsed.path)
        except DatabaseUnavailable:
            self._json({"ok": False, "error": "La base de datos no esta disponible. Intenta nuevamente."}, status=HTTPStatus.SERVICE_UNAVAILABLE)
        except PagosError as exc:
            self._json({"ok": False, "error": str(exc)}, status=HTTPStatus(exc.status))
        except ValueError as exc:
            self._json({"ok": False, "error": str(exc)}, status=HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/auth/login":
                self._login()
                return
            session = self._require_user(parsed, write=True)
            if not session:
                return
            if parsed.path == "/api/auth/logout":
                self._app().auth.logout(session)
                self._json({"ok": True}, headers={"Set-Cookie": self._session_cookie("", 0)})
                return
            if parsed.path == "/api/users":
                self._create_user(session)
                return
            if parsed.path == "/api/users/acceso":
                self._update_access(session)
                return
            match = ALEGRA_API.match(parsed.path)
            if match and self._alegra_post(session, match.group(1), match.group(2)):
                return
            if parsed.path in SIESA_WRITE and not can_send(session, "siesa_alianza"):
                self._forbid("Solo contabilidad o un administrador pueden enviar a Siesa")
                return
            if parsed.path == "/api/alegra/activate":
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 1 <= size <= 2048:
                        raise ValueError()
                    if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
                        raise ValueError()
                    payload = json.loads(self.rfile.read(size))
                except (ValueError, UnicodeError):
                    self._json({"ok": False, "error": "Solicitud no válida"}, status=HTTPStatus.BAD_REQUEST)
                    return
                company = ACTIVATOR_COMPANY.get(payload.get("tipo")) if isinstance(payload, dict) else None
                if company and not can_send(session, company):
                    self._forbid("Solo contabilidad o un administrador pueden ejecutar este activador")
                    return
                self._json(self._app().alegra.activate(payload))
                return
            activator = _activator_from_query(parsed)
            source_row = _source_row_from_query(parsed)
            if parsed.path == "/api/sync/dry-run":
                self._json({"ok": True, **run_sync(send=False, source_row=source_row, activator=activator)})
                return
            if parsed.path == "/api/sync/send":
                self._json({"ok": True, "job": start_send(source_row=source_row, activator=activator)},
                           status=HTTPStatus.ACCEPTED)
                return
            self._json({"ok": False, "error": "endpoint no encontrado"}, status=HTTPStatus.NOT_FOUND)
        except DatabaseUnavailable:
            self._json({"ok": False, "error": "La base de datos no esta disponible. Intenta nuevamente."}, status=HTTPStatus.SERVICE_UNAVAILABLE)
        except PagosError as exc:
            self._json({"ok": False, "error": str(exc)}, status=HTTPStatus(exc.status))
        except AlegraError as exc:
            self._json({"ok": False, "status": "bloqueado" if exc.status == 429 else "error",
                        "error": str(exc), "retry_after_seconds": exc.remaining}, status=HTTPStatus(exc.status))
        except SendCooldownError as exc:
            self._json(
                {
                    "ok": False,
                    "error": str(exc),
                    "retry_after_seconds": exc.retry_after_seconds,
                },
                status=HTTPStatus.TOO_MANY_REQUESTS,
            )
        except Exception as exc:
            self._json({"ok": False, "error": str(exc)}, status=HTTPStatus.INTERNAL_SERVER_ERROR)

    def _json(self, data: dict[str, Any], status: HTTPStatus = HTTPStatus.OK, headers=None) -> None:
        body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status.value)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _static(self, path: str) -> None:
        page_paths = {"", "/", "/inicio", "/resumen", "/resultados", "/pagos", "/integracion", "/historico", "/alegra", "/configuracion", "/usuarios"}
        relative = "index.html" if path in page_paths or ALEGRA_PAGE.match(path) else path.lstrip("/")
        target = (WEB_ROOT / relative).resolve()
        if WEB_ROOT not in target.parents and target != WEB_ROOT:
            self.send_error(HTTPStatus.FORBIDDEN.value)
            return
        if not target.exists() or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND.value)
            return
        content_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
        body = target.read_bytes()
        self.send_response(HTTPStatus.OK.value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        if target.suffix == ".html":
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header("Content-Security-Policy", self._csp())
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        return


def main(argv: list[str] | None = None) -> int:
    global APPLICATION
    parser = argparse.ArgumentParser(description="Servidor local para la visual de Activadores Siesa.")
    parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "4182")))
    args = parser.parse_args(argv)

    load_env_file(ROOT / ".env", override=True)
    APPLICATION = Application(ROOT)
    server = ThreadingHTTPServer((args.host, args.port), AppHandler)
    print(f"Activadores Siesa: http://{args.host}:{args.port}/")
    server.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
