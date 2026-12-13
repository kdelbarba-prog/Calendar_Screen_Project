"""Background rotation pool: root images plus the current month's subfolder."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from PIL import Image

from dashboard.services.backgrounds import (
    BACKGROUND_SIZE,
    collect_source_images,
    month_folder_names,
    prepare_backgrounds,
)


def _image(path: Path, color: str = "#335577") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (400, 300), color=color).save(path)
    return path


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    root = tmp_path / "backgrounds"
    _image(root / "root.jpg")
    _image(root / "December" / "snow.png")
    _image(root / "01" / "january.jpg")
    _image(root / "jul" / "july.jpg")
    _image(root / "misc" / "other.jpg")
    (root / "notes.txt").write_text("not an image", encoding="utf-8")
    return root


def _names(paths: list[Path]) -> list[str]:
    return [path.name for path in paths]


@pytest.mark.parametrize(
    ("month", "expected"),
    [
        (1, {"1", "01", "january", "jan"}),
        (9, {"9", "09", "september", "sep", "sept"}),
        (12, {"12", "december", "dec"}),
    ],
)
def test_month_folder_names(month: int, expected: set[str]) -> None:
    assert month_folder_names(month) == frozenset(expected)


def test_month_folder_names_rejects_invalid_months() -> None:
    with pytest.raises(ValueError):
        month_folder_names(13)


def test_pool_is_root_images_plus_current_month_folder_only(folder: Path) -> None:
    december = collect_source_images(folder, today=date(2026, 12, 13))
    assert _names(december) == ["root.jpg", "snow.png"]

    january = collect_source_images(folder, today=date(2027, 1, 1))
    assert _names(january) == ["root.jpg", "january.jpg"]

    march = collect_source_images(folder, today=date(2027, 3, 1))
    assert _names(march) == ["root.jpg"]


def test_month_rollover_midnight_switches_pools(folder: Path) -> None:
    assert "snow.png" in _names(collect_source_images(folder, today=date(2026, 12, 31)))
    new_year = _names(collect_source_images(folder, today=date(2027, 1, 1)))
    assert "snow.png" not in new_year and "january.jpg" in new_year


def test_month_folders_can_be_disabled_and_unknown_folders_are_ignored(folder: Path) -> None:
    assert _names(collect_source_images(folder, today=date(2026, 12, 1), month_folders=False)) == ["root.jpg"]
    assert "other.jpg" not in _names(collect_source_images(folder, today=date(2026, 12, 1)))


def test_new_files_are_picked_up_on_the_next_scan(folder: Path) -> None:
    before = _names(collect_source_images(folder, today=date(2026, 12, 1)))
    _image(folder / "dec" / "added-later.webp")
    after = _names(collect_source_images(folder, today=date(2026, 12, 1)))
    assert "added-later.webp" not in before and "added-later.webp" in after


def test_missing_folder_or_disabled_returns_empty(tmp_path: Path) -> None:
    assert collect_source_images(tmp_path / "missing", today=date(2026, 12, 1)) == []
    assert prepare_backgrounds(tmp_path / "missing", tmp_path / "out", enabled=True) == []


def test_prepare_resizes_dedupes_names_and_prunes_stale_files(folder: Path, tmp_path: Path) -> None:
    output = tmp_path / "out"
    _image(folder / "dec" / "root.jpg", "#aa0000")  # same file name as a root image

    urls = prepare_backgrounds(folder, output, enabled=True, today=date(2026, 12, 13))

    assert len(urls) == len(set(urls)) == 3  # same name in two folders must not collide
    for url in urls:
        with Image.open(output / Path(url).name) as prepared:
            assert prepared.size == BACKGROUND_SIZE

    january = prepare_backgrounds(folder, output, enabled=True, today=date(2027, 1, 2))
    assert len(january) == 2
    assert len(list(output.glob("*.jpg"))) == 2  # December-only files were pruned


def test_unchanged_images_are_not_reencoded(folder: Path, tmp_path: Path) -> None:
    output = tmp_path / "out"
    first = prepare_backgrounds(folder, output, enabled=True, today=date(2026, 12, 13))
    stamps = {path.name: path.stat().st_mtime_ns for path in output.glob("*.jpg")}
    second = prepare_backgrounds(folder, output, enabled=True, today=date(2026, 12, 13))
    assert first == second
    assert stamps == {path.name: path.stat().st_mtime_ns for path in output.glob("*.jpg")}


def test_unreadable_image_is_skipped(folder: Path, tmp_path: Path) -> None:
    (folder / "broken.jpg").write_bytes(b"not really a jpeg")
    urls = prepare_backgrounds(folder, tmp_path / "out", enabled=True, today=date(2026, 12, 13))
    assert len(urls) == 2
    assert not any("broken" in url for url in urls)
