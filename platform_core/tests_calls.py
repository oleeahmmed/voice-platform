import hashlib
import hmac
import json

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Call, PhoneNumber, ToolCall
from .services import bland, phone_numbers
from .tests_gateway import make_agent
from .tests_publish import READY, FakeBland

EVENT = {
    'call_id': 'call_1', 'to': '+15125550130', 'from': '+15125550101', 'inbound': True,
    'completed': True, 'status': 'completed', 'call_length': 1.6, 'corrected_duration': '95',
    'started_at': '2026-09-12T20:39:03.168Z', 'price': 0.224, 'error_message': None,
    'call_ended_by': 'USER', 'summary': 'Asked about an order. It is out for delivery.',
    'transcripts': [
        {'id': 1, 'user': 'assistant', 'text': 'Hi, I am Leo. '},
        {'id': 2, 'user': 'user', 'text': 'Where is my order?'},
        {'id': 3, 'user': 'agent-action', 'text': 'Ended call'},
    ],
}


@READY
class WebhookTests(TestCase):
    def setUp(self):
        self.agent, _ = make_agent()
        self.agent.provider_agent_id = 'agent_x'
        self.agent.save()
        PhoneNumber.objects.create(
            phone_number='+15125550130', agent=self.agent, connected_agent_id='agent_x'
        )

    def send(self, event, secret='hook-secret', signature=None):
        body = event if isinstance(event, bytes) else json.dumps(event).encode()
        if signature is None:
            signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        return self.client.post(
            reverse('bland-webhook'), body, content_type='application/json',
            headers={'X-Webhook-Signature': signature},
        )

    def test_call_is_saved_once(self):
        self.assertEqual(self.send(EVENT).json(), {'saved': True})
        self.send(EVENT)
        call = Call.objects.get()
        self.assertEqual(call.agent, self.agent)
        self.assertEqual((call.caller_phone, call.direction), ('+15125550101', 'inbound'))
        self.assertEqual(call.duration_seconds, 95)
        self.assertEqual(call.started_at.isoformat(), '2026-09-12T20:39:03.168000+00:00')
        self.assertEqual((call.title, call.result), ('Asked about an order', 'completed'))
        self.assertEqual((call.end_reason, str(call.cost_usd)), ('Ended by user', '0.2240'))
        self.assertEqual(call.transcript, 'Leo: Hi, I am Leo.\nCaller: Where is my order?')

    def test_forged_messages_are_refused(self):
        self.assertEqual(self.send(EVENT, secret='wrong').status_code, 401)
        for signature in ['', 'x', 'é']:
            with self.subTest(signature=signature):
                self.assertEqual(self.send(EVENT, signature=signature).status_code, 401)
        with override_settings(BLAND_WEBHOOK_SECRET=''):
            self.assertEqual(self.send(EVENT, secret='').status_code, 401)
        self.assertFalse(Call.objects.exists())

    def test_other_events_are_accepted_but_not_saved(self):
        events = [
            {**EVENT, 'to': '+15125559999'}, {**EVENT, 'completed': False},
            {'event_type': 'dispositions', 'call_id': 'call_1'}, {}, [],
        ]
        for event in events:
            with self.subTest(event=str(event)[:40]):
                self.assertEqual(self.send(event).json(), {'saved': False})
        self.assertEqual(self.send(b'not json').status_code, 400)

    def test_incomplete_call_is_still_saved(self):
        event = {'call_id': 'c2', 'to': '+15125550130', 'completed': True, 'call_length': 0.5,
                 'transcripts': None, 'price': 'x', 'started_at': 'x'}
        self.assertTrue(self.send(event).json()['saved'])
        call = Call.objects.get()
        self.assertEqual((call.duration_seconds, call.cost_usd, call.started_at), (30, None, None))

    def test_repeated_report_does_not_erase_the_transcript(self):
        self.send(EVENT)
        self.send({**EVENT, 'transcripts': []})
        self.assertIn('Where is my order?', Call.objects.get().transcript)

    def test_admin_shows_the_tools_of_the_call(self):
        self.send(EVENT)
        ToolCall.objects.create(tool_name='order_status', outcome='success', conversation_id='call_1')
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
    NUMBER = '+15125550130'

    def setUp(self):
        self.agent, _ = make_agent()
        self.fake = FakeBland(self)
        self.client.force_login(get_user_model().objects.create_superuser('boss'))

    def data(self, **changes):
        return {
            'phone_number': self.NUMBER, 'label': 'Main', 'agent': self.agent.pk,
            'twilio_account_sid': 'AC' + 'a' * 32, 'new_token': 'twilio-token-1', **changes,
        }

    def add(self):
        self.client.post(reverse('admin:platform_core_phonenumber_add'), self.data())
        return PhoneNumber.objects.get()

    def test_connect_change_and_disconnect(self):
        add = reverse('admin:platform_core_phonenumber_add')
        self.assertContains(self.client.post(add, self.data(new_token='')), 'Enter the Auth Token')
        number = self.add()
        self.assertNotIn('twilio-token-1', number.encrypted_twilio_token)
        url = reverse('admin:platform_core_phonenumber_connect', args=[number.pk])
        self.assertContains(self.client.post(url), 'Publish the agent first')

        bland.publish(self.agent)
        with override_settings(BLAND_WEBHOOK_SECRET=''):
            self.assertContains(self.client.post(url), 'BLAND_WEBHOOK_SECRET is empty')
        page = self.client.post(url, follow=True)
        self.assertContains(page, 'Leo answers this number')
        self.assertNotContains(page, 'twilio-token-1')
        self.assertNotContains(page, 'enc-key-1')
        number.refresh_from_db()
        self.assertEqual(self.fake.account['auth_token'], 'twilio-token-1')
        self.assertNotIn('enc-key-1', number.encrypted_provider_key)
        self.assertEqual(self.fake.answered_by, {self.NUMBER: self.agent.provider_agent_id})
        # Other keys, such as "prompt", would disconnect the agent.
        self.assertEqual(self.fake.numbers[self.NUMBER], {
            'webhook': 'https://voice.example.com/api/webhooks/bland/',
            'timezone': 'America/New_York',
        })

        number.agent = None
        number.save()
        self.assertIn('Press Connect again', phone_numbers.status(number))
        phone_numbers.connect(number)
        self.assertEqual(self.fake.answered_by, {})
        self.assertIn('no agent answers', phone_numbers.status(number))
        paths = [path for _, path in self.fake.calls]
        self.assertEqual((paths.count('/v1/accounts'), paths.count('/v1/inbound/insert')), (1, 1))

    def test_failure_halfway_is_visible_and_can_be_repeated(self):
        number = self.add()
        bland.publish(self.agent)
        self.fake.fail = {'attach': (409, {'errors': [{'message': 'number is busy'}]})}
        with self.assertRaisesMessage(bland.PublishError, 'number is busy'):
            phone_numbers.connect(PhoneNumber.objects.get())
        self.assertIn('Press Connect again', phone_numbers.status(PhoneNumber.objects.get()))
        self.fake.fail = {'5125550130': (500, {})}  # only the webhook step
        with self.assertRaises(bland.PublishError):
            phone_numbers.connect(PhoneNumber.objects.get())
        self.assertIn('Press Connect again', phone_numbers.status(PhoneNumber.objects.get()))
        self.fake.fail = {}
        phone_numbers.connect(PhoneNumber.objects.get())
        number.refresh_from_db()
        self.assertIn('Leo answers', phone_numbers.status(number))

    def test_number_that_is_already_in_bland(self):
        number = self.add()
        bland.publish(self.agent)
        self.fake.numbers[self.NUMBER] = {}
        phone_numbers.connect(number)
        self.assertIn('Leo answers', phone_numbers.status(number))

    def test_number_of_another_account_is_refused(self):
        number = self.add()
        bland.publish(self.agent)
        self.fake.fail = {
            'insert': (200, {'status': 'success', 'inserted': []}), '5125550130': (404, {}),
        }
        with self.assertRaisesMessage(bland.PublishError, 'belongs to this Twilio account'):
            phone_numbers.connect(number)
        # A v1 address can report an error with status 200.
        self.fake.fail = {'insert': (200, {'status': 'error', 'message': 'wrong account'})}
        with self.assertRaisesMessage(bland.PublishError, 'wrong account'):
            phone_numbers.connect(number)

    def test_new_twilio_login_is_sent_to_bland(self):
        number = self.add()
        bland.publish(self.agent)
        phone_numbers.connect(number)
        url = reverse('admin:platform_core_phonenumber_change', args=[number.pk])
        self.client.post(url, self.data(label='Other', new_token=''))
        self.assertTrue(PhoneNumber.objects.get().encrypted_provider_key)
        self.client.post(url, self.data(new_token='twilio-token-2'))
        self.assertFalse(PhoneNumber.objects.get().encrypted_provider_key)
        phone_numbers.connect(PhoneNumber.objects.get())
        self.assertEqual(self.fake.account['auth_token'], 'twilio-token-2')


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
