"""Manage the background photos from the admin page: list, preview, upload, delete.

Safety rules:

* Everything happens inside the configured background folder, which must resolve to a
  place under the project root. Names from the browser are never joined to a path:
  they are matched against what is actually on disk, or sanitized to a plain name.
* Uploads are decoded with Pillow, limited in size and pixels, then re-encoded as a
  JPEG. That drops metadata such as GPS coordinates and discards anything that is not
  a real image, so the stored file is always one this program wrote.
"""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import threading
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps, UnidentifiedImageError

from dashboard.services.backgrounds import (
    MONTH_NAMES,
    SUPPORTED_IMAGE_SUFFIXES,
    collect_source_images,
    month_folder_names,
)

logger = logging.getLogger(__name__)

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_PIXELS = 60_000_000
MAX_LONG_SIDE = 2400
MIN_FREE_BYTES = 300 * 1024 * 1024
MAX_IMAGES = 400
THUMB_SIZE = (320, 180)
THUMB_CACHE_ENTRIES = 96
ACCEPTED_FORMATS = {"JPEG", "PNG", "WEBP"}
ACCEPTED_TYPES = {"image/jpeg", "image/png", "image/webp"}
SAFE_STEM = re.compile(r"[^A-Za-z0-9._-]+")
MONTH_DIRECTORY_NAMES = frozenset(name for month in range(1, 13) for name in month_folder_names(month))


class BackgroundError(Exception):
    """A rejected request; the message is safe to show to the user."""


@dataclass(frozen=True)
class _Image:
    folder: str  # "" for the main folder, otherwise the month subfolder's name
    path: Path


def month_of(folder_name: str) -> int | None:
    """Return the month a subfolder name stands for, or ``None``."""
    lowered = folder_name.casefold()
    for month in range(1, 13):
        if lowered in month_folder_names(month):
            return month
    return None


class BackgroundLibrary:
    """The photos in one background folder and its month subfolders."""

    def __init__(self, root: Path, folder: str, *, month_folders: bool, today: date) -> None:
        self.root = root.resolve()
        self.month_folders = month_folders
        self.today = today
        location = Path(folder)
        candidate = location if location.is_absolute() else self.root / location
        self.directory = candidate.resolve()
        if self.directory != self.root and self.root not in self.directory.parents:
            raise BackgroundError("The background folder must be inside the project folder.")
        self._thumbs: OrderedDict[tuple[str, int, int], bytes] = OrderedDict()
        self._lock = threading.Lock()

    # ----- listing

    def _month_directories(self) -> list[Path]:
        if not self.directory.is_dir():
            return []
        return sorted(
            (
                child
                for child in self.directory.iterdir()
                if child.is_dir() and not child.is_symlink() and child.name.casefold() in MONTH_DIRECTORY_NAMES
            ),
            key=lambda path: path.name.casefold(),
        )

    @staticmethod
    def _files(directory: Path) -> list[Path]:
        return sorted(
            (
                path
                for path in directory.iterdir()
                if path.is_file() and not path.is_symlink() and path.suffix.casefold() in SUPPORTED_IMAGE_SUFFIXES
            ),
            key=lambda path: path.name.casefold(),
        )

    def _all(self) -> list[_Image]:
        if not self.directory.is_dir():
            return []
        found = [_Image("", path) for path in self._files(self.directory)]
        for child in self._month_directories():
            found.extend(_Image(child.name, path) for path in self._files(child))
        return found

    def describe(self) -> dict[str, Any]:
        """Return the listing the page shows (names, sizes, and whether each is in rotation)."""
        try:
            active = {
                path.resolve()
                for path in collect_source_images(
                    self.directory, today=self.today, month_folders=self.month_folders
                )
            }
        except OSError:
            active = set()
        images = []
        for item in self._all():
            try:
                size = item.path.stat().st_size
                with Image.open(item.path) as handle:
                    width, height = handle.size
                readable = True
            except (OSError, UnidentifiedImageError, Image.DecompressionBombError):
                size, width, height, readable = 0, 0, 0, False
            images.append(
                {
                    "folder": item.folder,
                    "month": month_of(item.folder) if item.folder else None,
                    "name": item.path.name,
                    "bytes": size,
                    "width": width,
                    "height": height,
                    "readable": readable,
                    "in_rotation": item.path.resolve() in active,
                }
            )
        usage = shutil.disk_usage(self.directory if self.directory.is_dir() else self.root)
        return {
            "folder": self.directory.relative_to(self.root).as_posix() if self.directory != self.root else ".",
            "exists": self.directory.is_dir(),
            "month_folders": self.month_folders,
            "current_month": self.today.month,
            "month_names": list(MONTH_NAMES),
            "images": images,
            "free_bytes": usage.free,
            "limits": {"max_bytes": MAX_UPLOAD_BYTES, "max_images": MAX_IMAGES},
        }

    def _find(self, folder: Any, name: Any) -> _Image:
        if not isinstance(folder, str) or not isinstance(name, str):
            raise BackgroundError("That image no longer exists. Reload the page.")
        for item in self._all():
            if item.folder == folder and item.path.name == name:
                return item
        raise BackgroundError("That image no longer exists. Reload the page.")

    # ----- preview

    def thumbnail(self, folder: str, name: str) -> bytes:
        """Return a small JPEG preview of one image."""
        item = self._find(folder, name)
        stat = item.path.stat()
        key = (str(item.path), stat.st_size, stat.st_mtime_ns)
        with self._lock:
            cached = self._thumbs.get(key)
            if cached is not None:
                self._thumbs.move_to_end(key)
                return cached
        try:
            with Image.open(item.path) as image:
                image.draft("RGB", (THUMB_SIZE[0] * 2, THUMB_SIZE[1] * 2))
                prepared = ImageOps.fit(
                    ImageOps.exif_transpose(image).convert("RGB"), THUMB_SIZE, method=Image.Resampling.BILINEAR
                )
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
            raise BackgroundError("That image cannot be read.") from exc
        buffer = io.BytesIO()
        prepared.save(buffer, "JPEG", quality=78)
        data = buffer.getvalue()
        with self._lock:
            self._thumbs[key] = data
            while len(self._thumbs) > THUMB_CACHE_ENTRIES:
                self._thumbs.popitem(last=False)
        return data

    # ----- changes

    def _target_directory(self, month: Any) -> Path:
        if month in (None, "", 0):
            return self.directory
        if not self.month_folders:
            raise BackgroundError("Turn on 'Use month folders' in Settings to add month-specific photos.")
        if not isinstance(month, int) or isinstance(month, bool) or not 1 <= month <= 12:
            raise BackgroundError("Choose a month from 1 to 12.")
        for child in self._month_directories():
            if month_of(child.name) == month:
                return child
        return self.directory / f"{month:02d}"

    @staticmethod
    def _clean_stem(name: str) -> str:
        stem = Path(name.replace("\\", "/").split("/")[-1]).stem
        stem = SAFE_STEM.sub("-", stem).strip("-._")[:48]
        return stem or "photo"

    def save_upload(self, data: bytes, filename: str, content_type: str, month: Any) -> dict[str, Any]:
        """Check, re-encode and store one uploaded photo; return its listing entry."""
        if content_type.split(";")[0].strip().lower() not in ACCEPTED_TYPES:
            raise BackgroundError("Only JPEG, PNG or WebP photos can be added.")
        if not data or len(data) > MAX_UPLOAD_BYTES:
            raise BackgroundError(f"Photos must be smaller than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
        with self._lock:
            if len(self._all()) >= MAX_IMAGES:
                raise BackgroundError(f"At most {MAX_IMAGES} photos are supported.")
            free = shutil.disk_usage(self.directory if self.directory.is_dir() else self.root).free
            if free < MIN_FREE_BYTES:
                raise BackgroundError("The Pi is almost out of disk space, so nothing was added.")
        try:
            with Image.open(io.BytesIO(data)) as image:
                if image.format not in ACCEPTED_FORMATS:
                    raise BackgroundError("Only JPEG, PNG or WebP photos can be added.")
                if image.width * image.height > MAX_PIXELS:
                    raise BackgroundError("That photo has too many pixels (over 60 megapixels).")
                if getattr(image, "is_animated", False):
                    image.seek(0)
                prepared = ImageOps.exif_transpose(image).convert("RGB")
        except BackgroundError:
            raise
        except (OSError, UnidentifiedImageError, Image.DecompressionBombError, ValueError) as exc:
            raise BackgroundError("That file is not a readable photo.") from exc
        if max(prepared.size) > MAX_LONG_SIDE:
            prepared.thumbnail((MAX_LONG_SIDE, MAX_LONG_SIDE), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        prepared.save(buffer, "JPEG", quality=90, optimize=True)

        with self._lock:
            target = self._target_directory(month)
            target.mkdir(parents=True, exist_ok=True)
            stem, counter = self._clean_stem(filename), 1
            existing = {path.name.casefold() for path in target.iterdir()}
            name = f"{stem}.jpg"
            while name.casefold() in existing:
                counter += 1
                name = f"{stem}-{counter}.jpg"
            path = target / name
            temporary = target / f".{name}.tmp"
            try:
                descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
                with os.fdopen(descriptor, "wb") as handle:
                    handle.write(buffer.getvalue())
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
        logger.info("Admin page: added a background photo.")
        return {"folder": "" if target == self.directory else target.name, "name": name}

    def delete(self, folder: Any, name: Any) -> None:
        """Delete one photo (and an emptied month folder that this page created)."""
        with self._lock:
            item = self._find(folder, name)
            item.path.unlink()
            parent = item.path.parent
            if parent != self.directory and not any(parent.iterdir()):
                parent.rmdir()
        logger.info("Admin page: deleted a background photo.")
