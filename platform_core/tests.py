from io import StringIO

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from .models import Agent, Business, Knowledge
from .services.prompts import SAFETY_RULES, build_prompt


def make_agent(business_name='Bright Dental', **kwargs):
    business = Business.objects.create(name=business_name, industry='dental clinic')
    values = {'name': 'Leo', 'greeting': 'Hello', 'instructions': 'Book appointments.', **kwargs}
    return Agent.objects.create(business=business, **values)


class PromptTests(TestCase):
    def test_contains_business_instructions_and_safety_rules(self):
        prompt = build_prompt(make_agent())
        self.assertIn('Leo, a phone support agent for Bright Dental', prompt)
        self.assertIn('Book appointments.', prompt)
        self.assertTrue(prompt.endswith(SAFETY_RULES))

    def test_only_own_active_knowledge_is_used(self):
        agent = make_agent()
        other = Business.objects.create(name='Other', industry='shop')
        Knowledge.objects.create(business=agent.business, title='A', content='own-active')
        Knowledge.objects.create(
            business=agent.business, title='B', content='own-hidden', is_active=False
        )
        Knowledge.objects.create(business=other, title='C', content='other-business')
        prompt = build_prompt(agent)
        self.assertIn('own-active', prompt)
        self.assertNotIn('own-hidden', prompt)
        self.assertNotIn('other-business', prompt)

    def test_transfer_is_offered_only_with_a_number(self):
        without = build_prompt(make_agent())
        with_number = build_prompt(make_agent('Second', transfer_phone='+15125550120'))
        self.assertIn('You cannot transfer calls', without)
        self.assertIn('offer to transfer the call', with_number)


class ValidationTests(TestCase):
    def test_bad_values_are_rejected(self):
        with self.assertRaises(ValidationError):
            Business(name='X', industry='shop', timezone='Mars/Base').full_clean()
        agent = make_agent()
        for field, value in [('transfer_phone', '512-555'), ('max_call_minutes', 0)]:
            with self.subTest(field=field):
                setattr(agent, field, value)
                with self.assertRaises(ValidationError):
                    agent.full_clean()
                agent.refresh_from_db()


class SeedTests(TestCase):
    def test_second_run_keeps_admin_changes_without_duplicates(self):
        call_command('seed_demo', api_url='https://api.example.com', stdout=StringIO())
        Agent.objects.update(greeting='Changed in admin')
        call_command('seed_demo', api_url='https://api.example.com', stdout=StringIO())
        self.assertEqual(Agent.objects.get(name='Mia').greeting, 'Changed in admin')
        self.assertEqual(Knowledge.objects.count(), 7)


class AdminTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('tester'))

    def test_pages_open(self):
        for model in ['business', 'agent', 'knowledge']:
            for page in ['changelist', 'add']:
                with self.subTest(model=model, page=page):
                    response = self.client.get(reverse(f'admin:platform_core_{model}_{page}'))
                    self.assertEqual(response.status_code, 200)

    def test_preview_is_shown_and_escaped(self):
        agent = make_agent(instructions='<script>alert(1)</script>')
        response = self.client.get(reverse('admin:platform_core_agent_change', args=[agent.pk]))
        self.assertContains(response, '# Safety rules')
        self.assertNotContains(response, '<script>alert(1)</script>')

    def test_business_with_agent_and_faq_can_be_added_on_one_page(self):
        response = self.client.post(reverse('admin:platform_core_business_add'), {
            'name': 'Bright Dental', 'industry': 'dental clinic',
            'timezone': 'America/New_York', 'is_active': 'on',
            'agents-TOTAL_FORMS': 1, 'agents-INITIAL_FORMS': 0,
            'agents-0-name': 'Leo', 'agents-0-greeting': 'Hello',
            'agents-0-instructions': 'Help patients.', 'agents-0-is_active': 'on',
            'knowledge-TOTAL_FORMS': 1, 'knowledge-INITIAL_FORMS': 0,
            'knowledge-0-title': 'Hours', 'knowledge-0-content': '9 to 5',
            'knowledge-0-is_active': 'on',
        })
        self.assertEqual(response.status_code, 302)
        business = Business.objects.get()
        self.assertEqual(business.agents.get().max_call_minutes, 10)
        self.assertEqual(business.knowledge.get().title, 'Hours')
