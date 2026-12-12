import hashlib
import http.client
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import panel_common
import panel_service as app
import remote_access as access


class PublicTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.temp.name) / 'http.sock')
        self.config = {'enabled': True, 'port': 8449, 'allow_any': False,
                       'allow': ['192.0.2.0/24'], 'owner': {'id': 'test', 'role': 'owner'},
                       'password': {'salt': 'ab' * 16, 'iterations': 1000,
                                    'hash': hashlib.pbkdf2_hmac('sha256', b'a long test password', bytes.fromhex('ab'*16), 1000).hex()}}
        self.mock = patch.object(access, 'load', return_value=self.config)
        self.mock.start()
        app.SESSIONS.clear(); app.ATTEMPTS.clear()
        self.server = app.Server(self.path, app.Public)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.cookie = ''
        self.csrf = ''

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        self.mock.stop(); self.temp.cleanup()

    def request(self, path, data=None, extra=None):
        headers = {'X-AWG-Client-IP': '192.0.2.1', 'X-AWG-Host': '198.51.100.1:8449',
                   'Origin': 'https://198.51.100.1:8449', 'Content-Type': 'application/json',
                   'Cookie': self.cookie, 'X-CSRF-Token': self.csrf}
        headers.update(extra or {})
        method = 'GET' if data is None else 'POST'
        payload = json.dumps(data).encode() if data is not None else b''
        headers.update({'Host':'localhost','Content-Length':str(len(payload))})
        wire = f'{method} {path} HTTP/1.0\r\n' + ''.join(f'{k}: {v}\r\n' for k,v in headers.items()) + '\r\n'
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(3)
            sock.connect(self.path)
            # The handler may reject the origin before reading the HTTP body.
            sock.sendall(wire.encode() + payload)
            with http.client.HTTPResponse(sock) as response:
                response.begin()
                body = response.read()
                if response.getheader('Content-Type', '').startswith('application/json'):
                    body = json.loads(body)
                return response.status, dict(response.getheaders()), body

    def login(self):
        status, headers, body = self.request('/api/login', {'password': 'a long test password'})
        self.assertEqual(status, 200)
        self.assertIn('Secure; HttpOnly; SameSite=Strict', headers['Set-Cookie'])
        self.cookie = headers['Set-Cookie'].split(';')[0]
        self.csrf = body['csrf']

    def test_requires_session_and_cannot_spoof_native_role(self):
        self.assertEqual(self.request('/api/state', extra={'X-UserId': 'owner', 'X-UserRole': 'owner'})[0], 401)
        self.login()
        with patch.object(app.UniFi, 'snapshot', return_value={'connections': []}):
            self.assertEqual(self.request('/api/state')[0], 200)
        self.assertEqual(self.request('/api/session', extra={'X-AWG-Client-IP': '192.0.2.2'})[0], 401)
        self.assertEqual(self.request('/api/state', extra={'X-AWG-Client-IP': '203.0.113.3', 'X-Forwarded-For': '192.0.2.1'})[0], 403)

    def test_csrf_origin_logout_and_expiration(self):
        self.login()
        self.assertEqual(self.request('/api/logout', {}, {'Origin': 'https://evil.example'})[0], 403)
        self.assertEqual(self.request('/api/logout', {}, {'X-CSRF-Token': 'wrong'})[0], 403)
        self.assertEqual(self.request('/api/logout', {})[0], 200)
        self.assertEqual(self.request('/api/session')[0], 401)
        self.login()
        next(iter(app.SESSIONS.values()))['seen'] = time.monotonic() - 1801
        self.assertEqual(self.request('/api/session')[0], 401)

    def test_login_throttle_and_closed_configuration(self):
        for _ in range(5):
            self.assertEqual(self.request('/api/login', {'password': 'wrong'})[0], 401)
        self.assertEqual(self.request('/api/login', {'password': 'a long test password'})[0], 429)
        self.config['enabled'] = False
        self.assertEqual(self.request('/api/session')[0], 403)

    def test_separate_client_and_server_permissions_on_every_request(self):
        self.login()
        assets = patch.object(app, 'ROOT', (Path(__file__).resolve().parents[1] / 'package'))
        assets.start()
        self.addCleanup(assets.stop)
        with patch.object(app.UniFi, 'snapshot', return_value={}), patch.object(app.UniFi, 'networks', return_value=[]), patch.object(app, 'native', return_value={'ok': True}) as api:
            for enabled in (['client'], ['server'], ['client','server'], []):
                self.config.update(enabled=bool(enabled), sections=enabled)
                self.assertEqual(self.request('/api/state')[0] == 200, 'client' in enabled)
                self.assertEqual(self.request('/api/server/state')[0] == 200, 'server' in enabled)
                for section in ('server', 'client'):
                    self.assertEqual(self.request('/'+section)[0] == 200, section in enabled)
                self.assertEqual(self.request('/server-view.js')[0] == 200, 'server' in enabled)
                api.reset_mock()
                self.assertEqual(self.request('/api/server/export', {'id':'dev','format':'conf'})[0] == 200, 'server' in enabled)
                self.assertEqual(api.called, 'server' in enabled)
                self.assertNotEqual(self.request('/api/server/configure',{}, {'X-CSRF-Token':'wrong'})[0], 200)
                self.assertNotEqual(self.request('/api/server/configure',{}, {'Origin':'https://example.test'})[0], 200)
                self.assertNotEqual(self.request('/api/server/state',extra={'X-AWG-Client-IP':'203.0.113.77'})[0], 200)

    def test_only_explicit_awg_routes(self):
        self.login()
        for path in ['/api/configure', '/api/s/default/rest/networkconf', '/api/delete-all']:
            self.assertEqual(self.request(path, {})[0], 404)
        for path in ['/../remote-access.json', '/remote/server.key', '/proxy/network/api/self']:
            self.assertEqual(self.request(path)[0], 404)
        self.assertEqual(self.request('/api/session', extra={'X-AWG-Host': 'evil.example:8449'})[0], 403)


class ValidationTests(unittest.TestCase):
    def test_only_persist_a_valid_verifier(self):
        owner = {'id': 'native-admin', 'role': 'owner'}
        form = {'enabled': True, 'port': 8449, 'allow_any': True}
        record = access.password_hash('long enough test password')
        old = {**form, 'password': {**record, 'unexpected': 'discard me'}}
        self.assertEqual(access.validate(form, old, owner)['password'], record)
        for bad in ['plain text', None, {'hash': 'missing salt'}, {**record, 'iterations': 0},
                    {**record,'hash':'z'*64}, {**record, 'salt':'aa'}]:
            with self.assertRaises(ValueError):
                access.validate(form, {'password': bad}, owner)
            disabled=access.validate({'enabled':False}, {'password':bad}, owner)
            self.assertIsNone(disabled['password'])
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/'gateway.json'
            access.write(target, json.dumps(access.validate(form, old, owner)))
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)
            self.assertEqual(list(target.parent.iterdir()),[target])
            self.assertEqual(json.loads(target.read_text())['password'],record)

    def test_tcp_listener_on_specific_address(self):
        import io
        line = 'sl local_address remote_address st\n1: 010200C0:2101 00000000:0000 0A\n'
        with patch.object(Path, 'open', return_value=io.StringIO(line)):
            self.assertRaisesRegex(ValueError, 'занят', access.check_tcp_port, 8449)

    def test_allowlist_password_and_port(self):
        old = {'password': None, 'enabled': False}
        owner = {'id': 'native-admin', 'role': 'owner'}
        form = {'enabled': True, 'port': 8449, 'allow_any': False, 'allow': ['192.0.2.7/24'], 'password': 'long enough test password'}
        value = access.validate(form, old, owner)
        self.assertEqual(value['allow'], ['192.0.2.0/24'])
        self.assertTrue(app.password_ok(form['password'], value['password']))
        self.assertNotIn(form['password'], json.dumps(value))
        for changes in [{'allow': []}, {'password': 'short'}, {'port': 8443}, {'allow': ['0.0.0.0/0']}, {'allow': ['::/0']}, {'allow': ['1.2.3.4; allow all;']}]:
            with self.assertRaises(ValueError):
                access.validate({**form, **changes}, old, owner)
        self.assertFalse(access.validate({'enabled': False}, value, owner)['enabled'])

    def test_migration_requires_exact_bridge_and_unique_legacy_to_uuid(self):
        client = panel_common.UniFi({'id': 'test', 'role': 'owner'})
        old = '1'*24
        uuid = '11111111-2222-4333-8444-555555555555'
        cfg = '[Interface]\nPrivateKey = synthetic\n[Peer]\nPublicKey = synthetic\n'
        c = dict(id='1', network_id=old)
        row = dict(_id=uuid, purpose='vpn-client', vpn_type='wireguard-client',
                   wireguard_client_configuration_filename='amneziawg-1.conf',
                   wireguard_client_configuration_file=cfg.replace('\n','\r\n'))
        with patch.object(panel_common, 'native', return_value={'config':cfg}) as call:
            self.assertIs(client.profile(c,[row],local_config=lambda:cfg),row)
            call.assert_not_called()
            self.assertIs(client.profile(c,[row]),row)
            call.assert_called_once_with('profile',{'id':'1'})
            for other in (None, '', '****', cfg+'Endpoint = different', cfg.replace('synthetic','foreign')):
                with self.assertRaises(ValueError):
                    client.profile(c,[dict(row,wireguard_client_configuration_file=other)])
            for previous, new in ((old, '2'*24),(uuid, '2'*24),(uuid, uuid.replace('1','2')),('bad',uuid)):
                with self.assertRaises(ValueError):
                    client.profile(dict(c,network_id=previous),[dict(row,_id=new)])
            with self.assertRaises(ValueError):
                client.profile(c,[row,row])
            self.assertEqual(c['network_id'],old)

    def test_never_operates_on_unrelated_native_profile(self):
        client = panel_common.UniFi({'id': 'test', 'role': 'owner'})
        c = {'id': '1', 'network_id': 'real'}
        ordinary = {'_id': 'other', 'purpose': 'vpn-client', 'vpn_type': 'wireguard-client',
                    'wireguard_client_configuration_filename': 'ordinary.conf'}
        self.assertIsNone(client.profile(c, [ordinary]))
        with self.assertRaises(ValueError):
            client.profile(c, [{**ordinary, 'wireguard_client_configuration_filename': 'amneziawg-1.conf'}])
        with patch.object(panel_common, 'native', return_value={'connections': [{'id': '1', 'network_id': 'real'}]}), \
             patch.object(client, 'networks', return_value=[{**ordinary, '_id': 'real', 'wireguard_client_configuration_filename': 'amneziawg-1.conf'}]), \
             patch.object(client, 'policies', return_value=[{'network_id': 'real'}]), \
             patch.object(client, 'request') as request:
            with self.assertRaisesRegex(ValueError, 'политики'):
                client.delete('1')
            request.assert_not_called()

    def test_nginx_separate_listener_and_acl(self):
        text = access.nginx_config({'port': 8449, 'allow_any': False, 'allow': ['192.0.2.0/24']})
        self.assertIn('allow 192.0.2.0/24;', text)
        self.assertIn('deny all;', text)
        self.assertNotIn('8081', text)
        self.assertNotIn('listen [::]', text)
        self.assertIn('proxy_set_header X-AWG-Client-IP $remote_addr;', text)
        self.assertIn('error_page 497 =308 https://$awg_redirect_host:8449$request_uri;', text)

    def test_saved_enable_state_reaches_engine_only_after_native_accepts(self):
        client = panel_common.UniFi({'id': 'test', 'role': 'owner'})
        row = {'id': '1', 'network_id': 'owned', 'enabled': True, 'backup': ''}
        record = {'_id': 'owned', 'purpose': 'vpn-client', 'vpn_type': 'wireguard-client',
                  'wireguard_client_configuration_filename': 'amneziawg-1.conf'}
        data = {'id': '1', 'name': 'Test', 'enabled': False, 'backup': '', 'auto_return': True}
        calls = []
        def engine(path='state', data=None):
            calls.append(('engine', path, data))
            return {'connections': [row]}
        def update(*args):
            calls.append(('native', args[1], args[2]))
            return [record]
        with patch.object(panel_common, 'native', side_effect=engine), \
             patch.object(client, 'networks', return_value=[record]), \
             patch.object(client, 'request', side_effect=update) as request:
            client.save(data)
            self.assertEqual(calls[-2][0:2], ('native', 'PUT'))
            self.assertEqual(calls[-1][0:2], ('engine', 'settings'))
            self.assertIs(calls[-1][2]['enabled'], False)
            calls.clear()
            request.side_effect = ValueError('native rejected')
            with self.assertRaises(ValueError):
                client.save(data)
            self.assertFalse(any(c[1] == 'settings' for c in calls))


if __name__ == '__main__':
    unittest.main()
