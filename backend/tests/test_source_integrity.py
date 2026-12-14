import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app import coding_agent, live_preview, source_integrity as si
from app.main import _validate_generated_workspace


class SourceIntegrityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.object(coding_agent, 'PROJECTS_ROOT', Path(tmp.name)):
            self.ws = coding_agent.AgentWorkspace('build-source-check')

    def write(self, path, text):
        target = self.ws.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')

    def errors(self):
        return si.module_errors(self.ws.root, self.ws.list_files())

    def test_transitive_failure_is_reported_to_agent(self):
        self.write('frontend/src/main.tsx', 'import App from "./App";')
        self.write('frontend/src/App.tsx', 'export {default} from "./pages";')
        self.write('frontend/src/pages/index.tsx', 'const a = import("../cart");')
        errors = _validate_generated_workspace(self.ws)
        self.assertEqual(errors, ['frontend/src/pages/index.tsx imports missing module ../cart.'])
        self.write('frontend/src/cart.ts', 'import "./main.js";')
        self.assertEqual(self.errors(), [])

    def test_comments_strings_types_and_unreachable_files(self):
        self.write('src/main.tsx', """
        // import './gone.js';
        /* export * from './ignored' */
        const example = "import './missing'";
        import type {X} from './type';
        import fs from 'some-package';
        import "./yes";
        """)
        self.write('src/yes.ts', 'const x = "</test>"')
        self.write('src/old.tsx', 'import "./gone";')
        self.assertEqual(self.errors(), [])

    def test_preflight_stops_before_allocating_an_e2b_sandbox(self):
        for f in ['index.html', 'package.json', 'src/main.tsx', 'src/App.tsx']:
            self.write(f, (si._STORE / f).read_text())
        manager = live_preview.LivePreviewManager()
        with patch.object(live_preview, 'AgentWorkspace', return_value=self.ws), \
             patch.object(live_preview, 'get_persisted_launch_choice', return_value=(None, None)), \
             patch('app.sandbox_runtime.runtime_isolation_status', return_value={'e2b_configured': True}), \
             patch.object(manager, '_run_e2b_preview') as launch:
            with self.assertRaisesRegex(RuntimeError, 'src/App.tsx imports missing module'):
                manager.start(self.ws.project_id, prefer_private_browser=True)
            launch.assert_not_called()
            session = manager.get(self.ws.project_id)
            self.assertFalse(session.verified)
            self.assertEqual(session.checks['js_rendering']['status'], 'failed')

    def test_partial_storefront_can_be_recovered_once(self):
        for f in ['src/main.tsx', 'src/App.tsx', 'src/index.css']:
            self.write(f, (si._STORE / f).read_text())
        broken = 'export const bad = <Cart.Provider></Cart.Provider>;'
        self.write(si._CART, broken)
        self.assertEqual(len(self.errors()), 7)
        self.assertEqual(si.restore_storefront(self.ws), [])  # custom cart must survive
        self.assertEqual(self.ws.read_file(si._CART)['content'], broken)
        with patch.object(si, '_BROKEN_CART', hashlib.sha256(broken.encode()).hexdigest()):
            self.assertEqual(len(si.restore_storefront(self.ws)), 8)
            self.assertEqual(self.errors(), [])
            self.assertEqual(si.restore_storefront(self.ws), [])

    def test_customer_page_is_never_replaced(self):
        self.write('src/App.tsx', (si._STORE / 'src/App.tsx').read_text())
        self.write('src/pages/Home.jsx', 'export default function Home() { return "Custom"; }')
        self.write(si._CART, 'legacy')
        with patch.object(si, '_BROKEN_CART', hashlib.sha256(b'legacy').hexdigest()):
            self.assertEqual(si.restore_storefront(self.ws), [])
        self.assertEqual(len(self.ws.list_files()), 3)
