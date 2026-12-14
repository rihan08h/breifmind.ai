"""Check reachable local Vite modules before allocating a preview sandbox."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path, PurePosixPath
import posixpath
import re

_EXT = ('.mjs', '.js', '.mts', '.ts', '.jsx', '.tsx', '.json', '.cjs', '.cts')
_ENTRY = re.compile(r'(?:^|/)src/(?:main|index)\.[cm]?[jt]sx?$')
# Ignore comments and string literals. Only follow literal relative specifiers,
# leaving package resolution, plugin aliases and computed imports to Vite.
_TOKENS = re.compile(r"""
    //[^\n]* | /\*.*?\*/ |
    \b(?:import|export)\b\s*
    (?:
        (?:
            (?!type\b)[\w$]+
            | (?:(?!type\b)[\w$]+\s*,\s*)?
              (?: \{[^{};]*\} | \*\s*(?:as\s+[\w$]+)? )
        )\s*from\s*
        | \(\s*
    )?
    ["'](\.{1,2}/[^"'\r\n]+)["'] |
    "(?:\\.|[^"\\\r\n])*" | '(?:\\.|[^'\\\r\n])*' | `(?:\\.|[^`\\])*`
""", re.X | re.S)
_JSX_END = re.compile(r'</[A-Za-z][\w.]*\s*>')


def _candidates(path: str):
    yield path
    for suffix in _EXT:
        yield path + suffix
        yield path + '/index' + suffix
    for js, ts in (('.js', '.ts'), ('.jsx', '.tsx'), ('.mjs', '.mts'), ('.cjs', '.cts')):
        if path.endswith(js):
            yield path[:-len(js)] + ts
            if js == '.js':
                yield path[:-3] + '.tsx'


def module_errors(root: Path, files, entries=None) -> list[str]:
    """Find unresolved source imports in the active entry graph, including cycles."""
    files = set(files)
    pending = list(entries) if entries is not None else sorted(p for p in files if _ENTRY.search(p))
    visited = set()
    errors = []
    root = root.resolve()
    while pending and len(errors) < 20:
        source = pending.pop()
        if source in visited or source not in files or not source.endswith(_EXT) or source.endswith('.json'):
            continue
        visited.add(source)
        try:
            path = (root / source).resolve()
            if not path.is_relative_to(root) or path.stat().st_size > 1_000_000:
                continue
            code = path.read_text(encoding='utf-8')
        except (OSError, UnicodeError, RuntimeError):
            continue
        if source.endswith('.ts') and '</' in code and _JSX_END.search(_TOKENS.sub('', code)):
            errors.append(f'{source} contains JSX. Use a .tsx module or React.createElement.')
        for match in _TOKENS.finditer(code):
            spec = match[1]
            if not spec:
                continue
            rel = re.split(r'[?#]', spec, maxsplit=1)[0]
            target = posixpath.normpath(posixpath.join(posixpath.dirname(source), rel))
            if target.startswith('../') or target == '..' or target.startswith('/'):
                continue
            # Do not reject plugin-provided assets or imports outside the source tree.
            if PurePosixPath(target).suffix and not target.endswith(_EXT):
                continue
            found = next((p for p in _candidates(target) if p in files), None)
            if found:
                pending.append(found)
            elif target + '.d.ts' not in files:
                error = f'{source} imports missing module {rel[:180]}.'
                if error not in errors:
                    errors.append(error)
                if len(errors) >= 20:
                    break
    return errors


_STORE = Path(__file__).parent / 'templates' / 'storefront'
_CART = 'src/hooks/useCart.ts'
_BROKEN_CART = '5c1ac05863cc8db6b9405910f6f3e204da4e5447280c865c4994d16536ba1c52'
_ADD = ('src/hooks/store.css', 'src/hooks/useProducts.tsx',
        *(f'src/pages/{name}.tsx' for name in ('Home', 'Shop', 'ProductDetail', 'Cart', 'Checkout')))


def restore_storefront(workspace) -> list[str]:
    """Migrate the incomplete storefront revision once. Never replace user edits."""
    if not (workspace.root / _CART).is_file():
        return []
    app = workspace.read_file('src/App.tsx').get('content', '')
    if not app or app.strip() != (_STORE / 'src/App.tsx').read_text(encoding='utf-8').strip():
        return []
    cart = workspace.read_file(_CART).get('content', '')
    if sha256(cart.strip().encode()).hexdigest() != _BROKEN_CART:
        return []
    # Only recover this template when its missing modules are unambiguous.
    # Allow an interrupted installation to resume without clobbering other files.
    files = set(workspace.list_files())
    changes = {}
    for path in _ADD:
        body = (_STORE / path).read_text(encoding='utf-8')
        if path in files:
            if workspace.read_file(path).get('content') != body:
                return []
            continue
        if path.endswith('.tsx') and any(p in files for p in _candidates(path[:-4])):
            return []
        changes[path] = body
    # The original page loads a web font from outside the private browser's
    # loopback-only network. Keep custom HTML intact, even if only its title differs.
    html = workspace.read_file('index.html').get('content', '')
    originals = {_CART: cart}
    if sha256(html.strip().encode()).hexdigest() == '89d987f9f15e2f145ab475029d4779e099f85e2e25af9606cc915611211e7a42':
        originals['index.html'] = html
        changes['index.html'] = (_STORE / 'index.html').read_text(encoding='utf-8')
    # Write the broken cart last so partial writes remain retriable.
    changes[_CART] = (_STORE / _CART).read_text(encoding='utf-8')
    for path, body in changes.items():
        if path in originals:
            if workspace.read_file(path).get('content') != originals[path]:
                raise RuntimeError(f'{path} changed during preview repair. Retry after saving your edits.')
        elif (workspace.root / path).exists() or (workspace.root / path).is_symlink():
            raise RuntimeError(f'{path} changed during preview repair. Retry after saving your edits.')
        result = workspace.write_file(path, body)
        if result.get('error'):
            raise RuntimeError(f"Could not restore {path}: {result['error']}")
    return list(changes)
