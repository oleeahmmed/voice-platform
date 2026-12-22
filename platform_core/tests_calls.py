import hashlib
import hmac
import json
import time
from unittest import mock
from urllib.parse import parse_qsl

import httpx
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Call, PhoneNumber, ProviderWebhook, ToolCall
from .services import fish, phone_numbers, twilio
from .tests_gateway import make_agent
from .tests_publish import READY, FakeFish

EVENT = {
    'event': 'call.analyzed', 'event_id': 'evt_1',
    'session': {
        'session_id': 'sess_1', 'agent_id': 'agent_x', 'source': 'phone', 'direction': 'inbound',
        'started_at': '2026-07-23T12:01:12.000000Z', 'duration_seconds': 95,
        'end_reason': 'user_hangup', 'caller_number': '+15125550101',
    },
    'analysis': {
        'status': 'completed', 'summary': 'Asked about an order.',
        'data': [{'name': 'call_title', 'type': 'text', 'value': 'Order question'}],
        'criteria_results': [{'name': 'caller_helped', 'result': 'success'}],
    },
    'items': [
        {'type': 'message', 'role': 'assistant', 'content': 'Hi, I am Leo.'},
        {'type': 'message', 'role': 'user', 'content': 'Where is my order?'},
        {'type': 'tool_call', 'name': 'order_status'},
    ],
}


class WebhookTests(TestCase):
    def setUp(self):
        self.agent, _ = make_agent()
        self.agent.provider_agent_id = 'agent_x'
        self.agent.save()
        webhook = ProviderWebhook(url='https://x')
        webhook.set_secret('hook-secret')
        webhook.save()

    def send(self, event, secret='hook-secret', age=0, header=None):
        body = event if isinstance(event, bytes) else json.dumps(event).encode()
        sent_at = str(int(time.time()) - age)
        signature = hmac.new(
            secret.encode(), sent_at.encode() + b'.' + body, hashlib.sha256
        ).hexdigest()
        return self.client.post(
            reverse('fish-webhook'), body, content_type='application/json',
            headers={'X-Fish-Webhook-Signature': header if header is not None else f't={sent_at},v1={signature}'},
        )

    def test_call_is_saved_once(self):
        self.assertEqual(self.send(EVENT).json(), {'saved': True})
        self.send(EVENT)
        call = Call.objects.get()
        self.assertEqual(call.agent, self.agent)
        self.assertEqual(call.caller_phone, '+15125550101')
        self.assertEqual(call.duration_seconds, 95)
        self.assertEqual(call.started_at.isoformat(), '2026-07-23T12:01:12+00:00')
        self.assertEqual((call.title, call.result), ('Order question', 'success'))
        self.assertEqual(call.transcript, 'Leo: Hi, I am Leo.\nCaller: Where is my order?')

    def test_forged_or_old_messages_are_refused(self):
        self.assertEqual(self.send(EVENT, secret='wrong').status_code, 401)
        self.assertEqual(self.send(EVENT, age=3600).status_code, 401)
        self.assertEqual(self.send(EVENT, age=-3600).status_code, 401)
        for header in ['', 'x', 't=1', 't=abc,v1=1', 't=²,v1=é']:
            with self.subTest(header=header):
                self.assertEqual(self.send(EVENT, header=header).status_code, 401)
        self.assertFalse(Call.objects.exists())

    def test_two_signatures_while_the_secret_changes(self):
        body = json.dumps(EVENT).encode()
        now = str(int(time.time()))
        good = hmac.new(b'hook-secret', now.encode() + b'.' + body, hashlib.sha256).hexdigest()
        self.assertEqual(self.send(EVENT, header=f't={now},v1={"0" * 64},v1={good}').status_code, 200)
        self.assertEqual(self.send(EVENT, header=f't=1,t={now},v1={good}').status_code, 401)

    def test_other_events_are_accepted_but_not_saved(self):
        foreign = {**EVENT, 'session': {**EVENT['session'], 'agent_id': 'someone_else'}}
        for event in [foreign, {**EVENT, 'event': 'call.ended'}, {'event': 'x'}, []]:
            with self.subTest(event=str(event)[:30]):
                self.assertEqual(self.send(event).json(), {'saved': False})
        self.assertEqual(self.send(b'not json').status_code, 400)

    def test_incomplete_call_is_still_saved(self):
        session = {'agent_id': 'agent_x', 'session_id': 's2', 'source': 'web', 'caller_number': ''}
        event = {'event': 'call.analyzed', 'session': session, 'analysis': None, 'items': None}
        self.assertTrue(self.send(event).json()['saved'])
        self.assertEqual(Call.objects.get().direction, 'browser')

    def test_repeated_analysis_does_not_erase_the_transcript(self):
        self.send(EVENT)
        self.send({**EVENT, 'items': None})
        self.assertIn('Where is my order?', Call.objects.get().transcript)

    def test_admin_shows_the_tools_of_the_call(self):
        self.send(EVENT)
        ToolCall.objects.create(tool_name='order_status', outcome='success', conversation_id='sess_1')
        self.client.force_login(get_user_model().objects.create_superuser('boss'))
        page = self.client.get(
            reverse('admin:platform_core_call_change', args=[Call.objects.get().pk])
        )
        self.assertContains(page, 'order_status (Success)')
        self.assertEqual(
            self.client.get(reverse('admin:platform_core_call_changelist')).status_code, 200
        )


class FakeTwilio:
    """One Twilio account with one number. Nothing leaves this computer."""

    def __init__(self, test):
        self.number = {'sid': 'PN1', 'phone_number': '+15125550130', 'trunk_sid': None}
        self.trunks, self.urls, self.fail = [], [], None

        def handle(request):
            if self.fail:
                return httpx.Response(self.fail, json={'code': 1, 'message': 'Twilio says no'})
            data = dict(parse_qsl(request.content.decode()))
            path = request.url.path
            if request.method == 'GET':
                return httpx.Response(200, json={
                    'incoming_phone_numbers': [{**self.number, 'phone_number': '+151255501309'},
                                               self.number],
                    'trunks': self.trunks, 'origination_urls': self.urls,
                })
            if path.endswith('/Trunks'):
                self.trunks.append({'sid': 'TK1', 'friendly_name': data['FriendlyName']})
                return httpx.Response(201, json=self.trunks[-1])
            if path.endswith('/TK1/OriginationUrls'):
                self.urls.append({'sip_url': data['SipUrl'], 'enabled': True})
                return httpx.Response(201, json={})
            assert path.endswith('/IncomingPhoneNumbers/PN1.json'), path
            self.number['trunk_sid'] = data['TrunkSid']
            return httpx.Response(200, json=self.number)

        patcher = mock.patch.object(
            twilio, 'new_client',
            lambda sid, token: httpx.Client(transport=httpx.MockTransport(handle)),
        )
        patcher.start()
        test.addCleanup(patcher.stop)


@READY
class PhoneNumberTests(TestCase):
    def setUp(self):
        self.agent, _ = make_agent()
        self.fake = FakeFish(self)
        self.twilio = FakeTwilio(self)
        self.client.force_login(get_user_model().objects.create_superuser('boss'))

    def data(self, **changes):
        return {
            'phone_number': '+15125550130', 'label': 'Main', 'agent': self.agent.pk,
            'twilio_account_sid': 'AC' + 'a' * 32, 'new_token': 'twilio-token-1', **changes,
        }

    def test_connect_change_and_disconnect(self):
        add = reverse('admin:platform_core_phonenumber_add')
        self.assertContains(self.client.post(add, self.data(new_token='')), 'Enter the Auth Token')
        self.assertEqual(self.client.post(add, self.data()).status_code, 302)
        number = PhoneNumber.objects.get()
        self.assertNotIn('twilio-token-1', number.encrypted_twilio_token)
        url = reverse('admin:platform_core_phonenumber_connect', args=[number.pk])
        self.assertContains(self.client.post(url), 'Publish the agent first')

        fish.publish(self.agent)
        # Twilio fails: the number is remembered, but not shown as connected.
        self.twilio.fail = 400
        self.assertContains(self.client.post(url), 'Twilio says no')
        number.refresh_from_db()
        self.assertEqual(phone_numbers.status(number), 'Not connected')

        self.twilio.fail = None
        page = self.client.post(url, follow=True)
        self.assertContains(page, 'Leo answers this number')
        self.assertNotContains(page, 'twilio-token-1')
        number.refresh_from_db()
        sent = self.fake.items[number.provider_phone_id]
        self.assertEqual((sent['provider'], sent['agent_id']),
                         ('sip', self.agent.provider_agent_id))
        self.assertIn('54.172.60.0/30', sent['inbound_allowed_addresses'])
        self.assertNotIn('twilio-token-1', json.dumps(sent))
        self.assertEqual(self.twilio.number['trunk_sid'], 'TK1')
        self.assertEqual(self.twilio.urls[0]['sip_url'], 'sip:sip.fish.audio;transport=tcp')

        number.agent = None
        number.save()
        self.assertIn('Press Connect again', phone_numbers.status(number))
        phone_numbers.connect(number)
        self.assertEqual(self.fake.items[number.provider_phone_id]['agent_id'], None)
        self.assertEqual(self.fake.count('phone'), 1)
        self.assertEqual((len(self.twilio.trunks), len(self.twilio.urls)), (1, 1))


class ServerTests(TestCase):
    def test_health_and_start_page(self):
        self.assertEqual(self.client.get('/healthz').json(), {'status': 'ok'})
        self.assertRedirects(self.client.get('/'), '/admin/', fetch_redirect_response=False)

    def test_many_wrong_logins_are_blocked(self):
        get_user_model().objects.create_superuser('boss', password='right-password-1')
        url = reverse('admin:login')

        def login(password, address='203.0.113.5'):
            return self.client.post(
                url, {'username': 'boss', 'password': password},
                headers={'X-Forwarded-For': f'1.2.3.4, {address}'},
            ).status_code

        for _ in range(10):
            login('wrong')
        self.assertEqual(login('right-password-1'), 429)
        self.assertEqual(login('right-password-1', '203.0.113.9'), 302)


@override_settings(DEBUG=False)
class ClinicDemoTests(TestCase):
    """The second business: other login, other names, other methods, no new code."""

    def test_seeded_settings_are_valid(self):
        from io import StringIO

        from django.core.management import call_command

        from .models import Agent, Business, Tool
        from .services.prompts import build_prompt

        for _ in range(2):
            call_command('seed_demo', api_url='https://api.example.com', stdout=StringIO())
        self.assertEqual(Business.objects.count(), 2)
        self.assertEqual(Tool.objects.count(), 4)
        for tool in Tool.objects.all():
            tool.full_clean()
            tool.connection.full_clean()
            for parameter in tool.parameters.all():
                parameter.full_clean()
        clinic = Agent.objects.get(name='Leo')
        self.assertNotIn('FreshCart', build_prompt(clinic))
        self.assertEqual(
            set(clinic.available_tools().values_list('name', flat=True)),
            {'find_open_times', 'book_appointment'},
        )
