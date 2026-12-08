import unittest
from unittest.mock import Mock
from megaplan_api import MegaplanAPI


class ConfirmedContractorTest(unittest.TestCase):
    def setUp(self):
        self.api = object.__new__(MegaplanAPI)
        self.api.search_contractors = Mock(return_value=[{'id': '42', '_contractor_kind': 'company'}])
        self.api.find_or_create_contractor = Mock(return_value=('new', 'human'))

    def test_id_not_name_controls_selection(self):
        self.assertEqual(('42', 'company'), self.api.resolve_confirmed_contractor({'client_name': 'Example', 'client_id': '42'}))
        self.api.find_or_create_contractor.assert_not_called()

    def test_missing_and_stale_identity_do_not_create(self):
        for extra in ({}, {'client_id': '99'}, {'allow_new_client': True}):
            with self.assertRaises(ValueError): self.api.resolve_confirmed_contractor({'client_name': 'Example', **extra})
        self.api.find_or_create_contractor.assert_not_called()

    def test_empty_search_requires_explicit_new_permission(self):
        self.api.search_contractors.return_value = []
        with self.assertRaises(ValueError): self.api.resolve_confirmed_contractor({'client_name': 'Example'})
        self.assertEqual(('new', 'human'), self.api.resolve_confirmed_contractor({'client_name': 'Example', 'allow_new_client': True, 'client_kind': 'human'}))

    def test_failed_search_never_creates(self):
        self.api.search_contractors.side_effect = TimeoutError
        with self.assertRaises(TimeoutError): self.api.resolve_confirmed_contractor({'client_name': 'Example', 'allow_new_client': True})
        self.api.find_or_create_contractor.assert_not_called()


if __name__ == '__main__': unittest.main()


class SearchMergesProjections(unittest.TestCase):
    """Owner 22.11 (TASK-20261122-27): «Архитектурное бюро Сергея Ларичева» came back as a
    nameless button — a later, shorter projection of the same ID overwrote the full one."""
    def test_full_phrase_finds_the_company_and_keeps_its_name(self):
        api = object.__new__(MegaplanAPI)
        full = {'id': 1003030, 'contentType': 'ContractorCompany', 'name': 'Архитектурное бюро Сергея Ларичева'}
        short = {'id': 1003030, 'contentType': 'ContractorCompany', 'name': ''}
        human = {'id': 1003031, 'contentType': 'ContractorHuman', 'firstName': 'Сергей', 'lastName': 'Ларичев'}
        calls = []

        def call(method, path, params):
            calls.append(params['q'])
            return {'data': [full, human] if len(calls) == 1 else [short]}
        api._call = call
        found = api.search_contractors('архитектурное бюро Сергея Ларичева')
        names = {str(m['id']): m.get('name') for m in found}
        self.assertEqual('Архитектурное бюро Сергея Ларичева', names['1003030'])

    def test_employee_is_a_valid_deal_client_and_shared_first_name_is_not_enough(self):
        api = object.__new__(MegaplanAPI)
        borisik = {'id': 1003074, 'contentType': 'ContractorCompany', 'name': 'ИП Борисик Сергей Борисович'}
        derevyanko = {'id': 1000010, 'contentType': 'Employee', 'name': 'Деревянко Сергей',
                      'firstName': 'Сергей', 'lastName': 'Деревянко', 'middleName': 'Владимирович'}

        def call(method, path, params):
            return {'data': [derevyanko] if path == '/employee/search' else [borisik]}

        api._call = call
        found = api.search_contractors('Деревянко Сергей')
        self.assertEqual([('1000010', 'employee')],
                         [(str(item['id']), item['_contractor_kind']) for item in found])

    def test_employee_content_type_is_used_in_deal_payload(self):
        api = object.__new__(MegaplanAPI)
        api._call = Mock(return_value={'data': {'id': '909'}})
        api.create_deal_with_positions('1000010', 'employee', [], description='Монтаж')
        payload = api._call.call_args.kwargs['json_body']
        self.assertEqual({'contentType': 'Employee', 'id': '1000010'}, payload['contractor'])
