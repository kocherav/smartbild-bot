import json
import os
import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import durable_json as storage
import installer_settlements as ledger

class LegacySafety(unittest.TestCase):
    def test_atomic_save_preserves_existing_permissions_and_acl(self):
        storage.save(str(self.path),{'value':1})
        os.chmod(self.path,0o640)
        acl=b'posix-acl-fixture'
        with patch.object(storage.os,'getxattr',return_value=acl) as getxattr, \
             patch.object(storage.os,'setxattr') as setxattr:
            storage.save(str(self.path),{'value':2})
        self.assertEqual(0o640,self.path.stat().st_mode & 0o777)
        getxattr.assert_called_once_with(str(self.path),storage._POSIX_ACL_XATTR,follow_symlinks=False)
        self.assertEqual(storage._POSIX_ACL_XATTR,setxattr.call_args.args[1])
        self.assertEqual(acl,setxattr.call_args.args[2])
        self.assertEqual({'value':2},storage.read(str(self.path),dict))

    def test_owner_startup_restores_shared_acl_mask_without_changing_data(self):
        self.path.write_text('{"value": 1}',encoding='utf-8')
        before=self.path.read_bytes()
        os.chmod(self.path,0o600)
        self.assertTrue(storage.restore_shared_read_mask(str(self.path)))
        self.assertEqual(0o640,self.path.stat().st_mode & 0o777)
        self.assertEqual(before,self.path.read_bytes())

    def test_export_preserves_history_and_labels_global_scope(self):
        from openpyxl import load_workbook
        ledger.save({'operations':[],'allocations':[]})
        before=self.path.read_bytes()
        path=ledger.export_xlsx()
        book=load_workbook(path)
        text=' '.join(str(c.value or '') for row in book['Сводка'] for c in row)
        self.assertIn('без искусственного распределения',text)
        self.assertEqual(before,self.path.read_bytes())
        book.close()

    def test_export_uses_net_payable_everywhere_and_shows_withholding_separately(self):
        from openpyxl import load_workbook
        data = {
            'operations': [
                {'id': 'report-20-11', 'type': 'accrual', 'amount': 398300,
                 'date': '20.11.2026', 'display_name': 'Отчёт 20.11.2026'},
                {'id': 'withholding-20-11', 'type': 'withholding', 'amount': 63000,
                 'date': '20.11.2026', 'accrual_id': 'report-20-11', 'basis': 'ЗП Виталика'},
            ],
            'allocations': [],
        }
        path = ledger.export_xlsx(data)
        book = load_workbook(path, data_only=True)
        summary = {row[0].value: row[1].value for row in book['Сводка']}
        self.assertEqual(398300, summary['Стоимость работ по отчётам'])
        self.assertEqual(63000, summary['Удержано'])
        self.assertEqual(335300, summary['Начислено Сергею к выплате'])
        self.assertEqual(335300, summary['Текущая задолженность Сергею'])
        reports = book['Отчёты']
        headers = [cell.value for cell in reports[1]]
        values = dict(zip(headers, [cell.value for cell in reports[2]]))
        self.assertEqual(335300, values['К выплате Сергею'])
        self.assertEqual(63000, values['Удержано'])
        self.assertEqual(335300, values['Остаток'])
        book.close()
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/'ledger.json'
        self.patch=patch.object(ledger,'LEDGER',str(self.path)); self.patch.start()
    def tearDown(self):
        self.patch.stop(); self.tmp.cleanup()
    def test_corruption_is_not_empty_history(self):
        self.path.write_text('{broken')
        with self.assertRaises(json.JSONDecodeError): ledger.load()
        self.assertEqual('{broken',self.path.read_text())
    def test_nonfinite_is_rejected_before_replacement(self):
        storage.save(str(self.path),{'value':1})
        with self.assertRaises(ValueError): storage.save(str(self.path),{'value':float('nan')})
        self.assertEqual({'value':1},storage.read(str(self.path),dict))
    def test_concurrent_accruals_preserve_all_rows(self):
        def action(index):
            return ledger.record_accrual({'report_lines':[{'source':str(index)}], 'payable_amount':index+1})
        with ThreadPoolExecutor(max_workers=8) as pool: list(pool.map(action,range(20)))
        self.assertEqual(20,len(ledger.load()['operations']))
        self.assertEqual(210,sum(x['amount'] for x in ledger.load()['operations']))
    def test_repeat_accrual_is_not_written_twice(self):
        session={'report_lines':[{'source':'fixture'}], 'payable_amount':123}
        self.assertTrue(ledger.record_accrual(session)[1])
        self.assertFalse(ledger.record_accrual(session)[1])
        self.assertEqual(1,len(ledger.load()['operations']))
    def test_gross_accrual_and_withholding_are_separate_idempotent_operations(self):
        session={'report_lines':[{'kind':'Работа','amount':150},{'kind':'Удержание','source':'Инструмент','amount':-50,'sign':-1}],
                 'payable_amount':100,'report_date':'20.11.2026'}
        ledger.record_accrual(session);ledger.record_accrual(session)
        operations=ledger.load()['operations']
        self.assertEqual(['accrual','withholding'],[row['type'] for row in operations])
        self.assertEqual([150,50],[row['amount'] for row in operations])
        self.assertEqual('Инструмент',operations[1]['basis'])
        summary=ledger.summary(ledger.load(),'20.11.2026')
        self.assertEqual({'accrued':150,'withheld':50,'paid':0,'balance':100,'direction':'company_owes_installer'},
                         {key:summary[key] for key in ('accrued','withheld','paid','balance','direction')})
    def test_invalid_accrual_has_no_record(self):
        for amount in (-1,float('inf'),float('nan')):
            with self.assertRaises(ValueError): ledger.record_accrual({'payable_amount':amount})
        self.assertFalse(self.path.exists())
    def test_repeat_with_changed_amount_cannot_hide_conflict(self):
        session={'report_lines':[{'source':'fixture'}], 'payable_amount':123}
        ledger.record_accrual(session)
        with self.assertRaisesRegex(ValueError,'другой суммой'):
            ledger.record_accrual({**session,'payable_amount':124})
        self.assertEqual(123,ledger.load()['operations'][0]['amount'])

    def test_new_accrual_consumes_advance_without_repricing_history(self):
        old={'payment_id':'paid','accrual_id':'old','amount':80}
        ledger.save({'operations':[{'id':'old','type':'accrual','amount':80},
            {'id':'paid','type':'payment','amount':200,'settlement_amount':180,'coefficient':0.9,'unallocated_advance':100}],
            'allocations':[old]})
        session={'report_lines':[{'source':'new'}],'payable_amount':150}
        op,_=ledger.record_accrual(session)
        data=ledger.load()
        self.assertEqual(old,data['allocations'][0])
        self.assertEqual(100,data['allocations'][1]['amount'])
        self.assertEqual(180,data['operations'][1]['settlement_amount'])
        self.assertEqual(0.9,data['operations'][1]['coefficient'])
        self.assertEqual(0,data['operations'][1]['unallocated_advance'])
        self.assertEqual(50,next(x for x in ledger.balances(data) if x['id']==op['id'])['balance'])
        ledger.record_accrual(session)
        self.assertEqual(2,len(ledger.load()['allocations']))

    def test_payment_rejects_missing_or_invalid_identity_and_method(self):
        base={'date':'29.09.2026','number':'1','recipient':'Example','file_hash':'fixture',
              'payment_method':'cash','amount':100,'path':''}
        for key,value in [('date','31.02.2026'),('number',''),('recipient',None),('file_hash',''),('payment_method','other')]:
            with self.assertRaises(ValueError):ledger.record_payment({**base,key:value})
        self.assertFalse(self.path.exists())

if __name__=='__main__': unittest.main()
