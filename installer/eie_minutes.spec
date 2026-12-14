# PyInstaller recipe: a folder that runs with no Python installed. Used by tools/build_windows.ps1.
# A folder (not one file) on purpose: the LGPL licence of Qt requires that users can replace the Qt libraries.
from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs

root = Path(SPECPATH).parent

analysis = Analysis(
    [str(root / 'installer' / 'launch.py')],
    pathex=[str(root)],
    datas=[(str(root / 'minutes' / 'resources'), 'minutes/resources')],
    binaries=collect_dynamic_libs('sherpa_onnx'),            # the voice matcher's own libraries (the model is downloaded by the user)
    hiddenimports=['keyring.backends.Windows', 'win32ctypes.core', 'sherpa_onnx', 'sherpa_onnx.lib._sherpa_onnx'],
    excludes=['tkinter', 'PySide6.QtPdf', 'PySide6.QtPdfWidgets', 'PySide6.QtWebEngineCore', 'PySide6.QtWebEngineWidgets',
              'PySide6.QtCharts', 'PySide6.QtDataVisualization', 'PySide6.QtGraphs', 'PySide6.QtQuick', 'PySide6.QtQuick3D', 'PySide6.QtQml'],
)
# Parts of Qt that are picked up but not used. Qt Virtual Keyboard is GPL only, so it must never be shipped;
# the rest (Quick, Qml, Pdf, software OpenGL) only make the program bigger and add licences to track.
UNUSED = ('virtualkeyboard', 'qt6quick', 'qt6qml', 'qt6pdf', 'qpdf.dll', 'opengl32sw')
analysis.binaries = [entry for entry in analysis.binaries if not any(word in entry[0].lower() for word in UNUSED)]
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name='EIE Minutes', console=False,
          icon=str(root / 'minutes' / 'resources' / 'icon.ico'), upx=False)
COLLECT(exe, analysis.binaries, analysis.datas, name='EIE Minutes', upx=False)
