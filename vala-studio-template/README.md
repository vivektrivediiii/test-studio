# The Vala's Studio

A local, multi-agent AI studio that makes 2D cartoon videos (Shorts first). It runs entirely in Docker on macOS, Linux (incl. AWS VMs) or Windows.
A web console ("Studio") shows every agent's progress and lets you approve, edit or fix any stage, including by
explaining what you want to Claude in plain words.

- **Design / full plan:** [`PROMPT.md`](PROMPT.md) (the blueprint; give it to Claude Code to rebuild or continue).
- **Rules for AI assistants:** [`CLAUDE.md`](CLAUDE.md).

---

## Status
| Part | State |
|---|---|
| Studio UI (Eagle Eye, Installed (tools & models), Production, Series, Models, terminal, status bar) | ✅ built |
| Manager (agent 0): stage order, approval gates, pause/resume/cancel, redo-from-stage, logs | ✅ built |
| Series: create / edit / delete, saved preferences | ✅ built |
| Claude: "Tell your story" + "Fix" on every stage (tools disabled, one-time login) | ✅ built |
| Trends: content-strategist agent (Claude + web search) suggests trending stories, rates content & story 1–10, view chances for Instagram/YouTube/Facebook, "Create episode" | ✅ built |
| Models: live search (Hugging Face, Ollama, Civitai) + recommended stack | ✅ built (download buttons not yet) |
| Agents 1–7 and QA | ⏳ **placeholders**: return sample data, no real video yet |
| Ollama (official image 0.40.19, own container + volume `ollama-data`, one model at a time, not exposed to the host) | ✅ installed, no models yet |
| Characters, Library pages, model download, real video output | ⏳ step 2–3 in `PROMPT.md` |

## Quick start
Requirements: Docker Desktop (memory ≥ 8 GB, ≥ 50 GB free disk for models later).
```bash
./studio start   # builds the image, starts the container, opens the browser (new secret link each start)
# Windows: .\studio.ps1 start   ·   Linux needs Docker Engine + compose plugin, bash, curl
./studio stop
./studio logs
```
Open only via the printed link `http://127.0.0.1:7860/?t=<token>`; without the token the server returns 403.
Claude (optional), run `claude setup-token` in any terminal where Claude Code is logged in, then `./studio set-claude` and paste the token.
It is saved in `.claude-token` (owner-only, never zipped or copied into the image) and passed to the container on every start. `./studio clear-claude` removes it.
(Alternative: status bar → **Claude: connect** → log in inside the container.)

## Folder structure
```
Dockerfile          python:3.12-slim + FastAPI/uvicorn/httpx + Node + Claude Code CLI
docker-compose.yml  project "vala-studio", port 127.0.0.1:7860, volume studio-data:/data
studio              launcher script (start | stop | logs)
server.py           web server: UI, REST + WebSocket API, series, models search, Claude bridge, terminal
engine.py           the workflow: Manager (agent 0) + stages 1–7 + QA (placeholders)
static/index.html   the Studio single-page app (vanilla JS)
static/style.css    the design system (dark, professional)
PROMPT.md           full design + build plan (steps 1–3) + acceptance checklist
episodes/           unused on the host; episodes live in the Docker volume
```
Data (Docker volume `studio-data`, mounted at `/data`):
`/data/series/*.json` (shows) · `/data/episodes/NNN/state.json + manager.log` · `/data/claude/` (Claude login) ·
`/data/models/` (downloaded models, later).

## How the workflow works
```
New episode ─► Manager (engine.py run())
   for each stage in STAGES: Idea → Script → Storyboard → Characters → Voice → Animation → Final QA
       agent(i)  → produce output            (engine.py agent())
       qa(i)     → pass / fail + score        (engine.py qa())
       approval gate? → wait for user         (chosen per episode)
       user "redo from here" / Claude fix kept → jump back and re-run later stages
   → READY
```
Live updates go to the browser over `WS /ws`; each stage output is saved in `state.json`.

## Where to change things
| Change | File / place |
|---|---|
| Add / remove / reorder stages | `engine.py` → `STAGES` (+ its work in `agent()`, a card in `render()` in `index.html`) |
| What a stage produces | `engine.py` → `agent()` |
| QA rules, pass score | `engine.py` → `qa()` |
| Manager behaviour (retries, gates, redo) | `engine.py` → `run()` |
| Claude's instructions (story writer / stage fixer / trend strategist) | `server.py` → `claude_story()`, `fix_stage()`, `trends()` system prompts |
| Which stages Claude can edit | `server.py` → `STAGE_KEY` |
| Recommended models list | `server.py` → `RECOMMENDED` |
| Model search sources | `server.py` → `search_hf`, `search_ollama`, `search_civitai` |
| Look & feel | `static/style.css` (tokens at the top) |
| Screens / buttons | `static/index.html` |
| Shows, characters, preferences | in the UI (Series page); stored in the volume |

Remote VM: the port is bound to 127.0.0.1 only; tunnel it with `ssh -L 7860:127.0.0.1:7860 user@vm` and open the printed link locally.

After any code change: `./studio start` (rebuilds the image; the data volume is kept).

## API (all endpoints need `?t=<token>`)
`GET /` · `WS /ws` · `WS /term` · `POST /api/episodes` · `POST /api/episodes/{id}/{pause|resume|approve|cancel|goto|edit}` ·
`POST /api/episodes/{id}/fix` · `POST /api/episodes/{id}/fixdecide` · `GET/POST /api/series` · `DELETE /api/series/{id}` ·
`GET /api/dashboard` · `GET /api/system` · `GET /api/claude/status` · `POST /api/claude/story` ·
`POST/GET /api/trends` · `GET /api/inventory` · `GET /api/models/recommended` · `GET /api/models/search` · `GET /api/models/local`

## Next steps
See `PROMPT.md` §5: step 2 (Ollama service + real Idea/Script/QA agents + model downloads, a Workflow settings
page), step 3 (characters, voices, 2D animation, visual/voice QA, Library & export).
