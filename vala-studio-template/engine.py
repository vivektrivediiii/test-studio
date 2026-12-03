"""Engine skeleton: Manager (agent 0) runs QA-gated stages. Agents are stubs that
return sample output until real models are plugged in (see PROMPT file)."""
import asyncio, json, time
from pathlib import Path

EPISODES = Path("/data/episodes")
STAGES = ["Idea", "Script", "Storyboard", "Characters", "Voice", "Animation", "Final QA"]

SAMPLE_IDEAS = [
    {"title": "लड्डू चोर", "en": "Laddoo Chor", "premise": "Mummy starts papa's diet; Gudiya hides laddoos for him… then reveals the spot."},
    {"title": "रिमोट युद्ध", "en": "Remote Yuddh", "premise": "Cricket vs serial: Gudiya negotiates peace, and wins the remote herself."},
    {"title": "पापा का अलार्म", "en": "Papa ka Alarm", "premise": "Papa snoozes 6 alarms; Gudiya's wake-up plan goes hilariously wrong."},
]
SAMPLE_SCRIPT = [
    ["Pinky", "आज से पापा की डाइट शुरू! कोई मिठाई नहीं।", "strict", 3.8],
    ["Pappu", "अरे… एक लड्डू भी नहीं?", "sad", 2.6],
    ["Gudiya", "पापा, मैंने आपके लिए लड्डू छुपा के रखा है…", "whisper", 4.2],
    ["Pappu", "मेरी प्यारी बेटी! तू ही मेरी सबसे अच्छी दोस्त है।", "happy", 4.4],
    ["Pinky", "अच्छा? कहाँ छुपाया है?", "suspicious", 2.8],
    ["Gudiya", "पापा के तकिए के नीचे… जहाँ पापा चॉकलेट छुपाते हैं!", "proud", 4.9],
    ["Pappu", "गुड़िया!!!", "shocked", 2.1],
    ["Pinky", "चलो जी… डाइट डबल!", "smug", 4.6],
]


class Episode:
    def __init__(self, eid, idea_text, gates, broadcast, brief=None):
        self.id, self.idea_text, self.gates, self.send = eid, idea_text, set(gates), broadcast
        self.dir = EPISODES / f"{eid:03d}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.state = {"id": eid, "status": "running", "stage": -1, "progress": 0,
                      "stages": [{"name": n, "status": "waiting", "score": None, "retries": 0, "pct": 0} for n in STAGES],
                      "outputs": {}, "started": time.strftime("%H:%M")}
        self.paused = asyncio.Event(); self.paused.set()
        self.approved = asyncio.Event()
        self.cancelled = False
        self.goto = None
        self.brief = brief

    async def log(self, msg, level="info"):
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        with open(self.dir / "manager.log", "a") as f:
            f.write(line + "\n")
        await self.send({"type": "log", "level": level, "line": line})

    async def push(self):
        done = sum(s["pct"] for s in self.state["stages"])
        self.state["progress"] = round(done / len(STAGES))
        (self.dir / "state.json").write_text(json.dumps(self.state, ensure_ascii=False, indent=1))
        await self.send({"type": "state", "episode": self.state})

    # ---- stub agents: replace with real model calls ----
    async def agent(self, i):
        name = STAGES[i]
        for p in range(0, 101, 20):
            await self.paused.wait()
            if self.cancelled:
                raise asyncio.CancelledError
            self.state["stages"][i]["pct"] = p
            await self.push()
            await asyncio.sleep(0.4)
        o = self.state["outputs"]
        if name == "Idea" and self.brief:
            o["ideas"] = [{"title": self.brief["title"], "en": self.brief.get("title_en", ""), "premise": self.brief["premise"]}]
            o["picked"] = 0; self.state["title"] = self.brief["title"]
        elif name == "Script" and self.brief and self.brief.get("script"):
            o["script"] = self.brief["script"]
        elif name == "Storyboard" and self.brief and self.brief.get("shots"):
            o["shots"] = self.brief["shots"]
        elif name in ("Idea", "Script", "Storyboard") and o.get({"Idea": "ideas", "Script": "script", "Storyboard": "shots"}[name]):
            pass  # keep user/Claude-edited output
        elif name == "Idea":
            ideas = SAMPLE_IDEAS
            if self.idea_text:
                ideas = [{"title": self.idea_text[:40], "en": "Your idea", "premise": self.idea_text}] + ideas[:2]
            self.state["outputs"]["ideas"] = ideas
            self.state["outputs"]["picked"] = 0
            self.state["title"] = ideas[0]["title"]
        elif name == "Script":
            self.state["outputs"]["script"] = SAMPLE_SCRIPT
        elif name == "Storyboard":
            self.state["outputs"]["shots"] = ["Wide · kitchen", "Close · Pappu", "Close · Gudiya", "Wide · bedroom", "Close · Pappu"]

    async def qa(self, i):
        return True, 8.5, "stub QA pass (real checks run once models are installed)"

    async def run(self, start=0):
        await self.log(f"Manager  episode #{self.id} {'started' if not start else 're-running from ' + STAGES[start]}", "accent")
        i = start
        self.state["status"] = "running"
        for s in self.state["stages"][start:]:
            s.update(status="waiting", pct=0, score=None)
        try:
            while i < len(STAGES):
                st = self.state["stages"][i]
                self.state["stage"], st["status"] = i, "running"
                await self.log(f"Manager  -> {STAGES[i]}")
                await self.agent(i)
                ok, score, why = await self.qa(i)
                st.update(status="done" if ok else "failed", score=score, pct=100)
                await self.log(f"QA:{STAGES[i]}  {'PASS' if ok else 'FAIL'} {score} · {why}", "ok" if ok else "warn")
                await self.push()
                if STAGES[i] in self.gates:
                    self.state["status"] = "awaiting approval"
                    await self.push()
                    await self.log(f"Manager  waiting for your approval ({STAGES[i]})", "warn")
                    self.approved.clear()
                    await self.approved.wait()
                    self.state["status"] = "running"
                    await self.log(f"Manager  {STAGES[i]} approved")
                if self.goto is not None:
                    i, self.goto = self.goto, None
                    for s in self.state["stages"][i:]:
                        s.update(status="waiting", pct=0, score=None)
                    continue
                i += 1
            self.state["status"] = "ready"
            await self.log(f"Manager  ✅ episode #{self.id} READY (stub, no video yet)", "accent")
        except asyncio.CancelledError:
            self.state["status"] = "cancelled"
            await self.log(f"Manager  episode #{self.id} cancelled", "warn")
        await self.push()
