import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from compatibility import validate_versions, ui_context, valid_network_id, version_warning, check_system, UNKNOWN


class CompatibilityTests(unittest.TestCase):
    def test_objectid_and_uuid_networks(self):
        for value in ('0123456789abcdef01234567', '990aee23-65dc-4ae2-a768-94738344b23d'):
            self.assertTrue(valid_network_id(value))
        for value in (None, 123, {}, '', '1', '../networks', 'x'*24,
                      '990aee23-65dc-4ae2-a768-94738344b23d/anything'):
            self.assertFalse(valid_network_id(value))

    def test_minimum_and_newer_versions(self):
        for firmware, network in [('UDM.al324.v5.1.33.44ce47b.260909.0025', '10.6.101-35991-1'),
                                  ('UDR7.ipq5322.v5.1.35.build', '10.6.109-36013-1'),
                                  ('UDM.v6.0.0.build', '11.0.0-1')]:
            self.assertFalse(version_warning(*validate_versions(firmware, network)))

    def test_versions_inform_but_do_not_gate(self):
        for os, network in [('5.1.32', '10.6.101'), ('5.1.33', '10.6.100'), ('unknown', None)]:
            self.assertTrue(version_warning(*validate_versions(os, network)))
        self.assertEqual(validate_versions('UDMX.v9.8.7.preview','2:14.5.0-1'),('9.8.7','14.5.0'))
        with patch('compatibility.Path.read_text',side_effect=FileNotFoundError), \
                patch('compatibility.subprocess.run',side_effect=FileNotFoundError):
            self.assertEqual(check_system(),(UNKNOWN,UNKNOWN))

    def test_local_build_info_not_needed_to_start_or_recover(self):
        here=(Path(__file__).resolve().parents[1] / 'package')
        self.assertNotIn('ExecStartPre=',(here/'install.sh').read_text())
        self.assertNotIn('check_system()', (here/'maintain.py').read_text())
        self.assertNotIn("ROOT / 'compatibility.py'",(here/'recovery.py').read_text())

    def test_context_rejects_stale_chunks_and_changes_with_runtime(self):
        with tempfile.TemporaryDirectory() as temp:
            fs = Path(temp)
            base = fs / 'usr/lib/unifi/webapps/ROOT/app-unifi'
            (base / 'react/js').mkdir(parents=True)
            metadata = {'uiIndex': 'react/js/swai.abc123.js', 'prefetch': ['react/js/settings.new.js']}
            (base / 'manifest.json').write_text(json.dumps(metadata))
            entry = base / metadata['uiIndex']; entry.write_text('runtime')
            with self.assertRaises(ValueError):
                ui_context([{'source': 'settings.js', 'target': '/settings.old.js'}], fs)
            manifest = [{'source': 'settings.js', 'target': '/settings.new.js'}]
            before = ui_context(manifest, fs)
            entry.write_text('changed runtime')
            self.assertNotEqual(before, ui_context(manifest, fs))


if __name__ == '__main__': unittest.main()
