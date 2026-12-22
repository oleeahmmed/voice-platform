import datetime
import json
import ssl
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from .models import Agent, ApiConnection, Business, Tool, ToolCall, ToolParameter
from .services import http_client
from .services.tool_runner import run_tool

SECRET = 'client-secret-123'
Outcome = ToolCall.Outcome


def make_agent(name='Shop', **connection):
    business = Business.objects.create(name=name, industry='shop')
    api = ApiConnection(
        business=business, name='Main', base_url='https://api.example.com/v1', **connection
    )
    api.set_secret(SECRET)
    api.save()
    agent = Agent.objects.create(business=business, name='Leo', greeting='Hi', instructions='Help')
    return agent, api


def add_tool(agent, api, parameters=(), **kwargs):
    values = {'name': 'lookup', 'description': 'x', 'path': '/orders', 'method': 'POST', **kwargs}
    tool = Tool.objects.create(connection=api, **values)
    for parameter in parameters:
        ToolParameter.objects.create(tool=tool, **{'description': 'x', **parameter})
    agent.tools.add(tool)
    return tool


class FakeApi:
    """Replaces the network. Nothing leaves this computer."""

    def __init__(self, test, answer=None, status=200, error=None):
        self.requests = []

        def handle(request):
            self.requests.append(request)
            if error:
                raise error
            if isinstance(answer, bytes):
                return httpx.Response(status, content=answer)
            return httpx.Response(status, json=answer)

        client = lambda: httpx.Client(transport=httpx.MockTransport(handle))  # noqa: E731
        for name, value in [('new_client', client), ('resolve_address', lambda host: '93.184.216.34')]:
            patcher = mock.patch.object(http_client, name, value)
            patcher.start()
            test.addCleanup(patcher.stop)


class RequestTests(TestCase):
    def test_values_go_to_path_query_and_body(self):
        agent, api = make_agent(auth_type='bearer')
        add_tool(agent, api, path='/orders/{number}/note', parameters=[
            {'name': 'number', 'location': 'path'},
            {'name': 'verbose', 'location': 'query', 'data_type': 'boolean'},
            {'name': 'note', 'api_name': 'noteText'},
            {'name': 'count', 'data_type': 'integer'},
            {'name': 'store', 'source': 'fixed', 'fixed_value': '12'},
            {'name': 'phone', 'source': 'caller_phone'},
        ])
        fake = FakeApi(self, {})
        result = run_tool(
            agent, 'lookup',
            {'number': 'a/b?c', 'verbose': True, 'note': ' hi ', 'count': '3', 'extra': 'ignored'},
            caller_phone='+15125550101',
        )
        self.assertTrue(result.success)
        request = fake.requests[0]
        self.assertEqual(request.url.raw_path, b'/v1/orders/a%2Fb%3Fc/note?verbose=true')
        self.assertEqual(request.headers['Host'], 'api.example.com')
        self.assertEqual(request.headers['Authorization'], f'Bearer {SECRET}')
        self.assertEqual(json.loads(request.content), {
            'noteText': 'hi', 'count': 3, 'store': '12', 'phone': '+15125550101',
        })

    def test_other_login_types(self):
        cases = [
            ('api_key', 'X-API-Key', SECRET),
            ('basic', 'Authorization', httpx.BasicAuth('u', SECRET)._auth_header),
            ('none', 'Authorization', None),
        ]
        fake = FakeApi(self, {})
        for auth_type, header, expected in cases:
            with self.subTest(auth_type=auth_type):
                agent, api = make_agent(auth_type, auth_type=auth_type, username='u')
                add_tool(agent, api)
                run_tool(agent, 'lookup', {})
                self.assertEqual(fake.requests[-1].headers.get(header), expected)

    def test_bad_or_missing_values_never_reach_the_api(self):
        agent, api = make_agent()
        add_tool(agent, api, path='/o/{number}', parameters=[
            {'name': 'number', 'location': 'path'}, {'name': 'count', 'data_type': 'integer'},
        ])
        fake = FakeApi(self, {})
        for arguments in [
            {}, {'number': '..', 'count': 1}, {'number': '1', 'count': 'many'},
            {'number': '1', 'count': 1.5}, {'number': {'a': 1}, 'count': 1},
            {'number': 'x' * 3000, 'count': 1}, {'number': ' ', 'count': 1},
        ]:
            with self.subTest(arguments=str(arguments)[:40]):
                result = run_tool(agent, 'lookup', arguments)
                self.assertEqual(result.outcome, Outcome.MISSING_INFORMATION)
        self.assertEqual(fake.requests, [])


class AnswerTests(TestCase):
    def test_agent_sees_only_allowed_fields(self):
        agent, api = make_agent()
        add_tool(agent, api, response_fields='order.status\nitems.name\nitems.0.name\nmissing')
        FakeApi(self, {
            'order': {'status': 'packing', 'card': '4111'}, 'email': 'private@example.com',
            'items': [{'name': 'Eggs', 'cost': 1}, {'name': 'Milk'}],
        })
        self.assertEqual(run_tool(agent, 'lookup', {}).for_agent(), {
            'success': True, 'message': 'Done.', 'data': {
                'order.status': 'packing', 'items.name': ['Eggs', 'Milk'], 'items.0.name': 'Eggs',
            },
        })

    def test_no_fields_configured_shows_nothing(self):
        agent, api = make_agent()
        add_tool(agent, api)
        FakeApi(self, {'email': 'private@example.com'})
        self.assertEqual(run_tool(agent, 'lookup', {}).data, {})

    def test_success_without_expected_fields_warns_the_agent(self):
        agent, api = make_agent()
        add_tool(agent, api, response_fields='status')
        FakeApi(self, b'<html>hello</html>')
        result = run_tool(agent, 'lookup', {})
        self.assertIn('Do not guess', result.message)

    def test_failures(self):
        cases = [
            ('GET', 404, None, Outcome.NOT_FOUND),
            ('POST', 422, None, Outcome.REJECTED),
            ('POST', 401, None, Outcome.UNAVAILABLE),
            ('POST', 302, None, Outcome.UNAVAILABLE),
            ('GET', 500, None, Outcome.UNAVAILABLE),
            ('POST', 500, None, Outcome.UNCERTAIN),
            ('GET', 200, httpx.ReadTimeout('x'), Outcome.UNAVAILABLE),
            ('POST', 200, httpx.ReadTimeout('x'), Outcome.UNCERTAIN),
            ('POST', 200, httpx.ConnectError('x'), Outcome.UNAVAILABLE),
        ]
        for number, (method, status, error, expected) in enumerate(cases):
            with self.subTest(method=method, status=status, error=error):
                agent, api = make_agent(f'Shop {number}')
                add_tool(agent, api, method=method)
                fake = FakeApi(self, {'detail': 'internal text'}, status, error)
                result = run_tool(agent, 'lookup', {})
                self.assertEqual(result.outcome, expected)
                self.assertNotIn('internal text', str(result.for_agent()))
                self.assertEqual(len(fake.requests), 1)  # never retried

    def test_log_hides_secret_and_caller_details(self):
        agent, api = make_agent(auth_type='api_key')
        add_tool(agent, api, parameters=[{'name': 'customer'}])
        FakeApi(self, {})
        run_tool(agent, 'lookup', {'customer': 'Sarah', 'junk': 'Sarah'}, conversation_id='c1')
        call = ToolCall.objects.get()
        self.assertEqual(call.arguments, {'customer': 'S***'})
        self.assertEqual((call.outcome, call.conversation_id), (Outcome.SUCCESS, 'c1'))
        self.assertNotIn(SECRET, str(vars(call)))


class AddressTests(SimpleTestCase):
    def test_internal_addresses_are_blocked(self):
        for address in ['127.0.0.1', '10.0.0.5', '192.168.1.1', '169.254.169.254', '0.0.0.0']:
            with self.subTest(address=address):
                with self.assertRaises(http_client.CallFailed) as caught:
                    http_client.resolve_address(address)
                self.assertEqual(caught.exception.reason, 'address_not_allowed')

    def test_one_internal_address_among_public_ones_is_blocked(self):
        found = [(2, 1, 6, '', (ip, 0)) for ip in ['93.184.216.34', '10.0.0.1']]
        with mock.patch('socket.getaddrinfo', return_value=found):
            with self.assertRaises(http_client.CallFailed):
                http_client.resolve_address('mixed.example.com')


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == '/redirect':
            self.send_response(302)
            self.send_header('Location', '/ok')
            self.end_headers()
            return
        self.send_response(200)
        self.end_headers()
        try:
            if self.path == '/slow':
                for _ in range(30):
                    self.wfile.write(b'x')
                    time.sleep(0.1)
            elif self.path == '/large':
                self.wfile.write(b'x' * (http_client.MAX_RESPONSE_BYTES + 100_000))
            else:
                self.wfile.write(self.headers['Host'].encode())
        except OSError:
            pass  # The client stopped reading, as it should.

    def log_message(self, *args):
        pass


class RealConnectionTests(SimpleTestCase):
    """Real HTTP and HTTPS against a small server on this computer."""

    def start_server(self, context=None):
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        server.handle_error = lambda *args: None
        if context:
            server.socket = context.wrap_socket(server.socket, server_side=True)
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_port

    def get(self, url, timeout=5):
        return http_client.send(
            'GET', url, headers={}, params={}, json=None, auth=None, timeout=timeout
        )

    @override_settings(DEBUG=True)
    def test_http_limits(self):
        base = f'http://127.0.0.1:{self.start_server()}'
        self.assertEqual(self.get(f'{base}/ok'), (200, base.removeprefix('http://').encode()))
        self.assertEqual(self.get(f'{base}/redirect')[0], 302)
        for path, timeout, reason in [('slow', 0.5, 'timeout'), ('large', 5, 'answer_too_large')]:
            with self.subTest(path=path), self.assertRaises(http_client.CallFailed) as caught:
                self.get(f'{base}/{path}', timeout)
            self.assertEqual(caught.exception.reason, reason)

    def test_https_certificate_is_checked_against_the_real_name(self):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'api.test')])
        now = datetime.datetime.now(datetime.timezone.utc)
        certificate = (
            x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName('api.test')]), False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
            .sign(key, hashes.SHA256())
        )
        pem = certificate.public_bytes(serialization.Encoding.PEM)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'server.pem'
            path.write_bytes(pem + key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            ))
            server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server_context.load_cert_chain(path)
        port = self.start_server(server_context)
        trust = ssl.create_default_context(cadata=pem.decode())
        with (
            mock.patch.object(http_client, 'resolve_address', return_value='127.0.0.1'),
            mock.patch.object(http_client, 'new_client', lambda: httpx.Client(verify=trust)),
        ):
            self.assertEqual(self.get(f'https://api.test:{port}/ok')[0], 200)
            with self.assertRaises(http_client.CallFailed) as caught:
                self.get(f'https://other.test:{port}/ok')
        self.assertFalse(caught.exception.sent)


class GatewayTests(TestCase):
    def call(self, agent, token, tool='lookup', data=None):
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        return self.client.post(
            reverse('gateway-tool', args=[agent.pk, tool]), data or {},
            content_type='application/json', headers=headers,
        )

    def test_token_is_required_and_belongs_to_one_agent(self):
        agent, api = make_agent()
        other, _ = make_agent('Other')
        add_tool(agent, api)
        fake = FakeApi(self, {})
        self.assertEqual(self.call(agent, 'guess').status_code, 401)  # no token created yet
        token = agent.get_gateway_token()
        for wrong in [None, 'guess', 'not-ascii-é', other.get_gateway_token()]:
            with self.subTest(token=wrong):
                self.assertEqual(self.call(agent, wrong).status_code, 401)
        self.assertEqual(fake.requests, [])
        self.assertEqual(self.call(agent, token).status_code, 200)
        self.assertEqual(agent.get_gateway_token(), token)
        Business.objects.filter(pk=agent.business_id).update(is_active=False)
        self.assertEqual(self.call(agent, token).status_code, 401)

    def test_arguments_and_answer(self):
        agent, api = make_agent()
        add_tool(agent, api, parameters=[{'name': 'number'}], response_fields='status')
        FakeApi(self, {'status': 'packing'})
        response = self.call(agent, agent.get_gateway_token(), data={'arguments': {'number': '1'}})
        self.assertEqual(response.json()['data'], {'status': 'packing'})
        response = self.call(agent, agent.get_gateway_token(), data={'arguments': 'text'})
        self.assertEqual(response.status_code, 400)

    def test_tool_not_given_to_agent(self):
        agent, api = make_agent()
        agent.tools.remove(add_tool(agent, api))
        fake = FakeApi(self, {})
        response = self.call(agent, agent.get_gateway_token())
        self.assertFalse(response.json()['success'])
        self.assertEqual(fake.requests, [])

    def test_log_is_read_only_in_admin(self):
        agent, api = make_agent()
        add_tool(agent, api)
        FakeApi(self, {})
        run_tool(agent, 'lookup', {})
        self.client.force_login(get_user_model().objects.create_superuser('tester'))
        url = reverse('admin:platform_core_toolcall_change', args=[ToolCall.objects.get().pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, {}).status_code, 403)
        self.assertEqual(
            self.client.get(reverse('admin:platform_core_toolcall_changelist')).status_code, 200
        )
