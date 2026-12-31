"""Permisos de las bases SQLite, que guardan emails y textos de los empleados."""

import contextlib
import logging
import os
import stat
import threading
from pathlib import Path

logger = logging.getLogger("nubbix.private")
_LOCK = threading.Lock()
_warned: set[Path] = set()


def make_private(path: Path) -> None:
    """Crea la base con permisos 600, o se los corrige. SQLite se los copia a sus archivos auxiliares.

    Es lo mejor que se pueda: si no se puede, avisa una vez y sigue. Que la ruta no sirva lo dice SQLite.

    Una base que ya existe no se abre: al cerrarla, POSIX suelta los bloqueos de SQLite de todo el proceso. Por
    eso tampoco se la crea mientras otro hilo podría estar abriéndola.
    """
    with _LOCK:
        with contextlib.suppress(OSError):
            os.close(os.open(path, os.O_CREAT | os.O_EXCL, 0o600))
        for file in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
            try:
                mode = file.stat().st_mode
                if stat.S_ISREG(mode) and mode & 0o077:
                    file.chmod(0o600)
            except FileNotFoundError:
                pass
            except OSError as e:
                if file not in _warned:
                    _warned.add(file)
                    logger.warning("no se pudieron ajustar los permisos de %s: %s", file.name, e.strerror)
