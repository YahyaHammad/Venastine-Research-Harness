# Privacy — Venastine Research Harness

**No telemetry. No analytics. No tracking.**

This harness runs entirely on your machine, from a checkout or from an npm install. It does not phone home, does not collect usage data, and needs no hosted backend. The optional hosted demo, which is a server, is described in its own section below.

## What is stored locally

State lives in files, in one of two places depending on how you installed it — and in whatever paths you configure via environment variables, which override both:

* **From a clone**, everything is relative to the directory you run in, as the table below describes.
* **From npm**, the launcher points `app.db` and the log at `~/.config/venastine/` instead, so threads and memories follow you between directories rather than each folder keeping a separate silo. Research artifacts still land in `./output` beside the work that produced them, and an existing `./app.db` in the current directory always wins. `venastine --venastine-doctor` prints the resolved path for every row below.

| File / directory | What it holds | Created when |
|---|---|---|
| `app.db` (`APP_DB_PATH`) — `~/.config/venastine/app.db` on an npm install | SQLite: `MessageLog`, `ConversationThread`, `CompactionCheckpoint`, `ThreadSummary`, `UserMemory` (`storage.py`) and `PipelineRunRecord` (`core/reasoning/pipeline_storage.py`) — every chat turn, every research pass, and any `remember` memories. Since ROADMAP_v3 §81 it also holds a full copy of every image `view_image` attached, base64 in `MessageLog.images`, kept for as long as its thread is. It is a copy, not a reference to the file, so deleting the image from your workspace does not remove it from here. Since §83 a ChatGPT plan turn also keeps the model's encrypted reasoning and its summary, which go back only to the model that wrote them. Since §126 a turn that failed because a provider answered with no reply keeps, in its failure record (`MessageLog.error`), up to 300 characters of what that answer's body said, redacted as every diagnostic is | First run creates it |
| `logs/app.log` (`AGENT_LOG_FILE`, 1 MB × 3 rotated) — under `~/.config/venastine/logs/` on an npm install | **INFO and above** by default (`AGENT_LOG_LEVEL` overrides), including provider/HTTP traces. Redacted via `safety/policy_enforcement.redact_diagnostic_text` -- the same vocabulary as tool output, which between 2026-08-23 and batch 144 it measurably was not: the log applied the seven vendor-token patterns and not the three credential SHAPES, so a password in a URL's userinfo reached this file in cleartext while the identical string was redacted on its way to the model. May still contain query text. Created **0600** since batch 144; it took the process umask (0644 at the common default) before that, and an app.log created by an older build keeps its mode until rotation ages it out | Every run appends |
| `output/<run_id>/` (`AGENT_OUTPUT_DIR`) | Per-run artifacts: `report.md`, `report.pdf` (if `weasyprint`; rendered with nothing fetched, not even a `file:` URL the report names, since §129), `00_plan.md` … `07_review.json` (`01_annotated_draft.md` among them), `claim_graph.html` (the claims, what each rests on and the sources they cite, drawn as one self-contained page that fetches nothing), `report_synthesis.md` (under `report_style: draft-first`), `trace.md`; `wanted_sources.json` (the sources the run could not read: URLs, why, the claim ids citing them, the questions it asked and your typed answers, and each supplied file's name and sha256); `supplied/`, the files you put there for the run, kept as you left them -- the harness reads a redacted copy into memory and `sources/` | Every ` --mode research` run |
| `output/<run_id>/sources/` | **Since §45: the text of every page a run retrieved**, one `<sha256>.txt` per document, plus an `index.json` of urls, tools, timestamps, hashes and lengths. This is what makes a similarity score checkable rather than something you take on trust. Everything written here has been through the same redaction tool output gets — and since ROADMAP_v3 §52 that is true of a PAGED document too, which it measurably was not between §51 and §52: `fetch_url` cut a page out of the body before the redactor saw it, so a credential straddling a page boundary matched nothing in either page and the corpus rejoined the halves into this directory. Files written by a run from that window are on disk as they were written. Set `persist_source_text: false` in `config.yaml` to keep the index and drop the text | Every research run that fetched anything |
| `~/.config/venastine/pipeline_models.json` | The `/critic`, `/embedder` and `/submodel` model choices — provider and model name only, no keys | You run one of those commands |
| `~/.config/venastine/providers.db` | Your LLM provider keys, each sealed with AES-256-GCM under a data key your OS keystore holds (or a passphrase wraps where there is none); the URLs and flags beside them are not encrypted. Never sent anywhere except each key, to its own provider, on each request (ROADMAP_v3 §124) | `/connect` and `/providers`; an old `providers.json` is moved in at launch |
| `providers.json` (only when `AGENT_PROVIDERS_FILE` names it) & `.env` (`AGENT_ENV_FILE`) | Your local secrets in plaintext: LLM provider keys in the named `providers.json`, and in `.env` the API keys a future tool will need. No shipped tool reads `.env` yet; the one name read from it is `OPENALEX_API_KEY`, by the scholarly lookup while `scholar_lookup` is on (see OpenAlex below), so any other key put there is stored for nothing until a tool needs it. Gitignored, `export-ignore`d, and excluded from the npm tarball by the `files` allowlist; never sent except as described below | You create via `cp *.example` |
| `chatgpt_auth.json` (beside the provider entries: `~/.config/venastine`, or the named `providers.json`'s folder) | The ChatGPT plan's sign-in (§83): a host id made once per install, the client id OpenAI registered for it, your ChatGPT account's id, and the current access and refresh tokens. 0600, gitignored, `export-ignore`d, kept out of the npm tarball and any deploy bundle. Sent only to auth.openai.com, to refresh or revoke it, and to api.openai.com as the bearer of each plan request, every one sent with `store: false` | `/connect chatgpt`; `/disconnect chatgpt` revokes and deletes the tokens, and `--forget` the registration too |
| `~/.config/venastine/providers.json` | No longer read in place: since ROADMAP_v3 §124 a launch moves it into the encrypted store and deletes it | — |
| `~/.config/venastine/runtime/<version>-<hash>/` | The Python virtual environment an npm install builds on first run, after asking. Holds the pinned dependencies, no data of yours | First `venastine` run, with your consent |
| `~/.config/venastine/settings.json` & `~/.config/venastine/mcp.json` | Your user-tier settings/MCP servers | On first trust / settings save |
| `~/.config/venastine/trusted_projects.json` | Workspace trust store (path + content hash) | After you answer the trust prompt |
| `<project>/.venastine/` | Project-tier config — `settings.json`, `mcp.json`, plus any project `agents/` and `skills/`. Loaded only after you trust the workspace (`core/workspace_trust.py`) | You create it, or `/init` does |
| `<project>/AGENTS.md` | The project's hub document, injected into the system prompt of any agent that opts in. An ordinary committed file, but it is inside the same trust boundary as `.venastine/` and a change to it re-triggers the trust prompt | You write it, or `/init` does |

Everything above is **local-only** by default, and three separate mechanisms keep it out of the three ways this project is distributed: `.gitignore` for `git push`, `.gitattributes` `export-ignore` for `git archive` and "Download ZIP", and the `files` allowlist in `package.json` for the npm tarball. `app.db`, `logs/`, `output/`, `providers.json` and `.env` are excluded by all three, and since batch 144 so is the `*.tmp` a failed atomic write can leave beside any of them -- which was excluded by one of the three, and only because `package.json`'s `files` is an allowlist that happened not to name it. The three channels read one list, `package.json`'s `neverDistribute` (batch 140).

## What leaves your machine

Only explicit external calls you configured or the model chose:

* **LLM provider** — the prompt + tool results are sent to the provider named in `providers.json` (e.g. `ANTHROPIC`, `OPENAI`, your OpenAI-compatible endpoint at `API_URL`). No other party sees them from this harness.
* **Tool fetches** — `web_search` (via `ddgs` → DuckDuckGo/Brave/etc.), `fetch_url` (direct HTTP GET), `arxiv_search`, and any **MCP server** you listed in `mcp.json` (stdio `command` or http `url`/`headers`). Each is a real HTTP/process call; the target site/server sees the request.
* **Embedder** — if you set one with `/embedder`, each claim's text and windows of the pages a run fetched are sent to that provider to be turned into vectors. It is a second provider seeing your research content, which is why choosing it is a command rather than a `settings.json` key a cloned repository could set. With no embedder configured, nothing is sent and every run says so in its trace.
* **OpenAlex** (`api.openalex.org`) — **off by default**. When `SCHOLAR_LOOKUP` is on, the DOI or arXiv id of each cited paper is looked up to score its venue, citation standing and authors. What leaves is the identifier and the shape of the cohort query — never your claim text, never your query. No contact address is sent unless you set `SCHOLAR_MAILTO` yourself; the harness never derives one from your git config or environment. If you set `OPENALEX_API_KEY` (in the environment or `.env`), it is sent as an `Authorization` header, never in a URL, and only when `scholar_api_url` is `https://api.openalex.org`; a redirect to another host does not carry it (ROADMAP_v3 §107). A failed lookup's line in the run's trace names the status and the path, never the query string, so the contact address does not reach the trace either. This is the one call made outside the tool layer, so it does not appear in `granted_calls.json`.
* Nothing else. There is no crash reporter, no update check, no hosted proxy.

Fetched content is subject to its origin's terms (including `robots.txt` / ToS). See the grounding note in `README.md` — do not republish `report.md`/`report.pdf` with large verbatim excerpts without rights.

## Retention and deletion

No automatic expiry — a thread lives until you delete it.

* **Wipe everything (clone):** `rm app.db` + `rm -rf output/` + `rm logs/app.log*` — next run recreates an empty DB.
  On Windows PowerShell: `Remove-Item app.db, logs/app.log* ; Remove-Item -Recurse -Force output/`
* **Wipe everything (npm install):** `rm -rf ~/.config/venastine/app.db ~/.config/venastine/logs/` plus any `output/` directories in the folders you worked in.
  On Windows PowerShell: `Remove-Item -Recurse -Force "$HOME/.config/venastine/app.db", "$HOME/.config/venastine/logs"`
  To remove the Python environment as well: `venastine --venastine-reinstall` deletes it, or `rm -rf ~/.config/venastine/runtime/`. Uninstalling the package (`npm rm -g @yahyahammad/venastine`) does **not** remove anything under `~/.config/venastine/` — that is your data and config, and it is left for you to delete.
* **One thread:** there is no single-thread delete command; wiping the DB is the intended granularity (threads are cheap and local).
* **Durable memories:** `python main.py --memories` to list, `python main.py --forget <id>` to delete one by id (never by substring, by design).
* **Tool keys:** delete `.env` (or the file `AGENT_ENV_FILE` names). No shipped tool reads it yet; the scholarly lookup reads `OPENALEX_API_KEY` from it and runs keyless without it, so nothing else is lost.
* **Settings/trust:** delete `~/.config/venastine/settings.json` or `trusted_projects.json` entries directly. The same folder holds `ui_preferences.json`, `model_windows.json` and `pipeline_models.json` — remembered UI and model choices, no keys and no content.
* **Fetched page text only:** `rm -rf output/*/sources/` removes the retrieved text while leaving each run's report, claims and scores in place. The scores stay, but nothing can re-derive them afterwards.

## The hosted demo (ROADMAP_v3 §79)

Everything above describes the harness on your machine. The hosted demo -- a Hugging Face Space or ModelScope Studio running the same harness, its terminal drawn in your browser -- is a server, and it changes three things.

* **Your session runs on the server.** Each browser tab gets its own harness process and session directory, deleted when the tab closes (or, if the server was stopped abruptly, when it next starts), and a tab left idle for 20 minutes is ended; nothing you type, and nothing the model answers, outlives the session in a shared demo. The platform that hosts it (Hugging Face, or ModelScope on Alibaba Cloud) carries the connection and can see what crosses it, as any host can.
* **A sign-in's key is held in that process's memory only**, never written, and dropped when the session ends. You can revoke it at any time at https://huggingface.co/settings/connected-applications, https://openrouter.ai/keys, https://www.modelscope.ai/my/settings/apps or https://www.modelscope.cn/my/settings/apps. A shared demo takes no pasted key (§79 HD12); a private copy of your own does, and keeps what you give it in that copy until it restarts.
* **A ModelScope sign-in passes through the bridge**, the one part of the deployment that holds the app's secret (§79 HD13): it trades the code ModelScope sends back for the token, hands the token to your session, and keeps neither. ModelScope records that you approved this app -- on the ModelScope Studio, the one ModelScope created for that Studio. The page ModelScope returns you to shows a one-time code to paste into your terminal; the address it arrives at carries ModelScope's own code, which is of no use without the app's secret. A sign-in on modelscope.cn, ModelScope's site in China and a separate account, works the same way through that site's own app, and its token and your requests then go to modelscope.cn.
* **The code it runs is a commit of `main` that passed every CI check**, named in the page's footer (`build` and the commit). The Space is redeployed automatically once every check on a new commit has passed, and the Studio by hand with the same checks; whoever can merge to `main` decides what runs beside your sign-in (§79 HD9). The deploy itself holds a token for the Space and nothing of yours.
* **Gradio's analytics are off.** The page is served by Gradio, which by default reports each start to huggingface.co and api.gradio.app; the demo sets `GRADIO_ANALYTICS_ENABLED=False` unless its operator turns them back on, and with it off none of those calls was made (measured 2026-10-22). ModelScope also mounts persistent storage into every Studio (`/mnt/workspace`, and `/tmp/gradio`); no session writes to either.

## If you publish a report

`output/<run_id>/report.md` may quote third-party pages. Before publishing, verify you have the right to share those excerpts (fair-use / citation) and redact any private data that entered via a tool result or a prompted memory.

## Questions

Open an issue at https://github.com/YahyaHammad/Venastine-Research-Harness/issues.

---
*This project is self-hosted. There is no data controller beyond you. If you fork and add hosted telemetry, you become responsible for disclosing it.*
