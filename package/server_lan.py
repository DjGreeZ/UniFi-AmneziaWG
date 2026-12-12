"""Opt-in IPv4 routing from Server peers to directly connected UniFi LANs."""
import ipaddress
import json
import re
import shlex

from server_mdns import BonjourRelay, REPLY_PORT


HOST, INSIDE, SERVER = 'awgsl-host', 'awgsl-ns', 'awgsrv0'
OWNER = 'awg-native-server-lan'
TABLE, PREF, PROTO = '24769', '145', '246'
# Permanent, interface-scoped neighbours. Neither address is assigned to the gateway.
HOST_HOP, NS_HOP = '169.254.252.1', '169.254.252.2'


def lan_addresses(links, addresses, wans):
    bridges = {link['ifname'] for link in links if link.get('linkinfo', {}).get('info_kind') == 'bridge'
               and re.fullmatch(r'br\d+', link['ifname']) and link['ifname'] not in wans}
    interfaces = bridges | {link['ifname'] for link in links if link.get('link') in bridges
                            and link.get('linkinfo', {}).get('info_kind') == 'vlan'}
    result = []
    for dev in addresses:
        name = dev['ifname']
        if name not in interfaces or name in wans or 'UP' not in dev.get('flags', []):
            continue
        for info in dev.get('addr_info', []):
            if info.get('family') == 'inet' and info.get('scope') == 'global':
                address = ipaddress.IPv4Interface(f"{info['local']}/{info['prefixlen']}")
                if 0 < address.network.prefixlen < 32 and not address.ip.is_multicast:
                    result.append((name, str(address.ip), str(address.network)))
    return sorted(set(result))


class ServerLAN:
    def __init__(self, run, ns, namespace):
        self.run, self.ns, self.namespace = run, ns, namespace
        self.applied, self.relay = None, None

    @staticmethod
    def links(runner, name):
        return [link for link in json.loads(runner('ip', '-j', 'link', 'show')) if link['ifname'] == name]

    @staticmethod
    def table(runner):
        return [route for route in json.loads(runner('ip', '-j', '-N', '-4', 'route', 'show', 'table', 'all'))
                if str(route.get('table')) == TABLE]

    @staticmethod
    def rule(runner, interface):
        rules = json.loads(runner('ip', '-j', '-N', '-4', 'rule', 'show'))
        return any(str(r.get('priority')) == PREF and str(r.get('table')) == TABLE and
                   r.get('iif', r.get('iifname')) == interface for r in rules)

    def ensure_link(self):
        host, inside = self.links(self.run, HOST), self.links(self.ns, INSIDE)
        if host or inside:
            if not (host and inside and all(link.get('ifalias') == OWNER for link in host + inside)
                    and host[0].get('link_index') == inside[0]['ifindex']
                    and inside[0].get('link_index') == host[0]['ifindex']):
                raise ValueError('Имя интерфейса доступа к LAN уже используется.')
        else:
            self.run('ip', 'link', 'add', HOST, 'type', 'veth', 'peer', 'name', INSIDE)
            try:
                self.run('ip', 'link', 'set', HOST, 'alias', OWNER)
                self.run('ip', 'link', 'set', INSIDE, 'alias', OWNER)
                self.run('ip', 'link', 'set', INSIDE, 'netns', self.namespace)
            except Exception:
                self.run('ip', 'link', 'del', HOST)
                raise
            host, inside = self.links(self.run, HOST), self.links(self.ns, INSIDE)
        for runner, name, hop, other in ((self.run, HOST, NS_HOP, inside[0]), (self.ns, INSIDE, HOST_HOP, host[0])):
            runner('ip', 'link', 'set', name, 'up')
            runner('ip', 'neigh', 'replace', hop, 'lladdr', other['address'], 'nud', 'permanent', 'dev', name)
        self.ns('sysctl', '-qw', 'net.ipv4.conf.'+INSIDE+'.rp_filter=0')

    def firewall(self, enabled, mdns):
        rules = (
            (self.run, 'INPUT', ('-i', HOST, '-j', 'DROP'), enabled),
            (self.run, 'FORWARD', ('-i', HOST, '!', '-o', 'br+', '-j', 'DROP'), enabled),
            (self.ns, 'FORWARD', ('-i', SERVER, '-o', INSIDE, '-j', 'ACCEPT'), enabled),
            (self.ns, 'FORWARD', ('-i', INSIDE, '-o', SERVER, '-m', 'conntrack', '--ctstate', 'ESTABLISHED,RELATED', '-j', 'ACCEPT'), enabled),
            (self.ns, 'INPUT', ('-i', SERVER, '-d', '224.0.0.251', '-p', 'udp', '--dport', '5353', '-j', 'ACCEPT'), mdns),
        )
        for runner, chain, rule, wanted in rules:
            cmd = ('iptables', '-w', '5')
            tagged = (*rule[:-2], '-m', 'comment', '--comment', OWNER, *rule[-2:])
            if wanted:
                try:
                    runner(*cmd, '-C', chain, *tagged)
                except RuntimeError:
                    runner(*cmd, '-I', chain, '1', *tagged)
            else:
                runner(*cmd, '-D', chain, *tagged, check=False)

    def reply_rules(self, networks):
        tag = OWNER + '-bonjour'
        expected = {('-s', net, '-d', local+'/32', '-i', name, '-p', 'udp', '-m', 'udp',
                     '--sport', '5353', '--dport', str(REPLY_PORT), '-m', 'comment', '--comment', tag, '-j', 'ACCEPT')
                    for name, local, net in networks}
        cmd = ('iptables', '-w', '5')
        for line in self.run(*cmd, '-S', 'INPUT').splitlines():
            parts = shlex.split(line)
            if parts[:2] == ['-A', 'INPUT'] and '--comment' in parts and parts[parts.index('--comment')+1] == tag:
                rule = tuple(parts[2:])
                if rule in expected:
                    expected.remove(rule)
                else:
                    self.run(*cmd, '-D', 'INPUT', *rule)
        for rule in sorted(expected):
            self.run(*cmd, '-I', 'INPUT', '1', *rule)

    def apply(self, pool, networks, mdns):
        if not networks:
            raise ValueError('На шлюзе не найдено подключённых локальных IPv4-сетей.')
        subnet = ipaddress.IPv4Network(pool)
        if any(subnet.overlaps(ipaddress.IPv4Network(net)) for _, _, net in networks):
            raise ValueError('Подсеть VPN пересекается с локальной сетью.')
        wanted = (pool, tuple(networks), mdns)
        existing = json.loads(self.run('ip', '-j', '-N', '-4', 'route', 'show', 'table', 'main', 'exact', pool))
        if any(r.get('dev') != HOST or str(r.get('protocol')) != PROTO for r in existing):
            raise ValueError('Маршрут к подсети VPN уже используется.')
        host_routes, ns_routes = self.table(self.run), self.table(self.ns)
        if any(str(route.get('protocol')) != PROTO for route in host_routes + ns_routes):
            raise ValueError('Таблица маршрутов доступа к LAN уже используется.')
        prefixes = {net: name for name, _, net in networks}
        if len(prefixes) != len({(net,name) for name, _, net in networks}):
            raise ValueError('В двух VLAN используется одна и та же подсеть.')
        if self.applied == wanted and existing and (not mdns or self.relay and self.relay.is_alive()):
            actual_host = {(r.get('dst'), r.get('dev'), r.get('type','unicast')) for r in host_routes}
            actual_ns = {(r.get('dst'), r.get('dev'), r.get('gateway')) for r in ns_routes}
            want_host = {(net, name, 'unicast') for net, name in prefixes.items()} | {('default', None, '6')}
            want_ns = {(net, INSIDE, HOST_HOP) for net in prefixes}
            if (actual_host == want_host and actual_ns == want_ns and self.rule(self.run, HOST)
                    and self.rule(self.ns, SERVER) and existing[0].get('gateway') == NS_HOP):
                self.firewall(True, mdns)
                self.reply_rules(networks if mdns else [])
                return
        self.applied = None
        self.stop_relay()
        self.ensure_link()
        self.firewall(True, mdns)
        self.reply_rules([])
        # A host lookup from our link may only reach LANs, even during a route change.
        self.run('ip', 'route', 'replace', 'blackhole', 'default', 'table', TABLE, 'proto', PROTO)
        for runner, iface in ((self.run, HOST), (self.ns, SERVER)):
            if not self.rule(runner, iface):
                runner('ip', 'rule', 'add', 'pref', PREF, 'iif', iface, 'lookup', TABLE)
        for runner, routes in ((self.run, host_routes), (self.ns, ns_routes)):
            for route in routes:
                dest = route.get('dst')
                if dest and dest not in prefixes and (dest != 'default' or runner == self.ns):
                    runner('ip', 'route', 'del', dest, 'table', TABLE, 'proto', PROTO)
        for net, name in prefixes.items():
            self.run('ip', 'route', 'replace', net, 'dev', name, 'table', TABLE, 'proto', PROTO)
            self.ns('ip', 'route', 'replace', net, 'via', HOST_HOP, 'dev', INSIDE, 'onlink', 'table', TABLE, 'proto', PROTO)
        self.run('ip', 'route', 'replace', pool, 'via', NS_HOP, 'dev', HOST, 'onlink', 'proto', PROTO)
        if mdns:
            self.ns('ip', 'link', 'set', SERVER, 'multicast', 'on')
            self.relay = BonjourRelay(self.namespace, SERVER, subnet, networks)
            self.relay.open()
            self.reply_rules(networks)
        self.applied = wanted

    def stop_relay(self):
        if self.relay:
            self.relay.close()
            self.relay = None

    def stop(self):
        self.stop_relay()
        if self.applied is False:
            return
        owned = any(link.get('ifalias') == OWNER for link in self.links(self.run, HOST))
        if owned or self.rule(self.run, HOST):
            # Deleting our veth first also removes its main-table return route.
            if owned:
                self.run('ip', 'link', 'del', HOST)
            self.firewall(False, False)
            self.reply_rules([])
            for runner, iface in ((self.run, HOST), (self.ns, SERVER)):
                runner('ip', 'rule', 'del', 'pref', PREF, 'iif', iface, 'lookup', TABLE, check=False)
                runner('ip', 'route', 'flush', 'table', TABLE, 'proto', PROTO, check=False)
        self.applied = False
