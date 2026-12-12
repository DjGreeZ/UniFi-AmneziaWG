"""Persistent server settings and the public subset visible in the two panels."""
import copy
import ipaddress
import json
import logging
import subprocess
import time

import server_profiles as profiles
import server_native as devices


HANDSHAKE_WINDOW = 180


def peer_online(stats, now):
    stamp = stats.get('handshake')
    if type(stamp) is not int or not 0 <= stamp <= now or (not stamp and stats.get('received') is None):
        return None
    return bool(stamp and now - stamp <= HANDSHAKE_WINDOW)


class ServerJournal:
    limit = 100

    def __init__(self, path, save):
        self.path, self.save = path, save
        self.events, self.online, self.route = [], set(), None
        self.dirty = False
        self.retry_after = 0
        try:
            data = json.loads(path.read_text())
            events = data['events']
            if not isinstance(events, list) or not all(isinstance(e, dict) and
                    isinstance(e.get('time'), (float, int)) and isinstance(e.get('name'), str) and
                    isinstance(e.get('message'), str) for e in events):
                raise ValueError('invalid events')
            if not isinstance(data['online'], list) or not all(isinstance(ident, str) for ident in data['online']):
                raise ValueError('invalid peer state')
            self.online = set(data['online'])
            self.route = data.get('route')
            self.events = events[:self.limit]
        except FileNotFoundError:
            pass
        except (OSError, ValueError, TypeError, KeyError):
            logging.warning('Could not read the AmneziaWG Server event journal')

    def add(self, message, name='Сервер'):
        self.events.insert(0, {'time': time.time(), 'name': name, 'message': message})
        del self.events[self.limit:]
        self.dirty = True

    def flush(self):
        if not self.dirty or time.monotonic() < self.retry_after:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self.save(self.path, json.dumps({'events': self.events, 'online': sorted(self.online),
                                             'route': self.route}, ensure_ascii=False))
            self.dirty = False
        except OSError:
            self.retry_after = time.monotonic() + 30
            logging.warning('Could not save the AmneziaWG Server event journal')


class Ingress:
    def __init__(self, path, runtime, connections, save, validate_name):
        self.path, self.runtime, self.connections = path, runtime, connections
        self.store = path / 'server.json'
        self.save, self.validate_name = save, validate_name
        self.error, self.config = '', None
        self.retry_after = 0
        self.journal = ServerJournal(path / 'events.json', save)
        self.runtime_failed = False
        self.stats, self.next_sample = {}, 0
        self.access_file = path.parent / 'remote-access.json'
        self.access_revision, self.access = None, None
        self.observe_access(initial=True)
        self.clean = not self.path.exists()
        try:
            if self.store.exists():
                self.config = json.loads(self.store.read_text())
                if self.config.get('schema') != 1:
                    raise ValueError()
        except (ValueError, OSError, AttributeError):
            self.config = None
            self.error = 'Не удалось прочитать настройки сервера.'

    def new_network(self):
        used = []
        for runner in (self.runtime.run, self.runtime.ns):
            for dev in json.loads(runner('ip', '-j', '-4', 'addr', 'show')):
                for addr in dev.get('addr_info', []):
                    used.append(ipaddress.ip_interface(f"{addr['local']}/{addr['prefixlen']}").network)
        used.extend(ipaddress.ip_network(c.bridge_ip + '/30', strict=False) for c in self.connections.values())
        for connection in self.connections.values():
            path = connection.path / 'active.conf'
            if path.exists():
                from config_parser import parse
                addr, _ = parse(path.read_text())
                used.append(ipaddress.ip_interface(addr).network)
        for prefix in ('10.254.', '172.31.', '192.168.'):
            for index in range(241, 255):
                subnet = ipaddress.IPv4Network(prefix + str(index) + '.0/24')
                if all(not subnet.overlaps(network) for network in used):
                    return subnet
        raise ValueError('Не найдена свободная внутренняя подсеть для сервера.')

    def primary(self, config):
        if not config:
            return None
        connection = self.connections.get(config['primary'])
        if connection:
            public = connection.path / 'client.pub'
            if public.is_file() and public.read_text().strip() == config['primary_key']:
                return connection
        return None

    def selected(self, config):
        connection = self.primary(config)
        return connection if connection and connection.enabled and connection.active_exit else None

    def apply(self, candidate, force=False):
        if candidate and candidate['enabled']:
            self.clean = False
            self.runtime.activate(candidate, self.selected(candidate), force)
        elif not self.clean:
            self.stop()

    def stop(self):
        if not self.clean:
            self.runtime.stop()
            self.clean = True
        self.stats, self.next_sample = {}, 0

    def peer_stats(self):
        if time.monotonic() >= self.next_sample:
            self.next_sample = time.monotonic() + 5
            try:
                self.stats = self.runtime.counters()
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                self.stats = {}
        return self.stats

    def unavailable(self):
        if self.config and self.config['enabled'] and not self.runtime_failed:
            self.runtime_failed = True
            self.journal.add('Сервер недоступен')
            self.journal.flush()

    def observe(self):
        cfg = self.config
        if not cfg or not cfg['enabled']:
            return
        if self.runtime_failed:
            self.journal.add('Работа сервера восстановлена')
            self.runtime_failed = False
        selected = self.selected(cfg)
        active = selected.active_exit if selected else ''
        route = [cfg['primary'], active]
        if route != self.journal.route:
            if active:
                exit_connection = self.connections.get(active)
                name = exit_connection.meta['name'] if exit_connection else active
                kind = 'Основной выход' if active == cfg['primary'] else 'Резервный выход'
                self.journal.add(f'{kind} · {name}')
            else:
                self.journal.add('Нет доступного выхода. Трафик заблокирован')
            self.journal.route = route
        stats = self.peer_stats() if cfg['peers'] else {}
        now = int(time.time())
        for ident, peer in cfg['peers'].items():
            online = peer_online(stats.get(peer['public'], {}), now)
            if online is None or online == (ident in self.journal.online):
                continue
            if online:
                self.journal.online.add(ident)
                self.journal.add('Устройство подключилось', peer['name'])
            else:
                self.journal.online.discard(ident)
                self.journal.add('Устройство не в сети', peer['name'])

    def observe_access(self, initial=False):
        try:
            stat = self.access_file.stat()
            revision = (stat.st_ino, stat.st_mtime_ns)
            if revision == self.access_revision:
                return
            config = json.loads(self.access_file.read_text())
            visible = config.get('enabled') and 'server' in config.get('sections', [])
            access = (config['port'], config['allow_any'], tuple(config['allow']),
                      (config.get('password') or {}).get('salt')) if visible else None
        except FileNotFoundError:
            revision, access = None, None
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            return
        if not initial and self.access != access:
            if self.access and access:
                message = 'Изменены настройки внешнего доступа к панели'
            else:
                message = 'Внешний доступ к панели ' + ('включён' if access else 'выключен')
            self.journal.add(message)
        self.access_revision, self.access = revision, access

    def close_sessions(self, config, reason):
        for ident in sorted(self.journal.online):
            peer = config['peers'].get(ident)
            if peer:
                self.journal.add(reason, peer['name'])
        self.journal.online.clear()
        self.journal.route = None
        self.runtime_failed = False

    def monitor(self):
        self.observe_access()
        self.journal.flush()
        if (self.config is None and self.clean) or time.monotonic() < self.retry_after:
            return
        try:
            self.apply(self.config)
            if self.config is not None:
                self.error = ''
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
            self.retry_after = time.monotonic() + 15
            self.error = str(error) if isinstance(error, ValueError) else 'Не удалось запустить сервер. Проверьте порт и выбранное подключение.'
            try:
                self.stop()
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
                self.error = 'Требуется проверка сетевых настроек сервера.'
            self.unavailable()
            return
        self.observe()
        self.journal.flush()

    def commit(self, candidate):
        self.path.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            self.apply(candidate, force=True)
            self.save(self.store, json.dumps(candidate, ensure_ascii=False))
        except Exception:
            # Reapply the last committed peers/port before reporting an unsuccessful edit.
            self.stop()
            self.apply(self.config, force=True)
            raise
        self.config, self.error, self.retry_after = candidate, '', 0
        self.stats, self.next_sample = {}, 0

    def configure(self, data):
        enabled = data.get('enabled')
        if not isinstance(enabled, bool):
            raise ValueError('Укажите состояние сервера.')
        if self.config is None and self.store.exists():
            raise ValueError('Сохранённые настройки сервера повреждены.')
        # An existing server can always be disabled, even after an exit is deleted.
        if not enabled and self.config and data.keys() <= {'enabled'}:
            candidate = {**self.config, 'enabled': False}
        else:
            primary = self.connections.get(str(data.get('primary', '')))
            if primary is None or not (primary.path / 'client.pub').is_file():
                raise ValueError('Выберите основное подключение AmneziaWG Client.')
            port = profiles.port_number(data.get('port'))
            endpoint = profiles.endpoint_name(data.get('endpoint'))
            if enabled:
                self.runtime.check_port(port)
            candidate = copy.deepcopy(self.config) if self.config else profiles.create(self.runtime.run, self.new_network())
            lan = data.get('lan_access', candidate.get('lan_access', False))
            mdns = data.get('bonjour', candidate.get('bonjour', False))
            if not isinstance(lan, bool) or not isinstance(mdns, bool):
                raise ValueError('Укажите настройки локального доступа.')
            candidate.update(schema=1, enabled=enabled, primary=primary.id, primary_key=(primary.path / 'client.pub').read_text().strip(),
                             port=port, endpoint=endpoint, lan_access=lan, bonjour=mdns and lan)
        old = self.config
        if old == candidate:
            return {'ok': True}
        self.commit(candidate)
        if old is None:
            self.journal.add('Сервер создан')
        else:
            if old['port'] != candidate['port']:
                self.journal.add(f'UDP-порт изменён с {old["port"]} на {candidate["port"]}')
            if old['endpoint'] != candidate['endpoint']:
                self.journal.add('Изменён адрес сервера · ' + candidate['endpoint'])
            if (old['primary'], old['primary_key']) != (candidate['primary'], candidate['primary_key']):
                self.journal.add('Выбрано основное подключение · ' + self.connections[candidate['primary']].meta['name'])
        for key, on, off in (('lan_access', 'Доступ к LAN и VLAN включён', 'Доступ к LAN и VLAN выключен'),
                             ('bonjour', 'Обнаружение Bonjour включено', 'Обнаружение Bonjour выключено')):
            if (old or {}).get(key, False) != candidate.get(key, False):
                self.journal.add(on if candidate[key] else off)
        if (old or {}).get('enabled', False) != enabled:
            if not enabled:
                self.close_sessions(candidate, 'Устройство отключено при выключении сервера')
            self.journal.add('Сервер включён' if enabled else 'Сервер выключен')
        self.journal.flush()
        return {'ok': True}

    def command(self, action, data, api=None):
        if action == 'configure':
            return self.configure(data)
        if not self.config:
            raise ValueError('Сначала настройте сервер.')
        if action in ('offer','integrate'):
            if api is None:
                raise ValueError('Настройка сети доступна только в локальной панели UniFi.')
            addresses = json.loads(self.runtime.run('ip','-j','-4','addr','show'))
            addresses += json.loads(self.runtime.ns('ip','-j','-4','addr','show'))
            if action == 'offer':
                return devices.proposal(api.networks(), self.config, addresses)
            if data.get('confirm') is not True:
                raise ValueError('Подтвердите создание сети.')
            info = devices.make_network(api,self.config,addresses,data.get('offer'))
            # The controller can take a while to materialize the bridge. Persist
            # the confirmed ID now, and reconcile existing peers on the next tick.
            updated={**self.config,'native':info}
            self.save(self.store, json.dumps(updated, ensure_ascii=False))
            self.config=updated
            self.retry_after=0
            self.journal.add('Создана отдельная сеть AWG Server · VLAN '+str(info['vlan']))
            self.journal.flush()
            return info
        if action == 'add':
            name = self.validate_name(data.get('name'))
            mode=data.get('mode', 'common' if not self.config.get('native') else None)
            if mode not in ('common','unifi','vpn'):
                raise ValueError('Выберите маршрут для устройства и повторите.')
            if mode!='common':
                if api is None or not self.config.get('native'):
                    raise ValueError('Сначала подключите отдельную сеть AWG Server в локальной панели UniFi.')
                devices.verify_network(self.config['native'],api.networks())
                devices.isolated_bridge(self.runtime.run,self.config['native'])
            candidate = copy.deepcopy(self.config)
            ident = profiles.add_peer(candidate, name, self.runtime.run)
            peer=candidate['peers'][ident]
            if mode!='common':
                peer['native']=devices.register(api,candidate,peer,data,self.connections)
            try:
                self.commit(candidate)
            except Exception:
                if peer.get('native'):
                    devices.cleanup(api,peer['native'])
                raise
            self.journal.add('Добавлено устройство', name)
            self.journal.flush()
            return {'id': ident}
        if action == 'delete':
            if data.get('confirm') is not True:
                raise ValueError('Подтвердите удаление сервера и его устройств.')
            if any(p.get('native') for p in self.config['peers'].values()):
                raise ValueError('Сначала отзовите устройства, зарегистрированные в UniFi.')
            self.stop()
            self.store.unlink()
            self.close_sessions(self.config, 'Устройство отключено при удалении сервера')
            self.config, self.error = None, ''
            self.journal.add('Сервер удалён вместе с профилями устройств')
            self.journal.flush()
            return {'ok': True}
        ident = data.get('id')
        peer = self.config['peers'].get(ident) if isinstance(ident, str) else None
        if not peer:
            raise ValueError('Устройство не найдено.')
        if action == 'revoke':
            candidate = copy.deepcopy(self.config)
            del candidate['peers'][ident]
            self.commit(candidate)
            if ident in self.journal.online:
                self.journal.online.remove(ident)
                self.journal.add('Устройство отключено при отзыве доступа', peer['name'])
            self.journal.add('Устройство удалено, доступ отозван', peer['name'])
            self.journal.flush()
            self.runtime.ns('conntrack', '-D', '-s', peer['ip'], check=False)
            if peer.get('native'):
                try:
                    if not api or not devices.cleanup(api,peer['native']):
                        raise ValueError()
                except Exception:
                    self.journal.add('Доступ отозван. Проверьте оставшиеся записи в Clients и Objects',peer['name'])
                    self.journal.flush()
                    return {'ok':True,'warning':'Доступ отозван. Проверьте оставшиеся записи в Clients и Objects.'}
            return {'ok': True}
        if action == 'export':
            fmt = data.get('format')
            if fmt == 'conf':
                return {'text': profiles.profile(self.config, peer)}
            guest = profiles.compressed_guest(self.config, peer)
            if fmt == 'vpn':
                return {'text': 'vpn://' + profiles.base64url(guest)}
            if fmt == 'qr':
                return {'images': [profiles.qr_image(frame) for frame in profiles.qr_frames(guest)]}
        raise ValueError('Неизвестная операция сервера.')

    def public(self):
        cfg = self.config or {}
        equipment = []
        counters = {}
        running = bool(cfg.get('enabled') and self.runtime.pid())
        if running and cfg['peers']:
            counters = self.peer_stats()
        now = int(time.time())
        for ident, peer in cfg.get('peers', {}).items():
            stats = counters.get(peer['public'], {})
            equipment.append({'id': ident, 'name': peer['name'], 'ip': peer['ip'],
                              'native':{k:v for k,v in peer.get('native',{}).items() if k in ('address','mac','mode','object_id')},
                              'online': peer_online(stats, now) if running else False,
                              'handshake': stats.get('handshake', 0), 'received': stats.get('received'),
                              'sent': stats.get('sent')})
        selected = self.selected(cfg) if cfg.get('enabled') else None
        return {'configured': bool(cfg), 'enabled': bool(cfg.get('enabled')), 'running': running,
                'native':cfg.get('native'),
                'port': cfg.get('port', profiles.DEFAULT_PORT), 'endpoint': cfg.get('endpoint', ''),
                'lan_access': cfg.get('lan_access', False), 'bonjour': cfg.get('bonjour', False),
                'suggested_endpoint': '' if cfg else self.runtime.suggested_endpoint(),
                'primary': cfg['primary'] if self.primary(cfg) else '', 'active_exit': selected.active_exit if selected else '',
                'connections': [{'id': c.id, 'name': c.meta['name'], 'enabled': c.enabled,
                                 'active_exit': c.active_exit if c.enabled else ''} for c in self.connections.values()],
                'peers': equipment, 'events': list(self.journal.events),
                'error': self.error or self.runtime.lan_error or self.runtime.devices.network_error}
