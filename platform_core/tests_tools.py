from io import StringIO

from cryptography.fernet import Fernet
from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Agent, ApiConnection, Business, Tool, ToolParameter
from .services.crypto import SecretUnreadable
from .validators import validate_base_url, validate_path, validate_response_fields

SECRET = 'client-secret-123'


def make_connection(business_name='Bright Dental', **kwargs):
    business = Business.objects.create(name=business_name, industry='clinic')
    return ApiConnection.objects.create(
        business=business, name='Main', base_url='https://api.example.com', **kwargs
    )


def make_tool(connection, name='lookup', **kwargs):
    return Tool.objects.create(
        connection=connection, name=name, description='Look up', path='/lookup', **kwargs
    )


class SecretTests(TestCase):
    def test_secret_is_encrypted_and_readable_again(self):
        connection = make_connection()
        connection.set_secret(SECRET)
        connection.save()
        connection.refresh_from_db()
        self.assertNotIn(SECRET, connection.encrypted_secret)
        self.assertEqual(connection.get_secret(), SECRET)

    def test_wrong_encryption_key_gives_clear_error(self):
        connection = make_connection()
        connection.set_secret(SECRET)
        with override_settings(ENCRYPTION_KEY=Fernet.generate_key().decode()):
            with self.assertRaises(SecretUnreadable):
                connection.get_secret()


class ValidatorTests(TestCase):
    def assertRejected(self, validator, value):
        with self.subTest(value=value), self.assertRaises(ValidationError):
            validator(value)

    def test_base_url(self):
        with override_settings(DEBUG=False):
            validate_base_url('https://api.example.com/v1')
            for value in [
                'http://api.example.com', 'http://127.0.0.1:8000', 'ftp://example.com',
                'https://user:pw@example.com', 'https://example.com?a=1',
            ]:
                self.assertRejected(validate_base_url, value)
        with override_settings(DEBUG=True):
            validate_base_url('http://127.0.0.1:8000')
            self.assertRejected(validate_base_url, 'http://192.168.0.5')

    def test_path(self):
        validate_path('/orders/{order_number}/items')
        for value in ['orders', '//evil.com', '/a/../b', '/a?b=1', '/a b', '/{Bad}', '/{open']:
            self.assertRejected(validate_path, value)

    def test_response_fields(self):
        validate_response_fields('order.status\neta')
        self.assertRejected(validate_response_fields, 'order..status')


class ToolRuleTests(TestCase):
    def test_tool_name_is_unique_in_business_across_connections(self):
        first = make_connection()
        second = ApiConnection.objects.create(
            business=first.business, name='Second', base_url='https://b.example.com'
        )
        make_tool(first)
        with self.assertRaises(ValidationError):
            Tool(connection=second, name='lookup', description='x', path='/x').full_clean()

    def test_agent_only_gets_active_tools_of_own_business(self):
        own = make_connection()
        other = make_connection('Other')
        agent = Agent.objects.create(
            business=own.business, name='Leo', greeting='Hi', instructions='Help'
        )
        good = make_tool(own)
        agent.tools.add(good, make_tool(own, 'off', is_active=False), make_tool(other, 'foreign'))
        self.assertEqual(list(agent.available_tools()), [good])
        ApiConnection.objects.filter(pk=own.pk).update(is_active=False)
        self.assertFalse(agent.available_tools().exists())


class SeedToolTests(TestCase):
    def test_seed_twice_gives_valid_tools_without_duplicates(self):
        call_command('seed_demo', api_url='https://api.example.com', stdout=StringIO())
        call_command('seed_demo', api_url='https://api.example.com', stdout=StringIO())
        self.assertEqual(Tool.objects.count(), 4)
        self.assertEqual(ToolParameter.objects.count(), 12)
        self.assertEqual(Agent.objects.get(name='Mia').tools.count(), 2)
        for item in [*Tool.objects.all(), *ToolParameter.objects.all()]:
            item.full_clean()


class ToolAdminTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('tester'))

    def connection_data(self, business, **changes):
        return {
            'business': business.pk, 'name': 'Shop', 'base_url': 'https://api.example.com',
            'timeout_seconds': 8, 'is_active': 'on', 'auth_type': 'bearer',
            'header_name': 'X-API-Key', 'username': '', 'new_secret': '', **changes,
        }

    def tool_data(self, connection, parameters, **changes):
        data = {
            'connection': connection.pk, 'name': 'order_status', 'description': 'Status',
            'method': 'GET', 'path': '/orders/{order_number}', 'response_fields': 'status',
            'is_active': 'on', 'parameters-TOTAL_FORMS': len(parameters),
            'parameters-INITIAL_FORMS': 0, **changes,
        }
        for index, parameter in enumerate(parameters):
            row = {
                'source': 'caller', 'data_type': 'string', 'required': 'on',
                'description': 'Order number', **parameter,
            }
            data.update({f'parameters-{index}-{key}': value for key, value in row.items()})
        return data

    def test_secret_is_saved_kept_hidden_and_cleared(self):
        business = Business.objects.create(name='Shop', industry='shop')
        add = reverse('admin:platform_core_apiconnection_add')
        self.assertContains(
            self.client.post(add, self.connection_data(business)), 'needs a key, token or password'
        )
        response = self.client.post(add, self.connection_data(business, new_secret=SECRET))
        self.assertEqual(response.status_code, 302)
        connection = ApiConnection.objects.get()
        self.assertEqual(connection.get_secret(), SECRET)

        change = reverse('admin:platform_core_apiconnection_change', args=[connection.pk])
        page = self.client.get(change)
        self.assertNotContains(page, SECRET)
        self.assertNotContains(page, connection.encrypted_secret)

        self.client.post(change, self.connection_data(business, name='Renamed'))
        connection.refresh_from_db()
        self.assertEqual((connection.name, connection.get_secret()), ('Renamed', SECRET))
        self.assertFalse(LogEntry.objects.filter(change_message__contains=SECRET).exists())

        self.client.post(change, self.connection_data(business, auth_type='none'))
        connection.refresh_from_db()
        self.assertFalse(connection.has_secret)

    def test_tool_parameters_must_match_path_and_method(self):
        connection = make_connection()
        url = reverse('admin:platform_core_tool_add')
        in_path = {'name': 'order_number', 'location': 'path'}
        in_body = {'name': 'note', 'location': 'body'}
        self.assertContains(
            self.client.post(url, self.tool_data(connection, [])), 'needs one parameter'
        )
        self.assertContains(
            self.client.post(url, self.tool_data(connection, [in_path, in_body])),
            'GET has no JSON body',
        )
        self.assertFalse(Tool.objects.exists())
        response = self.client.post(url, self.tool_data(connection, [in_path]))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Tool.objects.get().parameters.count(), 1)

    def test_agent_cannot_save_tool_of_another_business(self):
        own, other = make_connection(), make_connection('Other')
        agent = Agent.objects.create(
            business=own.business, name='Leo', greeting='Hi', instructions='Help'
        )
        foreign = make_tool(other, 'foreign')
        response = self.client.post(
            reverse('admin:platform_core_agent_change', args=[agent.pk]),
            {
                'business': own.business.pk, 'name': 'Leo', 'is_active': 'on', 'greeting': 'Hi',
                'instructions': 'Help', 'max_call_minutes': 10, 'tools': [foreign.pk],
            },
        )
        self.assertContains(response, 'These belong to another business')
        self.assertFalse(agent.tools.exists())

    def test_seeded_pages_open(self):
        call_command('seed_demo', api_url='https://api.example.com', stdout=StringIO())
        for model in [ApiConnection, Tool]:
            name = model._meta.model_name
            for url in [
                reverse(f'admin:platform_core_{name}_changelist'),
                reverse(f'admin:platform_core_{name}_change', args=[model.objects.first().pk]),
            ]:
                with self.subTest(url=url):
                    self.assertEqual(self.client.get(url).status_code, 200)
