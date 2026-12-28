"""Módulo de pagos Alegra: reemplaza las hojas «ALEGRA - …» y los escenarios Make.

Las filas se digitan en la aplicación (como en la hoja), se validan contra los catálogos
de cada empresa y se envían a la API de Alegra con el mismo cuerpo que usaba Make.
Lo que Alegra confirma sale de «Subir pagos» y queda en «Pagos registrados» con su
trazabilidad (quién digitó, quién envió, qué se envió y qué respondió Alegra).
"""
from __future__ import annotations

import base64
import csv
import io
import json
import logging
import os
import re
import threading
import time
import unicodedata
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from siesa_payments import hoja_excel

CONFIG_FILE = Path(__file__).resolve().parent.parent / "config" / "alegra_empresas.json"
API_URL = "https://api.alegra.com/api/v1/"
PAGE_SIZE = 50
MAX_ROWS = 1000
SYNC_EVERY = 600  # segundos entre consultas automáticas de cuentas y conceptos
AUTO_USER = "automatico"
LOGGER = logging.getLogger(__name__)

# Columnas de la hoja, en el mismo orden (A:K y el bloque para crear contactos M:V).
FIELDS = (
    ("cuenta_bancaria", "Cuenta bancaria"), ("fecha", "Fecha"), ("contacto", "Contacto"),
    ("tipo", "Tipo de transacción"), ("metodo", "Método de pago"), ("centro_costos", "Centro de costos"),
    ("concepto", "Concepto"), ("cantidad", "Cantidad"), ("valor", "Valor"), ("nota", "Nota"),
    ("observaciones", "Observaciones"), ("cliente", "Cliente"), ("tipo_contacto", "Tipo"),
    ("tipo_identificacion", "Tipo de identificación"), ("numero_identificacion", "Número de identificación"),
    ("nombre", "Nombre"), ("apellido", "Apellido"), ("tipo_persona", "Tipo de persona (solo NIT)"),
    ("responsabilidad", "Responsabilidad tributaria (solo NIT)"), ("municipio", "Municipio / Departamento"),
    ("direccion", "Dirección"),
)
FIELD_KEYS = tuple(key for key, _ in FIELDS)
TYPES = {"Ingreso": "in", "Egreso": "out"}
# Mismo mapa de Make (incluye la grafía «Consinación» de las hojas).
METHODS = {"Efectivo": "cash", "Consinación": "check", "Transferencia": "transfer", "Cheque": "deposit",
           "tarjeta de crédito": "credit-card", "tarjeta de débito": "debit-card"}
CONTACT_TYPES = {"Cliente": "client", "Proveedor": "provider", "Cliente / Proveedor": "client,provider"}
ID_TYPES = {"CC - Cédula de ciudadanía": "CC", "NIT - Número de identificación tributaria": "NIT"}
PERSON_TYPES = ("Persona natural", "Persona jurídica")
REGIMES = {"Responsable de IVA": "COMMON_REGIME", "No responsable de IVA": "SIMPLIFIED_REGIME",
           "Impuesto Nacional al Consumo - INC": "NATIONAL_CONSUMPTION_TAX",
           "No responsable de INC": "NOT_REPONSIBLE_FOR_CONSUMPTION",
           "Responsable de IVA e INC": "INC_IVA_RESPONSIBLE", "Régimen especial": "SPECIAL_REGIME"}
KINDS = {"cuenta_bancaria": "Cuenta bancaria", "centro_costos": "Centro de costos", "concepto": "Concepto",
         "contacto": "Contacto", "municipio": "Municipio / Departamento"}
# Encabezados de la pestaña «ID» de cada hoja (en Antiguo los contactos activos están en «CLIENTE ACTIVOS»).
CATALOG_HEADERS = {"cuenta_bancaria": ("cuenta bancaria",), "centro_costos": ("centro de costos",),
                   "concepto": ("concepto",), "contacto": ("name", "contacto(contacts)", "cliente activos"),
                   "municipio": ("municipio / departamento",)}
MONTHS = ("Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic")


class PagosError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


class AlegraApiError(Exception):
    """Alegra rechazó la solicitud (definitive=True) o no se pudo confirmar su resultado."""

    def __init__(self, message, *, definitive, status=0, body=None):
        super().__init__(message)
        self.definitive, self.status, self.body = definitive, status, body


def load_companies(path=CONFIG_FILE):
    return json.loads(Path(path).read_text(encoding="utf-8"))["empresas"]


# ---------------------------------------------------------------- valores

def parse_amount(value):
    """Valor en pesos: acepta 150000, 150.000, $ 1.250.000,50 o 1250000.5."""
    text = re.sub(r"[\s$]", "", str(value or ""))
    if not text:
        return None
    if "," in text:
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", text):
        text = text.replace(".", "")
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount > 0 and amount == amount.quantize(Decimal("0.01")) else None


def parse_date(value):
    """Fecha ISO (AAAA-MM-DD); también acepta DD/MM/AAAA como en la hoja."""
    text = str(value or "").strip()
    for pattern in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    return None


def number(value: Decimal):
    return int(value) if value == value.to_integral_value() else float(value)


def money(value: Decimal) -> str:
    return format(value.quantize(Decimal("0.01")).normalize(), "f")


# ---------------------------------------------------------------- catálogos de la hoja

def parse_catalog_csv(text):
    """Catálogos de la pestaña «ID»: {kind: [(nombre, id)]}. Municipio no tiene id."""
    rows = list(csv.reader(io.StringIO(text)))
    result = {kind: [] for kind in KINDS}
    for kind, headers in CATALOG_HEADERS.items():
        found = None
        for index, row in enumerate(rows[:4]):
            for column, cell in enumerate(row):
                if cell.strip().lower() in headers:
                    found = (index, column)
                    break
            if found:
                break
        if not found:
            continue
        start, column = found
        seen = set()
        for row in rows[start + 1:]:
            name = " ".join(row[column].split()) if column < len(row) else ""
            if not name or name == "0":
                continue
            if kind == "municipio":
                if name not in seen:
                    seen.add(name)
                    result[kind].append((name, name))
                continue
            raw = row[column + 1].strip() if column + 1 < len(row) else ""
            try:
                external = str(int(Decimal(raw.replace(",", "."))))
            except (InvalidOperation, ValueError):
                continue
            if external in seen or external == "0":
                continue
            seen.add(external)
            result[kind].append((name, external))
    return result


def fetch_sheet_csv(spreadsheet_id, gid):
    url = f"https://docs.google.com/spreadsheets/d/{spreadsheet_id}/export?format=csv&gid={gid}"
    with urlopen(Request(url, headers={"User-Agent": "siesa-integracion"}), timeout=60) as response:
        return response.read().decode("utf-8")


# ---------------------------------------------------------------- API de Alegra

def is_jwt(token):
    return token.count(".") == 2 and token.startswith("eyJ")


def clean_secret(value, name=""):
    """Quita lo que suele colarse al pegar el valor: espacios, saltos, comillas, «Bearer» o «NOMBRE=»."""
    value = (value or "").strip()
    if name and value.startswith(name + "="):
        value = value[len(name) + 1:].strip()
    value = value.strip("\"'“”‘’ ")
    if value.lower().startswith("bearer "):
        value = value[7:]
    return "".join(value.split())


class AlegraApi:
    """Cliente de la API v1. Acepta el token de Alegra de tipo JWT (Bearer, ya incluye la cuenta)
    o el token corto de la API, que va con el correo del usuario (Basic)."""

    def __init__(self, email, token, *, base_url=API_URL, opener=urlopen):
        self.base_url, self.opener = base_url, opener
        if is_jwt(token):
            self.authorization = "Bearer " + token
        else:
            self.authorization = "Basic " + base64.b64encode(f"{email}:{token}".encode()).decode()

    def request(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        request = Request(self.base_url + path, data=data, method=method, headers={
            "Authorization": self.authorization, "Accept": "application/json", "Content-Type": "application/json"})
        try:
            with self.opener(request, timeout=40) as response:
                raw = response.read().decode("utf-8") or "{}"
                return json.loads(raw)
        except HTTPError as error:
            try:
                detail = json.loads(error.read().decode("utf-8") or "{}")
            except (ValueError, UnicodeError):
                detail = {}
            message = detail.get("message") if isinstance(detail, dict) else None
            # 4xx (salvo 408/429) es un rechazo: Alegra no registró nada.
            definitive = 400 <= error.code < 500 and error.code not in (408, 429)
            raise AlegraApiError(f"Alegra respondió {error.code}: {message or 'sin detalle'}",
                                 definitive=definitive, status=error.code, body=detail) from None
        except (URLError, TimeoutError, OSError, ValueError) as error:
            raise AlegraApiError(f"No se pudo confirmar la respuesta de Alegra ({type(error).__name__})",
                                 definitive=False) from None

    def create_contact(self, body):
        return self.request("POST", "contacts", body)

    def create_payment(self, body):
        return self.request("POST", "payments", body)

    def check(self):
        self.request("GET", "bank-accounts?limit=1")
        return True

    def catalogs(self):
        """Cuentas bancarias y centros de costos activos, y conceptos que admiten movimientos."""
        active = lambda item: item.get("status", "active") != "inactive"
        banks = [(item["name"], str(item["id"])) for item in self.request("GET", "bank-accounts") if active(item)]
        categories = [(" ".join(part for part in (str(item.get("code") or "").strip(), item["name"].strip()) if part), str(item["id"]))
                      for item in self.request("GET", "categories?format=plain")
                      if active(item) and item.get("use", "movement") == "movement"]
        centers = [(item["name"], str(item["id"])) for item in self.request("GET", "cost-centers") if active(item)]
        return {"cuenta_bancaria": banks, "concepto": categories, "centro_costos": centers}

    def contacts(self, progress=lambda done, total: None):
        """Todos los contactos (la API entrega 30 por página)."""
        result, start, total = [], 0, None
        while True:
            page = self.request("GET", f"contacts?start={start}&limit=30&metadata=true&order_field=id")
            items = page.get("data", []) if isinstance(page, dict) else page
            if total is None:
                total = (page.get("metadata") or {}).get("total", 0) if isinstance(page, dict) else 0
            result.extend((" ".join(str(item.get("name") or "").split()), str(item["id"])) for item in items
                          if item.get("status", "active") != "inactive" and item.get("name"))
            start += 30
            progress(min(start, total or start), total or start)
            if len(items) < 30 or start > 20000:
                return result


class SimulatedAlegra:
    """Vista local y pruebas: responde como Alegra sin enviar nada."""

    simulated = True

    def __init__(self):
        self.calls, self.counter = [], 9000

    def _id(self):
        self.counter += 1
        return str(self.counter)

    def create_contact(self, body):
        self.calls.append(("contacts", body))
        return {"id": self._id(), "simulado": True}

    def create_payment(self, body):
        self.calls.append(("payments", body))
        return {"id": self._id(), "number": self.counter, "simulado": True}

    def check(self):
        return True


# ---------------------------------------------------------------- módulo

class AlegraPagos:
    def __init__(self, database, *, companies=None, api_factory=None, csv_fetcher=fetch_sheet_csv,
                 clock=time.time, background=True, simulate=False):
        self.db, self.clock, self.background = database, clock, background
        self.companies = companies if companies is not None else load_companies()
        self.csv_fetcher, self.simulate = csv_fetcher, simulate
        self.api_factory = api_factory or self._env_api
        self.jobs, self.jobs_lock = {}, threading.Lock()
        self._simulated = {}
        self._synced, self.sync_lock = {}, threading.Lock()
        self._refreshing = set()

    # -- empresas y conexión
    def company(self, key):
        if not isinstance(key, str) or key not in self.companies:
            raise PagosError("Empresa Alegra no válida", 404)
        return self.companies[key]

    def _credentials(self, key):
        env = self.companies[key]["env"]
        email = clean_secret(os.getenv(f"ALEGRA_API_EMAIL_{env}", ""), f"ALEGRA_API_EMAIL_{env}")
        token = clean_secret(os.getenv(f"ALEGRA_API_TOKEN_{env}", ""), f"ALEGRA_API_TOKEN_{env}")
        return env, email, token

    def _env_api(self, key):
        _, email, token = self._credentials(key)
        if token and (email or is_jwt(token)):
            return AlegraApi(email, token)
        if self.simulate:
            return self._simulated.setdefault(key, SimulatedAlegra())
        return None

    def connection(self, key):
        self.company(key)
        api = self.api_factory(key)
        result = {"configured": api is not None, "simulated": bool(getattr(api, "simulated", False)), "reason": ""}
        if api is None:
            env, email, token = self._credentials(key)
            if not token:
                result["reason"] = f"El servidor no tiene la variable ALEGRA_API_TOKEN_{env} (o está vacía)."
            elif not email:
                result["reason"] = (f"ALEGRA_API_TOKEN_{env} no parece el token completo de Alegra (debe empezar por «eyJ» "
                                    f"y tener dos puntos); si es el token corto, agrega también ALEGRA_API_EMAIL_{env}.")
        return result

    def check_connection(self, key):
        self.company(key)
        api = self.api_factory(key)
        if api is None:
            raise PagosError("Esta empresa aún no tiene la conexión con Alegra configurada", 503)
        try:
            api.check()
        except AlegraApiError as error:
            return {"ok": False, "error": str(error)}
        return {"ok": True, "simulated": bool(getattr(api, "simulated", False))}

    # -- auditoría
    def _audit(self, conn, key, user, action, reference="", detail=None):
        conn.execute("INSERT INTO alegra_auditoria(id,company,occurred_at,user_email,action,reference,detail) VALUES(?,?,?,?,?,?,?)",
                     (uuid4().hex, key, int(self.clock()), user, action, reference,
                      json.dumps(detail or {}, ensure_ascii=False, default=str)))

    # -- catálogos
    def _catalog_rows(self, conn, key):
        return conn.execute("SELECT kind,external_id,name,source FROM alegra_catalogo WHERE company=? ORDER BY kind,name,external_id",
                            (key,)).fetchall()

    @staticmethod
    def _labelled(rows):
        """{kind: [{id, name, label}]}; un nombre repetido muestra su ID para distinguirlo."""
        grouped = {kind: [] for kind in KINDS}
        for row in rows:
            grouped.setdefault(row["kind"], []).append({"id": row["external_id"], "name": row["name"], "source": row["source"]})
        for kind, items in grouped.items():
            counts = {}
            for item in items:
                counts[item["name"].lower()] = counts.get(item["name"].lower(), 0) + 1
            for item in items:
                repeated = kind != "municipio" and counts[item["name"].lower()] > 1
                item["label"] = f"{item['name']} · ID {item['id']}" if repeated else item["name"]
        return grouped

    def refresh_catalogs(self, key, *, force=False, user=AUTO_USER):
        """Trae de Alegra cuentas bancarias, conceptos y centros de costos si pasaron SYNC_EVERY segundos.

        Así una cuenta creada en Alegra aparece sola en las listas. Solo escribe si algo cambió."""
        api = self.api_factory(key)
        if api is None or getattr(api, "simulated", False):
            return None
        with self.sync_lock:
            if not force and self.clock() - self._synced.get(key, 0) < SYNC_EVERY:
                return None
            self._synced[key] = self.clock()
        try:
            catalogs = api.catalogs()
        except AlegraApiError as error:
            if force:
                raise
            LOGGER.warning("No se pudieron actualizar los catálogos de %s: %s", key, error)
            return None
        if not catalogs["concepto"] or not catalogs["cuenta_bancaria"]:
            if force:
                raise PagosError("Alegra no devolvió conceptos o cuentas bancarias; no se cambió nada", 502)
            return None
        changes = {}
        with self.db.transaction() as conn:
            for kind, items in catalogs.items():
                current = {(row["external_id"], row["name"]) for row in conn.execute(
                    "SELECT external_id, name FROM alegra_catalogo WHERE company=? AND kind=? AND source='alegra'", (key, kind))}
                stale = conn.execute("SELECT COUNT(*) AS n FROM alegra_catalogo WHERE company=? AND kind=? AND source='hoja'",
                                     (key, kind)).fetchone()["n"]
                wanted = {(external, name[:200]) for name, external in items if name and external}
                if wanted != current or stale:
                    self._replace(conn, key, kind, items, "alegra", user)
                    changes[kind] = {"total": len(wanted), "nuevos": sorted(name for _, name in wanted - current)[:20]}
            if changes:
                self._audit(conn, key, user, "catalogos_alegra", "", changes)
        return {kind: len(items) for kind, items in catalogs.items()}

    def _refresh_in_background(self, key):
        """Actualiza con Alegra sin hacer esperar a quien abre la hoja; el siguiente ingreso ya trae lo nuevo."""
        with self.sync_lock:
            if key in self._refreshing or self.clock() - self._synced.get(key, 0) < SYNC_EVERY:
                return
            self._refreshing.add(key)

        def run():
            try:
                self.refresh_catalogs(key)
            except Exception:  # noqa: BLE001 - un fallo de Alegra no debe tumbar el hilo
                LOGGER.exception("No se pudieron actualizar los catálogos de %s", key)
            finally:
                with self.sync_lock:
                    self._refreshing.discard(key)

        threading.Thread(target=run, name=f"catalogos-{key}", daemon=True).start()

    def catalogs(self, key):
        self.company(key)
        with self.db.transaction() as conn:
            rows = self._catalog_rows(conn, key)
        if self.background and rows:
            self._refresh_in_background(key)  # Responde de una con lo guardado.
        else:
            self.refresh_catalogs(key)
            with self.db.transaction() as conn:
                rows = self._catalog_rows(conn, key)
        grouped = self._labelled(rows)
        return {"catalogs": grouped, "fixed": {"tipo": list(TYPES), "metodo": list(METHODS), "cliente": ["", "CREAR"],
                "tipo_contacto": list(CONTACT_TYPES), "tipo_identificacion": list(ID_TYPES),
                "tipo_persona": list(PERSON_TYPES), "responsabilidad": list(REGIMES)}}

    def _lookup(self, conn, key):
        grouped = self._labelled(self._catalog_rows(conn, key))
        lookup = {}
        for kind, items in grouped.items():
            table = {}
            for item in items:
                table.setdefault(item["label"].lower(), item)
            lookup[kind] = table
        return lookup

    def _replace(self, conn, key, kind, items, source, user):
        conn.execute("DELETE FROM alegra_catalogo WHERE company=? AND kind=? AND source IN ('hoja','alegra')", (key, kind))
        for name, external in items:
            if not name or not external:
                continue
            conn.execute("""INSERT INTO alegra_catalogo(company,kind,external_id,name,source,created_by,created_at)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(company,kind,external_id) DO UPDATE SET name=excluded.name, source=excluded.source""",
                         (key, kind, external, name[:200], source, user, int(self.clock())))

    def catalog_job(self, key):
        with self.jobs_lock:
            return dict(self.jobs.get("catalogo:" + key) or {"running": False})

    def import_from_alegra(self, key, user):
        """Cuentas, conceptos y centros de costos desde Alegra (fuente oficial); los contactos en segundo plano."""
        self.company(key)
        api = self.api_factory(key)
        if api is None or getattr(api, "simulated", False):
            raise PagosError("Para traer los catálogos de Alegra se necesita la conexión real de esta empresa", 503)
        if self.catalog_job(key).get("running"):
            raise PagosError("Ya se están actualizando los catálogos de esta empresa", 409)
        try:
            counts = self.refresh_catalogs(key, force=True, user=user)
        except AlegraApiError as error:
            raise PagosError(f"No se pudieron leer los catálogos: {error}", 502) from None
        counts = {**counts, "municipio": self._sheet_municipalities(key, user)}
        state = {"running": True, "done": 0, "total": 0, "started_by": user, "started_at": int(self.clock())}
        with self.jobs_lock:
            self.jobs["catalogo:" + key] = state
        if self.background:
            threading.Thread(target=self._import_contacts, args=(key, api, user), daemon=True).start()
        else:
            self._import_contacts(key, api, user)
        return {**counts, "contacto": "en curso" if self.background else self.catalog_job(key).get("count")}

    def _import_contacts(self, key, api, user):
        def progress(done, total):
            with self.jobs_lock:
                self.jobs["catalogo:" + key].update(done=done, total=total)
        try:
            contacts = api.contacts(progress)
            with self.db.transaction() as conn:
                self._replace(conn, key, "contacto", contacts, "alegra", user)
                self._audit(conn, key, user, "contactos_alegra", "", {"contactos": len(contacts)})
            result = {"count": len(contacts), "error": ""}
        except Exception as error:  # Los contactos anteriores se conservan.
            result = {"error": f"No se pudieron traer los contactos: {error}"}
        with self.jobs_lock:
            self.jobs["catalogo:" + key].update(running=False, finished_at=int(self.clock()), **result)

    def _sheet_municipalities(self, key, user):
        """Los municipios no están en la API de pagos: salen de la pestaña «ID» de la hoja (si se puede leer)."""
        company = self.company(key)
        try:
            municipalities = parse_catalog_csv(self.csv_fetcher(company["spreadsheet_id"], company["id_gid"])).get("municipio", [])
        except Exception:  # Sin la hoja se conservan los municipios que ya había.
            LOGGER.warning("No se pudieron leer los municipios de la hoja de %s", key)
            return None
        if not municipalities:
            return None
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM alegra_catalogo WHERE company=? AND kind='municipio' AND source='hoja'", (key,))
            for name, external in municipalities:
                conn.execute("""INSERT INTO alegra_catalogo(company,kind,external_id,name,source,created_by,created_at)
                    VALUES(?,?,?,?,'hoja',?,?) ON CONFLICT(company,kind,external_id) DO NOTHING""",
                             (key, "municipio", external, name, user, int(self.clock())))
        return len(municipalities)

    def import_catalogs(self, key, user):
        """Reemplaza los catálogos traídos de la hoja; conserva las cuentas agregadas en la aplicación."""
        company = self.company(key)
        try:
            parsed = parse_catalog_csv(self.csv_fetcher(company["spreadsheet_id"], company["id_gid"]))
        except AlegraApiError:
            raise
        except Exception:
            raise PagosError("No se pudo leer la pestaña «ID» de la hoja de Google", 502) from None
        if not parsed["concepto"] or not parsed["cuenta_bancaria"]:
            raise PagosError("La pestaña «ID» no tiene conceptos o cuentas bancarias; no se cambió nada", 502)
        now = int(self.clock())
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM alegra_catalogo WHERE company=? AND source='hoja'", (key,))
            for kind, items in parsed.items():
                for name, external in items:
                    conn.execute("""INSERT INTO alegra_catalogo(company,kind,external_id,name,source,created_by,created_at)
                        VALUES(?,?,?,?, 'hoja', ?, ?) ON CONFLICT(company,kind,external_id) DO NOTHING""",
                                 (key, kind, external, name, user, now))
            counts = {kind: len(items) for kind, items in parsed.items()}
            self._audit(conn, key, user, "catalogos_importados", "", counts)
        return counts

    def add_catalog_entry(self, key, kind, name, external_id, user):
        self.company(key)
        if kind not in ("concepto", "cuenta_bancaria", "centro_costos", "contacto"):
            raise PagosError("Tipo de catálogo no válido")
        name = " ".join(str(name or "").split())
        external = str(external_id or "").strip()
        if not 2 <= len(name) <= 200:
            raise PagosError("Escribe el nombre (entre 2 y 200 caracteres)")
        if not re.fullmatch(r"[1-9]\d{0,11}", external):
            raise PagosError("El ID de Alegra debe ser un número")
        with self.db.transaction() as conn:
            same_id = conn.execute("SELECT name FROM alegra_catalogo WHERE company=? AND kind=? AND external_id=?",
                                   (key, kind, external)).fetchone()
            same_name = conn.execute("SELECT external_id FROM alegra_catalogo WHERE company=? AND kind=? AND lower(name)=lower(?)",
                                     (key, kind, name)).fetchone()
            if not same_id and not same_name:
                conn.execute("""INSERT INTO alegra_catalogo(company,kind,external_id,name,source,created_by,created_at)
                    VALUES(?,?,?,?, 'manual', ?, ?)""", (key, kind, external, name, user, int(self.clock())))
                self._audit(conn, key, user, "catalogo_agregado", external, {"tipo": kind, "nombre": name, "id": external})
        if same_id:
            raise PagosError(f"El ID {external} ya existe: «{same_id['name']}»", 409)
        if same_name:
            raise PagosError(f"«{name}» ya existe con el ID {same_name['external_id']}", 409)
        return {"kind": kind, "name": name, "id": external}

    # -- validación
    @staticmethod
    def clean(data):
        if not isinstance(data, dict):
            raise PagosError("Fila no válida")
        row = {}
        for key in FIELD_KEYS:
            value = data.get(key, "")
            if value is None:
                value = ""
            if not isinstance(value, (str, int, float)) or isinstance(value, bool):
                raise PagosError("Fila no válida")
            text = " ".join(str(value).split())
            if len(text) > 500:
                raise PagosError("Un campo supera los 500 caracteres")
            row[key] = text
        if row["cliente"].upper() == "CREAR":
            row["cliente"] = "CREAR"
        date_value = parse_date(row["fecha"])
        if date_value:
            row["fecha"] = date_value
        return row

    def validate(self, row, lookup, contact_id=""):
        """(problemas, valores resueltos) de una fila; sin problemas está lista para enviar."""
        issues, resolved = [], {}

        def pick(kind, field, required=True):
            value = row[field]
            if not value:
                if required:
                    issues.append(f"Falta {dict(FIELDS)[field].lower()}")
                return None
            item = lookup.get(kind, {}).get(value.lower())
            if not item:
                issues.append(f"{dict(FIELDS)[field]} «{value}» no está en el catálogo")
                return None
            return item

        resolved["cuenta_bancaria"] = pick("cuenta_bancaria", "cuenta_bancaria")
        resolved["fecha"] = parse_date(row["fecha"])
        if not resolved["fecha"]:
            issues.append("Falta la fecha" if not row["fecha"] else "La fecha no es válida")
        resolved["tipo"] = TYPES.get(row["tipo"])
        if not resolved["tipo"]:
            issues.append("Escoge Ingreso o Egreso")
        resolved["metodo"] = METHODS.get(row["metodo"])
        if not resolved["metodo"]:
            issues.append("Escoge el método de pago")
        resolved["centro_costos"] = pick("centro_costos", "centro_costos", required=False)
        resolved["concepto"] = pick("concepto", "concepto")
        quantity = parse_amount(row["cantidad"] or "1")
        resolved["cantidad"] = quantity
        if quantity is None:
            issues.append("La cantidad no es válida")
        resolved["valor"] = parse_amount(row["valor"])
        if resolved["valor"] is None:
            issues.append("Falta el valor" if not row["valor"] else "El valor no es válido")
        if row["cliente"] not in ("", "CREAR"):
            issues.append("En Cliente deja vacío o escribe CREAR")
        if row["cliente"] == "CREAR" and not contact_id:
            if row["tipo_contacto"] not in CONTACT_TYPES:
                issues.append("Escoge el tipo de contacto (Cliente, Proveedor o ambos)")
            id_type = ID_TYPES.get(row["tipo_identificacion"])
            if not id_type:
                issues.append("Escoge el tipo de identificación")
            if not re.fullmatch(r"[0-9]{3,15}(-[0-9])?", row["numero_identificacion"]):
                issues.append("El número de identificación no es válido")
            if not row["nombre"]:
                issues.append("Falta el nombre del contacto")
            if row["tipo_persona"] and row["tipo_persona"] not in PERSON_TYPES:
                issues.append("Tipo de persona no válido")
            if id_type == "NIT":
                if not row["tipo_persona"]:
                    issues.append("Para NIT escoge el tipo de persona")
                if row["responsabilidad"] not in REGIMES:
                    issues.append("Para NIT escoge la responsabilidad tributaria")
            elif row["responsabilidad"] and row["responsabilidad"] not in REGIMES:
                issues.append("Responsabilidad tributaria no válida")
            if row["municipio"]:
                if not lookup.get("municipio", {}).get(row["municipio"].lower()):
                    issues.append("El municipio no está en la lista")
                if not row["direccion"]:
                    issues.append("Si pones municipio, escribe la dirección")
        elif row["cliente"] != "CREAR":
            resolved["contacto"] = pick("contacto", "contacto")
        return issues, resolved

    # -- cuerpos para Alegra (los mismos campos que enviaba Make)
    @staticmethod
    def contact_body(row):
        id_type = ID_TYPES[row["tipo_identificacion"]]
        person = row["tipo_persona"] == "Persona natural" or (not row["tipo_persona"] and id_type == "CC")
        types = CONTACT_TYPES[row["tipo_contacto"]]
        body = {"name": {"firstName": row["nombre"], "lastName": row["apellido"]} if person
                else " ".join(part for part in (row["nombre"], row["apellido"]) if part),
                "type": types.split(",") if "," in types else types,
                "identificationObject": {"type": id_type, "number": row["numero_identificacion"]},
                "kindOfPerson": "PERSON_ENTITY" if person else "LEGAL_ENTITY",
                "ignoreRepeated": True, "statementAttached": "yes"}
        if row["responsabilidad"]:
            body["regime"] = REGIMES[row["responsabilidad"]]
        if row["municipio"] or row["direccion"]:
            city, _, department = row["municipio"].partition(",")
            body["address"] = {"address": row["direccion"], "city": city.strip(), "department": department.strip(),
                               "country": "Colombia"}
        return body

    @staticmethod
    def payment_body(row, resolved, contact_id):
        body = {"bankAccount": {"id": int(resolved["cuenta_bancaria"]["id"])}, "client": {"id": int(contact_id)},
                "date": resolved["fecha"], "paymentMethod": resolved["metodo"],
                "observations": "Registrado desde Avanzar Services", "anotation": row["nota"], "type": resolved["tipo"],
                "categories": [{"id": int(resolved["concepto"]["id"]), "quantity": number(resolved["cantidad"]),
                                "price": number(resolved["valor"]), "observations": row["observaciones"]}]}
        if resolved.get("centro_costos"):
            body["costCenter"] = {"id": int(resolved["centro_costos"]["id"])}
        return body

    # -- filas por subir
    def _draft_view(self, record, lookup):
        data = json.loads(record["data"])
        issues, resolved = self.validate(data, lookup, record["contact_id"])
        total = resolved["valor"] * resolved["cantidad"] if resolved.get("valor") and resolved.get("cantidad") else None
        return {"id": record["id"], "data": data, "status": record["status"], "error": record["error"],
                "issues": issues, "ready": not issues and record["status"] in ("borrador", "error"),
                "total": money(total) if total else "", "contact_created": bool(record["contact_id"]),
                "created_by": record["created_by"], "created_at": record["created_at"],
                "updated_by": record["updated_by"], "updated_at": record["updated_at"]}

    def drafts(self, key):
        self.company(key)
        with self.db.transaction() as conn:
            lookup = self._lookup(conn, key)
            records = conn.execute("SELECT * FROM alegra_borradores WHERE company=? ORDER BY position,created_at", (key,)).fetchall()
        rows = [self._draft_view(record, lookup) for record in records]
        summary = {"rows": len(rows), "ready": 0, "ingresos": Decimal(0), "egresos": Decimal(0)}
        for row in rows:
            if row["ready"]:
                summary["ready"] += 1
                summary["ingresos" if row["data"]["tipo"] == "Ingreso" else "egresos"] += Decimal(row["total"])
        summary["ingresos"], summary["egresos"] = money(summary["ingresos"]), money(summary["egresos"])
        return {"rows": rows, "summary": summary, "job": self.job(key), **self.connection(key)}

    def save_drafts(self, key, items, user):
        """Crea o actualiza filas (una al editar, varias al pegar desde Excel)."""
        self.company(key)
        if not isinstance(items, list) or not 1 <= len(items) <= 500:
            raise PagosError("Envía entre 1 y 500 filas")
        cleaned = []
        for item in items:
            if not isinstance(item, dict):
                raise PagosError("Fila no válida")
            draft_id = item.get("id")
            if draft_id is not None and (not isinstance(draft_id, str) or not re.fullmatch(r"[a-f0-9]{32}", draft_id)):
                raise PagosError("Fila no válida")
            cleaned.append((draft_id, self.clean(item.get("data"))))
        now, saved, blocked = int(self.clock()), [], []
        with self.db.transaction() as conn:
            count = conn.execute("SELECT COUNT(*) AS n FROM alegra_borradores WHERE company=?", (key,)).fetchone()["n"]
            position = conn.execute("SELECT COALESCE(MAX(position),0) AS p FROM alegra_borradores WHERE company=?", (key,)).fetchone()["p"]
            for draft_id, row in cleaned:
                if draft_id:
                    current = conn.execute("SELECT status,data FROM alegra_borradores WHERE id=? AND company=?", (draft_id, key)).fetchone()
                    if not current or current["status"] in ("enviando", "revisar"):
                        blocked.append(draft_id)
                        continue
                    conn.execute("""UPDATE alegra_borradores SET data=?, status='borrador', error='', updated_by=?, updated_at=?
                        WHERE id=? AND company=?""", (json.dumps(row, ensure_ascii=False), user, now, draft_id, key))
                    saved.append(draft_id)
                else:
                    if count >= MAX_ROWS:
                        blocked.append(None)
                        continue
                    count, position, draft_id = count + 1, position + 1, uuid4().hex
                    conn.execute("""INSERT INTO alegra_borradores(id,company,position,data,created_by,created_at,updated_by,updated_at)
                        VALUES(?,?,?,?,?,?,?,?)""", (draft_id, key, position, json.dumps(row, ensure_ascii=False), user, now, user, now))
                    saved.append(draft_id)
            if len(cleaned) > 1:
                self._audit(conn, key, user, "filas_pegadas", "", {"filas": len(saved)})
            lookup = self._lookup(conn, key)
            records = [conn.execute("SELECT * FROM alegra_borradores WHERE id=?", (draft_id,)).fetchone() for draft_id in saved]
        return {"rows": [self._draft_view(record, lookup) for record in records], "blocked": len(blocked)}

    # -- importar pagos desde Excel
    @staticmethod
    def _header_key(text):
        plain = unicodedata.normalize("NFD", str(text or "")).encode("ascii", "ignore").decode().lower()
        return " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split())

    def template(self, key):
        """Plantilla de Excel con las columnas de «Subir pagos», en el mismo orden de la hoja."""
        self.company(key)
        widths = [24, 12, 30, 18, 18, 20, 36, 10, 14, 24, 24, 10, 18, 30, 22, 18, 18, 24, 32, 28, 28]
        content = hoja_excel.write_xlsx([label for _, label in FIELDS], widths)
        return {"name": "Plantilla_subir_pagos.xlsx", "content": base64.b64encode(content).decode("ascii")}

    def parse_import(self, key, filename, content_b64, user):
        """Filas de un Excel o CSV de contabilidad, sin guardarlas: la hoja las muestra para revisarlas."""
        self.company(key)
        if not isinstance(content_b64, str) or not isinstance(filename, str):
            raise PagosError("Archivo no válido")
        try:
            content = base64.b64decode(content_b64, validate=True)
        except ValueError as error:
            raise PagosError("Archivo no válido") from error
        try:
            table = hoja_excel.read_table(filename, content)
        except hoja_excel.ArchivoError as error:
            raise PagosError(str(error)) from error
        # Los nombres de la hoja mandan: «Tipo» es el tipo de contacto, no el «Tipo de transacción».
        labels = {self._header_key(field): field for field in FIELD_KEYS}
        labels.update({"tipo transaccion": "tipo", "metodo": "metodo", "municipio": "municipio",
                       "responsabilidad tributaria": "responsabilidad", "tipo de persona": "tipo_persona"})
        labels.update({self._header_key(label): field for field, label in FIELDS})
        header_at, mapping = None, {}
        for position, row in enumerate(table[:10]):
            found = {index: labels[self._header_key(hoja_excel.cell_text(cell))] for index, cell in enumerate(row)
                     if self._header_key(hoja_excel.cell_text(cell)) in labels}
            if len(found) >= 3:
                header_at, mapping = position, found
                break
        if header_at is None:
            # Sin encabezados: las columnas van en el mismo orden de la hoja (A = Cuenta bancaria).
            mapping = dict(enumerate(FIELD_KEYS))
        if len(set(mapping.values())) != len(mapping):
            raise PagosError("El archivo tiene columnas repetidas")
        rows = []
        for row in table[(header_at + 1) if header_at is not None else 0:]:
            data = {field: hoja_excel.cell_text(row[index], as_date=field == "fecha")
                    for index, field in mapping.items() if index < len(row)}
            if not any(data.values()):
                continue
            if sum(1 for value in data.values() if self._header_key(value) in labels) >= 3:
                continue  # encabezado repetido (por ejemplo, al juntar dos hojas)
            rows.append(self.clean(data))
        if not rows:
            raise PagosError("El archivo no tiene pagos para importar")
        if len(rows) > 500:
            raise PagosError("El archivo tiene más de 500 pagos; divídelo en partes de 500 como máximo")
        missing = [label for field, label in FIELDS[:11] if field not in mapping.values()]
        with self.db.transaction() as conn:
            self._audit(conn, key, user, "archivo_leido", "", {"archivo": filename[:120], "filas": len(rows)})
        return {"rows": rows, "headers": header_at is not None, "missing": missing}

    def delete_draft(self, key, draft_id, user):
        self.company(key)
        with self.db.transaction() as conn:
            current = conn.execute("SELECT status,data FROM alegra_borradores WHERE id=? AND company=?", (draft_id, key)).fetchone()
            if current and current["status"] not in ("enviando", "revisar"):
                conn.execute("DELETE FROM alegra_borradores WHERE id=? AND company=?", (draft_id, key))
                self._audit(conn, key, user, "fila_eliminada", draft_id, json.loads(current["data"]))
        if not current:
            raise PagosError("La fila ya no existe", 404)
        if current["status"] in ("enviando", "revisar"):
            raise PagosError("Esta fila se está enviando o espera revisión; no se puede eliminar")
        return {"deleted": draft_id}

    def reorder_drafts(self, key, ids, user):
        """Guarda el orden de la hoja (al insertar o mover filas). Solo toca filas de esta empresa."""
        self.company(key)
        if not isinstance(ids, list) or len(ids) > MAX_ROWS or not all(
                isinstance(item, str) and re.fullmatch(r"[a-f0-9]{32}", item) for item in ids):
            raise PagosError("Orden no válido")
        if len(set(ids)) != len(ids):
            raise PagosError("Orden no válido")
        with self.db.transaction() as conn:
            known = {row["id"] for row in conn.execute("SELECT id FROM alegra_borradores WHERE company=?", (key,))}
            listed = [item for item in ids if item in known]
            # Las filas que no vienen en la lista (p. ej. de otra persona) quedan al final, en su orden actual.
            rest = [row["id"] for row in conn.execute(
                "SELECT id FROM alegra_borradores WHERE company=? ORDER BY position,created_at", (key,)) if row["id"] not in set(listed)]
            for position, draft_id in enumerate(listed + rest, 1):
                conn.execute("UPDATE alegra_borradores SET position=? WHERE id=? AND company=?", (position, draft_id, key))
        return {"ordered": len(listed)}

    def resolve_review(self, key, draft_id, action, user, alegra_id=""):
        """Una fila «por revisar» (Alegra no confirmó): volver a intentar o marcarla como registrada."""
        self.company(key)
        if action not in ("reintentar", "registrado"):
            raise PagosError("Acción no válida")
        alegra_id = str(alegra_id or "").strip()
        if action == "registrado" and not re.fullmatch(r"\d{1,15}", alegra_id):
            raise PagosError("Escribe el número del pago en Alegra")
        now = int(self.clock())
        with self.db.transaction() as conn:
            record = conn.execute("SELECT * FROM alegra_borradores WHERE id=? AND company=? AND status='revisar'", (draft_id, key)).fetchone()
            if record and action == "reintentar":
                conn.execute("UPDATE alegra_borradores SET status='borrador', error='', updated_by=?, updated_at=? WHERE id=?",
                             (user, now, draft_id))
                self._audit(conn, key, user, "revision_reintentar", draft_id, {"error": record["error"]})
            elif record:
                data = json.loads(record["data"])
                lookup = self._lookup(conn, key)
                _, resolved = self.validate(data, lookup, record["contact_id"])
                self._store_registered(conn, key, record, data, resolved, {"manual": True}, {"id": alegra_id},
                                       record["contact_id"], False, user, simulated=False)
                self._audit(conn, key, user, "revision_marcada_registrada", draft_id, {"alegra_id": alegra_id})
        if not record:
            raise PagosError("La fila no está por revisar", 409)
        return {"ok": True}

    # -- envío
    def job(self, key):
        with self.jobs_lock:
            return dict(self.jobs.get(key) or {"running": False})

    def start_send(self, key, user):
        self.company(key)
        api = self.api_factory(key)
        if api is None:
            raise PagosError("Esta empresa aún no tiene la conexión con Alegra configurada", 503)
        now, token = int(self.clock()), uuid4().hex
        with self.db.transaction() as conn:
            conn.execute("INSERT INTO alegra_envios(company,token,locked_until) VALUES(?, '', 0) ON CONFLICT(company) DO NOTHING", (key,))
            claimed = conn.execute("UPDATE alegra_envios SET token=?, locked_until=? WHERE company=? AND locked_until<=?",
                                   (token, now + 3600, key, now)).rowcount == 1
            ready = []
            if claimed:
                lookup = self._lookup(conn, key)
                for record in conn.execute("""SELECT * FROM alegra_borradores WHERE company=? AND status IN ('borrador','error')
                        ORDER BY position,created_at""", (key,)).fetchall():
                    issues, _ = self.validate(json.loads(record["data"]), lookup, record["contact_id"])
                    if not issues:
                        ready.append(record["id"])
                for draft_id in ready:
                    conn.execute("UPDATE alegra_borradores SET status='enviando', attempt=?, error='' WHERE id=?", (token, draft_id))
                self._audit(conn, key, user, "envio_iniciado", token, {"filas": len(ready), "simulado": bool(getattr(api, "simulated", False))})
        if not claimed:
            raise PagosError("Ya hay un envío en curso para esta empresa", 409)
        if not ready:
            self._release(key, token)
            raise PagosError("No hay filas listas para enviar. Corrige las que tienen avisos.")
        state = {"running": True, "token": token, "total": len(ready), "done": 0, "ok": 0, "errors": 0, "review": 0,
                 "started_by": user, "started_at": now, "finished_at": None, "simulated": bool(getattr(api, "simulated", False))}
        with self.jobs_lock:
            self.jobs[key] = state
        if self.background:
            threading.Thread(target=self._run, args=(key, token, ready, api, user), daemon=True).start()
        else:
            self._run(key, token, ready, api, user)
        return self.job(key)

    def _release(self, key, token):
        with self.db.transaction() as conn:
            conn.execute("UPDATE alegra_envios SET locked_until=0 WHERE company=? AND token=?", (key, token))

    def _progress(self, key, outcome):
        with self.jobs_lock:
            state = self.jobs[key]
            state["done"] += 1
            state[outcome] += 1

    def _run(self, key, token, ready, api, user):
        try:
            for draft_id in ready:
                try:
                    outcome = self._send_one(key, token, draft_id, api, user)
                except Exception as error:  # Nunca dejar una fila en «enviando».
                    outcome = "review"
                    with self.db.transaction() as conn:
                        conn.execute("UPDATE alegra_borradores SET status='revisar', error=? WHERE id=? AND attempt=?",
                                     (f"Error interno: {type(error).__name__}. Revisa en Alegra antes de reintentar.", draft_id, token))
                self._progress(key, outcome)
        finally:
            with self.db.transaction() as conn:
                state = self.job(key)
                self._audit(conn, key, user, "envio_terminado", token,
                            {k: state.get(k) for k in ("total", "ok", "errors", "review")})
            with self.jobs_lock:
                self.jobs[key]["running"] = False
                self.jobs[key]["finished_at"] = int(self.clock())
            self._release(key, token)

    def _send_one(self, key, token, draft_id, api, user):
        with self.db.transaction() as conn:
            record = conn.execute("SELECT * FROM alegra_borradores WHERE id=? AND attempt=? AND status='enviando'", (draft_id, token)).fetchone()
            lookup = self._lookup(conn, key)
        if not record:
            return "errors"
        data = json.loads(record["data"])
        issues, resolved = self.validate(data, lookup, record["contact_id"])
        if issues:
            self._mark(draft_id, token, "error", "; ".join(issues))
            return "errors"
        contact_id, created = record["contact_id"], False
        request = {}
        if data["cliente"] == "CREAR" and not contact_id:
            request["contacto"] = self.contact_body(data)
            try:
                response = api.create_contact(request["contacto"])
                contact_id = str(response["id"])
            except AlegraApiError as error:
                self._mark(draft_id, token, "error" if error.definitive else "revisar",
                           f"Contacto: {error}" + ("" if error.definitive else ". Revisa en Alegra si el contacto quedó creado."))
                return "errors" if error.definitive else "review"
            except (KeyError, TypeError):
                self._mark(draft_id, token, "revisar", "Alegra no devolvió el ID del contacto. Revísalo en Alegra.")
                return "review"
            created = True
            with self.db.transaction() as conn:
                # Si el pago falla, el reintento usa este contacto y no crea otro.
                conn.execute("UPDATE alegra_borradores SET contact_id=? WHERE id=?", (contact_id, draft_id))
                self._audit(conn, key, user, "contacto_creado", draft_id, {"alegra_contact_id": contact_id})
        elif not contact_id:
            contact_id = resolved["contacto"]["id"]
        request["pago"] = self.payment_body(data, resolved, contact_id)
        try:
            response = api.create_payment(request["pago"])
            if not isinstance(response, dict) or not response.get("id"):
                raise KeyError("id")
        except AlegraApiError as error:
            if error.definitive:
                self._mark(draft_id, token, "error", f"Pago: {error}")
                return "errors"
            self._mark(draft_id, token, "revisar", f"Pago: {error}. Revisa en Alegra si quedó registrado antes de reintentar.")
            return "review"
        except (KeyError, TypeError):
            self._mark(draft_id, token, "revisar", "Alegra no devolvió el número del pago. Revísalo en Alegra.")
            return "review"
        with self.db.transaction() as conn:
            self._store_registered(conn, key, record, data, resolved, request, response, contact_id,
                                   created or bool(record["contact_id"]), user, simulated=bool(getattr(api, "simulated", False)))
        return "ok"

    def _mark(self, draft_id, token, status, error):
        with self.db.transaction() as conn:
            conn.execute("UPDATE alegra_borradores SET status=?, error=? WHERE id=? AND attempt=?", (status, error[:600], draft_id, token))

    def _store_registered(self, conn, key, record, data, resolved, request, response, contact_id, created, user, *, simulated):
        valor, cantidad = resolved.get("valor") or Decimal(0), resolved.get("cantidad") or Decimal(1)
        snapshot = {**data, "ids": {kind: (resolved.get(kind) or {}).get("id", "") for kind in
                                    ("cuenta_bancaria", "centro_costos", "concepto", "contacto")}}
        conn.execute("""INSERT INTO alegra_registros(id,company,draft_id,alegra_payment_id,alegra_contact_id,contact_created,kind,amount,
            payment_date,data,request,response,simulated,created_by,created_at,sent_by,sent_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (uuid4().hex, key, record["id"], str(response.get("id", "")), str(contact_id or ""), int(bool(created)),
                      resolved.get("tipo") or "in", money(valor * cantidad), resolved.get("fecha") or data["fecha"],
                      json.dumps(snapshot, ensure_ascii=False), json.dumps(request, ensure_ascii=False),
                      json.dumps(response, ensure_ascii=False, default=str), int(simulated), record["created_by"],
                      record["created_at"], user, int(self.clock())))
        conn.execute("DELETE FROM alegra_borradores WHERE id=?", (record["id"],))
        self._audit(conn, key, user, "pago_registrado", str(response.get("id", "")), {"fila": record["id"], "simulado": simulated})

    # -- pagos registrados e informe
    @staticmethod
    def _range(filters):
        desde, hasta = parse_date(filters.get("desde")), parse_date(filters.get("hasta"))
        year, month = str(filters.get("anio") or ""), str(filters.get("mes") or "")
        if re.fullmatch(r"20\d\d", year):
            if re.fullmatch(r"0?[1-9]|1[0-2]", month):
                start = date(int(year), int(month), 1)
                end = date(int(year) + (start.month == 12), start.month % 12 + 1, 1)
                desde, hasta = start.isoformat(), date.fromordinal(end.toordinal() - 1).isoformat()
            else:
                desde, hasta = f"{year}-01-01", f"{year}-12-31"
        return desde, hasta

    def _registered_rows(self, key, filters):
        desde, hasta = self._range(filters)
        sql, params = "SELECT * FROM alegra_registros WHERE company=?", [key]
        if desde:
            sql, params = sql + " AND payment_date>=?", params + [desde]
        if hasta:
            sql, params = sql + " AND payment_date<=?", params + [hasta]
        kind = filters.get("tipo")
        if kind in ("in", "out"):
            sql, params = sql + " AND kind=?", params + [kind]
        with self.db.transaction() as conn:
            return conn.execute(sql + " ORDER BY payment_date DESC, sent_at DESC", params).fetchall(), desde, hasta

    @staticmethod
    def _registered_view(record):
        data = json.loads(record["data"])
        return {"id": record["id"], "alegra_id": record["alegra_payment_id"], "kind": record["kind"],
                "amount": record["amount"], "payment_date": record["payment_date"], "contacto": data.get("contacto") or
                " ".join(p for p in (data.get("nombre"), data.get("apellido")) if p), "concepto": data.get("concepto"),
                "cuenta_bancaria": data.get("cuenta_bancaria"), "metodo": data.get("metodo"), "nota": data.get("nota"),
                "observaciones": data.get("observaciones"), "contact_created": bool(record["contact_created"]),
                "simulated": bool(record["simulated"]), "created_by": record["created_by"], "created_at": record["created_at"],
                "sent_by": record["sent_by"], "sent_at": record["sent_at"]}

    def registered(self, key, filters):
        self.company(key)
        rows, _, _ = self._registered_rows(key, filters)
        search = str(filters.get("buscar") or "").strip().lower()[:200]
        items = [self._registered_view(row) for row in rows]
        if search:
            items = [item for item in items if search in " ".join(str(item.get(field) or "") for field in
                     ("contacto", "concepto", "cuenta_bancaria", "nota", "observaciones", "alegra_id", "created_by", "sent_by")).lower()]
        try:
            page = max(1, int(filters.get("pagina") or 1))
        except ValueError:
            page = 1
        return {"items": items[(page - 1) * PAGE_SIZE: page * PAGE_SIZE], "total": len(items), "page": page,
                "pages": max(1, -(-len(items) // PAGE_SIZE))}

    def registered_detail(self, key, record_id):
        self.company(key)
        with self.db.transaction() as conn:
            record = conn.execute("SELECT * FROM alegra_registros WHERE id=? AND company=?", (record_id, key)).fetchone()
            if not record:
                raise PagosError("Pago no encontrado", 404)
            events = conn.execute("""SELECT occurred_at,user_email,action,reference,detail FROM alegra_auditoria
                WHERE company=? AND (reference=? OR reference=?) ORDER BY occurred_at""",
                                  (key, record["draft_id"], record["alegra_payment_id"])).fetchall()
        return {**self._registered_view(record), "data": json.loads(record["data"]), "request": json.loads(record["request"]),
                "response": json.loads(record["response"]), "events": [dict(event) for event in events]}

    def report(self, key, filters):
        self.company(key)
        rows, desde, hasta = self._registered_rows(key, {k: v for k, v in filters.items() if k != "tipo"})
        today = date.fromtimestamp(self.clock())
        if desde and hasta:
            first, last = date.fromisoformat(desde).replace(day=1), date.fromisoformat(hasta).replace(day=1)
        else:
            last = today.replace(day=1)
            first = date(last.year - (last.month <= 11), (last.month - 12) % 12 + 1, 1)
        months, cursor = [], first
        while cursor <= last and len(months) < 60:
            months.append(cursor.strftime("%Y-%m"))
            cursor = date(cursor.year + (cursor.month == 12), cursor.month % 12 + 1, 1)
        buckets = {month: {"in": [Decimal(0), 0], "out": [Decimal(0), 0]} for month in months}
        totals = {"in": [Decimal(0), 0], "out": [Decimal(0), 0]}
        for row in rows:
            amount = Decimal(row["amount"])
            totals[row["kind"]][0] += amount
            totals[row["kind"]][1] += 1
            bucket = buckets.get(row["payment_date"][:7])
            if bucket:
                bucket[row["kind"]][0] += amount
                bucket[row["kind"]][1] += 1
        count = totals["in"][1] + totals["out"][1]
        total = totals["in"][0] + totals["out"][0]

        def pair(values):
            return {"valor": money(values[0]), "cantidad": values[1]}

        return {"desde": desde, "hasta": hasta,
                "cards": {"total": money(total), "count": count, "average": money(total / count) if count else "0",
                          "ingresos": pair(totals["in"]), "egresos": pair(totals["out"])},
                "months": [{"month": month, "label": f"{MONTHS[int(month[5:]) - 1]} {month[:4]}",
                            "ingresos": pair(buckets[month]["in"]), "egresos": pair(buckets[month]["out"]),
                            "total": pair([buckets[month]["in"][0] + buckets[month]["out"][0],
                                           buckets[month]["in"][1] + buckets[month]["out"][1]])} for month in months]}

    def overview(self, keys):
        """Inicio: filas por subir y pagos registrados de cada empresa permitida."""
        result = []
        with self.db.transaction() as conn:
            for key in keys:
                if key not in self.companies:
                    continue
                pending = conn.execute("SELECT COUNT(*) AS n FROM alegra_borradores WHERE company=?", (key,)).fetchone()["n"]
                review = conn.execute("SELECT COUNT(*) AS n FROM alegra_borradores WHERE company=? AND status IN ('revisar','error')",
                                      (key,)).fetchone()["n"]
                registered = conn.execute("SELECT COUNT(*) AS n FROM alegra_registros WHERE company=?", (key,)).fetchone()["n"]
                catalog = conn.execute("SELECT COUNT(*) AS n FROM alegra_catalogo WHERE company=?", (key,)).fetchone()["n"]
                result.append({"key": key, "label": self.companies[key]["label"], "pending": pending, "attention": review,
                               "registered": registered, "catalog_ready": catalog > 0, **self.connection(key)})
        return result
