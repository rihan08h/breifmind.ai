"""Prevalidated project scaffolds for Phase B workspace initialization."""
from __future__ import annotations

import json
from typing import Any

from ..workspace import IsolatedWorkspace


def init_react_vite_scaffold(workspace: IsolatedWorkspace, *, title: str) -> list[str]:
    pkg: dict[str, Any] = {
        'name': workspace.build_id.lower(),
        'private': True,
        'version': '0.1.0',
        'type': 'module',
        'scripts': {
            'dev': 'vite',
            'build': 'vite build',
            'preview': 'vite preview',
        },
        'dependencies': {
            'react': '^19.0.0',
            'react-dom': '^19.0.0',
        },
        'devDependencies': {
            '@vitejs/plugin-react': '^4.3.4',
            'vite': '^6.1.0',
        },
    }
    files = {
        'package.json': json.dumps(pkg, indent=2) + '\n',
        'vite.config.js': (
            "import { defineConfig } from 'vite';\n"
            "import react from '@vitejs/plugin-react';\n"
            "export default defineConfig({ plugins: [react()] });\n"
        ),
        'index.html': (
            '<!doctype html>\n<html lang="en">\n<head>\n'
            '  <meta charset="UTF-8" />\n'
            '  <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
            f'  <title>{title}</title>\n'
            '</head>\n<body>\n'
            '  <div id="root"></div>\n'
            '  <script type="module" src="/src/main.jsx"></script>\n'
            '</body>\n</html>\n'
        ),
        'src/main.jsx': (
            "import React from 'react';\n"
            "import ReactDOM from 'react-dom/client';\n"
            "import App from './App.jsx';\n"
            "ReactDOM.createRoot(document.getElementById('root')).render(<App />);\n"
        ),
    }
    for path, content in files.items():
        workspace.write_file(path, content)
    return list(files.keys())


def init_fastapi_scaffold(workspace: IsolatedWorkspace, *, title: str) -> list[str]:
    files = {
        'backend/requirements.txt': 'fastapi>=0.115.0\nuvicorn[standard]>=0.32.0\npydantic>=2.10.0\npytest>=8.0.0\nhttpx>=0.27.0\n',
        'backend/app/__init__.py': '',
        'backend/app/main.py': (
            'from fastapi import FastAPI\n\n'
            f'app = FastAPI(title={title!r})\n\n'
            "@app.get('/health')\n"
            'def health():\n'
            "    return {'status': 'ok'}\n"
        ),
    }
    for path, content in files.items():
        workspace.write_file(path, content)
    return list(files.keys())
