from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse

from .models import ToolCall
from .tests_gateway import SECRET, FakeApi, add_tool, make_agent


class ToolTestPageTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser('boss'))
        self.agent, self.api = make_agent(auth_type='api_key')

    def make(self, **kwargs):
        tool = add_tool(self.agent, self.api, parameters=[{'name': 'number'}], **kwargs)
        return tool, reverse('admin:platform_core_tool_test', args=[tool.pk])

    def test_tool_page_links_to_test_page(self):
        tool, url = self.make()
        page = self.client.get(reverse('admin:platform_core_tool_change', args=[tool.pk]))
        self.assertContains(page, url)
        self.assertContains(self.client.get(url), 'value_number')

    def test_preview_sends_nothing_and_hides_the_key(self):
        _, url = self.make()
        fake = FakeApi(self, {})
        page = self.client.post(url, {'value_number': '4821', 'action': 'preview'})
        self.assertContains(page, 'POST https://api.example.com/v1/orders')
        self.assertContains(page, '4821')
        self.assertContains(page, 'X-API-Key: (hidden)')
        self.assertNotContains(page, SECRET)
        self.assertEqual(fake.requests, [])
        self.assertFalse(ToolCall.objects.exists())

    def test_run_needs_confirmation_when_it_can_change_something(self):
        _, url = self.make(response_fields='status')
        fake = FakeApi(self, {'status': 'packing', 'customer': {'email': 'private@example.com'}})
        data = {'value_number': '4821', 'action': 'run'}
        self.client.post(url, data)
        self.assertEqual(fake.requests, [])
        page = self.client.post(url, {**data, 'confirm': 'on'})
        self.assertEqual(len(fake.requests), 1)
        self.assertContains(page, 'packing')
        self.assertContains(page, 'customer.email')  # the name of the field
        self.assertNotContains(page, 'private@example.com')  # never its value
        self.assertNotContains(page, 'checked')  # the next run needs a new confirmation
        call = ToolCall.objects.get()
        self.assertTrue(call.is_test)
        self.assertIsNone(call.agent)

    def test_problems_are_explained(self):
        tool, url = self.make(method='GET', response_fields='wrong')
        tool.parameters.update(location='query')
        data = {'value_number': '1', 'action': 'run'}
        for status, text in [
            (401, 'refused the login'), (302, 'redirects'), (500, 'internal error'),
            (200, 'Compare them with the field names'),
        ]:
            with self.subTest(status=status):
                FakeApi(self, {'status': 'x'}, status)
                self.assertContains(self.client.post(url, data), text)
        self.api.set_secret('')
        self.api.save()
        fake = FakeApi(self, {})
        self.assertContains(self.client.post(url, data), 'has no key, token or password')
        self.assertEqual(fake.requests, [])

    def test_only_admins_with_change_permission(self):
        _, url = self.make()
        user = get_user_model().objects.create_user('viewer', is_staff=True)
        user.user_permissions.add(Permission.objects.get(codename='view_tool'))
        self.client.force_login(user)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
