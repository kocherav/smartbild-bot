"""28.11: «Общий итог:N» was read as a work — the installer's report total came out almost ×2."""
import unittest

import installer_report_text as t


class GrandTotalIsNotAWork(unittest.TestCase):
    def test_grand_total_and_wrapped_lines(self):
        rows = t.parse_rows('''Сделка №905
Монтаж узла А по таблице-1.000
Итого:1.000
Отверстия и штробы под
стены-2.000
Итого:2.000
Общий итог:3.000''')
        works = [r for r in rows if r[7] == 1]
        self.assertEqual([1000.0, 2000.0], [r[6] for r in works])
        self.assertEqual('Отверстия и штробы под стены-2.000', works[1][1])
        self.assertEqual(0, rows[-1][7])
        self.assertEqual('Контроль отчёта', rows[-1][0])


if __name__ == '__main__':
    unittest.main()
