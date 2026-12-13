"""Local, user-approved starter builds. Only match complete, unqualified requests."""
from functools import lru_cache
from pathlib import Path
import hashlib
import os
import re

from .schemas import BriefSection

ROOT = Path(__file__).parent / 'templates' / 'fast'
MATCH = re.compile(
    r'(?:please )?(?:(?:build|create|make|generate|design) )?(?:me )?(?:an? )?'
    r'(?:(?:basic|simple|minimal|responsive) )?'
    r'(to[ -]?do(?: list)?|task list|shopping list|checklist|calculator|'
    r'(?:personal )?portfolio|landing page|dashboard)'
    r'(?: (?:app|application|website|site|web app))?[.!]?', re.I)

# The summary is also the contract. Any change sends the build to the agent.
SPECS = {
    'list': ('Add, edit, complete and delete items. Save them in this browser.',
             'Item text and completion state in localStorage.', 'Check blank input, editing and reload.'),
    'calculator': ('Calculate sums, differences, products and quotients with decimals, clear and backspace.',
                   'Two operands and a pending operator in memory.', 'Check decimals, negative results and division by zero.'),
    'portfolio': ('Show a fictional designer profile, selected projects and email contact with editable sample content in the source.',
                  'Static sample profile and project descriptions.', 'Check section links and replace sample details before publishing.'),
    'landing': ('Present a fictional product, features, FAQs and an email link using editable sample content in the source.',
                'Static product copy and contact address.', 'Check the FAQ and replace the sample email before publishing.'),
    'dashboard': ('Show interactive revenue and order charts with a period selector and clearly marked sample data.',
                  'Daily sample revenue and orders in a separate JavaScript file.', 'Switch periods and verify totals and chart values.'),
}


def match(prompt, mode, preferred):
    if ((mode or '').lower() != 'fast' or (preferred or '').strip().lower() not in ('', 'auto')
            or os.getenv('BRIEFMIND_QUICK_PAGE', '1') == '0'):
        return None
    found = MATCH.fullmatch(' '.join(prompt.split()))
    if not found:
        return None
    name = found[1].lower().replace('personal ', '')
    if name.startswith('to'):
        name = 'to-do list'
    kind = {'landing page': 'landing'}.get(name, name)
    if kind not in SPECS:
        kind = 'list'
    return kind, name.capitalize()


def proposal(spec):
    kind, name = spec
    return f'{name}. {SPECS[kind][0]}'


def eligible(project, instruction, mode, preferred):
    spec = match(project.original_prompt, mode, preferred)
    if (not spec or (instruction or '').strip() or project.questions or project.conflicts
            or project.sections or len(project.requirements) != 1):
        return None
    req = project.requirements[0]
    if req.approved and req.status == 'CONFIRMED' and req.statement == proposal(spec):
        return spec


@lru_cache(maxsize=8)
def read(name):
    return (ROOT / name).read_text(encoding='utf-8')


def files(spec, project_id):
    kind, name = spec
    if kind == 'list':
        key = hashlib.sha256(project_id.encode()).hexdigest()[:32]
        return {'index.html': read('list.html').replace('__TITLE__', name).replace('__KEY__', key)}
    html = read('shell.html').replace('__TITLE__', name).replace('__BODY__', read(kind + '.html'))
    result = {'index.html': html}
    if kind == 'dashboard':
        result['metrics.js'] = read('metrics.js')
    return result


def brief(spec, headings):
    kind, name = spec
    flow, data, check = SPECS[kind]
    content = dict(
        overview=f'{name} · browser application using the approved starter.',
        goals=f'Deliver a responsive {name.lower()}. No numerical business targets specified.',
        roles='Visitor using a browser.', permissions='No accounts or role restrictions.',
        functional_reqs=proposal(spec), non_functional_reqs='Responsive layout without external packages.',
        workflows=flow, data_entities=data,
        integrations='No backend. Email links use the visitor’s mail client where present.',
        edge_cases=check, risks_gaps='No server storage or cross-device synchronization.',
        acceptance_criteria=f'Open index.html at phone and desktop widths. {check}')
    return [BriefSection(number=i, key=k, title=t, content=content[k])
            for i, (k, t) in enumerate(headings, 1)]


def browser_enabled():
    return (os.getenv('BRIEFMIND_BROWSER_PREVIEW') == '1'
            and os.getenv('AUTH_REQUIRED', '').strip().lower() in ('1', 'true', 'yes'))


def browser_document(project, model, workspace):
    """Only serve the exact reviewed starter. Never insert user edits into srcdoc."""
    spec = match(project.original_prompt, 'fast', None)
    if not spec or model != 'local:starter-' + spec[0]:
        return None
    expected = files(spec, project.id)
    if any(workspace.read_file(name).get('content') != content
           for name, content in expected.items()):
        return None
    html = expected['index.html']
    if spec[0] == 'list':
        html = html.replace('Could not restore saved items.', 'Preview items last until reload.')
    if 'metrics.js' in expected:
        html = html.replace('<script src="metrics.js"></script>',
                            '<script>' + expected['metrics.js'] + '</script>')
    policy = ("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
              "img-src data:; base-uri 'none'; form-action 'none'")
    return html.replace('<head>', '<head><meta http-equiv="Content-Security-Policy" '
                        f'content="{policy}">', 1)
