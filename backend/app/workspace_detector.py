"""Centralized workspace detector, validator, deterministic repairer, and launch planner.

Shared as the single source of truth by:
- Autonomous application generation
- Generated-file validation
- Terminal startup hints & Run buttons
- Start Preview / Restart Preview (E2B proxy, E2B Private Browser, Docker, local-dev opt-in)
- Runtime health verification & automated repair loops

Design guarantees:
- Validates actual HTML entry points, referenced scripts/assets, React mount targets,
  discovered backend HTTP routes, lockfile consistency, and package manifests.
- Never declares a nested frontend valid merely because frontend/package.json exists.
- Never deletes competing legacy roots; preserves existing files and supports
  revision-scoped persisted candidate selection when multiple viable roots conflict.
- Caches validated launch plans by (workspace_root, revision_hash, choice) to avoid
  repeated disk scans during status polling and interactive starts.
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
import threading
from typing import Any, Optional

EXCLUDED_DIRS = frozenset({
    '.git',
    '.venv',
    'venv',
    'node_modules',
    '__pycache__',
    'dist',
    'build',
    '.next',
    '.cache',
})

_NODE_BUILTINS = frozenset({
    'assert', 'async_hooks', 'buffer', 'child_process', 'cluster', 'console',
    'constants', 'crypto', 'dgram', 'diagnostics_channel', 'dns', 'domain',
    'events', 'fs', 'http', 'http2', 'https', 'inspector', 'module', 'net',
    'os', 'path', 'perf_hooks', 'process', 'punycode', 'querystring',
    'readline', 'repl', 'stream', 'string_decoder', 'sys', 'test', 'timers',
    'tls', 'trace_events', 'tty', 'url', 'util', 'v8', 'vm', 'wasi',
    'worker_threads', 'zlib',
})

_NATIVE_BLOCKLIST = frozenset({
    'sqlite3', 'better-sqlite3', 'bcrypt', 'canvas', 'sharp', 'node-sass',
})

_IMPORT_RE = re.compile(
    r"""(?:(?:import|export)\s+(?:type\s+)?(?:[\s\S]{1,400}?\s+from\s+)?|require\s*\(\s*)['"]([^'"\s]+)['"]""",
    re.MULTILINE,
)
_SCRIPT_SRC_RE = re.compile(
    r"""<script[^>]+src\s*=\s*['"]([^'"]+)['"]""",
    re.IGNORECASE,
)
_LINK_HREF_RE = re.compile(
    r"""<link[^>]+href\s*=\s*['"]([^'"]+)['"]""",
    re.IGNORECASE,
)
_TITLE_RE = re.compile(r'<title[^>]*>(.*?)</title>', re.IGNORECASE | re.DOTALL)
_MOUNT_ID_RE = re.compile(
    r"""(?:getElementById\s*\(\s*['"]([A-Za-z0-9_-]+)['"]\s*\)|querySelector\s*\(\s*['"]#([A-Za-z0-9_-]+)['"]\s*\))"""
)
_EXPRESS_GET_ROUTE_RE = re.compile(
    r"""\b(?:app|router)\.get\s*\(\s*['"](/[^'"\s*]*)['"]""",
    re.MULTILINE,
)
_FASTAPI_GET_ROUTE_RE = re.compile(
    r"""@\s*(?:app|router)\.get\s*\(\s*['"](/[^'"\s*]*)['"]""",
    re.MULTILINE,
)
_FLASK_ROUTE_RE = re.compile(
    r"""@\s*(?:app|bp)\.route\s*\(\s*['"](/[^'"\s*]*)['"]""",
    re.MULTILINE,
)
_RECURSIVE_INSTALL_RE = re.compile(r'\b(?:npm|pnpm|yarn)\s+(?:i|install|ci)\b', re.IGNORECASE)

_PLAN_CACHE_LOCK = threading.Lock()
_PLAN_CACHE: OrderedDict[tuple[str, str, str, str], 'WorkspaceLaunchPlan'] = OrderedDict()
_PLAN_CACHE_MAX = 256


@dataclass
class ServicePlan:
    role: str  # 'frontend' | 'backend' | 'static'
    kind: str  # 'vite-hmr' | 'vite-preview' | 'nextjs' | 'node-server' | 'python-web' | 'static-http'
    cwd_rel: str  # '.' | 'frontend' | 'backend' | ...
    package_manager: str = 'npm'
    install_dirs: list[str] = field(default_factory=list)
    install_command: Optional[str] = None
    build_command: Optional[str] = None
    start_command: Optional[str] = None
    env_vars: dict[str, str] = field(default_factory=dict)
    script: Optional[str] = None
    entrypoint: Optional[str] = None
    default_port: int = 5173
    html_entry: Optional[str] = None
    entry_script_rel: Optional[str] = None
    mount_element_id: str = 'root'
    needs_html_repair: bool = False
    vite_root_rel: Optional[str] = None
    vite_config_rel: Optional[str] = None
    api_proxy_target_role: Optional[str] = None
    health_paths: list[str] = field(default_factory=lambda: ['/'])


@dataclass
class LaunchCandidate:
    id: str
    label: str
    kind: str  # 'nested-fullstack' | 'frontend-vite' | 'root-vite' | 'nextjs' | 'node-server' | 'python-web' | 'static-http'
    root_rel: str
    description: str
    priority: int
    services: list[ServicePlan]
    warnings: list[str] = field(default_factory=list)
    missing_packages: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            'id': self.id,
            'label': self.label,
            'kind': self.kind,
            'root_rel': self.root_rel,
            'description': self.description,
            'priority': self.priority,
            'services': [asdict(svc) for svc in self.services],
            'warnings': list(self.warnings),
            'missing_packages': {k: list(v) for k, v in self.missing_packages.items()},
        }


@dataclass
class WorkspaceLaunchPlan:
    revision_hash: str
    selected_id: Optional[str]
    selected: Optional[LaunchCandidate]
    candidates: list[LaunchCandidate]
    conflict: bool
    conflict_reason: Optional[str]
    persisted_choice: Optional[str]
    validation_errors: list[str] = field(default_factory=list)
    validation_warnings: list[str] = field(default_factory=list)
    execution_plan: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            'revision_hash': self.revision_hash,
            'selected_id': self.selected_id,
            'selected': self.selected.to_dict() if self.selected else None,
            'candidates': [c.to_dict() for c in self.candidates],
            'conflict': self.conflict,
            'conflict_reason': self.conflict_reason,
            'persisted_choice': self.persisted_choice,
            'validation_errors': list(self.validation_errors),
            'validation_warnings': list(self.validation_warnings),
            'execution_plan': dict(self.execution_plan),
        }


@dataclass
class WorkspaceRepairReport:
    repaired: bool = False
    actions: list[str] = field(default_factory=list)
    created_files: list[str] = field(default_factory=list)
    updated_files: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def clear_launch_plan_cache() -> None:
    with _PLAN_CACHE_LOCK:
        _PLAN_CACHE.clear()


def _read_json_safe(path: Path) -> Optional[dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def detect_package_manager(directory: Path, workspace_root: Path) -> str:
    """Detect package manager from lockfiles in target dir or workspace root."""
    for base in (directory, workspace_root):
        if (base / 'pnpm-lock.yaml').is_file():
            return 'pnpm'
        if (base / 'yarn.lock').is_file():
            return 'yarn'
        if (base / 'package-lock.json').is_file():
            return 'npm'
    return 'npm'


def _npm_lockfile_consistent(directory: Path) -> bool:
    """Return True only when directory has its own package-lock.json consistent with package.json."""
    pkg = _read_json_safe(directory / 'package.json')
    lock = _read_json_safe(directory / 'package-lock.json')
    if not pkg or not lock:
        return False
    packages = lock.get('packages')
    root_entry = packages.get('') if isinstance(packages, dict) else None
    if not isinstance(root_entry, dict):
        return False
    declared = set((pkg.get('dependencies') or {}).keys()) | set((pkg.get('devDependencies') or {}).keys())
    locked = set((root_entry.get('dependencies') or {}).keys()) | set((root_entry.get('devDependencies') or {}).keys())
    return declared.issubset(locked)


def install_command_for(package_manager: str, directory: Path) -> str:
    """Return deterministic install command respecting validated lockfiles when consistent."""
    if package_manager == 'pnpm':
        return 'pnpm install --frozen-lockfile' if (directory / 'pnpm-lock.yaml').is_file() else 'pnpm install'
    if package_manager == 'yarn':
        return 'yarn install --frozen-lockfile' if (directory / 'yarn.lock').is_file() else 'yarn install'
    if package_manager == 'pip':
        if (directory / 'requirements.txt').is_file():
            return 'python3 -m pip install --no-cache-dir -r requirements.txt'
        return 'python3 -m pip install --no-cache-dir .'
    if _npm_lockfile_consistent(directory):
        return 'npm ci --no-audit --no-fund || npm install --no-audit --no-fund'
    return 'npm install --no-audit --no-fund'


def compute_manifest_hash(directory: Path, extra_packages: Optional[list[str]] = None) -> str:
    """Hash dependency manifests & lockfiles for skipping unchanged dependency installs."""
    hasher = hashlib.sha256()
    for name in ('package.json', 'package-lock.json', 'pnpm-lock.yaml', 'yarn.lock', 'requirements.txt', 'pyproject.toml'):
        p = directory / name
        if p.is_file():
            hasher.update(name.encode('utf-8'))
            hasher.update(b'\0')
            try:
                hasher.update(p.read_bytes()[:131072])
            except OSError:
                pass
            hasher.update(b'\n')
    if extra_packages:
        hasher.update(('extra:' + ','.join(sorted(extra_packages))).encode('utf-8'))
    return hasher.hexdigest()[:20]


def _find_vite_config(directory: Path) -> Optional[Path]:
    for name in ('vite.config.js', 'vite.config.mjs', 'vite.config.cjs', 'vite.config.ts', 'vite.config.mts'):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def _is_vite_manifest(directory: Path, pkg: Optional[dict[str, Any]]) -> bool:
    if pkg:
        deps = {**(pkg.get('dependencies') or {}), **(pkg.get('devDependencies') or {})}
        if 'vite' in deps:
            return True
        scripts = pkg.get('scripts') or {}
        for key in ('dev', 'build', 'preview'):
            val = scripts.get(key)
            if isinstance(val, str) and 'vite' in val.lower():
                return True
    return _find_vite_config(directory) is not None


def _is_nextjs_manifest(pkg: Optional[dict[str, Any]]) -> bool:
    if not pkg:
        return False
    deps = {**(pkg.get('dependencies') or {}), **(pkg.get('devDependencies') or {})}
    if 'next' in deps:
        return True
    scripts = pkg.get('scripts') or {}
    return any(isinstance(scripts.get(k), str) and 'next ' in scripts[k].lower() for k in ('dev', 'start', 'build'))


def _html_script_sources(html_path: Path) -> list[str]:
    if not html_path.is_file():
        return []
    try:
        text = html_path.read_text(encoding='utf-8', errors='replace')
    except Exception:
        return []
    return [m.group(1).strip() for m in _SCRIPT_SRC_RE.finditer(text)]


def _html_uses_jsx_or_vite_entry(html_path: Path) -> bool:
    for src in _html_script_sources(html_path):
        clean = src.split('?', 1)[0].lower()
        if clean.endswith(('.jsx', '.tsx', '.ts')) or '/src/' in clean or clean.startswith('src/'):
            return True
    return False


def _find_frontend_entry_script(directory: Path) -> Optional[str]:
    for rel in (
        'src/main.tsx', 'src/main.jsx', 'src/main.ts', 'src/main.js',
        'src/index.tsx', 'src/index.jsx', 'src/index.ts', 'src/index.js',
    ):
        if (directory / rel).is_file():
            return rel
    return None


def _detect_mount_element_id(entry_file: Optional[Path]) -> str:
    if entry_file is None or not entry_file.is_file():
        return 'root'
    try:
        text = entry_file.read_text(encoding='utf-8', errors='replace')
    except Exception:
        return 'root'
    m = _MOUNT_ID_RE.search(text)
    if m:
        return (m.group(1) or m.group(2) or 'root').strip()
    return 'root'


_TS_JS_SOURCE_EXTS = frozenset({'.js', '.jsx', '.ts', '.tsx', '.mjs', '.cjs'})
_RELATIVE_RESOLVE_EXTS = ('', '.ts', '.tsx', '.js', '.jsx', '.mjs', '.cjs', '.json', '.css', '.scss')


def _collect_app_source_files(app_dir: Path, *, max_files: int = 80) -> list[Path]:
    """Collect JS/TS/JSX/TSX source files inside an app directory (prioritizing src/)."""
    files: list[Path] = []
    seen: set[Path] = set()
    for base in (app_dir / 'src', app_dir):
        if not base.is_dir():
            continue
        for current, dirs, filenames in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS and not d.startswith('.'))
            # Avoid scanning sibling sub-apps when walking app_dir root directly
            if base == app_dir and Path(current) == app_dir:
                dirs[:] = [d for d in dirs if d in ('src', 'app', 'pages', 'components', 'lib', 'hooks', 'utils', 'config', 'types', 'routes')]
            for fname in sorted(filenames):
                p = Path(current) / fname
                if p.suffix.lower() in _TS_JS_SOURCE_EXTS and p not in seen:
                    seen.add(p)
                    files.append(p)
                    if len(files) >= max_files:
                        return files
    return files


def find_broken_relative_imports(app_dir: Path) -> list[str]:
    """Detect missing relative ES module imports (e.g., `./components/Foo`) across JS/TS files."""
    broken: list[str] = []
    for src_file in _collect_app_source_files(app_dir):
        try:
            text = src_file.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        # Strip line/block comments before scanning imports
        cleaned = re.sub(r'/\*[\s\S]*?\*/', '', text)
        cleaned = re.sub(r'//[^\n]*', '', cleaned)
        for match in _IMPORT_RE.finditer(cleaned):
            spec = match.group(1).strip()
            if not spec.startswith('.'):
                continue
            target_base = (src_file.parent / spec).resolve()
            try:
                target_base.relative_to(app_dir.resolve())
            except ValueError:
                continue
            found = False
            for ext in _RELATIVE_RESOLVE_EXTS:
                cand = Path(str(target_base) + ext) if ext else target_base
                if cand.is_file():
                    found = True
                    break
            if not found and target_base.is_dir():
                for idx_ext in ('.tsx', '.ts', '.jsx', '.js', '.mjs'):
                    if (target_base / f'index{idx_ext}').is_file():
                        found = True
                        break
            if not found:
                rel_src = src_file.relative_to(app_dir).as_posix()
                broken.append(f'{rel_src} imports missing local module "{spec}"')
                if len(broken) >= 8:
                    return broken
    return broken


def _extract_bare_packages(js_path: Path) -> set[str]:
    if not js_path.is_file():
        return set()
    try:
        text = js_path.read_text(encoding='utf-8', errors='replace')
    except Exception:
        return set()
    # Strip comments so prose/URLs in comments never look like bare packages
    cleaned = re.sub(r'/\*[\s\S]*?\*/', '', text)
    cleaned = re.sub(r'//[^\n]*', '', cleaned)
    found: set[str] = set()
    for match in _IMPORT_RE.finditer(cleaned):
        spec = match.group(1).strip()
        if (
            not spec
            or spec.startswith(('.', '/', 'http://', 'https://', 'data:', 'node:', 'virtual:', '@/', '~/', '#'))
        ):
            continue
        pkg_name = '/'.join(spec.split('/')[:2]) if spec.startswith('@') else spec.split('/')[0]
        if pkg_name in _NODE_BUILTINS or not re.fullmatch(r'(?:@[a-z0-9._-]+/)?[a-z0-9._-]+', pkg_name, re.I):
            continue
        found.add(pkg_name)
    return found


def _check_missing_manifest_deps(manifest_dir: Path, pkg: dict[str, Any], entry_files: list[Path]) -> list[str]:
    declared = set((pkg.get('dependencies') or {}).keys()) | set((pkg.get('devDependencies') or {}).keys())
    used: set[str] = set()
    for path in entry_files:
        used |= _extract_bare_packages(path)
    return sorted(used - declared)


_SERVER_JS_RE = re.compile(
    r"\.listen\s*\(|createServer\s*\(|require\(\s*['\"](?:express|http|https|fastify|koa|@hapi/hapi)['\"]\s*\)"
    r"|from\s+['\"](?:express|http|https|fastify|koa|node:http)['\"]"
)
_BROWSER_JS_RE = re.compile(r'\b(?:document|window|localStorage|navigator)\s*\.')


def _is_browser_only_script(root: Path, html_path: Path, rel: str) -> bool:
    """True when `rel` is DOM code referenced by the HTML page and has no server code."""
    try:
        js = (root / rel).read_text(encoding='utf-8', errors='ignore')[:200_000]
        html = html_path.read_text(encoding='utf-8', errors='ignore')[:200_000]
    except OSError:
        return False
    if _SERVER_JS_RE.search(js) or not _BROWSER_JS_RE.search(js):
        return False
    name = re.escape(rel.replace('\\', '/').lstrip('./'))
    return bool(re.search(r'<script[^>]+src=["\']\.?/?' + name + r'["\'?#]', html, re.I))


def _find_node_entrypoint(directory: Path, pkg: Optional[dict[str, Any]]) -> Optional[str]:
    scripts = (pkg or {}).get('scripts') or {}
    for key in ('start', 'dev'):
        cmd = scripts.get(key)
        if isinstance(cmd, str):
            m = re.search(r'\bnode\s+(?:--[^\s]+\s+)*([^\s&|;]+)', cmd)
            if m:
                rel = m.group(1).strip().strip('"').strip("'")
                if (directory / rel).is_file():
                    return rel
    main_field = (pkg or {}).get('main')
    if isinstance(main_field, str) and (directory / main_field).is_file():
        return main_field
    for fallback in ('server.js', 'index.js', 'app.js', 'src/server.js', 'src/index.js'):
        if (directory / fallback).is_file():
            return fallback
    return None


def _discover_node_get_routes(directory: Path, entry_rel: Optional[str]) -> list[str]:
    """Extract real safe non-mutating GET routes implemented by a Node/Express backend."""
    routes: list[str] = []
    files_to_scan: list[Path] = []
    if entry_rel and (directory / entry_rel).is_file():
        files_to_scan.append(directory / entry_rel)
    for extra in ('routes.js', 'src/routes.js', 'src/app.js', 'app.js'):
        p = directory / extra
        if p.is_file() and p not in files_to_scan:
            files_to_scan.append(p)
    routes_dir = directory / 'routes'
    if routes_dir.is_dir():
        for p in sorted(routes_dir.glob('*.js'))[:10]:
            if p not in files_to_scan:
                files_to_scan.append(p)

    discovered: list[str] = []
    for fpath in files_to_scan:
        try:
            text = fpath.read_text(encoding='utf-8', errors='replace')
        except Exception:
            continue
        for m in _EXPRESS_GET_ROUTE_RE.finditer(text):
            route = m.group(1).strip()
            # Skip parameterized paths (:id) or wildcards
            if ':' in route or '*' in route or '(' in route:
                continue
            if route not in discovered:
                discovered.append(route)

    # Prioritize explicit health endpoints first, then /api/* read endpoints, then '/'
    priority_order = ['/api/health', '/health', '/healthz', '/api/status']
    for pref in priority_order:
        if pref in discovered and pref not in routes:
            routes.append(pref)
    for r in discovered:
        if r.startswith('/api/') and r not in routes:
            routes.append(r)
    for r in discovered:
        if r not in routes:
            routes.append(r)
    if not routes:
        routes = ['/api/health', '/health', '/']
    return routes[:8]


def _find_python_web_app(directory: Path) -> Optional[tuple[str, str, list[str]]]:
    """Detect Python FastAPI/Flask web apps where supported. Returns (entry_file, start_cmd, routes)."""
    for candidate in ('main.py', 'app.py', 'server.py'):
        fpath = directory / candidate
        if not fpath.is_file():
            continue
        try:
            text = fpath.read_text(encoding='utf-8', errors='replace')
        except Exception:
            continue
        stem = fpath.stem
        if 'FastAPI' in text:
            routes = [m.group(1) for m in _FASTAPI_GET_ROUTE_RE.finditer(text) if '{' not in m.group(1)]
            return candidate, f'python3 -m uvicorn {stem}:app --host 0.0.0.0 --port $PORT', routes or ['/health', '/']
        if 'Flask' in text:
            routes = [m.group(1) for m in _FLASK_ROUTE_RE.finditer(text) if '<' not in m.group(1)]
            return candidate, f'python3 {candidate}', routes or ['/']
    return None


_NON_APP_SUBDIRS = frozenset({
    'docs', 'doc', 'src', 'tests', 'test', '__tests__', 'scripts', 'assets', 'images', 'img', 'styles', 'css',
})


def _iter_workspace_dirs(workspace_root: Path, *, max_depth: int = 3) -> list[tuple[str, Path]]:
    """Dynamically walk subdirectories (depth 1..max_depth), skipping excluded/hidden dirs."""
    found: list[tuple[str, Path]] = []
    if not workspace_root.exists():
        return found

    def _walk(current: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = sorted(current.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for entry in entries:
            if not entry.is_dir() or entry.is_symlink():
                continue
            name = entry.name
            if name.startswith('.') or name in EXCLUDED_DIRS:
                continue
            rel = entry.relative_to(workspace_root).as_posix()
            found.append((rel, entry))
            if depth < max_depth:
                _walk(entry, depth + 1)

    _walk(workspace_root, 1)
    return found


def compute_workspace_revision(workspace_root: Path) -> str:
    """Dynamically hash all manifests, configs, HTML files, and entrypoints anywhere in the workspace (depth <= 3)."""
    hasher = hashlib.sha256()
    interesting_names = frozenset({
        'package.json', 'package-lock.json', 'pnpm-lock.yaml', 'yarn.lock',
        'index.html', 'vite.config.js', 'vite.config.mjs', 'vite.config.cjs', 'vite.config.ts', 'vite.config.mts',
        'next.config.js', 'next.config.mjs', 'next.config.ts',
        'server.js', 'index.js', 'app.js', 'main.py', 'app.py', 'server.py', 'requirements.txt', 'pyproject.toml',
        'main.jsx', 'main.tsx', 'main.js', 'main.ts',
    })
    interesting: list[Path] = []
    if workspace_root.exists():
        dirs_to_check = [workspace_root] + [p for _, p in _iter_workspace_dirs(workspace_root, max_depth=3)]
        for d in dirs_to_check:
            try:
                for child in sorted(d.iterdir(), key=lambda p: p.name.lower()):
                    if child.is_file() and not child.is_symlink() and child.name in interesting_names:
                        interesting.append(child)
            except OSError:
                continue
    if not interesting and workspace_root.exists():
        for p in sorted(workspace_root.iterdir()):
            if p.is_file() and p.name not in EXCLUDED_DIRS:
                interesting.append(p)
    for p in interesting:
        rel_posix = p.relative_to(workspace_root).as_posix()
        hasher.update(rel_posix.encode('utf-8'))
        hasher.update(b'\0')
        try:
            hasher.update(p.read_bytes()[:65536])
        except OSError:
            pass
        hasher.update(b'\n')
    return hasher.hexdigest()[:16]


def _validate_manifest_scripts(pkg: dict[str, Any], label: str) -> list[str]:
    errors: list[str] = []
    scripts = pkg.get('scripts')
    if not isinstance(scripts, dict):
        return errors
    for hook in ('install', 'preinstall', 'postinstall'):
        val = scripts.get(hook)
        if isinstance(val, str) and _RECURSIVE_INSTALL_RE.search(val):
            errors.append(
                f'{label} has a recursive "{hook}" script ("{val}") that causes infinite install loops.'
            )
    return errors


def _validate_html_assets(html_path: Path, base_dir: Path, workspace_root: Path) -> list[str]:
    errors: list[str] = []
    if not html_path.is_file():
        return errors
    try:
        html = html_path.read_text(encoding='utf-8', errors='replace')
    except Exception:
        return errors
    for regex in (_SCRIPT_SRC_RE, _LINK_HREF_RE):
        for match in regex.finditer(html):
            ref = match.group(1).strip().split('?', 1)[0].split('#', 1)[0]
            if not ref or ref.startswith(('http://', 'https://', '//', 'data:', 'mailto:', '#')):
                continue
            cleaned = ref.lstrip('/')
            if cleaned.startswith('@vite') or cleaned.startswith('__vite'):
                continue
            if not (base_dir / cleaned).exists() and not (workspace_root / cleaned).exists():
                errors.append(
                    f'{html_path.relative_to(workspace_root).as_posix()} references missing asset "{ref}".'
                )
    return errors


def _build_execution_plan_summary(
    selected: Optional[LaunchCandidate],
    revision_hash: str,
) -> dict[str, Any]:
    if selected is None:
        return {'workspace_revision': revision_hash, 'app_type': None}
    fe = next((s for s in selected.services if s.role in ('frontend', 'static')), None)
    be = next((s for s in selected.services if s.role == 'backend'), None)
    install_commands: dict[str, str] = {}
    for svc in selected.services:
        for d in svc.install_dirs:
            if svc.install_command:
                install_commands[d] = svc.install_command
    return {
        'app_type': selected.kind,
        'candidate_id': selected.id,
        'label': selected.label,
        'workspace_revision': revision_hash,
        'frontend_cwd': fe.cwd_rel if fe else None,
        'backend_cwd': be.cwd_rel if be else None,
        'vite_root': fe.vite_root_rel if fe else None,
        'html_entry': fe.html_entry if fe else None,
        'needs_html_repair': bool(fe and fe.needs_html_repair),
        'package_manager': (fe.package_manager if fe else (be.package_manager if be else 'npm')),
        'install_commands': install_commands,
        'build_commands': {s.role: s.build_command for s in selected.services if s.build_command},
        'startup_commands': {s.role: s.start_command for s in selected.services if s.start_command},
        'frontend_port': fe.default_port if fe else None,
        'backend_port': be.default_port if be else None,
        'health_paths': {s.role: list(s.health_paths) for s in selected.services},
        'preview_target_role': fe.role if fe else (be.role if be else None),
    }


def detect_workspace_launch_plan(
    workspace_root: Path,
    *,
    persisted_choice: Optional[str] = None,
    persisted_revision: Optional[str] = None,
    use_cache: bool = True,
) -> WorkspaceLaunchPlan:
    """Analyze a workspace and build a validated, revision-cached, conflict-aware launch plan."""
    revision_hash = compute_workspace_revision(workspace_root)
    cache_key = (
        str(workspace_root.resolve()),
        revision_hash,
        persisted_choice or '',
        persisted_revision or '',
    )
    if use_cache:
        with _PLAN_CACHE_LOCK:
            cached = _PLAN_CACHE.get(cache_key)
            if cached is not None:
                _PLAN_CACHE.move_to_end(cache_key)
                return cached

    candidates: list[LaunchCandidate] = []
    validation_errors: list[str] = []
    validation_warnings: list[str] = []

    root_pkg = _read_json_safe(workspace_root / 'package.json')
    if root_pkg:
        validation_errors.extend(_validate_manifest_scripts(root_pkg, 'package.json'))

    # Dynamically discover ALL nested frontend & backend directories regardless of folder names
    # (supports frontend/backend, client/server, web/api, ui/api, packages/web, apps/client, etc.)
    discovered_subdirs = _iter_workspace_dirs(workspace_root, max_depth=3)
    root_html = workspace_root / 'index.html'
    root_html_sources = _html_script_sources(root_html)

    nested_backends: list[tuple[str, ServicePlan, list[str]]] = []
    nested_frontends: list[tuple[str, ServicePlan, list[str], list[str]]] = []
    nested_static_dirs: list[tuple[str, Path]] = []

    for sub_rel, sub_dir in discovered_subdirs:
        base_name = sub_dir.name.lower()
        if base_name in _NON_APP_SUBDIRS:
            continue
        sub_pkg = _read_json_safe(sub_dir / 'package.json')
        if sub_pkg:
            validation_errors.extend(_validate_manifest_scripts(sub_pkg, f'{sub_rel}/package.json'))

        # A. Check if this subdirectory is a Vite or Next.js frontend
        if sub_pkg is not None and _is_nextjs_manifest(sub_pkg):
            fe_pm = detect_package_manager(sub_dir, workspace_root)
            fe_scripts = sub_pkg.get('scripts') or {}
            fe_svc = ServicePlan(
                role='frontend',
                kind='nextjs',
                cwd_rel=sub_rel,
                package_manager=fe_pm,
                install_dirs=[sub_rel],
                install_command=install_command_for(fe_pm, sub_dir),
                build_command='npm run build' if 'build' in fe_scripts else None,
                start_command='npm run dev' if 'dev' in fe_scripts else 'npm run start',
                script='dev' if 'dev' in fe_scripts else 'start',
                default_port=3000,
                health_paths=['/'],
            )
            nested_frontends.append((sub_rel, fe_svc, [], []))
            continue

        if sub_pkg is not None and _is_vite_manifest(sub_dir, sub_pkg):
            sub_html = sub_dir / 'index.html'
            sub_public_html = sub_dir / 'public' / 'index.html'
            sub_entry_script = _find_frontend_entry_script(sub_dir)
            root_targets_this = any(
                src.lstrip('/').startswith(f'{sub_rel}/')
                for src in root_html_sources
            )
            if sub_html.is_file() or sub_public_html.is_file() or sub_entry_script is not None:
                fe_pm = detect_package_manager(sub_dir, workspace_root)
                fe_scripts = sub_pkg.get('scripts') or {}
                fe_script = 'dev' if 'dev' in fe_scripts else ('preview' if 'preview' in fe_scripts else None)
                mount_id = _detect_mount_element_id(sub_dir / sub_entry_script if sub_entry_script else None)
                sub_warnings: list[str] = []
                needs_html_repair = False

                if sub_html.is_file():
                    vite_root_rel = sub_rel
                    html_entry = f'{sub_rel}/index.html'
                    validation_errors.extend(_validate_html_assets(sub_html, sub_dir, workspace_root))
                elif root_html.is_file() and root_targets_this:
                    vite_root_rel = '.'
                    html_entry = 'index.html'
                    needs_html_repair = sub_entry_script is not None
                    if needs_html_repair:
                        sub_warnings.append(
                            f'{sub_rel}/index.html is missing (root index.html targets /{sub_rel}/src/...); '
                            f'deterministic workspace repair will create {sub_rel}/index.html pointing to /'
                            f'{sub_entry_script} while preserving root files.'
                        )
                    validation_errors.extend(_validate_html_assets(root_html, workspace_root, workspace_root))
                elif sub_public_html.is_file():
                    vite_root_rel = f'{sub_rel}/public'
                    html_entry = f'{sub_rel}/public/index.html'
                    validation_errors.extend(_validate_html_assets(sub_public_html, sub_dir / 'public', workspace_root))
                else:
                    vite_root_rel = sub_rel
                    html_entry = None
                    needs_html_repair = sub_entry_script is not None
                    sub_warnings.append(
                        f'{sub_rel}/index.html is missing; deterministic repair will generate {sub_rel}/index.html '
                        f'mounted at #{mount_id} loading /{sub_entry_script}.'
                        if needs_html_repair
                        else f'{sub_rel}/package.json uses Vite, but no HTML entry point or src/main.* entry script was found.'
                    )

                fe_cfg = _find_vite_config(sub_dir) or _find_vite_config(workspace_root)
                fe_cfg_rel = fe_cfg.relative_to(workspace_root).as_posix() if fe_cfg else None
                fe_entries = _collect_app_source_files(sub_dir)
                sub_missing = _check_missing_manifest_deps(sub_dir, sub_pkg, fe_entries)
                fe_svc = ServicePlan(
                    role='frontend',
                    kind='vite-hmr' if fe_script == 'dev' else 'vite-preview',
                    cwd_rel=sub_rel,
                    package_manager=fe_pm,
                    install_dirs=[sub_rel],
                    install_command=install_command_for(fe_pm, sub_dir),
                    build_command='npm run build' if 'build' in fe_scripts else None,
                    start_command=f'npm run {fe_script or "dev"}',
                    env_vars={'BROWSER': 'none'},
                    script=fe_script or 'dev',
                    default_port=5173,
                    html_entry=html_entry,
                    entry_script_rel=sub_entry_script,
                    mount_element_id=mount_id,
                    needs_html_repair=needs_html_repair,
                    vite_root_rel=vite_root_rel,
                    vite_config_rel=fe_cfg_rel,
                    health_paths=['/'],
                )
                nested_frontends.append((sub_rel, fe_svc, sub_warnings, sub_missing))
            else:
                validation_warnings.append(
                    f'{sub_rel}/package.json exists, but no {sub_rel}/index.html or {sub_rel}/src/main.* entrypoint was found.'
                )
            continue

        # B. Check if this subdirectory is a Node/Express or Python backend
        be_entry = _find_node_entrypoint(sub_dir, sub_pkg)
        be_py = _find_python_web_app(sub_dir) if be_entry is None else None
        if sub_pkg is not None or be_entry is not None:
            be_scripts = (sub_pkg or {}).get('scripts') or {}
            be_script = 'start' if 'start' in be_scripts else ('dev' if 'dev' in be_scripts else None)
            if be_entry is not None or be_script is not None:
                be_pm = detect_package_manager(sub_dir, workspace_root)
                sub_be_missing = _check_missing_manifest_deps(sub_dir, sub_pkg, [sub_dir / be_entry]) if (sub_pkg and be_entry) else []
                be_has_deps = bool(
                    (sub_pkg or {}).get('dependencies')
                    or (sub_pkg or {}).get('devDependencies')
                    or sub_be_missing
                )
                be_health_paths = _discover_node_get_routes(sub_dir, be_entry)
                be_start_cmd = f'npm run {be_script}' if be_script else f'node {be_entry or "server.js"}'
                nested_backends.append((
                    sub_rel,
                    ServicePlan(
                        role='backend',
                        kind='node-server',
                        cwd_rel=sub_rel,
                        package_manager=be_pm,
                        install_dirs=[sub_rel] if be_has_deps else [],
                        install_command=install_command_for(be_pm, sub_dir) if be_has_deps else None,
                        start_command=be_start_cmd,
                        env_vars={'HOST': '0.0.0.0'},
                        script=be_script,
                        entrypoint=be_entry,
                        default_port=3000,
                        health_paths=be_health_paths,
                    ),
                    sub_be_missing,
                ))
                continue
        if be_py is not None:
            py_entry, py_cmd, py_routes = be_py
            has_req = (sub_dir / 'requirements.txt').is_file()
            nested_backends.append((
                sub_rel,
                ServicePlan(
                    role='backend',
                    kind='python-web',
                    cwd_rel=sub_rel,
                    package_manager='pip',
                    install_dirs=[sub_rel] if has_req else [],
                    install_command=install_command_for('pip', sub_dir) if has_req else None,
                    start_command=py_cmd,
                    entrypoint=py_entry,
                    default_port=8000,
                    health_paths=py_routes,
                ),
                [],
            ))
            continue

        # C. Check if this subdirectory contains a standalone static index.html (e.g., public/index.html, web/index.html)
        sub_static_html = sub_dir / 'index.html'
        if sub_static_html.is_file() and not _html_uses_jsx_or_vite_entry(sub_static_html):
            nested_static_dirs.append((sub_rel, sub_static_html))

    # Rank discovered nested frontends & backends (preferring shallow conventional dirs first)
    def _fe_rank(item: tuple[str, ServicePlan, list[str], list[str]]) -> tuple[int, int, str]:
        rel = item[0]
        pref = 0 if rel in ('frontend', 'client', 'web', 'ui', 'app') else 1
        return (pref, rel.count('/'), rel)

    def _be_rank(item: tuple[str, ServicePlan, list[str]]) -> tuple[int, int, str]:
        rel = item[0]
        pref = 0 if rel in ('backend', 'server', 'api') else 1
        return (pref, rel.count('/'), rel)

    nested_frontends.sort(key=_fe_rank)
    nested_backends.sort(key=_be_rank)

    primary_fe = nested_frontends[0] if nested_frontends else None
    primary_be = nested_backends[0] if nested_backends else None
    fe_service: Optional[ServicePlan] = primary_fe[1] if primary_fe else None
    be_service: Optional[ServicePlan] = primary_be[1] if primary_be else None
    fe_pkg = _read_json_safe((workspace_root / primary_fe[0]) / 'package.json') if primary_fe else None
    root_html_targets_frontend = any(
        any(src.lstrip('/').startswith(f'{fe_rel}/') for fe_rel, _, _, _ in nested_frontends)
        for src in root_html_sources
    )

    if primary_fe is not None and primary_be is not None:
        fe_rel, fe_svc_obj, fe_warns, fe_miss = primary_fe
        be_rel, be_svc_obj, be_miss = primary_be
        fe_svc_obj.api_proxy_target_role = 'backend'
        missing_map: dict[str, list[str]] = {}
        combined_warns = list(fe_warns)
        if fe_miss:
            missing_map[fe_rel] = fe_miss
        if be_miss:
            missing_map[be_rel] = be_miss
            combined_warns.append(
                f"{be_rel}/package.json is missing imported packages: {', '.join(be_miss)}."
            )
        fe_kind_lbl = 'Next.js' if fe_svc_obj.kind == 'nextjs' else 'Vite'
        be_kind_lbl = 'Python' if be_svc_obj.kind == 'python-web' else 'Node'
        candidates.append(
            LaunchCandidate(
                id='nested-fullstack',
                label=f'Nested Full-Stack ({fe_rel}/ {fe_kind_lbl} + {be_rel}/ {be_kind_lbl})',
                kind='nested-fullstack',
                root_rel=fe_svc_obj.vite_root_rel or fe_rel,
                description=(
                    f'{fe_kind_lbl} frontend ({fe_rel}/, HTML: {fe_svc_obj.html_entry or "needs repair"}) '
                    f'+ Backend ({be_rel}/{be_svc_obj.entrypoint or "server.js"})'
                ),
                priority=100,
                services=[be_svc_obj, fe_svc_obj],
                warnings=combined_warns,
                missing_packages=missing_map,
            )
        )
    elif primary_fe is not None:
        fe_rel, fe_svc_obj, fe_warns, fe_miss = primary_fe
        fe_kind_lbl = 'Next.js' if fe_svc_obj.kind == 'nextjs' else 'Vite'
        candidates.append(
            LaunchCandidate(
                id='frontend-vite' if fe_svc_obj.kind.startswith('vite') else f'frontend-{fe_rel}',
                label=f'Nested {fe_kind_lbl} Frontend ({fe_rel}/)',
                kind='frontend-vite' if fe_svc_obj.kind.startswith('vite') else fe_svc_obj.kind,
                root_rel=fe_svc_obj.vite_root_rel or fe_rel,
                description=f'{fe_kind_lbl} app in {fe_rel}/ (HTML: {fe_svc_obj.html_entry or "needs repair"})',
                priority=85,
                services=[fe_svc_obj],
                warnings=list(fe_warns),
                missing_packages={fe_rel: fe_miss} if fe_miss else {},
            )
        )

    # Register any additional discovered nested frontends as selectable alternatives (multi-preview ready!)
    for fe_rel, fe_svc_obj, fe_warns, fe_miss in nested_frontends[1:]:
        safe_cid = re.sub(r'[^a-zA-Z0-9_-]', '-', fe_rel)
        candidates.append(
            LaunchCandidate(
                id=f'nested-fe-{safe_cid}',
                label=f'Nested Frontend ({fe_rel}/)',
                kind='frontend-vite' if fe_svc_obj.kind.startswith('vite') else fe_svc_obj.kind,
                root_rel=fe_svc_obj.vite_root_rel or fe_rel,
                description=f'Frontend app in {fe_rel}/ (HTML: {fe_svc_obj.html_entry or "needs repair"})',
                priority=78,
                services=[fe_svc_obj],
                warnings=list(fe_warns),
                missing_packages={fe_rel: fe_miss} if fe_miss else {},
            )
        )

    # 3. Inspect Next.js root app (where supported)
    root_is_workspace_monorepo = bool(root_pkg and isinstance(root_pkg.get('workspaces'), list))
    root_scripts = (root_pkg or {}).get('scripts') or {}
    if root_pkg is not None and not root_is_workspace_monorepo and _is_nextjs_manifest(root_pkg):
        root_pm = detect_package_manager(workspace_root, workspace_root)
        candidates.append(
            LaunchCandidate(
                id='root-nextjs',
                label='Next.js Application (./)',
                kind='nextjs',
                root_rel='.',
                description='Next.js application at workspace root',
                priority=88,
                services=[
                    ServicePlan(
                        role='frontend',
                        kind='nextjs',
                        cwd_rel='.',
                        package_manager=root_pm,
                        install_dirs=['.'],
                        install_command=install_command_for(root_pm, workspace_root),
                        build_command='npm run build' if 'build' in root_scripts else None,
                        start_command='npm run dev' if 'dev' in root_scripts else 'npm run start',
                        script='dev' if 'dev' in root_scripts else 'start',
                        default_port=3000,
                        health_paths=['/'],
                    )
                ],
            )
        )

    # 4. Inspect root Vite app (only when root itself declares vite or standalone root src/ + index.html)
    root_entry_script = _find_frontend_entry_script(workspace_root)
    root_has_own_src = root_entry_script is not None
    root_has_vite_deps = bool(
        root_pkg
        and ('vite' in (root_pkg.get('dependencies') or {}) or 'vite' in (root_pkg.get('devDependencies') or {}))
    )

    if (
        root_pkg is not None
        and not root_is_workspace_monorepo
        and _is_vite_manifest(workspace_root, root_pkg)
    ) or (
        root_has_own_src
        and root_html.is_file()
        and not root_html_targets_frontend
        and (root_has_vite_deps or _find_vite_config(workspace_root) is not None)
    ):
        root_pm = detect_package_manager(workspace_root, workspace_root)
        root_script = 'dev' if 'dev' in root_scripts else ('preview' if 'preview' in root_scripts else 'dev')
        root_cfg = _find_vite_config(workspace_root)
        root_mount_id = _detect_mount_element_id(workspace_root / root_entry_script if root_entry_script else None)
        root_vite_warnings: list[str] = []
        if not root_has_vite_deps and fe_pkg is not None:
            root_vite_warnings.append(
                'Root src/ files exist alongside nested frontend/; root package.json does not declare Vite directly.'
            )
        if root_html.is_file():
            validation_errors.extend(_validate_html_assets(root_html, workspace_root, workspace_root))
        root_fe_entries = _collect_app_source_files(workspace_root)
        root_fe_missing = _check_missing_manifest_deps(workspace_root, root_pkg, root_fe_entries) if root_pkg else []
        candidates.append(
            LaunchCandidate(
                id='root-vite',
                label='Root Vite App (./)',
                kind='root-vite',
                root_rel='.',
                description=f'Root Vite app (index.html, script: {root_script})',
                priority=80 if root_has_vite_deps else 40,
                services=[
                    ServicePlan(
                        role='frontend',
                        kind='vite-hmr' if root_script == 'dev' else 'vite-preview',
                        cwd_rel='.',
                        package_manager=root_pm,
                        install_dirs=['.'] if (root_has_vite_deps or root_fe_missing) else [],
                        install_command=install_command_for(root_pm, workspace_root) if root_has_vite_deps else None,
                        build_command='npm run build' if 'build' in root_scripts else None,
                        start_command=f'npm run {root_script}',
                        env_vars={'BROWSER': 'none'},
                        script=root_script,
                        default_port=5173,
                        html_entry='index.html' if root_html.is_file() else None,
                        entry_script_rel=root_entry_script,
                        mount_element_id=root_mount_id,
                        needs_html_repair=not root_html.is_file() and root_entry_script is not None,
                        vite_root_rel='.',
                        vite_config_rel=root_cfg.relative_to(workspace_root).as_posix() if root_cfg else None,
                        health_paths=['/'],
                    )
                ],
                warnings=root_vite_warnings,
                missing_packages={'.': root_fe_missing} if root_fe_missing else {},
            )
        )

    # 5. Inspect standalone root Node/Express server
    root_node_entry = _find_node_entrypoint(workspace_root, root_pkg)
    # Browser apps often have an app.js plus "npx serve ." in package.json.
    # A static file server is a launch convenience for the HTML, not a second app.
    launch_scripts = [v.strip() for k in ('start', 'dev')
                      if isinstance((v := root_scripts.get(k)), str) and v.strip()]
    # A "node app.js" script whose app.js is DOM code loaded by index.html would crash
    # in Node (document is not defined). Treat it as the static site's browser script.
    browser_entry = bool(
        root_node_entry and root_html.is_file()
        and _is_browser_only_script(workspace_root, root_html, root_node_entry)
    )
    static_launch = browser_entry or bool(
        root_html.is_file() and not _html_uses_jsx_or_vite_entry(root_html)
        and (not root_node_entry or root_node_entry in ('app.js', 'index.js', 'src/index.js'))
        and launch_scripts
        and all(
            re.fullmatch(r'(?:npx\s+)?(?:serve|http-server|live-server)(?:\s+[-.\w /:=$]+)?', cmd)
            or (cmd.startswith('node -e ') and 'fs.readFile(f,' in cmd and 'index.html' in cmd)
            for cmd in launch_scripts
        )
    )
    root_has_node_script = (
        isinstance(root_scripts.get('start'), str)
        or isinstance(root_scripts.get('dev'), str)
    )
    if (
        not root_is_workspace_monorepo
        and not static_launch
        and not _is_vite_manifest(workspace_root, root_pkg)
        and not _is_nextjs_manifest(root_pkg)
        and (
            (root_pkg is not None and root_has_node_script and (
                bool((root_pkg.get('dependencies') or {}) or (root_pkg.get('devDependencies') or {}))
                or root_node_entry is not None
            ))
            or (root_node_entry is not None and not root_html.is_file())
        )
    ):
        root_pm = detect_package_manager(workspace_root, workspace_root)
        chosen_script = 'start' if 'start' in root_scripts else ('dev' if 'dev' in root_scripts else None)
        root_node_missing = (
            _check_missing_manifest_deps(workspace_root, root_pkg, [workspace_root / root_node_entry])
            if root_pkg and root_node_entry
            else []
        )
        root_has_deps = bool(
            root_pkg and (root_pkg.get('dependencies') or root_pkg.get('devDependencies') or root_node_missing)
        )
        root_routes = _discover_node_get_routes(workspace_root, root_node_entry)
        candidates.append(
            LaunchCandidate(
                id='root-node',
                label='Root Node.js Server (./)',
                kind='node-server',
                root_rel='.',
                description=f'Node server ({root_node_entry or chosen_script})',
                priority=75,
                services=[
                    ServicePlan(
                        role='backend',
                        kind='node-server',
                        cwd_rel='.',
                        package_manager=root_pm,
                        install_dirs=['.'] if root_has_deps else [],
                        install_command=install_command_for(root_pm, workspace_root) if root_has_deps else None,
                        start_command=f'npm run {chosen_script}' if chosen_script else f'node {root_node_entry}',
                        env_vars={'HOST': '0.0.0.0'},
                        script=chosen_script,
                        entrypoint=root_node_entry,
                        default_port=3000,
                        health_paths=root_routes,
                    )
                ],
                missing_packages={'.': root_node_missing} if root_node_missing else {},
            )
        )

    # 6. Inspect standalone Python FastAPI/Flask web app at root
    root_py = _find_python_web_app(workspace_root)
    if root_py is not None and not root_html.is_file():
        py_entry, py_cmd, py_routes = root_py
        has_req = (workspace_root / 'requirements.txt').is_file()
        candidates.append(
            LaunchCandidate(
                id='root-python',
                label=f'Python Web App ({py_entry})',
                kind='python-web',
                root_rel='.',
                description=f'Python web server ({py_entry})',
                priority=72,
                services=[
                    ServicePlan(
                        role='backend',
                        kind='python-web',
                        cwd_rel='.',
                        package_manager='pip',
                        install_dirs=['.'] if has_req else [],
                        install_command=install_command_for('pip', workspace_root) if has_req else None,
                        start_command=py_cmd,
                        entrypoint=py_entry,
                        default_port=8000,
                        health_paths=py_routes,
                    )
                ],
            )
        )

    # 7. Standalone nested backend-only candidate if backend exists without frontend
    if primary_be is not None and primary_fe is None:
        be_rel, be_svc_obj, be_miss = primary_be
        candidates.append(
            LaunchCandidate(
                id='backend-node' if be_svc_obj.kind == 'node-server' else 'backend-python',
                label=f'Nested Node.js Backend ({be_rel}/)' if be_svc_obj.kind == 'node-server' else f'Nested Python Backend ({be_rel}/)',
                kind=be_svc_obj.kind,
                root_rel=be_rel,
                description=f'Backend in {be_rel}/ ({be_svc_obj.entrypoint or be_svc_obj.script})',
                priority=70,
                services=[be_svc_obj],
                missing_packages={be_rel: be_miss} if be_miss else {},
            )
        )

    # 8. Static HTML candidates (root index.html OR nested static subfolder like public/index.html, web/index.html)
    if root_html.is_file() and not _html_uses_jsx_or_vite_entry(root_html):
        validation_errors.extend(_validate_html_assets(root_html, workspace_root, workspace_root))
        candidates.append(
            LaunchCandidate(
                id='root-static',
                label='Static HTML Site (index.html)',
                kind='static-http',
                root_rel='.',
                description='Static HTML/CSS/JS site served directly from workspace root',
                priority=50 if not candidates else 20,
                services=[
                    ServicePlan(
                        role='static',
                        kind='static-http',
                        cwd_rel='.',
                        start_command='python3 -m http.server 8000 --bind 0.0.0.0',
                        default_port=8000,
                        html_entry='index.html',
                        health_paths=['/'],
                    )
                ],
            )
        )
    for static_rel, static_html_path in nested_static_dirs:
        validation_errors.extend(_validate_html_assets(static_html_path, static_html_path.parent, workspace_root))
        safe_sid = re.sub(r'[^a-zA-Z0-9_-]', '-', static_rel)
        candidates.append(
            LaunchCandidate(
                id=f'static-{safe_sid}',
                label=f'Static HTML Site ({static_rel}/index.html)',
                kind='static-http',
                root_rel=static_rel,
                description=f'Static HTML/CSS/JS site served from {static_rel}/',
                priority=45 if not candidates else 18,
                services=[
                    ServicePlan(
                        role='static',
                        kind='static-http',
                        cwd_rel=static_rel,
                        start_command='python3 -m http.server 8000 --bind 0.0.0.0',
                        default_port=8000,
                        html_entry=f'{static_rel}/index.html',
                        health_paths=['/'],
                    )
                ],
            )
        )

    # Detect competing legacy root files alongside a nested fullstack/frontend app
    conflict = False
    conflict_reason: Optional[str] = None
    candidates.sort(key=lambda c: c.priority, reverse=True)

    viable_distinct = [c for c in candidates if c.priority >= 40]
    if len(viable_distinct) > 1:
        conflict = True
        paths_summary = ', '.join(f'{c.id} ({c.root_rel})' for c in viable_distinct)
        conflict_reason = (
            f'Multiple viable application targets detected: {paths_summary}. '
            f'Recommended target is "{viable_distinct[0].label}". You can switch targets without deleting older files.'
        )
        validation_warnings.append(conflict_reason)
    elif fe_service is not None and root_has_own_src:
        conflict_reason = (
            'Detected older root src/ files alongside the active nested frontend/ app; '
            'selecting the nested workspace target and preserving existing files.'
        )
        validation_warnings.append(conflict_reason)

    # Honor persisted user choice ONLY if it matches the current workspace revision
    applied_persisted: Optional[str] = None
    selected: Optional[LaunchCandidate] = candidates[0] if candidates else None
    if persisted_choice and persisted_revision == revision_hash:
        match = next((c for c in candidates if c.id == persisted_choice), None)
        if match is not None:
            selected = match
            applied_persisted = match.id

    if selected:
        validation_warnings.extend(selected.warnings)

    plan = WorkspaceLaunchPlan(
        revision_hash=revision_hash,
        selected_id=selected.id if selected else None,
        selected=selected,
        candidates=candidates,
        conflict=conflict,
        conflict_reason=conflict_reason,
        persisted_choice=applied_persisted,
        validation_errors=list(dict.fromkeys(validation_errors)),
        validation_warnings=list(dict.fromkeys(validation_warnings)),
        execution_plan=_build_execution_plan_summary(selected, revision_hash),
    )

    if use_cache:
        with _PLAN_CACHE_LOCK:
            _PLAN_CACHE[cache_key] = plan
            while len(_PLAN_CACHE) > _PLAN_CACHE_MAX:
                _PLAN_CACHE.popitem(last=False)
    return plan


def repair_workspace_deterministic(
    workspace: Any,
    *,
    plan: Optional[WorkspaceLaunchPlan] = None,
) -> WorkspaceRepairReport:
    """Apply safe, unambiguous deterministic workspace repairs while preserving ALL valid files.

    Handles:
    1. Creating missing `frontend/index.html` (or root `index.html`) matching the actual React
       mount element ID and source entry script (`src/main.jsx` / `src/main.tsx` / etc.).
    2. Removing self-recursive `npm install` lifecycle scripts in any `package.json`.
    3. Adding missing pure-JS imported packages (e.g., `express`, `cors`, `dotenv`) into
       `backend/package.json` or `frontend/package.json` `dependencies`.
    Never deletes competing root files or modifies valid application logic.
    """
    ws_root: Path = workspace.root
    report = WorkspaceRepairReport()
    active_plan = plan or detect_workspace_launch_plan(ws_root, use_cache=False)
    selected = active_plan.selected

    # 1. Remove self-recursive npm install hooks across ALL discovered manifests dynamically
    pkg_rels: list[str] = ['package.json'] + [
        f'{sub_rel}/package.json'
        for sub_rel, sub_dir in _iter_workspace_dirs(ws_root, max_depth=3)
        if (sub_dir / 'package.json').is_file()
    ]
    for rel_pkg in dict.fromkeys(pkg_rels):
        pkg_path = ws_root / rel_pkg
        pkg = _read_json_safe(pkg_path)
        if not pkg or not isinstance(pkg.get('scripts'), dict):
            continue
        scripts = pkg['scripts']
        changed = False
        for hook in ('install', 'preinstall', 'postinstall'):
            if hook in scripts and isinstance(scripts.get(hook), str) and _RECURSIVE_INSTALL_RE.search(scripts[hook]):
                del scripts[hook]
                changed = True
                report.actions.append(f'Removed recursive "{hook}" script from {rel_pkg}.')
        if changed:
            workspace.write_file(rel_pkg, json.dumps(pkg, indent=2) + '\n')
            report.updated_files.append(rel_pkg)
            report.repaired = True

    if selected is None:
        return report

    # 2. Repair missing frontend/index.html (or root index.html) when a valid entry script exists
    for svc in selected.services:
        if svc.role == 'frontend' and svc.kind.startswith('vite') and svc.needs_html_repair and svc.entry_script_rel:
            html_rel = 'index.html' if svc.cwd_rel == '.' else f'{svc.cwd_rel}/index.html'
            if not (ws_root / html_rel).is_file():
                title = 'BriefMind Application'
                root_html = ws_root / 'index.html'
                if root_html.is_file():
                    m = _TITLE_RE.search(root_html.read_text(encoding='utf-8', errors='replace'))
                    if m and m.group(1).strip():
                        title = m.group(1).strip()
                mount_id = svc.mount_element_id or 'root'
                entry_src = '/' + svc.entry_script_rel.lstrip('/')
                html_content = (
                    '<!DOCTYPE html>\n'
                    '<html lang="en">\n'
                    '  <head>\n'
                    '    <meta charset="UTF-8" />\n'
                    '    <meta name="viewport" content="width=device-width, initial-scale=1.0" />\n'
                    f'    <title>{title}</title>\n'
                    '  </head>\n'
                    '  <body>\n'
                    f'    <div id="{mount_id}"></div>\n'
                    f'    <script type="module" src="{entry_src}"></script>\n'
                    '  </body>\n'
                    '</html>\n'
                )
                write_res = workspace.write_file(html_rel, html_content)
                if 'error' not in write_res:
                    report.created_files.append(html_rel)
                    report.actions.append(
                        f'Created missing {html_rel} targeting #{mount_id} and {entry_src}.'
                    )
                    report.repaired = True

    # 3. Ensure imported pure-JS packages missing from package.json are declared cleanly
    for rel_dir, missing_list in (selected.missing_packages or {}).items():
        safe_missing = [pkg_name for pkg_name in missing_list if pkg_name.lower() not in _NATIVE_BLOCKLIST]
        if not safe_missing:
            continue
        pkg_rel = 'package.json' if rel_dir == '.' else f'{rel_dir}/package.json'
        pkg = _read_json_safe(ws_root / pkg_rel)
        if not pkg:
            continue
        deps = pkg.setdefault('dependencies', {})
        if not isinstance(deps, dict):
            continue
        added: list[str] = []
        for name in safe_missing:
            if name not in deps and name not in (pkg.get('devDependencies') or {}):
                deps[name] = 'latest'
                added.append(name)
        if added:
            workspace.write_file(pkg_rel, json.dumps(pkg, indent=2) + '\n')
            report.updated_files.append(pkg_rel)
            report.actions.append(f'Added missing dependency declaration(s) {", ".join(added)} to {pkg_rel}.')
            report.repaired = True

    if report.repaired:
        clear_launch_plan_cache()
    return report


def build_sandbox_vite_adapter_source(
    *,
    vite_root_abs: str,
    existing_config_abs: Optional[str],
    frontend_port: int,
    backend_port: Optional[int],
    base_path: str = '/',
    frontend_cwd_abs: Optional[str] = None,
) -> str:
    """Return a sandbox-only ESM Vite config adapter preserving plugins & proxy rules.

    Guarantees:
    1. Never lets `server.proxy['/api']` intercept Vite's own `base_path` (which previously
       caused `GET /api/agent/builds/<id>/preview/` to be forwarded to Express -> HTTP 404!).
    2. Resolves `@vitejs/plugin-react` cleanly from `frontend_cwd_abs/node_modules` OR
       `vite_root_abs/node_modules` via `createRequire` even when the adapter script lives in `/tmp`.
    3. Routes relative `/api/*` requests to `http://127.0.0.1:<backend_port>` inside the
       isolated sandbox:
       - When `base_path === '/'` (E2B Private Browser): standard Vite `/api` proxy works natively.
       - When `base_path !== '/'` (non-production iframe proxy): exposes `${base_path}__app_api`
         rewriting back to `/api` and injects a tiny runtime-only HTML bridge script in `<head>`
         so generated frontend `fetch('/api/...')` / XHR calls hit the generated backend instead
         of colliding with BriefMind's own FastAPI `/api/*` routes — without modifying any user
         source files!
    4. Sets `server.host = '0.0.0.0'`, `server.port = frontend_port`, `server.strictPort = true`,
       and `server.allowedHosts = true` (prevents Vite >=5.4.12 HTTP 403 on E2B hosts).
    """
    cfg_literal = json.dumps(existing_config_abs or '')
    root_literal = json.dumps(vite_root_abs)
    cwd_literal = json.dumps(frontend_cwd_abs or vite_root_abs)
    clean_base = base_path or '/'
    if not clean_base.endswith('/'):
        clean_base = clean_base + '/'
    base_literal = json.dumps(clean_base)
    be_target_literal = json.dumps(f'http://127.0.0.1:{backend_port}' if backend_port else '')
    return f"""import fs from 'node:fs';
import path from 'node:path';
import {{ createRequire }} from 'node:module';
import {{ pathToFileURL }} from 'node:url';

const EXISTING_CFG = {cfg_literal};
const TARGET_ROOT = {root_literal};
const FRONTEND_CWD = {cwd_literal};
const TARGET_BASE = {base_literal};
const BACKEND_TARGET = {be_target_literal};
const APP_API_PREFIX = TARGET_BASE !== '/' ? `${{TARGET_BASE}}__app_api` : '';

function resolveFromAppDirs(specifier) {{
  const candidates = [FRONTEND_CWD, TARGET_ROOT, path.dirname(TARGET_ROOT), process.cwd()];
  for (const dir of candidates) {{
    if (!dir) continue;
    try {{
      const req = createRequire(path.join(dir, 'package.json'));
      return req.resolve(specifier);
    }} catch {{}}
  }}
  return null;
}}

async function loadUserConfig(env) {{
  if (!EXISTING_CFG || !fs.existsSync(EXISTING_CFG)) return {{}};
  try {{
    const mod = await import(pathToFileURL(EXISTING_CFG).href);
    const raw = mod.default ?? mod;
    if (typeof raw === 'function') {{
      return (await raw(env)) || {{}};
    }}
    return raw || {{}};
  }} catch (err) {{
    console.warn('[briefmind-vite-adapter] Could not import existing config directly:', err?.message || err);
    return {{}};
  }}
}}

function createIframeApiBridgePlugin() {{
  if (!APP_API_PREFIX || !BACKEND_TARGET) return null;
  const bridgeScript = `
<script data-briefmind-preview-bridge="1">
(function() {{
  var BASE = ${{JSON.stringify(TARGET_BASE)}};
  var APP_API = ${{JSON.stringify(APP_API_PREFIX)}};
  function rewriteApiUrl(raw) {{
    if (typeof raw !== 'string') return raw;
    if (raw.startsWith(BASE)) return raw;
    if (raw === '/api' || raw.startsWith('/api/')) {{
      return APP_API + raw.slice(4);
    }}
    try {{
      var u = new URL(raw, window.location.origin);
      if (u.origin === window.location.origin && !u.pathname.startsWith(BASE) && (u.pathname === '/api' || u.pathname.startsWith('/api/'))) {{
        return APP_API + u.pathname.slice(4) + u.search + u.hash;
      }}
    }} catch (e) {{}}
    return raw;
  }}
  var origFetch = window.fetch;
  if (typeof origFetch === 'function') {{
    window.fetch = function(input, init) {{
      if (typeof input === 'string') {{
        return origFetch.call(this, rewriteApiUrl(input), init);
      }}
      if (input && typeof Request !== 'undefined' && input instanceof Request) {{
        var nextUrl = rewriteApiUrl(input.url);
        if (nextUrl !== input.url) {{
          return origFetch.call(this, new Request(nextUrl, input), init);
        }}
      }}
      return origFetch.call(this, input, init);
    }};
  }}
  if (typeof XMLHttpRequest !== 'undefined' && XMLHttpRequest.prototype) {{
    var origOpen = XMLHttpRequest.prototype.open;
    XMLHttpRequest.prototype.open = function(method, url) {{
      var args = Array.prototype.slice.call(arguments);
      if (typeof url === 'string') args[1] = rewriteApiUrl(url);
      return origOpen.apply(this, args);
    }};
  }}
}})();
</script>`;
  return {{
    name: 'briefmind-iframe-api-bridge',
    transformIndexHtml(html) {{
      if (typeof html !== 'string' || html.includes('data-briefmind-preview-bridge')) return html;
      if (html.includes('<head>')) {{
        return html.replace('<head>', '<head>' + bridgeScript);
      }}
      return bridgeScript + html;
    }},
  }};
}}

export default async function briefmindViteAdapter(env) {{
  const baseCfg = await loadUserConfig(env);
  const existingServer = (baseCfg && typeof baseCfg.server === 'object' && baseCfg.server) || {{}};
  const existingProxy = (existingServer.proxy && typeof existingServer.proxy === 'object') ? existingServer.proxy : {{}};
  const mergedProxy = {{}};

  // Register APP_API_PREFIX FIRST so /api/agent/builds/<id>/preview/__app_api/* is ALWAYS
  // proxied to the generated backend BEFORE the broader '/api' rule checks bypass()!
  if (BACKEND_TARGET && APP_API_PREFIX) {{
    mergedProxy[APP_API_PREFIX] = {{
      target: BACKEND_TARGET,
      changeOrigin: true,
      secure: false,
      rewrite: (p) => '/api' + p.slice(APP_API_PREFIX.length),
    }};
  }}

  // Preserve user proxy rules while guaranteeing Vite's own TARGET_BASE is NEVER intercepted!
  for (const [prefix, rule] of Object.entries(existingProxy)) {{
    if (APP_API_PREFIX && prefix === APP_API_PREFIX) continue;
    const ruleObj = typeof rule === 'string' ? {{ target: rule, changeOrigin: true }} : {{ ...(rule || {{}}) }};
    const prevBypass = typeof ruleObj.bypass === 'function' ? ruleObj.bypass : null;
    mergedProxy[prefix] = {{
      ...ruleObj,
      bypass(req, res, options) {{
        const reqUrl = req?.url || '';
        if (
          TARGET_BASE !== '/' &&
          (!APP_API_PREFIX || !reqUrl.startsWith(APP_API_PREFIX)) &&
          (reqUrl === TARGET_BASE.slice(0, -1) || reqUrl.startsWith(TARGET_BASE))
        ) {{
          return reqUrl;
        }}
        return prevBypass ? prevBypass(req, res, options) : undefined;
      }},
    }};
  }}

  if (BACKEND_TARGET) {{
    const prevApi = mergedProxy['/api'];
    const prevApiObj = (prevApi && typeof prevApi === 'object') ? prevApi : {{}};
    mergedProxy['/api'] = {{
      ...prevApiObj,
      target: BACKEND_TARGET,
      changeOrigin: true,
      secure: false,
      bypass(req) {{
        const reqUrl = req?.url || '';
        if (
          TARGET_BASE !== '/' &&
          (!APP_API_PREFIX || !reqUrl.startsWith(APP_API_PREFIX)) &&
          (reqUrl === TARGET_BASE.slice(0, -1) || reqUrl.startsWith(TARGET_BASE))
        ) {{
          return reqUrl;
        }}
        return undefined;
      }},
    }};
  }}

  const plugins = Array.isArray(baseCfg.plugins) ? [...baseCfg.plugins] : [];
  if (plugins.length === 0) {{
    const reactPluginResolved = resolveFromAppDirs('@vitejs/plugin-react') || resolveFromAppDirs('@vitejs/plugin-react-swc');
    if (reactPluginResolved) {{
      try {{
        const mod = await import(pathToFileURL(reactPluginResolved).href);
        const factory = mod?.default || mod;
        if (typeof factory === 'function') plugins.push(factory());
      }} catch {{}}
    }}
  }}
  const hasReactPlugin = plugins.length > 0;
  const bridgePlugin = createIframeApiBridgePlugin();
  if (bridgePlugin) {{
    plugins.push(bridgePlugin);
  }}

  // Always prefer TARGET_ROOT when TARGET_ROOT contains index.html so nested frontend/ works cleanly.
  const effectiveRoot = fs.existsSync(path.join(TARGET_ROOT, 'index.html'))
    ? TARGET_ROOT
    : (baseCfg.root ? path.resolve(path.dirname(EXISTING_CFG || TARGET_ROOT), baseCfg.root) : TARGET_ROOT);

  return {{
    ...baseCfg,
    root: effectiveRoot,
    base: TARGET_BASE,
    plugins,
    ...(hasReactPlugin ? {{}} : {{ esbuild: {{ jsx: 'automatic', ...((baseCfg && baseCfg.esbuild) || {{}}) }} }}),
    server: {{
      ...existingServer,
      host: '0.0.0.0',
      port: {int(frontend_port)},
      strictPort: true,
      allowedHosts: true,
      open: false,
      proxy: mergedProxy,
    }},
    preview: {{
      ...((baseCfg && typeof baseCfg.preview === 'object' && baseCfg.preview) || {{}}),
      host: '0.0.0.0',
      port: {int(frontend_port)},
      strictPort: true,
      allowedHosts: true,
    }},
  }};
}}
"""
