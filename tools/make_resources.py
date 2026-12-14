"""Makes the program's own picture files and the default Word template.
Run again only when the icon or the default template changes:  python tools/make_resources.py
The icon is original artwork drawn here: a white page with lines and a red recording dot on a blue square."""
from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
RESOURCES = ROOT / 'minutes' / 'resources'
ANDROID_RES = ROOT / 'phone_app' / 'android' / 'app' / 'src' / 'main' / 'res'
BLUE = '#0b5394'


def draw(size: int):
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter, QPen
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 256, size / 256)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(BLUE))
    p.drawRoundedRect(QRectF(8, 8, 240, 240), 48, 48)
    p.setBrush(QColor('white'))
    p.drawRoundedRect(QRectF(58, 40, 140, 176), 14, 14)
    pen = QPen(QColor(BLUE), 14)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    for y, end in ((82, 172), (116, 172), (150, 130)):
        p.drawLine(84, y, end, y)
    p.setPen(QPen(QColor('white'), 10))
    p.setBrush(QColor('#d93025'))
    p.drawEllipse(QRectF(140, 154, 80, 80))
    p.end()
    return image


def icons() -> None:
    RESOURCES.mkdir(parents=True, exist_ok=True)
    draw(256).save(str(RESOURCES / 'icon.png'))
    draw(256).save(str(RESOURCES / 'icon.ico'), 'ICO')
    for density, size in (('mdpi', 48), ('hdpi', 72), ('xhdpi', 96), ('xxhdpi', 144), ('xxxhdpi', 192)):
        folder = ANDROID_RES / f'mipmap-{density}'
        if folder.is_dir():
            draw(size).save(str(folder / 'ic_launcher.png'))


def word_template() -> None:
    from docx import Document
    from docx.shared import Cm, Pt, RGBColor
    d = Document()
    normal = d.styles['Normal']
    normal.font.name, normal.font.size = 'Calibri', Pt(11)
    for name, size in (('Title', 20), ('Heading 1', 14), ('Heading 2', 12)):
        d.styles[name].font.color.rgb = RGBColor(0x0B, 0x53, 0x94)
        d.styles[name].font.size = Pt(size)
    for section in d.sections:
        section.page_height, section.page_width = Cm(29.7), Cm(21.0)
        section.left_margin = section.right_margin = Cm(2.0)
        section.footer.paragraphs[0].text = '{{title}} - {{status}}'
    d.add_paragraph('Minutes: {{title}}', style='Title')
    d.add_paragraph('{{status}}')
    rows = (('Meeting type', '{{type}}'), ('Date', '{{date}}'), ('Place', '{{place}}'), ('Chair', '{{chair}}'),
            ('Minute taker', '{{minute_taker}}'), ('Attendees', '{{attendees}}'), ('Apologies', '{{apologies}}'),
            ('Declarations of interest', '{{interests}}'), ('Next meeting', '{{next_meeting}}'))
    table = d.add_table(rows=0, cols=2)
    table.style = 'Table Grid'
    for label, mark in rows:
        cells = table.add_row().cells
        cells[0].paragraphs[0].add_run(label).bold = True
        cells[1].text = mark
        cells[0].width, cells[1].width = Cm(3.8), Cm(13.2)
    for heading, mark in (('Agenda', 'agenda'), ('Summary', 'summary'), ('Discussion', 'topics'), ('Decisions', 'decisions'),
                          ('Actions', 'actions'), ('Open questions', 'questions')):
        d.add_paragraph(heading, style='Heading 1')
        d.add_paragraph('{{%s}}' % mark)
    d.add_paragraph('{{unsupported}}')
    d.add_paragraph('{{checks}}')
    d.core_properties.title, d.core_properties.author = 'Minutes', 'EIE Minutes'
    (RESOURCES / 'templates').mkdir(parents=True, exist_ok=True)
    d.save(str(RESOURCES / 'templates' / 'minutes_template.docx'))


if __name__ == '__main__':
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    icons()
    word_template()
    print('icons and Word template written')
