"""Minutes to Word and PDF, through templates the customer can change. All meeting text is data: it is placed as plain text.

Rules that hold in both formats:
* until the minutes are approved every page is marked DRAFT;
* an AI item whose quote was not found is never listed as a decision or action; it goes under "Not supported: check".
"""
from __future__ import annotations

import html
import io
import re
import shutil
from datetime import datetime
from pathlib import Path

from .meetings import TYPES
from .paths import RESOURCES

NOT_STATED = 'Not stated'
NONE_RECORDED = 'None recorded.'
DOCX_TEMPLATE = 'minutes_template.docx'
HTML_TEMPLATE = 'minutes_template.html'
_BAD_XML = re.compile(r'[^\t\n\r\x20-퟿-�\U00010000-\U0010ffff]')
_PLACEHOLDER = re.compile(r'\{\{\s*([a-z_]+)\s*\}\}')
BLOCKS = ('agenda', 'summary', 'topics', 'decisions', 'actions', 'questions', 'unsupported', 'checks')
HEADINGS = {'unsupported': 'Not supported: check (not agreed)', 'checks': 'Things to check'}


class ExportError(RuntimeError):
    pass


def templates_folder(data_root) -> Path:
    """The customer's own copies. A missing one is put back from the program's default."""
    folder = Path(data_root) / 'templates'
    folder.mkdir(parents=True, exist_ok=True)
    for name in (DOCX_TEMPLATE, HTML_TEMPLATE):
        if not (folder / name).exists():
            shutil.copyfile(RESOURCES / 'templates' / name, folder / name)
    return folder


def reset_templates(data_root) -> Path:
    """Puts the defaults back, keeping the customer's files under another name."""
    folder = Path(data_root) / 'templates'
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    for name in (DOCX_TEMPLATE, HTML_TEMPLATE):
        path = folder / name
        if path.exists():
            path.rename(folder / f'{path.stem}.old-{stamp}{path.suffix}')
    return templates_folder(data_root)


def document_model(meeting: dict, content: dict, approved: dict | None) -> dict:
    details = meeting.get('details') or {}
    fields = {'title': meeting.get('title', ''), 'type': TYPES.get(meeting.get('type'), 'Other')}
    fields['date'] = details.get('date') or str(meeting.get('created', ''))[:10] or NOT_STATED
    for key in ('place', 'chair', 'minute_taker', 'attendees', 'apologies', 'interests', 'next_meeting'):
        lines = [' '.join(line.split()).strip(' ,;') for line in str(details.get(key) or '').splitlines()]
        fields[key] = ', '.join(line for line in lines if line) or NOT_STATED
    if approved:
        fields['status'] = f"Approved by {approved.get('by') or NOT_STATED} on {str(approved.get('utc', ''))[:10]}"
    else:
        fields['status'] = 'DRAFT - not yet approved'

    unsupported = []

    def usable(section: str, text_of):
        out = []
        for item in content.get(section, []):
            text = text_of(item)
            if item.get('origin') != 'person' and not item.get('supported'):
                unsupported.append(f'{section[:-1].title()}: {text[0] if isinstance(text, tuple) else text}')
                continue
            note = '' if approved or item.get('accepted') else ' (not yet accepted)'
            out.append((text[0] + note, *text[1:]) if isinstance(text, tuple) else text + note)
        return out

    model = {
        'fields': fields,
        'draft': not approved,
        'agenda': [' '.join(line.split()) for line in str(details.get('agenda') or '').splitlines() if line.strip()],
        'summary': content.get('summary', '').strip(),
        'topics': [(t.get('title', ''), t.get('summary', '')) for t in content.get('topics', [])],
        'decisions': usable('decisions', lambda i: i.get('text', '')),
        'actions': usable('actions', lambda i: (i.get('what', ''), i.get('who') or NOT_STATED, i.get('due') or NOT_STATED)),
        'questions': usable('questions', lambda i: i.get('text', '')),
    }
    model['unsupported'] = [] if approved else unsupported
    model['checks'] = [] if approved else [(c.get('text', ''), c.get('reason', '')) for c in content.get('checks', [])]
    return model


def _clean(text) -> str:
    return _BAD_XML.sub('', str(text))


# ------------------------------------------------------------------------------------------------ Word
def to_docx(model: dict, template: Path, out: Path) -> None:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor
    try:
        document = Document(str(template))
    except Exception as exc:
        raise ExportError(f'The Word template could not be opened: {template}') from exc
    styles = {s.name for s in document.styles}

    def style(name: str) -> str | None:
        return name if name in styles else None

    def all_paragraphs(container):
        yield from container.paragraphs
        for table in container.tables:
            for row in table.rows:
                for cell in row.cells:
                    yield from all_paragraphs(cell)

    def fill_inline(paragraph) -> None:
        def value(match):
            return _clean(model['fields'].get(match.group(1), match.group(0)))
        for run in paragraph.runs:                                   # keeps the formatting when a mark sits in one run
            if '{{' in run.text:
                run.text = _PLACEHOLDER.sub(value, run.text)
        if _PLACEHOLDER.search(paragraph.text) and any(m.group(1) in model['fields'] for m in _PLACEHOLDER.finditer(paragraph.text)):
            joined = _PLACEHOLDER.sub(value, ''.join(r.text for r in paragraph.runs))
            for run in paragraph.runs[1:]:
                run.text = ''
            paragraph.runs[0].text = joined

    def fill_block(paragraph, name: str) -> None:
        def add(text: str, style_name: str | None = None):
            return paragraph.insert_paragraph_before(_clean(text), style=style(style_name) if style_name else None)

        def table(header: tuple, rows: list) -> None:
            grid = document.add_table(rows=1, cols=len(header))
            if style('Table Grid'):
                grid.style = 'Table Grid'
            for cell, text in zip(grid.rows[0].cells, header):
                cell.paragraphs[0].add_run(text).bold = True
            for row in rows:
                for cell, text in zip(grid.add_row().cells, row):
                    cell.text = _clean(text)
            paragraph._p.addprevious(grid._tbl)

        value = model[name]
        if name in ('unsupported', 'checks'):
            if not value:
                return
            add(HEADINGS[name], 'Heading 1')
        if name == 'summary':
            add(value or NOT_STATED)
        elif name == 'topics':
            for title, summary in value:
                add(title or 'Topic', 'Heading 2')
                add(summary or NOT_STATED)
            if not value:
                add(NONE_RECORDED)
        elif name == 'actions':
            if value:
                table(('Action', 'Owner', 'Due'), value)
            else:
                add(NONE_RECORDED)
        elif name == 'checks':
            table(('Check', 'Why'), value)
        else:
            for text in value:
                add(text, 'List Number' if name == 'agenda' else 'List Bullet')
            if not value:
                add(NOT_STATED if name == 'agenda' else NONE_RECORDED)

    for paragraph in list(document.paragraphs):
        match = _PLACEHOLDER.fullmatch(paragraph.text.strip())
        if match and match.group(1) in BLOCKS:
            fill_block(paragraph, match.group(1))
            paragraph._p.getparent().remove(paragraph._p)
        else:
            fill_inline(paragraph)
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                for paragraph in all_paragraphs(cell):
                    fill_inline(paragraph)
    for section in document.sections:
        headers = [section.header] + ([section.first_page_header] if section.different_first_page_header_footer else [])
        for header in headers + [section.footer]:
            for paragraph in all_paragraphs(header):
                fill_inline(paragraph)
        if model['draft']:
            for header in headers:
                header.is_linked_to_previous = False
                mark = header.add_paragraph()
                mark.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = mark.add_run('DRAFT - not yet approved')
                run.bold, run.font.size, run.font.color.rgb = True, Pt(20), RGBColor(0xC0, 0x00, 0x00)
    made = io.BytesIO()                       # built in memory first, so a failure never leaves half a document behind
    document.save(made)
    try:
        Path(out).write_bytes(made.getvalue())
    except OSError as exc:
        raise ExportError('Could not save that file. Close it in Word if it is open, then try again.') from exc


# ------------------------------------------------------------------------------------------------ PDF
def _escape(text) -> str:
    return html.escape(_clean(text)).replace('\n', '<br/>')


def fill_html(model: dict, template_text: str) -> str:
    def table(header, rows):
        head = ''.join(f'<th align="left">{_escape(h)}</th>' for h in header)
        body = ''.join('<tr>' + ''.join(f'<td>{_escape(c)}</td>' for c in row) + '</tr>' for row in rows)
        return f'<table border="1" cellspacing="0" cellpadding="5" width="100%"><tr>{head}</tr>{body}</table>'

    def block(name: str) -> str:
        value = model[name]
        if name in ('unsupported', 'checks'):
            if not value:
                return ''
            inner = table(('Check', 'Why'), value) if name == 'checks' else '<ul>' + ''.join(f'<li>{_escape(v)}</li>' for v in value) + '</ul>'
            return f'<h2>{_escape(HEADINGS[name])}</h2>{inner}'
        if name == 'summary':
            return f'<p>{_escape(value or NOT_STATED)}</p>'
        if name == 'topics':
            return ''.join(f'<h3>{_escape(t or "Topic")}</h3><p>{_escape(s or NOT_STATED)}</p>' for t, s in value) or f'<p>{NONE_RECORDED}</p>'
        if name == 'actions':
            return table(('Action', 'Owner', 'Due'), value) if value else f'<p>{NONE_RECORDED}</p>'
        if not value:
            return f'<p>{NOT_STATED if name == "agenda" else NONE_RECORDED}</p>'
        tag = 'ol' if name == 'agenda' else 'ul'
        return f'<{tag}>' + ''.join(f'<li>{_escape(v)}</li>' for v in value) + f'</{tag}>'

    def value_of(match):
        name = match.group(1)
        if name in BLOCKS:
            return block(name)
        return _escape(model['fields'][name]) if name in model['fields'] else match.group(0)

    return _PLACEHOLDER.sub(value_of, template_text)


def to_pdf(model: dict, template: Path, out: Path) -> None:
    from PySide6.QtCore import QMarginsF, QRectF, QSizeF, Qt
    from PySide6.QtGui import QAbstractTextDocumentLayout, QColor, QFont, QPageLayout, QPageSize, QPainter, QPalette, QPdfWriter, QTextDocument

    class Document(QTextDocument):
        def loadResource(self, kind, url):      # a template or meeting text must never make the program read other files
            return None

    try:
        text = Path(template).read_text(encoding='utf-8-sig')
    except (OSError, UnicodeError) as exc:
        raise ExportError(f'The PDF template could not be read: {template}') from exc
    try:
        with open(out, 'wb'):
            pass
    except OSError as exc:
        raise ExportError('Could not save that file. Close it if it is open, then try again.') from exc

    writer = QPdfWriter(str(out))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(18, 16, 18, 16), QPageLayout.Unit.Millimeter)
    writer.setResolution(144)
    writer.setTitle(_clean(model['fields']['title']))
    writer.setCreator('EIE Minutes')

    width, height = writer.width(), writer.height()
    footer_height = 40
    body_height = height - footer_height
    document = Document()
    document.documentLayout().setPaintDevice(writer)
    document.setDefaultFont(QFont('Segoe UI', 10))
    document.setPageSize(QSizeF(width, body_height))
    document.setHtml(fill_html(model, text))

    painter = QPainter(writer)
    try:
        pages = document.pageCount()
        for page in range(pages):
            if page:
                writer.newPage()
            painter.save()
            painter.translate(0, -page * body_height)
            # Black ink whatever the screen theme: with Windows in dark mode the default text colour is white, on white paper.
            context = QAbstractTextDocumentLayout.PaintContext()
            context.palette.setColor(QPalette.ColorRole.Text, QColor('black'))
            context.clip = QRectF(0, page * body_height, width, body_height)
            painter.setClipRect(context.clip)
            document.documentLayout().draw(painter, context)
            painter.restore()
            painter.setFont(QFont('Segoe UI', 8))
            painter.setPen(QColor('#555555'))
            painter.drawText(QRectF(0, body_height, width, footer_height), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                             ('DRAFT - not yet approved    ' if model['draft'] else '') + f'Page {page + 1} of {pages}')
            if model['draft']:
                painter.save()
                painter.translate(width / 2, height / 2)
                painter.rotate(-45)
                painter.setFont(QFont('Segoe UI', 90, QFont.Weight.Bold))
                painter.setPen(QColor(192, 0, 0, 48))
                painter.drawText(QRectF(-width, -200, 2 * width, 400), Qt.AlignmentFlag.AlignCenter, 'DRAFT')
                painter.restore()
    finally:
        painter.end()
