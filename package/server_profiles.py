"""Server keys, individual AWG profiles and AmneziaVPN guest exports."""
import base64
import ipaddress
import json
import re
import secrets
import struct
import zlib

from qrcodegen import QrCode

ROUTES = ('0.0.0.0/0', '::/0')
DNS = ('8.8.8.8', '8.8.4.4')
DEFAULT_PORT = 51830


def endpoint_name(value):
    if not isinstance(value, str):
        raise ValueError('Укажите IPv4 или DNS-имя для подключения устройств.')
    host = value.strip().rstrip('.').lower()
    try:
        addr = ipaddress.IPv4Address(host)
    except ValueError:
        if (len(host) > 253 or not re.fullmatch(r'[a-z0-9.-]+', host)
                or not any(c.isalpha() for c in host) or '.' not in host
                or any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
                       for label in host.split('.'))):
            raise ValueError('Укажите IPv4 или DNS-имя без схемы и порта.')
        return host
    if addr.is_unspecified or addr.is_multicast or int(addr) == 0xffffffff:
        raise ValueError('Укажите адрес шлюза, доступный клиентам.')
    return str(addr)


def port_number(port):
    if not isinstance(port, int) or isinstance(port, bool) or not 1024 <= port <= 65535 or port in range(52001, 52005):
        raise ValueError('Укажите свободный UDP-порт от 1024 до 65535. Порты 52001–52004 заняты внутренними туннелями.')
    return port


def keys(run):
    private = run('wg', 'genkey').strip()
    return private, run('wg', 'pubkey', input=private + '\n').strip()


def create(run, network):
    private, public = keys(run)
    ula = (0xfd << 120) | (secrets.randbits(40) << 80)
    headers = sorted(secrets.SystemRandom().sample(range(256, 2**32 - 1), 4))
    return {'enabled': False, 'endpoint': '', 'port': DEFAULT_PORT, 'primary': '', 'primary_key': '',
            'network': str(network), 'ula': str(ipaddress.IPv6Network((ula, 64))),
            'private': private, 'public': public, 'peers': {},
            'parameters': {'Jc': '3', 'Jmin': '50', 'Jmax': '100',
                           'S1': '16', 'S2': '32', 'S3': '16', 'S4': '16',
                           **{'H' + str(i): str(n) for i, n in enumerate(headers, 1)},
                           'HeaderProtectionKey': run('wg', 'genpsk').strip()}}


def add_peer(config, name, run):
    network = ipaddress.IPv4Network(config['network'])
    used = {peer['ip'] for peer in config['peers'].values()}
    for offset in range(2, network.num_addresses - 1):
        address = str(network.network_address + offset)
        if address not in used:
            break
    else:
        raise ValueError('В подсети сервера закончились адреса.')
    private, public = keys(run)
    ident = secrets.token_hex(8)
    peer = {'name': name, 'ip': address, 'v6': str(ipaddress.IPv6Network(config['ula']).network_address + offset),
            'private': private, 'public': public, 'psk': run('wg', 'genpsk').strip()}
    config['peers'][ident] = peer
    return ident


def section(title, fields):
    return '[' + title + ']\n' + ''.join(k + ' = ' + str(v) + '\n' for k, v in fields.items())


def engine_config(config):
    text = section('Interface', {'PrivateKey': config['private'], 'ListenPort': config['port'], **config['parameters']})
    for peer in config['peers'].values():
        # IPv6 is captured on the client and rejected at the IPv4-only gateway.
        text += '\n' + section('Peer', {'PublicKey': peer['public'], 'PresharedKey': peer['psk'],
                                       'AllowedIPs': peer['ip'] + '/32'})
    return text


def client_routes(config):
    return (*ROUTES, '224.0.0.251/32') if config.get('bonjour') and config.get('lan_access') else ROUTES


def profile(config, peer):
    address = peer['ip'] + '/32, ' + peer['v6'] + '/128'
    return section('Interface', {'PrivateKey': peer['private'], 'Address': address, 'DNS': ', '.join(DNS),
                                 'MTU': 1280, **config['parameters']}) + '\n' + section('Peer', {
        'PublicKey': config['public'], 'PresharedKey': peer['psk'], 'AllowedIPs': ', '.join(client_routes(config)),
        'Endpoint': config['endpoint'] + ':' + str(config['port']), 'PersistentKeepalive': 25})


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def compressed_guest(config, peer):
    # Matches AmneziaVPN's AwgProtocolConfig::toJson and Qt qCompress framing.
    client = {'config': profile(config, peer), 'hostName': config['endpoint'], 'port': config['port'],
              'client_ip': peer['ip'] + '/32, ' + peer['v6'] + '/128', 'client_priv_key': peer['private'],
              'client_pub_key': peer['public'], 'server_pub_key': config['public'], 'psk_key': peer['psk'],
              'allowed_ips': list(client_routes(config)), 'persistent_keep_alive': '25', 'mtu': '1280', **config['parameters']}
    protocol = {'last_config': compact(client), 'protocol_version': '3.1', 'port': str(config['port']),
                'transport_proto': 'udp', **config['parameters']}
    guest = {'containers': [{'container': 'amnezia-awg2', 'awg': protocol}], 'defaultContainer': 'amnezia-awg2',
             'description': peer['name'], 'hostName': config['endpoint'], 'dns1': DNS[0], 'dns2': DNS[1]}
    raw = compact(guest).encode()
    return struct.pack('>I', len(raw)) + zlib.compress(raw, 8)


def base64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def qr_frames(data):
    chunks = [data[i:i + 850] for i in range(0, len(data), 850)]
    return [base64url(struct.pack('>hBBI', 1984, len(chunks), i, len(chunk)) + chunk)
            for i, chunk in enumerate(chunks)]


def qr_image(frame):
    qr = QrCode.encode_text(frame, QrCode.Ecc.LOW)
    size = qr.get_size()
    dots = ''.join(f'M{x + 4},{y + 4}h1v1h-1z' for y in range(size) for x in range(size) if qr.get_module(x, y))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size+8} {size+8}" shape-rendering="crispEdges">'
           f'<rect width="100%" height="100%" fill="white"/><path d="{dots}"/></svg>')
    return 'data:image/svg+xml;base64,' + base64.b64encode(svg.encode()).decode('ascii')
