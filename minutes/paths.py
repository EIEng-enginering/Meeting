"""Where the program keeps things."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = 'EIE Minutes'
APP_VERSION = '1.0.0'
PACKAGE = Path(__file__).resolve().parent
RESOURCES = PACKAGE / 'resources'


def program_folder() -> Path:
    return Path(sys.executable).parent if getattr(sys, 'frozen', False) else PACKAGE.parent


def default_data_root() -> Path:
    """1. the EIE_MINUTES_DATA environment variable; 2. datadir.txt beside the program (the installer writes it);
    3. %LOCALAPPDATA%\\EIE Minutes."""
    override = os.environ.get('EIE_MINUTES_DATA')
    if override:
        return Path(override)
    try:
        chosen = (program_folder() / 'datadir.txt').read_text(encoding='utf-8-sig').strip()
    except OSError:
        chosen = ''
    if chosen:
        return Path(os.path.expandvars(chosen))
    return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local') / APP_NAME
