"""Build and smoke-test the BriefMind Private Browser E2B template (Playwright + Chromium).

Uses the installed `e2b` Python SDK (`Template.build`) directly — no local Docker required.
Preinstalls `playwright-core` + Chromium + Debian/Ubuntu shared libraries under
`/opt/briefmind-browser` and `/opt/ms-playwright` with 2 GB RAM / 2 vCPUs so production
Render Private Browser previews start in seconds without cold installs.

Usage:
    cd backend
    python scripts/build_e2b_preview_template.py
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(BACKEND_ROOT / '.env', override=False)


def main() -> int:
    api_key = (os.getenv('E2B_API_KEY') or '').strip()
    if not api_key:
        print('ERROR: E2B_API_KEY is not set in backend/.env or environment.', file=sys.stderr)
        return 1

    from e2b import Sandbox, Template, default_build_logger

    template_name = (os.getenv('BRIEFMIND_E2B_TEMPLATE_NAME') or 'briefmind-preview-chromium').strip()
    cpu_count = int(os.getenv('BRIEFMIND_E2B_TEMPLATE_CPU', '2'))
    memory_mb = int(os.getenv('BRIEFMIND_E2B_TEMPLATE_RAM_MB', '2048'))

    print(f'Building E2B Private Browser template "{template_name}" ({cpu_count} vCPU, {memory_mb} MB RAM)...', flush=True)

    template = (
        Template()
        .from_base_image()
        .set_envs({
            'PLAYWRIGHT_BROWSERS_PATH': '/opt/ms-playwright',
            'NODE_PATH': '/opt/briefmind-browser/node_modules',
        })
        .run_cmd(
            [
                'mkdir -p /opt/briefmind-browser /opt/ms-playwright /home/user/workspace',
                'cd /opt/briefmind-browser && npm init -y >/dev/null 2>&1 && npm install --no-audit --no-fund playwright-core',
                'PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright /opt/briefmind-browser/node_modules/.bin/playwright-core install chromium',
                'PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright /opt/briefmind-browser/node_modules/.bin/playwright-core install-deps chromium',
                'chmod -R a+rX /opt/briefmind-browser /opt/ms-playwright',
                'chown -R user:user /home/user/workspace || true',
            ],
            user='root',
        )
    )

    build_info = Template.build(
        template,
        name=template_name,
        cpu_count=cpu_count,
        memory_mb=memory_mb,
        on_build_logs=default_build_logger(),
    )

    template_id = build_info.template_id
    print(f'\nTemplate built successfully! template_id={template_id} name={template_name}', flush=True)

    # Immediately smoke-test Chromium launch inside the newly built template
    print('Running live Chromium smoke test in newly built template...', flush=True)
    sbx = Sandbox.create(template=template_id, timeout=180)
    try:
        smoke_js = (
            "const { chromium } = require('/opt/briefmind-browser/node_modules/playwright-core');"
            "(async () => {"
            "  const b = await chromium.launch({ headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage'] });"
            "  const p = await b.newPage({ viewport: { width: 1280, height: 800 } });"
            "  await p.setContent('<html><body><h1>BriefMind Private Browser OK</h1></body></html>');"
            "  const txt = await p.locator('h1').innerText();"
            "  const shot = await p.screenshot({ type: 'jpeg', quality: 70 });"
            "  await b.close();"
            "  console.log(JSON.stringify({ ok: true, text: txt, jpegBytes: shot.length }));"
            "})().catch(e => { console.error(e); process.exit(1); });"
        )
        res = sbx.commands.run(
            f"PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright node -e \"{smoke_js}\"",
            timeout=60,
        )
        print('Smoke test output:', (res.stdout or '').strip(), flush=True)
    finally:
        sbx.kill()

    print('\n=== NEXT STEP FOR RENDER PRODUCTION ===')
    print(f'Set this environment variable on your Render backend service (briefmind-api):')
    print(f'  E2B_PREVIEW_TEMPLATE_ID={template_id}')
    print('Then redeploy/restart briefmind-api and click Start Preview on https://bridgemind-ai.onrender.com!')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
