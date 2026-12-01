# EAP IIIF Book Downloader

Save a digitised item from the British Library’s Endangered Archives Programme (EAP) as a PDF or a set of JPEGs for offline reading.

## Quick start

Install Python 3.10 or newer on Windows, macOS, or Linux, then clone or download this repository. Open a terminal in the repository folder and run one of the commands below. The first PDF run installs `img2pdf` in the checkout’s `.venv` and needs internet access.

**Windows**

```bat
.\run_eap_book.bat "https://eap.bl.uk/archive-file/EAP127-6-70" --book-name "Sekh Pharider Puthi"
```

**macOS or Linux**

```sh
sh run_eap_book.sh "https://eap.bl.uk/archive-file/EAP127-6-70" --book-name "Sekh Pharider Puthi"
```

The example writes `output/Sekh Pharider Puthi/Sekh Pharider Puthi.pdf` inside the repository. Copy an `archive-file` link from an EAP item or use its IIIF image URL, such as `https://images.eap.bl.uk/EAP127/EAP127_6_70`. The example comes from [EAP127, a collection of popular-market Bengali books](https://eap.bl.uk/project/EAP127).

## Options

| Option | What it does |
| --- | --- |
| `--book-name NAME` | Sets the folder and filename prefix. Defaults to `EAP_Book`. |
| `--out-dir PATH` | Writes to a different parent folder. Relative paths start at your current directory. |
| `--pages N` | Downloads the first N pages and skips page-count discovery. |
| `--no-pdf` | Saves JPEGs only. Python’s standard library is sufficient. |
| `--pdf` | Creates a PDF. This is the default. |
| `--keep-images` | Keeps the JPEGs after successful PDF creation. |
| `--overwrite` | Downloads fresh page images and allows replacing an untracked PDF. |
| `--delete-images-on-failure` | Removes tracked page images if PDF creation fails. The default keeps them for retry. |
| `--delay-ms N` | Sets the pause between pages in milliseconds. Defaults to 300. |

For help or to use your own Python environment, run `python get_eap_book.py --help` (use `python3` if that is the command on your system). For direct PDF runs, first install the dependency with `python -m pip install -r requirements.txt` in that environment.

## Retrying a download

Run the same command again to reuse completed page images from the same item. The downloader records the source and page files in a hidden file in the book folder. Successful PDF runs remove the tracked JPEGs unless you use `--keep-images`.

If the folder contains JPEGs or a PDF from an older run without a source record, use a fresh `--out-dir` to keep those files, or use `--overwrite` to replace the matching files. Use a different output folder or book name for each archive item. If automatic discovery stops with a server error and you know the page count, rerun with `--pages N`.

If the launcher reports a broken `.venv`, move that folder aside before retrying, or run the Python script with your own environment.

## Development

```text
get_eap_book.py         Command entry point
eap_downloader/         CLI, IIIF requests, output handling, and launcher setup
tests/                  Offline regression tests
```

Run `python -m unittest discover -s tests -v` from the repository folder. Install `requirements.txt` to include the test that builds and inspects a real PDF.

## Use and license

Use the downloader for research, study, and other non-commercial work. Respect the EAP site’s access and reuse terms and any notices for the material. Keep the default request delay for routine downloads.

Created by [Md Mohsin Hossain](https://mdmohsinhossain.github.io/). The downloader is licensed under [CC BY-NC 4.0](LICENSE).
