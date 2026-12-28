"""«Subir pagos Beta» de Siesa Alianza: la hoja tipo Excel de Alegra, enviando a Siesa.

Las filas se guardan como las de Alegra (tabla alegra_borradores, empresa «siesa») y se
validan y envían con el mismo proceso del módulo Siesa actual: PaymentRow, PaymentValidator,
build_payload y PaymentSyncService (con su estado, ventana de espera y bitácora). Así los
recibos quedan en «Pagos registrados» de Siesa Alianza y no se repiten entre ambos módulos.
"""
from __future__ import annotations

import base64
import csv
import json
import os
import tempfile
import threading
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from . import hoja_excel
from .alegra_pagos import FIELDS, METHODS, AlegraPagos, PagosError
from .config import MappingConfig
from .mapper import build_payload
from .sheets import LOADED, NEEDS_CORRECTION, PENDING
from .source import _row_to_canonical
from .state import SyncState
from .sync import PaymentSyncService, SendCooldownError
from .validation import PaymentValidator

KEY = "siesa"
# Lo mismo que exige el envío del módulo Siesa (sync._validate_send_payload).
SEND_SETTINGS = ("SIESA_ID_MEDIO_PAGO_CONSIGNACION", "SIESA_ID_BANCO", "SIESA_NRO_CUENTA", "SIESA_DOCTO_BANCO_CG", "SIESA_ID_FE")
# Las 11 columnas verdes de la hoja «Ingreso / Egreso» (las mismas que lee el módulo Siesa).
SHEET_FIELDS = FIELDS[:11]
HEADERS = [label for _, label in SHEET_FIELDS]
FIELD_NAMES = {"bank_account": "Cuenta bancaria", "payment_date": "Fecha", "contact": "Contacto",
               "transaction_type": "Tipo de transacción", "payment_method": "Método de pago",
               "concept": "Concepto", "quantity": "Cantidad", "amount": "Valor",
               "identity_type": "Contacto", "identity_number": "Contacto", "first_name": "Contacto"}


class DraftStatusWriter:
    """Recibe los estados que el envío escribiría en Sheets y los aplica a las filas de la hoja."""

    def __init__(self, hoja, token, rows_by_source):
        self.hoja, self.token, self.rows = hoja, token, rows_by_source

    def write(self, source_row, source_cells, status, *, receipt="", sent_at="", response=None, error=""):
        draft_id = self.rows.get(source_row)
        if not draft_id:
            raise RuntimeError("fila no encontrada")
        if status == PENDING and not error:
            return  # Siesa aún no responde: la fila sigue «enviando».
        with self.hoja.db.transaction() as conn:
            if status == LOADED:
                record = conn.execute("SELECT data FROM alegra_borradores WHERE id=? AND attempt=?", (draft_id, self.token)).fetchone()
                conn.execute("DELETE FROM alegra_borradores WHERE id=? AND attempt=?", (draft_id, self.token))
                self.hoja._audit(conn, KEY, self.hoja.current_user, "cargado_siesa", draft_id,
                                 {"recibo": receipt, "datos": json.loads(record["data"]) if record else {}})
                outcome = "ok"
            elif status == NEEDS_CORRECTION:
                conn.execute("UPDATE alegra_borradores SET status='error', error=? WHERE id=? AND attempt=?",
                             (error or "Siesa rechazó el pago", draft_id, self.token))
                outcome = "errors"
            else:
                conn.execute("UPDATE alegra_borradores SET status='revisar', error=? WHERE id=? AND attempt=?",
                             (error, draft_id, self.token))
                outcome = "review"
        self.hoja._progress(KEY, outcome)


class SiesaHoja(AlegraPagos):
    def __init__(self, database, alegra, *, runtime_factory, client_factory=None, simulated=False, **kwargs):
        super().__init__(database, companies={KEY: {"name": "Siesa Alianza", "env": "SIESA"}},
                         api_factory=lambda key: None, **kwargs)
        self.alegra, self.runtime_factory, self.client_factory = alegra, runtime_factory, client_factory
        self.simulated = simulated
        self.current_user = ""

    # -- conexión y catálogos
    def _mapping(self, runtime):
        return MappingConfig.load(runtime.mapping_file)

    def connection(self, key):
        self.company(key)
        runtime = self.runtime_factory(True)
        reason = ""
        if not runtime.allow_send:
            reason = "El envío a Siesa está bloqueado en el servidor (SIESA_ALLOW_SEND)."
        elif not self.client_factory and not (runtime.siesa_connikey and runtime.siesa_connitoken and runtime.siesa_id_compania):
            reason = "Faltan las credenciales de Siesa en el servidor."
        elif missing := [name for name in SEND_SETTINGS if not os.getenv(name)]:
            reason = "Falta parametrizar en el servidor: " + ", ".join(missing) + "."
        return {"configured": not reason, "simulated": self.simulated, "reason": reason}

    def check_connection(self, key):
        raise PagosError("No disponible en Siesa", 404)

    def catalogs(self, key):
        """Listas para autocompletar: las de la hoja de Alianza (la misma que usa Siesa)."""
        self.company(key)
        source = self.alegra.catalogs("alianza") if "alianza" in self.alegra.companies else {"catalogs": {}}
        mapping = self._mapping(self.runtime_factory(True))
        catalogs = {kind: source["catalogs"].get(kind, []) for kind in ("cuenta_bancaria", "centro_costos", "concepto")}
        catalogs["contacto"] = [{"label": name, "id": ""} for name in mapping.contact_third_parties]
        return {"catalogs": catalogs, "fixed": {"tipo": [mapping.required_transaction_type or "Ingreso"], "metodo": list(METHODS)}}

    def refresh_catalogs(self, key, *, force=False, user=""):
        return None

    def _unavailable(self, *args, **kwargs):
        raise PagosError("No disponible en Siesa", 404)

    import_from_alegra = import_catalogs = add_catalog_entry = _unavailable
    registered = registered_detail = report = _unavailable

    def template(self, key):
        self.company(key)
        content = hoja_excel.write_xlsx(HEADERS, [24, 12, 30, 18, 18, 20, 36, 10, 14, 24, 24])
        return {"name": "Plantilla_subir_pagos_Siesa.xlsx", "content": base64.b64encode(content).decode("ascii")}

    # -- validación: la misma del módulo Siesa
    def _lookup(self, conn, key):
        runtime = self.runtime_factory(True)
        mapping = self._mapping(runtime)
        return {"mapping": mapping, "validator": PaymentValidator(mapping.required_transaction_type),
                "state": SyncState(runtime.state_file)}

    @staticmethod
    def _cells(row):
        return [row.get(key, "") for key, _ in SHEET_FIELDS]

    def validate(self, row, lookup, contact_id=""):
        mapping, issues, resolved = lookup["mapping"], [], {}
        if not any(str(row.get(key, "")).strip() for key, _ in SHEET_FIELDS):
            return ["Fila vacía"], resolved
        try:
            payment = _row_to_canonical(HEADERS, self._cells(row), mapping, 2)
        except ValueError as error:
            return [str(error)], resolved
        resolved = {"valor": payment.amount, "cantidad": payment.quantity}
        if normalize(row.get("contacto")) not in {normalize(name) for name in mapping.contact_third_parties}:
            issues.append("Contacto sin tercero en Siesa (por ahora solo «" + "», «".join(mapping.contact_third_parties) + "»)")
        seen = set()
        for issue in lookup["validator"].validate(payment):
            label = FIELD_NAMES.get(issue.field, issue.field)
            if issue.field in ("identity_type", "identity_number", "first_name") and issues:
                continue
            message = {"campo requerido": "falta", "debe ser mayor que cero": "debe ser mayor que cero"}.get(issue.message, issue.message)
            if issue.field == "transaction_type":
                message = f"debe ser «{mapping.required_transaction_type or 'Ingreso'}» (Siesa solo recibe ingresos)"
            text = f"{label}: {message}"
            if text not in seen:
                seen.add(text)
                issues.append(text)
        if not issues:
            try:
                build_payload(payment, mapping)
            except (ValueError, RuntimeError) as error:
                issues.append(str(error))
        key = payment.idempotency_key()
        if lookup["state"].contains(key):
            issues.append("Este pago ya se cargó en Siesa")
        elif lookup["state"].get("uncertain_receipts", {}).get(key):
            issues.append("Siesa no confirmó un envío anterior de este pago: revísalo en Siesa")
        return issues, resolved

    # -- envío
    def resolve_review(self, key, draft_id, action, user, alegra_id=""):
        """Siesa no confirmó: la fila se puede volver a la hoja; el estado de Siesa decide si se reenvía."""
        if action != "reintentar":
            raise PagosError("Revisa el recibo en «Pagos registrados» de Siesa Alianza")
        return super().resolve_review(key, draft_id, action, user)

    def start_send(self, key, user):
        self.company(key)
        if self.connection(key)["reason"]:
            raise PagosError(self.connection(key)["reason"], 503)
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
                    data = json.loads(record["data"])
                    if not self.validate(data, lookup)[0]:
                        ready.append((record["id"], data))
                for draft_id, _ in ready:
                    conn.execute("UPDATE alegra_borradores SET status='enviando', attempt=?, error='' WHERE id=?", (token, draft_id))
                self._audit(conn, key, user, "envio_iniciado", token, {"filas": len(ready), "simulado": self.simulated})
        if not claimed:
            raise PagosError("Ya hay un envío en curso", 409)
        if not ready:
            self._release(key, token)
            raise PagosError("No hay filas listas para enviar. Corrige las que tienen avisos.")
        state = {"running": True, "token": token, "total": len(ready), "done": 0, "ok": 0, "errors": 0, "review": 0,
                 "started_by": user, "started_at": now, "finished_at": None, "simulated": self.simulated, "error": ""}
        with self.jobs_lock:
            self.jobs[key] = state
        if self.background:
            threading.Thread(target=self._run_siesa, args=(key, token, ready, user), daemon=True).start()
        else:
            self._run_siesa(key, token, ready, user)
        return self.job(key)

    def _run_siesa(self, key, token, ready, user):
        self.current_user = user
        error = ""
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "subir_pagos_beta.csv"
                with path.open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(HEADERS)
                    for _, data in ready:
                        writer.writerow(self._cells(data))
                runtime = replace(self.runtime_factory(True), dry_run=False, input_csv=str(path), sheets_csv_url=None)
                rows = {index + 2: draft_id for index, (draft_id, _) in enumerate(ready)}
                service = PaymentSyncService(runtime, self._mapping(runtime),
                                             client=self.client_factory() if self.client_factory else None,
                                             sheet_writer=DraftStatusWriter(self, token, rows))
                service.sync(dry_run=False)
        except SendCooldownError as exc:
            minutes = max(1, round(exc.retry_after_seconds / 60))
            error = f"Siesa pide esperar {minutes} min entre envíos (también cuenta el módulo «Subir pagos»). Intenta de nuevo luego."
        except Exception as exc:  # Nunca dejar filas en «enviando».
            error = f"No se pudo enviar: {exc}"
        finally:
            with self.db.transaction() as conn:
                left = conn.execute("UPDATE alegra_borradores SET status='borrador' WHERE company=? AND attempt=? AND status='enviando'",
                                    (key, token)).rowcount
                state = self.job(key)
                self._audit(conn, key, user, "envio_terminado", token,
                            {**{k: state.get(k) for k in ("total", "ok", "errors", "review")}, "sin_enviar": left, "error": error})
            with self.jobs_lock:
                self.jobs[key].update(running=False, finished_at=int(self.clock()), error=error,
                                      done=self.jobs[key]["total"])
            self._release(key, token)


def normalize(value):
    from .models import normalize_header
    return normalize_header(str(value or ""))
