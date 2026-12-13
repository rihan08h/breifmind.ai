from types import SimpleNamespace
from app import starters


def test_browser_preview_is_opt_in_and_requires_auth(monkeypatch):
    monkeypatch.setenv('BRIEFMIND_BROWSER_PREVIEW', '1')
    monkeypatch.setenv('AUTH_REQUIRED', 'false')
    assert not starters.browser_enabled()
    monkeypatch.setenv('AUTH_REQUIRED', 'true')
    assert starters.browser_enabled()
    monkeypatch.delenv('BRIEFMIND_BROWSER_PREVIEW')
    assert not starters.browser_enabled()


def test_browser_preview_only_accepts_unchanged_starters(monkeypatch):
    monkeypatch.setenv('BRIEFMIND_QUICK_PAGE', '1')
    for prompt in ('todo', 'calculator', 'dashboard', 'portfolio', 'landing page'):
        project = SimpleNamespace(id='abc', original_prompt=prompt)
        spec = starters.match(prompt, 'fast', None)
        model = 'local:starter-' + spec[0]
        files = starters.files(spec, project.id)
        ws = SimpleNamespace(read_file=lambda path: {'content': files[path]})
        doc = starters.browser_document(project, model, ws)
        assert 'Content-Security-Policy' in doc and 'src="metrics.js"' not in doc
        assert not starters.browser_document(project, 'other', ws)
        for name in files:
            files[name] += 'x'
            assert not starters.browser_document(project, model, ws)
            files[name] = files[name][:-1]
