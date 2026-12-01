"""Small shared primitives for durable, locally owned analysis records."""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import tempfile


def file_hash(path):
    with Path(path).open("rb") as stream:
        return (
            hashlib.file_digest(stream, "sha256").hexdigest()
            if hasattr(hashlib, "file_digest")
            else _stream_hash(stream)
        )


def _stream_hash(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1048576), b""):
        digest.update(block)
    return digest.hexdigest()


def signature(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, allow_nan=False, separators=(",", ":")
        ).encode()
    ).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def atomic_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save_json(path, value):
    atomic_text(
        path, json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    )


@contextmanager
def locked(directory):
    """An OS-released lock also works after a terminated process."""
    with (Path(directory) / ".xafs.lock").open("a+b") as guard:
        if os.name == "nt":
            import msvcrt

            guard.seek(0, 2)
            if not guard.tell():
                guard.write(b"\0")
                guard.flush()
            guard.seek(0)
            try:
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                raise ValueError(
                    "This workspace is busy; retry when the active job finishes"
                ) from exc
        else:
            import fcntl

            try:
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError(
                    "This workspace is busy; retry when the active job finishes"
                ) from exc
        yield
