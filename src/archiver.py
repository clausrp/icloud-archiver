"""Download photos from iCloud and optionally delete them after archiving."""

import hashlib
import logging
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tqdm import tqdm

from .metadata import get_subfolder

logger = logging.getLogger(__name__)


# Extensions that are natively JPEG — no conversion needed
_JPEG_EXTS = {".jpg", ".jpeg"}
# Extensions that iCloud can transcode to JPEG on request
_TRANSCODES_TO_JPEG = {".heic", ".png"}


def run_archive(
    api: Any,
    config: dict,
    dry_run: bool = False,
    download_only: bool = False,
    delete_only: bool = False,
) -> None:
    """Main entry point: download qualifying photos, then delete from iCloud.

    Modes:
      default       — download then delete
      dry_run       — show what would happen, touch nothing
      download_only — download only, never delete
      delete_only   — delete from iCloud only, no download (requires prior confirmation)
    """
    destination = Path(config["destination"])
    retention_days: int = config.get("retention_days", 30)
    folder_mode: str = config.get("folder_mode", "event")
    allowed_types: set[str] = {t.lower() for t in config.get("media_types", [])}
    prefer_jpeg: bool = config.get("prefer_jpeg", False)
    jpeg_version: str = config.get("jpeg_version", "full")
    threads: int = config.get("download_threads", 4)

    cutoff = datetime.now(tz=timezone.utc) - timedelta(days=retention_days)

    logger.info("Fetching photo library from iCloud…")
    all_photos = list(api.photos.all)
    logger.info("Total assets in iCloud library: %d", len(all_photos))

    to_process = [p for p in all_photos if _should_process(p, cutoff, allowed_types)]
    logger.info(
        "Assets older than %d days matching media types: %d",
        retention_days,
        len(to_process),
    )

    if not to_process:
        logger.info("Nothing to archive.")
        return

    # --delete-only: skip straight to deletion without downloading
    if delete_only:
        _delete_from_icloud(api, to_process, dry_run)
        return

    downloaded: list[Any] = []
    failed: list[Any] = []

    with ThreadPoolExecutor(max_workers=threads) as pool:
        futures = {
            pool.submit(_download_one, photo, destination, folder_mode, dry_run, prefer_jpeg, jpeg_version): photo
            for photo in to_process
        }
        with tqdm(total=len(futures), unit="file", desc="Downloading") as bar:
            for future in as_completed(futures):
                photo = futures[future]
                try:
                    success = future.result()
                    if success:
                        downloaded.append(photo)
                    else:
                        failed.append(photo)
                except Exception as exc:  # pylint: disable=broad-except
                    logger.warning("Unexpected error for %s: %s", _name(photo), exc)
                    failed.append(photo)
                finally:
                    bar.update(1)

    logger.info("Downloaded: %d  |  Failed: %d", len(downloaded), len(failed))

    if failed:
        logger.warning(
            "%d file(s) failed to download and will NOT be deleted.", len(failed)
        )

    if not downloaded:
        return

    # --download-only: stop here, never touch iCloud
    if download_only:
        logger.info("Download-only mode — skipping deletion from iCloud.")
        return

    _delete_from_icloud(api, downloaded, dry_run)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _should_process(photo: Any, cutoff: datetime, allowed_types: set[str]) -> bool:
    """Return True if this photo should be archived."""
    taken = _taken_at(photo)
    if taken is None:
        return False
    if taken >= cutoff:
        return False  # too recent
    ext = Path(_name(photo)).suffix.lstrip(".").lower()
    return not allowed_types or ext in allowed_types


def _download_one(
    photo: Any, destination: Path, folder_mode: str, dry_run: bool,
    prefer_jpeg: bool = False, jpeg_version: str = "full"
) -> bool:
    """Download a single photo to the destination tree. Returns True on success."""
    filename = _name(photo)
    taken = _taken_at(photo)
    ext = Path(filename).suffix.lower()

    if prefer_jpeg and ext in _TRANSCODES_TO_JPEG:
        data, filename = _download_as_jpeg(photo, filename, jpeg_version)
    else:
        try:
            data: bytes | None = photo.download()
            if data is None:
                logger.error("Download returned None for %s (version not available)", filename)
                return False
        except Exception as exc:
            logger.error("Failed to download %s: %s", filename, exc)
            return False

    if data is None:
        return False

    subfolder = get_subfolder(data, filename, folder_mode, taken)
    target_dir = destination / subfolder
    target_path = target_dir / filename

    # Avoid duplicate downloads: skip if file with same size already exists
    if target_path.exists() and target_path.stat().st_size == len(data):
        logger.debug("Already exists, skipping: %s", target_path)
        return True

    if dry_run:
        logger.info("[DRY RUN] Would save %s → %s", filename, target_path)
        return True

    target_dir.mkdir(parents=True, exist_ok=True)

    # Write atomically: write to a .tmp file then rename
    tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
    try:
        tmp_path.write_bytes(data)
        tmp_path.rename(target_path)
    except OSError as exc:
        logger.error("Could not write %s: %s", target_path, exc)
        tmp_path.unlink(missing_ok=True)
        return False

    logger.debug("Saved %s → %s", filename, target_path)
    return True


# Version fallback chains keyed by preferred version
_JPEG_VERSION_CHAINS: dict[str, list[str]] = {
    "full":   ["full",   "medium", "thumb"],
    "medium": ["medium", "full",   "thumb"],
    "thumb":  ["thumb",  "medium", "full"],
}


def _download_as_jpeg(photo: Any, original_filename: str, preferred: str = "full") -> tuple[bytes | None, str]:
    """Download the best available JPEG version of a HEIC/PNG photo.

    Tries versions in the order defined by `preferred` (full/medium/thumb),
    falling back along the chain until one succeeds.
    Falls back to the native original if no JPEG transcode is available at all.

    Returns (data, filename) where filename has been renamed to .jpg when a
    JPEG transcode was used.
    """
    stem = Path(original_filename).stem
    chain = _JPEG_VERSION_CHAINS.get(preferred, _JPEG_VERSION_CHAINS["full"])

    for version in chain:
        if version == "full":
            # "full" is not a named version in pyicloud — probe the raw CloudKit field
            version_info = _probe_version(photo, "resJPEGFull")
            if not version_info:
                continue
            try:
                data = photo._service.session.get(version_info["url"], stream=True).raw.read()
                if data:
                    logger.debug("Using resJPEGFull for %s", original_filename)
                    return data, f"{stem}.jpg"
            except Exception as exc:
                logger.debug("resJPEGFull failed for %s: %s", original_filename, exc)
        else:
            try:
                data = photo.download(version=version)
                if data:
                    logger.debug("Using %s JPEG for %s", version, original_filename)
                    return data, f"{stem}.jpg"
            except Exception as exc:
                logger.debug("%s version failed for %s: %s", version, original_filename, exc)

    # Last resort: original native file (HEIC/PNG)
    try:
        data = photo.download(version="original")
        logger.debug("Falling back to original (non-JPEG) for %s", original_filename)
        return data, original_filename
    except Exception as exc:
        logger.error("All download attempts failed for %s: %s", original_filename, exc)
        return None, original_filename


def _probe_version(photo: Any, prefix: str) -> dict | None:
    """Attempt to build a version dict for an undocumented CloudKit field prefix."""
    try:
        fields = photo._master_record["fields"]
        res_entry = fields.get(f"{prefix}Res")
        if res_entry:
            return {
                "url": res_entry["value"]["downloadURL"],
                "size": res_entry["value"]["size"],
                "filename": photo.filename,
            }
    except Exception:
        pass
    return None


def _delete_from_icloud(api: Any, photos: list[Any], dry_run: bool) -> None:
    """Remove successfully downloaded photos from iCloud."""
    logger.info("Deleting %d asset(s) from iCloud…", len(photos))
    deleted = 0
    for photo in tqdm(photos, unit="file", desc="Deleting from iCloud"):
        if dry_run:
            logger.info("[DRY RUN] Would delete %s from iCloud", _name(photo))
            deleted += 1
            continue
        try:
            photo.delete()
            deleted += 1
        except Exception as exc:  # pylint: disable=broad-except
            logger.warning("Could not delete %s from iCloud: %s", _name(photo), exc)

    logger.info("Deleted %d / %d asset(s) from iCloud.", deleted, len(photos))


def _name(photo: Any) -> str:
    return getattr(photo, "filename", "unknown")


def _taken_at(photo: Any) -> datetime | None:
    val = getattr(photo, "created", None) or getattr(photo, "added_date", None)
    if val is None:
        return None
    if isinstance(val, datetime):
        if val.tzinfo is None:
            val = val.replace(tzinfo=timezone.utc)
        return val
    return None
