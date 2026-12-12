"""Version information is advisory. Only the active UI and runtime capabilities matter."""
import re
import subprocess
import hashlib
import json
from pathlib import Path

REFERENCE_OS = '5.1.33'
REFERENCE_NETWORK = '10.6.101'
UNKNOWN = 'не определена'
ENTRY = r'react/js/[a-zA-Z0-9_-]+\.[a-zA-Z0-9_-]+\.js'


def valid_network_id(value):
    """Network 10 uses Mongo ObjectIds; Network 11 also creates UUID IDs."""
    return isinstance(value, str) and re.fullmatch(
        r'(?:[a-f0-9]{24}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})', value) is not None


def ui_context(manifest, filesystem=Path('/')):
    """Check the active entry point, so leftover old chunks cannot pass as current."""
    base = filesystem / 'usr/lib/unifi/webapps/ROOT/app-unifi'
    metadata = json.loads((base / 'manifest.json').read_text())
    index = metadata.get('uiIndex', '')
    if not re.fullmatch(ENTRY, index):
        raise ValueError('Не поддерживается точка загрузки интерфейса Network.')
    settings = next(item for item in manifest if item['source'] == 'settings.js')
    if 'react/js/' + Path(settings['target']).name not in metadata.get('prefetch', []):
        raise ValueError('Поддерживаемые файлы не относятся к активному интерфейсу Network.')
    entry = base / index
    return {'entry': index, 'sha256': hashlib.sha256(entry.read_bytes()).hexdigest()}

def release_version(value, firmware=False):
    # UniFi firmware may include a model/platform prefix, e.g. UDM.al324.v5.1.33.
    pattern = r'(?:^|\.)v?(\d+\.\d+\.\d+)(?=$|[.\-+~])' if firmware else r'^(?:\d+:)?(\d+\.\d+\.\d+)(?=$|[.\-+~])'
    match = re.search(pattern, value.strip())
    if not match:
        raise ValueError('Не удалось определить версию: ' + value[:100])
    return match.group(1)

def validate_versions(firmware, network):
    def optional(raw, os=False):
        try:
            return release_version(raw, firmware=os)
        except (ValueError, AttributeError):
            return UNKNOWN
    return optional(firmware, True), optional(network)


def version_warning(os_version, network_version):
    for actual, baseline in ((os_version, REFERENCE_OS), (network_version, REFERENCE_NETWORK)):
        if actual == UNKNOWN or tuple(map(int, actual.split('.'))) < tuple(map(int, baseline.split('.'))):
            return f'Версии вне проверенного диапазона или неизвестны. OS {os_version} / Network {network_version}.'
    return ''


def check_system():
    try:
        firmware = Path('/usr/lib/version').read_text().strip()
    except (OSError, UnicodeError):
        firmware = ''
    fallback = ''
    for package in ('unifi-native', 'unifi'):
        try:
            result = subprocess.run(['dpkg-query', '-W', '-f=${Status}\\t${Version}', package],
                                    text=True, capture_output=True, timeout=5)
        except (OSError, UnicodeError, subprocess.TimeoutExpired):
            break
        status, sep, version = result.stdout.strip().partition('\t')
        if result.returncode == 0 and sep and status == 'install ok installed' and version:
            fallback = version
            if validate_versions(firmware, version)[1] != UNKNOWN:
                break
    return validate_versions(firmware, fallback)


if __name__ == '__main__':
    os_version, network_version = check_system()
    print(version_warning(os_version,network_version) or f'OS {os_version} / Network {network_version}')
