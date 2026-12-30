# Capital Leasing Sinhala voice backend

Small, turn-based FastAPI backend for the existing Debian FreeSWITCH + MicroSIP setup.
The files in `hello-mvp/` are preserved. Run Python on the same Debian machine as
FreeSWITCH so both processes can access the recording and reply WAV paths.

## Knowledge and officer handoff

[Setup checklist and operations](backend/SETUP.md) covers the optional PostgreSQL and pgvector service, review workflow, Sinhala evaluation, protected API, and FreeSWITCH bridge. Leave both feature flags off for the existing local flow.

## Structure

- `backend/app/api/controllers/`: HTTP endpoints only.
- `schemas/`: Pydantic HTTP input/output types.
- `models/`: independent Python business data types.
- `services/`: call workflow, office rules, and demo lease logic.
- `interfaces/`: provider and repository contracts (`Protocol`).
- `providers/`: Sinhala speech and Gemini REST integration.
- `repositories/`: bounded in-memory history and optional SQLite demo data.
- `audio/`: conversion to 8 kHz mono PCM16, caching, and prompt warmup.
- `prompts/`: Sinhala fixed messages and conversation instructions.
- `core/`: settings, errors, and logging.

`dependencies.py` connects implementations. Services use interfaces; switching AI
vendors means adding a provider and changing this wiring. Providers return plain
strings/bytes, not vendor SDK objects. The speech provider returns WAV bytes;
the audio cache owns conversion and paths. No ORM or AI framework is required.

## Try a typed conversation first

Run the backend from the backend directory. On Windows with the installed virtual environment use

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/test and choose Test chat, then choose a sample or type Sinhala. The Knowledge tab supports single approval, bulk processing and expiry renewal. See [the approval guide](backend/SETUP.md#start-the-dashboard-on-windows). Select the expected
flow and optionally paste an approved reply for exact comparison. A matching flow alone
does not establish factual accuracy. New conversation clears the manual history.
The page posts JSON to `/calls/text` with `session` and `text`. Manual sessions have
separate IDs from phone calls. Both use the same rules and answer validation.
With both new features disabled, the first matching rule wins. Greeting, goodbye, office status, transfer and balance
requests have limited phrase coverage. Transfer and balance return an unavailable
message without taking action. Other messages use Gemini if configured. No audio
or phone connection is required. Office status uses the configured schedule only.

## Debian setup

From this repository on Debian:

```bash
sudo apt-get update
sudo apt-get install python3-venv ffmpeg
cd backend
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
```

Edit `.env`: supply `SINHALA_API_KEY`, `GEMINI_API_KEY`, and an available
`GEMINI_MODEL` supporting `generateContent`. Keys are never committed.
The Gemini REST format follows https://ai.google.dev/api/generate-content.
The Sinhala API format follows the supplied project specification; it is not yet
verified against a live key. This application does not make API calls on startup.

Create `RECORDING_DIR` and `TTS_DIR` with permissions appropriate to the backend
and FreeSWITCH service accounts. The backend must read recordings and write TTS;
FreeSWITCH must traverse the TTS directory and read its files. Existing Lua
`chmod 644` recording behavior is compatible; a shared service group is preferable
for private recordings. Generated WAV files use mode 0644.

```bash
# Optional but recommended: generate greeting and outage fallback once.
.venv/bin/python -m app.audio.warmup

# One worker: history, call locks and provider rate limiting are process-local.
.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

Warmup prints cached audio paths. Use the greeting path in your existing Lua script.
If speech/Gemini fails or the turn times out, a previously generated fallback is
returned. Without that cached file, `/turn` returns `EMPTY`, preserving the current
Lua two-miss behavior. The legacy endpoint never initiates transfers.

The API is intended for localhost. Administration requires X-Admin-Key. The legacy and typed routes assume a trusted machine.
Keep it bound to loopback; do not expose demo or call APIs publicly.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Process health; works without credentials |
| GET | `/ready` | Local config, ffmpeg and recording-directory checks; not an upstream probe |
| POST | `/turn` | Existing Lua form fields `uuid`, `file`; plain audio path or `EMPTY` |
| POST | `/calls/turn` | Same fields as JSON; structured status and audio path |
| DELETE | `/calls/{call_id}` | Clear call history after hangup |
| GET | `/office-status`, `/office/status` | Configured office status in Asia/Colombo |
| GET | `/leases/demo/DEMO-001` | Synthetic balance only; disabled by default |
| GET | `/docs` | Interactive FastAPI documentation |

```bash
curl http://127.0.0.1:8000/health
curl -X POST http://127.0.0.1:8000/turn \
  --data-urlencode 'uuid=test-call' \
  --data-urlencode 'file=/tmp/sv/rec/test-call_1.wav'
curl -X DELETE http://127.0.0.1:8000/calls/test-call
```

Recordings must be 8 kHz mono PCM16 WAV files inside `RECORDING_DIR`, at most
2 MB by default. Invalid paths/audio return HTTP 400; malformed inputs return 422.
Clips below 8000 bytes or transcriptions below three characters return `EMPTY`.
Calls retain the last ten user/assistant exchanges, expire after 30 idle minutes
(lazily on history access), and are capped at 100 stored sessions. Use unique call
IDs and call the cleanup endpoint after the final turn has completed.

Office hours remain unknown until both `OFFICE_OPEN` and `OFFICE_CLOSE` are set
to verified local times, e.g. `HH:MM`. Configure weekdays and holidays explicitly;
no holiday service is assumed. Gemini receives current office status but no
account records. Reply validation rejects non-Sinhala text, digits, excess length,
and more than two sentences; it cannot guarantee factual accuracy.

Set `DEMO_LEASES_ENABLED=true` to initialize a synthetic `DEMO-001` record with
12,500,000 minor units (LKR 125,000.00). No customer NICs or real balances are used.
This API is deliberately not connected to Gemini yet.

## Verification

```bash
cd backend
.venv/bin/python -m unittest discover -s tests -v
```

Tests use injected fake providers and HTTP mocks: no credentials or paid requests.
Live verification still requires a real recorded call, provider keys, ffmpeg, and
shared Debian filesystem permissions. Logs contain call IDs and stage durations,
not transcripts, account details, provider bodies, or API keys.

## Current limits / next steps

- Streaming, keypad collection and model-triggered hangup remain out of scope.
- No daily quota polling or backup speech provider. Speech calls share a local
  20 requests/minute and two concurrent-request limit; 429/503 honor Retry-After
  within the total turn deadline. Other applications using the same key share the
  upstream quota but are not visible to this local limiter.
- Recordings and generated cache files are not automatically deleted yet. Set a
  retention policy before sustained operation; do not delete audio during playback.
- Restarting loses call history. Use shared storage/rate limiting before adding workers.
- Actual customer account access requires a separate authentication/authorization design.
