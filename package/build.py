"""Build the installer and standalone downloader from the same console UI."""
import gzip
import hashlib
import io
from pathlib import Path
import tarfile

VERSION = '0.4.2'
root = Path(__file__).resolve().parent
out = root / 'dist'
out.mkdir(exist_ok=True)
# Only reviewed sources and dependencies belong in an installer.
FILES = """
README.md
asset_catalog.json
asset_selection.py
awg-native-panel.service
awg-native-recover.service
awg-native-recover.timer
awg-native-remote.service
bin/amneziawg-go
bin/awg
bootstrap.sh.in
build.py
cache-loader.js
compatibility.py
config_parser.py
console.sh
health.py
install.sh
licenses/dependency-licenses.tar.gz
loader.sh.in
maintain.py
panel-module.js
panel_common.py
panel_service.py
patch_ui.py
policies.js
portal_compatibility.py
prepare_install.py
qrcodegen.py
recover.sh
recovery.py
refresh.html
release_source.py
remote-widgets.js
remote.css
remote.html
remote.js
remote_access.py
remove_legacy_ha.py
route.conf
server-panel.js
server-remote.html
server-remote.js
server-view.js
server.css
server_lan.py
server_manager.py
server_mdns.py
server_native.py
server_profiles.py
server_runtime.py
service.py
settings-panel.js
source/awg-go.tar.gz
source/awg-tools.tar.gz
statistics-panel.js
telemetry.py
ui_adapter.py
unifi-devices.js
uninstall.py
uninstall.sh
updater.py
vpn-frame.js
""".split()

def archive_bytes():
    result = io.BytesIO()
    with gzip.GzipFile(fileobj=result, mode='wb', filename='', mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode='w') as archive:
            for name in FILES:
                path = root / name
                if path.resolve() != path or not path.is_file():
                    raise ValueError(f'Invalid build input: {name}')
                data = path.read_bytes()
                item = tarfile.TarInfo(name)
                item.size = len(data)
                item.mode = 0o755 if name.startswith('bin/') or name.endswith('.sh') else 0o644
                archive.addfile(item, io.BytesIO(data))
    return result.getvalue()

payload = archive_bytes()

def render(name):
    return ((root / name).read_text()
            .replace('@@RELEASE_SOURCE@@', (root / 'release_source.py').read_text())
            .replace('@@CONSOLE@@', (root / 'console.sh').read_text())
            .replace('@@VERSION@@', VERSION)
            .replace('@@PAYLOAD_SHA256@@', hashlib.sha256(payload).hexdigest()))

installer = out / f'AmneziaWG-UniFi-v{VERSION}.run'
installer.write_bytes(render('loader.sh.in').encode() + payload)
installer.chmod(0o755)
(out / f'AmneziaWG-UniFi-v{VERSION}.sha256').write_text(
    hashlib.sha256(installer.read_bytes()).hexdigest() + '  ' + installer.name + '\n')
(out / f'AmneziaWG-UniFi-v{VERSION}-source.tar.gz').write_bytes(payload)
(out / 'install.sh').write_text(render('bootstrap.sh.in'))
(out / 'install.sh').chmod(0o755)
print('Built', installer.name, installer.stat().st_size, 'bytes')
