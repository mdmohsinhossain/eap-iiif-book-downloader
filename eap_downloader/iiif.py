"""Translate EAP URLs and read numbered pages from the IIIF server."""

import http.client
import json
import re
import shutil
import time
from typing import BinaryIO, Callable, TypeVar
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen


TIMEOUT = 30
RETRIES = 2
USER_AGENT = "eap-iiif-book-downloader/1.0"
IMAGE_SIZES = ("full/max", "full/full", "full/!8000,8000")
T = TypeVar("T")


class DownloadError(RuntimeError):
    """The server did not supply a usable page or image description."""


class PageNotFound(DownloadError):
    """The server returned HTTP 404."""


class InvalidResponse(ValueError):
    """A successful HTTP response contained unusable data."""


def normalize_url(url: str) -> str:
    parsed = urlsplit(url.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("Use a complete HTTP or HTTPS EAP URL.")

    host = parsed.netloc.lower()
    parts = [part for part in parsed.path.split("/") if part]
    if host == "eap.bl.uk" and len(parts) >= 2 and parts[0] == "archive-file":
        archive_id = parts[1]
        if not re.fullmatch(r"EAP[A-Za-z0-9]+(?:-[A-Za-z0-9_]+)+", archive_id):
            raise ValueError(f"Unsupported EAP archive identifier: {archive_id}")
        collection = archive_id.split("-", 1)[0]
        return f"https://images.eap.bl.uk/{collection}/{archive_id.replace('-', '_')}"

    if host == "images.eap.bl.uk":
        for index, part in enumerate(parts):
            if re.fullmatch(r"[0-9]+\.jp2", part):
                parts = parts[:index]
                break
        if len(parts) < 2:
            raise ValueError("The IIIF URL must include the collection and item paths.")
        return urlunsplit((parsed.scheme, host, "/" + "/".join(parts), "", ""))

    raise ValueError("Use an eap.bl.uk archive-file URL or an images.eap.bl.uk IIIF URL.")


def request(url: str, read: Callable[[http.client.HTTPResponse], T]) -> T:
    for attempt in range(RETRIES + 1):
        try:
            with urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=TIMEOUT) as response:
                return read(response)
        except HTTPError as error:
            error.close()
            if error.code == 404:
                raise PageNotFound(f"{url}: HTTP 404") from error
            retryable = error.code in {408, 429} or 500 <= error.code < 600
            if not retryable or attempt == RETRIES:
                raise DownloadError(f"{url}: {error}") from error
        except (
            URLError, TimeoutError, ConnectionError, http.client.HTTPException, InvalidResponse,
        ) as error:
            if attempt == RETRIES:
                raise DownloadError(f"{url}: {error}") from error
        time.sleep(0.5 * (attempt + 1))
    raise AssertionError("request retries exhausted without an error")


def read_image_info(response: http.client.HTTPResponse) -> dict:
    try:
        info = json.load(response)
    except (UnicodeError, json.JSONDecodeError) as error:
        raise InvalidResponse("invalid IIIF JSON") from error

    if not isinstance(info, dict) or any(
        type(info.get(key)) is not int or info[key] <= 0 for key in ("width", "height")
    ):
        raise InvalidResponse("IIIF metadata is missing valid image dimensions")
    return info


def fetch_info(base_url: str, page: int) -> dict:
    return request(f"{base_url}/{page}.jp2/info.json", read_image_info)


def discover_pages(base_url: str, delay: float) -> tuple[int, dict]:
    try:
        first_page = fetch_info(base_url, 1)
    except PageNotFound as error:
        raise DownloadError(f"No pages found under {base_url}.") from error

    page = 2
    while True:
        if delay:
            time.sleep(delay)
        try:
            fetch_info(base_url, page)
        except PageNotFound:
            return page - 1, first_page
        page += 1


def image_size(info: dict) -> str:
    if any(info.get(key) for key in ("maxWidth", "maxHeight", "maxArea")):
        return IMAGE_SIZES[0]

    sizes = info.get("sizes")
    if isinstance(sizes, list):
        dimensions = [
            (size["width"], size["height"])
            for size in sizes
            if isinstance(size, dict)
            and all(type(size.get(key)) is int and size[key] > 0 for key in ("width", "height"))
        ]
        if dimensions:
            width, height = max(dimensions, key=lambda size: size[0] * size[1])
            return f"full/{width},{height}"
    return IMAGE_SIZES[0]


def download_image(base_url: str, page: int, size: str, stream: BinaryIO) -> None:
    def copy_image(response: http.client.HTTPResponse) -> None:
        stream.seek(0)
        stream.truncate()
        signature = response.read(2)
        if signature != b"\xff\xd8":
            raise InvalidResponse("response is not a JPEG")
        stream.write(signature)
        shutil.copyfileobj(response, stream)
        length = response.getheader("Content-Length")
        received = stream.tell()
        if length and length.isdecimal() and received != int(length):
            raise InvalidResponse("incomplete JPEG download")
        # Some servers omit Content-Length. A JPEG still needs an end marker.
        stream.seek(max(2, received - 2))
        if stream.read(2) != b"\xff\xd9":
            raise InvalidResponse("incomplete JPEG download")

    failures = []
    for candidate in dict.fromkeys((size, *IMAGE_SIZES)):
        url = f"{base_url}/{page}.jp2/{candidate}/0/default.jpg"
        try:
            request(url, copy_image)
        except DownloadError as error:
            failures.append(str(error))
        else:
            return
    raise DownloadError(f"Page {page}: " + "\n  ".join(failures))
