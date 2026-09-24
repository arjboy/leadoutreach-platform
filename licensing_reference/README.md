# licensing_reference (NOT FOR PRODUCTION)

A small FastAPI + SQLite implementation of `docs/LICENSE_API.md`. It exists so the client in
`leadgen/licensing/` can be tested end to end, offline, against a real HTTP server, and as an
executable spec for the production server (Cloudflare Worker + D1).

**Do not deploy this.** No admin HTTP API, no Postgres, no Docker, no dashboard, in-memory rate
limits only. Secrets live in a local folder. Production hosting is a separate implementation of
the same contract.

```
pip install -r licensing_reference/requirements.txt
python -m licensing_reference.admin init                 # creates secrets, prints PUBLIC key
python -m licensing_reference.admin generate --count 3 --plan year --out keys.csv
python -m licensing_reference.admin list
uvicorn --factory licensing_reference.serve:make_app --port 8787
```

Admin commands: `init pubkey generate list show revoke reset-device extend stats announce release`.
Env: `LICENSING_DATA_DIR`, `OFFLINE_GRACE_DAYS`, `TRUST_PROXY`.
