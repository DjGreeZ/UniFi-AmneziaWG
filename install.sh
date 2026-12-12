#!/bin/sh
# Generated from release_source.py and bootstrap.sh.in. No release pins in this file.
set -eu
install_latest() {
    command -v python3 >/dev/null || { echo 'Требуется python3.' >&2; return 1; }
    python3 -I - "$@" <<'PYTHON'
"""Download only public stable Releases of this project. No token, local paths or user input."""
import hashlib
import json
from pathlib import Path
import re
import ssl
import urllib.parse
import urllib.request

PROJECT = 'DjGreeZ/UniFi-AmneziaWG'
API = 'https://api.github.com/repos/' + PROJECT + '/releases/latest'
BASE = 'https://github.com/' + PROJECT + '/releases/download/'
LIMIT = 48 * 1024 * 1024
HOSTS = ('api.github.com', 'github.com', 'objects.githubusercontent.com', 'release-assets.githubusercontent.com')


def version(value):
    if not isinstance(value, str) or not re.fullmatch(r'(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}', value):
        raise ValueError('Некорректная версия релиза.')
    return tuple(map(int, value.split('.')))


def safe_url(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != 'https' or parsed.netloc not in HOSTS:
        raise ValueError('Неожиданный адрес загрузки.')
    return url


class Redirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, safe_url(newurl))


def read(url, limit, timeout=15):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), Redirect(),
                                         urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    request = urllib.request.Request(safe_url(url), headers={'User-Agent':'UniFi-AmneziaWG',
        'Accept':'application/vnd.github+json' if url == API else 'application/octet-stream'})
    with opener.open(request, timeout=timeout) as response:
        if response.status != 200:
            raise ValueError('Файл недоступен.')
        data = response.read(limit + 1)
        if not data or len(data) > limit:
            raise ValueError('Неверный размер ответа GitHub.')
        return data


def latest():
    doc = json.loads(read(API, 1024*1024))
    tag = doc['tag_name']
    if doc.get('draft') is not False or doc.get('prerelease') is not False or not tag.startswith('v'):
        raise ValueError('Нет стабильного релиза.')
    version(tag[1:])
    prefix = 'AmneziaWG-UniFi-' + tag
    result = {'version':tag[1:]}
    for ext, size in (('run', LIMIT), ('sha256', 1024)):
        name = prefix + '.' + ext
        rows = [a for a in doc['assets'] if a.get('name') == name]
        if len(rows) != 1:
            raise ValueError('Релиз ещё не опубликован полностью.')
        item = rows[0]
        if (item['state'] != 'uploaded' or not 0 < item['size'] <= size or
                item['browser_download_url'] != BASE + tag + '/' + name or
                not re.fullmatch(r'sha256:[a-f0-9]{64}', item.get('digest') or '')):
            raise ValueError('Не удалось проверить файлы релиза.')
        result[ext] = item['digest'][7:]
    return result


def download(target, release):
    version(release['version'])
    tag = 'v' + release['version']
    prefix = 'AmneziaWG-UniFi-' + tag
    asset = prefix + '.run'
    base = BASE + tag + '/'
    checksum = read(base + prefix + '.sha256', 1024)
    if (hashlib.sha256(checksum).hexdigest() != release['sha256'] or
            checksum.decode('ascii').split() != [release['run'], asset]):
        raise ValueError('Неверная контрольная сумма релиза.')
    payload = read(base + asset, LIMIT, 60)
    if hashlib.sha256(payload).hexdigest() != release['run']:
        raise ValueError('Загруженный файл повреждён.')
    path = Path(target) / asset
    with path.open('xb') as handle:
        handle.write(payload)
    return path

import os
import subprocess
import tempfile

def main():
    if sys.argv[1:] not in ([], ['--check']):
        raise SystemExit('Допустим только параметр --check.')
    if os.getuid() != 0:
        raise SystemExit('Запустите установку по SSH на шлюзе от root.')
    os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(prefix='awg-latest-') as work:
            print('  AmneziaWG · Проверяем последний релиз…', flush=True)
            release = latest()
            print('  Загружаем v'+release['version']+' и проверяем SHA-256…', flush=True)
            path = download(work, release)
            raise SystemExit(subprocess.run(['/bin/sh',str(path),*sys.argv[1:]]).returncode)
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as error:
        print('Не удалось получить проверенный пакет с GitHub.', str(error)[:160],file=sys.stderr)
        raise SystemExit(1)

import sys
main()
PYTHON
}
install_latest "$@"
