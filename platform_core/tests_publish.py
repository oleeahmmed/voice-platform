import json
import re
from unittest import mock

import httpx
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Agent, ToolCall
from .services import bland
from .tests_gateway import FakeApi, add_tool, make_agent

KEY = 'bland-key-123'
READY = override_settings(
    BLAND_API_KEY=KEY, BLAND_WEBHOOK_SECRET='hook-secret',
    PUBLIC_BASE_URL='https://voice.example.com',
)
# The only keys Bland accepts in a tool definition. One unknown key breaks the tool.
DEFINITION_KEYS = {
    'name', 'description', 'integration', 'action', 'body', 'input_schema', 'response_data',
    'speech', 'timeout', 'cooldown', 'max_retries', 'cache', 'resource_id', 'extractVarSettings',
}


class FakeBland:
    """Remembers items like the real service. Nothing leaves this computer."""

    def __init__(self, test):
        self.secrets, self.agents, self.versions, self.live = {}, {}, {}, {}
        self.numbers, self.answered_by = {}, {}
        self.calls, self.fail, self.secret_id_in_answer = [], {}, True
        patcher = mock.patch.object(
            bland, 'new_client',
            lambda: httpx.Client(
                base_url=bland.API_URL, transport=httpx.MockTransport(self.handle)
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
        parts = path.strip('/').split('/')
        area = getattr(self, f'handle_{parts[1]}')
        return area(request, parts[2:], data)

    @staticmethod
    def missing():
        return httpx.Response(404, json={
            'data': None, 'errors': [{'error': 'NOT_FOUND', 'message': 'Not found'}],
        })

    def handle_secrets(self, request, rest, data):
        if request.method == 'GET':
            return httpx.Response(200, json={'data': [
                {'id': key, 'name': item['name']} for key, item in self.secrets.items()
            ]})
        if rest:
            if rest[0] not in self.secrets:
                return self.missing()
            self.secrets[rest[0]].update(data)
            return httpx.Response(200, json={'data': None})
        new_id = f'secret-{len(self.calls)}'
        self.secrets[new_id] = data
        return httpx.Response(
            200, json={'data': {'id': new_id} if self.secret_id_in_answer else None}
        )

    def handle_agents(self, request, rest, data):
        if not rest:
            new_id = f'agent-{len(self.calls)}'
            self.agents[new_id] = data
            return httpx.Response(201, json={'data': {'agent': {'id': new_id}}, 'errors': None})
        agent_id, action = rest[0], '/'.join(rest[1:])
        if agent_id not in self.agents:
            return self.missing()
        if action == 'publish':
            version_id = f'version-{len(self.calls)}'
            self.versions[version_id] = data['snapshot']
            return httpx.Response(201, json={'data': {'version': {'id': version_id}}})
        if action == 'promote':
            self.live[agent_id] = self.versions[data['version_id']]
        elif action == 'inbound/attach':
            for number in data['inbound_numbers']:
                if number not in self.numbers:
                    return httpx.Response(400, json={'errors': [{'message': 'unknown number'}]})
                self.answered_by[number] = agent_id
        elif action == 'inbound/detach':
            for number in data['inbound_numbers']:
                self.answered_by.pop(number, None)
        else:
            self.agents[agent_id].update(data)
        return httpx.Response(200, json={'data': {}, 'errors': None})

    def handle_accounts(self, request, rest, data):
        self.account = data
        return httpx.Response(200, json={'status': 'success', 'encrypted_key': 'enc-key-1'})

    def handle_inbound(self, request, rest, data):
        assert request.headers['encrypted_key'] == 'enc-key-1'
        if rest == ['insert']:
            new = [number for number in data['numbers'] if number not in self.numbers]
            self.numbers.update({number: {} for number in new})
            return httpx.Response(200, json={'status': 'success', 'inserted': new})
        if rest[0] not in self.numbers:
            return self.missing()
        if request.method == 'POST':
            self.numbers[rest[0]].update(data)
        return httpx.Response(200, json={'status': 'success'})


def nodes_of(snapshot, kind):
    return [node for node in snapshot['behavior']['nodes'] if node['type'] == kind]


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
        self.fake = FakeBland(self)

    def snapshot(self):
        return self.fake.live[self.agent.provider_agent_id]

    def live_tools(self):
        return nodes_of(self.snapshot(), 'agent')[0]['data']['tools']

    def test_first_publish_sends_everything(self):
        self.agent.voice_id = '2f9fdbc7-4bf2-4792-8a18-21ce3c93978f'
        self.agent.max_call_minutes = 7
        self.agent.save()
        bland.publish(self.agent)
        snapshot = self.snapshot()
        settings = snapshot['settings']
        self.assertEqual(self.fake.agents[self.agent.provider_agent_id], {'name': 'Shop - Leo'})
        self.assertIn('# Safety rules', settings['systemPrompt'])
        self.assertEqual(settings['voice'], self.agent.voice_id)
        self.assertEqual(settings['voiceCall']['maxDurationMinutes'], 7)
        self.assertEqual(snapshot['contact'], {'inboundNumbers': []})
        [hub] = nodes_of(snapshot, 'agent')
        self.assertIn('exactly this, once: "Hi"', hub['data']['prompt'])
        self.assertEqual(nodes_of(snapshot, 'complex-scenario'), [])  # no transfer phone

        [tool] = hub['data']['tools']
        definition = tool['definition']
        self.assertLessEqual(set(definition), DEFINITION_KEYS)
        self.assertEqual(definition['body']['url'],
                         f'https://voice.example.com/api/gateway/{self.agent.pk}/lookup/')
        self.assertEqual(set(definition['input_schema']['properties']), {'number', 'note'})
        self.assertEqual(definition['input_schema']['required'], ['number'])
        self.assertTrue(definition['response_data'])
        self.assertTrue(1000 <= definition['timeout'] <= 30_000)

        # The token is only in the secret store. The agent has a reference to it.
        token = self.agent.get_gateway_token()
        [secret] = self.fake.secrets.values()
        self.assertEqual(secret['secret'], token)
        self.assertRegex(secret['name'], r'^\w+$')
        self.assertNotIn(token, json.dumps(snapshot))

    def test_ids_are_unique_and_edges_point_to_existing_nodes(self):
        self.agent.transfer_phone = '+15125550120'
        self.agent.save()
        add_tool(self.agent, self.api, name='other')
        bland.publish(self.agent)
        ids = []

        def check(graph):
            known = [node['id'] for node in graph['nodes']]
            for edge in graph['edges']:
                self.assertIn(edge['source'], known)
                self.assertIn(edge['target'], known)
            ids.extend([*known, *(edge['id'] for edge in graph['edges'])])
            for node in graph['nodes']:
                ids.extend(tool['id'] for tool in node['data'].get('tools', []))
                if 'flow' in node['data']:
                    check(node['data']['flow'])

        check(self.snapshot()['behavior'])
        self.assertEqual(len(ids), len(set(ids)))
        [scenario] = nodes_of(self.snapshot(), 'complex-scenario')
        [step] = [node for node in scenario['data']['flow']['nodes'] if node['type'] == 'transfer']
        self.assertEqual(step['data']['transferNumber'], '+15125550120')

    def test_filled_in_tool_request_works_at_our_gateway(self):
        """Fill in the request the way Bland describes it, then send it to ourselves."""
        for name, data_type in [('amount', 'integer'), ('gift', 'boolean')]:
            self.tool.parameters.create(
                name=name, description=name, data_type=data_type, required=False
            )
        bland.publish(self.agent)
        request = self.live_tools()[0]['definition']['body']
        values = {
            'input.number': 'A-7', 'input.amount': '3', 'call_id': 'call_1',
            'from': '+15125550101',
            **{f'secret.id.{key}': item['secret'] for key, item in self.fake.secrets.items()},
        }

        def fill(text):  # An unknown value stays in the text as it is.
            return re.sub(r'\{\{([\w.-]+)\}\}', lambda match: values.get(match[1], match[0]), text)

        api = FakeApi(self, {})

        def send():
            return self.client.post(
                request['url'].removeprefix('https://voice.example.com'), fill(request['body']),
                content_type='application/json',
                headers={item['key']: fill(item['value']) for item in request['headers']},
            ).json()

        answer = send()
        self.assertTrue(answer['success'], answer)
        self.assertEqual(
            json.loads(api.requests[0].content),
            {'number': 'A-7', 'amount': 3, 'store': '12', 'phone': '+15125550101'},
        )
        self.assertEqual(ToolCall.objects.get().conversation_id, 'call_1')

        # A test call in the browser has no phone number.
        del values['from']
        answer = send()
        self.assertFalse(answer['success'])
        self.assertIn('phone', answer['message'])
        self.assertEqual(len(api.requests), 1)

    def test_secret_id_is_found_when_the_answer_has_none(self):
        self.fake.secret_id_in_answer = False
        bland.publish(self.agent)
        self.assertEqual([self.agent.provider_secret_id], list(self.fake.secrets))

    def test_second_publish_updates_the_same_items(self):
        bland.publish(self.agent)
        first_id = self.agent.provider_agent_id
        self.agent.greeting = 'New greeting'
        self.agent.save()
        self.assertFalse(bland.is_up_to_date(self.agent))
        bland.publish(self.agent)
        self.assertTrue(bland.is_up_to_date(self.agent))
        self.assertTrue(bland.is_up_to_date(Agent.objects.get()))
        self.assertEqual(self.agent.provider_agent_id, first_id)
        self.assertIn('New greeting', json.dumps(self.snapshot()))
        self.assertEqual((len(self.fake.agents), len(self.fake.secrets)), (1, 1))

    def test_failure_halfway_creates_nothing_twice(self):
        for step in ['publish', 'promote']:
            self.fake.fail = {step: (500, {})}
            with self.subTest(step=step), self.assertRaises(bland.PublishError):
                bland.publish(Agent.objects.get())
            self.assertIsNone(Agent.objects.get().published_at)
        self.fake.fail = {}
        bland.publish(Agent.objects.get())
        self.assertEqual((len(self.fake.agents), len(self.fake.secrets)), (1, 1))

    def test_items_deleted_in_bland_are_created_again(self):
        bland.publish(self.agent)
        self.fake.agents.clear()
        self.fake.secrets.clear()
        bland.publish(self.agent)
        self.assertEqual([self.agent.provider_agent_id], list(self.fake.agents))
        self.assertEqual([self.agent.provider_secret_id], list(self.fake.secrets))

    def test_removed_tools_disappear(self):
        bland.publish(self.agent)
        self.agent.tools.remove(self.tool)
        self.assertFalse(bland.is_up_to_date(self.agent))
        bland.publish(self.agent)
        self.assertEqual(self.live_tools(), [])

    def test_change_of_knowledge_or_parameter_is_noticed(self):
        bland.publish(self.agent)
        entry = self.agent.business.knowledge.create(title='Hours', content='9 to 5')
        self.assertFalse(bland.is_up_to_date(self.agent))
        entry.delete()
        self.assertTrue(bland.is_up_to_date(self.agent))
        self.tool.parameters.filter(name='number').update(description='Changed')
        self.assertFalse(bland.is_up_to_date(self.agent))

    def test_without_public_address_tools_are_left_out(self):
        with override_settings(PUBLIC_BASE_URL=''):
            bland.publish(self.agent)
            self.assertIn('tools are not included', ' '.join(bland.warnings(self.agent)))
        self.assertEqual(self.live_tools(), [])
        self.assertEqual(self.fake.secrets, {})

    def test_problems_stop_before_sending(self):
        cases = [
            ({'BLAND_API_KEY': ''}, {}, 'BLAND_API_KEY'),
            ({'PUBLIC_BASE_URL': 'http://voice.example.com'}, {}, 'https'),
            ({}, {'is_active': False}, 'active'),
            ({}, {'greeting': 'Hi {{name}}'}, 'variable'),
            ({}, {'voice_id': 'cjVigY5qzO86Huf0OWal'}, 'voice ID'),
        ]
        for settings, values, text in cases:
            with self.subTest(text=text), override_settings(**settings):
                agent = Agent.objects.get()
                for name, value in values.items():
                    setattr(agent, name, value)
                with self.assertRaisesMessage(bland.PublishError, text):
                    bland.publish(agent)
        add_tool(self.agent, self.api, name='transfer')
        with self.assertRaisesMessage(bland.PublishError, 'Rename it'):
            bland.publish(self.agent)
        self.assertEqual(self.fake.calls, [])

    def test_admin_page(self):
        url = reverse('admin:platform_core_agent_publish', args=[self.agent.pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertEqual(self.fake.calls, [])  # not logged in
        self.client.force_login(get_user_model().objects.create_superuser('boss'))
        page = self.client.get(url)
        self.assertContains(page, 'Create the agent in Bland')
        self.assertContains(page, '# Safety rules')
        self.assertNotContains(page, KEY)
        self.assertEqual(self.fake.calls, [])  # opening the page sends nothing

        self.fake.fail = {'agents': (403, {'errors': [{'message': 'missing role'}]})}
        self.assertContains(self.client.post(url), 'missing role')
        self.fake.fail = {'publish': (400, {'data': None, 'errors': [
            {'error': 'INVALID_SNAPSHOT', 'message': 'node is wrong', 'value': 'private text'},
        ]})}
        page = self.client.post(url)
        self.assertContains(page, 'node is wrong')
        self.assertNotContains(page, 'private text')

        self.fake.fail = {}
        page = self.client.post(url, follow=True)
        self.assertContains(page, 'is published')
        self.assertContains(page, 'Published 20')
