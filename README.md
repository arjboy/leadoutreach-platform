# LeadOutreach

Portable Windows desktop app for finding local business leads and managing outreach.
See `docs/SPEC.md` for requirements.

Dev: `venv/Scripts/python.exe -m pytest tests -v`

Data lives in `data/` next to the app (override with `LEADGEN_DATA_DIR`).

## Install and run (Windows)

Two ways, same app:

- **Portable:** unzip `LeadOutreach-portable-<version>.zip` anywhere (not inside a read-only or synced folder) and run
  `LeadOutreach.exe`. Everything you create lives in the `data` folder next to it. Nothing is written to AppData.
  To move or back up LeadOutreach, copy the whole folder.
- **Installer:** run `LeadOutreach-Setup-<version>.exe`. It installs for your user only (no admin prompt), adds a
  Start Menu entry and an optional desktop shortcut. Uninstall keeps your data unless you choose to remove it.

**Windows SmartScreen.** Builds are not code-signed yet, so Windows may show "Windows protected your PC".
Click **More info**, then **Run anyway**. This appears once per download. If the zip's files are blocked,
right-click the zip, Properties, tick **Unblock**, before extracting.

## Building (developers)

```
powershell -File build\build_portable.ps1 -Channel dev        # license gate off, exe is LeadOutreach-DEV.exe, NOT for distribution
powershell -File build\build_portable.ps1 -Channel release    # license required; refuses to build while the public key is empty
powershell -File build\verify_build.ps1                       # clean-data-dir smoke test of the built zip
powershell -File build\build_installer.ps1                    # Inno Setup installer (installs Inno via winget if missing)
```

The version comes from the `VERSION` file. Output goes to `dist/`. See `docs/INSTALL.md`.

## Support

Publisher: Arth. Support: arth.j1911@gmail.com
