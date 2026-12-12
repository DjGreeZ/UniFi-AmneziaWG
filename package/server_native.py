"""Opt-in UniFi client identities. Only the controller owns the domain/IP policies."""
import hashlib
import ipaddress
import json
import re
import time

from compatibility import valid_network_id
from server_lan import ServerLAN

NAME = 'AWG Server'
USERS = '/api/s/default/rest/user'
NETWORKS = '/api/s/default/rest/networkconf'
OBJECT = '/v2/api/site/default/object-oriented-network-config'
IFACE = 'awgsrv0'
GUARD = '24770'
TAG = 'awg-native-devices'
# Both hooks run before destination NAT and local delivery. Some UniFi kernels
# (e.g. UDM on 6.0.19) ship without CONFIG_IP_NF_RAW.
MULTICAST_TABLES = ('raw', 'mangle')


def suggest(networks, config, devices):
    used = {int(n['vlan']) for n in networks if str(n.get('vlan','')).isdigit()}
    subnets = [ipaddress.ip_network(config['network'])]
    for n in networks:
        if n.get('name') == NAME:
            raise ValueError('Сеть AWG Server уже существует. Проверьте её в UniFi перед повторной настройкой.')
        if n.get('ip_subnet'):
            subnets.append(ipaddress.ip_network(n['ip_subnet'], strict=False))
    for dev in devices:
        if re.fullmatch('br[0-9]+', dev.get('ifname','')):
            used.add(int(dev['ifname'][2:]))
        for a in dev.get('addr_info',[]):
            if a.get('family')=='inet':
                subnets.append(ipaddress.IPv4Interface(f"{a['local']}/{a['prefixlen']}").network)
    for i in range(240,255):
        pool = ipaddress.IPv4Network(f'172.30.{i}.0/24')
        if not any(pool.overlaps(existing) for existing in subnets if existing.version==4):
            for vlan in range(3900,4000):
                if vlan not in used:
                    return {'name':NAME, 'vlan':vlan, 'ip_subnet':str(pool.network_address+1)+'/24'}
    raise ValueError('Не найдена свободная пара подсеть/VLAN. Сети не изменены.')


def network_status(info, networks):
    """Controller state, never infer deletion from a delayed bridge or API error."""
    if not (isinstance(networks,list) and networks and valid_network_id(info.get('id'))
            and all(isinstance(n,dict) and n.get('_id') for n in networks)):
        return 'unknown'
    if not any(n.get('_id')==info['id'] for n in networks):
        return 'missing'
    try:
        verify_network(info,networks)
    except ValueError:
        return 'changed'
    return 'ready'


def verify_network(info, networks):
    same = [n for n in networks if n.get('_id')==info['id']]
    if len(same)!=1:
        raise ValueError('Сеть AWG Server удалена. Откройте настройки сервера и восстановите сеть или выберите общий VPN.')
    n = same[0]
    if (n.get('purpose')!='corporate' or n.get('enabled') is not True or not n.get('vlan_enabled')
            or str(n.get('vlan'))!=str(info['vlan']) or n.get('ip_subnet')!=info['ip_subnet']
            or n.get('dhcpd_enabled') or not n.get('network_isolation_enabled')):
        raise ValueError('Проверьте VLAN, адрес, изоляцию и отключение DHCP для AWG Server.')
    return n


def one(rows, field, value):
    values=[row for row in rows if row.get(field)==value]
    if len(values)!=1:
        raise ValueError('UniFi не подтвердила запись. Проверьте устройства и Objects.')
    return values[0]


def created_id(result, key):
    row = result[0] if isinstance(result,list) and len(result)==1 else result
    return row.get(key) if isinstance(row,dict) else None


def proposal(networks, config, addresses):
    previous=config.get('native')
    if previous and network_status(previous,networks)!='missing':
        raise ValueError('Проверьте существующую сеть AWG Server в UniFi. Новая сеть не создана.')
    fresh=suggest(networks,config,addresses)
    if previous and any(p.get('native') for p in config['peers'].values()):
        if any(fresh[k]!=previous.get(k) for k in ('vlan','ip_subnet')):
            raise ValueError('Для действующих профилей нужны прежние VLAN и подсеть. Проверьте сети в UniFi.')
    return fresh


def make_network(api, config, devices, offer):
    fresh=proposal(api.networks(),config,devices)
    if fresh!=offer:
        raise ValueError('Предложенная сеть изменилась. Обновите параметры перед созданием.')
    payload = dict(fresh,purpose='corporate', networkgroup='LAN', gateway_type='default',
                   vlan_enabled=True, enabled=True, dhcpd_enabled=False, auto_scale_enabled=False,
                   network_isolation_enabled=True, internet_access_enabled=True, mdns_enabled=False)
    ident = created_id(api.request(NETWORKS,'POST',payload),'_id')
    if not valid_network_id(ident):
        raise ValueError('UniFi не вернула ID новой сети. Проверьте AWG Server в разделе Networks.')
    info=dict(fresh,id=ident)
    verify_network(info,api.networks())
    return info


def identity(config,peer):
    # A local unicast MAC tied to this key. Reusing an IP never reuses a peer's policy.
    digest=hashlib.sha256(('unifi-awg-v1:'+peer['public']).encode()).hexdigest()
    mac='02:'+':'.join(digest[i:i+2] for i in range(0,10,2))
    suffix=int(ipaddress.IPv4Address(peer['ip']))%256
    address=ipaddress.IPv4Interface(config['native']['ip_subnet']).network.network_address+suffix
    return {'mac':mac, 'address':str(address), 'name':peer['name'][:57]+' · AWG'}


def route_object(label,mac,network_id):
    off={'enabled':False,'values':[]}
    limit={'enabled':False,'limit':10000,'burst':'DISABLED'}
    return {'name':label,'target_type':'CLIENTS','targets':[{'type':'MAC','value':mac}],
            'secure':{'enabled':False,'internet':{'mode':'BLOCKLIST','everything':True}},
            'route':{'enabled':True, 'all_traffic':True, 'network_id':network_id,
                     'kill_switch':True,'ip_addresses':off,'domains':off,'apps':off,'regions':off},
            'qos':{'enabled':False,'mode':'LIMIT','all_traffic':True,'ip_addresses':off,'domains':off,
                   'regions':off,'apps':off,'download_limit':limit,'upload_limit':limit}}


def owned_object(item, data):
    return (item.get('targets')==[{'type':'MAC','value':data['mac']}] and
            item.get('target_type')=='CLIENTS' and item.get('name')==data['name'] and
            not any((item.get(key) or {}).get('enabled') for key in ('secure','qos')) and
            item.get('route',{}).get('all_traffic') is True)


def cleanup(api, data):
    """Only remove records still matching the IDs and narrow ownership checks."""
    objects=api.request(OBJECT+'s')
    if not isinstance(objects,list):
        return False
    if data.get('object_id'):
        match=[it for it in objects if it.get('id')==data['object_id']]
        if len(match)==1 and owned_object(match[0],data) and match[0]['route']==data.get('original_route'):
            api.request(OBJECT+'/'+data['object_id'],'DELETE')
            objects=api.request(OBJECT+'s')
            if not isinstance(objects,list) or any(it.get('id')==data['object_id'] for it in objects):
                return False
        elif match:
            return False
    if data.get('user_id'):
        # Forget only our synthetic local unicast client. Never forget a reused
        # MAC, an edited alias, or a target of a user-created route or Object.
        mac=data['mac']
        if not re.fullmatch(r'02(?::[0-9a-f]{2}){5}',mac) or not data['name'].endswith(' · AWG'):
            return False
        def matching():
            return [it for it in api.request(USERS) if it.get('_id')==data['user_id']
                    or str(it.get('mac','')).lower()==mac]
        rows=matching()
        if not rows:
            return True
        if (len(rows)!=1 or rows[0].get('mac')!=mac or rows[0].get('_id')!=data['user_id']
                or rows[0].get('name')!=data['name'] or rows[0].get('use_fixedip')
                or rows[0].get('local_dns_record_enabled') or rows[0].get('blocked')):
            return False
        routes=api.policies()
        if not isinstance(routes,list) or mac in json.dumps([objects,routes]).lower():
            return False
        api.request('/api/s/default/cmd/stamgr','POST',{'cmd':'forget-sta','macs':[mac]})
        return not matching()
    return True


def register(api, config, peer, options, connections):
    mode=options.get('mode')
    if mode not in ('unifi','vpn'):
        raise ValueError('Выберите режим для нового устройства.')
    networks=api.networks()
    verify_network(config['native'],networks)
    data=dict(identity(config,peer),mode=mode)
    profile=None
    if mode=='vpn':
        connection=connections.get(str(options.get('client','')))
        if not connection or not connection.enabled or not connection.bound:
            raise ValueError('Выберите включённое подключение Client с профилем UniFi.')
        profile=api.profile(connection.public(),networks,local_config=connection.client_config)
        if not profile or profile.get('enabled') is not True or not valid_network_id(profile.get('_id')):
            raise ValueError('Выбранный VPN недоступен в UniFi.')
        if connection.meta.get('network_id') and connection.meta['network_id']!=profile['_id']:
            connection.meta['network_id']=profile['_id']
            connection.persist()
    elif options.get('confirm_unifi') is not True:
        raise ValueError('Подтвердите применение правил роутера, включая возможный выход через WAN.')
    if any(u.get('mac')==data['mac'] or u.get('fixed_ip')==data['address'] for u in api.request(USERS)):
        raise ValueError('Адрес устройства в сети AWG уже занят.')
    try:
        posted=api.request(USERS,'POST',{'mac':data['mac'],'name':data['name'],'use_fixedip':False,
                                        'local_dns_record_enabled':False})
        row=one(api.request(USERS),'mac',data['mac'])
        if (row.get('name')!=data['name'] or not valid_network_id(row.get('_id')) or
                created_id(posted,'_id') not in (None,row['_id'])):
            raise ValueError('UniFi не подтвердила имя устройства AWG.')
        data['user_id']=row['_id']
        if profile:
            obj=route_object(data['name'],data['mac'],profile['_id'])
            posted=api.request(OBJECT,'POST',obj)
            items=[o for o in api.request(OBJECT+'s') if owned_object(o,data)]
            if len(items)!=1 or not valid_network_id(items[0].get('id')) or created_id(posted,'id') not in (None,items[0]['id']):
                raise ValueError('UniFi не подтвердила создание объекта. Проверьте Objects.')
            data['object_id']=items[0]['id']
            data['original_route']=items[0]['route']
            if any(items[0]['route'].get(k)!=obj['route'][k] for k in ('enabled','network_id','kill_switch')):
                raise ValueError('UniFi не подтвердила VPN и Kill Switch.')
        return data
    except Exception as exc:
        try:
            if not cleanup(api,data):
                raise ValueError('Остались записи UniFi.')
        except Exception:
            raise ValueError('UniFi не завершила откат. Проверьте устройство и объект '+data['name']) from exc
        raise


def isolated_bridge(run, info):
    if not valid_network_id(info.get('id')) or type(info['vlan']) is not int or not 3900<=info['vlan']<4000:
        raise ValueError('Некорректный идентификатор сети AWG.')
    gateway=ipaddress.IPv4Interface(info['ip_subnet'])
    if gateway.network.prefixlen!=24 or gateway.ip!=gateway.network.network_address+1:
        raise ValueError('Неверная подсеть устройств AWG.')
    name='br'+str(info['vlan'])
    links=json.loads(run('ip','-j','-d','link','show'))
    if not any(d['ifname']==name and d.get('linkinfo',{}).get('info_kind')=='bridge' and 'UP' in d.get('flags',[]) for d in links):
        raise ValueError('Сетевой мост AWG Server пока недоступен. Дождитесь применения VLAN или выберите общий VPN.')
    addresses=json.loads(run('ip','-j','-4','addr','show','dev',name))
    if not any(a.get('local')==str(gateway.ip) and a.get('prefixlen')==24 for d in addresses for a in d.get('addr_info',[])):
        raise ValueError('Адрес сети AWG не соответствует настройкам UniFi.')
    return name,str(gateway.ip)


def tagged(runner,table,chain,tag,rules):
    import shlex
    base=('iptables','-w','5','-t',table)
    existing=[]
    for text in runner(*base,'-S',chain).splitlines():
        parts=shlex.split(text)
        if parts[:2]==['-A',chain] and '--comment' in parts and parts[parts.index('--comment')+1]==tag:
            existing.append(tuple(parts[2:]))
    wanted=[]
    for rule in rules:
        end=rule.index('-j')
        wanted.append((*rule[:end],'-m','comment','--comment',tag,*rule[end:]))
    if set(existing)==set(wanted) and len(existing)==len(wanted):
        return
    for rule in existing:
        runner(*base,'-D',chain,*rule)
    for rule in reversed(wanted):
        runner(*base,'-I',chain,'1',*rule)


class NativeDevices:
    """One veth per peer. The translation ends at a real client on the UniFi VLAN.
    UniFi sees a unique L2/L3 source and chooses its own VPN or normal path.
    """
    def __init__(self,run,ns,namespace):
        self.run,self.ns,self.namespace=run,ns,namespace
        self.links={}
        self.started=False
        self.multicast_table=None
        self.offline=set()
        self.network_error=''

    def filter(self, src, device, bridge, gateway, info):
        tag=TAG+'-'+str(int(ipaddress.IPv4Address(src))%256)
        def apply(runner,table,chain,specs):
            tagged(runner,table,chain,tag,specs if info else [])
        ip=(info or {}).get('address','0.0.0.0')+'/32'
        # UniFi redirects gateway DNS to the selected VPN's resolver *before*
        # INPUT. Match the original tuple, never open the resolver's internal
        # port directly. Both the original and final IP must be this gateway.
        apply(self.run,'filter','INPUT',[
            ('-s',ip,'-d',gateway+'/32','-i',bridge,'-p',proto,'-m','conntrack',
             '--ctproto',number,'--ctorigdst',gateway,'--ctorigdstport','53',
             '--ctdir','ORIGINAL','-j','ACCEPT')
            for proto,number in (('udp','17'),('tcp','6')) if info and info['mode']=='unifi']
            +[('-s',ip,'-i',bridge,'-j','DROP')])
        # Do not override UniFi firewall/zone decisions. Disallow lateral routing
        # and prevent plain WAN egress for devices explicitly enrolled as VPN-only.
        forward=[('-s',ip,'-i',bridge,'-o','br+','-j','DROP')]
        if info and info['mode']=='vpn':
            forward.append(('-s',ip,'-i',bridge,'!','-o','wgclt+','-j','DROP'))
        apply(self.run,'filter','FORWARD',forward)
        # A registered client is always isolated, even if the original Server
        # profiles have LAN/Bonjour enabled. Drop discovery before local delivery.
        apply(self.ns,self.multicast_table,'PREROUTING',[
            ('-s',src+'/32','-d','224.0.0.0/4','-i',IFACE,'-j','DROP')])
        apply(self.ns,'nat','PREROUTING',[
            ('-s',src+'/32','-i',IFACE,'-p',p,'-m',p,'--dport','53','-j','DNAT','--to-destination',gateway)
            for p in ('udp','tcp') if info and info['mode']=='unifi'])
        apply(self.ns,'nat','POSTROUTING',[('-s',src+'/32','-o',device,'-j','SNAT','--to-source',ip[:-3])])
        apply(self.ns,'filter','FORWARD',[
            ('-s',src+'/32','-i',IFACE,'-o',device,'-j','ACCEPT'),
            ('-d',src+'/32','-i',device,'-o',IFACE,'-m','conntrack','--ctstate','RELATED,ESTABLISHED','-j','ACCEPT')])

    def neighbor(self, bridge, info, delete=False):
        addr,mac=info['address'],info['mac']
        rows=json.loads(self.run('ip','-j','neigh','show','to',addr,'dev',bridge,check=False) or '[]')
        entry=next((r for r in rows if r.get('dst')==addr and r.get('lladdr')),None)
        if delete:
            if entry and entry['lladdr']==mac and 'PERMANENT' in entry.get('state',[]):
                self.run('ip','neigh','del',addr,'dev',bridge,check=False)
        elif entry and entry['lladdr']!=mac:
            raise ValueError('Адрес в сети AWG уже занят другим устройством.')
        elif not entry or 'PERMANENT' not in entry.get('state',[]):
            self.run('ip','neigh','replace',addr,'lladdr',mac,'nud','permanent','dev',bridge)

    def remove(self,src):
        entry=self.links[src]
        host,inner,bridge,gw,info,table=entry
        selector=('from',src+'/32','iif',IFACE)
        if any(d.get('ifalias')==TAG for d in ServerLAN.links(self.run,host)):
            self.run('ip','link','del',host)
        self.ns('ip','rule','del','pref','141',*selector,'lookup',table,check=False)
        self.ns('ip','route','flush','table',table,check=False)
        self.neighbor(bridge,info,True)
        self.filter(src,inner,bridge,gw,None)
        self.ns('conntrack','-D','-s',src,check=False)
        self.run('conntrack','-D','-s',info['address'],check=False)
        self.ns('ip','rule','del','pref','142',*selector,'lookup',GUARD,check=False)
        del self.links[src]

    def cleanup(self):
        # Recover an interrupted process without touching other links or tables.
        import shlex
        multicast_table = None
        for link in json.loads(self.run('ip','-j','link','show')):
            if link.get('ifalias')==TAG and re.fullmatch(r'awgnh\d+',link['ifname']):
                self.run('ip','link','del',link['ifname'])
        chains = [(self.run,'filter','INPUT'), (self.run,'filter','FORWARD')]
        chains.extend((self.ns,table,'PREROUTING') for table in MULTICAST_TABLES)
        chains.extend([(self.ns,'nat','PREROUTING'), (self.ns,'nat','POSTROUTING'), (self.ns,'filter','FORWARD')])
        for runner,table,chain in chains:
            base=('iptables','-w','5','-t',table)
            # Only discovery of these optional chains is best-effort. Delete
            # stale tagged rules in both, even if the preferred table changed.
            if table in MULTICAST_TABLES:
                listing = runner(*base,'-S',chain,check=False)
                if not listing.strip():
                    continue
                multicast_table = multicast_table or table
            else:
                listing = runner(*base,'-S',chain)
            for text in listing.splitlines():
                words=shlex.split(text)
                if (words[:2]==['-A',chain] and '--comment' in words and
                    re.fullmatch(TAG+r'-(?:\d+|offline)',words[words.index('--comment')+1])):
                    runner(*base,'-D',chain,*words[2:])
        for r in json.loads(self.ns('ip','-j','rule','show')):
            table=str(r.get('table',''))
            if (r.get('iif',r.get('iifname'))==IFACE and
                    ((r.get('priority')==142 and table==GUARD) or
                     (r.get('priority')==141 and table.isdigit() and 28000<=int(table)<=28255))):
                self.ns('ip','rule','del','pref',str(r['priority']),'iif',IFACE,'lookup',table,check=False)
                if table!=GUARD:
                    self.ns('ip','route','flush','table',table,check=False)
        self.multicast_table = multicast_table

    def stop(self):
        for src in list(self.links):
            self.remove(src)
        if self.offline:
            self.blocked(set())
        self.network_error=''
        if not self.started:
            self.cleanup()
        self.started=True

    def blocked(self,addresses):
        # Keep the AWG session, but drop the inner packets before DNS, LAN
        # and the default Client route whenever the isolated VLAN is gone.
        if self.multicast_table:
            tagged(self.ns,self.multicast_table,'PREROUTING',TAG+'-offline',[
                ('-s',src+'/32','-i',IFACE,'-j','DROP') for src in sorted(addresses)])
        self.offline=addresses

    def restore_port(self,host,inner,bridge,data):
        # UniFi may detach unmanaged bridge ports when applying a new policy.
        # Only reattach the exact pair we created, never adopt a foreign port.
        outer=ServerLAN.links(self.run,host)
        if not (len(outer)==1 and outer[0].get('ifalias')==TAG and
                outer[0].get('master') in (None,bridge)):
            raise ValueError('Изменился сетевой интерфейс AWG. Проверьте VLAN.')
        port=outer[0]
        if port.get('master')==bridge and 'UP' in port.get('flags',[]):
            return
        inside=ServerLAN.links(self.ns,inner)
        if not (len(inside)==1 and inside[0].get('address')==data['mac'] and
                inside[0].get('link_index')==port['ifindex'] and
                port.get('link_index')==inside[0]['ifindex']):
            raise ValueError('Не удалось проверить интерфейс устройства AWG.')
        if port.get('master')!=bridge:
            self.run('ip','link','set',host,'master',bridge)
        if 'UP' not in port.get('flags',[]):
            self.run('ip','link','set',host,'up')

    def gateway_neighbors(self,bridge,gw):
        # A Linux bridge can change its MAC when adding/removing a port.
        # Re-read it *after* attaching all ports. Do not retain an old ARP
        # entry on any existing peer, even on a different port.
        ports=ServerLAN.links(self.run,bridge)
        if len(ports)!=1 or not re.fullmatch(r'(?:[\da-f]{2}:){5}[\da-f]{2}',ports[0].get('address','')):
            raise ValueError('Не найден адрес шлюза AWG Server.')
        mac=ports[0]['address']
        entries=json.loads(self.ns('ip','-j','neigh','show','to',gw))
        current={r.get('dev') for r in entries if r.get('dst')==gw and r.get('lladdr')==mac
                 and 'PERMANENT' in r.get('state',[])}
        for _,inner,_,_,data,_ in self.links.values():
            self.neighbor(bridge,data)
            if inner not in current:
                self.ns('ip','neigh','replace',gw,'lladdr',mac,'nud','permanent','dev',inner)

    def apply(self,config):
        peers=[p for p in config['peers'].values() if p.get('native')]
        if not self.started:
            self.cleanup()
            self.started=True
        wanted={}
        self.network_error=''
        if peers:
            if not self.multicast_table:
                raise ValueError('Нельзя изолировать устройства UniFi. Недоступны таблицы iptables raw и mangle.')
            try:
                bridge,gw=isolated_bridge(self.run,config['native'])
            except ValueError as error:
                blocked={str(ipaddress.IPv4Address(p['ip'])) for p in peers}
                if blocked != self.offline:
                    self.ns('ip','link','set',IFACE,'down')
                    self.blocked(blocked)
                for src in list(self.links):
                    self.remove(src)
                self.network_error='Нет сети AWG Server. Трафик устройств UniFi заблокирован. '+str(error)
                return
            for peer in peers:
                src=str(ipaddress.IPv4Address(peer['ip']))
                data=peer['native']
                if (data.get('mode') not in ('unifi','vpn') or
                        not all(data.get(k)==v for k,v in identity(config,peer).items())):
                    raise ValueError('Повреждена привязка устройства к UniFi.')
                idx=int(ipaddress.IPv4Address(src))%256
                wanted[src]=('awgnh'+str(idx),'awgni'+str(idx),bridge,gw,data,str(28000+idx))
        for src in list(self.links):
            if self.links[src]!=wanted.get(src):
                self.remove(src)
        for src,entry in wanted.items():
            host,inner,bridge,gw,data,table=entry
            if src in self.links:
                self.filter(src,inner,bridge,gw,data)
                self.restore_port(host,inner,bridge,data)
                continue
            if ServerLAN.links(self.run,host) or ServerLAN.links(self.ns,inner):
                raise ValueError('Имя интерфейса устройства занято.')
            self.links[src]=entry
            selector=('from',src+'/32','iif',IFACE)
            self.ns('ip','rule','add','pref','142',*selector,'lookup',GUARD)
            self.run('ip','link','add',host,'type','veth','peer','name',inner)
            try:
                self.run('ip','link','set',host,'alias',TAG)
                self.run('ip','link','set',inner,'netns',self.namespace)
            except Exception:
                self.run('ip','link','del',host,check=False)
                raise
            self.ns('ip','link','set',inner,'address',data['mac'])
            self.ns('ip','addr','add',data['address']+'/32','dev',inner)
            self.ns('sysctl','-qw','net.ipv4.conf.'+inner+'.rp_filter=0')
            self.filter(src,inner,bridge,gw,data)
            self.run('ip','link','set',host,'master',bridge)
            self.run('ip','link','set',host,'up')
            self.ns('ip','link','set',inner,'up')
            self.ns('ip','route','replace','default','via',gw,'dev',inner,'onlink','table',table)
            self.ns('ip','rule','add','pref','141',*selector,'lookup',table)
            self.ns('conntrack','-D','-s',src,check=False)
        if wanted:
            self.gateway_neighbors(bridge,gw)
        if self.offline:
            self.blocked(set())
