# iCloud Photo Archiver

Downloads photos and videos from iCloud that are older than a configurable number of days, organises them into subfolders on an external drive, and removes them from iCloud (and your iPhone) afterwards.

---

## Features

- **Retention window** — photos newer than N days (default 30) are never touched
- **Smart folders** — uses EXIF metadata to sort into `Year/EventName/`; falls back to `Year/YYYY-MM/` when no event tag is present
- **Safe deletion** — a file is only deleted from iCloud after it has been successfully written to disk
- **Atomic writes** — files are written via a `.tmp` rename to avoid corrupt archives if interrupted
- **Dry run** — pass `--dry-run` to preview everything without touching any files
- **2FA support** — handles both modern 6-digit 2FA and legacy two-step verification
- **Password keychain** — password is stored in the system keychain after first login; you won't be prompted again until it changes

---

## Requirements

- Python 3.11+
- macOS, Windows, or Linux
- An external drive or destination folder with enough space

---

## Setup

**macOS / Linux:**
```bash
cd icloud-archiver
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
nano config.yaml        # or any text editor
```

**Windows:**
```cmd
cd icloud-archiver
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
notepad config.yaml
```

> **Windows path note:** YAML treats backslashes as escape characters, so a path like
> `"C:\Users\you\Photos"` causes a parse error (`\U` looks like a Unicode escape).
> Always use **forward slashes** in `config.yaml`:
> ```yaml
> destination: "C:/Users/you/Photos"
> ```

Key fields in `config.yaml`:

| Field | Default | Description |
|---|---|---|
| `apple_id` | — | Your Apple ID email |
| `destination` | — | Path to the external drive folder |
| `retention_days` | `30` | Photos newer than this are skipped |
| `folder_mode` | `event` | `event`, `month`, or `day` |
| `media_types` | jpg/heic/mp4/mov/… | File extensions to process |
| `dry_run` | `false` | Set to `true` to preview only |
| `download_threads` | `4` | Parallel download workers |

---

## Usage

```bash
# Normal run — download then delete from iCloud
python icloud_archiver.py

# Preview without downloading or deleting anything
python icloud_archiver.py --dry-run

# Download only — save to disk but leave photos in iCloud
python icloud_archiver.py --download-only

# Delete only — remove from iCloud without downloading (asks for confirmation)
python icloud_archiver.py --delete-only

# Use a different config file
python icloud_archiver.py --config /path/to/other_config.yaml

# Verbose/debug output
python icloud_archiver.py --verbose
```

> **`--dry-run`, `--download-only`, and `--delete-only` are mutually exclusive** — only one can be used at a time.

---

## How it works

| Mode | Downloads | Deletes from iCloud |
|---|---|---|
| *(default)* | ✅ | ✅ only successfully downloaded |
| `--dry-run` | ❌ | ❌ |
| `--download-only` | ✅ | ❌ |
| `--delete-only` | ❌ | ✅ after typed confirmation |

Steps (default mode):

1. Authenticates with iCloud (prompts for password + 2FA on first run)
2. Fetches the full photo library asset list
3. Filters to assets older than `retention_days` matching `media_types`
4. Downloads each file in parallel to `destination/<year>/<event_or_month>/filename`
5. Deletes only the successfully downloaded assets from iCloud

Deletion from iCloud also removes the photo from your iPhone's iCloud Photo Library on its next sync.

---

## Folder structure example

```
/Volumes/MyExternalDrive/Photos/
├── 2023/
│   ├── Summer_Holiday/
│   │   ├── IMG_1234.HEIC
│   │   └── IMG_1235.HEIC
│   └── 2023-11/
│       └── IMG_5678.jpg
└── 2024/
    └── Birthday_Party/
        ├── IMG_9000.HEIC
        └── VID_0001.MOV
```

---

## Notes

- **HEIC files** — EXIF is read via Pillow. Ensure `libheif` is installed on Linux (`brew install libheif` on macOS via Homebrew is optional; Pillow handles HEIC natively on macOS).
- **Videos** — MP4/MOV files have no EXIF, so they are placed in `Year/YYYY-MM/` regardless of `folder_mode`.
- **Duplicates** — if a file with the same name and size already exists at the destination it is skipped (not re-downloaded).
- **Apple's rate limits** — if you have a very large library, iCloud may throttle downloads. The tool will log errors and skip failed files without deleting them.
