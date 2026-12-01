"""Command-line options and the download workflow."""

import argparse
import sys
import time
from pathlib import Path

from . import iiif
from .output import BookOutput, DEFAULT_BOOK_NAME, OutputError, book_folder, directory_lock


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def nonnegative_int(value: str) -> int:
    number = int(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be at least 0")
    return number


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download a British Library EAP archive item as a PDF or a set of JPEGs.",
    )
    parser.add_argument("url", help="EAP archive-file URL or images.eap.bl.uk IIIF URL")
    parser.add_argument("--pages", type=positive_int, help="known page count; skip discovery")
    parser.add_argument("--book-name", default=DEFAULT_BOOK_NAME, help=f"output name (default: {DEFAULT_BOOK_NAME})")
    parser.add_argument("--out-dir", type=Path, help="output parent (default: output/ in the checkout)")
    parser.add_argument("--delay-ms", type=nonnegative_int, default=300, help="delay between pages (default: 300)")
    parser.add_argument("--pdf", dest="make_pdf", action="store_true", default=True, help="create a PDF (default)")
    parser.add_argument("--no-pdf", dest="make_pdf", action="store_false", help="save JPEGs only")
    parser.add_argument("--keep-images", action="store_true", help="keep JPEGs after creating the PDF")
    parser.add_argument("--overwrite", action="store_true", help="redownload JPEGs and allow replacing an untracked PDF")
    parser.add_argument("--delete-images-on-failure", action="store_true", help="remove tracked JPEGs if PDF creation fails")
    return parser.parse_args(argv)


def get_page_details(base_url: str, pages: int | None, delay: float) -> tuple[int, str]:
    if pages is None:
        print("Detecting page count...")
        pages, info = iiif.discover_pages(base_url, delay)
        print(f"Found {pages} pages.")
    else:
        try:
            info = iiif.fetch_info(base_url, 1)
        except iiif.DownloadError as error:
            print(f"Could not read image metadata. Using standard IIIF sizes.\n  {error}", file=sys.stderr)
            info = {}
    return pages, iiif.image_size(info)


def fetch_images(
    output: BookOutput, paths: list[Path], reusable: set[Path], size: str, delay: float,
) -> bool:
    failed = False
    for page, path in enumerate(paths, start=1):
        progress = f"[{page}/{len(paths)}]"
        if path in reusable:
            print(f"{progress} Kept {path.name}")
            continue
        try:
            with output.replace_file(path) as stream:
                iiif.download_image(output.source, page, size, stream)
        except iiif.DownloadError as error:
            print(f"{progress} {error}", file=sys.stderr)
            failed = True
        else:
            print(f"{progress} Saved {path.name}")
        if delay and page < len(paths):
            time.sleep(delay)
    return not failed


def make_pdf(output: BookOutput, paths: list[Path], convert, args: argparse.Namespace) -> int:
    try:
        output.create_pdf(paths, convert)
    except Exception as error:
        print(f"Could not create PDF: {error}", file=sys.stderr)
        if args.delete_images_on_failure:
            output.clean_images(paths)
        else:
            print(f"Images kept for retry in {output.images}")
        return 1

    print(f"PDF saved to {output.pdf}")
    if args.keep_images:
        print(f"Images kept in {output.images}")
    else:
        output.clean_images(paths)
    return 0


def run(args: argparse.Namespace) -> int:
    base_url = iiif.normalize_url(args.url)
    folder = book_folder(args.book_name, args.out_dir)
    if args.make_pdf:
        try:
            import img2pdf
        except ImportError as error:
            raise OutputError(
                "PDF mode needs img2pdf. Use a launcher, install requirements.txt in your Python "
                "environment, or add --no-pdf."
            ) from error

    folder.mkdir(parents=True, exist_ok=True)
    with directory_lock(folder):
        output = BookOutput(folder, base_url)
        if args.make_pdf:
            output.check_file(output.pdf, args.overwrite)

        delay = args.delay_ms / 1000
        pages, size = get_page_details(base_url, args.pages, delay)
        paths = output.image_paths(pages)
        reusable = output.prepare_images(paths, args.overwrite)
        complete = fetch_images(output, paths, reusable, size, delay)
        if not complete or not args.make_pdf:
            print(f"Page images in {output.images}")
            return 0 if complete else 1
        return make_pdf(output, paths, img2pdf.convert, args)


def execute(args: argparse.Namespace) -> int:
    try:
        return run(args)
    except (ValueError, OSError, iiif.DownloadError, OutputError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


def main(argv: list[str]) -> int:
    return execute(parse_args(argv))
