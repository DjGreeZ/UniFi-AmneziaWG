"""Verify Client and Server routes against saved, unmodified UniFi assets."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parents[1]
WORK = Path(os.environ.get("AWG_TEST_FIXTURES", HERE / "fixtures"))
PACKAGE = HERE / 'package'
sys.path.insert(0, str(PACKAGE))
import ui_adapter as ui


class ServerRoutes(unittest.TestCase):
    def test_shared_panel_controls_chart_and_footer(self):
        client, _, stats, server, _ = ui.panel_modules(PACKAGE)
        self.assertIn("h(PanelFooter,{", client)
        self.assertIn("h(Footer,{", server)
        self.assertIn("h(PanelToolbar,", client)
        self.assertIn("h(Toolbar,", server)
        self.assertIn("h(PanelTabs,", client)
        self.assertIn("h(Tabs,", server)
        self.assertIn("h(PanelEvents,", client)
        self.assertIn("h(Events,", server)
        self.assertIn("h(Throughput,", stats)
        self.assertIn("h(Throughput,", server)
        self.assertIn("panelTheme(themeName)", server)
        def footer(file):
            return re.search(r'<footer>.*?</footer>', (PACKAGE / file).read_text(), re.S)[0]
        self.assertEqual(footer('remote.html'), footer('server-remote.html'))
        version = re.search(r"VERSION = '([\d.]+)'", (PACKAGE / 'build.py').read_text())[1]
        for label in ('Тестовая версия '+version+' · IPv4', 'Developed by Roman Tselischev', 'https://vk.com/greez'):
            self.assertIn(label, client)
            self.assertIn(label, footer('remote.html'))

    def verify_scripts(self, output):
        router = output['settings.js']
        self.assertEqual(router.count(b'790004(e,t,i){'), 1)
        self.assertEqual(router.count(b'790001(e,t,i){'), 1)
        self.assertNotIn(b'@@SERVER_CSS@@', router)
        for data in output.values():
            subprocess.run(['node', '--check'], input=data, capture_output=True, check=True)

    @unittest.skipUnless(WORK.is_dir(), "Set AWG_TEST_FIXTURES to the local UI fixtures")
    def test_network_10(self):
        legacy = [next((WORK/'native/research').glob('settings.*.js')),
                  WORK/'native-10.6.109/patch-test/backup/settings.js']
        for path in legacy:
            with self.subTest(path=path):
                out = ui.patch10({'settings.js': path.read_bytes()}, ui.panel_modules(PACKAGE))
                self.assertIn(b'id:"amnezia",path:"amnezia",component:i(790001).A', out['settings.js'])
                self.assertIn(b'id:"amnezia-server",path:"amnezia-server",component:i(790004).A', out['settings.js'])
                for section in (b'server', b'client', b'siteToSite', b'amnezia', b'amnezia-server'):
                    self.assertIn(b'connector:"'+section+b'"===t?', out['settings.js'])
                self.assertNotIn(b'790005(e,t,i){', out['settings.js'])
                self.verify_scripts(out)

    @unittest.skipUnless(WORK.is_dir(), "Set AWG_TEST_FIXTURES to the local UI fixtures")
    def test_network_11(self):
        vendors = [WORK/'update-6.0.17/fixture11'/ui.BASE.lstrip('/'), WORK/'network-11.1.47/vendor',
                   WORK/'release-0.3.6/vendor-11.1.61']
        for vendor in vendors:
            with self.subTest(vendor=vendor):
                meta = json.loads((vendor/'manifest.json').read_text())
                names = {'settings.js':'settings', 'vpn-layout.js':'settings-vpn-layout', 'vpn-client.js':'settings-vpn-client'}
                originals = {k: (vendor/next(p for p in meta['prefetch'] if p.startswith('react/js/'+name+'.'))).read_bytes()
                             for k, name in names.items()}
                files = ui.active_bundle_files(vendor, meta)
                out = ui.patch11(originals, ui.panel_modules(PACKAGE), files)
                for route in [b'/vpn/amnezia"', b'/vpn/amnezia-server"']:
                    self.assertIn(route, out['settings.js'])
                    self.assertIn(route, out['vpn-layout.js'])
                self.assertIn(b'["server","client","siteToSite","amnezia","amnezia-server"]',out['vpn-layout.js'])
                self.assertIn(b'.jsxs)(AwgVpnFrame,{layout:',out['vpn-layout.js'])
                self.assertEqual(out['vpn-layout.js'].count(b'790005(e,t,i){'),1)
                self.assertNotIn(b'790005(e,t,i){',out['settings.js'])
                self.verify_scripts(out)
                if '11.1.61' in vendor.name:
                    import unittest.mock as mock
                    index = ui.module_index(files)
                    for key in ui.PRESENTATION:
                        for catalog in (ui.BINDINGS11_1,ui.BINDINGS11_1_LATE):
                            if key in catalog:
                                n=catalog[key][0]
                                if n in index:
                                    index[n]=('/* changed exports */',*index[n][1:])
                    real=ui.module_index
                    with mock.patch.object(ui,'module_index',side_effect=lambda f:index if f is files else real(f)):
                        fallback=ui.patch11({k:v for k,v in originals.items() if k!='vpn-client.js'},ui.panel_modules(PACKAGE),files)
                        self.assertIn(b'const LiveChart=SimpleChart;',fallback['settings.js'])
                        self.assertNotIn('vpn-client.js',fallback)
                        self.verify_scripts(fallback)
                        index.pop(ui.BINDINGS11_1[553732][0])
                        with self.assertRaisesRegex(ValueError,'компонент'):
                            ui.patch11(originals,ui.panel_modules(PACKAGE),files)

    def test_reject_vendor_module_collision_and_changed_route(self):
        with self.assertRaisesRegex(ValueError, 'уже занят'):
            ui.available_module_ids({790004: ('vendor', 'other.js', 'r')})
        with self.assertRaisesRegex(ValueError, 'уже занят'):
            ui.available_module_ids({790005: ('vendor', 'layout.js', 'r')})
        with self.assertRaisesRegex(ValueError, 'структура'):
            ui.patch10({'settings.js': b'changed route'}, ui.panel_modules(PACKAGE))


if __name__ == '__main__':
    unittest.main()
