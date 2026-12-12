"""Patch the legacy combined settings asset using the same modules as installation."""
from pathlib import Path
import sys
from portal_compatibility import patch_portal
from ui_adapter import panel_modules, patch10

root = Path(sys.argv[1])
package = Path(__file__).resolve().parent
backup = root / 'backup'
updated = patch10({'settings.js': (backup / 'settings.js').read_bytes()}, panel_modules(package))
(root / 'settings.js').write_bytes(updated['settings.js'])
(root / 'frontend.js').write_bytes((backup / 'frontend.js').read_bytes())
(root / 'portal-index.html').write_bytes(patch_portal((backup / 'portal-index.html').read_bytes()))
