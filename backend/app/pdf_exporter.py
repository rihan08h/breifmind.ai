from pathlib import Path
import re
from jinja2 import Environment, FileSystemLoader, select_autoescape
from fpdf import FPDF

from .schemas import ProjectRecord

TEMPLATES_DIR = Path(__file__).parent / 'templates'
_jinja_env = Environment(
    loader=FileSystemLoader(str(TEMPLATES_DIR)),
    autoescape=select_autoescape(['html', 'xml']),
)


def _ascii_safe(text: str) -> str:
    """Sanitize Unicode punctuation to Latin-1 safe text for standard Helvetica PDF fonts."""
    replacements = {
        '—': '-',
        '–': '-',
        '•': '-',
        '“': '"',
        '”': '"',
        '‘': "'",
        '’': "'",
        '→': '->',
        '✓': '[OK]',
        '×': 'x',
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    return text.encode('latin-1', errors='replace').decode('latin-1')


def render_brief_html(project: ProjectRecord) -> str:
    template = _jinja_env.get_template('brief.html')
    return template.render(project=project)


def render_brief_markdown(project: ProjectRecord) -> str:
    lines = [
        f'# {project.title}',
        '',
        f'- **Domain:** {project.domain}',
        f'- **Clarity Score:** {project.clarity_score}%',
        f'- **Stage:** {project.stage}',
        f'- **PM Owner:** {project.pm_owner}',
        f'- **Engineering Lead:** {project.eng_lead}',
        '',
        '---',
        '',
    ]

    for sec in project.sections:
        lines.append(f'## {sec.number:02d}. {sec.title}')
        lines.append('')
        lines.append(sec.content)
        lines.append('')

    return '\n'.join(lines)


def render_brief_pdf_bytes(project: ProjectRecord) -> bytes:
    """Render PDF via Jinja2 + WeasyPrint when available, falling back to fpdf2."""
    try:
        import weasyprint  # type: ignore[import-not-found]

        html = render_brief_html(project)
        return weasyprint.HTML(string=html).write_pdf()
    except Exception:
        pass

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=16)
    pdf.add_page()

    # Header Banner
    pdf.set_fill_color(23, 32, 51)
    pdf.rect(10, 10, 190, 26, style='F')

    pdf.set_xy(15, 14)
    pdf.set_font('Helvetica', 'B', 15)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(0, 8, _ascii_safe(project.title), ln=True)

    pdf.set_x(15)
    pdf.set_font('Helvetica', '', 9.5)
    pdf.set_text_color(210, 220, 245)
    meta = (
        f'Domain: {project.domain}  |  Clarity Score: {project.clarity_score}%  '
        f'|  PM: {project.pm_owner}  |  Eng: {project.eng_lead}'
    )
    pdf.cell(0, 6, _ascii_safe(meta), ln=True)

    pdf.ln(8)

    # Requirement Provenance Summary Box
    confirmed = sum(1 for r in project.requirements if r.status == 'CONFIRMED')
    missing = sum(1 for r in project.requirements if r.status == 'MISSING')
    conflicts = sum(1 for c in project.conflicts if not c.resolved)

    pdf.set_fill_color(248, 249, 252)
    pdf.set_draw_color(231, 234, 242)
    pdf.set_font('Helvetica', 'B', 9.5)
    pdf.set_text_color(64, 92, 245)
    summary_line = (
        f'Verified Snapshot: {confirmed} Confirmed  |  '
        f'{missing} Open Gaps  |  {conflicts} Unresolved Conflicts'
    )
    pdf.cell(0, 9, _ascii_safe(summary_line), border=1, fill=True, ln=True)
    pdf.ln(5)

    # 12 Sections
    for sec in project.sections:
        pdf.set_font('Helvetica', 'B', 11.5)
        pdf.set_text_color(23, 32, 51)
        pdf.cell(0, 7, _ascii_safe(f'{sec.number:02d}. {sec.title}'), ln=True)

        pdf.set_draw_color(64, 92, 245)
        y = pdf.get_y()
        pdf.line(10, y, 42, y)
        pdf.ln(2.5)

        clean_body = re.sub(r'[#*`>]', '', sec.content).strip()
        pdf.set_font('Helvetica', '', 9.5)
        pdf.set_text_color(54, 65, 88)
        pdf.multi_cell(0, 5.2, _ascii_safe(clean_body))
        pdf.ln(4)

    return bytes(pdf.output())
