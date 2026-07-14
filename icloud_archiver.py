#!/usr/bin/env python3
"""iCloud Photo Archiver — CLI entry point."""

import logging
import sys
from pathlib import Path

import click
import yaml

from src.auth import authenticate
from src.archiver import run_archive


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        level=level,
    )


@click.command()
@click.option(
    "--config",
    "-c",
    default="config.yaml",
    show_default=True,
    help="Path to configuration file.",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Show what would be done without downloading or deleting anything.",
)
@click.option(
    "--download-only",
    is_flag=True,
    default=False,
    help="Download photos to the destination but do NOT delete them from iCloud.",
)
@click.option(
    "--delete-only",
    is_flag=True,
    default=False,
    help=(
        "Delete qualifying photos from iCloud WITHOUT downloading. "
        "Requires interactive confirmation. Use with caution."
    ),
)
@click.option(
    "--verbose",
    "-v",
    is_flag=True,
    default=False,
    help="Enable debug logging.",
)
def main(config: str, dry_run: bool, download_only: bool, delete_only: bool, verbose: bool) -> None:
    """Download old photos/videos from iCloud and archive them locally.

    Photos newer than `retention_days` (default 30) are left untouched.

    \b
    Modes:
      (default)       Download then delete from iCloud
      --dry-run       Preview only — no files touched
      --download-only Download only — never delete from iCloud
      --delete-only   Delete from iCloud only — no download (asks for confirmation)
    """
    _setup_logging(verbose)
    logger = logging.getLogger(__name__)

    # Mutual exclusion check
    active_modes = sum([dry_run, download_only, delete_only])
    if active_modes > 1:
        click.echo("Error: --dry-run, --download-only, and --delete-only are mutually exclusive.", err=True)
        sys.exit(1)

    config_path = Path(config)
    if not config_path.exists():
        logger.error("Config file not found: %s", config_path)
        sys.exit(1)

    with config_path.open(encoding="utf-8") as fh:
        try:
            cfg: dict = yaml.safe_load(fh)
        except yaml.YAMLError as exc:
            logger.error(
                "Failed to parse %s: %s\n"
                "Hint: on Windows, backslashes in paths must be doubled or the path\n"
                "      must use forward slashes.  For example:\n"
                '        destination: "C:/Users/you/Photos"\n'
                "      or:\n"
                '        destination: "C:\\\\Users\\\\you\\\\Photos"',
                config_path,
                exc,
            )
            sys.exit(1)

    apple_id: str = cfg.get("apple_id", "")
    if not apple_id or apple_id == "your@email.com":
        logger.error(
            "Please set your Apple ID in %s (apple_id field).", config_path
        )
        sys.exit(1)

    destination = Path(cfg.get("destination", ""))
    if not destination:
        logger.error("Please set a destination path in %s.", config_path)
        sys.exit(1)

    # Destination must exist unless we are in delete-only or dry-run mode
    if not dry_run and not delete_only and not destination.exists():
        click.echo(f"Destination directory does not exist: {destination}")
        if click.confirm("Create it now?", default=True):
            try:
                destination.mkdir(parents=True, exist_ok=True)
                logger.info("Created destination directory: %s", destination)
            except OSError as exc:
                logger.error("Could not create directory: %s", exc)
                sys.exit(1)
        else:
            logger.error("Destination does not exist. Aborting.")
            sys.exit(1)

    effective_dry_run = dry_run or cfg.get("dry_run", False)

    if effective_dry_run:
        logger.info("=== DRY RUN MODE — no files will be downloaded or deleted ===")
    elif download_only:
        logger.info("=== DOWNLOAD ONLY MODE — photos will NOT be deleted from iCloud ===")
    elif delete_only:
        _confirm_delete_only(cfg)

    api = authenticate(apple_id)
    run_archive(api, cfg, dry_run=effective_dry_run, download_only=download_only, delete_only=delete_only)


def _confirm_delete_only(cfg: dict) -> None:
    """Print a prominent warning and require the user to type a confirmation phrase."""
    retention_days = cfg.get("retention_days", 30)
    media_types = ", ".join(cfg.get("media_types", []))

    click.echo()
    click.echo("=" * 60)
    click.echo("  ⚠  WARNING: DELETE ONLY MODE")
    click.echo("=" * 60)
    click.echo()
    click.echo("This will permanently delete photos and videos from iCloud")
    click.echo("and all synced devices (including your iPhone) WITHOUT")
    click.echo("downloading them first.")
    click.echo()
    click.echo(f"  Scope : files older than {retention_days} day(s)")
    click.echo(f"  Types : {media_types}")
    click.echo()
    click.echo("There is NO undo. Deleted assets cannot be recovered")
    click.echo("unless you have another backup.")
    click.echo()

    answer = click.prompt('Type "DELETE" to confirm or anything else to abort')
    if answer.strip() != "DELETE":
        click.echo("Aborted.")
        sys.exit(0)

    click.echo()
    click.echo("=== DELETE ONLY MODE — files will be deleted from iCloud without downloading ===")
    click.echo()


if __name__ == "__main__":
    main()
