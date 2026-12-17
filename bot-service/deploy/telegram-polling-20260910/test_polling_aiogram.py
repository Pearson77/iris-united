import json
import unittest
from aiogram.types import Update
from polling_transport import serialize_update


class WireFormatTests(unittest.TestCase):
    def test_callback_preserves_telegram_alias_and_context(self):
        raw = {'update_id': 10, 'callback_query': {
            'id': 'sample', 'from': {'id': 123, 'is_bot': False, 'first_name': 'Test'},
            'chat_instance': 'sample-chat', 'data': 'payload',
            'message': {'message_id': 5, 'date': 1789060000,
                        'chat': {'id': 123, 'type': 'private'}, 'text': 'sample'}}}
        result = serialize_update(Update.model_validate(raw))
        callback = result['callback_query']
        self.assertEqual(callback['from'], raw['callback_query']['from'])
        self.assertNotIn('from_user', callback)
        self.assertEqual(callback['data'], 'payload')
        self.assertEqual(callback['message']['message_id'], 5)
        self.assertEqual(int(callback['message']['date']), 1789060000)

    def test_message_preserves_sender_and_content(self):
        raw = {'update_id': 11, 'message': {
            'message_id': 6, 'date': 1789060000,
            'from': {'id': 123, 'is_bot': False, 'first_name': 'Test'},
            'chat': {'id': 123, 'type': 'private'}, 'text': '/start'}}
        result = serialize_update(Update.model_validate(raw))
        self.assertEqual(result['message']['from'], raw['message']['from'])
        self.assertEqual(result['message']['text'], '/start')

    def test_callback_with_link_preview_sdk_defaults(self):
        raw = {'update_id': 12, 'callback_query': {
            'id': 'sample', 'from': {'id': 123, 'is_bot': False, 'first_name': 'Test'},
            'chat_instance': 'sample-chat', 'data': 'broadcast:215:button:0',
            'message': {'message_id': 5, 'date': 1789060000,
                        'chat': {'id': 123, 'type': 'private'}, 'text': 'https://example.com',
                        'link_preview_options': {'is_disabled': True},
                        'reply_markup': {'inline_keyboard': [[{'text': 'Test', 'callback_data': 'broadcast:215:button:0'}]]}}}}
        result = serialize_update(Update.model_validate(raw))
        wire = json.loads(json.dumps(result))
        reparsed = Update.model_validate(wire)
        self.assertEqual(reparsed.callback_query.from_user.id, 123)
        self.assertEqual(reparsed.callback_query.data, 'broadcast:215:button:0')
        self.assertTrue(reparsed.callback_query.message.link_preview_options.is_disabled)
        self.assertEqual(reparsed.callback_query.message.reply_markup.inline_keyboard[0][0].callback_data,
                         'broadcast:215:button:0')


if __name__ == '__main__':
    unittest.main()
