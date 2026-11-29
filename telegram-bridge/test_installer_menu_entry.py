"""Owner 23.11: the installer report waiting for approval must be reachable from «🧰 Монтаж»."""
import unittest
from unittest.mock import patch

import bridge


class InstallerReportInMenu(unittest.TestCase):
    def test_reply_keyboard_confirmation_is_current_only_for_complete_bound_preview(self):
        state={'pending':bridge.legacy_report_ui.PENDING_CONFIRM,'installer_report':{},
               'installer_bundle_preview':{'ready':True,'fingerprint':'plan'},
               'installer_bundle_digest':'source'}
        self.assertTrue(bridge.is_current_installer_confirmation(
            {'text':bridge.legacy_report_ui.CONFIRM},state))
        self.assertFalse(bridge.is_current_installer_confirmation(
            {'text':bridge.legacy_report_ui.CONFIRM,'_voice':True},state))
        for key in ('installer_bundle_digest','installer_bundle_preview','installer_report'):
            changed=dict(state);changed.pop(key)
            self.assertFalse(bridge.is_current_installer_confirmation(
                {'text':bridge.legacy_report_ui.CONFIRM},changed),key)

    def run_ui(self, text, state, background=False):
        sent = []
        with patch.object(bridge, 'MANAGER_CHAT_ID', '1'), \
             patch.object(bridge, 'current_deal_ui_state', return_value=state), \
             patch.object(bridge, 'update_deal_ui_state'), \
             patch.object(bridge, 'send_message', side_effect=lambda t, c, msg, kb=None, *a, **k: sent.append((msg, kb))):
            (not background and bridge.handle_global_navigation('token', '1', text)) or bridge.handle_deal_ui('token', '1', text, _background=background)
        return sent

    def buttons(self, keyboard):
        return [b['text'] for row in keyboard['keyboard'] for b in row]

    def test_pending_report_adds_open_button_to_installation_menu(self):
        sent = self.run_ui('🧰 Монтаж', {'incoming_installer_report': {'report_date': '20.11.2026', 'exceptions': []}})
        self.assertIn('отчёт монтажника от 20.11.2026', sent[0][0])
        self.assertEqual(bridge.INSTALLER_OPEN_REPORT, self.buttons(sent[0][1])[0])

    def test_no_pending_report_keeps_the_usual_menu(self):
        sent = self.run_ui('🧰 Монтаж', {})
        self.assertNotIn(bridge.INSTALLER_OPEN_REPORT, self.buttons(sent[0][1]))
        self.assertIn('📚 Утверждённые отчёты', self.buttons(sent[0][1]))
        self.assertIn('📊 Взаиморасчёты', self.buttons(sent[0][1]))
        self.assertIn('📈 Таблица выполнения', self.buttons(sent[0][1]))

    def test_manager_can_open_approved_report_archive_from_installation_menu(self):
        reports = {'reports': [{'date': '20.11.2026', 'amount': 335300, 'deals': []}]}
        with patch.object(bridge, 'load_approved_installer_reports', return_value=reports):
            sent = self.run_ui('📚 Утверждённые отчёты', {})
        self.assertIn('20.11.2026', sent[0][0])
        self.assertIn('📄 Отчёт 20.11.2026', self.buttons(sent[0][1]))

    def test_manager_can_open_approved_report_details(self):
        report = {'date': '20.11.2026', 'amount': 335300, 'deals': [], 'excel_path': None}
        sent = []
        state = {'pending': 'installer_approved_report_list'}
        with patch.object(bridge, 'MANAGER_CHAT_ID', '1'), \
             patch.object(bridge, 'current_deal_ui_state', return_value=state), \
             patch.object(bridge, 'load_approved_installer_reports', return_value={'reports': [report]}), \
             patch.object(bridge, 'update_deal_ui_state'), \
             patch.object(bridge, 'send_message', side_effect=lambda t, c, msg, kb=None, *a, **k: sent.append((msg, kb))):
            self.assertTrue(bridge.handle_deal_ui('token', '1', '📄 Отчёт 20.11.2026'))
        self.assertIn('20.11.2026', sent[0][0])
        self.assertIn('Excel этого старого отчёта не найден', sent[1][0])

    def test_manager_execution_button_requests_a_deal_and_preserves_back_route(self):
        sent = []
        with patch.object(bridge, 'current_deal_ui_state', return_value={}), \
             patch.object(bridge, 'update_deal_ui_state') as update, \
             patch.object(bridge, 'send_message', side_effect=lambda t, c, msg, kb=None, *a, **k: sent.append((msg, kb))):
            self.assertTrue(bridge.handle_deal_ui('token', '1', '📈 Таблица выполнения'))
        update.assert_called_once_with('1', pending='current_execution_query', current_execution_candidates=None)
        self.assertIn('номер сделки', sent[0][0])
        self.assertIn('⬅️ Монтаж', self.buttons(sent[0][1]))

    def test_manager_direct_settlements_button_returns_registry(self):
        sent = []
        docs = []
        with patch.object(bridge, 'current_deal_ui_state', return_value={}), \
             patch.object(bridge, 'run_installer_settlements', return_value={'ok': True, 'path': '/tmp/settlements.xlsx'}), \
             patch.object(bridge, 'send_document', side_effect=lambda *args, **kwargs: docs.append(args)), \
             patch.object(bridge, 'send_message', side_effect=lambda t, c, msg, kb=None, *a, **k: sent.append((msg, kb))):
            self.assertTrue(bridge.handle_deal_ui('token', '1', '📊 Взаиморасчёты'))
        self.assertEqual('/tmp/settlements.xlsx', docs[0][2])
        self.assertIn('всем утверждённым отчётам', sent[0][0])

    def test_open_button_without_a_report_answers_plainly(self):
        sent = self.run_ui(bridge.INSTALLER_OPEN_REPORT, {})
        self.assertEqual('Отчётов монтажника на утверждении нет.', sent[0][0])

    def test_open_resolved_report_stages_the_one_button_preview(self):
        report = {'report_date': '20.11.2026', 'exceptions': []}
        with patch.object(bridge.legacy_report_ui, 'stage', return_value=True) as stage:
            sent = self.run_ui(bridge.INSTALLER_OPEN_REPORT, {'incoming_installer_report': report})
        self.assertEqual([], sent)
        stage.assert_called_once()
        self.assertIs(report, stage.call_args.args[3])

    def test_open_unresolved_report_keeps_exception_review(self):
        report = {
            'report_date': '20.11.2026',
            'exceptions': [{
                'object': 'сделка №1',
                'source': 'неразобранная строка',
                'reason': 'нужно решение',
                'resolution': None,
            }],
        }
        sent = self.run_ui(bridge.INSTALLER_OPEN_REPORT, {'incoming_installer_report': report})
        self.assertIs(bridge.INSTALLER_REPORT_REVIEW_KEYBOARD, sent[0][1])

    def test_resolved_report_shows_real_rows_instead_of_zero_automatic_counter(self):
        report = {
            'automatic_count': 0, 'automatic_sum': 0,
            'payable_amount': 335300,
            'report_lines': [
                {'sign': 1, 'amount': 398300},
                {'sign': -1, 'amount': 63000},
                {'sign': 0, 'amount': 331300},
            ],
            'exceptions': [{'resolution': 'сделка №861'}],
        }
        text = bridge.installer_review_text(report)
        self.assertIn('Подготовлено к утверждению: 2 строк на 335 300,00 ₽', text)
        self.assertNotIn('0 на 0,00 ₽', text)


    def test_installation_reports_list_shows_the_installer_report(self):
        with patch.object(bridge, 'run_installation_workflow', return_value={'ok': True, 'result': []}):
            sent = self.run_ui('📥 Монтажные отчёты', {'incoming_installer_report': {'report_date': '20.11.2026'}}, background=True)
        self.assertIn('Отчёт монтажника от 20.11.2026 — ждёт утверждения', sent[0][0])
        self.assertEqual(bridge.INSTALLER_OPEN_REPORT, self.buttons(sent[0][1])[0])

    def test_installation_reports_list_without_anything_is_empty(self):
        with patch.object(bridge, 'run_installation_workflow', return_value={'ok': True, 'result': []}):
            sent = self.run_ui('📥 Монтажные отчёты', {}, background=True)
        self.assertEqual('Новых монтажных отчётов нет.', sent[0][0])


if __name__ == '__main__':
    unittest.main()
