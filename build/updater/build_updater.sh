#!/bin/sh
# Cross-compiles LeadOutreach-Engine-Update.exe on Linux/macOS (needs mingw-w64: apt install mingw-w64).
# On Windows use MSYS2/MinGW with the same gcc flags. Output: build/updater/LeadOutreach-Engine-Update.exe
set -e
cd "$(dirname "$0")"
python3 gen_payload.py
x86_64-w64-mingw32-windres version.rc -O coff -o version.o
x86_64-w64-mingw32-gcc -O2 -Wall -Wextra -municode -static -s updater.c version.o -o LeadOutreach-Engine-Update.exe -lshell32 -lole32 -luuid
sha256sum LeadOutreach-Engine-Update.exe
