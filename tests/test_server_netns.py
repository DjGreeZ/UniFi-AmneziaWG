"""Runs only inside a private mount and network namespace, with a private /run.

The test uses the packaged binaries, two synthetic exit servers, and two phones.
There is deliberately no Internet path or access to the UniFi database.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package'))
import service as s
import server_profiles


def main():
    if os.stat('/proc/self/ns/net').st_ino == os.stat('/proc/1/ns/net').st_ino or not Path('/run/awg-isolated-test').exists():
        raise SystemExit('Run with a private network namespace and a private /run')
    links = json.loads(s.run('ip', '-j', 'link'))
    initial_routes = json.loads(s.run('ip', '-j', '-4', 'route', 'show', 'table', 'all'))
    if any(link['ifname'] != 'lo' and 'UP' in link.get('flags', []) for link in links) or any(r.get('dst') == 'default' for r in initial_routes):
        raise SystemExit('The outer test network has an active uplink')
    os.umask(0o077)
    if os.environ.get('AWG_VERIFY_SYSCTLS') == '1':
        # A read-only /proc/sys in Docker Desktop. Verify every required value.
        original = s.run
        def verify(*args, **kwargs):
            if args[:2] == ('wg','setconf') and args[-1].endswith('/bridge.conf'):
                # Stock Debian wg lacks UniFi's loopback-only ListenIP extension.
                conf = Path(args[-1]).read_text().replace('ListenIP = 127.0.0.1\n', '')
                return original(*args[:-1], '/dev/stdin', input=conf)
            if 'sysctl' in args and '-qw' in args:
                pos = args.index('sysctl')
                for item in args[pos+2:]:
                    key, value = item.split('=')
                    actual = original(*args[:pos], 'sysctl', '-n', key).strip()
                    assert actual == value, (key, actual, value)
                return ''
            return original(*args, **kwargs)
        s.run = verify
    package = Path(s.__file__).parent
    temp = tempfile.TemporaryDirectory(prefix='awg040-server-test-')
    s.ROOT = Path(temp.name)
    s.GO, s.AWG = str(package / 'bin/amneziawg-go'), str(package / 'bin/awg')
    manager = s.Manager()
    helpers = []
    spaces = []
    try:
        def net(name):
            s.run('ip', 'netns', 'add', name)
            spaces.append(name)
            s.run('ip', '-n', name, 'link', 'set', 'lo', 'up')
        def inn(name, *args, **kw):
            return s.run('ip', 'netns', 'exec', name, *args, **kw)
        def start(args):
            p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            helpers.append(p)
            return p
        def go(name, namespace, text, outer=None):
            path = s.ROOT / (name + '.conf')
            s.save(path, text)
            prefix = ['ip', 'netns', 'exec', outer] if outer else []
            child = start(prefix + [s.GO, '-f', name])
            for _ in range(50):
                if child.poll() is not None:
                    raise ValueError('test engine stopped')
                if Path('/run/amneziawg', name + '.sock').exists():
                    break
                time.sleep(.1)
            s.run(s.AWG, 'setconf', name, str(path))
            if namespace != outer:
                s.run(*prefix, 'ip', 'link', 'set', name, 'netns', namespace)
            inn(namespace, 'ip', 'link', 'set', name, 'mtu', '1280', 'up')
        net('phones'); net('exit1'); net('exit2')
        s.run('ip', 'link', 'set', 'lo', 'up')
        s.run('ip', 'link', 'add', 'wan0', 'type', 'veth', 'peer', 'name', 'ether0')
        s.run('ip', 'link', 'set', 'ether0', 'netns', 'phones')
        s.run('ip', 'addr', 'add', '198.18.11.1/30', 'dev', 'wan0')
        s.run('ip', 'link', 'set', 'wan0', 'up')
        inn('phones', 'ip', 'addr', 'add', '198.18.11.2/30', 'dev', 'ether0')
        inn('phones', 'ip', 'link', 'set', 'ether0', 'up')
        s.run('ip', 'route', 'add', 'default', 'via', '198.18.11.2', 'dev', 'wan0')
        s.run('iptables', '-P', 'INPUT', 'DROP')
        s.run('iptables', '-A', 'INPUT', '-i', 'lo', '-j', 'ACCEPT')
        manager.ensure_ns(); spaces.append(s.NS)
        for n in ('1','2'):
            private, pub = server_profiles.keys(s.run)
            client, client_pub = server_profiles.keys(s.run)
            name, ns = 'awsx'+n, 'exit'+n
            go(name, ns, '[Interface]\nPrivateKey = '+private+'\nListenPort = 5510'+n+
                '\n[Peer]\nPublicKey = '+client_pub+'\nAllowedIPs = 198.18.22.2/32\n')
            inn(ns, 'ip', 'addr', 'add','198.18.22.1/32','dev',name)
            for address in ('198.19.0.99', *server_profiles.DNS):
                inn(ns,'ip','addr','add',address+'/32','dev','lo')
            inn(ns,'ip','route','add','198.18.22.2/32','dev',name)
            responder = r"""import socket,threading,sys
from http.server import BaseHTTPRequestHandler,HTTPServer
answer=sys.argv[1].encode()
def dns(address):
 s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.bind((address,53))
 while True:
  packet,addr=s.recvfrom(512)
  question=packet[12:]
  if question != b'\x05probe\x04test\x00\x00\x01\x00\x01': continue
  header=packet[:2]+bytes.fromhex('81800001000100000000')
  record=bytes.fromhex('c00c000100010000003c0004')+socket.inet_aton('198.19.0.'+sys.argv[1][-1])
  s.sendto(header+question+record,addr)
class H(BaseHTTPRequestHandler):
 def do_GET(self):
  self.send_response(200);self.end_headers();self.wfile.write(answer)
 def log_message(self,*args):pass
for address in sys.argv[2:]:
 threading.Thread(target=dns,args=(address,),daemon=True).start()
HTTPServer(('198.19.0.99',8088),H).serve_forever()
"""
            start(['ip','netns','exec',ns,'python3','-c',responder,'exit'+n,*server_profiles.DNS])
            con=s.Connection(manager,n,{'name':'exit'+n,'backup':'','auto_return':True})
            manager.items[n]=con;con.initialize();con.ensure()
            config='[Interface]\nPrivateKey = '+client+'\nAddress = 198.18.22.2/32\n[Peer]\nPublicKey = '+pub+'\nEndpoint = 127.0.0.1:5510'+n+'\nAllowedIPs = 0.0.0.0/0\nPersistentKeepalive = 1\n'
            s.save(con.path/'active.conf',config);con.start(config)
            con.enabled=con.bound=con.healthy=True;con.successes=3;con.route(n)
        a,b=manager.items.values()
        a.meta['backup']='2'
        cfg={'port':51830,'endpoint':'198.18.11.1','primary':'1','enabled':True}
        ingress=manager.ingress
        ingress.configure(cfg)
        assert ingress.public()['running']
        devices = []
        resolvers = {}
        for idx in (1,2):
            ident=ingress.command('add',{'name':'phone'+str(idx)})['id']
            devices.append(ident); ns='phone'+str(idx); net(ns); iface='awph'+str(idx)
            text=ingress.command('export',{'id':ident,'format':'conf'})['text']
            dns_line=next(line for line in text.splitlines() if line.startswith('DNS = '))
            resolvers[ns]=[address.strip() for address in dns_line[6:].split(',')]
            ipv4, raw = s.parse(text)
            go(iface,ns,raw,outer='phones')
            addr6=ingress.config['peers'][ident]['v6']+'/128'
            inn(ns,'ip','addr','add',ipv4,'dev',iface)
            inn(ns,'ip','-6','addr','add',addr6,'dev',iface)
            inn(ns,'ip','route','add','default','dev',iface)
            inn(ns,'ip','-6','route','add','default','dev',iface)
        def web(who, expected):
            p=subprocess.run(['ip','netns','exec',who,'curl','-fsS','-4','--noproxy','*','--connect-timeout','2',
                              '--max-time','4','http://198.19.0.99:8088/'],capture_output=True,timeout=6)
            assert (p.returncode==0 and p.stdout.decode()==expected) if expected else p.returncode!=0, (who,expected,p.returncode)
        def dns(who, expected):
            code=r"""import socket,sys
question=b'\x05probe\x04test\x00\x00\x01\x00\x01'
with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
 sock.settimeout(2)
 sock.sendto(bytes.fromhex('717101000001000000000000')+question,(sys.argv[1],53))
 reply,source=sock.recvfrom(512)
 assert source==(sys.argv[1],53) and reply[:12]==bytes.fromhex('717181800001000100000000')
 assert reply[12:-16]==question and reply[-16:-4]==bytes.fromhex('c00c000100010000003c0004')
 print(socket.inet_ntoa(reply[-4:]))
"""
            assert len(resolvers[who])==2
            for address in resolvers[who]:
                p=subprocess.run(['ip','netns','exec',who,'python3','-c',code,address],capture_output=True,timeout=4)
                assert (p.returncode==0 and p.stdout.decode().strip()=='198.19.0.'+expected[-1]) if expected else p.returncode!=0
        def reconcile():
            for conn in manager.items.values():conn.route(s.choose_exit(conn,manager.items))
            ingress.monitor()
            assert not ingress.error, ingress.error
        web('phone1','exit1');web('phone2','exit1');dns('phone1','exit1')
        # Two LANs local to this isolated router; a printer advertises on the VLAN only.
        s.run('sysctl','-qw','net.ipv4.ip_forward=1')
        for bridge, index in [('br0',30),('br20',31)]:
            lan='lan'+str(index); net(lan)
            s.run('ip','link','add',bridge,'type','bridge')
            s.run('ip','addr','add',f'198.18.{index}.1/24','dev',bridge)
            s.run('ip','link','set',bridge,'up')
            tap='tap'+str(index)
            s.run('ip','link','add',tap,'type','veth','peer','name','nic'+str(index))
            s.run('ip','link','set',tap,'master',bridge)
            s.run('ip','link','set',tap,'up')
            s.run('ip','link','set','nic'+str(index),'netns',lan)
            inn(lan,'ip','link','set','nic'+str(index),'up')
            inn(lan,'ip','addr','add',f'198.18.{index}.2/24','dev','nic'+str(index))
            inn(lan,'ip','route','add','default','via',f'198.18.{index}.1')
        printer=r"""import socket,struct
addr='198.18.31.2'; group='224.0.0.251'
services={b'_ipp':b'\x07Printer',b'_airplay':b'\x06Player',b'_raop':b'\x06Player'}
with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
 sock.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);sock.bind(('',5353))
 sock.setsockopt(socket.IPPROTO_IP,socket.IP_ADD_MEMBERSHIP,socket.inet_aton(group)+socket.inet_aton(addr))
 while True:
  packet,source=sock.recvfrom(4096)
  for kind,instance in services.items():
   q=bytes([len(kind)])+kind+b'\x04_tcp\x05local\0';record=instance+q
   if packet[12:] == q+struct.pack('!HH',12,1):
    sock.sendto(packet[:2]+struct.pack('!5H',0x8400,1,1,0,0)+packet[12:]+q+struct.pack('!HHIH',12,1,10,len(record))+record,source)
"""
        start(['ip','netns','exec','lan31','python3','-c',printer])
        def ping(who,address):
            return subprocess.run(['ip','netns','exec',who,'ping','-4','-c','1','-W','1',address],
                                  capture_output=True,timeout=3).returncode == 0
        def discover(who,service='_ipp'):
            idx='1' if who=='phone1' else '2'
            code=r"""import socket,struct,sys
with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
 sock.settimeout(1.0);sock.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,sys.argv[1].encode()+b'\0')
 sock.bind(('',5353));sock.setsockopt(socket.IPPROTO_IP,socket.IP_MULTICAST_IF,socket.inet_aton(sys.argv[2]))
 kind=sys.argv[3].encode();q=bytes([len(kind)])+kind+b'\x04_tcp\x05local\x00'
 sock.sendto(bytes.fromhex('000000000001000000000000')+q+struct.pack('!HH',12,32769),('224.0.0.251',5353))
 reply,source=sock.recvfrom(4096)
 assert source[1]==5353 and reply[:2]==b'\0\0' and (b'\x07Printer' if kind==b'_ipp' else b'\x06Player')+q in reply
"""
            addr=ingress.config['peers'][devices[int(idx)-1]]['ip']
            probe=subprocess.run(['ip','netns','exec',who,'python3','-c',code,'awph'+idx,addr,service],
                                 capture_output=True,timeout=4)
            if probe.returncode and ingress.config.get('bonjour'):
                print('Test peer discovery:',probe.stderr.decode().splitlines()[-1],flush=True)
                print('VPN mDNS INPUT:',[l for l in s.ns('iptables','-nvL','INPUT').splitlines() if '5353' in l],flush=True)
            return probe.returncode == 0
        for idx in ('1','2'):
            inn('phone'+idx,'ip','route','replace','224.0.0.251/32','dev','awph'+idx)
        assert not ping('phone1','198.18.31.2') and not discover('phone1')
        local_cfg = {**cfg,'lan_access':True,'bonjour':False}
        ingress.configure(local_cfg)
        assert ping('phone1','198.18.30.2') and ping('phone1','198.18.31.2')
        assert not ping('phone1','198.18.31.1') and not ping('lan31',ingress.config['peers'][devices[0]]['ip'])
        assert not discover('phone1')
        ingress.configure({**local_cfg,'bonjour':True})
        assert discover('phone1') and discover('phone2'), 'Bonjour return to both AWG peers'
        assert discover('phone1','_airplay') and discover('phone2','_raop'), 'AirPlay service discovery'
        runtime=ingress.runtime
        relay=runtime.lan.relay
        runtime.activate(ingress.config,ingress.selected(ingress.config),force=True)
        assert runtime.lan.relay is relay, 'reconcile retains an active relay'
        s.ns('ip','route','del','198.18.31.0/24','table','24769')
        runtime.activate(ingress.config,ingress.selected(ingress.config),force=True)
        assert ping('phone1','198.18.31.2') and discover('phone1'), 'reconcile restores a missing route'
        s.run('iptables','-I','FORWARD','1','-o','br20','-j','DROP')
        assert not ping('phone1','198.18.31.2'), 'native firewall still applies'
        s.run('iptables','-D','FORWARD','-o','br20','-j','DROP')
        a.healthy=b.healthy=False;reconcile()
        assert ping('phone1','198.18.31.2') and discover('phone1')
        web('phone1',None)
        a.healthy=b.healthy=True;a.successes=b.successes=3;reconcile()
        ingress.configure({**cfg,'lan_access':False,'bonjour':False})
        assert not discover('phone1') and not ping('phone1','198.18.31.2')
        assert not any(x['ifname']=='awgsl-host' for x in json.loads(s.run('ip','-j','link')))
        assert not any(str(x['priority'])=='145' for x in json.loads(s.ns('ip','-j','rule')))
        assert not any('awg-native-server-lan' in s.run('iptables','-S',c) for c in ('INPUT','FORWARD'))
        assert not any('awg-native-server-lan' in s.ns('iptables','-S',c) for c in ('INPUT','FORWARD'))
        web('phone1','exit1')
        print('LAN and VLAN, native firewall, optional Bonjour via two AWG peers, no WAN fallback, cleanup: OK',flush=True)
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as occupied:
            occupied.bind(('127.0.0.1',0))
            pid=ingress.runtime.pid()
            try: ingress.configure({**cfg,'port':occupied.getsockname()[1]})
            except ValueError: pass
            else: raise AssertionError('occupied UDP port accepted')
            assert ingress.runtime.pid()==pid and ingress.config['port']==cfg['port']
        assert all(p['handshake'] and p['received'] and p['sent'] for p in ingress.public()['peers'])
        reconcile()
        assert {'phone1','phone2'} <= {e['name'] for e in ingress.public()['events'] if e['message']=='Устройство подключилось'}
        print('Two independent imported profiles, handshakes, traffic counters, HTTP and DNS through primary: OK',flush=True)
        ingress.configure({**cfg,'primary':'2'});web('phone1','exit2')
        ingress.configure(cfg);web('phone1','exit1')
        a.healthy=False;reconcile();web('phone1','exit2');dns('phone2','exit2')
        b.healthy=False;reconcile();web('phone1',None);dns('phone1',None)
        assert 'blackhole' in s.ns('ip','route','show','table','24770')
        a.healthy=True;a.successes=3;reconcile();web('phone1','exit1')
        print('Priority change, fallback, fail-closed and recovery: OK',flush=True)
        assert subprocess.run(['ip','netns','exec','phone1','ping','-6','-c','1','-W','1',ingress.config['peers'][devices[1]]['v6']],
                              capture_output=True,timeout=4).returncode
        # A separate VLAN with one regular UniFi client and one VPN-only client.
        import copy, server_native
        old=copy.deepcopy(ingress.config)
        candidate=copy.deepcopy(old)
        candidate['lan_access']=True
        candidate['bonjour']=True
        candidate['native']={'id':'a'*24,'vlan':3900,'name':'AWG Server','ip_subnet':'172.30.240.1/24'}
        for key,mode in zip(devices,('unifi','vpn')):
            peer=candidate['peers'][key]
            peer['native']=dict(server_native.identity(candidate,peer),mode=mode)
        s.run('ip','link','add','br3900','type','bridge')
        s.run('ip','addr','add','172.30.240.1/24','dev','br3900')
        s.run('ip','link','set','br3900','up')
        inn('phones','ip','addr','add','198.19.0.99/32','dev','lo')
        inn('phones','ip','route','add','172.30.240.0/24','via','198.18.11.1')
        start(['ip','netns','exec','phones','python3','-c',responder,'direct'])
        start(['python3','-c',responder.split('HTTPServer((')[0]+'threading.Event().wait()','gateway9','172.30.240.1'])
        s.run('ip','link','add','wgclt9','type','wireguard')
        raw='\n'.join(line for line in a.client_config().splitlines() if not line.startswith(('Address','DNS','MTU')))+'\n'
        s.run('wg','setconf','wgclt9','/dev/stdin',input=raw)
        s.run('ip','addr','add',a.client_ip+'/32','dev','wgclt9')
        s.run('ip','link','set','wgclt9','up')
        s.run('ip','route','replace','default','dev','wgclt9','table','5678')
        rule=['pref','900','iif','br3900','from',candidate['peers'][devices[1]]['native']['address']+'/32','lookup','5678']
        s.run('ip','rule','add',*rule)
        s.run('iptables','-t','nat','-A','POSTROUTING','-o','wgclt9','-j','MASQUERADE')
        b.healthy=True
        reconcile()
        ingress.commit(candidate)
        assert not ping('phone1','198.18.30.2') and not ping('phone2','198.18.31.2'), 'VLAN isolation takes precedence over LAN access'
        assert not discover('phone1'), 'isolated peers may not browse LAN services'
        web('phone1','direct');web('phone2','exit1');dns('phone1','gateway9');dns('phone2','exit1')
        a.healthy=False;reconcile();web('phone2','exit2');web('phone1','direct')
        b.healthy=False;reconcile();web('phone2',None);web('phone1','direct')
        a.healthy=b.healthy=True;a.successes=3;reconcile();web('phone2','exit1')
        s.run('ip','rule','del',*rule)
        web('phone2',None);web('phone1','direct')
        ingress.commit(old)
        assert not s.run('ip','neigh','show','dev','br3900','nud','permanent')
        s.run('ip','link','del','wgclt9')
        s.run('ip','link','del','br3900')
        web('phone1','exit1');web('phone2','exit1')
        print('Separate VLAN, gateway DNS, VPN object routing, failover and missing rule guard passed.')
        ingress.command('revoke',{'id':devices[0]});web('phone1',None);web('phone2','exit1')
        assert len(ingress.public()['peers'])==1
        ingress.configure({**cfg,'port':51831})
        rules=[row for row in s.run('iptables','-S','INPUT').splitlines() if 'awg-native-server-udp' in row]
        assert len(rules)==1 and '--dport 51831 ' in rules[0] and '-i wan0 ' in rules[0]
        ingress.configure(cfg);web('phone2','exit1')
        ingress.configure({'enabled':False})
        assert 'awg-native-server-udp' not in s.run('iptables','-S','INPUT')
        assert not ingress.runtime.pid()
        restarted=s.Manager().ingress
        assert not restarted.public()['enabled'] and not restarted.public()['running']
        assert restarted.public()['peers'][0]['id']==devices[1]
        print('Peer revocation, IPv6 isolation, settings persistence, firewall cleanup: OK',flush=True)
    finally:
        try: manager.ingress.stop()
        finally:
            for proc in helpers: proc.terminate()
            for conn in manager.items.values(): conn.stop()
            for proc in helpers:
                try:proc.wait(3)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()
            for name in reversed(spaces):s.run('ip','netns','del',name,check=False)
            manager.pool.shutdown(wait=True);temp.cleanup()


if __name__=='__main__':
    main()
