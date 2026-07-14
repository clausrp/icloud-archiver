# -*- mode: python ; coding: utf-8 -*-
#
# PyInstaller spec file for icloud-archiver.
# Build with:   pyinstaller icloud_archiver.spec
#
# The resulting binary is placed in dist/icloud-archiver  (macOS/Linux)
# or dist\icloud-archiver.exe  (Windows).

import sys
import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

here = Path(SPECPATH)  # noqa: F821 — PyInstaller injects SPECPATH

# Collect the certifi CA bundle so SSL works without a system Python install
import certifi
certifi_datas = [(certifi.where(), "certifi")]

# fido2 (used by pyicloud for FIDO2/WebAuthn auth) ships a data file that
# PyInstaller won't detect automatically — bundle it explicitly.
import fido2 as _fido2
import os as _os
_fido2_dir = _os.path.dirname(_fido2.__file__)
fido2_datas = [(_os.path.join(_fido2_dir, "public_suffix_list.dat"), "fido2")]

# ---------------------------------------------------------------------------
# Hidden imports — packages that PyInstaller misses via static analysis
# ---------------------------------------------------------------------------

hidden_imports = [
    # keyring backends
    "keyring.backends.macOS",
    "keyring.backends.Windows",
    "keyring.backends.SecretService",
    "keyring.backends.chainer",
    "keyring.backends.fail",
    "keyrings.alt.file",
    "keyrings.alt.Gnome",
    # pyicloud dynamic service loading
    "pyicloud.services.photos",
    "pyicloud.services.photos_legacy",
    "pyicloud.services.drive",
    "pyicloud.services.findmyiphone",
    "pyicloud.services.calendar",
    "pyicloud.services.contacts",
    "pyicloud.services.account",
    "pyicloud.common.cloudkit.client",
    # geopy geocoder
    "geopy.geocoders.nominatim",
    "geopy.adapters",
    # cryptography / fido2 used by pyicloud auth
    "cryptography.hazmat.primitives.ciphers.algorithms",
    "cryptography.hazmat.primitives.ciphers.modes",
    "cryptography.hazmat.backends.openssl.backend",
    # Pillow image plugins needed for HEIC/JPEG/PNG
    "PIL.JpegImagePlugin",
    "PIL.PngImagePlugin",
    "PIL._imaging",
    # pydantic v2 validators
    "pydantic.v1",
    # click
    "click",
]

# ---------------------------------------------------------------------------
# Data files
# ---------------------------------------------------------------------------

datas = (
    certifi_datas
    + fido2_datas
    + collect_data_files("pyicloud")
    + collect_data_files("geopy")
    + collect_data_files("fido2")
)

# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------

a = Analysis(
    [str(here / "icloud_archiver.py")],
    pathex=[str(here)],
    binaries=[],
    datas=datas,
    hiddenimports=hidden_imports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "scipy", "test"],
    noarchive=False,
)

pyz = PYZ(a.pure)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="icloud-archiver",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,   # CLI app — keep the terminal window
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    # Windows-only: add an icon if you have one
    # icon="assets/icon.ico",
)
