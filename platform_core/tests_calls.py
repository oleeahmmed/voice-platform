import hashlib
import hmac
import json
import time

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Call, PhoneNumber, ProviderWebhook, ToolCall
from .services import elevenlabs, phone_numbers
from .tests_gateway import make_agent
from .tests_publish import READY, FakeElevenLabs

EVENT = {
    'type': 'post_call_transcription',
    'data': {
        'agent_id': 'agent_x', 'conversation_id': 'conv_1',
        'transcript': [
            {'role': 'agent', 'message': 'Hi, I am Leo.'},
            {'role': 'user', 'message': 'Where is my order?'},
            {'role': 'agent', 'message': None, 'tool_calls': [{}]},
        ],
        'metadata': {
            'start_time_unix_secs': 1739537297, 'call_duration_secs': 95, 'cost_fiat': 0.1234,
            'termination_reason': 'Client ended call',
            'phone_call': {'direction': 'inbound', 'external_number': '+15125550101'},
        },
        'analysis': {
            'call_successful': 'success', 'transcript_summary': 'Asked about an order.',
            'call_summary_title': 'Order question',
        },
    },
}


class WebhookTests(TestCase):
    def setUp(self):
        self.agent, _ = make_agent()
        self.agent.provider_agent_id = 'agent_x'
        self.agent.save()
        webhook = ProviderWebhook(url='https://x', provider_webhook_id='w')
        webhook.set_secret('hook-secret')
        webhook.save()

    def send(self, event, secret='hook-secret', age=0, header=None):
        body = event if isinstance(event, bytes) else json.dumps(event).encode()
        sent_at = str(int(time.time()) - age)
        signature = hmac.new(
            secret.encode(), sent_at.encode() + b'.' + body, hashlib.sha256
        ).hexdigest()
        return self.client.post(
            reverse('elevenlabs-webhook'), body, content_type='application/json',
            headers={'ElevenLabs-Signature': header if header is not None else f't={sent_at},v0={signature}'},
        )

    def test_call_is_saved_once(self):
        self.assertEqual(self.send(EVENT).json(), {'saved': True})
        self.send(EVENT)
        call = Call.objects.get()
        self.assertEqual(call.agent, self.agent)
        self.assertEqual(call.caller_phone, '+15125550101')
        self.assertEqual(call.duration_seconds, 95)
        self.assertEqual(call.transcript, 'Leo: Hi, I am Leo.\nCaller: Where is my order?')

    def test_forged_or_old_messages_are_refused(self):
        self.assertEqual(self.send(EVENT, secret='wrong').status_code, 401)
        self.assertEqual(self.send(EVENT, age=3600).status_code, 401)
        self.assertEqual(self.send(EVENT, age=-3600).status_code, 401)
        for header in ['', 'x', 't=1', 't=abc,v0=1', 't=²,v0=é']:
            with self.subTest(header=header):
                self.assertEqual(self.send(EVENT, header=header).status_code, 401)
        self.assertFalse(Call.objects.exists())

    def test_other_events_are_accepted_but_not_saved(self):
        foreign = {**EVENT, 'data': {**EVENT['data'], 'agent_id': 'someone_else'}}
        for event in [foreign, {'type': 'post_call_audio', 'data': {}}, {'type': 'x'}, []]:
            with self.subTest(event=str(event)[:30]):
                self.assertEqual(self.send(event).json(), {'saved': False})
        self.assertEqual(self.send(b'not json').status_code, 400)

    def test_incomplete_call_is_still_saved(self):
        data = {'agent_id': 'agent_x', 'conversation_id': 'c2', 'metadata': None, 'transcript': None}
        self.assertTrue(self.send({**EVENT, 'data': data}).json()['saved'])
        self.assertEqual(Call.objects.get().direction, 'browser')

    def test_admin_shows_the_tools_of_the_call(self):
        self.send(EVENT)
        ToolCall.objects.create(tool_name='order_status', outcome='success', conversation_id='conv_1')
        self.client.force_login(get_user_model().objects.create_superuser('boss'))
        page = self.client.get(
            reverse('admin:platform_core_call_change', args=[Call.objects.get().pk])
        )
        self.assertContains(page, 'order_status (Success)')
        self.assertEqual(
            self.client.get(reverse('admin:platform_core_call_changelist')).status_code, 200
        )


@READY
class PhoneNumberTests(TestCase):
    def setUp(self):
        self.agent, _ = make_agent()
        self.fake = FakeElevenLabs(self)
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

        elevenlabs.publish(self.agent)
        page = self.client.post(url, follow=True)
        self.assertContains(page, 'Leo answers this number')
        self.assertNotContains(page, 'twilio-token-1')
        number.refresh_from_db()
        sent = self.fake.items[number.provider_phone_id]
        self.assertEqual((sent['token'], sent['agent_id']),
                         ('twilio-token-1', self.agent.provider_agent_id))

        number.agent = None
        number.save()
        self.assertIn('Press Connect again', phone_numbers.status(number))
        phone_numbers.connect(number)
        self.assertEqual(self.fake.items[number.provider_phone_id]['agent_id'], None)
        self.assertEqual(self.fake.count('phone'), 1)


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
