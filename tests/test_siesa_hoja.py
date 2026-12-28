import json
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from siesa_payments.alegra_pagos import AlegraPagos, PagosError, SimulatedAlegra
from siesa_payments.config import RuntimeConfig
from siesa_payments.database import Database
from siesa_payments.siesa_hoja import SEND_SETTINGS, SiesaHoja
from siesa_payments.siesa_hub import SiesaResponse

USER = 'contabilidad@example.test'


def pago(**values):
    base = {'cuenta_bancaria': 'BANCOLOMBIA', 'fecha': '2026-12-28', 'contacto': 'Consumidor Final', 'tipo': 'Ingreso',
            'metodo': 'Transferencia', 'concepto': '280505 DE CLIENTES', 'cantidad': '1', 'valor': '100'}
    return {**base, **values}


class FakeSiesa:
    sent = []

    def connection_summary(self):
        return {}

    def register_cash_receipt(self, connector_id, payload, key):
        FakeSiesa.sent.append(key)
        return SiesaResponse(ok=True, status_code=200, data={'recibo': f'RC-{len(FakeSiesa.sent)}'}, raw_body='')


class SiesaHojaTest(TestCase):
    def setUp(self):
        folder = Path(tempfile.mkdtemp())
        self.db = Database('sqlite:///' + str(folder / 'db.sqlite'))
        self.db.initialize()
        FakeSiesa.sent = []
        self.cooldown = 0
        self.runtime = lambda send: replace(RuntimeConfig.from_env(), dry_run=not send, allow_send=True,
                                            send_cooldown_minutes=self.cooldown, input_csv=None, sheets_csv_url=None,
                                            state_file=folder / 'state.json', log_file=folder / 'audit.jsonl')
        self.log = folder / 'audit.jsonl'
        self.env = patch.dict('os.environ', {name: 'X' for name in SEND_SETTINGS})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.hoja = SiesaHoja(self.db, AlegraPagos(self.db, api_factory=lambda key: SimulatedAlegra()),
                              runtime_factory=self.runtime, client_factory=FakeSiesa, simulated=True, background=False)

    def rows(self):
        return self.hoja.drafts('siesa')['rows']

    def test_validates_like_the_siesa_module(self):
        self.hoja.save_drafts('siesa', [{'data': pago()}, {'data': pago(contacto='Juan Pérez', tipo='Egreso', concepto='')}], USER)
        ready, bad = self.rows()
        self.assertTrue(ready['ready'])
        self.assertEqual(ready['total'], '100')
        self.assertFalse(bad['ready'])
        self.assertTrue(any('Contacto sin tercero en Siesa' in issue for issue in bad['issues']))
        self.assertTrue(any('Concepto' in issue for issue in bad['issues']))
        self.assertTrue(any('«Ingreso»' in issue for issue in bad['issues']))

    def test_send_creates_the_receipt_removes_the_row_and_blocks_a_repeat(self):
        self.hoja.save_drafts('siesa', [{'data': pago()}, {'data': pago(contacto='Juan Pérez')}], USER)
        job = self.hoja.start_send('siesa', USER)
        self.assertEqual((job['ok'], job['errors'], job['error']), (1, 0, ''))
        self.assertEqual(len(FakeSiesa.sent), 1)
        self.assertEqual([row['data']['contacto'] for row in self.rows()], ['Juan Pérez'])
        events = [json.loads(line) for line in self.log.read_text(encoding='utf-8').splitlines()]
        self.assertIn('sent', [event['status'] for event in events])  # queda en «Pagos registrados» de Siesa
        # El mismo pago otra vez: ya está cargado en Siesa y no se reenvía.
        self.hoja.save_drafts('siesa', [{'data': pago()}], USER)
        repeated = [row for row in self.rows() if row['data']['contacto'] == 'Consumidor Final'][0]
        self.assertIn('Este pago ya se cargó en Siesa', repeated['issues'])
        with self.assertRaises(PagosError):
            self.hoja.start_send('siesa', USER)

    def test_cooldown_returns_rows_to_the_sheet(self):
        self.cooldown = 15
        self.hoja.save_drafts('siesa', [{'data': pago()}], USER)
        self.hoja.start_send('siesa', USER)
        self.hoja.save_drafts('siesa', [{'data': pago(valor='200')}], USER)
        job = self.hoja.start_send('siesa', USER)
        self.assertIn('esperar', job['error'])
        self.assertEqual([row['status'] for row in self.rows()], ['borrador'])

    def test_connection_explains_what_is_missing(self):
        with patch.dict('os.environ', {'SIESA_ID_BANCO': ''}):
            self.assertIn('SIESA_ID_BANCO', self.hoja.connection('siesa')['reason'])
        with self.assertRaises(PagosError):
            self.hoja.registered('siesa', {})
        self.assertEqual(self.hoja.catalogs('siesa')['catalogs']['contacto'][0]['label'], 'Consumidor Final')
