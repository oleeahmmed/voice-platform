# Voice Platform (Bland AI)

This is the `bland` branch. The ElevenLabs version is on `main`, the Fish Audio version on `fish`.

AI phone agents for any business, set up in an admin panel instead of in code.

```text
Caller -> Twilio number -> Bland agent -> this platform -> the business's own API
```

- Several businesses, each with its own agents, information and API connections
- Any JSON API with an API key, Bearer token or username and password
- Test page for every tool, one-click publishing to Bland
- Twilio numbers, transfer to a person, call log with transcripts
- Client keys are stored encrypted and never sent to Bland

## Start on your computer

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe setup_env.py
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver 8001
```

Tests: `.\.venv\Scripts\python.exe manage.py test`

- [DEPLOY.md](DEPLOY.md): server with Dokploy
- [BUILD_LOG.md](BUILD_LOG.md): how it was built, step by step
