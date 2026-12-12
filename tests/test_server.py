import base64
import json
from pathlib import Path
import secrets
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import zlib

import server_profiles as profiles
from server_manager import Ingress
from server_lan import lan_addresses
from server_mdns import questions
from server_runtime import ServerRuntime
from service import save, validate_name


def decode(text):
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def fake_run(*args, **kwargs):
    if args[0] == 'wg':
        return base64.b64encode(secrets.token_bytes(32)).decode()
    return '[]'


class IngressTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        path = Path(self.temp.name)
        (path / 'client.pub').write_text('fixed-bridge-identity')
        self.c = SimpleNamespace(id='1', enabled=True, active_exit='1', path=path, bridge_ip='10.254.240.5', meta={'name':'Main'})
        self.rt = Mock()
        self.rt.run.side_effect = fake_run
        self.rt.ns.side_effect = fake_run
        self.rt.pid.return_value = None
        self.rt.suggested_endpoint.return_value = ''
        self.rt.lan_error = ''
        self.rt.devices.network_error = ''
        self.ingress = Ingress(path/'server', self.rt, {'1':self.c}, save, validate_name)
        self.form = dict(enabled=True, port=51830, endpoint='vpn.example.org', primary='1')

    def test_closed_before_setup_and_no_network_calls(self):
        self.ingress.monitor()
        self.assertFalse(self.ingress.public()['running'])
        self.assertFalse(self.ingress.path.exists())
        self.rt.run.assert_not_called()
        self.rt.firewall.assert_not_called()
        self.rt.activate.assert_not_called()

    def test_removed_vlan_still_allows_common_but_no_silent_fallback(self):
        self.ingress.configure(self.form)
        ing=self.ingress
        info=dict(id='a'*24,vlan=3900,ip_subnet='172.30.240.1/24',name='AWG Server')
        ing.commit({**ing.config,'native':info})
        api=Mock()
        api.networks.return_value=[{'_id':'b'*24,'name':'LAN'}]
        for mode in ('unifi','vpn',None,'other'):
            with self.assertRaises(ValueError):
                ing.command('add',{'name':'one','mode':mode},api)
        self.assertFalse(ing.config['peers'])
        api.request.assert_not_called()
        ident=ing.command('add',{'name':'one','mode':'common'},api)['id']
        self.assertNotIn('native',ing.config['peers'][ident])
        self.assertEqual(ing.command('offer',{},api),{k:v for k,v in info.items() if k!='id'})
        api.networks.return_value.append({'_id':info['id']})
        with self.assertRaises(ValueError):
            ing.command('offer',{},api)
        api.request.assert_not_called()
        api.networks.return_value.pop()
        offer=ing.command('offer',{},api)
        new_id='c'*24
        def create(path,method,payload):
            api.networks.return_value.append(dict(payload,_id=new_id))
            return [{'_id':new_id}]
        api.request.side_effect=create
        ing.command('integrate',dict(confirm=True,offer=offer),api)
        self.assertEqual(ing.config['native']['id'],new_id)
        self.assertEqual(json.loads(ing.store.read_text()),ing.config)
        self.assertNotIn('native',ing.config['peers'][ident])
        with self.assertRaises(ValueError):
            ing.command('integrate',dict(confirm=True,offer=offer),api)
        api.request.assert_called_once()

    def test_no_objects_mode_without_network(self):
        self.ingress.configure(self.form)
        for mode in ('vpn','unifi'):
            with self.assertRaises(ValueError):
                self.ingress.command('add',{'name':'phone','mode':mode},Mock())
        self.assertFalse(self.ingress.config['peers'])

    def test_journal_tracks_committed_edits_and_survives_server_deletion(self):
        manager = self.ingress
        manager.configure(self.form)
        manager.configure(self.form)
        ident = manager.command('add', {'name': 'phone'})['id']
        manager.command('export', {'id': ident, 'format': 'conf'})
        self.rt.check_port.side_effect = ValueError('occupied')
        with self.assertRaises(ValueError):
            manager.configure({**self.form, 'port': 51950})
        self.rt.check_port.side_effect = None
        manager.configure({**self.form, 'port': 51951, 'endpoint': 'new.example.org'})
        manager.command('revoke', {'id': ident})
        manager.configure({'enabled':False})
        manager.command('delete', {'confirm':True})
        log = manager.public()['events']
        self.assertEqual(len(log), 8)
        self.assertEqual(log[-1]['message'], 'Сервер создан')
        self.assertEqual(log[0]['message'], 'Сервер удалён вместе с профилями устройств')
        self.assertNotIn('51950', str(log))
        recovered = Ingress(manager.path, self.rt, manager.connections, save, validate_name)
        self.assertEqual(recovered.public()['events'], log)
        self.assertFalse(recovered.public()['configured'])
        self.assertEqual(manager.journal.path.stat().st_mode & 0o777, 0o600)
        for i in range(120):
            manager.journal.add(str(i))
        manager.journal.flush()
        self.assertEqual(len(json.loads(manager.journal.path.read_text())['events']), 100)

    def test_presence_route_and_recovery_transitions_run_without_an_open_browser(self):
        manager = self.ingress
        manager.configure(self.form)
        ident = manager.command('add', {'name':'phone'})['id']
        public = manager.config['peers'][ident]['public']
        self.rt.pid.return_value = 10
        def sample(stamp):
            self.rt.counters.return_value = {} if stamp is None else {public:{'handshake':stamp, 'received':1}}
            manager.next_sample = 0
            manager.monitor()
        with patch('server_manager.time.time', return_value=1000):
            for stamp in (0, 1001, None, 820, 900, None, 1001, 819, 818, 1000):
                sample(stamp)
            self.assertTrue(manager.public()['peers'][0]['online'])
            manager = Ingress(manager.path, self.rt, manager.connections, save, validate_name)
            sample(1000)
            self.c.active_exit = '2'
            sample(1000); sample(1000)
            self.c.active_exit = ''
            sample(1000)
            self.c.active_exit = '1'
            sample(1000)
        log = [e['message'] for e in manager.public()['events']]
        self.assertEqual(log.count('Устройство подключилось'), 2)
        self.assertEqual(log.count('Устройство не в сети'), 1)
        self.assertEqual(log.count('Резервный выход · 2'), 1)
        self.assertEqual(log.count('Основной выход · Main'), 2)
        self.assertEqual(log.count('Нет доступного выхода. Трафик заблокирован'), 1)
        before = list(log)
        self.rt.counters.side_effect = RuntimeError('unavailable')
        sample(0)
        self.assertIsNone(manager.public()['peers'][0]['online'])
        self.assertEqual([e['message'] for e in manager.public()['events']], before)
        self.rt.stop.assert_not_called()

    def test_lan_and_bonjour_require_opt_in_and_keep_existing_client_keys(self):
        self.ingress.configure(self.form)
        ident = self.ingress.command('add', {'name':'phone'})['id']
        private = self.ingress.config['peers'][ident]['private']
        self.assertFalse(self.ingress.public()['lan_access'])
        self.assertFalse(self.ingress.public()['bonjour'])
        self.ingress.configure({**self.form,'lan_access':True,'bonjour':True})
        data = self.ingress.command('export', {'id':ident,'format':'conf'})['text']
        self.assertIn('0.0.0.0/0, ::/0, 224.0.0.251/32',data)
        self.assertEqual(self.ingress.config['peers'][ident]['private'],private)
        self.ingress.configure({**self.form, 'port':51950})
        self.assertTrue(self.ingress.public()['bonjour'])
        self.ingress.configure({**self.form, 'lan_access':False})
        self.assertFalse(self.ingress.public()['bonjour'])
        with self.assertRaises(ValueError):
            self.ingress.configure({**self.form,'lan_access':'true'})

    def test_only_connected_lan_bridges_and_their_vlans_are_selected(self):
        links = [{'ifname':n,'linkinfo':{'info_kind':k},'link':parent} for n,k,parent in
                 [('br0','bridge',None),('br0.20','vlan','br0'),('br9','bridge',None),
                  ('wan0','vlan','eth1'),('docker0','bridge',None),('wgclt1','wireguard',None)]]
        addrs = [{'ifname':link['ifname'],'flags':['UP'],'addr_info':[
            {'local':f'10.0.{i}.1','scope':'global','family':'inet','prefixlen':24}]} for i,link in enumerate(links)]
        self.assertEqual([x[0] for x in lan_addresses(links,addrs,{'br9','wan0'})],['br0','br0.20'])

    def test_bonjour_rebuilds_only_relevant_local_questions(self):
        header=bytes.fromhex('000000000001000000000000')
        name=b'\x04_ipp\x04_tcp\x05local\0'
        self.assertTrue(questions(header+name+struct.pack('!HH',12,32769)).endswith(struct.pack('!HH',12,1)))
        for label in (b'\xc0\x0c',name[:-1],b'\x03foo\x03com\0',b'\x04_ssh\x04_tcp\x05local\0'):
            self.assertFalse(questions(header+label+struct.pack('!HH',12,1)))
        self.assertFalse(questions(bytes.fromhex('000084000001000000000000')+name+struct.pack('!HH',12,1)))

    def test_remote_server_settings_journal_has_no_password_or_allow_list(self):
        manager = self.ingress
        sample = dict(enabled=True,sections=['client'],allow_any=False,allow=['192.0.2.1/32'],
                      port=8449,password={'salt':'private-salt','hash':'private-hash'})
        for sections,port in ((['client'],8449),(['server'],8449),(['server'],8451),([],8451)):
            save(manager.access_file,json.dumps({**sample,'sections':sections,'port':port}))
            manager.monitor()
        log=manager.public()['events']
        self.assertEqual(len(log),3)
        self.assertIn('выключен',log[0]['message'])
        self.assertNotIn('private-',str(log))
        self.assertNotIn('192.0.2.',str(log))

    def test_only_a_public_address_on_a_wan_is_suggested(self):
        run = Mock()
        routes = [{'dst':'default','dev':'wan0'}, {'dst':'default','dev':'wg0'}]
        def addresses(wan):
            return [{'ifname':dev,'addr_info':[{'scope':'global','local':addr}]}
                    for dev,addr in [('wg0','1.1.1.1'),('lan0','8.8.8.8'),('wan0',wan)]]
        runtime = ServerRuntime(self.ingress.path,run,None,None,None,None,None)
        run.side_effect = [json.dumps(routes),json.dumps(addresses('100.64.10.2')),
                           json.dumps(routes),json.dumps(addresses('9.9.9.9'))]
        self.assertEqual(runtime.suggested_endpoint(),'')
        self.assertEqual(runtime.suggested_endpoint(),'')
        runtime.hint_until = 0
        self.assertEqual(runtime.suggested_endpoint(),'9.9.9.9')
        self.assertEqual(run.call_count,4)

    def test_guest_frames_reassemble_and_contain_only_this_devices_secrets(self):
        self.ingress.configure(self.form)
        first = self.ingress.command('add', {'name':'Первый телефон'})['id']
        second = self.ingress.command('add', {'name':'Второй телефон'})['id']
        cfg = self.ingress.config
        a, b = cfg['peers'][first], cfg['peers'][second]
        self.assertNotEqual(a['private'], b['private'])
        self.assertNotEqual(a['ip'], b['ip'])
        self.assertEqual(self.ingress.store.stat().st_mode & 0o777, 0o600)
        conf = self.ingress.command('export',{'id':first,'format':'conf'})['text']
        link = self.ingress.command('export',{'id':first,'format':'vpn'})['text']
        blob = decode(link.removeprefix('vpn://'))
        raw = zlib.decompress(blob[4:])
        self.assertEqual(int.from_bytes(blob[:4],'big'), len(raw))
        guest = json.loads(raw)
        self.assertEqual(guest['defaultContainer'],'amnezia-awg2')
        protocol = guest['containers'][0]['awg']
        client = json.loads(protocol['last_config'])
        self.assertEqual(protocol['protocol_version'],'3.1')
        self.assertIn('DNS = 8.8.8.8, 8.8.4.4', conf.splitlines())
        self.assertEqual((guest['dns1'], guest['dns2']), ('8.8.8.8', '8.8.4.4'))
        self.assertEqual(client['config'],conf)
        self.assertEqual(client['allowed_ips'],['0.0.0.0/0','::/0'])
        self.assertIn(a['v6']+'/128',conf)
        for key in (cfg['private'], b['private'], b['psk']):
            self.assertNotIn(key, raw.decode())
        public = json.dumps(self.ingress.public())
        for key in (cfg['private'],cfg['parameters']['HeaderProtectionKey'],a['private'],a['psk']):
            self.assertNotIn(key, public)
        with patch.object(profiles, 'qr_image', side_effect=lambda frame: frame):
            frames = self.ingress.command('export', {'id':first,'format':'qr'})['images']
        parts = []
        for index, frame in enumerate(frames):
            qr = decode(frame)
            self.assertEqual(struct.unpack('>hBBI',qr[:8]), (1984,len(frames),index,len(qr)-8))
            parts.append(qr[8:])
        self.assertEqual(b''.join(parts), blob)
        self.assertTrue(profiles.qr_image(frames[0]).startswith('data:image/svg+xml;base64,'))

    def test_reused_exit_slot_is_blocked_and_disable_is_possible(self):
        self.ingress.configure(self.form)
        (self.c.path/'client.pub').write_text('new-bridge-identity')
        self.assertIsNone(self.ingress.selected(self.ingress.config))
        self.assertEqual(self.ingress.public()['primary'], '')
        self.ingress.connections.clear()
        self.ingress.configure({'enabled':False})
        self.rt.stop.assert_called_once()

    def test_port_conflict_keeps_previous_listener_and_config(self):
        self.ingress.configure(self.form)
        self.rt.reset_mock()
        self.rt.check_port.side_effect = ValueError('занят')
        with self.assertRaises(ValueError):
            self.ingress.configure({**self.form,'port':51900})
        self.rt.stop.assert_not_called()
        self.assertEqual(json.loads(self.ingress.store.read_text())['port'],self.form['port'])

    def test_failed_edit_rolls_back_before_reply(self):
        self.ingress.configure(self.form)
        original = self.ingress.store.read_bytes()
        self.rt.activate.side_effect = [RuntimeError('test'), None]
        with self.assertRaises(RuntimeError):
            self.ingress.command('add',{'name':'one'})
        self.assertEqual(original, self.ingress.store.read_bytes())
        self.assertEqual(len(self.ingress.config['peers']),0)
        self.assertEqual(self.rt.activate.call_args.args[0],self.ingress.config)

    def test_no_configuration_injection_or_reserved_udp_ports(self):
        for name in ('example.org\nPrivateKey = x','https://vpn.test','host:22','::1','999.9.9.9','0.0.0.0','224.0.0.1'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                profiles.endpoint_name(name)
        for port in (0,65536,52001,True,'1234'):
            with self.subTest(port=port), self.assertRaises(ValueError):
                profiles.port_number(port)
