"""Backups: database + uploads into one dated .tar.gz, and restore from one.

SQLite: consistent copy through sqlite3's online backup API.
PostgreSQL: pg_dump --format=custom / pg_restore --clean (client tools must be on PATH,
they are in the app container from docker-compose.yml)."""
from __future__ import annotations

import io
import json
import os
import shutil
import sqlite3
import subprocess
import tarfile
import tempfile
from datetime import datetime
from pathlib import Path

from sqlalchemy.engine import make_url


def _pg_env(url):
    env = dict(os.environ)
    if url.password:
        env["PGPASSWORD"] = url.password
    return env


def _pg_args(url):
    args = ["-h", url.host or "localhost", "-U", url.username or "postgres", "-d", url.database]
    if url.port:
        args += ["-p", str(url.port)]
    return args


def create_backup(db_uri: str, upload_dir: str, backup_dir: str, label: str | None = None) -> Path:
    url = make_url(db_uri)
    Path(backup_dir).mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    name = f"balseva-backup-{stamp}{('-' + label) if label else ''}.tar.gz"
    target = Path(backup_dir) / name
    with tempfile.TemporaryDirectory() as tmp:
        if url.get_backend_name() == "sqlite":
            dump = Path(tmp) / "database.sqlite3"
            src = sqlite3.connect(url.database)
            dst = sqlite3.connect(dump)
            with dst:
                src.backup(dst)
            src.close()
            dst.close()
        elif url.get_backend_name() == "postgresql":
            dump = Path(tmp) / "database.pgdump"
            subprocess.run(["pg_dump", "--format=custom", "--no-owner", "-f", str(dump)] + _pg_args(url),
                           check=True, env=_pg_env(url))
        else:
            raise RuntimeError(f"Unsupported database: {url.get_backend_name()}")
        manifest = {"created_at": datetime.now().isoformat(timespec="seconds"), "backend": url.get_backend_name(),
                    "database_file": dump.name, "uploads": os.path.isdir(upload_dir)}
        with tarfile.open(target, "w:gz") as tar:
            tar.add(dump, arcname=dump.name)
            if os.path.isdir(upload_dir):
                tar.add(upload_dir, arcname="uploads")
            data = json.dumps(manifest, indent=2).encode()
            info = tarfile.TarInfo("manifest.json")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    os.chmod(target, 0o600)
    return target


def _safe_members(tar: tarfile.TarFile):
    for m in tar.getmembers():
        p = Path(m.name)
        if p.is_absolute() or ".." in p.parts or m.issym() or m.islnk():
            raise RuntimeError(f"Unsafe path in archive: {m.name}")
        yield m


def restore_backup(archive: str, db_uri: str, upload_dir: str) -> dict:
    url = make_url(db_uri)
    with tempfile.TemporaryDirectory() as tmp:
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(tmp, members=list(_safe_members(tar)))
        manifest = json.loads((Path(tmp) / "manifest.json").read_text())
        if manifest["backend"] != url.get_backend_name():
            raise RuntimeError(f"Backup is from {manifest['backend']}, current database is {url.get_backend_name()}")
        dump = Path(tmp) / manifest["database_file"]
        if url.get_backend_name() == "sqlite":
            src = sqlite3.connect(dump)
            dst = sqlite3.connect(url.database)
            with dst:
                src.backup(dst)
            src.close()
            dst.close()
        else:
            # One transaction: if anything fails, the database is left exactly as it was.
            subprocess.run(["pg_restore", "--clean", "--if-exists", "--no-owner", "--single-transaction",
                            "--exit-on-error"] + _pg_args(url) + [str(dump)], check=True, env=_pg_env(url))
        restored_uploads = False
        if (Path(tmp) / "uploads").is_dir():
            # Empty the folder rather than removing it: in Docker it is a volume mount point, which cannot be removed.
            os.makedirs(upload_dir, exist_ok=True)
            for entry in os.scandir(upload_dir):
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.path)
                else:
                    os.remove(entry.path)
            shutil.copytree(Path(tmp) / "uploads", upload_dir, dirs_exist_ok=True)
            restored_uploads = True
    return {"manifest": manifest, "uploads": restored_uploads}
