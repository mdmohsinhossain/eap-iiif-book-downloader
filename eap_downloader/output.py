"""Output paths, download ownership, and safe replacement of local files."""

import errno
import hashlib
import json
import os
import re
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO, Iterator


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BOOK_NAME = "EAP_Book"
STATE_FILE = ".eap-downloader.json"
LOCK_FILE = ".eap-downloader.lock"
WINDOWS_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])", re.IGNORECASE)


class OutputError(RuntimeError):
    """An output path needs attention before it can be used safely."""


def book_folder(name: str, out_dir: Path | None) -> Path:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" ._") or DEFAULT_BOOK_NAME
    if WINDOWS_RESERVED.fullmatch(name.partition(".")[0].rstrip()):
        name = f"_{name}"

    parent = out_dir.expanduser().absolute() if out_dir is not None else PROJECT_ROOT / "output"
    return parent if parent.name == name else parent / name


@contextmanager
def directory_lock(folder: Path, filename: str = LOCK_FILE) -> Iterator[None]:
    path = folder / filename
    if path.is_symlink():
        raise OutputError(f"The lock path is a symbolic link: {path}")

    with path.open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            if error.errno in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise OutputError(f"Another downloader is using {folder}. Try again when it finishes.") from error
            raise

        # Closing the file releases the OS lock. Keeping its path avoids racing
        # with another process opening the same lock file.
        yield


@contextmanager
def atomic_file(destination: Path) -> Iterator[BinaryIO]:
    stream = NamedTemporaryFile(dir=destination.parent, prefix=".eap-", suffix=".tmp", delete=False)
    temp_path = Path(stream.name)
    try:
        with stream:
            yield stream
        temp_path.replace(destination)
    finally:
        temp_path.unlink(missing_ok=True)


def file_digest(stream: BinaryIO) -> str:
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


class BookOutput:
    """Track reusable images for one IIIF source while the book lock is held."""

    def __init__(self, folder: Path, source: str):
        self.folder = folder
        self.source = source
        self.images = folder / f"{folder.name}_images"
        self.pdf = folder / f"{folder.name}.pdf"
        self.state = folder / STATE_FILE
        self.files = self.read_state()

    def read_state(self) -> dict[str, list[str]]:
        if self.state.is_symlink():
            raise OutputError(f"The download record is a symbolic link: {self.state}")
        try:
            data = json.loads(self.state.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (UnicodeError, json.JSONDecodeError) as error:
            raise OutputError(f"Cannot read {self.state}. Choose a different --out-dir.") from error

        if (
            not isinstance(data, dict)
            or not isinstance(data.get("source"), str)
            or not isinstance(data.get("files"), dict)
            or not all(isinstance(hashes, list) for hashes in data["files"].values())
        ):
            raise OutputError(f"Invalid download record in {self.state}. Choose a different --out-dir.")
        if data["source"] != self.source:
            raise OutputError(f"{self.folder} belongs to a different IIIF URL. Choose another --out-dir or --book-name.")
        return data["files"]

    def save_state(self) -> None:
        with atomic_file(self.state) as stream:
            data = json.dumps({"source": self.source, "files": self.files}, ensure_ascii=False)
            stream.write((data + "\n").encode("utf-8"))

    def image_paths(self, page_count: int) -> list[Path]:
        width = max(3, len(str(page_count)))
        return [self.images / f"{self.folder.name}-{page:0{width}d}.jpg" for page in range(1, page_count + 1)]

    def check_file(self, path: Path, overwrite: bool) -> bool:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise OutputError(f"Expected a regular file at {path}. Choose a different --out-dir.")
        if not path.exists() or overwrite:
            return False
        if not self.owned_digest(path):
            raise OutputError(
                f"Cannot verify the source of {path}. "
                "Choose another --out-dir or use --overwrite to replace the existing file."
            )
        return True

    def prepare_images(self, paths: list[Path], overwrite: bool) -> set[Path]:
        if self.images.is_symlink() or self.images.resolve() != self.folder.resolve() / self.images.name:
            raise OutputError(f"The image folder points outside its expected path: {self.images}")

        reusable = {path for path in paths if self.check_file(path, overwrite)}
        self.images.mkdir(exist_ok=True)
        return reusable

    def owned_digest(self, path: Path) -> str | None:
        known = self.files.get(path.name)
        if not known or path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as stream:
            value = file_digest(stream)
        return value if value in known else None

    @contextmanager
    def replace_file(self, path: Path) -> Iterator[BinaryIO]:
        with atomic_file(path) as stream:
            yield stream
            stream.seek(0)
            new_digest = file_digest(stream)
            old_digest = self.owned_digest(path)
            # Record both versions before replacing the file. An interruption
            # leaves either the old copy or the new copy safe to resume.
            self.files[path.name] = [old_digest, new_digest] if old_digest and old_digest != new_digest else [new_digest]
            self.save_state()

    def clean_images(self, image_paths: list[Path]) -> None:
        for path in image_paths:
            if self.owned_digest(path):
                path.unlink()
            self.files.pop(path.name, None)
        self.save_state()
        with suppress(OSError):
            self.images.rmdir()

    def create_pdf(self, image_paths: list[Path], convert) -> None:
        with self.replace_file(self.pdf) as stream:
            convert([str(path) for path in image_paths], outputstream=stream)
            if not stream.tell():
                raise OutputError("PDF conversion returned an empty file.")
