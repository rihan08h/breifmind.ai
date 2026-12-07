import io
import json
import os
import sys
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from CodeFolder.delivery import package_delivery_zip
from CodeFolder.pipeline import PipelineReport
from CodeFolder.templates import init_fastapi_scaffold, init_react_vite_scaffold
from CodeFolder.workspace import IsolatedWorkspace, WorkspaceError, new_build_id
from LLM.evaluation import score_labeled_cases
from LLM.health import HealthTracker
from LLM.registry import ModelRegistry
from LLM.router import ModelRouter
from app.security import (
    SlidingWindowRateLimiter,
    create_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.system_info import collect_diagnostics_sync, get_capabilities


class LLMAndCodeFolderTests(unittest.TestCase):
    def test_llm_registry_and_router_scoring_and_circuit_breaker(self):
        with patch.dict(
            os.environ,
            {
                'GEMINI_API_KEY': 'fake-gemini-key',
                'DEEPSEEK_API_KEY': 'fake-deepseek-key',
                'DASHSCOPE_API_KEY': '',
                'MISTRAL_API_KEY': '',
                'OPENAI_API_KEY': '',
            },
            clear=False,
        ):
            reg = ModelRegistry()
            configured_ids = {m.id for m in reg.configured_models()}
            self.assertIn('gemini-primary', configured_ids)
            self.assertIn('deepseek-chat', configured_ids)
            self.assertNotIn('qwen-max', configured_ids)

            health = HealthTracker(failure_threshold=2, cooldown_seconds=60)
            router = ModelRouter(registry=reg, health=health)

            ranked = router.rank_candidates(task='backend', complexity='high')
            self.assertGreaterEqual(len(ranked), 2)
            top_before = ranked[0][0].id

            # Trip circuit breaker on the top model
            health.record_failure(top_before, '503 unavailable')
            health.record_failure(top_before, '503 unavailable')
            ranked_after = router.rank_candidates(task='backend', complexity='high')
            self.assertNotEqual(ranked_after[0][0].id, top_before)

    def test_evaluation_precision_recall_f1(self):
        res = score_labeled_cases([
            {
                'id': 'c1',
                'task': 'extraction',
                'expected': ['REQ-1', 'REQ-2'],
                'predicted': ['REQ-1', 'REQ-3'],
            }
        ])
        ext = next(m for m in res['metrics'] if m['task'] == 'extraction')
        self.assertEqual(ext['precision'], 0.5)
        self.assertEqual(ext['recall'], 0.5)
        self.assertEqual(ext['f1'], 0.5)

    def test_codefolder_workspace_isolation_scaffolds_and_zip(self):
        with TemporaryDirectory() as tmp:
            ws = IsolatedWorkspace(new_build_id(), Path(tmp))
            with self.assertRaises(WorkspaceError):
                ws.write_file('../escape.txt', 'nope')
            with self.assertRaises(WorkspaceError):
                ws.write_file('.env', 'SECRET=1')

            fe = init_react_vite_scaffold(ws, title='Demo App')
            be = init_fastapi_scaffold(ws, title='Demo API')
            self.assertIn('package.json', fe)
            self.assertIn('backend/app/main.py', be)

            report = PipelineReport(
                build_id=ws.build_id,
                status='partial',
                files=ws.list_files(),
                traceability={'REQ-1': ['src/main.jsx']},
            )
            data, filename = package_delivery_zip(ws, report)
            self.assertTrue(filename.endswith('.zip'))
            with zipfile.ZipFile(io.BytesIO(data), 'r') as zf:
                names = set(zf.namelist())
                self.assertIn('package.json', names)
                self.assertIn('backend/app/main.py', names)
                self.assertIn('BRIEFMIND_BUILD_REPORT.json', names)
                parsed = json.loads(zf.read('BRIEFMIND_BUILD_REPORT.json').decode('utf-8'))
                self.assertEqual(parsed['traceability']['REQ-1'], ['src/main.jsx'])

    def test_security_jwt_bcrypt_and_rate_limiter(self):
        pw_hash = hash_password('super-secret-pass')
        self.assertTrue(verify_password('super-secret-pass', pw_hash))
        self.assertFalse(verify_password('wrong-password', pw_hash))

        access = create_token(user_id='u1', email='pm@example.com', role='pm', token_type='access')
        decoded = decode_token(access, expected_type='access')
        self.assertEqual(decoded['sub'], 'u1')
        self.assertEqual(decoded['role'], 'pm')

        with self.assertRaises(Exception):
            decode_token(access, expected_type='refresh')

        limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60)
        self.assertTrue(limiter.allow('client-1'))
        self.assertTrue(limiter.allow('client-1'))
        self.assertFalse(limiter.allow('client-1'))

    def test_system_info_exposes_router_and_sandbox(self):
        cap = get_capabilities()
        self.assertIn('router', cap['ai'])
        diag = collect_diagnostics_sync()
        self.assertIn('router', diag)
        self.assertIn('sandbox', diag)


if __name__ == '__main__':
    unittest.main()
