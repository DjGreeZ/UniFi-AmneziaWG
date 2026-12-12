"""Incoming AWG on the gateway, with its decrypted interface in the Client namespace."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import shlex
import signal
import socket
import subprocess
import time

from server_profiles import engine_config
from server_lan import ServerLAN, lan_addresses
from server_native import NativeDevices

IFACE = 'awgsrv0'
PORT_TAG = 'awg-native-server-udp'
RULE = 150
GUARD_TABLE = 24770
FILTER = (
    ('INPUT', ('-i', IFACE, '-j', 'DROP')),
    ('FORWARD', ('-i', IFACE, '-o', 'awgo+', '-j', 'ACCEPT')),
    ('FORWARD', ('-i', 'awgo+', '-o', IFACE, '-m', 'conntrack', '--ctstate', 'ESTABLISHED,RELATED', '-j', 'ACCEPT')),
)


class ServerRuntime:
    def __init__(self, path, run, ns, namespace, engine, awg, save):
        self.path, self.run, self.ns = path, run, ns
        self.namespace, self.engine, self.awg, self.save = namespace, engine, awg, save
        self.pidfile = path / 'engine.pid'
        self.signature = self.target = None
        self.last_check = 0
        self.endpoint_hint, self.hint_until = '', 0
        self.lan = ServerLAN(run, ns, namespace)
        self.devices = NativeDevices(run,ns,namespace)
        self.lan_error = ''

    def pid(self):
        try:
            pid = int(self.pidfile.read_text())
            if pid > 1 and os.path.samefile(f'/proc/{pid}/exe', self.engine):
                args = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
                if args[1:3] == [b'-f', IFACE.encode()]:
                    return pid
        except (OSError, ValueError):
            pass
        return None

    def wan_interfaces(self):
        routes = json.loads(self.run('ip', '-j', '-4', 'route', 'show', 'table', 'all'))
        names = {r['dev'] for r in routes if r.get('dst') == 'default' and r.get('type', 'unicast') == 'unicast'
                 and r.get('dev') and not r['dev'].startswith(('wg', 'awg', 'tun', 'tap', 'tailscale', 'lo'))}
        if not names:
            raise ValueError('Не найден WAN-интерфейс с маршрутом по умолчанию.')
        return sorted(names)

    def suggested_endpoint(self):
        if time.monotonic() >= self.hint_until:
            self.endpoint_hint = ''
            try:
                wans = self.wan_interfaces()
                devices = json.loads(self.run('ip', '-j', '-4', 'addr', 'show'))
                addresses = (ipaddress.IPv4Address(info['local']) for dev in devices if dev['ifname'] in wans
                             for info in dev.get('addr_info', []) if info.get('scope') == 'global')
                self.endpoint_hint = next((str(addr) for addr in addresses if addr.is_global and not addr.is_multicast), '')
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                pass
            self.hint_until = time.monotonic() + 60
        return self.endpoint_hint

    def firewall(self, port=None):
        base = ['iptables', '-w', '5']
        expected = set()
        if port is not None:
            for name in self.wan_interfaces():
                expected.add(('-i', name, '-p', 'udp', '-m', 'udp', '--dport', str(port),
                              '-m', 'comment', '--comment', PORT_TAG, '-j', 'ACCEPT'))
        existing = []
        for line in self.run(*base, '-S', 'INPUT').splitlines():
            parts = shlex.split(line)
            if parts[:2] == ['-A', 'INPUT'] and '--comment' in parts and parts[parts.index('--comment') + 1] == PORT_TAG:
                existing.append(tuple(parts[2:]))
        for rule in existing:
            if rule in expected:
                expected.remove(rule)
            else:
                self.run(*base, '-D', 'INPUT', *rule)
        for rule in sorted(expected):
            self.run(*base, '-I', 'INPUT', '1', *rule)

    def filter_rules(self):
        for chain, rule in FILTER:
            try:
                self.ns('iptables', '-w', '5', '-C', chain, *rule)
            except RuntimeError:
                self.ns('iptables', '-w', '5', '-I', chain, '1', *rule)

    def routing(self, primary):
        # A second lookup below the selected Client table blocks fall-through during
        # a route replacement, interface loss, or removal of the primary profile.
        self.ns('ip', 'route', 'replace', 'blackhole', 'default', 'table', str(GUARD_TABLE))
        rules = json.loads(self.ns('ip', '-j', 'rule', 'show'))
        ours = {r['priority']: str(r.get('table', '')) for r in rules if r.get('iif', r.get('iifname')) == IFACE}
        if ours.get(RULE + 1) != str(GUARD_TABLE):
            self.ns('ip', 'rule', 'add', 'pref', str(RULE + 1), 'iif', IFACE, 'lookup', str(GUARD_TABLE))
        wanted = str(primary.ingress_table) if primary else None
        if ours.get(RULE) != wanted:
            if RULE in ours:
                self.ns('ip', 'rule', 'del', 'pref', str(RULE), 'iif', IFACE, 'lookup', ours[RULE])
            if wanted:
                self.ns('ip', 'rule', 'add', 'pref', str(RULE), 'iif', IFACE, 'lookup', wanted)

    def launch(self):
        sock = Path('/run/amneziawg') / (IFACE + '.sock')
        # Never adopt another process using this name.
        if any(link.get('ifname') == IFACE for link in json.loads(self.run('ip', '-j', 'link', 'show')) +
               json.loads(self.ns('ip', '-j', 'link', 'show'))):
            raise ValueError('Имя интерфейса сервера уже занято.')
        child = subprocess.Popen([self.engine, '-f', IFACE], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.save(self.pidfile, str(child.pid))
            for _ in range(50):
                if child.poll() is not None:
                    break
                if sock.exists():
                    self.run('ip', 'link', 'set', IFACE, 'netns', self.namespace)
                    return
                time.sleep(.1)
            raise ValueError('Не удалось запустить движок AmneziaWG Server.')
        except Exception:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)
            raise

    def check_port(self, port):
        if self.pid() and self.run(self.awg, 'show', IFACE, 'listen-port').strip() == str(port):
            return
        # A listener bound only to a WAN or VLAN is invisible to a loopback probe.
        # Check both Linux UDP tables in the namespace holding the server socket.
        for table in (Path('/proc/net/udp'), Path('/proc/net/udp6')):
            try:
                with table.open() as sockets:
                    next(sockets, None)
                    for line in sockets:
                        fields = line.split()
                        if len(fields) > 1 and fields[1].endswith(f':{port:04X}'):
                            raise ValueError('UDP-порт уже занят. Выберите другой порт.')
            except FileNotFoundError:
                continue
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.bind(('127.0.0.1', port))
        except OSError as error:
            raise ValueError('UDP-порт уже занят. Выберите другой порт.') from error

    def activate(self, config, primary, force=False):
        target = (primary.id, primary.active_exit) if primary else None
        alive = self.pid()
        if alive and not force and self.signature and self.target == target and time.monotonic() - self.last_check < 15:
            if self.devices.links:
                # The controller can detach a port during provisioning. Avoid
                # leaving the device offline until the next full reconciliation.
                links = {x['ifname']:x for x in json.loads(self.run('ip','-j','link','show'))}
                if all(links.get(v[0],{}).get('master')==v[2] and
                       'UP' in links[v[0]].get('flags',[]) for v in self.devices.links.values()):
                    return
            else:
                return
        text = engine_config(config)
        signature = hashlib.sha256(text.encode()).digest()
        # Keep new peers offline until their VLAN path and fail-closed rules exist.
        if alive and force and (self.devices.links or config.get('native')):
            self.ns('ip','link','set',IFACE,'down')
        if not alive or self.signature != signature:
            self.check_port(config['port'])
            if not alive:
                self.launch()
            self.save(self.path / 'engine.conf', text)
            self.run(self.awg, 'syncconf' if alive else 'setconf', IFACE, str(self.path / 'engine.conf'))
        if not alive or not self.signature:
            self.ns('ip','link','set',IFACE,'down')
        self.filter_rules()
        self.routing(primary)
        subnet = ipaddress.IPv4Network(config['network'])
        self.ns('ip', 'addr', 'replace', str(subnet.network_address + 1) + '/' + str(subnet.prefixlen), 'dev', IFACE)
        self.devices.apply(config)
        self.ns('ip', 'link', 'set', IFACE, 'mtu', '1280', 'up')
        try:
            if config.get('lan_access'):
                networks = lan_addresses(json.loads(self.run('ip', '-j', '-d', 'link', 'show')),
                                         json.loads(self.run('ip', '-j', '-4', 'addr', 'show')), self.wan_interfaces())
                if config.get('native'):
                    networks = [n for n in networks if n[0] != 'br'+str(config['native']['vlan'])]
                self.lan.apply(config['network'], networks, config.get('bonjour', False))
            else:
                self.lan.stop()
            self.lan_error = ''
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            self.lan.stop()
            self.lan_error = 'Локальный доступ недоступен. ' + (str(error) if isinstance(error, ValueError) else 'Проверьте сети LAN и VLAN.')
            if force:
                raise ValueError(self.lan_error) from error
        if self.run(self.awg, 'show', IFACE, 'listen-port').strip() != str(config['port']):
            raise ValueError('Движок не открыл выбранный UDP-порт.')
        if self.target != target:
            self.ns('conntrack', '-D', '-s', str(subnet), check=False)
        self.firewall(config['port'])
        self.target, self.signature, self.last_check = target, signature, time.monotonic()

    def stop(self):
        # Close port and ingress even when one cleanup operation fails.
        try:
            try:
                self.lan.stop()
                self.lan_error = ''
            finally:
                self.firewall()
        finally:
            pid = self.pid()
            if pid:
                self.ns('ip', 'link', 'set', IFACE, 'down', check=False)
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                for _ in range(50):
                    if self.pid() != pid:
                        break
                    time.sleep(.1)
                if self.pid() == pid:
                    raise RuntimeError('Движок сервера не остановился.')
            # Only selector-specific rules belong to Server. Client tables are shared.
            self.devices.stop()
            for priority in (RULE, RULE + 1):
                self.ns('ip', 'rule', 'del', 'pref', str(priority), 'iif', IFACE, check=False)
            self.ns('ip', 'route', 'flush', 'table', str(GUARD_TABLE), check=False)
            for chain, rule in FILTER:
                self.ns('iptables', '-w', '5', '-D', chain, *rule, check=False)
            self.pidfile.unlink(missing_ok=True)
            (self.path / 'engine.conf').unlink(missing_ok=True)
            self.target = self.signature = None

    def counters(self):
        if not self.pid():
            return {}
        handshakes = dict(row.split() for row in self.run(self.awg, 'show', IFACE, 'latest-handshakes').splitlines())
        result = {}
        for row in self.run(self.awg, 'show', IFACE, 'transfer').splitlines():
            key, received, sent = row.split()
            result[key] = {'handshake': int(handshakes.get(key, 0)), 'received': int(received), 'sent': int(sent)}
        return result
