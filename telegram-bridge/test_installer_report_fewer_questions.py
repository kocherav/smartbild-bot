"""28.11: an installer's report (no object names, 7 «по таблице» lines) gave 21 questions and a total ×2."""
import os
import tempfile
import unittest
from unittest.mock import patch

import bridge
import installer_report_intake as intake

# Synthetic report with the real layout (no real sums or names): two sections, 7 «по таблице» lines, a
# wrapped line, a deduction, and an installer's slip of 400 in the first «Итого».
REPORT = '''Работа А по таблице-1.000
Работа Б по таблице-2.000
Монтаж узла В по
таблице-3.000
Монтаж узла Г на 1этаже-400
Переделка узла Д-500
Монтаж узла Е по таблице-600
Монтаж узла Ж по
таблице-700
Итого:7.800
Зп помощник-1.000
Итого:6.800

Работа З по таблице 2.000
Работа И по таблице-1.500
Разборка блоков-200
Отверстия и штробы под зелёные
воздуховоды-300
Демонтаж кабеля-100
Материал-400
Монтаж гибкого воздуховода-500
Итого:5.000

Общий итог:11.800'''


class FewerQuestions(unittest.TestCase):
    def session(self):
        folder = tempfile.mkdtemp()
        path = os.path.join(folder, 'Отчет 20.11.txt')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(REPORT)
        with patch.object(intake, 'attach_tables', return_value=[]):
            return intake.build_session(path)

    def test_totals_are_right_and_the_installers_own_slip_is_shown(self):
        s = self.session()
        self.assertEqual(11800.0, s['declared_total'])
        self.assertEqual(12200.0, s['net_total'])           # his first section adds up to 8 200, he wrote 7 800
        reasons = [e['reason'] for e in s['exceptions'] if e['type'] == 'recognition']
        self.assertTrue(any('7800.00' in r and '8200.00' in r for r in reasons))
        # TASK-20261128-03: «Итого:6.800» after the deduction follows from his own 7 800 — one slip, one question.
        self.assertEqual(1, sum('промежуточный итог' in r for r in reasons))
        self.assertFalse(any('5000.00' in r for r in reasons))      # the second section adds up

    def test_one_deal_number_and_one_table_button_answer_the_report(self):
        s = self.session()
        s['exception_index'] = 0
        state = {'pending': 'installer_report_exception', 'installer_report': s}
        presses = 0

        def update(chat_id, **kw):
            state.update(kw)
        with patch.object(bridge, 'current_deal_ui_state', side_effect=lambda c: dict(state)), \
             patch.object(bridge, 'update_deal_ui_state', side_effect=update), \
             patch.object(bridge, 'send_message'), \
             patch.object(bridge.legacy_report_ui, 'stage', return_value=True) as stage:
            bridge.send_installer_exception('t', 'owner', state['installer_report'])
            for _ in range(40):
                inst = state['installer_report']
                index = inst.get('exception_index', 0)
                if index >= len(inst['exceptions']):
                    break
                item = inst['exceptions'][index]
                if state.get('pending') == 'installer_report_exception_deal':
                    value = '905'
                elif item['type'] == 'deal':
                    value = '🔢 Указать номер сделки'
                elif item['type'] == 'table':
                    value = bridge.INSTALLER_ALL_TABLES
                elif item['type'] == 'discrepancy':
                    value = '✅ Принять построчный итог'
                elif item['type'] == 'settlement':
                    value = '✅ Подтвердить операцию'
                else:
                    value = '✅ Строки и суммы сверены'
                bridge.handle_deal_ui('t', 'owner', value, _background=True)
                presses += 1
        stage.assert_called_once()
        self.assertLessEqual(presses, 10)        # was 21 questions on 26.11
        self.assertTrue(all(e.get('resolution') for e in state['installer_report']['exceptions']))


if __name__ == '__main__':
    unittest.main()
