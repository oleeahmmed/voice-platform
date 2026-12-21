import json
from unittest import mock

import httpx
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Agent, ProviderWebhook, PublishedTool
from .services import elevenlabs
from .tests_gateway import add_tool, make_agent

KEY = 'eleven-key-123'
READY = override_settings(ELEVENLABS_API_KEY=KEY, PUBLIC_BASE_URL='https://voice.example.com')


class FakeElevenLabs:
    """Remembers items like the real service. Nothing leaves this computer."""

    def __init__(self, test):
        self.items, self.calls, self.fail = {}, [], {}

        def handle(request):
            path = request.url.path
            self.calls.append((request.method, path))
            for text, (status, body) in self.fail.items():
                if text in path:
                    return httpx.Response(status, json=body)
            data = json.loads(request.content) if request.content else None
            if request.method == 'GET':
                webhooks = [{'webhook_id': name} for name in self.items if 'webhook' in name]
                return httpx.Response(200, json={'webhooks': webhooks})
            if request.method == 'POST':
                kind, key = next(
                    (kind, key) for kind, key in
                    [
                        ('secret', 'secret_id'), ('tool', 'id'), ('agent', 'agent_id'),
                        ('webhook', 'webhook_id'), ('phone', 'phone_number_id'),
                    ] if kind in path
                )
                new_id = f'{kind}_{len(self.calls)}'
                self.items[new_id] = data
                return httpx.Response(200, json={key: new_id, 'webhook_secret': 'hook-secret'})
            item_id = path.rsplit('/', 1)[1]
            if item_id not in self.items:
                return httpx.Response(404, json={'detail': 'x'})
            if request.method == 'DELETE':
                del self.items[item_id]
            else:
                self.items[item_id] = data
            return httpx.Response(200, json={})

        patcher = mock.patch.object(
            elevenlabs, 'new_client',
            lambda: httpx.Client(
                base_url=elevenlabs.API_URL, transport=httpx.MockTransport(handle)
            ),
        )
        patcher.start()
        test.addCleanup(patcher.stop)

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
        self.fake = FakeElevenLabs(self)

    def test_first_publish_sends_everything(self):
        self.agent.transfer_phone = '+15125550120'
        self.agent.save()
        elevenlabs.publish(self.agent)
        agent = self.fake.items[self.agent.provider_agent_id]
        prompt = agent['conversation_config']['agent']['prompt']
        self.assertTrue(agent['platform_settings']['auth']['enable_auth'])
        self.assertIn('# Safety rules', prompt['prompt'])
        self.assertEqual(prompt['llm'], 'claude-haiku-5-5')
        transfer = prompt['built_in_tools']['transfer_to_number']['params']['transfers'][0]
        self.assertEqual(transfer['transfer_destination']['phone_number'], '+15125550120')

        tool = self.fake.items[prompt['tool_ids'][0]]['tool_config']
        self.assertEqual(
            tool['api_schema']['url'],
            f'https://voice.example.com/api/gateway/{self.agent.pk}/lookup/',
        )
        body = tool['api_schema']['request_body_schema']['properties']
        self.assertEqual(set(body['arguments']['properties']), {'number', 'note'})
        self.assertEqual(body['arguments']['required'], ['number'])
        self.assertIn('caller_phone', body)

        # The token is only in the ElevenLabs secret, not in the tool itself.
        secret_id = tool['api_schema']['request_headers']['X-Agent-Token']['secret_id']
        token = self.agent.get_gateway_token()
        self.assertEqual(self.fake.items[secret_id]['value'], token)
        self.assertNotIn(token, json.dumps(tool))

    def test_webhook_is_created_once_and_used_by_the_agent(self):
        elevenlabs.publish(self.agent)
        elevenlabs.publish(self.agent)
        webhook = ProviderWebhook.objects.get()
        self.assertEqual(webhook.get_secret(), 'hook-secret')
        self.assertNotIn('hook-secret', webhook.encrypted_secret)
        self.assertEqual(self.fake.count('webhook'), 1)
        agent = self.fake.items[self.agent.provider_agent_id]
        self.assertEqual(
            agent['platform_settings']['workspace_overrides']['webhooks'],
            {'post_call_webhook_id': webhook.provider_webhook_id, 'events': ['transcript']},
        )
        # Another ElevenLabs account does not know the webhook: a new one is made.
        self.fake.items.clear()
        elevenlabs.publish(self.agent)
        self.assertIn(ProviderWebhook.objects.get().provider_webhook_id, self.fake.items)

    def test_missing_webhook_permission_does_not_stop_publishing(self):
        self.fake.fail = {'webhooks': (401, {'detail': 'x'})}
        remarks = elevenlabs.publish(self.agent)
        self.assertIn('workspace webhooks', remarks[0])
        self.assertTrue(elevenlabs.is_up_to_date(self.agent))

    def test_second_publish_updates_the_same_items(self):
        elevenlabs.publish(self.agent)
        first_id = self.agent.provider_agent_id
        self.agent.greeting = 'New greeting'
        self.agent.save()
        self.assertFalse(elevenlabs.is_up_to_date(self.agent))
        elevenlabs.publish(self.agent)
        self.assertTrue(elevenlabs.is_up_to_date(self.agent))
        self.assertEqual(self.agent.provider_agent_id, first_id)
        self.assertEqual(
            self.fake.items[first_id]['conversation_config']['agent']['first_message'],
            'New greeting',
        )
        self.assertEqual([self.fake.count(kind) for kind in ['agent', 'tool', 'secret']], [1, 1, 1])

    def test_failure_halfway_creates_nothing_twice(self):
        self.fake.fail = {'agents': (500, {})}
        with self.assertRaises(elevenlabs.PublishError):
            elevenlabs.publish(self.agent)
        self.assertIsNone(Agent.objects.get().published_at)
        self.fake.fail = {}
        elevenlabs.publish(Agent.objects.get())
        self.assertEqual([self.fake.count(kind) for kind in ['agent', 'tool', 'secret']], [1, 1, 1])

    def test_item_deleted_in_elevenlabs_is_created_again(self):
        elevenlabs.publish(self.agent)
        self.fake.items.clear()
        elevenlabs.publish(self.agent)
        self.assertIn(self.agent.provider_agent_id, self.fake.items)

    def test_removed_and_deleted_tools_disappear(self):
        other = add_tool(self.agent, self.api, name='other')
        elevenlabs.publish(self.agent)
        self.assertEqual(self.fake.count('tool'), 2)
        self.agent.tools.remove(self.tool)
        other.delete()
        elevenlabs.publish(self.agent)
        self.assertEqual(self.fake.count('tool'), 0)
        self.assertFalse(PublishedTool.objects.exists())

    def test_change_of_knowledge_or_parameter_is_noticed(self):
        elevenlabs.publish(self.agent)
        entry = self.agent.business.knowledge.create(title='Hours', content='9 to 5')
        self.assertFalse(elevenlabs.is_up_to_date(self.agent))
        entry.delete()
        self.assertTrue(elevenlabs.is_up_to_date(self.agent))
        self.tool.parameters.filter(name='number').update(description='Changed')
        self.assertFalse(elevenlabs.is_up_to_date(self.agent))

    def test_without_public_address_tools_are_left_out(self):
        with override_settings(PUBLIC_BASE_URL=''):
            elevenlabs.publish(self.agent)
            self.assertIn('tools are not included', ' '.join(elevenlabs.warnings(self.agent)))
        self.assertEqual([self.fake.count(kind) for kind in ['agent', 'tool', 'secret']], [1, 0, 0])

    def test_problems_stop_before_sending(self):
        cases = [
            ({'ELEVENLABS_API_KEY': ''}, {}, 'ELEVENLABS_API_KEY'),
            ({'PUBLIC_BASE_URL': 'http://voice.example.com'}, {}, 'https'),
            ({}, {'is_active': False}, 'active'),
            ({}, {'greeting': 'Hi {{name}}'}, 'variable'),
        ]
        for settings, values, text in cases:
            with self.subTest(text=text), override_settings(**settings):
                agent = Agent.objects.get()
                for name, value in values.items():
                    setattr(agent, name, value)
                with self.assertRaisesMessage(elevenlabs.PublishError, text):
                    elevenlabs.publish(agent)
        self.assertEqual(self.fake.calls, [])

    def test_admin_page(self):
        url = reverse('admin:platform_core_agent_publish', args=[self.agent.pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertEqual(self.fake.calls, [])  # not logged in
        self.client.force_login(get_user_model().objects.create_superuser('boss'))
        page = self.client.get(url)
        self.assertContains(page, 'Create the agent in ElevenLabs')
        self.assertNotContains(page, KEY)
        self.assertEqual(self.fake.calls, [])  # opening the page sends nothing

        self.fake.fail = {'secrets': (401, {'detail': {'message': 'missing permission'}})}
        self.assertContains(self.client.post(url), 'missing permission')
        self.fake.fail = {'tools': (422, {'detail': [
            {'loc': ['body', 'name'], 'msg': 'too long', 'input': 'private text'},
        ]})}
        page = self.client.post(url)
        self.assertContains(page, 'body.name: too long')
        self.assertNotContains(page, 'private text')

        self.fake.fail = {}
        page = self.client.post(url, follow=True)
        self.assertContains(page, 'is published')
        self.assertContains(page, 'Published 20')
