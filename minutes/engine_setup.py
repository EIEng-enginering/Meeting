"""First-run download of the speech engine (whisper.cpp, MIT) and the English speech model (OpenAI Whisper, MIT).
Nothing is downloaded until the person agrees. Each file is used only if its size and SHA-256 are exactly the expected ones.

Sizes and fingerprints were read from the publishers on 2026-12-13 (GitHub release b5907; huggingface.co/ggerganov/whisper.cpp)."""
from __future__ import annotations

import hashlib
import os
import urllib.request
import zipfile
from pathlib import Path

ENGINE_ZIP = {'name': 'whisper-bin-x64.zip', 'size': 9168428, 'sha256': 'ecca07b277d943e9b9f4712856a144b857271a6b333104e511e1988e80db582b',
              'url': 'https://github.com/ggml-org/whisper.cpp/releases/download/b5907/whisper-bin-x64.zip'}
MODEL = {'name': 'ggml-small.en.bin', 'size': 487614201, 'sha256': 'c6138d6d58ecc8322097e0f987c32f1be8bb0a18532a3f88f734d1bbf9c41e5d',
         'url': 'https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-small.en.bin'}
# Tells voices apart, to name who is speaking: WeSpeaker ResNet34 trained on VoxCeleb (CC BY 4.0), as packaged by the sherpa-onnx project.
# Size and fingerprint read from GitHub on 2026-12-14.
SPEAKER = {'name': 'wespeaker_en_voxceleb_resnet34_LM.onnx', 'size': 26530589, 'sha256': 'ce2c5db3fb2c438f1d58de35577c951bc27ea0d41ef74968de4a480a1a59e39b',
           'url': 'https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx'}


class EngineSetupError(RuntimeError):
    pass


def total_bytes() -> int:
    return ENGINE_ZIP['size'] + MODEL['size']


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def fetch(item: dict, folder: Path, *, progress=None, cancel=None, opener=urllib.request.urlopen) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / item['name']
    if out.exists() and out.stat().st_size == item['size'] and _sha256(out) == item['sha256']:
        return out
    part = out.with_name(out.name + '.part')
    digest, done = hashlib.sha256(), 0
    try:
        with opener(urllib.request.Request(item['url'], headers={'User-Agent': 'EIE-Minutes'}), timeout=60) as reply, open(part, 'wb') as f:
            while True:
                if cancel is not None and cancel():
                    raise EngineSetupError('Download stopped.')
                block = reply.read(1 << 20)
                if not block:
                    break
                done += len(block)
                if done > item['size']:
                    raise EngineSetupError(f"{item['name']} is larger than expected. It was not used.")
                digest.update(block)
                f.write(block)
                if progress is not None:
                    progress(item['name'], done, item['size'])
        if done != item['size'] or digest.hexdigest() != item['sha256']:
            raise EngineSetupError(f"{item['name']} did not arrive as expected (size or fingerprint differs). It was not used.")
        os.replace(part, out)
    except OSError as exc:
        raise EngineSetupError(f"Could not download {item['name']}. Check the internet connection and free disk space.") from exc
    finally:
        part.unlink(missing_ok=True)
    return out


def unpack(zip_path: Path, folder: Path) -> Path:
    """Takes only the program and its libraries, by plain file name, so nothing can be written outside `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            name = info.filename.replace('\\', '/').rsplit('/', 1)[-1]
            if info.is_dir() or not (name.lower() == 'whisper-cli.exe' or name.lower().endswith('.dll')) or info.file_size > 200 * 1024 * 1024:
                continue
            (folder / name).write_bytes(z.read(info))
    binary = folder / 'whisper-cli.exe'
    if not binary.is_file():
        raise EngineSetupError('The download did not contain whisper-cli.exe.')
    return binary


def speaker_model(data_root) -> Path:
    return Path(data_root) / 'engine' / 'speaker' / SPEAKER['name']


def install_speaker(data_root, *, progress=None, cancel=None) -> Path:
    return fetch(SPEAKER, speaker_model(data_root).parent, progress=progress, cancel=cancel)


def install(data_root, *, progress=None, cancel=None) -> tuple[Path, Path]:
    """Downloads both and returns (program, model)."""
    folder = Path(data_root) / 'engine'
    archive = fetch(ENGINE_ZIP, folder / 'download', progress=progress, cancel=cancel)
    model = fetch(MODEL, folder / 'model', progress=progress, cancel=cancel)
    return unpack(archive, folder / 'whisper'), model
