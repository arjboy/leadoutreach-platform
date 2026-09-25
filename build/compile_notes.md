# Planned compiled/obfuscated build (NOT run yet)

## Why PyInstaller alone is easy to unpack

`pyinstaller` bundles the interpreter, dependencies and your modules as `.pyc` bytecode inside a
CArchive appended to (or next to) the exe. Tools such as `pyinstxtractor` unpack it in seconds and
`pycdc`/`decompyle3`/`uncompyle6` (or for 3.11+ `pylingual`-style decompilers) turn the `.pyc` back into
near-original source. Encrypting the archive (`--key`) only hides files until the process starts, since the key
is in the exe. So the licensing checks, embedded public key, manifest and salt are readable and patchable.

## Plan: Nuitka

1. Compile the `leadgen` package (at least `leadgen/licensing/**`, `leadgen/services/outreach.py`,
   `leadgen/services/scheduler.py`) to native code:
   `python -m nuitka --standalone --enable-plugin=pyside6 --include-package=leadgen --nofollow-import-to=pytest
   --windows-console-mode=disable --output-dir=dist leadgen/__main__.py` (use `--onefile` only if startup
   time is acceptable; standalone folder + installer is preferable).
2. No `.py`/`.pyc` of our code ships. The integrity manifest then hashes the compiled artifacts
   (the `.pyd`/exe files) instead of `.py` sources: run `build/make_manifest.py --root dist/LeadOutreach.dist
   --pattern "*.exe" --pattern "leadgen/*.pyd"` (adjust patterns to the Nuitka layout) after the build, and
   sign with the release manifest key kept off the repo.
3. Hardening on top (each optional, all bypassable by a dedicated attacker):
   - move constants (public key, salt) into compiled code and split/mask them (do not keep them as plain literals);
   - `--python-flag=no_asserts,no_docstrings`, strip symbols, no debug info;
   - duplicate the licence checks as separate compiled call sites (already several `guard.*` entry points);
   - code-sign the exe with an Authenticode certificate so tampering invalidates the signature and SmartScreen
     reputation builds over time (does not stop cracking, but detects casual repacks).
4. Engine: `build/prepare_engine.ps1` (node + production `node_modules`) then
   `build/prepare_protected_engine.py` to produce `engine/wa_engine.lgp`; ship only the encrypted archive plus
   `node.exe`. The engine key lives on the license server and in the release notes of the build machine only.
5. Per-release rotation: new engine key + manifest signing on every release; the server hands out the key that
   matches the client's `app_version` (a simple map on the server) so old builds keep working until retired.
6. Not a goal: anti-debugging tricks or packers (VMProtect/Themida). They cost support headaches and false
   antivirus positives for a small gain against a determined cracker.

## Verification checklist for the compiled build

- unpacking tools find no `leadgen` `.pyc` files; strings of the exe do not show the public key/salt in plain text;
- `require_license()` fails closed with an empty/incorrect public key;
- modifying any manifest-listed file makes `verify_integrity()` fail and the app refuse to start;
- engine starts only after activation; the decrypted folder is removed on exit.
