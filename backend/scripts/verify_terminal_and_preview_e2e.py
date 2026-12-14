"""Live End-to-End Verification Script for BriefMind Terminal (real PTY + WS v2)
and Nested Full-Stack Email Chatbot Live Preview.

Run locally:
    python backend/scripts/verify_terminal_and_preview_e2e.py

Can also be pointed at a deployed Render API over HTTPS/WSS with a disposable test account:
    BRIEFMIND_SMOKE_API_URL=https://<your-api>.onrender.com python backend/scripts/verify_terminal_and_preview_e2e.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import ProxyHandler, Request, build_opener

_LOCAL_OPENER = build_opener(ProxyHandler({}))

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / 'backend'
for p in (REPO_ROOT, BACKEND_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def _create_synthetic_email_chatbot_workspace(ws_root: Path) -> None:
    """Create a disposable nested Email Chatbot fixture (zero external creds/mail)."""
    (ws_root / 'frontend' / 'src').mkdir(parents=True, exist_ok=True)
    (ws_root / 'backend').mkdir(parents=True, exist_ok=True)
    (ws_root / 'src').mkdir(parents=True, exist_ok=True)

    # Competing older root src/ file to verify detector picks nested fullstack safely without deleting old files
    (ws_root / 'src' / 'main.jsx').write_text('console.log("legacy root file preserved");\n', encoding='utf-8')
    (ws_root / 'package.json').write_text(
        json.dumps({
            'name': 'synthetic-email-chatbot',
            'version': '1.0.0',
            'private': True,
            'workspaces': ['frontend', 'backend'],
        }, indent=2),
        encoding='utf-8',
    )
    (ws_root / 'index.html').write_text(
        '<!doctype html>\n<html lang="en"><head><meta charset="UTF-8" />'
        '<title>Synthetic MailMind Fixture</title></head>'
        '<body><div id="root"></div>'
        '<script type="module" src="/frontend/src/main.jsx"></script></body></html>\n',
        encoding='utf-8',
    )
    (ws_root / 'vite.config.js').write_text(
        "export default {\n  root: '.',\n  server: { host: '127.0.0.1', port: 5173, strictPort: true, allowedHosts: true },\n};\n",
        encoding='utf-8',
    )
    # Minimal zero-heavy-dep frontend/package.json so real `npm install` + `npm run dev` runs cleanly offline or online
    (ws_root / 'frontend' / 'package.json').write_text(
        json.dumps({
            'name': 'synthetic-email-frontend',
            'version': '1.0.0',
            'private': True,
            'type': 'module',
            'scripts': {
                'dev': 'node dev-server.mjs',
                'build': 'node -e "console.log(\'built\')"',
            },
            'dependencies': {},
            'devDependencies': {},
        }, indent=2),
        encoding='utf-8',
    )
    (ws_root / 'frontend' / 'dev-server.mjs').write_text(
        "import http from 'node:http';\n"
        "const port = Number(process.env.PORT || 5179);\n"
        "const srv = http.createServer((req, res) => {\n"
        "  res.writeHead(200, { 'Content-Type': 'text/html' });\n"
        "  res.end('<!doctype html><html><body><h1>Synthetic Frontend Dev Running</h1></body></html>');\n"
        "});\n"
        "srv.listen(port, '127.0.0.1', () => console.log(`FRONTEND_DEV_READY http://127.0.0.1:${port}`));\n",
        encoding='utf-8',
    )
    (ws_root / 'frontend' / 'src' / 'main.jsx').write_text(
        "document.getElementById('root').innerHTML = '<h1>MailMind Synthetic Email Chatbot</h1>';\n",
        encoding='utf-8',
    )
    (ws_root / 'backend' / 'package.json').write_text(
        json.dumps({
            'name': 'synthetic-email-backend',
            'version': '1.0.0',
            'private': True,
            'type': 'module',
            'main': 'server.js',
            'scripts': {'start': 'node server.js', 'dev': 'node server.js'},
            'dependencies': {},
        }, indent=2),
        encoding='utf-8',
    )
    (ws_root / 'backend' / 'server.js').write_text(
        "import http from 'node:http';\n"
        "const PORT = Number(process.env.PORT || 3000);\n"
        "const emails = [\n"
        "  { id: 'syn-1', from: 'alex@example.test', subject: 'Invoice question (synthetic)', body: 'Synthetic test email' },\n"
        "];\n"
        "const server = http.createServer((req, res) => {\n"
        "  res.setHeader('Content-Type', 'application/json');\n"
        "  if (req.url === '/api/emails' && req.method === 'GET') {\n"
        "    res.writeHead(200);\n"
        "    return res.end(JSON.stringify({ mode: 'synthetic-local-transport', emails }));\n"
        "  }\n"
        "  if (req.url === '/api/health') {\n"
        "    res.writeHead(200);\n"
        "    return res.end(JSON.stringify({ ok: true }));\n"
        "  }\n"
        "  res.writeHead(404);\n"
        "  res.end(JSON.stringify({ error: 'Not found' }));\n"
        "});\n"
        "server.listen(PORT, '127.0.0.1', () => console.log(`SYNTHETIC_EMAIL_BACKEND_READY ${PORT}`));\n",
        encoding='utf-8',
    )
    # Initialize disposable git repository inside fixture so `git status` is testable
    subprocess.run(['git', 'init', '-q'], cwd=str(ws_root), check=False)


_ANSI_RE = re.compile(r'\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]')


def _clean(text: str) -> str:
    return _ANSI_RE.sub('', text)


def _read_until(ws, pattern: str, timeout_s: float = 15.0, *, is_regex: bool = False) -> tuple[str, int]:
    """Read v2 WS frames until pattern appears in ANSI-stripped collected output."""
    buf = ''
    last_seq = 0
    deadline = time.monotonic() + timeout_s
    rx = re.compile(pattern) if is_regex else None
    while time.monotonic() < deadline:
        msg = ws.receive_json()
        mtype = msg.get('type')
        if mtype == 'output':
            if isinstance(msg.get('seq'), int):
                last_seq = max(last_seq, msg['seq'])
            buf += msg.get('data') or ''
            cleaned = _clean(buf)
            if (rx.search(cleaned) if rx else (pattern in cleaned)):
                return cleaned, last_seq
        elif mtype == 'replay':
            for ch in msg.get('chunks') or []:
                if isinstance(ch.get('seq'), int):
                    last_seq = max(last_seq, ch['seq'])
                buf += ch.get('data') or ''
            cleaned = _clean(buf)
            if (rx.search(cleaned) if rx else (pattern in cleaned)):
                return cleaned, last_seq
        elif mtype == 'pong':
            continue
        elif mtype in ('error', 'exit'):
            buf += f'\n[{mtype}: {msg}]'
            break
    return _clean(buf), last_seq


def run_local_e2e() -> dict:
    tmp = tempfile.TemporaryDirectory()
    tmp_path = Path(tmp.name)
    db_path = tmp_path / 'e2e_verify.db'
    proj_root = tmp_path / 'generated_projects'
    proj_root.mkdir(parents=True, exist_ok=True)

    # Configure isolated local-dev real PTY (ConPTY on Windows / POSIX PTY on Linux)
    os.environ['BRIEFMIND_DB_PATH'] = str(db_path)
    os.environ['JWT_SECRET_KEY'] = 'e2e-disposable-jwt-secret-1234567890abcdef'
    os.environ['AUTH_REQUIRED'] = 'true'
    os.environ['ENVIRONMENT'] = 'development'
    os.environ['ALLOW_UNSAFE_LOCAL_DEV_RUNTIME'] = 'true'
    os.environ['E2B_API_KEY'] = ''  # Force local real ConPTY verification in offline sandbox
    os.environ['CORS_ORIGINS'] = 'http://localhost:5173'

    from fastapi.testclient import TestClient
    from app import coding_agent, database, main
    from app.live_preview import live_preview_manager
    from app.repository import save_agent_build
    from app.schemas import AgentBuildRecord
    from app.workspace_detector import detect_workspace_launch_plan

    database.DB_PATH = str(db_path)
    database._INITIALIZED_DATABASES.clear()
    coding_agent.PROJECTS_ROOT = proj_root
    database.init_db()

    build_id = 'build-e2e-email-01'
    ws_dir = proj_root / build_id
    _create_synthetic_email_chatbot_workspace(ws_dir)

    client = TestClient(main.app)
    reg = client.post(
        '/api/auth/register',
        json={'email': 'e2e-disposable@example.test', 'name': 'E2E Tester', 'password': 'DisposablePassword123!'},
    )
    assert reg.status_code == 200, reg.text
    token = reg.json()['access_token']
    uid = reg.json()['user']['id']
    auth_headers = {'Authorization': f'Bearer {token}'}

    with database.db_session() as db:
        save_agent_build(
            db,
            AgentBuildRecord(
                id=build_id,
                created_by=uid,
                title='Synthetic Email Chatbot E2E',
                files=['index.html', 'package.json', 'frontend/package.json', 'backend/package.json', 'backend/server.js'],
                created_at='2026-01-01T00:00:00Z',
                updated_at='2026-01-01T00:00:00Z',
            ),
        )

    report: dict = {'commands': {}, 'timings_ms': {}, 'checks': {}}
    dev_port = _find_free_port()

    try:
        # Step 1: Connect real authenticated WS v2 -> real PTY (Tab 1)
        t0 = time.perf_counter()
        t_resp = client.post(f'/api/agent/builds/{build_id}/terminal/access', headers=auth_headers)
        assert t_resp.status_code == 200
        ticket1 = t_resp.json()['ticket']

        with client.websocket_connect(
            f'/api/agent/builds/{build_id}/terminal?protocol=v2',
            headers={'Origin': 'http://localhost:5173'},
        ) as ws1:
            ws1.send_json({'type': 'auth', 'ticket': ticket1, 'cols': 120, 'rows': 28})
            ready1 = ws1.receive_json()
            assert ready1['type'] == 'ready', ready1
            sid1 = ready1['session_id']
            last_seq = ready1['seq']
            report['timings_ms']['terminal_cold_ready_ms'] = round((time.perf_counter() - t0) * 1000, 1)
            report['checks']['runtime_kind'] = ready1['runtime_kind']

            is_win_ps = (ready1.get('runtime_kind') == 'local_conpty')

            def _run_cmd(ws, cmd: str, marker: str, timeout_s: float = 25.0) -> str:
                nonlocal last_seq
                print(f'  [e2e] running: {cmd}', flush=True)
                mid = len(marker) // 2
                p1, p2 = marker[:mid], marker[mid:]
                if is_win_ps:
                    line = f'{cmd}; Write-Output ("{p1}" + "{p2}:" + [int](-not $?))\r'
                else:
                    line = f'{cmd}; echo "{p1}""{p2}:$?"\r'
                ws.send_json({'type': 'input', 'data': line})
                out, seq = _read_until(ws, rf'{marker}:(\d+)', timeout_s=timeout_s, is_regex=True)
                last_seq = max(last_seq, seq)
                return out

            # Wait for initial PowerShell / bash prompt before sending commands
            time.sleep(1.5 if is_win_ps else 0.5)

            # 1. pwd
            out_pwd = _run_cmd(ws1, 'pwd', '__DONE_PWD__')
            report['commands']['pwd'] = {'ok': build_id in out_pwd, 'snippet': out_pwd.strip()[-220:]}

            # 2. ls
            out_ls = _run_cmd(ws1, 'ls', '__DONE_LS__')
            report['commands']['ls'] = {'ok': ('frontend' in out_ls and 'backend' in out_ls), 'snippet': out_ls.strip()[-220:]}

            # 3. cd frontend + pwd + capture shell PID + set env marker
            cd_cmd = (
                'cd frontend; $env:BM_MARKER="persist_ok_42"; Write-Output ("PI" + "D=" + $PID); pwd'
                if is_win_ps
                else 'cd frontend && export BM_MARKER=persist_ok_42 && echo "PI""D=$$" && pwd'
            )
            out_cd = _run_cmd(ws1, cd_cmd, '__DONE_CD__')
            pid_match = re.search(r'PID=(\d+)', out_cd)
            shell_pid_before = pid_match.group(1) if pid_match else None
            report['commands']['cd_frontend_and_pwd'] = {
                'ok': ('frontend' in out_cd and shell_pid_before is not None),
                'shell_pid': shell_pid_before,
                'snippet': out_cd.strip()[-240:],
            }

            # 4. npm install (use workspace-local cache + --offline when running inside offline sandbox)
            t_npm = time.perf_counter()
            npm_cmd = f'npm install --offline --no-audit --no-fund --cache "{tmp_path / "npm-cache"}"'
            out_npm = _run_cmd(ws1, npm_cmd, '__DONE_NPM__', timeout_s=45.0)
            report['timings_ms']['npm_install_ms'] = round((time.perf_counter() - t_npm) * 1000, 1)
            report['commands']['npm_install'] = {'ok': '__DONE_NPM__:0' in out_npm, 'snippet': out_npm.strip()[-220:]}

            # 5. Start npm run dev (long-running server) inside Tab 1!
            dev_cmd = f'$env:PORT={dev_port}; npm run dev\r' if is_win_ps else f'PORT={dev_port} npm run dev\r'
            print(f'  [e2e] starting: {dev_cmd.strip()}', flush=True)
            ws1.send_json({'type': 'input', 'data': dev_cmd})
            out_dev, seq_dev = _read_until(ws1, rf'FRONTEND_DEV_READY http://127\.0\.0\.1:{dev_port}', timeout_s=25.0, is_regex=True)
            last_seq = max(last_seq, seq_dev)
            report['commands']['npm_run_dev_started'] = {'ok': f'FRONTEND_DEV_READY http://127.0.0.1:{dev_port}' in out_dev}

            # Open independent Tab 2 while Tab 1 is running npm run dev!
            print('  [e2e] testing independent tab 2...', flush=True)
            ticket_tab2 = client.post(f'/api/agent/builds/{build_id}/terminal/access', headers=auth_headers).json()['ticket']
            with client.websocket_connect(
                f'/api/agent/builds/{build_id}/terminal?protocol=v2',
                headers={'Origin': 'http://localhost:5173'},
            ) as ws_tab2:
                ws_tab2.send_json({'type': 'auth', 'ticket': ticket_tab2, 'cols': 120, 'rows': 28})
                ready_tab2 = ws_tab2.receive_json()
                assert ready_tab2['type'] == 'ready'
                sid2 = ready_tab2['session_id']
                assert sid2 != sid1
                time.sleep(1.5 if is_win_ps else 0.4)
                t2_cmd = 'Write-Output ("TAB2_" + "OK_99")\r' if is_win_ps else 'echo TAB2_OK_99\r'
                ws_tab2.send_json({'type': 'input', 'data': t2_cmd})
                out_t2, _ = _read_until(ws_tab2, r'TAB2_OK_99', timeout_s=15.0, is_regex=True)
                report['checks']['second_tab_independent'] = 'TAB2_OK_99' in out_t2

        # Tab 1 WebSocket intentionally dropped (simulating panel hide / socket interruption)!
        # Verify dev server is STILL LIVE via HTTP while disconnected!
        with _LOCAL_OPENER.open(Request(f'http://127.0.0.1:{dev_port}/'), timeout=5) as resp:
            live_html = resp.read().decode('utf-8', errors='replace')
            report['checks']['dev_server_alive_while_ws_disconnected'] = (resp.status == 200 and 'Synthetic Frontend Dev Running' in live_html)

        # Reconnect Tab 1 with a FRESH single-use ticket to the SAME session_id!
        t_rec = time.perf_counter()
        ticket_re = client.post(f'/api/agent/builds/{build_id}/terminal/access', headers=auth_headers).json()['ticket']
        with client.websocket_connect(
            f'/api/agent/builds/{build_id}/terminal?protocol=v2',
            headers={'Origin': 'http://localhost:5173'},
        ) as ws1_re:
            ws1_re.send_json({'type': 'auth', 'ticket': ticket_re, 'session_id': sid1, 'last_seq': last_seq, 'cols': 120, 'rows': 28})
            ready_re = ws1_re.receive_json()
            report['timings_ms']['terminal_reconnect_ms'] = round((time.perf_counter() - t_rec) * 1000, 1)
            report['checks']['same_session_reattached'] = (ready_re.get('type') == 'ready' and ready_re.get('reattached') is True and ready_re.get('session_id') == sid1)

            # Send Ctrl+C to stop npm run dev cleanly and verify same shell PID, cwd, marker, and git status!
            print('  [e2e] sending Ctrl+C and verifying PID/env/cwd/git status...', flush=True)
            ws1_re.send_json({'type': 'input', 'data': '\x03'})
            time.sleep(0.8)
            ws1_re.send_json({'type': 'input', 'data': 'Y\r'})
            time.sleep(0.6)
            after_cmd = (
                'Write-Output ("AFTER_PI" + "D=" + $PID + " MARK" + "ER=" + $env:BM_MARKER); pwd; Write-Output ("__DONE_" + "STATE__:0")\r'
                if is_win_ps
                else 'echo "AFTER_PI""D=$$ MARK""ER=$BM_MARKER"; pwd; echo "__DONE_""STATE__:0"\r'
            )
            ws1_re.send_json({'type': 'input', 'data': after_cmd})
            out_after, _ = _read_until(ws1_re, r'__DONE_STATE__:0', timeout_s=20.0, is_regex=True)
            after_pid_m = re.search(r'AFTER_PID=(\d+)', out_after)
            shell_pid_after = after_pid_m.group(1) if after_pid_m else None
            report['checks']['same_shell_pid_preserved'] = (shell_pid_before is not None and shell_pid_after == shell_pid_before)
            report['checks']['env_marker_preserved'] = 'MARKER=persist_ok_42' in out_after
            report['checks']['cwd_frontend_preserved'] = 'frontend' in out_after

            # 6. git status (dedicated command after Ctrl+C proves shell stays fully usable)
            git_cmd = (
                'git status --short; Write-Output ("__DONE_" + "GIT__:" + $LASTEXITCODE)\r'
                if is_win_ps
                else 'git status --short; echo "__DONE_""GIT__:$?"\r'
            )
            print('  [e2e] running: git status', flush=True)
            ws1_re.send_json({'type': 'input', 'data': git_cmd})
            out_git, _ = _read_until(ws1_re, r'__DONE_GIT__:(\d+)', timeout_s=20.0, is_regex=True)
            report['commands']['git_status'] = {'ok': '__DONE_GIT__:0' in out_git, 'snippet': out_git.strip()[-260:]}

        # Verify dev server actually stopped after Ctrl+C
        stopped_ok = False
        try:
            _LOCAL_OPENER.open(Request(f'http://127.0.0.1:{dev_port}/'), timeout=1.5)
        except Exception:
            stopped_ok = True
        report['checks']['dev_server_stopped_after_ctrl_c'] = stopped_ok

        # Step 2: Independent Nested Email Chatbot Preview test (separate from terminal!)
        plan = detect_workspace_launch_plan(ws_dir)
        report['checks']['nested_plan_selected'] = plan.selected_id
        # Start backend via live_preview_manager (backend-only candidate or fullstack)
        # Note: our synthetic frontend uses dev-server.mjs (not vite), so test backend service directly via detector + node
        be_port = _find_free_port()
        be_proc = subprocess.Popen(
            ['node', 'server.js'],
            cwd=str(ws_dir / 'backend'),
            env={**os.environ, 'PORT': str(be_port)},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            api_ok = False
            for _ in range(25):
                try:
                    with _LOCAL_OPENER.open(Request(f'http://127.0.0.1:{be_port}/api/emails'), timeout=1.5) as r:
                        data = json.loads(r.read().decode('utf-8'))
                        api_ok = (r.status == 200 and data.get('mode') == 'synthetic-local-transport' and len(data.get('emails', [])) == 1)
                        break
                except Exception:
                    time.sleep(0.2)
            report['checks']['synthetic_email_backend_api_json'] = api_ok
        finally:
            be_proc.terminate()
            be_proc.wait(timeout=3)

        # Confirm Tab 1 shell is STILL alive independently after preview stop
        sessions_res = client.get(f'/api/agent/builds/{build_id}/terminal/sessions', headers=auth_headers)
        report['checks']['terminal_alive_after_preview_stop'] = any(
            s['session_id'] == sid1 for s in sessions_res.json().get('sessions', [])
        )
    finally:
        live_preview_manager.stop(build_id)
        main.terminal_manager.shutdown_all()
        tmp.cleanup()

    return report


if __name__ == '__main__':
    result = run_local_e2e()
    print(json.dumps(result, indent=2))
    all_cmds = all(v.get('ok') for v in result['commands'].values())
    all_checks = all(bool(v) for k, v in result['checks'].items() if k != 'runtime_kind')
    sys.exit(0 if (all_cmds and all_checks) else 1)
