import copy
import unittest
from unittest.mock import patch

from openpyxl import load_workbook

import bridge
import build_installer_report_result as renderer


class InstallerReportDealContextTests(unittest.TestCase):
    def test_placeholder_is_replaced_from_deal_card_and_rendered(self):
        session = {
            'report': '20.11.2026', 'report_date': '20.11.2026', 'objects': [],
            'report_lines': [{'deal_id': '902', 'object': 'Объект не указан', 'source': 'Монтаж света', 'amount': 10100}],
            'exceptions': [],
        }
        deal = {'id': '902', 'name': '1.902-2710/2026', 'client': 'Автосалон JetCar',
                'address': 'г. Москва, ул. Подвойского, 6-й этаж', 'description': '<p>Монтаж светильников</p>'}
        with patch.object(bridge, 'run_deal_browser', return_value={'ok': True, 'deals': [deal]}):
            hydrated = bridge.hydrate_installer_report_deals(copy.deepcopy(session))
        self.assertTrue(hydrated['ok'])
        self.assertEqual(deal['address'], hydrated['session']['report_lines'][0]['object'])
        _summary, files = renderer.build(hydrated['session'])
        workbook = load_workbook(files[0]['path'], read_only=True, data_only=False)
        sheet = workbook[workbook.sheetnames[0]]
        self.assertIn(deal['address'], sheet['A1'].value)
        self.assertNotIn('<p>', sheet['A1'].value)
        self.assertEqual(deal['address'], sheet['B4'].value)
        values = ' '.join(str(cell.value or '') for row in sheet.iter_rows() for cell in row)
        self.assertNotIn('Объект не указан', values)


if __name__ == '__main__':
    unittest.main()
