import unittest
from unittest.mock import patch

import bridge


class HumanAddPositionTest(unittest.TestCase):
    def setUp(self):
        self.state={}
        self.messages=[]

    def update(self,_chat,**values):
        self.state.update(values)
        return self.state

    def send(self,_token,_chat,text,keyboard=None,**_kwargs):
        self.messages.append((text,keyboard))

    def test_price_answer_produces_real_confirmation_button_and_one_write(self):
        result={'ok':True,'reused':False,'name':'Пульт BRC1H52K7','quantity':2,
                'unit_price':47000,'row_id':'8401'}
        with patch.object(bridge,'current_deal_ui_state',side_effect=lambda _chat:self.state), \
             patch.object(bridge,'update_deal_ui_state',side_effect=self.update), \
             patch.object(bridge,'send_message',side_effect=self.send), \
             patch.object(bridge,'focus_deal'), \
             patch.object(bridge,'run_deal_browser',return_value=result) as write:
            self.assertTrue(bridge.handle_human_workflow('token','owner',
                'Добавь в сделку 907 позицию Пульт BRC1H52K7, 2 шт, 47000 р.'))
            self.assertEqual('human_position_price_scope',self.state['pending'])
            self.assertEqual(0,write.call_count)
            self.assertTrue(bridge.handle_human_workflow('token','owner','За 1 шт.'))
            self.assertEqual('human_position_confirm',self.state['pending'])
            self.assertIn('✅ Добавить позицию',str(self.messages[-1][1]))
            self.assertEqual(0,write.call_count)
            self.assertTrue(bridge.handle_human_workflow('token','owner','✅ Добавить позицию'))
            self.assertEqual(1,write.call_count)
            self.assertIsNone(self.state['pending'])
            self.assertIn('обратным чтением Мегаплана',self.messages[-1][0])


if __name__=='__main__':unittest.main()
