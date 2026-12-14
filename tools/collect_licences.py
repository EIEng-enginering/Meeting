"""Copies the licence texts of what is shipped into the built program. Usage: python tools/collect_licences.py DIST_FOLDER"""
import importlib.metadata as md
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHIPPED = ['PySide6', 'PySide6_Essentials', 'PySide6_Addons', 'shiboken6', 'cryptography', 'cffi', 'pycparser', 'keyring', 'jaraco.classes', 'jaraco.context',
           'jaraco.functools', 'more-itertools', 'pywin32-ctypes', 'python-docx', 'lxml', 'typing_extensions', 'qrcode', 'colorama', 'packaging',
           'numpy', 'sherpa-onnx', 'sherpa-onnx-core']


def main():
    out = Path(sys.argv[1]) / 'licences'
    out.mkdir(parents=True, exist_ok=True)
    none_found = []
    for name in SHIPPED:
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            continue
        found = [f for f in (dist.files or []) if f.name.upper().startswith(('LICENSE', 'LICENCE', 'COPYING'))
                 and 'Commercial' not in f.name]   # we use the open-source licence of Qt, not the paid one
        for f in found:
            source = Path(dist.locate_file(f))
            if source.is_file():
                shutil.copy(source, out / f'{name}-{f.name}')
        if not found:
            none_found.append(f"{name} {dist.version}: {dist.metadata.get('License-Expression') or dist.metadata.get('License') or 'see project page'}")
    python_licence = Path(sys.base_prefix) / 'LICENSE.txt'
    if python_licence.is_file():
        shutil.copy(python_licence, out / 'Python-LICENSE.txt')
    for extra in (ROOT / 'installer' / 'licences').glob('*.txt'):
        shutil.copy(extra, out / extra.name)
    shutil.copy(ROOT / 'docs' / 'THIRD_PARTY_LICENCES.md', out / 'THIRD_PARTY_LICENCES.md')
    (out / 'without-a-licence-file.txt').write_text('\n'.join(none_found) + '\n', encoding='utf-8')
    missing = [n for n in ('lgpl-3.0.txt', 'gpl-3.0.txt') if not (out / n).is_file()]
    if missing:
        print('BEFORE GIVING THIS PROGRAM TO ANYONE: add ' + ' and '.join(missing) + ' (from gnu.org/licenses) to installer/licences.')


if __name__ == '__main__':
    main()
