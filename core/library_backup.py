"""Timestamped, integrity-checked backups for NovelReader's local library.

Backups contain only library.json and novels/. Restoring them never replaces
appearance or UI settings. All archive paths are validated before extraction.
"""
import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from .library import DATA_DIR, NOVELS_DIR, INDEX_FILE, _LIBRARY_LOCK

BACKUP_DIR = DATA_DIR / "backups"
MANIFEST_NAME = "manifest.json"
FORMAT_VERSION = 1
MAX_ARCHIVE_FILES = 200_000
MAX_UNCOMPRESSED_BYTES = 20 * 1024 * 1024 * 1024


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _library_files(backup_type):
    """Select metadata records or novel content, never both in one archive."""
    if backup_type not in ("records", "content"):
        raise ValueError("Bilinmeyen yedek türü.")
    files = []
    if backup_type == "records" and INDEX_FILE.is_file():
        files.append((INDEX_FILE, "library.json"))
    if NOVELS_DIR.exists():
        if not NOVELS_DIR.is_dir():
            raise ValueError("novels yolu bir klasör değil.")
        for path in sorted(NOVELS_DIR.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"Yedekleme güvenlik nedeniyle sembolik bağlantıyı kabul etmiyor: {path}")
            if not path.is_file():
                continue
            is_record = path.name in ('metadata.json', 'chapters.json')
            if (backup_type == "records" and is_record) or (backup_type == "content" and not is_record):
                files.append((path, path.relative_to(DATA_DIR).as_posix()))
    return files
def create_library_backup(backup_type="records"):
    """Create a consistent timestamped snapshot of one selected backup scope."""
    with _LIBRARY_LOCK:
        return _create_library_backup_locked(backup_type)


def _create_library_backup_locked(backup_type="records"):
    """Create a new timestamped archive without overwriting prior backups."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    now = datetime.now().astimezone()
    created_at = now.isoformat(timespec="seconds")
    stamp = now.strftime("%Y-%m-%d_%H-%M-%S")
    prefix = "backup_records" if backup_type == "records" else "backup_content"
    destination = BACKUP_DIR / f"{prefix}_{stamp}.zip"
    suffix = 1
    while destination.exists():
        destination = BACKUP_DIR / f"{prefix}_{stamp}_{suffix:02d}.zip"
        suffix += 1

    sources = _library_files(backup_type)
    file_rows = []
    for source, archive_name in sources:
        file_rows.append({
            "path": archive_name,
            "size": source.stat().st_size,
            "sha256": _sha256(source),
        })
    manifest = {
        "format_version": FORMAT_VERSION,
        "backup_type": backup_type,
        "created_at": created_at,
        "files": file_rows,
    }

    fd, temp_name = tempfile.mkstemp(prefix=".backup-", suffix=".tmp", dir=BACKUP_DIR)
    os.close(fd)
    try:
        with zipfile.ZipFile(temp_name, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False, indent=2))
            for source, archive_name in sources:
                archive.write(source, archive_name)
        with zipfile.ZipFile(temp_name, "r") as archive:
            bad = archive.testzip()
            if bad:
                raise ValueError(f"Yedek doğrulaması başarısız: {bad}")
            verified_manifest = _read_manifest(archive)
            expected_names = {row["path"] for row in verified_manifest["files"]}
            archive_names = {name for name in archive.namelist() if name != MANIFEST_NAME}
            if archive_names != expected_names:
                raise ValueError("Yedek oluşturulurken dosya listesi değişti; yedek yayınlanmadı.")
            for row in verified_manifest["files"]:
                data = archive.read(row["path"])
                if len(data) != row["size"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
                    raise ValueError(f"Yedek oluşturulurken dosya değişti: {row['path']}")
        os.replace(temp_name, destination)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
    return {"path": str(destination), "name": destination.name, "created_at": created_at,
            "backup_type": backup_type, "size": destination.stat().st_size}


def _read_manifest(archive):
    try:
        manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
    except (KeyError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("Yedek manifest dosyası eksik veya bozuk.") from exc
    if not isinstance(manifest, dict) or manifest.get("format_version") != FORMAT_VERSION:
        raise ValueError("Yedek biçimi desteklenmiyor.")
    if manifest.get("backup_type") not in ("records", "content"):
        raise ValueError("Yedek türü tanınmıyor.")
    if not isinstance(manifest.get("files"), list):
        raise ValueError("Yedek dosya listesi geçersiz.")
    return manifest


def _validate_member_name(name, backup_type):
    if not isinstance(name, str) or not name or "\\" in name:
        raise ValueError("Yedekte geçersiz dosya yolu bulundu.")
    raw_parts = name.split("/")
    path = PurePosixPath(name)
    if path.is_absolute() or any(part in ("", ".", "..") for part in raw_parts):
        raise ValueError(f"Yedekte güvenli olmayan yol bulundu: {name}")
    if name != "library.json" and not name.startswith("novels/"):
        raise ValueError(f"Yedekte izin verilmeyen veri bulundu: {name}")
    if backup_type == "records":
        if name != "library.json" and PurePosixPath(name).name not in ("metadata.json", "chapters.json"):
            raise ValueError(f"Kayıt yedeğinde roman içeriği bulunamaz: {name}")
    elif name == "library.json" or PurePosixPath(name).name in ("metadata.json", "chapters.json"):
        raise ValueError(f"Roman içerik yedeğinde kayıt dosyası bulunamaz: {name}")
    return name


def _validated_archive(archive_path):
    archive_path = Path(archive_path).resolve()
    backup_root = BACKUP_DIR.resolve()
    if archive_path.parent != backup_root or archive_path.suffix.lower() != ".zip":
        raise ValueError("Geri yükleme yalnızca uygulamanın yedek klasöründeki ZIP dosyalarından yapılabilir.")
    if not archive_path.is_file():
        raise FileNotFoundError("Seçilen yedek dosyası bulunamadı.")

    with zipfile.ZipFile(archive_path, "r") as archive:
        infos = archive.infolist()
        if len(infos) > MAX_ARCHIVE_FILES:
            raise ValueError("Yedek çok fazla dosya içeriyor.")
        if sum(info.file_size for info in infos) > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("Yedek açıldığında izin verilen boyutu aşıyor.")
        if archive.testzip():
            raise ValueError("Yedek arşivinin CRC kontrolü başarısız.")
        manifest = _read_manifest(archive)
        rows = manifest["files"]
        if len(rows) > MAX_ARCHIVE_FILES:
            raise ValueError("Manifest çok fazla dosya içeriyor.")

        expected = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("Manifest dosya kaydı geçersiz.")
            name = _validate_member_name(row.get("path"), manifest["backup_type"])
            if name in expected:
                raise ValueError(f"Manifest içinde yinelenen yol: {name}")
            if not isinstance(row.get("size"), int) or row["size"] < 0:
                raise ValueError(f"Dosya boyutu geçersiz: {name}")
            if not isinstance(row.get("sha256"), str) or len(row["sha256"]) != 64:
                raise ValueError(f"Dosya özeti geçersiz: {name}")
            expected[name] = row

        archive_names = set()
        all_names = set()
        for info in infos:
            if info.filename in all_names:
                raise ValueError(f"Yedekte yinelenen arşiv kaydı: {info.filename}")
            all_names.add(info.filename)
            if info.filename == MANIFEST_NAME:
                continue
            name = _validate_member_name(info.filename, manifest["backup_type"])
            # Reject symlinks and directory entries; only regular files are expected.
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000 or info.is_dir():
                raise ValueError(f"Yedekte normal dosya olmayan kayıt bulundu: {name}")
            archive_names.add(name)
        if archive_names != set(expected):
            raise ValueError("Arşiv içeriği manifest ile eşleşmiyor.")

        for name, row in expected.items():
            data = archive.read(name)
            if len(data) != row["size"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
                raise ValueError(f"Dosya bütünlük kontrolü başarısız: {name}")
        return manifest, expected


def list_library_backups():
    """Return newest-first backup entries with validity and timestamp metadata."""
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    entries = []
    for path in sorted(BACKUP_DIR.glob("backup_*.zip"), key=lambda p: p.name, reverse=True):
        item = {"name": path.name, "path": str(path), "size": path.stat().st_size,
                "created_at": "", "backup_type": "", "valid": False, "error": ""}
        try:
            with zipfile.ZipFile(path, "r") as archive:
                manifest = _read_manifest(archive)
            item["created_at"] = str(manifest.get("created_at") or "")
            item["backup_type"] = manifest["backup_type"]
            # Full checksum verification is intentionally deferred until restore.
            item["valid"] = True
        except (OSError, zipfile.BadZipFile, ValueError, KeyError) as exc:
            item["error"] = str(exc)
        entries.append(item)
    return entries


def restore_library_backup(backup_path):
    """Restore only files belonging to the selected backup scope."""
    with _LIBRARY_LOCK:
        return _restore_library_backup_locked(backup_path)


def _restore_library_backup_locked(backup_path):
    manifest, expected = _validated_archive(backup_path)
    backup_type = manifest["backup_type"]
    safety = create_library_backup(backup_type)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".library-restore-", dir=DATA_DIR))
    installed = []
    previous = stage / "previous"
    try:
        with zipfile.ZipFile(backup_path, "r") as archive:
            for name in expected:
                target = stage.joinpath(*PurePosixPath(name).parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(name, "r") as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output, length=1024 * 1024)
        staged_index = stage / "library.json"
        if backup_type == "records" and staged_index.exists():
            index_data = json.loads(staged_index.read_text(encoding="utf-8"))
            if not isinstance(index_data, dict) or not isinstance(index_data.get("novels"), list):
                raise ValueError("Yedek içindeki library.json geçerli bir novels listesi içermiyor.")
        for name in expected:
            if name.endswith(("/metadata.json", "/chapters.json")):
                json.loads(stage.joinpath(*PurePosixPath(name).parts).read_text(encoding="utf-8"))
        # Restore the selected scope as a snapshot: remove later files in that
        # scope that were not present in the archive, without touching the other scope.
        target_names = set(expected)
        if backup_type == "records" and INDEX_FILE.is_file():
            target_names.add("library.json")
        if NOVELS_DIR.exists():
            for current in NOVELS_DIR.rglob("*"):
                if current.is_symlink():
                    raise ValueError(f"Geri yükleme güvenlik nedeniyle sembolik bağlantıyı kabul etmiyor: {current}")
                if not current.is_file():
                    continue
                is_record = current.name in ("metadata.json", "chapters.json")
                if (backup_type == "records" and is_record) or (backup_type == "content" and not is_record):
                    target_names.add(current.relative_to(DATA_DIR).as_posix())
        for name in sorted(target_names):
            live = DATA_DIR.joinpath(*PurePosixPath(name).parts)
            staged = stage.joinpath(*PurePosixPath(name).parts)
            old = previous.joinpath(*PurePosixPath(name).parts)
            if live.exists():
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(live, old)
            if staged.exists():
                live.parent.mkdir(parents=True, exist_ok=True)
                os.replace(staged, live)
            else:
                live.unlink(missing_ok=True)
            installed.append((live, old))
        return {"restored": str(backup_path), "created_at": manifest.get("created_at", ""),
                "backup_type": backup_type, "safety_backup": safety["path"]}
    except Exception:
        for live, old in reversed(installed):
            try:
                if old.exists():
                    os.replace(old, live)
                else:
                    live.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
