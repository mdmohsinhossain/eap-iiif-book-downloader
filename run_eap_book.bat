@echo off
setlocal

py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto use_py

python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto use_python

echo Python 3.10 or newer is required. >&2
exit /b 1

:use_py
py -3 "%~dp0get_eap_book.py" --launcher %*
exit /b %ERRORLEVEL%

:use_python
python "%~dp0get_eap_book.py" --launcher %*
exit /b %ERRORLEVEL%
