# The Vala's Studio: local multi-agent AI cartoon maker (build prompt)

> Give this whole file to Claude Code on any Mac and say: **"Build this exactly as described. Work in a new folder
> `~/Documents/Personal/ai-video-studio` and don't touch anything else."**
> It is self-contained: it describes the target, the decisions already made, and how to verify the result.

---

## 0. Ground rules (must follow)
- **Everything runs in Docker** (Docker Desktop for Mac, Apple Silicon/arm64). Nothing is installed on the Mac
  itself except Docker. (Tradeoff accepted: Docker on Mac can't use the Apple GPU, so models run on the CPU.)
- **Isolation:** one project folder, its own Docker image (`vala-studio`), its own volume (`studio-data`).
  Never modify existing files, other projects, other containers/images, system settings or certificates.
- **Only official/certified sources:** Docker Official Images, verified publishers, official PyPI/npm packages,
  original model authors on Hugging Face. Pin versions.
- **Cost ₹0** for the pipeline (open-source local models). Claude (user's own account) is used only for
  understanding the user's story and feedback.
- **Localhost only:** bind to `127.0.0.1`, random access token per start.
- **Ask before** anything outside the project folder; clean up only what this project created.
- **No video starts automatically.** Starting the engine only opens the Studio; the user starts each episode.

### Machine notes
- Target: MacBook Air **M5, 16 GB** (also works on M1 16 GB, just slower). Docker Desktop memory: give it
  **≥ 8 GB** (Settings → Resources) and keep **≥ 50 GB** free disk for models later.
- Corporate networks with TLS interception (e.g. Zscaler) block downloads inside containers. On the personal Mac
  this shouldn't apply; if a download fails with a certificate error, turn the proxy off. Never install proxy
  certificates into the system.

---

## 1. Product
A professional local studio app ("The Vala's Studio") that makes 2D cartoon Shorts with a team of AI agents.
General engine + swappable **series** (shows). First series: Hindi family comedy "Papa Ki Pari", 30 s, vertical.

### Agents (every stage is QA-gated)
0. **Manager**: state machine; saves each stage to disk (crash-resume); retries with QA feedback (max 4), then
   tries another strategy (new seed / rewrite / go back a stage), then marks "Needs review" with the exact reason.
   Never silently ships a failed check. Loads **one model at a time** (16 GB).
1. **Idea**: 3 options from series topics, or the user's own story.
2. **Script**: 6–8 dialogue lines `[speaker, line, emotion, seconds]`, total = series length ±3 s.
   Writer → Editor critique → rewrite; best of 3.
3. **Storyboard**: 4–6 shots (camera, who, action, expression, location).
4. **Characters** (once per series): character sheets + expressions + 6 mouth shapes + parts for a 2D puppet rig;
   backgrounds generated once and reused. User approves designs.
5. **Voice**: distinct voice per character with emotion.
6. **Animation**: 2D puppet rig (audio-driven lip-sync, blinks, head bob, expression swaps, camera cuts),
   captions in the series language, music + SFX, FFmpeg assembly.
7. **Final QA**: vision check of every shot (same character look, no broken faces/hands, nothing cut off),
   timing, A/V sync, loudness −14 LUFS, caption language/overflow, family-safe content; comedy score ≥ 7.

QA layers: deterministic rule checks + LLM/vision judge (reply in English) + Hindi checks (Devanagari > 90 %,
grammar pass, Whisper transcription vs script). Lessons learned: 1.5B/3B LLMs are too weak to judge;
Qwen can drift into Chinese (enforce the script check); Piper Hindi sounds robotic; drawn shapes look amateur.

### Series file (one JSON per series in the volume; editable in the UI)
```json
{"id":"papa-ki-pari","name":"Papa Ki Pari","language":"Hindi","length":30,
 "style":"flat 2D cartoon, bright colours, Indian household","tone":"clean, warm family humour",
 "characters":[
  {"name":"Pappu","role":"husband","voice":"male-adult","personality":"lazy, overconfident, soft-hearted; melts for his daughter"},
  {"name":"Pinky","role":"wife","voice":"female-adult","personality":"sharp, sarcastic, secretly caring; in charge of the house"},
  {"name":"Gudiya","role":"daughter (7)","voice":"child","personality":"innocent, witty, papa ki pari, always on dad's side; her honesty sometimes gives papa away"}],
 "locations":"living room, kitchen, bedroom",
 "topics":"diet and sweets, TV remote, shopping, homework, mobile addiction, in-laws visiting, Sunday morning",
 "preferences":[]}
```
Episode shape (30 s): 0–3 s hook → setup/escalation → 20–27 s punchline (usually Gudiya) → reaction shot + loop;
signature ending papa–daughter high-five/hug.

---

## 2. Architecture (as built, step 1: Studio + engine skeleton)
```
ai-video-studio/
  Dockerfile           python:3.12-slim + fastapi 0.115.12 + uvicorn[standard] 0.34.2 + httpx 0.28.1
                       + nodejs/npm (Debian) + @anthropic-ai/claude-code (npm) ; ENV CLAUDE_CONFIG_DIR=/data/claude
  docker-compose.yml   project "vala-studio", port 127.0.0.1:7860, env STUDIO_TOKEN, volume studio-data:/data
  studio               zsh launcher: ./studio start | stop | logs
                       start = random token (openssl) → docker compose up -d --build → wait → open browser
  server.py            FastAPI: UI, REST, WebSockets, model catalogue, Claude bridge, terminal (pty)
  engine.py            Manager + stages (agents are stubs returning sample data until models are installed)
  static/index.html    single-page app (vanilla JS), static/style.css
Volume /data:          episodes/NNN/{state.json,manager.log}, series/*.json, claude/ (login), models/
```
Every endpoint requires `?t=<token>`. Fonts: Inter, Noto Sans Devanagari, JetBrains Mono (Google Fonts).
Terminal: xterm.js `@xterm/xterm@5.5.0` + `@xterm/addon-fit@0.10.0` from jsDelivr.

### API
- `GET /` (token required) · `WS /ws` live state + logs · `WS /term` bash shell **inside the container** (pty)
- Episodes: `POST /api/episodes {series, idea, gates[], brief?}` · `POST /api/episodes/{id}/{pause|resume|approve|cancel|goto|edit}`
- Claude: `GET /api/claude/status` · `POST /api/claude/story {series, messages[]}` ·
  `POST /api/episodes/{id}/fix {stage, text}` · `POST /api/episodes/{id}/fixdecide {stage, keep, preference?}`
- Series: `GET/POST /api/series`, `DELETE /api/series/{id}` (default series seeded **once** via a `.seeded` marker,
  so deleting the last series works)
- `GET /api/dashboard` · `GET /api/system` (RAM from /proc/meminfo, disk of /data)
- Models: `GET /api/models/recommended` · `GET /api/models/search?q&kind&sort&source` ·
  `GET /api/models/local` (HF cache in the volume)

### Claude inside the Studio
- Claude Code CLI runs headless: `claude -p <prompt> --output-format json --tools "" --system-prompt <...>`
  → **all tools disabled** (text only; it can't run commands or touch files). Answers are JSON.
- **One-time login**: click "Claude: connect" in the status bar → terminal opens and runs `claude` → log in.
  Credentials live in `/data/claude` (volume), so they survive restarts/rebuilds. Re-login only if the volume is
  deleted, the user logs out, or the token expires.
- **Tell your story** (New episode → "Tell your story to Claude"): user explains in Hindi/English/Hinglish; Claude
  asks ≤ 2 questions if unclear, else returns `{reply, questions, brief:{title, title_en, premise, script, shots}}`;
  user keeps chatting until happy → "Use this story & start".
- **Fix any stage**: every stage card has "Not what you wanted? Explain it…" + Fix. Claude changes only that
  stage → before/after → Undo or Keep & continue (only later stages re-run). Lasting rules
  ("wife should never be rude") can be saved to the series `preferences` and are always followed.
  Voice/Animation stages store the instructions until those agents exist.

---

## 3. UI (professional, Linear/Vercel-like)
Dark neutral theme, one accent (indigo `#6d5efc`), green/amber/red for status only, Inter 13 px, line icons
(no emojis), 8 px radius, subtle borders, uppercase table headers, tabular numbers.

- **Top bar:** logo "The Vala's Studio" · Series picker · **New episode**. Nothing else.
- **Sidebar:** Eagle Eye · Production · Series · Models · Characters · Library · Recent episodes.
- **Eagle Eye (dashboard, opens first):** KPI cards (Episodes, Ready, Running, Waiting for you, Series, Models
  downloaded); "Needs your attention" (full width; click → episode); Agent health table (runs, avg QA, retries,
  pass-rate bar); All episodes table. **No system info here.**
- **Production:** header (title, status, progress, Approve / Pause / Resume / Cancel); pipeline list (status,
  QA score, retries, mini progress, "redo from here"); stage cards: Idea (3 options), Script (editable lines,
  timing meter, Rewrite all / Funnier / Shorter), Storyboard (shot cards); a Claude "Fix" box on every stage.
- **New episode modal:** series; mode "AI decides" (optional idea) or "Tell your story to Claude"; approval gates
  (Idea / Script / Storyboard / Final video; Script + Final on by default).
- **Series:** cards (language, length, style, characters) with Edit / New episode / Delete (confirm; episodes kept);
  form: name, language (Hindi, English, Hinglish, Gujarati, Marathi, Tamil, Telugu, Bengali), length
  (30–300 s), style, tone, locations, topics, characters (name, role, voice type, personality).
- **Models:**
  1. Search bar: query, type (LLM/Image/Voice/Speech-to-text/Vision/Video/Music), source
     (All/Hugging Face/Ollama/Civitai), sort (Trending/Most downloads/Newest), "Commercial OK only".
  2. **Recommended stack** (see §4), grouped by stage: Model · Verdict (Use/Upgrade/Avoid) · Licence ·
     "Why creators use it → our suggestion" · Size · 16 GB fit.
  3. Downloaded (in the Docker volume).
  4. Search results: Model (+ GGUF/MLX/library tags) · Role in Studio (short tag + Recommended badge/note) ·
     Source · Size · Licence (warning if not commercial) · Downloads/likes · Fits 16 GB · Download.
     Hide models the pipeline can't use. HF size = sum of weight files from `/api/models/{id}/tree/main`
     (GGUF: per-file min–max); Ollama: parse `ollama.com/search` HTML (name, capabilities, description,
     downloads, sizes; estimate Q4 ≈ 0.6 GB per billion params); Civitai: public API v1 (LoRA/Checkpoint,
     file size, commercial flag). Blocked sources show a warning, never a silent failure.
- **Bottom status bar:** Engine online · Docker | 127.0.0.1:7860 · localhost only | Claude (connect/connected,
  clickable) | RAM used/total + mini bar (amber > 70 %, red > 85 %) | Disk free | Loaded model | Queue | Terminal.
- **Terminal panel** (bottom, Ctrl+`): tabs Engine logs (live, coloured) and Shell (bash inside the container).
- Hash routing (`#models`, `#series`, …). Don't re-render while the user is typing.

---

### Trends page (content strategist)
Claude acts as a senior content strategist: searches the web (WebSearch/WebFetch only) for what is trending this
week for the chosen region, language and platforms (Instagram Reels, YouTube Shorts, Facebook Reels), then returns
original story ideas for the series: trend, why trending, evidence links, momentum (rising/peaking/fading), title,
hook, story, format, **content score and story score (1–10, calibrated: most ideas 5–6)**, reason, **chance to beat the
channel's typical views per platform (0–100 %, an estimate, not analytics)**, best posting time, hashtags, risks.
"Create episode" loads the idea into "Tell your story". Results saved in `/data/trends/` (last 10 shown).

## 4. Recommended model stack (for Docker on a 16 GB Mac, monetised Hindi 2D channel)
| Stage | Use | Upgrade | Notes |
|---|---|---|---|
| Story & script | Qwen2.5-7B-Instruct (Apache-2.0, ~4.7 GB Q4) · Claude for story/feedback | Gemma-3-12B-it (~8 GB Q4, better Hindi and humour) | |
| Characters & backgrounds | SDXL base 1.0 + cartoon LoRA (OpenRAIL++) | FLUX.1-schnell (Apache-2.0) for thumbnails | generated once per series |
| Consistency | IP-Adapter (Apache-2.0) | | same faces every episode |
| Voices | Indic Parler-TTS (Apache-2.0) · Kokoro-82M for English | IndicF5 (check licence) | |
| Voice QA & subtitles | Whisper large-v3-turbo (MIT) | | |
| Visual QA | Qwen2.5-VL-7B-Instruct (Apache-2.0) | | |
| Music & SFX | ACE-Step v1 3.5B (Apache-2.0) | | make a loop library once |
| Lip-sync / AI motion | not needed for the puppet rig | LatentSync, Wan2.2-TI2V-5B (GPU) | rented GPU later |
| **Avoid** | MusicGen (CC-BY-NC), XTTS-v2 (non-commercial), FLUX.1-dev (non-commercial, too heavy) | | |
LLM runner: **Ollama** (or llama.cpp) in Docker. Verify every licence on the model card before monetising.

---

## 5. Build plan
- **Step 1 (done on the first Mac):** Studio app + engine skeleton + Claude bridge + model catalogue (§2–§4).
- **Step 2:** add the Ollama service (compose) + real Idea/Script/QA agents; model download/test/remove from the
  Models tab (progress bar, official repos only, safetensors/GGUF only).
- **Step 3:** character design flow (SDXL + IP-Adapter, approval UI, puppet parts), voices, 2D animation renderer,
  Whisper/vision QA, Library + export presets (Shorts/Reels/16:9, title/description/hashtags/thumbnail, .srt).
- Professional extras: version history per stage, A/B compare, cached stages, notifications, queue/schedule
  (off by default), learning loop from user edits.
- Estimated effort: step 1 ≈ 2–3 h; steps 2–3 ≈ 5–7 h total, best over 2 sessions. Each 30 s episode after
  setup ≈ 10–20 min (CPU in Docker).

---

## 6. Verify on the new Mac (acceptance checklist)
1. `docker --version` works, Docker Desktop running, ≥ 8 GB memory, ≥ 50 GB free disk.
2. `cd ~/Documents/Personal/ai-video-studio && ./studio start` → browser opens the Studio (Eagle Eye).
3. Without `?t=` the page returns 403.
4. Series: create, edit, delete (incl. the last one); New episode → pipeline runs; Script approval gate pauses;
   Approve continues to READY; "redo from here" works.
5. Models: Recommended stack shows; search returns HF/Ollama/Civitai results with sizes (or a clear warning).
6. Status bar shows RAM/disk; Terminal opens a bash shell inside the container.
7. Claude: connect once in the terminal → status turns "connected"; "Tell your story" returns a brief;
   a stage Fix shows Undo/Keep. Restart the Studio → still connected.
8. `./studio stop` stops everything; nothing outside the folder/image/volume was created.

### Fastest path instead of rebuilding
Copy the folder `ai-video-studio/` to the new Mac (without `episodes/`), then run `./studio start`. The image
builds from the Dockerfile; Claude needs one login there (separate volume).
