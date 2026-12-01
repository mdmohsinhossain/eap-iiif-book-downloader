import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.error import HTTPError

from eap_downloader import cli, iiif, launcher
from eap_downloader.output import PROJECT_ROOT, BookOutput, book_folder, directory_lock


ARCHIVE_URL = "https://eap.bl.uk/archive-file/EAP127-6-70"
IIIF_URL = "https://images.eap.bl.uk/EAP127/EAP127_6_70"
IMAGE_INFO = {"width": 800, "height": 600}
MOCK_JPEG = b"\xff\xd8page data\xff\xd9"


class Response(io.BytesIO):
    def __init__(self, content, length=None):
        super().__init__(content)
        self.length = length

    def getheader(self, name):
        return self.length if name == "Content-Length" else None


def missing(request, code=404):
    return HTTPError(request.full_url, code, "fixture response", {}, None)


class DownloadTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="eap tests ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.book = self.root / "Example Book"
        self.images = self.book / "Example Book_images"
        self.pdf = self.book / "Example Book.pdf"
        self.args = [ARCHIVE_URL, "--out-dir", str(self.root), "--book-name", "Example Book", "--delay-ms", "0"]
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(redirect_stdout(self.stdout))
        stack.enter_context(redirect_stderr(self.stderr))

    def page(self, number):
        return self.images / f"Example Book-{number:03d}.jpg"

    def server(self, images):
        def response(request, timeout):
            page = int(request.full_url.split(".jp2")[0].rsplit("/", 1)[-1])
            if page > len(images):
                raise missing(request)
            if request.full_url.endswith("/info.json"):
                return Response(json.dumps(IMAGE_INFO).encode())
            return Response(images[page - 1])
        return response

    def run_cli(self, *options, url=None):
        args = self.args.copy()
        if url is not None:
            args[0] = url
        return cli.main([*args, *options])

    def test_normalizes_archive_and_page_urls(self):
        self.assertEqual(iiif.normalize_url(ARCHIVE_URL + "?view=1"), IIIF_URL)
        self.assertEqual(iiif.normalize_url(IIIF_URL + "/12.jp2/info.json"), IIIF_URL)
        with self.assertRaises(ValueError):
            iiif.normalize_url("ftp://images.eap.bl.uk/EAP127/EAP127_6_70")

    def test_windows_reserved_name(self):
        self.assertEqual(book_folder("CON.txt", self.root).name, "_CON.txt")

    def test_discovers_and_reuses_pages_from_same_source(self):
        with patch.object(iiif, "urlopen", side_effect=self.server([MOCK_JPEG] * 2)) as network:
            self.assertEqual(self.run_cli("--no-pdf"), 0)
            self.assertEqual(network.call_count, 5)
        self.assertEqual(self.page(2).read_bytes(), MOCK_JPEG)

        with patch.object(iiif, "urlopen", side_effect=self.server([MOCK_JPEG] * 2)) as network:
            self.assertEqual(self.run_cli("--no-pdf", "--pages", "2", url=IIIF_URL), 0)
            self.assertEqual(network.call_count, 1)

    def test_failed_metadata_is_not_end_of_book(self):
        def response(request, timeout):
            if request.full_url.endswith("/1.jp2/info.json"):
                return Response(json.dumps(IMAGE_INFO).encode())
            raise missing(request, 503)

        with patch.object(iiif, "urlopen", side_effect=response), patch.object(iiif.time, "sleep"):
            self.assertEqual(self.run_cli("--no-pdf"), 1)
        self.assertIn("2.jp2/info.json", self.stderr.getvalue())
        self.assertIn("503", self.stderr.getvalue())
        self.assertFalse(self.page(1).exists())

    def test_invalid_metadata_retries_then_fails(self):
        with (
            patch.object(iiif, "urlopen", side_effect=lambda *_args, **_kwargs: Response(b"[]")) as network,
            patch.object(iiif.time, "sleep"),
        ):
            with self.assertRaisesRegex(iiif.DownloadError, "image dimensions"):
                iiif.fetch_info(IIIF_URL, 1)
            self.assertEqual(network.call_count, iiif.RETRIES + 1)

    def test_known_page_count_uses_image_size_fallbacks(self):
        def response(request, timeout):
            if "/full/full/" in request.full_url:
                return Response(MOCK_JPEG)
            raise missing(request)

        with patch.object(iiif, "urlopen", side_effect=response) as network:
            self.assertEqual(self.run_cli("--no-pdf", "--pages", "1"), 0)
        urls = [call.args[0].full_url for call in network.call_args_list]
        self.assertEqual(urls, [
            IIIF_URL + "/1.jp2/info.json",
            IIIF_URL + "/1.jp2/full/max/0/default.jpg",
            IIIF_URL + "/1.jp2/full/full/0/default.jpg",
        ])

    def test_truncated_response_is_retried(self):
        content = [
            Response(MOCK_JPEG, str(len(MOCK_JPEG) + 1)),
            Response(b"\xff\xd8\xff\xfe\x00\x07\xff\xd9abc\xff\xe0"),
            Response(MOCK_JPEG, str(len(MOCK_JPEG))),
        ]
        stream = io.BytesIO()
        with patch.object(iiif, "urlopen", side_effect=content) as network, patch.object(iiif.time, "sleep"):
            iiif.download_image(IIIF_URL, 1, "full/max", stream)
        self.assertEqual(network.call_count, 3)
        self.assertEqual(stream.getvalue(), MOCK_JPEG)

    def test_failed_overwrite_preserves_image(self):
        with patch.object(iiif, "urlopen", side_effect=self.server([MOCK_JPEG])):
            self.assertEqual(self.run_cli("--no-pdf"), 0)

        def unavailable(request, timeout):
            raise missing(request)

        with patch.object(iiif, "urlopen", side_effect=unavailable):
            self.assertEqual(self.run_cli("--no-pdf", "--pages", "1", "--overwrite"), 1)
        self.assertEqual(self.page(1).read_bytes(), MOCK_JPEG)
        self.assertEqual(list(self.images.glob(".eap-*.tmp")), [])

    def test_resumes_after_interrupted_file_replacement(self):
        replace = Path.replace

        def interrupt_after_replace(path, destination):
            result = replace(path, destination)
            if destination.suffix == ".jpg":
                raise KeyboardInterrupt
            return result

        source = self.server([MOCK_JPEG])
        with patch.object(iiif, "urlopen", side_effect=source), patch.object(Path, "replace", interrupt_after_replace):
            self.assertEqual(self.run_cli("--no-pdf", "--pages", "1"), 130)
        self.assertEqual(self.page(1).read_bytes(), MOCK_JPEG)

        with patch.object(iiif, "urlopen", side_effect=source) as network:
            self.assertEqual(self.run_cli("--no-pdf", "--pages", "1"), 0)
            self.assertEqual(network.call_count, 1)

    def test_untracked_page_is_left_in_place(self):
        self.images.mkdir(parents=True)
        self.page(1).write_bytes(b"legacy file")
        with patch.object(iiif, "urlopen", side_effect=self.server([MOCK_JPEG])) as network:
            self.assertEqual(self.run_cli("--no-pdf", "--pages", "1"), 1)
            self.assertEqual(network.call_count, 1)
        self.assertEqual(self.page(1).read_bytes(), b"legacy file")
        self.assertIn("--overwrite", self.stderr.getvalue())

        with patch.object(iiif, "urlopen", side_effect=self.server([MOCK_JPEG])):
            self.assertEqual(self.run_cli("--no-pdf", "--pages", "1", "--overwrite"), 0)
        self.assertEqual(self.page(1).read_bytes(), MOCK_JPEG)

    def test_refuses_to_mix_sources(self):
        with patch.object(iiif, "urlopen", side_effect=self.server([MOCK_JPEG])) as network:
            self.assertEqual(self.run_cli("--no-pdf"), 0)
            network.reset_mock()
            self.assertEqual(self.run_cli("--no-pdf", "--overwrite", url=IIIF_URL + "_other"), 1)
            network.assert_not_called()
        self.assertEqual(self.page(1).read_bytes(), MOCK_JPEG)

    def test_lock_prevents_concurrent_writer(self):
        cwd = PROJECT_ROOT
        self.book.mkdir()
        with directory_lock(self.book):
            result = subprocess.run(
                [sys.executable, str(cwd / "get_eap_book.py"), *self.args, "--no-pdf", "--pages", "1"],
                cwd=cwd, capture_output=True, text=True, timeout=10,
            )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("Another downloader", result.stderr)

    def test_cleanup_keeps_changed_and_unrelated_files(self):
        with patch.object(iiif, "urlopen", side_effect=self.server([MOCK_JPEG] * 2)):
            self.assertEqual(self.run_cli("--no-pdf"), 0)
        stamp = self.page(1).stat()
        replacement = b"x" * len(MOCK_JPEG)
        self.page(1).write_bytes(replacement)
        os.utime(self.page(1), ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        note = self.images / "notes.txt"
        note.write_text("keep", encoding="utf-8")
        with directory_lock(self.book):
            output = BookOutput(self.book, IIIF_URL)
            output.clean_images(output.image_paths(2))
        self.assertEqual(self.page(1).read_bytes(), replacement)
        self.assertFalse(self.page(2).exists())
        self.assertTrue(note.exists())

    def test_failed_pdf_preserves_existing_pdf(self):
        self.book.mkdir()
        self.pdf.write_bytes(b"previous PDF")

        def convert(paths, outputstream):
            outputstream.write(b"partial PDF")
            raise ValueError("bad image")

        output = BookOutput(self.book, IIIF_URL)
        with self.assertRaisesRegex(ValueError, "bad image"):
            output.create_pdf([self.page(1)], convert)
        self.assertEqual(self.pdf.read_bytes(), b"previous PDF")
        self.assertEqual(list(self.book.glob(".eap-*.tmp")), [])

    def test_legacy_pdf_requires_explicit_overwrite(self):
        self.book.mkdir()
        self.pdf.write_bytes(b"legacy PDF")

        def convert(paths, outputstream):
            outputstream.write(b"%PDF-1.4\nfixture")

        mock_pdf = SimpleNamespace(convert=convert)
        with patch.dict(sys.modules, {"img2pdf": mock_pdf}), patch.object(iiif, "urlopen") as network:
            self.assertEqual(self.run_cli("--pages", "1"), 1)
            network.assert_not_called()
        self.assertEqual(self.pdf.read_bytes(), b"legacy PDF")

        with (
            patch.dict(sys.modules, {"img2pdf": mock_pdf}),
            patch.object(iiif, "urlopen", side_effect=self.server([MOCK_JPEG])),
        ):
            self.assertEqual(self.run_cli("--pages", "1", "--overwrite"), 0)
        self.assertEqual(self.pdf.read_bytes(), b"%PDF-1.4\nfixture")

    @unittest.skipUnless(importlib.util.find_spec("img2pdf"), "install requirements.txt to test PDF output")
    def test_pdf_page_order_and_cleanup(self):
        import pikepdf
        from PIL import Image

        jpeg_data = []
        for size in [(32, 12), (12, 32)]:
            image = io.BytesIO()
            Image.new("RGB", size).save(image, format="JPEG", dpi=(72, 72))
            jpeg_data.append(image.getvalue())

        with patch.object(iiif, "urlopen", side_effect=self.server(jpeg_data)):
            self.assertEqual(self.run_cli(), 0, self.stderr.getvalue())
        with pikepdf.Pdf.open(self.pdf) as document:
            self.assertEqual([tuple(int(x) for x in page.MediaBox)[2:] for page in document.pages], [(32, 12), (12, 32)])
        self.assertFalse(self.images.exists())

        with patch.object(iiif, "urlopen") as network:
            self.assertEqual(self.run_cli("--overwrite", url=IIIF_URL + "_other"), 1)
            network.assert_not_called()


class LauncherTests(unittest.TestCase):
    def test_help_and_argument_validation_without_setup(self):
        with tempfile.TemporaryDirectory(prefix="eap checkout ") as directory:
            checkout = Path(directory)
            wrapper = "run_eap_book.bat" if os.name == "nt" else "run_eap_book.sh"
            for name in ("get_eap_book.py", wrapper):
                shutil.copyfile(PROJECT_ROOT / name, checkout / name)
            shutil.copytree(PROJECT_ROOT / "eap_downloader", checkout / "eap_downloader")
            command = ["cmd.exe", "/d", "/c", wrapper] if os.name == "nt" else ["sh", wrapper]

            result = subprocess.run([*command, "--help"], cwd=checkout, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("--no-pdf", result.stdout)
            result = subprocess.run(
                [*command, ARCHIVE_URL, "--book-name", "A spaced title", "--pages", "0"],
                cwd=checkout, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn("--pages", result.stderr)
            self.assertNotIn("unrecognized arguments", result.stderr)
            self.assertFalse((checkout / ".venv").exists())

    def test_cli_can_report_unicode_paths_on_an_ascii_console(self):
        with tempfile.TemporaryDirectory() as directory:
            blocked = Path(directory) / "বাংলা"
            blocked.write_bytes(b"keep")
            result = subprocess.run(
                [
                    sys.executable, str(PROJECT_ROOT / "get_eap_book.py"), ARCHIVE_URL,
                    "--no-pdf", "--out-dir", str(blocked), "--pages", "1",
                ],
                env=dict(os.environ, PYTHONIOENCODING="ascii:strict"),
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("Error:", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(blocked.read_bytes(), b"keep")

    def test_missing_venv_python_does_not_delete_existing_files(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory).resolve()
            folder = checkout / ".venv"
            folder.mkdir()
            user_file = folder / "notes.txt"
            user_file.write_text("keep", encoding="utf-8")
            with patch.object(launcher, "PROJECT_ROOT", checkout):
                with self.assertRaisesRegex(launcher.OutputError, "No usable Python"):
                    launcher.pdf_python()
            self.assertEqual(user_file.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
