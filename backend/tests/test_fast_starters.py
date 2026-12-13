from types import SimpleNamespace
from unittest.mock import patch

from app import starters
from app.ai_interface import BRIEF_SECTIONS, extract_initial_requirements


def test_starters_require_approval_and_exact_scope():
    for name in ('todo app', 'shopping list', 'checklist', 'task list', 'calculator',
                 'portfolio', 'landing page', 'dashboard'):
        prompt = 'Build a basic ' + name
        with patch('app.ai_interface._generate_structured', side_effect=AssertionError):
            result = extract_initial_requirements(prompt, agent_mode='fast')
        assert result.model_used.startswith('local:starter-') and not result.questions
        project = SimpleNamespace(original_prompt=prompt, conflicts=[], sections=[],
                                  requirements=result.requirements, questions=[])
        assert not starters.eligible(project, None, 'fast', None)
        req = project.requirements[0]
        req.approved, req.status = True, 'CONFIRMED'
        spec = starters.eligible(project, None, 'fast', 'auto')
        assert spec
        files = starters.files(spec, 'p')
        assert files['index.html'].strip().endswith('</html>') and '__TITLE__' not in files['index.html']
        assert ('metrics.js' in files) == (name == 'dashboard')
        if name == 'todo app':
            assert files != starters.files(spec, 'other')
        assert len(starters.brief(spec, BRIEF_SECTIONS)) == 12
        assert not starters.eligible(project, 'use React', 'fast', None)
        assert not starters.eligible(project, None, 'planning', None)
        assert not starters.eligible(project, None, 'fast', 'groq-code')
        req.statement += ' Add authentication.'
        assert not starters.eligible(project, None, 'fast', None)


def test_advanced_requests_continue_to_use_agents(monkeypatch):
    for prompt in ('Build an e-commerce application', 'Build a full-stack SaaS',
                   'Create a dashboard with PostgreSQL', 'Make a React calculator',
                   'Build a todo app with sync', 'Build a portfolio for Sam'):
        assert not starters.match(prompt, 'fast', None)
    monkeypatch.setenv('BRIEFMIND_QUICK_PAGE', '0')
    assert not starters.match('calculator', 'fast', None)
