import unittest
import human_intents
import human_intents as h


class HumanIntentTests(unittest.TestCase):
    def assert_intent(self, text, name, deal=None, target=None):
        result = h.classify(text)
        self.assertIsNotNone(result, text)
        self.assertEqual(name, result.name, text)
        self.assertEqual(deal, result.deal_id, text)
        if target is not None:
            self.assertEqual(target, result.target, text)

    def test_create_deal_free_word_order(self):
        variants = (
            "Создай по этому счёту новую сделку для JetCar.",
            "Давай сделаем для клиента JetCar сделку на основании приложенного файла.",
            "Нужно завести сделку с клиентом JetCar, позиции возьми из спецификации.",
        )
        for text in variants:
            with self.subTest(text=text): self.assert_intent(text, h.CREATE_DEAL, target="JetCar")

    def test_payer_variants(self):
        for text in ("Давай поменяем плательщика в сделке №900",
                     "В 900 сделке нужно сменить плательщика"):
            with self.subTest(text=text): self.assert_intent(text, h.CHANGE_PAYER, "900")

    def test_installer_variants(self):
        for text in ("Давай заменим монтажника в сделке 861",
                     "По сделке №861 нужно поменять монтажника"):
            with self.subTest(text=text): self.assert_intent(text, h.CHANGE_INSTALLER, "861")

    def test_executor_variants(self):
        variants = ("Назначь исполнителя сделки №900",
                    "Давай поменяем исполнителя в 900 сделке")
        for text in variants:
            with self.subTest(text=text): self.assert_intent(text, h.ASSIGN_EXECUTOR, "900")

    def test_payment_variants(self):
        variants = ("Давай проверим, сколько у нас оплачено по сделке №900",
                    "Покажи поступившую оплату по 900 сделке",
                    "Какой остаток долга по сделке номер 900?",
                    "Сколько оплачено и какой остаток по выставленным счетам сделки 900?")
        for text in variants:
            with self.subTest(text=text): self.assert_intent(text, h.CHECK_PAYMENT, "900")

    def test_economics_request_is_not_mistaken_for_payment(self):
        variants = (
            "Покажи прибыль и маржу по сделке 990001 и пришли расчёт",
            "Пришли экономику сделки №900",
            "Рассчитай рентабельность по сделке 861",
        )
        for text, deal in zip(variants, ("990001", "900", "861")):
            with self.subTest(text=text): self.assert_intent(text, h.GET_ECONOMICS, deal)

    def test_add_position_keeps_model_number_and_requires_price_scope(self):
        intent=h.classify('Добавь в сделку №907 позицию Пульт управления BRC1H52K7, 2 шт, 47000 р.')
        self.assertEqual(h.ADD_POSITION,intent.name)
        self.assertEqual('907',intent.deal_id)
        self.assertIn('BRC1H52K7',intent.target)
        self.assertEqual(2,intent.fields['quantity'])
        self.assertEqual(47000,intent.fields['amount'])
        self.assertIn('price_scope',intent.missing)

    def test_add_position_with_unit_price_is_complete(self):
        intent=h.classify('Добавь пульт BRC1H52K7 в сделку 907: 2 шт по 47 000 руб')
        self.assertEqual(47000,intent.fields['unit_price'])
        self.assertEqual((),intent.missing)

    def test_no_business_guess(self):
        for text in ("Доброе утро", "Покажи последние сделки", "Оплати счет"):
            with self.subTest(text=text): self.assertIsNone(h.classify(text))

    def test_human_word_order_corpus(self):
        cases = {
            "В 900-й сделке поменяй плательщика на ООО Ромашка": h.CHANGE_PAYER,
            "По сделке 900 нужен другой плательщик — ООО Ромашка": h.CHANGE_PAYER,
            "Сделай плательщиком ООО Ромашка в сделке №900": h.CHANGE_PAYER,
            "Замени в 861 сделке монтажника на Деревянко Сергея": h.CHANGE_INSTALLER,
            "По 861 сделке поставь Сергея Деревянко монтажником": h.CHANGE_INSTALLER,
            "Назначь исполнителем сделки №861 Деревянко Сергея": h.ASSIGN_EXECUTOR,
            "В сделке 861 исполнителем должен быть Деревянко Сергей": h.ASSIGN_EXECUTOR,
            "Что с оплатой по 900 сделке?": h.CHECK_PAYMENT,
            "Сколько денег пришло от клиента по сделке номер 900?": h.CHECK_PAYMENT,
            "Есть долг по 900-й сделке?": h.CHECK_PAYMENT,
            "Заведи для JetCar сделку по приложенному счету": h.CREATE_DEAL,
            "По этому счету нужна новая сделка на Автосалон JetCar": h.CREATE_DEAL,
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(expected, h.classify(phrase).name)



class DealNumberInPhraseTest(unittest.TestCase):
    """QA 27.10: «кабинет 103» was taken for deal №103."""

    def test_object_numbers_and_quantities_are_not_deal_numbers(self):
        for phrase in ('Найди сделку Завет кондиционер в кабинет 103 и выстави новый счёт',
                       'выставь счёт на 45 000 руб', 'выстави счёт на 150 шт', 'счёт по дому 25 корпус 103'):
            with self.subTest(phrase=phrase):
                intent = human_intents.classify(phrase)
                self.assertIsNone(intent and intent.deal_id)

    def test_deal_numbers_in_usual_phrasings(self):
        for phrase, deal in (('нужен счёт по 990001', '990001'), ('смени плательщика 990001 альфа сервис', '990001'),
                             ('Выстави счёт по сделке № 861', '861'), ('выстави счёт по 990001 на 3 шт', '990001')):
            with self.subTest(phrase=phrase):
                self.assertEqual(deal, human_intents.classify(phrase).deal_id)

if __name__ == "__main__":
    unittest.main()
