"""Global, bounded HTTPS checks. Every HTTP request is bound to an AWG interface."""
import ipaddress
import json
import re
import subprocess
from urllib.parse import urlsplit

DEFAULTS = {'primary': 'https://1.1.1.1/cdn-cgi/trace', 'secondary': 'https://1.0.0.1/cdn-cgi/trace',
            'interval': 10, 'failures': 2, 'successes': 3}
BOUNDS = {'interval': (5, 300), 'failures': (1, 10), 'successes': (1, 10)}


def public_ip(value):
    ip = ipaddress.IPv4Address(value)
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise ValueError('Укажите публичный IPv4-адрес.')
    return str(ip)


def endpoint(value):
    if (not isinstance(value, str) or not 1 <= len(value) <= 512 or not value.isascii()
            or re.search(r'[\x00-\x20\x7f\\#?@]', value)):
        raise ValueError('Укажите HTTPS-адрес без пробелов, параметров и данных для входа.')
    if '://' not in value:
        value = 'https://' + value
    url = urlsplit(value)
    host = url.hostname or ''
    if url.scheme != 'https' or url.netloc.lower() not in (host, host+':443') or not host:
        raise ValueError('Для проверки нужен HTTPS на порту 443.')
    if re.fullmatch(r'[\d.]+', host):
        public_ip(host)
    else:
        labels = host.split('.')
        if (len(host) > 253 or len(labels) < 2 or not 2 <= len(labels[-1]) <= 63
                or not labels[-1].isalpha()
                or host.endswith(('.local', '.internal', '.lan', '.home.arpa', '.localhost'))
                or any(not 1 <= len(label) <= 63 or label.startswith('-') or label.endswith('-')
                       or not label.replace('-', '').isalnum() for label in labels)):
            raise ValueError('Укажите публичное доменное имя или IPv4-адрес.')
    return 'https://' + host + (url.path or ('/cdn-cgi/trace' if host in ('1.1.1.1', '1.0.0.1') else '/'))


def validate(data):
    if not isinstance(data, dict) or set(data) != set(DEFAULTS):
        raise ValueError('Неверные настройки проверки связи.')
    result = dict(data)
    for key, (low, high) in BOUNDS.items():
        if type(data[key]) is not int or not low <= data[key] <= high:
            raise ValueError(f'Укажите целое число от {low} до {high}.')
    result['primary'] = endpoint(data['primary'])
    if data['secondary'] != '':
        result['secondary'] = endpoint(data['secondary'])
        if urlsplit(result['secondary']).hostname == urlsplit(result['primary']).hostname:
            raise ValueError('Выберите другой резервный адрес.')
    return result


def load(path):
    try:
        return validate(json.loads(path.read_text()))
    except FileNotFoundError:
        return DEFAULTS.copy()


def validate_routes(text, settings):
    for line in text.splitlines():
        key, sep, value = line.partition('=')
        if sep and key.strip() == 'AllowedIPs':
            if not value.strip():
                raise ValueError('В конфиге не заданы сети AllowedIPs.')
            nets = [ipaddress.ip_network(v.strip(), strict=False) for v in value.split(',')]
            break
    else:
        raise ValueError('В конфиге нет AllowedIPs.')
    for url in (settings['primary'], settings['secondary']):
        if url:
            host = urlsplit(url).hostname
            if not re.fullmatch(r'[\d.]+', host) or any(ipaddress.ip_address(host) in n for n in nets):
                return
    raise ValueError('AllowedIPs не включает ни один адрес проверки. Измените адрес в настройках Client.')


def request(ns, run, interface, url):
    host = urlsplit(url).hostname
    if re.fullmatch(r'[\d.]+', host):
        addr = public_ip(host)
    else:
        # Resolve once via the gateway, validate and pin the address for this request.
        answers = run('getent', 'ahostsv4', host, timeout=3).split()
        if not answers:
            raise ValueError('Не удалось определить IPv4-адрес.')
        addr = public_ip(answers[0])
    output = ns('curl', '-q', '-4', '--noproxy', '*', '--globoff', '--proto', '=https',
                '--interface', 'if!' + interface, '--resolve', host+':443:'+addr,
                '--connect-timeout', '4', '--max-time', '7', '--max-filesize', '65536',
                '--fail', '--silent', '--write-out', '\n%{http_code} %{time_starttransfer}', url, timeout=9)
    body, _, timing = output.rpartition('\n')
    status, elapsed = timing.split()
    if not 200 <= int(status) < 300:
        raise ValueError('Неожиданный ответ HTTPS.')
    fields = dict(line.split('=', 1) for line in body.splitlines() if '=' in line)
    ip = ''
    if 'ip' in fields:
        try:
            ip = str(ipaddress.IPv4Address(fields['ip']))
        except ValueError:
            pass
    if url in (DEFAULTS['primary'], DEFAULTS['secondary']) and not ip:
        raise ValueError('Не получен внешний IPv4-адрес.')
    return {'latency': round(float(elapsed) * 1000), 'ip': ip}


def check(ns, run, interface, settings):
    for key in ('primary', 'secondary'):
        if not settings[key]:
            continue
        try:
            return dict(request(ns, run, interface, settings[key]), checked_via=key)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
            continue
    raise ValueError('Нет ответа от адресов проверки связи.')
