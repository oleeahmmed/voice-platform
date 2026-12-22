import json
import re
from unittest import mock

import httpx
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Agent, ProviderWebhook, PublishedTool, ToolCall
from .services import fish
from .tests_gateway import FakeApi, add_tool, make_agent

KEY = 'fish-key-123'
READY = override_settings(FISH_API_KEY=KEY, PUBLIC_BASE_URL='https://voice.example.com')


class FakeFish:
    """Remembers items like the real service. Nothing leaves this computer."""

    KINDS = {'agents': 'agent_id', 'tools': 'tool_id', 'phone-numbers': 'phone_number_id'}

    def __init__(self, test):
        self.items, self.configs, self.calls, self.fail = {}, {}, [], {}
        patcher = mock.patch.object(
            fish, 'new_client',
            lambda: httpx.Client(
                base_url=fish.API_URL, transport=httpx.MockTransport(self.handle)
            ),
        )
        patcher.start()
        test.addCleanup(patcher.stop)

    def handle(self, request):
        path = request.url.path
        self.calls.append((request.method, path))
        for text, (status, body) in self.fail.items():
            if text in path:
                return httpx.Response(status, json=body)
        data = json.loads(request.content) if request.content else None
        kind, *rest = path.removeprefix('/v1/agent/').split('/')
        key = self.KINDS[kind]
        if not rest:
            item_id = f'{kind}_{len(self.calls)}'
            self.items[item_id] = data
            return httpx.Response(201, json={key: item_id})
        item_id = rest[0]
        if item_id not in self.items:
            return httpx.Response(404, json={'status': 404, 'message': 'x'})
        if rest[1:] == ['publish']:
            self.configs[item_id] = data['config']
        elif request.method == 'DELETE':
            if any(item_id in config['tools']['tool_ids'] for config in self.configs.values()):
                return httpx.Response(409, json={'status': 409, 'message': 'in use'})
            del self.items[item_id]
            return httpx.Response(204)
        else:
            self.items[item_id].update(data)
        return httpx.Response(200, json={key: item_id})

    def count(self, kind):
        return sum(name.startswith(kind) for name in self.items)


@READY
class PublishTests(TestCase):
    def setUp(self):
        self.agent, self.api = make_agent()
        self.tool = add_tool(self.agent, self.api, parameters=[
            {'name': 'number', 'description': 'Order number'},
            {'name': 'note', 'required': False},
            {'name': 'store', 'source': 'fixed', 'fixed_value': '12'},
            {'name': 'phone', 'source': 'caller_phone'},
        ])
        self.fake = FakeFish(self)

    def config(self):
        return self.fake.configs[self.agent.provider_agent_id]

    def test_first_publish_sends_everything(self):
        self.agent.transfer_phone = '+15125550120'
        self.agent.save()
        fish.publish(self.agent)
        config = self.config()
        self.assertIn('# Safety rules', config['prompt']['system_prompt'])
        self.assertEqual(config['prompt']['first_message'], self.agent.greeting)
        self.assertEqual(config['llm']['model'], 'anthropic/claude-haiku-5.5')
        self.assertEqual(config['voice']['voice_id'], 'clara')
        self.assertEqual(
            config['conversation']['transfer_destinations'][0]['phone_number'], '+15125550120'
        )

        tool = self.fake.items[config['tools']['tool_ids'][0]]
        self.assertEqual(
            tool['url'], f'https://voice.example.com/api/gateway/{self.agent.pk}/lookup/'
        )
        self.assertEqual(set(tool['parameters']['properties']), {'number', 'note'})
        self.assertEqual(tool['parameters']['required'], ['number'])

        # The token is only in the header that Fish Audio never shows again.
        header = tool.pop('headers')[0]
        token = self.agent.get_gateway_token()
        self.assertEqual(header['kind'], 'authorization_bearer')
        self.assertEqual(header['value'], f'Bearer {token}')
        self.assertNotIn(token, json.dumps([tool, config]))

    def test_filled_in_tool_request_works_at_our_gateway(self):
        """Fill in the template the way Fish Audio describes it, then send it to ourselves."""
        for name, data_type in [('amount', 'integer'), ('gift', 'boolean')]:
            self.tool.parameters.create(
                name=name, description=name, data_type=data_type, required=False
            )
        fish.publish(self.agent)
        tool = self.fake.items[self.config()['tools']['tool_ids'][0]]
        values = {
            'number': 'A "7"', 'amount': 3,
            'system.session_id': 'sess_1', 'system.caller_number': '+15125550101',
        }

        def fill(match):
            value = values.get(match[2])
            if match[1]:  # inside quotes: escaped text, empty when missing
                return json.dumps('' if value is None else str(value))
            return json.dumps(value)

        body = re.sub(r'("?)\{\{([\w.]+)\}\}"?', fill, tool['body_template'])
        api = FakeApi(self, {})
        response = self.client.post(
            tool['url'].removeprefix('https://voice.example.com'), body,
            content_type='application/json',
            headers={item['name']: item['value'] for item in tool['headers']},
        )
        self.assertTrue(response.json()['success'], response.json())
        self.assertEqual(
            json.loads(api.requests[0].content),
            {'number': 'A "7"', 'amount': 3, 'store': '12', 'phone': '+15125550101'},
        )
        self.assertEqual(ToolCall.objects.get().conversation_id, 'sess_1')

    def test_webhook_secret_is_made_once_and_saved_encrypted(self):
        fish.publish(self.agent)
        first = self.config()['webhooks']['post_call']
        fish.publish(self.agent)
        self.assertEqual(self.config()['webhooks']['post_call'], first)
        webhook = ProviderWebhook.objects.get()
        self.assertEqual(
            first,
            [{'url': 'https://voice.example.com/api/webhooks/fish/', 'secret': webhook.get_secret()}],
        )
        self.assertNotIn(webhook.get_secret(), webhook.encrypted_secret)

    def test_second_publish_updates_the_same_items(self):
        fish.publish(self.agent)
        first_id = self.agent.provider_agent_id
        self.agent.greeting = 'New greeting'
        self.agent.save()
        self.assertFalse(fish.is_up_to_date(self.agent))
        fish.publish(self.agent)
        self.assertTrue(fish.is_up_to_date(self.agent))
        self.assertEqual(self.agent.provider_agent_id, first_id)
        self.assertEqual(self.config()['prompt']['first_message'], 'New greeting')
        self.assertEqual([self.fake.count(kind) for kind in ['agent', 'tool']], [1, 1])

    def test_failure_halfway_creates_nothing_twice(self):
        self.fake.fail = {'publish': (500, {})}
        with self.assertRaises(fish.PublishError):
            fish.publish(self.agent)
        self.assertIsNone(Agent.objects.get().published_at)
        self.fake.fail = {}
        fish.publish(Agent.objects.get())
        self.assertEqual([self.fake.count(kind) for kind in ['agent', 'tool']], [1, 1])

    def test_item_deleted_in_fish_is_created_again(self):
        fish.publish(self.agent)
        self.fake.items.clear()
        fish.publish(self.agent)
        self.assertIn(self.agent.provider_agent_id, self.fake.items)

    def test_removed_and_deleted_tools_disappear(self):
        other = add_tool(self.agent, self.api, name='other')
        fish.publish(self.agent)
        self.assertEqual(self.fake.count('tool'), 2)
        self.agent.tools.remove(self.tool)
        other.delete()
        fish.publish(self.agent)
        self.assertEqual(self.fake.count('tool'), 0)
        self.assertFalse(PublishedTool.objects.exists())

    def test_change_of_knowledge_or_parameter_is_noticed(self):
        fish.publish(self.agent)
        entry = self.agent.business.knowledge.create(title='Hours', content='9 to 5')
        self.assertFalse(fish.is_up_to_date(self.agent))
        entry.delete()
        self.assertTrue(fish.is_up_to_date(self.agent))
        self.tool.parameters.filter(name='number').update(description='Changed')
        self.assertFalse(fish.is_up_to_date(self.agent))

    def test_without_public_address_tools_are_left_out(self):
        with override_settings(PUBLIC_BASE_URL=''):
            fish.publish(self.agent)
            self.assertIn('tools are not included', ' '.join(fish.warnings(self.agent)))
        self.assertEqual(self.config()['webhooks']['post_call'], [])
        self.assertEqual([self.fake.count(kind) for kind in ['agent', 'tool']], [1, 0])

    def test_problems_stop_before_sending(self):
        cases = [
            ({'FISH_API_KEY': ''}, {}, 'FISH_API_KEY'),
            ({'PUBLIC_BASE_URL': 'http://voice.example.com'}, {}, 'https'),
            ({}, {'is_active': False}, 'active'),
            ({}, {'greeting': 'Hi {{name}}'}, 'variable'),
        ]
        for settings, values, text in cases:
            with self.subTest(text=text), override_settings(**settings):
                agent = Agent.objects.get()
                for name, value in values.items():
                    setattr(agent, name, value)
                with self.assertRaisesMessage(fish.PublishError, text):
                    fish.publish(agent)
        self.assertEqual(self.fake.calls, [])

    def test_admin_page(self):
        url = reverse('admin:platform_core_agent_publish', args=[self.agent.pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertEqual(self.fake.calls, [])  # not logged in
        self.client.force_login(get_user_model().objects.create_superuser('boss'))
        page = self.client.get(url)
        self.assertContains(page, 'Create the agent in Fish Audio')
        self.assertNotContains(page, KEY)
        self.assertEqual(self.fake.calls, [])  # opening the page sends nothing

        self.fake.fail = {'agents': (403, {'code': 'x', 'message': 'missing permission'})}
        self.assertContains(self.client.post(url), 'missing permission')
        self.fake.fail = {'tools': (422, {'status': 422, 'message': 'x', 'errors': [
            {'field': 'name', 'in': 'body', 'message': 'too long', 'input': 'private text'},
        ]})}
        page = self.client.post(url)
        self.assertContains(page, 'name: too long')
        self.assertNotContains(page, 'private text')

        self.fake.fail = {}
        page = self.client.post(url, follow=True)
        self.assertContains(page, 'is published')
        self.assertContains(page, 'Published 20')
