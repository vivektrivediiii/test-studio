"""The Vala's Studio: local web server (UI, engine control, model catalogue, terminal)."""
import asyncio, json, os, pty, time, secrets, shutil, struct, fcntl, termios, subprocess
from pathlib import Path
import httpx
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from engine import Episode, EPISODES

ROOT = Path(__file__).parent
TOKEN = os.environ.get("STUDIO_TOKEN") or secrets.token_urlsafe(16)
app = FastAPI()
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
clients: set = set()
episodes: dict = {}


async def broadcast(msg):
    for ws in list(clients):
        try:
            await ws.send_text(json.dumps(msg, ensure_ascii=False))
        except Exception:
            clients.discard(ws)


def check(tok):
    if tok != TOKEN:
        raise HTTPException(403, "bad token")


@app.get("/", response_class=HTMLResponse)
def index(t: str = ""):
    check(t)
    return (ROOT / "static" / "index.html").read_text().replace("__TOKEN__", TOKEN)


@app.websocket("/ws")
async def ws(sock: WebSocket, t: str = ""):
    if t != TOKEN:
        return await sock.close()
    await sock.accept(); clients.add(sock)
    for e in episodes.values():
        await sock.send_text(json.dumps({"type": "state", "episode": e.state}, ensure_ascii=False))
    try:
        while True:
            await sock.receive_text()
    except WebSocketDisconnect:
        clients.discard(sock)


@app.post("/api/episodes")
async def new_episode(body: dict, t: str = ""):
    check(t)
    EPISODES.mkdir(exist_ok=True)
    eid = max([int(p.name) for p in EPISODES.iterdir() if p.name.isdigit()] + [0]) + 1
    e = Episode(eid, body.get("idea", "").strip(), body.get("gates", []), broadcast, body.get("brief"))
    e.state["series"] = body.get("series", "")
    episodes[eid] = e
    e.task = asyncio.create_task(e.run())
    return {"id": eid}


@app.post("/api/episodes/{eid}/{action}")
async def control(eid: int, action: str, body: dict = None, t: str = ""):
    check(t)
    e = episodes.get(eid)
    if not e:
        raise HTTPException(404)
    if action == "pause":
        e.paused.clear(); e.state["status"] = "paused"
    elif action == "resume":
        e.paused.set(); e.state["status"] = "running"
    elif action == "approve":
        e.approved.set()
    elif action == "cancel":
        e.cancelled = True; e.paused.set(); e.approved.set()
    elif action == "goto":
        e.goto = int(body["stage"]); e.approved.set()
    elif action == "edit":
        e.state["outputs"].update(body); await e.log("User edited " + ", ".join(body))
    await e.push()
    return {"ok": True}


SERIES = Path("/data/series")
DEFAULT = {"id": "papa-ki-pari", "name": "Papa Ki Pari", "language": "Hindi", "length": 30, "style": "flat 2D cartoon, bright colours, Indian household",
           "tone": "clean, warm family humour", "characters": [
               {"name": "Pappu", "role": "husband", "voice": "male-adult", "personality": "lazy, overconfident, soft-hearted; melts for his daughter"},
               {"name": "Pinky", "role": "wife", "voice": "female-adult", "personality": "sharp, sarcastic, secretly caring"},
               {"name": "Gudiya", "role": "daughter (7)", "voice": "child", "personality": "innocent, witty, papa ki pari"}],
           "locations": "living room, kitchen, bedroom", "topics": "diet and sweets, TV remote, shopping, homework, in-laws visiting"}


def all_series():
    SERIES.mkdir(parents=True, exist_ok=True)
    if not (SERIES / ".seeded").exists():
        (SERIES / ".seeded").touch()
        (SERIES / "papa-ki-pari.json").write_text(json.dumps(DEFAULT, ensure_ascii=False, indent=1))
    return [json.loads(f.read_text()) for f in sorted(SERIES.glob("*.json"))]


@app.get("/api/series")
def list_series(t: str = ""):
    check(t)
    return all_series()


@app.post("/api/series")
def save_series(body: dict, t: str = ""):
    check(t)
    import re
    if not body.get("name", "").strip():
        raise HTTPException(400, "name required")
    body["id"] = body.get("id") or re.sub(r"[^a-z0-9]+", "-", body["name"].lower()).strip("-") or secrets.token_hex(4)
    all_series()
    (SERIES / f"{body['id']}.json").write_text(json.dumps(body, ensure_ascii=False, indent=1))
    return body


@app.delete("/api/series/{sid}")
def delete_series(sid: str, t: str = ""):
    check(t)
    f = SERIES / f"{Path(sid).name}.json"
    if not f.exists():
        raise HTTPException(404)
    f.unlink()
    return {"ok": True}


CLAUDE_DIR = Path("/data/claude")
STAGE_KEY = {"Idea": "ideas", "Script": "script", "Storyboard": "shots"}


def claude_ready():
    return any(CLAUDE_DIR.glob(".credentials.json")) or bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"))


async def ask_claude(system, prompt, tools="", timeout=240):
    """Run Claude Code headless, text only (all tools disabled). Returns parsed JSON from its answer."""
    work = Path("/data/claude-work"); work.mkdir(parents=True, exist_ok=True)
    proc = await asyncio.create_subprocess_exec(
        "claude", "-p", prompt, "--output-format", "json", "--tools", tools, "--system-prompt", system,
        *(["--allowedTools", tools] if tools else []),
        cwd=work, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    out, err = await asyncio.wait_for(proc.communicate(), timeout)
    try:
        res = json.loads(out)
    except Exception:
        raise HTTPException(502, (err or out).decode()[-300:] or "Claude did not answer")
    if res.get("is_error"):
        raise HTTPException(502, str(res.get("result"))[:300])
    txt = res.get("result", "")
    a, b = txt.find("{"), txt.rfind("}")
    try:
        return json.loads(txt[a:b + 1])
    except Exception:
        return {"reply": txt}


def series_by_id(sid):
    return next((x for x in all_series() if x["id"] == sid), None)


SCRIPT_FMT = ('"script": [["<speaker name>", "<line in the series language and script>", "<emotion>", <seconds as number>], ...] '
              '(total seconds must match the series length ±3)')


@app.get("/api/claude/status")
def claude_status(t: str = ""):
    check(t)
    return {"connected": claude_ready()}


@app.post("/api/claude/story")
async def claude_story(body: dict, t: str = ""):
    check(t)
    ser = series_by_id(body.get("series")) or {}
    system = ("You are the head writer of a professional cartoon studio. The user explains, in any language "
              "(Hindi/English/Hinglish), the story they want. Understand their intent exactly. If something essential "
              "is unclear, ask at most 2 short questions. Otherwise write the episode. Follow the series bible and the "
              "user's saved preferences strictly. Reply ONLY with JSON: "
              '{"reply": "<short message to the user in the language they used>", "questions": ["..."], '
              '"brief": null OR {"title": "...", "title_en": "...", "premise": "...", '
              + SCRIPT_FMT + ', "shots": ["<shot: camera · who · action>", ...]}}')
    prompt = (f"SERIES BIBLE:\n{json.dumps(ser, ensure_ascii=False)}\n\nCONVERSATION SO FAR:\n"
              + "\n".join(f"{m['role'].upper()}: {m['text']}" for m in body.get("messages", [])))
    return await ask_claude(system, prompt)


@app.post("/api/episodes/{eid}/fix")
async def fix_stage(eid: int, body: dict, t: str = ""):
    check(t)
    e = episodes.get(eid)
    if not e:
        raise HTTPException(404)
    stage, text = body["stage"], body["text"].strip()
    ser = series_by_id(e.state.get("series")) or {}
    o = e.state["outputs"]
    key = STAGE_KEY.get(stage)
    system = ("You are the director of a professional cartoon studio. The user explains what they don't like about one "
              "stage of an episode. Understand exactly what they mean and fix ONLY that, keeping everything else. "
              "If their request is unclear, ask one short question instead. Also detect lasting preferences "
              "(rules that should apply to future episodes too). Reply ONLY with JSON: "
              '{"reply": "<one-line summary of what you changed, in the user\'s language>", "question": null or "...", '
              '"updated": <new value for this stage in the SAME format as the current value, or null>, '
              '"instruction": "<for stages without editable text: a precise instruction for the agent>", '
              '"preference": null or "<a lasting rule to remember for this series>"}')
    prompt = (f"SERIES BIBLE:\n{json.dumps(ser, ensure_ascii=False)}\n\nSTAGE: {stage}\n"
              f"CURRENT EPISODE OUTPUTS:\n{json.dumps(o, ensure_ascii=False)}\n\n"
              f"CURRENT VALUE OF THIS STAGE ({key or 'no text output yet'}):\n{json.dumps(o.get(key), ensure_ascii=False)}\n\n"
              f"USER FEEDBACK:\n{text}")
    if stage == "Script":
        prompt += "\n\nFormat for updated: " + SCRIPT_FMT
    r = await ask_claude(system, prompt)
    if r.get("updated") is not None and key:
        o.setdefault("_prev", {})[key] = o.get(key)
        o[key] = r["updated"]
        if key == "ideas":
            o["picked"] = 0; e.state["title"] = r["updated"][0].get("title", e.state.get("title"))
        e.state.setdefault("pending", {})[stage] = True
    elif r.get("instruction"):
        o.setdefault("instructions", {}).setdefault(stage, []).append(r["instruction"])
    await e.log(f"Claude  fix on {stage}: {r.get('reply', '')}")
    await e.push()
    return r


@app.post("/api/episodes/{eid}/fixdecide")
async def fix_decide(eid: int, body: dict, t: str = ""):
    check(t)
    e = episodes.get(eid)
    stage, keep = body["stage"], body["keep"]
    key = STAGE_KEY[stage]; o = e.state["outputs"]
    prev = o.get("_prev", {}).pop(key, None)
    e.state.get("pending", {}).pop(stage, None)
    if not keep:
        o[key] = prev
        await e.log(f"User  undid Claude change on {stage}")
    else:
        await e.log(f"User  kept Claude change on {stage}; re-running later stages", "ok")
        if body.get("preference") and e.state.get("series"):
            ser = series_by_id(e.state["series"])
            if ser:
                ser.setdefault("preferences", []).append(body["preference"])
                (SERIES / f"{ser['id']}.json").write_text(json.dumps(ser, ensure_ascii=False, indent=1))
                await e.log(f"Studio  remembered for series: {body['preference']}", "ok")
        nxt = list(STAGE_KEY).index(stage) + 1
        if e.state["status"] in ("running", "paused", "awaiting approval"):
            e.goto = nxt; e.approved.set(); e.paused.set()
        else:
            e.task = asyncio.create_task(e.run(nxt))
    await e.push()
    return {"ok": True}


TRENDS = Path("/data/trends")


@app.post("/api/trends")
async def trends(body: dict, t: str = ""):
    """Content-strategist agent: searches the web for current trends and rates story suggestions."""
    check(t)
    ser = series_by_id(body.get("series")) or {}
    plats = body.get("platforms") or ["Instagram Reels", "YouTube Shorts", "Facebook Reels"]
    region, lang, count = body.get("region", "India"), body.get("language") or ser.get("language", "Hindi"), int(body.get("count", 6))
    focus = body.get("focus", "").strip()
    system = (
        "You are a senior content strategist who has grown animated short-video channels past 1M followers on "
        "Instagram, YouTube and Facebook. Use web search to find what is trending RIGHT NOW (this week) for the "
        "given region, platforms and language: trending topics, festivals/events, viral formats, memes, audio "
        "trends and relatable family/comedy situations. Prefer evidence from the last 14 days and cite sources. "
        "Then turn the best trends into original story suggestions that fit the series bible (characters, tone, "
        "length). Never copy copyrighted characters, songs or other creators' scripts; keep it family-safe. "
        "Be critical and calibrated: most ideas are average (5-6); give 8+ only to ideas with a strong hook, clear "
        "payoff and proven trend momentum. View probabilities are YOUR ESTIMATE of the chance this video "
        "outperforms the channel's typical video on that platform (0-100), not a guarantee. "
        "Reply ONLY with JSON: {\"summary\": \"2-3 lines on the current trend landscape\", \"ideas\": [{"
        "\"trend\": \"...\", \"why_trending\": \"...\", \"evidence\": [{\"title\": \"...\", \"url\": \"...\"}], "
        "\"momentum\": \"rising|peaking|fading\", \"title\": \"...\", \"hook\": \"first 3 seconds\", "
        "\"story\": \"4-6 sentence story using the series characters\", \"format\": \"Reel/Short (30s)|Long (3-8 min)\", "
        "\"content_score\": 1-10, \"story_score\": 1-10, \"score_reason\": \"...\", "
        "\"probability\": {\"instagram\": 0-100, \"youtube\": 0-100, \"facebook\": 0-100}, "
        "\"best_time\": \"e.g. Fri 7-9 pm IST\", \"hashtags\": [\"#...\"], \"risks\": \"...\"}]}")
    prompt = (f"SERIES BIBLE: {json.dumps(ser, ensure_ascii=False) if ser else 'none (general family/kids animated comedy)'}\n"
              f"REGION: {region}\nLANGUAGE: {lang}\nPLATFORMS: {', '.join(plats)}\n"
              f"FOCUS (optional): {focus or 'any'}\nNUMBER OF IDEAS: {count}\nTODAY: {time.strftime('%Y-%m-%d')}")
    r = await ask_claude(system, prompt, tools="WebSearch,WebFetch", timeout=600)
    r["created"], r["series"], r["region"], r["platforms"] = time.strftime("%Y-%m-%d %H:%M"), ser.get("name"), region, plats
    TRENDS.mkdir(parents=True, exist_ok=True)
    (TRENDS / f"{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(json.dumps(r, ensure_ascii=False, indent=1))
    return r


@app.get("/api/trends")
def trends_history(t: str = ""):
    check(t)
    if not TRENDS.exists():
        return []
    return [json.loads(f.read_text()) for f in sorted(TRENDS.glob("*.json"), reverse=True)[:10]]


@app.get("/api/dashboard")
def dashboard(t: str = ""):
    check(t)
    eps = []
    for f in sorted(EPISODES.glob("*/state.json")) if EPISODES.exists() else []:
        try:
            eps.append(json.loads(f.read_text()))
        except Exception:
            pass
    for e in episodes.values():
        eps = [x for x in eps if x["id"] != e.state["id"]] + [e.state]
    stage_stats = {}
    for e in eps:
        for st in e["stages"]:
            d = stage_stats.setdefault(st["name"], {"runs": 0, "fails": 0, "retries": 0, "scores": []})
            if st["status"] in ("done", "failed"):
                d["runs"] += 1; d["fails"] += st["status"] == "failed"; d["retries"] += st.get("retries", 0)
                if st.get("score") is not None:
                    d["scores"].append(st["score"])
    for d in stage_stats.values():
        d["avg"] = round(sum(d["scores"]) / len(d["scores"]), 1) if d["scores"] else None; del d["scores"]
    by = lambda k: sum(1 for e in eps if e["status"] == k)
    return {"episodes": sorted(eps, key=lambda e: -e["id"])[:20], "stages": stage_stats,
            "counts": {"total": len(eps), "ready": by("ready"), "running": by("running") + by("paused"),
                       "waiting": by("awaiting approval"), "cancelled": by("cancelled")},
            "series": len(all_series()), "models": len(local(t))}


def _ver(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return (r.stdout or r.stderr).strip().splitlines()[0] if r.returncode == 0 else None
    except Exception:
        return None


_INV = None
OLLAMA = os.environ.get("OLLAMA_URL", "http://ollama:11434")


def _ollama_ver():
    try:
        return httpx.get(f"{OLLAMA}/api/version", timeout=3).json().get("version")
    except Exception:
        return None


@app.get("/api/inventory")
def inventory(t: str = ""):
    check(t)
    global _INV
    if _INV is None or not any(x["name"] == "Ollama" and x["version"] for x in _INV):
        import sys, importlib.metadata as md
        pkg = lambda n: md.version(n) if n else None
        tools = [
            ("Python", sys.version.split()[0], "Runs the Studio server and agents"),
            ("FastAPI", pkg("fastapi"), "Web server and API"),
            ("Uvicorn", pkg("uvicorn"), "Serves the Studio"),
            ("HTTPX", pkg("httpx"), "Model search (Hugging Face, Ollama, Civitai)"),
            ("Node.js", _ver(["node", "-v"]), "Runtime for Claude Code"),
            ("Claude Code", (_ver(["claude", "--version"]) or "").split(" (")[0] or None, "Story chat and stage fixes"),
            ("Git", (_ver(["git", "--version"]) or "").replace("git version ", "") or None, "Version control"),
            ("FFmpeg", (_ver(["ffmpeg", "-version"]) or "").split(" ")[2] if _ver(["ffmpeg", "-version"]) else None, "Video/audio assembly (step 3)"),
            ("Ollama", _ollama_ver(), "Runs the local LLMs (separate container)"),
            ("ComfyUI", None, "Image generation (step 3)"),
        ]
        _INV = [{"name": n, "version": v, "status": "installed" if v else "not installed", "use": u} for n, v, u in tools]
    return {"tools": _INV, "models": local(t)}


@app.get("/api/system")
def system(t: str = ""):
    check(t)
    mi = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo")}
    disk = shutil.disk_usage("/data")
    return {"ram_used": round((mi["MemTotal"] - mi["MemAvailable"]) / 2**20, 1),
            "ram_total": round(mi["MemTotal"] / 2**20, 1), "disk_free": round(disk.free / 2**30)}


TASKS = {"LLM": "text-generation", "Image": "text-to-image", "Voice": "text-to-speech", "Speech-to-text":
         "automatic-speech-recognition", "Vision": "image-text-to-text", "Video": "image-to-video", "Music": "text-to-audio"}


COMMERCIAL = {"apache-2.0", "mit", "bsd-3-clause", "openrail", "openrail++", "cc-by-4.0", "llama3.1", "llama3.2", "creativeml-openrail-m"}


def gb(n):
    return round(n / 2**30, 2) if n else None


async def hf_size(c, mid):
    """Sum real file sizes from the repo tree; for GGUF repos report the smallest-largest single file."""
    try:
        r = await c.get(f"https://huggingface.co/api/models/{mid}/tree/main", params={"recursive": "true"})
        files = [f for f in r.json() if f.get("type") == "file"]
        ggufs = [f["size"] for f in files if f["path"].endswith(".gguf")]
        if ggufs:
            return {"size": f"{gb(min(ggufs))}–{gb(max(ggufs))} GB per file", "size_gb": gb(min(ggufs))}
        w = sum(f["size"] for f in files if f["path"].endswith((".safetensors", ".bin", ".pt", ".pth", ".ckpt", ".onnx")))
        tot = w or sum(f["size"] for f in files)
        return {"size": f"{gb(tot)} GB", "size_gb": gb(tot)}
    except Exception:
        return {"size": "?", "size_gb": None}


async def search_hf(c, q, kind, sort):
    params = {"search": q, "sort": sort, "direction": -1, "limit": 30,
              "expand[]": ["downloads", "likes", "pipeline_tag", "tags", "library_name", "safetensors"]}
    if kind in TASKS:
        params["pipeline_tag"] = TASKS[kind]
    r = await c.get("https://huggingface.co/api/models", params=params)
    r.raise_for_status()
    out = []
    for m in r.json():
        tags = m.get("tags", [])
        lic = next((x[8:] for x in tags if x.startswith("license:")), "unknown")
        params_b = (m.get("safetensors") or {}).get("total")
        out.append({"id": m["id"], "source": "Hugging Face", "url": f"https://huggingface.co/{m['id']}",
                    "task": m.get("pipeline_tag"), "downloads": m.get("downloads", 0), "likes": m.get("likes", 0),
                    "license": lic, "commercial": lic in COMMERCIAL, "library": m.get("library_name"),
                    "gguf": "gguf" in tags, "mlx": "mlx" in tags,
                    "params": f"{params_b / 1e9:.1f}B params" if params_b and params_b > 1e8 else (f"{params_b / 1e6:.0f}M params" if params_b else "")})
    sizes = await asyncio.gather(*[hf_size(c, m["id"]) for m in out])
    for m, sz in zip(out, sizes):
        m.update(sz)
    return out


async def search_civitai(c, q, kind, sort):
    r = await c.get("https://civitai.com/api/v1/models", params={"query": q, "limit": 20, "nsfw": "false",
                    "types": ["LORA", "Checkpoint"], "sort": "Most Downloaded"})
    r.raise_for_status()
    out = []
    for m in r.json().get("items", []):
        v = (m.get("modelVersions") or [{}])[0]
        size = sum(f.get("sizeKB", 0) for f in v.get("files", [])[:1]) * 1024
        st = m.get("stats", {})
        out.append({"id": m["name"], "source": "Civitai", "url": f"https://civitai.com/models/{m['id']}",
                    "task": m.get("type", "").lower(), "downloads": st.get("downloadCount", 0), "likes": st.get("thumbsUpCount", 0),
                    "license": "commercial OK" if "Sell" in str(m.get("allowCommercialUse")) else "check licence",
                    "commercial": "Sell" in str(m.get("allowCommercialUse")), "library": v.get("baseModel"),
                    "gguf": False, "mlx": False, "params": "", "size": f"{gb(size)} GB", "size_gb": gb(size)})
    return out


import re as _re

# Curated stack: models widely used by AI content creators, judged for THIS system
# (Docker on a 16 GB Mac, CPU inference, monetised Hindi 2D cartoon channel).
RECOMMENDED = [
 {"stage": "Story & script writer", "id": "Qwen/Qwen2.5-7B-Instruct", "pick": "use", "size": "~4.7 GB (Q4)", "fit": "good", "license": "Apache-2.0",
  "why": "One of the most used open LLMs for scripting; reliable structured (JSON) output, decent Hindi.",
  "for_us": "Default writer + QA judge. Runs in Docker via Ollama (qwen2.5:7b). ~3–5 min per script on CPU."},
 {"stage": "Story & script writer", "id": "google/gemma-3-12b-it", "pick": "upgrade", "size": "~8 GB (Q4)", "fit": "slow", "license": "Gemma (commercial OK)",
  "why": "Strong multilingual writing; noticeably more natural Hindi and humour than 7B models.",
  "for_us": "Use for the Script stage when quality matters more than speed. Tight but workable on 16 GB if nothing else is loaded."},
 {"stage": "Story & script writer", "id": "Claude (your account)", "pick": "use", "size": "cloud", "fit": "good", "license": "your Claude plan",
  "why": "Best understanding of your story explanations and feedback.",
  "for_us": "Already used for 'Tell your story' and stage fixes. Keep local LLMs for the automatic runs."},
 {"stage": "Characters & backgrounds", "id": "stabilityai/stable-diffusion-xl-base-1.0", "pick": "use", "size": "6.9 GB", "fit": "slow", "license": "OpenRAIL++ (commercial OK)",
  "why": "The most-used open image model for cartoon styles; thousands of 2D/cartoon LoRAs available.",
  "for_us": "Character sheets and rooms are generated once per series, so CPU speed (~1–2 min/image) is acceptable."},
 {"stage": "Characters & backgrounds", "id": "black-forest-labs/FLUX.1-schnell", "pick": "upgrade", "size": "~12 GB (Q4 ~7 GB)", "fit": "slow", "license": "Apache-2.0",
  "why": "Sharper, cleaner images and better hands/text than SDXL; favourite of creators for thumbnails.",
  "for_us": "Use for thumbnails and hero images. Slow on CPU; fine for one-off assets."},
 {"stage": "Character consistency", "id": "h94/IP-Adapter", "pick": "use", "size": "~1 GB", "fit": "good", "license": "Apache-2.0",
  "why": "Standard way creators keep the same face/outfit across scenes.",
  "for_us": "Required so Pappu, Pinky and Gudiya look identical in every episode."},
 {"stage": "Voices", "id": "ai4bharat/indic-parler-tts", "pick": "use", "size": "~3.6 GB", "fit": "good", "license": "Apache-2.0",
  "why": "Natural Hindi; you describe the voice in words (e.g. 'excited little girl').",
  "for_us": "Default for Hindi dialogue: a distinct, controllable voice per character."},
 {"stage": "Voices", "id": "ai4bharat/IndicF5", "pick": "upgrade", "size": "~1.4 GB", "fit": "good", "license": "check model card",
  "why": "Most human-sounding Hindi; clones a voice from a short sample.",
  "for_us": "Use if you want one fixed, signature voice per character. Confirm licence before monetising."},
 {"stage": "Voices", "id": "hexgrad/Kokoro-82M", "pick": "use", "size": "0.3 GB", "fit": "good", "license": "Apache-2.0",
  "why": "Tiny and fast, very popular for English narration.",
  "for_us": "Use for English/Hinglish series and quick previews."},
 {"stage": "Voice QA & subtitles", "id": "openai/whisper-large-v3-turbo", "pick": "use", "size": "1.6 GB", "fit": "good", "license": "MIT",
  "why": "Industry standard for captions; strong Hindi.",
  "for_us": "Checks every voice line against the script and makes the .srt captions."},
 {"stage": "Visual QA", "id": "Qwen/Qwen2.5-VL-7B-Instruct", "pick": "use", "size": "~5.5 GB (Q4)", "fit": "good", "license": "Apache-2.0",
  "why": "Best open vision model for checking images and describing frames.",
  "for_us": "Final QA: same character look, no broken faces/hands, nothing cut off."},
 {"stage": "Music & SFX", "id": "ACE-Step/ACE-Step-v1-3.5B", "pick": "use", "size": "~7 GB", "fit": "slow", "license": "Apache-2.0",
  "why": "Open music generator with commercial-friendly licence.",
  "for_us": "Make a small library of background loops once, then reuse them in every episode."},
 {"stage": "Lip-sync", "id": "ByteDance/LatentSync", "pick": "upgrade", "size": "~5 GB", "fit": "gpu", "license": "Apache-2.0 (check)",
  "why": "Realistic lip-sync used for talking-character videos.",
  "for_us": "Not needed for the 2D puppet rig (mouth shapes are driven by audio). Consider later on a GPU."},
 {"stage": "AI motion (optional)", "id": "Wan-AI/Wan2.2-TI2V-5B", "pick": "upgrade", "size": "~10 GB", "fit": "gpu", "license": "Apache-2.0",
  "why": "Most popular open image-to-video model among AI creators.",
  "for_us": "Too slow on a Mac in Docker. Use on a rented GPU for 1–2 hero shots per episode."},
 {"stage": "Removed from our list", "id": "facebook/musicgen-small", "pick": "avoid", "size": "1.2 GB", "fit": "good", "license": "CC-BY-NC (non-commercial)",
  "why": "Popular, but its licence forbids commercial use.", "for_us": "Not allowed on a monetised channel → replaced by ACE-Step."},
 {"stage": "Removed from our list", "id": "coqui/XTTS-v2", "pick": "avoid", "size": "1.9 GB", "fit": "good", "license": "CPML (non-commercial)",
  "why": "Good voice cloning, but non-commercial licence and the company shut down.", "for_us": "Replaced by Indic Parler-TTS / IndicF5."},
 {"stage": "Removed from our list", "id": "black-forest-labs/FLUX.1-dev", "pick": "avoid", "size": "~24 GB", "fit": "gpu", "license": "FLUX.1-dev non-commercial",
  "why": "Top quality, but restrictive licence and too heavy for 16 GB.", "for_us": "Use FLUX.1-schnell instead (Apache-2.0)."},
]

ROLES = {
    "text-generation": "🧠 Writes ideas, stories, Hindi scripts; acts as QA judge and Manager brain",
    "text2text-generation": "🧠 Rewrites/translates script lines",
    "text-to-image": "🎨 Draws characters, expressions and backgrounds",
    "image-to-image": "🎨 Edits images: new poses/expressions of the same character",
    "text-to-speech": "🎙 Gives each character a voice (dialogue narration)",
    "text-to-audio": "🎵 Background music and sound effects",
    "automatic-speech-recognition": "✅ Voice QA (checks pronunciation vs script) and subtitles",
    "image-text-to-text": "👁 Visual QA: checks character consistency, broken faces, frame issues",
    "image-to-text": "👁 Describes frames for QA",
    "image-to-video": "🎬 Animates scene images into motion clips (needs strong GPU)",
    "text-to-video": "🎬 Generates video clips from text (needs strong GPU)",
    "lora": "🎨 Adds a cartoon art style or a fixed character look to the image model",
    "checkpoint": "🎨 Full image model in a specific art style",
}


SHORT = {"text-generation": "Script writer", "text2text-generation": "Script writer", "llm": "Script writer",
         "text-to-image": "Image", "image-to-image": "Image edit", "text-to-speech": "Voice", "text-to-audio": "Music/SFX",
         "automatic-speech-recognition": "Voice QA", "image-text-to-text": "Visual QA", "image-to-text": "Visual QA",
         "image-to-video": "AI motion", "text-to-video": "AI motion", "lora": "Style add-on", "checkpoint": "Image"}


def why(task, caps=()):
    if "vision" in caps:
        return "Script writer · Visual QA"
    return SHORT.get(task)


@app.get("/api/models/recommended")
def recommended(t: str = ""):
    check(t)
    return RECOMMENDED


async def search_ollama(c, q, kind, sort):
    if kind not in ("All", "LLM", "Vision"):
        return []
    r = await c.get("https://ollama.com/search", params={"q": q, "o": "newest" if sort == "lastModified" else "popular"})
    r.raise_for_status()
    out = []
    for blk in r.text.split('href="/library/')[1:31]:
        b = _re.sub(r"<svg.*?</svg>", "", blk, flags=_re.S)
        name = b.split('"', 1)[0]
        caps = _re.findall(r"rounded-md bg-indigo-50[^>]*>([^<]+)<", blk)
        desc = (_re.search(r"<p[^>]*>(.*?)</p>", b, _re.S) or [None, ""])[1].strip()
        dl = int((_re.search(r'title="([\d,]+) downloads"', b) or [None, "0"])[1].replace(",", ""))
        sizes = [x for x in _re.findall(r">\s*([\d.]+[bm])\s*<", b)]
        if kind == "Vision" and "vision" not in caps:
            continue
        est = [float(x[:-1]) * (0.6 if x.endswith("b") else 0.0006) for x in sizes]
        out.append({"id": name, "source": "Ollama", "url": f"https://ollama.com/library/{name}", "task": "llm",
                    "downloads": dl, "likes": 0, "license": "see model page", "commercial": False, "library": ", ".join(caps),
                    "gguf": True, "mlx": False, "params": " / ".join(sizes), "desc": desc,
                    "size": (f"~{min(est):.1f}–{max(est):.1f} GB (Q4)" if len(est) > 1 else f"~{est[0]:.1f} GB (Q4)") if est else "?",
                    "size_gb": round(min(est), 1) if est else None, "why": why("llm", caps)})
    return out


def fits(m, ram=16):
    g = m.get("size_gb")
    if not g:
        return "?"
    return "good" if g * 1.3 < ram * 0.6 else "slow" if g * 1.3 < ram * 0.9 else "gpu"


@app.get("/api/models/search")
async def search(q: str = "", kind: str = "All", sort: str = "trendingScore", source: str = "All", t: str = ""):
    check(t)
    jobs = {"Hugging Face": search_hf, "Ollama": search_ollama, "Civitai": search_civitai}
    use = [k for k in jobs if source in ("All", k)]
    out, errors = [], []
    async with httpx.AsyncClient(timeout=25, follow_redirects=True) as c:
        res = await asyncio.gather(*[jobs[k](c, q, kind, sort) for k in use], return_exceptions=True)
    for k, r in zip(use, res):
        if isinstance(r, Exception):
            errors.append(f"{k}: unreachable (blocked by proxy/firewall?)")
        else:
            out += r
    rec = {r["id"].lower(): r for r in RECOMMENDED}
    keep = []
    for m in out:
        m["fits"] = fits(m)
        m["why"] = m.get("why") or why(m.get("task"))
        r = rec.get(m["id"].lower())
        if r:
            m["pick"], m["note"] = r["pick"], r["for_us"]
        if m["why"] or r:          # hide models the pipeline can't use (classification, embeddings, …)
            keep.append(m)
    out = sorted(keep, key=lambda m: {"use": 0, "upgrade": 1}.get(m.get("pick"), 2))
    return {"models": out, "errors": errors}


@app.get("/api/models/local")
def local(t: str = ""):
    check(t)
    found = []
    hf = Path("/data/models/huggingface/hub")
    if hf.exists():
        for d in hf.glob("models--*"):
            size = sum(f.stat().st_size for f in d.rglob("*") if f.is_file() and not f.is_symlink())
            found.append({"id": d.name[8:].replace("--", "/"), "source": "Hugging Face cache", "size_gb": round(size / 2**30, 2)})
    try:
        for m in httpx.get(f"{OLLAMA}/api/tags", timeout=3).json().get("models", []):
            found.append({"id": m["name"], "source": "Ollama", "size_gb": round(m.get("size", 0) / 2**30, 2)})
    except Exception:
        pass
    return found


@app.websocket("/term")
async def term(sock: WebSocket, t: str = ""):
    if t != TOKEN:
        return await sock.close()
    await sock.accept()
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(ROOT); os.environ["TERM"] = "xterm-256color"
        os.execvp("/bin/bash", ["/bin/bash", "-l"])
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    loop.add_reader(fd, lambda: q.put_nowait(os.read(fd, 65536)))

    async def pump():
        while True:
            data = await q.get()
            await sock.send_bytes(data)
    task = asyncio.create_task(pump())
    try:
        while True:
            msg = await sock.receive_text()
            if msg.startswith("\x00resize:"):
                c, r = map(int, msg[8:].split("x"))
                fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", r, c, 0, 0))
            else:
                os.write(fd, msg.encode())
    except (WebSocketDisconnect, OSError):
        pass
    finally:
        task.cancel(); loop.remove_reader(fd)
        try:
            os.kill(pid, 9); os.close(fd)
        except OSError:
            pass
