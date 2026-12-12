"""Stable GitHub Releases. Only a local console owner can schedule a replacement."""
import fcntl
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import recovery
import release_source as releases

CURRENT = '0.4.2'
ROOT = recovery.ROOT
CACHE = ROOT / 'updates.json'
JOB = Path('/run/awg-native-update.json')
LOCK = Path('/run/awg-native-update.lock')
BUSY = ('queued', 'download', 'check', 'install', 'restore')
MUTEX = threading.Lock()
UNIT = 'awg-native-update'
DAY = 86400


def load(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path, data):
    recovery.atomic(path, json.dumps(data).encode())


def job():
    result = load(JOB)
    if result.get('phase') in BUSY and abs(time.time() - result.get('time',0)) > 1500:
        return {'phase':'error','message':'Обновление прервано. Проверьте службы панели.'}
    return result


def phase(name, target, message=''):
    save(JOB, {'phase':name, 'target':target, 'time':time.time(), 'message':message})


def public():
    cache = load(CACHE)
    v = cache.get('release',{}).get('version','')
    try:
        available = releases.version(v) > releases.version(CURRENT)
    except ValueError:
        available = False
    return {'current':CURRENT,'available':v if available else '', 'checked':cache.get('checked'),
            'offline':bool(cache.get('offline')), 'job':job()}


def check(manual=False):
    with MUTEX:
        cache, now = load(CACHE), int(time.time())
        ttl = 60 if manual else 3600 if cache.get('offline') else DAY
        if job().get('phase') in BUSY or 0 <= now-cache.get('attempt',0) < ttl:
            return public()
        try:
            cache = {'release':releases.latest(), 'checked':now}
        except (OSError, KeyError, ValueError, TypeError, AttributeError, TimeoutError):
            cache['offline'] = True
        save(CACHE, dict(cache,attempt=now))
    return public()


def monitor(stop):
    # Jitter the first check after boot, and cache across restarts of both panels.
    if stop.wait(random.randint(30, 180)):
        return
    while not stop.is_set():
        try:
            check()
        except Exception:
            pass
        stop.wait(3600)


def request(data):
    with MUTEX:
        info = public()
        target = info['available']
        if not target or info['offline'] or data != {'version':target,'confirm':True} or data.get('confirm') is not True:
            raise ValueError('Проверьте доступную версию ещё раз.')
        if info['job'].get('phase') in BUSY:
            raise ValueError('Обновление уже выполняется.')
        phase('queued',target)
        try:
            # This unit must survive the panel service stopping itself.
            subprocess.run(['systemd-run','--quiet','--collect','--unit='+UNIT,
                            '--property=UMask=0077','--property=RuntimeMaxSec=1200',
                            '/usr/bin/python3',str(ROOT/'updater.py'),'--apply',target],
                           check=True,timeout=15,capture_output=True)
        except (OSError,subprocess.SubprocessError) as exc:
            phase('error',target,'Не удалось запустить обновление.')
            raise ValueError('Не удалось запустить обновление.') from exc
        return public()


def run(*cmd, timeout=100, **params):
    return subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          timeout=timeout, **params)


def backup(folder):
    # Only managed code/UI and units. Do not copy or replace user credentials, connection
    # state, new events or server settings, including any changes made during download.
    saved=[]
    for base, files, kind in ((ROOT,recovery.FILES+recovery.OPTIONAL_FILES+('asset-revision',),'files'),
                              (recovery.UNIT_ROOT,recovery.UNITS,'units')):
        for name in files:
            path, dest = base/name, folder/kind/name
            if not path.is_file() and name in recovery.OPTIONAL_FILES:
                continue
            if path.is_symlink() or not path.is_file():
                raise ValueError('Missing managed file')
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(path,dest)
            saved.append((path,dest))
    return saved


def verify_services():
    for _ in range(25):
        if all((Path('/run')/sock).is_socket() for sock in ('awg-native/api.sock','awg-native-panel/admin.sock')):
            for unit in (*recovery.START,'awg-native-recover.timer'):
                run('systemctl','is-active','--quiet',unit)
            return
        time.sleep(1)
    raise RuntimeError('No local socket')


def rollback(saved):
    import maintain
    run('systemctl','stop','awg-native-recover.timer','awg-native-recover.service',
        'awg-native-maintain.timer','awg-native-maintain.service','awg-native-panel.service','awg-native.service',timeout=200)
    with open('/run/awg-native-recovery.lock','a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        now = load_manifest(ROOT/'manifest.json')
        # Detach only a recognized new patch. Never copy a vendor backup over an OS update.
        maintain.detach(ROOT, now, maintain.NGINX)
        for dest,source in saved:
            recovery.atomic(dest,source.read_bytes(),source.stat().st_mode & 0o777)
        run('/usr/bin/python3',str(ROOT/'maintain.py'))
        recovery.register()
        run('systemctl','daemon-reload')
        run('systemctl','enable','--now',*recovery.START,'awg-native-recover.timer')
        run('systemctl','enable','awg-native-recover.service')
    verify_services()


def load_manifest(path):
    entries = json.loads(path.read_text())
    if not isinstance(entries,list) or not entries:
        raise ValueError('Missing UI manifest')
    return entries


def apply(target):
    cached = load(CACHE).get('release')
    if not cached or target != cached['version'] or releases.version(target) <= releases.version(CURRENT):
        raise ValueError('Stale update')
    # Import the installed (known-good) helpers before the upgrade writes any files.
    import maintain
    with tempfile.TemporaryDirectory(prefix='awg-update-',dir=ROOT) as folder:
        stage = Path(folder)
        phase('download',target)
        if shutil.disk_usage(ROOT).free < 96*1024*1024:
            raise ValueError('Недостаточно места в /data.')
        if releases.latest() != cached:
            raise ValueError('Релиз изменился, повторите проверку.')
        path = releases.download(stage,cached)
        phase('check',target)
        run('/bin/sh',str(path),'--extract',str(stage/'package'))
        run('/bin/sh',str(stage/'package/install.sh'),'--check',timeout=180,
            env=dict(os.environ,AWG_UPDATE_WORKER='1'))
        saved = backup(stage/'backup')
        phase('install',target)
        try:
            run('/bin/sh',str(path),timeout=480,env=dict(os.environ,AWG_UPDATE_WORKER='1'))
            if (stage/'package/updater.py').read_bytes() != (ROOT/'updater.py').read_bytes():
                raise RuntimeError('Package mismatch')
            verify_services()
        except Exception:
            phase('restore',target)
            rollback(saved)
            phase('restored',target,'Обновление не удалось. Предыдущая версия восстановлена.')
            return
        phase('done',target)


def worker(target):
    os.umask(0o077)
    with LOCK.open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            phase('error',target,'Сейчас выполняется установка или удаление панели.')
            return 1
        try:
            apply(target)
        except Exception:
            step = job().get('phase')
            note = {'download':'Не удалось проверить релиз или загрузить пакет. Проверьте доступ к GitHub и место в /data.',
                    'check':'Проверка совместимости или резервное копирование не прошли. Текущая версия сохранена.',
                    'restore':'Автовосстановление не завершено. Проверьте службы панели по SSH.'}
            phase('error',target,note.get(step,'Проверьте доступную версию ещё раз.'))
            return 1
    return 0


if __name__ == '__main__' and len(sys.argv)==3 and sys.argv[1]=='--apply':
    sys.exit(worker(sys.argv[2]))
