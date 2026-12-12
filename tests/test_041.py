from unittest import TestCase
from unittest.mock import patch, Mock
import tempfile
import json
from pathlib import Path
import hashlib
import release_source as source
import updater
import health
import server_native as devices


class Stable(TestCase):
    def setUp(self):
        # Pin this upgrade scenario independently of the installed release.
        current=patch.object(updater,'CURRENT','0.4.1')
        current.start()
        self.addCleanup(current.stop)
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        config=patch.multiple(updater, CACHE=self.root/'cache', JOB=self.root/'job',LOCK=self.root/'op')
        config.start()
        self.addCleanup(config.stop)
        self.files={'run':b'package'}
        self.name='AmneziaWG-UniFi-v0.4.2'
        self.files['sha256']=(hashlib.sha256(self.files['run']).hexdigest()+'  '+self.name+'.run\n').encode()
        self.doc={'tag_name':'v0.4.2','prerelease':False,'draft':False,'assets':[
            {'name':self.name+'.'+ext,'size':len(value),'digest':'sha256:'+hashlib.sha256(value).hexdigest(),
             'browser_download_url':source.BASE+'v0.4.2/'+self.name+'.'+ext,'state':'uploaded'}
            for ext,value in self.files.items()]}
        loader=patch.object(source,'read',side_effect=lambda url,*a:json.dumps(self.doc).encode() if url==source.API
                            else self.files[url.split('.')[-1]])
        self.read=loader.start()
        self.addCleanup(loader.stop)

    def test_project_and_release_path(self):
        repo='DjGreeZ/UniFi-AmneziaWG'
        api='https://api.github.com/repos/'+repo+'/releases/latest'
        base='https://github.com/'+repo+'/releases/download/v0.4.2/'+self.name
        self.assertEqual(source.API, api)
        self.assertIs(updater.releases, source)
        self.assertEqual(updater.check(True)['available'],'0.4.2')
        with patch.object(updater,'ROOT',self.root), patch.object(updater,'run') as command, \
                patch.object(updater,'backup',return_value=[]), patch.object(updater,'verify_services'):
            def stage(*args, **kwargs):
                if '--extract' in args:
                    package=Path(args[-1])
                    package.mkdir()
                    for path in (package, self.root):
                        (path/'updater.py').write_bytes(b'checked')
            command.side_effect=stage
            with patch.object(updater.subprocess,"run"):
                updater.request({'version':'0.4.2','confirm':True})
            self.assertEqual(updater.worker('0.4.2'),0)
            self.assertEqual(updater.job()['phase'],'done')
            self.assertEqual([x.args[0] for x in self.read.call_args_list],
                             [api,api,base+'.sha256',base+'.run'])
            self.assertIn('--check',command.call_args_list[1].args)
            self.assertTrue(command.call_args_list[2].args[1].endswith(self.name+'.run'))
        root=Path(__file__).resolve().parents[1]
        loader=(root/'install.sh').read_text()
        self.assertIn((root/'package/release_source.py').read_text().strip(),loader)
        cmd='https://github.com/'+repo+'/releases/latest/download/install.sh'
        for page in ['README.md','site/content/en/installation.html','site/content/ru/installation.html']:
            self.assertIn(cmd,(root/page).read_text())

    def test_wrong_project_and_tag_do_not_install(self):
        for other in ['other/UniFi-AmneziaWG','DjGreeZ/UniFi-AmneziaWG-test']:
            with patch.dict(self.doc['assets'][0],browser_download_url=(
                    self.doc['assets'][0]['browser_download_url'].replace(source.PROJECT,other))):
                self.assertRaises(ValueError,source.latest)
        self.doc['assets'][0]['browser_download_url']=self.doc['assets'][0]['browser_download_url'].replace('/v0.4.2/', '/v0.4.3/')
        self.assertRaises(ValueError,source.latest)

    def test_strict_version(self):
        self.assertGreater(source.version('0.10.0'),source.version('0.4.99'))
        for invalid in ['../../bin',None,'01.2.3','1.2.3-test','v1.2.3','1.2']:
            self.assertRaises(ValueError,source.version,invalid)
        for url in ['http://github.com/x','https://github.com.bad/','https://github.com@localhost/test']:
            self.assertRaises(ValueError,source.safe_url,url)
    def test_verify(self):
        release=source.latest()
        self.assertEqual(source.download(self.root,release).read_bytes(),b'package')
        self.files['run']=b'unexpected'
        self.assertRaises(ValueError,source.download,self.root,release)
        self.files['sha256']=b'fake'
        self.assertRaises(ValueError,source.download,self.root,release)
    def test_draft_and_missing(self):
        for k in ['prerelease','draft']:
            self.doc[k]=True
            self.assertRaises(ValueError,source.latest)
            self.doc[k]=False
        self.doc['assets'][1]['browser_download_url']='https://example.net/'
        self.assertRaises(ValueError,source.latest)
        self.doc['assets'].pop()
        self.assertRaises(ValueError,source.latest)
    def test_cached_no_automatic_install(self):
        with patch.object(updater.subprocess,'run') as command:
            with patch.object(updater.time,'time',return_value=200000):
                self.assertEqual(updater.check()['available'],'0.4.2')
                updater.check()
            with patch.object(updater.time,'time',return_value=200000+86399):
                updater.check()
                self.assertEqual(self.read.call_count,1)
            with patch.object(updater.time,'time',return_value=200000+86401):
                updater.check()
                self.assertEqual(self.read.call_count,2)
            command.assert_not_called()
            for data in ({},{'version':'0.4.2'},{'version':'0.4.1','confirm':True},{'version':'0.4.2','confirm':True,'url':'http://example.net'}):
                self.assertRaises(ValueError,updater.request,data)
            self.assertEqual(updater.request({'version':'0.4.2','confirm':True})['job']['phase'],'queued')
            self.assertRaises(ValueError,updater.request,{'version':'0.4.2','confirm':True})
            command.assert_called_once()
    def test_older(self):
        with patch.object(updater,'CURRENT','0.5.0'):
            self.assertFalse(updater.check()['available'])
    def test_same_version(self):
        with patch.object(updater,'CURRENT','0.4.2'):
            self.assertFalse(updater.check(True)['available'])
            self.assertRaises(ValueError,updater.request,{'version':'0.4.2','confirm':True})
    def test_recover(self):
        with patch.object(updater,'ROOT',self.root),patch.object(updater,'backup',return_value='backup'), \
             patch.object(updater,'run',side_effect=[None,None,RuntimeError()]),patch.object(updater,'rollback') as undo:
            updater.check()
            updater.apply('0.4.2')
            undo.assert_called_once_with('backup')
            self.assertEqual(updater.public()['job']['phase'],'restored')
    def test_no_install_if_release_changes(self):
        updater.check()
        self.doc['assets'][0]['digest']='sha256:'+'1'*64
        with patch.object(updater,'ROOT',self.root),patch.object(updater,'run') as run:
            self.assertRaises(ValueError,updater.apply,'0.4.2')
            run.assert_not_called()


class Probe(TestCase):
    def test_hostname_lengths_and_allowed_ips_lines(self):
        self.assertEqual(health.endpoint('a-b.exAmple'), 'https://a-b.example/')
        for invalid in ['example..org','-a.example','a-.example','no-dot','a.'*126+'com',
                        'a'*64+'.org','a.b','a.b3','a..b.org','a.abc_1.com']:
            self.assertRaises(ValueError,health.endpoint,invalid)
        for text in ['AllowedIPs='+' '*60000,'AllowedIPs=  '+chr(10)+'0.0.0.0/0',
                     'NotAllowedIPs = 0.0.0.0/0']:
            self.assertRaises(ValueError,health.validate_routes,text,health.DEFAULTS)
        health.validate_routes('   AllowedIPs =  0.0.0.0/0 ',health.DEFAULTS)

    def test_port_on_dedicated_interface(self):
        from server_runtime import ServerRuntime
        import io
        runtime=Mock()
        runtime.pid.return_value=None
        table = 'sl local_address'+chr(10)+'1: 010200C0:CA6C 00000000:0000'+chr(10)
        with patch.object(Path,'open',return_value=io.StringIO(table)):
            self.assertRaisesRegex(ValueError, 'занят',ServerRuntime.check_port,runtime,51820)

    def test_validate(self):
        for invalid in ['127.0.0.1','https://user:pass@bad.example','192.0.2.15','http://example.org','https://foo.local/','https://good.com:999/','[::1]','https://localhost']:
            self.assertRaises(ValueError,health.endpoint,invalid)
        for field in health.BOUNDS:
            self.assertRaises(ValueError,health.validate,{**health.DEFAULTS,field:True})
        self.assertRaises(ValueError,health.validate_routes,'AllowedIPs = 192.0.2.18/32',health.DEFAULTS)
        health.validate_routes('AllowedIPs = 1.0.0.1/32',health.DEFAULTS)
    def test_retry(self):
        send=Mock(side_effect=['no\n500 0.1','ip=9.9.9.9\n200 0.011'])
        self.assertEqual(health.check(send,None,'awgo2',health.DEFAULTS)['checked_via'],'secondary')
        self.assertIn('if!awgo2',send.call_args.args)
        self.assertIn('https://1.0.0.1/cdn-cgi/trace',send.call_args.args)
        send=Mock(return_value='ip=1.2.3.4\n200 0.06')
        self.assertEqual(health.check(send,None,'awgo2',health.DEFAULTS)['checked_via'],'primary')
        send.assert_called_once()
        typed=Mock(return_value='127.0.0.1 STREAM example.org')
        self.assertRaises(ValueError,health.request,send,typed,'awgo1','https://example.org/')


class Controller(TestCase):
    def test_missing_is_distinct_from_unknown_or_modified(self):
        from panel_service import server_with_routes
        info={'name':'AWG Server','id':'a'*24,'vlan':3900,'ip_subnet':'172.30.240.1/24'}
        active=dict(info,_id=info['id'],purpose='corporate',enabled=True,vlan_enabled=True,
                    network_isolation_enabled=True,dhcpd_enabled=False)
        for rows,expected in (([], 'unknown'),([{}],'unknown'),([{'_id':'b'*24}],'missing'),
                              ([active],'ready'),([dict(active,dhcpd_enabled=True)],'changed')):
            result=server_with_routes(Mock(),dict(native=info,peers=[]),rows)
            self.assertEqual(result['network_status'],expected)
        api=Mock()
        api.networks.side_effect=ValueError('offline')
        self.assertEqual(server_with_routes(api,dict(native=info,peers=[]))['network_status'],'unknown')
        with self.assertRaises(ValueError):
            devices.proposal([{'_id':'b'*24,'vlan':3900}],{'native':info,'network':'10.9.0.0/24',
                             'peers':{'1':{'native':{'mode':'vpn'}}}},[])

    def test_reattach_only_our_detached_port(self):
        mac='02:00:11:22:33:44'
        host=dict(ifname='awgnh2',ifindex=11,link_index=12,ifalias=devices.TAG,flags=['UP'])
        ns=Mock(return_value=json.dumps([dict(ifname='awgni2',ifindex=12,link_index=11,address=mac)]))
        for change in (dict(master='br0'),dict(ifalias='other'),dict(link_index=19),{}):
            run=Mock(return_value=json.dumps([dict(host,**change)]))
            rt=devices.NativeDevices(run,ns,'awgm')
            args=('awgnh2','awgni2','br3900',dict(mac=mac))
            if change:
                self.assertRaises(ValueError,rt.restore_port,*args)
                self.assertEqual(run.call_count,1)
            else:
                rt.restore_port(*args)
                run.assert_called_with('ip','link','set','awgnh2','master','br3900')

    def test_suggest(self):
        cfg={'network':'172.30.240.0/24'}
        test=devices.suggest([{'ip_subnet':'172.30.241.1/24','vlan':'3900'}],cfg,[{'ifname':'br3901'}])
        self.assertEqual((test['vlan'],test['ip_subnet']),(3902,'172.30.242.1/24'))
        api=Mock()
        api.networks.return_value=[]
        self.assertRaises(ValueError,devices.make_network,api,cfg,[],test)
        api.request.assert_not_called()
    def test_owned(self):
        info={'name':'demo','mac':'02:01:02:03:04:05','object_id':'0'*24}
        record=dict(devices.route_object(info['name'],info['mac'],'5'*24),id=info['object_id'])
        info['original_route']=dict(record['route'])
        self.assertTrue(record['route']['kill_switch'])
        api=Mock()
        api.request.return_value=[record]
        record['route']['network_id']='6'*24
        self.assertFalse(devices.cleanup(api,info))
        api.request.assert_called_once_with(devices.OBJECT+'s')

    def test_alias_cleanup_verified_and_limited(self):
        mac='02:00:11:22:33:44'
        info={'name':'Phone · AWG','mac':mac,'user_id':'1'*24}
        row={'mac':mac,'name':info['name'],'_id':info['user_id']}
        for edit in ({'name':'mine'}, {'_id':'x'}, {'blocked':True}, {'use_fixedip':True}):
            api=Mock()
            api.request.side_effect=[[],[dict(row,**edit)]]
            self.assertFalse(devices.cleanup(api,info))
        api=Mock()
        api.request.side_effect=[[],[row]]
        api.policies.return_value=[{'target_devices':[{'client_mac':mac}]}]
        self.assertFalse(devices.cleanup(api,info))
        for remains in (True,False):
            api=Mock()
            api.request.side_effect=[[],[row],[],[row] if remains else []]
            api.policies.return_value=[]
            self.assertEqual(devices.cleanup(api,info),not remains)
            api.request.assert_any_call('/api/s/default/cmd/stamgr','POST',{'cmd':'forget-sta','macs':[mac]})

class ServerFirewallTables(TestCase):
    def runtime(self, available, stale=False):
        def commands(*args,check=True):
            if args[0]=='ip':
                return '[]'
            self.assertEqual(args[0],'iptables')
            table=args[args.index('-t')+1]
            if table not in available:
                if check:
                    raise RuntimeError('missing '+table)
                return ''
            if '-S' not in args:
                return ''
            listing='-P '+args[-1]+' ACCEPT\n'
            if stale and table in ('raw','mangle'):
                for tag in (devices.TAG+'-2','another-project'):
                    listing+='-A PREROUTING -m comment --comment '+tag+' -j DROP\n'
            return listing
        return devices.NativeDevices(Mock(side_effect=commands),Mock(side_effect=commands),'awgm')

    def test_multicast_guard_and_cleanup(self):
        for tables,chosen in (({'raw','mangle'},'raw'),({'raw'},'raw'),({'mangle'},'mangle')):
            with self.subTest(tables=tables):
                rt=self.runtime(tables|{'filter','nat'},stale=True)
                rt.apply({'peers':{}})
                deleted=[c.args for c in rt.ns.call_args_list if '-D' in c.args]
                self.assertEqual({a[4] for a in deleted},tables)
                self.assertTrue(all(devices.TAG+'-2' in a for a in deleted))
                self.assertEqual(len(deleted),len(tables))
                self.assertEqual(rt.multicast_table,chosen)
                rt.filter('192.0.2.2','awgni2','br3900','172.30.240.1',
                          {'address':'172.30.240.2','mode':'vpn'})
                guards=[c.args for c in rt.ns.call_args_list if '-I' in c.args and '224.0.0.0/4' in c.args]
                self.assertEqual(len(guards),1)
                self.assertEqual(guards[0][4:7],(chosen,'-I','PREROUTING'))
                self.assertEqual(guards[0][-2:],('-j','DROP'))

    def test_unavailable_tables_allow_regular_server_but_block_isolated_peer(self):
        rt=self.runtime({'filter','nat'})
        rt.apply({'peers':{'1':{'ip':'192.0.2.2'}}})
        with self.assertRaisesRegex(ValueError,'raw и mangle'):
            rt.apply({'peers':{'1':{'native':{'mode':'vpn'}}}})
        self.assertFalse(rt.links)
        rt.stop()

    def test_required_firewall_errors_are_not_suppressed(self):
        rt=self.runtime({'filter','mangle'})
        with self.assertRaisesRegex(RuntimeError,'missing nat'):
            rt.apply({'peers':{}})
        self.assertFalse(rt.started)


class ServerExits(TestCase):
    def setUp(self):
        from panel_service import server_with_routes
        self.labels = server_with_routes
        self.api = Mock()
        self.api.networks.return_value = [
            dict(_id='exit1',name='First',purpose='vpn-client',enabled=True,key='private'),
            dict(_id='exit2',name='Second',purpose='vpn-client',enabled=False),
            dict(_id='other',name='Example',purpose='wan',enabled=True)]
        self.entry = dict(mode='vpn',object_id='rule',mac='02:00:11:22:33:44')
        self.obj = dict(devices.route_object('Laptop',self.entry['mac'],'exit1'),id='rule')
        self.api.request.return_value = [self.obj]
        self.state = {'peers':[{'native':self.entry},{'native':{'mode':'unifi'}},{}]}

    def test_routes_follow_native_changes(self):
        self.labels(self.api,self.state)
        self.assertEqual(self.entry['exit_name'],'First')
        self.assertNotIn('private',json.dumps(self.state))
        self.assertNotIn('exit_name',self.state['peers'][1]['native'])
        self.api.networks.return_value[0]['name']='Renamed'
        self.labels(self.api,self.state)
        self.assertEqual(self.entry['exit_name'],'Renamed')
        self.obj['route']['network_id']='exit2'
        self.labels(self.api,self.state)
        self.assertEqual((self.entry['exit_name'], self.entry['exit_status']),('Second','disabled'))
        self.obj['enabled']=False
        self.labels(self.api,self.state)
        self.assertEqual(self.entry['exit_status'],'paused')
        self.assertNotIn('exit_name',self.entry)
        self.obj['enabled']=True
        self.obj['route']['network_id']='other'
        self.labels(self.api,self.state)
        self.assertEqual(self.entry['exit_status'],'unavailable')
        self.obj['route']['all_traffic']=False
        self.labels(self.api,self.state)
        self.assertEqual(self.entry['exit_status'],'rules')
        self.obj['targets'][0]['value']='02:00:11:22:33:99'
        self.labels(self.api,self.state)
        self.assertEqual(self.entry['exit_status'],'missing')

    def test_no_access_or_deleted_rule(self):
        self.api.request.return_value=[]
        self.labels(self.api,self.state)
        self.assertEqual(self.entry['exit_status'],'missing')
        self.api.request.side_effect=ValueError('not available')
        self.labels(self.api,self.state)
        self.assertNotIn('exit_status',self.entry)
        self.assertNotIn('exit_name',self.entry)

    def test_no_new_rules_no_extra_request(self):
        self.state['peers'].pop(0)
        self.labels(self.api,self.state)
        self.api.networks.assert_not_called()
        self.api.request.assert_not_called()
