# Deploy: VPS + Dokploy (Bland AI)

Eta `bland` branch. ElevenLabs (`main`) ar Fish Audio (`fish`) version theke alada service, alada domain ar alada database diye deploy korun. Purono kono service-er branch bodle `bland` korben na: tader database ek na.

Age [testing-api-readymade](https://github.com/oleeahmmed/testing-api-readymade) deploy korun, tarpor eta. Karon ei platform oi API call kore.

## 1. Domain

Duita subdomain VPS-er IP-te point korun (A record), jemon:

| Project | Domain |
|---|---|
| testing-api-readymade | `api.example.com` |
| voice-platform (`bland`) | `bland.example.com` |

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

> **ENCRYPTION_KEY-r ekta copy password manager-e rakhun.** Hariye gele save kora shob client key ar Twilio token abar boshate hobe.

## 3. Dokploy

1. **Create Service -> Compose**, type **Docker Compose**.
2. Source: ei repo, branch `bland`, compose path `./docker-compose.yml`.
3. **Environment** tab:

```text
SECRET_KEY=...
ENCRYPTION_KEY=...
POSTGRES_PASSWORD=...
PUBLIC_BASE_URL=https://bland.example.com
BLAND_API_KEY=...
BLAND_WEBHOOK_SECRET=...
```

4. **Domains** tab: host `bland.example.com`, service `web`, port `8000`, HTTPS on (Let's Encrypt).
5. **Deploy**.
6. `https://bland.example.com/healthz` khulun: `{"status": "ok"}`.

`POSTGRES_PASSWORD` prothom deploy-er por bodlaben na; database purono password-i mone rakhe.

## 4. Prothom bar

Dokploy-te `web` container-er terminal-e:

```bash
python manage.py createsuperuser
python manage.py seed_demo --api-url https://api.example.com
```

`https://bland.example.com/admin/` e login korun.

## 5. Agent chalu kora

1. **API connections -> FreshCart system**: key-r ghore testing API-r `TOOL_API_KEY`, Save. **Clinic booking**-eo eki key.
2. **Tools -> order_status -> TEST TOOL**: `4821`, `Sarah Miller`, Run -> "Out for delivery".
3. **Agents -> Mia -> PUBLISH -> Publish now**.
4. Bland dashboard-e `FreshCart - Mia` khule **Testing -> Manual** theke voice test din: "Where is my order?"
5. Admin -> **Tool calls**-e `order_status` dekhun. Dashboard-er test call **Calls**-e ashbe na: Bland shudhu phone number-er call-er khobor pathay.

## 6. Phone number

1. **Phone numbers -> Add**: number (`+1...`), agent, Twilio Account SID, Auth Token, Save.
2. **CONNECT -> Connect now**.
3. Number-e call din. Sesh hole admin -> **Calls**-e ashbe.

Connect korle Twilio Account SID ar Auth Token Bland-er kache jay, karon Bland nije Twilio-te number-ta shajay. Number-er purono voice ar SMS webhook bodle jay.

## Ki kotha theke lagbe

| Ki | Kotha theke | Kothay boshbe |
|---|---|---|
| Bland API key | Bland dashboard (app.bland.ai), API key-r page. Account role: admin, owner ba operator | Dokploy: `BLAND_API_KEY` |
| Bland signing secret | app.bland.ai -> Settings -> Organization -> Webhook -> **Generate signing secret** (ekbar-i dekhay) | Dokploy: `BLAND_WEBHOOK_SECRET` |
| Voice ID (na dileo cholbe) | Bland-er voice library, lomba ID-ta (nam na) | Admin -> Agents -> `voice id` |
| Twilio Account SID | Twilio Console, prothom page (`AC...`) | Admin -> Phone numbers |
| Twilio Auth Token | Twilio Console, prothom page | Admin -> Phone numbers |
| Twilio number | Twilio -> Buy a number, **Voice** shoho | Admin -> Phone numbers |

Webhook hate boshate hobe na, Connect nije boshay. Shudhu signing secret-ta Bland theke niye Dokploy-te dite hobe.

## Shomossha hole

| Ja dekhben | Karon |
|---|---|
| Deploy-te `... is required` | Environment-e oi maan nei |
| 404 ba bad gateway | Domains-e service `web`, port `8000` na, ba domain bodle Redeploy hoyni |
| `Bad Request (400)` | `PUBLIC_BASE_URL` ar asol domain ek na |
| Test tool: "The API refused the login" | Duita jaygar key ek na |
| Publish-e "refused the API key" | Key bhul, ba key-r role ba plan-e permission nei |
| Publish-e "not a Bland voice ID" | Onno service-er voice ID. Khali korun, ba Bland-er ID din |
| Connect-e `BLAND_WEBHOOK_SECRET is empty` | Bland-e signing secret banan, Dokploy-te din, Redeploy |
| Calls khali | Dashboard-er test call chilo, ba `BLAND_WEBHOOK_SECRET` Bland-er ekhonkar secret-er shathe mele na |
| Login-e 429 | 10 bar bhul password. 1 ghonta por, ba terminal-e `python manage.py axes_reset` |

> **Bland-er 15 December 2026-er ghotona:** Bland nijei bole tokhonkar customer-der nijer Twilio token fash hoye thakte pare. Bland-er jonno alada Twilio subaccount bebohar kora nirapod. Token bodlale admin -> Phone numbers-e notun token boshiye abar Connect korun.

Cloudflare-er proxy (komla megh) on thakle ei login block onno loker bhul password-eo lagte pare, karon tokhon server Cloudflare-er IP dekhe. "DNS only" rakhun.

## Backup

Database `postgres` volume-e. Dokploy-te proti raat-er backup on korun, ar `ENCRYPTION_KEY` alada rakhun: duitai na thakle key pora jabe na.
