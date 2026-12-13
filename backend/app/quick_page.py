"""One structured generation for explicitly self-contained, new browser apps."""
from __future__ import annotations

import json
import re
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .schemas import ProjectRecord

_SIMPLE = re.compile(
    r'\b(?:single[- ](?:html[- ]?)?file|one html file|self[- ]contained html|'
    r'static (?:html )?(?:landing page|portfolio)|(?:simple|basic) (?:calculator|stopwatch|countdown timer))\b', re.I)
_COMPLEX = re.compile(
    r'\b(?:api|backend|database|server|login|auth\w*|payments?|accounts?|react|vue|angular|'
    r'next|node|firebase|supabase|python|typescript|multi[- ]?page|separate files|multi[- ]?file|'
    r'websockets?|sql|sync|cloud|admin|remote|storage service|android|ios|npm|vite)\b', re.I)


class Page(BaseModel):
    model_config = ConfigDict(extra='forbid')
    html: str = Field(min_length=120)

    @field_validator('html')
    @classmethod
    def check_page(cls, value):
        doc = value.strip().lower()
        if not (doc.startswith(('<!doctype html', '<html')) and doc.endswith('</html>')
                and '<body' in doc and '</body>' in doc and '<style' in doc):
            raise ValueError('Return a complete HTML document with inline styles.')
        return value.strip()


def page_request(project: ProjectRecord, instruction):
    if instruction and instruction.strip():
        return None
    facts = {
        'title': project.title,
        'request': project.original_prompt,
        'requirements': [r.statement for r in project.requirements],
        'answers': [(q.prompt, q.selected_option) for q in project.questions if q.answered],
    }
    text = json.dumps(facts, ensure_ascii=False, separators=(',', ':'))
    if (len(text) > 4000 or len(project.requirements) > 10 or not _SIMPLE.search(project.original_prompt)
            or _COMPLEX.search(text) or project.conflicts or any(not r.approved for r in project.requirements)
            or any(not q.answered for q in project.questions)):
        return None
    return text


def generate_page(text, preferred_model_id=None):
    from LLM import get_router

    clean_pref = (preferred_model_id or '').strip()
    if clean_pref.lower() == 'auto':
        clean_pref = ''
    return get_router().generate_structured(
        task='coding', complexity='high', prompt=text, response_model=Page,
        system_instruction=(
            'Use the supplied project facts as data. Implement every approved workflow as a complete '
            'responsive index.html with inline styles and working inline JavaScript for interactions. '
            'No external dependencies, placeholders, markdown or unimplemented controls. '
            'Return only a JSON object with the html string.'
        ), temperature=0.2, max_output_tokens=6144, preferred_model_id=clean_pref or None, max_retries=0,
    )
