# Installing LeadOutreach

Publisher: Arth. Support: arth.j1911@gmail.com

## Portable zip
1. Download `LeadOutreach-portable-<version>.zip`. If Windows blocked it, right-click the zip > Properties > tick **Unblock** > OK.
2. Extract the whole folder somewhere you can write to (for example `D:\LeadOutreach`). Do not run it from inside the zip.
3. Double-click `LeadOutreach.exe`. The first-run wizard starts.
4. Your data is in `LeadOutreach\data` (created on first run). Copy the whole folder to move or back up. Deleting the folder removes everything.

Nothing is written to AppData or the registry by the app's data layer. The WhatsApp component (`engine\`, a bundled Node.js) runs only while WhatsApp features are in use and is stopped when you close LeadOutreach.

## Installer
Run `LeadOutreach-Setup-<version>.exe`. It installs per user to `%LOCALAPPDATA%\Programs\LeadOutreach` (no administrator rights), with a Start Menu shortcut and an optional desktop shortcut. Your data lives in the `data` folder inside the install folder. Updating by running a newer installer keeps it.

Uninstall (Settings > Apps, or Start Menu > Uninstall LeadOutreach) removes the program. It then asks "Also remove my data?" (default **No**). Silent uninstalls always keep data.

## Windows SmartScreen (unsigned builds)
Until the build is code-signed, Windows Defender SmartScreen may say "Windows protected your PC" for the exe or installer.
Click **More info**, then **Run anyway**. Some antivirus tools flag any new unsigned PyInstaller app; if so, use the
portable zip and add an exclusion for the folder, or contact support.

## Signing (optional, off by default)
Set `LEADGEN_SIGN_THUMBPRINT` to the SHA-1 thumbprint of a code-signing certificate in your certificate store
(and have `signtool.exe` from the Windows SDK on PATH) before running `build_portable.ps1` / `build_installer.ps1`;
both then sign their outputs with SHA-256 and a timestamp. Azure Trusted Signing can be added the same way (not wired yet).

## Build channels
| | `-Channel dev` | `-Channel release` |
|---|---|---|
| exe | `LeadOutreach-DEV.exe`, title suffix " - DEV (not for distribution)" | `LeadOutreach.exe` |
| license | gate disabled (`LEADGEN_CHANNEL=dev`, also `channel.json`) | required |
| zip | `LeadOutreach-portable-<v>-dev.zip` | `LeadOutreach-portable-<v>.zip` |

**Release fails closed:** `build_portable.ps1 -Channel release` aborts while `PUBLIC_KEY_B64` in
`leadgen/licensing/pubkey.py` is empty. Before the first release: embed the production public key(s) and `SERVER_URL`,
build with `-Channel release`, which signs the integrity manifest itself (needs `build/release_manifest.key`; see `docs/LICENSING.md`), then run `builderify_release.ps1`.

Note: the dev channel currently only marks the build (env var, title, file name). The license gate itself is wired
into the app by the licensing/startup work (milestone O); it must honour `LEADGEN_CHANNEL=dev` to skip the gate.
Rebuild after that lands. The app's `__version__` (`leadgen/__init__.py`) should be kept equal to the `VERSION` file.
