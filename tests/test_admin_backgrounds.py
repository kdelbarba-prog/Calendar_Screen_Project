"""Background photo management: safety of uploads, listing, previews and deletes."""

from __future__ import annotations

import io
import json
from datetime import date
from pathlib import Path

import pytest
from PIL import Image
from test_admin_server import Client, client, server  # noqa: F401  (fixtures)

from dashboard.admin import backgrounds as backgrounds_module
from dashboard.admin.backgrounds import BackgroundError, BackgroundLibrary
from dashboard.admin.store import AdminPaths


def image_bytes(fmt: str = "PNG", size: tuple[int, int] = (64, 48), **save) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (200, 80, 40)).save(buffer, fmt, **save)
    return buffer.getvalue()


def library(tmp_path: Path, *, today: date = date(2026, 12, 17), month_folders: bool = True, folder: str = "backgrounds") -> BackgroundLibrary:
    return BackgroundLibrary(tmp_path, folder, month_folders=month_folders, today=today)


def upload(lib: BackgroundLibrary, data: bytes, name: str = "Photo.png", kind: str = "image/png", month=None) -> dict:
    return lib.save_upload(data, name, kind, month)


# ------------------------------------------------------------------ uploads


def test_upload_is_reencoded_as_jpeg_and_listed(tmp_path: Path) -> None:
    lib = library(tmp_path)
    saved = upload(lib, image_bytes(), "Summer Trip!.png")
    assert saved == {"folder": "", "name": "Summer-Trip.jpg"}
    path = tmp_path / "backgrounds" / "Summer-Trip.jpg"
    with Image.open(path) as image:
        assert image.format == "JPEG" and image.size == (64, 48)
    listing = lib.describe()
    assert [(i["name"], i["in_rotation"], i["readable"]) for i in listing["images"]] == [("Summer-Trip.jpg", True, True)]


def test_gps_metadata_is_removed_and_orientation_applied(tmp_path: Path) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees
    exif[0x8825] = {1: "N"}  # GPS block
    lib = library(tmp_path)
    upload(lib, image_bytes("JPEG", (80, 40), exif=exif), "phone.jpg", "image/jpeg")
    with Image.open(tmp_path / "backgrounds" / "phone.jpg") as image:
        assert image.size == (40, 80)
        assert not image.getexif()


def test_large_photos_are_scaled_down(tmp_path: Path) -> None:
    lib = library(tmp_path)
    upload(lib, image_bytes("JPEG", (5000, 1000)), "wide.jpg", "image/jpeg")
    with Image.open(tmp_path / "backgrounds" / "wide.jpg") as image:
        assert max(image.size) == backgrounds_module.MAX_LONG_SIDE


@pytest.mark.parametrize(
    "data, kind",
    [
        (b"not an image at all", "image/png"),
        (image_bytes("PNG")[:40], "image/png"),
        (image_bytes("GIF"), "image/png"),
        (image_bytes("BMP"), "image/png"),
        (b"<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>", "image/png"),
        (image_bytes("PNG"), "text/html"),
        (image_bytes("PNG"), ""),
        (b"", "image/png"),
    ],
)
def test_bad_uploads_are_rejected_and_leave_nothing_behind(tmp_path: Path, data: bytes, kind: str) -> None:
    lib = library(tmp_path)
    with pytest.raises(BackgroundError):
        upload(lib, data, "x.png", kind)
    assert not list((tmp_path / "backgrounds").glob("*")) if (tmp_path / "backgrounds").exists() else True


def test_pixel_and_size_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lib = library(tmp_path)
    monkeypatch.setattr(backgrounds_module, "MAX_PIXELS", 100)
    with pytest.raises(BackgroundError, match="pixels"):
        upload(lib, image_bytes(size=(64, 48)))
    monkeypatch.setattr(backgrounds_module, "MAX_UPLOAD_BYTES", 10)
    with pytest.raises(BackgroundError, match="smaller"):
        upload(lib, image_bytes())


def test_photo_count_and_free_space_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lib = library(tmp_path)
    upload(lib, image_bytes())
    monkeypatch.setattr(backgrounds_module, "MAX_IMAGES", 1)
    with pytest.raises(BackgroundError, match="At most"):
        upload(lib, image_bytes(), "second.png")
    monkeypatch.setattr(backgrounds_module, "MAX_IMAGES", 400)
    monkeypatch.setattr(backgrounds_module, "MIN_FREE_BYTES", 10**18)
    with pytest.raises(BackgroundError, match="disk space"):
        upload(lib, image_bytes(), "third.png")


def test_same_name_gets_a_number_instead_of_overwriting(tmp_path: Path) -> None:
    lib = library(tmp_path)
    names = [upload(lib, image_bytes(), "dog.png")["name"] for _ in range(3)]
    assert names == ["dog.jpg", "dog-2.jpg", "dog-3.jpg"]


@pytest.mark.parametrize("name", ["../../evil.png", "..\\..\\evil.png", "/etc/passwd", "a/b/c.png", ".hidden", "", "💥.png", "x" * 300 + ".png"])
def test_hostile_file_names_stay_inside_the_folder(tmp_path: Path, name: str) -> None:
    lib = library(tmp_path)
    saved = upload(lib, image_bytes(), name)
    written = tmp_path / "backgrounds" / saved["name"]
    assert written.is_file() and written.parent == tmp_path / "backgrounds"
    assert not (tmp_path / "evil.jpg").exists()
    assert len(saved["name"]) <= 52 and "/" not in saved["name"] and not saved["name"].startswith(".")


def test_month_uploads_use_the_existing_folder_or_create_a_numbered_one(tmp_path: Path) -> None:
    (tmp_path / "backgrounds" / "mar").mkdir(parents=True)
    lib = library(tmp_path)
    assert upload(lib, image_bytes(), "a.png", month=3)["folder"] == "mar"
    assert upload(lib, image_bytes(), "b.png", month=12)["folder"] == "12"
    assert (tmp_path / "backgrounds" / "12" / "b.jpg").is_file()


@pytest.mark.parametrize("month", [13, -1, "3", True, 1.5])
def test_bad_months_are_rejected(tmp_path: Path, month) -> None:
    with pytest.raises(BackgroundError):
        upload(library(tmp_path), image_bytes(), month=month)


def test_month_photos_need_month_folders_enabled(tmp_path: Path) -> None:
    with pytest.raises(BackgroundError, match="month folders"):
        upload(library(tmp_path, month_folders=False), image_bytes(), month=5)


def test_folder_outside_the_project_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    for folder in ("../outside", str(tmp_path / "elsewhere"), "backgrounds/../.."):
        with pytest.raises(BackgroundError, match="inside the project"):
            BackgroundLibrary(root, folder, month_folders=True, today=date(2026, 1, 1))


def test_symlinked_folder_pointing_outside_is_refused(tmp_path: Path) -> None:
    root, outside = tmp_path / "project", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "backgrounds").symlink_to(outside, target_is_directory=True)
    with pytest.raises(BackgroundError):
        BackgroundLibrary(root, "backgrounds", month_folders=True, today=date(2026, 1, 1))


# ------------------------------------------------------------------ listing, preview, delete


def test_listing_marks_only_the_current_month_as_showing(tmp_path: Path) -> None:
    lib = library(tmp_path, today=date(2026, 12, 17))
    upload(lib, image_bytes(), "always.png")
    upload(lib, image_bytes(), "winter.png", month=12)
    upload(lib, image_bytes(), "summer.png", month=7)
    shown = {(i["folder"], i["name"]): i["in_rotation"] for i in lib.describe()["images"]}
    assert shown == {("", "always.jpg"): True, ("12", "winter.jpg"): True, ("07", "summer.jpg"): False}


def test_other_files_and_symlinks_are_not_listed(tmp_path: Path) -> None:
    folder = tmp_path / "backgrounds"
    folder.mkdir()
    (folder / "notes.txt").write_text("hi")
    (folder / "vacation").mkdir()
    Image.new("RGB", (8, 8)).save(folder / "ok.JPG")
    (folder / "ok-link.jpg").symlink_to(folder / "ok.JPG")
    (folder / "broken.jpg").write_bytes(b"junk")
    items = {i["name"]: i["readable"] for i in library(tmp_path).describe()["images"]}
    assert items == {"broken.jpg": False, "ok.JPG": True}


def test_missing_folder_lists_empty(tmp_path: Path) -> None:
    listing = library(tmp_path).describe()
    assert listing["exists"] is False and listing["images"] == []


def test_thumbnail_is_a_small_jpeg_and_unknown_names_fail(tmp_path: Path) -> None:
    lib = library(tmp_path)
    upload(lib, image_bytes(size=(900, 300)), "big.png")
    data = lib.thumbnail("", "big.jpg")
    with Image.open(io.BytesIO(data)) as thumb:
        assert thumb.format == "JPEG" and thumb.size == (320, 180)
    for folder, name in (("", "missing.jpg"), ("", "../x.jpg"), ("..", "big.jpg"), (None, "big.jpg"), ("", 5)):
        with pytest.raises(BackgroundError):
            lib.thumbnail(folder, name)


def test_delete_removes_the_photo_and_an_emptied_month_folder(tmp_path: Path) -> None:
    lib = library(tmp_path)
    upload(lib, image_bytes(), "keep.png")
    upload(lib, image_bytes(), "gone.png", month=4)
    lib.delete("04", "gone.jpg")
    assert not (tmp_path / "backgrounds" / "04").exists()
    assert (tmp_path / "backgrounds" / "keep.jpg").is_file()


@pytest.mark.parametrize("folder, name", [("", "../keep.jpg"), ("", "notes.txt"), ("", "nothing.jpg"), ("..", "keep.jpg"), ("", None), (1, "keep.jpg")])
def test_delete_only_accepts_listed_photos(tmp_path: Path, folder, name) -> None:
    lib = library(tmp_path)
    upload(lib, image_bytes(), "keep.png")
    (tmp_path / "backgrounds" / "notes.txt").write_text("x")
    (tmp_path / "keep.jpg").write_bytes(b"outside")
    with pytest.raises(BackgroundError):
        lib.delete(folder, name)
    assert (tmp_path / "backgrounds" / "notes.txt").exists() and (tmp_path / "keep.jpg").exists()
    assert (tmp_path / "backgrounds" / "keep.jpg").exists()


# ------------------------------------------------------------------ over HTTP


def post_photo(browser: Client, data: bytes, name: str = "p.png", kind: str = "image/png", month: str = "", csrf: bool = True):
    headers = {"Content-Type": kind}
    if csrf:
        headers["X-CSRF-Token"] = browser.csrf
    return _raw(browser, name, month, data, headers)


def _raw(browser: Client, name: str, month: str, data: bytes, headers: dict[str, str]):
    import http.client

    connection = http.client.HTTPConnection("127.0.0.1", browser.port, timeout=5)
    sent = {"Host": f"127.0.0.1:{browser.port}", "Cookie": f"dashboard_admin={browser.cookie}", **headers}
    connection.request("POST", f"/api/backgrounds/upload?name={name}&month={month}", body=data, headers=sent)
    response = connection.getresponse()
    body = response.read()
    connection.close()
    return response.status, json.loads(body)


def test_endpoints_need_a_session(server) -> None:  # noqa: F811
    stranger = Client(server)
    for path in ("/api/backgrounds", "/api/background-thumb?folder=&name=a.jpg"):
        assert stranger.request("GET", path)[0] == 401


def test_upload_list_preview_and_delete_over_http(client: Client, admin_project: AdminPaths) -> None:  # noqa: F811
    status, listing = post_photo(client, image_bytes(), "Sunset.png")
    assert status == 200 and [i["name"] for i in listing["images"]] == ["Sunset.jpg"]
    assert client.json("GET", "/api/backgrounds")["images"][0]["name"] == "Sunset.jpg"
    status, headers, body = client.request("GET", "/api/background-thumb?folder=&name=Sunset.jpg")
    assert status == 200 and headers["content-type"] == "image/jpeg" and body[:2] == b"\xff\xd8"
    assert client.request("GET", "/api/background-thumb?folder=&name=..%2Fx.jpg")[0] == 400
    after = client.json("POST", "/api/backgrounds/delete", {"folder": "", "name": "Sunset.jpg"})
    assert after["images"] == []


def test_upload_needs_the_csrf_header(client: Client, admin_project: AdminPaths) -> None:  # noqa: F811
    status, _body = post_photo(client, image_bytes(), csrf=False)
    assert status == 403
    assert not (admin_project.env.parent / "backgrounds").exists()


def test_upload_errors_are_reported_without_a_crash(client: Client) -> None:  # noqa: F811
    assert post_photo(client, b"nope")[0] == 400
    assert post_photo(client, image_bytes(), month="x")[0] == 400
    assert post_photo(client, image_bytes(), kind="text/html")[0] == 400
    assert client.request("POST", "/api/backgrounds/delete", {"folder": "", "name": "no.jpg"}, {"X-CSRF-Token": client.csrf})[0] == 400


def test_oversized_upload_is_refused_before_reading_it(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr("dashboard.admin.server.MAX_UPLOAD_BYTES", 100)
    status, body = post_photo(client, b"x" * 500)
    assert status == 400 and "smaller" in body["error"]
