"""Exercise the Server setup, export and revocation forms with an ephemeral profile."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

if __name__ == '__main__':
    page = Path(__file__).with_name('test_server_dom.html').resolve().as_uri()
    browser = shutil.which('chromium') or shutil.which('google-chrome') or '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
    with tempfile.TemporaryDirectory(prefix='awg-browser-') as profile:
        probe = subprocess.run([browser, '--headless', '--disable-gpu', '--disable-background-networking',
                                '--no-first-run', '--no-default-browser-check', '--disable-sync', '--user-data-dir=' + profile,
                                '--allow-file-access-from-files', '--virtual-time-budget=60000', '--dump-dom', page],
                               capture_output=True, timeout=35)
        result = re.search(r'<output id="result">([^<]+)</output>', probe.stdout.decode())
        print(result[1] if result else 'Browser fixture failed to load')
        raise SystemExit(0 if probe.returncode == 0 and result and result[1] == 'PASS' else 1)
