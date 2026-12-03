# CLAUDE.md: instructions for Claude working in this project

Read `README.md` (what exists, where things are) and `PROMPT.md` (full design + build plan) before changing anything.

## Hard rules (from the owner)
- **Everything runs in Docker.** Don't install tools on the Mac or run the app natively. (Accepted tradeoff: no Apple GPU.)
- **Stay isolated.** Only touch this folder, the `vala-studio` image and the `studio-data` volume. Never modify
  other projects, other containers/images, system settings, keychain or certificates. Ask before anything outside.
- **Official / certified sources only** (Docker Official Images, verified publishers, original model authors). Pin versions.
- **Never delete the `studio-data` volume** (series, episodes, Claude login) unless the owner explicitly asks.
- **No video starts automatically.** Engine start = open the Studio and wait.
- **Localhost + token only**; Claude in the Studio is text-only (`--tools ""`), except the Trends strategist which may use only `WebSearch,WebFetch` (read-only web).
- Don't build new features until the owner says **"create"**; discuss first. Keep answers short (owner prefers minimal tokens).
- Professional UI only: follow `static/style.css` tokens, line icons, no emojis, no gradients on text.
- Report honestly: say what was tested and what wasn't.

## Working here
- Claude login: preferred = host token (`claude setup-token` → `./studio set-claude`, stored in `.claude-token`, chmod 600). Never print, commit, zip or copy that file.
- Rebuild/restart after code changes: `./studio start` (new token link each time; volume kept).
- Logs: `./studio logs` · Stop: `./studio stop`.
- Get the current token: `docker compose exec -T studio printenv STUDIO_TOKEN`.
- Quick API test: `curl "http://127.0.0.1:7860/api/dashboard?t=$TOKEN"`.
- Screenshot check (optional): headless Chrome `--screenshot` on `http://127.0.0.1:7860/?t=$TOKEN#models`.
- Python edits: check syntax before restarting (`python3 -c "import ast;ast.parse(open('server.py').read())"`).
- Network: behind a TLS-intercepting proxy (e.g. Zscaler) downloads fail; ask the owner to turn it off.
  Never install proxy certificates.

## Current state
Studio, Manager, series, Claude story/fix, model catalogue: built. Agents 1–7 and QA: placeholders (sample data).
Next: `PROMPT.md` §5 step 2.
