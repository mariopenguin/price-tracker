"""Copias de seguridad de la base de datos SQLite."""
import logging
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from typing import Optional

from sqlalchemy.engine import make_url

from app.config import settings

logger = logging.getLogger(__name__)

PREFIX = "price-tracker-"


def database_path() -> Optional[Path]:
    url = make_url(settings.database_url)
    if not url.drivername.startswith("sqlite") or not url.database or url.database == ":memory:":
        return None
    return Path(url.database)


def copy_database(target: Path) -> None:
    """Copia coherente aunque la app esté escribiendo; falla si la copia no está sana."""
    source = database_path()
    if source is None or not source.exists():
        raise RuntimeError("No hay ningún archivo SQLite que copiar")
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)
        status = dst.execute("PRAGMA quick_check").fetchone()[0]
    if status != "ok":
        raise RuntimeError(f"La copia de la base de datos está dañada: {status}")


def daily_backup() -> Optional[Path]:
    """Crea la copia de hoy si falta y borra las que pasen de BACKUP_KEEP."""
    source = database_path()
    if source is None or settings.backup_keep < 1:
        return None
    folder = source.parent / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"{PREFIX}{date.today().isoformat()}.sqlite3"
    if target.exists():
        return target

    partial = target.with_suffix(".tmp")
    partial.unlink(missing_ok=True)
    try:
        copy_database(partial)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)

    for old in sorted(folder.glob(f"{PREFIX}*.sqlite3"))[:-settings.backup_keep]:
        old.unlink()
    logger.info(f"Copia de seguridad creada: {target}")
    return target
