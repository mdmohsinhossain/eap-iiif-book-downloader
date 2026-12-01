"""Prepare the checkout's PDF environment when a launcher needs it."""

import os
import subprocess
import sys
from pathlib import Path

from . import cli, iiif
from .output import PROJECT_ROOT, OutputError, atomic_file, directory_lock


def can_import_pdf(python: Path) -> bool:
    result = subprocess.run(
        [str(python), "-c", "import img2pdf"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    return result.returncode == 0


def pdf_python() -> Path:
    folder = PROJECT_ROOT / ".venv"
    if folder.resolve() != PROJECT_ROOT / folder.name:
        raise OutputError(f"The virtual environment points outside the checkout: {folder}")
    python = folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    requirements = PROJECT_ROOT / "requirements.txt"
    marker = folder / ".deps-ok"
    lock_name = ".eap-launcher.lock"

    folder.mkdir(exist_ok=True)
    with directory_lock(folder, lock_name):
        if not python.is_file():
            if any(path.name != lock_name for path in folder.iterdir()):
                raise OutputError(
                    f"No usable Python executable in {folder}. "
                    "Move that environment aside or use get_eap_book.py with your own Python."
                )
            try:
                import venv
            except ImportError as error:
                raise OutputError("Install your Python distribution's venv support to set up PDF mode.") from error
            venv.EnvBuilder(with_pip=True).create(folder)

        desired = requirements.read_bytes()
        recorded = marker.read_bytes() if marker.is_file() else None
        if recorded != desired or not can_import_pdf(python):
            subprocess.run(
                [str(python), "-m", "pip", "install", "-r", str(requirements)],
                check=True,
            )
            if not can_import_pdf(python):
                raise OutputError(f"img2pdf could not be imported in {folder}. Check that environment or move it aside.")
            with atomic_file(marker) as stream:
                stream.write(desired)
    return python


def main(argv: list[str]) -> int:
    args = cli.parse_args(argv)
    if not args.make_pdf:
        return cli.execute(args)

    try:
        iiif.normalize_url(args.url)
        python = pdf_python()
        command = [str(python), str(PROJECT_ROOT / "get_eap_book.py"), *argv]
        if os.name != "nt":
            os.execv(python, command)
        return subprocess.run(command).returncode
    except (OSError, ValueError, subprocess.CalledProcessError, OutputError) as error:
        print(f"Could not start the downloader: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
