import http.client
import json
import tempfile
import threading
from datetime import datetime
from decimal import Decimal
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import base64
import io
import zipfile

from siesa_payments import hoja_excel, web_server
from siesa_payments.alegra_pagos import (AlegraApi, AlegraApiError, AlegraPagos, PagosError, SimulatedAlegra, parse_amount,
                                         parse_catalog_csv, parse_date)
from siesa_payments.application import Application
from siesa_payments.auth import can_open, can_send, normalize_companies, password_hash
from siesa_payments.database import Database

# Pestaña «ID» como la exporta Google: encabezado en la fila 2 (Alianza, Lidera y Prosperar).
ID_CSV = (",,,,,,,,,,,,,,,,,,,\n"
          ",Cuenta bancaria ,Id cuenta bancaria (bankAccount),,Centro de costos,Id Centro de costos (costCenter),,Concepto,"
          "Id Concepto (categories),,Metodo de pago,,,CONTACTO,Tipo de persona *,Responsabilidad tributaria *,Municipio / Departamento,,Name,ID\n"
          ",CAJAS MENORES,1,,0,0,,1 ACTIVO,6159,,Efectivo,cash,,TIPO,Persona jurídica,Responsable de IVA,\"Abejorral, Antioquia\",,Consumidor Final,1\n"
          ",BANCOLOMBIA 4204,3,,Gerencia,7,,28150501 CENTRO DE CONCILIACION,6948,,Transferencia,transfer,,CREAR,,,\"Bogotá, D.C., Bogotá\",,ANA PÉREZ,526\n"
          ",,,,,,,\"24080112 IVA POR DEVOLUCONES EN COMPRAS 1,6%\",8151,,,,,,,,,,ANA PÉREZ,1650\n")
# Antiguo: encabezado en la fila 1, contactos activos en «CLIENTE ACTIVOS» y municipios en la fila 2.
ANTIGUO_CSV = (",Cuenta bancaria ,Id cuenta bancaria (bankAccount),,Centro de costos,Id Centro de costos (costCenter),,Concepto,"
               "Id Concepto (categories),,Metodo de pago,,,,Contacto (clientes),,CLIENTE ACTIVOS,ID,ID REPETIDOS,,,,,\n"
               ",CAJA GENERAL BOGOTÁ,1,,MARKETING,1,,Otros gastos,35,,Efectivo,cash,,CLIENTE PRUEBA 1,1,,JOSE RODRIGUEZ,3,,,CONTACTO,"
               "Tipo de persona *,Responsabilidad tributaria *,Municipio / Departamento\n"
               ",BANCO CAJA SOCIAL,2,,,,,\"11,5 - Provisiones laborales\",5242,,,,,,,,MILLER GUTIERREZ,4,,,TIPO,Persona jurídica,,\"Abejorral, Antioquia\"\n")
USER = 'contabilidad@example.test'


def row(**values):
    base = {'cuenta_bancaria': 'BANCOLOMBIA 4204', 'fecha': '2026-12-23', 'contacto': 'Consumidor Final', 'tipo': 'Ingreso',
            'metodo': 'Transferencia', 'concepto': '1 ACTIVO', 'cantidad': '1', 'valor': '150.000', 'nota': 'Recibo 1',
            'observaciones': 'Obs'}
    return {**base, **values}


def excel_file(rows):
    """Un .xlsx como lo guarda Excel: textos compartidos, números y fechas como número de serie."""
    strings, cells_xml = [], []
    for r, values in enumerate(rows, 1):
        cells = []
        for c, value in enumerate(values):
            ref = f"{chr(65 + c)}{r}"
            if value is None:
                continue
            if isinstance(value, (int, float)):
                cells.append(f'<c r="{ref}"><v>{value}</v></c>')
            else:
                strings.append(value)
                cells.append(f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>')
        cells_xml.append(f'<row r="{r}">{"".join(cells)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    shared = "".join(f"<si><t>{text}</t></si>" for text in strings)
    files = {
        "xl/workbook.xml": f'<workbook {ns} xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                           '<sheets><sheet name="Pagos" sheetId="1" r:id="rId7"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                                      '<Relationship Id="rId7" Type="worksheet" Target="worksheets/hoja2.xml"/></Relationships>',
        "xl/sharedStrings.xml": f"<sst {ns}>{shared}</sst>",
        "xl/worksheets/hoja2.xml": f'<worksheet {ns}><sheetData>{"".join(cells_xml)}</sheetData></worksheet>',
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as book:
        for name, text in files.items():
            book.writestr(name, text)
    return buffer.getvalue()


class FailingApi(SimulatedAlegra):
    def __init__(self, error):
        super().__init__()
        self.error = error

    def create_payment(self, body):
        self.calls.append(("payments", body))
        raise self.error


class ValuesTests(TestCase):
    def test_amounts_accept_colombian_formats_and_reject_the_rest(self):
        for text, expected in [('150000', '150000'), ('150.000', '150000'), ('$ 1.250.000,50', '1250000.50'),
                               ('1250000.5', '1250000.5'), (' 2,5 ', '2.5')]:
            self.assertEqual(parse_amount(text), Decimal(expected), text)
        for text in ['', '0', '-5', 'abc', '1,234,5', 'NaN', 'Infinity', '1.005,123']:
            self.assertIsNone(parse_amount(text), text)
        self.assertEqual(parse_date('23/12/2026'), '2026-12-23')
        self.assertIsNone(parse_date('2026-02-30'))

    def test_catalog_csv_reads_both_sheet_layouts(self):
        parsed = parse_catalog_csv(ID_CSV)
        self.assertEqual(parsed['cuenta_bancaria'], [('CAJAS MENORES', '1'), ('BANCOLOMBIA 4204', '3')])
        self.assertEqual(parsed['centro_costos'], [('Gerencia', '7')])  # «0» no es un centro de costos
        self.assertEqual(parsed['concepto'][2], ('24080112 IVA POR DEVOLUCONES EN COMPRAS 1,6%', '8151'))
        self.assertEqual(parsed['contacto'], [('Consumidor Final', '1'), ('ANA PÉREZ', '526'), ('ANA PÉREZ', '1650')])
        self.assertEqual(parsed['municipio'], [('Abejorral, Antioquia', 'Abejorral, Antioquia'), ('Bogotá, D.C., Bogotá', 'Bogotá, D.C., Bogotá')])
        antiguo = parse_catalog_csv(ANTIGUO_CSV)
        self.assertEqual(antiguo['contacto'], [('JOSE RODRIGUEZ', '3'), ('MILLER GUTIERREZ', '4')])
        self.assertEqual(antiguo['concepto'], [('Otros gastos', '35'), ('11,5 - Provisiones laborales', '5242')])
        self.assertEqual(antiguo['municipio'], [('Abejorral, Antioquia', 'Abejorral, Antioquia')])

    def test_permissions_by_role_and_company(self):
        admin = {'role': 'administrador', 'companies': 'lidera'}
        accounting = {'role': 'contabilidad', 'companies': 'lidera,siesa_alianza'}
        entry = {'role': 'digitador', 'companies': '*'}
        legacy = {'role': 'usuario', 'companies': '*'}
        self.assertTrue(can_send(admin, 'prosperar'))
        self.assertTrue(can_send(accounting, 'lidera'))
        self.assertFalse(can_open(accounting, 'alianza'))
        self.assertTrue(can_open(entry, 'alianza'))
        self.assertFalse(can_send(entry, 'alianza'))
        self.assertTrue(can_send(legacy, 'siesa_alianza'))
        self.assertFalse(can_open(None, 'lidera'))
        self.assertEqual(normalize_companies(['lidera', 'alianza', 'lidera']), 'alianza,lidera')
        self.assertEqual(normalize_companies(['siesa_alianza', 'antiguo', 'lidera', 'alianza', 'prosperar']), '*')
        for bad in ([], ['otra'], 'x', [1]):
            with self.assertRaises(ValueError):
                normalize_companies(bad)


class PagosTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database('sqlite:///' + str(Path(self.tmp.name) / 'db.sqlite'))
        self.db.initialize()
        self.now = datetime(2026, 12, 23, 15).timestamp()
        self.api = SimulatedAlegra()
        self.pagos = AlegraPagos(self.db, api_factory=lambda key: self.api, csv_fetcher=lambda *_: ID_CSV,
                                 clock=lambda: self.now, background=False)
        self.pagos.import_catalogs('lidera', USER)

    def save(self, *rows):
        return self.pagos.save_drafts('lidera', [{'data': data} for data in rows], USER)['rows']

    def test_payments_are_imported_from_excel_or_csv_without_saving(self):
        header = ['Cuenta bancaria', 'Fecha', 'Contacto', 'Tipo de transacción', 'Método de pago', 'Centro de costos',
                  'Concepto', 'Cantidad', 'Valor', 'Nota', 'Observaciones']
        content = excel_file([['Pagos de diciembre'], header,
                              ['BANCOLOMBIA 4204', 46379, 'Consumidor Final', 'Ingreso', 'Transferencia', None, '1 ACTIVO', 1, 150000.0, 'Recibo 9', 'Obs'],
                              [], ['CAJAS MENORES', '23/12/2026', 'Consumidor Final', 'Egreso', 'Efectivo', None, '1 ACTIVO', 2, 1250.5, None, None]])
        data = self.pagos.parse_import('lidera', 'pagos.xlsx', base64.b64encode(content).decode(), USER)
        self.assertTrue(data['headers'])
        self.assertEqual(data['missing'], [])
        first, second = data['rows']
        self.assertEqual((first['fecha'], first['valor'], first['cantidad'], first['nota']), ('2026-12-23', '150000', '1', 'Recibo 9'))
        self.assertEqual((second['fecha'], second['valor'], second['cantidad'], second['tipo']), ('2026-12-23', '1250.5', '2', 'Egreso'))
        self.assertEqual(self.pagos.drafts('lidera')['rows'], [])  # solo se leen; la hoja las guarda al mostrarlas
        self.assertTrue(self.save(first)[0]['ready'])
        # CSV de Excel en español (punto y coma) y sin encabezados: columnas en el orden de la hoja.
        csv_text = 'BANCOLOMBIA 4204;23/12/2026;Consumidor Final;Ingreso;Transferencia;;1 ACTIVO;1;150.000;Nota;Obs\n'
        data = self.pagos.parse_import('lidera', 'pagos.csv', base64.b64encode(csv_text.encode('cp1252')).decode(), USER)
        self.assertFalse(data['headers'])
        self.assertEqual((data['rows'][0]['valor'], data['rows'][0]['fecha']), ('150.000', '2026-12-23'))
        bad = [('pagos.xlsx', b'PK no es zip'), ('pagos.pdf', b'%PDF-1.4'), ('pagos.csv', b''),
               ('pagos.xlsx', excel_file([header])), ('pagos.xlsx', excel_file([header, header]))]
        for name, raw_content in bad:
            with self.assertRaises(PagosError, msg=name):
                self.pagos.parse_import('lidera', name, base64.b64encode(raw_content).decode(), USER)
        with self.assertRaises(PagosError):
            self.pagos.parse_import('lidera', 'x.xlsx', 'no es base64!', USER)

    def test_excel_files_with_entities_or_too_big_are_rejected(self):
        evil = excel_file([['Cuenta bancaria', 'Fecha', 'Contacto']]).replace(b'', b'')
        buffer = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(evil)) as source, zipfile.ZipFile(buffer, 'w') as target:
            for item in source.infolist():
                data = source.read(item)
                if item.filename == 'xl/sharedStrings.xml':
                    data = b'<!DOCTYPE sst [<!ENTITY a "aaaa">]>' + data
                target.writestr(item, data)
        with self.assertRaises(hoja_excel.ArchivoError):
            hoja_excel.read_table('x.xlsx', buffer.getvalue())
        with self.assertRaises(hoja_excel.ArchivoError):
            hoja_excel.read_table('x.csv', b'a' * (hoja_excel.MAX_FILE_BYTES + 1))

    def test_template_has_the_sheet_columns_and_can_be_read_back(self):
        template = self.pagos.template('lidera')
        content = base64.b64decode(template['content'])
        self.assertTrue(template['name'].endswith('.xlsx'))
        header = [hoja_excel.cell_text(cell) for cell in hoja_excel.read_table('p.xlsx', content)[0]]
        self.assertEqual(header[:3], ['Cuenta bancaria', 'Fecha', 'Contacto'])
        self.assertEqual(len(header), 21)
        # La plantilla llena (con el bloque de contacto nuevo) se vuelve a importar tal cual.
        values = {'Cuenta bancaria': 'BANCOLOMBIA 4204', 'Fecha': '23/12/2026', 'Contacto': '', 'Tipo de transacción': 'Ingreso',
                  'Método de pago': 'Transferencia', 'Concepto': '1 ACTIVO', 'Cantidad': 1, 'Valor': 150000, 'Cliente': 'CREAR',
                  'Tipo': 'Cliente', 'Nombre': 'ANA'}
        filled = excel_file([header, [values.get(label) for label in header]])
        data = self.pagos.parse_import('lidera', 'p.xlsx', base64.b64encode(filled).decode(), USER)
        imported = data['rows'][0]
        self.assertEqual((data['missing'], imported['tipo'], imported['tipo_contacto'], imported['cliente'], imported['nombre']),
                         ([], 'Ingreso', 'Cliente', 'CREAR', 'ANA'))

    def test_rows_keep_the_order_saved_from_the_sheet(self):
        a, b, c = self.save(row(valor='1'), row(valor='2'), row(valor='3'))
        self.assertEqual(self.pagos.reorder_drafts('lidera', [c['id'], a['id']], USER), {'ordered': 2})
        self.assertEqual([d['data']['valor'] for d in self.pagos.drafts('lidera')['rows']], ['3', '1', '2'])
        self.assertEqual(self.pagos.reorder_drafts('lidera', ['f' * 32, b['id']], USER), {'ordered': 1})
        self.assertEqual([d['data']['valor'] for d in self.pagos.drafts('lidera')['rows']], ['2', '3', '1'])
        for bad in ('x', [1], [a['id'], a['id']], ['no-es-id']):
            with self.assertRaises(PagosError):
                self.pagos.reorder_drafts('lidera', bad, USER)

    def test_rows_are_validated_against_the_catalogs(self):
        good, bad = self.save(row(), row(cuenta_bancaria='OTRO BANCO', valor='', tipo='Venta', concepto='1 activo'))
        self.assertTrue(good['ready'])
        self.assertEqual(good['total'], '150000')
        self.assertEqual(bad['issues'], ['Cuenta bancaria «OTRO BANCO» no está en el catálogo', 'Escoge Ingreso o Egreso', 'Falta el valor'])
        repeated = self.save(row(contacto='ANA PÉREZ'), row(contacto='ANA PÉREZ · ID 1650'))
        self.assertIn('Contacto «ANA PÉREZ» no está en el catálogo', repeated[0]['issues'])
        self.assertTrue(repeated[1]['ready'])
        summary = self.pagos.drafts('lidera')['summary']
        self.assertEqual((summary['rows'], summary['ready'], summary['ingresos']), (4, 2, '300000'))

    def test_send_posts_the_make_payment_body_and_moves_the_row_to_registered(self):
        self.save(row(centro_costos='Gerencia', cantidad='2'), row(tipo='Egreso', metodo='Efectivo', valor='20000'))
        job = self.pagos.start_send('lidera', USER)
        self.assertEqual((job['total'], job['ok'], job['running']), (2, 2, False))
        self.assertEqual(self.api.calls[0], ('payments', {
            'bankAccount': {'id': 3}, 'client': {'id': 1}, 'date': '2026-12-23', 'paymentMethod': 'transfer',
            'observations': 'Registrado desde Avanzar Services', 'anotation': 'Recibo 1', 'type': 'in',
            'categories': [{'id': 6159, 'quantity': 2, 'price': 150000, 'observations': 'Obs'}],
            'costCenter': {'id': 7}}))
        self.assertNotIn('comments', self.api.calls[0][1])  # solo queda «Registrado desde Avanzar Services»
        self.assertEqual(self.api.calls[1][1]['type'], 'out')
        self.assertEqual(self.pagos.drafts('lidera')['rows'], [])
        registered = self.pagos.registered('lidera', {})
        self.assertEqual(registered['total'], 2)
        first = [item for item in registered['items'] if item['kind'] == 'in'][0]
        self.assertEqual((first['amount'], first['sent_by'], first['created_by'], first['simulated']), ('300000', USER, USER, True))
        detail = self.pagos.registered_detail('lidera', first['id'])
        self.assertEqual(detail['request']['pago']['bankAccount'], {'id': 3})
        self.assertIn('pago_registrado', [event['action'] for event in detail['events']])

    def test_create_contact_first_and_reuse_it_when_the_payment_must_be_retried(self):
        new = row(contacto='', cliente='crear', tipo_contacto='Cliente / Proveedor', tipo_identificacion='NIT - Número de identificación tributaria',
                  numero_identificacion='900123456-7', nombre='EMPRESA', apellido='SAS', tipo_persona='Persona jurídica',
                  responsabilidad='Responsable de IVA', municipio='Abejorral, Antioquia', direccion='Calle 1')
        self.assertTrue(self.save(new)[0]['ready'])
        self.api = FailingApi(AlegraApiError('timeout', definitive=False))
        job = self.pagos.start_send('lidera', USER)
        self.assertEqual(job['review'], 1)
        contact = self.api.calls[0]
        self.assertEqual(contact, ('contacts', {
            'name': 'EMPRESA SAS', 'type': ['client', 'provider'],
            'identificationObject': {'type': 'NIT', 'number': '900123456-7'}, 'kindOfPerson': 'LEGAL_ENTITY',
            'ignoreRepeated': True, 'statementAttached': 'yes', 'regime': 'COMMON_REGIME',
            'address': {'address': 'Calle 1', 'city': 'Abejorral', 'department': 'Antioquia', 'country': 'Colombia'}}))
        draft = self.pagos.drafts('lidera')['rows'][0]
        self.assertEqual(draft['status'], 'revisar')
        self.assertTrue(draft['contact_created'])
        with self.assertRaises(PagosError):  # Por revisar: no se edita ni se borra.
            self.pagos.delete_draft('lidera', draft['id'], USER)
        self.assertEqual(self.pagos.save_drafts('lidera', [{'id': draft['id'], 'data': new}], USER)['blocked'], 1)
        self.pagos.resolve_review('lidera', draft['id'], 'reintentar', USER)
        self.api = SimulatedAlegra()
        self.assertEqual(self.pagos.start_send('lidera', USER)['ok'], 1)
        self.assertEqual([call[0] for call in self.api.calls], ['payments'])  # No crea el contacto otra vez.
        self.assertEqual(self.api.calls[0][1]['client'], {'id': 9001})

    def test_rejections_keep_the_row_with_the_error_and_nothing_is_sent_twice(self):
        self.save(row())
        self.api = FailingApi(AlegraApiError('Alegra respondió 400: categoría inactiva', definitive=True, status=400))
        self.assertEqual(self.pagos.start_send('lidera', USER)['errors'], 1)
        draft = self.pagos.drafts('lidera')['rows'][0]
        self.assertEqual((draft['status'], draft['ready']), ('error', True))
        self.assertIn('categoría inactiva', draft['error'])
        self.pagos.save_drafts('lidera', [{'id': draft['id'], 'data': row(valor='1')}], USER)
        self.assertEqual(self.pagos.drafts('lidera')['rows'][0]['status'], 'borrador')
        with self.assertRaises(PagosError):  # Sin filas listas no se envía nada.
            self.pagos.save_drafts('lidera', [{'id': draft['id'], 'data': row(valor='')}], USER)
            self.pagos.start_send('lidera', USER)

    def test_manual_resolution_and_a_second_concurrent_send_is_refused(self):
        self.save(row())
        self.api = FailingApi(AlegraApiError('sin respuesta', definitive=False))
        self.pagos.start_send('lidera', USER)
        draft = self.pagos.drafts('lidera')['rows'][0]
        with self.assertRaises(PagosError):
            self.pagos.resolve_review('lidera', draft['id'], 'registrado', USER, 'abc')
        self.pagos.resolve_review('lidera', draft['id'], 'registrado', USER, '777')
        self.assertEqual(self.pagos.registered('lidera', {})['items'][0]['alegra_id'], '777')
        with self.db.transaction() as conn:
            conn.execute("UPDATE alegra_envios SET locked_until=? WHERE company='lidera'", (int(self.now) + 60,))
        self.save(row())
        with self.assertRaises(PagosError) as caught:
            self.pagos.start_send('lidera', USER)
        self.assertEqual(caught.exception.status, 409)

    def test_catalog_entries_are_unique_by_name_and_id(self):
        self.assertEqual(self.pagos.add_catalog_entry('lidera', 'concepto', ' 61555005  COSTOS RCH ', '9297', USER),
                         {'kind': 'concepto', 'name': '61555005 COSTOS RCH', 'id': '9297'})
        for name, external in [('61555005 costos rch', '9300'), ('Otro', '9297'), ('Otro', 'abc'), ('', '1')]:
            with self.assertRaises(PagosError):
                self.pagos.add_catalog_entry('lidera', 'concepto', name, external, USER)
        # Volver a importar la hoja conserva lo agregado en la aplicación.
        self.pagos.import_catalogs('lidera', USER)
        names = [item['name'] for item in self.pagos.catalogs('lidera')['catalogs']['concepto']]
        self.assertIn('61555005 COSTOS RCH', names)

    def test_report_counts_income_and_expenses_by_month(self):
        self.save(row(valor='100000'), row(tipo='Egreso', valor='40000'), row(fecha='2026-11-02', valor='60000'))
        self.pagos.start_send('lidera', USER)
        report = self.pagos.report('lidera', {})
        self.assertEqual(report['cards'], {'total': '200000', 'count': 3, 'average': '66666.67',
                                           'ingresos': {'valor': '160000', 'cantidad': 2}, 'egresos': {'valor': '40000', 'cantidad': 1}})
        self.assertEqual(len(report['months']), 12)
        self.assertEqual(report['months'][0]['label'], 'Ene 2026')
        self.assertEqual(report['months'][-1]['total'], {'valor': '140000', 'cantidad': 2})
        self.assertEqual(report['months'][-2]['ingresos'], {'valor': '60000', 'cantidad': 1})
        november = self.pagos.report('lidera', {'anio': '2026', 'mes': '11'})
        self.assertEqual((november['desde'], november['hasta'], november['cards']['count']), ('2026-11-01', '2026-11-30', 1))
        self.assertEqual(self.pagos.registered('lidera', {'tipo': 'out'})['total'], 1)

    def test_opening_the_sheet_does_not_wait_for_alegra(self):
        release, started = threading.Event(), threading.Event()

        class SlowApi(SimulatedAlegra):
            simulated = False

            def catalogs(self):
                started.set()
                release.wait(5)
                return {'cuenta_bancaria': [('BANCO NUEVO', '77')], 'concepto': [('1 ACTIVO', '5001')], 'centro_costos': []}

        api = SlowApi()
        pagos = AlegraPagos(self.db, api_factory=lambda key: api, clock=lambda: self.now, background=True)
        before = [item['name'] for item in pagos.catalogs('lidera')['catalogs']['cuenta_bancaria']]
        self.assertTrue(started.wait(2))  # Alegra se consulta por detrás...
        self.assertNotIn('BANCO NUEVO', before)  # ...y la hoja respondió con lo guardado sin esperarla.
        release.set()
        for _ in range(50):
            if not pagos._refreshing:
                break
            threading.Event().wait(0.05)
        self.assertEqual([item['name'] for item in pagos.catalogs('lidera')['catalogs']['cuenta_bancaria']], ['BANCO NUEVO'])

    def test_alegra_accounts_refresh_by_themselves(self):
        class RealApi(SimulatedAlegra):
            simulated = False

            def __init__(self):
                super().__init__()
                self.banks, self.reads = [('BANCOLOMBIA 4204', '3')], 0

            def catalogs(self):
                self.reads += 1
                return {'cuenta_bancaria': list(self.banks), 'concepto': [('1 ACTIVO', '5001')], 'centro_costos': []}

        self.api = RealApi()
        def audits():
            with self.db.transaction() as conn:
                return conn.execute("SELECT COUNT(*) AS n FROM alegra_auditoria WHERE action='catalogos_alegra'").fetchone()['n']
        banks = lambda: [item['name'] for item in self.pagos.catalogs('lidera')['catalogs']['cuenta_bancaria']]
        self.assertEqual(banks(), ['BANCOLOMBIA 4204'])  # La primera consulta reemplaza la hoja.
        self.api.banks.append(('Recaudadora Ecollect', '23'))
        self.assertEqual(banks(), ['BANCOLOMBIA 4204'])  # Antes de 10 minutos no vuelve a consultar.
        self.now += 601
        self.assertEqual(banks(), ['BANCOLOMBIA 4204', 'Recaudadora Ecollect'])
        self.now += 601
        banks()
        self.assertEqual((self.api.reads, audits()), (3, 2))  # Sin cambios no escribe ni audita.

    def test_catalogs_from_alegra_replace_the_sheet_and_keep_manual_entries(self):
        class RealApi(SimulatedAlegra):
            simulated = False

            def catalogs(self):
                return {'cuenta_bancaria': [('BANCOLOMBIA 4204', '3'), ('Recaudadora Ecollect', '23')],
                        'concepto': [('110510 CAJAS MENORES', '6163')], 'centro_costos': []}

            def contacts(self, progress):
                progress(30, 31)
                return [('Consumidor Final', '1'), ('NUEVO CLIENTE', '2700')]
        self.pagos.add_catalog_entry('lidera', 'concepto', '61555005 COSTOS RCH', '9297', USER)
        self.api = RealApi()
        counts = self.pagos.import_from_alegra('lidera', USER)
        self.assertEqual((counts['cuenta_bancaria'], counts['concepto'], counts['contacto']), (2, 1, 2))
        catalogs = self.pagos.catalogs('lidera')['catalogs']
        self.assertEqual([item['name'] for item in catalogs['cuenta_bancaria']], ['BANCOLOMBIA 4204', 'Recaudadora Ecollect'])
        self.assertEqual(sorted(item['name'] for item in catalogs['concepto']), ['110510 CAJAS MENORES', '61555005 COSTOS RCH'])
        self.assertEqual(len(catalogs['municipio']), 2)  # Los municipios siguen saliendo de la hoja.
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM alegra_catalogo WHERE kind='municipio'")
        self.pagos.import_from_alegra('lidera', USER)  # Una empresa conectada también recibe los municipios de la hoja.
        self.assertEqual(len(self.pagos.catalogs('lidera')['catalogs']['municipio']), 2)
        self.assertEqual(self.pagos.catalog_job('lidera')['count'], 2)
        self.api = SimulatedAlegra()
        with self.assertRaises(PagosError):  # La vista simulada no consulta Alegra.
            self.pagos.import_from_alegra('lidera', USER)

    def test_without_credentials_nothing_can_be_sent(self):
        pagos = AlegraPagos(self.db, api_factory=lambda key: None, background=False)
        self.save(row())
        with self.assertRaises(PagosError) as caught:
            pagos.start_send('lidera', USER)
        self.assertEqual(caught.exception.status, 503)
        with self.assertRaises(PagosError):
            pagos.drafts('otra')


class ApiTests(TestCase):
    def test_pasted_token_is_cleaned_and_missing_reason_is_explained(self):
        import os
        from siesa_payments.alegra_pagos import clean_secret
        jwt = 'eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxIn0.firma'
        for raw in (f' {jwt}\n', f'"{jwt}"', f'Bearer {jwt}', f'ALEGRA_API_TOKEN_LIDERA={jwt}', f"'{jwt} '"):
            self.assertEqual(clean_secret(raw, 'ALEGRA_API_TOKEN_LIDERA'), jwt)
        with tempfile.TemporaryDirectory() as folder:
            db = Database('sqlite:///' + str(Path(folder) / 'db.sqlite'))
            db.initialize()
            pagos = AlegraPagos(db)
            base = {k: v for k, v in os.environ.items() if not k.startswith('ALEGRA_API_')}
            with patch.dict(os.environ, {**base, 'ALEGRA_API_TOKEN_LIDERA': f'"{jwt}"'}, clear=True):
                self.assertTrue(pagos.connection('lidera')['configured'])
            with patch.dict(os.environ, {**base, 'ALEGRA_API_TOKEN_LIDERA': 'abc123corto'}, clear=True):
                info = pagos.connection('lidera')
                self.assertFalse(info['configured'])
                self.assertIn('ALEGRA_API_EMAIL_LIDERA', info['reason'])
                self.assertNotIn('abc123corto', info['reason'])
            with patch.dict(os.environ, base, clear=True):
                self.assertIn('no tiene la variable', pagos.connection('lidera')['reason'])

    def test_jwt_tokens_use_bearer_and_short_tokens_use_the_email(self):
        jwt = 'eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxIn0.firma'
        self.assertEqual(AlegraApi('', jwt).authorization, 'Bearer ' + jwt)
        self.assertEqual(AlegraApi('a@b.co', 'abc123').authorization, 'Basic YUBiLmNvOmFiYzEyMw==')
        with patch.dict('os.environ', {'ALEGRA_API_TOKEN_LIDERA': jwt, 'ALEGRA_API_EMAIL_LIDERA': ''}):
            self.assertIsInstance(AlegraPagos(None, companies={'lidera': {'env': 'LIDERA'}})._env_api('lidera'), AlegraApi)
        with patch.dict('os.environ', {'ALEGRA_API_TOKEN_LIDERA': 'abc123', 'ALEGRA_API_EMAIL_LIDERA': ''}):
            self.assertIsNone(AlegraPagos(None, companies={'lidera': {'env': 'LIDERA'}})._env_api('lidera'))


class PagosHTTPTests(TestCase):
    PASSWORD = 'Clave-de-prueba-segura-2026'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        env = patch.dict('os.environ', {'SIESA_ENV': 'qa', 'SIESA_STATE_FILE': str(root / 'state.json'),
                                        'SIESA_BOOTSTRAP_ADMIN_EMAIL': 'admin@example.test',
                                        'SIESA_BOOTSTRAP_ADMIN_PASSWORD_HASH': password_hash(self.PASSWORD), 'SIESA_ADMIN_EMAILS': ''})
        env.start()
        self.addCleanup(env.stop)
        self.app = Application(web_server.ROOT, database=Database('sqlite:///' + str(root / 'app.sqlite3')), sources=[], background=False)
        self.app.pagos = AlegraPagos(self.app.db, api_factory=lambda key: SimulatedAlegra(), csv_fetcher=lambda *_: ID_CSV, background=False)
        self.app.auth.add_user('digita@example.test', self.PASSWORD, 'digitador', name='Persona Digita', companies=['lidera'])
        app_patch = patch.object(web_server, 'APPLICATION', self.app)
        app_patch.start()
        self.addCleanup(app_patch.stop)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), web_server.AppHandler)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.addCleanup(self.tmp.cleanup)
        self.origin = f'http://127.0.0.1:{self.server.server_port}'

    def request(self, method, path, data=None, session=None):
        headers = {'Origin': self.origin}
        if session:
            headers.update({'Cookie': session[0], 'X-CSRF-Token': session[1]})
        if data is not None:
            headers['Content-Type'] = 'application/json'
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        conn.request(method, path, body=json.dumps(data) if data is not None else None, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        conn.close()
        return response.status, json.loads(raw) if raw.startswith(b'{') else raw

    def login(self, email):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        conn.request('POST', '/api/auth/login', body=json.dumps({'email': email, 'password': self.PASSWORD}),
                     headers={'Origin': self.origin, 'Content-Type': 'application/json'})
        response = conn.getresponse()
        data = json.loads(response.read())
        conn.close()
        return response.getheader('Set-Cookie').split(';')[0], data['csrf_token']

    def test_roles_and_companies_are_enforced_by_the_server(self):
        admin, entry = self.login('admin@example.test'), self.login('digita@example.test')
        self.assertEqual(self.request('POST', '/api/alegra/lidera/catalogos/importar', {}, admin)[0], 200)
        status, data = self.request('POST', '/api/alegra/lidera/filas', {'rows': [{'data': row()}]}, entry)
        self.assertEqual((status, data['rows'][0]['ready']), (200, True))
        self.assertFalse(self.request('GET', '/api/alegra/lidera/filas', session=entry)[1]['can_send'])
        self.assertEqual(self.request('POST', '/api/alegra/lidera/enviar', {}, entry)[0], 403)
        self.assertEqual(self.request('POST', '/api/alegra/lidera/catalogos', {'name': 'X', 'id': '1'}, entry)[0], 403)
        self.assertEqual(self.request('GET', '/api/alegra/alianza/filas', session=entry)[0], 403)
        self.assertEqual(self.request('GET', '/api/payments', session=entry)[0], 403)  # Siesa no asignado
        self.assertEqual(self.request('GET', '/api/alegra/siesa/filas', session=entry)[0], 403)  # Beta de Siesa tampoco
        self.assertEqual(self.request('POST', '/api/alegra/activate', {'tipo': 'alegra_lidera', 'activador': 'ON'}, entry)[0], 403)
        overview = self.request('GET', '/api/alegra/inicio', session=entry)[1]
        self.assertEqual(([item['key'] for item in overview['companies']], overview['siesa']), (['lidera'], False))
        csv = base64.b64encode('BANCOLOMBIA 4204;23/12/2026;Consumidor Final;Ingreso;Transferencia;;1 ACTIVO;1;5000;;\n'.encode()).decode()
        status, data = self.request('POST', '/api/alegra/lidera/filas/importar', {'name': 'p.csv', 'content': csv}, entry)
        self.assertEqual((status, data['rows'][0]['valor']), (200, '5000'))
        self.assertEqual(self.request('POST', '/api/alegra/alianza/filas/importar', {'name': 'p.csv', 'content': csv}, entry)[0], 403)
        saved = self.request('GET', '/api/alegra/lidera/filas', session=entry)[1]['rows']
        status, data = self.request('POST', '/api/alegra/lidera/filas/orden', {'ids': [saved[-1]['id']]}, entry)
        self.assertEqual((status, data['ordered']), (200, 1))
        self.assertEqual(self.request('POST', '/api/alegra/alianza/filas/orden', {'ids': []}, entry)[0], 403)
        status, data = self.request('GET', '/api/alegra/lidera/plantilla', session=entry)
        self.assertEqual((status, data['name']), (200, 'Plantilla_subir_pagos.xlsx'))
        status, data = self.request('POST', '/api/alegra/lidera/enviar', {}, admin)
        self.assertEqual((status, data['job']['ok']), (202, 1))
        self.assertEqual(self.request('GET', '/api/alegra/lidera/registrados', session=entry)[1]['total'], 1)
        self.assertEqual(self.request('GET', '/alegra/lidera/pagos', session=entry)[0], 200)
        users = {user['email']: user for user in self.request('GET', '/api/users', session=admin)[1]['users']}
        target = users['digita@example.test']['id']
        status, data = self.request('POST', '/api/users/acceso', {'id': target, 'role': 'contabilidad', 'companies': ['lidera', 'alianza']}, admin)
        self.assertEqual((status, data['role'], data['companies']), (200, 'contabilidad', ['alianza', 'lidera']))
        self.assertEqual(self.request('POST', '/api/users/acceso', {'id': target, 'role': 'administrador', 'companies': '*'}, entry)[0], 403)
        own = users['admin@example.test']['id']
        self.assertEqual(self.request('POST', '/api/users/acceso', {'id': own, 'role': 'digitador', 'companies': '*'}, admin)[0], 400)
