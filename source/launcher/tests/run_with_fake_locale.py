"""Starts installer.py with a pretend Windows locale (state file in FSN_FAKE_LOCALE). Same command line as installer.py."""
import os, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(Path(__file__).resolve().parent))
import installer as I
from fake_locale import FileLocale
I.WindowsLocale = lambda: FileLocale(os.environ['FSN_FAKE_LOCALE'])
sys.exit(I.main())
