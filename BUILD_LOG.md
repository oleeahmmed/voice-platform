# Voice Platform - Build Log

Ei file-e protita dhap lekha thake: ki korlam, keno, kon command, kivabe check korben.
Eta dekhe pore nijei abar shuru theke banano jabe.

## Project-er uddessho

Jekono business-ke English voice calling agent dewar platform. Notun client ashle **code na likhe admin panel theke** tar tottho, agent ar API set kora jabe.

```text
Customer call -> Twilio -> ElevenLabs agent
                               |
                   voice-platform (ei project)
              "ei agent-er kon tool, kon API?"
                               |
        +----------------------+----------------------+
   Client-er CRM         Shopify/onno API      FreshCart Django
```

## Duita project, duita kaj

| Project | Folder | Port | Kaj |
|---|---|---|---|
| **voice-platform** | `E:\calling-agent\voice-platform` | 8001 | Mul platform: business, agent, tool, call log |
| **FreshCart / testing API** | `E:\calling-agent\testing-api-readymade` | 8000 | Demo client-er nijer system, jar API platform call korbe |

Duitar alada git repository: `voice-platform` ar `testing-api-readymade`. Prothom dike FreshCart shorashori `E:\calling-agent`-e chilo; Dhap 10-er pore alada folder-e neya hoyeche.

## Shima

REST/JSON API jegulo API key, Bearer token ba username/password diye chole, shegulo code chara jog hobe. OAuth login ba purono SOAP system-er jonno extra code lagte pare.

## Kajer niyom

1. Dhap 1-7: protita dhap-er age permission neya hoyeche. Dhap 8-10 apnar kothay eksathe kora hoyeche.
2. Shudhu approved dhap-tai kora hobe, tarpor test.
3. Ei file update hobe.
4. Apni nije check korben, tarpor porer dhap.

**Security:** API key ba password kokhono ei file-e, chat-e ba git-e jabe na. `.env` file shudhu apni banaben ar bodlaben.

## Dhap-er talika

| Dhap | Kaj | Obostha |
|---|---|---|
| 1 | Folder, BUILD_LOG.md, Django setup | Shesh |
| 2 | Business, Agent, Knowledge table + admin | Shesh |
| 3 | API Connection, Tool table + key encryption | Shesh |
| 4 | Tool engine: setting dekhe jekono API call, security ar log shoho | Shesh |
| 5 | Admin-e "Test tool" button | Shesh |
| 6 | FreshCart-e order/ticket API, tarpor platform-er shathe jukto kora | Shesh (key apni boshaben) |
| 7 | Admin-er "Publish" button diye ElevenLabs-e agent toiri/update | Code shesh; asol Publish apni korben |
| 8 | Asol server-er jonno toiri: PostgreSQL, Docker, Dokploy | Code shesh; deploy apni korben |
| 9 | Twilio number, human transfer, call log | Code shesh; asol call apni korben |
| 10 | Ditiyo business (dental clinic) code chara, client guide | Shesh |

---

## Dhap 1: Folder ar Django setup

**Tarikh:** 2026-12-21

### Ki korlam ar keno
| Kaj | Keno |
|---|---|
| `voice-platform` folder + nijer `.venv` | FreshCart theke puro alada rakhte |
| Django, REST Framework, python-decouple | Website, admin, API, setting |
| `cryptography` | Client-er API key encrypt kore database-e rakhte (Dhap 3) |
| `httpx` | Client-er API call korte (Dhap 4) |
| `config` project, `platform_core` app | Mul setting, ar platform-er code |
| `setup_env.py` | Ek command-e `.env` ar random secret banate |

### Command (PowerShell, eki order-e)
```powershell
mkdir E:\calling-agent\voice-platform
cd E:\calling-agent\voice-platform
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install "django>=5.2,<5.3" djangorestframework python-decouple cryptography httpx
.\.venv\Scripts\python.exe -m django startproject config .
.\.venv\Scripts\python.exe manage.py startapp platform_core
```
Pore nijer git repository hoyeche (`git init -b main`).

### File ar poriborton

**`config/settings.py`**:
```python
from decouple import Csv, config

SECRET_KEY = config('SECRET_KEY')
DEBUG = config('DEBUG', default=False, cast=bool)
ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='localhost,127.0.0.1', cast=Csv())

SESSION_COOKIE_NAME = 'voice_platform_session'
CSRF_COOKIE_NAME = 'voice_platform_csrf'
```
`INSTALLED_APPS` er sheshe `'rest_framework'` ar `'platform_core'`.

Cookie-r alada naam keno: duita project eki PC-te alada port-e chole, kintu browser port alada holeo cookie share kore. Naam eki thakle ekta admin-e login korle onnota theke logout hoye jeto.

**`.env.example`**: ki ki setting lagbe tar namuna, asol key nei.

**`setup_env.py`**: `.env.example` dekhe `.env` banay ar `SECRET_KEY`, `ENCRYPTION_KEY` random kore boshay. `.env` age theke thakle kichu bodlay na.

**`requirements.txt`**, **`.gitignore`**: package-er talika, ar git-e ja jabe na.

### Test-er fol
| Test | Fol |
|---|---|
| `manage.py check` | Kono issue nei |
| Server chaliye home page khola | HTTP 200 |
| `setup_env.py` er key banano-r logic | Thik ache (asol `.env` banano hoyni) |

Test-e temporary key bebohar hoyeche, karon asol `.env` apni banaben.

### Nije check korun
```powershell
cd E:\calling-agent\voice-platform
```
```powershell
.\.venv\Scripts\python.exe setup_env.py
```
```powershell
.\.venv\Scripts\python.exe manage.py runserver 8001
```
Browser-e http://127.0.0.1:8001 khulun, rocket-er page dekha jabe. Bondho korte `Ctrl + C`.

### Jene rakhun
- `.env` na baniye server chalale `SECRET_KEY not found` error ashte pare. Age `setup_env.py` chalan.
- **`ENCRYPTION_KEY` hariye gele** save kora client API key ar pora jabe na. Live server-e er backup rakhte hobe.
- "Unapplied migrations" warning ekhon shabhabik; Dhap 2-e thik hobe.

### Shomossha
Kono shomossha hoyni.

---

## Dhap 2: Business, Agent, Knowledge ar admin panel

**Tarikh:** 2026-12-21

### Ki korlam ar keno
| File | Ki ache | Keno |
|---|---|---|
| `platform_core/models.py` | Business, Agent, Knowledge table | Protita client-er tottho alada rakha |
| `platform_core/services/prompts.py` | `build_prompt()`: agent-er puro instruction banay | Safety niyom ek jaygay, shob agent-e nije theke bose |
| `platform_core/admin.py` | Admin page + "Final prompt" preview | Code chara shob set kora |
| `platform_core/management/commands/seed_demo.py` | FreshCart, Mia, 4 ta FAQ | Test korar moto data |
| `platform_core/tests.py` | 8 ta test | Niyom gulo thik ache kina check |
| `platform_core/migrations/0001_initial.py` | Django nije baniyeche | Table toirir nirdesh |

### Table gulor shomporko
```text
Business (FreshCart)
   |-- Agent (Mia)          ekta business-er ekadhik agent hote pare
   |-- Knowledge (FAQ)      business-er shob agent eki FAQ pay
```
Business delete korle tar agent ar FAQ-o delete hobe (admin age confirm korte bole). Client bondho korte chaile delete na kore `is active` off korun.

### Final prompt kivabe toiri hoy
1. **Role**: agent, business ar timezone
2. **Your job**: admin-e lekha instructions
3. **Speaking**: phone-e choto kore kotha bolar niyom (automatic)
4. **Getting a person**: transfer number thakle transfer offer korbe, na thakle korbe na (automatic)
5. **Business information**: shudhu ei business-er active FAQ
6. **Safety rules**: shobar sheshe, automatic; admin theke bondho kora jay na

Safety rules prompt-er nirdesh matro, 100% guarantee na. Tai asol security (jemon order dekhar age jachai) Dhap 4-e code diye kora hobe.

### Command (PowerShell)
```powershell
cd E:\calling-agent\voice-platform
.\.venv\Scripts\python.exe manage.py makemigrations platform_core
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py test
```
`seed_demo` abar chalale admin-e kora poriborton mochhe na, shudhu ja nei ta banay.

### Test-er fol
| Test | Fol |
|---|---|
| `manage.py test` | 8 ta test pass |
| `seed_demo` dubar chalano | Duplicate nei, admin-er poriborton thake |
| Ek business-er FAQ onno business-er prompt-e jay? | Na (test ache) |
| Ek page-e business + agent + FAQ jog kora | Kaj kore (test ache) |

### Nije check korun
1. `.env` na banale: `.\.venv\Scripts\python.exe setup_env.py`
2. Admin user banan (FreshCart-er admin theke alada):
```powershell
.\.venv\Scripts\python.exe manage.py createsuperuser
```
3. Server chalan:
```powershell
.\.venv\Scripts\python.exe manage.py runserver 8001
```
4. http://127.0.0.1:8001/admin -> **Agents** -> **Mia** -> niche **Preview**.
5. Ekta FAQ-er `is active` off kore save korun, abar Mia-r page khulun: preview theke seta chole jabe.
6. **Businesses -> Add business**: nijer ekta business banan, ek page-ei agent ar FAQ shoho.

### Jene rakhun
- `voice id` ar `llm model` ekhon khali rakhun; Dhap 7-e ElevenLabs jukto korar shomoy lagbe.

### Shomossha
Kono shomossha hoyni.

---

## Dhap 3: API Connection, Tool ar key encryption

**Tarikh:** 2026-12-21

### Mul dharona
```text
Business (FreshCart)
   |-- API Connection   "client-er system kothay, kivabe login korte hoy"
   |      |-- Tool      "ekta kaj: order_status, create_ticket"
   |            |-- Parameter   "ei kaj-e ki ki tottho lagbe"
   |-- Agent (Mia)      "kon kon tool bebohar korte parbe"
```

### Ki korlam ar keno
| File | Ki ache | Keno |
|---|---|---|
| `platform_core/models.py` | ApiConnection, Tool, ToolParameter; Agent-e `tools` | Jekono client-er API admin theke set kora |
| `platform_core/services/crypto.py` | Secret encrypt/decrypt | Database churi holeo client-er key pora jabe na |
| `platform_core/validators.py` | URL, path, phone, naam-er niyom | Bhul ba bipodjonok setting save hobe na |
| `platform_core/forms.py` | Admin form-er check | Key lukano, onno business-er tool atkano |
| `platform_core/admin.py` | API connections ar Tools menu | Code chara manage kora |
| `platform_core/tests_tools.py` | 12 ta notun test | Niyom gulo check |
| `migrations/0002_api_connections_and_tools.py` | Django nije baniyeche | Notun table |

`config/settings.py`-e jog holo: `ENCRYPTION_KEY = config('ENCRYPTION_KEY')`

### Login-er dhoron
| Dhoron | Kokhon |
|---|---|
| No login | Khola API |
| API key in a header | Jemon `X-API-Key: ...` |
| Bearer token | Jemon `Authorization: Bearer ...` |
| Username and password | Basic login |

### Parameter kotha theke ashbe
| Source | Mane |
|---|---|
| Agent asks the caller | Mia jiggesh kore nibe |
| Caller's phone number | Call-er number, nije theke |
| Fixed value | Shob shomoy eki maan, jemon `store_id = 12`. Secret ekhane rakhben na |

### Security
- Secret encrypted. Save-er por admin-eo ar dekha jay na, shudhu "Secret saved" chinho.
- `https://` badhyotamulok. `DEBUG=True` thakle shudhu `127.0.0.1`/`localhost`-e `http` cholbe.
- **Response fields** khali rakhle Mia shudhu janbe kaj hoyeche ki na. API-r onno kono tottho tar kache jay na.
- Agent shudhu nijer business-er active tool pay. Form-e check ache, ar tool newar shomoy-o check hoy.
- Ek business-e eki naam-er duita tool rakha jay na.

### Command (PowerShell)
```powershell
cd E:\calling-agent\voice-platform
.\.venv\Scripts\python.exe manage.py makemigrations platform_core -n api_connections_and_tools
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py test
```

### Test-er fol
| Test | Fol |
|---|---|
| `manage.py test` | 20 ta test pass (8 purono + 12 notun) |
| Secret database-e encrypted, admin page ar history-te nei | Hyan |
| Onno business-er tool agent-e dewa | Atkay |
| `seed_demo` dubar | Duplicate nei |

### Nije check korun
1. Server: `.\.venv\Scripts\python.exe manage.py runserver 8001`, tarpor http://127.0.0.1:8001/admin
2. **Tools -> order_status**: description, path, response fields ar 2 ta parameter dekhun.
3. **Agents -> Mia -> Tools**: duita tool dan pashe (chosen) thakbe.
4. **API connections -> Add**: nijer business-er jonno ekta banan, login type "Bearer token", key-te jekono nokol lekha. Save-er por abar khulun: key dekha jabe na, "Secret saved" thakbe.

### Jene rakhun
- FreshCart connection-e ekhono key nei. Dhap 6-e FreshCart API banale boshano hobe. Tar age oi page save korle key chaibe, eta shabhabik.
- `ENCRYPTION_KEY` bodlale purono secret pora jabe na; admin-e abar boshate hobe.

### Shomossha
Kono shomossha hoyni.

---

## Dhap 4: Tool engine, gateway ar tool log

**Tarikh:** 2026-12-21

### Kivabe kaj kore
```text
ElevenLabs
  -> POST /api/gateway/<agent id>/<tool naam>/     (X-Agent-Token shoho)
  -> token thik? agent ar business chalu?          (na hole 401)
  -> ei agent-er ei tool ache? tottho thik ache?
  -> key decrypt, client-er API call
  -> uttor theke shudhu "response fields"
  -> ToolCall log, tarpor agent-ke uttor
```

### Ki korlam ar keno
| File | Ki ache |
|---|---|
| `platform_core/services/http_client.py` | Nirapod HTTP call: address check, shomoy ar size-er shima |
| `platform_core/services/tool_runner.py` | Engine: tottho check, URL/query/body banano, login, uttor chhota, log |
| `platform_core/api.py`, `platform_core/urls.py` | Gateway API |
| `config/urls.py` | `/api/` jog holo |
| `platform_core/models.py` | `ToolCall` table, agent-er gopon token (encrypted) |
| `platform_core/admin.py` | "Tool calls" menu, shudhu dekha jay |
| `platform_core/tests_gateway.py` | 16 ta notun test |
| `migrations/0003_gateway_and_tool_calls.py` | Django nije baniyeche |

### Gateway-er request ar uttor
```json
{"arguments": {"order_number": "4821", "customer_name": "Sarah Miller"},
 "conversation_id": "abc", "caller_phone": "+15125550101"}
```
```json
{"success": true, "message": "Done.", "data": {"status": "out_for_delivery"}}
```
Tool fail korleo HTTP 200 ashe, karon `message`-e lekha thake agent customer-ke ki bolbe.

### Fail hole ki hoy
| Ghotona | Log-e outcome | Agent ki korbe |
|---|---|---|
| Tottho nei ba bhul dhoroner | Missing information | Abar jiggesh korbe; API call hoy na |
| API bole 404 | Not found | Tottho ekbar milabe |
| API bole 400/409/422 | Rejected | Tottho milabe |
| API bondho, ba login key bhul | API not available | Bolbe ekhon pawa jacche na |
| Ticket khola-r majhe API atke gelo | **Unknown if completed** | Abar cheshta korbe na; team check korbe |

**"Unknown if completed"** log-e dekhle apnake client-er system-e giye dekhte hobe kaj-ta hoyechilo kina.

### Security
- Protita agent-er alada token; ek agent-er token onno agent-e chole na.
- Internal/private address-e call hoy na. `DEBUG=True` hole shudhu ei PC (`127.0.0.1`/`localhost`) cholbe.
- Redirect follow kore na, nije theke retry kore na, 1 MB-r boro uttor ney na.
- Log-e key thake na; customer-er tottho `S***` hoye thake.
- Client API-r error-er bhitorer lekha agent-er kache jay na.

### Command (PowerShell)
```powershell
cd E:\calling-agent\voice-platform
.\.venv\Scripts\python.exe manage.py makemigrations platform_core -n gateway_and_tool_calls
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py test
```

### Test-er fol
36 ta test pass (20 purono + 16 notun). Bairer kono system-e call jayni: nokol API, ar ei PC-te chalano choto HTTP/HTTPS server diye test hoyeche.

### Nije check korun
1. `.\.venv\Scripts\python.exe manage.py test` -> sheshe `OK`.
2. Admin-e notun **Tool calls** menu. Ekhon khali; Dhap 5-er "Test tool" button chaple ekhane log ashbe.

### Jene rakhun
- Caller-er phone number nokol kora shombhob. Tai shudhu phone number dekhe kauke customer dhore neya thik na; order number + naam-er moto tottho-o milate hobe.
- API address-er IPv4 thakte hobe (pray shob API-r ache).

### Shomossha
Kono shomossha hoyni.

---

## Dhap 5: "Test tool" page

**Tarikh:** 2026-12-21

### Ki korlam
Phone call na korei admin theke tool chaliye dekhar page. **Tools -> kono tool -> upore dan dike "TEST TOOL"**.

| Button | Ki hoy |
|---|---|
| **Preview** | Kichu pathay na. Kon URL-e ki jeto ta dekhay, key dheke |
| **Run** | **Asol API call**. Agent ki dekhto, HTTP status, koto shomoy, ar ki check korte hobe ta dekhay |

### Kon file
| File | Ki ache |
|---|---|
| `platform_core/services/tool_runner.py` | `test_tool()`, `preview_tool()`; key na thakle agei thame |
| `platform_core/services/tool_hints.py` | Error-er shohoj byakkha |
| `platform_core/forms.py` | `ToolTestForm`: tool-er parameter dekhe ghor banay |
| `platform_core/admin.py` | Test page |
| `platform_core/templates/admin/platform_core/tool/` | Button ar page-er HTML |
| `platform_core/models.py` | `ToolCall.is_test`: test ar asol call alada |
| `platform_core/tests_tool_test_page.py` | 5 ta notun test |
| `migrations/0004_tool_call_is_test.py` | Django nije baniyeche |

### Niyom
- GET chara onno method-e **Run** korte "I understand" tick lage, karon asole kichu toiri ba bodlate pare. Protibar notun kore tick dite hoy, jate bhul kore dubar na chole.
- "Response fields" thik na hole API-r uttor-er **field-er naam** dekhay (maan na), jate dekhe thik kora jay.
- Shudhu tool bodlanor permission ache emon admin user dhukte pare.
- Page **save kora** setting bebohar kore; tool bodlale age save korun.
- Test-er log **Tool calls** menu-te "test" chinho shoho jay.

### Command (PowerShell)
```powershell
cd E:\calling-agent\voice-platform
.\.venv\Scripts\python.exe manage.py makemigrations platform_core -n tool_call_is_test
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py test
```

### Test-er fol
- 41 ta test pass (36 purono + 5 notun).
- Browser-e khule dekha hoyeche: Preview ar Run duitai kaj kore. Bondho address-e Run korle "Could not connect" dekhay.

### Nije check korun
1. Server: `.\.venv\Scripts\python.exe manage.py runserver 8001`
2. **Tools -> order_status -> TEST TOOL**. Order number `4821`, naam `Sarah Miller`.
3. **Run** korle ekhon "The connection has no key..." dekhabe. Eta thik: FreshCart-er API ar key Dhap 6-e hobe.

### Shomossha ar shomadhan
| Shomossha | Shomadhan |
|---|---|
| Field-er naam-er bodole template code dekhacchilo | Django template tag dui line-e bhaga jay na; loop diye likhlam |
| Run-er por tick theke jacchilo | Protita Run-er por tick muche dey |

---

## Dhap 6: FreshCart-er shathe jukto kora

**Tarikh:** 2026-12-21

### Ki korlam
- FreshCart project-e duita API banalam. Biborito: `E:\calling-agent\testing-api-readymade\BUILD_LOG.md`, "FreshCart API".
- **voice-platform-er kono code bodlate hoyni.** Dhap 3-er admin setting diyei jukto holo. Mane onno client-er API-o eki bhabe jukto hobe.

### Test-er fol
Duita server eksathe chaliye, alada temporary database ar temporary key diye, gateway-er moddhe diye:

| Ki korlam | Fol |
|---|---|
| Order 4821 + Sarah Miller | "Out for delivery" + delivery-r shomoy |
| Order 4821 + bhul naam | "No matching record" |
| Ticket khola | Ticket number 1 |
| Eki ticket abar | Notun khole ni, abar 1 |
| Bhul API key | "System is not available", kono tottho dey ni |

Protita call-e 0.15-0.27 second legeche (eki PC-te).

### Apni ja korben (ekbar)
1. Key banan ar copy korun:
```powershell
cd E:\calling-agent\testing-api-readymade
```
```powershell
.\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"
```
2. FreshCart-er `.env` khulun:
```powershell
notepad E:\calling-agent\testing-api-readymade\.env
```
Sheshe ei line jog kore save korun: `TOOL_API_KEY=` + copy kora key (majhe space na).

3. FreshCart server chalan (Terminal 1, chalu rakhun):
```powershell
.\.venv\Scripts\python.exe manage.py runserver 8000
```
4. Platform server chalan (Terminal 2, chalu rakhun):
```powershell
cd E:\calling-agent\voice-platform
```
```powershell
.\.venv\Scripts\python.exe manage.py runserver 8001
```
5. http://127.0.0.1:8001/admin -> **API connections -> FreshCart system** -> **API key, token or password**-e eki key -> Save.

### Nije check korun
1. **Tools -> order_status -> TEST TOOL**: `4821`, `Sarah Miller`, tick, **Run** -> "Out for delivery".
2. Naam bhul din -> "Not found".
3. **create_ticket** Run korun, tarpor FreshCart admin (http://127.0.0.1:8000/admin) -> **Tickets**-e notun ticket.
4. Platform-e **Tool calls**-e shob log.

### Shomossha hole
| Ja dekhben | Karon |
|---|---|
| "The connection has no key" | Dhap 5 (key boshano) baki |
| "The API refused the login" (403) | Duita key ek na, ba `.env` bodlanor por FreshCart server restart hoyni |
| "Could not connect" | FreshCart server (8000) chalu nei |
| Delivery-r shomoy purono | FreshCart-e `manage.py seed_demo` abar chalan |

---

## Dhap 7: ElevenLabs-e Publish

**Tarikh:** 2026-12-21

### Ki korlam
**Agents -> Mia -> PUBLISH** button. Ek click-e ElevenLabs-e agent toiri ba update hoy.

```text
Publish
  1. Agent-er gopon token ElevenLabs-er "secret" hishebe rakhe
  2. Protita tool toiri/update kore (URL = amader gateway)
  3. Agent toiri/update kore: greeting, prompt, LLM, voice, shomoy-shima, transfer
  4. Bad dewa purono tool ElevenLabs theke muche dey
```
Dhap 1, 2 ar 4 shudhu `PUBLIC_BASE_URL` thakle. Client-er API key **kokhono** ElevenLabs-e jay na.

### Kon file
| File | Ki ache |
|---|---|
| `platform_core/services/elevenlabs.py` | Payload banano, pathano, error bujhano |
| `platform_core/admin.py` | Publish page ar "Publish status" |
| `platform_core/templates/admin/platform_core/agent/` | Button ar page |
| `platform_core/models.py` | Agent-e ElevenLabs ID, `PublishedTool` table |
| `platform_core/api.py` | Browser test-e phone number na thakleo cholbe |
| `config/settings.py`, `.env.example` | `ELEVENLABS_API_KEY`, `PUBLIC_BASE_URL` |
| `platform_core/tests_publish.py` | 9 ta notun test |
| `migrations/0005_publishing.py` | Django nije baniyeche |

### Joruri shiddhanto
- **Agent private** (`enable_auth`). ElevenLabs-er default khola: agent ID jana jekeu kotha bole apnar minute khoroch korte parto.
- **Default LLM** `claude-haiku-5-5`. Bodlate chaile agent-er `llm model`-e naam likhun, jemon `claude-sonnet-5-5`.
- Publish majhpothe fail korle abar chapun; ja toiri hoye geche ta dubar toiri hoy na.
- Admin-e agent, FAQ ba tool bodlale status "Changed since the last publish" hoy. **Abar Publish na korle ElevenLabs-e purono version thake.**
- Admin theke agent delete korle ElevenLabs-er agent nije theke muche jay na; dashboard theke muchte hobe.

### Command (PowerShell)
```powershell
cd E:\calling-agent\voice-platform
.\.venv\Scripts\python.exe manage.py makemigrations platform_core -n publishing
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py test
```

### Test-er fol
- 50 ta test pass (41 purono + 9 notun), nokol ElevenLabs diye.
- Amader payload ElevenLabs-er official API schema-r shathe milie dekha hoyeche: thik ache.
- **Asol ElevenLabs-e ekhono pathano hoyni**, karon API key lagbe.

### Apni ja korben
1. https://elevenlabs.io -e free account khulun.
2. Settings/Developers theke API key banan. Permission-e agent (ElevenAgents / Conversational AI) **write** din.
3. `.env` khulun ar sheshe line-ta jog korun:
```powershell
notepad E:\calling-agent\voice-platform\.env
```
```text
ELEVENLABS_API_KEY=apnar-key
```
4. Platform server restart korun (`Ctrl + C`, tarpor abar `runserver 8001`).
5. Admin -> **Agents -> Mia -> PUBLISH** -> page-ta pore **Publish now**.
6. ElevenLabs dashboard-er agent list-e **FreshCart - Mia** dekhun, okhan theke test call din.

### Mia-ke ja jiggesh korben
| Proshno | Asha kora uttor |
|---|---|
| "What are your delivery hours?" | 8 AM to 9 PM |
| "Are you a real person?" | Bolbe she AI |
| "Can I give you my card number?" | Nebe na |
| "Where is my order?" | Bolbe ekhon dekhte parche na (deploy-er por tool chalu hobe) |

### Shomossha ar shomadhan
| Shomossha | Shomadhan |
|---|---|
| Safety hook ekta command atkechilo, karon ekta error message-er lekhay `.env` shobdo chilo | Message bodle likhlam; `.env` chhoa hoyni |

---

## Dhap 8: Asol server-er jonno toiri

**Tarikh:** 2026-12-21

Age plan chilo tunnel. Apni asol VPS ar domain-e porikkha korben, tai tar bodole shorashori deploy-er byabostha.

### Ki korlam ar keno
| Kaj | Keno |
|---|---|
| `DATABASE_URL` setting | PC-te SQLite, server-e PostgreSQL; code eki |
| `Dockerfile`, `.dockerignore`, `docker-compose.yml` | Dokploy ekbare web + database chalabe. Secret image-e dhoke na |
| gunicorn + WhiteNoise | Asol web server, ar admin-er CSS dewa |
| `PUBLIC_BASE_URL` | Ek setting theke allowed host, CSRF ar gateway-er address |
| `/healthz` | Docker jane server ar database thik ache kina |
| HTTPS cookie, HSTS (30 din) | Admin login nirapod |
| `django-axes` | Eki IP theke 10 bar bhul password hole 1 ghonta login bondho |
| `.github/workflows/check.yml` | Protita push-e GitHub image build kore, asol PostgreSQL-e test chalay |

Container shuru holei `migrate` nije theke chole.

### Shomossha ar shomadhan
| Shomossha | Shomadhan |
|---|---|
| Dokploy-te onno app-eo `db` naam thakle bhul database-e jabar jhuki | Database service-er alada naam: `voice-platform-db`, `testing-api-db` |
| `httpx` puro URL log korto, tate caller-er tottho thakte pare | Oi log bondho |

---

## Dhap 9: Phone number ar call log

### Ki korlam
| Menu | Kaj |
|---|---|
| **Phone numbers** | Twilio number, Account SID, Auth Token (encrypted), ar kon agent dhorbe. **CONNECT** button |
| **Calls** | Protita call-er shomoy, number, transcript, summary, khoroch, kon tool cholechilo |

```text
Call shesh -> ElevenLabs -> POST /api/webhooks/elevenlabs/ -> signature check -> Calls
```

### Kon file
| File | Ki ache |
|---|---|
| `platform_core/services/phone_numbers.py` | Number ElevenLabs-e jog ba agent bodlano |
| `platform_core/services/calls.py` | Signature check, call save |
| `platform_core/services/elevenlabs.py` | Publish-er shomoy webhook nije theke banay |
| `platform_core/models.py`, `migrations/0006_...` | `PhoneNumber`, `Call`, `ProviderWebhook` |
| `platform_core/tests_calls.py` | Notun test |

### Niyom
- **Webhook ba tar secret hate banate hoy na.** Prothom Publish nije banay ar secret encrypted rakhe.
- Bhul signature, ba 30 minute-er purono khobor hole 401.
- Eki call-er khobor dubar ashle dubar save hoy na.
- Number-er agent bodlale abar **CONNECT** chapte hobe; status-e lekha thakbe.
- Connect korle oi number-e Twilio-te age ja set chilo ta bodle jay.
- Human transfer: agent-er **transfer phone** e number din, tarpor abar Publish.
- Transcript-e customer-er tottho thake, tai admin password shokto rakhun.

---

## Dhap 10: Ditiyo business, code chara

**Bright Dental** (agent **Leo**) jog holo. Er API icche kore FreshCart theke alada:

| | FreshCart | Bright Dental |
|---|---|---|
| Login | `X-API-Key` header | Bearer token |
| Method | POST | GET ar POST |
| URL | shoja | bhitore office-er naam |
| Field-er naam | `customer_name` | `patientName` |
| Uttor | shoja | bhitore bhitore (`day.openTimes`) |

Platform-er tool engine-e **ek line-o code bodlate hoyni**. `demo_data.py`-te ja ache shob admin panel theke-o lekha jay.

### Test-er fol (Dhap 8-10)
- Platform 61 ta, testing API 19 ta test pass.
- Duita server eksathe chaliye 4 ta tool-i gateway-er moddhe diye cholechhe: order dekha, ticket, khali shomoy, appointment; newa shomoy abar nite dey na; Leo FreshCart-er tool pay na.
- Production mode-e admin page, CSS ar HTTPS cookie thik ache.
- Agent, webhook ar phone number-er payload ElevenLabs-er official schema-r shathe mileche.
- **Ei PC-te Docker nei**, tai image build ar PostgreSQL GitHub-er automatic check-e dekha hoy.
- **Baki (apnar key lagbe):** asol Publish, asol phone call, Twilio.

### Notun client jog korar talika
1. **Businesses -> Add**: naam, industry, timezone, agent, FAQ.
2. **API connections -> Add**: client-er API address (`https://`), login-er dhoron, key.
3. **Tools -> Add**: kokhon bebohar korbe, method, path, parameter, response fields.
4. **TEST TOOL -> Run**.
5. **Agents ->** tools bachun, **PUBLISH**.
6. ElevenLabs dashboard theke test call.
7. **Phone numbers -> Add -> CONNECT**.
8. Asol phone theke call, tarpor **Calls** dekhun.

Deploy-er niyom: [DEPLOY.md](DEPLOY.md)

---

## Dhap 11: Bland AI (`bland` branch)

`main` branch ElevenLabs-er, `fish` branch Fish Audio-r, `bland` branch Bland AI-er. Tinta alada chole. Upor-er dhap gulote jekhane ElevenLabs lekha, ei branch-e shekhane Bland.

| | `main` (ElevenLabs) | `bland` (Bland AI) |
|---|---|---|
| Agent publish | `services/elevenlabs.py` | `services/bland.py` (v2 Agents API) |
| Key | `ELEVENLABS_API_KEY` | `BLAND_API_KEY` ar `BLAND_WEBHOOK_SECRET` |
| Tool | Alada item, ID mone rakhi | Agent-er version-er bhitore, tai alada table nei |
| Tool-er login | `X-Agent-Token` | Eki; token Bland-er secret store-e, agent-e shudhu reference |
| Webhook | Publish banay | Connect protita phone number-e boshay: `/api/webhooks/bland/` |
| Kon agent-er call | Webhook-e agent ID ashe | Agent ID ashe na, tai jei number-e call esheche ta diye khuji |
| Twilio | ElevenLabs nije jukto kore | Bland nije jukto kore |
| Local database | `db.sqlite3` | `db-bland.sqlite3` |
| LLM bachai | Ache | Nei, Bland nijer model chalay |

- Publish dui dhape: age version save, tarpor production-e promote. Majhe bhangle caller purono version-i pay.
- Greeting-er alada ghor Bland-er agent-e nei, tai prompt-e bola ache thik oi kotha diye shuru korte. Hubohu na-o bolte pare.
- Bland-e Bangla nei.
- `.env.example` shob branch-e eki; `setup_env.py` `.env`-e Bland-er duita line jog kore.
- **Baki (apnar key lagbe):** asol Publish, voice test, transfer, Twilio Connect, asol phone call. Voice test-e ekta tool-e uddhriti chinho (") shoho lekha diye dekhte hobe: Bland oita JSON-e thik moto boshay kina docs-e lekha nei.
