# Milestone G report (packaging)

Files: VERSION, build/{build_portable,build_installer,verify_build}.ps1, build/{installer.iss,entry.py,make_icon.py,leadgen.ico}, README.md, docs/INSTALL.md.

Dev channel built end to end (PyInstaller 6.22.3 installed into venv): dist/LeadGen (400.8 MB folder, LeadGen-DEV.exe 10.4 MB),
zip LeadGen-portable-0.1.0-dev.zip 136.1 MB (engine 120.6 MB of the folder). Installer LeadGen-Setup-0.1.0-dev.exe 89.4 MB
(Inno Setup was NOT installed; build_installer.ps1 installed it via winget). verify_build.ps1: VERIFY OK, all 13 checks pass
(title "Welcome to LeadGen - DEV (not for distribution) - LeadGen", data\leadgen.db next to exe, nothing under AppData\LeadGen,
no stray node.exe, zip has no data/ or owner files).
Release channel: refuses to build while PUBLIC_KEY_B64 is empty (tested, fails closed). pubkey.py untouched.

Not verified: installer install/uninstall run not executed (compile only); release-channel build; signing (hook off).
Caveats:
- Dev channel gate is only a marker (env LEADGEN_CHANNEL=dev via runtime hook, channel.json, exe name, title suffix, version
  resource text). The license gate is not wired in app startup yet, so nothing is being disabled; Milestone O must honour it.
- leadgen.__version__ is 0.1.0 (cannot edit leadgen/); keep equal to VERSION.
- npm ci ran with npm's "allow-scripts" warning: baileys preinstall / protobufjs postinstall scripts were skipped; the engine
  starting under real WhatsApp use was not tested here.
- Version-info company "Arth", product "LeadGen"; no email in metadata. Email only in README/INSTALL text.
- Verify's AppData check only looks at LeadGen-named folders (Qt/other caches under other names are not covered).
- Uninstall "remove my data" is a Yes/No prompt (default No; silent keeps data), Inno has no native checkbox there.
After Milestone O lands: rebuild (build_portable.ps1 then build_installer.ps1), rerun verify_build.ps1; for release also
embed the key, generate the integrity manifest.
