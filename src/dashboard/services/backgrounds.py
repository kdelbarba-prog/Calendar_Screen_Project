"""Local background-image preparation for the display's top zone."""

from __future__ import annotations

import hashlib
import logging
from datetime import date
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

logger = logging.getLogger(__name__)
BACKGROUND_SIZE = (1080, 620)
SUPPORTED_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
MONTH_NAMES = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)


def month_folder_names(month: int) -> frozenset[str]:
    """Return accepted subfolder names for a month, e.g. ``12``, ``dec``, ``december``."""
    if not 1 <= month <= 12:
        raise ValueError("month must be between 1 and 12")
    full = MONTH_NAMES[month - 1]
    names = {str(month), f"{month:02d}", full, full[:3]}
    if month == 9:
        names.add("sept")
    return frozenset(names)


def collect_source_images(
    source_folder: Path,
    *,
    today: date | None = None,
    month_folders: bool = True,
) -> list[Path]:
    """List images in the folder plus the current month's subfolder, sorted by path.

    Other months' subfolders are ignored. The folder is scanned on every call so
    files added while the dashboard runs are picked up on the next render.
    """
    if not source_folder.is_dir():
        return []

    def images_in(folder: Path) -> list[Path]:
        return sorted(
            (
                path
                for path in folder.iterdir()
                if path.is_file() and path.suffix.casefold() in SUPPORTED_IMAGE_SUFFIXES
            ),
            key=lambda path: path.name.casefold(),
        )

    pool = images_in(source_folder)
    if month_folders and today is not None:
        wanted = month_folder_names(today.month)
        for child in sorted(source_folder.iterdir(), key=lambda path: path.name.casefold()):
            if child.is_dir() and child.name.casefold() in wanted:
                pool.extend(images_in(child))
    return pool


def prepare_backgrounds(
    source_folder: Path,
    output_folder: Path,
    *,
    enabled: bool,
    today: date | None = None,
    month_folders: bool = True,
) -> list[str]:
    """Resize supported local images for the top display zone and return relative URLs.

    Prepared files are cached by source path, size, and modification time, so an
    unchanged image is not re-encoded on every render. Prepared files that are no
    longer part of the rotation are removed.
    """
    if not enabled or not source_folder.is_dir():
        return []
    output_folder.mkdir(parents=True, exist_ok=True)
    background_urls: list[str] = []
    wanted_names: set[str] = set()
    for source in collect_source_images(source_folder, today=today, month_folders=month_folders):
        target_name: str | None = None
        try:
            stat = source.stat()
            identity = f"{source.relative_to(source_folder).as_posix()}|{stat.st_size}|{stat.st_mtime_ns}"
            digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:10]
            target_name = f"{source.stem[:48]}-{digest}.jpg"
            target = output_folder / target_name
            if not target.is_file():
                with Image.open(source) as image:
                    # Phone photos store rotation in EXIF; apply it so images are not sideways/upside-down.
                    prepared = ImageOps.fit(
                        ImageOps.exif_transpose(image).convert("RGB"),
                        BACKGROUND_SIZE,
                        method=Image.Resampling.LANCZOS,
                    )
                    prepared.save(target, "JPEG", quality=88, optimize=True)
            wanted_names.add(target_name)
            background_urls.append(f"backgrounds/{target_name}")
        except (OSError, UnidentifiedImageError) as exc:
            if target_name is not None:
                (output_folder / target_name).unlink(missing_ok=True)
            logger.warning("Skipping unreadable background image '%s' (%s).", source.name, type(exc).__name__)
    for stale in output_folder.glob("*.jpg"):
        if stale.name not in wanted_names:
            stale.unlink(missing_ok=True)
    return background_urls
