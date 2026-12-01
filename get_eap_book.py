#!/usr/bin/env python3
"""Run the EAP IIIF book downloader from a checkout."""

import sys


if __name__ == "__main__":
    if sys.version_info < (3, 10):
        sys.exit("Python 3.10 or newer is required.")

    # Some redirected consoles still use a legacy encoding.
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.stderr.reconfigure(errors="backslashreplace")

    args = sys.argv[1:]
    if args[:1] == ["--launcher"]:
        from eap_downloader.launcher import main

        sys.exit(main(args[1:]))

    from eap_downloader.cli import main

    sys.exit(main(args))
