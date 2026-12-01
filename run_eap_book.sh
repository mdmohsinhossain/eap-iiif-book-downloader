#!/bin/sh
set -eu

script_dir=$(CDPATH= cd "$(dirname "$0")" && pwd)

for python in python3 python; do
    if "$python" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
        exec "$python" "$script_dir/get_eap_book.py" --launcher "$@"
    fi
done

echo "Python 3.10 or newer is required." >&2
exit 1
