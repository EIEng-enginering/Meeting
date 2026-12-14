"""Starts the built (no Python needed) program. `--self-test FOLDER` checks that the build has all its parts, without showing anything."""
import os
import sys


def self_test(folder) -> int:
    import traceback
    from pathlib import Path
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    lines = []
    try:
        os.environ['QT_QPA_PLATFORM'] = 'offscreen'
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from minutes import export
        from minutes.app import make_window
        from minutes.paths import RESOURCES
        window = make_window(folder / 'data')
        lines.append('window ok')
        assert (RESOURCES / 'USER_GUIDE.html').is_file() and (RESOURCES / 'icon.ico').is_file()
        templates = export.templates_folder(folder / 'data')
        content = {'summary': 'Self test.', 'topics': [], 'decisions': [], 'actions': [], 'questions': [], 'checks': []}
        model = export.document_model({'title': 'Self test', 'type': 'TEAM', 'created': '2026-01-01T00:00', 'details': {}}, content, None)
        export.to_docx(model, templates / export.DOCX_TEMPLATE, folder / 'test.docx')
        export.to_pdf(model, templates / export.HTML_TEMPLATE, folder / 'test.pdf')
        lines.append('word and pdf ok')
        from minutes.link import certs
        from minutes.link.qr import pairing_qr_matrix
        certs.generate(folder / 'tls')
        assert pairing_qr_matrix({'schema': 'eie.wlink.pair/1', 'test': True})
        lines.append('phone link parts ok')
        from PySide6.QtMultimedia import QMediaPlayer
        QMediaPlayer()
        import keyring
        lines.append('sound ok, key store: ' + type(keyring.get_keyring()).__name__)
        import numpy
        import sherpa_onnx
        from minutes.link import speakers
        from minutes.ui import speakers_dialog
        assert sherpa_onnx.SpeakerEmbeddingExtractorConfig(model='x') is not None
        if os.environ.get('EIE_CHECK_VOICE_MODEL'):          # a data folder that already holds the downloaded voice model
            voice = speakers.VoicePrinter(os.environ['EIE_CHECK_VOICE_MODEL'])
            assert len(voice.print_of(numpy.random.default_rng(1).standard_normal(32000).astype(numpy.float32) * 0.1)) > 100
            lines.append('voice matching ran')
        lines.append('speaker parts ok')
        window.close()
        app.processEvents()
        lines.append('PASSED')
        code = 0
    except BaseException:
        lines.append(traceback.format_exc())
        lines.append('FAILED')
        code = 1
    (folder / 'self-test.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return code


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--self-test':
        raise SystemExit(self_test(sys.argv[2]))
    from minutes.app import main
    raise SystemExit(main())
