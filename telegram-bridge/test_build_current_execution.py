import json
import os
import tempfile
import unittest
from unittest.mock import patch

from openpyxl import Workbook, load_workbook

import build_current_execution as current


class CurrentExecutionTests(unittest.TestCase):
    def test_canonical_installation_workbook_has_priority_over_old_source_table(self):
        with tempfile.TemporaryDirectory() as root:
            archive = os.path.join(root, 'reports.json')
            old_table = os.path.join(root, 'old.xlsx')
            canonical_dir = os.path.join(root, 'installation_files')
            output_dir = os.path.join(root, 'out')
            os.makedirs(canonical_dir)
            for path, marker in ((old_table, 'СТАРАЯ ТАБЛИЦА'), (os.path.join(canonical_dir, 'Монтажная ведомость - сделка 861.xlsx'), 'Отчёт №5 - 20.11.2026')):
                wb = Workbook(); wb.active['A2'] = marker; wb.save(path)
            with open(archive, 'w', encoding='utf-8') as stream:
                json.dump({'reports': [{'date': '20.11.2026', 'deals': [{'deal_id': '861', 'rows': [], 'table_sources': [old_table]}]}]}, stream)
            with patch.object(current, 'ARCHIVE', archive), patch.object(current, 'OUT', output_dir), patch.object(current, 'INSTALLATION_WORKBOOK_DIR', canonical_dir):
                result = current.build({'deal_id': '861', 'client': 'JetCar', 'essence': 'Электрика'})
            ws = load_workbook(result['path'], read_only=True).active
            self.assertEqual('Отчёт №5 - 20.11.2026', ws['A2'].value)
            self.assertNotEqual('СТАРАЯ ТАБЛИЦА', ws['A2'].value)


if __name__ == '__main__':
    unittest.main()
