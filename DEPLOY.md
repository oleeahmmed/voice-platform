# Deploy: VPS + Dokploy (Fish Audio)

Eta `fish` branch. ElevenLabs version (`main`) theke alada service, alada domain ar alada database diye deploy korun.

Age [testing-api-readymade](https://github.com/oleeahmmed/testing-api-readymade) deploy korun, tarpor eta. Karon ei platform oi API call kore.

## 1. Domain

Duita subdomain VPS-er IP-te point korun (A record), jemon:

| Project | Domain |
|---|---|
| testing-api-readymade | `api.example.com` |
| voice-platform (`fish`) | `fish.example.com` |

## 2. Key banano

Nijer PC-r PowerShell-e. Output shudhu Dokploy-te boshaben, chat ba git-e na.

SECRET_KEY:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(50))"
```

ENCRYPTION_KEY:

```powershell
python -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
```

POSTGRES_PASSWORD (shudhu okkhor ar number, karon eta URL-er bhitore boshe):

```powershell
python -c "import secrets; print(secrets.token_hex(24))"
```

> **ENCRYPTION_KEY-r ekta copy password manager-e rakhun.** Hariye gele save kora shob client key, Twilio token ar webhook secret abar boshate hobe.

## 3. Dokploy

1. **Create Service -> Compose**, type **Docker Compose**.
2. Source: ei repo, branch `fish`, compose path `./docker-compose.yml`.
3. **Environment** tab:

```text
SECRET_KEY=...
ENCRYPTION_KEY=...
POSTGRES_PASSWORD=...
PUBLIC_BASE_URL=https://fish.example.com
FISH_API_KEY=...
```

4. **Domains** tab: host `fish.example.com`, service `web`, port `8000`, HTTPS on (Let's Encrypt).
5. **Deploy**.
6. `https://fish.example.com/healthz` khulun: `{"status": "ok"}`.

`POSTGRES_PASSWORD` prothom deploy-er por bodlaben na; database purono password-i mone rakhe.

## 4. Prothom bar

Dokploy-te `web` container-er terminal-e:

```bash
python manage.py createsuperuser
python manage.py seed_demo --api-url https://api.example.com
```

`https://fish.example.com/admin/` e login korun.

## 5. Agent chalu kora

1. **API connections -> FreshCart system**: key-r ghore testing API-r `TOOL_API_KEY`, Save. **Clinic booking**-eo eki key.
2. **Tools -> order_status -> TEST TOOL**: `4821`, `Sarah Miller`, Run -> "Out for delivery".
3. **Agents -> Mia -> PUBLISH -> Publish now**.
4. Fish Audio console-e `FreshCart - Mia` khule call din: "Where is my order?"
5. Admin -> **Calls** dekhun. Fish Audio **preview call**-er khobor pathay na, tai shudhu phone ba published session-er call ekhane ashbe.

## 6. Phone number

1. **Phone numbers -> Add**: number (`+1...`), agent, Twilio Account SID, Auth Token, Save.
2. **CONNECT -> Connect now**.
3. Number-e call din.

Connect nije Twilio-te `voice-platform-fish` namer ekta SIP trunk banay, Fish Audio-r thikana boshay, ar number-ta oi trunk-e ney. Number age onno trunk ba webhook-e thakle ta ar kaj korbe na.

## Ki kotha theke lagbe

| Ki | Kotha theke | Kothay boshbe |
|---|---|---|
| Fish Audio API key | fish.audio -> API Keys. Scoped key hole `agents:read` ar `agents:write` | Dokploy: `FISH_API_KEY` |
| Voice ID (na dileo cholbe) | Fish Audio -> Voice Library | Admin -> Agents -> `voice id` |
| Twilio Account SID | Twilio Console, prothom page (`AC...`) | Admin -> Phone numbers |
| Twilio Auth Token | Twilio Console, prothom page | Admin -> Phone numbers |
| Twilio number | Twilio -> Buy a number, **Voice** shoho | Admin -> Phone numbers |

Webhook ba webhook secret hate banate hobe na, prothom Publish nije banay.

## Shomossha hole

| Ja dekhben | Karon |
|---|---|
| Deploy-te `... is required` | Environment-e oi maan nei |
| 404 ba bad gateway | Domains-e service `web`, port `8000` na, ba domain bodle Redeploy hoyni |
| `Bad Request (400)` | `PUBLIC_BASE_URL` ar asol domain ek na |
| Test tool: "The API refused the login" | Duita jaygar key ek na |
| Publish-e "refused the API key" | Key bhul, ba `agents:write` permission nei |
| Connect-e "Twilio refused the login" | Account SID ba Auth Token bhul |
| Calls khali | `PUBLIC_BASE_URL` khali chilo, ba porer poriborton-er por Publish hoyni |
| Login-e 429 | 10 bar bhul password. 1 ghonta por, ba terminal-e `python manage.py axes_reset` |

Cloudflare-er proxy (komla megh) on thakle ei login block onno loker bhul password-eo lagte pare, karon tokhon server Cloudflare-er IP dekhe. "DNS only" rakhun.

## Backup

Database `postgres` volume-e. Dokploy-te proti raat-er backup on korun, ar `ENCRYPTION_KEY` alada rakhun: duitai na thakle key pora jabe na.
