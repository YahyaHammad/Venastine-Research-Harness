# Roadmap v3 — Everything after §48

**Purpose of this document:** the specification and locked decision record for work begun after
`ROADMAP_v2.md` §48. It opens with §49, the shell-sessions work: background and monitor sessions that
outlive a turn and wake the agent, interactive sessions, a second container runtime, WSL and SSH
backends, and harness-held secrets.

**The title was narrower than the document for two sections before it was widened** (batch 122).
It read "Command execution: sessions, runtimes and backends", which §49 and §50 are and §51 and
§52 are not -- those are network-tool paging and redaction ordering. §53-§59 are further still:
a network budget, the prompt box, the transcript, the shell classifier, model selection, the system
prompt and two TUI affordances. The alternative was a fourth document, and it was declined for
SS21's own reason in reverse: a `§N` already names one section across three documents, and a fourth
buys nothing a reader of the index does not already get. v3 is "after §48", and the title says so.

**Why a third document rather than §49 in `ROADMAP_v2.md`** (owner decision, SS21). The owner judged
that appending to v2 after its long run would read as more of the same revision, which this is not.
**Section numbering continues at §49**, so a `§N` names one section across all three documents and every
existing `ROADMAP_v2 §N` citation keeps its single meaning. Decision ids stay globally unique for the same
reason: `tests/test_docs_consistency.py` reads this file as part of the record beside `ROADMAP.md` and
`ROADMAP_v2.md`.

**Relationship to the other roadmaps:** `ROADMAP.md` (§1–§12) and `ROADMAP_v2.md` (§13–§48) are fully
built. Conventions are unchanged: decisions are locked and not re-litigated without cause, a built section's
decision record is append-only, and a deviation is recorded as an owner decision in `DEVLOG.md`.

**Section numbers below are stable** — other documents cross-reference them by number.

---

## Index

- **§49. Shell sessions, the container runtime, and where a command can run** — **(COMPLETE: slice 0, Podman, BUILT in batch 93; slice 1 COMPLETE -- its foundations in batch 94, its five tools, the sleeping subagent and the CLI wait loop in batch 95, the TUI's behaviour half in batch 97 and its display half in batch 98; slice 2, interactive sessions, BUILT in batch 100; slice 3, WSL, BUILT in batch 101; slice 4, SSH, BUILT in batch 102; slice 5a, the secret store, BUILT in batch 103; slice 5b, sudo, BUILT in batch 104)** (the shell was one-shot and blocking, so a test suite could not outlive a turn and nothing could wake the agent; a machine with Podman and no working Docker had no sandbox at all)
- **§50. Declared network for a shell command** — **(BUILT in batch 99)** (the network detector reads command TEXT against a fourteen-word list, so a command it cannot see is auto-approved into `--network none` and fails with no way for the user to have allowed it)
- **§51. Paging for network tool results** — **(BUILT in batch 105)** (`fetch_url` and `arxiv_search` truncate with no offset, so the agent cannot reach past the first page without shelling out to a raw HTTP request)
- **§52. Redact before the cut, and a bound on the held body** — **(BUILT in batch 106)** (§51 cut the page out of the body before the redactor saw it, so a credential straddling character 5,000 reached the corpus whole; and the body it began holding was unredacted, in a cache whose entry count nothing bounded)
- **§53. A rolling bound on what the harness pulls and pushes** — **(BUILT in batch 239)** (nothing anywhere counts a byte over the wire, so a user on a metered connection has no ceiling and a tool that fetches something enormous is bounded only by one tool's own per-request cap)
- **§54. `@` names a file, and the tree is read once** — **(BUILT in batch 204)** (project paths and folders complete in the existing panel; names guide the agent to read, without loading contents)
- **§55. The whole command, and what it printed** — **(BUILT in batch 125)** (a shell call shows a 140-character digest and its output is never rendered at all, so what the agent ran and what came back are both off screen)
- **§56. A decision model as the shell classifier** — **(BUILT in batch 248)** (the gate decides from a word list and a token scan, so every judgement it cannot express as a rule costs an approval prompt, and the rules cannot be tuned per user. The opt-in `classified` mode now asks a decision model -- TypeSafe's Jev, an Ollama decision model, or any OpenAI-compatible model -- about a single command that runs in the container and that `tiered` would ask about, and runs it unasked only inside every threshold; ROADMAP_v2 §28's two limits hold; JV11-JV20)
- **§57. One model for the subagents** — **(BUILT in batch 235)** (an agent definition can pin a model and nothing can set one for the subagents as a class, so a cheap child runs on the parent's expensive model)
- **§58. Who the agent is when you ask it** — **(BUILT in batch 203)** (a short harness identity composed at turn time for ordinary chat, active agents and spawned subagents, naming their effective model/provider; internal compaction, review and research prompts stay task-specific; PR1–PR6)
- **§59. Pick it instead of typing it** — **(BUILT in batch 238)** (removing a memory means reading a uuid out of the transcript and typing it back, one at a time; switching agent means typing an exact name)
- **§60. The Unified Harness Protocol** — **(NOT BUILT: requested batch 123, specified in slices, not designed)**
- **§62. The field that hid an agent instead of refusing it** — **(BUILT in batch 137)** (`spawnable` was an advertisement, so a spawn of a non-spawnable agent was refused by nothing: the catalog said absent and the tool said yes, and silence at the stranger tiers bought invisibility rather than unreachability)
- **§96. The container's `/workspace`, read by the file tools** - **(BUILT in batch 263)** (the shell runs in a container that mounts the workspace at `/workspace`, so the paths the model saw there were spelled from it, while `read`, `write`, `edit` and `view_image` run on the host, where that path is not the workspace: each such call asked to leave the workspace and then failed. `resolve_path` now maps the container's spelling onto the workspace while a tool that starts commands is enabled, and every other outside path still asks; CW1-CW3)
- **§97. Usage figures: the rate's clock, thoughts, k/M/B and `/usage`** - **(BUILT in batch 264; UF6-UF9 in batch 279)** (the completion line divided the output count by the whole turn, tools and the wait on background sessions included, and kept only the last wake turn's count; Google's output left out the thoughts; `billed` read in thousands past a million; and no cache count was read. The rate now divides by generating time while `took` stays the turn's time, thoughts count as output, the usage line writes k, M and B, and `/usage` shows four provider-reported rows for this thread in both shells, with input the whole prompt on every branch. Batch 279: `/usage` also counts what the thread started -- its subagents at any depth, the research passes of a `/research` run started from it, and the harness's own runs for it -- in a section per source and a block per (provider, model); UF1-UF9)
- **§98. A failed research run, resumed where it stopped** - **(BUILT in batch 269)** (a run that failed or was abandoned could only be started again from Pass 0: the owner's failed after 4h53m in Pass 3a on an answer that was a complete array followed by a stray closing fence. Each stage now ends with a resume point, a pass's thread is recorded as it opens, and `/research --resume` or `--resume` skips every completed stage and continues the failed pass in its own thread -- its stored answer checked again with no model call, or the request it died on resent -- with the corpus rebuilt from the stored tool results, and the parser takes a fence at either end; RS1-RS9)
- **§99. A pass being corrected is seen while it runs** - **(BUILT in batch 270)** (a JSON pass's corrective retry, and a prose pass's no-text one, reached the model through `continue_conversation`, which drains its own loop: the owner's resumed Pass 6b spent 25 minutes and 14 model calls correcting one answer with its tool count frozen and its row gone from the panel, and looked hung. A retry now goes through the pass's own entry point, so its tool calls, its row and its character total show as the attempt's do, its reason is saved and shown the moment the parse fails, and its fetched pages reach the corpus; SR1-SR6)
- **§100. A subagent that runs while its parent works** - **(BUILT in batch 271)** (a spawn blocked its parent until the child answered, and NA9's parallelism existed only within one reply, so the main agent could not delegate and keep working; SS10 had deferred background subagents since §49. `spawn_subagent` takes `background: true`, which returns at once and runs the child as a session of kind `subagent` (ids `a1`, `a2`, ...) that shares the session cap, the post-turn wait, kill and quit, and wakes the parent with its answer; it asks for approval as a blocking child does, escape leaves it running, the CLI's reader gives a question the terminal, and `shell_sessions`, `shell_output` and `shell_kill` ship on; BG1-BG10)
- **§101. Flags a full-screen launch dropped: `--effort`, `--thread` and `--ref` under `--tui`** - **(BUILT in batch 277; LF5 in batch 278)** (`run_tui()` received the provider and model and nothing else, so `--tui --effort low` ran at the shipped `high` with `high` in the sidebar, the `--thread` a `/config` restart writes was ignored by the TUI it relaunched, and `--ref` attached nothing. All three reach the TUI now: the flag's effort outranks `tui.effort`, the thread opens at mount through `switch_to_thread`, the references attach through `/ref`'s writer and a restart does not attach them twice; and a census read from the parser gives every flag one answer under `--tui`. Batch 278 refuses `--tui` with a data command such as `--memories`, which ran while `--tui` went unused, and names the slash command; LF1-LF5)
- **§102. A model call that never answers is reported before half an hour has passed** - **(BUILT in batch 284)** (a stalled OpenAI-compatible or Anthropic endpoint took fifteen requests a turn, because the SDKs' two retries sat inside each of the harness's three attempts and inside the lookups before them, all at the call's 600 s, so the first warning came an hour in and the failure after two and a half; google-genai had no timeout at all; and a stop pressed while a call was silent still sent every remaining attempt and ended the turn failed. The SDKs retry nothing now, the harness reads the two headers they read, every provider waits `model_call_read_timeout_s` (600) for each byte and a lookup 30 s, a stop is never retried past, and a waiting chat turn says `waiting 4m12s` in both shells; MW1-MW4)
- **§103. A reader who scrolls up stays where they scrolled, and the transcript can be selected** - **(BUILT in batch 281)** (every write scrolled the transcript to the bottom, because `RichLog.auto_scroll` follows every write: a reader at row 5 was at the bottom again after five streamed rows, and the run and session viewers, which repaint whole, did the same on every new entry. A drag selected nothing, because `RichLog` implements none of the selection the pinned textual's screen supports. A transcript now follows only while its reader is at the bottom, follows again there or on any submit, and counts in its border what arrived below them; all four panes keep a scrolled-up reader's place through a repaint; and a drag selects the rows as drawn, copied with ctrl+c; SV1-SV4)
- **§104. A reply the output ceiling cut is reported, not corrected** - **(OC1, OC4, OC5, OC6 and OC7 BUILT in batch 289; OC2 and OC3 stay proposals in `ROADMAP_v3_researcher_feedback.md`, after §106)** (a reply the provider's output ceiling ended reached the loop as `complete`, because only two branches read the signal and only for tool arguments, so a cut Pass 2 was asked for the same JSON at the same size twice more: three requests and a parse failure, measured, and a Pass 1 that spent the ceiling thinking was six. It is `max_tokens` now, from one field mapped in all four branches; a JSON answer it cut is used if it parses and otherwise fails naming the ceiling, an Anthropic call it cut does not run, and a resume asks once for the whole answer)
- **§105. A claim that ran out of rounds keeps the tier it earned** - **(BUILT in batch 280)** (D2 overwrote the tier of every claim that ran out of revision rounds with UNVERIFIED, so a partly grounded claim scoring 0.45 (LOW) was published as one nothing supports beside a breakdown still saying 0.45. D2 keeps the tier 6b scored and records `loop_exhausted`; a flagged claim names its largest deduction; an exhausted claim publishes the revision 6b scored with what it was first stated as beside it; and every shell's report ends with a code-rendered "Where the evidence is thin" section, built after the review; XR1-XR4)
- **§107. OpenAlex with a key and a backoff** - **(OA1, OA3, OA4 and OA5 BUILT in batch 288; OA2 stays a proposal in `ROADMAP_v3_researcher_feedback.md`)** (one cited DOI OpenAlex has no record of cost three requests and turned the scholarly lookup off for the rest of the run, because every failure was retried twice in the same instant and then believed; a rate limit met the same, a spent daily budget was tried twice more, and no key could be set. Each answer now has its rule: a 404 is no record, asked once; a pace waits its Retry-After; weather backs off from `scholar_retry_base_delay_s`; a 401, a 403 or a spent budget ends the lookups, the budget with one line naming 00:00 UTC; and `OPENALEX_API_KEY` goes in a header, to api.openalex.org only)
- **§108. A research pass you can watch** - **(PW1-PW4, PW6 and PW7 BUILT in batch 282; PW5 in batch 283)** (a pass that streamed 40,000 characters of thinking and 3,000 of text announced 2,000 and its view, which reads the archive, showed its task alone until the call ended; a finished pass could not be opened from the TUI at all. Thinking is activity, every run's view streams the step in progress from a live record the loop writes, a running pass row says how long, what and how much, research rows open their pass, finished subagents stay in the agent panel, running rows spin, and the CLI says when a pass has waited a minute on the model. Batch 283: a run's and each pass's calls, tokens and time are stored on its record and shown in its trace, the panel's foot and `/usage --run`)
- **§110. The draft you can read, with its checks on it** - **(AD1 and AD2 BUILT in batch 285; AD3 stays a proposal in `ROADMAP_v3_researcher_feedback.md`, gated on §115)** (final synthesis is handed the claims and never the draft, so the report rebuilt a structure the draft already had, and the researcher it was built for reads the draft. Every run now writes `01_annotated_draft.md`, the draft with each claim's id and tier marked where it was made and an entry per claim after it, and `report_style: draft-first` makes it the report)
- **§111. Claims that know what they rest on** - **(DG1 and DG2 BUILT in batch 300, with the owner's DG4-DG10; DG3 stays a proposal in `ROADMAP_v3_researcher_feedback.md`, gated on §115)** (claims were a flat list, so nothing recorded which claims a conclusion used as premises, and a reader who rejected a premise could not find what rested on it. Pass 2 now records `depends_on`; each claim's premise floor, the lowest tier anywhere beneath it, is derived in code from the final tiers, through cycles never, and shown in `/claims` and the annotated draft, scoring nothing; and every run writes `claim_graph.html`, drawn by code with one hash-pinned script and dark by default: what rests on what, and the sources beneath, the unread ones labelled)
- **§113. Asking for the paper instead of plowing on** - **(WT1, WT3, WT5 and WT6 BUILT in batch 286; WT2 and WT7-WT10 BUILT in batch 287; WT4 stays a proposal in `ROADMAP_v3_researcher_feedback.md`)** (a 403 was a failed tool call the model worked around, and nothing kept that a source was wanted, by which claim, and not obtained. Every run now records what it could not read, in `wanted_sources.json` and the report; asks after Pass 1 and after Pass 3a, with three set answers and the user's own; redrafts or grounds again with files put in the run's `supplied/` folder and read with `read_source`, a file matched by identifiers to the address it stands for; and `--unattended` turns every question off. `--scout` stops after Pass 1 on the list, and resuming it is the rest of the run)
- **§115. Comparing research runs and keeping their settings** - **(ME1 BUILT in batch 311; ME2–ME4 remain proposals)** (compare completed runs by claim overlap, tier agreement and recurrence, and keep settings at each start and resume)
- **§117. A number with no finite value, and a URL the normalizer could not parse** - **(BUILT in batch 290)** (found by an outside review: a citation whose port was `:abc` raised out of the URL normalizer and failed the run, and `NaN`, which `json.loads` reads, was full credit -- a NaN similarity scored 1.0, a NaN critic severity tiered a claim HIGH -- while an overlong integer raised out of Pass 3a and Pass 5. One definition of a usable number, `finite_number`, is now read where a number is read: the payload boundary asks again for a typed field, the scorer reads a source's number as unusable, and Pass 5 skips it; a URL it cannot parse is kept and matches nothing, and an IPv6 host keeps its brackets)
- **§118. A resend that answered nothing, and a stream a stop left open** - **(BUILT in batch 291)** (found by the same outside review: when a model refused the reasoning effort and the resend without it timed out, dropped or was answered 503 or 429, the turn failed on the first 400, which is never retried; and a stop left the OpenAI-compatible stream open until a garbage collection ran, the server writing the rest of the answer, because the SDK's stream refers to itself and nothing closed it. A transient resend failure is now raised as itself, chained from the refusal, and retried; the model is recorded as taking no effort once the resend is accepted; and every branch closes what it opened in a `finally` or a `with`, however its loop ends)
- **§119. A merge that stopped part way, and a confirmation that waited** - **(BUILT in batch 292)** (found by the same outside review: an update's settings merge that stopped after writing `config.yaml` was retried from the merged file, which it recorded as what the release shipped, so the values the user had set were lost at the update after; and `/config`'s confirmation wrote the file as it was when it opened, replacing an edit saved meanwhile. The shipped bytes are now staged before `config.yaml` is touched and the state files written in an order a retry can finish from; a confirmed change is built again on the file as it is unless its own key moved; and every writer refuses a file saved since it read it)
- **§120. MCP servers connect at once, and teardown keeps to its budget** - **(BUILT in batch 293)** (found by the same outside review: startup connected MCP servers one at a time, so three that never answered spent the whole 60 s connect budget, the caller's timeout tore down the server that had connected and MCP was off for the session; a server that connected and then failed to list its tools kept its connection, and a stdio server's process, until quit; and teardown's floors overran a budget under about 3 s. Servers now connect at once, each in its own task; one that outlives every bound is stopped without costing the others; a failed listing is closed at once; and teardown never waits past `teardown_budget_s`)
- **§121. The session sidebar shows the newest state, and a failed start is kept like any finished session** - **(BUILT in batch 294)** (found by the same outside review: a session manager change posted its snapshot after letting go of the lock, so a session that ended at once could be left on the sidebar as running -- a background subagent that returned at once, every time -- and a start whose backend raised left a row that was never pruned. Every snapshot is now numbered and the newest wins, in the manager and again where the sidebar draws; a failed start is pruned like any finished session)
- **§136. fetch_url asks robots.txt first, a published run's other folders are named, and every model that reads research content is disclosed** - **(BUILT in batch 313)** (found by an outside licensing review and verified: `fetch_url` read no robots.txt; PRIVACY's publishing advice named `report.md` alone while `sources/` keeps whole pages and `supplied/` the user's files; PRIVACY said no other party sees the prompt while the critic, subagent, ensemble and decision models, and routers, can. The owner chose to honour robots.txt with a key that turns it off. RT1-RT4)
- **§135. arXiv asked once every three seconds, one request at a time, across every window and every hosted session** - **(BUILT in batch 310)** (found by an outside licensing review and verified: arXiv's API terms allow one request every three seconds and one connection at a time for all of a user's machines together; `arxiv_search` asked as fast as the model called it, retried at once, and every hosted session was its own process with nothing shared; README said the harness does not ignore rate limits. AP1-AP4)
- **§134. The hosted demo: Gradio's own browser files refused, the font served from the deployment, and what a session leaves said before it starts** - **(BUILT in batch 309)** (found by an outside licensing and privacy review and verified: Gradio's server answered for its compiled frontend, ffmpeg.wasm's core, its favicon, theme and run-history page and FastAPI's docs, with no notices; the terminal loaded its font from Google Fonts, which saw every visitor's address; the landing page said nothing about privacy before a session started; a closed session's folder that failed to delete went unnoticed; and PRIVACY.md ended by saying there is no data controller beyond the user. HG1-HG4)
- **§133. The dependency notices held to the manifests, the code of conduct under a stated license, and the license history recorded** - **(BUILT in batch 308)** (found by an outside licensing review and verified: eight rows of the core dependency table named versions requirements.txt had left, because nothing read the table; the code of conduct was adapted from Contributor Covenant 2.1, whose text states no license; and nothing recorded that the project's first 23 commits were MIT. The owner asked for tests that keep the packages used and the packages written about from drifting apart, and chose the Covenant 3.0 under CC BY-SA 4.0. LN1-LN6)
- **§132. The container's own flags, and a `.venastine/` the container cannot read** - **(BUILT in batch 307)** (found by outside reviews and verified: the container ran as root with the runtime's default capabilities and nothing stopped a setuid program raising what ran it; and `.venastine/` was bound read-only, which stopped a write and not a read, so a line typed into an interactive shell could read the project's MCP servers and agents past the shell's token check. The owner chose a `config.yaml` key per flag, on by default only where nothing breaks, and the directory hidden. CH1-CH6)
- **§131. Four boundary checks looser than they read: a line break, a workspace around the user config, an MCP tool and the metadata service, and the routes' "no shell"** - **(BUILT in batch 306)** (found by outside reviews and verified: a command on two lines classified INERT, and every whitespace but space and tab read two ways by the two tokenisers; a workspace containing `~/.config/venastine` mounted it readable into the container; an MCP tool's arguments could name `169.254.169.254`; five routes that hand the command to a shell said none reads it. SB1-SB4)
- **§130. The provider store's first launch: one bad row, two launches at once, an interrupted create, and another program's providers.json** - **(BUILT in batch 305)** (found by an outside review and verified: one row whose key did not decrypt hid every provider and, with an old file beside the store, failed every launch; two first launches, a keystore entry that was not base64, a full disk or a sign-in that would not move escaped `prepare_store`; any `providers.json` in the launch folder that parsed as an object of objects was imported and deleted; a create killed part way left a store nothing could open or replace; a file with a BOM never imported. A bad row now loses its own key, the launch never raises, a store is published whole, and only a providers file is imported; PL1-PL7)
- **§129. What the harness writes and reads under output/ goes through no link, and report.pdf fetches nothing** - **(BUILT in batch 304)** (found by an outside review and verified: every artifact was written with `open(path, "w")`, which writes through a link planted at its name, and `output/` is in the workspace the agent writes; the run's folders were never checked, so one that was a link had every artifact written wherever it led, and `supplied/` was listed wherever it led and its files read for the model; report.pdf rendered the model's raw HTML with WeasyPrint's default fetcher, which reads `file:` URLs. Every artifact now replaces its name, a linked folder is refused or not read, and the PDF fetches nothing; AW1-AW4)
- **§128. The context figure after a fold, and after a call that reported no usage** - **(BUILT in batch 303)** (owner report: after a compaction the sidebar's `ctx` kept the size from before it until a later exchange, with no error, so whether it went through could not be told. Verified: the figure is the last call's input count and only a call wrote it, `/compact` did not redraw the line, the trigger read the same stale number, and a provider that reports no usage froze an earlier provider's figure for good. A fold now sets an estimate at once -- the measurement less the view that went plus the summary -- and says it; a call with no input count gives way to an estimate; both shells mark an estimate as one; CX1-CX4)
- **§127. Room to work: the step and output ceilings raised, and a ceiling a model refuses sent lower** - **(BUILT in batch 302)** (owner request: `max_iterations` from 50 to 100, one key for chat turns and research passes, and `max_tokens` from 16,000 to 32,000. Nothing clamps the output ceiling to a model, so a model capped below 32,000, or a server whose window must hold the prompt and the ceiling together, would refuse calls it took at 16,000; a refusal that names the ceiling is now sent once more with what fits -- the cap it states, kept for the session, the room its window leaves, or 16,000 -- in all four branches, and a cut reply names the figure it was sent. The fetch cache's cap, derived from the step ceiling, rises to 208; OC8, OC9)
- **§126. A stream request that brought back no reply** - **(BUILT in batch 301)** (a filter in front of an OpenAI-compatible provider dropped every request holding an XML external entity and answered HTTP 200 with a JSON body; the openai SDK reads a stream request's body as events whatever its type, so it gave no chunk, the turn ended `complete` with nothing said, and every later turn sent the content again. A stream request that brings back no reply is now `NoReply` in all four branches, never retried, naming its status, type and a redacted excerpt: an answer that is not an event stream and held no reply, a stream that delivered nothing, or a reply the provider withheld for its content; nothing that streams today is refused. A bare empty reply is asked about once, sharing §95's ask, and both shells and replay draw it; NR1-NR6)
- **§125. Providers edited in the TUI** - **(BUILT in batch 299)** (owner request: `/providers` adds, edits and removes a provider entry without a restart -- a picker of every entry and a New provider row, then one form for its base URL, its key and the flags that decide what the harness sends it -- written to §124's store or the file `AGENT_PROVIDERS_FILE` names)
- **§124. Provider keys in an encrypted store** - **(BUILT in batch 298)** (owner request: provider keys leave the plaintext `providers.json` for `~/.config/venastine/providers.db`, one per user, each key sealed with AES-GCM under a data key the OS keystore holds -- or, where none answers, a passphrase wraps. An old file is imported, read back and deleted at launch, and `AGENT_PROVIDERS_FILE` still names a plaintext file for deployments and CI)
- **§123. The launch folder is the workspace** - **(BUILT in batch 297)** (owner request: `workspace_dir` defaults to `.`, because existing projects are rarely laid out around a `./workspace` subfolder. A home folder, a folder containing it and a drive root are refused as a workspace; the project's `.git` is read-only to the agent unless `allow_git_writes` says otherwise, decided after a measurement showed read-only hooks alone could be got around; and the first launch on the default says once that a subfolder made for the agent is the narrower choice)
- **§122. Two at once: compaction checkpoints, first launches and releases** - **(BUILT in batch 295)** (found by the same outside review: two compactions of one thread could move its checkpoint back, two first launches of the npm launcher could delete each other's runtime -- leaving it stamped as ready -- and a release run used its own pull request's labels for a tip that held later merges. The checkpoint's check now runs holding the write lock, a second launch waits for the first, and a release reads the labels of every merge it covers)
- **§95. A reply that was all reasoning** - **(BUILT in batch 256)** (a reply with readable reasoning and no text or tool call ended the turn as `complete` and said nothing: measured on one OpenAI-compatible provider, 33 of 316 turns came back that way, each with the model's tool call written inside its reasoning, which the server only turns into a call after the model's delimiter. The loop now asks once through a harness row that opens no turn, a second such reply ends the turn with a notice, and a replay showed echoing the reasoning back took the shape from 8 of 23 to 0 of 23)
- **§93. uv where pip was slow: CI, and the installers when it is there** - **(BUILT in batch 241)** (every CI job that ran the suite spent 18-29 s on Ubuntu and 49-54 s on Windows in `pip install`, and a first install from GitHub took 37-41 s on Linux and 256 s on Windows. uv installs the same 76 distributions at the same versions; CI now uses it at the repo's one pin, and both installers and the npm launcher use it when it is on PATH -- copying, never linking, out of its cache -- with pip as the fallback)
- **§92. A page read as its text, and a PDF read at all** - **(BUILT in batch 240)** (`fetch_url` returned raw HTML -- 80-96% markup on the first page of seven live sites, Wikipedia refused by its user agent and cut before its article, a PDF returned as binary -- and `web_search` spent 14% of a result on fields that were always null or false)
- **§91. A release for every merge, and npm without a token** - **(BUILT in batch 237)** (the owner asked for the patch to bump itself after each merge, with a way round it for a minor or major release, and for npm's trusted publishing in place of the token npm retired. `release.yml` now commits, tags and releases the next version when a pull request merges into `main`, pushing with a deploy key because a `GITHUB_TOKEN` push starts no CI; `release:minor`, `release:major` and `release:skip` change that per pull request; and `publish.yml` publishes through OIDC once a repository variable arms it; A86-A90)
- **§90. Disagreement routed to a check, not deducted** - **(BUILT in batch 232)** (on an ensemble run, cross-candidate disagreement was a 0.15 penalty nothing else read, and it could not be worked off: at 1 of 3 it took a partially grounded claim from MEDIUM to LOW, the loop re-scored it under the same penalty every round, and D2 published it UNVERIFIED. D1 now sends a factual claim at most half the candidates asserted to the 6a/6b loop to be checked, 6a is told the count, and the penalty is retired; issue #12, A85)
- **§89. One command catalog, and the CLI's slash commands** - **(BUILT in batch 231)** (the CLI had no command layer, so `/help` at its prompt was a billed chat turn and every feature that wanted the CLI shipped a launch flag. One catalog in `core/commands.py` now declares every command once and both shells bind handlers to it; the CLI gets 18 commands, among them `/call`, the CLI's route to item 45's call and session views, and a `/` line that names nothing is refused; A84)
- **§88. Input typed before a question, and the launcher's stdin** - **(BUILT in batch 230)** (`ask()` drained the queue, which holds only what the pump already took, so half a line typed before a question became the front of its answer -- measured "sta" + "fresh" on both platforms -- and on Windows a line typed before the first question answered it. The terminal's own buffer is flushed first now, with an Escape for a Windows read in progress; and the npm launcher pauses and unrefs stdin after its consent question, measured harmless both ways; A83)
- **§87. Two provider facts about temperature, answered from the providers' own pages** - **(BUILT in batch 229)** (two checks §10's revisit recorded as needing a live key: the default really is 1.0, so the deleted `ENSEMBLE_TEMPERATURE` sent what the provider would have used; and OpenAI's reasoning models refuse a temperature whenever reasoning effort is not `none`, which at the shipped `high` is always, while the guard listed only Anthropic names. It now follows OpenAI's rule on `OPENAI`, and the two Gemini models that silently ignore a temperature are listed; A82)
- **§86. A CLI turn printed as it runs, and a second press to stop it** - **(BUILT in batch 228)** (a CLI chat turn printed its notices and its final answer, while a replay of the same thread showed its reasoning and a line per tool call, and the first Ctrl+C during a turn stopped it. Each step now prints when it finishes, through the replay's own function, and a turn stops on a second press inside two seconds, during a wake turn too; A81)
- **§85. Six prompt tiers, one assembly** - **(BUILT in batch 227)** (three call sites appended the same thread and session tiers by hand, with the memories guard spelled three ways and the boundary test's canaries two members short. `core.loop.session_tiers` appends all six, the guard is one argument, and the pin follows `SESSION_TIERS`; A80)
- **§84. An MCP result with no size bound** - **(BUILT in batch 225)** (whatever an MCP tool returned reached the thread and the model whole: 10 MB of text, structured content or an error message went through, behind a redaction pass that took 1.2-2.5 s over it. The whole result is now cut at `max_read_chars` with a note, a structured payload is kept whole or dropped, and a word the cut splits goes too; A79)
- **§83. A ChatGPT plan, spent in a local install** — **(COMPLETE: measurement in batches 181–183 and 187; sign-in BUILT in batch 184; Responses BUILT in batch 188 and checked live in batch 189; final owner checks and the signed-out header fixed in batch 203)** (a local install can sign in, refresh, use the plan and disconnect; the header distinguishes a selected CHATGPT provider from signed-in plan access)
- **§82. Gemini 3's thought signatures, and a pin that could not carry them** - **(BUILT in batch 172)** (every model a new Google account can call is Gemini 3, which refuses a function call replayed without the signature it came with, and google-genai 1.0.0 had no field to hold one, so every GOOGLE tool loop failed on its second request. The pin moves to 2.29.0, each call's signature rides in §44's reasoning record, a turn another model wrote gets Google's placeholder, and the Schema keys sent are a verified list since 2.29.0's Vertex-only `additional_properties` was refused. Google effort is on as a consequence)
- **§81. An image a tool reads, delivered to a model that can see it** - **(BUILT in batch 171; Google added in batch 173)** (nothing a model could read from the workspace reached it as anything but text: a tool result was `str(result)`, `read` decoded bytes with `errors="replace"`, and MCP dropped image blocks by decision. `view_image` attaches an image to its own result through the memory, into a new column, never through the redactor; Anthropic carries it inside the `tool_result`, the OpenAI-compatible wire in a harness message after the tool batch because its tool messages take text only, and since batch 173 Google in a harness turn after the batch too, because its function responses take no image on the models a new account can call (a GIF stays a note there); opt-in per provider with `accepts_images`, never in a research pass, and counted at a fixed weight by the compactor)
- **§80. The copyright year, kept by a workflow** - **(BUILT in batch 169)** (the owner asked not to have to remember it: LICENSE's appendix and NOTICE both said `Copyright 2026`, and nothing would move either; a workflow at 23:59 UTC on December 31, and again on January 1 in case GitHub delayed or dropped that run, writes a range from the first year to both files together; LY1-LY3)
- **§79. A demo nobody has to install** - **(BUILT across batches 163-169: slice 1, `/connect`, BUILT in batch 163; slice 2, hosted modes, BUILT in batch 164; slice 3, the bridge, the bundle and the math tools' confinement, BUILT in batch 165; slice 4, ModelScope as a Docker Studio and no pasted keys on a shared deployment, BUILT in batch 166; slice 5, ModelScope sign-in completed by the bridge, BUILT in batch 167; slice 6, the pre-public fixes, BUILT in batch 168; slice 7, the deploy workflow, gated on every CI check, BUILT in batch 169)** (the harness ran only where someone installed it, and connecting a model meant copying a template and editing JSON by hand; the owner asked for a public Hugging Face Space and ModelScope Studio kept current from `main`, a sign-in where a provider's own documentation invites one, and a private single-user mode with the full harness; HD1-HD13)
- **§78. A release tag that named one version while the run packed another** - **(BUILT in batch 162)** (`v0.3.0` and `v0.3.1` were pushed on commits whose `package.json` and `pyproject.toml` both said 0.2.0, and the `v0.3.1` publish run packed `@yahyahammad/venastine@0.2.0` and reported the prepublish check passed, because that check compared the two files with each other and nothing read the tag; it uploaded nothing only because no `NPM_TOKEN` exists. The owner ruled both tags releases whose bump was missed, left the files and the tags where they are, and put the comparison first in `scripts/prepublish-check.mjs`, before anything is packed; A78)
- **§77. The approval wait that gave up before the test that was answering it** - **(BUILT in batch 161)** (the `v0.3.1` tag run failed one pilot test, "tool never dispatched", after the same commit had passed twice: `conftest`'s autouse fixture shrank a modal's wait to 5s, half of `settle`'s 10s deadline, and 23 pilot tests act on an open modal inside that wait. Raised to 30s and pinned from below as well as from above; A77)
- **§76. Nine security findings the marathon deferred, and the answer each was waiting for** - **(BUILT in batch 160)** (the nine `security`-area issues batch 159 filed, each put to the owner with options and a recommendation: `**` unpacking refused by the math guard, an empty workspace refused before it resolves, a `.env` read and never loaded, the redaction vocabulary widened to the current vendor formats and three structural shapes, the word on each side of a session buffer's dropped middle moved into the gap, a hardlink into `.venastine/` refused by inode, a session's refused credential quarantined, bidi and zero-width characters revealed in approvals, and an MCP tool's description ruled third-party data in the system prompt; A68-A76)
- **§75. Thirteen alerts that read a name as a secret, and the gate nothing in the workflow could fail** - **(BUILT in batch 158)** (PR #200's first `CodeQL` check raised 13 high-severity alerts and every one was a false positive: ten came from a source heuristic that reads `args.secrets`, `_secret_twin_name()` and `KEY_PASSPHRASE` as secrets because of their names, and three were test assertions read as URL sanitizers; `tests/` is now skipped because it never ships, the eight in shipped code are dismissed with recorded reasons, and the same red check is the measurement TECHNICAL_DEBT 76 lacked -- the gate is GitHub's pull-request check, and the workflow header now says so)
- **§74. A gate that was green because of what one machine happened to contain** - **(BUILT in batch 157)** (CI's first run over batches 129-156 came back red on three check runs, and all three were one test: the push-channel gate drove `git check-ignore` in the WORKING TREE, where `logs/`, `output/` and `.ipynb_checkpoints/` exist because the harness creates them, so three directory-only patterns matched here and matched nothing in a fresh clone -- seventeen batches of green behind a branch whose gate had never met one; the same measurement found `__pycache__` declared for the git channel, carrying no rule in `.gitignore` at all, and the one value in the list that no sample could reach)
- **§73. Three cuts the redactor ran after, and the one result path that never passed it** - **(BUILT in batch 156)** (the review marathon's last three findings, closing its `FIX-NOW` queue: `web_search` and `arxiv_search` cut their third-party text and let `registry.dispatch` redact the piece that was kept, so a `ghp_` token straddling any of the three cuts survived at 36 of the 39 offsets it could straddle -- RB1's defect in the two tools RB1 did not reach, and §52's gap register had declined to solve it generally while two such tools were already in the tree; the per-LIST caps bounded 25 authors and not the 5,000 characters each could carry, and two of the six unbounded values were named by no finding, one of them the `arxiv_id` that both recovery URLs are built from, while the row COUNT both schemas advertise a bound for was enforced in neither, so a request for five results returned all 5,000 rows a provider chose to send; and `dispatch()`'s refusal early-return was the one result path that never passed the output redactor, which `docs/ARCHITECTURE.md` had already asserted it did -- measured, a credential the model put in an `agent_name` came back whole, on a path that also returns above the input scanner written for exactly that value)
- **§72. A consent screen the project decided the length of, and three fields a rule was stated over but never applied to** - **(BUILT in batch 155)** (the review marathon's config-and-trust surface, all three findings: the trust prompt -- the informed-consent gate for content that becomes instructions -- pasted `settings.json` and `mcp.json` whole, so 2 x 2.2 MB rendered as 4.5 MB in 30 lines with the `mcp.json` command the section exists to show at 99.9994% of the way in, while the section the finding cited as the bounded contrast was bounded on one axis of two and a 2 MB `AGENTS.md` written as one line walked straight through it; `_parse_md_file` states "ELEMENT TYPES TOO, not just the container" in a comment and `model`, `provider` and the elements of `allowed_tools` sat under it unchecked, so `model: [a, b]` loaded clean and raised `TypeError: unhashable type: 'list'` out of the effort cache; and a `config.yaml` hand-edited mid-session -- the workflow `explain()` recommends by name -- answered a `/config` with "the error is in logs/app.log", which is true and is an answer to a different question. The crash that finding reported had already been closed by batch 135 and was found by re-driving rather than by reading)
- **§71. A guard that compared two spellings of one id, and a cap whose two halves disagreed** - **(BUILT in batch 154)** (the review marathon's persistence surface, all four findings: tier 1 of the §27 thread classification -- the tier #82 calls authoritative over every clock comparison -- compared `str(thread_id)` as the producer records it against the hex spelling sqlmodel stores, so `'a-b' in {'ab'}` was False for every id there has ever been and the tier had never relabelled one row, while all four of its tests hand-wrote the same string on both sides; `max_injected_memories: 0` hid the `remember` tool and injected a "showing the 0 most recent of 2" header with a WARNING behind it on every turn, so the model was told that memories exist and are being withheld by a run that could never reach them; `list_threads` still carried the failure model batch 75 deleted from its two siblings; and the record's shape was stated as 9 fields and four data columns in thirteen live places after T2 and E13 each grew it by a column, including a BREAKING_CHANGES row promising a key-set assertion that did not exist)
- **§70. A trust grant that could not persist, and a file three documents kept promising about** - **(BUILT in batch 153)** (`/init`'s trust settle was put on both the success and the failure path by audit #95, and the settle itself can raise -- `grant_trust` writes the store and re-reads every file the grant covers -- from a call outside the `try` on both of them, so a trust-store I/O failure left both config files written, the project untrusted, the notice replaced by a traceback on the CLI, and on the failure path the "wrote N files before that" accounting #95 existed to add discarded with it; the pre-write capture had the same shape from the other end, where one unreadable file under `.venastine/` killed the command before it wrote anything, three functions below a sibling that catches the same error on the same file and degrades; and the context file section 44 deleted was still named as a live fact in fifteen places across eight files, eleven of them in the suite, including a promise that it "is never special-cased out of the hash" -- a guarantee about a file that is not in the hash because it does not exist)
- **§69. A consent prompt the model could repaint, and a refusal that read as a yes** - **(BUILT in batch 152)** (the CLI printed the security-critical half of every consent prompt with model-supplied terminal escapes in it -- the approval headline, the notice, the agent's stated reason, a reviewer's proposed correction and an MCP server's own description of its tool -- while the params block below them was safe because `json.dumps` renders an escape instead of emitting it; and `_signoff` returned the empty set for a line in which nothing named a candidate, which is the explicit `none` and which the loop spawns on, so a mistyped refusal authorised the spawn)
- **§68. Six places the suite described itself, and two guards that could pass while scanning nothing** - **(BUILT in batch 151)** (the suite's own machinery was described in six places the tree had made false: a count of non-function-scoped fixtures wrong since batch 110 in four phrasings, a grouping contract whose worked example was numerically wrong, a worker table naming the branch CI does not take, a stub inventory missing the one entry that is not an SDK, and an offline promise that eleven `wsl.exe` calls and three test bodies both contradicted -- while the guard deciding whether the whole suite was collected compared against a copy of `pytest.ini`, and the guard forbidding a sixth copy of `settle` globbed a cwd-relative path and passed from anywhere else having read nothing)
- **§67. The gate a child could turn off, and three strings nobody here wrote** - **(BUILT in batch 150)** (the child's approval overrides filtered the parent's dict and merged the agent's raw, so a `False` in a child's frontmatter turned off a gate the parent had set -- and the tool then left the sign-off notice as well as the gate; `disabled` had no safe constant and was given a named failure instead of one; a composed `mcp__<server>__<tool>` name nothing validated made every provider request malformed from one reachable server; a tool's description, title and input_schema arrived from third-party code uncapped and unnormalised into every model call; and the non-text placeholder fired only when no text survived, so a result with text AND an image dropped the image in silence)
- **§66. The type that stopped at the container, and a pass that answered about more than it was asked** — **(BUILT in batch 149)** (the payload boundary declared a field's container type and not the type of what it held, so three of six crash shapes survived it and three more scored a wrong number in silence; a boolean satisfied NUMBER, so `severity: true` charged the maximum critic penalty with no trace; and Pass 6b was asked about one batch, validated against every id in the run and applied to every claim in it, while the re-tiering beside it stayed narrow)
- **§65. Four guards measured against the wrong thing, and a cut the redactor ran after** — **(BUILT in batch 148)** (the shipped compaction strategy fell through the branch built for the state it reached, a floor applied with no reference to the window left models that can never compact saying nothing, the pipeline backstop fired EARLIER than the trigger it sits behind at every window below 200,000, #89's pin cap stopped tracking the trigger it is a fraction of, and a session's output was cut in four places with the redactor running after every one)
- **§64. Two numbers a provider promised and one key that meant two things** — **(BUILT in batch 147)** (an unknown tool name ended the turn and left the thread unresumable, a token count that was present and not a number defeated the guard that exists to catch exactly that, and Ctrl+C during a background session's wake turn unwound a model turn from wherever it landed)
- **§63. The write that did not land where the consent said** — **(BUILT in batch 146)** (a document NAME that is a link wrote outside the project under a consent naming the inside path, every write path translated line endings so the bytes that landed were not the bytes approved, and the one hard deny compared a path segment with exact case)
- **§61. Stopping a turn that is already running** — **(BUILT in batch 124)** (a turn going the wrong way is watched to its end or the harness is killed: nothing anywhere stops one, and both keys that look like they would end the process instead) (there is no way to drive this harness except by sitting in front of it, and the open standard that would change that has no concept of the approval gate this project is built around)

---

## §49. Shell sessions, the container runtime, and where a command can run

**Added in batch 93, from the owner's request** for background, monitor and interactive shells; WSL and
SSH execution beside the container; an SSH key passphrase, remote password and sudo password entered once
and never seen by the agent; one concurrency cap; a sidebar panel for sessions like the agent panel;
sessions that outlive the turn and re-wake the agent; a block on user input while they run; and subagent
use. It was designed across six question rounds with a second agent's review merged in, and is built in
slices. The owner added Podman (slice 0) after the plan was approved.

### What was measured before anything was designed (2026-09-15)

- A pty **inside** the backend, driven over plain host pipes, holds a session: `docker run -i ... script
  -qfec "bash --norc --noprofile -i" /dev/null` fed bytes from `subprocess.Popen` returned `/dev/pts/0` and
  kept `cd` across inputs; `wsl.exe -d Ubuntu -e script ...` did the same (`/dev/pts/5`). Interactive
  sessions need no host-side pty library (stdlib `pty` does not exist on Windows). The output carries the
  echoed input and ANSI sequences.
- `python:3.13-slim` carries util-linux `script`, `setsid` and coreutils `stdbuf` and `timeout`.
- **WSL is not an isolation boundary.** From Ubuntu, `/mnt/c` is automounted and the harness's own
  `config.yaml`, `providers.json` and `~/.config/venastine` are all writable; interop is on, and
  `cmd.exe /c echo` ran on Windows. Killing `wsl.exe` did kill its Linux child.
- **CPython `re` holds the GIL.** `re.match(r"(a+)+$", "a" * 25 + "b")` took 1.88 s, and a ticker thread's
  largest gap was 1.98 s: every thread froze. Each extra character doubles it, so about 35 is half an hour.
- coreutils `timeout` inside the container ends a session with no harness alive: `timeout -k 2 3` over two
  sleeping children exited 124 after 3.6 s, and a child ignoring TERM was killed (137) after 5.5 s; the
  container was removed both times.
- `google-re2` 1.1.20251105 is BSD-3-Clause, ships wheels for cp310–cp314 on Windows (x64, x86, arm64),
  macOS 13–15 (arm64, x86_64) and manylinux_2_28 (x86_64, aarch64), none for musl or older glibc, and its
  wrapper releases the GIL while matching.
- **Podman runs the argv the Docker route builds, unchanged** (podman 5.7.0, rootless, cgroups v2, systemd,
  controllers cpu/memory/pids delegated, WSL Ubuntu): writable workspace, nested `:ro` bind refusing writes,
  `--network none`, argv mode, `--label` with `ps -q --filter label=`, kill by name with `--rm` removal,
  `--sig-proxy=false`, the in-container `timeout -k` backstop, `image inspect --format {{.Id}}`. The limits
  land: `memory.max` 64 MiB, `pids.max` 20, `cpu.max` one CPU. Files a rootless container writes are owned
  by the host user, where Docker's are root's.
- The short name `python:3.13-slim` resolved under Podman with no terminal **only because** that distro's
  `shortnames.conf` aliases `python`; its `registries.conf` names no search registries, so an image without
  an alias would not resolve. Podman's and Docker's local IDs for the tag differed because the tag moved
  between the two pulls (2026-08-25 against 2026-09-01), not because of the runtime: a tag is not an
  identity (EP7).
- `podman info --format "{{json .}}"` carries a top-level `host` object with `cgroupVersion`,
  `cgroupControllers` and `security.rootless`; Docker's has no `host` key.

### What the code could not do

- `core/loop.py` answers every `tool_use` in the same step (D20, persist-before-emit, NA11): no tool can
  finish later, and nothing adds a message to a thread without a user turn.
- `spawn_subagent` blocks its parent until the child returns; parallelism exists only within one response
  (NA9).
- Output policy runs only inside `registry.dispatch`.
- A headless run hides a tool only when `approval_needed(name, {}, ctx)` asks, so under `never` a research
  pass would be offered a session tool nothing could ever wake.
- `pinned_through` treats any kept row's `tool_call_id` as an answered call.
- Session children would inherit stdin today, which is a second reader beside the CLI's one (§29 N1), and a
  console Ctrl+C reaches every child.
- The host fallback applies `RLIMIT_CPU = sandbox_cpu_seconds` (30).

### What was measured before slice 3 (2026-09-23)

Through the argv this codebase builds, not in the abstract. Two of these
changed the design and one of them closed a hole that was already open.

- **A symlink the distro makes inside the workspace is invisible to Windows.**
  It is stored as an LX reparse point (`0xa000001d`): `os.path.exists` False,
  `os.path.islink` False, `os.path.realpath` returns the path UNCHANGED. So
  `_within` said "inside the workspace" and `head -1 out_link` in the distro
  returned `root:x:0:0:root:/root:/bin/bash` -- the host's real
  `/etc/passwd`, through a command auto-approved as INERT. SS45.
- **Argv round-trips byte-exactly.** `x "y" z`, `a\\b`, `a\"b`,
  `pct %PATH% and ^caret`, a trailing backslash, `` dollar $HOME tick `id` ``
  and `semi ; pipe | amp & sub $(id)` all came back identical through
  `list2cmdline` -> `wsl.exe -e printf %s`. There is no `cmd.exe` on this
  route, so batches 37 and 39's quoting-bypass class does not reappear.
- **`WSLENV` carries a secret across, and the scrubbed environment stops it.**
  Windows variables do not reach the distro by themselves; the ones named in
  `WSLENV` do, and `WSLENV` is inherited. With it set to a probe secret's
  name the unscrubbed run printed the secret in the distro and
  `env=_scrubbed_env()` printed nothing, while `id` and `pwd` still worked.
- **`--cd` with an untranslatable path does not fail, it RELOCATES.**
  `--cd \\127.0.0.1\C$` exits 0, warns on stderr, and runs in the user's
  Linux home. A nonexistent directory and an unmapped drive DO fail
  (`4294967295`, `Wsl/ERROR_FILE_NOT_FOUND` and `ERROR_PATH_NOT_FOUND`), so
  the silent case is exactly the one a guess would miss. `wslpath -a -u`
  answers with an exit code instead, and `--cd /mnt/c/...` works.
- **Interop cannot be turned off.** `env -i /mnt/c/Windows/system32/cmd.exe
  /c echo` printed: it is binfmt_misc, not `PATH`, so no environment or argv
  choice removes it. Windows `PATH` is also appended to the distro's.
- **The harness's own authority files are writable from the distro**
  (`test -w config.yaml`, `test -w ~/.config`, and
  `/mnt/c/Users/<user>/.config/venastine` present). SECURITY.md's "fixed
  rather than documented" claim about reaching the install tree holds for
  the container and not here.
- **`wsl.exe -l -q` answers in UTF-16LE**, and a bad distro exits
  `4294967295` writing its complaint to STDOUT in the same encoding. Read as
  UTF-8 the listing is NUL-riddled and matches no name, so a probe that
  guessed the encoding would report "no distro" on a machine with three.
- **`wsl.exe` is always present** at `C:\Windows\system32\wsl.exe`, with
  or without a distro, so `shutil.which` is not a probe. A stopped distro
  starts in about 2.3 s and warns on stderr while doing it.
- **The toolchain is there and the backstop works.** `script`, `timeout`,
  `setsid`, `stdbuf` and `stty` are all in `/usr/bin`; `timeout -k 5 3` over
  a `sleep 60` exited 124 after 3.2 s; exit codes propagate exactly (1, 42).
- **Killing the Windows process kills the Linux side,** a backgrounded
  grandchild included -- checked with `pgrep -a sleep` as a bare argv. An
  earlier attempt asked through `bash -c` and matched its own parent's
  command line, reporting a survivor that was the question itself.


### What was measured before slice 4 was designed (2026-09-23)

Against a real `sshd` -- `openssh-server` in the WSL Ubuntu distro on port 2222, stood up for this
(owner-authorised), with a key-auth identity and a deliberately encrypted one. Every line below was
run. Three of them changed the argv this slice builds, and one of them changed a decision.

- **`ssh` has no `execve` path, and the quoting still holds.** Ten adversarial tokens -- embedded
  quotes, backslashes, a trailing backslash, `%PATH%`, backticks, `$(id)`, `; | &`, a newline, glob
  characters -- round-trip BYTE-IDENTICALLY through `list2cmdline` -> `ssh` -> the remote login shell
  -> `bash -c`, with one `shlex.quote` boundary. Two tokenisers this process does not own sit between
  the ends, which is why it was measured rather than argued.
- **Killing the local `ssh` does NOT kill the remote command.** A `sleep 400` outlived its client
  every time: with no pty there is no hangup to deliver. `-tt` does end it -- and merges the remote's
  stderr into stdout and turns every `\n` into `\r\n`, measured, which would silently change what
  every command and every session reports. So: no pty, and the in-guest `timeout -k` is the bound
  (it worked with no client alive, rc 124 after 5.3 s).
- **Without `BatchMode=yes`, an encrypted key with no agent HANGS** -- 20 s and still waiting, because
  `ssh` is trying to prompt for a passphrase on a terminal this process does not own. With it, the
  same call fails in 0.12 s. This is the measurement the whole key-only decision rests on.
- **`_scrubbed_env()` alone breaks Windows OpenSSH: rc 255 with an EMPTY stderr.** SS36's
  no-reason-at-all shape, and it would have been diagnosed as an unreachable host. Bisected over
  twelve candidate variables, `PROGRAMDATA` is the only one that changes the answer.
- **`LogLevel=ERROR` swallows the reason a connection failed.** A refused port answered rc 255 with
  nothing on stderr; at the default level it says so. The default is silent on success -- only the
  remote's own stderr arrives -- so it is what a refusal is built from.
- **Nothing local crosses into the remote by itself.** The remote environment is twelve variables and
  every one is the server's; not even `LANG` crossed, because the client's default `SendEnv` is empty.
  Unlike WSL's `WSLENV`, this is not a leak that scrubbing closes -- but what a client sends is
  `SendEnv`'s business, and `SendEnv` lives in a config file this harness CANNOT redirect: measured,
  Windows OpenSSH resolves the user's profile from the login token, so setting `HOME` and
  `USERPROFILE` does not move it. `-F none` closes it from the other side.
- **Two `ssh.exe` on the machine this was built on**, and PATH picks the one the OS did not ship:
  `shutil.which("ssh")` answers a git-for-Windows MSYS2 `OpenSSH_10.3p1`, beside Windows'
  own `OpenSSH_for_Windows_9.5p2`. They agree on every happy path and DISAGREE ON FAILURES, which is
  the half a refusal is made of: a refused connection is `ssh: connect to host ... Connection
  refused` from one and `banner exchange: Connection to UNKNOWN port -1: Connection refused` from the
  other. SS38's GnuWin32 `cat` on a third route.
- **Every authentication failure says the same thing.** An encrypted key with no agent, an unknown
  user, and no key offered at all all answer `Permission denied (publickey)`. So the reason a model
  is given has to be composed here; quoting `ssh` would say one thing about three different fixes.
- **A `cd` guard is loud both ways.** A missing remote directory and an unreadable one (`/root`) both
  exit with the chosen code and print the marker; a present one runs normally.
- **The remote answers what it is.** `uname -s`, `command -v bash timeout` -- bounded, and the basis
  for refusing a remote that is not POSIX rather than sending it POSIX shell lines.

### What was measured before slice 5a was written (batch 103)

Nothing below was designed from documentation. Slices 2, 3 and 4 each had an assumption killed by a
probe before a test was written against it, and every time the assumption was inside what the tests
would have asserted.

- **`hashlib.scrypt` refuses any parameter worth using under its DEFAULT `maxmem`** --
  `ValueError: [digital envelope routines] memory limit exceeded` for N=2**15, 2**16 and 2**17, and
  only N=2**14 passes. So `maxmem` is passed explicitly and derived from the parameters. Without
  that measurement this module would have raised on the first unlock on every machine, in a message
  that reads as a bad parameter rather than a library default -- which is how it gets "fixed" by
  lowering N.
- **The cost, here:** N=2**15 r=8 p=1 is 142 ms, N=2**14 is 73 ms, N=2**16 is 286 ms. The shipped
  parameter is a measurement and it lives in the envelope, so raising it later does not strand a file.
- **Zeroing a `bytearray` really clears the bytes** -- read back through `ctypes.string_at` at the
  same address, before and after. **And `bytes(buf)` and `AESGCM.decrypt` both return IMMUTABLE
  copies that nothing can zero**, which is why SS60's claim is "shortens a window" rather than
  "closes one".
- **`InvalidTag` carries no message at all.** A wrong passphrase, a flipped tag bit and an edited
  KDF parameter are indistinguishable from the exception -- which is the behaviour the store wants,
  and is why `WrongPassphrase` says nothing about which it was.
- **Forced askpass WORKS on both `ssh` binaries on this machine** -- Windows OpenSSH 9.5p2 and
  Git-for-Windows OpenSSH 10.3p1 -- through a `.cmd` (or `.bat`) shim, with the prompt arriving as
  `argv[1]`.
- **The key-passphrase prompt is TRUNCATED mid-path:**
  `Enter passphrase for key 'C:\Users\...\19552cfb-c47c-4e1a-b': `. Matching it against the
  identity file's path would have failed for any path longer than about sixty characters, which is
  most of them. The prefix is what is dependable.
- **The password prompt has TWO forms, one per authentication method:**
  `user@host's password: ` (`password`) and `(user@host) Password: ` (`keyboard-interactive`) -- and
  **a server offering both serves the second**, so a matcher knowing only `password` would refuse a
  real server's ask.
- **`NumberOfPasswordPrompts=1` does not mean one ask.** A wrong password produced TWO askpass
  invocations, because the two methods each get their own budget. This killed the one-shot listener
  design (SS64) and is the reason a refused connection is quarantined rather than retried (SS63).
- **Stacked `AuthenticationMethods publickey,password` works** -- two invocations, the key
  passphrase then the account password, rc 0, on both binaries. That is the owner's case.
- **`BatchMode=no` with no askpass HANGS the Windows build for 20 s+**, and does not hang the Git
  build (3.1 s, refused). SS47's measurement reproduced, and the reason the anti-hang guarantee may
  not rest on "ssh will give up".
- **A CRLF private key is refused by the MSYS2 `ssh` and accepted by the Windows one**, with
  `error in libcrypto: unsupported` -- a message naming neither the file format nor the line endings.
  Found by writing the probe's key files from PowerShell, which was this batch's own mistake and is
  recorded because the message sends a reader looking at the wrong thing entirely.
- **The WSL gate already auto-approves everything under `AUTO_APPROVE_SANDBOX_FALLBACK`** --
  measured against the real gate: `rm -rf /home` and `sudo apt-get install` both answer `asks=False`
  on `backend: "wsl"`. Pre-existing, not slice 5's doing, and the reason SS65 puts the root step
  above both opt-ins.

### What was measured before slice 5b was written (batch 104)

The probe killed one recorded reason outright and changed the design. Everything below was run, not
read.

- **Ubuntu ships `sudo-rs 0.2.13`, not classic sudo** -- a different implementation of the same
  command, and the one the WSL route will actually call on this machine. It carries `-k`, `-S`,
  `-p` and `--`, so the shape survives; nothing about its behaviour transferred for free, and two of
  the measurements below differ between it and classic `Sudo 1.9.17p2` in the kali distro.
- **`sudo -k -S` consumes EXACTLY one line**, so the password and the command's own input can share
  one pipe. Fed `"<pw>\nPAYLOAD\n"`, a root `cat` printed `PAYLOAD` and nothing else. This is what
  makes stdin a viable transport at all.
- **THE FINDING THAT CHANGED THE DESIGN: `-k` does NOT stop the password reaching the command.**
  SS66 said it did. `sudo -S` reads stdin only when it has to AUTHENTICATE; under a NOPASSWD rule it
  reads nothing, and the password is then the command's own standard input. Measured on **both**
  implementations, **with `-k` and without it**: the root `cat` printed the password. The warm-ticket
  trap SS66 actually named could not be reproduced on either -- so the recorded reason was wrong
  twice over, and the control is the explicit `exec 0</dev/null;` guard (SS72), not the flag.
- **The container is already root and has no `sudo`** -- `docker run --rm python:3.13-slim id` answers
  `uid=0(root)`, and `command -v sudo` answers nothing. SS66's refusal rested on this and it was an
  assertion until now.
- **A WSL command inherits the harness's own stdin today.** `_run_wsl` passed no `stdin=` at all;
  driven with this process's stdin replaced by a pipe, the command in the distro read the string out
  of it. That is §29 N1's second reader, on a route written before the rule (SS70).
- **Empty `-p ""` survives `wsl.exe`'s re-parse.** `list2cmdline` writes `-p ""` and the distro sees an
  empty prompt; an empty argv element across that boundary is exactly the class that breaks silently.
- **No `requiretty`, and sudo over a non-tty SSH connection works** -- rc 0, uid 0, with the password
  on `ssh`'s stdin. The `cd --` guard still fires first and still answers 125 plus the marker for a
  missing remote workspace, so nothing is elevated before the workspace is known.
- **`sudo` preserves the working directory**, so `--cd` and the remote `cd --` keep their meaning.
- **`timeout` inside `sudo` kills a root child** (rc 124 at 3 s, nothing left behind), on both routes.
  Outside works too; inside is the order that does not depend on sudo forwarding a signal.
- **The password is in no process table, no `/proc/*/cmdline` and no environment** -- checked on the
  distro and on the remote. Two earlier readings said otherwise and **both were the probe's own
  fault**: the first `grep`'s argv carried the needle, and the second matched `SUDO_COMMAND`, which
  holds the COMMAND TEXT. A measurement whose needle is in its own haystack measures the probe.
- **`-p ''` leaves a bare `\n` on stderr with sudo-rs and nothing at all with classic sudo**, so a
  rooted command's stderr gains one newline on Ubuntu.
- **A wrong password: rc 1**, one to two attempts against a closing pipe, then
  `sudo: Authentication required but not attempted`. `passwd_tries` is 3 by default, which is what
  SS71's quarantine is sized against. Neither distro has `pam_faillock` or `pam_tally2` in its auth
  stack, so the lockout risk is a property of the REMOTE and not of this machine.

### Decisions (SS1–SS72)

| # | Decision |
|---|---|
| **SS1** | **WSL and SSH are UNCONTAINED backends.** Under `tiered` and `contained` only a read-only in-workspace command runs unasked; `never` asks nothing and `always` everything; the badge names the backend. Neither withholds network or confines the filesystem, and WSL reaches the harness's own authority files |
| **SS2** | **Input is blocked while a background or monitor session is live, and the kill switch is not.** A plain prompt and every command refused while `_busy` are refused, between turns too; modal answers, non-interruptive commands, a kill command and key, and quit stay usable. After a set number of consecutive wakes with no user input, waking stops, the plain-prompt block lifts, and held results arrive with the user's next message **Amended in batch 265 (2026-11-16), the owner's choice:** live sessions no longer hold a plain message back. While the post-turn wait is between replies, a message the user sends is taken; the wait ends with the sessions still running, the message gets a turn of its own, and whatever lands meanwhile wakes after it -- never two turns at once. Sent while a wake turn runs, it is refused as during any turn (`Still working`, the text left in the box). Sent just as a result arrives, the message goes first: the batch the wait had just taken goes back (`SessionManager.put_back`) and wakes after the message's turn. The commands that would change what the wait is waiting for -- another thread, another model, a compaction, a research run, a provider -- are still held, with the same message and ctrl+b as the way out. Both shells: the CLI's wait shows `You:`, a line typed there runs as one typed at the prompt and the wait resumes after a command, the commands the TUI holds are refused there too (`cli_commands.REFUSED_WHILE_WAITING`, held to the TUI's refusal sites by an AST guard), and Ctrl+C still stops the sessions. The block was measured wrong in use: `shell_background` returns at once, and the user then watched a wait they could not type into for as long as the command ran. The same batch found both waits spinning when an interactive shell was the only session open, against SS25: 37,154 `wait_for_wake` calls in two seconds on the TUI's worker and 38,195 on the CLI's, the turn held open until the shell's idle timeout. Both now count `waited_on`, the background and monitor sessions alone |
| **SS3** | **Sudo is harness-run elevation only.** The agent marks a command as needing root and the harness runs it through sudo with the password on sudo's stdin -- never argv, the environment, or a shell the agent controls, where a fake prompt or a `sudo` function captures it. Approval follows `shell_approval_mode` |
| **SS4** | **Slices, in order:** background and monitor; interactive; WSL; SSH; sudo |
| **SS5** | **A wake is a persisted harness turn.** A user-role `MessageLog` row marked by a column (batch 91's rule: a column, never a role) starts a turn. Resume and compaction see an ordinary turn; the transcript draws a harness line, not `you ›`; the content passes the real `check_output_policy`; the row never carries `tool_call_id` |
| **SS6-b** | **A quit stops the turn and the session wait, rather than waiting for a teardown that runs after it** (batch 145, S14-05/S14-06). `_wait_for_sessions` had three exits -- nothing live, the cancel token, `sessions.closing` -- and `closing` is set only by `SessionManager.close()`, reached from main.py's `finally`, which runs AFTER `run_tui()` returns; `run_tui()` is `App.run()`, which does not return while the worker is alive. So the only thing that would have stopped the loop ran after the thing it was waiting on, and the second ctrl+c answered "Quit and stop what is running?" with a hang. It reads the shutdown flag now, ABOVE the cancel branch, because a quit sets both and that branch promises results "with your next message" -- true for escape, false for a quit. `exit()` also asks the cancel token, which is what makes the line it prints true for a chat turn as well as a research run |
| **SS6** | **Quitting with live sessions confirms, then kills and records** a harness line in each owning thread. No re-attach |
| **SS7** | **A monitor wakes on every matching line.** Matches arriving during a running turn coalesce into one wake; exit and timeout also wake; the shapes are `matched`, `exited`, `timed_out` and `killed` |
| **SS8** | **Monitor patterns use RE2 (`google-re2`),** pinned exactly, imported by one module. An invalid pattern is refused before approval; the live stream is matched line by line; what is returned is redacted, not what is matched. Every legal document is updated with the pin |
| **SS9** | **A subagent with live sessions sleeps inside its spawn call,** is woken there, then answers its parent. Nothing new crosses to the parent (D6); its sessions count toward the cap |
| **SS10** | **Background subagents are their own section after slice 5,** reusing SS5 **Built in batch 271 as §100 (BG1-BG10):** a `background` flag on `spawn_subagent`, the child a session of kind `subagent` with `a<n>` ids, its answer a wake turn |
| **SS11** | **Separate tools, each with its own `tool_permissions` flag shipped false:** `shell_background`, `shell_monitor`, `shell_sessions`, `shell_output`, `shell_kill`. Reading output and killing need no approval **Amended in batch 271 (2026-11-18), the owner's choice (§100, BG6):** `shell_sessions`, `shell_output` and `shell_kill` ship `true`. They list, read and stop this conversation's own sessions and start or type nothing, and a background subagent is a session they are how the agent sees and stops. The tools that start or type into a shell session still ship `false` |
| **SS12** | **Defaults** (config.yaml, editable through `/config`, not frozen posture): a 3600 s timeout cap, 4 live sessions process-wide, 10 consecutive wakes, and each session's output kept in memory as its first 10 000 and last 190 000 characters |
| **SS13** | **A timeout above the cap is clamped in one place,** and the started result says so |
| **SS14** | **The sidebar shows live sessions only;** a finished session opens by ctrl+click on its inline tool-call line (NA6's pattern, resolved at press time) **Amended in batch 258, the owner's choice:** the sidebar shows every running session, then the five most recent finished ones, newest first, each marked `☑` (exit 0) or `☒` with its exit code, `killed`, `timed out` or `failed`, and a click opens either. Live-only was measured wrong in use: a session left the panel the moment it ended, and its end is the wake that starts the agent's next turn, so the row seemed to be taken by the turn and nothing on screen said which sessions had finished. The tool-call line still opens a session of any age |
| **SS15** | **Host-fallback sessions follow the one-shot rule,** and are killed by process group at timeout, kill and quit |
| **SS16** | **The two start tools join `shell` in the `shell_approval_mode` exemption from `tool_approvals`.** A second switch over the gate is the ratchet G3 removed. An import-time assert ties the exemption to `approval_check is shell._shell_approval_check` |
| **SS17** | **A start call is refused unless a wake consumer is registered for the run** -- the TUI chat turn, CLI chat, a subagent -- before any approval prompt and again in the handler. Research passes never start sessions, whatever the mode |
| **SS18** | **After a restart, a session's view shows what the agent was given:** command, rationale, final status and the redacted excerpts from its saved wake rows, under a header saying full live output is not kept past the process |
| **SS19** | **A kill the user makes between turns does not wake the main agent;** it is delivered with the user's next message. A subagent's sessions still wake the subagent |
| **SS20** | **A subagent reaching the consecutive-wake limit** has its remaining sessions killed, gets one final wake carrying the killed results, then returns |
| **SS21** | **This record lives in `ROADMAP_v3.md`, continuing at §49** |
| **SS22** | **Podman is the container runtime when Docker cannot run a container and Podman can.** Docker is probed first; if it is not installed or does not answer, Podman is probed; Docker wins when both answer; the answer is probed once per process. It is the same container route with a different CLI, not a new backend |
| **SS23** | **The shipped image is fully qualified,** `docker.io/library/python:3.13-slim`, so it resolves under Podman without a short-name alias. A value a user set is carried as written |
| **SS24** | **Podman that cannot enforce the resource limits is not used.** Rootless on cgroups other than v2, or without the cpu, memory and pids controllers delegated, means `--memory`, `--cpus` and `--pids-limit` would not bind; the harness then behaves as if no runtime exists (the fallback rules apply) and the log and the unavailable message say why |
| **SS25** | **An interactive session does not block the user's prompt,** and dies at an IDLE timeout as well as the wall-clock cap. SS2's block exists because the agent is waiting on work and cannot act until it lands; an idle REPL is not work, and a block on one would stop the user typing for as long as the agent kept a shell open. No amendment to SS2 is needed: it already names background and monitor |
| **SS26** | **Every send is bounded,** and returns on whichever of FOUR comes first: the shell is READY again (SS34's sentinel), a line matched an RE2 pattern the call supplied, output went quiet for an idle interval, or the wall bound expired. The result NAMES which one ended it, because they mean different things -- and `ready` ends a wait for a pattern that is never coming, which the three-bound version would have held to the bound |
| **SS27** | **ANSI sequences are stripped in `core/`, with no terminal-emulator dependency.** Stripping precedes the buffer and every match, and carries a partial sequence across reads: measured, a 128 KB burst arrived in 74 chunks at arbitrary boundaries, so a sequence split across two is the ordinary case and not the corner. Full-screen programs that paint with cursor motion are not supported, and the tool description says so rather than leaving it to be discovered. There is no echo-removal clause: SS33 turns the echo off, so there is none to remove. **BOTH ENCODINGS since batch 145**, found by S15's question and fixed here because the stripper is shared: every sequence has an 8-bit form, `_sequence_end` keyed on ESC alone, and all seven C1 introducers reached the agent's buffer and the user's screen while the ESC spelling of each was removed. Not a judgement about them -- they were never considered. The rule is the one this entry already states, that a control must not reach a terminal, and which of two spellings a sender chose was never part of it |
| **SS28** | **Container route only.** An open with no runtime is refused with the reason. A pipe-only session with no pty behaves differently in ways the model cannot see -- no prompt, block-buffered output, `isatty` taking another path -- which is the drift class §46 (EP6) and #157 are about. WSL joins in slice 3, where it was measured working |
| **SS29** | **The open call's approval covers its inputs,** and its prompt says so in words -- except that an input naming a protected path segment still asks, reusing `_command_touches_protected`. This is the existing policy shape: that check already sits above both the fallback opt-in and the `contained` opt-in in `_shell_approval_check` |
| **SS30** | **A control send (interrupt, EOF) needs no approval,** above the mode check and so ungated under `always` too. SS11 already ships `shell_kill` ungated -- destroying the whole session needs no human -- so interrupting one command inside it cannot need one, and it is the agent's only escape from a wedge. Measured: `\x03` frees both a `sleep 60` and a `cat` holding stdin, in about 48 ms |
| **SS31** | **An interactive session's end never wakes the agent on its own;** it is held and delivered with the user's next message, the route SS19 already built. With no prompt block (SS25), a wake would be a turn starting under the user's cursor |
| **SS32** | **Input text is never classified.** `cd`, aliases and a REPL mean the text is not an argv, so `classify_command` is not asked: the profile is synthesized `runs_code=True, writes=True, measured=True` and the session inherits the tier its OPEN call was approved at. Network is fixed when the session opens (NW4) |
| **SS33** | **The pty echoes nothing, and is sized** -- `stty -echo rows 50 cols 1000` with bash's line editing off. Measured (batch 100): the pty is 0x0, so readline has no width and a 200-character command echoes back as `\r<xxxx`, its horizontal-scroll marker. The plan's rule (strip the echo only when the output starts with exactly what was sent) correctly declines to touch that, which would have delivered the marker to the agent as output. Turning the echo off makes the problem not exist rather than parsing it back out, at any length; the sizing is belt and braces for a program that turns echo back on |
| **SS34** | **The prompt is a token this process minted,** so "the shell is ready for input" is a fact rather than an inference from silence. Measured: a 3-second command returns after 0.4 s of quiet with only its echo back, so quiet cannot be told from still-running; with a sentinel `PS1`, a finished command's output ends with it, a running one's does not, and a half-typed command sitting at `PS2` shows as quiet-but-NOT-ready, which is a wedge the agent must clear. It counts only at the very END of the buffer, so a command that prints the token is not a false ready. ITS LIMIT, measured and stated rather than papered over: with the echo off there is nothing on the stream when a command STARTS, so a prompt still standing from the last command is indistinguishable from an idle shell. A send therefore waits for the NEXT prompt and requires it to settle, which is right in every case but one -- a line typed while another command is still running is queued by the terminal, and if what it queues behind is silent the prompt between them settles and is reported as the answer. Separating those needs a terminal emulator, which SS27 declines to be, so the tool tells the agent not to send until it has `ready` |
| **SS35** | **The user enables WSL and the agent chooses it per call.** `allow_wsl_backend` joins the frozen posture, shipped `false`; when it is on, `shell`, `shell_background` and `shell_monitor` take `backend: "container" | "wsl"`. Two different questions with two different owners: whether this machine may run agent commands outside a container is the user's, and which command needs a Linux userland is the agent's. A process-wide switch would answer both at once and give up the container for every command in order to serve one |
| **SS36** | **The distro comes from config, never from the agent.** `wsl_distro: ''` means the first name `wsl.exe -l -q` lists, which is WSL's own default; a name that is not installed is refused with the installed names. A distro is a fact about the machine, not about a command -- and the list on the machine this was built on contains `docker-desktop`, which is Docker's own internal distro. Validated because `wsl.exe -d NoSuchDistro` exits `4294967295` and writes its complaint to STDOUT in UTF-16 (measured), so an unvalidated name fails in a way that reads as the command failing rather than the configuration being wrong |
| **SS37** | **A call that asked for WSL and cannot have it is REFUSED, never served by another backend,** and the refusal says which of the two it is -- the backend is turned off, or no distro answered. SS28's argument, on a second backend: the gap between what the approval prompt named and what actually ran is the drift class §46 (EP6) and #157 are about. `_unavailable_message` therefore answers a WSL call about WSL and never offers it the container's install instructions, which is the shape that makes a model retry the same call |
| **SS38** | **Everything the WSL route runs, runs in WSL -- `HOST_READ` included,** and the branch sits ABOVE `HOST_READ` in `_route` rather than below it. Measured: `cat /etc/passwd` asked for on WSL classifies HOST_READ, and the old ladder would have run it through `_run_inert` on WINDOWS against `C:\etc\passwd`, with whichever `cat` is first on the user's PATH -- which on the machine this was built on is a GnuWin32 one, so it would have run rather than failed. The tier keeps its whole meaning; what it must not do is pick a machine the call did not ask for |
| **SS39** | **The classifier learns nothing about WSL path forms.** Measured over a generated corpus resolved both ways -- `_within` on Windows against `realpath -m` in the distro -- there is no token that reads as inside the workspace on Windows and outside it in Linux. Every disagreement is the other way (`/mnt/c/<workspace>/notes.md`, `C:/Windows/win.ini`, `\etc\passwd` all read as outside on Windows and inside or outside consistently in Linux), which costs an approval prompt and never skips one. A second path resolver in the one module whose soundness rests on refusing to parse (G2) is what #157 came from. The cost is stated in the tool description, with "use paths relative to the workspace" |
| **SS40** | **A protected segment on the WSL route is REFUSED, not asked.** In the container `.venastine/` is mounted `:ro`, so a write fails with EROFS and a read is a documented risk a user may accept; on WSL there is no mount at all, a write SUCCEEDS against this harness's own authority files, and D17's hash notices only at the next launch. So the shell's usual answer is the wrong one here and the file tools' answer is the right one. The token check is exactly sound where it bites -- an INERT command carries no metacharacters, so `command.split()` IS the argv -- and a non-inert command meets a human on top. The gate returns "do not ask" for it, beside the `UNAVAILABLE` branch and for that branch's reason: a call that will be refused must not spend a human decision first |
| **SS41** | **WSL is UNCONTAINED (SS1, unchanged) and an enabled WSL backend is on the badge.** `unsafe_reasons()` gains its own pair, so the banner, the launch WARNING and the sidebar say it from one source (UN3). Its own pair rather than folded into the fallback's, because they are different weakenings: the fallback is the host when there is no container, and this is a Linux userland the agent can ask for while a container is running. Reported when it is ENABLED, not when it is used -- a badge describes what this process may do, and a user who reads it after the fact has read it too late. The approval notice says the same thing in the place the decision is actually made |
| **SS42** | **The WSL process gets the scrubbed environment, and `WSLENV` is not in it.** Measured, and it is a real leak rather than a theoretical one: Windows environment variables do NOT cross into the distro by themselves, but `WSLENV` names the ones that do and is itself inherited -- with `WSLENV=VEN_PROBE_SECRET` set in the parent, the unscrubbed run printed the secret inside the distro and the scrubbed one printed nothing. `_SAFE_ENV_KEYS` does not name `WSLENV`, so passing `env=_scrubbed_env()` is the whole fix, and `wsl.exe` still works without what it takes away |
| **SS43** | **INERT runs as an argv through `wsl.exe -e`; everything else through `bash --norc --noprofile -c`.** The argv half is EP5's rule on a new route and SS39 RESTS on it: `execve` does not expand `~` or `$HOME`, and a shell between the classifier and the executor would be the third tokeniser in the gap #157 came through twice. The no-dotfiles half keeps the container's property that what runs does not depend on a user's `.bashrc` -- measured: the shell reports NOT_LOGIN, zero aliases and no `BASH_ENV`. Measured alongside: seven adversarial argv strings (embedded quotes, backslashes, `%PATH%`, a trailing backslash, backticks, `$(id)`) round-trip byte-identically through `list2cmdline` and `wsl.exe`, so the quoting-bypass class of batches 37 and 39 does not reappear on this route |
| **SS44** | **WSL gets no resource limits, and no working-directory guesswork, and both are stated rather than papered over.** There is no `--memory`, `--cpus` or `--pids-limit` equivalent: they belong to the whole WSL VM, and a `ulimit` inside the shell is removable by the command it is meant to bound -- a control that reads as safety without being one, which is the failure SECURITY.md already names for the insecure fallback. The workspace is translated by `wslpath` and the POSIX path is what `--cd` is given, because `--cd` with an untranslatable Windows path does not fail: measured, `--cd \\127.0.0.1\C$` exits 0, warns on stderr and runs the command in the user's Linux HOME. Kill needs no process-group machinery -- measured, ending the Windows process ended both a foreground child and a backgrounded grandchild |
| **SS45** | **`_within` answers False for a link this platform cannot follow.** The hole, found by measuring rather than by reading: a symlink created inside the workspace FROM the distro is stored as an LX reparse point (`0xa000001d`) that Windows does not understand -- `os.path.exists` False, `os.path.islink` False, and `os.path.realpath` returns the path UNCHANGED rather than following it or raising. So `_within` answered True for a name that reads `/etc/passwd` in the distro: `cat escape` classified INERT, was AUTO-APPROVED under `tiered`, and returned the host's real password file. No analysis of the token's TEXT can see it, because the token is `escape`. The rule is the platform's own admission rather than a list of tags -- a component that `lexists` and does not `exist` is one whose lstat succeeded and whose stat did not, which for a path means exactly a link that could not be followed. Deliberately NOT "is a reparse point": a OneDrive placeholder is one, and its path means what it says. It applies on EVERY route, not only WSL, because `_within` answers one question and a predicate that answered it per backend would be the drift it exists to prevent |
| **SS46** | **The user enables SSH and configures the one host; the agent asks for it per call.** `allow_ssh_backend` joins the frozen posture, shipped `false`, and `backend` widens to `"container" | "wsl" | "ssh"`. The host is flat scalars -- `ssh_host`, `ssh_user`, `ssh_port`, `ssh_identity_file`, `ssh_remote_workspace`, `ssh_host_key`, `ssh_binary` -- every one a `HARNESS_AUTHORITY_KEYS` entry. SS35's split, unchanged: which machine this harness may reach is the user's question, which command needs it is the agent's. A named map of hosts is a later addition this shape does not block |
| **SS47** | **Authentication is a key file or a running `ssh-agent`, and the harness holds no secret.** `BatchMode=yes` and `PreferredAuthentications=publickey`, so `ssh` can never prompt on a terminal this process does not own -- an encrypted key with no agent FAILS and the refusal names `ssh-add`. Measured, and this is why it is a decision rather than a default: without `BatchMode` the same call hangs for as long as anyone waits. Not holding the secret is better than holding it safely, and the user already has an agent that does. SS3's secret subsystem arrives in slice 5 with sudo, its second consumer, which is also why it is not built here for one |
| **SS48** | **Nothing on the SSH route is auto-approved,** and it is ONE explicit step in the gate rather than a profile tuned to fail `auto_approved`. Two independent reasons, either sufficient. First, `_within` resolves against the LOCAL filesystem: on a remote it answers a true question about the wrong machine, and SS45 -- one slice old -- is what a path check that cannot resolve actually costs, which is not a loud failure but a confident approval. Second, ssh has no `execve` path (SS51), so the "argv with no shell" property that EP5 builds the INERT tier out of does not exist here at all. One step rather than a synthesized profile because the two opt-ins above the capability rule (`auto_approve_fallback` and `contained`) each answer BEFORE it, so a profile would have had to be tuned to lose three tests instead of one. `never` still means never (SS1): this widens no mode |
| **SS49** | **The remote's host key is PINNED in config, and an unpinned or changed key is refused.** `ssh_host_key` carries the `ssh-keyscan` line itself rather than a fingerprint, because a fingerprint is a hash and `known_hosts` needs the key; the `#` banner `ssh-keyscan` prints above it is ignored, so pasting the whole output works. The harness writes it to a file it owns and passes `UserKnownHostsFile` plus `StrictHostKeyChecking=yes`, never touching `~/.ssh/known_hosts` -- its trust set is exactly what the user pinned. No trust prompt and no trust store: the user is the enumerator (SS35), and a first-use prompt is a question a headless run has nobody to answer |
| **SS50** | **The remote is POSIX, disclosed rather than assumed.** The probe asks it what it is -- `uname -s`, `command -v bash timeout` -- once per process and bounded, and a remote that does not answer as POSIX is REFUSED rather than sent POSIX shell lines. This closes the register's "disclosure of the remote binary": the approval notice and the result name the host, so "it ran somewhere" is never the record. A **Windows OpenSSH remote is deferred and recorded** (owner, this round): its shell is not `bash`, there is no `timeout`, and its paths are not POSIX, so every line of this slice would be wrong there. It is a separate measurement, and a machine with no WSL to stand a test server up in is why the note is owed rather than the case being quietly assumed to work |
| **SS51** | **One quoting boundary, `shlex.quote`, and there is no argv mode on this route.** `ssh` joins its trailing argv with spaces and the remote LOGIN SHELL re-parses, so EP5's "argv, no shell" property -- which `_docker_argv` and `_wsl_argv` both keep -- cannot exist here. Stated rather than papered over, and it is the second reason for SS48. The command is quoted once and run through `bash --norc --noprofile -c`, keeping the other two routes' property that what runs does not depend on the remote user's dotfiles; `-F none` keeps the same property on the LOCAL side, where `ssh` would otherwise read a per-user config carrying `ProxyCommand`, `LocalCommand` or `SendEnv` from a path this harness cannot redirect. Verified with SS43's own corpus on this route, because a tokeniser nobody owns is what #157 was |
| **SS52** | **The remote working directory is REQUIRED and its failure is loud.** `ssh` has no `--cd`; the command is `cd -- <quoted> || { marker; exit 125; }` inside the one quoted string, and BOTH halves are checked -- 125 alone is inside `timeout`'s vocabulary (124/125/126/127) and a marker alone is a string any command may print. `ssh_remote_workspace` empty REFUSES rather than defaulting to the login home: SS44's `--cd` measurement is the precedent, and here it is worse, because a command that silently ran in the wrong place ran it on a filesystem this process cannot look at afterwards |
| **SS53** | **Bounds are what SSH actually offers, and what it does not offer is stated.** `ConnectTimeout`, and `ServerAliveInterval`/`ServerAliveCountMax` so a dead network ends a session rather than hanging it. The wall clock is the in-guest `timeout -k` (SS50 verifies `timeout` exists). No memory, CPU or pid limit -- SS44's rule on a third route, and here not even a `ulimit` to be theatre about, since the remote's resources are the remote's. **A kill does not reach the remote command, and that is measured and disclosed rather than fixed with a pty:** ending the local `ssh` leaves the far side running until the backstop fires, and `-tt` would end it at the cost of merging stderr into stdout and CRLF-ing every line. A process-group kill on the remote needs a second connection and the remote pid, and stays an OPEN item in the register below, where it already was |
| **SS54** | **`requires_network` is ignored on this route, and `.venastine/` is refused.** The network belongs to the remote and no `--network none` reaches it, so the field is a fiction here and the tool description says so instead of implying a control. The protected-segment refusal is SS40's answer reached by a different road: WSL is refused because it demonstrably CAN write this harness's own authority files, and SSH because nothing here can demonstrate that it cannot -- `ssh localhost` is this machine, a remote that mounts this one looks identical from here, and an unanswerable question is not a yes |
| **SS55** | **SSH is UNCONTAINED (SS1, unchanged) and an enabled SSH backend is on the badge,** with its own `unsafe_reasons()` pair for SS41's reason. Three weakenings now, and they are different in kind, not degree: the fallback is the host when there is no container, WSL is a Linux userland beside a running one, and this is a machine that is not this machine at all. The pair names what that means -- no isolation, no limits, credentials this harness did not issue -- and the one trap a model actually walks into: **`write` saves LOCALLY while the shell runs remotely**, so a file just written is not there |

| **SS56** | **One harness-held secret store, encrypted at rest under a master passphrase.** scrypt -> AES-256-GCM, at `~/.config/venastine/secrets.json`, written 0600 through `credentials.py`'s existing `os.open`-with-mode writer. **The property claimed, precisely:** the file is useless without the passphrase, so a shell the AGENT asks for -- on WSL, on SSH, on the host fallback -- reads ciphertext and nothing else. **Not claimed:** any defence against arbitrary in-process Python, which `security/posture.py` already concedes can rebind anything here; against a keylogger; or against a crash dump taken while the store is open. An OS keystore (DPAPI, libsecret, Keychain) was rejected for exactly the property that makes it convenient -- it decrypts for any process running as this user, and the agent's shell is a process running as this user |
| **SS57** | **`cryptography` becomes a declared dependency,** and this is bookkeeping rather than an installation: measured, it is already in the hard closure via `google-genai` -> `google-auth>=2.14.1` -> `cryptography>=38.0.3`, with no extra marker. What the declaration buys is that a dependency this project's security rests on is pinned by this project rather than by whatever `google-auth` resolves to. It adds one `THIRD_PARTY_NOTICES.md` row (Apache-2.0 OR BSD-3-Clause, permissive, so the no-copyleft claim holds) and a SECOND entry in the paragraph that said `google-re2` was the only dependency shipping compiled native code. A floor and a ceiling rather than an exact pin, like `rich`: an exact pin would fight `google-auth`'s own floor. Rolling an AEAD by hand is refused -- the stdlib has `scrypt` and no cipher, and this repository ships a `cryptography-verification` skill whose whole subject is not doing that |
| **SS58** | **A secret's NAME says which machine it unlocks.** `ssh.<host>.key_passphrase`, `ssh.<host>.login`, `ssh.<host>.sudo`, `wsl.<distro>.sudo`. Separate entries rather than one value per host, because they are consumed by different processes at different moments -- `ssh`'s own authentication, versus `sudo -S` on the far side's stdin -- and either can rotate without the other. `/secrets set` OFFERS to write one value to the paired name, so a stacked setup costs a keypress instead of a retyped password, and rotation stays a visible edit rather than one value silently breaking two things with one diagnosis. The name is built from `ssh_host`, not from the target, so editing `ssh_user` does not orphan the entry the user typed |
| **SS59** | **Asking for a secret is an AC1 request kind, not a sixth channel.** `SECRET` joins the five in `core/interaction.py`, with `SAFE_DEFAULTS[SECRET] = None`. Its own kind rather than a flag on `QUESTION`, because the KIND is what tells a shell how to RENDER and here the rendering IS the substance: a shell that ignored a flag would show the passphrase in clear while every plumbing test passed. None rather than `""`, because the empty string is what a dismissed modal, a torn-down screen and a shell with no branch all produce -- and an empty password handed to `sudo` or `ssh` is an authentication ATTEMPT made on nobody's behalf, which on a remote account is a step toward a lockout. BOTH shells render it (AGENTS.md's rule, audit #7): the TUI gets the first masked modal in this project, the CLI gets a masked read on its ONE stdin reader -- `getpass` is refused because it reads stdin itself, which is the second reader audit #100 exists to prevent |
| **SS60** | **Unlocked plaintext lives in process memory and nowhere else, and everything that is not "still working normally" locks.** The triggers: `/secrets lock`, quit, `atexit`, an exception escaping any `guarded()` block (BaseException, so a KeyboardInterrupt counts), the askpass listener's bad token / unrecognised prompt / over-budget / connection error / deadline, and the store file changing on disk under a running process. **A crash is a lock because there is nowhere else the plaintext is** -- and that sentence is only true if it is never on disk, never in an environment, never in an argv and never in a log, which are four TESTS rather than four claims. Plaintext is held in `bytearray` and zeroed on lock; **the limit is measured and stated rather than papered over**: `bytes()` and `AESGCM.decrypt` both return IMMUTABLE copies nothing can zero, so this shortens a window rather than closing one, and a crash dump taken while the store is open may still hold what was live. A refused AUTHENTICATION does NOT lock: one typo must not cost the master passphrase, and the attacker such a lock would defend against is not involved -- see SS63's quarantine instead |
| **SS61** | **A live secret VALUE is redacted from tool output unconditionally, whatever `redact_tool_outputs` says.** The master switch governs pattern GUESSES about other people's credentials, and a user who turns it off has chosen to see those raw. This is different in kind: a value the harness itself put into a process, coming back out of one, and handing it to the model is the harness leaking its OWN secret. It sits beside the depth cap, which `redaction_enabled()` already documents as staying fail-closed because it is structure rather than content judgment. Applied in `redact_output_text` -- above the switch, so both its consumers get it -- and again in `logging_setup`'s formatter, which is the fourth sink and the one that KEEPS what it writes. **Batch 144 made that one function rather than two copies, and found a fifth and sixth sink doing neither** (S07-01): `tui/app.py`'s log handler and its tool-error line applied the vendor patterns with NO value redaction, so the harness's own value reached the screen verbatim -- the exact case this decision calls unconditional. `redact_diagnostic_text` is the composition now, with five callers, and the two sites that had composed it by hand had also chosen opposite ORDERS (S07-05), which cost the tail of any stored value containing a vendor token. The values never leave `security/secrets.py`: the redactor calls it rather than asking for a list, so exactly one module holds plaintext |
| **SS62** | **A secret has no `__str__`.** It is carried in a wrapper whose `str`, `repr` and `__format__` are all the marker, which is unhashable, unpicklable, uncopyable and not JSON-serialisable. The bytes come out through ONE accessor, `reveal()`, which makes every real use greppable and every accidental one impossible. The cheapest control in the batch and the one preventing the largest class of leak, because every other control assumes the value stays where it was put. `reveal()` is named for what it does rather than called `value` so the call site shows that a copy was just made which `lock()` cannot reach |
| **SS63** | **SS47 is AMENDED, not discarded.** Its property was never `BatchMode` -- it was that **`ssh` can never prompt on a terminal this process does not own**. `BatchMode=yes` guaranteed that by refusing to prompt at all; `SSH_ASKPASS_REQUIRE=force` guarantees it by sending every prompt to a helper that answers immediately and cannot block. **With nothing stored for the host the argv is slice 4's, option for option and in order**, pinned against the literal `84c886b` shipped -- a user on key-and-agent auth is not moved by this slice at all. With something stored, `BatchMode` comes off (it suppresses askpass too, so the two are mutually exclusive), `NumberOfPasswordPrompts=1` bounds the retries within one method, and the preference list is `publickey,keyboard-interactive,password` because a server offering both serves the SECOND. **A refused connection that used stored credentials QUARANTINES them for the run** rather than being retried: measured, one refused call makes TWO authentication attempts, so retrying every command would walk a real account into a lockout at four attempts a call. The refusal names `/secrets set <name>` |
| **SS64** | **The secret reaches the askpass helper over a loopback connection authenticated by a single-use token, never in an environment variable.** `ssh` passes its whole environment to the askpass child, and that environment is readable by any process running as this user -- the property that got an OS keystore rejected for the store itself. So the environment carries a TOKEN and a port; the helper forwards `(token, prompt)`; the harness decides which secret answers and serves it. **The helper holds no secret and no policy** -- it is a pipe with a password on it, which is what makes it safe to leave in a temp directory. **What this buys, stated precisely rather than oversold:** a reader of `ssh`'s environment gets a token rather than a password and must then win a race during one connection, instead of reading a value at rest. Someone who can do that could have read the password at the moment it mattered anyway, so this is a real narrowing and not a boundary. **The listener is NOT one-shot**, and that is the correction the probe forced: a wrong password produces two asks despite `NumberOfPasswordPrompts=1`, because keyboard-interactive and password are separate methods with separate budgets, and a stacked host legitimately asks twice. It bounds the number of serves instead |
| **SS65** | **(slice 5b) A command the harness will run through sudo ALWAYS asks,** above both opt-ins, in every mode except `never` -- the same shape and position as SS48's SSH step. This amends SS3's "approval follows `shell_approval_mode`" for root specifically, and the reason is measured rather than argued: `AUTO_APPROVE_SANDBOX_FALLBACK` already answers for the ENTIRE WSL backend (`rm -rf /home` on WSL asks=False today, because `containment_for` returns UNCONTAINED and the fallback opt-in sits above the capability rule), so a root step below it would be dead code on the backend where root is most reachable. The same measurement corrects the WSL `unsafe_reasons()` pair, whose last sentence is untrue in that configuration |
| **SS66** | **(slice 5b) Sudo runs on WSL and SSH only,** through `sudo -k -S -p '' --` with the password on stdin -- SS3 unchanged, with `-k`. **The reason recorded here was WRONG and is corrected in batch 104:** `-k` does not stop a
password line reaching the command. What it buys is that one approval buys exactly one authentication,
so a ticket warmed by an approved command cannot quietly authorise a later one. The control that stops
the password becoming the command's input is SS72's stdin guard. The container is refused BECAUSE it already runs as root there, so sudo is neither installed nor needed and offering it would be a control that does nothing. The host fallback is refused and RECORDED rather than assumed: on Windows the host shell is PowerShell and `sudo.exe` elevates through a UAC consent dialog that cannot take a password on stdin at all, which is a different mechanism and a separate measurement |
| **SS67** | **The root step fires on the DECLARATION or on a literal escalation token, whichever comes first.** `declared_root(params)` is `declared_network`'s sibling -- only literal `True`, read off the model's raw input before Pydantic, for #157's reason -- and it is OR'd with a raw `command.split()` check for `sudo`, `doas`, `pkexec` and `su`. The OR is the whole point: MEASURED, `sudo apt-get install` on WSL answered `asks=False` under the fallback opt-in, so a step reading only the flag would be dead code exactly where root is most reachable. It is a TOKEN check and never a parser (G2), and it fails in the safe direction -- a command that merely mentions the word costs one prompt, the same trade `_command_touches_protected` already makes. It only ever ADDS a prompt: the harness supplies a password for a DECLARED call and for nothing else, so a spelling that slips past reaches a `sudo` with no password and fails |
| **SS68** | **No stored sudo password means the call is REFUSED, naming the entry.** `wsl.<distro>.sudo` and `ssh.<host>.sudo` (SS58), with the exact `/secrets set` line in the refusal, and read by the gate as "there is nothing to approve" rather than as a prompt (§32 A7). The store's contents are the opt-in for root and there is **no `allow_root_commands` key**: a second switch over one decision is the ratchet G3 removed, and "is there a sudo secret" is greppable in a way a config flag is not. **The cost, recorded rather than hidden:** a host with passwordless sudo cannot use `needs_root` at all, even though it would work |
| **SS69** | **Sudo wraps the SHELL, not the first word.** `sudo -k -S -p '' -- bash --norc --noprofile -c <command>`, so the WHOLE command line runs as root -- pipes, redirects and `&&` included. Prefixing only the first word gives the classic half-root surprise (`sudo echo x > /etc/f` writes as the user) and would make the approval notice a lie about what was approved. Argv mode is dropped on this path and that weakens nothing: argv mode exists so an AUTO-APPROVED inert command has no shell between the classifier and the executor (SS39/SS43), and a root command is never auto-approved |
| **SS70** | **A WSL one-shot gets `DEVNULL`, or a `PIPE` carrying only the password.** `_run_wsl` passed no `stdin=` at all, so the command inherited the harness's console -- measured, a command in the distro read a string written to this process's stdin. That is §29 N1's second reader on a route written before the rule. The rooted call gets a pipe the harness alone writes to, which is the reading of N1 slice 2 already made for an interactive session. The container, inert and host-fallback one-shots have the same gap and are **recorded, not changed**: they are not on this batch's route, and a shipped behaviour change to three of them is not something sudo's needs justify. **Since closed**: the host fallback got `DEVNULL` in batch 142, and the inert and container one-shots in batch 213 (#203) |
| **SS71** | **A refused sudo password is quarantined for the run, like a refused SSH credential.** `_note_ssh_auth_failure`'s shape and its reason: `passwd_tries` defaults to three, and a model that retries a wrong password walks a real account towards `pam_faillock` on the distributions that have it. The harness stops offering the value and says which entry to fix. **It does NOT lock the store** -- one wrong password must not cost the master passphrase, which is the trade SS63 already made |
| **SS72** | **The command behind sudo has its stdin explicitly closed, and THAT is the control.** `exec 0</dev/null; ` in front of the command inside the rooted shell. `sudo -S` reads stdin only when it must authenticate; under NOPASSWD it reads nothing and the password is then the command's own input -- measured on sudo-rs 0.2.13 AND classic Sudo 1.9.17p2, with `-k` and without it, on both the WSL and the SSH route. It costs nothing real: every one of these routes already hands a command DEVNULL, so the guard preserves that contract rather than changing it. It is absent when no root is asked, because a guard that cannot fire still reads as protection (batch 103's lesson, applied forward) |

### Adopted defaults (implementation-level; the owner may overturn any)

- A quit row for a thread whose turn is still in flight is recorded on the thread and written at its next
  turn start or resume, so it never lands between a `tool_use` and its `tool_result`.
- Wake rows are a `wake` transcript role in `META_ROLES`, retire the `venastine ›` label like `user`, replay
  as their header line, and are labelled `harness:` for the compactor.
- **Adjacent user-role messages are NOT merged** (amended in batch 94). The plan adopted a merge above the
  provider branch split. Measured against `core/memory.py`, a compacted thread already sends two
  consecutive user messages to every provider -- M8's summary, then the first turn of the kept tail -- so
  a wake row beside a user message is not a new shape on the wire, and a merge would have changed the
  request of every compacted thread for no case that needed it.
- After the wake limit, `/new`, `/threads` and `/resume` stay refused while sessions live; CLI EOF with live
  sessions kills and exits without asking.
- Session stderr is merged into stdout; a wake carries a shared tail up to `MAX_READ_CHARS` and up to 50
  matched lines per session with a count; the host-fallback session's `RLIMIT_CPU` is its effective
  timeout; the kill key is chosen by elimination against the live bindings and **always opens a picker,
  including for a single session** (amended in batch 97 -- this said "when more than one session is live",
  which made one key mean two things and put the destructive one on the case that needed no confirmation;
  a one-row list costs a keypress and removes the mistyped-key case, and until the panel lands it is also
  the only thing on screen that says what is running); the session view is redacted for display;
  `_viewing` widens to hold a session;
  the last 20 finished sessions are kept in memory; the listing, output and kill tools see only the caller's
  own thread's sessions; session containers carry a per-process label, `--sig-proxy=false` and
  `stdin=DEVNULL` -- amended in batch 100: an INTERACTIVE session's stdin is a PIPE. N1's reason
  survives the constant, because it is about a child INHERITING THE CONSOLE, and a pipe that only
  the harness writes to is not a second reader of the terminal.
- **The session panel is process-wide** (owner, batch 98), like the agent panel it sits under and like
  ctrl+b's picker. SS11 scopes the five TOOLS to the caller's own thread, which is a rule about what the
  model may touch; what the person may SEE is a different question, and a panel that hid a subagent's
  sessions would disagree with the kill picker about what is running.
- **A live session view polls its buffer on a timer** (owner, batch 98), under `_sync_view_poll`'s existing
  discipline: while the session is live and not one tick afterwards. Measured: the sink fires when a session
  MOVES -- starts, matches, finishes -- and not when it prints, so a background session's view would sit
  frozen between its first line and its last. Compared by the buffer's own character count, not by the length
  of the tail drawn, because a session past the tail bound has a tail that stops changing length while its
  content goes on moving.
- **A rebuilt view takes its command and rationale from the stored tool CALL** (owner, batch 98), and is keyed
  by call id rather than session id. Measured: the saved wake record carries only `{id, call_id, shape}` and
  the row's text carries the command but never the rationale, so the call -- the exact params the model sent
  -- is the only honest source for both, and it needs no widening of what is persisted. It also covers a
  session pruned from memory in the SAME process (SS12's twenty), so the in-process and after-restart routes
  are one route. Keyed by call id because a session id is a per-process counter: last week's `s1` is not this
  process's `s1`, and looking one up by id across a restart would draw a different session with confidence.
- **`ReplayEntry`'s fourth slot carries `(kind, call id)`** (batch 98), where it carried a bare id armed only
  for threads. A `▸ shell_background` line opens a session, which is read from the manager or rebuilt from
  the archive rather than replayed -- so the kind has to survive to the click, and deriving it there from the
  tool name would be the second copy the slot exists to prevent. `registry.opens()` is the one question both
  readers ask.
- **A `docker` command that is really Podman** (the podman-docker shim) is checked as Podman: its `info`
  output is Podman's, and SS24 would otherwise be skipped under the Docker name.
- **Slice 2's numbers** (batch 100), all measured rather than picked: a 600 s idle timeout; a 0.3 s
  quiet interval, against a measured 50 ms round trip; a `wait_s` of 10 s by default and 120 s at most,
  so a send cannot outlive the turn it is in; the sentinel is `VEN<8 hex>>`, minted per session. The
  wrapper is `script -qfec` inside the container rather than `docker run -t`: the pty is then made in
  the container, so the client never needs a real terminal and docker never mangles the stream.
- **An interactive session counts toward the 4-live cap but not toward the prompt block** (batch 100).
  They are two questions asked of one list: the cap is about resources, which an idle shell does hold,
  and the block is about whether the agent is waiting on work, which SS25 says it is not. `_live_locked`
  takes the kinds to count, and the two callers pass different ones.
- **`sandbox_docker_image`, `AGENT_SANDBOX_IMAGE`, `is_docker_available` and `_run_docker` keep their
  names**, and now mean the container route whichever runtime serves it. Renaming the key breaks
  `config_update.py`'s merge of a user's own value, and the function names are patched at about thirty-five
  test sites.

### Slices

0. **Podman** (SS22–SS24) -- BUILT, batch 93.
1. **Background and monitor sessions** on the container route and the host fallback (SS2, SS5–SS20).
   Foundations BUILT, batch 94: the RE2 pattern engine, the wake row, the session backends, the manager
   and the wake builder. The five tools, the subagent asleep in its spawn and the CLI's wait loop BUILT,
   batch 95. The TUI's BEHAVIOUR half BUILT, batch 97: the turn is a wake consumer (`consuming()` around
   the drain, the wait loop on the turn worker, held results delivered with the user's next message), the
   input block and its one refusal funnel, `/kill` and ctrl+b, and the quit confirmation (SS2, SS6, SS19).
   Until batch 97 a session could not be started from the TUI at all -- SS17 refuses a start with no wake
   consumer, and nothing under `tui/` had ever entered `consuming()`.
   The TUI's DISPLAY half BUILT, batch 98 (SS14, SS18): the sidebar panel fed by a `SessionActivity` sink,
   the tool-call line that opens the session it started, the live view polled from the manager's buffer, and
   the rebuilt view for a session this process no longer holds. **Slice 1 is complete.**
   It cost one widening below the TUI: `ReplayEntry` carries `(kind, call id)` where it carried a bare id,
   and `registry.opens()` is the one question both readers ask -- a `▸ shell_background` line could not
   otherwise be armed in a REPLAY, so a session opened until you restarted and then went quiet.
2. **Interactive sessions** (SS25-SS34) -- BUILT, batch 100. A shell held open inside the
   container with a pty, input sent to it and the reply read back, its state surviving across the
   agent's own turns. It is the first session kind whose stdin is not `DEVNULL`, the first that does
   not block the user's prompt, and the first whose end is held rather than woken for.
   Two things the plan assumed were wrong, and the probe found both before any code was written:
   the pty is 0x0 so a long command's echo comes back mangled (SS33), and a quiet return cannot be
   told from a command still running (SS34). Neither would have been caught by the tests, because
   both were in what the tests would have been written against.
3. **WSL** (SS35-SS45) -- BUILT, batch 101. A command, a background
   session or a monitor in the user's own Linux userland, asked for per
   call and refused unless the user turned the backend on. It is the
   first backend with NO isolation of any kind -- SS1 always said so,
   and building it is what made the sentence operational: uncontained
   for every tier, on the badge whenever it is enabled, and a protected
   segment refused outright rather than asked about, because the
   read-only mount that made "ask" tolerable does not exist here.
   Measuring first found a hole that was ALREADY OPEN and had nothing to
   do with WSL being a backend: a symlink the distro writes into the
   workspace is invisible to Windows, so `_within` vouched for a name
   that reads `/etc/passwd` and the command was auto-approved (SS45).
   `shell_interactive` does NOT reach WSL yet: its stream shape there is
   unmeasured, and batch 100 is the evidence that measuring it is a
   batch rather than a step in one.
4. **SSH** (SS46-SS55) -- BUILT, batch 102. A command, a background
   session or a monitor on another machine entirely, asked for per call
   and refused unless the user turned the backend on and pinned the
   host's key. It is the first backend where NOTHING runs without asking
   (SS48) -- every other one runs a read-only in-workspace command
   unasked, and the reason this one cannot is that "inside the
   workspace" is a question about a filesystem this process cannot
   resolve. SS45, one slice old, is the evidence for what a path check
   that cannot resolve is worth.
   Measuring first killed one design and corrected three lines: killing
   the local `ssh` does NOT end the remote command, and the pty that
   would fix it merges stderr into stdout and CRLFs every line, so the
   bound is the in-guest `timeout` and the gap is disclosed (SS53);
   without `BatchMode` an encrypted key with no agent hangs forever
   (SS47); and the scrubbed environment alone breaks Windows OpenSSH
   with an EMPTY stderr, which is SS36's shape exactly.
   The harness-held SECRETS are NOT here (owner, batch 102): this slice
   authenticates by key or agent and never holds one, and SS3's secret
   subsystem lands in slice 5, where sudo is its second consumer and it
   gets built once against two.
   `shell_interactive` does NOT reach SSH, and here the reason is
   measured rather than unmeasured: a remote pty is the only way to get
   a prompt back, and it is exactly what destroys the stream.
   Next: slice 5, sudo.
5. **The harness-held secret store** (SS56-SS64) -- **BUILT**, batch 103. `/secrets` holds named
   entries encrypted at rest under a master passphrase the user types once a session; an
   encrypted SSH key and a password-authenticated host both work, and a stacked
   `publickey,password` host works too. SS47 is amended rather than discarded: with nothing
   stored the argv is slice 4's, option for option, and with something stored the anti-hang
   guarantee moves from `BatchMode=yes` to `SSH_ASKPASS_REQUIRE=force`. The secret reaches
   `ssh` over a token-authenticated loopback connection and is never in its environment
   (SS64). Measuring first killed the one-shot listener -- a wrong password asks TWICE,
   because keyboard-interactive and password are separate methods with separate budgets --
   and corrected the prompt matcher, whose key prompt OpenSSH truncates mid-path.
   Next: slice 5b, sudo.
6. **Sudo** (SS3, SS65-SS72), the store's second consumer -- **BUILT**, batch 104. `needs_root` on
   `shell`, `shell_background` and `shell_monitor`; the harness prefixes `sudo -k -S -p '' --` on WSL
   or SSH and writes the stored password to stdin and nowhere else. A human is asked EVERY time, above
   both opt-ins, and the step fires on the command text as well as the declaration -- because the
   measured behaviour was that `sudo apt-get install` on WSL asked nobody. The container is refused
   for already being root (measured: uid 0, no `sudo` in the image) and the host fallback is refused
   and recorded. Measuring first corrected SS66's own stated reason: `-k` does NOT stop the password
   line reaching the command, a NOPASSWD rule does, and the control is SS72's explicit stdin guard --
   measured on two sudo implementations, with the flag and without it.
   §49 is complete.

Then background subagents as their own section (SS10). Built as §100 in batch 271.

### Gap register for the later slices

- **Interactive:** a hung read would wedge the turn, so every send needs a bounded wait. Input is not a
  command -- aliases, `cd` and a REPL mean the text is not the argv -- so every input is `runs_code`, and
  network is fixed when the session opens. The per-input gate is per tool call, so no deferred approval
  exists. The four that were open are CLOSED in batch 100: lifetime is an idle timeout beside the
  wall-clock cap (SS25); ANSI is stripped in `core/ansi.py` with no emulator dependency (SS27); Ctrl+C
  needs no approval (SS30); the live view is slice 1's, unchanged -- read-only, kill the only control,
  because a user typing into the agent's container desynchronizes the agent from a session it is still
  reasoning about.
- **WSL: CLOSED in batch 101.** SECURITY.md's claim is narrowed to the container route and the
  exception stated; `.venastine/` is REFUSED on this route rather than asked about (SS40), which is
  more than the register asked for and less than D17's hash would have had to catch; `ran_on` gains
  `wsl` and one `WHERE_RAN` mapping now serves both prose surfaces; INERT runs through `wsl.exe -e`
  as an argv (SS43); the workspace goes through `wslpath` and never through `--cd`'s own translation,
  which relocates silently (SS44); distro selection is a config key validated against the installed
  list (SS36); and the backend joins the frozen posture as `allow_wsl_backend` (SS35), on the badge
  (SS41). Still open, and recorded rather than decided: WSL1, whose filesystem and process semantics
  differ and which nothing here has measured; and an interactive session on WSL, which waits for the
  batch that measures its stream.
- **SSH: CLOSED in batch 102, except where noted.** `write`-saves-locally is disclosed in the tool
  description, the approval notice and the badge (SS55); network is always on and `requires_network` is
  stated to be a fiction here (SS54). **The register's own plan for "inside the workspace" was NOT
  adopted:** a lexical test against a configured remote directory is exactly the shape SS45 had just
  closed, so nothing is auto-approved at all (SS48), which needs no remote path resolver and is the
  stronger answer. INERT tokens do NOT reach the remote single-quoted as its own case -- there is no
  INERT case here -- but the quoting itself is as the register expected, and measured: one
  `shlex.quote` boundary, ten adversarial tokens byte-identical (SS51). Host keys are PINNED in config
  rather than trusted at a prompt (SS49), which the register asked for and the owner overturned this
  round for a reason the register did not have: a first-use prompt cannot be answered headless.
  `ssh localhost` being the host is why a protected segment is refused (SS54). The connection library
  question is answered by not taking one -- the system `ssh` as argv, no new dependency, and therefore
  no change to `THIRD_PARTY_NOTICES.md`; multiplexing turns out not to matter, since a session holds one
  connection for its life and key/agent auth re-prompts for nothing. The host configuration's shape is
  one host in flat scalars (SS46). Disclosure of the remote binary is SS50.
  **Still open, and recorded rather than decided:** process-group kill on the remote, which needs a
  second connection and the remote pid -- measured, the local kill does not reach it and the in-guest
  `timeout` is what bounds it (SS53); a Windows OpenSSH REMOTE, whose shell, tools and paths are none
  of the things this slice sends (SS50); the harness-held secrets, moved to slice 5 with sudo; and an
  interactive session over SSH, refused on a measured basis rather than an unmeasured one.
- **The secret store: CLOSED in batch 103** (SS56-SS64). Everything the register asked for is
  built: a request kind through `core/interaction.py` (SS59), both shells rendering a masked field,
  redaction by VALUE whatever `redact_tool_outputs` says (SS61), process memory only and cleared at
  quit (SS60). Two things the register did NOT ask for and the owner did: it is **encrypted at
  rest** under a master passphrase (SS56), and **SSH login passwords and key passphrases are in it
  too** (SS63) rather than waiting for sudo, because stacked `publickey,password` auth is a real
  configuration and the two are one security class. **Still open, and recorded rather than decided:**
  migrating the EXISTING plaintext credential stores (`providers.json`, `.env`) behind the same
  [`providers.json`'s half BUILT differently in §124, batch 298: an encrypted store unlocked by
  the OS keystore, or a passphrase where none answers; `.env` is still open]
  passphrase, which is a different decision with a different cost -- it would put an API key behind
  a prompt on every launch; and an idle re-lock timer, declined by the owner in favour of the
  explicit lock plus SS60's triggers.
- **Sudo: CLOSED in batch 104** (SS65-SS72). Everything the register asked for is built, and one thing
  it asked for was wrong: it said `-k` stops a cached ticket passing the password line to the command,
  and that is not what `-k` does. The register's own sentence was carried forward from SS66 and both
  are corrected -- the trigger is a rule that needs no authentication (NOPASSWD), `-k` does not help,
  and SS72's explicit `exec 0</dev/null;` is the control. Separate values for WSL and SSH are SS58's
  naming, unchanged. There is no badge ENTRY for sudo and deliberately so: root is always-ask, so it
  is not a weakening the badge should list, and whether a sudo password is stored is mutable at
  runtime, which UN1 keeps out of the frozen posture. The two backend pairs gained a clause instead.
  **Still open, and recorded rather than decided:** sudo on the host fallback, which on Windows means
  `sudo.exe` and a UAC consent dialog that cannot take a password on stdin -- a different mechanism and
  a separate measurement; and a passwordless-sudo host, which SS68 refuses rather than serves, because
  the stored secret is what turns root on at all.
- **Docker rootless on cgroups v1** ignores limits the same way SS24 describes for Podman, and is not checked.
  Recorded, not decided.

### Rejected

- **A Python `re` pattern engine,** for the GIL measurement above.
- **A `tool_approvals` field for the start tools** (SS16).
- **A third copy of the routing ladder** for sessions: `containment_for` and `run_sandboxed` are already one
  decision written twice (EP6).
- **`tool_call_id` on a wake row.**
- **Treating WSL or an SSH host as contained,** and **auto-filling sudo prompts.**
- **An SSH connection LIBRARY** (batch 102). `paramiko` is LGPL-2.1 and `asyncssh` EPL-2.0, either of
  which would be the first copyleft entry in a `THIRD_PARTY_NOTICES.md` that asserts every dependency
  is permissive, and both put a crypto stack inside this process. The system `ssh` as argv is the same
  discipline `_docker_argv` and `_wsl_argv` already use. What a library would have bought -- one
  persistent connection -- is worth less than it sounds: a session holds one connection for its whole
  life either way, and key/agent auth means a one-shot command's extra handshake prompts for nothing.
- **A lexical remote-workspace check** to give SSH an auto-approved tier (SS48).
- **An `allow_root_commands` config key** (batch 104). Root needs an off switch and it has one: the
  stored password. A frozen-posture flag over the same decision is the ratchet G3 removed, and it
  would have been a switch a reader could set to `true` without ever being asked for a password --
  two controls, one of them decorative.
- **Prefixing `sudo` to the first word only** (batch 104), which is what a reader expects
  `sudo <command>` to mean. It produces the half-root surprise -- `sudo echo x > /etc/f` writes as the
  unprivileged user -- and it would make the approval notice untrue about the thing that was approved.
- **Reading `sudo` out of the command text and supplying a password for it** (batch 104). The token
  check exists to ADD a prompt, never to arm anything: a harness that answered any `sudo` it spotted
  would be feeding a held password to a line it did not construct.
- **Trusting `-k` to keep the password away from the command** (batch 104), which is what SS66 and the
  gap register both said it did. Measured false on two sudo implementations.
- **An OS keystore for the secret store** (batch 103). DPAPI on Windows, libsecret and Keychain
  elsewhere would need no passphrase and would work headless. They were rejected for the property
  that makes them convenient: they decrypt for any process running as this user, and the agent's
  own shell on WSL, SSH or the host fallback is a process running as this user. It would have
  defended against a stolen backup and not against the threat this harness actually has.
- **`ssh-add` to unlock an encrypted key** (batch 103), the obvious alternative to askpass for the
  passphrase. It mutates the user's agent past the harness's lifetime -- the key stays loaded after
  the process exits -- and askpass needs no such side effect. The existing agent path keeps working
  untouched for anyone already using it.
- **A one-shot askpass listener** (batch 103), killed by measurement: one connection makes more than
  one prompt.
- **Taking a password from `--secrets set <name> <value>`** (batch 103). An argv is readable by every
  process on the machine and lands in the shell history, so the value would have leaked before the
  store ever encrypted it. Every value is read at a masked prompt.
- **A pty (`-tt`) to make a kill reach the remote** (SS53): measured, it merges stderr into stdout and
  CRLFs every line, so it would pay for termination with every command's output shape.
- **Podman as a separate backend.** It serves the same route with the same argv, measured.
- **Qualifying the image only under Podman,** which is a silent rewrite of a configured value (SS23).

### What slice 0 costs, stated

- With Docker missing or stopped, launch pays for up to two probes, each bounded at 10 s, once per process.
- A rootless Podman that cannot enforce the limits is refused rather than used, so that machine has no
  container route until its cgroups are fixed.
- Unmeasured: Podman on Windows (`podman machine` and `C:\` bind paths), rootless cgroups v1, and SELinux
  relabelling of bind mounts.

---

## §50. Declared network for a shell command

**Added in batch 96, from an owner report**, and recorded rather than built: the batch was scoped to CI and
two transcript defects. It is the first §49-adjacent section because it is the same subject -- where a
command runs and what it is allowed to reach -- and because it must cover the session tools §49 just built.

### What was measured (2026-09-17)

- `_needs_network` is a **lexical** test: it reads the command's tokens against
  `config.network_allowed_commands` (14 words -- `pip`, `curl`, `wget`, `git`, `npm`, `apt`, `cargo` and so
  on) and answers from the words alone. It refuses to parse, deliberately (G2).
- A command it DOES recognise is never auto-approved: `network=True` makes the tier `SANDBOXED_NET`, and
  `auto_approved` returns False under `contained` and `tiered` alike. That half works.
- A command it cannot see -- `python3 - <<EOF ... urllib.request ...`, an inline `node` fetch, a script that
  opens a socket -- profiles `network=False`, is **auto-approved** under `contained`, and then runs under
  `--network none`. The user is never asked, so there is no answer they could have given.
- The model is never told. `shell`'s schema describes where a command runs and says nothing about egress, so
  a failed connection reads to the agent as a broken network rather than a withheld one.

### Decisions (NW1-NW5)

| # | Decision |
|---|---|
| **NW1** | **The agent declares intent with a `requires_network` boolean**, beside `rationale`: a thing it states, not a thing the harness infers from text it has refused to parse |
| **NW2** | **The flag is OR'd into the existing single `network` fact, never an override.** `network = _needs_network(...) or requires_network`. It can only ADD egress, so a model cannot clear the flag on `curl` to dodge a prompt, and the one fact keeps its two consumers (the gate and the runner) reading the same value -- the property #157 cost us when they drifted |
| **NW3** | **Nothing new gates it.** Once the fact is true the existing ladder does the work: tier `SANDBOXED_NET`, `auto_approved` False under `tiered` and `contained`, so a modal appears exactly where the settings allow one. Under `never` nothing asks and under `always` everything does, which is the owner's "only force a modal where the user's settings would have produced one" |
| **NW4** | **The session tools take it too** (owner's addition). `shell_background` and `shell_monitor` classify through the same `classify_command` and `start_sandboxed` already passes `profile.network` into the container argv, so the flag reaches a session unchanged. Interactive inherits it in slice 2, where network is fixed when the session opens |
| **NW5** | **The schema says what the flag means**, because a parameter the model cannot see the point of is one it will not set: that a command needing the network must say so, and that without it the command runs with networking off |

### Gap register -- closed in batch 99

- Threads through `classify_command` and its three production callers (`shell.run`, `shell._shell_approval_check`
  and the session start handler), which must agree or the gate and the runner diverge again. **Done**, and
  measured: `run_sandboxed`'s `if profile is None` fallback is a fourth site, but it has no production
  caller (`shell.run` is the only one and it always passes a profile) and it never sees a tool's params,
  so it stays the conservative answer.
- The approval notice should say that egress was REQUESTED, not merely that the tier needs it. **Done**:
  the reason gains "and the call declared it needs the network".
- Open: whether a declared-network command that the detector also recognises should read any differently on
  the prompt (probably not -- one fact, one sentence). **Settled as written** -- when the detector already
  recognised the command the prompt reads as one sentence, and the extra clause appears only where the
  declaration is the reason the fact is true.

### What was built (batch 99)

- **`declared_network(params)` is THE coercion**, and a function rather than a `.get()` at each site. The
  gate reads the model's tool-call input before Pydantic has validated anything, so the value may be any
  JSON; only literal `True` counts, because the flag can only ADD egress and a lenient coercion would let
  `"false"` grant network. The param models use `StrictBool`, so a string is refused at run time with an
  error naming the field and nothing executes -- the gate and the runner cannot end up disagreeing about
  what ran, which is the property this section exists to keep.
- **The declaration is OR'd in on an UNMEASURED profile too.** NW2 says the flag can only add, with no
  exception, and an exception would be one more rule to remember for two profiles that always ask a human
  anyway.
- **Measured through the real gate: `contained` is the mode where the flag changes the approval answer.**
  Under `tiered` a non-inert command already asks because `runs_code` is true (§48, CE1), so there the
  declaration changes the tier, the argv and the prompt but not whether a human is asked. Under `never`
  and `always` the mode still decides, which is NW3's whole claim.

---

## §51. Paging for network tool results

**Added in batch 96, from an owner report**, recorded rather than built.

### What was measured (2026-09-17)

- `fetch_url` returns `body[:5000]` with a `truncated` flag and **no offset**, so there is no second page to
  ask for. A second bound sits under it: `MAX_CONTENT_BYTES = 65_536` stops the read, so even with an offset
  nothing past 64 KB exists to page into without fetching again.
- `arxiv_search` **hardcodes `"start": 0`** -- the arXiv API's own paging parameter -- and caps each abstract
  at `MAX_SUMMARY_CHARS = 600`.
- `web_search` caps each snippet at `MAX_SNIPPET_CHARS = 300`.
- The workaround the agent is left with is a raw HTTP request through `shell`, which is the surface §50 is
  about: it converts a reading task into a code-execution one.

### What was measured before it was built (batch 105)

Every slice of §49 had an assumption killed by its probe, and §51 kept the record: **two of the four
decisions above are corrected by measurement rather than implemented.**

- **A re-fetch is not always a seek, and the first measurement of it was wrong.** Fetching three URLs
  twice BACK TO BACK reported all three byte-identical -- a measurement taken over milliseconds, which is
  not the interval a model pages over. One of the three also returned 126 bytes, an error page rather than
  the article, and calling that "stable" measured nothing. Re-measured across **45 seconds** with five
  real URLs and a guard against a body too short to be the page: four identical, and
  `news.ycombinator.com` **not**. Its first difference landed at byte 2,019 -- inside page 1 -- and the
  text at 5000..10000 differed between the two fetches. A model that read page 1 and asked for page 2
  would have been handed two halves of two different documents, spliced at an arbitrary point, with
  nothing in the result able to say so. A news front page is exactly what a research run reads.
- **Paging by re-fetch costs the document once per page.** 14 pages of an 88 KB `docs.python.org` page is
  1.2 MB off the wire to read 65 KB; `bbc.com/news` is 382 KB a page, 5.3 MB for the same 65 KB.
- **The byte cap bites on ordinary pages, not pathological ones.** `docs.python.org/3/library/os.path.html`
  is 88,230 bytes against a 65,536-byte read limit, so roughly a quarter of it is unreachable; `bbc.com/news`
  is 381,981 bytes, of which 17% is reachable. Whatever the cap is set to, the result has to say when it bit.
- **The cap splits a multi-byte character.** `_bounded_body` slices RAW bytes, so a 3-byte character
  straddling 65,536 decodes to one U+FFFD under `errors="replace"`. True before §51; §51 puts it at a
  boundary the model sees.
- **arXiv's `start` does what PG3 assumed.** `start=0` and `start=5` over `all:transformer attention`
  returned disjoint id sets -- zero overlap -- and the feed carries `opensearch:totalResults` (261,387),
  `startIndex` and `itemsPerPage` beside the entries. So a result can say how many papers it did NOT
  return, which is what PG4 needs and what a count of what came back cannot give.
- **`web_search` CAN page, which PG1-PG4 assumed it could not.** `ddgs 9.14.4` takes `page: int = 1` on
  its search path and accepted it live. **But its pages are not a partition:** page 2 of a live query
  overlapped page 1 by one result, where arXiv's `start` overlapped by none. The two providers get
  different wording and neither claims the other's property.
- **`source_corpus` DROPPED page 2, and this was reproduced before it was fixed.** Driving `SourceCorpus.add`
  with a page-1 then a page-2 `fetch_url` result returned 1 and then **0**: `_store` keys by URL and keeps
  the longest text, and `len(existing.text) >= len(cleaned)` is 5000 >= 5000. The near miss is worse than
  the miss -- a page 2 one character longer REPLACED page 1 outright, leaving the corpus holding the middle
  of a document and attributing it to the whole URL. Nothing in PG1-PG4 mentions this, and it is the defect
  that would have made paging worthless: the model reads four pages and the grounding pass scores the first.

### Decisions (PG1-PG9)

| # | Decision |
|---|---|
| **PG1** | **Mirror the `read` tool's shape**, which already solved this for files: an `offset`, a count clamped to a maximum with a NOTE rather than an error, and a message naming the offset to use next. One paging vocabulary across the tools that have one |
| **PG2** | **`fetch_url` gains `offset`**, and `MAX_CONTENT_BYTES` rises with the reachable window so the byte bound cannot silently cap the page count. The cost is stated to the model: a page is a re-fetch, not a seek into something already held. **CORRECTED IN BATCH 105 ON BOTH COUNTS -- see PG5 and PG6.** The re-fetch was measured to splice two different documents together, and raising the byte cap would have weakened a security bound (§31 H7, #55) to buy convenience. The offset is the half that survives |
| **PG3** | **`arxiv_search` exposes `start`**, which the provider already implements, so paging results costs nothing but the parameter. **Measured true, and it extends further than it was written:** `web_search`'s provider implements paging too (`ddgs` takes `page`), which this record assumed it did not -- so that tool gains one on the same reasoning, with the measured caveat that its pages overlap where arXiv's do not |
| **PG4** | **A truncated value says how to get the rest.** The present `truncated: true` tells the model something was lost and nothing about how to recover it, which is what sends it to the shell |
| **PG5** | **A page comes from a HELD body, not a second fetch, and this AMENDS PG2.** `offset=0` always issues the request and refreshes the entry; `offset>0` reads it. PG2's reason was never wrong about the cost, it was wrong about the correctness: a re-fetch of a page that moved makes `offset=5000` a splice of two documents, and no key in the result could have said so. Measured on `news.ycombinator.com` across the interval a model actually pages over. Reuses `_net_common.TTLCache`, which both other network tools already carry, so no new machinery and no new dependency, and the held body costs at most the byte cap per URL for 300 s. Keyed by BOTH the requested spelling and the one that answered, because a redirect means the model may page with either. **`is_url_permitted` still runs on every call, cache hit included** -- a cache consulted before the blocklist is a blocklist with a hole in it, reached by a second call rather than by a redirect, which is #54 one layer up |
| **PG6** | **`MAX_CONTENT_BYTES` does NOT rise, and this DECLINES PG2's first clause.** 65,536 bytes is a security bound (§31 H7, #55) whose own comment says "the only thing that actually bounds this is refusing to read past a cap"; a cap raised whenever it is inconvenient is not a cap. What PG2 was actually protecting against -- a byte bound silently capping the page count -- is fixed by saying so, which is cheaper than removing the bound. Paging reaches every page INSIDE the window, and at the edge the result says the document was cut at the read limit and no further page exists, rather than naming an offset that would return nothing (§32 A7's burn-a-turn class). The cost is stated rather than hidden: measured, roughly a quarter of an ordinary `docs.python.org` page and 83% of `bbc.com/news` is past the bound and stays unreachable |
| **PG7** | **The corpus CONCATENATES pages for one URL.** `_store` learns that a `fetch_url` result carries an offset and extends the held text instead of competing with it on length, bounded by the existing `MAX_DOCUMENT_CHARS` -- whose own comment already says it is "not a second truncation of the tools that exist". Not in PG1-PG4 at all, and without it paging is worthless: measured, page 2 was DROPPED and the grounding pass would have scored page 1 however far the model read. One URL still means one document, so `output_writer`'s sources directory and the citation attribution are untouched. Overlap is one subtraction against the highest absorbed offset, held in the SOURCE's character positions and not in held characters -- the two coincide at offset 0, which is why the distinction has to be stated rather than discovered |
| **PG8** | **A per-item truncation names its recovery route, which is PG4 made concrete.** An arXiv abstract cut at 600 characters and a search snippet cut at 300 carried NO marker at all, so "the paper does not mention X" and "the first 600 characters do not" read identically to the model. Each gains a flag, and the abstract gains the abs URL -- a route `fetch_url` can take. **The caps do not move.** They bound model-facing text from a source nobody here wrote, which is #131's lesson, and a knob to raise them would be a switch over a decision already taken (G3) |
| **PG9** | **A page parameter is part of the cache key.** `arxiv`'s key was `keywords|category|max_results|sort_by` and `web_search`'s `query|num_results`. Adding a parameter that changes the response without adding it to the key serves page 1 to every request for page 2, silently -- the collision `_net_common`'s own docstring warns about between the two tools, arriving instead between two pages of one query. The same batch fixed the matching test-isolation hole: neither cache was cleared between tests, so a test could be served an entry an earlier one left |

### Gap register -- closed in batch 105

- **The result shape held.** `fetch_url` added `offset`, `chars_available` and `message` and changed
  nothing: `url` and `content` are what `source_corpus._add_fetch_url` reads, and `truncated` computes
  to precisely what it did before at every size on both sides of the page boundary. The register's
  constraint was the right one; what it did not anticipate is that the breakage would be SEMANTIC rather
  than structural -- the same URL now returns different text per call, which is what broke the corpus.
- **The caching question is DECIDED, and against the register's framing.** It asked whether a page should
  be cached to save a second fetch, i.e. treated it as a cost question. Measured, it is a correctness
  question first: a re-fetch of a page that moved returns a page 2 that does not continue page 1. PG5
  holds the body for 300 s in one process, keyed by both URL spellings, and the memory cost is bounded by
  PG6's refusal to raise the byte cap -- the two decisions bound each other.
- **A secret split across a page boundary is rejoined by the concatenation, and redaction cannot see it.**
  `redact_output_text` runs per page, as it ran per document before -- so a credential spanning
  characters 4,990 to 5,010 is half in page 1 and half in page 2, and PG7's append puts them back
  together in the corpus. Recorded because the corpus is now the one place in the system where the halves
  become adjacent, which was not true before §51. **CLOSED IN BATCH 106 (§52), and the fix is not the one
  proposed here.** This entry proposed re-redacting the whole held text on every append; §52 redacts at
  the PRODUCER instead, so the halves never exist to be rejoined, which also fixes the two tool results
  the model itself reads and which this entry conceded no corpus-side fix could reach. Its claim that
  "neither half matches a pattern" is corrected there too: measured, it is true of seven of the ten
  patterns and false of the three whose quantifiers are open-ended.
- **The held body cache is not swept.** `TTLCache` expires on READ and never sweeps, which is the shape
  both other network tools already have -- but they hold result lists and this holds bodies, so the cost
  of the same design is different. A run touching many URLs accumulates up to the byte cap for each until
  something reads the key again, and nothing reads a key nobody pages. **CLOSED IN BATCH 106 (§52, RB5
  and RB6):** a sweep on write, and an entry cap, both in the shared class. This entry said the eviction
  policy was "a decision about a cache this batch only needed to make correct", which was the right call
  at the time and is what made it a one-paragraph decision rather than a rushed one.
- **Still open, and recorded rather than decided:** a reachable window larger than 65,536 bytes, which
  would need the security bound re-argued rather than raised (PG6), and is the owner's call rather than a
  batch's; `web_search`'s overlapping pages, which are the provider's behaviour and are disclosed rather
  than corrected, since de-duplicating across pages would mean holding a result set the tool does not
  otherwise keep; and a cross-run or on-disk page cache, deliberately not built -- the held body is
  process-local and expires, like the two caches beside it.

---

## §52. Redact before the cut, and a bound on the held body

**Built in batch 106**, from §51's own gap register. Both entries it left open turn out to be the same
mistake seen twice: §51 introduced a **cut** and a **retention**, and left the first in the wrong order
and the second without a bound.

### What was already decided, twice, before §51 got it wrong

This is not a new principle. The repository had locked "redact before you cut" on two other surfaces, and
one of them states the exact mechanism that defeats the redactor:

- `AGENTS.md`: **"The param digest is redacted BEFORE truncation. ... Truncating first cuts a credential
  below the 20 characters its pattern needs."**
- `tui/app.py`'s diff block runs redaction **"on the WHOLE texts, because the redactor works on whole
  strings and a secret that reached the block would be just as readable split across two wrapped rows as
  on one"** -- with its own measured example: `ci:pw@host` is untouched alone and redacted inside
  `https://ci:pw@host`, because the userinfo pattern anchors on `//`. More context means more redaction.

§51's paging is a third cut, and the first to put the redactor after it.

### What was measured (batch 106)

- **The leak is real, reproduced END TO END before anything was changed.** A `ghp_` token planted at
  characters 4,980-5,020 was driven through the real `registry.dispatch` -- so through
  `check_output_policy`, the redactor's actual caller -- for page 1 and page 2, and both results were fed
  to a real `SourceCorpus`. Page 1 ended `...piscing elghp_a1B2c3D4e5F6g7H8`, page 2 began
  `i9J0k1L2m3N4o5P6q7R8lorem ipsu`, **neither carried a redaction marker**, and the corpus held the token
  whole at character 4,980 of a 10,000-character document. `artifact_entries()` carried it too.
- **Which is to say: to `sources/<sha256>.txt` and to the embedding provider.** `output_writer._write_sources`
  writes `document["text"]` to that file under a docstring calling it "the text itself, redacted", with
  `PERSIST_SOURCE_TEXT` defaulting to `True`; `source_scoring.source_passages` chunks the same text into
  the windows `EmbeddingScorer` sends to `client.embeddings.create`. The rejoined credential went to both.
- **All ten patterns are defeated, and NOT in the same way.** Sweeping every interior cut position:

  | Pattern | Cuts leaving the whole secret in the clear | Rate per boundary |
  |---|---|---|
  | `ghp_…{36}` | all 39 | 0.78% |
  | `AIza…{35}` | all 38 | 0.76% |
  | `<password>…</password>` | all 34 | 0.68% |
  | `-----BEGIN … PRIVATE KEY-----` | all 30 | 0.60% |
  | `password = "…"` | all 26 | 0.52% |
  | `AKIA…{16}` | all 19 | 0.38% |
  | `sk-ant-…{20,}` | 26 of 60, offsets 1-26 | 0.52% |
  | `sk-…{20,}` | 22 of 30, offsets 1-22 | 0.44% |
  | `//user:pass@` | 18 of 46, offsets 7-24 | 0.36% |
  | `xox[baprs]-…{10,}` | 14 of 27, offsets 1-14 | 0.28% |

  The fixed-length tokens, the PEM literal and both credential shapes are defeated by EVERY interior cut,
  because a prefix of a fixed-length token is not that token. The three open-quantifier patterns are
  defeated only near their head -- past that a long enough prefix still matches on its own, which leaves
  `[REDACTED]` followed by the token's tail in the clear: a signpost rather than a clean miss. §51's gap
  register said "neither half matches a pattern"; that is true of seven of the ten.
- **Producer-side redaction is cheaper than what it replaces, for the case that matters.** Redacting a
  whole 64 KB body once is **1.75 ms**; redacting its fourteen pages separately is **2.23 ms**, and one
  page is 0.20 ms. So the worst case -- a model that reads page 1 and stops -- pays **+1.54 ms**, against
  a `REQUEST_TIMEOUT_S` of 8,000 ms and a real network round trip. A fully paged document is 0.48 ms
  faster than before.
- **The cache grows and releases nothing.** 100 `fetch_url` fetches of a capped page held **6.3 MB**, and
  not one entry was ever dropped: `TTLCache` expired only inside `get`, and nothing read those keys again.
  A stale entry ten thousand seconds past a 300-second TTL stayed resident through a write to a different
  key. Per entry the cost is bounded at ~64 KB whatever the encoding -- 21,845 chars for CJK, 16,384 for
  astral -- and a redirect's two keys share one `str` object rather than copying it, so **the entry count
  was the only unbounded dimension**. `MAX_ITERATIONS` is 50, which bounds a pass and not a process.
- **Redaction does not disturb the multi-byte boundary.** 65,536 is not divisible by 3, so a CJK body
  decodes with a U+FFFD at its last character; `redact_output_text` leaves the string byte-identical.
- **Cross-run reuse is consistent, not a defect.** The cache is process-scoped, so a resumed thread can
  page a body an earlier run fetched -- but only inside the 300 s TTL, and `is_url_permitted` still runs
  on that call. That is exactly the freshness contract PG5 states. Recorded so it is not re-investigated.

### Decisions (RB1-RB7)

| # | Decision |
|---|---|
| **RB1** | **`fetch_url` redacts the whole body BEFORE it is cut or held.** One `redact_output_text` call on the decoded body, above both the cache and the slice, so the redactor sees the document exactly once while it is still one string. Everything below that line -- the held copy, page 1, and every page a later offset cuts out of it -- is a slice of already-clean text. Not a new principle but a third application of one the record already carries twice; §51 is the first place it was applied in the wrong order |
| **RB2** | **`fetch_url` reports its own redaction, once per fetch, naming the URL and never the match.** Redacting at the producer means `check_output_policy` finds nothing left to alter, so #49's "nothing this function does is silent" would stop covering this tool with nothing to announce that it had. One line at the fetch is better observability than what it replaces -- a fully paged document previously warned up to fourteen times, once per page -- and it keeps that function's own rule about never echoing what was found, since saying so would put the credential in `app.log` and every sink a WARNING reaches. The URL is named because it is what makes the line actionable, and `logging_setup`'s formatter redaction is the sink-side guard for a URL carrying userinfo, exactly as it already is for the `fetch_url failed for %s` line |
| **RB3** | **Every offset the tool speaks is a position in the REDACTED body, and that is the only position space it exposes.** `offset`, `chars_available` and the message all count redacted characters. Self-consistent, because a caller only ever passes back an offset the tool named. Two consequences stated rather than left to be discovered: a document containing credentials reports a smaller `chars_available` than its source has, and the same URL reports different totals with `REDACT_TOOL_OUTPUTS` on and off |
| **RB4** | **`source_corpus` gains nothing, and this DECLINES §51's own proposed fix.** The register proposed re-redacting the whole merged text on every append. RB1 removes the need -- a `fetch_url` page now arrives already clean, so the corpus's entry-side pass is the no-op its docstring always described -- and re-scanning up to 20,000 characters per page would buy no coverage while still leaving unfixed the model's own two tool results, which the producer-side fix does close. The entry-side pass STAYS, because `arxiv_search` and `web_search` do not redact at their producers and rely on it |
| **RB5** | **`TTLCache` sweeps expired entries on write.** Its docstring said a sweep "would be machinery for a problem neither tool has"; that was true of two callers holding result lists and false of the third, which holds bodies. The claim is corrected in place rather than left standing next to code contradicting it. `get` keeps its expire-on-read unchanged -- that path is what makes a post-TTL query a real request again, and a cache that only swept would serve a stale entry until something else happened to write |
| **RB6** | **`TTLCache` carries an entry cap, `MAX_ENTRIES = 128`, and evicts the OLDEST.** Derived rather than picked: `MAX_ITERATIONS` is 50 and a redirecting fetch stores two keys for one body, so 100 keys is the most one pass can reach and the cap sits above it. That headroom is the requirement, not a nicety -- a page-2 request that misses degrades to a re-fetch, which is precisely the spliced document PG5 exists to prevent, so an eviction firing in ordinary use would trade a bounded memory cost for an unbounded correctness one. Oldest-first uses `dict` insertion order, which is age order because every entry is stamped as it is written, so no second ordering has to be kept consistent; and a re-stored key is popped first so that refreshing an entry does not leave it next in line to be thrown away. In entries rather than bytes because a generic cache cannot measure what a caller hands it -- for the caller that made this necessary the two are interchangeable, since PG6's refusal to raise `MAX_CONTENT_BYTES` is what holds each body to ~64 KB **Amended in batch 302 (2026-11-30), by §127's OC9:** `max_iterations` ships at 100, so one pass reaches 200 keys and the cap is 208; a test holds the relation, above twice the shipped step ceiling, rather than the number |
| **RB7** | **§51's "neither half matches a pattern" is corrected, not repeated.** Measured true for every fixed-length vendor token, the PEM literal and both credential shapes; false for `sk-`, `sk-ant-` and `xox`, where a prefix of twenty or more characters still matches and what leaks is the token's tail beside a `[REDACTED]`. Recorded because the narrower claim is the one the tests pin, and because a register entry that overstates a gap is as hard to act on as one that understates it |

### Gap register

- **The fix is at the producer, so it does not reach a consumer that fetches differently.** RB1 covers
  `fetch_url`, which is the only tool that cuts a document into pages. `arxiv_search` and `web_search`
  truncate per item and their items are far shorter than any credential-bearing span, so the same defect
  does not arise -- but a future tool that returns a long body and slices it would have to make the same
  choice, and nothing mechanical forces it to. Recorded rather than solved: a lint for "slicing text that
  has not been redacted" would have to understand provenance, which is more machinery than one comment in
  the place a third such tool would be written.
- **The model's transcript is still where two pages sit side by side unredacted in principle.** RB1 makes
  each page clean, so there are no halves left to rejoin -- but that is a property of the producer, not a
  guarantee the transcript enforces. If some other producer ever hands the model two adjacent fragments,
  no redactor sees them together. Unchanged by §52 and stated because §51's register raised it.
- **`MAX_ENTRIES` is a count and the thing it bounds is bytes.** For `fetch_url` the two are equivalent
  only because `MAX_CONTENT_BYTES` holds an entry to ~64 KB; for `arxiv` and `web_search` the entries are
  much smaller, so the same cap is far looser for them than for the caller it was derived from. Accepted:
  a byte-accounting cache would need every caller to declare a size function, which is a cost paid by
  three callers to bound one.
- **Nothing sweeps on a process that stops writing.** The sweep runs on `set`, so a cache that is written
  once and then only read holds its entries until each is read past its TTL -- better than before, and
  still not a timer. Deliberate: a background sweeper is a thread, and a thread is a lifecycle this
  module does not have.

---

## §53. A rolling bound on what the harness pulls and pushes

**Added in batch 122, from the owner's request** for rolling-window network I/O limits, unlimited by
default: a ceiling for users on a metered connection, and defence in depth against a tool pulling or
pushing something enormous. Specified here to the depth the owner's answers support; the design
round that locks the remaining shapes happens when it is picked up (the §49 cycle).

**Designed with the owner and built in batch 239** -- the five open questions below are IO8-IO13,
and a live measurement of `web_search` amended IO3 as IO15.

### What the code does today

- **Nothing counts a byte.** There is no rate limiter, quota, budget or byte accounting anywhere in
  the tree. `tools/builtin/fetch_url.py`'s `MAX_CONTENT_BYTES = 65_536` is a per-request read cap on
  one tool, and `_net_common.MAX_ENTRIES = 128` bounds a cache's entry count. Neither is a window and
  neither is a total.
- **Four callers reach the network through this process**, and all four already import
  `tools/builtin/_net_common.py`: `fetch_url` (`httpx.stream`), `arxiv` (`httpx.get`),
  `core/reasoning/scholar.py` (`httpx.get`) and `web_search` (`ddgs`). That shared import is the
  seam, and it exists for the cache rather than for this.
- **`ddgs` accepts no client.** Measured against the pinned 9.14.4: `DDGS.__init__` is
  `(proxy, timeout, *, verify, api_url, spawn_api)`. There is a proxy argument and no transport and
  no client, so `web_search`'s bytes cannot be counted at the socket without standing up a local
  proxy -- which is a process, not a counter.
- **The provider SDKs are three different answers.** `anthropic` and `openai` accept a custom
  `httpx` client; `google-genai==1.0.0` is the pin whose `ThinkingConfig` this project already works
  around, and what it accepts has to be measured rather than assumed.
- **Everything a shell command does is invisible here.** A container, WSL or SSH command opens its
  own sockets; `stdio` MCP servers are separate processes. The only existing lever is the binary one
  §50 built: `--network none` or not.

### Decisions (IO1-IO7)

| # | Decision |
|---|---|
| **IO1** | **Unlimited by default, and a limit is THREE meters that are enabled separately** -- tool traffic, provider API traffic, and MCP HTTP/SSE traffic. The owner's reason is the whole of it and it is not a preference: *"networked tools always pull data from the internet, provider and mcp might actually be local."* A single switch over all three would charge a local Ollama and a local MCP server against a cap bought for a mobile tether. Tool traffic is the one that is on when a limit is set at all; the other two are opt-in |
| **IO2** | **The meter lives in `tools/builtin/_net_common.py`, beside `TTLCache`.** It is the one module every network-backed tool already imports, including `core/reasoning/scholar.py`, which reaches across package boundaries to get it. A second home would be a second place to forget, which is this project's canonical bug shape stated as a placement rule |
| **IO3** | **Three tools are counted at the byte and `web_search` is an ESTIMATE that says so.** `fetch_url`, `arxiv_search` and the scholar lookup go through this process's own `httpx` and can be counted exactly. `ddgs` has no client seam (measured, above), so its figure is the size of what it returned and is labelled an estimate wherever it is shown. Stating the weaker number as an estimate is the point: a cap that silently undercounts one of its four inputs is a cap a user will discover is wrong by overrunning their data |
| **IO4** | **The provider meter is per-SDK and names which of its figures are exact.** Exact where a custom `httpx` client can be passed; derived from token counts, and announced as derived, where it cannot. One number presented as the same kind of fact for three SDKs that cannot all produce it is the instrument-that-lies shape batches 118 and 119 already paid for twice |
| **IO5** | **What CANNOT be metered is written down rather than discovered** -- in the `config.yaml` comment, in `SECURITY.md` and in the message a user sees when they set a limit. Subprocess traffic (container, WSL, SSH), `stdio` MCP children, and anything else with its own socket. A control that reads as a total and is not one is worse than no control, which is the argument `SS44` already makes about a `ulimit` the command can remove |
| **IO6** | **Exceeding the window REFUSES the call**, with a reason the model can read and a transcript line the user can see. Never a silent truncation and never a quiet stall: a truncated body is the spliced-document failure `PG5` exists to prevent, and a stall is indistinguishable from a hung network |
| **IO7** | **The window ROLLS; it does not reset per run or per turn.** A per-run reset is defeated by a loop of short runs, and the thing being protected -- a data allowance -- is measured against wall-clock time rather than against this process's idea of a unit of work |

### What must be settled before this is built

- The window's length, and whether it is one number or one per meter.
- Whether ingress and egress get separate ceilings or share one.
- Whether the budget is process-wide or per agent / per run, and what a subagent inherits.
- Whether the figure joins `UsageLine` in the sidebar, which is where the two existing
  "how much has this cost" instruments already live.
- Whether a refusal stops the one tool or every network tool for the rest of the window.

### Settled with the owner (batch 239, IO8-IO15)

The five questions above were put to the owner with the code they depend on. The window's length
was discussed in both directions first, and the ledger's answer came with a condition of the
owner's own: that it must not grow with the traffic or wear the disk. A live measurement then
contradicted IO3's estimate, and the owner chose the amendment (IO15).

| # | Decision |
|---|---|
| **IO8** | **One window for all three meters, 24 hours by default** (`network_window_hours`). The owner asked whether 6-12 hours was more sensible, and the two directions were weighed. A shorter window bounds a burst more tightly and frees room sooner, but over a day it admits 24 / window times the ceiling, so a "250 MB" read as per day is 1 GB a day at 6 hours -- a failure nobody sees until the allowance is gone. A longer one maps straight onto an allowance and fails LOUDLY instead, with a refusal that says when room returns. Too short fails silently and too long fails loudly, which is the asymmetry this project always resolves the same way. 24 hours is the shortest period allowances are commonly sold in |
| **IO9** | **One ceiling per meter, in decimal megabytes, covering both directions; 0 is off.** Per meter, so a runaway MCP server cannot starve the model calls and a refusal can name what is full; the allowance is their sum. Both directions in one ceiling, the way an allowance is charged -- and the provider's traffic is mostly upload, because every step re-sends the thread, which a download-only cap would never see. Decimal, because carriers count that way |
| **IO10** | **The ledger is persisted and machine-wide: `~/.config/venastine/network.db`, shared by every harness process and subagent.** A counter in memory is emptied by quitting, which is the per-run reset IO7 rejects. SQLite rather than a JSON file, because two processes flushing one bucket must BOTH count, and an atomic replace of a read-modify-write keeps only the last writer's figure. THE OWNER'S CONDITION: it holds counts, never traffic, in buckets of the window over 1,440 (never under a minute), and rows past the window are deleted on every write -- so it stops at about 1,440 rows per meter whatever the volume, and 50 MB a day adds to an integer rather than to the file |
| **IO11** | **A call is checked BEFORE it starts, and never cut once running.** Refused when its meter is full or, where what it will send is known, when sending it would pass the ceiling -- which is exact for the provider, whose request is sized in the hook before it leaves. A response already in flight completes and is counted, so a meter can end a window over by one response. A half-read body is the spliced-document failure PG5 exists to prevent, and a model stream stopped halfway ends a turn on a refusal partway through an answer |
| **IO12** | **Written at most once a minute, and never while idle.** Counts gather in memory; the first one after a flush starts a one-shot timer, and the flush is one transaction of a few rows. A refusal decision reads memory, never the disk, and the file is read again only when the last read is a minute old. The owner's other condition, about write wear: the worst case is about 1,440 small commits a day, and with every meter off there is no file at all. The cost is stated: another process's traffic can be a minute late here, and a crash loses at most a minute of counts |
| **IO13** | **The figure is shown in the sidebar and by `/network`, in both shells.** A `net · tools 1.2M/500M · per 24 h` line under the usage line while any meter is on, hidden otherwise, coloured as a warning when a meter is full; `/network` lists each meter's use, its ceiling, what of it is an estimate and when room returns, then IO5's list |
| **IO14** | **Event hooks on each SDK's own HTTP client, and only while that meter is on.** Not a wrapped transport, and both halves of the reason were measured on httpx2 2.16.0: with `HTTPS_PROXY` set the client mounts a proxy transport of its own, which a wrapper on the default one never sees, and passing a transport instead makes the client DROP the environment's proxy. With the meter off, every SDK builds the client it always built -- nobody who has not set a limit runs a different HTTP stack because this exists |
| **IO15** | **`web_search` is charged 21,000 bytes per result asked for, amending IO3** (the owner's choice). IO3 said its figure is "the size of what it returned". Measured live through a counting CONNECT proxy, five and ten results cost 85,746 and 206,637 bytes on the wire against 1,967 and 2,445 bytes of rows returned -- an undercount of 44x and 85x, which is IO3's own argument against it: a cap that silently undercounts one of its inputs is found out by overrunning the allowance. The higher ratio, rounded up, so the estimate leans high. Still labelled an estimate wherever it is shown, and re-measured when `ddgs` moves |

### Built and measured (batch 239, 2026-11-07)

- **The meter** is `tools/builtin/_net_common.py`'s (IO2): `Meter`, `Ledger`, `NetworkLimitReached`,
  the sizing functions and the report. A meter reads its ceiling from `config` at call time; with
  no ceiling it admits everything, counts nothing and never opens the ledger.
- **The tools.** `fetch_url` and `arxiv_search` stream through `_net_common.stream` and the scholar
  lookup reads through `_net_common.get`, which admit, call `httpx`, and count every hop off the
  response: request line, headers and body, status line, headers, and `num_bytes_downloaded`.
  `web_search` is admitted in `_call_ddgs` and charged IO15's estimate after the call, success or
  not. A refusal is RAISED, and three places stop it being retried or flattened: `web_search`'s
  retry loop re-raises it, the scholar lookup stops at it, and `registry.dispatch` returns its own
  sentence as the result, above the containment that would log it as a crash.
- **The provider.** `core/client.py`'s `_metered` hands each SDK its own `DefaultHttpxClient`
  (anthropic, openai, and the ChatGPT plan's openai client) or, for google-genai, an httpx2 client
  that follows redirects as genai's own does, each with `provider_event_hooks`. `core/
  provider_errors` finds a refusal anywhere in an exception's chain: never transient, described
  in its own words.
- **MCP.** `mcp_client` puts `mcp_event_hooks` on the SDK's own client for `http` and `sse`
  servers, through `create_mcp_http_client` so the timeouts stay the SDK's, and admits a call in
  `call_tool` before anything is sent. A `stdio` server is not asked.
- **What a person reads.** `tui/widgets.py`'s `NetworkLine`, held at mount like the usage line and
  repainted from the same per-event path at most once a second; `/network` in both shells, which
  both print `network_report()`.
- **Not authority keys.** A ceiling decides how much may be spent, which is the side of the line
  `ensemble_mode` sits on, not what may run.

Measured before it was written, all against the suite's pins (anthropic 2.1.0, openai 3.36.0,
google-genai 2.32.0, httpx2 2.16.0, mcp 2.3.0, ddgs 9.16.0):

- **The SDKs and their clients.** All three accept an httpx2 client (google-genai an httpx one as
  well), and all three call both hooks for an ordinary request, a stream and an embedding -- so
  IO4's "derived from token counts" branch is not needed: every provider figure is exact. The
  `google-genai==1.0.0` this section was written against has since moved to 2.32.0. A refusal
  raised in the request hook: openai and google-genai raise it as itself, at once; anthropic wraps
  it as `APIConnectionError("Connection error.")`, its cause the refusal, after two retries of its
  own that the meter refuses at zero bytes (1.4 s) -- which is why `provider_errors` reads the
  chain.
- **The wire, against a real local server.** A 50,000-byte page served gzipped counted 143 bytes
  in the hook and in `num_bytes_downloaded`; a chunked body counted its payload without the
  framing; a redirect hop's 5-byte body was counted. A `MockTransport` response built with
  `content=` is read at construction and counts nothing, so the tests stream their bodies.
- **`ddgs` speaks through primp**, a Rust HTTP client with no hook, which is IO3's premise; and the
  wire cost per result that became IO15.

70 tests in `tests/test_network_limit.py`. Two existing tests moved: `test_config_edit.py`'s
settable-scalar count went from 152 to 156, and `test_tab_completes_while_it_is_open` types `/q`
for `/quit`, because `/network` now sorts ahead of `/new` under `/n`.

### Gap register

- **The estimate and the exact figure are added together.** IO3 is honest about which input is which,
  and the total is still a mixed quantity. Accepted for now: the alternative is two totals, and a user
  reading a data cap wants one number.
- **A limit protects the allowance, not the machine.** It cannot stop a shell command, which is where
  an agent would reach for a large download if the tool route refused it. §50's declared-network flag
  is the control on that path and it is binary.
- **anthropic retries a refusal twice before it surfaces.** The meter refuses each retry at zero
  bytes, so nothing is spent, but the refusal reaches the transcript about 1.4 s late. The SDK's
  own retry decides that; passing `max_retries=0` would also remove its retries of real failures.
- **Concurrent calls can both be admitted.** Admission and counting are two steps, so subagents
  running in parallel can each be admitted against the same room. The overshoot is bounded by
  `subagent_max_parallel` responses.
- **Two installs with different windows prune to the shorter one.** The ledger is machine-wide and
  each process deletes what is past ITS window, so a longer window set elsewhere loses history
  older than the shorter one.
- **The sidebar does not see another process's traffic until an event repaints it.** It refreshes
  on this process's loop events; a timer would be a wall-clock repaint in every test. `/network`
  reads the ledger afresh.
- **Bytes the kernel received after a read stopped early are not counted.** `fetch_url` stops at its
  64 KB cap and closes; what was already in the socket buffer crossed the wire and is in no
  figure. IO5's list says so.

---

## §54. `@` names a file, and the tree is read once

**Added in batch 122, from the owner's request:** `@` in the prompt box offers the project's files
with completion, carries the path relative to the project root, allows folders, hides gitignored
files by default, and does **not** load the file into context -- it tells the agent to read what was
named.

### What the code did when specified (2026-10-03)

- **The completion machinery already exists and is good.** `tui/widgets.py`'s `SlashSuggest` (batch
  55, window sliding added in 56) does a row-budgeted, keyboard-navigable, sliding-window suggestion
  panel above the prompt, and `PromptInput` drives it through `SuggestionsChanged` /
  `SuggestionsMoved` / `_complete()` with a dismiss latch and the api-edit-versus-keystroke seam in
  `load_text`. `SlashCommand.complete` (batch 84) is the hook a second namespace plugs into: it
  already offers rows whose `name` is the whole line after the slash.
- **The root is `tools/builtin/file_ops.WORKSPACE_ROOT`**, which is `os.path.realpath(config.WORKSPACE_DIR)`
  captured at import -- the project itself when `workspace_is_project` is true.
- **Nothing in this tree shells out to `git`.** Not once, in any module. There is no gitignore parser
  and no dependency that provides one.
- **The prompt-fragment pattern exists**: `with_refs` (`core/loop.py:167`) appends thread state to a
  system prompt at turn time, announcing what it is and what it is not.

### What was measured (2026-10-03)

- **`git ls-files --cached --others --exclude-standard` on this repository: 326 files in 18 ms.**
  Without `--exclude-standard` it is 985. So the ignore filter removes two thirds of the tree, and
  the whole read costs eighteen milliseconds -- which settles the "read it once at startup" budget
  rather than leaving it to be felt.
- The same call answers tracked AND untracked-but-not-ignored files in one invocation, and honours
  nested `.gitignore` files, `.git/info/exclude` and the user's global excludesfile, none of which a
  hand-rolled matcher gets for free.

### Decisions (AT1-AT8)

| # | Decision |
|---|---|
| **AT1** | **`@` is a SECOND TRIGGER into the panel that exists, not a second panel.** One widget, one row budget, one set of keys, one place where a resize is pinned against the transcript's scroll. Two panels would be two answers to "how many entries fit", which is the split `SlashSuggest`'s own docstring refuses for the slash list |
| **AT2** | **The tree is read ONCE at startup, and refreshed only when the agent's `write` tool creates a file.** The owner's rule and the reason is latency: probing on every `@` keystroke, or walking on every prompt, pays for a directory the user is not browsing. A file the USER creates mid-session needs a restart to appear in the panel, and the tool still reads it fine -- the agent has live filesystem access either way, so the staleness costs completion, never capability |
| **AT3** | **The ignore list comes from `git ls-files --cached --others --exclude-standard`** (owner decision), measured at 326 files in 18 ms here. Exact git semantics, including the three ignore sources a hand-rolled matcher would silently disagree with. Off git -- no binary, no repository, or a non-zero exit -- an `os.walk` with a small built-in skip list answers instead, and the panel SAYS which source answered. A user who thinks a file is hidden and is wrong about why is the failure this names rather than hides |
| **AT4** | **Ignored files are hidden by default and there is an option to show them.** The default is the owner's; the option exists because `.gitignore` is not an access-control list and a user who wants `dist/` has a real reason |
| **AT5** | **Every entry is the path relative to the root, never the bare basename.** A basename repeats across subfolders and the panel would offer two identical rows. Folders are offerable as entries in their own right |
| **AT6** | **A mention does NOT load the file.** The path stays in the user's message text and a short fragment tells the model to read what was named -- `with_refs`'s shape, appended at turn time. The owner's reason is the size of the files, and there is a second: forcing a read makes `@` cost tokens the user did not ask to spend, which makes it the wrong affordance for "I mean this one" |
| **AT7** | **The fragment is assembled where the other thread-state tiers are** (`with_goal` / `with_refs` / `with_todos` in `core/loop.py`) and MUST NOT move into `with_catalogs`. That function feeds `pass_prompt()`, so a file mentioned in a chat session would land in all ten research passes. §19's K6, and this is its fifth instance -- see TECHNICAL_DEBT 19 |
| **AT8** | **`git` is a new external dependency on this path, and that is stated.** It is the first subprocess call to git this project makes. It is also optional by construction (AT3's fallback), so the dependency is on the QUALITY of the list, never on the feature working |

### Implementation decisions (AT9–AT13, owner discussion, batch 204)

The owner selected the project root, the mention rules, and the proposed startup limits and
controls before implementation. The earlier workspace-root premise above is superseded by AT9:
the resolved project and the file tools' workspace can differ. The claim about no git subprocesses
describes batch 122; batch 202's version helper already uses git. This is the first runtime
completion path to depend on it, and it remains optional.

| # | Decision |
|---|---|
| **AT9** | **Browse the resolved project directory**, from `config_loader.get_project_path()`. State that root in the model's fragment. A project path outside the file-tool workspace still needs the ordinary file-tool approval; mentioning it grants no access. With no initialized project there is no tree to guess |
| **AT10** | **Index eagerly in a background worker at startup.** Cache at most 50,000 distinct file/folder names, default-visible names first, and offer at most 200 matches with a limit notice. Both visible and ignored names are cached at startup so toggling never scans. Each git process has a five-second deadline and a 16 MiB output bound; fallback traversal has a five-second deadline and visits at most 50,000 entries. Partial results are identified. The fallback uses a bounded `os.scandir` traversal, does not follow directory links, and calls its source `fallback skips`, not git ignores |
| **AT11** | **Match both basename and full relative path**, case-insensitively, prefix matches before other substring matches. Complete the token at the cursor, preserving surrounding text. Use `@path` for simple names and `@"path with spaces"` with JSON string escaping for names needing quotes. Email addresses embedded in a word do not trigger completion |
| **AT12** | **Name folders without expansion and pass deleted names through.** A trailing `/` marks a folder. The short fragment names paths from the latest actual user message, deduplicated, so wake turns retain that turn's guidance and a new message replaces it. No contents are preloaded and no filesystem check runs at turn assembly. The model is told to report missing paths |
| **AT13** | **`/mentions ignored on|off` is session-only.** `/mentions` reports the root, source, ignore state and any limits. Successful creation through the `write` producer invalidates project indexes, including creation by a subagent; overwrites, failures, unrelated projects and files created manually do not. A timer checks the dirty flag, never the filesystem, and starts the refresh worker |

### Built and measured (batch 204)

`core/file_mentions.py` owns the path grammar, bounded snapshot and cached matching. The TUI supplies
an I/O-free callback to `PromptInput`, which keeps the existing panel, row budget, keys and
transcript pin. `core/loop.py::with_file_mentions` adds the names beside the other conversation
tiers, shared with manual mentions in CLI conversations. Injection is limited to chat threads;
spawned tasks, research passes, compaction and pipeline review keep their task prompts. The parent
can still name files in a spawned task's ordinary text.

On the working tree, the complete visible/ignored snapshot took 116.84 ms (418 visible names,
852 ignored names, including derived folders). Matching 50,000 synthetic names took 9.3 ms and
offered 200 with the total and limit stated. These are single local measurements, not a latency
guarantee. Git's file list supplies folders through their listed descendants; empty directories
are available through fallback traversal but are not represented by git's file list.

Acceptance checks cover real git tracked/untracked files and all three ignore sources, fallback,
process deadlines/output bounds, capped matching, quoted names, middle-of-message completion,
folders, deleted paths, session reset, startup responsiveness, creation refresh through real
dispatch, active-agent and plain-chat model prompts, and names without content injection.

**Status: BUILT in batch 204.**

---

## §55. The whole command, and what it printed

**Added in batch 122, from the owner's request**, after seeing another TUI render a shell call in
full with its output beneath it: a way to see the whole command -- and ideally what it returned --
without leaving the transcript, retracted by default and unmistakably part of the tool call rather
than of the model's prose.

### What the code does today, and the premise it corrects

- **The one-line collapse is real and it is ONE producer.** `safety/policy_enforcement.py:500`
  (batch 96) does `text = " ".join(text.split())` inside `param_digest`, after the redaction and
  before the truncation, with a 60-character cap per value and 140 overall. Three consumers read it:
  the TUI's `▸ name  digest` line, `core/replay.py`'s replay of the archive, and the research
  pipeline's tool rows.
- **The output is not collapsed -- it is NEVER RENDERED.** `tui/app.py:3322-3360` handles
  `tool_result` and writes to the transcript only on FAILURE (`✗ name error`) and, for `write` and
  `edit`, a diff block. A successful tool's result goes to the model and nowhere else. So the half of
  this section that reads as "un-hide what is collapsed" is in fact new rendering.
- **Two of the four shell tools are already openable.** `registry.opens()` returns `("thread",)` or
  `("session",)` and arms a ctrl+click (§47 NA6, §49 SS14), so `shell_background` and `shell_monitor`
  lines can already be opened into a view. Plain `shell` cannot.
- **Thinking is a global switch, not a per-block fold.** `tui.show_thinking` and `/thinking` turn
  reasoning on or off for the session; there is no expand/retract on an individual span. So the
  analogy in the request describes a behaviour this TUI does not have yet in either place.

### What was measured

- **`RichLog` cannot rewrite a row it has drawn.** `Transcript`'s own docstring states it and the
  widget is built around it -- `_entries` exists precisely because a `/theme` switch needs
  `rerender()` to replay the whole log. `reflow()` is the variant that leaves a streaming span open,
  added in batch 112 for resize. So an in-place expand/retract is not a repaint; it is a full replay,
  and a replay moves the scroll position.

### What batch 125 measured, which changed three of this section's own premises

Every line was run before anything was written.

- **THE OUTPUT IS ALREADY STORED, IN FULL, AND IT IS BYTE FOR BYTE WHAT THE MODEL RECEIVED.**
  `core/memory.add_tool_result` persists `str(result)` to the `messages` table keyed by
  `tool_call_id`, and `core/client.py:536` hands the provider that same `msg["content"]` -- the
  Anthropic, Google and OpenAI-compatible branches all send the string unchanged. So the retention
  question this section opened with does not exist: the archive is the record, it was redacted at
  dispatch by `check_output_policy`, and it survives a restart by construction. `SS18`'s promise
  reaches a one-shot call for free rather than needing a second mechanism. TR8.
- **WHAT IT COSTS INSTEAD IS READABILITY.** `str()` of a dict is a Python repr, so a shell result is
  stored as `{'stdout': 'hello\n', 'stderr': '', 'return_code': 0}` and the newline a reader came
  for is two characters. That is the whole of the price, and TR9 is what pays it.
- **THE VIEW SURFACE WAS MORE COMPLETE THAN TR4 KNEW.** `core/session_view.py` is already the
  shell-independent "what may be shown" policy module, returning `(role, text)` entries from two
  sources -- the live manager, or the archive keyed by CALL ID -- and `open_session_call` already
  resolves a tool line into a pane at press time, with the crumb, the disabled prompt and
  escape-to-close. THREE of the four shell tools reach it; the one-shot `shell` is the hole. So the
  ctrl+click half of TR4's choice was most of the way built and TR4 did not say so.
- **The `opens` plumbing is entirely generic.** `Transcript._arm_call` stylizes with
  `meta={"opens": (kind, id)}` and `on_click` posts `CallSelected(kind, id)`; neither inspects the
  kind. A third kind reaches the handler with **zero** widget changes.
- **`registry.opens()` was pinned as returning `()` in three tests** --
  `test_session_display.py` twice (`shell`, an unknown MCP name) and
  `test_interactive_sessions.py` once (`shell_input`) -- plus two more asserting the tuple a replay
  carries. Found by reading before the full run rather than by it, which is the batch-124 lesson
  about a fourth pinned site applied one batch later.
- **The archive's depth is already bounded, which is why TR9's fallback is not a hazard.**
  `check_output_policy`'s `_MAX_SCAN_DEPTH = 12` fails CLOSED, substituting a sentence rather than
  descending, so the repr `ast.literal_eval` is handed was depth-bounded before it was written.
- **`core/replay.py`'s `T4` is the constraint this section never cited, and it is the strongest
  one.** Tool results are skipped on a replay because "a grounding-heavy thread carries hundreds of
  kilobytes of fetched page text in its `tool_result` rows; replaying that would bury the
  conversation in the material the conversation was about." T4 is about what a replay PUTS IN FRONT
  of a reader; this section is about what a reader can ASK FOR. An inline expand would have been T4
  undone by a feature.

### Decisions (TR1-TR5)

| # | Decision |
|---|---|
| **TR1** | **This is TWO problems and both are in scope.** The command is abbreviated and the output is absent. Shipping the first alone leaves the more useful half missing, and the owner's request names both |
| **TR2** | **`param_digest` does not change.** Whatever is built is a SECOND rendering beside the digest, never a loosening of it. Three consumers read that function and the multi-line command it collapses once drew its remaining lines at column 0 underneath the tool line, outside the indent -- in all three. One producer, one job |
| **TR3** | **Retracted by default, and unmistakably the tool call's.** The owner's reason is that the user has already seen a complex command in the approval modal. The attribution half is the harder half and it is a requirement rather than a nicety: a block of shell output that reads as the model's own prose is the untrusted-content confusion the system prompt spends a paragraph on |
| **TR4** | **The mechanism is deliberately NOT chosen here, and the constraint that bounds the choice is now measured.** The owner deferred it, and the measurement above is what the two candidates have to be judged against: an inline expand costs a `reflow()` of the whole transcript and moves the reader's position, while a ctrl+click view reuses `registry.opens()` and the view surface §47 and SS14 already built. The second is the owner's own fallback proposal. Recording the measurement rather than the verdict is the point -- the decision is cheap to make with it and was being made without it. **RESOLVED in batch 125 as the ctrl+click pane -- see TR6**, and the deferral earned itself: the measurement that decided it was `T4`, which this section had not cited |
| **TR5** | **Whatever is chosen applies to all four shell tools, or the record says why not.** `shell`, `shell_background`, `shell_monitor` and `shell_interactive` differ in when their output exists, not in whether a user wants to see it, and four surfaces for one question is the drift EP6 names. **Overtaken by TR7**, which applies it to all THIRTY: the gap named here is not shell-specific, and four tools was the smallest honest scope rather than the right one |

### Decisions (TR6-TR15), batch 125

Four of these are the owner's, taken in the design round on 2026-10-05: the ctrl+click pane over an inline expand (TR6); every tool call rather than the four shell tools (TR7); parse the stored repr when it round-trips and fall back to it verbatim (TR9); and the TUI only, with the `D12` divergence recorded rather than fixed (TR14).

| # | Decision |
|---|---|
| **TR6** | **TR4's parked mechanism is the ctrl+click pane.** Decided on `T4` rather than on the `rerender()` cost, which is the measurement TR4 named and the weaker of the two: an inline expand moves the reader's scroll, but it ALSO puts tool results in the transcript, which `core/replay.py` refuses by name and for a reason that has not changed. The pane also answers both halves of TR1 with one affordance, because it draws the command through `check_output_policy` rather than through `param_digest` -- so TR2 holds without the pane having to work around it |
| **TR7** | **Every tool call opens its own call. No exception list.** `registry.opens()` returns a new `OPENS_CALL` as its FALLBACK, so the answer is never empty. The gap TR1 names -- a successful result is rendered nowhere -- was never shell-specific: `fetch_url`'s body, `arxiv_search`'s results and every MCP tool's output were equally invisible. Answered WITHOUT a registry lookup, deliberately, because `opens_thread` and `opens_session` are False for a tool this registry has never seen -- a runtime-registered MCP tool, or one removed between a thread being written and being replayed -- and neither is a reason to hide a stored result. The fallback is a property of the ARCHIVE, not of the registry. The cost is stated: arming no longer means "this line started something". The two `DIFFED_TOOLS` lines are armed too, and they are what makes the no-exception rule earn itself -- `§41`'s `X4` kept `content` off the transcript line and the diff that replaced it shows the CHANGE rather than the call, so the pane is the only place the untruncated call can be read |
| **TR8** | **Nothing new is retained.** Measured above: the archive already holds the exact string the provider was handed. There is no cap to choose, no eviction policy, no live-versus-stored split, and a restart costs nothing. `tests/test_call_view.py` pins BOTH halves of that measurement, so a change to `add_tool_result` or to a client translation branch fails there rather than in a pane quietly showing something the model never read |
| **TR9** | **`ast.literal_eval`, falling back to the raw string.** On success the dict's keys are drawn as labelled sections with strings exploded one entry per line; on failure the stored string is drawn verbatim, which is never WRONG because it is what the model read -- so the fallback needs no second mechanism behind it and is not a degraded answer. `literal_eval` evaluates nothing, and a hostile nesting cannot exhaust the stack because `_MAX_SCAN_DEPTH` already failed closed on depth before the string was written; what the fallback is actually for is a repr that was never a literal, `<Foo object at 0x7f...>`. Caught broadly on `_as_text`'s precedent: a display surface that raises on one odd row takes the whole pane with it |
| **TR10** | **A fourth pane, `#call-view`, and NOT for the reason the third had.** `#session-view` exists separately because the thread poll repaints `#thread-view` from the archive and would wipe anything else drawn there; nothing polls this one (TR11), so that argument does not apply and is not borrowed. The reason here is naming -- a pane called `#session-view` holding a `fetch_url` call is a name that lies -- and that `close_thread_view` resetting EVERY pane stays a statement rather than a hope, which is what makes a fourth pane cost one line. Same box in `app.tcss`, which is load-bearing: a hidden pane borrows the on-screen one's width |
| **TR11** | **No poll, and a running call says so.** A one-shot call produces nothing until it exits, so there is nothing to stream and the one view timer gains no third subject -- `_viewing_live_session` already answers None for any tag that is not `_VIEW_LIVE`, so the discipline was already written. `D20` persists the assistant turn with its `tool_use` blocks BEFORE anything runs, so a call clicked mid-flight shows its command and the sentence that its result is not in the archive yet, which is `open_agent_thread`'s said-rather-than-ignored rule |
| **TR12** | **An unresolvable thread or session falls back to the call view.** Two refusal sentences used to end those paths -- "that spawn has no thread to open -- it was refused" and its session sibling -- and both described exactly the state in which the call's own `{"error": ...}` answers the question, from the same archive the handler had just read. A line carries exactly ONE kind, so without this the three tools that open a thread or a session would have had no route to their own params and results at all. The refusal survives as the last resort, for a call that is not in the record |
| **TR13** | **Bounded at `session_view.tail_chars()`, which is `MAX_READ_CHARS`** -- already "how much output is one read" for `shell_output` and for a wake, so a second number here would be a second answer to one question. TWO BUDGETS of that one number, params and result separately, because a `write` whose `content` is a large file would otherwise eat the allowance before the result -- the half the reader opened the pane for. A cut section says HOW MANY characters are missing rather than that it was truncated, which is `PG4`'s complaint |
| **TR14** | **The entry-building lives in `core/call_view.py` for `D12`, and the CLI is not wired.** `core/session_view.py` is in `core/` precisely so both shells can render what a view shows, and `main.py` has never imported it -- the session view has been TUI-only since §49. This batch follows the rule for its own module and RECORDS the pre-existing divergence (TECHNICAL_DEBT 45) rather than quietly matching it or silently widening its own scope to fix it |
| **TR15** | **Params are redacted at view time; the result is re-run idempotently.** The two halves are NOT symmetric and that is the decision. The result was redacted inside `registry.dispatch`, so a second pass finds nothing and costs one walk -- run anyway, because that is what keeps the promise true of both sources rather than of one plus an assumption. The params were NEVER redacted at rest: `param_digest` redacts for DISPLAY and the archive keeps what the model sent, so this pane is the first place the raw arguments reach a screen. The tool name handed to `check_output_policy` for that pass is decorated `(call params)`, because its one WARNING says "result" and a credential found in the arguments would otherwise be reported as having been in the output |

### What settled the open questions

Each of the four was answered by a measurement rather than by a preference, which is why none of
them needed a second design round.

- **Inline expand against a ctrl+click view** -- the pane, TR6, on `T4` rather than on `reflow()`.
- **How much output is kept and where** -- nothing is kept, TR8. The question assumed a retention
  design because `core/shell_sessions.py` needs one for a LIVE session's in-memory buffer (SS12). A
  finished call has no live buffer to keep; it has an archive row that already holds the whole thing.
- **Whether the retained output survives a restart, and what SS18 means for a one-shot call** --
  it survives because it is the archive, and SS18's `NOT_KEPT` sentence turns out to be unnecessary
  here. That header exists because a live session's output is in memory and nowhere else, so a
  rebuilt session view genuinely cannot show what the session printed. A one-shot call's result was
  never anywhere but the archive, so there is nothing a restart loses and nothing to apologise for.
- **Whether `core/replay.py` renders the same thing** -- it renders the same LINE, armed with the
  same `(kind, call id)` from the same `registry.opens()`, so a replayed tool line opens exactly
  what a live one does. It still does not render the result inline, which is `T4` and is the point.

### Gap register

- **Ctrl+click is a mouse gesture and there is no keyboard route to a call.** The same is true of
  every `opens()` target since §47, so this batch inherits the gap rather than adding it -- but it
  inherits it for thirty tools instead of three, which makes it worth stating. A `/calls`-style
  picker over the current thread's calls is the obvious later answer, and `ThreadPickerScreen` is
  the shape.
- **Arming no longer means "this line started something".** TR7's stated cost. Every tool line is
  now underlined, and a reader who learned the old meaning has to learn a new one.
- **A result whose repr is not a literal reads badly and the header cannot say whether it failed.**
  TR9's fallback is honest and it is not pretty, and `_status` deliberately answers "finished"
  rather than searching the raw text for `error` -- a guess wearing the clothes of a fact is the
  instrument-that-lies shape batches 118 and 119 each paid for once.
- **`param_digest` is still the only thing the research pipeline's tool rows show.** It has three
  consumers (TR2) and this batch gave a second rendering to one of them. The pipeline trace and
  `core/replay.py`'s own CLI rendering are unchanged, which is TR14's divergence in its other form.

---

## §56. A decision model as the shell classifier

**Added in batch 122, from the owner's request:** an optional System One decision model as a second
opinion on shell approval, so the gate is not limited to what can be written as a rule. The owner's
own security constraint arrived with the request and is locked below as JV4.

### What the model is

Verified against current sources rather than from the request. **Jev** is TypeSafe AI's "System One"
decision model, released 2026-09-15: it takes a piece of state plus named, typed questions and
returns typed values with calibrated probabilities, never prose. The wire is
`POST <base>/v1/systemone` with `{"model": ..., "state": ..., "questions": {...}}` and bearer auth;
the question types are **Choice** (categorical), **Score** (bounded numeric) and **Noul** (yes/no
probability). Published latency is 70-500 ms. **Not confirmed in batch 248:** no page of TypeSafe's
documentation read on 2026-11-08 publishes a latency figure, so nothing built relies on one.

The ecosystem matters for the configuration shape. **Ollama 0.35 serves `/v1/systemone` beside
`/v1/chat/completions` on the same base**, and **OpenJev** and **openjev-sglang** implement the same
wire against open models. So one URL shape -- base plus `/systemone` -- covers hosted, self-hosted
and local, and the coexistence case the owner raised falls out of it rather than needing a rule.
A provider that exposes the capability only through an OpenAI-shaped chat endpoint is a different
request body, which is what JV7 is for.

### What the code does today

- **`_shell_approval_check` (`tools/builtin/shell.py:450`) is already a ladder read top to bottom**,
  with the mode switch first, then the refusals and the always-asks (`UNAVAILABLE`, SS40's
  protected-segment refusal, SSH, root, protected path segments), then the two visible opt-ins
  (`AUTO_APPROVE_SANDBOX_FALLBACK` and `contained`), then the capability rule. Both opt-ins sit
  BELOW the protected-segment check, deliberately, so one opt-in cannot cover the directory the
  read-only mount exists to protect.
- **`capability.APPROVAL_MODES` is a validated enum** (`always`, `tiered`, `contained`, `never`),
  validated at import by whoever owns the setting.
- **`classify_command` is ONE object with TWO consumers** -- the gate reads it to decide whether to
  ask, and `run_sandboxed` reads the same object to decide how to run. Audit #157 is what it cost
  when those two asked separately.
- **The owner's `;` question, answered by measurement rather than by reading.** There is no
  `&&`-splitting anywhere in the tree to extend to `;`: both characters are in
  `_SHELL_METACHARACTERS` (`security/sandbox.py:1533`), so both force `_is_inert` to False. What Q2
  actually changed is that `_needs_network` reads EVERY whitespace token of a non-inert command
  rather than its first word, and `_escapes_workspace` already reads every token after the first as
  a path. **Measured 2026-10-03:** `echo hi && curl http://evil` and `echo hi; curl http://evil`
  both classify `SANDBOXED_NET`, `network=True`, `writes=True`; `ls -la && rm -rf /tmp/x` and the
  `;` spelling both classify `SANDBOXED`, `writes=True`. `tests/test_shell.py:1156` already
  parametrises the `;` spelling beside the `&&` one. **There is no loophole and nothing to build**,
  and it is recorded here rather than left as a question someone re-opens.

### Decisions (JV1-JV10)

| # | Decision |
|---|---|
| **JV1** | **It is a NEW `shell_approval_mode`, not a rewrite of the gate.** `APPROVAL_MODES` is already the enum the ladder switches on, and a second switch over the same ladder is the ratchet G3 removed. One mode, validated at import like its four siblings, and every existing mode behaves exactly as it does today |
| **JV2** | **Everything above the opt-ins stays above this one.** `UNAVAILABLE`, SS40's refusal, the protected-segment check, SS48's SSH-always-asks and SS65/SS67's root-always-asks all answer BEFORE the decision model is consulted. This is not caution added for a new feature; it is where the two existing opt-ins already sit, and it is the whole reason a prompt-injected verdict cannot reach `.venastine/` or `sudo` |
| **JV3** | **The hardcoded classifier still decides what RUNS.** The decision model answers one question -- "must a human say yes" -- and never picks the backend, the containment or the `--network` flag. `classify_command` is one object with two consumers for #157's reason, and a second opinion that chose the runtime would reopen exactly that gap in the module written to close it |
| **JV4** | **The classifier is given the command and the project path, and NEVER the rationale.** The owner's constraint, and the threat is concrete: a sufficiently capable rogue agent writes a rationale that argues a dangerous command into a safe verdict, and a verdict that auto-approves is arbitrary execution on the host. The project path is included because containedness is not answerable without it. Nothing the agent wrote as prose reaches the classifier |
| **JV5** | **Four metrics, extensible: containedness, general risk, workspace modification, networkedness.** They are separate because they come apart -- `rm -rf` in the workspace is high modification and may be low risk, and a networked command may be perfectly contained. Each gets its own threshold. `Score` for the graded ones and `Noul` for networkedness, which is a yes/no the model still answers with a probability |
| **JV6** | **The user sets each threshold and chooses what a failure means:** auto-reject, or raise the approval modal. Both are the owner's, and the second is the one that makes the feature adoptable -- a user can run it as a filter long before they trust it as a decision |
| **JV7** | **`classifier_style` is EXPLICIT (`systemone` or `openai_json`) and nothing is probed** (owner decision). A startup probe is a network call at launch and a guess about a security control, and it guesses wrong exactly when a proxy answers 200 to everything. The native style sends the real body; the OpenAI style sends a schema-constrained chat request and parses it into the same verdict object |
| **JV8** | **Thresholds and endpoint live in `config.yaml` under `HARNESS_AUTHORITY_KEYS`; the API key lives in `providers.json`.** The split already exists and this respects it: a number that decides whether a human is asked is harness authority, and a credential belongs in the gitignored file. Neither file learns the other's job |
| **JV9** | **The `config.yaml` warning states the distinction precisely rather than repeating either side of it.** The vendor's "mathematically impossible to hallucinate" claim is about TYPE conformance -- constrained decoding cannot emit a value outside the schema -- and says nothing about the judgement being correct. The model still reads text an attacker may have influenced, and a confident wrong number is exactly the failure mode a threshold acts on. The warning says that, in those terms |
| **JV10** | **A classifier that is slow, unreachable or malformed NEVER auto-approves.** It falls back to asking. Which mode it falls back to is open; that it fails closed is not, and it is the one property this whole section rests on: an attacker who can make the endpoint unreachable must not thereby widen what runs unasked |

### Questions recorded before implementation (settled in batch 248 below)

- The TUI command's name. `/classifier` is the obvious parallel to `/model`; something naming the
  decision rather than the mechanism may read better.
- Which mode JV10 falls back to -- `tiered` is the shipped default and asks about anything that can
  run code.
- Whether the verdict is shown inside the approval modal when one is raised, and whether it is
  persisted with the call so `core/replay.py` can render it.
- Whether a per-call latency of 70-500 ms on every shell command is acceptable, and whether the
  verdict is cached per exact command string.
- Whether the four metrics are fixed or user-extensible in config.

### Settled with the owner (batch 248, JV11-JV20)

The owner chose §56 from the two sections the index still marked NOT BUILT, and answered every
question above through the harness's question tool on 2026-11-08. Two answers changed the shape
of the section rather than filling it in: the scope (JV11) and the conflict with ROADMAP_v2 §28,
found while reading the gate before any code was written (JV12).

| # | Decision |
|---|---|
| **JV11** | **`classified` is a fifth mode, beside `tiered`, and `tiered` is unchanged** (owner). It is `tiered` plus the decision model, asked only where `tiered` would ask, so a pass turns a prompt into a run and nothing `tiered` already runs unasked waits on a network call. The owner asked that `tiered` stay available as it is, under its own name or with the new mode named apart; renaming it would have broken every `config.yaml` that says `tiered`, and JV1 had already ruled that out. `APPROVAL_MODES` lists it between `tiered` and `contained`, because it asks about a subset of what `tiered` asks about |
| **JV12** | **ROADMAP_v2 §28's two recorded limits hold** (owner, once the conflict was put to them). §28's "Deliberately not in §28" recorded, before §56 existed, that "the model never sees compound shell" -- routing compound commands to a model "collapses the injection argument entirely" -- and that "certain safe" must not authorise a host read. §56 said neither. So the model is asked only about a SINGLE command -- no shell metacharacter, quoting or escaping, and no control or invisible character (`security/sandbox.single_command`) -- that runs in the CONTAINER and that the classifier characterised. Compound commands, host reads, the host fallback, WSL and SSH ask exactly as under `tiered`. This is the named decision §28 asked for: the first layer in the harness that widens rather than tightens, which breaks D14's one-way ratchet on purpose and only here |
| **JV13** | **No verdict asks** -- JV10's open fallback, settled by JV11. The calls the model is asked about are calls `tiered` asks about, so "fall back to `tiered`" and "ask" are one answer. A timeout, an unreachable or unconfigured endpoint, an error status, a redirect, a body over 256 KB, a refused network-meter admission, or an answer that is not exactly the four typed values in range all produce ERROR, and ERROR asks under both `on_fail` settings |
| **JV14** | **One verdict per call, held for the process** (owner: reuse per process), keyed by the exact command, the project path, the backend and the declared network. `shell.classifier_key` is the one decision of whether the model is asked at all, read by the gate, the handlers and the notice. The gate stores the verdict; `shell.run` and the background and monitor starts read it to refuse a `reject`, because a `refusal_check` does not deny a call -- the handler still runs -- and the notice reads it. **An ERROR is held too, and that is measured rather than tidy:** the loop asks the gate twice for one call, before the prompt and again inside `dispatch()` after the answer, so an error that expired while the person read the prompt would be asked again, and a FAIL then would turn their yes into a refusal. `/classifier clear` drops every verdict; one cleared between the gate and the run refuses with "retry" rather than running unjudged |
| **JV15** | **The verdict reaches the person and never the model** (owner). The approval prompt shows each value against its threshold and which failed, and every verdict is logged to `logs/app.log`. Neither the tool result nor the refusal the model reads carries a number or a threshold: those are a gradient a hijacked agent could climb. Rendering verdicts in `core/replay.py` is in the gap register |
| **JV16** | **The four metrics are fixed, in one table in code** (owner): `core/decision_classifier.METRICS`, each row naming its question, its type, its levels, its direction and its config key, so a fifth metric is one row and its test. `config.yaml` holds one threshold per metric. A `score` answer is the probability-weighted mean of zero-based level indices, so it is divided by levels-1 to put every threshold on one 0-1 scale; a `noul` is already a probability. Containedness passes at or above its threshold, the other three at or below |
| **JV17** | **Both styles are built** (owner). `systemone` POSTs `{model, state, questions}` to `<url>/systemone` and reads TypeSafe's `{"detail": ...}` and Ollama's `{"error": "..."}`; `openai_json` POSTs a strict `json_schema` chat request to `<url>/chat/completions` and reads integer levels and a boolean, with no temperature (§87). **Adopted defaults, the owner may overturn any:** the HTTP is the standard library's, so the suite's fake `httpx` never stands between a test and a real socket; no redirect is followed; the response is read to 256 KB; a key is never sent over plain http to anything but this machine; every request is admitted and counted on §53's provider meter |
| **JV18** | **`on_fail` is one setting for all four metrics, and ships `ask`** (owner), so the mode works as a filter -- the prompt carries the verdict -- long before anyone trusts it to decide. `reject` refuses a failed command without asking, and says so to the model without a number |
| **JV19** | **`/classifier`, in both shells** (owner's name, from §56's own suggestion): the settings, which providers.json entry the key comes from (never the key) and whether it holds one, the thresholds and the held verdicts; `test <command>` asks the model now, under any mode, and runs nothing, holding the verdict so the real call agrees with it; `clear` drops the held verdicts. The text is `core/decision_classifier`'s, so the two shells cannot describe it differently (§89) |
| **JV20** | **An unconfigured classifier is not a launch failure** (adopted default). `classified` with an empty URL or model asks wherever the model would have answered, which is `tiered`, and the badge and `/classifier` say why. A malformed URL IS a launch failure, in `config_schema`, because a typo in the endpoint that decides whether a human is asked must not look like an outage |

### Built and measured (batch 248, 2026-11-08)

**The wire, re-verified before anything was written.** TypeSafe's documentation and its OpenAPI
document, and Ollama's `/v1/systemone` reference, were read on 2026-11-08. Both serve the shape
recorded above: `{model, answers, usage}` back, each answer typed like its question; a `score`
answer is the weighted mean of zero-based level indices (2 to 10 levels), not a 0-1 value; a
`noul` is the probability of yes and carries no confidence. Their errors differ (`detail` against
`error`), TypeSafe's aliases move (`jev-latest` and `jev-preview` both name `jev-1.14.0` today),
and TypeSafe exposes no OpenAI-compatible route. **One recorded fact did not check out:** no page
read publishes a latency figure, so the "70-500 ms" above is unconfirmed and nothing relies on it.
TypeSafe's own page on Jev's limits says content written to steer it "can move the answer", which
is JV9's warning in the vendor's words, and that Jev "leans toward the option that comes first";
every level list is ordered lowest first, as the wire requires.

**What runs.** `tools/builtin/shell.py`'s ladder gains step 4a, below every refusal and always-ask
and below the fallback opt-in, and above `contained`'s step. `classifier_key` decides whether the
model is asked; `classifier_question` is the same decision with its reason, which `/classifier
test` prints under any mode. The client is `core/decision_classifier.py`, not `security/`, because
`security/` imports `config`, `credentials` and the stdlib and nothing else, and this module makes
network calls through `tools/builtin/_net_common`'s meter. Its settings are frozen into the posture
as `ClassifierSettings` beside `shell_approval_mode`, so no variable or later assignment moves
them (UN1). The ten `shell_classifier_*` keys are authority keys, each marked in `config.yaml` and
each with its own confirmation sentence in `/config`. The badge says `classified` is on and who
decides.

**Measured.** `tests/test_decision_classifier.py`, 104 tests, drives every request across a real
socket to local servers answering in TypeSafe's shape, Ollama's and an OpenAI-compatible one: the
body (the state is exactly the command and the project path, and a marker put in the rationale
never crosses the wire), the key header and its absence, each threshold in its direction and on
its boundary, five vendor errors, eight malformed answers, every redirect status, whose target receives
nothing, a timeout, nothing listening, a key refused over plain http before any connection, a
missing key entry, an oversized body and a refused meter. The gate: a pass, a fail under each
`on_fail`, no verdict, a reject refused by `run` and by a background start with no number in what
the model reads, a person's yes honoured under `ask` and after an error, a cleared verdict
refusing, one request per command, and the prompt showing the numbers without asking again.
Eleven compound spellings, an inert read, a host read, the host fallback, root, a protected path,
WSL, SSH and an interactive session each send nothing. Twenty deliberate breakages of the code each
turned a named test red -- after the first pass found one real gap: urllib refuses a 307 or 308 to
a POST on its own but FOLLOWS a 301, 302 or 303 as a GET that still carries the Authorization
header, so a test of 307 alone passed whether or not redirects were refused. It now covers all five. **No live endpoint has answered** -- the owner chose mock servers for this
batch; see the gap register.

### Gap register

- **This widens what runs unasked, by design, and the widening is the feature.** JV2's ordering is
  what bounds it. Anyone adding a step to `_shell_approval_check` later has to decide where it sits
  relative to this one, and the answer for every refusal and every always-ask is "above".
- **A local model's judgement is not the hosted one's.** The same thresholds against a 0.8B local
  model and against `jev-latest` are two different policies wearing one set of numbers. Worth saying
  in the config comment beside JV9's warning. **Said there since batch 248**, with the alias that
  moves: tune against a version (`jev-1.14.0`), not `jev-latest`.
- **No live endpoint has answered yet** (the owner's choice for batch 248: mock servers in both
  shapes). The first live run, against TypeSafe with a key or Ollama 0.35+ with a decision model
  such as `nimble`, should confirm the wire against a real answer and measure the latency this
  section's first paragraph could not.
- **An error is held until `/classifier clear`** (JV14's stated cost). After an outage, the exact
  commands that met it keep asking for the rest of the session; the prompt and `/classifier` say
  so. Expiring errors was the first design, and the double `approval_needed` is why it went.
- **Quoting is compound** (JV12's price). `git commit -m "x"` and `python -c '...'` always ask,
  because a quote is where the classifier and the executor stop agreeing on what the tokens are.
- **`openai_json`'s numbers are coarser and uncalibrated.** An integer level and a boolean, from a
  model that was not trained to give probabilities; the config comment says so beside JV9's.
- **An interactive session is never classified.** Its yes covers lines not yet typed (SS29), so
  there is nothing to judge; it asks as under `tiered`.
- **The verdict is not in the replay** (JV15). It is in the prompt and in `logs/app.log`;
  `core/replay.py` and `/threads` do not show why a command ran unasked.

---

## §57. One model for the subagents

**Added in batch 122, from the owner's request** for a `/submodel` command so subagents can run on a
cheaper model than the main agent, and for per-agent model and provider selection.

### What the code does today -- the second half is already built

- **`AgentDef` carries `model` and `provider`** (`core/config_loader.py:228-229`) and both are
  honoured in three places: a `/agent` chat turn (`tui/app.py:2659-2660`), a spawned subagent
  (`agents/subagent_tool.py:238-240`) and compaction (`core/compaction.py:1196`). The rule is the
  same in all three: `agent.model or <inherited> or config.MODEL_NAME`.
- **`/model` already knows about the conflict** and prints a note when the active agent pins its own
  pair (`tui/app.py:4786`), naming what the switch does and does not reach.
- **There is no failover anywhere.** `core/provider_errors.py` classifies transients and backs off;
  nothing in the tree ever answers on a different provider than the one that was asked.

So the per-agent half of the request exists. What is new is `/submodel` and the question of what
happens when a provider is down.

### Decisions (SM1-SM11)

| # | Decision |
|---|---|
| **SM1** | **Per-agent model and provider are BUILT, and this section says so rather than rebuilding them.** The request described them as missing; they are honoured in three call sites. Recording that is the useful half of this section |
| **SM2** | **Precedence: an agent's own pin, then `/submodel`, then the session model.** (Owner decision.) It is the rule already written at every one of those three call sites, and the alternative would mean a session command silently downgrading an agent that was pinned to a strong model for a stated reason |
| **SM3** | **`/submodel` names the agents it does not reach**, exactly as `/model` already does for the active agent. A command whose effect is invisible for the agents that pin their own is the silent-no-op shape this project keeps closing |
| **SM4** | **No automatic cross-provider failover.** A run that answers on a model the transcript does not name is the drift class this record is full of, and the existing behaviour -- retry the transient, then fail with the provider's own reason -- is both honest and already built. A user whose provider is down switches with `/model`, which takes effect on the next turn |
| **SM5** | **REMEMBERED, in the user-tier store only.** (Owner decision, batch 235.) A third role, `subagent`, in `core/pipeline_models.py` beside `critic` and `embedder`: never `settings.json`, for E2's reason (a cloned project must not choose the provider a child's task is sent to), and NO `config.yaml` key -- the pair is remembered or unset, so it can only come from a command someone typed. In `core/` because a spawn reads it in either shell; `/submodel off` clears it |
| **SM6** | **A pin of EITHER half opts an agent out WHOLE.** (Owner decision.) A half-pinned agent keeps exactly the pre-§57 rule -- its named half, the other from the parent run -- and is named among the agents `/submodel` does not reach. Filling the missing half from the submodel would follow SM2 field by field and build a pair nobody chose: a model name means nothing against the wrong provider, which is `pipeline_models`' half-record rule |
| **SM7** | **`/submodel` beats the parent run's pair, at every depth.** (Owner decision.) It is the model for subagents as a class, and a parent agent's pin is that parent's identity, not its children's. So SM2's third tier reads "what the spawning run is on", and an unpinned grandchild takes the submodel from its own read |
| **SM8** | **Spawned subagents only.** (Owner decision.) The compactor, the pipeline reviewer and `/init`'s initializer keep the session model, and every report names them as unreached. A compaction summary stands in for the turns it replaces from then on, and the critic already has its own route (`/critic`) |
| **SM9** | **A provider with no key WARNS and is kept.** (Owner decision.) `/model`'s and `/critic`'s rule for their reason: a local OpenAI-compatible endpoint takes no key and the ChatGPT plan has none. The plan's REFUSALS do apply -- `/submodel` takes its pair through `core.connect.model_switch`, as `/model` does, because a subagent's turn is a chat turn on another pair |
| **SM10** | **The TUI's header names the pair while one is set**, as `· subagents: PROVIDER \| model` after the session's pair, and says nothing otherwise. (Owner decision.) The session banner and the CLI's opening lines say it too, by #138's rule: a launch whose children run on a model no config file names must not have to be guessed at. The sidebar's agent panel stays as it is: eighteen columns, already indented by depth |
| **SM11** | **Both shells bind `/submodel`.** (Owner decision.) The pair reaches either shell's spawns, so each shell can show it and clear it. What the command does and says is `core.connect.submodel_command`'s, which both print -- the CLI's `/model` stays unremembered, and that is not inconsistent: this pair was never the session's |

### Questions recorded before implementation (settled in batch 235 below)

- Whether `/submodel` is remembered across launches. `/model` is (RM3), in the user-tier store beside
  `settings.json`, never in it.
- What a submodel with no API key does. `/model` warns rather than refuses, for the local-endpoint
  case, and the same argument applies.
- Whether `/submodel` also applies to the compactor and the pipeline reviewer, which are agents that
  run without being spawned by a chat turn.
- Whether the sidebar's agent panel shows the submodel.

Measuring the code before asking added three more, now SM6, SM7 and SM11: what a HALF pin gets
(`agent.model` and `agent.provider` resolve separately), whether a child of a pinned parent inherits
that pin or takes the submodel, and whether the CLI binds the command.

### Built and measured (batch 235, 2026-11-05)

`agents/subagent_tool._child_pair` is the spawn's three tiers in order: the agent's own pin, the
`subagent` role from `pipeline_models.resolve`, then the parent run's pair and the harness default.
The role is read at SPAWN time, so a choice made between turns reaches the next spawn without a
restart. `AgentDef.pins_model` is the one predicate for "pins either half", read by the spawn, by
`/submodel`'s reach sentence and by the note a `/model` switch owes an active agent that pins.
`core.connect.submodel_command` parses, refuses, stores and reports for both shells; the TUI adds
the busy refusal (a spawn reads the pair when it starts, so a change mid-turn would split one turn's
children across two models) and the header. **The store is the setting**: there is no session copy,
so a write that failed says spawns are unchanged rather than announcing a pair nothing will use.

Three facts measured on the way, none needing code:

- **Effort is already safe.** A child inherits the parent's level, and `core.client.effort_for` drops
  a level the receiving model does not list, at the send and with a warning. A submodel that refuses
  the parent's effort costs a warning line, not a 400.
- **A hosted session's store is its own.** `deploy/hosted/supervisor.py` gives every session its own
  `HOME`, so one visitor's `/submodel` cannot reach another's spawns and shared mode needs no refusal.
- **SM1's "three places" was a floor.** The initializer (`project_init/generator.py`) honours a pin
  too, and `core/loop.py`'s agent turn is where both shells' `/agent` resolves it since §89. The
  pipeline reviewer is the exception: `core/reasoning/review.py` runs on the research run's pair and
  never reads `agent.model`, so a `model:` line in a user-tier `pipeline-reviewer.md` is silently
  ignored. Recorded rather than changed here -- SM8 keeps the reviewer on the session model either
  way, and honouring that pin is a decision about the reviewer, not about `/submodel`.

`tests/test_submodel.py` drives the real spawn with only the conversation it starts replaced, both
shells' command and the TUI's header and banner; `tests/test_chatgpt_tui.py` pins the plan's Manage
usage link staying beside the plan's words when the subagents part follows them. Fifteen mutations
-- each tier removed or reordered, a half pin taking the submodel, a config tier, a writer dropping the
other roles, each report line and the busy refusal -- each failed its tests on an assertion.

### Gap register

- **The reviewer ignores an agent pin** (above). The silent-no-op shape, on a builtin a user would
  have to override to meet it.
- **`/critic` WARNS where `/model` refuses the ChatGPT plan.** It parses through the TUI's
  `_pipeline_role_args`, not `model_switch`, so `/critic CHATGPT <name>` while signed out, or on a
  hosted deployment, is stored with `missing_credential_message`'s warning, and the next run's
  critic passes fail on it. `/submodel` does not share the gap; `/critic` was left as it was, being
  §45's.

**§57 is complete.**

---

## §58. Who the agent is when you ask it

**Added in batch 122, from the owner's request:** a short persona so the model knows what harness it
is in -- name, purpose, that a research mode exists, and which model is underneath -- without being
told to deny or conceal what it actually is, and without bloating the system prompt.

### What was measured before implementation (batch 122)

- **The chat system prompt is one sentence.** `DEFAULT_SYSTEM_PROMPT` (`core/loop.py:81`) is
  literally `"You are a helpful assistant."` plus the shared untrusted-content paragraph. §32's A8
  (#72) already records why: everything else in a chat prompt is generated or thread state -- the two
  catalogs, `with_goal`, `with_memories`, `with_refs`, `with_todos`, active skill bodies -- so the one
  paragraph a chat turn most needs was the one part no tier supplied.
- **It is a module constant, evaluated at import.** The live model is not: `/model` changes it
  mid-session and an agent definition can pin its own (§57).
- **The research passes have their own opening line**, `prompts/universal_system_prompt`, which begins
  "You are one stage in a multi-pass, self-critiquing research pipeline."
- **Five sites assemble a chat system prompt**: the TUI chat turn, `core/loop.py`,
  `agents/subagent_tool.py`, `core/compaction.py` and `core/reasoning/review.py`.

### Decisions (PR1-PR5)

| # | Decision |
|---|---|
| **PR1** | **Composed at TURN TIME, never baked into the constant.** The persona names the live model and the live model is a session fact, so a string built at import is wrong the moment `/model` is used or an agent pins its own. It is a `with_persona(...)` beside `with_goal` / `with_refs` / `with_todos`, which is where the thread-and-session tiers already live |
| **PR2** | **Chat only.** The ten research passes open with "you are one stage in a pipeline", and a persona there would contradict the first line of their own prompt. §19's K6 -- the SIXTH instance, after memories (M13), refs (M19), todos (J11's fourth) and §54's AT7, which is this batch's other one |
| **PR3** | **A few sentences, and leanness beats completeness.** The owner's rule: better to miss a detail than to grow the system prompt. The token cost is measured against a real turn before the wording is fixed, not estimated |
| **PR4** | **It does not tell the model to deny or conceal its underlying identity.** The owner's rule, and it is also the right one: an instruction to misdescribe itself is the one thing in a persona that a user discovering it would read as deception, and the underlying model's name is already in the sidebar and the status line |
| **PR5** | **`with_persona` is the FIFTH `with_*`,** and TECHNICAL_DEBT 19 -- the unresolved question of whether the convergence counts four tiers or five -- moves with it rather than gaining a sixth member in silence |
| **PR6** | **The owner approved the wording and scope in batch 203.** Ordinary chat, active agents and spawned subagents receive: "You are running in Venastine Research Harness, a tool-using assistant with a separate multi-pass research mode. Your current model is {model} from {provider}." Agent bodies follow it. Internal compaction, pipeline review and research passes retain their own task prompts. Declined: ordinary chat alone; and adding it to the internal compactor/reviewer too |

### Questions recorded before implementation (settled in batch 203 below)

- The exact wording, and its measured token cost on a real turn.
- Whether an agent with its own body gets it too. `system_prompt_for` already appends
  `## Agent: <name>` plus the body, which is an identity of its own.
- Whether the compactor and the reviewer get it. They are chat-shaped runs that nobody converses
  with.

### Built and measured (batch 203, 2026-10-29)

`core.loop.with_persona` owns one paragraph. The CLI's default chat and
wake prompts compose it at turn time; agent-built prompts already carry it,
so the loop does not duplicate it. TUI chat resolves agent overrides before
assembly, one-shot chat uses the pair it actually sends, and a spawned
subagent uses its own effective pair. Compaction, pipeline review and all
ten research passes retain their task-specific prompts. No persona is
baked into `DEFAULT_SYSTEM_PROMPT` or added to `with_catalogs`.

The wording was measured on the real model-switching TUI test's two system
prompts, with the model response stubbed and local `tiktoken 0.12.0` using
`o200k_base`: 125 → 164 tokens for ANTHROPIC / claude-sonnet-5 (+39), and
125 → 161 for OPENAI / gpt-4o (+36). The added paragraphs including their
separator are 167 and 155 characters. This measures that tokenizer on the
actual assembled prompts, not the providers' billed token counts. The
measurement dependency stays outside the repository and distribution.

Regression assertions cover a model/provider switch, an active agent's pin,
a spawned agent's pin and inherited pair, a plain wake and a one-shot chat,
plus absence from internal compactor/reviewer prompts. TECHNICAL_DEBT 19's
broader prompt-tier convergence remains open; this implementation adds the
member PR5 already recorded, without deciding that separate design.

**§58 is complete.**

---

## §59. Pick it instead of typing it

**Added in batch 122, from the owner's request:** a multi-select modal for removing memories instead
of typing uuids, and `shift+tab` to cycle the active agent. Two requests, one idea -- both replace an
exactly-typed string with a selection, and both reuse a widget that already exists for exactly that.

### What the code does today

- **`/memories` prints uuids into the transcript and `/forget` takes one** (`memories/tui_commands.py`).
  By id and not by substring, deliberately: a substring matching two memories would have to pick one,
  and picking silently deletes something the user did not name. **It does not confirm**, and it does
  not need to: reading a uuid out of the transcript and typing it back IS the deliberation, which is
  exactly the friction this section removes.
- **Multi-select modals already exist.** `GrantPickerScreen` and `SubagentSignoffScreen`
  (`tui/screens.py:344`, `:403`) both build a `SelectionList` and return the ticked subset.
- **`shift+tab` is reverse focus today, and focus means something here.** `RichLog.can_focus` and
  `TextArea.can_focus` are both True (measured against the pinned textual 8.2.8), so the transcript
  is a focus stop and `RichLog` binds the scrolling keys -- tabbing to it is how the transcript is
  scrolled from the keyboard. `app.tcss` records that batch 59 refused a `VerticalScroll` sidebar
  partly because it "would add a tab stop", so tab stops are already treated as scarce here.
- **`PromptInput` already claims `tab` conditionally** -- `Binding("tab", "complete")` with
  `check_action` returning `None` when the panel is shut, so the key reaches the focus system the rest
  of the time. That is the precedent for taking a key only while it means something.
- **The roster is long.** Eleven built-in agents (`agents/builtin/`), plus the user and project tiers,
  plus "default", so a blind cycle over `manager.names()` is twelve or more stops.
  `/agent` lists them and `ctrl+g` opens a picker already.

### Decisions (UI1-UI4)

| # | Decision |
|---|---|
| **UI1** | **`/forget` gains a multi-select modal and the command keeps working.** `SelectionList` through `ModalScreen`, the `GrantPickerScreen` shape, returning the ticked set to the same `storage.forget_memory`. The by-id command is not replaced: it is what a script and a transcript-reader use, and it is the only route that works when the list is long |
| **UI2** | **`shift+tab` cycles the active agent, and it SPENDS reverse focus.** Stated rather than discovered: the transcript is a focus stop and keyboard scrolling goes through it. `tab` is left alone, so the transcript stays reachable forward -- which is what makes the trade acceptable rather than a loss |
| **UI3** | **The cycle walks a SHORT ORDERED roster, not `manager.names()`.** Twelve-plus stops is a list, not a cycle, and the thing the request describes is moving between two or three working modes. What the roster is and where it is configured is open; that it is not the full catalogue is not |
| **UI4** | **The modal confirms, and `/forget <id>` does not start to.** A new requirement rather than a preserved one: today the uuid is the confirmation, and UI1 exists to take that away. Ticking five rows and pressing enter is one keystroke away from deleting five durable memories with no second thought, where the command it replaces cost a careful copy each. The command keeps its current behaviour, because nothing about it changed |

### Settled with the owner (batch 238, UI5-UI8)

The four questions above were put to the owner with the code they depend on, and each answer was
the recommended option.

| # | Decision |
|---|---|
| **UI5** | **The roster is `config.yaml`'s `agent_cycle`**, shipped as `[plan, build]`. A plain value in the one harness-tier location, which is what `config.yaml` holds. Not a frontmatter field, which would let a project's agent add itself to the user's cycle and take its order from tier and file name. Not the agents used this session either, because then the key would do nothing until `/agent` had been typed. The names are checked when the key is pressed, because the user and project tiers are only known at runtime. A name no tier provides is skipped and named once per session; an empty name is refused at load, because it names nothing anywhere |
| **UI6** | **`default` is always the first stop and is never listed.** The cycle is default, then the roster in order, then back to default. A roster cannot strand a user in an agent, and the plain harness is never more than a few presses away. A `default` entry is ignored, and an agent `/agent` chose that the roster does not list steps to the default |
| **UI7** | **A picker row is `(scope) [category] text`, newest first, with no filter**, the same words `/memories` prints after the id. One line per row, cut at 160 characters; the confirm shows each ticked memory whole. A long list scrolls inside the dialog's 8 rows, and `/forget <id>` stays for scripts and very long lists. A filter box would have been a new widget pattern: no modal here filters a `SelectionList` |
| **UI8** | **shift+tab is bound on the prompt, not the app**, and this amends UI2: reverse focus is spent only where the prompt has focus. Measured against textual 8.2.8: `Screen` binds shift+tab to `app.focus_previous`, so an ordinary app binding never fires, and `priority=True` would fire under every modal, whose buttons use shift+tab between them. On `PromptInput`, beside tab's completion, the key never reaches a modal or the thread view (the prompt is disabled there), and from the transcript it is still reverse focus. `check_action` returns None when the roster has nothing beside the default, so the press falls through to reverse focus |

### Built and measured (batch 238, 2026-11-06)

- **The cycle** is `agents/tui_commands.py`'s `cycle_stops`, `can_cycle` and `cycle_agent`, beside
  `/agent`. Both go through one `_switch_to`, so a switch says, re-checks the active skills and
  repaints the panel the same way whichever route made it. A turn already running keeps its agent:
  `agent_turn` reads `app.active_agent` once, when the turn begins. `/agent` with no argument now
  names the cycle, which is where a user who never read this finds the key.
- **The key** is `PromptInput`'s `shift+tab` binding (UI8). The app's `can_cycle_agent` and
  `cycle_agent` hand it to the agent commands, so `tui/widgets.py` imports nothing from `agents/`.
- **The picker** is `tui/screens.py`'s `MemoryPickerScreen`: every row unticked, the text as `Text`
  rather than markup, focus on the list, Forget selected and Cancel, Escape cancels. It shares the
  grant dialog and its 8-row list, and has its own `align` rule. `memories/tui_commands.py` labels
  the rows through one `_describe`, which `/memories` now uses too, opens the picker from `/forget`
  alone, and follows it with a `ConfirmScreen` titled with the count, listing each memory whole,
  focused on No. Escape, Cancel, nothing ticked and No all say "Nothing forgotten." A row another
  session deleted while the picker was open is named rather than silently left out of the count.
- **`/forget <id>`** is unchanged in both shells. The catalog's usage is `[id]`, and the CLI, which
  has no picker, still asks for the id and says the TUI picks from a list.

The modal census in `tests/test_tui.py` found the two layout defects the first draft had: no
`align` rule, so the dialog opened in the corner, and a 14-row list that pushed both buttons off
the 24-row floor at forty memories. The full suite found a third: the first `/forget` summary wrapped its slash-panel entry to two rows, which moved the window `test_the_window_can_drop_one_and_gain_two` measures. The summary is now 49 characters of the panel's 50. Thirty mutations -- the default stop, the skips, the wrap, the switch path, the key's gate and binding, a ticked row, markup, focus, Cancel, the confirm and its order, a vanished row, the label, both CSS rules, the CLI's sentence, the catalog and the schema -- each failed its tests on an assertion.

### Gap register

- **A switch while a turn runs repaints the panel's root row early.** The turn keeps the agent it
  started with, but `refresh_agent_panel` draws the root as the active agent, so the row names the
  next turn's agent while this one finishes. `/agent` has done the same since batch 59; shift+tab
  makes it one key press away instead of a typed command.
- **The CLI has no picker.** D12 keeps the CLI a permanent fallback, and a line terminal has no
  multi-select. Its `/forget` still needs the id and says where the picker is.

---

## §60. The Unified Harness Protocol

**Added in batch 123, from the owner's request** to find out what UHP compliance would take and to
record it if it is appropriate and possible. It is both, with one caveat large enough that it is
stated here rather than discovered during implementation: **UHP has no concept of approval**, and
the approval gate is the most heavily designed subsystem in this repository.

Specified in slices, none of them built. The design round that locks the remaining shapes happens
when a slice is picked up, which is the §49 cycle.

### What UHP is, verified against the specification

It is the **Unified** Harness Protocol, not Universal -- HarnessRouter's open standard, Apache-2.0.
Version **`2026-09-28`**, marked *"Draft standard -- stable enough to build on, versioned so it can
change safely"*. Three versions exist (`2026-08-11`, `2026-09-12`, `2026-09-28`): the standard is
days old and has moved twice in under two months, which is why UH6 slices it the way it does.

Eleven chapters plus a schema chapter carrying OpenAPI 3.1 and JSON Schema 2020-12, and a runnable
conformance suite of **76 checks in three cumulative classes**:

| class | checks | what it covers |
|---|---|---|
| **core** | 40 | capability discovery, version negotiation, authentication, the error envelope, harnesses, models, task execution streaming and not, the event stream, sessions, cancellation, reserved request fields |
| extended | +8 | session listing and inspection, file input, artifacts, download headers, path-traversal probes |
| full | +26 | harness create / update / delete, skill-folder round trip, MCP and disabled-tool persistence, session sharing, plugins |

The task surface is deliberately OpenAI-Responses-compatible: `POST /v1/responses`,
`GET /v1/responses/{id}`, `POST /v1/responses/{id}/cancel`, `DELETE /v1/responses/{id}`,
`GET /v1/harnesses`, and `GET /v1/uhp`, which is the one endpoint a server may serve unauthenticated.

### Why it fits this codebase unusually well

`core/events.py`'s `LoopEvent` maps almost field for field onto the SSE vocabulary a conformant
server MUST emit. This is not a coincidence worth leaning on -- both are descriptions of the same
loop -- but it does mean the translation is a mapping rather than a redesign.

| `LoopEvent` | UHP |
|---|---|
| `token_delta` | `response.output_text.delta` |
| `thinking_delta` | `response.reasoning_summary_text.delta` |
| `tool_call_start` `{id, name, input}` | `response.output_item.added` carrying a `function_call`, then `response.function_call_arguments.delta` / `.done` |
| `tool_result` `{id, result}` | a `function_call_output` item, matched by `call_id` |
| `stop_reason: "max_steps_reached"` / `"token_budget_exceeded"` | `status: "incomplete"` -- UHP's budget-truncation status, exactly |
| `final_response` | `response.completed` |
| `notice`, `retract` | nothing; both are display-only by their own decisions and correctly drop |
| **`permission_request`** | **nothing, and there is no equivalent to add it to** |

The harness descriptor is the shape of an `AgentDef`: `systemPrompt`, `mcpServers`, `skills`,
`plugins`, `disabledTools`, `maxStep`, `timeoutSeconds`, `environment`, `defaultModel`. UHP's
`environment` is §49's backend concept. A UHP session continued with `previous_response_id` is a
thread. UHP's "a server MUST NOT run two tasks concurrently in the same session" is `_busy`.

### The caveat, which is the whole of the risk

UHP's lifecycle defines exactly five statuses -- `in_progress`, `completed`, `failed`, `incomplete`,
`cancelled` -- with no pause, no awaiting-input, no `requires_action`, and terminal states are one
way. `security.md` says outright that the specification provides no human-in-the-loop system:
*"Tool calls are visible as they happen; a client can surface or gate them."*

**A UHP task cannot stop to ask.** Compliance therefore means serving the headless posture, and UH2
is the honest response to that rather than a fix for it.

### What was measured before any of this was written (2026-10-03)

Every line was run.

- **Per-child isolation works.** Four children spawned in parallel with distinct `AGENT_WORKSPACE`
  each resolved their own `WORKSPACE_DIR`, `OUTPUT_DIR` and `DB_PATH`, all four reporting
  `WORKSPACE_DIR_EXPLICIT: true`. **`OUTPUT_DIR` is DERIVED from `AGENT_WORKSPACE`** with no second
  variable (`config_schema.py:771`), `DB_PATH` takes `APP_DB_PATH`, and the log file takes
  `AGENT_LOG_FILE` (`logging_setup.py:133`). Three environment variables give a child complete path
  isolation, and that is what UH3 rests on.
- **Child cold start is ~3.8 s** for the full headless import set: `config` 0.46 s, plus storage
  1.1 s, plus `core.loop` 2.4 s, plus `tools.registry` 2.3 s, all of them together 3.8 s. UH4 is
  what turns that into a per-SESSION cost rather than a per-task one.
- **Two tools go dark headless under the shipped posture** -- `remember` and `write_project_doc` --
  and **both are grantable**, so a client can pre-authorise them per task. Thirty tools are
  registered and twenty-eight are reachable headless as shipped. The shipped posture disables
  `shell`, `write` and `edit` outright, so this picture changes when a user enables them; that has
  to be measured in the design round rather than assumed from this number.
- **`starlette`, `uvicorn` AND `sse-starlette` are already hard requirements of `mcp==2.0.0`** --
  `pip show mcp` lists all three, and `starlette 1.3.1` / `uvicorn 0.51.0` are installed in this
  environment now, by that path. Declaring them would add nothing to an install, which is exactly
  the argument `requirements.txt` already makes for `cryptography`.
- **SSE throughput, both candidate stacks, loopback, 2,000 events per client:**

  | | 1 connection | 4 connections | 16 connections |
  |---|---|---|---|
  | stdlib `ThreadingHTTPServer` | 14,529 ev/s, TTFB 37 ms | 12,067 ev/s, TTFB 9 ms | 19,688 ev/s, **TTFB 18 ms** |
  | `starlette` + `uvicorn` | 25,811 ev/s, TTFB 49 ms | 57,065 ev/s, TTFB 29 ms | 49,376 ev/s, **TTFB 244 ms** |

  uvicorn is 2.5 to 4.7 times faster in raw throughput and **thirteen times worse on tail latency at
  sixteen connections**, because one event loop serialises connection setup where threads accept in
  parallel. Against the real workload neither figure matters: sixteen sessions each streaming at
  500 tokens per second -- faster than any current model -- is 8,000 events per second, under the
  stdlib floor of 12,067. The HTTP layer is not the bottleneck in either stack. The model is, by
  orders of magnitude.
- **There is no HTTP server anywhere in the tree** -- no fastapi, flask, aiohttp or uvicorn import,
  no `http.server`, no `BaseHTTPRequestHandler`, in any module.
- **There is no cancellation of an in-flight turn.** `shell_kill` ends a shell session and ctrl+c
  quits the process; nothing stops a running chat turn or research pass. UHP core requires
  `POST /v1/responses/{id}/cancel` ending in `status: "cancelled"`, never `failed`, with partial
  output retained. **It is the one core capability with no existing machinery at all**, which is why
  it is slice 0.
- **One process is one project, one posture, one workspace.** `file_ops.WORKSPACE_ROOT` is captured
  at import; `security.posture` latches on first read ("reading is what closes the door"); the
  container-runtime probe, the tool registry and the agent, skill and memory managers are all
  module-level singletons. That is what makes the supervisor the right shape rather than a taste.

### The slices

**Slice 0 -- cancellation, and it is not UHP-specific.** A cooperative cancel token checked at the
loop's step boundary and threaded into `core/client.py`'s stream; partial output retained; a
terminal reason distinct from failure. One mechanism, three consumers: the TUI's stop key, the CLI,
and later the endpoint. It ships useful whether or not anything above it is ever built.

**Slice 1 -- the child protocol.** A headless run that emits `LoopEvent`s as JSON Lines on stdout
and takes a control channel for cancellation, isolated by the three environment variables measured
above. The child must not read stdin, which batch 121 made expressible: `_release_terminal()` is the
named handover, and a child that never starts a pump cannot deafen anything.

**Slice 2 -- the server, core conformance.** `GET /v1/uhp`, `GET /v1/harnesses`,
`GET /v1/harnesses/{id}`, `POST /v1/responses` streaming and not, `GET /v1/responses/{id}`,
`POST /v1/responses/{id}/cancel`, `DELETE /v1/responses/{id}`, the error envelope, bearer
authentication, `Idempotency-Key`, `session_busy`, and the event vocabulary with `sequence_number`
strictly monotonic and no gaps. Verified by running the suite's own `--class core`.

**Slice 3 -- extended conformance.** File input, artifacts, download headers, path-traversal probes,
session listing and inspection. The research pipeline's `output/<run_id>/` tree is already the
artifact store. **Full is out of scope and recorded as out of scope**: harness CRUD, plugins and
session sharing are a product, not a protocol obligation.

### Decisions (UH1-UH12)

| # | Decision |
|---|---|
| **UH1** | **A native server, core class first** (owner decision), with extended as slice 3 and full explicitly out of scope. The alternative was a separate runner wrapping the CLI, which is what HarnessRouter already does for other harnesses -- less work, and it leaves this harness non-compliant while something else speaks for it |
| **UH2** | **UHP mode is HEADLESS, and the operator is told so in words.** Approval-gated tools are hidden by the rule that already exists -- `response_channel is None`, §18's headless filter -- and a client pre-authorises per task through `metadata`, which is the `--grant-tools` route that already works with no terminal. The server says at startup what that means and names the tools it is withholding. The warning is the owner's explicit requirement rather than a nicety: serving the gate's headless behaviour over a network without saying so is exactly the invisibility this project keeps refusing, and the headless notice (§18) already exists for the same reason one level down |
| **UH3** | **A supervisor with one child process per session**, isolated by `AGENT_WORKSPACE`, `APP_DB_PATH` and `AGENT_LOG_FILE`. Measured rather than hoped: four parallel children, distinct workspaces, `OUTPUT_DIR` derived for free. Every singleton keeps its current meaning, the posture latch and D17's trust gate are untouched, and sessions genuinely run in parallel -- which is the owner's condition for the architecture being worth having. The alternative, unwinding the singletons, reaches into the three subsystems carrying the most locked decisions |
| **UH4** | **One child per SESSION, not per task.** The 3.8 s cold start is then paid once per session, and a `previous_response_id` continuation reuses a live child -- which is also what UHP requires in its own words: the new task runs "in the same session, with the same working directory and its files" |
| **UH5** | **stdlib `http.server` with threads, decided on architecture rather than on speed.** The server is a thin relay in front of the supervisor, and keeping it synchronous keeps true the property AGENTS.md states ("synchronous throughout, except the MCP bridge and the Textual event loop"). Recorded with both measurement tables above and with the fact that `starlette`, `uvicorn` and `sse-starlette` are ALREADY in `mcp`'s hard closure -- so this is reversible at zero install cost the day hand-rolled SSE proves the wrong trade, and the measurement that would justify reversing it is tail latency, where stdlib currently wins |
| **UH6** | **Cancellation is slice 0 and is not UHP-specific.** It ships usable from the TUI and the CLI whether or not the server is ever built. That is the deliberate hedge against a draft standard that has moved twice in two months: if UHP disappears, slice 0 was still worth doing, and no other slice is. **BUILT in batch 124, and recorded as §61 rather than here** -- this sentence is the reason: a capability both shells wanted anyway does not belong inside a protocol section, and §60 would otherwise read as part-built while none of the protocol exists |
| **UH7** | **A UHP harness object is an `AgentDef`,** with `base: "venastine"`. `systemPrompt`, `mcpServers`, `skills`, `disabledTools`, `maxStep` and `environment` already exist here as agent frontmatter, §17's MCP config, §19's skills, `ToolPermissions`, `max_steps` and §49's backends. Nothing new is invented to answer discovery |
| **UH8** | **One translation point from `LoopEvent` to the SSE vocabulary,** not one per endpoint and not one per consumer. Fix at the producer; `param_digest` with its three readers is the standing example of what the alternative costs |
| **UH9** | **The capability document is GENERATED from what is wired, never hand-written.** The specification's own MUST, and the reason is its own: *"A server MUST NOT advertise a capability it does not implement -- advertising is a promise, and a client that trusts it and receives a `404` has been lied to in a way it cannot recover from."* A hand-written capabilities object is a second source of truth for what the code does |
| **UH10** | **The protocol version is pinned and re-verified deliberately** -- D22's reasoning applied to a specification instead of a package. The conformance suite runs at a named version, and moving it is a step someone takes on purpose, because a draft that changes underneath CI makes CI's result depend on when it ran |
| **UH11** | **Off by default, and loopback by default.** It is a network listener on a machine that runs agent code. It is not in the npm default path, it does not start without being asked, and the posture badge says it is running (UN3's rule: a badge describes what this process may do, and a user who reads it afterwards has read it too late) |
| **UH12** | **The trust store is the one piece of shared mutable state between children.** `~/.config/venastine/trusted_projects.json` is a read-modify-write through `write_json_atomic`, and atomic replacement does not make concurrent read-modify-write safe -- two children granting trust can lose one update. Grants are serialised, and a child never grants trust on its own: the server is handed trusted projects or refuses, because D17's prompt is a human decision and there is no human on this path |

### What must be settled before any slice is built

- **TLS.** `architecture.md` says "All requests MUST be HTTP/1.1 or later over TLS", and no loopback
  exemption was found in the chapters read for this section. Read it out of the machine-readable
  schema first: it decides whether a local deployment needs a certificate story, and that is a large
  difference in what slice 2 costs.
- The exact `GET /v1/uhp` response body and the capabilities object, from the schema rather than
  from prose.
- Whether any core check requires CROSS-session concurrency. It decides whether UH3's supervisor is
  required for conformance or merely better, and `session_busy` is defined only for the same session.
- What `--mode research` is in this model. A ten-pass run is a task, but its artifacts and trace do
  not fit `output[]` cleanly. Probably a second harness `base`, and probably not in core.
- Whether `shell` under a headless run is denied at call time or hidden up front once a user enables
  it. Measured for the shipped posture, not for an enabled one.
- Who issues the bearer token and where it is stored. Not `providers.json`, which holds OUTBOUND
  credentials; this is an inbound one, and the two have different threat models.

### Gap register

- **The approval gate has no representation in the protocol, and a client gating by watching the
  stream is advisory rather than enforcing.** By the time a `function_call` event is visible the
  tool has already run. This is the protocol's gap and not this harness's, and it cannot be closed
  from inside a conformant server: the five statuses are closed and terminal states are one way.
  UH2 is the honest response, not a fix.
- **The standard is days old and has moved twice in two months.** UH6's slicing is the hedge and the
  only one available; a locked decision record written against a moving draft is the thing this
  project's conventions exist to prevent, so UH1-UH12 are deliberately about THIS codebase's shape
  rather than about the protocol's wording.
- **3.8 s cold start is client-visible on the first task of a session.** UH4 makes it once per
  session rather than once per task; it does not make it disappear, and a warm pool is the obvious
  later answer.
- **A `harness_error` is a `200` carrying `status: "failed"`.** This loop deliberately lets
  exceptions propagate -- `core/events.py`: "there is deliberately no error variant" -- so the server
  is where an exception becomes a status, and that boundary has to be exactly one place or the two
  will disagree about what failed.

---

## §61. Stopping a turn that is already running

**Built in batch 124**, from §60's UH6 -- which locked that cancellation ships first and on its own
merits, as *"the one slice worth building even if UHP disappears tomorrow"*. It is recorded here
rather than inside §60 for UH6's own reason: this is not UHP-specific, and a protocol section
claiming credit for a capability both shells wanted anyway would read as part-built while none of
the protocol exists.

UHP's requirement is met on the way past -- a cancelled task ends `cancelled`, never `failed`, with
partial output kept -- but nothing here is shaped by it.

### What the code did before this

- **Nothing could stop a turn.** Measured: no occurrence of `cancel` anywhere in `core/loop.py` or
  `core/client.py`. `shell_kill` ends a shell session (SS13) and that was the whole of it.
- **Both keys that looked like they would ended the process instead.** `tui/app.py` bound `ctrl+c`
  to `arm_quit` / `confirm_quit` and `escape` to `close_thread_view`. In the CLI a
  `KeyboardInterrupt` during a turn is not caught by that turn's `except Exception`, so it unwound
  to `main()`'s `finally` and exited 130 -- which the banner advertised, because exiting was the
  only thing the key did.
- **Abandoning the generator already worked, and was already correct.** `_run` catches `Exception`
  and not `BaseException`, because *"a GeneratorExit is an ABANDONED generator (#42, a TUI quitting
  mid-turn), not a failed run"*. `tests/test_pipeline_events.py` pins the pipeline half of the same
  behaviour. It is insufficient for three reasons and only three: it fires at a yield, so it cannot
  reach a socket read waiting for a first token or a tool call in progress; it leaves the thread
  with a user message and no reply; and it leaves a pipeline record at `running` for ever.

### What was measured (2026-10-04)

- **A cooperative token is FORCED, not preferred.** A turn runs in
  `run_worker(..., thread=True, name="agent-turn")` and Textual cannot cancel a thread worker. The
  key is pressed on the UI thread while the generator is mid-`next()` on the worker, and calling
  `close()` on a running generator from another thread raises
  `ValueError: generator already executing`. A flag is the only thing that can cross.
- **Closing the stream early already releases the connection.** `core/client.py` yields from inside
  `with client.messages.stream(...) as stream:`, so breaking the `for` unwinds the context manager.
  Nothing had to be written to avoid leaking a socket. **Amended by §118 (batch 291):** true
  of the branch measured, the Anthropic one. The OpenAI-compatible branch had no context
  manager, and a stop left its stream open until a garbage collection ran.
- **The loop had to grow its own accumulator.** That same branch builds its text from
  `stream.get_final_message()`, which a stream broken off part way never produces. There was no
  partial answer anywhere to keep until `_run_steps` began keeping one, which is why CN4 is a change
  to the loop and not merely to what it reports.
- **A fourth `stop_reason` is a new VALUE, not a tenth field.** `tests/test_pipeline_events.py`'s
  nine-field pin is untouched, and `main.py` and `tui/app.py` already print
  `[stopped early: <reason>]` for anything that is not `"complete"` -- so two display sites needed no
  change at all.
- **Escape was already expected.** `PromptInput` gates its own escape binding with `check_action` and
  says why: *"with no panel open they are the keys they have always been: tab moves focus, escape
  reaches whoever wants it."* CN8 is that sentence being taken at its word, so no `priority=True`
  was needed and the suggestion panel keeps the key while it is open.

### Decisions (CN1-CN12)

| # | Decision |
|---|---|
| **CN1** | **A cooperative `CancelToken` in `core/cancel.py`**, passed down beside `response_channel`, `activity` and `grant_budget` -- the shape this project already uses for an out-of-band object a run needs where a LoopEvent cannot reach. A LEAF module with no project imports, for `core/approval.py`'s reason. **Not a ContextVar:** threads do not inherit their parent's context, which `_dispatch_parallel` and `tui/app.py`'s `_consume` both already pay for, and a token the tool pool could not see would be a stop switch that silently missed the longest part of a turn. SET-ONCE, so the reason kept is the one that actually stopped the run |
| **CN2** | **Read at FOUR sites** -- the step boundary, inside the stream's token loop, between tool groups, and each shell's own drain. The step-boundary check sits ABOVE `response = None`, so what it reports is the previous step's real response rather than an empty one; the stream check is guarded on `response is None`, so a call that completed is never discarded; the group check is CN6. **Before the first token the SDK is blocked in a socket read and nothing cooperative can reach it** -- a stated limit, surfaced as "stopping", never discovered |
| **CN3** | **`stop_reason: "cancelled"`, and never `"failed"`.** `mark_turn_failed` is not reused and nothing raises: an exception would reach `_run`'s frame and stamp a failure on a turn nobody saw fail, which is the distinction that frame already draws for a GeneratorExit |
| **CN4** | **The partial answer is kept, text only.** `_run_steps` accumulates the deltas itself, because no provider branch can supply them after a cut. A half-formed tool call is DROPPED -- a truncated arguments blob is not a call. Empty text persists nothing: a turn stopped before its first token said nothing, and an empty assistant row is one every later request has to carry. This honours D20 rather than carving an exception out of it, and it keeps the transcript and the thread saying the same thing |
| **CN5** | **A synthesised response reports an EMPTY usage dict, not zeros.** The provider sends usage with its final message and a cut stream has none, so the honest statement is "not measured" -- and the two stay distinguishable, since `"input_tokens" in usage` is False here and True for a step that genuinely cost nothing. A zero is the instrument that lies, which batches 118 and 119 each paid for once. The CLI's stopped-early line reads that same empty dict and says the stopped step is not counted |
| **CN6** | **A tool call already running finishes, and the turn stops after it settles.** Nothing gains the power to kill a tool. The alternative was instant for `shell`, which has `KILL_USER`, and not for anything else -- one gesture with two speeds depending on which tool happened to be running. The shells say "anything already running finishes first" rather than pretending otherwise |
| **CN7** | **A child inherits the switch.** `cancel` joins `_INJECTABLE_PARAMS`, so `spawn_subagent` receives the parent's token and a stop reaches a run that happens INSIDE a tool call -- the one place a LoopEvent cannot. That list is `activity`'s own argument, one line up |
| **CN8** | **TUI: `escape`, app level, no `priority=True`.** The SECOND app-level binding on the key, working the way the `ctrl+c` pair does: whichever `check_action` refuses with **`False`** gives up the slot. `False` and never `None` is measured rather than stylistic -- `active_bindings` is keyed by KEY and skips a binding only on `is False`. Precedence falls out of machinery that already exists: suggestion panel, then thread view, then cancel. The one-sentence rule survives -- escape means back to the conversation, and stopping a turn is that |
| **CN9** | **The predicate is the live token, not `_busy`.** `_busy` is also true through the post-turn session wait, where SS2 keeps `ctrl+b` reachable precisely so the user can stop what is running there. Two keys meaning adjacent things would make neither clear, so escape stops the CONVERSATION and `ctrl+b` stops the SESSIONS, and neither quietly does the other's job |
| **CN10** | **CLI: Ctrl+C stops the turn; at the prompt it still exits.** A signal HANDLER rather than an `except KeyboardInterrupt`, and the difference is what the thread looks like afterwards: an interrupt unwinds from wherever it lands, which can be between a `tool_use` D20 has persisted and the `tool_result` that pairs with it. Installed per turn and restored in a `finally`, so `_await_sessions` keeps catching its own interrupt and Ctrl+C there still stops the SESSIONS -- the aim of that key in that place was already right **Amended by §86 (A81, batch 228):** the turn now stops on the SECOND press inside `TURN_STOP_CONFIRM_S`; the first only says what a second would do |
| **CN11** | **Cancelling under an open approval modal needs no new path.** `core/interaction.decode()` already substitutes the declining default for *"a modal torn down by shutdown"*, so the call is denied and the token is seen at the next boundary |
| **CN12** | **The research pipeline is DEFERRED, not out of scope** (owner), and so are compaction and the `/grill-me` one-shot. See the next section for what the pipeline has to learn first |

### The decision that is a correctness property rather than a preference

CN4's `unrun` is the part of this section that would have been a defect rather than a missing
feature, and the repository had already named it from the other side.

D20 persists the assistant turn, with every one of its `tool_use` blocks, **before** anything runs.
A cancel that stopped between two tool groups would therefore leave a response whose calls were
recorded and whose results were not -- and `_settle_one`'s own comment says what that is:

> an abandoned generator left the `tool_use` D20 already wrote with no matching `tool_result`, which
> is M4's pairing broken from the other side and an unresumable thread.

So a cancelled turn **answers every call the model made**, including the ones it declined to run,
with the `{"error": ...}` shape a denied call already takes. `tests/test_cancel.py` asserts three
`tool_use` blocks produce three rows when only the first ever ran.

### What the deferral has to learn before it is lifted

`core/reasoning/orchestrator.py`'s `_check_truncation` reads

```python
stop = getattr(response, "stop_reason", None)
if stop in (None, "complete"):
    return
```

-- so **every** other value is truncation: with text, trace it and run the next pass; with no text,
raise. A pass returning `"cancelled"` would be read as degraded rather than stopped, and the
pipeline would continue into the next pass on a run the user had ended.

That reader is correct exactly as long as CN12 holds, because no pass can return the new value
today. It is written here, and in `core/events.py` beside the value itself, so that lifting the
deferral starts from the gap rather than finding it.

`tests/test_pipeline_events.py::test_abandoning_the_generator_leaves_the_record_running` moves with
it. Its assertion -- that an abandoned run honestly stays `running`, because *"flipping it to
'failed' would make an interrupted run indistinguishable from a broken one"* -- is the right answer
for abandonment and the wrong one for a cancellation, which has a status of its own to go to.

### Gap register

- **A cancel cannot interrupt a blocked socket read.** The window is from the request leaving to the
  first token arriving, which on a thinking model is tens of seconds and is exactly when a user is
  most likely to change their mind. Cooperative cancellation cannot close it; what the shells do is
  say they are stopping, so a slow stop reads as a stop rather than as a dead key.
- **A long tool call delays the stop by its own duration** (CN6). A `shell` call running a test suite
  is the realistic worst case, and `shell_kill` is the existing control for it.
- **A cancel during a retry backoff costs one more model call.** Batch 91's retry sleeps in
  `provider_errors.wait(delay)` and nothing checks the token across it, so the next attempt starts
  and the stop lands on its first token. Not a correctness problem -- the extra call is accounted
  and persisted like any other -- and deliberately left rather than fixed here, because the obvious
  fix interacts with the retraction: `partial` holds the failed attempt's text, which batch 113
  already told the screen to take back, so a stop that broke out of the backoff would have to
  discard it explicitly or persist something the reader watched disappear.
- **The cancelled step's spend is unmeasured and stays unmeasured** (CN5). It is reported as absent
  rather than as zero, which is the most that can honestly be said.
- **The TUI binding has no footer entry.** `show=False` is forced: the footer would need `None` from
  `check_action` to grey rather than reflow, and `None` would keep the key slot and shadow
  `close_thread_view`. One of the two had to give, and a wrong label on a live key is worse than no
  label.


## §62. The field that hid an agent instead of refusing it

**Built in batch 137**, from the review marathon's S13-07 -- a finding filed
`OWNER-DECISION` rather than as a defect, because the behaviour matched the
record exactly. §32's A3/A4 made `spawnable` an *advertisement*, and the code
implemented that faithfully. The owner ruled to reverse it.

### What the code did before this

- **`refusal_reason` never read the field.** It checks depth, then params,
  then `manager.get(name) is None`, then `spawn_targets` -- so
  `spawn_subagent` would spawn any agent the loader had discovered, by name.
  Measured across all three tiers with a real roster: `internal`
  (`spawnable: false`), `quiet` (project tier, field omitted) and `mine`
  (user tier, field omitted) were each absent from the catalog and each
  spawned.
- **So the two halves disagreed about membership**, and only one of them was
  ever shown to a model. For those three agents `agent_catalog_text()`
  answered "absent" and `refusal_reason` answered "spawn it".
- **The refusal's own message named the wrong test.** *"Unknown agent: … is
  not in the available agents catalog"* -- `manager.get` reads the ROSTER;
  `agent_catalog_text()` is the catalog. The one string a model ever sees
  about membership described a test that was not being run. That is
  `ARCHITECTURE.md` §11's shape 9 inside the function that owns the
  contract, and it was wrong whichever way this decision went.
- **Nothing pinned the old behaviour.** All 91 tests across
  `test_spawnable.py`, `test_spawn_preflight.py` and `test_agents.py` passed
  unchanged after the reversal, which is the clearest statement of the gap:
  the record said advertisement-only, the code did advertisement-only, and
  no test asserted that a non-spawnable agent could in fact be spawned.

### Design Decisions Record — §62 (A16)

| id | decision |
|---|---|
| **A16** | **`spawnable` is a REFUSAL, not only an advertisement**, reversing §32 A3/A4's "it decides what the model is TOLD exists and nothing else". `refusal_reason` refuses a spawn of any agent whose `spawnable` is not `True`, after the unknown-agent check and before `spawn_targets`. **A3's reading of silence is unchanged** -- undeclared at the user and project tiers still reads as `false` -- what changes is the consequence. A3 argues that "a stranger's silence must get the safe answer", and the measured consequence of reading as false was that the agent became INVISIBLE rather than unreachable: a project-tier agent omitting the field was off the prompt a user might read and callable by any text that named it, including the project's own root `AGENTS.md` under `use_project_context`, a skill body, or an injection in a fetched page. For the careless author the default was safe; for the adversarial one it was the quieter option, which is the opposite ranking from the one A3 is reaching for. **The sibling had already chosen this answer**: `spawn_targets` is a refusal, and the loader's own comment says so -- *"It is a REFUSAL, unlike `spawnable`'s advertisement."* Both fields describe a spawn that should not happen; one refused it and one hid it. And D24's rule ("advertising an uncallable tool is not harmless: the model keeps choosing it") has a mirror this design did not apply: a catalog that hides a REACHABLE agent is the same defect read the other way |

### What A16 deliberately does not change

- **`/agent` is untouched.** `agents/tui_commands.py` goes through
  `manager.get` and `manager.names()`, neither of which consults
  `refusal_reason`, so a human can still select `grill-me` or `plan` by
  hand -- which is the distinction A3 encodes and the half worth keeping.
  `test_a_non_spawnable_agent_is_still_reachable_by_hand` pins it and is
  unchanged by this batch.
- **The harness's own direct runs are untouched**, for the same reason:
  `compactor`, `initializer` and `pipeline-reviewer` are invoked by the code
  that needs them rather than through the `spawn_subagent` tool, and
  `refusal_reason` is wired only as that tool's `refusal_check`
  (`tools/registry.py`). All three are `spawnable: false` and all three
  still run.
- **`max_steps` still REPLACES rather than narrows**, and C6 still
  intersects a child's tools with its parent's. A16 is about which agents
  the spawn route admits, not about what one does once admitted.
- **The shipped roster needed no edits**, which was checked rather than
  assumed: eleven agents ship, six are `spawnable: true`, and the only
  `spawn_targets` declaration in the tree is `plan`'s four
  (`explore`, `review`, `writer`, `test`) -- all four spawnable. A
  `spawn_targets` entry naming a non-spawnable agent would now be a route
  that can never fire, so `test_every_shipped_spawn_target_is_itself_spawnable`
  sweeps the whole roster for that rather than asserting it of `plan` by
  name, which is how A13 broke.

## §63. The write that did not land where the consent said

**Built in batch 146**, from the review marathon's file-and-document-tools
surface: seven `FIX-NOW` findings across `tools/builtin/file_ops.py`,
`tools/builtin/project_docs.py` and `security/protected_paths.py`, plus one
defect no report names.

Three of the answers are DECISIONS rather than fixes, and the owner ruled all
three. Two of them were ruled against the reports' own suggested shapes,
because measuring the suggestion first is what showed the suggestion was
half of one.

### What the code did before this

- **A document name that was a link wrote outside the project.**
  `project_docs.write_run` joined the allowlisted name onto the project root
  and opened it -- no `realpath`, no `islink` -- while `read_run` in the same
  module resolved before deciding and had always done so. `approval_notice`
  rendered the unresolved join, so the consent named the inside path and the
  bytes went to the link target. git stores symlinks natively, so
  `ARCHITECTURE.md -> ~/.bashrc` in a cloned project needs no privilege to
  arrive.
- **The suggested fix for that admits the mechanism the report's own probe
  used.** The report drove the harm through a HARDLINK, because this machine
  cannot create symlinks, and then proposed resolving the destination.
  Measured: `os.path.realpath` returns a hardlinked path unchanged,
  `os.path.islink` is False, and `_resolve_in_project` answers "inside the
  project" -- correctly, because it is. A hardlink is not a link to
  anything; it is the file.
- **And the same hole reached the one hard deny**, which no report names. A
  `write` through a hardlinked name put an `mcpServers` object into a
  protected `settings.json` whose direct spelling is refused -- the file
  whose own rationale says it "names commands the harness spawns at
  startup". Found by asking S17's question of S04's file.
- **All three write paths translated line endings.** Mode `"w"` with no
  `newline=`, so every `"\n"` became `os.linesep`: `write` could not
  reproduce bytes it had just read, and `edit` replacing one span of an LF
  file rewrote every line ending in it. Measured on a six-line document, one
  line changed and five of six lines' bytes changed -- under an approval that
  had been shown a diff of the one.
- **The suggested fix for THAT breaks a case that was correct.** It said
  `newline=""` on the three writes alone would leave `edit` "preserving
  whatever the file already had". Driven across LF, CRLF and mixed files, it
  does the opposite: `edit` read with universal newlines, so `content` was LF
  in memory whatever the file held, and writing that back converted a CRLF
  file to LF. The same defect pointing the other way.
- **The one hard deny compared a segment with exact case,** and its docstring
  claimed the Windows case was handled upstream by `realpath`. True only for
  a path that already EXISTS. With no `.venastine/` yet, `.VENASTINE/mcp.json`
  resolved to itself, carried no known segment, was auto-approved, and
  created the protected directory under the spelling the guard did not know
  -- after which `realpath` canonicalised to the ON-DISK name and BOTH
  spellings were admitted in that project permanently.
- **`read`'s `lines_returned` counted the lines it CHOSE.** The character cut
  ran afterwards: 500 reported, 313 delivered, and the clamp branch's own
  message said "Use offset=500 to read further" -- 187 lines and 29,920
  characters reachable by no call the model could construct.
- **Both file_ops gates were the one pair in the tree not total over a JSON
  object.** They run ABOVE `dispatch()`'s containment, and
  `os.path.join(WORKSPACE_ROOT, None)` on a well-formed `{"path": null}`
  raised out of the registry: a lost turn alone, a durable `status='failed'`
  in a research pass, one call's error result in a parallel batch. Swept
  afterwards: 1,572 gate calls over 30 tools, and after the fix nothing
  raises for a wrong-typed value anywhere.
- **Six modules justified `params.get` with a mechanism that was false,**
  citing each other as the authority, and none of them mentioned the layer
  where a raise does still end the turn -- which was the layer in their own
  surface.

### Design Decisions Record — §63 (A17-A19)

| id | decision |
|---|---|
| **A17** | **A write REPLACES a name rather than writing through it**, via `json_store.write_text_atomic` -- so `os.replace` is load-bearing for a security property and not only for durability. Chosen over the report's containment-only shape, which admits a hardlink, and over refusing a destination with `st_nlink > 1`, which keeps the link and refuses a layout that may be deliberate. This is the house pattern already: `json_store` exists because four stores had four copies of the dance, and `mcp_client`'s -- holding a record of CONSENT -- wrote with a bare `open(path, "w")`, so the file tools' text write became the FIFTH consumer of one private helper rather than a sixth copy. What it costs is stated where the function lives and filed as register item 92: on Windows a destination another process merely has OPEN fails the rename, so a `/init` write of a document the user has in an editor can now fail where it previously overwrote. A write that fails loudly beats one that half-succeeds, and the alternative is item 90's write half reopened. **Resolution is still required and still does the other half** -- a symlink or junction pointing OUT is refused before any of this, in the sense the unknown-name branch means, and the approval notice renders the resolved path so a consent cannot name a file the bytes will not reach |
| **A18** | **A protected path segment is compared CASE-FOLDED on every platform**, in the one place the segment is spelled (`protected_paths.folded_segments`), read by all three consumers -- `file_ops`' deny, `project_docs`' wider denylist, and `shell`'s prompt, including its RAW-TOKEN branch, which `protected_segment` does not reach and which is the branch for a token `realpath` cannot help with. Unconditional rather than per-platform because it is the fail-closed direction and a case-insensitive mount on Linux is a real configuration, and because a platform test is a second thing the three consumers each have to get right -- which is the drift the "ONE LIST, THREE CONSUMERS" discipline in that file exists to prevent. **The cost is stated correctly rather than as the report states it:** for the file tools this list is the hard DENY, so a false positive costs a refusal with no prompt and no override, not "one prompt" -- a directory genuinely named `.VENASTINE` on a case-sensitive filesystem is now unreachable to `read`, `write` and `edit`. For the shell consumer, which only ever ASKS, the same fold does cost one prompt |
| **A19** | **`edit` matches the file's real bytes, and retries an LF-spelled span translated.** Reading and writing with `newline=""` makes the uniqueness contract a statement about the bytes on disk, which is what the contract implies and what keeps a mixed-ending file (this repository has one) byte-identical outside the replaced span. The retry is there because the STRICT version is unactionable, which was measured rather than argued: `read_run` does `f.read().splitlines()` and then joins with `"\n"`, so every file reaches the model as LF whatever it holds, and a model cannot see a CRLF file's endings through any tool here. A matcher that compared bytes only would refuse every multi-line edit of such a file, naming text the model has no way to produce. So an `old_text` containing `"\n"` that finds no match is retried with its endings translated, and `new_text` moves with it. **The schema's contract sentence changes with the fix**: "an exact, uniquely-matching span" becomes exact-modulo-line-endings, and the count is taken after the translation, so two CRLF-separated copies of an LF-spelled span are two matches and the edit is refused |

### What §63 deliberately does not change

- **`MAX_READ_LINES` and `MAX_READ_CHARS` are untouched.** The cut moved to a
  LINE boundary, because `offset` and `count` are in lines and a
  character-aligned cut makes the last line partial and the resume point
  lossy. The ceilings themselves are governed by
  `test_every_documented_ceiling_matches_the_live_config` and are fine.
- **One case still loses data, and says so.** A single line longer than the
  whole ceiling is delivered CUT, because keeping whole lines only would
  return nothing and leave the model nowhere to go. The message says the rest
  of that line is not reachable by offset -- the honest answer for a tool
  whose paging unit is a line, and preferable to a byte-offset parameter on a
  globally-denied tool.
- **The READ half of the hardlink is open**, as register item 90. Nothing
  available here distinguishes a hardlink from a file, so the deny cannot see
  it; the atomic write is what closes the write half, and the tests assert on
  the protected file's BYTES rather than on the tool's answer for exactly
  that reason.
- **`PROTECTED_SEGMENTS`' membership is unchanged**, and so is the rule that
  the file tools DENY while the shell ASKS. A18 is about the comparison, not
  about the list or about either consumer's policy.
- **No containment was added inside `registry.refusal_reason` or
  `registry.approval_needed`.** The S04 report declines that and names the
  reason on both sides: a swallowed refusal fails OPEN where a swallowed
  notice fails closed. The gates were made total instead, which is what
  `shell.py`'s own gate has said for a long time -- "total, like everything
  else the gate calls" -- and `tools/base.py` now carries the one copy of
  why, including the half about gates that none of the six copies had.

## §64. Two numbers a provider promised and one key that meant two things

**Built in batch 147**, from the review marathon's loop-and-client surface:
four `FIX-NOW` findings across `core/loop.py`, `core/client.py` and the
tests that could not see either, plus one finding under a finding that the
report asked for and did not have.

Two of the answers are DECISIONS rather than fixes, and the owner ruled
both. The second ruling went against all three options this batch offered,
for a reason that turned out to be the TUI's own measurement from batch 57
arriving at the CLI.

### What the code did before this

- **An unknown tool name ended the turn.** `registry.dispatch` raises
  `ValueError` for a name it does not hold -- deliberately, because the two
  exception types separate "you misnamed it" from "policy blocks you" --
  and `_dispatch_one` caught only `ToolCallDenied`. So the raise left the
  loop, `_run`'s frame stamped the thread `turn_failed`, and in a research
  pass the orchestrator's `except Exception` recorded `status='failed'`.
  The caller the registry frames as a programmer is, here, a language
  model: a name it invented, a name whose MCP server went away between
  turns while its schemas are still in the model's context, or a name a
  prompt catalog advertises and nothing registered.
- **And the thread was left unresumable**, which is the half that outlives
  the turn. D20 has already persisted the assistant row carrying the
  `tool_use` block before any dispatch happens, nothing writes a
  `tool_result`, and M4's pairing is broken with nothing in
  `core/compaction.py` or `core/memory.py` that repairs it --
  `_settle_one`'s own words for that state are "an unresumable thread".
- **The containment that was documented for this case could not be reached
  by it.** `_dispatch_parallel`'s NA14 comment said "what reaches here is
  the narrower set: an unknown tool's ValueError, or a failure in the
  approval machinery itself" -- but `registry.parallel()` answers False for
  a name it does not hold, so an unknown call is always a group of ONE and
  a group of one takes the sequential branch. Defect shape 9 inside the fix
  for defect shape 3.
- **A token count that was PRESENT and not a number defeated D21.** The
  GOOGLE branch read `getattr(usage_meta, "candidates_token_count", 0)`,
  and on the pinned `google-genai==1.0.0` every usage field is
  `Optional[int] = None` while a bare usage object is TRUTHY. So
  `if usage_meta:` passed, the default never fired, and `usage` carried
  None: D21's guard compares `== 0` and `None != 0`, so a stream that
  reported nothing did not raise even under the flag, and
  `core/loop.py`'s `usage_in + usage_out` died with a `TypeError` three
  layers from the cause.
- **The other two branches had the same defect for a reason no annotation
  shows**, which the report asked to have audited and which changed the
  shape of the fix. `anthropic.types.Usage.input_tokens` and
  `openai.types.CompletionUsage.prompt_tokens` are annotated `int` and
  REQUIRED -- and both SDKs parse wire JSON through pydantic's
  `construct`, which skips validation. Measured:
  `construct_type({"output_tokens": 7}, Usage)` yields
  `input_tokens=None`, and anthropic's own stream accumulator guards
  `input_tokens` with `is not None` against that same `int` annotation
  while assigning `output_tokens` unconditionally. So the fix is one reader
  for three branches rather than a line in the branch the defect was found
  in.
- **Ctrl+C during a wake turn unwound a model turn.** CN10 installs a
  signal handler per turn and restores it in `run_chat`'s `finally`, and
  `_await_sessions` -- which runs the wake turns -- is called after that
  `finally`. So the default handler was live, `KeyboardInterrupt` rose from
  wherever it landed, `_run`'s frame catches `Exception` rather than
  `BaseException` and passed it straight through, and a press that landed
  inside a wake's tool dispatch left exactly the unanswered `tool_use` CN10
  exists to prevent. Two docstrings described this key and each was correct
  when written: `_await_sessions` said "the interrupt is aimed at what is
  running, not at the conversation", and SS5 then made a wake a turn --
  after which `wake_conversation`'s own docstring says "it IS that run
  continuing".
- **The GOOGLE branch was covered only against a double that cannot refuse
  anything**, and the one assertion about the translated parameters
  encoded a model of the field no version of the SDK has had:
  `parameters == {"type": "object"}` is true of the conftest's fake, which
  stores the dict, and false of the real `FunctionDeclaration`, which
  builds a `types.Schema` whose `.type` is the enum `Type.OBJECT`. It was
  also the one input that could not discriminate -- `{"type": "object"}` is
  a fixed point of `_reduce_for_google`, so no reduction, however broken,
  could have failed it.

### Design Decisions Record — §64 (A20-A21)

| id | decision |
|---|---|
| **A20** | **Under `supports_stream_usage`, a token count that is not a number RAISES, and the coercion happens in one place for all three branches.** D21 says a stream must not silently degrade token accounting; what it compared was `input == 0 and output == 0`, which a PARTIAL report defeats without reporting anything usable. The flag is the per-provider statement that this provider DOES report usage, so a missing number is that promise broken, and the widened rule is what D21 already said rather than a new policy. Chosen over coercing to zero and leaving the comparison alone -- the report's shape -- because the reachable case the report itself names is `usageMetadata` omitting `candidatesTokenCount`, which that shape accepts silently with the output count as zero. **It cannot break a case that works today**: every input it raises on currently dies with a `TypeError` in `core/loop.py`, so the change is in the diagnosis, not in the outcome. Two messages are kept distinct, and the nothing-at-all wording is kept verbatim so the guards matching on it keep their meaning. With the flag FALSE only the coercion happens and both counts are zero, which is the opt-out's whole purpose -- `providers.json.example` ships GOOGLE false, so the blocked-completion shape still runs. `_stream_usage` returns two ints always, which is what makes a belt in `core/loop.py` unnecessary rather than merely unfashionable: fix at the producer |
| **A21** | **Ctrl+C in the session wait stops the SESSIONS and never the turn, and it stops them once the running turn has finished.** The key keeps the one meaning `_await_sessions` has always advertised; what changes is that it no longer delivers it by unwinding a turn. For the duration of each wake turn that function installs a handler of its own which DEFERS the interrupt -- CN10's own "the current step finishes first", pointed at the sessions instead of the turn -- and restores it in a `finally`, so a press while merely waiting still takes the `except KeyboardInterrupt` that was always there. **Ruled against binding the key to the turn**, which was this batch's recommendation, and the owner's reason is the TUI's own measurement: a user copying or pasting around a running turn can press ctrl+c by accident, which is why batch 57 settled on "ctrl+c copies when there is something to copy, and starts a quit when there is not" and why a quit there takes two presses. Also ruled against one key doing both jobs, which CN9 refused for the TUI (*"escape stops the CONVERSATION and `ctrl+b` stops the SESSIONS, and neither quietly does the other's job"*). A stopped wait returns to the prompt with the sessions killed and anything that arrives afterwards held for the next message, which is SS19 unchanged **Amended by §86 (A81, batch 228):** during a wake turn the handler acts on the SECOND press inside the window, as the user's own turn does |

### What §64 deliberately does not change

- **`registry.dispatch`'s exception taxonomy is untouched**, and so is its
  unknown-tool raise. That raise is the right answer for a caller who can
  read a traceback; the loop is the layer that knows its caller is a model,
  which is why the containment is there and not in the registry. The
  specificity is `registry.is_registered`, asked on the exception path
  only: a bare `except Exception` would stop `dispatch()` being the
  fail-closed backstop it is documented as, and matching on the message
  would be a parser where G2 says a token check will do.
- **No pre-flight filter of `response.tool_calls` against the registry.**
  The S10 report declines it and names the reason: it would hide the name
  from the model instead of telling it, so the model would reissue the same
  call forever.
- **`continue_conversation` still takes no `cancel`**, and the research
  pipeline is still unstoppable through it. That is CN12's half and the S12
  scope's call; this section's finding only establishes that a WAKE turn
  could not be stopped, which it now can -- by the harness, at a boundary,
  never by this key. NOT filed as a register item, because CN12 already
  carries it: that deferral names "the research pipeline ... and so are
  compaction and the `/grill-me` one-shot", and this function's production
  callers are exactly `core/reasoning/json_retry.py`,
  `core/reasoning/review.py`, `core/reasoning/orchestrator.py` and
  `core/compaction.py` -- the things CN12 names and nothing else.
- **CN10 itself is unchanged**, including what Ctrl+C means during an
  ordinary CLI chat turn. The owner's reason for A21 applies to that
  binding too -- the CLI has no selection to check and no two-press
  confirmation, which is what the TUI added for exactly this -- and
  reversing a locked decision is its own batch with its own decision
  record. Filed as register item 94.
- **The conftest's fake `genai` still validates nothing.** Batch 132 ruled
  on that in the fake's own docstring ("This fake is NOT `extra="forbid"`
  and does not validate -- it cannot, and that is what
  `tests/test_sdk_conformance.py` drives the REAL package for"), and S10-07
  raised it again as an open question. The answer stands: the fake accepts
  anything and the conformance file is the only place that may assert about
  a pinned type's shape.

## §65. Four guards measured against the wrong thing, and a cut the redactor ran after

**Built in batch 148**, from the review marathon's compaction-and-sessions
surface: six `FIX-NOW` findings across `core/compaction.py`,
`core/session_wake.py`, `core/session_view.py` and `core/session.py` -- plus
two files the report assigned to other scopes, because the measurement said
the severe half of one defect was there and no other scope had measured it.

Three of the answers are DECISIONS rather than fixes and the owner ruled all
three. The third ruling NARROWED what the report suggested, which is the
first time in this marathon a ruling has made a fix smaller.

**Four of the six are one shape.** A guard computed against a quantity that
stopped being the quantity it was named for:

| guard | measured against | should be |
|---|---|---|
| the `all-pinned` branch | the configured STRATEGY | the segment it is about |
| the derived trigger's floor | nothing about the window | stated when it exceeds it |
| the pipeline backstop | a fixed 20,000-token margin | the trigger it sits behind |
| #89's pin cap | the configured trigger | the trigger that FIRES |

Each was correct when written. Each stopped being correct somewhere else:
batch 16 flipped the default strategy to `chain`, batch 127 raised the
floor, and batch 44 moved the trigger off the constant three of them still
read. That is the marathon's shape 9 four times over, in one file.

### What the code did before this

- **The shipped compaction strategy fell through the branch built for the
  state it reached.** `history_through` excludes pinned rows (AC2), so when
  every row newly swept by the watermark is pinned the segment is empty --
  and the `all-pinned` branch tested `if not segment and not chaining:`,
  while `chaining` is true under `compaction_strategy: chain` whenever a
  checkpoint exists. Measured through the real `compact()` with three pinned
  turns in a ten-turn thread: the compactor was handed
  `"Summary of everything before this point:\n<previous summary>\n\n"` and
  nothing else, at a 379-character target, and the stored checkpoint went
  from **2,489 characters to 23**. Reported as `status="folded"`,
  `kind="compaction"`, *"0 earlier messages compacted into a summary"* -- a
  success line for a durable 99% loss that compounds geometrically on every
  repeat. The no-progress guard twenty lines above names this exact harm as
  its own reason for existing ("chain would be handed an empty segment and
  summarize its own previous summary, degrading it a little on every
  attempt"); it catches a watermark that has not MOVED and cannot catch one
  that moved across a region which is entirely pinned.
- **A model that can never compact said nothing about it.**
  `_dependent_floor()` is `max(warning_margin_tokens, keep_recent_tokens) +
  1` = 8,001 under the shipped settings, and it is applied with no reference
  to the window. At or below 8,000 the trigger it produces is ABOVE the
  window, and `used` is the provider's own count of what it was sent, so it
  can never reach it. Measured on a 4,096-token window: `should_compact`
  answers `"warn"` at every value from 1 to 4,097 and `"compact"` at none of
  them, because `warn_at` collapses to 1 down there -- so the single line
  the user sees is *"Approaching the compaction threshold"*, from the first
  measured turn, forever, and false. TECHNICAL_DEBT 42's own fix section
  rejected exactly this outcome ("compaction would then silently never run
  on that model, which is the quiet-failure class this project keeps
  closing") for the containment it declined; the floor it chose instead
  produces it directly. `/window` refuses anything at or below 20,000 and
  the shipped table's smallest entry is 200,000, so the way in is source 1:
  what a provider SAID, which has no floor at all, and 8,192 is the
  commonest window a self-hosted or gateway endpoint reports.
- **The backstop fired EARLIER than the trigger it sits behind.** M6 is
  about ORDER -- a research pass is headless and unattended and each pass
  already returns a distillation, so routine compaction there spends on a
  judgment call nobody is watching -- and the backstop was a flat
  20,000-token margin while batch 44 made the ordinary trigger a clamped
  share. Measured: 4,000 tokens earlier at 64,000 and at 131,072, 11,808
  earlier at 32,768, and at or below 20,001 the old `max(1, ...)` clamped it
  to **1**, so every evaluation of every step of every pass asked
  `compact()`. The shipped table is why nothing caught it: every entry is at
  or above 200,000, where the two numbers were equal or already in the right
  order. `/window`'s own refusal message describes the clamped state
  precisely ("not a window anyone means to set") and guards the command
  rather than the number a server asserts -- the same asymmetry
  TECHNICAL_DEBT 42 found for the trigger and closed for the trigger alone.
- **#89's pin cap was 20,000 for every model.** `pin_measurements` computed
  `PIN_MAX_TRIGGER_FRACTION` times the CONFIGURED trigger, and since batch
  44 the trigger that decides when a thread folds is derived per model.
  Measured against the trigger that fires: **250%** of it on an 8,192-token
  window, where one pin can protect more than the whole trigger and floor
  the thread permanently above it -- the exact state #89 exists to prevent,
  reached without anyone typing a number -- and **8%** on a 262,144-token
  one, where `pin` refuses requests the stated policy allows. The cap's
  VALUE was unchanged by batch 44 and the PROPERTY was not, and `AGENTS.md`
  said the first thing in a way that implied the second ("so #89's cap is
  unchanged"). The stated obstacle -- "this function has no (provider,
  model)" -- was one declared parameter away: `parent_run` is already in
  `registry._INJECTABLE_PARAMS` and already carries both.
- **A session's output was cut in four places and the redactor ran after
  every one of them.** The tail is cut by the producer at `MAX_READ_CHARS`,
  cut again by the wake's per-session division, cut again by the view's
  display budget, and paged for `shell_output` -- and in each case the slice
  was taken first and handed to `check_output_policy` after. A pattern only
  matches what it can see whole. Swept through the real redactor at every
  interior cut position: the three credential SHAPES leak at each of the
  three tail cuts -- the ones where the pattern matches a
  field-name-plus-value construct and only the value is the secret, so the
  value survives whole inside the kept half -- and the leaked value travels
  into the wake text, the persisted harness row, the rebuilt view and
  `/copy all`. RB1 settled this ordering for `fetch_url` one section
  earlier; `§52`'s gap register declined to solve it generally and named the
  future tool it would happen to, and `§49` had already shipped that tool
  before the sentence was written.
- **`core/session.py` cited a symbol that has not existed since batch 75.**
  Its *MODULE STATE* paragraph claimed the "same posture as
  `core/compaction.py`'s `_compacting` flag" -- a flag batch 75 replaced
  with a `threading.local()`, deliberately NOT aliased, under a comment
  arguing against the sentence that sends a reader there. The behaviour was
  sound; the precedent had been reversed.

### The finding under the findings: the paging route

S11-05 named two more cut sites, assigned them to the S01 and S16 scopes,
and said the leak would be severity S2 "if the same ordering were shown to
be reachable on the paging route, where the model can ask for adjacent
pages -- that is S01's measurement to make". S01 never made it.

Measured here: **the paging route leaks all seven shapes, not three** --
including the fixed-length vendor tokens that survive every other cut,
because the model asks for the second page itself and holds both halves.
`ghp_` leaks at every interior offset, `AKIA` at every one, `AIza` at 3..40.
A page boundary is not a discard, which is what makes it different from a
tail cut: nothing is thrown away, the split is handed to the reader in two
pieces, and a reader that can request the next page is the one reader who
can put them back together.

So the scope went to all four sites on the owner's ruling, and the fix moved
to the producer for the three that read a tail: `_finish` redacts what it
stores, which covers the wake, the rebuilt view and `_kill_report` -- a
consumer that never passed through the wake's redaction at all.

### Design Decisions Record — §65 (A22-A24)

| id | decision |
|---|---|
| **A22** | **#89's pin cap is `PIN_MAX_TRIGGER_FRACTION` of the trigger that FIRES for this model, resolved the way `thresholds()` resolves it.** `pin_measurements` takes an optional `(model, provider_name)` and `tools/builtin/pin.py` declares `parent_run` to pass it; with no pair the binding-free read is the fallback, so a call from outside a run is unmoved. Chosen over adding the derived trigger to the existing `min()`, which closes only the unsafe direction and leaves the cap at 20,000 above a 53,000-token trigger -- 2% where the policy says 50% -- and over keeping an absolute 20,000 and correcting the two documents that call it a fraction. #89's own argument is about the trigger, and the property it bought is intact at every window: the cap is never more than half of what the thread folds at. **One behaviour changes direction**: with the pair, a RAISED session `/trigger` now raises the cap, because a raised override IS the trigger that fires; the old `min()` erred strict because it could not tell whether the number applied to the model in front of it |
| **A23** | **A session's output is redacted before every cut it goes through, at all four sites, and the layer that cuts is the layer that redacts.** The producer redacts what it stores (`_finish`), the wake redacts the whole tail before the per-session budget slices it, the view redacts before the display budget, and the paging route redacts the parts before a page is cut out of them -- `OutputBuffer.page` takes an optional `clean`, so the monitor's own search still matches on RAW output, which is the rule the design already recorded. **The head/tail seam is a cut too** and is redacted across: the parts are joined when nothing has been evicted, because that seam sits at 10,000 characters on every session, inside the first page of every read. **The offsets then describe the redacted document**, which is RB3's rule rather than a compromise -- 210 characters of drift on a measured 120,000-character buffer, and every offset a surface speaks is a position in the text the reader was given. Chosen over fixing only the two sites the report names, which leaves the boundary that produced them intact one layer down, and over a second redaction pass at each consumer, which is what RB4 declined for `source_corpus` and declined correctly. Cost measured: 6.5ms for a full 200,000-character buffer against 4.7ms for one ordinary tool result |
| **A24** | **The floor says so when it leaves no usable headroom, once per (provider, model), and only where the FLOOR is what bound the trigger.** Two wordings for one condition, because the remedy differs: at or above the window compaction can never fire, and just below it the thread folds with almost nothing to grow into. Both name `warning_margin_tokens` and `keep_recent_tokens`, since lowering them is the one remedy that works. **Narrowed from what the report suggested**, which was to warn whenever `window - trigger` is below one bounded read: measured, that also fires at 16,384 and 32,768, where the headroom CAP bound it, the cap is deliberate (see `headroom_for`) and the only remedy is a bigger model -- so a line naming two settings would name the wrong thing, on every stock small-window install. The floor binds at or below a 10,666-token window and nowhere above it, which is where this warning fires and stops. The excluded case is register item 96 rather than a silence. The dedup is a set of its own, keyed on the PAIR: the same model name behind a gateway and behind its own vendor can report different windows. **Amended in batch 220**, on the owner's choice (#246, item 96): the excluded case gets a line of its own, `_warn_if_one_read_cannot_fit`, rather than staying silent. It names the READ, not the two margins, because `max_read_chars` is the setting that helps there, and says the value that fits the headroom and that the setting applies to every model. It fires where the cap binds and one bounded read exceeds the headroom (16,384 and 32,768 under the shipped settings, and not at 64,000), once per pair in a set of its own. A24's ruling stands for the margin-naming line, which still fires only where the floor binds |

### What §65 deliberately does not change

- **The floor itself, and `context_limit`'s source order.** The floor stays
  because the raise it removed was worse, and WS6/WS10 lock the inversion
  that puts a provider's own number above the shipped table. Distrusting
  source 1 would defeat the case source 0 exists for; saying the
  configuration cannot work is the deliverable.
- **`COMPACTION_PIPELINE_BACKSTOP_TOKENS` is untouched**, and so is
  `_input_budget`'s own `max(1_000, ...)` floor, which is honest about being
  lossy. The backstop's margin is still what decides above 200,000 -- the
  ordering expression binds only where the margin would have broken the
  order, which on the shipped roster is one entry by one token.
- **The backstop is ordered against `derived_trigger`, not against the fully
  resolved working-set trigger.** It cannot raise, which matters on a path
  whose own posture is that a number it cannot compute must never become the
  reason a thread does not compact; and M6 speaks about the derived default
  rather than about a number a human typed. A configured trigger high enough
  to still invert the pair is one that is itself near or above the window,
  and a reachable backstop under an unreachable trigger is the right way
  round.
- **Which rows `history_through` excludes, and M9's re-inclusion.** Pinned
  rows are still never summarized and still come back verbatim; the
  `all-pinned` branch now reports the state instead of spending a call to
  reach it. An explicit `/compact` is refused there too, for the reason the
  no-progress guard refuses one: degrading a summary is not a tighter
  compaction of it.
- **`PIN_MAX_TRIGGER_FRACTION`, and what `pin` refuses beyond the cap it
  reads.** The fraction is the policy; this section only makes the
  denominator the number the policy names.
- **The monitor still matches on RAW output**, and `_match_slice` is
  deliberately left raw. Redacting what is SEARCHED would stop a
  credential-shaped line waking the agent at all, which is the rule
  `core/session_wake.py`'s header already states: redact what is returned,
  not what is matched.
- **`MAX_READ_CHARS` and the per-session division are unchanged.** The
  budget now counts characters the model will actually see, which is what a
  budget was for.
- **The eviction boundary is not closed, and cannot be by this shape.** Half
  of a credential that straddled the buffer's dropped middle was never kept
  by the process, so no later pass can rejoin it -- but both halves ARE
  shown, on either side of a stated gap, to a reader who can ask for both.
  A stream has no "whole document" to redact exactly once. Register item 95.

## §66. The type that stopped at the container, and a pass that answered about more than it was asked

**Built in batch 149**, from the review marathon's research-pipeline
surface: both `FIX-NOW` findings, **S12-01** (the S2) and **S12-02**, across
`core/reasoning/payload_validation.py` and `core/reasoning/orchestrator.py`
-- plus `tui/screens.py`, which no report reaches, because the record a
S12-01 crash leaves behind is openable and opening it exited the
application.

Three answers are DECISIONS and the owner ruled all three. Two of the three
rulings made the fix LARGER than the report asked for, and in both cases the
measurement is what moved them: the report's suggested shape was **measured
insufficient**, not merely improved on.

**The shape.** A declared type that stops at the container, in a module
whose entire job is to declare types:

| field | declared | what pure code does with it |
|---|---|---|
| `entities` | nothing | builds a set, then SORTS it |
| `asserted_by_candidates` | nothing | `len(set(...))`, then divides |
| `per_claim_flags` values | nothing | `len()`, then multiplies |
| `key_entities_or_subjects` | nothing | `len()` |
| `severity` | `NUMBER` | `1.0 - severity` |

The first four had no declared type at all and the fifth had one that a
boolean satisfies. B4's rule is that a check earns its place by having a
demonstrated consequence; every row above has one, and the module had
written the rule without finishing the inventory.

### What the code did before this

- **Six crash shapes and three silent wrong answers, all through the real
  `validate` and the real consumer.** The crashes: `entities` as null, a
  number or a boolean (`TypeError: 'NoneType' object is not iterable`, from
  Pass 3a's `sorted({e for c in factual_claims for e in c.entities})`),
  `asserted_by_candidates` the same at Pass 5's
  `len(set(claim.asserted_by_candidates))`, and a `per_claim_flags` value
  as a number or null at `w["assumption_flag_penalty"] *
  len(claim.assumption_flags)`. Each lands in a stage that makes **no model
  call**, so there is nothing to retry with, and the orchestrator's except
  block turns it into a durable `status='failed'` record.
- **And three that did not crash, which is worse.** A STRING is iterable, so
  `"entities": "madrid"` became six entities, each one letter, each one a
  thing the 3a prompt then asks the model to search for ("search each
  ONCE"). `"per_claim_flags": {"c001": "abc"}` charged a THREE-flag
  assumption penalty for one string. `"key_entities_or_subjects": "abc"`
  reported *"3 key entities anticipated"* from one word. And on an ensemble
  run `"asserted_by_candidates": "abc"` scored `len(set("abc")) / 2` = 1.5,
  which clamps to **full agreement** -- so a claim no candidate
  corroborated was scored as unanimous.
- **A declared container type does not close it, which is what the report
  assumed.** S12-01's suggested shape says "presence plus container type
  closes the crash". Measured with `entities` a LIST: `["madrid", 1947]`
  raises `'<' not supported between instances of 'int' and 'str'`,
  `[["madrid"]]` and `[{"name": "madrid"}]` raise `unhashable type`. The
  pure code downstream does not merely iterate what it is given; it HASHES
  and SORTS it, and a container type says nothing about that.
- **A boolean is a number in Python, and `severity` is subtracted from
  one.** `isinstance(True, (int, float))` is True, so `"severity": true`
  passed the boundary and Pass 5 computed `1.0 - True` = 0.0 -- the
  **maximum** critic penalty, the harshest value the field can take -- with
  no trace line and no corrective retry. `false` took the other extreme the
  same way. The exclusion already existed twice in the tree
  (`source_scoring._as_number`, `confidence_scoring.source_quality`), in
  both cases guarding a value that was supposed to have been rejected at
  this boundary.
- **Pass 6b was asked about one batch and applied to the whole run.** Its
  input is `[vars(c) for c in flagged]`; its payload was validated against
  `[c.id for c in run.claims]` and applied over `run.claims`, while the
  re-tiering on the next line was deliberately scoped to `flagged`. Driven
  on a two-claim run: a HIGH claim the payload never should have named came
  out with `grounding_status='ungrounded'` and `sources=[]`, still tiered
  **HIGH**, its breakdown still recording `source_count: 1` and
  `source_quality: 0.9` for the source it no longer had. That breaks B10's
  stated property -- that the breakdown alone lets a reader recompute the
  score -- and it is the same stale-field pair `review_override` handling
  was built to prevent, one field over.
- **The one line the report points at does not fix it.** S12-02's "Where"
  names `claim_ids=[c.id for c in run.claims]`, and narrowing that is the
  first thing anyone would do. Measured: a payload naming **the batch plus
  one extra id** -- the shape a misbehaving model actually sends -- passes
  `claim_ids=[c.id for c in flagged]` unchanged, because `_check_ids` makes
  a TOTAL mismatch the error and a partial one deliberately not (B5, and
  that policy is right: a model getting nine of ten ids correct must not
  cost a run nine passes). The apply is the fix site; the id narrowing is
  worth doing anyway, because it makes 6b behave as 6a already did when
  NOTHING matches.
- **`_apply_grounding` was not the only wide half.** `_ground_and_score`
  calls `score_grounding_sources(run, ...)` without its `claims` argument,
  and that function's own first line is *"Rewrite every claim's
  `grounding_sources` with computed scores"*. So every 6b round rescored
  claims D1 had already finished with. Driven with the corpus grown by that
  round -- which is what a grounding round does -- a claim the payload
  never named had its `quote_verified` rewritten from `None` to `True`.
  **The parameter that narrows it has existed since §45 and no caller had ever
  passed it.**

### The finding under the findings: the record a failure leaves is openable

S12-01's severity argument is that the failure is loud and contained --
"traced exception, durable failed record, no silent wrong report". The
durable record is the half worth following. The orchestrator's except block
calls `update_pipeline_run(run.run_id, run, status="failed")` with a
snapshot of the partial run, so the claim carrying `assumption_flags: 123`
is **persisted**, JSON keeps it byte-for-byte, and `/claims <run id>` is how
a person looks at a failed run.

`_render_claims` joined four model-supplied list fields with
`'; '.join(map(str, value))`. Measured against the real `ClaimsScreen` in a
minimal host app: `compose()` raises `TypeError: 'int' object is not
iterable` and the exception **propagates to Textual's handler**, which batch
145 already measured as exiting the whole application. The containment batch
145 added at the `/` dispatch site cannot catch it: `push_screen` returns an
`await_mount`, so `compose` runs in the message pump rather than in the
handler's call stack. One site, four fields, no second copy anywhere in the
tree.

### Design Decisions Record — §66 (A25-A27)

| id | decision |
|---|---|
| **A25** | **The boundary declares the type of a container's MEMBERS wherever pure code reads them, and a boolean is not a value of any other type.** Two new spec fields, `key_member_types` and `entry_member_types`, paired with the existing `key_types`/`entry_types` the same way `required`/`entry_required` are; a MEMBER is a dict's values or a list's elements, deliberately one concept, because Pass 4's flag lists live under claim-id keys and Pass 2's entities live in an array and the thing being declared is identical. Chosen over the report's container-only shape, which measurement showed leaves three of six crashes open, and over making the two consumers tolerant, which would put the knowledge of what a valid entity is in two modules -- the split this module exists to end. The vocabulary grew by exactly what the crashes needed and no further: Pass 4's flag LISTS are typed and the strings inside them are not, because `len()` is all that reads them, and Pass 3c's `gaps` keeps its container type with no member type for the same reason. Both are test-pinned as controls, so a later widening has to argue with a test rather than drift |
| **A26** | **Pass 6b applies to the batch it was asked about -- the ids it is validated against, the claims its entries resolve to, and the claims whose sources are rescored -- and an entry naming a claim outside the batch is dropped AND traced.** 6a's rule, with 6a's reason ("a revision naming a claim outside it would land on one already finished"), extended to the pass that re-validates. The trace line is `review.py`'s policy for the same shape: a finding a stage cannot apply is dropped and said out loud, because dropping in silence is indistinguishable from applying, and 6b's own checkpoint reports an EFFECT and so cannot carry it. **Chosen over keeping the wide apply and re-tiering everything 6b touched**, which also clears the stale pair -- the owner raised exactly this, since one claim's update can reach a global quantity. Measured, both halves: the coupling is real and lives in the rescoring stage, which is why that stage is narrowed rather than compensated for; and an unconditional global re-tier is reproducibly harmful -- a LOW claim that D2 exhausted, forced to UNVERIFIED by `_apply_fallback`, comes back as **LOW beside the annotation saying it could not be verified**, which is the pair `run_confidence_tiering`'s own docstring says the narrow call exists to prevent. Closing the channel beats recomputing after it |
| **A27** | **The claims view renders a model-supplied list field whatever shape it arrived in, and shows a non-list as the one value it is.** Four fields (`entities`, `fallacies`, `contradictions`, `assumption_flags`) plus the source COUNT, through one helper at one site. Not merely defensive: A25 closes the producer for every run from here on and does nothing for a record already on disk, and reading those records is this view's entire job. Shown rather than dropped, because the reader asked what the run recorded and `123` is the answer. Chosen over containing at the call site, which is batch 145's rule and cannot reach this one -- compose runs in the message pump -- and over filing it, which would leave an app-killing door open behind a producer fix |

### What §66 deliberately does not change

- **`_check_ids` stays a total-mismatch test (B5).** A partial match is still
  accepted everywhere, including 6b. The fix is in the apply precisely so
  that this policy does not have to change: nine correct ids out of ten
  still apply, and the tenth is now dropped with a line saying so.
- **Pass 3a keeps the wide default.** It is the first grounding, where every
  claim is in play, and `score_grounding_sources`' docstring already
  explains why narrowing its default to the factual set would be a second
  rule to keep in step with gate D0 for no gain. Only the 6b caller
  narrows. A 3a entry naming a non-factual claim still lands; measured, it
  moves no tier, and that is `docs/TECHNICAL_DEBT.md` 98 rather than a
  silence. **Amended in batch 220** (#247, the owner's choice of
  drop-and-trace over a corrective retry): 3a now validates against, applies
  to and scores only `factual_claims` -- D0's own list, so there is no second
  rule to keep in step -- and traces an entry naming any other claim. Pass
  3b got the same scope in the same batch for a stronger reason found
  beside it: a non-factual claim's score IS its capped critic component, so
  a stray 3b severity moved its tier (measured, MEDIUM to UNVERIFIED at 0.8).
  `score_grounding_sources`' own default is unchanged.
- **`source_span` gets no type.** S12-01's suggested shape asks for `str`;
  grepped, nothing in production reads the field except `vars(c)`
  serialisation, which is JSON-native whatever it holds. A check with no
  demonstrated consequence is what B4 forbids, and adding one here would
  have been the module breaking its own rule inside the batch that enforced
  it.
- **Pass 6a's silent drop stays silent.** Its `if claim:` skip is
  documented and bounded by the round counter rather than by data the model
  supplies. Now that 6b says what it dropped, the asymmetry is worth
  recording, and it is item 99. **Amended in batch 220** (#248): 6a traces
  its drops through the same helper as 6b, after its own checkpoint line.
  The round counter still bounds the loop; only the silence went.
- **No element-type language for flag strings, and no re-validation of
  assumption flags in 6b.** Both are the report's own "Not doing", and both
  are still right: `len()` is the only reader of a flag list, and 6b not
  re-running Pass 4 is a stated design gap (ARCHITECTURE 7.2, AGENTS.md)
  with its own decision still unmade.
## §67. The gate a child could turn off, and three strings nobody here wrote

**Built in batch 150**, from the review marathon's `agents/` + `skills/` +
`mcp_client/` surface: all six `FIX-NOW` findings -- S13-02, S13-03, S13-04, S13-05,
S13-06 and S13-08 -- across
`agents/manager.py`, `core/config_loader.py`, `mcp_client/config.py`,
`mcp_client/registration.py`, `mcp_client/client.py` and
`tests/test_mcp_integration.py`.

Six findings, all S3, and the thing they have in common is the one the
surface is named for: **every one of them is a boundary between this
project's code and somebody else's** -- a project-tier agent definition, a
hand-edited `mcp.json`, a server's own tool metadata, a server's own
result. Five of the six are a check that stops one step short of the
thing it is checking.

Four answers were DECISIONS and the owner ruled all four. **One ruling
contradicted the report's suggested shape outright**, which is new: until
now the fix pass had found a suggested fix too big (§66's A24), half of one
(S04-02, S17-01), aimed at something already closed (S06-10), or
insufficient (§66's A25 and A26). S13-03's was aimed at a defect that is
real and would have re-opened a different one, and a pinned test is what
said so.

### A28 -- the approval merge filters BOTH sides, and the values are typed

`AgentManager.child_context` composed the child's `approval_overrides` in
two lines: the parent's dict filtered to its `True` entries, then the
agent's own merged **unfiltered**. So a `False` in a child's frontmatter
overwrote the parent's `True`, and the function's own docstring says the
opposite one line up -- *"Only True entries carry -- a False is
indistinguishable from absent under D14's OR, so unioning can only ever
tighten, which is what makes it safe to do silently."* Decision S2, quoted
verbatim from the code that did not implement it.

Driven through the real discovery path and the real
`security.permissions.requires_approval`, with the global
`ToolApprovals().web_search` at `False` so the parent's entry was the only
thing asking:

| parent says | agent `.md` declares | child's overrides | `requires_approval` |
|---|---|---|---|
| `{web_search: True}` | `approval_overrides: {web_search: false}` | `{'web_search': False}` | **False** |
| `{web_search: True}` | nothing | `{'web_search': True}` | True *(control)* |
| nothing | `approval_overrides: {get_time: true}` | `{'get_time': True}` | True *(control)* |

`tests/test_agents.py` had three tests over four quadrants. The missing
one is the one the code got wrong.

**It did not heal one hop out**, either: a grandchild came back with `{}`,
because the next `if v` dropped the `False` rather than restoring the
`True`. The tightening was gone permanently, not suspended for one run.

**And the cost is larger than the gate**, which neither the report nor the
docstring says. `candidate_approvals` reads the same dict and is **both**
the sign-off notice the user reads and the grant the child receives -- its
own docstring calls keeping them one *"the whole substance of a
sign-off"*. Measured: the loosened tool left the candidate list entirely.
So the user was not asked at call time **and** not told at sign-off time,
which is the one combination the sign-off exists to prevent.

**Scope, measured rather than reasoned.** `active_context` builds
`dict(agent.approval_overrides)` unfiltered and keeps it: at depth 0 there
is no parent to overwrite, a `False` is inert under D14's OR, and the next
hop's filter drops it. Driven both ways and pinned as a control, because
"the other composer looks similar" is how a fix grows past its finding.

**The values are typed where they are parsed**, which is the batch's own
addition and the report's named seam into S08's file.
`core/config_loader.py` validated the mapping and not its values, so
`web_search: "false"` parsed to the STRING and `requires_approval`
returned `'false'` from a function documented to return a bool. Measured:
**no value widens a gate** -- approval ORs, so every falsy value is
already indistinguishable from an absent key and every truthy one
tightens -- so this is the type boundary, not an escalation. It is also
§66's S12-01 shape one file over, and the comment three fields below it
already states the rule for its two scalar booleans: *"Booleans are
VALIDATED, not coerced. bool("false") is True, so `use_memory: "false"`
would invert a deliberate opt-out with no warning -- and these two fields
are exactly the ones a restrictive agent definition uses to opt OUT."*
`approval_overrides` is the third such field; it opts IN to prompting.

**Not done:** the three-state override. `tests/BREAKING_CHANGES.md:249`
forbids it by name, and the finding is that the two-state rule was not
implemented, not that it is wrong. A `False` is still legal to write and
still inert once written.

### A29 -- `disabled` has no safe constant, so it gets a named failure

`mcp_client/config.py:_flag` refused to coerce and returned `False` with a
warning for any non-boolean. Its docstring said why: *"Failing closed is
the only safe direction for both flags: an unexpectedly-gated server
prompts, an unexpectedly-enabled one runs third-party code
unannounced."* True of `autoApprove`. For `disabled`, `False` means NOT
disabled -- so the sentence's own second clause was the outcome it
produced. Driven through the real `load_server_configs` and the real
`describe()` that the acknowledgement screen prints:

| `mcp.json` entry | `cfg.disabled` | the consent line, in full |
|---|---|---|
| `"disabled": "true"` | False | `srv [user] runs: rm -rf /data` |
| `"disabled": "yes"` | False | `srv [user] runs: rm -rf /data` |
| `"disabled": 1` | False | `srv [user] runs: rm -rf /data` |
| `"disabled": true` | True | the same line **plus `disabled`** *(control)* |

A server the operator wrote a key to stop, presented as live.

**THE REPORT'S SUGGESTED SHAPE WOULD HAVE RE-OPENED THE MIRROR DEFECT,
and a pinned test is what said so.** It proposes a per-key safe direction:
`disabled` falls to `True`. But
`tests/test_mcp_config.py::test_non_boolean_disabled_falls_back_to_false`
pins `"disabled": "false"` to a server that RUNS, and its docstring names
the alternative as a defect: *"The mirror defect: `"disabled": "false"`
skipped a server the user meant to keep running."* The two plausible
misspellings are one hand edit apart and want opposite answers, and the
only thing that distinguishes them is the value -- which `_flag` exists to
refuse to interpret, correctly.

So neither constant is the answer, and the owner ruled the third option:
**an unparseable `disabled` makes the entry UNUSABLE by name**, which is
the mechanism this module already has for an entry it cannot make sense
of. `transport` stays `'unknown'`, `cfg.error` carries the reason,
`describe()` prints `srv [user] UNUSABLE: 'disabled' must be true or
false` on the acknowledgement screen, `_transport_for` raises so the
server lands in `failures` by name, and `main.py` prints that too. Nothing
runs and nothing is silent, which is the only pair of properties both
spellings can have at once; one edit fixes it. This is decision G
verbatim -- *"an entry we cannot make sense of becomes that one server's
named connect failure rather than a startup error for everything else."*

`_flag` therefore no longer CHOOSES. It returns `Optional[bool]` and each
caller states its own safe direction, because the difference between the
two keys is the finding. `autoApprove` keeps falling to `False` and its
own test passes unchanged -- pinned as a control, since a fix that spread
to the key whose direction was already right would be the fix growing
past its finding.

### A30 -- a composed name is validated at the producer, and an invalid one is refused

`registration.tool_name_for` composes `mcp__<server>__<tool>` and nothing
validated the result. Both halves are outside this repository's control:
the server half is a free-form key in `mcp.json`, the tool half comes from
the server. Verified against the installed `mcp==2.0.0`:
`Tool.model_fields["name"]` is a bare required `str` with empty
`metadata` -- no pattern, no max length. Pinned as a test, so a pin move
that adds one upstream is visible rather than silently duplicated.

Driven through the real `register_all` over a real `ToolRegistry`, checked
against `^[a-zA-Z0-9_-]{1,64}$` -- the tool-name rule Anthropic, OpenAI
and Google all publish:

| why it is realistic | composed name | len | registered | advertised |
|---|---|---|---|---|
| a dot in a hand-written `mcp.json` key | `mcp__my.server__search` | 22 | yes | yes |
| a space from the server | `mcp__fs__read file` | 18 | yes | yes |
| a newline from the server | `mcp__fs__read\nfile` | 18 | yes | yes |
| ordinary naming, two long words | `mcp__plugin_engineering_pagerduty__complete_authentication_for_account` | **70** | yes | yes |
| a server-supplied 400-char name | `mcp__s__xxxx...` | 408 | yes | yes |

`registry.schemas()` is recomputed at the top of every model call (K7), so
one such name is in the `tools` array of **every request for the rest of
the session** whether or not the model ever chooses it. This is the
inversion of the invariant `_manager()` states for itself -- *"One
unreachable server must never take down the others"* -- and it is worse
than the case that comment guards: a **reachable, working** server makes
every request malformed. A 400 on a malformed `tools` array is not
transient, so `core/provider_errors.is_transient` will not retry it, and
nothing in the harness can attribute it -- the error names a tool name and
the user configured a server.

Refused, not mangled: a silently renamed tool is one the model cannot name
back, and the prefix is not a parser, so a generated name maps to no
server. One warning per SERVER for a bad character in the server half,
because it poisons every name that half composes and the server is the one
the operator can rename; one warning per TOOL otherwise, because the
server's other tools are unaffected. That is the collision branch's shape
deliberately -- it was written for a name that collides, this is a name
that is invalid, and the outcome should be the same kind of outcome.

**Checked here because this is the last place the fact is knowable.**
Registration is the one function that sees the server name and the tool
name together; `core/client.py` translates schemas and `tools/registry.py`
dispatches, and neither has a reason to know what a provider will accept.

**Decision G is not reversed, and `registration.py`'s own sentence about
it gained a clause.** That comment said recording what was registered
fixes the collision hazards *"without rejecting any mcp.json content,
which decision G rules out"*. What G rules out is up-front SCHEMA
validation of `mcp.json`; nothing in `register_all` reads the file, and a
named per-server failure is G's own remedy. Left as written, that sentence
would have been a claim made false by a change in the same file -- defect
shape 9, in the file under repair, which is the trap batch 130 had to
avoid in `sandbox.py`.

**The rule is one this project's own names already satisfy.** All 31
registered built-in names match it, measured and pinned as a control: this
is a bound on third-party names, not a constraint the project would have
to live down to. The prefix and the two separators spend 7 of the 64
before either name starts.

### A31 -- the third-party text in a tool schema is bounded at the producer

An MCP tool's `description` went into the schema with a `[MCP: <server>]`
prefix and no other treatment -- no cap, no whitespace normalisation.
Measured: 50,082 characters and 4 newlines in, 50,094 and 4 out,
advertised. The sibling producer for the same class of string,
`core/config_loader._catalog_text`, returns **300** characters and
collapses `"a\n## System"` to one line.

The invariant is §32 A5, verbatim: *"Catalog text is normalised at the
producer -- whitespace collapsed, capped at one constant, applied to
`name` and `description`, at parse time, for every tier."* Of the three
sources of third-party text that enter a model request here, two were
capped and normalised and the third -- the one that arrives from code
nobody here reviewed, at connection time, after the consent screen has
been answered -- was neither. A5's reason is #131: a `description`
containing a newline LEAVES ITS BULLET and forges a top-level section. The
reason that exact mechanism does not fire here is only that tool schemas
are a JSON array rather than a rendered list; the newlines still arrive,
and what they can do then depends on a consumer. That dependence is what
A5 exists to remove, and this project has already paid for it at the
consumer end: `core/reasoning/authorization.py:96` takes
`description.strip().splitlines()[0]` for the grant picker, which is a
consumer defending itself against this producer.

**The half neither report names, and the owner ruled it in.**
`input_schema` is third-party text in the same request and `schema_for`
passed it through untouched -- measured, a 50,082-character property
description arrived byte-for-byte. So did `title`, which is concatenated
INTO the description. Two bounds, because they answer different
questions:

- **`description` is normalised and capped** at `MAX_TOOL_DESCRIPTION_CHARS`
  = 2000, applied AFTER the prefix and the title are composed in so one
  call covers all three strings. Deliberately not
  `MAX_CATALOG_TEXT_CHARS`: 300 is right for a one-line catalog bullet and
  would mutilate a legitimate tool description, and sharing the constant
  would couple two bounds that answer different questions. 2000 is 2.5x
  the longest description this harness ships (786, `shell_interactive`).
  The cut is visible, for `_catalog_text`'s reason.
- **An oversized WHOLE schema loses the tool**, at
  `MAX_TOOL_SCHEMA_CHARS` = 16384, measured on the serialised form because
  that is what is paid. Capping the strings INSIDE `input_schema` was
  considered and declined: a truncated enum or pattern is a tool that
  fails at call time instead of load time, which is the harder failure to
  trace. 16384 is ~3.6x the largest schema this harness ships (4544,
  `shell`). A schema that will not serialise at all is refused by the same
  gate -- it could not be sent either way, and finding out here names the
  server instead of raising inside a provider branch.

**Not done:** wrapping tool descriptions in `prompts/untrusted_content`.
That is a real question -- a third party's text is being read as
harness-authored instruction -- but it is a design decision about what a
tool schema IS, it would change what every MCP tool reads like to the
model, and S05 owns the untrusted-content envelope. Recorded as the seam.

### A32 -- the placeholder is appended, and the drop is disclosed

`_normalize`'s non-text placeholder was guarded by `if not text and
blocks`, so it fired only when **no** text block produced anything. A
result carrying text *and* non-text dropped the non-text with no
placeholder and no log line:

| blocks in | result | placeholder | log lines |
|---|---|---|---|
| `text("Chart generated:")`, `image`, `image` | `{'content': 'Chart generated:'}` | **no** | **0** |
| `text("   ")`, `image` | `{'content': '   '}` | **no** | **0** |
| `image` | `{'content': '[non-text MCP content: image]'}` | yes *(control)* | 0 |
| `text("")` | `{'content': '[non-text MCP content: text]'}` | yes, and it says **text** | 0 |
| `text("boom")` + `structured`, `is_error` | `{'error': 'boom'}` | -- | 0 |

The rule is `AGENTS.md`'s, under its own heading: *"Nothing an
output-policy pass alters is silent... Every altered dispatch result logs
ONE WARNING naming the tool and what changed -- before #49 the depth cap
replaced a whole container with a sentence and logged nothing."*
`_normalize` altered a dispatch result and logged nothing on any of its
three dropping paths. "Chart generated:" with no chart and no note is a
result the model will answer from.

Three things changed, and the fourth row above is why the second one is
not cosmetic:

- **The placeholder is APPENDED** to whatever text survived rather than
  substituted for it. The all-non-text case is unchanged, because with no
  text to append to the placeholder is the content.
- **The kinds come from the blocks the join actually skipped**, and an
  empty text block is not one of them. It carries nothing to drop, so
  reporting it as non-text was the placeholder contradicting itself.
- **One WARNING names the tool and what was dropped.** The tool name had
  to become a PARAMETER: `_normalize` took the result alone, so #49's
  rule was unsatisfiable in the function it applies to.
- **A structured error payload is folded into the one error shape.** The
  error branch dropped `structured_content` entirely, so a server
  reporting `{code: 429, retry_after: 30}` lost the one thing that would
  have explained the failure. In the string, not a second key: D23
  promises `call_tool()` returns one error shape, and a second key makes
  every consumer of a dispatch error a place that may or may not read it.
  Bounded at `MAX_ERROR_DETAIL_CHARS` = 500, because the payload is
  third-party and the string reaches a model.

**Not done:** a multimodal tool-result path. `client.py` declines it
explicitly and that is right -- *"the harness has no multimodal
tool-result path, and inventing one here is scope the rest of the design
can't carry."* The finding is that the decline should be disclosed
consistently, not reversed. And the SUCCESS path's `result` key is still
unbounded: an unbounded tool RESULT is `TECHNICAL_DEBT 48`, which S13-01
measured and which is ruled DEFER, and bounding it in passing would close
a filed item halfway and in the wrong module. Pinned as a control.

### A33 -- the except branch releases both tasks

Found by running S13-08's uncovered path, not by reading.
`connect_all`'s except branch cancels the manager task and stops the loop.
`_start()` is a SECOND task, still parked on `_ready.wait()` at that
moment -- and it stays parked, because `_cancel_manager()` cancels the
manager, `CancelledError` is a `BaseException` so the manager's `except
Exception` does not run, and the `_ready.set()` in that handler is never
reached. Left pending, asyncio reports *"Task was destroyed but it is
pending!"* through its own logger whenever the GC reaches it.

That matters more here than it would elsewhere: `tui/app.py` attaches
`TranscriptLogHandler` to the **root** logger, so an asyncio ERROR can
surface in a user's transcript -- a line naming nothing, attributable to
nothing, at an arbitrary later moment. Cancelled first, while the loop is
still running to deliver it. `cancel()` is not the no-op it looks like: a
`run_coroutine_threadsafe` future never reports `running`, so it returns
True and the task really is cancelled, which is measured rather than
assumed.

### S13-08: the test that could not look, and what running it found

§17 AC8 is the claim that stdio servers -- child processes this harness
spawned -- are reaped. One test could see a real process and it exercised
one path: connect, register, dispatch, `disconnect_all()`, poll. The path
with the **recorded history of orphaning** is the other one, and
`connect_all`'s own comment is about it: *"A timeout here used to abandon
the manager permanently... So one hung server orphaned every other
server's subprocess."* That recovery was pinned only over the in-process
transport, which the integration file's own docstring says cannot see a
child. **So the orphan-prevention path was proven in the one environment
that cannot observe an orphan.**

The report could not run the test -- it is excluded from the review's
permissions -- and named the exact command as the deliverable it owed.
Run: **1 passed in 9.66s**, then the two cases added beside it.

**Both pass, and that is the finding.** The per-server handshake timeout
reaps its child and so does the caller-side timeout, which means
`stdio_client.__aenter__` DOES clean up under cancellation -- the SDK
behaviour S13-08 names as unmeasured, since
`AsyncExitStack.enter_async_context` pushes its exit callback only after
`__aenter__` returns and the stack therefore never owned that child. The
code was right; nothing here had ever looked. The two cases are regression
guards for a property this harness depends on and does not own, and the
negative control is the one the report asks for by name: dropping
`_cancel_manager()` from the except branch makes the second test report a
leaked PID.

### Design Decisions Record — §67 (A28-A33)

| id | decision |
|---|---|
| **A28** | **A child's approval overrides are composed from the True entries of BOTH sides, and the values are typed where they are parsed.** Decision S2's stated rule, finally implemented: the parent's dict was filtered and the agent's merged raw, so a `False` in a child's frontmatter overwrote the parent's `True` and the docstring one line up was false of the line below it. It did not heal one hop out either -- the next `if v` dropped the False rather than restoring the True. The cost is larger than the gate, and that half is measured rather than reported: `candidate_approvals` reads the same dict and is both the sign-off notice and the grant the child receives, so the loosened tool left the candidate list entirely and the user was neither asked at call time nor told at sign-off time. `active_context` is deliberately NOT changed and is pinned as a control -- at depth 0 there is no parent to overwrite, a False is inert under D14's OR, and the next hop's filter drops it, all three measured. The VALUES are validated in `core/config_loader.py` beside the two scalar booleans whose comment already states the rule; measured first, and no value widens a gate, so that half is the type boundary and not an escalation. NOT the three-state override, which BREAKING_CHANGES forbids by name |
| **A29** | **A `disabled` value that is not a JSON boolean makes the entry UNUSABLE by name, and `_flag` reports rather than chooses.** `False` meant NOT disabled, so `"disabled": "true"` connected the server and the consent line showed it as live. **Chosen over the report's per-key constant (`disabled` falls to True)**, which would have re-opened the mirror defect a pinned test names: `"disabled": "false"` is one hand edit away and wants the opposite answer, and the value is the only thing that distinguishes them -- which `_flag` exists to refuse to interpret. So neither constant is the answer and the entry is refused the way a bad `args` is: transport stays `unknown`, `describe()` prints `UNUSABLE: 'disabled' must be true or false`, `_transport_for` raises so the server lands in `failures` by name. Nothing runs and nothing is silent, which is the only pair both spellings can have at once, and it is decision G verbatim. `autoApprove` keeps falling to False, pinned as a control: it is the key whose direction was already right |
| **A30** | **A composed `mcp__<server>__<tool>` name is validated against the rule every provider publishes, and an invalid one is refused by name.** `^[a-zA-Z0-9_-]{1,64}$`, checked in `register_all` because that is the last place the server name and the tool name are seen together. A reachable, working server could put a name in the catalogue that made EVERY request malformed -- `schemas()` is recomputed per call (K7), a 400 on a malformed `tools` array is not transient, and nothing can attribute it. Refused, not mangled: a renamed tool is one the model cannot name back and the prefix is not a parser. One warning per SERVER for a bad character in the server half, because it poisons every name that half composes and the operator can rename it; one per TOOL otherwise. Within decision G, not against it: G rules out up-front SCHEMA validation of `mcp.json`, and a named per-server failure is G's own remedy -- `registration.py`'s own sentence about G gained the clause that says so, because left as written it would have been a claim made false by a change in the same file |
| **A31** | **Third-party text in an advertised tool schema is bounded at the producer, and an oversized schema loses the tool.** `description` is whitespace-collapsed and capped at `MAX_TOOL_DESCRIPTION_CHARS` = 2000, applied after the `[MCP: ]` prefix and the server-supplied `title` are composed in so one call covers all three strings. A5's rule, which two of the three sources of model-facing third-party text already followed. Deliberately not `MAX_CATALOG_TEXT_CHARS`: 300 is right for a one-line bullet and would mutilate a real tool description, and sharing it would couple two bounds that answer different questions. **`input_schema` is the half neither report names** and it is bounded too, by a different mechanism: the serialised whole schema is capped at `MAX_TOOL_SCHEMA_CHARS` = 16384 and the tool is refused over it, because capping the strings INSIDE a schema turns a load-time failure into a call-time one. Both constants are sized from this project's own practice -- 2.5x its longest description, ~3.6x its largest schema. A schema that will not serialise is refused by the same gate |
| **A32** | **The non-text placeholder is appended to whatever text survived, the dropped kinds are the blocks the join actually skipped, one WARNING names the tool, and a structured error payload rides in the one error string.** The guard was `if not text and blocks`, so the disclosure was absent on exactly the half where the result still read as complete. The tool name became a PARAMETER because `_normalize` took the result alone and #49's rule -- one warning naming the tool -- was therefore unsatisfiable in the function it applies to. An empty text block is not reported as non-text: it carries nothing to drop, which was the placeholder contradicting itself. The error payload goes in the string and not a second key, because D23 promises one error shape; bounded at `MAX_ERROR_DETAIL_CHARS` = 500. NOT a multimodal result path, which `client.py` declines for stated reasons, and NOT a bound on the success path's `result` -- that is TECHNICAL_DEBT 48, ruled DEFER, and is pinned as a control |
| **A33** | **`connect_all`'s except branch releases the `_start` task as well as the manager, and cancels it before the loop stops.** Found by running S13-08's uncovered path rather than by reading it. `_start()` is parked on `_ready.wait()` when the caller's budget expires and stays parked, because `CancelledError` is a `BaseException` so the manager's `except Exception` never reaches its `_ready.set()`. Left pending, asyncio reports "Task was destroyed but it is pending!" through its own logger at whatever moment the GC gets to it -- and `tui/app.py` attaches `TranscriptLogHandler` to the ROOT logger, so that line can surface in a user's transcript naming nothing. The ORDER is load-bearing and no return value reports it: a cancellation scheduled after `_shutdown_loop()` is never delivered |

### What §67 deliberately does not change

- **`active_context`'s unfiltered copy** (A28), pinned as a control
  rather than tidied.
- **`autoApprove` falling to `False`** (A29), for the same reason: the
  key whose direction was already right.
- **The strings inside `input_schema`** (A31). The tool is refused whole
  instead; a truncated schema is a tool that fails at call time.
- **The success path's unbounded `result`** (A32), which is
  `TECHNICAL_DEBT 48` and ruled DEFER. (Bounded since batch 225:
  §84, A79.)
- **`tools/registry.register` itself.** The gate lives in `register_all`
  because MCP is the only dynamic registrant and the composed name is its
  fact. A bound in the registry would be the fix-at-the-consumer shape
  `AGENTS.md` names by name.
---

## §136. fetch_url asks robots.txt first, a published run's other folders are named, and every model that reads research content is disclosed

**Found by an outside licensing review, verified against the code, and built in batch 313**
(2026-12-03). One design fork reached the owner: whether to honour robots.txt at all. "Honour
it, with a key": on by default, refusing what it disallows, and `respect_robots_txt: false`
turns it off.

### What was verified (2026-12-01)

- **`fetch_url` read no robots.txt.** Its per-hop checks were the URL policy and the tool meter.
  README and PRIVACY said fetched content "is subject to its origin's terms (including
  `robots.txt`)", which left honouring it to the user.
- **The publishing advice named `report.md` alone.** `persist_source_text` ships `true`, so
  `output/<run_id>/sources/` keeps the text of every page a run retrieved, and `supplied/` the
  user's own files, whole.
- **PRIVACY said of the prompt and tool results "No other party sees them from this harness".**
  `/critic` routes Passes 3a, 3b and 6b to a provider of the user's choosing, `/submodel` the
  subagents, `ensemble_models` Pass 1 to every provider in a roster, and the `classified` shell
  mode asks a decision model about each command. OpenRouter's privacy policy says it forwards a
  request to the provider serving the model, which may keep it under its own terms. Only the
  embedder was disclosed.

### Decisions (RT1-RT4)

- **RT1. `fetch_url` asks the site's robots.txt before every hop** (the owner's choice), after the
  URL policy and before the request; a page served from the held copy sends nothing and asks
  nothing. Matching is RFC 9309's, in `tools/builtin/_robots.py`, not `urllib.robotparser`,
  which takes the first matching rule in file order where the RFC takes the longest, with Allow
  winning a tie. The group is the one naming `venastine-research-harness`, the User-Agent's first
  word, else `*`. A 4xx disallows nothing; a 5xx or no answer disallows the site, as the RFC says,
  held for `ROBOTS_RETRY_S` (60 s); a read file is held `ROBOTS_TTL_S` (an hour) per scheme, host
  and port. Five redirects are followed, each through the URL policy; 500 KiB is read and a rule
  the limit cuts is dropped. The read goes through `_net_common.stream`, so the tool meter counts
  and can refuse it. The refusal names robots.txt's address, the rule and the key, and
  `wanted_sources` gives it its own reason, "refused by the site's robots.txt", so the run's
  question can ask for the file.
- **RT2. `respect_robots_txt: true`** in `config.yaml` turns it off when false (the owner's
  choice). Not an authority key: it decides which pages are fetched, not what may run.
- **RT3. PRIVACY's "What leaves your machine" names every model that reads research content**:
  the critic and its passes, the subagent model, an ensemble roster, the decision model, the
  embedder, and routers forwarding to whoever serves the model. `tests/test_privacy_recipients.py`
  holds it to `core/pipeline_models.ROLES` and the critic's passes to the orchestrator's calls,
  as `test_dependency_notices.py` holds the notices to the manifests.
- **RT4. "If you publish a run"** (renamed from "a report") names `sources/` and `supplied/` and
  the three different permissions -- to fetch, to send to a provider, to redistribute -- and
  README's source-use paragraph says the same.

### What §136 deliberately does not change

- **Crawl-delay is not read.** It is not part of RFC 9309.
- **The other tools.** `web_search`, `arxiv_search` (an API, under its terms, §135), OpenAlex and
  MCP servers are services the harness calls, not pages it crawls.
- **A site's other terms.** Nothing here can read a Terms of Service.

### Built (batch 313)

- **`tools/builtin/_robots.py`** (new): `rules_for`, `verdict`, `origin_of`, `site`, `refusal`,
  `REFUSAL_PREFIX`, `PRODUCT_TOKEN`, `MAX_ROBOTS_BYTES`, `MAX_ROBOTS_REDIRECTS`, `ROBOTS_TTL_S`,
  `ROBOTS_RETRY_S`. **`tools/builtin/fetch_url.py`**: the per-hop check. **`config_schema.py`** and
  **`config.yaml`**: `respect_robots_txt`. **`core/reasoning/wanted_sources.py`**: `ROBOTS_REASON`.
- **`tests/test_robots_txt.py`** (new, 45 tests) and **`tests/test_privacy_recipients.py`**
  (new, 8 tests); the conftest's `robots_txt_not_asked`, which makes every robots.txt a 404
  for the rest of the suite while the check itself still runs; the settable-scalar count, 182.
- **PRIVACY.md**, **README.md** and **CONFIG_ARCHITECTURE.md**.

A mutation pass made 33 mutations, one per claim, against a green control: the first matching rule winning, Disallow winning a tie, `$` and `*` read literally, the harness's own group not beating `*`, an empty Disallow disallowing everything, a 4xx disallowing the site and a 5xx or no answer disallowing nothing, a robots.txt redirect not followed or followed one hop short, a robots.txt hop skipping the URL policy, too many redirects disallowing, no read limit or a cut rule kept, no cache, an unread robots.txt held for the hour, a port taken for the same site, the refusal not naming the key, an unbounded quote, the read outside the tool meter, escapes and non-ASCII compared as written, another product token, a byte order mark or a comment read as text, robots.txt itself disallowable, fetch_url never asking, the key ignored, only the first hop asked, robots.txt asked before the URL policy, and a refusal classified by what it quotes. 32 were killed. The 33rd is equivalent: a rule before any user-agent line, if it is not skipped, forms a group naming no agent, which matches nothing. Two of the 32 survived the first pass, the read limit and the order against the URL policy, and the tests were made to see them: a rule wholly past 500 KiB, and which refusal a refused address gets. Against batch 310's commit, with a names-only `_robots` that refuses nothing and the docs as they were, 36 of the 53 new tests fail; the 17 that pass are controls -- the rules under which nothing is refused (a tie, no group, an empty Disallow, robots.txt itself, a 4xx, more than five redirects), the URL policy answering first, a held page asking nothing, names the shim supplies, the role-to-command map, the critic's passes read off the orchestrator, and PRIVACY's anchors. The first revert pass found a test passing for the wrong reason, a refused page that was never served; every refusal assertion now asks for robots.txt's own sentence.

### Gap register (§136)

- **Each harness process reads robots.txt for itself**; two windows each ask a site once an hour.
- **A 429 for robots.txt disallows nothing**, as the RFC's 4xx rule says, though a site saying
  "slow down" may mean it.
- **A refusal stops grounding against that page**; the wanted-sources question is how the user
  supplies it.

---

## §135. arXiv asked once every three seconds, one request at a time, across every window and every hosted session

**Found by an outside licensing review, verified against the code and the terms, and built in
batch 310** (2026-12-01). No design fork reached the owner: the interval is the terms' own figure,
held as a constant rather than a key a user could lower.

### What was verified (2026-12-01)

- **arXiv's API terms of use** (https://info.arxiv.org/help/api/tou.html, read 2026-12-01): for the
  legacy APIs, the arXiv API among them, one request every three seconds and a single connection
  at a time, applied to all of the machines under a user's control together; the limits "may
  change in the future".
- **`arxiv_search` had no pacing.** Each uncached call went out at once, and its retry loop's
  three attempts followed one another with no pause. The network budget (§53) counts bytes, not
  time. Each hosted session is a process of its own with its own HOME and TMPDIR, so nothing could
  have been shared between visitors even had one process paced.
- **README overclaimed**: "the harness does not bypass paywalls or ignore rate limits".

### Decisions (AP1-AP4)

- **AP1. Every arXiv request takes arXiv's turn**, retries included: `tools/builtin/_pace.py`'s
  `paced("arxiv", ARXIV_MIN_INTERVAL_S)` around `_call_arxiv_api`'s request. The turn is held for
  the whole request, so it is the only connection, and starts three seconds after the last one
  ENDED, the stricter reading; a cached answer takes no turn. The lock is the operating system's on
  a sidecar file (as the ChatGPT token file's is), so a process that dies holding it releases it;
  the last time is a file replaced whole, an unreadable one counts as none, and a clock set back
  waits one interval at most.
- **AP2. A turn not had within a minute is a result**, not a hang and not a retry: "arXiv is being
  asked by another session or harness window ...; nothing was sent."
- **AP3. Every session of a hosted deployment paces through one directory**: the bridge hands each
  child `VENASTINE_PACE_DIR`, `venastine-pace` beside the sessions' folders, 0700, never swept. An
  install paces through `~/.config/venastine/pace`, which every window of that user shares.
- **AP4. README says what is and is not kept**: arXiv's limit across one machine's windows and one
  deployment's sessions; not across two machines or two deployments, and no other site's limit.
  The suite gives every test a pace directory of its own (`isolate_request_pacing`), so no test
  waits on another's request or writes the suite's home.

### What §135 deliberately does not change

- **Not a `config.yaml` key.** The interval is the terms', and a key would let it be lowered.
- **Other services.** `web_search`, `fetch_url`, OpenAlex (which waits out a `Retry-After`, §107)
  and MCP servers are not paced here.

### Built (batch 310)

- **`tools/builtin/_pace.py`** (new): `paced`, `pace_dir`, `PaceBusy`, `PACE_DIR_ENV`,
  `PACE_WAIT_S`. **`tools/builtin/arxiv.py`**: `ARXIV_MIN_INTERVAL_S`, the turn, the busy result.
- **`deploy/hosted/supervisor.py`**: `PACE_DIR_NAME`, `Supervisor.pace_dir`, and
  `session_environment(..., pace_dir=)`.
- **`tests/test_request_pacing.py`** (new, 17 tests); two in `test_hosted_bridge.py` and its
  end-to-end test leaving the pace directory out of "nothing left"; `_bridge_child.py`'s `pace`
  mode; the conftest's `isolate_request_pacing`; README's sentence.

A mutation pass made 12 mutations, one per claim, against a green control: the interval never waited, counted from a request's start, or waited in full after a clock was set back; no lock across processes; an unreadable time stopping the request; the default directory outside the user config; arXiv asked without a turn or at another interval; a busy turn escaping `run()`; a session not handed the deployment's directory, handed one the sweep removes, or one of its own. All 12 were killed. Against batch 309's commit, with a names-only `_pace` that paces nothing, 13 of the 19 new tests fail; the 6 that pass are controls -- after the interval and with an unreadable time nothing waits, two services do not pace each other, a cached answer takes no turn, and the directory and the interval are names the shim supplies.

### Gap register (§135)

- **Two machines, or two deployments, are not paced together.** The terms count all of a user's
  machines; nothing here can see another one.
- **`fetch_url` of an arxiv.org page or PDF is not paced** by this; arXiv's robots.txt governs
  those once §136 reads it.
- **The pace directory's 0700 is asserted on POSIX only**; the Windows run cannot check a mode.

---

## §134. The hosted demo: Gradio's own browser files refused, the font served from the deployment, and what a session leaves said before it starts

**Found by an outside licensing and privacy review, verified against the code and measured against
a real Gradio launch, and built in batch 309** (2026-12-01). The owner's answers: refuse Gradio's
frontend routes rather than ship notices for them; serve the wheel's Roboto Mono instead of Google
Fonts; and in the privacy notice, "facts only" -- no operator named -- "also make sure to update
privacy.md accordingly".

### What was verified (2026-12-01)

- **Gradio served its own browser files.** `gr.Server.launch()` registers `/assets`, `/static` and
  `/svelte` (its compiled frontend), `/favicon.ico`, `/theme.css`, `/manifest.json`, `/config`, its
  run-history page at `/gradio_api/runs`, and FastAPI adds `/docs`, `/redoc` and `/openapi.json`.
  No page of the bridge loads any of them, and none went out with a notice. Measured: Measured on gradio 6.32.0 with spaces 0.51.3 and textual-serve 1.1.3 in a scratch environment, the bridge launched by `app.build` as a deployment does: on `main` the server answered 200 for `/assets/*.js` (one of the frontend's 973 files), `/static/ffmpeg/ffmpeg-core.js`, `/favicon.ico`, `/theme.css`, `/docs`, `/redoc`, `/openapi.json`, `/manifest.json`, `/config` and the `/gradio_api/runs` page.
- **The terminal loaded Roboto Mono from Google Fonts**, so each visitor's browser told Google its
  address. The textual-serve wheel carries the same font, Apache-2.0 by its name tables, and the
  bridge refused to serve it.
- **The landing page had no privacy link** before a session started, and said nothing of the
  per-address rate limit, the platform's logs or where a model request goes.
- **A failed deletion was invisible**: `shutil.rmtree(..., ignore_errors=True)` in a session's stop
  and in the start-up sweep, while the page and PRIVACY.md said the folder is deleted.
- **PRIVACY.md ended** "There is no data controller beyond you", which describes an install and
  not a deployment.

### Decisions (HG1-HG4)

- **HG1. Only the bridge's routes and Gradio's API answer.** `deploy/hosted/web.py`'s
  `OnlyTheBridge` is an ASGI middleware holding the bridge's own routes: a request one of them
  matches (as Starlette's router matches it, so a wrong method still reaches the router's 405) or
  one under `/gradio_api/` other than its run-history and monitoring pages goes through; anything
  else is a 404 with `nosniff`, and a websocket is closed with 1008. An allowlist, so a route a
  later Gradio adds is refused without a change here. `app.py` also turns FastAPI's docs, ReDoc and
  schema off at construction and Gradio's run history, monitoring and installable-app manifest off
  at launch (`LAUNCH_OPTIONS`).
- **HG2. The terminal's font is served by the bridge** (the owner's choice), both faces from the
  wheel, hash-checked like the script and stylesheet, as `font/ttf` with a license link;
  `browser-NOTICES.txt` carries their copyright line and the full Apache-2.0 text, and the page
  declares them with `@font-face` and preloads the regular face. The page loads nothing from
  another site.
- **HG3. The landing page says what a session leaves before it starts**, above the button: the
  session folder and this deployment's own idle and lifetime limits (or, single-user, that it is
  kept until the container restarts), the address counted in memory for a minute and never
  written, a model request going to the provider and perhaps on to the model's host, the
  platform's own logs, nothing loaded from another site, and a link to PRIVACY.md's hosted section.
  The terminal links it too. The link's fragment is held to the heading's slug.
- **HG4. A session folder that outlives its session is said.** `remove_tree` answers whether the
  directory is gone, not whether `rmtree` raised; a stop that leaves one logs a WARNING with a
  running count and no path, and the start-up sweep counts what it could not remove apart from
  what it swept. PRIVACY.md's hosted section now states these facts and the rest -- the rate
  limit's use of the address, request logging off, the providers and routers a request may
  reach, the platform -- and its closing line separates an install from a deployment without
  naming an operator (the owner's "facts only").

### What §134 deliberately does not change

- **Gradio's API stays reachable**, as the owner chose: `/gradio_api/info`, the queue and `status`.
  That includes `/gradio_api/upload` and `/gradio_api/file=`, which serve Gradio's own temporary
  files; see the gap register.
- **No operator, legal basis or rights contact is named.** The owner chose facts only.
- **The platform's own pages** (huggingface.co framing the Space, ModelScope's Studio page) are
  the platform's; the landing page says the platform keeps its own logs.

### Built (batch 309)

- **`deploy/hosted/web.py`**: `OnlyTheBridge`, `GRADIO_API_PREFIX`, `GRADIO_API_PAGES`,
  `PRIVACY_URL`, the two fonts in `BROWSER_ASSETS` with a media type by suffix, and the landing
  page's session sentence. **`app.py`**: `LAUNCH_OPTIONS`, FastAPI's pages off, the middleware.
- **`deploy/hosted/supervisor.py`**: `remove_tree`, `Supervisor.cleanup_failures`, the stop's and
  the sweep's warnings.
- **`terminal.html`**, **`landing.html`**, **`browser-NOTICES.txt`**; **PRIVACY.md**'s hosted
  section and closing line; **THIRD_PARTY_NOTICES**' browser-assets paragraph.
- **`tests/test_hosted_bridge.py`**: 13 new tests, and the asset test and `main`'s launch event
  changed (105 -> 118).

A mutation pass made 23 mutations, one per claim, against a green control -- the middleware letting everything through, missing the bridge's routes, passing Gradio's two pages, ignoring a root path or closing a refused websocket without 1008; FastAPI's docs on, the middleware never added, the run history on, the options never passed; the fonts not reviewed, sent without their license link or as CSS; Google Fonts kept or the face pointed elsewhere; the notices without the font's copyright; the landing page without its privacy section, with fixed limits or a link that misses the section; the terminal without its link; a removal that always reports success, a leftover never logged, a sweep counting what it could not remove, and a warning naming the directory. All 23 were killed. Against batch 308's commit, with names-only shims that behave as the old code did (a pass-through middleware, an empty privacy address, a removal that reports success, no launch options), 13 of the 14 new tests fail; the one that passes is the control that the bridge's pages and Gradio's API answered before too. The font-hash test first passed there by checking an empty list, and now requires both fonts. Measured on gradio 6.32.0 with spaces 0.51.3 and textual-serve 1.1.3 in a scratch environment, the bridge launched by `app.build` as a deployment does: on `main` the server answered 200 for `/assets/*.js` (one of the frontend's 973 files), `/static/ffmpeg/ffmpeg-core.js`, `/favicon.ico`, `/theme.css`, `/docs`, `/redoc`, `/openapi.json`, `/manifest.json`, `/config` and the `/gradio_api/runs` page; after this batch every one of them answers 404, while `/`, `/terminal`, `/healthz`, the notices, `textual.js`, the font, `/gradio_api/info`, `/gradio_api/startup-events` and a call to the `status` API still answer, and Gradio's own startup check passed. Neither run wrote a line for any of the 27 requests. In a browser, the terminal page loaded three resources, all from its own origin, and `document.fonts.check('16px "Roboto Mono"')` was true.

### Gap register (§134)

- **`/gradio_api/upload` accepts a file from anyone** and `/gradio_api/file=` serves Gradio's
  temporary files; both are Gradio's API, which the owner kept. Nothing of the bridge uses them.
  Not measured for size or retention here.
- **The font hashes were read from the wheel by hand** (2026-12-01); the suite does not install
  textual-serve, so a wrong hash would show as a 503 in a deployment, not as a failed test.
- **Not re-measured on a live Space or Studio.** The probe ran the bridge on the same gradio,
  spaces and textual-serve versions, locally; a deploy is the owner's step.

---

## §133. The dependency notices held to the manifests, the code of conduct under a stated license, and the license history recorded

**Found by an outside licensing review, verified against the code, and built in batch 308**
(2026-12-01). The owner's answers: tests "that make sure the used packages and the ones written
about are not drifting apart"; adopt the Contributor Covenant 3.0, CC BY-SA 4.0, keeping this
project's reporting channel; and, asked whether the commits before the switch to Apache-2.0 were
all their own work, "Yes, all my own".

### What was verified (2026-12-01)

- **Eight core rows were stale.** `docs/THIRD_PARTY_NOTICES.md` named anthropic 2.1.0, ddgs 9.16.0,
  openai 3.36.0, google-genai 2.32.0, pydantic 2.14.1, `rich>=14.2`, `cryptography>=50.0.0` and
  `PyJWT>=2.15.0`; requirements.txt says 2.5.0, 9.16.1, 3.45.0, 2.34.0, 2.14.2, `>=15.0.0`,
  `>=50.0.2` and `>=2.15.1`. Every other table agreed with its manifest. Nothing read the tables:
  `scripts/prepublish-check.mjs` checks that the file ships, and `test_demo_bundle.py` held only
  gradio's and spaces' rows.
- **No license changed underneath.** Each of the eight installed wheels declares the license its
  row names. Reading the license files found one thing metadata does not say: anthropic 2.5.0
  ships `LICENSE-MIT` beside its Apache-2.0 `LICENSE`, keeping MIT for every release made under it
  and for outside contributions merged before 2.0.0.
- **The Covenant 2.1 text states no license.** Its page and source name none; upstream issue #1583,
  which asks, was open on 2026-12-01, with a proposal of 2026-11-18 to apply CC BY-SA 4.0 to the
  2.x texts unanswered. Version 3.0 says in its own attribution that it is CC BY-SA 4.0.
- **The license history was unrecorded.** `c6c7dc4` (2026-07-31) replaced MIT with Apache-2.0. The
  23 commits before it are by the author under two names (the `SolenopsisCampo` account and Yahya
  Hammad), and no tag or release was made under MIT.
- **The ModelScope image is never supplied by the project.** A deploy uploads the generated
  `Dockerfile`, the two hashed locks and source; ModelScope's builder pulls the base image and the
  wheels and builds it there. No script or workflow exports or pushes an image.

### Decisions (LN1-LN6)

- **LN1. Every dependency table is held to the file that declares it, in both directions.** The
  core table to `requirements.txt`; the test table to `requirements-test.txt` and pyproject's
  `test` extra, with `execnet` the one named transitive; the optional table to pyproject's other
  extras, extra by extra; the build row to `[build-system].requires`; the hosted rows whose
  *Where* is `deploy/hosted/requirements.txt` to that file (gradio's and spaces' stay with
  `test_demo_bundle.py`); the tooling table and pyyaml to every `name==version` a workflow
  installs, and gitleaks to its download URL. Specifiers compare as sets, so `>=15.0.0,<16` is
  `<16,>=15.0.0` and is not `>=14.2,<16`.
- **LN2. Each installed package's declared license is held to its row.** The PEP 639 expression,
  a one-line `License` field and the Trove license classifiers are read and mapped through an
  alias table; a spelling the table does not know fails, so a relicense or a new spelling is read
  by a person before the row is trusted. A row whose package is not installed, or is installed at
  a version the row refuses, is skipped and says why.
- **LN3. In CI no core or test row may skip**, since CI installs both requirement files exactly;
  otherwise LN2 could be green there for having read nothing.
- **LN4. The code of conduct is the Contributor Covenant 3.0, CC BY-SA 4.0** (the owner's choice).
  Upstream's file, taken from commit `8d00b918` of `EthicalSource/contributor_covenant`, with its
  page header removed, this project's reporting channel and its warning against the issue
  tracker written where the original asks, and the editing note above the enforcement ladder
  replaced by one sentence adopting the ladder. The file lists those changes and says it is
  CC BY-SA 4.0, as share-alike requires; NOTICE, README, THIRD_PARTY_NOTICES, CONTRIBUTING and
  ARCHITECTURE say the same.
- **LN5. The license history is recorded** in THIRD_PARTY_NOTICES and README: MIT from the first
  commit to `c6c7dc4`, the sole copyright holder's change, no release under MIT, and those 23
  commits still MIT as published.
- **LN6. The image paragraph says what is true now**: the project supplies source, ModelScope
  builds the image, and an image copy supplied to anyone would still need the inventory, notices
  and source arrangements the paragraph lists. No inventory gate is built, because no image is
  distributed.
- `packaging` is declared in `requirements-test.txt` and the `test` extra: LN1 compares
  specifiers with it, and two test files already imported it undeclared.

### What §133 deliberately does not change

- **The npm prepublish gate** still checks only that the notices ship. Their content is checked
  by the suite, which every merge to `main` runs before the release workflow publishes.
- **The tables stay declared dependencies**, not a resolved transitive inventory; the file says so.
- **No image inventory** (LN6).

### Built (batch 308)

- **`tests/test_dependency_notices.py`** (new, 91 tests).
- **`docs/THIRD_PARTY_NOTICES.md`**: the eight rows, anthropic's two licenses, the `packaging` row,
  the license history, the Covenant row and note, the image paragraph and the dates.
- **`docs/CODE_OF_CONDUCT.md`**: the 3.0 text, adapted (LN4); **`NOTICE`**: its license.
- **`requirements-test.txt`**, **`pyproject.toml`**: `packaging>=24`.
- **README**, **CONTRIBUTING**, **ARCHITECTURE**: the Covenant's version and license, the license
  history, and the rule that a pin moves with its row.

A mutation pass made 28 mutations, one per claim, against a green control: a stale exact pin, a stale range, a declared package with no row, a row nothing declares, a contradicted license cell, a moved workflow pin, a tool with no row, two gitleaks versions, each helper the comparison rests on, and the code of conduct's license line, fill-in notes and NOTICE. All 28 were killed. Against `main` (`e990ca8`), 12 of the 91 new tests fail: the eight stale core rows the review named, and four of the code of conduct's five. The rest pass or skip there, because on `main` the test table, the extras, the hosted rows and the workflow pins already agreed, and a row whose pin is stale is skipped by the license check rather than read against the wrong wheel.

### Gap register (§133)

- **LN2 reads metadata, not license files.** A wheel that adds a license file without changing
  its metadata, as anthropic's `LICENSE-MIT` did, is not noticed.
- **Only installed rows are license-checked.** CI's test job installs neither the hosted, optional,
  build nor tooling packages, so their rows are checked only on a machine that has them. Read by
  hand on 2026-12-01: gradio 6.32.0, spaces 0.51.3, textual-serve 1.1.3 and websockets 17.3
  declare the licenses their rows name.
- **Upstream may yet license the 2.x texts** (#1583). Nothing here changes if it does.

---

## §132. The container's own flags, and a `.venastine/` the container cannot read

**Found by outside reviews (R1, R3, S5), verified against the code, measured against Docker, and
built in batch 307** (2026-11-30). The owner's answers: a `config.yaml` key per flag --
`--cap-drop ALL`, `no-new-privileges`, `--user` and a read-only root -- on by default only where it
cannot break a setup and off wherever it has even a small chance of breaking a research or
development workflow, with Podman's equivalents checked; `.venastine/` hidden in the container; and
on a Windows host, which has no uid, `sandbox_run_as_user` runs commands as `1000:1000`.

### What was verified (2026-11-30)

- **The container ran as root with the runtime's default capabilities (R3, S5).** `_docker_argv`
  set the limits, the network and the mounts, and no user, capability or privilege flag: a command
  ran as uid 0 with `CAP_CHOWN`, `CAP_DAC_OVERRIDE`, `CAP_SETUID` and the rest of Docker's default
  set, and a setuid program could raise the privileges of what ran it.
- **`.venastine/` was readable in the container (R1).** `_venastine_readonly_mount` bound the real
  directory read-only, which stops a write and not a read. Since §123 the launch folder is the
  workspace, so a project's `.venastine/` is nested in it by default and the bind is live. A line
  typed into an interactive shell passes SS29's token check, which looks for the literal segment;
  `cat .ven*/mcp.json`, or a `python -c` that opens the file, names none, and under `contained` and
  `never` a contained command runs unasked.
- **Found in this batch: batch 306's five route comments opened with their first clause twice**
  ("carries the model's command by design" on each line, two times).

### Measured (Docker Desktop 29.7.2, `python:3.13-slim`)

Twenty checks of an ordinary workflow per flag: python; writing and making a directory in the
workspace; rewriting and deleting a file a root command made; /tmp; HOME; a venv in the workspace,
and one in /tmp running its pip; pip's cache; the image's site-packages; chmod; chown; `timeout`;
the `script` pty; a port below 1024; apt; and `.venastine/`.

| Flag | What broke |
|---|---|
| `--security-opt no-new-privileges` | nothing |
| `--cap-drop ALL` | chown; and on an ext4 volume -- a Linux host's workspace -- root could no longer change or create files owned by uid 1000, which needs `CAP_DAC_OVERRIDE`. A port below 1024 still binds |
| `--user 1000:1000` | rewriting a file a root command made; HOME (`/`); `~/.cache`; the image's site-packages |
| `--read-only` with `--tmpfs /tmp` | HOME; `~/.cache`; site-packages; and Docker's tmpfs is noexec, so a venv in /tmp could not run its pip. `--tmpfs /tmp:exec` mounts it without noexec, and that venv runs |
| `--tmpfs /workspace/.venastine:ro` | nothing: the directory is empty, unreadable and unwritable, and the workspace around it stays writable with every flag on |

Then the harness's own argv, built by `_docker_argv` for a one-shot and a session. Shipped:
`NoNewPrivs: 1` and `.venastine/` empty. All four on, in a fresh workspace: uid 1000, `CapEff` 0,
the image read-only, and the workspace, a venv in it, a venv in /tmp and a file Windows made all
writable. Under Docker Desktop a file Windows made shows as root's with mode 777, and a file uid
1000 makes is the Windows user's.

### Decisions (CH1-CH6)

| # | Decision |
|---|---|
| **CH1** | **`sandbox_no_new_privileges` ships on**: `--security-opt no-new-privileges` on every container. Off is a weakening of the shipped container, so it is on the startup banner and the TUI badge as `new privs allowed` |
| **CH2** | **`sandbox_drop_capabilities` ships off**: `--cap-drop ALL` when on. Its measurement broke a Linux host's workspace |
| **CH3** | **`sandbox_run_as_user` ships off.** On, Docker gets `--user` with this process's uid and gid, or `1000:1000` on a host with none (Windows; the owner's answer). Podman gets `--userns=keep-id`: a rootless Podman container's root already is the user who started it, and `--user` would land a command's files on a subordinate uid |
| **CH4** | **`sandbox_read_only_root` ships off.** On, `--read-only` and `--tmpfs /tmp:exec`. Exec, because Docker's default is noexec and the workspace is already a place a command can write a program and run it |
| **CH5** | **The four are authority keys in the frozen posture**, held as one `ContainerHardening` whose defaults are the shipped values. `/config` confirms each with what it does, no settings file or environment variable sets one, and `_hardening_flags` reads the posture, never `config`. The one builder gives a one-shot, a session and an interactive shell the same flags |
| **CH6** | **A `.venastine/` in the workspace is covered by `--tmpfs /workspace/.venastine:ro`**, an empty read-only directory, in place of the read-only bind of the real one (`_venastine_hidden_mount`, was `_venastine_readonly_mount`). The isdir and nesting guards stay: a mountpoint inside the workspace bind is made on the host, and a link out of the workspace is not followed |

### What §132 deliberately does not change

- **The three flags that broke a workflow stay off** (the owner's rule); each one's comment in
  `config.yaml` says what it breaks.
- **HOME is not moved for a user that is not root.** With `sandbox_run_as_user` on, HOME stays `/`
  and is not writable.
- **No seccomp or AppArmor profile beyond the runtime's own.**
- **The subprocess fallback, WSL and SSH get none of this**: none of them is a container, and
  `.venastine/` on the fallback is as it was.

### Built (batch 307)

- **`security/posture.py`**: `ContainerHardening`, `hardening_from_config`,
  `Posture.container_hardening`, and the `new privs allowed` entry in `unsafe_reasons`.
- **`security/sandbox.py`**: `_hardening_flags`, `_container_user`, `WINDOWS_CONTAINER_USER`,
  `_venastine_hidden_mount`, `_docker_argv`'s call to the first, and the five route comments.
- **`config.yaml`, `config_schema.py`, `config_edit.py`**: the four keys, marked `AUTHORITY`, in
  `HARNESS_AUTHORITY_KEYS`, with their confirmation sentences.
- **`tests/test_container_hardening.py`** (new, 76 tests), and the golden argv, the `.venastine`
  tests and the key counts in `test_session_backends.py`, `test_shell.py`, `test_posture.py`,
  `test_config_edit.py` and `test_boundary_checks.py`.

A mutation pass made 30 mutations, one per claim, against a green control. 29 were killed at once; the one that survived, a field read from another key, showed that the bind test flipped all four keys together, so it now flips one at a time, and the mutant is killed. Against the commit before this batch, with a names-only `ContainerHardening` shim so the file imports, 67 of the 76 new tests fail; the 9 that pass are controls -- no environment variable and no settings file sets a key, and a workspace with no `.venastine/` gets no mount and none made.

### Gap register (§132)

- **Podman is unmeasured here.** `--userns=keep-id`, `--cap-drop`, `no-new-privileges`,
  `--read-only` and `--tmpfs /tmp:exec` are Podman's documented flags, and SS22 measured the rest
  of the argv under Podman 5.7; no Podman is installed on the measuring host.
- **A `docker` that is Podman** (the podman-docker shim) is invoked as Docker, so
  `sandbox_run_as_user` hands it `--user`, which under rootless Podman lands files on a
  subordinate uid.
- **Rootless Docker** maps the container's root to the user who started it, so `--user` there
  would land files on a subordinate uid by the same reasoning (unmeasured).
- **`sandbox_run_as_user` on macOS and Linux** passes the process's own uid and gid, unmeasured on
  those hosts.

---

## §131. Four boundary checks looser than they read: a line break, a workspace around the user config, an MCP tool and the metadata service, and the routes' "no shell"

**Found by outside reviews of the whole harness (S1-S3) and of an in-harness agent turned against it
(its first "config footgun"), verified against the code, and built in batch 306** (2026-11-30). The
owner chose the group to fix and answered its one fork: an MCP tool's arguments are refused the cloud
metadata service and link-local addresses only, and loopback and private addresses stay allowed.

### What was verified (2026-11-30)

- **A line break was not a shell metacharacter (S2).** `_SHELL_METACHARACTERS` listed `;`, `|`, `&`
  and the rest, and not `\n` or `\r`, so `cat a` and `rm -rf x` on two lines classified INERT.
  Latent: every INERT route runs argv -- the host's `_run_inert`, the container's argv mode, a host
  session -- so the second line was an argument to `cat`, never a command. The check's own claim, no
  metacharacter and so no chaining, held only because of the executor.
- **The two tokenisers read every whitespace but space and tab two ways (found verifying S2).** The
  closure the class rests on -- `command.split()` and `shlex.split(command)` are one list for every
  INERT command -- held for space and tab alone: `str.split()` splits on a vertical tab, a form
  feed, the four ASCII separators and the Unicode spaces, and shlex on none of them, so `cat a<VT>b`
  was classified as two tokens and run as one. This batch's fuzz then found the ends: `str.strip()`
  removes a trailing vertical tab that shlex keeps, so `cat a<VT>` was classified as `cat a` and run
  as `['cat', 'a<VT>']`. A joined token keeps the character inside one name, never a `..`, and no
  escape from the workspace was found; the closure was still not one.
- **A workspace that contains the user config directory was accepted (the agent review's footgun).**
  `check_workspace` refused a workspace that is `~/.config/venastine` or inside it, and `too_broad` a
  home folder or one containing it. `~/.config`, or any folder between the two, passed, and
  `readonly_mounts` then bound `~/.config/venastine` into the container read-only: readable, with
  the provider store, `chatgpt_auth.json` and `trusted_projects.json` in it.
- **An MCP tool's arguments could name the cloud metadata service (S1).** `check_input_policy`
  refused a blocked domain in any tool's arguments, and never an address. `fetch_url` refuses every
  address that is not public before each hop, and an MCP server's fetch or browser tool is not
  `fetch_url`: `http://169.254.169.254/...`, which answers on a cloud instance with its role's
  credentials, passed. An MCP call asks first unless its server is `autoApprove`d.
- **Five execution routes said no shell reads the command, and one does (S3).** Their `nosec B603`
  comments read "List form and no shell, so there is nothing to inject into" -- copied from the
  host's INERT route, which is argv -- over `[shell, "-c", command]` on the host fallback and
  `bash -c` in the container, in WSL, over SSH and in a shell session.

### Decisions (SB1-SB4)

| # | Decision |
|---|---|
| **SB1** | **A line break is a metacharacter, and the inert tier refuses every whitespace but space and tab.** `\n` and `\r` join `_SHELL_METACHARACTERS`; `_is_inert` refuses any other whitespace character anywhere in the command as given, since `_run_inert` tokenises it unstripped. A line break at either end is whitespace to both tokenisers and stays INERT, since a model's command often ends in one. The two tokenisers' lists are one again for every INERT command, and the fuzz that pins it runs over every kind of whitespace |
| **SB2** | **A workspace may not contain the user config directory.** `check_workspace` refuses it as it refuses one inside: "contains the user config directory ..., which holds the provider store, the ChatGPT sign-in and the list of trusted projects". Where the directory really is decides, so a link is followed |
| **SB3** | **An `mcp__` tool's arguments may not name a cloud metadata service or a link-local address**: `169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254` and `100.100.100.200`, in any spelling the resolver reads as a number or mapped into IPv6, and the names `metadata`, `metadata.google.internal`, `metadata.goog`, `instance-data`, `instance-data.ec2.internal` and `metadata.tencentyun.com`. Refused in a URL anywhere in an argument or a key, and as a whole argument that is a bare host -- `host`, `host:port`, `host/path`, a bare IPv6 address -- where a bare name needs a dot: `metadata` alone is a word. Loopback and private addresses stay allowed, since an MCP server on this machine or the LAN is often the point, and built-in tools are as they were: `fetch_url` guards itself, and a search may mention an address. `_numeric_address` is the one copy of the numeric parse, for `is_url_permitted` and this |
| **SB4** | **The routes that hand the command to a shell say so.** Each comment names the shell that reads the command and says list form means only that Python adds no shell of its own. Only the host's INERT route, which is argv, says there is nothing to inject into |

The decisions follow the reviews' recommendations, with SB3 narrowed by the owner to metadata and
link-local. SB1's other whitespace and its ends are this batch's, found verifying S2 and by the fuzz.

### What §131 deliberately does not change

- **Loopback and private addresses in an MCP tool's arguments** (the owner's answer).
- **A name that resolves to a metadata or link-local address is not looked up.** An argument is
  read as text, as the blocked-domain check reads it; resolving would cost a lookup per argument, and
  an MCP server's own redirects are the server's.
- **Output redaction leaves a result's object keys alone (S4).** `check_output_policy` scans every
  value and no key, on purpose: a key is a name the tool or server declared, and rewriting it changes
  the shape the consumer reads. A credential a server returns as a key reaches the model, and
  `docs/PRIVACY.md` and the README now say so.
- **The container's own flags (S5)** are a batch of their own (§132, batch 307).

### Built (batch 306)

- **`security/sandbox.py`**: `\n` and `\r` in `_SHELL_METACHARACTERS`, `_is_inert`'s whitespace
  check, and five route comments.
- **`security/protected_paths.py`**: `check_workspace`'s refusal of a workspace that contains the
  user config directory.
- **`safety/policy_enforcement.py`**: `_numeric_address`, `METADATA_HOSTS`, `METADATA_NETWORKS`,
  `_metadata_address`, `metadata_target`, `_bare_host`, `_mcp_input_leaf`, and
  `check_input_policy`'s choice of leaf by tool name.
- **`tests/test_boundary_checks.py`** (new, 85 tests).

A mutation pass made 22 mutations, one per claim, against a green control, and all 22 are killed. Against the commit before this batch, 53 of the 85 new tests fail; the 31 that pass are controls -- space, tab and a line break at the ends, the decision model's own gate, a workspace beside the config directory, words that are not hosts, loopback, private and public addresses, and the built-in tools -- and the linked config directory skips on Windows, where no link can be made, and passes in WSL.

### Gap register (§131)

- **A metadata name the list does not hold** -- another platform's, or a DNS name made to point at
  `169.254.169.254` -- passes an MCP tool's arguments.
- **A host split across two arguments** is checked one argument at a time; nothing reassembles it.
- **The linked config directory (SB2)** is exercised where a link can be made: WSL here.

---

## §130. The provider store's first launch: one bad row, two launches at once, an interrupted create, and another program's providers.json

**Found by an outside review of the `providers.json` migration (M1-M7), verified against the code,
and built in batch 305** (2026-11-30). The owner chose the group to fix and answered its two forks:
a file is imported only when every entry is a provider's, and a row whose key does not decrypt
loses that key alone.

### What was verified (2026-11-30)

- **One row whose key did not decrypt hid every provider (M1).** `entries()` raised StoreUnreadable
  at the first row whose tag failed. `_load_file_data` fell back to listing without keys, so the
  launch called every key "not open this session: it was not unlocked" (M7), and `migrate_legacy`,
  which reads every key, raised out of `prepare_store`: with an old `providers.json` beside the
  store, every launch ended in a traceback.
- **`prepare_store` said it never raises, and it did (M2).** It caught StoreError alone. Of two first
  launches at once, the loser's `_create_file` raised FileExistsError -- after its `keystore.set`
  had saved a key for a store that would never exist. A keystore entry that was not base64 raised
  `binascii.Error` out of `open_store`, and a full disk or a sign-in that would not move raised out
  of the import.
- **Any `providers.json` in the launch folder was imported and deleted (M3).** The launch folder is
  usually a project, and a JSON object of objects -- another tool's settings -- became provider rows
  and the file was removed. An empty `{}` was removed too.
- **An interrupted first create left a store nothing could open or replace (M4).** The file was made
  and then its rows written: a launch killed between the two left a file with no `unlock` row, which
  `open_store` called damaged and `create` refused to replace.
- **A file saved with a BOM never imported (M5).** `json` refuses a BOM, and the store was made empty
  beside the file.
- **The passphrase store was made after a second keystore deadline.** `_make_new` called
  `create(passphrase)`, which asked the keystore again: on a Secret Service with no desktop, a second
  wait of `KEYSTORE_TIMEOUT_S` (measured in batch 298).
- **Deleting the plaintext file does not erase it (M6).** Its blocks, and any backup or sync copy,
  keep the keys until they are overwritten.
- **A store file that is not a database was held open (found by this batch's mutation pass).** A
  mutant that should have failed survived on Windows: `_connect` raised on the schema and left its
  connection open, so the file could not be removed (WinError 32, measured) for the rest of the
  session.

### Decisions (PL1-PL7)

| # | Decision |
|---|---|
| **PL1** | **A row whose key does not decrypt loses that key, marked `key_unreadable`, and every other row is read.** `entries()` logs a warning and returns the row with `API_KEY` empty; a row whose settings do not parse loses them the same way. While a row does not decrypt, the import writes nothing over it and KEEPS the old file, naming the row, and imports the rest: the user enters that key again with /providers, and the next launch deletes the file. `NOT_FIELDS` -- `API_KEY`, `has_key` and the marker -- is the one list of what is not a field, which `put`, `_plain_fields` and /providers' form strip |
| **PL2** | **The loser of two first launches opens the winner's store.** `create` raises `StoreExists` and removes the keystore entry it made (`Keystore.delete`, optional; `_OsKeystore.delete` calls `delete_password` under the deadline), and `_make_new` opens the winner's, asking for its passphrase where it has one |
| **PL3** | **A store is made whole or not at all.** It is built and filled under a temporary name and published with a hard link, which refuses a name that exists; a filesystem with no hard links gets a rename after a last look. A failure removes the temporary file and the keystore entry, and raises. A store that an interrupted create left before §130 -- no settings and no providers (`is_partial`) -- is discarded and made again at launch; one holding a provider row never is |
| **PL4** | **`prepare_store` never raises.** What is not a StoreError is named, "could not be opened (Type: message)"; a keystore entry that is not base64 is StoreUnreadable, "is not a key"; `migrate_legacy` imports each file on its own and names a failure, keeping the file for the next launch; and `_connect` closes the connection a failed schema leaves, which held a file that is not a database open for the rest of the session -- on Windows, a file the user could not delete until the harness quit |
| **PL5** | **Only a providers file is imported and deleted**: a JSON object whose every entry is an object naming one at least of `API_KEY`, `API_URL`, `is_v1_compatible` and `supports_stream_usage`. Any other file is named and kept, and an empty one is kept and not mentioned. An old file, and the file `AGENT_PROVIDERS_FILE` names, are read as `utf-8-sig` |
| **PL6** | **The passphrase store is made without asking the keystore again** (`create(..., use_keystore=False)`): the launch has just watched it fail |
| **PL7** | **A row whose key does not decrypt is named as that**: launch says its key "does not decrypt -- its row was changed or moved" and to enter it again with /providers, and the /providers picker row says "key does not decrypt" |

The decisions follow the review's recommended fixes, and the import rule and the bad-row rule are
the owner's answers. Publishing with a hard link, rather than the review's `os.replace`, is this
batch's: `os.replace` would put this launch's store over the winner's.

### What §130 deliberately does not change

- **Where the store lives, how it is keyed, and what is sealed** (§124).
- **A `providers.json` that is a link** is still read where it leads and that file removed when it is
  imported: with PL5, only a providers file ever is.
- **M6 is recorded, not engineered.** Overwriting before deleting does not erase on an SSD or a
  copy-on-write filesystem, and cannot reach a backup; `docs/PRIVACY.md` says so.

### Built (batch 305)

- **`provider_store.py`**: `KEY_UNREADABLE`, `NOT_FIELDS`, `StoreExists`, `Keystore.delete`,
  `create`'s temporary file and `_publish`, `_remove_quietly`, `_forget_key`, `is_partial`,
  `discard_partial`; `entries` row by row; `open_store`'s check of the keystore entry.
- **`credentials.py`**: `migrate_legacy` file by file through `_migrate_one`, `_provider_shaped`,
  `utf-8-sig`, `prepare_store`'s catch and its partial-store discard, `_make_new`'s `StoreExists` and
  `use_keystore=False`, and `missing_credential_message`'s PL7 sentence.
- **`tui/app.py`**: the picker row and the form's strip.
- **`tests/test_provider_store_launch.py`** (new, 36 tests); `test_provider_store.py`'s moved-key
  test expects the marker now; the conftest's `MemoryKeystore` has `delete`.

A mutation pass made 33 mutations, one per claim, against a green control, and all 33 are killed; the first pass's one survivor was a real defect, the file a failed open held (PL4). Against the commit before this batch, with the new names answering as the old code would, 30 of the 36 new tests fail and the moved-key test with them; the 6 that pass are controls -- the four provider keys an old file was already imported on, a filesystem with no hard links, and a made store.

### Gap register (§130)

- **A filesystem with no hard links** is published by a rename after a last look, and on POSIX a
  rename replaces a name made in between. Exercised only with `os.link` made to fail.
- **The real keyring backends' `delete_password`** was not called; the test keystore stands in.
- **The form's strip in /providers** decides nothing today: `update_provider` strips the same list.

---

## §129. What the harness writes and reads under output/ goes through no link, and report.pdf fetches nothing

**Found by an outside review of PR #312 (F2, F6) and by the review of an in-harness agent turned
against it (R6), verified against the code, and built in batch 304** (2026-11-30). The owner chose
the group to fix; the read side (AW4) was found while verifying the write side.

### What was verified (2026-11-30)

- **Every artifact was written through its name.** `write_run_artifacts`' `write` was `open(path,
  "w")`, and so were `sources/`, the chart and the PDF (`write_pdf(path)`). A symbolic link at
  `output/<run>/report.md` has the harness -- outside every sandbox -- write the report into the file
  it points at, and a hard link is the file itself, which `realpath` cannot see: the shape that put
  `{"mcpServers": ...}` into a protected `settings.json` in batch 146, which `write` and `edit` have
  been immune to since. `output/` is `<workspace>/output` by default, and since §123 the workspace is
  the launch folder, which the agent writes once its file or shell tools are on; a resumed run writes
  into a folder the agent may have had a whole run to prepare.
- **The folders were made with `exist_ok`** and never checked, so a run folder or its `sources/`
  that was a link -- a symbolic link, or a Windows junction, which `islink` does not report -- had
  every artifact written wherever it led.
- **`supplied/` was listed wherever it led.** Each FILE is read without following a link (§113,
  WT3), but the folder, and the run folder above it, were not checked: a `supplied/` that was a link
  had another folder's regular files read and handed to the model.
- **report.pdf fetched what the report named.** `_try_write_pdf` renders `report.md` -- the model's
  text -- through `markdown.markdown`, which passes raw HTML through, into `weasyprint.HTML(string=)`
  with WeasyPrint's default fetcher, which reads `file:` URLs and fetches `http(s):` ones. With the
  optional `pdf` extra installed, `<link rel="attachment" href="file:///...">` embeds that file in the
  PDF, and an address like `http://169.254.169.254/` is fetched at render time, outside every tool
  gate. Read from the pinned WeasyPrint's documented API; WeasyPrint is not installed here, so this
  was not measured live.

### Decisions (AW1-AW4)

| # | Decision |
|---|---|
| **AW1** | **Every artifact replaces its name rather than writing through it.** `_write_text` is `json_store.write_text_atomic` with `newline=None`, which is what `open(path, "w")` wrote, so every artifact keeps its bytes (CRLF on Windows); the sources, the index and the chart go through it too. `report.pdf` is rendered to bytes and written by the new `json_store.write_bytes_atomic`, the same mechanics |
| **AW2** | **A run folder, or its `sources/` or `code/`, that is not the folder its name says is refused**, raising OSError naming it, which both shells already report as "could not write artifacts" while the run is kept. `protected_paths.named_in_place` is the one test: the folder's real path is its real parent's plus its own name, case-folded, which a symbolic link and a junction both fail. `OUTPUT_DIR` itself may be a link: it is the user's to set |
| **AW3** | **report.pdf fetches nothing.** WeasyPrint is handed `url_fetcher=_fetch_nothing`, which refuses every URL -- `file:`, `http(s):`, `data:` -- and WeasyPrint skips a refused resource with a warning and renders the page. The report links nothing it needs to fetch |
| **AW4** | **A `supplied/` folder, or the run folder above it, that is a link is not read**: `load_supplied` checks both with `named_in_place`, reads nothing, and records why in its skipped list |

The four follow the reviews' recommended fixes; the owner chose the group. That the folder is
refused rather than written around, and that the PDF fetches nothing at all rather than a list of
allowed schemes, are this batch's.

### What §129 deliberately does not change

- **What is written, and where.** The layout, the names and the bytes are as before.
- **`supplied/`'s file rules** (WT3): each file is still read without following a link, bounded
  and redacted.
- **The markdown in the PDF.** Raw HTML still renders as layout; only fetching is refused.

### Built (batch 304)

- **`json_store.py`**: `write_bytes_atomic`, on `_replace_through_temp`'s one copy of the mechanics.
- **`security/protected_paths.py`**: `named_in_place`.
- **`core/reasoning/output_writer.py`**: `_write_text`, `run_folder`, `_fetch_nothing`, and every
  write through them. **`core/reasoning/wanted_sources.py`**: AW4 in `load_supplied`.
- **`tests/test_artifact_links.py`** (new, 28 tests), and the PDF stand-in in `test_output_writer.py`,
  which takes `url_fetcher` now.

A mutation pass made 15 mutations, one per claim, against a green control, and all 15 are killed.
Against the commit before this batch, with the two new names behaving as the old code did, 20 of
the 28 tests fail; the 7 that pass are controls -- the bytes, an output folder that is a link, a
real folder read, and the helper's own answers -- and one skips where a symbolic link cannot be
made, a Windows without the privilege, where a junction stands in for it in every other test. The
run in WSL makes real symbolic links, and all 28 pass. The PDF stand-in honours a target as
WeasyPrint does: until it did, the replacing test passed against the old code too.

### Gap register (§129)

- **WeasyPrint itself was not run.** The fetcher is WeasyPrint's documented hook; the tests hold
  what it is handed and what it answers.
- **A file the agent replaces BETWEEN the harness's check and its write** is a race the replace
  closes for names and not for a folder swapped in that instant.
- **Other files under the workspace that the harness writes** -- the project's own documents through
  `write_project_doc` -- already replace their names (batch 146); this section covers `output/`.

---

## §128. The context figure after a fold, and after a call that reported no usage

**Reported by the owner and built in batch 303** (2026-11-30): "even after compaction the harness
keeps tallying up on the old context window figure from before the compaction without stating that a
compaction error happened nor updating", so whether a compaction went through could not be told; the
figure moved after a later exchange, never when the compaction finished. The owner asked for it to
be verified against the code before anything was assumed, and chose the fix from two before it was
built.

### What was verified (2026-11-30)

- **The figure is the last call's, and nothing else writes it.** The sidebar's `ctx` is
  `memory.last_input_tokens`, the provider's count of what the last call was sent, written only by
  `record_input_tokens` after a model call (`core/loop.py`). `compaction.compact` folds the view and
  never touches it, so after every fold -- at a turn's start, between steps, or by `/compact` -- the
  sidebar kept the size of a conversation that no longer existed until the next call returned. The
  TUI's `/compact` did not even redraw the line. The fold's own notice said how many messages it
  folded and nothing about the size, so a figure that did not move read as a fold that did not happen.
- **The trigger read the same stale number.** §21's trigger evaluates `memory.last_input_tokens or
  estimated_tokens(...)`, so between a fold and the next call it saw the pre-fold size; a second
  evaluation there re-entered `compact`, which found nothing new and said nothing (`no-progress`).
- **A provider that reports no usage froze it.** On the OpenAI-compatible route with
  `supports_stream_usage` off (12 of the 15 example entries), the input count is 0, which
  `record_input_tokens` ignores by D21's guard. A thread measured by one provider and carried on with
  such a provider kept the earlier figure for good, on the sidebar and at the trigger.

### Decisions (CX1-CX4)

| # | Decision |
|---|---|
| **CX1** | **A figure no call has measured is an ESTIMATE, marked as one** (owner: estimate, marked). `ConversationMemory.record_input_estimate` writes `last_input_tokens` and the extra_data key `last_input_estimated`, persisted beside it; `record_input_tokens` with a measurement clears the mark, and a zero clears nothing, D21's guard unchanged |
| **CX2** | **A fold sets the figure at once: the last measurement, less the estimated view that went, plus the one that replaced it** (owner). Computed inside `compact`, so every caller has it: `max(after, measured - (before - after))`, both views through `estimated_tokens`, so the system prompt and the tool schemas, which are in the measurement and in neither estimate, are carried rather than lost; an unmeasured thread comes out as the view's own estimate. The fold's line says it: "...; the thread is now about N tokens, estimated until the next call measures it". The trigger reads it, so a fold closes the trigger at once. The TUI's `/compact` redraws the sidebar when it is done |
| **CX3** | **A call that reported no input count replaces the figure with an estimate of what the thread now holds** (owner). `input_tokens` in `ModelResponse.usage_unreported` (§97's record of a coerced zero) routes to `record_input_estimate(estimated_tokens(memory.messages))`; an unreported OUTPUT count alone is still a measurement of the input |
| **CX4** | **Both shells mark an estimate.** The sidebar reads `usage · ctx ~41k/200k (fold 180k), estimated · billed 118k`, and the mark is in the line's change-guard, so a measurement that lands on the estimate's number still clears it. The CLI's only `ctx` is its stopped-early figures, which read `ctx ~41,000 (estimated)` |

CX1-CX4 are the owner's answer to one question, "Estimate, marked", over clearing the figure until
a call measured it, which would have left the trigger on the character estimate alone -- low, since
it leaves out the system prompt and the tool schemas.

### What §128 deliberately does not change

- **`estimated_tokens` itself**: characters over `CHARS_PER_TOKEN`, the estimate §21 already used
  for a thread nothing had measured.
- **What a measurement is.** The provider's own count still wins the moment one arrives.
- **The billed figure.** It is a spend meter and moves only with calls.

### Built (batch 303)

- **`core/memory.py`**: `INPUT_ESTIMATED`, `record_input_estimate`, `input_tokens_estimated`, and
  `record_input_tokens` clearing the mark.
- **`core/compaction.py`**: the fold's estimate and its line. **`core/loop.py`**: CX3.
- **`tui/widgets.py`**: `UsageLine.update_usage(..., estimated=)`. **`tui/app.py`**: the mark passed
  to it, and `/compact`'s redraw. **`main.py`**: the CLI's `(estimated)`.
- **`tests/test_context_after_compaction.py`** (new, 21 tests), and the memory doubles the sidebar
  reads (`FakeMemory`, and the `SimpleNamespace` memories in three files).

A mutation pass made 14 mutations, one per claim, against a green control, and all 14 are killed. Its
first draft carried `if measured else after` beside a `max` that already gave `after` for an
unmeasured thread; the redundant branch was removed rather than left for a mutation to survive.
Against the commit before this batch, with the names added and no behaviour, 14 of the 21 new tests
fail; the 7 that pass are the measured paths, which were right before and are unchanged.

### Gap register (§128)

- **The estimate is a character count.** It is right to within the estimator's ratio, and a figure
  near the trigger may fold a step earlier or later than a measurement would.
- **A fold the next call fails after leaves the estimate in place** until a call succeeds, marked
  as an estimate the whole time.
- **The CLI shows `ctx` only on a stopped turn**, as before; a fold there is told by the fold's own
  line, which now carries the size.

---

## §127. Room to work: the step and output ceilings raised, and a ceiling a model refuses sent lower

**Asked for and built in batch 302, the owner's request** (2026-11-30): "raise the default number of
max steps a bit", answered with 100, and in the same answer "also make the per call output ceiling
default 32000". Asked before anything was built: how a raised output ceiling should keep from
causing refusals, given batch 301's rule that no change may make a provider refuse a call it took
before.

### What was measured (2026-11-30)

- **The two keys.** `max_iterations` (50) is the step ceiling of every chat turn, every research
  pass, and any agent whose file names no `max_steps`; `max_tokens` (16,000) is every call's output
  ceiling, sent unclamped as `max_tokens`, `max_output_tokens` or `max_completion_tokens`.
- **What 50 held up.** §52's RB6 derived the fetch cache's entry cap, 128, from it: one pass makes at
  most `max_iterations` calls and a redirecting fetch keeps two keys, so 100 keys is one pass's
  reach. At 100 steps that reach is 200, so 128 would evict inside a pass -- the spliced document
  PG5 exists to prevent.
- **What 32,000 would break.** Nothing clamps the ceiling to a model, so two kinds of server refuse
  32,000 where they took 16,000: a model whose output is capped between the two (the Chat
  Completions wording is "supports at most 16384 completion tokens"), and a server whose window must
  hold the prompt and the ceiling together -- anthropic's `188240 + 32000 > 200000`, vLLM's "maximum
  context length is 32768 tokens". A thread near §21's 90% trigger on a 200k window is in that zone
  at 32,000 and was not at 16,000.

### Decisions (OC8, OC9)

| # | Decision |
|---|---|
| **OC8** | **A model that refuses the output ceiling is sent what fits, once** (owner: resend lower on refusal). A 400, 413 or 422 whose words name the ceiling -- its four parameter spellings, "output tokens", "completion tokens", the window phrasings -- is read by `provider_errors.lower_ceiling`, most specific first: `a + b > c` with b the ceiling sent is fitted under the window (c - a - 64), as is vLLM's window beside the prompt's size, and neither is kept, because it depends on that prompt; a stated cap (`at most N`, `<= N`, `between 1 and N`, `N, which is the maximum`, a range's `to N (exclusive)` as N - 1) is the model's and is kept for the session, so its next call is sent it first -- the SMALLEST stated cap of at least 1,024, because there is one resend and that is the one that binds, while a smaller number is some other count the sentence names; a refusal that names the ceiling and no number is resent at 16,000, the figure every call was made with before, and kept. A stated cap at or above what was sent, or a fit below 1,024 tokens, is no answer. `refuses_effort`'s safety argument, and `_resend_without_effort`'s rules: believed only if the resend is accepted; a resend refused too raises the FIRST refusal; one that fails the way a retry is for raises its own error, chained, and the loop retries the call (§118, ER1); a refusal about anything else is raised as before, after one request. All four branches: anthropic's stream manager is entered through an `ExitStack`, because it sends the request as it is entered, and google-genai's generator is primed (`_Primed`), because it sends nothing until it is iterated. The response carries the ceiling it was sent (`ModelResponse.ceiling`), and every message about a cut reply names it: "the 16,384-token output ceiling this model took in place of max_tokens (32,000) in config.yaml" |
| **OC9** | **`max_iterations` ships at 100 and `max_tokens` at 32,000, one key each** (owner: one key for chat turns and research passes alike). RB6's cap rises to 208 and its derivation is pinned as a relation -- above twice the shipped step ceiling -- rather than as a number. An update's settings merge moves a value nobody edited (§119), so an install that kept 50 and 16,000 gets 100 and 32,000 |

OC8 and OC9 are the owner's answers. The 64-token margin, the 1,024 floor and 208 are this batch's.

### What §127 deliberately does not change

- **An agent's own `max_steps`.** The built-in agents name theirs (build 30, explore 30, general 20
  and so on) and keep them.
- **Compaction's headroom.** The trigger still leaves room for the prompt's growth, not for the
  reply; a reply that does not fit is OC8's to fit.
- **`max_json_retries` and §104's rules.** A cut reply is still `max_tokens`, and a JSON answer it
  cut still fails naming the ceiling.

### Built (batch 302)

- **`core/provider_errors.py`**: `lower_ceiling` and its constants.
- **`core/client.py`**: `ceiling_for`, `_open_lowering`, `_Primed`, `ModelResponse.ceiling`, and
  `output_ceiling(sent)`; all four branches send `ceiling_for` and open through `_open_lowering`.
- **`core/loop.py`** (`stop_note`), **`main.py`**, **`tui/app.py`**,
  **`core/reasoning/json_retry.py`** and **`core/reasoning/orchestrator.py`** name the ceiling the
  response was sent.
- **`config.yaml`** (100 and 32,000, and the resend in the key's comment), **`README.md`**'s row,
  and **`tools/builtin/_net_common.py`** (`MAX_ENTRIES = 208`).
- **`tests/test_output_ceiling_resend.py`** (new, 45 tests), and the config and `/config` tests that
  pin the shipped figures.

A mutation pass made 42 mutations, one per claim, against a green control of the new file and
§118's close tests, and all 42 are killed. One survived its first run: which of two stated caps is
taken, which no test stated two of. Taking the larger was the wrong rule -- with one resend the
smaller is the one that binds -- so the code takes the smallest of at least 1,024, ranges are read,
and four tests pin it. Against the commit before this batch, with the new names added and no
behaviour, 34 of the 45 new tests fail; the 11 that pass are controls: the refusals that are not the
ceiling's, the effort resend and a refusal about anything else reached as before, and the cache's
relation, which held at 50 too.

### Gap register (§127)

- **A `max_iterations` set above 104 outgrows the fetch cache's cap.** It is a constant, sized to
  the shipped ceiling, as it was before at 64.
- **A window fit is not remembered.** A thread whose prompt keeps the ceiling over its window pays
  one refusal per call until compaction folds it.
- **A refusal worded in none of the measured or documented ways is not read.** It fails naming the
  provider's words, as every refusal did before.
- **The learned caps last the session.** A restart sends 32,000 again and learns them again.

---

## §126. A stream request that brought back no reply

**Asked for and built in batch 301, from the owner's report** (2026-11-30). On a WSL install, a chat
thread on an OpenAI-compatible provider stopped answering in the middle of a review, and stayed silent
through nudges and a restart. The owner asked for the cause first, and for a fix kept apart from the
unmerged pull request the review was about. Another session diagnosed it with live probes the owner
approved. The answers below were given before anything was built, except the error's wording
and the rule that the fix refuse nothing that was not refused before, which the owner gave once the
gateway's body had been measured.

### What was measured (2026-11-30)

- **The refusal, live** (the owner's install, 0.3.21; `main` at 0.3.33 has the same code). The
  provider's front gateway answered the streaming request with HTTP 200, `content-type:
  application/json`, gzipped, and the body `{"code":"-1","respCode":"Connection prematurely closed
  BEFORE response"}` -- no `error` key, so the SDK's in-stream error check could not have fired
  either. The request never reached the provider's model router. The trigger was a stored tool
  result, a test file's XML external-entity payloads, and bisected with tiny probes the owner
  approved it is two lines together: an XML declaration and a `DOCTYPE` declaring an external
  `ENTITY ... SYSTEM`. Each on its own, and every other line, streamed; the two together were dropped
  in about a second, five tries of five. So it is a signature filter on the request body in front of
  the provider, and deterministic. Because the content stays in the thread, every later turn sent it
  again and was answered the same way, after a restart too.
- **What the harness did with it.** The openai SDK parses a `stream=True` body as server-sent events
  without looking at the content type, so the JSON gave zero chunks, raised nothing, and was discarded
  unread. The OpenAI-compatible branch returned `ModelResponse(text="")`. D21 catches a stream with
  no usage, but only under `supports_stream_usage`, which this entry has off, as do 12 of the 15
  example entries. D20 stored `{"text": "", "tool_calls": []}`, the turn ended `complete`, and the
  person saw the elapsed time and nothing else. §95's ask covers only a reply with readable reasoning,
  and `_is_empty_assistant_turn` drops the stored turn from later requests, so the thread looked whole.
- **The same answer on every pinned SDK**, over a mock transport: the Responses API (the ChatGPT plan's
  branch) gives zero events and no error; google-genai gives one chunk with no candidate and keeps none
  of the body; anthropic raises a bare `AssertionError` with no message out of `get_final_message`. An
  empty event stream and a `[DONE]`-only one behave as the JSON does.
- **The owner's database.** About 113 empty replies since 11-13. 107 had readable reasoning, the
  model's own, which §95 asks about. Six were bare. Three of those are this refusal, and the other
  three have no XML in their inputs and are unexplained, so a bare empty reply is not treated as a
  refusal.
- **No branch read a provider's in-band refusal either**: OpenAI-compatible `finish_reason:
  content_filter`, anthropic's `stop_reason: refusal`, Google's content finish reasons and a blocked
  prompt's `block_reason`, the Responses API's `content_filter`. A refused reply with nothing in it
  was a silent empty turn too.

### Decisions (NR1-NR6)

| # | Decision |
|---|---|
| **NR1** | **An answer that says it is not an event stream, and delivers nothing, is refused quoting what it said; one that streams under another type still streams** (owner: refuse nothing that was not refused before, on any provider). Where the SDK exposes the response before its first read -- the openai Chat Completions and Responses streams and anthropic's message stream -- a content type other than `text/event-stream` (parameters and case aside) makes `_keep_what_is_read` copy the first 64 KiB of the DECODED body as the SDK reads it, through `response.iter_bytes`, which both SDKs read the body by; the measured body was gzipped. If no chunk or event came of it, `NoReply` names the status and the type and quotes up to 300 characters of the copy, redacted whole by `redact_diagnostic_text` and only then cut, on one line. A missing header copies nothing. The effort resend records nothing on such an answer, because it is not yet a stream that opened (§118, ER2): a server that streams under another type is sent the effort again next turn. The owner first chose to refuse on the header alone, before the SDK read anything; that would have stopped a server that streams real chunks under the wrong type, which the owner's later rule forbids, and buffering such a body whole had no bound |
| **NR2** | **A stream that delivered nothing is refused, in every branch** (owner: all four). No chunk (OpenAI-compatible), no event (ChatGPT, anthropic, in place of the bare `AssertionError`), and on Google no chunk carrying a candidate. Google's rule reads no header: google-genai hands headers over only on a parsed chunk, and the real API's stream header was not measured, so a rule that read it would be a guess every Google call depended on. The header words the message when it says the answer was not a stream, and the message says the SDK kept none of the body. Above D21, so an empty stream is named as empty and not as missing usage |
| **NR3** | **A reply the provider withheld for its content, with no text and no tool call, is the same error, naming the provider's word** (owner: an error, not a nudge). `content_filter` on the OpenAI-compatible wire and in the Responses API's `incomplete_details`, anthropic's `refusal`, Google's content finish reasons (`SAFETY`, `RECITATION`, `BLOCKLIST`, `PROHIBITED_CONTENT`, `SPII` and their image forms) and any prompt `block_reason` but the unspecified one, with its message quoted under NR1's rules. Whitespace is no text. A reply with text or a call in it is kept: what a filter cut short is the person's to read. Each spelling is asked of the pinned SDKs |
| **NR4** | **None of these is retried** (owner; measured deterministic since). `NoReply` is a RuntimeError with no `status_code` and no SDK class in its MRO, so `provider_errors.is_transient` reads it as permanent. The turn fails as any provider error does: both shells print the message, and the failure row (`MessageLog.error`, through `describe`'s 500 characters) keeps it for a reopened thread. That row is a column no request reads, so carrying the thread on with another provider sends it nothing new. The message says what came back and then, in the owner's words, "Something in front of the model sent this, not the model. If what this thread holds caused it, every later turn sends it again and gets the same answer." -- the first sentence only where the answer was not an event stream, and no cause the harness cannot see: the measured body says the gateway's upstream closed the connection, which a filter and a crash both look like |
| **NR5** | **A BARE empty reply is asked about once, sharing §95's one ask per run** (owner). Bare: the stream delivered something, and it held no text, no readable reasoning and no tool call, by `core.replay.is_empty_reply`. The harness row (`empty_reply`, `mid_turn`) and the two end notices are the owner's words; a second empty reply of either kind, or one on the last step, ends the turn `complete`. Below D20, the budget stop and §104's ceiling stop, exactly as §95's is. **RO1 amended:** a step whose record holds only `redacted_thinking` or a signature completed in silence under RO1, and is a bare empty reply now, asked about in these words rather than §95's |
| **NR6** | **Stored as D20 stores it, with no marker, and drawn from its shape** (owner). Replay draws a bare empty assistant row as the system line `[empty reply: no text, no reasoning and no tool call]`, so the rows stored before this batch are drawn too. Both shells draw the same line live, before the ask or the end notice, in the order replay draws the rows (RO5); the CLI prints no `Agent:` line for a reply of whitespace. The research retry's account of an empty reply names this kind |

NR1-NR6 are the owner's answers to six questions put before anything was built, each with the
recommended option chosen, and to a seventh, on the error's wording, put once the gateway's body was
measured: the recommended wording, with the rule that the fix must not cause a refusal on a provider
where none would have happened. That rule is what NR1 now is, and it is why a test carries a thread
from a failed provider to each of the others. The wording in NR4, NR5 and NR6 is the owner's. The 300
characters and 64 KiB were stated in the question and accepted.

### What §126 deliberately does not change

- **D20 and D21.** Every reply that arrives is still stored before any branch, and D21 still raises
  for a stream that delivered something without its usage.
- **§95's ask, its words and RO7's hint.** A reasoning-only reply is asked about as before; the two
  kinds share the one ask rather than each having one.
- **`_is_empty_assistant_turn`.** A stored empty turn is still dropped from what is sent.
- **The owner's stuck thread.** The refused tool result is still in it, so its next turn is refused
  again, now with the gateway's words on screen. Unsticking it is out of scope.

### Built (batch 301)

- **`core/client.py`**: `NoReply`, `_keep_what_is_read`, `_no_reply`, `_nothing_streamed`,
  `_withheld` and their helpers, called in all four branches, and `_says_not_a_stream` in
  `_resend_without_effort`.
- **`core/loop.py`**: `_empty_reply`, `_empty_reply_reply` and the constants, beside §95's at the
  no-tool-calls branch. **`core/replay.py`**: `is_empty_reply`, `EMPTY_REPLY_LINE`, and the replay of
  a bare row.
- **`main.py`**: `_LiveTurn._notice` draws the line and the ask. **`tui/app.py`**: `_render_notice`
  does the same. **`core/reasoning/json_retry.py`**: `_why_empty` names the bare kind.
- **`tests/test_empty_reply_refusal.py`** (new, 88 tests), four pins in `tests/test_sdk_conformance.py`,
  and the doubles in five older files that relied on an empty stream or an empty final reply.

A mutation pass made 45 mutations, one per claim, against a green control, and all 45 are killed.
One survived its first run: a 64 KiB bound on the copy, which 4096-byte test pieces filled exactly
whether or not the last one was cut, so the test now reads 5000-byte pieces. The row that refuses on
the header alone -- the owner's rule broken -- was run against the test written for it and killed
there. Against `main`, with names alone added so the new file imports, 56 of its 88 tests fail; the 32
that pass are controls, among them every stream that worked before and the request sent to another
provider after a failure, which carried none of it on `main` either.

### Gap register (§126)

- **The harness cannot tell a filter from a crash.** The measured body says the gateway's upstream
  closed the connection; that it was a filter is known from the bisection, not from anything the
  answer says. The message quotes it and names no cause.
- **A server that streams under another content type pays a refusal each turn** if its model refuses
  the reasoning effort: NR1's resend records nothing on such an answer, so the effort is sent again.
- **The other three bare replies in the owner's database are unexplained.** NR5 asks about the next
  one; whether the ask recovers it is not measured.
- **Google's real stream header was not measured**, which is why NR2 reads candidates there. A Google
  answer that is not a stream is caught only when it carries no candidate.
- **A body the SDK already read cannot be quoted.** An event stream that ended before its first chunk
  is named, with its status and type, and nothing of what it held.
- **The usage a refused call reported is not counted**, as a failed call's never was. An in-band
  refusal can bill its prompt.
- **A reply withheld after text or a call is not flagged.** It is kept as it arrived, with no word
  that a filter cut it.
- **The provider names nothing here**, and none is configured: a gateway that refuses by another
  shape -- an HTML page, a 200 event stream carrying a sentence -- is caught by NR1 or NR2 and quoted
  as far as its SDK allows.

---

## §125. Providers edited in the TUI

**Asked by the owner (2026-11-29) and built in batch 299,** in the same message as §124: users
"should be able to modify their existing entires, create new ones, modify the api parameters (such
as echoes reasoning, etc)", from a slash command that offers both, "preferably without needing to
restart". Modifying an entry means deleting it whole or changing its parameters. Creating one means
naming it and giving its base URL, with the key and the parameters optional.

### What it replaces (§124, batch 298)

Since §124 the entries live in an encrypted SQLite store, so the edit a user used to make by hand in
`providers.json` has no file to make it in. `/connect <name>` replaced a key and
`/connect custom <NAME> <url>` added an OpenAI-compatible entry. Nothing changed a URL or a flag
(`supports_stream_usage`, `echoes_reasoning`, `accepts_images`), and nothing removed an entry:
`/disconnect` blanks the key and keeps the rest, on purpose, for a later `/connect`.

### Decisions (PE1-PE7)

| # | Decision |
|---|---|
| **PE1** | **`/providers` opens a picker of every configured provider and a "New provider" row** (owner: a new `/providers`, with `/connect` and `/disconnect` kept). Each row names the provider, its base URL ("its own SDK" for the three native ones) and whether a key is held -- never the key. The ChatGPT plan's row says it signs in, since it holds no key by design. A store that is not open this session still lists its rows, from `has_key` (§124, KS5). |
| **PE2** | **One form per provider, asking only what does something for it.** A base URL on an OpenAI-compatible entry; the key, masked; and the three flags, with `echoes_reasoning` on OpenAI-compatible entries only, because that is the only wire it is read on. ANTHROPIC, GOOGLE and CHATGPT are routed by name (`core/client.py`), so `is_v1_compatible` is never a box: the form shows it by what it asks. A new provider is an OpenAI-compatible entry, made from a name, a base URL and, optionally, a key and the flags. |
| **PE3** | **A save writes the entry whole where entries are kept, and the next request uses it.** `credentials.update_provider` writes the store or the named file, as every other write does since §124. An empty key field KEEPS the stored key, so changing one flag cannot also lose the key; a "Remove the stored key" box removes it, and wins over a typed key. A field the form does not show stays as it was. The cached client is forgotten (`forget_client`), so no restart is needed. The transcript says what changed, and never a key. |
| **PE4** | **Delete removes the whole entry, after a yes.** The confirmation says the key still works anywhere else it was copied. The provider this session is using is refused, naming `/model`, because its next request would fail with "unknown provider". Deleting CHATGPT's entry leaves the plan's sign-in, and says `/disconnect chatgpt` signs out. |
| **PE5** | **Refused where there is nothing to edit, or while something is running.** A shared hosted session writes no key (HD5), so it refuses the command and names `/connect`. A running turn or a background session holding the shell refuses it as other commands are refused (`refuse_if_occupied`). It takes no arguments. TUI only: the CLI says so, for `/connect`'s reason -- the editor is a form. |
| **PE6** | **A session-only provider is listed and not edited** (HD5). Its key is in this process's memory only, and a form that saved it would write it to disk. Choosing it says so and names `/disconnect`. |
| **PE7** | **A refusal keeps the form open with the reason under it.** A new name answers to `custom_preset`'s rules -- letters, digits, `_`, `.` and `-`, not a native name -- and must not be configured already. A URL, new or edited, answers to `check_endpoint_url`: https, or plain http on a loopback host only, the rule `/connect custom` applies. A key answers to `clean_key`: no whitespace inside it. Everything typed stays in the form. |

PE1 is the owner's choice (batch 298's questions). PE2-PE7 follow from the request, from §124, and
from what `/connect` and `/disconnect` already refuse.

### What §125 deliberately does not change

- **`/connect` and `/disconnect`.** They keep their flows, their messages and what they write.
- **The entry's fields.** The form edits the fields README's "Provider entries" table lists, under
  the same names. It adds none.
- **A named `providers.json`.** It is still read and written the way §124 left it: atomically, 0600
  on POSIX. A save rewrites the file, as `save_credentials` does.
- **The session's model.** A save never switches provider; `/model` does.

### Built (batch 299)

- **`tui/screens.py`**: `ProviderPickerScreen`, `ProviderFormScreen`, `NEW_PROVIDER` and
  `PROVIDER_FLAGS`. The form's validation is a callback, so the rules stay beside the writes they
  protect.
- **`tui/app.py`**: `_cmd_providers` and its helpers, bound as `providers`. `_validate_new_provider`,
  `_validate_provider_edit` and `_key_refusal` are PE7.
- **`credentials.py`**: `update_provider`, `delete_provider` and `session_provider_names`.
- **`core/connect.py`**: `NATIVE_PROVIDERS` is public, and `check_endpoint_url` is taken out of
  `custom_preset` so an edited URL answers to the rule it was added under.
- **`core/commands.py`**: the catalog entry, absent from the CLI.
- **`tui/app.tcss`**: the two screens' rules, with the form's fields in a bounded `ScrollBox`.
- **`tests/test_providers_command.py`** (new), and the screens' rows in `tests/test_tui.py`'s modal
  tables.

### Gap register (§125)

- **A locked store cannot be unlocked from the TUI.** A passphrase store nobody unlocked at launch
  lists its providers and refuses a save, saying why (KS5). Relaunching unlocks it.
- **A save on the file route can lose a hand edit made between the picker opening and the save**,
  as `save_credentials` always could. Nothing locks the file across the two.
- **A field the form does not show cannot be removed from it.** It is kept as it was. Deleting the
  entry and making it again is the way.
- **The typed key lives in the masked field until the form closes**, as `SecretScreen`'s does, and
  is not zeroed afterwards.

---

## §124. Provider keys in an encrypted store

**Asked by the owner (2026-11-29) and built in batch 298.** The request was to migrate API key
storage from `providers.json` to an encrypted database, which was the open item §49's gap register
recorded and the researcher-feedback proposal LC4 described. The in-harness editor that came with
the same request (`/providers`) is §125, built on this store.

### What it replaces (main `ad3af6b`, 0.3.32)

Every provider key sat in the clear in `providers.json`. That file was cwd-relative by default, and
the launchers pointed `AGENT_PROVIDERS_FILE` at `~/.config/venastine/providers.json` when the launch
folder had none. It was written 0600 on POSIX; on Windows the mode bits do nothing and the profile
folder's ACL was the protection. Since §123 the launch folder is also the workspace, which puts a
`providers.json` there inside it: `read` could serve the keys once it was turned on, and only the
container's read-only mount stood in the way of a sandboxed command.

**Measured before it was built** (batch 298):

| machine | measured |
|---|---|
| this Windows 11 box | `keyring` 25.7.0 picks `WinVaultKeyring` (Credential Manager) at priority 5. The chainer and `fail` backends are the only others it has |
| this project's WSL Ubuntu | `keyring` picks the Secret Service at priority 5, because GNOME Keyring is activatable on the session bus. **`get_password` was still blocked when killed at 20 s**, and so was opening the default collection. Nothing on the screen asks to unlock it |

### Decisions (KS1-KS7)

| # | Decision |
|---|---|
| **KS1** | **The data key is kept in the OS keystore, else wrapped under a passphrase** (owner: OS keystore, passphrase fallback). Through the `keyring` package, a store keeps its random 256-bit data key in Windows Credential Manager, the macOS Keychain or a Linux Secret Service. Nothing asks, and an unattended run starts. A backend from `keyrings.alt`, keyring's `fail` and `null` backends, an empty chainer and a priority of zero or less all count as no keystore. With none, the data key is wrapped with AES-256-GCM under a key that scrypt derives from a passphrase, with §49's measured parameters and floor. An edited parameter derives another key and fails the wrap's tag, and a wrap copied from another store is refused by this store's check blob, so the wrap carries no associated data. (A first version bound both into it, and the mutation pass showed neither binding could ever decide an outcome.) Which way a store unlocks is decided when it is made and recorded in it. This is the trade §49 rejected for `/secrets` in batch 103: any process running as the user can ask the keystore to decrypt. The owner took it the other way here, for the unattended run. |
| **KS2** | **One SQLite file per user, `~/.config/venastine/providers.db`; only the key is sealed** (owner: one per user). Each provider is a row. Its key is sealed with AES-256-GCM, with the store's id and the provider's NAME as associated data, so a key moved onto another row fails its tag. The URL and the flags are plain JSON on the same row. They are no secret, and keeping them readable lets a launch list providers and say which have no key without unlocking anything. A check blob confirms a data key before any row is read. The file is created 0600 before SQLite writes to it. |
| **KS3** | **Unnamed, entries live in the store; `AGENT_PROVIDERS_FILE` names a plaintext file, as before.** `credentials.LLM_PROVIDERS_FILE` is None unless the variable names a file (an empty value is unnamed). Every reader asks `using_store()`. A named file is read and written exactly as it was, which is the route for the hosted supervisor's per-session file, for CI, and for a run that must start where no keystore answers and nobody can type. |
| **KS4** | **A launch imports an old `providers.json`, reads it back, and deletes it** (owner: import, then delete). The files are the launch folder's and the shared one in `~/.config/venastine`, each once. An entry the store lacks is added, and one where the file only lacks the store's key is passed over. A key the store lacks is taken. An entry whose key or fields differ from what the store already holds keeps the whole file, named on the launch line, so no key is deleted unread. The file goes only when every entry reads back as the file had it. A `chatgpt_auth.json` beside it moves beside the store, since `core/chatgpt_auth.auth_path` follows the entries. |
| **KS5** | **A store that cannot open leaves the launch going, and says why.** `credentials.prepare_store` runs in `main()` before either shell, because a passphrase is asked on the terminal the TUI is about to take. It asks up to three times. A new passphrase is asked twice and must be at least 8 characters. Locked, the providers are still listed. A provider whose key is in the store is said to be locked rather than missing, and the line names `AGENT_PROVIDERS_FILE` as the way to run without the store. The data commands (`--memories`, `--forget`, `--secrets`) neither open it nor prompt. |
| **KS6** | **Every keystore call has a 5 s deadline** (from the WSL measurement). It runs on a daemon thread and is abandoned when the deadline passes. A store not yet made then falls back to the passphrase; one already keyed in the keystore says it cannot be opened this session. |
| **KS7** | **The launchers no longer name the shared file.** `bin/venastine.mjs` and `bin/venastine.py` used to set `AGENT_PROVIDERS_FILE` to the shared `providers.json`, which would now mean "keep the keys in plaintext". The harness imports that file itself (KS4). `--venastine-doctor` names the store, or the file the variable names. |

All of KS1-KS4 are the owner's choices (batch 298). KS5-KS7 follow from them and from the
measurements.

### What §124 deliberately does not change

- **The entry's shape.** The same fields, read by the same names. `/connect` and `/disconnect` write
  through `save_credentials` and `forget_key` as before, and a replaced key keeps every other field.
- **A shared hosted session's keys (HD5).** They are still in process memory only, laid over
  whatever the store or file holds, and never written.
- **`.env`.** Tool keys and the OpenAlex key are not provider keys and were not asked about.
- **§49's `/secrets`.** It is a separate store with its own passphrase. The two are not merged.
- **Hot reload.** Flags are read per call, and a write forgets the cached client, as before.

### Built (batch 298)

- **`provider_store.py`** (new root module): `create`, `open_store`, `entries`, `put` and `delete`.
  It holds the keystore adapter with its deadline (`os_keystore`, `usable_backend`, `_with_deadline`)
  and the KDF. `keystore_factory` is the seam the suite replaces.
- **`credentials.py`**: `using_store`, `storage_path`, `location`, `source_exists`, `prepare_store`,
  `legacy_files` and `migrate_legacy`, plus a store route in `save_credentials`, `forget_key` and
  `_load_file_data`. The messages name the store.
- **`main.py`**: `prepare_store` before either shell, its lines on `startup_notices`, and
  `_store_passphrase_ask`.
- **`core/client.py`, `core/chatgpt_auth.py`, `core/provider_errors.py`,
  `security/protected_paths.py`, `tui/app.py`**: they ask `credentials` where the entries are
  instead of taking `LLM_PROVIDERS_FILE` for a path.
- **`bin/venastine.mjs`, `bin/venastine.py`**: KS7.
- **`requirements.txt`**: `keyring==25.7.0`. `package.json` ships `provider_store.py`.
- **`tests/conftest.py`**: `isolate_provider_store` gives every test a store path of its own and a
  keystore in memory, with nothing to import.

### Gap register (§124)

- **The keystore decrypts for any process running as the user**, the agent's host-fallback shell
  included (KS1's stated trade). The container cannot reach it.
- **A store keyed in the keystore cannot be opened where that keystore cannot be reached**: an SSH
  session into the same Linux box, a container, the WSL hang above. The launch says so. The way out
  is to delete `providers.db` and connect again, or to name a plaintext file.
- **There is no variable to pass the passphrase.** It would sit in an environment the agent's
  host-fallback shell inherits. An unattended run on a machine with no keystore names a plaintext
  file instead.
- **The data key stays in process memory for the session**, as a plain `bytes`. It is not zeroed
  the way §49's `Secret` is.
- **The macOS Keychain is not measured here**: there is no Mac. It is keyring's own backend.
- **A clone's `providers.json` is imported and deleted** at the first unnamed launch from it.
  Someone who keeps keys there for scripts names it with `AGENT_PROVIDERS_FILE`.
- **The store's passphrase and `/secrets`' passphrase are two passphrases** on a machine with no
  keystore.

---

## §123. The launch folder is the workspace

**Asked by the owner (2026-11-29) and built in batch 297.** The owner asked for `workspace_dir` to
default to `.` instead of `./workspace`, "because a lot of the time existing projects are not
structured around the same project structure this harness builds by default". During the batch they
asked for a first-launch line saying `.` is the default and a subfolder is recommended, because it
gives the agent less room to do harm. They also asked for a config key that makes `.git` writable on
purpose, read-only by default.

### What changes with the default (main `ad3af6b`, 0.3.32)

The workspace is two boundaries at once. The file tools auto-approve a write inside it, and the
sandbox mounts it read-write, where a contained command with no network runs without asking. Under
`./workspace` that was a folder made for the agent wherever the harness was launched. Under `.` it
is the launch folder itself, and three things that were out of reach come into it:

| launched from | the workspace was | now |
|---|---|---|
| a project | `<project>/workspace`, empty until the agent wrote there | the project, its `.git` included |
| the home folder | `~/workspace` | the whole home folder: `~/.ssh`, the shell's start-up files, every other project |
| the harness's own clone | `<harness>/workspace`, exempt | the install tree, which `check_workspace` refuses |

**The `.git` design was measured before it was decided** (batch 297). This ran in WSL, inside
`unshare -Urm`, on a real repository, with bind mounts shaped like the sandbox's:

| arrangement | measured |
|---|---|
| `.git/hooks` and `.git/config` mounted read-only | a write into either was refused, and so was a rename of either. But **`.git` itself, their parent, could be renamed away**, and a new one built in its place |
| `.git` made a mount point of its own, hooks and config read-only inside it | the rename was refused. A commit and a new branch still worked, and `git config` could not write |
| the same, with a `.git/commondir` written by the command, naming a directory of its own | **git ran that directory's `pre-commit` hook** on the next commit |

A name that does not exist cannot be mounted over without changing what git does when it finds it.
So while `.git` stays writable, nothing a mount can do stops the commondir redirect. The owner had
first chosen read-only hooks and config. After the measurement they chose a read-only `.git` instead.

### Decisions (WD1-WD5)

| # | Decision |
|---|---|
| **WD1** | **`workspace_dir` ships as `.`**, the launch folder (owner). An install whose `config.yaml` still has the shipped `./workspace` moves with the default at its next update (owner: move as well), because the update merge re-applies deviations from what was shipped, and an unchanged key is not one. The project path is unchanged: with nothing naming the workspace as the project it was already the launch folder, so the two now coincide. `./output` lands inside the workspace instead of beside it. |
| **WD2** | **A workspace that is the home folder, contains it, or is a filesystem or drive root is refused** (owner: refuse home and drive roots), however it was named: the default, `workspace_dir` or `AGENT_WORKSPACE`. `protected_paths.too_broad` answers it inside `check_workspace`, before the install-tree check, so launch stops with exit 2 before anything is created. A folder inside the home folder is where projects live, and is fine. A home folder that is itself a root (`HOME=/`, as some containers run) answers nothing: by `_relation`'s comparison a root contains nothing, and the root check refuses the one workspace that is it. This amends `protected_paths`' two-class note, which kept a `$HOME` workspace usable so that a log file in `$HOME` could not refuse it: the log file still refuses nothing, and the home folder is now refused for a reason of its own. |
| **WD3** | **The workspace's `.git` is read but never written** (owner, after the measurement above). The file tools refuse `write` and `edit` for any path with a `.git` segment, case-folded, before approval and again in the handlers. `read` is unaffected. The shell asks for any command whose tokens name `.git`, whatever WD5 says, because the shell cannot tell a read from a write in a command's text, and on the host fallback `rm -rf .git` is the whole history. The container mounts the workspace's own `.git` read-only, as a mount point of its own: a directory, or the file a worktree or submodule has there. A symlinked `.git`, one whose real path leaves the workspace, and a missing one are not mounted. `.gitignore`, `.github` and `.gitattributes` are names of their own. |
| **WD4** | **The first launch on the launch-folder default says so, once per user** (owner). It says the folder the workspace is, that the agent can change files anywhere in it without asking once the file tools or the shell are on, and that a subfolder made for the agent, such as `./workspace`, is recommended because it keeps that reach smaller. It goes on `startup_notices`, the channel the user-tier `mcp.json` line already uses, so the TUI writes it into the transcript and the CLI prints it. It is recorded in `~/.config/venastine/notices.json` when shown. A workspace named by `AGENT_WORKSPACE`, or a `workspace_dir` that is not the launch folder, says nothing. |
| **WD5** | **`allow_git_writes: false` turns WD3 off on purpose** (owner). It is part of the frozen posture beside `allow_wsl_backend` and `allow_ssh_backend`, an authority key that `/config` confirms with the effect stated, and a `git writable` entry on the startup banner and the TUI badge while it is on. On, the container mounts `.git` read-write and the file tools may write it. |

### What §123 deliberately does not change

- **The project.** `WORKSPACE_DIR_EXPLICIT` still reads the PRESENCE of `AGENT_WORKSPACE` or
  `workspace_is_project`, never the value. That rule is now argued from anyone's choice of a
  subfolder rather than from the shipped one.
- **`.venastine/`.** It is still the hard deny for all three file tools, and WD5 does not lift it.
  The read-only bind `_venastine_readonly_mount` makes is now live in the default layout, where it
  was dormant: a project's `.venastine/` sits inside the workspace by default.
- **Working on the harness itself** is still `AGENT_WORKSPACE=./workspace`, the one exempt folder.
  The refusal says so.
- **The WSL and SSH backends.** They mount nothing, so WD3's mount does not reach them. The file
  tools' refusal and the shell's ask do.

### Built (batch 297)

- **`config.yaml`**: `workspace_dir: .` and `allow_git_writes: false`, each with the reason beside it.
  `config_schema.py` gains the field, and it joins `HARNESS_AUTHORITY_KEYS`. `config_edit.py` gives
  its confirmation a sentence.
- **`security/protected_paths.py`**: `too_broad` in `check_workspace`. Every refusal names the default
  as the folder you launch from. `WRITE_PROTECTED_SEGMENTS`, `write_protected_segment` and
  `git_readonly_mounts` are new.
- **`security/posture.py`**: `allow_git_writes`, read once at bind, and its `unsafe_reasons` entry.
- **`security/sandbox.py`**: `_docker_argv` adds the `.git` mount unless the posture allows writes.
- **`tools/builtin/file_ops.py`**: `_protected_path_error(..., writing=)`, set by `write` and `edit`.
  `_git_write_error` reads the posture.
- **`tools/builtin/shell.py`**: the token check asks for `.git` as it does for `.venastine`.
- **`core/launch_notices.py`** (new), and `main.py` puts its line on `startup_notices`.
- **`bin/venastine.mjs`**: `--venastine-doctor` names the launch folder as the workspace.

### Gap register (§123)

- **Only the workspace's top `.git` is mounted.** A repository nested deeper, such as a vendored
  checkout with its own `.git` directory, is protected from the file tools, whose rule is by segment,
  but not in the container. Finding every one would walk the whole tree at each command.
- **A `.git` that does not exist at launch is not protected in the container.** A sandboxed
  `git init` makes one the agent can write, hooks included. It only matters if someone later uses
  that repository on the host.
- **Other things a project runs on the host are still writable**: `Makefile`, `package.json` scripts,
  `.envrc`, an editor's task file. Git is singled out because it runs hooks with no command naming
  them. The rest run when the user runs them, which is what the recommended subfolder is for.
- **The hub `AGENTS.md` is now inside the default workspace.** §44 put it in D17's trust hash but
  outside the `.venastine/` bind, so a sandboxed command can rewrite it. The next launch's trust
  check then sees the change and asks again. `_venastine_readonly_mount`'s docstring recorded this
  as dormant, and the default makes it live.
- **WSL and SSH mount nothing**, so a command there can write `.git` once approved. Neither backend is
  a sandbox, and both are opt-in and on the badge.
- **The notice is once per user, not once per folder.** A second project launched later gets no
  line, because the sentence is about the default, not about the folder.

---

## §122. Two at once: compaction checkpoints, first launches and releases

**Found by the same outside review (2026-11-27), checked against main by the owner's request,
decided with the owner and built in batch 295.** The review's last three findings are in three
places with one shape: two of something at once, and nothing that made the second wait for the
first or see what it had done. The places are the compaction checkpoint's guard (§21, AC1), the npm
launcher's first-run build (batch 35, §93) and the release a merge gets (§91, A86-A90). All three
were present, and the launcher's reached further than reported.

### What the code did (main `04089d8`, 0.3.31; unchanged through batch 294)

Measured on the branch:

| case | measured |
|---|---|
| two writers saving a checkpoint for one thread on a real database, the one proposing the earlier row held just after its `advances()` check | the earlier watermark became the live checkpoint 5 times in 5, so the thread un-compacted back to it |
| two first launches of the npm launcher, the second started once the first's venv had a python, both installing with pip | both finished, sharing the folder |
| the same, with the second launch's install failing (a pip constraint it cannot meet) | 3 of 3: the second's cleanup removed the folder under the first, whose harness then could not import its package. The folder was left stamped as ready with no packages and no `pyvenv.cfg`, so every later launch would have started a broken runtime |
| two pull requests merged before the first one's release run checks `main` out, the second labelled `release:major` | the first's run released the tip, the second merge included, as the patch 0.3.9; the second's run found the tip tagged and skipped |

Each check read a state that a second actor could change before the write it guarded:
- `save_checkpoint` read the watermark in sessions of its own, with no lock held, and inserted in
  another. A writer that had passed the check could insert after a later watermark landed, and
  `latest_checkpoint` resolves by timestamp, so its older row became the live one.
- The launcher checked the stamp, asked for consent and built the runtime in the one folder keyed by
  version and requirements, with nothing between two launches. A failed install removes that folder
  so the next launch starts clean, and it removed the other launch's work with it.
- `release.yml` lets merges in quick succession share a release, and each run works from `main`'s tip
  as it finds it. The planner read only its own pull request's labels, and a tip already tagged is
  skipped whatever the labels. GitHub also cancels a pending run when a newer one queues behind it,
  so that merge's labels were never read by any run.

### Decisions (CK1, FL1, RC1)

| # | Decision |
|---|---|
| **CK1** | **The write lock is taken before the check** (owner: one transaction). `save_checkpoint` opens its session with `BEGIN IMMEDIATE`, so SQLite's write lock is held before the current watermark is read. The check and the insert are then one step for every process and thread sharing `app.db`. A second writer waits for the lock within the 5 s busy timeout `database.py` sets, and is checked against what the first one wrote: refused if it no longer advances, written if it does. The reads keep sessions of their own. That is safe while the lock is held, because no other writer can commit until the transaction ends. A refusal ends the transaction by closing the session, whose connection the pool rolls back. |
| **FL1** | **A second launch waits for the first** (owner: wait for the first). Every build of a runtime folder, and every removal of one, holds `<folder>.lock`. That covers the install, its failure cleanup, the uv fallback's fresh venv and `--venastine-reinstall`. The lock is made by exclusive creation beside the folder, not in it, and holds the launch's pid and host name. A second launch says it is waiting and names the lock file. Once the lock is free it reads the stamp again: it uses the runtime the first one built, or asks its own consent if the first one gave up. A lock naming a process on this machine that is no longer running, or one nobody could read for ten seconds, is taken over. One written on another machine (a shared home) is only ever waited for. The lock goes with the launch however it ends, including through `fail()`, which exits the process. A launch never removes a lock that is no longer its own. |
| **RC1** | **A release covers every merge since the newest release tag, and every one's labels count** (owner: every merge it covers). The planner lists `main`'s first-parent commits after the newest release tag `main` holds. The triggering pull request's labels are the event's, as it had them when it closed, and they count only while its merge commit is in that list. Every other commit there is looked up on GitHub's API (`commits/{sha}/pulls`, through `gh`), keeping only a pull request that merged that commit into `main`. The largest part any of them asks for is released, and the release is skipped only when every one asks to skip. An unknown label or two parts on any one of them refuses, naming that pull request, and so does a lookup that fails; either way nothing is pushed. `release.yml` hands the planner `PR_NUMBER`, `PR_MERGE_SHA` and `GH_TOKEN` through `env:`, and the job gains `pull-requests: read`. This amends A87: the part asked for is now the largest across the pull requests one release covers. It is also what makes A86's "a tip that already carries a release tag is not released again" right when a release covers several merges. |

All three are the owner's choices (batch 295).

### What §122 deliberately does not change

- **What a checkpoint guards, and when compaction runs.** The check is the same check; only when it
  reads has moved. `save_thread_summary` still has no guard, for the reason its docstring gives.
- **Consent (D17, D31).** A launch still asks before it installs. A launch that waited asks only if
  it then installs.
- **A runtime in use.** The lock covers building and removing a runtime, not running one.
  `--venastine-reinstall` still removes a runtime a running harness was started from, as it always
  has. It now does so only once no other launch is building it.
- **One release at a time, and runs sharing a release.** The concurrency group is unchanged.
- **The deploy key, the arming and the prepublish check (A88, A89).** The new token reads pull
  requests and writes nothing.

### Built (batch 295)

- **`storage.py`**: `save_checkpoint` runs its check and its insert in one session, opened with
  `BEGIN IMMEDIATE`.
- **`bin/venastine.mjs`**:
  - `withRuntimeLock` and its helpers (`lockHolder`, `running`, `lockIsStale`, `releaseLock`);
  - `ensureRuntime` takes the lock and reads the stamp again before `buildRuntime`;
  - `--venastine-reinstall` removes the folder holding the lock.
- **`scripts/release_after_merge.py`**:
  - `decide` takes `covered`, every pull request the release would cover;
  - `unreleased_commits`, `merged_as` and `covered_pull_requests` build it;
  - `plan` reads `PR_NUMBER` and `PR_MERGE_SHA`, and without the merge commit it plans from
    `PR_LABELS` alone, as before.
- **`.github/workflows/release.yml`**: the plan step's three new variables and the job's
  `pull-requests: read`. The owner pushes this file, because the token this work is pushed with
  cannot push workflow files.

Tests:
- `tests/test_storage_e2e.py` (3), on real SQLite:
  - a writer held just after its `advances()` check, a call the code before §122 makes too, cannot
    undo a later watermark;
  - a real second process that writes first and keeps its transaction open is waited for;
  - a refusal lets go of the write lock.
- `tests/test_installers.py` (10), with real launches building with pip from an offline wheel, so
  they run on Windows too:
  - a second first launch, started once the first's venv has a python and given an install that
    would fail, waits and uses the runtime the first one built;
  - a lock held by a running launch, by another machine or unreadable but new is waited for, by a
    first launch and by a reinstall that removes nothing until it is free;
  - a lock whose process has exited, or unreadable for a minute, is taken over;
  - the lock is gone after a refusal and after a failed install;
  - a lock that is no longer the launch's own is left alone.
- `tests/test_release_after_merge.py` (15, and one existing assertion changed):
  - the part across covered pull requests: the largest wins, a skip holds back only itself, all
    skipping skips, an unclear label refuses naming its pull request, nothing covered skips, and a
    clean version never released keeps its exception;
  - through the command line in a real repository, with GitHub's API answered at the
    `subprocess.run` the planner already calls:
    - the first merge's run releases the part the second asked for;
    - a cancelled run's merge is covered by the next;
    - a merge an earlier release covered is not counted again;
    - a release tag on another branch does not widen the merges covered;
    - only the other merges since the newest tag are looked up;
    - a pull request that did not merge that commit is not counted;
    - a failed lookup refuses and releases nothing;
    - a malformed repository name is refused;
  - `release.yml` hands the plan the merge and the token, and the job reads pull requests.

Against the code before §122, 22 of the 28 new tests fail: 16 on assertions, and 6 because `decide`
there takes no `covered`. The changed assertion fails there too. The six that pass there are
controls:
- a refusal letting go of the write lock;
- the lock gone after a refusal and after a failed install;
- a lock that is no longer the launch's own left alone;
- a pull request that did not merge that commit not counted;
- a release tag on another branch not widening the merges covered.

The mutation result is in `DEVLOG.md`.

### Gap register (§122)

- **Taking over an abandoned lock is two steps.** Two launches that find the same abandoned lock at
  the same instant can both take it: a removal and a creation are separate calls. It needs a crashed
  launch and two more starting together.
- **A reused pid** makes an abandoned lock look held. The waiting line names the file to remove.
- **A busy timeout spent.** A second checkpoint writer that waits more than 5 s for the lock, behind
  another process's long write, fails with "database is locked", as any write here would.
- **Labels read at run time.** A covered merge's labels are read when the release runs, so a label
  edited after that merge counts as edited. The triggering pull request's are the event's.
- **Without `PR_MERGE_SHA`** the planner plans from the triggering pull request alone, as before. The
  workflow test pins that `release.yml` passes it.

---

## §121. The session sidebar shows the newest state, and a failed start is kept like any finished session

**Found by the same outside review (2026-11-27), checked against main by the owner's request,
decided with the owner and built in batch 294.** Two of the review's findings were about the session
manager's table and the sidebar it feeds (§49, SS14 as amended in batch 258). A finished session
could stay on the sidebar as running, and a start whose backend raised left a row that was never
pruned. Both were present, and the first reached further than reported: it hit background subagents
far more often than shells.

### What the code did (main `04089d8`, 0.3.31; unchanged through batch 293)

Measured on the branch:

| case | measured |
|---|---|
| a shell start whose process had already exited, with the window after `Thread.start` widened by 50 ms | 5 of 20 starts left the sidebar's last set showing the session running while the manager had it exited. Unwidened, 0 of 500 |
| a background subagent whose run returns at once | 200 of 200 left it running on the sidebar; one whose run raised at once, 2 of 200 |
| a background subagent that reports its thread at once and then works | 300 of 300 left its posted row without the child's thread while it ran. A click on the row reads the manager again, so it still opened the child |
| a message posted on Textual's own thread just after another thread posted one | handled first, 3 of 3 (Textual 8.2.8) |
| thirty starts whose backend raised | thirty rows kept, and `shell_sessions` listed all thirty, until an ordinary finish pruned back to twenty |

Every change to the session table takes its snapshot under the manager's lock and posts it after
letting go, so two threads that change things one after the other can post in the other order.
`start` took its "running" snapshot, started the supervisor thread and then posted. A new thread can
run for up to a GIL quantum before the thread that started it resumes, so a session that ended in
that time posted "exited" first, and the late "running" landed on top. `start_subagent` does the
same with two threads, and a child that names its thread at once posts before the start does. The
sidebar replaces itself with the last set it was handed, so the stale row stayed until something
else moved, with the sidebar's spinner turning for it. Separately, `start`'s failure path set
FAILED and never pruned: only `_finish` called `_prune_locked`.

### Decisions (SN1, SN2)

| # | Decision |
|---|---|
| **SN1** | **The newest state wins** (owner: newest state wins). Every snapshot the manager takes is numbered, under its lock and in the same hold as the change it reports, from one counter for every manager, so a number is never reused. `_post` hands the sets to the sink one at a time, under a lock of its own held across the call, and drops a set older than one already handed over, since the newer one shows everything it would have. `rows()` is numbered too. The sink is handed a `SessionRows`, a list with a `generation`, so a sink written for a list reads it unchanged. The TUI compares the numbers again where it draws (`refresh_session_panel`), because its own queue does not keep the order it was handed them in: a message posted on the UI thread is handled before one another thread posted first, and `note_user_input` posts from the UI thread. The panel's seed at mount is numbered, so a set taken before it and handled after it is not drawn over it. An older set changes nothing else either: not the session view, its poll or the bindings. A set with no number is drawn, as every set was before. |
| **SN2** | **A failed start is kept like any finished session** (owner: like any finished session). `start`'s failure path prunes, as `_finish` does, so a failed start counts within the `_FINISHED_KEPT` (20) most recent finished sessions, the oldest going first whichever way each ended. Running sessions are never pruned. The sidebar still marks a failed start failed (SS14), and `shell_sessions` lists it while it is kept. |

Both are the owner's choices (batch 294).

### What §121 deliberately does not change

- **How many finished sessions are kept.** Still `_FINISHED_KEPT`, 20, a constant, with the sidebar
  showing five of them (SS14 as amended).
- **What is posted, and when.** The same changes post the same rows at the same moments. A set is
  only ever dropped, never held back or merged with another.
- **`wake_ready`.** It is not ordered. It says a thread has results waiting, and the TUI's does
  nothing with it.
- **The sink's other terms.** It is still called outside the manager's lock, and a raise inside it
  is still contained.
- **The click on a row.** It already read the manager at the moment of the click.

### Built (batch 294)

- **`core/shell_sessions.py`**:
  - `SessionRows`, a list with a `generation`, and `_GENERATIONS`, the one counter;
  - `_snapshot_locked` replaces `_rows_locked` and is the only way rows are built, so nothing can
    post a set without a number;
  - `rows()` is numbered;
  - `_post` hands sets over one at a time under `_post_lock`, which is reentrant, and drops an older
    one;
  - `start`'s failure path prunes;
  - the `SessionActivity` docstring says what a sink must now do: not block, and compare the numbers
    again if it queues the rows.
- **`tui/app.py`**:
  - `SessionRowsChanged` keeps the number;
  - `refresh_session_panel` draws only a newer numbered set and says whether it drew;
  - `on_session_rows_changed` stops there for an older one;
  - `_session_rows_drawn` holds the newest number drawn.

Tests:
- `tests/test_session_rows_in_order.py` (17):
  - SN1, in the manager, holding `Thread.start` (a call the code before §121 makes too) until the
    session's own thread has posted:
    - a shell that ends before its start posts;
    - a subagent that ends at once;
    - a running subagent's thread kept on its row;
  - SN1, in the manager, with nothing racing:
    - an older set dropped, not delivered;
    - the sink entered by one poster at a time;
    - `rows()` numbered after every posted set, and the numbers growing across managers;
    - controls: a raising sink still gets the next set, and a sink that posts from inside `changed`
      does not deadlock;
  - SN1, where the sidebar draws:
    - in a real app, a start and a finish posted from their own threads and then a newer set posted
      on the UI thread, handled out of order, with nothing older drawn after the newer;
    - the mount seed not drawn over by an older set;
    - an older set leaving the bindings alone;
    - a control: a set with no number is drawn;
  - SN2:
    - thirty failed starts keeping the newest twenty;
    - failed and finished sessions sharing the rows kept;
    - running sessions never pruned;
    - a control: a failed start still posted as failed.
- `tests/test_session_display.py`: the bare app has `_session_rows_drawn`.

Against the code before §121, 13 of the 17 new tests fail:
- 10 on assertions;
- 3 on names the old code does not have (`_snapshot_locked`, a set's `generation`).

The four that pass there are the controls:
- a raising sink;
- a sink that posts from inside `changed`;
- a set with no number;
- a failed start posted as failed.

The mutation result is in `DEVLOG.md`.

### Gap register (§121)

- **A slow sink now holds up every poster.** The TUI's sink only queues a message, but a sink that
  blocked would stall the supervisors and the turn worker behind it. The docstring says so; nothing
  enforces it.
- **A sink that posts from inside `changed`** is handed the newer set inside the older one's call.
  The lock is reentrant, so it cannot deadlock, but a sink that queues would queue the two in the
  other order. The TUI's own comparison covers the TUI.
- **A set with no number is drawn over anything.** Only a test builds one.

---

## §120. MCP servers connect at once, and teardown keeps to its budget

**Found by the same outside review (2026-11-27), checked against main by the owner's request,
decided with the owner and built in batch 293.** Three of the review's findings were about how
the MCP client starts and stops its servers (ROADMAP_v2 §17, §37). Startup connected them one at a
time, so a few servers that never answered cost the others their connection. A server that connected
and then failed to list its tools kept its connection open until quit. Teardown waited longer than
its budget when the budget was small. All three were present; the third was smaller than reported.

### What the code did (main `04089d8`, 0.3.31; unchanged through batch 292)

Measured on the branch, with real child processes where a process is the point:

| case | measured |
|---|---|
| two working stdio servers with three that never answer the handshake between them, at the shipped bounds (20 s per server, 60 s for all) | `connect_all` raised after 62.3 s. The first working server, already connected, was torn down; the last one was never spawned. `main.setup_mcp` then prints "setup failed, continuing without MCP", so the session had no MCP at all |
| a stdio server that answers the handshake and then fails `tools/list`, with an error or by never answering (3 s per-server bound) | its process ran on, 2 s and 7 s after `connect_all` returned, and ended only at `disconnect_all`. The never-answering case read `TimeoutError (no handshake within 3.0s)` of a server whose handshake had worked |
| teardown with one server whose close hangs, by `teardown_budget_s` | 0.1 s took 1.01 s, or 2.01 s when the close also ignored the cancel; 1 s took 1.01 s (2.02 s); 2 s took 1.21 s (2.22 s); 3 s and more fitted. The default 10 s took 6.00 s (9.01 s) |

The connect was a loop in one task, each server inside its own 20 s bound, the whole inside the
caller's 60 s. Three silent servers spend 60 s between them, and the caller's timeout runs out on
the third. That timeout's branch tears every server down, because it was written for a manager
that had stopped answering, not for one that was still working through a list. A failed listing
left the connection where `enter_async_context` had put it, on the stack, which unwinds only at
shutdown. The teardown's three waits -- the polite close, the force-cancel and the join -- each had
a floor (1 s, 1 s and 0.5 s), so a budget below about 3 s could not be kept.

### Decisions (MC1, MC2, MC3, TB1)

| # | Decision |
|---|---|
| **MC1** | **Every server connects at once** (owner: all at once). Each server has a long-lived task of its own (`_serve`). It enters the server's connection inside its own 20 s bound, lists its tools, parks until shutdown and closes the connection. The manager owns those tasks, and startup waits only until each one has connected or failed, so it waits for the slowest server rather than the sum of them. `clients` and `failures` are kept in mcp.json's order, whatever order the servers finish in. This amends §17's design note, in which one manager task entered every context, because one task cannot enter several at once. The rule that note protects still holds per server: a context unwinds in the task that entered it. A force-cancel that reaches the manager is passed on to every server's task. The closes at quit run at once too. |
| **MC2** | **The servers that connected are kept when the limit for every server runs out** (owner: keep what connected). The manager has a limit of its own, `_connect_window(timeout)`: the caller's budget less 5 s, or half of it if that is less. That is 55 s of the shipped 60. A server still connecting then has ignored its own bound. It is cancelled and reported as `TimeoutError (still connecting when the 55.0s limit for every server ran out)`, and the servers that connected stay usable. `connect_all` raises, and setup goes on without MCP, only when the event loop stops answering. There the caller's own timeout is the backstop, and that branch still tears everything down (batch 150, A33). A server task still running at quit, stopped while connecting or still closing, is named with the stragglers. |
| **MC3** | **A server whose tool listing fails is closed at once, and startup goes on** (owner: close it, startup goes on). The server's own task records the failure, tells startup, and then leaves its stack. That closes the connection and a stdio server's process with it, while the harness runs on, and startup does not wait for the close. A close still running at quit is waited for within the teardown budget. The reason names the step: `(connected, but no tool listing within 20.0s)` for a listing that never answered, and `(while listing its tools)` after any other listing error. A handshake failure reads exactly as before. |
| **TB1** | **Teardown never waits longer than its budget** (owner: never exceed the budget). `disconnect_all`'s three waits split `teardown_budget_s` with no floors. The polite close gets 60% of it. The force-cancel gets what is left after the join's reserve, a tenth of the budget and at most 1 s, and the join gets the rest. At the default 10 s that is 6 s, 3 s and 1 s, as before. A budget too small for the force-cancel to be delivered can leave a server's process running past the session; that server is named in the warning, as any straggler is. |

All four are the owner's choices (batch 293).

### What §120 deliberately does not change

- **The bounds themselves.** 20 s per server and 60 s for all are still constants in
  `mcp_client/client.py`, with no config key.
- **How many connect at once.** There is no cap: every configured server starts together.
- **Registration.** `register_all` still registers in sorted server order; it never read the
  connect order.
- **The branch for a loop that stops answering.** It still cancels `_start`, cancels the manager
  and stops the loop, in that order (A33).
- **`teardown_budget_s` itself.** It is still any positive number. The shell-session teardown that
  shares it already kept to it, and is unchanged.

### Built (batch 293)

- **`mcp_client/client.py`**:
  - `_manager(window)` creates one `_serve` task per server, waits for each to settle within
    `window`, cuts the ones that have not, and rebuilds `clients` and `failures` in mcp.json's
    order;
  - `_serve` owns one server's connection from connect to close and closes it at once after a
    failed listing;
  - `_wind_down` waits for every server's task and passes a force-cancel on to each;
  - `_connect_window` is new;
  - `_reason` takes the step;
  - `disconnect_all` splits the budget with no floors and names unfinished server tasks;
  - the module docstring records MC1's change to §17's note.

Tests:
- `tests/test_mcp_connect_at_once.py` (21), over the real SDK and an in-process server, with doubles
  that delay, withhold or break one step of a real `Client`:
  - MC1:
    - three silent servers next to two good ones, at the shipped ratio of the bounds;
    - four slow handshakes taking the time of one;
    - the handshakes in flight together;
    - mcp.json's order kept;
    - two slow closes taking the time of one;
    - a force-cancel reaching two servers that will not close;
  - MC2:
    - the limit sitting under the caller's;
    - a server that swallows every cancel, cut while the good one stays usable;
    - that server named at quit;
    - a silent server whose own bound is above the caller's, cut and stopped;
  - MC3:
    - a failed listing closed at once;
    - a listing that never answers, closed and reported as the listing;
    - startup not waiting for a slow close;
    - a close still running at quit, waited for;
  - the reason for each step;
  - TB1:
    - a 0.5 s budget and a 0.1 s budget ending on time;
    - the force-cancel's and the join's limits recorded inside a 1 s budget.
- `tests/test_mcp_integration.py` (`integration`, real children), three new:
  - three silent servers next to two good ones;
  - a server stopped at the limit, whose child is gone before quit;
  - a server that refuses its listing, whose child is gone while the harness runs on. It uses
    a third fixture, `tests/stdio_server_fixture_nolist.py`.
- Moved tests: the caller-side timeout's test now blocks the loop with a transport that sleeps on
  the loop thread, next to a real server.
- `tests/test_mcp_client.py`: the two tests of connect_all's except branch block the loop
  (`_BlocksTheLoop`), the one thing that reaches that branch now. The reason's source relation
  reads `_serve`.

Against the code before §120, 18 of the 21 new tests fail:
- 10 on assertions;
- 4 because `connect_all` raised `TimeoutError`;
- 4 on names the old code does not have.

The three that pass there are the controls:
- mcp.json's order, which one at a time kept by construction;
- a close still running at quit, which the old code also waited for;
- a handshake reason, which reads as it did.

In `test_mcp_integration.py`, the three new tests fail there (two because `connect_all` raised) and
the three existing ones pass. In `test_mcp_client.py`, the moved except-branch tests pass on both,
because that branch's behaviour did not change; only the reason's source relation fails, since
`_serve` is new.

The mutation result is in `DEVLOG.md`.

### Gap register (§120)

- **A server that ignores cancellation is never killed.** It is cut at the limit, its task keeps
  whatever it opened, and at quit it is named as a straggler; nothing ends its process.
- **A cut server can rewrite its own reason.** If it fails after the cut, its own error replaces
  "still connecting when the limit ... ran out" in `failures`.
- **No cap on concurrent connects.** Every configured server spawns at the same moment.
- **A very small `teardown_budget_s`** may not leave the force-cancel time to be delivered, so a
  stdio server's process can outlive the session. TB1 accepts that, and the warning names it.

---

## §119. A merge that stopped part way, and a confirmation that waited

**Found by the same outside review (2026-11-27), checked against main by the owner's request,
decided with the owner and built in batch 292.** Two of the review's findings were about writes to
`config.yaml` that lost something the user had set. An update's merge (batch 86) that stopped part
way was retried wrongly. `/config`'s confirmation for an authority key (batch 84) wrote the file as
it was when the confirmation opened. Both were present. Measured, the merge was wider than the
review said: it named one stopping point, and three lose the user's own value.

### What the code did (main `04089d8`, 0.3.31; unchanged through batch 291)

The merge was measured on a scratch install. The old release shipped `max_tokens: 8000`, the user
set `max_json_retries: 5`, and npm had just written 0.3.31's file, which ships `max_tokens: 16000`.
Then one write of the merge failed, and the next launch retried. Then one more update ran:

| where the merge stopped | what the retry did | what the update after did |
|---|---|---|
| copying `config.yaml` to the mirror, after `shipped.yaml` had advanced (the review's case) | diffed the old mirror against the new baseline, read the old `max_tokens: 8000` as the user's and wrote it back; recorded the merged file as the baseline | put `max_json_retries` back to 2: the user's 5 was in the baseline, so it was no longer a deviation |
| writing `shipped.yaml`, after the live write | found the values already in `config.yaml` and restored nothing; recorded the merged file as the baseline | the same: the user's 5 was gone |
| writing `version`, after `shipped.yaml` and the mirror | the same | the same |

The baseline came from reading `config.yaml` at the start of each attempt. A stop after the live
write had already put the merge there, and npm keeps no copy of the file it shipped. Batch 86's
comment fixed this shape for a failed live write only, by recording nothing until that write had
happened. The state files were also written over themselves, so a stop part way through one left
it torn. A torn mirror fails every merge after it, because rule 1 keeps it from being refreshed
while the version is stale.

`/config shell_approval_mode never` opened its confirmation with a proposal: the whole document,
read and validated when the command ran. Confirming wrote that document. A hand edit saved to
`config.yaml` while the confirmation was open was replaced without a trace: the probe's
`max_json_retries: 7` came back as 2. Keys that need no confirmation had the same gap, for as long
as validation takes (it runs the loader on a candidate file). So did the hosted single-user unlock.

### Decisions (MR1, UC1, UC2)

| # | Decision |
|---|---|
| **MR1** | **The baseline is staged before `config.yaml` is touched** (owner: stage the baseline first). The merge first saves the bytes npm shipped as `incoming.yaml` in the install's state directory, tagged by `incoming.version`. The tag is removed before a copy is staged and written after it, so a copy torn part way is never trusted. A retry for the same version reads those bytes and never re-reads `config.yaml`. The writes then go in this order: `config.yaml`, the mirror, the baseline, and `version` last, which is the commit. With the mirror before the baseline, a retry always diffs a mirror against the baseline it was taken against. The staged copy is removed once `version` is written. Every state file -- the mirror, the baseline, the version, the staged copy, at the merge, at adoption, at the ordinary launch and at the end of a session -- is written to a per-process `.writing` file and renamed into place, so it is replaced whole or not at all. |
| **UC1** | **A confirmed change is checked again on confirm** (owner: check again on confirm). `config_edit.commit(proposal)` reads the file again. Still the text the proposal was built from: it writes the proposal. Otherwise, if the key still holds what the proposal replaced, it builds the same change again on the file as it is now and validates the whole document again. It then writes it, keeping the other edit, and `/config` says so. If the key itself moved, it raises `KeyMoved` and nothing is written: the "now" the confirmation showed is no longer true. If the rebuilt change no longer validates, nothing is written and the loader's reason is shown. Every `/config` write goes through it, with or without a confirmation, and so does the hosted single-user unlock. |
| **UC2** | **Every writer checks the file is unchanged just before the rename** (owner: every writer). `config_edit.write` takes the text the change was built from as `expected`, a required keyword with no default. Just before the rename it reads the file again and raises `ConfigChanged` if the file no longer holds that text with the same newline. `/config` then writes nothing and says the file changed as it was being written. The launcher's merge passes the text it read: a file saved meanwhile fails that launch, like any failed merge, and the next launch merges onto it, from the staged copy. |

All three are the owner's choices (batch 292).

### What §119 deliberately does not change

- **No lock.** The check narrows the window to the read and the rename; two writers that both pass
  it in that window can still race, and the later rename wins.
- **Where a merge writes.** A retry still merges onto `config.yaml` as it is at that launch, so a
  hand edit made between a failed launch and the retry is kept. The user's values still come from
  the mirror. Only the baseline's source changed.
- **Batch 86's rule.** Nothing is recorded until the write it describes has happened; MR1 extends
  it to every write after that one.
- **`/config` still never applies a change to a running process** (config_edit.py's rule 3), and a
  key that needs no confirmation still opens none.

### Built (batch 292)

- **`config_update.py`**:
  - `_stage` and `_unstage` handle the staged copy and its tag;
  - `_save` and `_copy_whole` replace a state file whole;
  - `_merge_into` stages first, writes in the order above, and passes `expected` to the live write;
  - `merge` returns the text it was worked out on as a fifth value;
  - the docstring gains rule 5.
- **`config_edit.py`**:
  - `ConfigChanged` and `KeyMoved` are new;
  - `write` requires `expected`;
  - `commit` is new;
  - `Proposal` carries the `base` it was built from.
- **`tui/app.py`**: `_config_write` writes through `config_edit.commit` and has a sentence for each
  way it can refuse.
- **`deploy/hosted/single_user.py`**: `unlock_config` writes through `config_edit.commit`.

Tests: `tests/test_config_merge_and_confirm.py`:
- a merge stopped by a full disk at each of five points: staging, `config.yaml`, the mirror, the
  baseline, the version. The fault is injected through the calls every version of the merge makes,
  so the same stop lands on the code before §119. For each point:
  - the launch reports the failure;
  - the file it was writing is left whole;
  - the retry keeps the user's value and takes the new default;
  - the retry records the shipped bytes as the baseline;
  - the user's value survives the update after;
  - nothing is left staged;
- which staged copy a retry trusts. A copy for this version is the baseline whatever `config.yaml`
  holds. A copy for another version, or one with no tag, is not. A hand edit made before the retry
  is kept and is not recorded as the baseline. An update that did not stop leaves nothing staged;
- the mirror saved at an ordinary launch and at the end of a session, and adoption's baseline, each
  left whole by a full disk;
- a merge that finds `config.yaml` saved meanwhile writes nothing over it, and the next launch
  merges onto it;
- through `/config` and the confirmation's own callback:
  - a hand edit saved while it waited is kept;
  - a moved key writes nothing and says what it holds now;
  - a hand edit the change no longer fits is left alone;
  - an unchanged file is written as proposed;
- every writer:
  - an ordinary key is written onto an edit saved while it was validated;
  - the hosted unlock keeps one too;
  - a save between the check and the rename writes nothing;
  - `write` without `expected` is a `TypeError`;
  - a file saved since, or with its newline changed, is not replaced.

`tests/test_config_edit.py`'s nine direct writes pass `expected=proposal.base`.

Against the code before §119, 29 of the 50 new tests fail: 26 on assertions, 2 on the missing
`ConfigChanged`, and 1 because a write with no `expected` did not raise. Among the 29 are the
measured loss itself: the baseline and the update after, at the mirror, the baseline and the
version. The 21 that pass there are:
- the two stops before anything is changed: staging, which the old code does not do, and the live
  write, which batch 86 already handled;
- nothing left staged and a staged copy not trusted, since the old code staged nothing;
- a `/config` write onto an unchanged file;
- the stops after the live write at the points the old code also got right: it too reported the
  launch at the mirror and the baseline as failed, and its retry kept the user's value at the
  mirror and the version, losing it only at the update after.

The mutation result is in `DEVLOG.md`.

### Gap register (§119)

- **The window between the read and the rename.** No lock is taken.
- **A failed launch after the live write says the wrong thing.** Its line says `config.yaml` was
  left as the update shipped it, which is true only of a stop before the write. The retry then
  finds nothing left to restore, so its report is quiet, and the user is told neither that the
  values came back nor which.
- **A stop between the mirror and the baseline, followed by something else before the next
  launch.** This ordering keeps that gap the narrowest of the orders, and it is not closed. The
  retry diffs the merged mirror against the old baseline, so every default this version moved
  reads as the user's. That is harmless while `config.yaml` still holds those defaults, but not in
  two cases:
  - a hand edit of such a key before the next launch is overwritten by the default;
  - a second update before the next launch pins the first update's defaults.
- **No fsync.** A rename is atomic against a stop, not against a power cut on every filesystem.

---

## §118. A resend that answered nothing, and a stream a stop left open

**Found by the same outside review (2026-11-27), checked against main by the owner's request,
decided with the owner and built in batch 291.** Two of the review's findings were about the model
call itself: the reasoning-effort resend (batch 258) reported the wrong failure when it failed, and
the OpenAI-compatible branch left its stream open after a stop. Both were present. The review said
the Google branch had the second one's shape; measured, it did not leak, but only because nothing
else held its generator, and it now closes like the others.

### What the code did (main `04089d8`, 0.3.31; unchanged through batch 290)

Measured on the real openai 3.45.0 and google-genai 2.34.0 SDKs, over httpx2's `MockTransport` and
against a local server that streamed one chunk every 50 ms for ten seconds:

| what happened | what the turn saw |
|---|---|
| a model refused `reasoning_effort` with a 400, and the resend without it timed out | the 400, `BadRequestError`, which `provider_errors.is_transient` reads as final: the loop did not retry, and the turn failed on a refusal the resend never got to answer |
| the same, the resend unable to connect or answered 503 or 429 | the same 400 |
| the resend's stream opened and then dropped | `APIConnectionError`, which is retried; the model was already recorded as taking no effort, where the docstring said "only if the resend succeeds" |
| a stop after the first token, OpenAI-compatible | the response left open: the SDK's `Stream` refers to itself through its iterator, so dropping the branch's generator did not release it. The server went on writing all 200 chunks, ten seconds after the stop, unless `gc.collect()` ran first, which closed it in 0.1 s |
| a stop after the first token, Google | released in 0.1 s. google-genai never closes the response, but nothing else referred to its generator, so the connection went when the branch's frame did |

`core/loop.py` said, after the stream loop, that "every branch yields from inside its own context
manager". The Anthropic branch does (`with client.messages.stream(...)`) and the ChatGPT branch
closes its stream in a `finally`; the OpenAI-compatible and Google branches had neither. §61's
measurement of 2026-10-04 said the same thing about the Anthropic branch alone, and was read as true
of all of them.

### Decisions (ER1, ER2, SC1)

| # | Decision |
|---|---|
| **ER1** | **A resend that fails the way a retry is for raises its own error** (owner: the resend's error). When `provider_errors.is_transient` reads the resend's failure as one a retry is for -- a timeout, a dropped connection, a 5xx, a 429 -- `_resend_without_effort` raises it, chained from the refusal (`raise failure from refusal`), and the loop retries the call as for any such failure. The retry sends the effort again, because `effort_for` settles the level once a turn, before the first call; it is refused again, and resent. A resend that fails for any other reason still raises the first refusal, batch 258's rule. Nothing is recorded either way: the resend answered nothing about the effort. |
| **ER2** | **The model is recorded as taking no effort when the resend is accepted** (owner: when the resend is accepted). The code is unchanged: the server took the same request without the effort right after refusing it with one, and a stream that drops later is the network's, not the model's. The docstring and AGENTS.md said "succeeds"; they now say "accepted". The record is read from the next turn on. |
| **SC1** | **Every branch closes what it opened, however its loop ends** (owner: every branch closes its own). The OpenAI-compatible branch closes its stream in a `finally`, the resend's included, as the ChatGPT branch does; the Google branch keeps the SDK's generator and closes it in a `finally` rather than leaving it to be dropped; the Anthropic branch's `with` was already right. A stop, an error part way and the end of the stream all close it. `core/loop.py`'s comment says which branch does it how. |

All three are the owner's choices (batch 291).

### What §118 deliberately does not change

- **Who retries.** `core/loop.py` is still the only retry; `_resend_without_effort` makes one
  different request, never the same one again (AGENTS.md's ownership table).
- **The rest of batch 258's resend**: a request that carried no effort is never resent, and a
  resend refused too raises the first refusal.
- **A retry within the turn sends the effort again.** The level is settled once a turn; the record
  changes what the next turn sends.
- **A stop still cannot reach a read already blocked in the SDK** (`core/cancel.py`, §102): it
  lands when the read gives up. SC1 is about what is released once the branch is closed.
- **google-genai's response.** Nothing public closes it; closing its generator unwinds the frames
  that hold it, which is what released the connection in the measurement.

### Built (batch 291)

- **`core/client.py`**: `_resend_without_effort` raises a transient failure as itself, chained from
  the refusal, and its docstring says "accepted"; the OpenAI-compatible branch closes its stream in
  a `finally`; the Google branch closes the SDK's generator in one.
- **`core/loop.py`**: the comment after the stream loop.

Tests: `tests/test_resend_and_stream_release.py`:
- on the real openai SDK: a resend that times out, cannot connect, or is answered 503 or 429 raises
  its own transient error with the refusal as its cause and records nothing; a resend answered 401
  or 404 still raises the refusal; a resend whose stream opens and drops records the model;
- through the loop on the real SDK: a timed-out resend is retried and the turn answers, four
  requests with the effort sent twice; after an accepted resend dropped, the turn retries and the
  next turn sends no effort;
- on the real SDK with garbage collection off: a stop after the first token closes the response,
  the resend's included, and so does a stop in the loop; a stream read to the end is closed (a
  control);
- every branch, through stand-ins that hold what they hand out as the openai SDK's stream holds
  itself: closed on a stop, on an error part way, and at the end.

Against the code before §118, 18 of the 34 new tests fail: 17 on assertions and 1 on the defect
itself, the 400 raised out of the loop. The 16 that pass there are the controls: ER2, which keeps
the code; a resend refused too; nothing recorded after a transient failure; a stream read to the
end; and the Anthropic and ChatGPT branches, which already closed. The mutation result is in
`DEVLOG.md`.

### Gap register (§118)

- **Within a turn, the record is not read.** A retry after an accepted resend dropped sends the
  effort once more and is refused once more before it is resent.
- **The Google response is released by unwinding, not by a call.** A google-genai that held its
  generator somewhere else would leave the response open until collected; the stand-in tests pin
  the branch's half, and nothing pins the SDK's.
- **No real socket in the suite.** The ten seconds a stop left the server writing are from a probe;
  the tests read the response's close on the real SDK over `MockTransport`.

---

## §117. A number with no finite value, and a URL the normalizer could not parse

**Found by an outside review of the code (2026-11-27), checked against main by the owner's request,
decided with the owner and built in batch 290.** Two of the review's findings were about research
correctness: a malformed citation URL could fail a whole run, and a number with no finite value
could earn a source full credit. Both were present. The second was wider than the review said: the
critic's severity had the same hole, and it tiered a claim HIGH.

### What the code did (main `04089d8`, 0.3.31)

Driven through `score_source`, `score_grounding_sources`, `validate` and `score_claim` with values
from the pipeline's own parser, `parse_json_response`, which is `json.loads` and so reads `NaN`,
`Infinity` and `1e400` as floats with no finite value and a long run of digits as an integer:

| what the model sent | where | what happened |
|---|---|---|
| `"url": "http://example.com:abc/x"` or `:99999` | Pass 3a's scoring | `normalize_url` raised `ValueError: Port could not be cast to integer value as 'abc'` (or `Port out of range 0-65535`); nothing between Pass 3a's payload check and the scorer reads a URL, so the run failed on one citation |
| `"url": "http://[2001:db8::1]/a"` | the corpus key | `http://2001:db8::1/a`, which raised when normalized again, its last group read as a port; `[::1]:8080` became `http://::1:8080/a` |
| `"similarity_score": NaN` | a source | 1.0, full credit, through `max(0.0, min(1.0, nan))` |
| `"authority_adjustment": NaN`, with a reason | a source | kept as NaN (`nan or 0.0` is NaN, `abs(nan) > cap` is False): `authority_score` 1.0 on a 0.45 base, and `NaN` written into `03_grounding.json`, which is not JSON |
| `1e400` or `Infinity` | a similarity / an adjustment | 1.0 / the full `+cap` |
| a 400-digit integer | either | `OverflowError: int too large to convert to float` out of Pass 3a |
| `"severity": NaN` | Pass 3b or Pass 6b | passed the payload check, which tests `isinstance(value, (int, float))`; Pass 5 tiered the claim HIGH, `raw_score` 1.0, where 0.9 tiered it LOW at 0.535 |
| `"severity": 1e400` / a 400-digit integer | the same | UNVERIFIED at 0.0 / `OverflowError` out of Pass 5, which makes no model call and has nothing to retry |

`confidence_scoring.source_quality` read a NaN as 0.0, by argument order: `max(0.0, nan)` keeps its
first argument, where `_clamp`'s `min` first made the same NaN 1.0.

### Decisions (NF1, NF2, NF3)

| # | Decision |
|---|---|
| **NF1** | **A number is one the pipeline can do arithmetic with, by one definition, read where the number is read** (owner: not a number, where read). `payload_validation.finite_number(value)` returns a float, or None for a boolean, a non-number, a float with no finite value and an integer too long for a float. The payload boundary's `_of_type` refuses a value it rejects whatever type was declared, so a typed field is asked again as a string `severity` already was, with the message saying why (`which is not a finite number; expected number`, `which is too large a number`); the source scorer's `_as_number` is it, so a similarity reads as unusable (0.0, `gave no usable similarity_score`) and an adjustment is dropped with a new trace line, `adjusted authority by something that is not a number, so it was dropped`, said only when something was sent; and `source_quality` reads it, so a source with one is skipped like a string. The parser is unchanged: no reply is re-asked whole for one number. |
| **NF2** | **A cited URL the normalizer cannot parse is kept as it was sent, and matches nothing** (owner: kept, matching nothing). `.port` is read inside `normalize_url`'s guard, so a port that is not a number from 0 to 65535 returns the stripped URL, as the function's docstring already promised for an unparseable one; the source keeps its host's domain authority and its quote has nothing to be checked against, like any URL the run never fetched. A key is its own normalization: an IPv6 host keeps the brackets `hostname` takes off. |
| **NF3** | **Every number a model sends** (owner: yes, every model number). The critic's `severity` in Pass 3b and Pass 6b is refused by NF1 at the boundary, and Pass 2's `asserted_by_candidates` members with it, since `_of_type` checks members too. |

All three are the owner's choices (batch 290).

### What §117 deliberately does not change

- **The parser.** `NaN` and `Infinity` still parse, so a reply is never re-asked whole for a number
  in a field nothing does arithmetic with.
- **The clamp for a finite number out of range.** A similarity of 1.5 is still 1.0, traced as
  `outside 0-1`; an adjustment past the cap is still clamped to it.
- **The artifact writer.** Nothing a model sends reaches it non-finite through the scorer, and a
  writer that refused a NaN would lose a finished run's artifacts over it.
- **A URL the run did fetch.** Every URL the normalizer could parse keys as before.

### Built (batch 290)

- **`core/reasoning/payload_validation.py`**: `finite_number`; `_of_type` refuses what it rejects;
  `_type_name` names why.
- **`core/reasoning/source_scoring.py`**: `_as_number` is `finite_number`; the dropped adjustment's
  trace line.
- **`core/reasoning/confidence_scoring.py`**: `source_quality` reads `finite_number`.
- **`core/reasoning/source_corpus.py`**: `normalize_url` reads the port inside its guard and keeps
  an IPv6 host's brackets.

Tests: `tests/test_finite_numbers.py`, with `tests/test_payload_validation.py`'s pin of the shared
rule rewritten for one function:
- the definition, from the parser's own output, and the three readers holding the same function;
- the boundary refusing each value in Pass 3b, Pass 6b and Pass 2's members, the message saying
  why, and a finite severity still passing; the consequence it prevents, at `score_claim`;
- the scorer reading each as unusable, the adjustment's line said only when something was sent, the
  clamp unchanged for 1.5, and what it writes being JSON; Pass 5 skipping each, its two
  numbers checked apart;
- `normalize_url` keeping a URL it cannot parse, every key its own normalization, the corpus and the
  scorer keeping the source;
- the pipeline from reply text: a grounding answer carrying all of them completing, every artifact
  the shells' writer writes being JSON, and a NaN or overlong severity asked again rather than
  scored HIGH or raised.

Against 0.3.31's code, 59 of the new tests fail: 50 on assertions and 9 on the defect itself
raising (the port's `ValueError` out of `normalize_url`, `OverflowError` out of the scorer and
Pass 5); the 12 that pass there are the controls. The mutation result is in `DEVLOG.md`.

### Gap register (§117)

- **Pass 3c's `coverage_score` is untyped.** Only traced and written to `03_completeness.json`, so
  a NaN there is written as `NaN`, which is not JSON. Typing it would re-ask a pass over a field
  nothing does arithmetic with.
- **Any other field the boundary does not type** keeps what the parser read, NaN included.
- **Computed scores are not checked**: SQ2's embedding similarity and the scholarly authority are
  arithmetic on what the harness measured, not on what a model sent, and `_clamp` still reads a
  NaN as its upper bound.
- **No model has been seen sending one.** The cases are offline, from the review and from reading.

---

## §115. Comparing research runs and keeping their settings

**ME1 BUILT in batch 311.** The owner chose configured embeddings and asked
the harness to retain every attempt's settings. ME2, ME3 and ME4 remain
proposals in [the researcher feedback](ROADMAP_v3_researcher_feedback.md#115-measuring-whether-a-pass-a-weight-or-a-prompt-earns-its-place).

Before this work, completed run records held the exact question, final claims
and tiers, and partial model information. They could not establish that two runs
used the same research settings. A run now saves its resolved research settings
before the first model call. A resume appends its settings and last completed
stage. The same history is readable from the database and exported as
`run_settings.json` when the attempt ends, including after a failed resume.
It includes model routing, effort, research modes, limits, confidence and
source-scoring values, compaction, tool permissions, names approved for the
attempt, connected MCP tool names and their global approval requirements, and
report settings. Credentials, endpoint URLs and raw config files are excluded.
Provider-driven output
ceiling and effort adjustments are recorded by the code that applies them and
remain distinct from the configured settings.

`--compare-runs` and the TUI's `/research --compare` accept two or more distinct
completed run IDs with the same stored question. Every recorded attempt must
agree on settings. If any attempts lack a snapshot or predate MCP roster
capture, `--same-config` is the user's explicit confirmation and the report
records that fact. A recorded
difference is refused even with confirmation. `--research-settings` and the
TUI's `/research --settings` read one run's history, including for failed runs.

The configured embedder receives redacted final claim text with HTTP(S) URL
queries and fragments removed. The snapshot stores a digest of the embedding
origin (scheme, host and port). If the provider, model or origin differs from
any recorded attempt, or is unknown, both shells ask before sending. The CLI
also takes `--allow-embedding` as explicit permission.

Pairwise matching uses cosine of vectors embedded in the same role, with a 0.85 default that
`--min-similarity` can override. Explicit numerals and negation screen the
candidate matches. A change and a comparison whose wording names the original
as the reverse baseline can match at exactly reciprocal ratios. This covers
a 25% increase versus an original value that was 20% smaller. Pairs with
ambiguous numeric or negation scope are excluded.

Each pair maximizes the number of one-to-one matches, then the sum of their
cosine similarities. Overlap is matched pairs divided
by the union after matching. Tier agreement divides matches with the same
recorded tier by matches with two recorded tiers. A claim's recurrence counts
its own run and the distinct other runs it matched directly. Counts strictly
below half the cohort are listed. Provider adjustments remain visible in the
settings history and do not alter the configuration-equality check.

### Design Decisions Record — §115 (ME1)

| id | decision |
|---|---|
| **ME1** | Compare completed same-question, same-settings runs using the configured embedder, and retain the resolved settings and provider adjustments for each research attempt. |

---

## §113. Asking for the paper instead of plowing on

**Proposed 2026-11-20 in `ROADMAP_v3_researcher_feedback.md`. WT1 accepted, WT3 and WT5 reshaped by the
owner, and WT6 added by the owner, all built in batch 286 (2026-11-23). WT2 (`--scout`) built in batch
287 (2026-11-23) as the owner shaped it, with WT7-WT10, the owner's answers to four entries of batch
286's gap register. WT4 (Zotero through MCP) stays a proposal there.** The researcher would rather a run said which paper it
could not get than carry on as if it had: where a paper matters to a line of evidence it is worth
digging up, and nobody accepts an answer whose excuse is a missing source. The owner asked for the
run to stop and ask, with a few set answers and room for their own, and to wait for the answer; and for
one flag that turns every question off for a run left alone. The proposal's §113 is this section; the
feedback document now points here.

### What the code did (main `9f07e6c`, 0.3.28)

- **A failed fetch was a failed tool call the model worked around.** `SourceCorpus.add` ignores an
  error result, `_translate` forwards only `ok` and the error string, and nothing recorded that a
  source was wanted, by which claim, and not obtained. A claim citing a page the run never read carries
  `quote_verified: None` and nothing else says so.
- **Nothing in a research run could stop and ask.** A pass is headless; the review's consent route
  (§20) is the pipeline's only question, and it comes after the report.
- **Measured: what the two complete stored runs with claims on the owner's machine wanted and did not
  get** (counts only; the runs' content and hosts stay there). Read from the pass threads, failed
  results matched to their calls by id:

  | | run A (98 claims) | run B (113 claims) |
  |---|---|---|
  | `fetch_url` calls answered / failed | 634 / 160 | 218 / 18 |
  | failures by kind | 101 refused (403), 23 timed out, 9 not found, 8 rate limited, 5 server errors, 14 other | 9 refused (403), 7 not found, 1 timed out, 1 other |
  | distinct URLs never obtained (a later success clears one) | 111, across 32 hosts | 10 |
  | of those, failed in Pass 1 itself | 97 (and 8 in Pass 0, which may overlap) | 0 (all in 3a, 3c, 6a, 6b) |
  | cited sources never read in full | 23 of 36: 5 failed fetches, 8 search snippets only, 10 never retrieved at all | 1 of 22 |
  | claims citing one | 26 | 1 |

  By the authority table's classes, run A's 111 were 40 generic `.org` hosts, 30 restricted
  registries (`.edu`, `.gov`), 23 publishers, 9 preprint servers and 9 unknown: a "scholarly host"
  filter would have dropped 40 and kept 30 blocked institutional pages. Neither run's draft links a
  single URL (both cite by name), so after Pass 1 a run cannot yet tell which sources its claims will
  cite; after Pass 3a it can.

### Decisions (WT1, WT3, WT5, WT6)

| # | Decision |
|---|---|
| **WT1** | **Every run records, in code, the sources it wanted and did not read in full** (owner: any host, cited ones first). The corpus, which owns URL identity, keeps every failed `fetch_url` beside every text it holds, and the URL a redirected fetch was asked for; the record is derived from the two: a URL no fetch obtained, and a source a claim cites with less than its full text (a failed fetch, a search snippet, an abstract, or nothing). Each entry says why in a few words, read off `fetch_url`'s own error text ("refused access (HTTP 403)", "timed out", "refused by the URL policy"), which passes failed it, and which claims cite it. `wanted_sources.json` holds the record, every question the run asked or would have asked, and every file it read from `supplied/`; it is written only when there is something in it, §25's rule. The report gets a section after "Where the evidence is thin", **"Sources it could not read"**: the cited ones, each with why and who cites it, and the rest as a count that points at the file, because 111 failed fetches no claim relied on is a log, not a report section. Each annotated-draft entry marks such a source "(not read: …)", and the run's trace ends with one line. **No score changes** |
| **WT3** | **The run's own folder, read by the harness, and `read_source`** (owner: the files go in the run's folder, not the workspace, so the tool is not a `read` clone). `output/<run_id>/supplied/` is made as a run that can ask starts, so it exists before the question names it. The harness reads it when the user answers: PDF in the killable child `fetch_url` reads a PDF in, HTML as its text, plain text, Markdown and the like as they are; anything else, a link, a folder, an empty file or one over `fetch_max_*_mb` is skipped and recorded with why; a link is never followed. Each file is redacted, held to 200,000 characters (`fetch_url`'s window) and added to the corpus as `supplied/<name>`, at most 50 files. `read_source(name, offset)` pages through what the harness read, 5,000 characters at a time, from the run's authorization; it opens nothing and takes no path. It is advertised only in a run that holds supplied files (`ToolSpec.reads_supplied`, `registry.schemas(supplied=)`), ships permitted and ungated, and a file added after the answer is not seen |
| **WT5** | **The run asks, after Pass 1 and after Pass 3a, each once, and waits** (owner: both points; wait until answered; once per point). After Pass 1 it names every source not obtained so far, grouped by host; after Pass 3a, the sources claims cite that grounding could not read in full. Three set answers and a typed one (owner): "I've put them in the run's supplied/ folder", "I've connected access (a VPN, a proxy): try them again" (the harness fetches every listed URL again, through the registry, so the URL policy, the output policy and the network meter apply), "Proceed without those sources", or the user's own words, which the next attempt is given as a note. An answer that brings something new **redrafts Pass 1** at the first point (owner), with `read_source` offered and the files, the URLs that answer now and the note named in its input, and **grounds again only the claims that cite those sources** at the second (owner). One that brings nothing is traced and the run goes on as if told to proceed (owner: once per point). A new kind, `interaction.SOURCES`, in both shells: the TUI's `SourcesScreen` and the CLI's prompt; its declining default is to proceed. `wanted_sources_wait_s`, shipped 0, waits until answered. A run with nobody to ask (a piped CLI) records the question and goes on. Each answer is saved in the resume point, so a resumed run never asks a point twice and redrafts with the answer it was given |
| **WT6** | **`--unattended`: a research run that asks nothing** (owner: a flag that skips the questions from the start rather than waiting to be told to proceed; research runs only, asking stays the default). `--unattended` at a research launch, `/research --unattended` in the TUI, settings.json `research.unattended` and config.yaml `research_unattended` (false). Gated tools are hidden as on a piped run, review findings are recorded and none applied (V6), and the sources questions are recorded and skipped; no `supplied/` folder is made. Refused with `--attended` in both shells; an explicit `--attended` outranks a persisted unattended. It is the one persisted research mode that removes prompts, and R12 still holds: every prompt it removes is answered with its declining default, so a hostile settings.json can make a run ask nothing and change nothing, never do more |
| **WT2** | **`--scout`: Pass 0 and Pass 1, then the list; the scout run resumed for the rest** (owner: the light first run the researcher preferred, continued by resuming the scout rather than by a fresh run, so the run's folder stays one place; with nobody to ask on the resume, the folder's files are the answer). `--scout` at a research launch and `/research --scout` in the TUI run Pass 0 and Pass 1 and stop. A scout asks nothing, makes its `supplied/` folder whoever can be asked, and ends with status `scouted`: resumable, with `finished_at` set, and its resume point at Pass 1 carrying `scout: true`. Its report is the list, grouped as the question groups it, with where to put the files and the command that resumes it in both shells' spellings; it writes the plan, the draft, `sources/`, `wanted_sources.json`, `pass_threads.json`, `trace.md` and that `report.md`, and no claim files. `--resume` takes it up at the after-Pass-1 question, which lists the same sources and reads what was put in the folder since; an answer that brings something writes the draft again, and the rest of the run follows as a full run. With nobody to ask (a piped resume, or `--unattended`) the folder is read as the answer, and a scout whose draft wanted nothing still reads it, unasked. A scout stopped before its draft finished goes on as a scout. A new run's mode: refused with `--resume` in both shells, and research-only like its siblings |
| **WT7** | **An ensemble candidate's fetches reach the corpus.** Each candidate's pass is handed the run's corpus, as the single draft's is. A resume already replayed every candidate's thread into it, so before this a live ensemble run and its own resume scored against different corpora, and a candidate's failed fetches were in no record |
| **WT8** | **A supplied file is matched to the address it stands for, by identifiers** (owner). It matches when its name, less the extension and a browser's " (1)", is the address's last part that names the work (`/full`, `/pdf` and their like skipped; at least six characters), or when the DOI or arXiv id in the address is in its name or in the first 5,000 characters of its text, whitespace removed. A file that matches two addresses, and each of two files that match one, is matched to none and recorded as ambiguous: a wrong match would check a claim against the wrong paper. A matched file's text is held under the address too, replacing a search snippet or an abstract and never a page a fetch read, so a claim citing the address is checked against the user's copy and keeps the address's authority class; the pass is told whose copy it is, the record says `stands_for`, and a resume restores it. Any other file is cited by its name, as before |
| **WT9** | **The retry fetches several at once** (owner: a config key). `wanted_sources_retry_parallel`, shipped 4. The fetches run in threads, each in a copy of the run's context, and are recorded on the run's thread in the listed order, so the record reads the same on every run; a refusal by policy ends the recording at that address |
| **WT10** | **A 404 says the address may be wrong** (owner: separate them). Its reason reads "not found (HTTP 404): the address may be wrong", and the question and a scout's report list those sources last, under "Not found: the address may be wrong", so nobody hunts for a paper the model may have made up before the ones that were refused. They stay in the record |

### What §113 deliberately does not change

- **No score, no tier.** A claim whose source was never read scores as it did; WT1 is a record.
- **`fetch_url` and the network.** The retry is `fetch_url` itself, through the registry; nothing
  reaches a host a pass could not.
- **`read` stays off,** and nothing hands the model a path. `read_source` reads the harness's copy.
- **`01_raw_response.md` is the draft the run went on with.** After a redraft that is the second
  draft; the first stays in its pass thread, named in `pass_threads.json`.
- **WT4 (Zotero through MCP)** stays a proposal.
- **A scout is not a setting.** There is no settings.json or config.yaml key for it: it is a run you
  choose to make light, and a persisted one would quietly cut every run short.
- **A match is never a guess.** An ambiguous file is matched to nothing, and a file the identifiers do
  not name is cited by its own name, as before WT8.
- **Chat turns.** `--unattended` is a research flag.

### Built (batch 286)

- **`core/reasoning/wanted_sources.py`** (new): the reason words, the record and its entries, the
  report section and the closing line, the question's text, the folder, reading `supplied/`.
- **`core/reasoning/source_corpus.py`**: `note_failure`, `note_obtained`, `add_supplied`, `reading`.
- **`core/reasoning/orchestrator.py`**: `_translate` records failures; the two questions, the Pass 1
  redraft and the re-grounding; the retry; the folder at the start; the record, section and line at
  the end; supplied files restored on resume. **`resume.py`**: failures replayed into the corpus, the
  asks in the resume point.
- **`tools/builtin/read_source.py`** (new) and **`tools/registry.py`** / **`tools/base.py`**
  (`reads_supplied`); **`core/approval.py`**, **`core/loop.py`** and **`tools/context.py`** carry the
  files from the run's authorization to the tool.
- **`core/interaction.py`**: `SOURCES` and its answers. **`tui/screens.py`** (`SourcesScreen`),
  **`tui/app.tcss`**, **`tui/app.py`** (the branch, the wait, `/research --unattended`);
  **`main.py`** (the prompt, `build_sources_channel`, `--unattended`, `resolve_unattended`).
- **`core/reasoning/output_writer.py`** (`wanted_sources.json`) and **`annotated_draft.py`** (the mark).
- **`config.yaml`**, **`config_schema.py`**, **`core/config_loader.py`** and the scaffolded settings:
  `wanted_sources_wait_s`, `research_unattended`, `research.unattended`, `read_source` in both tool
  tables.

Tests: `tests/test_wanted_sources.py` (154): every reason; the corpus's record, a redirect and a
snippet; the entries, their order and their spellings; the section, singular and plural, and its
links; the question's text at each point; the folder; reading `supplied/`, a link, an oversized file,
redaction, the window, a changed file, a PDF in the child; `read_source`'s paging and its
advertisement; the answer's decoding; whole runs through the pass doubles, a failed fetch arriving as
a real tool result: proceed, a supplied file redrafting, a note, nothing new, a retry that answers,
fails, or is refused by policy, nobody to ask, unattended, the folder refused, the record closing the
run, both points, re-grounding only the citing claims, once per point and on resume; the resume point;
the file and the draft's mark; the TUI's modal, its buttons, Enter, Escape and its wait; the TUI's
flag; the CLI's prompt, flags, precedence and channel; the setting; and the wiring a whole run
reaches: a redirect `_translate` notes, each answer saved under the stage before, only the citing
claims grounded again, an ensemble redraft keeping its own candidates, and a resumed run reading its
files back and reusing its answers. Existing tests grew rows for the new kind, screen, flag, tool
and keys. A hundred and eight mutations, one per line that carries a decision, were each killed by
a failed assertion. The first pass left three alive, all gaps in the tests: no error text put a
port, three digits that are not a status, before the status; the non-fetch failure the corpus
refuses had no URL, so it was refused for the wrong reason; and the draft's citation was already
in normalised form. bandit's B107 (a parameter named `pass_id` with a default, read as a
password) was renamed away rather than baselined.

### Built (batch 287)

- **`core/reasoning/wanted_sources.py`**: `NOT_FOUND`, `not_found` and `grouped` (WT10, shared by the
  question and the scout's report); `identifiers`, `match` and `MATCHING` (WT8), and `Supplied.url`
  with `stands_for` in its record; `scout_report` and `scout_line` (WT2).
- **`core/reasoning/source_corpus.py`**: `add_supplied(url=)`, the copy under its address.
- **`core/reasoning/orchestrator.py`**: `scout=`; the scout's stop after Pass 1 and its resume at the
  question, the question now opening Pass 1's second attempt; the corpus for each candidate (WT7); the
  match on each answer and on resume (WT8); `_retry_fetches` in a pool (WT9); and `citing`, below.
- **`core/reasoning/resume.py`** (`scout` in the point, `ResumePoint.scout`, the listing's and the
  refusal's words), **`pipeline_storage.py`** (`SCOUTED`, resumable, `finished_at`), **`base.py`**
  (`PipelineRun.scouted`), **`output_writer.py`** (a scout's files) and **`annotated_draft.py`**
  (`shown_report` shows a scout's list).
- **`main.py`** (`--scout`, its refusals, the header line), **`tui/app.py`** (`/research --scout`,
  `_split_flag`), **`tui/screens.py`** (the picker's words); **`config.yaml`** and
  **`config_schema.py`** (`wanted_sources_retry_parallel`).

**Found while testing it, and fixed: after Pass 3a, the claims to ground again were read after the
answer.** Batch 286 picked them as the claims citing a source still wanted once the answer was in, so
an answer that made a source readable -- a retry that answered, and now a file matched to its address
-- left its claims out, and none was grounded again; WT8's own test found it, with
`quote_verified` still `None` on a claim whose copy the run held. The claims the question lists are
now recorded as it is asked (`citing` in the answer's record, saved in the resume point), and those
are the claims grounded again.

Tests: `tests/test_wanted_sources.py` grew from 154 to 253: the 404's words, order and heading; what an
address is known by, each way a file matches (a DOI in capitals and an old arXiv id among them), the
first page's limit, both kinds of ambiguity, and the note and record; the copy under its address, a snippet and an abstract replaced, a fetched page
kept, the cap; a matched file in a whole run after the draft and after grounding, with the claim
checked against the copy beside one that is not matched, an ambiguous one, a retry that answers
grounding its claims again, and a resume holding the copy again; the retry's width, its threads, its
order, its context, a fetch that raises and a refusal; a candidate's failure and later answer; the
scout's stop, status, point, folder and report, its files and shown report, and refusing a resume;
resuming it attended, told to proceed, with nobody to ask, unattended, with an empty folder and with
nothing wanted, beside a full run that reads nothing unasked, and with no folder; one stopped before
its draft; a point whose flag is not True, a stand-in's included; the point's
flag; the listing; and both shells' flag, refusals, header, usage and splitter. `test_cli.py` grew
by four: the census row, the refusal in chat, the refusal with `--resume`, and the launch. Existing
tests whose contract changed are listed in `tests/BREAKING_CHANGES.md`.

### Gap register (§113)

- **Matching is by identifiers only.** A file named otherwise and holding no DOI or arXiv id on its
  first page (a preprint under another title, a scan with no text layer) is read as it is and cited
  by its name; an ambiguous one is left to the pass.
- **A scout knows only what the draft fetched.** Pass 1's draft cites by name, so a scout's list has
  no cited sources in it; what grounding wants is asked on the resume, after Pass 3a.
- **A scout's report is replaced when its resume finishes.** The list stays in the trace and in
  `wanted_sources.json`'s questions, and the resumed run's record is the run's whole one.
- **Bounds.** Past 200,000 characters a supplied file is not held, the corpus keeps its first 20,000
  (§106's limit, for fetched pages too), and a file under 16 characters is readable but not in the
  corpus.
- **A 404 is still wanted.** WT10 words and orders it; nothing tells a moved paper from an address
  the model made up.
- **The hosted demo** shows the question, and nobody there can put a file in the server's folder, so
  a scout there has nothing to resume with.
- **The link test is skipped on Windows** (creating a link needs privilege there); CI runs it on
  Linux.
- **The wiki** (a separate repository) does not yet describe `wanted_sources.json`, the question,
  `supplied/`, `--unattended` or `--scout`.

---

## §111. Claims that know what they rest on

**Proposed 2026-11-20 in `ROADMAP_v3_researcher_feedback.md`. DG1 and DG2 accepted by the owner and
built in batch 300 (2026-11-30), with the owner's DG4-DG7, which settle what the proposal left open,
and DG8-DG10, the claim graph page the owner asked for while it was built. DG3 -- whether a premise
floor routes a claim to 6a or caps its tier -- stays a proposal there, gated on §115.** The
researcher asked whether claims are stored as a dependency graph, so that a claim's confidence could be
computed from what it depends on and the graph's consistency tested mechanically. While it was built
the owner asked for the graph to be drawn: what claims rest on what, and the sources beneath them,
including the ones the run cited and could not read, shown and labelled, generated by code from the
annotated claims rather than by a model each time. The proposal's §111 is this section; the feedback
document now points here.

### What the code did (main `34c4c4f`, 0.3.33)

- **Claims were a flat list.** `Claim` held `id`, `text`, `type`, `entities` and `source_span`, then
  the fields each pass fills, and nothing recorded which claims a claim used as premises. The thread's
  "local and global claims" were a phrase in a DEVLOG ruling, not a structure.
- **A conclusion's warrant was out of sight.** A `synthesis` or `speculative` claim is capped at 0.65
  and never grounded, whatever the factual claims it combines scored; a reader who rejected one of
  those had no way to find the conclusions that rested on it but to reread the draft.
- **Measured on the two stored runs with an output folder in the owner's checkout** (counts only):
  9 claims, all factual; and 81 claims, 77 factual and 4 synthesis. Neither records a premise, being
  older than this section. The page below draws each from its artifacts, in 1 ms and 5 ms, the larger
  as 158 KB.

### Decisions (DG1, DG2, DG4-DG10)

| # | Decision |
|---|---|
| **DG1** | **Pass 2 records `depends_on`: the ids of the claims each claim uses as premises.** `claim_extraction.md` asks for it on every claim, an empty list for a claim resting on no other, and its example shows one link; a claim may rest on a claim another ensemble candidate asserted. The payload boundary types it as `entities` is typed: a list, of strings, not required. `Claim` gains the field, JSON-native, so no `vars(c)` site moves; a resume point written before it reads as no links. |
| **DG2** | **The premise floor and `rests_on_weaker` are computed in code and shown, never scored.** The floor is the lowest tier beneath a claim; a claim tiered above it says so, naming the weakest claim and the way down to it. `/claims` in both shells and each claim's entry in the annotated draft show it through one function, `claim_graph.describe`, so they cannot disagree. Nothing is subtracted and nothing is routed. |
| **DG4** | **A link naming no claim of the run, or the claim itself, is dropped and traced, and the claims stand** (owner: drop and trace, over the proposal's refusal at the boundary). B5's rule: a model that gets most links right must not cost a run another Pass 2, and a link changes nothing but what a view shows. One trace line after Pass 2's names the first three and counts the rest. A repeated link is kept once without a word. A link of the wrong type is still refused at the boundary. |
| **DG5** | **Every later pass is shown the links** (owner: they see it). `depends_on` rides in `vars(c)` into 3a, 3b, 4, 6b, final synthesis and the §20 reviewer like every other field. No pass's prompt mentions it. |
| **DG6** | **The floor is derived when a view is drawn, from the tiers the run ended with, and is never a field of the claim** (owner, over the proposal's "after Pass 5"). 6b's rounds, gate D2 and the §20 review all change tiers after Pass 5, so a stored floor would need recomputing after each. `02_claims.json` carries four keys per claim derived as it is written: `premise_floor`, `premise_path`, `rests_on_weaker` and `premise_cycle`. |
| **DG7** | **The floor follows the whole chain, and no floor is taken through a cycle** (owner: the whole chain, over direct premises only). A rests on B (HIGH), which rests on C (LOW): A's floor is LOW, at C, through B. The lower tier wins; between equal tiers the shorter path, then the premise listed first. Claims that rest on each other are one strongly connected component: the cycle is said in Pass 2's trace and in every view, no floor is taken along a link inside it, and links leaving it still count. A premise with no tier sets no floor and passes on the one beneath it. |
| **DG8** | **`claim_graph.html` draws the claims, what each rests on and the sources beneath them** (owner's request; built in this batch, self-contained, written and linked, each the owner's choice). The layout is computed in code and drawn as inline SVG: sources in the first column, once each by normalized URL, and each claim one column right of the deepest claim it rests on, each column ordered by two barycentre sweeps with ties in claim order. A cited source the run did not read in full is drawn dashed with why; one it could not read that no claim cites is listed under the drawing. A table under it carries every claim's tier, text, premises, floor and sources, so the page says everything with its script off. Every run but a scout writes it beside its artifacts; `report.md`'s first line and the annotated draft's introduction link it. A page that cannot be drawn is replaced by one that says so, with a warning (#81). |
| **DG9** | **The page runs one script of its own, and nothing else** (owner: a small inline script). Clicking a claim lights everything it rests on and its sources, and, fainter, what rests on it, and opens a panel with its text, premises, floor and sources; clicking a source lights the claims citing it. Every string a model or a page wrote is escaped, only an http or https URL becomes a link, the data the script reads is a JSON block with `<`, `>` and `&` escaped, and the script builds its panel with `textContent`. The Content-Security-Policy allows the page's own style and script by SHA-256 and nothing else, so nothing is fetched when the page opens. |
| **DG10** | **The page is dark by default, and light is one click away** (owner, during the batch). The default ignores the system's preference. A switch in the heading, shown only once the script runs, changes it, and the browser remembers the choice where it lets a page store one; the page works the same where it does not. |

DG1 and DG2 are the proposal's, accepted with what DG4, DG6 and DG7 settle. DG4-DG7 are the owner's
answers to this batch's four questions, DG8 and DG9 to four more about the page, and DG10 the owner's
request after seeing it.

### What §111 deliberately does not change

- **Any score, tier, route or count.** Pass 5, the gates, 6a, 6b and the review read what they read
  before; the same claims with and without links end on the same tiers and breakdowns.
- **The prompts after Pass 2.** They are shown the field and told nothing about it.
- **The report.** Final synthesis is handed the links with the claims and asked nothing new; the
  report gains only the link to the page in its first line.
- **A stored run.** One written before this batch has no links, and every view reads it as before.

### Built (batch 300)

- **`core/reasoning/claim_graph.py`** (new): `clean_edges` and its trace lines (DG4), `cycles`,
  `derive` (DG2, DG6, DG7) and `describe`.
- **`core/reasoning/claim_graph_page.py`** (new): `render`, `POLICY`, `link_target` and
  `failure_page` (DG8-DG10).
- **`core/reasoning/base.py`**: `Claim.depends_on`. **`orchestrator.py`**: the allowlist, and Pass 2's
  cleaning and trace lines before its resume point. **`payload_validation.py`**: the field's types.
  **`prompts/claim_extraction.md`**: the field, its example and the ensemble sentence.
- **`core/claims_view.py`** and **`annotated_draft.py`**: `describe`'s lines; the draft's introduction
  and `LINK_LINE` link the page. **`output_writer.py`**: the page, before the reports, and
  `02_claims.json`'s derived keys.
- **`tests/test_claim_graph.py`** and **`tests/test_claim_graph_page.py`** (new), and
  `test_orchestrator.py`'s allowlist pin.

### Gap register (§111)

- **The links are unmeasured.** No live run has extracted them: how often Pass 2 links and how often
  a link is right is §115's to measure, and DG3 waits on it. A link to a claim about the same subject
  that is not a premise passes every check here, as long as the id exists.
- **Pass 2's prompt is longer**, so every run's extraction may differ a little from before; §115's
  run-to-run variance (ME1) would say by how much.
- **`/graph` is deferred** (owner). The page is reached through its file and the links to it; nothing
  in either shell opens it.
- **A large run draws a large page.** Nothing collapses, filters or searches it; the 81-claim run is
  158 KB.
- **A cycle member's floor ignores the rest of its cycle**, by DG7: a claim resting on a LOW claim that
  rests back on it shows only what lies outside the two.
- **A link across ensemble candidates is marked, not judged.** Whether one candidate's conclusion may
  rest on another's premise is left to the reader.
- **The page's script is checked by hand.** The suite reads the script's text, the policy that pins
  it and the data it is handed; what it does in a browser -- the lighting, the panel, the switch and
  its stored choice -- was checked in a browser on synthetic runs of 7 and 40 claims, and no test runs
  it.

---

## §110. The draft you can read, with its checks on it

**Proposed 2026-11-20 in `ROADMAP_v3_researcher_feedback.md`; AD1 and AD2 accepted by the owner and
built in batch 285 (2026-11-23). AD3 stays a proposal there, gated on §115.** The researcher reads
the raw Pass 1 draft and finds `report.md` hard to use: the draft sets its assumptions out one at a
time, so a reader can reject one and know which conclusions to drop, while in a synthesis each point
leans on others out of sight and the subtle problems compound. The owner kept the unannotated draft
exactly as it is: every run still writes `01_raw_response.md` (or `01_candidate_N.md`). The
proposal's §110 is this section; the feedback document now points here.

### What the code did (main `e642b22`, 0.3.27)

- **Final synthesis never saw the draft.** `_synthesis_input` hands it the query, the claims as JSON
  and the coverage gaps, and `final_synthesis.md` asks for a report that does not talk about the
  claims, so the report rebuilt from a flat list a structure the draft already had. `report.md` was
  that text and §105's section.
- **Nothing put a claim back where it was made.** Every claim carries Pass 2's `source_span`, which
  `claim_extraction.md` asks for as an "approximate location or quote from the raw response". It
  reached `02_claims.json` and the later passes' input, and nothing compared it with the draft.
- **Measured: how often a span can be found in its draft**, on the two stored runs with claims on the
  owner's machine, 90 claims (counts only; the runs' text stays there):

  | the span, matched to the draft | claims |
  |---|---|
  | verbatim | 33 |
  | once whitespace runs, quotes, Markdown marks, dashes and case are set aside | 42 |
  | by every fragment either side of an ellipsis | 9 |
  | by one such fragment | 1 |
  | by one verbatim run of most of the span | 1 |
  | not at all | 4 |

  The four were written in different notation from the draft's (mathematics the draft set as
  LaTeX), or reworded. Placed in order, the claims ran forward through the draft with 2 steps back in
  66, and one span occurred twice. The 81-claim run's annotated draft renders in 0.16 s.

### Decisions (AD1, AD2)

| # | Decision |
|---|---|
| **AD1** | **Every research run writes `01_annotated_draft.md` in code, beside `01_raw_response.md`, which is unchanged** (owner). It is the draft, each surviving candidate under its own heading in ensemble mode, with every claim marked where it was made: the claim's id and tier as a code span, `` `c012 LOW` ``, at the end of the sentence its span ends in (owner: this short mark, over the reason inline and over Markdown footnotes). A span is placed by the first of three steps that answers: normalised, which places a verbatim span too; the fragments either side of an ellipsis; one verbatim run covering most of the span (60%, and at least 20 characters). A span that occurs twice is the one after the claim before it, and a claim is looked for only in the candidates that asserted it. A mark never goes inside a code span or a fenced block (it follows the fence, on a line of its own) and never past a table cell's closing `|`. After the draft, one entry per claim in the order they were made: id, tier, score and type, the published text, the first statement when it differs, the rounds when they ran out, what limited a flagged claim (§105's reason, with the weights the run was scored with, which the run now keeps), grounding, the critic's findings, what it rests on, the candidates that asserted it, and its sources with their titles. A claim no step places is listed after them under a count, with what Pass 2 recorded, so a placement failure is never silent |
| **AD2** | **`report_style` in `config.yaml`, `synthesis` as shipped or `draft-first`** (owner: the synthesis stays the default). Under `synthesis`, `report.md` is the synthesis, opening with a link to the annotated draft. Under `draft-first` it is the annotated draft, the synthesis is `report_synthesis.md`, and every shell shows the annotated draft as the run's report: the TUI's answer, `/copy report` and `/copy all`, and the CLI's printout (owner), through one function, `annotated_draft.shown_report`. `report.pdf` renders whatever `report.md` is. A draft that cannot be rendered is skipped with a warning and the synthesis is the report, whatever the style (#81). Not an authority key: it names one of two files the run already wrote |

AD1's mark and AD2's default and shells are the owner's choices; the rest of AD1 is the proposal's,
with the placement ladder taken from the measurement above.

### What §110 deliberately does not change

- **The synthesis, its prompt and its input.** AD3, handing final synthesis the draft's outline,
  changes the report's text, and §115 gates such a change.
- **`01_raw_response.md` and `01_candidate_N.md`**, byte for byte.
- **The database.** The annotated draft is derived when the files are written, from the claims and
  the draft the run holds, and is not stored. `PipelineRun.confidence_weights` is in-memory working
  data, like `source_documents`; a resumed run resolves its own at its start.
- **Coverage gaps are not in the annotated draft, nor is "Where the evidence is thin".** Pass 3c has
  not seen the draft (its prompt says so), so its gaps are what a complete answer would need rather
  than what this draft left out, and listing them under the draft as omissions would say something
  untrue. Every flagged claim's reason is in its own entry.
- **No model call**, here or anywhere the files are written.

### Built (batch 285)

- **`core/reasoning/annotated_draft.py`** (new): the placement ladder, where a mark goes, `render`,
  and `shown_report`.
- **`core/reasoning/output_writer.py`**: `_write_reports` writes the annotated draft and the report
  for the style; the PDF renders `report.md`.
- **`core/reasoning/base.py`** and **`orchestrator.py`**: `PipelineRun.confidence_weights`, set where
  the pipeline resolves the weights once.
- **`config.yaml`**, **`config_schema.py`** (`ReportStyle`) and **`CONFIG_ARCHITECTURE.md`**:
  `report_style`.
- **`main.py`** and **`tui/app.py`**: `shown_report` at the CLI's printout, the TUI's answer,
  `/copy report` and `/copy all`.

Tests: `tests/test_annotated_draft.py` (63): each placement step and its bounds, on drafts built so the steps after it cannot answer instead; a repeated span; where a mark goes after a sentence, a quote, in a table row, past a code span and after a fence; marks that only add; every line of an entry; the ensemble sections; both styles on disk and in the PDF; a draft that cannot render; the CLI's printout, `/copy report` and `/copy all`, and the TUI's answer under each style; and the run keeping its weights. Sixty-six mutations, one per line that carries a decision, were each killed by a failed assertion. The first pass left four alive, all gaps in the tests: a dash and a re-wrapped line were each placed anyway by the longest-run step, so those tests now split the span in the middle; the code-span test never put a sentence end inside one; and a multi-line claim was caught only by its first-statement line.

### Gap register (§110)

- **Placement is approximate, as the span is.** A span Pass 2 reworded or wrote in other notation is
  listed unplaced. A short span that also occurs before the claim before it is placed at the first
  occurrence after that claim, which is usually right and can be wrong.
- **Only code, fences and table cells are avoided.** A mark can land inside display mathematics or
  an HTML block, as any text added there would.
- **A draft with CRLF line ends** gets an LF before a mark that follows a fenced block.
- **A run stored before this batch has no annotated draft**, and nothing renders one for a stored run
  from the shells.
- **The wiki's Research Runs page** (a separate repository) does not yet describe the annotated
  draft or `report_style`.

---

## §108. A research pass you can watch

**Proposed 2026-11-20 in `ROADMAP_v3_researcher_feedback.md` and accepted by the owner. PW1-PW4 were
built in batch 282 (2026-11-22), with two additions of the owner's (PW6, PW7); PW5 in batch 283, the same day.**
The researcher's sharpest complaint about the TUI: nothing said how active a run was or what it was
doing, the panel showed a pass with a rising count while the pass's own view showed no text, and the
thinking they most wanted to read was never shown. The proposal's §108 is this section; the feedback
document now points here.

### What the code did (main `6e965e5`, 0.3.24)

Measured on the real loop with only the model scripted, and the suite's fake storage. A pass streamed
40,000 characters of thinking and then 3,000 of text:

| what a watcher could see | while it streamed |
|---|---|
| `pass_activity` events | one, reading 2,000: thinking was counted nowhere |
| the pass's thread, all its viewer reads | one row, the pass's task, until the call ended |
| a finished research row | no thread to open: 0 armed spans |

- **Thinking was not activity.** `_translate` left it out of `pass_activity` on purpose (§38 O5), and
  said to "flip it here if that turns up in a real run". It did.
- **A view reads the archive, which holds finished steps.** D20 persists an assistant turn once its
  call returns, so a pass thinking for ten minutes, or a subagent writing its first answer, showed
  nothing in its view. Background subagents had the same gap.
- **A finished pass could not be opened from the TUI.** Its agent-panel row left when it ended, its
  research row was armed with nothing, and a pass's thread has no parent link (§47, "a pass is a
  child of the RUN"), so ctrl+g's stored-run tree never lists it.
- **A finished subagent left the agent panel the moment it ended**, which batch 258 had already fixed
  for shell sessions.
- **The CLI counted output only**, and printed nothing while a pass waited on the model, because the
  pipeline is blocked in the read and the loop over its events has nothing to print.

### Decisions (PW1-PW7)

| # | Decision |
|---|---|
| **PW1** | **Thinking is pass activity, as its own figure.** `pass_activity` carries `thinking` beside `chars`; each announces once it has grown 2,000 characters since its last announcement, and the event carries both totals. `chars` stays output only. Both shells show it. This amends §38 O5's "not counted" half; its other half, that `chars` means output streamed, stands |
| **PW2** | **The view of every run streams the step in progress** (owner: every run the viewer opens, not research passes only). The loop writes a per-run record in memory, `core/live_runs.py`, for every run but the conversation's own, whose stream is the transcript: the step's text and thinking, when its last byte came, the tools running, and the provider's token counts. The viewer reads it on its poll and appends what is new through the transcript's own streaming path; a step that lands, is retracted or starts again is repainted from the archive. It never enters the main transcript or any model's context, so D6 and `agent_activity`'s lifecycle-only rule are unchanged. A step keeps its last 200,000 characters of each, and the view says how many came before them. As a run ends the view reads once more |
| **PW3** | **A running pass row says how long, what, and how much** (owner: all the figures on the row). Under the pass's name: `6m40s · 3 tools`; the state, `waiting 1m05s` while a call is out with no byte of it yet, `fetch_url 12s` while a tool runs (`+2` for a group), `last byte 2s` while it streams; `12k written`; `40k thought`; `41k in · 9k out`. The elapsed time and the figures come from the panel's events, the state and the tokens from the pass's live record. Measured for the sidebar's 18 cells: the owner's `12k · 40k thought` was 19 at this indent with ordinary figures, so written and thought take a line each. A run that fails or is abandoned resolves the pass it was in as failed, so no row counts on for a pass that is over |
| **PW4** | **Every research row opens its pass, running or finished** (owner, over the proposal's five passes kept in the agent panel, which would drop a run's earlier passes). **The agent panel keeps the five most recent finished subagents** under the running ones, marked `☑` for a run that returned and `☒` for one that raised, and they open on a click, as batch 258 keeps sessions. A research pass and a harness run (compaction, the reviewer) are not kept there. `AgentActivity.exit` says how the run ended |
| **PW5** | **A run's and each pass's calls, tokens and wall time are kept by the run, stored on its record, and shown in the trace, the research panel and `/usage --run`** (built in batch 283). The owner chose each place. **Stored** on the run record, a new column `usage_json` checkpointed with the others, the failure path included, so a figure outlives the process that counted it. A resume adds to it. The time between a failure and its resume is not counted. A run stored before this batch says "not recorded". **The trace** gets a line as each pass ends, `Pass 2 used 1 call, 12s; ANTHROPIC model-a: 12,000 in (4,000 cache read), 800 out.`. A pass that failed or was stopped says so. The run ends with its total, a line per model when it used more than one. Both shells print the lines as they come, and trace.md has them. **The panel's foot**: `run 14m02s`, `11 calls`, `132k in · 9k out`, with each model's name and figures when the run used several. The calls and tokens are those of the passes that have ended; the time counts on. **`/usage --run <id>`** (the owner's form, matching `/research --resume`) prints each pass, then the run, as `/usage`'s four rows per model. A bare `/usage --run` opens a picker of every stored run in the TUI and lists them in the CLI. UF7 holds throughout: no figure adds two models |
| **PW6** | **Every running row of the sidebar spins** (owner's addition): research passes, agent runs and background sessions cycle the six-dot braille spinner `⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏` in place of `▸`, so running looks the same in all three. **Four frames a second** (owner, once measured: in the mounted app ten frames a second cost 3.9-8.8% of a core against 1.8-2.0% idle; four, 1.8-2.0%). The still `▸` with `tui.animations` off. One timer for the three panels, running only while one of them has a running row; a tick lays the sidebar out again only when a line's width changed |
| **PW7** | **The CLI says when a pass has waited on the model** (owner). Its activity line gains the thinking figure (`.. 12k chars · 40k thought`), and a pass that has gone a minute with nothing arriving from the model prints `.. waiting 1m00s for the model`, then again every five minutes. A ticker thread prints it, reading the pass's live record, since the pipeline itself is blocked in the read. A long tool call prints nothing new: its `>` line already said what is running |

PW1, PW2's design, PW3's lines and PW4's subagent half are the proposal's. PW2's scope, PW3's layout,
PW4's research-row half, PW6 and PW7 are the owner's choices; PW6 and PW7 are new. PW5's storage, its
foot, its trace lines and the `/usage --run` form with a picker are the owner's (batch 283); its line
reads `used` where the owner's preview had a colon, for the reason under Built (batch 283).

**Amended by §102 (batch 284, MW3).** PW2's record now covers the conversation's own run as well,
PHASE-ONLY: its phase, tools and last byte, and none of its text, which is still the transcript's.
It is forgotten when the turn ends, so a chat never pushes a pass out of the ended records. Both
shells read it to say a chat turn is waiting on the model.

### What §108 deliberately does not change

- **`LoopEvent`.** It has seven fields and a test fails at an eighth (P1), so there is still no step
  event. The state line comes from moments the loop writes into the live record, not from events.
- **D6.** What crosses back to a parent is still one distilled answer. The live record is read by
  display code only, as a session's output buffer is (SS14).
- **The archive is the record.** A live step is drawn until the archive has it, then replaced by it.
- **The main transcript.** A pass's text still never enters it: seven of the ten passes write JSON,
  `_translate`'s reason.
- **`pass_activity`'s throttle**, 2,000 characters.

### Built (batch 282)

- **`core/live_runs.py`** (new): `Registry`, the process's `runs`, and `duration()`. A step's text is
  a deque of chunks, so a delta costs an append rather than a copy of everything before it.
- **`core/loop.py`**: `_run` opens the record (`watching`, the conversation excluded) and ends it
  however the run ends; `_run_steps` writes at a call going out, each delta, a retraction, a step
  persisted (with its usage), and a tool group starting and settling.
- **`core/agent_activity.py`**: `exit(span, ok)`; `span()` passes False for a body that raised or
  was closed.
- **`core/reasoning/orchestrator.py`** and **`events.py`**: `_Streamed` counts thinking, and
  `pass_activity` carries `thinking` (PW1).
- **`main.py`**: `_activity_line` and `_ModelWait`, the ticker (PW7).
- **`tui/widgets.py`**: `SPINNER_FRAMES`, `running_mark`, `update_sized`; `ResearchProgress` rows
  are `_PassRow` objects with a thread, a start and a thinking figure, bound by `bind_thread`, armed,
  clickable, ticked, and resolved by `run_ended`; `AgentPanel` draws `finished`; all three panels
  `tick`.
- **`tui/app.py`**: `TuiActivity` keeps the finished subagents and `AgentStackChanged` carries them;
  a pass span binds its research row; `_sync_sidebar_timer` and `_tick_sidebar`; the viewer's
  `_draw_live_step`, its poll, and the last read as a run ends.

Tests: `tests/test_watching_a_pass.py`. The live record's phases, counts, offsets, cap, retirement
and revival; the real loop writing it from inside the scripted stream, for a pass's thinking and
text, a tool group and the gap after it, a retracted attempt, a retry's wait, a subagent, and the
conversation left out; PW1's figures,
the measured shape and a corrective retry; the CLI's line and waiter; the pass row by case and at the
width; finished rows; the spinner's cells and frames; the sink's five; and in the mounted app the
binding, a click on a finished pass, the clock and the events that drive it, a growing panel laid out
again, a failed run, and the live view's append, repaint, a step retracted between its reads,
thinking toggle, cap note and last read. The mutation result is in `DEVLOG.md`.

### PW5: what the code did (main `5cc37e7`, 0.3.25)

Measured on the real loop with only the model scripted, inside a shell's usage ledger, for a run of
eleven calls:

| where a run's figures could be read | what it held |
|---|---|
| `/usage` | one "research passes · 1 run, 11 calls" block, summed over every pass |
| the stored run record, its trace and trace.md | no token, call or time figure (16 trace lines) |
| a finished research row | its name |
| `core/live_runs.py` | each pass thread's calls and in/out, in memory, the last 32 runs, no cache rows |

### Built (batch 283, PW5)

- **`core/usage_view.py`**: `RunUsage`, a run's tally by pass label and then by (provider, model),
  locked, with `to_dict`/`from_dict` for the stored form and `base_seconds` for a resume's earlier
  part. `record` adds every call to the run being tallied as well as to the shell's ledger, the two
  independent, so `--mode research` keeps its totals with no ledger. `enter_run`, `enter_pass` and
  `leave` set and restore the ContextVar by value, not by token: the pipeline is a generator a
  quitting shell can close from another context, where `ContextVar.reset` raises. A pass's children
  take its label with the copied context (UF9's route). `pass_line`, `run_total_lines`,
  `run_report_lines`, `parse_args` and `is_usage_line`.
- **The line reads `Pass 2 used 1 call, 12s; …`**, where the owner's preview had `Pass 2: 1 call`.
  Measured: a line that begins `Pass 2:` is the pass's result to every reader of a trace by prefix,
  the resume of a run recorded before §98 among them (`Pass 6b: ` is one of its stage prefixes),
  and the colon form broke eight tests that ask what a pass reported.
- **`core/reasoning/orchestrator.py`**: `_Counted`, one run of one pass, made as `_run_pass` and
  `_run_pass_with_json_retry` start and settled once, as finished, failed or stopped. `_Progress`
  holds the run's tally, refreshes `run.usage` before every write of the record, and announces a
  `usage` event when the per-pass figures changed. The pipeline enters the run's tally, carried on
  from the record on a resume; ends a finished or failed run with its total; shows a failed run's
  last lines before the error; and stores an abandoned run's figures on `GeneratorExit`. The review
  stage counts under `Review`, with the reviewer's time only.
- **`core/reasoning/pipeline_storage.py`**: `usage_json` (the eighth data column), written by
  `update_pipeline_run`, read as `usage`, and `list_pipeline_runs` for the picker.
  **`resume.py`**: `_run_from` carries the stored figures; `find_stored_run` and `RunNotFound`, over
  `find_run`'s matcher, which lists runs only for a prefix.
- **`core/reasoning/review.py`**: the reviewer's trace leaves the figure lines out.
- **`core/reasoning/events.py`**: the `usage` kind and its field.
- **`tui/widgets.py`**: the research panel's foot. **`tui/screens.py`**: `UsageRunPickerScreen`, the
  resume picker's dialog through a shared `_RunPicker` mixin. **`tui/app.py`**: the `usage` event
  reaches the panel, and `/usage --run` with its picker. **`cli_commands.py`**: `/usage --run` and
  its listing. **`core/commands.py`**: `/usage [--run [run-id]]`.

Tests: `tests/test_run_totals.py`. The tally's rules: the pass running, a run no shell counts, a
call between passes, a child on another thread, a pass run twice, the stored form's round trip and
every unreadable shape. The lines, exact: one model and two, unreported and partial rows, a pass
that failed or was stopped, the run total, the report, a run stored before this batch, the query
made safe, and which lines are figures. The pipeline on the real loop with a clock the scripted
model moves: a line per pass and the total, the record against the trace and the events, one
event per pass, a corrective retry, a failed run, an abandoned one, a resume adding to its run, and
ensemble candidates on two models. The review's time. The record, the whole id that reads no
database, and the prefix. The foot, exact, at the width. Both shells' `/usage --run`, the picker
and its cancel, and the CLI ignoring the event. On real SQLite, in `test_storage_e2e.py`: every
status listed newest first, the limit, and an old run reading `{}`. The mutation result is in
`DEVLOG.md`.

### Gap register

- **The panel's foot counts the passes that have ended.** A running pass's calls and tokens are on
  its own row (PW3) until it ends; the foot's time counts on.
- **A call made after a run's last checkpoint is in no stored figure**: a background subagent a pass
  started that is still running when the run ends.
- **A hard kill keeps the figures of the last checkpoint.** A quit closes the run and stores the pass
  it stopped in; a killed process reaches no handler.
- **The review's time is the reviewer's.** Its consent walk waits on a person, and that wait is in the
  run's time and not the review's.
- **No row for thinking tokens.** The figures are `/usage`'s four, the provider's own counts, and every
  provider counts thinking as output.
- **`/usage` itself still sums a thread's research passes** into one section, as §97 built it;
  `/usage --run` is where a run is split by pass.
- **The shell's decision model** (§56) is called over its own client, so it is in no figure, as it
  is in no `/usage`.
- **The live view draws a step's thinking and then its text**, each where the last poll stopped. A
  step that interleaves them is drawn grouped until it lands, when the archive's order replaces it.
- **The view polls once a second**, so streamed text arrives a second at a time, and a stream's
  last part-row is held until it completes, as in the chat.
- **`☑` is a subagent that returned**, a stopped (§61) or step-limited one included; `☒` is one
  that raised.
- **The research panel still shows the last 16 rows** (§26's window), so the earliest passes of a
  long run scroll out of the panel and cannot be clicked there.
- ~~**The CLI's waiting line is for research passes.** A CLI chat turn waiting on the model prints
  nothing until it answers.~~ Closed in batch 284 (§102, MW3): a chat turn prints it too, and the
  TUI's prompt border says `waiting 4m12s`.
- **The wiki's user guide** (a separate repository) does not describe the sidebar's new figures.

---

## §107. OpenAlex with a key and a backoff

**Proposed 2026-11-20 in `ROADMAP_v3_researcher_feedback.md`; OA1 and OA3 accepted by the owner and
built in batch 288 (2026-11-26), with two decisions of the owner's the proposal did not have (OA4,
OA5). OA2, a per-host pace, stays a proposal there.** The researcher turned on `scholar_lookup` and
asked whether the harness backs off, since some services block a client for a day without it. It
did not: every failure was retried twice at once. Measuring that found a worse defect, which the
proposal did not have: a cited DOI OpenAlex has no record of turned the lookup off for the rest of
the run. The proposal's §107 is this section; the feedback document now points here.

### What the code did (main `87ecbe1`, 0.3.29)

Measured by driving the real `ScholarLookup._http_get`, with only `_net_common.get` replaced by a
stand-in that returns real httpx responses:

| OpenAlex answers | requests | the lookup after it |
|---|---|---|
| a 404 for one cited DOI | 3, in the same instant | off for the run: the next indexed paper got None, with no request |
| a per-second 429, then 200 | 2, in the same instant; `Retry-After` unread | on |
| a `daily_budget` 429 | 3 | off, with a cause naming no reset time |
| a 503, three times | 3, in the same instant | off |

- **The status was raised, not read.** `_http_get` called `raise_for_status()`, and `_get` retried
  every exception `scholar_max_retries` times and then set `failed_reason`, which makes `usable`
  False. The comment beside it said a 404 "is not an outage"; the code treated it as one.
- **The test named for the 404 passed for a reason that does not ship.**
  `test_an_unindexed_doi_returns_nothing_without_disabling_the_lookup` injected a `fetch` that raised
  a RuntimeError, which skips `_http_get`, and asserted the return value, never `usable`.
- **The cause line quoted httpx's error**, which names the whole request URL with its query string,
  so a configured `scholar_mailto` reached the run's trace.
- **No key could be set.** OpenAlex has required one since 2026-02-13. Its documentation, read
  2026-11-25: a 429's JSON `reason` is `requests_per_second` for the per-second limit (with
  `Retry-After`, usually one second) or `daily_budget` for a spent day, which resets at midnight UTC;
  a key goes in the `api_key` parameter or `Authorization: Bearer`, read alike; a 4xx or 5xx costs
  nothing. Measured live and keyless on 2026-11-26: an unindexed DOI is a 404, `{"error": "Not
  Found", ...}`, at zero cost, and this address's day is `x-ratelimit-limit-usd: 0.1`, with
  `x-ratelimit-reset` counting down to midnight UTC. The documentation's two pages say $0.10 and
  $0.01 for keyless use; a free key's day is $1.

### Decisions (OA1, OA3, OA4, OA5)

| # | Decision |
|---|---|
| **OA1** | **`OPENALEX_API_KEY`, held by the harness and sent only as a header, only to `api.openalex.org`** (owner: the header over the documented `api_key=` parameter; one host over whatever `scholar_api_url` names). Read through `env_secrets.get_env_secret`, the environment before `.env`, once per lookup object at its first request, so a run with the lookup off reads no key. Sent as `Authorization: Bearer`, never as a query parameter, so it is in no URL: not one a model chose (the proposal's reason) and not one an error quotes. Only when `scholar_api_url` is https on the default port at `api.openalex.org`; any other host gets every lookup without the key, and the run's trace says so once. httpx drops the header on a redirect to another host, which a test drives through real httpx. A blank value is no key. |
| **OA3** | **`Retry-After` honoured, exponential backoff otherwise, and a spent daily budget ends the run's lookups with one trace line naming the reset** (owner: a new key; a pace counts as an attempt; the reset from the clock, with the key state). Weather -- 408, 409, any 5xx, a transport failure -- waits `provider_errors.backoff_delay(retry, scholar_retry_base_delay_s, retry-after)`, the model calls' own function and jitter: one second, then two, at the shipped 1.0 and two retries. A 429 whose `reason` is not `daily_budget` (none, `requests_per_second`, `first_dollar`, a query-type sub-limit) is a pace: it waits the larger of its `Retry-After`, capped at 60 s as for a model call, and the backoff, and counts against `scholar_max_retries`. Out of attempts, the lookups end for the run, as §45 always did for an outage. A `daily_budget` 429 is asked once and ends them, and `failed_reason` reads, e.g., `OpenAlex's daily budget is spent (keyless; OPENALEX_API_KEY raises it); it resets at 00:00 UTC on 2026-11-26, in 5h12m.` The reset is the next 00:00 UTC by the clock, which OpenAlex documents for every budget, so no header has to be present. |
| **OA4** | **A 404 is no record; a 401 or 403 ends the lookups at once; any other answer is no answer for that request** (owner; new, since the proposal did not have it). A 404 is not retried, leaves the lookup on, and is remembered for `scholar_cache_ttl_s` beside found records, so an unindexed DOI cited by several claims costs one request (owner). A 401 or 403 answers every request alike -- a key OpenAlex will not take, a query shape it refuses -- so it is not retried and ends the run's lookups, and a 401 with a key sent says the key was refused. Any other status outside 2xx -- 400, 410, 422, a final 3xx -- is malformed every time and about that request alone: not retried, not remembered, and the lookup stays on. A refusal of the harness's own, the URL policy beside §53's meter, is not retried either. |
| **OA5** | **The cause line is the harness's own sentence, with no query string in it** (owner; new). A status is read in `_http_get` rather than raised, and reads `HTTP 503 Service Unavailable from OpenAlex for works/doi:10.1234/x`, with a 429's `reason` after it. A transport failure keeps its type and message, with the query string cut from any URL quoted in it, so neither `scholar_mailto` nor any parameter reaches the trace. |

OA1 and OA3 are the proposal's in substance. The header and the one host (OA1), the new key, the
pace's accounting and the reset line's source and wording (OA3), and OA4 and OA5 are the owner's
choices (batch 288).

### What §107 deliberately does not change

- **A per-host pace (OA2).** Nothing paces requests per host, across a run's passes or §100's background subagents.
  It stays a proposal in `ROADMAP_v3_researcher_feedback.md`.
- **The model's own `fetch_url` calls to `api.openalex.org`.** They stay keyless: the key is never
  placed in a URL the model chose. §112's citation tool is the proposal that replaces them.
- **`scholar_lookup` off by default**, `scholar_max_retries` at 2, and `scholar_mailto`, still sent
  only when set.
- **§45's "an outage stays down".** Out of attempts, the lookups still end for the run.
- **The scoring.** No weight, percentile or authority figure moves.

### Measured after (batch 288)

The same stand-in on the branch:

| OpenAlex answers | requests | waits | the lookup after it |
|---|---|---|---|
| a 404 | 1 | none | on; the next paper scored |
| a per-second 429 (`Retry-After: 1`), then 200 | 2 | 1.0 s | on |
| a `daily_budget` 429 | 1 | none | off, `... it resets at 00:00 UTC on 2026-11-27, in 17h31m.` |
| a 503, three times | 3 | 1.0 s, then 2.4 s (jitter) | off, `HTTP 503 Service Unavailable from OpenAlex for works/doi:10.9999/x` |

And live, keyless, through the harness's own lookup: an unindexed DOI then an indexed arXiv paper
was two requests, `usable` stayed True, and the second paper was found.

### Built (batch 288)

- **`core/reasoning/scholar.py`**: `OpenAlexStatus`, read from the response in `_http_get`; the
  rules in `_get`; `_budget_line` and `_utc_now`; `_describe` and its query cut; `_credential`,
  `_key_host_ok`, `KEY_NAME`, `KEY_HOST`; `notices` and `take_notices`; `URLRefused`.
- **`core/reasoning/source_scoring.py`**: `_apply_scholar` writes the lookup's notices to the
  trace, once.
- **`config.yaml`**, **`config_schema.py`** and **`CONFIG_ARCHITECTURE.md`**:
  `scholar_retry_base_delay_s`, a `NonNegativeNumber`.
- **`.env.example`**: `OPENALEX_API_KEY`, the first name in it something reads.

Tests: `tests/test_scholar.py` (135, from 77), through the real `_http_get` with real httpx responses
and `_net_common.get` replaced:
- a 404 asked once, not retried at five retries, remembered (and handed back as None, never the
  cache's marker), and the next paper scored;
- a pace waiting its `Retry-After`, never less than the backoff and never more than a minute, for
  each reason but the budget, and ending the lookups when its attempts run out;
- a spent budget asked once, its line at four clock positions and in each key state, and one trace
  line across two scoring passes;
- 401 and 403 ending at once, and a refused key named; 400, 410, 422 and a final 304 as no answer,
  counted and not remembered;
- 408, 409 and 5xx backing off from the configured base, a recovery, a `Retry-After` on a 503, a
  transport failure, the URL policy not retried, and the shipped base pinned at a second;
- no query string in a cause line;
- the key in a header and never a URL, from `.env` or the environment, blank (from the environment)
  as none, sent for two spellings of the host and withheld from five other hosts with one trace
  line, read once and not at all when off, and dropped on a redirect off the host, through real
  httpx.

The rewritten 404 test keeps its name. `tests/conftest.py` removes an exported `OPENALEX_API_KEY`
from every test. The mutation result is in `DEVLOG.md`.

### Gap register (§107)

- **Nothing paces requests per host** (OA2 is not built): a run's passes and background subagents can still send OpenAlex a burst,
  each waiting out its own 429.
- **A stop does not cut a wait short.** The backoff is about three seconds at the shipped figures, but
  a `Retry-After` can hold a scoring pass for up to a minute before a stop lands. §102's MW4 is the
  model calls'.
- **A spent budget is asked again by the next run**, one 429 that costs nothing, since a lookup's
  state is one run's.
- **`X-RateLimit-Remaining` is not read**, so a run does not stop short of the budget; it learns from
  the 429.
- **A 403 ends every lookup**, though OpenAlex now also uses 403 for a refused filter: the counting
  queries share one shape, so one refusal would refuse them all, but the work lookups after it stop
  too.
- **Other 4xx answers are not remembered**, so a malformed query asked twice is two requests.
- **Nothing has seen a live 429.** The 429 rules rest on OpenAlex's documentation and offline tests;
  the live check was a 404 and a 200, keyless.
- **The wiki** (a separate repository) does not describe the key or `scholar_retry_base_delay_s`.

---

## §105. A claim that ran out of rounds keeps the tier it earned

**Proposed 2026-11-20 in `ROADMAP_v3_researcher_feedback.md`, accepted by the owner and built in
batch 280 (2026-11-21).** A researcher's run printed `Pass 6b: 0 claim(s) now clean, 37 still
flagged`, then 37 lines of `D2: claim cXXX exhausted retries (2) -> fallback UNVERIFIED`, and the
tally moved from `low 36, unverified 1` to `medium 50, unverified 37`. They read it as the retries
running out, and the code says they were right. To that reader the flagged claims are the most
informative part of a run, because that is where the real problems with the research live, and the
tier and annotation were the least specific thing about them. The proposal's §105 is this section;
the feedback document now points here.

### What the code did (main `3e56722`, 0.3.22)

- **`_apply_fallback` set `confidence_tier = "UNVERIFIED"` whatever Pass 6b had scored.** Measured
  with the real `score_claim` and `_apply_fallback`:

  | the claim as 6b left it | 6b's tier | `raw_score` | after D2 |
  |---|---|---|---|
  | factual, partial grounding, one assumption flag | LOW | 0.45 | UNVERIFIED, `raw_score` still 0.45 |
  | factual, partial grounding, critic severity 0.4 | LOW | 0.46 | UNVERIFIED, still 0.46 |
  | factual, grounded, two flags, severity 0.5 | LOW | 0.375 | UNVERIFIED, still 0.375 |
  | speculative, severity 0.5, one flag | LOW | 0.35 | UNVERIFIED, still 0.35 |
  | factual, ungrounded | UNVERIFIED | 0.35 | UNVERIFIED |

  So one label meant two things, "nothing supports this" (Pass 5's forced rule, and any score under
  0.3) and "partly supported, and two rounds did not raise it"; and the breakdown no longer
  recomputed the tier, the property ROADMAP_v2 §30 (B10) and §66 both defend.
- **The annotation said only that it "could not be adequately verified".** Nothing said what had
  held the claim back, although its `score_breakdown` already recorded every deduction.
- **The published text was the revision**, `revision_text or text`, with nothing to show it had not
  cleared or what the claim first said.
- **`report.md` was the synthesis model's text and nothing else.** `final_synthesis.md` tells the
  model to compose the claims and not to talk about how they were checked, so no list of the weak
  claims could come from it complete.
- **The proposal had one thing backwards, found by reading `revalidate.md`.** Pass 6b grounds and
  critiques the REVISED text ("Assign a fresh `grounded`/`partial`/`ungrounded` status based on the
  REVISED text, not the original"), so the tier it scores is the revision's. Publishing the original
  with the revision beside it, as the proposal's XR3 read, would have put the revision's tier on the
  original's words.

### Decisions (XR1-XR4)

| # | Decision |
|---|---|
| **XR1** | **D2 keeps the tier Pass 6b scored and sets `Claim.loop_exhausted`**; UNVERIFIED means what Pass 5 means and nothing else. The round count is `retry_count`, as before. D2 no longer emits `claim_tiered`, since it changes no tier, and its trace line says what it kept and why: `D2: claim c012 exhausted retries (2) -> kept LOW, limited by an assumption it rests on ("rests on one preprint").` |
| **XR2** | **A flagged claim names what limited it: the largest deduction** (owner, over every deduction ranked), read off its `score_breakdown` with the weights that scored it (`confidence_scoring.deductions` and `limiting_factor`). The deductions are measured from the best each part could give: no or partial grounding, source quality, the critic, and the assumption flags; a tie goes to the earlier of those. A factual claim nothing grounds is forced to UNVERIFIED by Pass 5's rule, so that is its reason; a tier the §20 review set is the review's. An exhausted claim's annotation is `[LOW] Did not clear after 2 rounds of revision; limited by an assumption it rests on ("rests on one preprint").`, and a flagged tier the review set is `[LOW] Limited by the review's correction.` |
| **XR3** | **An exhausted claim publishes its last revision, the text its kept tier belongs to, and shows the text it was first stated as beside it** (owner, amending the proposal, which had the original published with the revision beside it). Both are in the report's section (XR4) and in `/claims`. A claim that cleared shows only the text that cleared, as `/claims` always has |
| **XR4** | **The report ends with a code-rendered "Where the evidence is thin" section**: every claim whose final tier is LOW or UNVERIFIED, under XR2's reason, in that order, each group with its count. An entry gives the tier, the rounds when they ran out, the published text, the first statement when it differs, and the critic's first finding or the first assumption flag when that is the reason. It is added to `final_report` after the §20 review, which can change a tier and regenerate the report, and before the run is stored and announced (owner: in every shell's report), so `report.md`, `report.pdf`, the CLI's printout, the TUI's answer and `/copy` all carry it. A run resumed after it was added does not get it twice |

XR2's reason being the largest deduction alone, XR3's text and XR4's placement are the owner's
choices; XR1 is the proposal's, accepted as written. The section's layout is the one the owner
approved, with its second-level lines written as nested list items so a Markdown renderer keeps
them on their own lines.

### What §105 deliberately does not change

- **The formula, the weights, the thresholds, D1's routing and D2's cap.** No claim scores
  differently; an exhausted one is labelled with what it scored.
- **Pass 6b still does not re-run Pass 4** (AGENTS.md's known gap). A claim flagged for an
  assumption still cannot clear by revision; it now ends at the LOW it scored, named as limited by
  that assumption, rather than UNVERIFIED.
- **Coverage gaps are not in the section.** UNVERIFIED_COVERAGE entries are absences rather than
  claims, and final synthesis is already told to disclose them.
- **The synthesis prompt.** The model still writes the report from `vars(c)`, which now carries the
  new annotations and `loop_exhausted`. The §20 reviewer reads the report before the section.

### Built (batch 280)

- **`core/reasoning/base.py`**: `Claim.loop_exhausted`, JSON-native, so every `vars(c)` site and
  §98's resume carry it.
- **`core/reasoning/confidence_scoring.py`**: `FLAGGED_TIERS` (moved from `orchestrator.py`, which
  imports it), the `LIMIT_*` keys and their order, `deductions` and `limiting_factor`.
- **`core/reasoning/thin_evidence.py`** (new): `reason`, `annotation`, `section` and
  `with_section`.
- **`core/reasoning/orchestrator.py`**: `_apply_fallback` keeps the tier (XR1, XR3); D2's line; the
  section after the review (XR4).
- **`core/reasoning/review.py`**: a flagged tier the review sets gets XR2's annotation.
- **`core/reasoning/output_writer.py`**: `06_revisions.json` records `loop_exhausted`.
- **`core/claims_view.py`**: an exhausted claim's heading says it did not clear, and its first
  statement follows its text.

Tests: `tests/test_thin_evidence.py` (the measured claim stays LOW and its breakdown recomputes its
tier, each deduction and each reason, the annotations, the section in the approved layout, once on
a resume, `/claims` and `06_revisions.json`), the loop's four exhaustion tests in
`tests/test_orchestrator.py` (the D2 line and the report's section end to end), and in
`tests/test_review.py` the review's annotation both ways and
`test_the_thin_evidence_section_is_built_after_the_review`, which stores the report as the section
left it. Twenty-seven mutations, one per line that carries a decision, were each killed by a
failed assertion. The first pass left four alive. Three were gaps in the harness itself: it did
not select the review's annotation tests, and one mutant added a call instead of moving it. The
fourth was a real gap: an unrecognised grounding status matters only when another deduction
outweighs "no source", and a test now covers that case.

### Gap register

- **Every count of tiers changes.** The panel, `/claims`, the confidence chart and anything reading
  `05_confidence.json` now count an exhausted claim at the tier it scored. A script that read
  UNVERIFIED as "ran out of rounds" should read `loop_exhausted`.
- **A run stored before this batch and resumed after D2** keeps its claims' old UNVERIFIED tier and
  annotation; the section lists them as UNVERIFIED with no rounds, since `loop_exhausted` was not
  recorded then.
- **The section's text is the claims' own.** A claim containing Markdown renders as Markdown inside
  its quotes, as the synthesis model's text always has.
- **The wiki's user guide** (a separate repository) may still describe D2's UNVERIFIED fallback.
- **A "retry honesty" figure** (the owner's notes, outside this repository) can now be computed from
  `loop_exhausted`; it is not built.

---

## §104. A reply the output ceiling cut is reported, not corrected

**Proposed 2026-11-20 in `ROADMAP_v3_researcher_feedback.md`; OC1 accepted by the owner and built in
batch 289 (2026-11-26), with four decisions of the owner's the proposal did not have (OC4-OC7).
OC2 and OC3, batching the JSON passes, stay proposals there, after §106.** The researcher's Pass 3a
failed on "Unterminated string starting at: line 755 column 16 (char 36142)": one call grounding all
63 factual claims, retried with the corrective message, which took a long time. The proposal read
the code and found why the retry could not work. A reply cut off by the output ceiling --
`max_tokens` in config.yaml, which on current Anthropic models bounds thinking and text together --
reached the loop as a finished one, so the JSON pass asked for the same answer, at the same size,
under the same ceiling. The proposal's §104 is this section; the feedback document now points here.

### What the code did (main `f0373aa`, 0.3.30)

Read first, then driven through the real OpenAI-compatible branch, loop and pass, with only the SDK
replaced by a stand-in that streams the chunks a provider would:

| the reply | requests | what happened |
|---|---|---|
| Pass 2's JSON, cut (`length`) on every attempt | 3 | two "JSON parse failed ... retrying with corrective message" lines, then `Response did not return valid JSON: Unterminated string ...` |
| Pass 1, the whole ceiling spent reasoning | 6 | three attempts, each with §95's ask, then `Pass 1 returned no text after 3 attempt(s)` |
| a chat turn, cut | 1 | `complete` |
| an Anthropic tool call cut at `{"items": [1, 2, 3` | -- | it ran, with `{"items": [1, 2, 3]}` |
| a resumed Pass 2 whose stored answer was cut | 1 | the parse corrective, "Your last response did not parse as valid JSON" |

- **Two branches read the signal, and only for tool arguments.** The OpenAI-compatible branch kept
  `finish_reason` and the ChatGPT branch mapped `incomplete_details` to it, both for §33 W4's
  "cut off by the response token limit" refusal of a call whose arguments did not parse. Anthropic's
  `stop_reason` and Google's `finish_reason` were never read, and `ModelResponse` had no field for
  any of them.
- **The loop called every reply with no tool call `complete`**, so `_check_not_truncated` returned
  at once, and the proposal's premise needed one correction: that check lets a truncated pass WITH
  text continue, so a stop reason alone would still have reached the parse corrective.
- **The Anthropic SDK builds a tool call's input from partial JSON as it streams** (jiter's partial
  mode), measured on the pinned 2.5.0: a string cut short is dropped, and an array cut short is kept
  as if it were whole. A cut call reached dispatch as a dict.
- **A resume re-checks a stored answer with no model call**, and a cut one does not parse, so it
  was sent the corrective OC1 rules out.

### Decisions (OC1, OC4, OC5, OC6, OC7)

| # | Decision |
|---|---|
| **OC1** | **A reply the output ceiling ended is `max_tokens`, not `complete`, and a JSON answer it cut is used if it still parses and otherwise fails naming the ceiling, never sent the parse corrective** (owner: one field mapped from four spellings; fail now; in the shared loop). `ModelResponse.finish_reason` is `"length"` (`OUTPUT_CEILING`) when Anthropic says `max_tokens`, Google `MAX_TOKENS`, the OpenAI-compatible wire `length` or the Responses API an incomplete `max_output_tokens`, and None for any other ending; the loop gives a reply with no tool call that carries it `stop_reason = "max_tokens"`, named for the key a person raises. `stream_until_json`, which the passes share with §20's reviewer, judges a cut answer, first or corrective: used if it parses and passes its check, with a trace line, and otherwise `CutOffAnswer`, a ValueError, `Pass 2's reply was cut off at the 16,000-token output ceiling (max_tokens in config.yaml) before it finished, and what it returned is not usable (...). It was not asked again: at the same ceiling it would be cut in the same place. Raise max_tokens in config.yaml first.` A prose pass cut with text is traced as `TRUNCATED (max_tokens)` and continues (owner: the locked rule kept), and any pass cut with no text fails naming the ceiling. |
| **OC4** | **The cut is read before §95's reasoning-only ask** (owner; new). A reply that spent the ceiling reasoning would spend the ask's step the same way, so it ends on `max_tokens` at once: a pass fails, and a chat turn ends with its stopped-early line. A reply that finished keeps §95's one ask. |
| **OC5** | **An Anthropic tool call the ceiling cut is refused as §33 W4 refuses one** (owner; new). When a reply ends on `max_tokens` with a `tool_use` as its last block, that call gets W4's error and an empty input and is never dispatched; a call that finished before the cut keeps its input. The OpenAI-compatible and ChatGPT branches already refused a cut call, because a cut `arguments` string does not parse. |
| **OC6** | **The stored turn records the cut, and a resume asks once in the same thread for the whole answer** (owner; new). The assistant row's content carries `finish_reason` only when the reply was cut, so every other row is written and reconstructs as before; `resume.thread_tail` reads it as `"cut"`, and the pass sends `CUT_ANSWER_ASK` ("Your last answer was cut off by the output token limit before it finished ...") through its own entry point, keeping the tool results it gathered, at the ceiling now configured. Cut again, it fails as the first one did. |
| **OC7** | **Both shells' stopped-early line names the ceiling and its key** (owner; new): `[stopped early: max_tokens — the reply reached the 16,000-token output ceiling (max_tokens in config.yaml)]`, with the CLI's billed and ctx figures after it. `stop_note` is the one copy. |

OC1 is the proposal's in substance. The mapping, the rule's place in the shared loop and the prose
pass's treatment (OC1), and OC4-OC7 are the owner's choices (batch 289).

### What §104 deliberately does not change

- **Batching (OC2, OC3).** The JSON passes still take every claim in one call, so the researcher's
  63-claim Pass 3a now fails at once naming the ceiling instead of after three calls. Raising
  `max_tokens` is the remedy until §106 makes batching affordable.
- **`max_tokens` itself**, at 16,000, and `max_json_retries`, at 2. (`max_tokens` is 32,000 since batch 302, §127's OC9.)
- **The corrective for an answer that finished.** A complete reply that does not parse is corrected
  as before.
- **A cut reply with a tool call.** The turn takes its next step, the cut call answered with W4's
  error, as it always was on the OpenAI-compatible wire.

### Measured after (batch 289)

The same stand-in on the branch:

| the reply | requests | what happened |
|---|---|---|
| Pass 2's JSON, cut on every attempt | 1 | `CutOffAnswer`, naming the ceiling, with no parse-corrective line |
| Pass 1, the whole ceiling spent reasoning | 1 | `Pass 1 ended on 'max_tokens' with no text: its reply reached the ... output ceiling` |
| a chat turn, cut | 1 | `max_tokens` |
| an Anthropic tool call cut at `{"items": [1, 2, 3` | -- | refused: input `{}`, W4's error |
| a resumed Pass 2 whose stored answer was cut | 1 | `CUT_ANSWER_ASK` |

### Built (batch 289)

- **`core/client.py`**: `ModelResponse.finish_reason`, `OUTPUT_CEILING`, `output_ceiling()`,
  `_cut_arguments` (W4's wording in one copy), `_google_cut`, and the field set in all four
  branches; the Anthropic branch's refusal of a cut call.
- **`core/loop.py`**: `MAX_TOKENS_STOP` in the no-call branch, above §95's ask; `stop_note`.
- **`core/events.py`**: `max_tokens`, the fifth value of `stop_reason`.
- **`core/reasoning/json_retry.py`**: `CutOffAnswer` and the cut rule in `stream_until_json`.
- **`core/reasoning/orchestrator.py`**: `_check_not_truncated`'s `max_tokens` wording and its
  `json_answer`; `CUT_ANSWER_ASK` and the `"cut"` case of `_resumed_attempt`.
- **`core/reasoning/resume.py`**, **`core/memory.py`**, **`storage.py`**: the cut recorded on the
  stored turn and read back; `tests/conftest.py`'s `FakeStorage` mirrors it.
- **`main.py`** and **`tui/app.py`**: the stopped-early line.

Tests: `tests/test_output_ceiling.py`, with additions to `tests/test_chatgpt_client.py` and
`tests/test_sdk_conformance.py`:
- each branch's own spelling through an SDK double, every other ending as not cut, and Google's last
  chunk that says; the pinned SDKs asked for each spelling, Google's reader with the real enum;
- the cut Anthropic call refused and logged, a call before it kept, a reply that ended on its calls
  run whole;
- the loop: a cut reply on `max_tokens` after one call, cut reasoning not asked again, uncut
  reasoning still asked once, a cut reply with a call running on, and the spend cap read first;
- the JSON loop: a cut answer failing with no corrective sent, kept as the cause, used and traced
  when it parses, failed when it is the wrong shape, a cut corrective reply ending the retries, the
  last attempt either way, an answer that finished corrected as before, and §20's reviewer;
- the pass check's wording for a prose pass, an empty pass, a JSON pass, and the other stops;
- the pipeline through the real loop: a cut Pass 2 failing the run after one call, the same from the
  wire, and its uncut control corrected; a cut Pass 1 feeding Pass 2; one that spent the ceiling
  thinking failing at once;
- the cut stored, decoded only when written, read as `"cut"`, never sent to a provider; a resumed cut
  pass asking once in its own thread, failing when cut again, and a finished answer still resuming
  with no call;
- both shells' line, and no ceiling on another stop.

Against 0.3.30's code, 35 of the new tests fail, every one on an assertion; the 39 that pass there
are the controls and the endings that are not cuts. The mutation result is in `DEVLOG.md`.

### Gap register (§104)

- **The JSON passes still answer for every claim in one call** (OC2, OC3), so a long Pass 3a is cut
  where it always was; it now fails at once and says which setting to raise.
- **Google's function calls are not checked.** A Google reply that ends on `MAX_TOKENS` with a call
  in it runs the call: the wire hands calls over whole, and no cut one has been seen.
- **A subagent cut by the ceiling** returns its text to its parent with nothing saying it was cut;
  only the parent's own reply is read.
- **Anthropic's `model_context_window_exceeded`** is not mapped: that reply was cut by the context
  window, which raising `max_tokens` does not help, and it ends `complete` as before.
- **Nothing has seen a live cut** through this code. The branches' spellings are the pinned SDKs'
  own, and the cases above are offline.
- **The wiki** (a separate repository) does not describe the stop.

---

## §103. A reader who scrolls up stays where they scrolled, and the transcript can be selected

**Proposed 2026-11-20 in `ROADMAP_v3_researcher_feedback.md`, accepted by the owner and built in
batch 281 (2026-11-22).** The researcher reported two things about the TUI. Scrolling up did not
hold while a reply was still streaming, which had been reported twice before. And transcript text
could not be highlighted and copied with ctrl+c. The proposal's §103 is this section; the
feedback document now points here.

### What the code did (main `ad37f16`, 0.3.23)

- **Every write scrolled to the bottom.** `Transcript` is a `RichLog`, and `RichLog.write` scrolls
  to the end after every write while `auto_scroll` is on, which it always was. Measured with the
  real app under the pinned textual 8.2.8, a reader scrolled to row 5 of a 60-row transcript:

  | what was written below them | where they were afterwards |
  |---|---|
  | five streamed rows | row 44 of 44 |
  | one system line | row 45 of 45 |
  | one line of thinking | row 47 of 47 |

- **The viewers did it on every poll.** The run, session and call viewers are the same widget. A
  live run's viewer and a live session's repaint by emptying the pane and drawing it again whenever
  something new arrives, so each new entry took a reader who had scrolled up back to the bottom.
- **A drag selected nothing.** Textual's screen has selected text since 2.0.0, and
  `ARCHITECTURE.md` recorded at the 8.2.8 pin move that `RichLog` implements none of it: no
  `offset` metadata on its rows for the screen to map a pointer through, and no text for a
  selection. Measured, the same drag over three rows of the real app: `''` on `main`, and the
  dragged text from about thirty lines added to `Transcript`. `/help` still said "Text selection
  is not supported by this Textual version", and `/copy`'s docstring said the pin was 1.0.0.

### Decisions (SV1-SV4)

| # | Decision |
|---|---|
| **SV1** | **A transcript follows new output only while its reader is at the bottom.** It stops the moment they scroll up, by even one row, and follows again when they scroll back to the bottom **or submit anything at the prompt** (owner): a message, a command, or a message refused because a turn is running. An empty Enter moves nothing. While they are scrolled up and output has arrived below them, the pane's bottom border says `▼ 12 new lines below` (owner: a count, and nothing until output arrives, since the scrollbar already shows the position). The count is of the new rows still below the view, so it falls as the reader scrolls toward them, and it clears at the bottom |
| **SV2** | **The transcript supports mouse selection, and copies the rows as drawn** (owner, over rejoining wrapped lines or copying whole entries' source). Wrapped lines keep their breaks, labels and borders come with them, and trailing padding is trimmed. ctrl+c copies a selection under the rule ctrl+c already had: it copies when there is something to copy and starts a quit when there is not. It says what it sent in a toast, for `/copy`'s reason: OSC 52 cannot be confirmed. A redraw keeps a selection whose rows it draws again unchanged and clears one it changed. So a retraction clears a selection over the rows it took back (the proposal's rule) and keeps one above them, a viewer's repaint keeps it, and a new width clears it |
| **SV3** | **`/help` and `/copy`'s record stop citing textual 1.0.0.** `/help` names the drag, ctrl+c, shift+drag for the terminal's own selection, and `/copy` for a whole answer or the conversation. `/copy` stays |
| **SV4** | **Both apply to all four transcript panes** (owner): the conversation and the run, session and call viewers. A viewer's repaint keeps a scrolled-up reader at their row and counts what it added; opening a viewer starts at the bottom |

SV1's resume rule and marker, SV2's copied text and SV4's scope are the owner's choices. The rest
of SV2, and SV3, are the proposal's, as written. SV4 is new: the proposal said "the transcript", and
the owner was asked whether that meant all four panes.

### What §103 deliberately does not change

- **`/copy`.** It is still the way to copy an entry's source text or the whole conversation without
  scrolling to it, and `--file` is still the route that provably works when a terminal drops OSC 52.
- **Shift+drag.** Most terminals still select natively past the app's mouse capture, and `/help`
  still says so.
- **What ctrl+c means.** A press that copies never arms and never quits. Only what counts as
  "something to copy" grew, by the screen's selection.
- **How the reader scrolls.** The wheel and the scrollbar, as before. The prompt holds focus, and no
  key scrolls the transcript from there.

### Built (batch 281)

- **`tui/widgets.py`**, `Transcript`:
  - `RichLog.auto_scroll` is off for good, and every write passes `scroll_end=False`.
  - `following` and `follow()`; `watch_scroll_y`, so every scroll decides whether the pane
    follows.
  - `_schedule_end`, whose queued scroll asks whether the pane still follows when it runs. A
    reader who scrolls up in the frame between a write and its scroll is not taken back.
  - `keeping_place()`, the fence for redraws that empty the pane and fill it again: a viewer's
    repaint, a retraction, `/theme`. `reflow()` keeps its fraction, now read against the flag.
  - The border's note, `new_lines_marker`.
  - `render_line`, which adds the offsets and draws the selection (`_highlight_span`, cut by
    character, not cell), and `get_selection`.
- **`tui/app.py`**:
  - a submit calls `follow()`;
  - `_copy_selection` copies the screen's selection after the focused widget's;
  - the thread and session viewers' polls, and a session finishing, repaint inside
    `keeping_place`;
  - `/help`, and `/copy`'s docstring (SV3).

Tests: `tests/test_transcript_place_and_selection.py`, 40 tests:
- SV1: the measured defect and every writer; one row up; the race between a write and its scroll;
  a pane that gets shorter; sending; the marker's wording, count, fall and clearing;
- SV4: redraws that keep the place, and a reset that does not;
- SV2: the drag as drawn, in a scrolled pane, by character over wide text and after it, and into
  the space below the content; padding; a link's ctrl+click; ctrl+c both ways; the selection across
  each kind of redraw;
- SV3: `/help`.

`tests/test_session_display.py` has three more (the session viewer's poll and finish are fenced, its
opening is not), and `tests/test_agent_navigation.py` one (a live run's viewer keeps a scrolled-up
reader through a poll and counts what arrived). The mutation result is in `DEVLOG.md`.

### Gap register

- **A session viewer past its tail bound** draws only the newest output, so its first rows change
  as the session writes. A reader scrolled up there keeps their row while the text under it moves,
  and a selection there is cleared by the repaint.
- **A wrapped paragraph is copied with the breaks it was wrapped at** (SV2's choice). `/copy` gives
  its source text.
- **No key scrolls the transcript from the prompt.** Not new, but SV1 makes scrolling up matter
  more.
- **The wiki's user guide** (a separate repository) may still say the transcript cannot be
  selected.

---

## §102. A model call that never answers is reported before half an hour has passed

**Proposed 2026-11-20 in `ROADMAP_v3_researcher_feedback.md`, accepted by the owner, and built in
batch 284 (2026-11-23), with one decision of the owner's the proposal did not have (MW4).** After a
`/research --resume`, the researcher watched their provider's dashboard show nothing sent for seven
minutes, and then a 499 the harness never reported. A 499 is what a proxy logs when its client hangs
up before the server answers. The proposal's §102 is this section; the feedback document now points
here.

### What the code did (main `a818963`, 0.3.26)

Measured against a local server that accepts every request, reads it, and never answers. The probe
used the clients `api_initialization` builds and the real loop, with the read timeout cut to one
second so a count took seconds; the figures at 600 s are those counts times the shipped timeout.

| a stalled endpoint | requests in one turn | first line on a screen | the turn ends |
|---|---|---|---|
| OpenAI-compatible | 15: three `GET /models/{id}`, three `GET /models`, nine calls | ~60 min, the window lookup's warning | ~2.5 h, failed |
| Anthropic | 15, the same shape | ~60 min | ~2.5 h, failed |
| Google | 1, then nothing | never | never |
| any, with a stop pressed at the first request | every remaining attempt | — | failed, as the timeout |

- **The SDKs retried inside the harness.** openai 3.45.0 and anthropic 2.5.0 keep `max_retries=2`,
  so each of the loop's three attempts was three requests. They log their retries at INFO, which
  reaches the log file and no screen. Their retried statuses are `RETRYABLE_STATUSES` exactly (408,
  409, 429 and 5xx). They also read two headers the harness did not: `x-should-retry` and
  `retry-after-ms`.
- **The lookups in front of the call shared its timeout.** A turn's first call is preceded by the
  context-window lookup, a retrieve and then the listing, until it has an answer. Each was three
  requests at 600 s, so an hour passed before the call was sent.
- **google-genai had no timeout.** `HttpOptions.timeout` defaults to None, which it passes to httpx
  per request, and None there is no limit: the probe was still blocked after twenty seconds on its
  first request.
- **A stop could not land.** A cooperative stop cannot reach a read already blocked in the SDK
  (§61's stated limit), and the attempt loop did not ask between attempts. Measured: a stop pressed
  as the first request went out, and all nine went out; the turn ended as the timeout, a failure,
  rather than as stopped.
- **A chat turn waiting on the model looked like one being answered.** The TUI's border showed the
  elapsed time and tok/s either way, and the CLI printed nothing until the step ended (§108's gap
  register said so for the CLI).

**What this does not establish**, as the proposal said: that the researcher's seven minutes was a
read timeout. A slow first token on a busy cluster looks the same from outside, and their log has not
been seen.

### Decisions (MW1-MW4)

| # | Decision |
|---|---|
| **MW1** | **The SDKs retry nothing; the harness retries everything, visibly** (owner: every client, over the model call alone). Every openai and anthropic client is built with `max_retries=0`, as the ChatGPT client already was. google-genai retries nothing without `retry_options`, and is left so. The transient set was checked against the pinned SDKs first. The statuses are the same, and `core/provider_errors.py` now reads the two things they read that it did not. `x-should-retry: true` or `false` is obeyed on an error status, before the status. `retry-after-ms` is preferred to `retry-after`. The window and effort lookups try once and fall back, as they already did on a failure, and embeddings keep their own three tries. Amends batch 91's "the SDK retries are KEPT". |
| **MW2** | **`model_call_read_timeout_s`, default 600, on every client, and lookups wait 30 s** (owner). The key is the wait for the next byte. It applies per read, so a stream that keeps arriving is never cut. openai and anthropic take it as `Timeout(read, connect=5.0)`, keeping the SDKs' own connect. google-genai, which had none, takes it as `HttpOptions.timeout` in milliseconds; setting it also sends `X-Server-Timeout`. The context-window, listing and effort lookups wait a fixed 30 s (`LOOKUP_READ_TIMEOUT_S`): a `GET /models` that is silent that long is not coming. It takes effect at the next launch, because clients are built once per process. |
| **MW3** | **A chat turn says it is waiting on the model, in both shells, in §108's words** (owner). The loop records the conversation's own run in `core/live_runs.py` PHASE-ONLY: its phase, tools and last byte, and none of its text. The text is the transcript's, so PW2's reason holds. The record is forgotten when the turn ends. The TUI's prompt border reads `4m12s  waiting 4m12s  up 1h02m` until the first byte, and `last byte 14s` once a stream has been silent for 10 s (`QUIET_SHOWN_S`); it does so only while the border's clock ticks. The CLI prints the research pass's `.. waiting 1m00s for the model` at a minute and every five after, for the chat turn and its wake turns. Amends PW2's "every run but the conversation's own". |
| **MW4** | **No retry after a stop** (owner, over also cutting the read; new, since the proposal did not have it). The attempt loop asks for the stop before each retry, and the backoff wait asks every 0.25 s. A stopped run whose attempt failed the way a retry is for ends `cancelled`, including on its last attempt, and keeps what it had drawn (CN4). A failure that no retry is for still raises, so a stop does not hide a refusal or a bug. A stop pressed while a call is silent therefore lands when that read gives up, at most `model_call_read_timeout_s` later, not after every remaining attempt. |

MW1-MW3 are the proposal's in substance. MW1's every-client scope, MW2's 30 s for the lookups, MW3's
two shells and wording, and MW4 are the owner's choices (batch 284).

### What §102 deliberately does not change

- **`model_call_max_retries` and `model_call_retry_base_delay_s`**, still 2 and 3 s.
- **The 600.** Shortening the default would turn slow into failed on a busy cluster (the proposal's
  reason, and the owner's).
- **§61's limit.** A stop still cannot interrupt a read already blocked in the SDK. The owner kept
  that, over a transport hook in each SDK.
- **`LoopEvent`** (P1). The waiting figure comes from the live record, not from an event.
- **The SDKs' own pacing between retries**, which is gone with their retries. The loop's backoff,
  three seconds and then six, was already the slower of the two.

### Measured after (batch 284)

The same probe on the branch, with the clients as `api_initialization` builds them, the read timeout
at 2 s and the lookups at 1 s:

| | main | batch 284 |
|---|---|---|
| a stalled OpenAI-compatible or Anthropic turn | 15 requests | 5: one window lookup, one listing, three calls, each retry a WARNING |
| a stalled Google turn | 1 request, never ends | 4, ends, and sends `X-Server-Timeout` |
| a stop at the first request | 9 requests, failed | 1, `cancelled` once the read gave up |
| a stop 0.5 s into a 30 s backoff | — | woke within a slice, `cancelled`, 1 request |
| the chat border while waiting | elapsed and tok/s | `waiting 0s`, `waiting 1s`, … for each attempt |

At the shipped figures, a stalled turn now spends a minute on its lookups and at most three times
600 s on the call. The window lookup's warning comes a minute in, and the first retry's eleven
minutes in.

### Built (batch 284)

- **`core/provider_errors.py`**: `should_retry_header`, read in `is_transient` on an error status;
  `retry_after_s` reads `retry-after-ms` first; `wait(seconds, stopped=None)` waits in
  `WAIT_SLICE_S` slices when there is a stop to hear. The slices are counted rather than timed, so a
  test that patches `sleep` still gets a wait that ends.
- **`core/client.py`**: `_no_retries`, `_timeout` and `CONNECT_TIMEOUT_S` for openai and anthropic,
  `_google_options` for google-genai, and `LOOKUP_READ_TIMEOUT_S` through `_lookup_timeout` and
  `_google_lookup_config` at the four lookup sites. `_metered` carries Google's timeout when the meter
  is on, since it builds the one object that can hold both.
- **`config.yaml`** and **`config_schema.py`**: `model_call_read_timeout_s`, a `PositiveNumber`.
- **`core/loop.py`**: the conversation's record is phase-only, and the attempt loop has MW4's two
  checks.
- **`core/live_runs.py`**: a run's `keeps_text`, `watching(phase_only=...)`, `model_wait()` and
  `QUIET_SHOWN_S`.
- **`tui/meters.py`**: `subtitle(now, model_wait)`. **`tui/app.py`**: `_model_wait_text()`, which
  reads `_memory` and never the property, since the property builds a thread and a repaint is not a
  use.
- **`main.py`**: `_chat_turn` runs a chat-kind `_ModelWait` around `_chat_turn_steps`, the turn.
- **`conftest.py`**: the fake `models` endpoint takes and records each lookup's options.

Tests: `tests/test_stalled_calls.py`.
- What the SDKs read: the header both ways, its exact words, a 200 stream, headers that cannot be
  read, and `retry-after-ms` against every unreadable figure.
- How each client is built: the key, Google's milliseconds and rounding, and the meter.
- Each lookup's 30 s, and the key's schema.
- The wait's slices, and the loop's stop: during a silent call, on the last attempt, after a refusal,
  with a half-answer drawn, during the wait, and with no token.
- The phase-only record, the words for the wait, the border, the mounted TUI, and the CLI's waiter.

Amended tests: the exclusion test in `test_watching_a_pass.py` now pins the phase-only record. Every
stand-in lookup takes per-request options, and each test that pins a client's keywords has the two
new ones. The mutation result is in `DEVLOG.md`.

### Gap register (§102)

- **A stop still waits for the read in progress**, up to `model_call_read_timeout_s`: MW4's chosen
  limit, and §61's.
- **A changed `model_call_read_timeout_s` takes effect at the next launch**, because clients are
  cached per process.
- **With `tui.animations: false` the border shows no wait**, since nothing repaints it between
  events and a figure that stood still would be wrong.
- **The CLI's waiting line covers the conversation and research passes.** A foreground subagent's
  silent call shows only in the TUI's sidebar.
- **Google's timeout covers its connect too**, since google-genai takes one figure. A host that never
  accepts a connection waits the whole read timeout there, where openai and anthropic give up in 5 s.
- **The researcher's seven minutes** is still not known to be a read timeout.
- **The wiki's user guide** (a separate repository) does not describe the key or the border's wait.

---

## §101. Flags a full-screen launch dropped: `--effort`, `--thread` and `--ref` under `--tui`

**Proposed 2026-11-20 in `ROADMAP_v3_researcher_feedback.md`, accepted by the owner and built in
batch 277 (2026-11-21).** A researcher's launcher ran `--tui --provider <PROVIDER> --model <model>
--effort low`; the provider and model took, and the sidebar read `high` whatever effort they chose.
The proposal's §101 is this section; the feedback document now points here. **LF5 was added in
batch 278 (2026-11-21, owner)**: the gap batch 277 left, a data command that ran while `--tui` went
unused, is refused.

### What the code did (main `ee15a52`, 0.3.21)

- **`run_tui()` received the pair and nothing else.** `main.py` called it with the provider, the
  model, the settings, `cli_pinned` and the startup notices. `resolve_effort` had already read and
  validated `--effort`, and the result went to `run_research` and the CLI only, so the TUI's own
  precedence -- `tui.effort`, then `effort`, then `config.DEFAULT_EFFORT` (`high`) -- answered.
- **`--thread` was read on the CLI path only**, and `relaunch_argv` writes it for a `/config`
  restart so that "the restart reopens where it was": the relaunched TUI received the flag its own
  restart had written and ignored it. `tests/test_config_edit.py` asserted the argv; nothing
  asserted the TUI consumed it.
- **`--ref` was the third, found while checking the other two.** `attach_cli_refs` runs on the CLI
  chat path only, so `--tui --ref <thread>` attached nothing and said nothing.
- **The project's own rule called this a defect.** `main.py` already refused `--tui` with a
  positional query: "this combination silently dropped it. Refusing is honest." `--grant`,
  `--attended` and `--review` are refused in chat for the same reason.

### Decisions (LF1-LF5)

| # | Decision |
|---|---|
| **LF1** | **`--effort` reaches the TUI and outranks `tui.effort` and `effort` for that launch** (owner), as RM3 lets a pinned `--provider`/`--model` outrank a remembered `/model` choice. It is handed over as `resolve_effort`'s answer with `effort_pinned`, `cli_pinned`'s shape, so `auto` is off in both shells by one rule. A flag that named a level is a human's choice: it is validated at mount like a persisted one, and an unusable one is reported as `--effort`, not as a persisted setting. `/effort` still changes it within the session |
| **LF2** | **`--thread` reaches the TUI and opens that thread at mount through `switch_to_thread`**, the path `/resume` and the picker use, guards and all; so `relaunch_argv`'s restart reopens the conversation it names. It runs above the session banner, so the replayed history reads first and the launch's own lines follow it. An id that cannot be opened is `switch_to_thread`'s own transcript error, and the session goes on with a fresh thread |
| **LF3** | **Every flag the parser accepts has one answer under `--tui`**, held by a census read from `build_parser()` itself: it reaches `tui.app.run`, is used by the startup both shells share, is refused before anything connects, runs instead of a shell, or modifies `--init`. A flag added to the parser and to none of those fails by name. **Amended in batch 278 (LF5):** no flag runs instead of a shell under `--tui` any more; the data commands are refused, so that answer is now "a data command, refused before anything runs" |
| **LF5** | **`--tui` with a data command is refused before anything runs** (owner, over running it with a note that `--tui` went unused). `--memories`, `--forget`, `--summary`, `--secrets` and `--init` each have a slash command, and the refusal names it: "--tui does not take --memories; use /memories inside the TUI." `--init`'s kind flags and `--project-config` are spelled as `/init`'s `--software`, `--research` and `--config`, and `--project-config` without `--init` is refused the same way. It is a `parser.error` straight after `parse_args`, ahead of the other `--tui` refusals, because these commands return before those are reached; so it exits as an argument error does, before the log directory, the database, the project's trust prompt or the command itself. Several data flags name the first one `main()` would have run. Without `--tui` every data command runs as before, and the kind flags without `--init` stay silent in every shell (§24 I17) |
| **LF4** | **`--ref` reaches the TUI and is attached at mount** (owner, over refusing it), through `core.loop.attach_ref`, the writer `/ref` and the CLI use, on one worker for all of them because each is a summarising model call. With no `--thread` a thread is started for them and named, as the CLI prints its id, but only once one parsed; with a `--thread` that could not be opened nothing is attached. **`relaunch_argv` drops `--ref`**: a reference is thread state, already on the thread a restart reopens, and carried it would summarise every source again and, after a `/new`, attach them to a conversation that never had them |

LF1 (the flag wins), LF4 (carry rather than refuse) and LF5 (refuse rather than note) are the
owner's choices; LF2 and LF3 are the proposal's, accepted as written. LF4 is new: the proposal named
two flags and the census found the third. LF5 closes what batch 277 recorded below as not decided.

### What §101 deliberately does not change

- **`--software-project` and `--research-project` stay silent without `--init`**, in every shell,
  as §24 I17 left them when it refused `--project-config` on its own. The census records them as
  modifiers of `--init`.
- ~~**The data commands run instead of a shell.** `--memories`, `--forget`, `--summary`, `--secrets`
  and `--init` exit before either shell starts, `--tui` or not, and so `--tui` itself is the flag
  they leave unused. The census records it; refusing the combination is not decided here.~~
  **Decided in batch 278 as LF5:** under `--tui` they are refused. Without it they still run
  instead of a shell.
- **The other `--tui` refusals stay where they were**, after the project config is read. They are
  checked before anything connects, which is what they need; only LF5's had to move, because the
  commands it refuses return first.
- **`/effort` persists nothing**, as before: a restart through `/config` re-applies the launch's
  `--effort`, which `relaunch_argv` carries verbatim, and loses an in-session `/effort` change as it
  always did.

### Built (batch 277)

- **`main.py`**: `run_tui` gets `effort`, `effort_pinned`, `thread_id` and `refs`; `relaunch_argv`
  drops `--ref`.
- **`tui/app.py`**: `run` and `VenastineApp` take them; the effort precedence and the validation's
  wording (LF1); the mount opens the thread above the banner (LF2) and hands the references on (LF4).
- **`memories/tui_commands.py`**: `attach_launch_refs`, beside `/ref`.

Tests: `TestEveryFlagReachesTheTuiOrIsRefused` in `tests/test_cli.py` (the census and each
answer, against the real `main()`), `TestALaunchCarriesItsFlags` in `tests/test_tui.py` (the app at
mount), `TestTheTuiRefFlag` in `tests/test_thread_refs.py`, and
`test_references_are_not_attached_twice` in `tests/test_config_edit.py`. With `main.py` as it was,
the five tests of what reaches the TUI fail and the census and refusal tests pass, as guards for the
next flag. Seven mutations of the new code, one per decision's load-bearing line, were each killed.

### Built (batch 278, LF5)

- **`main.py`**: `_refuse_a_data_command_under_tui`, called straight after `parse_args`.

Tests: in `TestEveryFlagReachesTheTuiOrIsRefused`, the table of data commands replaces the one that
ran them, and each is refused with `startup` recording nothing at all, so no log directory, database,
project config or command was reached. Each still runs without `--tui` (the control), `/init`'s
options are spelled from the kind flags, several data flags name the one `main()` would have run,
and a kind flag without `--init` still starts the TUI (the §24 I17 control). Eight mutations were
each killed: never called, called after `configure_logging`, refusing without `--tui`, `--summary`
not refused, `--project-config` alone not refused, `--config` dropped, both kinds spelled as two
options, and `--init` checked before `--secrets`.

### Gap register

- **Driven through Textual's pilot, not a real terminal.** The sidebar's level, the replay above
  the banner and the reference lines are asserted on the headless app.
- **A reference is summarised by a model call at mount**, announced as `/ref` announces it, and a
  message sent before the last one finishes is refused with "Still working", as it is behind `/ref`.

---

## §100. A subagent that runs while its parent works

**Added and built in batch 271, from the owner's question** (2026-11-18): in chat mode, can the main
agent spawn subagents and keep working, the way `shell_background` lets it, and if not, could
`spawn_subagent` take a flag choosing between blocking and that? "The entire point of subagents is
to be able to parallelize work."

### What the code did (2026-11-18)

- **A spawn blocked its parent.** `agents/subagent_tool.py` called `run_agent_conversation` and
  returned the child's final text as the tool result, and the loop answers every call of a response
  before its next step (D20, NA11). §49 recorded it in *What the code could not do*.
- **Parallelism existed only within one response.** NA9 runs consecutive `spawn_subagent` calls of
  one reply on a pool of `subagent_max_parallel` (3), and the parent waits for all of them. A
  non-parallel call between two spawns splits the group.
- **It was planned and never built.** SS10 deferred background subagents to "their own section
  after slice 5, reusing SS5". §49 finished in batch 104, and nothing took it up.
- **Most of what it needs already existed**, for background shells: SS5's wake turn, the session
  inbox that coalesces what lands mid-turn, the post-turn wait in both shells, SS2 as amended
  (type while it waits), the wake limit, kill and quit, SS9's sleeping subagent.

### What was measured

- **The CLI's one reader had two takers.** A background child asks from its own thread while the
  chat's wait polls the same line queue, and `Queue.get` hands a line to whichever reader is waiting
  first. With the real `_StdinReader` and the wait's real poll shape (0.2 s, then 0 s), an answer
  typed 0.3-0.7 s after the question started went to the wait 1 time in 100; one typed within
  0.25 s of the question appearing went to the wait 46 times in 100, and reached the model as a
  chat message. With the read lock (BG3), 0 in 100. A probe, `probe271_stdin.py`, against the
  reader on main and on this branch.
- **The three session tools start nothing.** `sessions_run`, `output_run` and `kill_run` reach the
  manager only through `list_for`, `output` and `kill`, each scoped to the calling thread. The owner
  asked for this to be checked before BG6, and a test now holds it.
- **A question from a thread with no turn running reaches the TUI's modal.** The approval path is
  `call_from_thread` from any worker, as §25's attended research already used it; a test drives it
  with the app idle.

### Decisions (BG1-BG10)

| # | Decision |
|---|---|
| **BG1** | **A flag on `spawn_subagent`, `background`** (owner, over a separate tool as SS11 did for shells). False when absent, so a model that never names it gets the blocking spawn it always got. True returns at once with a session id, the agent, the task and the child's thread. Refused before the sign-off (A7) when it is not a boolean, when nothing would be woken (SS17), or when the cap is full; a blocking spawn is never refused by the cap |
| **BG2** | **A background subagent is a session** (owner). It is a fourth kind, `subagent`, in the shell-session manager: one cap (`shell_session_max_live`, 4) shared with background shells, one inbox, the post-turn wait, `shell_sessions`, `shell_output`, `shell_kill`, ctrl+b, `/kill` and the quit confirmation, SS19's hold for a kill the user makes, SS20's wake limit, the sessions panel. **Its ids are `a1`, `a2`, ... from a counter of their own** (owner: `s<n>` already names a shell). Its `command` is its task and its output is its answer |
| **BG3** | **A background child asks as a blocking one does** (owner, over the spawn-time grant only). It inherits the parent's response channel, so a question names the asking agent and can appear while the user types or the parent works. In the CLI, a question holds the reader's read lock from before its prompt is printed until its answer is read, and the wait and the chat prompt read in 0.1-0.2 s slices under it, so a line typed after a question appears can only answer it. A line typed before it is still dropped by the drain (A83) |
| **BG4** | **Escape leaves it running** (owner, like a background shell under §61 CN2). The child gets a cancel token of its own, set by its kill, its timeout and a quit. A blocking child still shares the turn's (CN7) |
| **BG5** | **Its answer is its wake.** The wake says `Background subagent a1 (\`explore\`) answered.` (or `failed.`), gives the task, and carries the answer through the real output policy under `spawn_subagent`'s name, the name a blocking spawn's answer is redacted under. Nothing before the answer crosses (§18 D6); the child's steps stay in its own thread |
| **BG6** | **`shell_sessions`, `shell_output` and `shell_kill` ship on** (owner, after the check above; amends SS11). They act only on this conversation's own sessions and start or type nothing. The four tools that start or type into a shell session (`shell_background`, `shell_monitor`, `shell_interactive`, `shell_input`) and `shell` stay off, so on a stock install a background subagent is the only session they reach. Users who never edited the keys get the new values on update (config_update's three-way merge) |
| **BG7** | **It runs under the session cap as its timeout**, unasked. A shell names its own timeout because only its author knows how long a command takes; a child is already bounded by its steps and its spend, and the cap (`shell_session_timeout_cap_s`, 3600 s) is the backstop that keeps a wedged one from holding the wait forever |
| **BG8** | **A stop is a request.** A kill, a timeout or a quit sets the child's token, which the child reads between operations (core/cancel.py's stated limit), so a child inside a model call stops when that call returns. The session is finished after `_SUBAGENT_STOP_SETTLE_S` (10 s) with or without it; an answer that arrived in time is kept and reported with the stop, and one that arrives later is dropped and logged rather than appended to a session already reported stopped |
| **BG9** | **The started result names the child's thread.** `run_agent_conversation` gains `on_thread`, called the moment the thread exists, as `stream_deep_research_mode` has had since §98; the spawn waits for it (at most 10 s). So the `▸ spawn_subagent` line opens the run while it is still going, and a sessions-panel row for a subagent opens the same thread viewer its agent-panel row does |
| **BG10** | **One copy of the child's run for both modes.** `_child_run` holds the span, the consumer mark, the parent edge, SS9's sleep and the failure sweep; a blocking spawn calls it on the caller's thread and a background one on the session's, inside a copy of the caller's context (NA10's reason: the span's parent and the consumer mark are ContextVars) |

BG1, BG2 (with its id letter), BG3, BG4 and BG6 are the owner's choices. BG5 and BG7-BG10 are what
they need.

### What §100 deliberately does not change

- **The blocking spawn.** Without the flag, the call, the result, the cancel token it shares and the
  call it makes to `run_agent_conversation` are what they were; `on_thread` is passed only for a
  background spawn.
- **NA9.** Several spawns in one reply still run together, and a background spawn in such a group
  returns at once.
- **D6.** What crosses to the parent is one answer.
- **Where it can run.** A research pass is never a wake consumer (SS17), so it can neither spawn in
  the background nor see the three session tools.

### Built (batch 271)

- **`core/shell_sessions.py`**: `KIND_SUBAGENT` among `BLOCKING_KINDS`; `start_subagent`,
  `_run_subagent`, `_supervise_subagent`, `_SubagentRun`; `a<n>` ids; `agent` and `child_thread` on
  `WakeEvent`, `SessionRow` and `_Session`; the subagent fields in `list_for` and the kill report;
  the cap's refusal names both kinds.
- **`core/session_wake.py`**: `subagent` -> `spawn_subagent` in `TOOL_FOR_KIND`; the answered and
  failed wording and `_subagent_block`.
- **`core/loop.py`**: `on_thread` on `run_agent_conversation`.
- **`agents/subagent_tool.py`**: the `background` parameter, its refusals, the sign-off's wording, the
  background route and `_child_run`.
- **`main.py`**: `_StdinReader._read_lock`, held by `ask` and `readline_masked`, taken in slices by
  `readline` and `poll`.
- **`tui/app.py`**: the panel row and the kill picker name the agent; a subagent row opens its
  thread; `done` or `failed`/`error` for how it ended.
- **`tools/builtin/shell_sessions.py`**: the three tools' descriptions name background subagents.
- **`config.yaml`** and **`CONFIG_ARCHITECTURE.md`**: BG6.

Tests: `tests/test_background_subagents.py`. Its first class drives the real loop and the real
dispatch, and makes the parent's NEXT model call the thing the child waits for, so it passes only if
the spawn let the parent go on; the control shows a blocking spawn still waits. The rest follow the
decisions: the flag's refusals before the sign-off, the ids, the shared cap, the wait, an answer, a
raise, a kill with and without the child stopping in time, the timeout, SS19's hold, quit, SS9's
sleep through the new kind, the inherited channel and the child's own token, `on_thread` before the
first model call, the wake's wording and redaction, the CLI reader handing a question the terminal
(deterministically, against both the wait and the chat prompt), a CLI chat woken by a child's answer,
the TUI's rows and a question shown with no turn running, and the shipped defaults. Against main's
production files, 40 of its first 46 tests fail; the other six are controls and guards that held
before too. The 47th, a child slow to report its thread, was added when the mutation pass showed
the wait for it going unremarked.

### Gap register

- **Not run against a live provider.** Every model here is scripted.
- **A stopped child finishes its current step** (BG8). Its in-flight model call is spent and its
  answer to it is dropped. Interrupting a call inside the SDK is §61's stated limit, and nothing here
  changes it.
- **More runs can write to the database at once** (TECHNICAL_DEBT 124). Four background children,
  each running NA9's three blocking peers, is seventeen writers with the parent, from the shipped
  configuration. `database.py` measured WAL clean at eight and one `database is locked` at sixteen,
  with writers writing back to back; a child's writes have a model call between them, which that
  benchmark does not model. Not measured here.

---

## §99. A pass being corrected is seen while it runs

**Added and built in batch 270, from the owner's report** (2026-11-17). Running 0.3.19 in WSL,
the run §98 was built for was resumed after gate D0 and reached the second round of Pass 6b.
There it seemed to stall: the pass's tool count stayed at 44, its character total at 48k, and
its row was gone from the agent panel. `/research --resume` answered "Still working". The owner
asked whether it had stalled, and for the root cause if it had.

### What was measured (2026-11-17)

Read-only, on the owner's WSL process, log and database (a backup-API copy, deleted after).

- **It had not stalled.** The process was alive, its worker thread waiting on the network. One
  HTTPS connection was uploading a request, and the reply then streamed back. The log showed a
  model call every one to four minutes. The pass's thread gained a row at 18:45:56, and the call
  that was on its last provider retry at 18:47 went through at 18:49.
- **Pass 6b was in its corrective JSON retry.** At 18:24 its 45,582-character answer failed to
  parse at line 342: a placeholder key written without quotes. The same reply ended in prose,
  with the model saying it would build the JSON with a script. Its corrective retry did that. It
  made 14 model calls in 25 minutes, wrote four files in its workspace and edited them. None of
  it reached the screen.
- **Why nothing reached the screen.** Since §26 a pass's first attempt streams through
  `_translate`. Its retries went through `continue_conversation`, which drains its own loop, so
  they yielded no event: §26 stated this as a limit. The retry ran under no span, so the pass's
  row left the panel. The line saying why the pass was running again was appended to the trace
  at once, but a shell sees a trace line only at a checkpoint, and the next one came after the
  pass. A page the retry fetched reached no corpus either: §45's limit, inherited from §26's.
- **Why each call took minutes.** Each request resends the pass's thread, and with the
  provider's `echoes_reasoning` set, its reasoning too: 463K characters of content and 630K of
  reasoning. About 1.09 MB went on the wire, and that is the figure the socket acknowledged. The
  path to the provider was lossy (round trip about 220 ms, about 15% of the bytes sent again), so
  the upload alone took about a minute. That is not changed here (TECHNICAL_DEBT 123).

### Decisions (SR1-SR6)

| # | Decision |
|---|---|
| **SR1** | **A pass's corrective retry goes through the pass's own entry point** (owner, over a streaming sibling of `continue_conversation`). `stream_deep_research_mode(resume_thread=..., follow_up=...)` sends the corrective into the pass's thread and runs the loop there. The orchestrator's `_corrections` builds that turn and translates it like the first attempt. So a retry has the pass's span (its row is back while it runs), its prompt, backstop compaction, and `tool_call`, `tool_result` and `pass_activity` events as that pass's own. A follow-up is added as a user row exactly as `continue_conversation` added it; §98's unanswered-call repair stays with a resume. A follow-up with no thread is refused. `continue_conversation`, chat's entry point, is unchanged |
| **SR2** | **Every pipeline pass streams its retries; §20's reviewer does not** (owner). That covers the eight JSON passes' corrective retries, and Pass 1's, each ensemble candidate's and Final synthesis's no-text retries. The reviewer keeps `retry_until_json`, which drains, because its first attempt drains too, and streaming only its retry would show half a run |
| **SR3** | **The line saying why a pass is running again is saved and shown the moment its parse fails** (owner). The retry loop calls `announce` after appending the line and before sending the corrective. The orchestrator passes `_Progress.checkpoint` as `announce`, through `via()`, so the line goes through the one place a trace line becomes durable and becomes an event, and it is persisted before it is shown. The watermark shows it once. As at every checkpoint, a write that fails there ends the run |
| **SR4** | **A page a retry fetches reaches the corpus** (owner). The retry's tool results pass through `_translate`, the corpus's one sink, so a quote from such a page is checked against its text. Before, it fell back to `similarity_method: "llm"` with `quote_verified` None |
| **SR5** | **A pass's character total keeps counting across its attempts.** One `_Streamed` per pass, shared by its first attempt, a resumed attempt and its retries. A total that started again for a retry would fall mid-pass, from 48k to 2k: the backwards jump `_translate` already refuses for a retraction |
| **SR6** | **One retry loop, two routes into it.** `stream_until_json` and `stream_until_text` are generators that take the corrective turn as an argument. `retry_until_json` is `stream_until_json` drained, with `continue_conversation` as its turn, for the reviewer. The attempt arithmetic, the corrective wording and the trace line keep one copy. `retry_until_text` had no caller left and is gone |

SR1, SR2, SR3 and SR4 are the owner's choices. SR5 and SR6 are what they need: SR5 because
the panel's total is meant never to go backwards, and SR6 because the reviewer must keep its
route without a second copy of the loop.

### What §99 deliberately does not change

- **What a retry sends.** The same corrective wording goes into the same thread, with the same
  attempt count, budget, authorization, effort and spend cap. The trace line is the same, byte
  for byte.
- **The event kinds.** A retry's tool calls are `tool_call` events of its pass, and its reason
  is a `trace_line`. No shell changed: both already rendered those kinds for every pass.
- **The reviewer's route** (SR2) and **chat's `continue_conversation`**.
- **The size of a pass's requests.** Resending the reasoning a provider asks for is
  `echoes_reasoning`'s rule (§44), a per-provider fact that must not be guessed. TECHNICAL_DEBT
  123 records the cost.

### Built (batch 270)

- **`core/loop.py`**: `follow_up` on `stream_deep_research_mode`.
- **`core/reasoning/json_retry.py`**: `stream_until_json`, `stream_until_text`, `_drained`,
  `_continuing`; `retry_until_json` drains the first; `retry_until_text` removed.
- **`core/reasoning/orchestrator.py`**: `_corrections`, `_Streamed`, `streamed=` on
  `_translate` and `_resumed_attempt`, `checkpoint=` on both pass functions, `via()` handing it
  the run's checkpoint.
- **`core/reasoning/events.py`**: the §26 limit's note, now history.

Tests: `tests/test_streamed_retry.py` drives the real pipeline on the real loop with a scripted
model. It breaks each of the ten model passes' first reply (prose for a JSON pass, nothing for
a prose pass), and has the corrective retry fetch a page before answering, the owner's Pass 6b
in shape. For every pass it asserts that the reason arrives first, already saved, and that the
retry's fetch follows as that pass's own tool call. Further cases: the pass's span is open for
the retry and bound to its one thread; a quote from a page only the retry fetched is verified;
the character total rises across attempts; a follow-up with no thread is refused; both shells
are handed a real retry's events. Run against main's production files, 16 of its 19 tests fail.
The other three are guards that held before too.

### Gap register

- **Not run against a live provider.** The owner's run that prompted this was still going on
  0.3.19 when this was built. A process keeps the code it started with, so its retries stay
  unseen until a run starts on an update.
- **A pass's requests stay large** (TECHNICAL_DEBT 123).
- **A text reply cut off by the provider's output limit is still corrected as malformed JSON**
  (TECHNICAL_DEBT 122). A retry for that reason is now visible, which makes the cost easy to
  see but no smaller.

---

## §98. A failed research run, resumed where it stopped

**Added and built in batch 269, from the owner's report** (2026-11-17). Running 0.3.17 in WSL, a
research run on the `research` worker reached 98 claims and then failed after 4h53m with
`[pipeline failed: Response did not return valid JSON: Extra data: line 1143 column 1 (char
59006)]`. Pass 0, Pass 1, Pass 2 and gate D0 had finished. The only way on was `/research` again,
from Pass 0. The owner asked for a resume that restarts at the point that failed: at worst the
failed pass from its beginning, at best only what actually broke.

### What was measured (2026-11-17)

Read-only, on the owner's WSL database. A consistent copy was taken with SQLite's backup API: a
plain `cp` misses the write-ahead log, and the copy it made still showed the run 'running',
without its Pass 3a thread.

- **The record.** Status `failed`; `pass_threads_json` named Pass 0, Pass 1, Pass 2 and Pass 3a;
  the trace ended on the D0 line and two "JSON parse failed" lines. `claims_json` held the 98
  claims; the plan, Pass 1's text, the corpus and every later pass's output were in no column.
- **Pass 3a's thread held 84 rows.** 79 were the pass's research (web_search, fetch_url and shell
  scripts run in the container), then three answers. Attempt 1 was a 281-character sign-off with
  no JSON. Attempt 2 was a 15,322-character array cut off mid-string, carrying 218,784 characters
  of reasoning. Attempt 3 was **59,009 characters: a complete array of 57 entries, one per factual
  claim, no id repeated, then a newline and a closing code fence**. `parse_json_response` stripped
  a fence only when the text STARTED with one, so `json.loads` read the array and raised "Extra
  data" on the three backticks.
- **So the run failed on an answer that was right.** Recovering it needs no model call: the
  stored answer, parsed again, is the pass's result. One of its 57 entries names `c096` where
  Pass 2 called that claim `c96`, so on resume it is dropped and traced, by the scoping rule
  batch 220 gave Pass 3a.
- **What a pass leaves behind.** Every pass writes its whole conversation to its own thread: the
  input, every tool call and result (D20, #42), every answer and every corrective. A pass's
  thread id reached the run only once the pass RETURNED (`_record_pass_thread`), so a pass that
  raised mid-request, or a run a quit abandoned, left a thread its record could not name.
- **Dry run of this section's code on the copy:** the run rebuilt in 0.01 s (stage D0, 98 claims,
  the plan, Pass 1's 50,534 characters, the pending Pass 3a thread); the stored answer parsed and
  passed Pass 3a's shape check; the corpus was rebuilt from 189 stored tool results into 162
  documents in 0.12 s. No model was called.

### Decisions (RS1-RS9)

| # | Decision |
|---|---|
| **RS1** | **A failed run and an abandoned one can be resumed** (owner: failed and abandoned). Listed newest first. A run left 'running' may be live in another process sharing app.db, and nothing in the record says which, so the listing calls it "stopped, or still running elsewhere". A resume keeps the run's record, its id and its output directory: `reopen_pipeline_run` puts it back to 'running', and it ends 'complete' or 'failed' like any other. `core/reasoning/resume.prepare` rebuilds the run before anything is written, so a run it refuses keeps its status and the reason is shown |
| **RS2** | **A resume point is saved at the end of every stage, and nowhere else.** `pipeline_storage.save_resume_point` is the one writer of `resume_json`, called from `_Progress.checkpoint(done=...)` and once at the run's creation (stage none). The point is self-contained: the claims as they stood at that boundary, the plan, the completeness and assumption payloads, the coverage gaps, the granted calls, the ensemble count, the 6a/6b round and its batch, how many threads the run had, and which thread holds Pass 1's text. `claims_json` is written on the failure path too, and can hold a stage's work half applied; the point cannot. A point that cannot be saved is warned and the run goes on |
| **RS3** | **A pass reports its thread the moment the thread exists.** `stream_deep_research_mode(on_thread=...)`, called beside §47's `bind`; the orchestrator notes it on the run and persists it then. Reported again on return, and by a resumed pass, so `_note_thread` keeps one entry per thread, as §27 promised one per pass |
| **RS4** | **The failed pass keeps its thread** (owner). The pass a resume reaches first is handed the thread opened after the last point, when there is exactly one. If its last row is an answer, that answer is the pass's first attempt, with no model call, and everything after it runs as before: the truncation check, the JSON or text retry with its correctives, the apply. If its last row is anything else, the run stopped before the model replied: `stream_deep_research_mode(resume_thread=...)` answers any call the thread left unanswered (`answer_unanswered_calls`, in the shape a denied call takes) and resends, adding no row. A thread that cannot be read back starts the pass again |
| **RS5** | **`/research ... --resume [run-id]` in the TUI, `--resume [RUN_ID]` in the CLI** (owner: picker or id). Bare, the TUI opens a picker and the CLI lists the runs and exits. An id may be its first four or more characters. `--resume` comes after the other flags, and a resume takes `--attended`, `--review` and `--grant` again, because a grant is never stored (R12). In the CLI `--resume` implies `--mode research` and refuses a query. A run's id reaches the shell first, in a new `run_started` event, so a failed or abandoned run's last line names the command that resumes it |
| **RS6** | **The source corpus is rebuilt from the stored tool results** (owner). Every row of the corpus's own tools (`source_corpus.READ_TOOLS`), from every thread the run recorded, oldest first. A row is `str(result)` of the very dict the live run gave the corpus, so `ast.literal_eval` reads it back; a row it cannot read is skipped and counted. Each page keeps its row's stored time as `retrieved_at`. A run resumed past Pass 3a refreshes `run.source_documents` through `_collect_sources`, the same call `_ground_and_score` makes, so it still has one writer |
| **RS7** | **The parser takes a fence at either end** (owner). A lone closing fence after bare JSON is stripped, as an opening one always was. Any other text after the value still fails and is corrected as before: a second value there could be the rest of the answer, and dropping it would lose claims silently |
| **RS8** | **A resumed run uses the session's model** (owner). Provider, model, effort and critic are resolved as for a new `/research`, so a resume can move away from a provider that failed. The trace's first resume line names what it ran on |
| **RS9** | **A run recorded before §98 resumes up to the 6a/6b loop** (owner). It has no point, so its last completed stage is read from the trace's checkpoint lines (`resume.LEGACY_STAGE_LINES`). Gate D1 reads as Pass 5, so D1 runs again rather than its rule being copied. The plan and the Pass 3c and Pass 4 payloads are parsed from their threads' last answers, and Pass 1's text is read back too. A run whose trace shows a 6a, 6b or D2 line is refused, because a round changes claims no line describes. An ensemble run is refused, because its record never said which thread held which candidate |

RS1, RS4, RS5, RS6, RS7, RS8 and RS9 are the owner's choices. RS2 and RS3, the four-character
id prefix, the picker's wording and the refusal of older ensemble runs are adopted defaults the
owner may overturn.

### What §98 deliberately does not change

- **A pass's fresh thread.** A resumed pass continues the thread it failed in, which is that
  pass's own. No pass ever reads another's history.
- **The JSON retry's budget.** A resumed answer starts a fresh set of corrective attempts, the
  same count a new pass gets. A resume that was given the failed run's exhausted budget could
  only fail again.
- **What is stored in the database.** Pass 1's text and the candidates' texts stay in their
  threads, as E13 decided. A resume reads them back from there.
- **The review.** A run that failed in §20's review runs the review again from the start; a
  consent already given is not stored.

### Built (batch 269)

- **`core/reasoning/resume.py`** (new): `prepare`, `ResumePoint`, `snapshot`, `thread_tail`,
  `last_answer`, `rebuild_corpus`, `legacy_stage`, `resumable_runs`, `find_run`, `describe`.
- **`core/reasoning/orchestrator.py`**: every stage behind `done()`, the point saved at each end,
  `via()` for each pass, `_resumed_attempt`, `_note_thread`, `_collect_sources`, `_pass2_input`.
- **`core/reasoning/pipeline_storage.py`**: `resume_json`, `save_resume_point`,
  `reopen_pipeline_run`, `list_resumable_runs`, `RESUMABLE_STATUSES`.
- **`core/loop.py`**: `resume_thread` and `on_thread` on `stream_deep_research_mode`,
  `answer_unanswered_calls`, `UNANSWERED_ON_RESUME`.
- **`core/reasoning/json_retry.py`**: RS7. **`core/reasoning/source_corpus.py`**: `READ_TOOLS`,
  `retrieved_at`. **`storage.py`**: `tool_result_times`, and `created_at` on `_ordered_rows`.
  **`core/reasoning/events.py`**: `run_started`.
- **`main.py`**, **`tui/app.py`**, **`tui/screens.py`** (`ResumeRunPickerScreen`),
  **`tui/app.tcss`**, **`core/commands.py`**: the two shells.

Tests: `tests/test_research_resume.py` drives the real pipeline on the real loop with a scripted
model, breaks each of the ten model passes for real (a provider error; a reply that is not JSON;
an empty prose reply), and resumes. Each case asserts that no completed pass calls the model
again, that the failed pass recovers with one call in its own thread, and that the run ends as an
unbroken run with the same model ends. Further cases: a crash in Pass 5, a 6b failure after its
round's 6a, a second failure after a resume, the owner's fenced answer (no model call in Pass
3a, for a new run and for one recorded before §98), a quit mid-call, the rebuilt corpus, every
refusal, both shells. `tests/test_storage_e2e.py` runs the listing on real SQLite.

### Gap register

- **Not run against a live provider.** The owner's own run was resumed as far as `prepare`, on a
  copy of the database, with no model call. The passes after Pass 3a need the owner's provider.
- **A run recorded before §98 that stopped inside the 6a/6b loop, or an ensemble one, is
  refused.** RS9 says why.
- **The 6a/6b loop's points are per pass, not per claim.** A round's 6a and its 6b each end
  with a point, and a failure between them resumes from 6a's, through 6b's own thread. That is
  as fine as the passes are: 6a and 6b are each one batched call across the round's claims.
- **A run left 'running' in another live process can be resumed from here.** Two processes would
  then write one record. Nothing in the record can tell a live run from an abandoned one, and
  RS1 says so in the listing instead of guessing.

---

## §97. Usage figures: the rate's clock, thoughts, k/M/B and `/usage`

**Added and built in batch 264, from the owner's report** (2026-11-15). Running 0.3.14, the owner
saw the completion line's `tok/s` read far below what the model wrote, `billed` read in
thousands past a million, and asked where the cache counts were.

**UF6-UF9 were added and built in batch 279** (2026-11-21), from the owner's next request:
`/usage` should list what the thread's subagents (at any depth) and research passes spent
as well, separated by model, because `/submodel` or an agent locked to a model puts them on
another model and models are billed at different rates.

### What was measured (2026-11-15)

- **The completion rate divided by the whole turn.** `TurnMeter.completion` divided the
  provider's output count by `elapsed`, which counts tool time. Batch 118 took tool time out of
  the LIVE figure only. A turn that starts background sessions is also held open until they
  finish (SS2): `TurnFinished` is posted after `_wait_for_sessions`, so `elapsed` held every
  second spent waiting between the wake turns too.
- **And its count was the last wake turn's.** Each wake turn is a run of its own with its own
  terminal response, and `_turn_output_tokens` was assigned from each, so the line divided the
  last wake turn's count by a time that covered every one. Found in this batch.
- **Google's output left out the thoughts.** The branch read `candidates_token_count`. The
  pinned google-genai 2.34.0 documents `total_token_count` as prompt plus candidates plus
  tool-use prompt plus thoughts, so thoughts are outside the candidates, and a thinking model's
  output, rate and `billed` all read short by them.
- **`billed` had one unit.** `UsageLine` wrote every figure as `n / 1000` with a `k`.
- **No cache count was read.** Each pinned SDK reports one (anthropic 2.5.0, openai 3.45.0,
  google-genai 2.34.0): the Anthropic `Usage` carries `cache_read_input_tokens` and
  `cache_creation_input_tokens`; OpenAI's chat `prompt_tokens_details` and the Responses API's
  `input_tokens_details` carry `cached_tokens` and `cache_write_tokens`; Google carries
  `cached_content_token_count`. Google's `prompt_token_count` is documented as including the
  cached content, and OpenAI's cached tokens are documented as present in the prompt. The
  Anthropic SDK's own tracing reports a message's input as `input_tokens` plus both cache counts,
  so its `input_tokens` leaves them out. The harness sends no cache markers, so on that branch
  both counts are zero or absent today.

### What was measured (2026-11-21)

- **Only the thread's own run reached `/usage`.** Every model call is accounted in
  `RunAgentLoop._run`, into the memory that run was given. A spawned subagent (blocking or
  background, at any depth), a research pass, the research review, the compactor (and with
  it the summaries `/summary` and `/ref` make) and `/init`'s generator each run on a memory
  of their own, so none of them reached the TUI's memory or the tallies the CLI's turns
  handed back.
- **The tally had no model key.** A `/model` switch partway through a thread put two
  models' counts into the same four rows.
- **The CLI copied a turn's tally when the turn returned**, so a background child still
  spending after that would have been lost even had its calls reached the parent's memory.
- **A ContextVar already crosses the threads involved.** The run's span (§47) and SS17's
  consumer mark ride one: the parallel tool pool submits through `copy_context()`, and
  `start_subagent` starts a background child's session thread inside a copy. Textual's
  thread workers start with an empty context, so nothing set on the UI thread reaches them.

### Decisions (UF1-UF9)

| # | Decision |
|---|---|
| **UF1** | **The completion line's rate divides by generating time, and `took` stays the turn's time** (owner: both). `TurnMeter.generating` leaves out tool time, the human wait and the session wait, which `set_waiting` pauses, driven by `SessionWait` messages that `_wait_for_sessions` posts when it starts waiting and when a wake turn begins. One pause window serves a tool and the wait, and `set_blocked` keeps it disjoint from a modal, as batch 118 did for tools. The line's count is SUMMED over the turn's terminal responses, wake turns included, and cleared when a turn starts |
| **UF2** | **Google's output is its candidates plus its thoughts.** Each field keeps its own last report, as batch 147 made the rule, and the two are added once at the end of the stream. One reported without the other is still a count, so a reply that was all thoughts is not D21's missing count |
| **UF3** | **One k/M/B formatter for the usage line** (owner: the usage line). `tui.meters.short_count` writes `950`, `118k`, `1.2M`, `12M`, `1.5B`: one decimal below ten of a unit, and a figure that rounds up to a thousand of its unit in the next one. `/window` and `/trigger` still echo the number typed, and the CLI keeps its exact figures |
| **UF4** | **`/usage`, in both shells, shows four provider-reported rows for this thread since it was opened** (owner: this thread; the names input, cache read, cache write and output). That is the span of the usage line's `billed`: `ConversationMemory.record_usage` sits beside `record_billed`, not persisted. A cache count is in a usage dict only when reported, and `ModelResponse.usage_unreported` names each input or output count that `_stream_usage` coerced to 0, so a row says "not reported", or "reported on N of M calls", instead of printing a zero. The CLI builds a memory per turn, so `run_agent_conversation` and `wake_conversation` hand theirs back as `ModelResponse.turn_usage`, and `ChatSession.count_usage` adds them up. *Amended in batch 279 by UF6 and UF9: the span stands and now covers what the thread started; the memory's tally, `turn_usage` and `count_usage` gave way to the shell's ledger* |
| **UF5** | **Input is the whole prompt on every branch** (owner: add them in). The Anthropic branch adds its cache reads and writes to `input_tokens`, which leaves them out; the other branches' input counts already include their cache. So `billed`, `ctx` and the compaction trigger mean one thing on every provider, and `/usage` notes that the cache rows are part of input. A cache count alone is not an input count: an input the provider did not send is still D21's to judge |
| **UF6** | **`/usage` counts what the thread started, over UF4's span** (owner: this thread plus what it started, and the harness's own runs too). The thread's own calls; its subagents at any depth, blocking and background, counted as they run rather than when they finish; the research passes of every `/research` run started while it was on screen; and the harness's own runs for it: compaction, the summaries `/summary` and `/ref` make, the research review and `/init`. Switching thread starts a fresh count, as before, and a memory rebuilt for the same thread (`/grill-me`'s reload) does not. A background child still running for a thread the user left counts toward that thread's |
| **UF7** | **A section per source, a block per (provider, model)** (owner: by source, then model). The sections print as this thread, subagents, research passes, harness runs, each only when it has calls; the research heading says how many runs. A block is UF4's four rows for one pair, so one model id on two providers is two blocks, and no figure adds two models. A block says its own call count when its section has more than one, and its "reported on N of M calls" counts that block's calls |
| **UF8** | **A call's source is set where its run starts.** `usage_view.started` decorates `_child_run` (subagents) and `_summarize`, `run_review`, `_refine` and `_run_initializer` (harness). A harness run is the harness's wherever it runs, so a subagent's compaction is compaction; otherwise the first source set stands, so a subagent's own subagents are subagents. A research pass is told apart by its thread kind, read in the loop, so a pass's own spawn is a subagent. A run nothing marks is the thread's own |
| **UF9** | **One ledger, entered by the shell, recorded once in `_run`.** `usage_view.record` adds each call to the `UsageLedger` held in a ContextVar beside the run's span, so it crosses into the parallel tool pool and a background child's session thread through the `copy_context()` each already takes. The TUI enters it in `VenastineApp.run_worker` for every thread worker, with the ledger current when the worker starts; the ledger lives on the app, so a `/research` run before the first turn is the thread's, and the `memory` setter replaces it. The CLI enters it round each line `run_chat` handles (`ChatSession.counting`), commands and session waits included, and a line that starts with no thread adopts the one it ends on. `ConversationMemory.record_usage`, `ModelResponse.turn_usage` and `ChatSession.count_usage` are gone. Where no shell is counting, nothing is recorded |

UF1's two clocks, UF3's reach, UF4's span and names, and UF5 are the owner's choices. The
summed count, UF2's per-field rule, UF3's rounding and UF4's "reported on" wording are adopted
defaults the owner may overturn.
UF6's span and what it counts, and UF7's layout, are the owner's choices (batch 279).
UF8's source rules and UF9's mechanism are adopted defaults.

### What §97 deliberately does not change

- **The live figure.** It already divided by `generating` (batch 118), and now the session wait
  leaves it too, through the same pause.
- **The CLI's per-turn line.** It prints `billed` and `ctx` with commas, exactly, and has no rate.
- **Pricing.** Every figure is a raw count, as batch 27 decided. A cache read is cheaper than other
  input on most providers, and `/usage` does not say by how much.
- **`billed` and the usage line** (batch 279). They still cover the thread's own calls.
  `/usage`'s "this thread" section is that span; the other sections are beside it.

### Built (batch 264)

- **`tui/meters.py`**: `set_waiting`, one rate pause through `_sync_pause`, `completion(...,
  generating)` and `short_count`.
- **`tui/app.py`**: `SessionWait` from `_wait_for_sessions`, the summed count, `/usage`.
- **`tui/widgets.py`**: the usage line through `short_count`.
- **`core/client.py`**: `_stream_usage` returns the coerced keys, `CACHE_COUNTS`,
  `_GOOGLE_COUNTS`, `_sum_reported`, `_whole_prompt`, and each branch's cache read.
- **`core/usage_view.py`**: `UsageTally` and `report_lines`, for both shells.
- **`core/memory.py`, `core/loop.py`, `core/commands.py`, `cli_commands.py`, `main.py`**: the
  tally beside `billed`, the turn's tally on the response, `/usage` in the catalog and the CLI,
  and the CLI's chat and wake turns counted.

77 tests: `tests/test_meters.py`, `tests/test_usage_view.py`, `tests/test_client_streaming.py`,
`tests/test_chatgpt_client.py`, `tests/test_sdk_conformance.py` (the pinned SDKs' fields through
the wire parse path, and the Anthropic SDK's own tracing), `tests/test_spend_and_size.py`,
`tests/test_tui.py` and `tests/test_session_tui.py`.

### Built (batch 279, UF6-UF9)

- **`core/usage_view.py`**: `UsageLedger`, `counting`, `started`, `record`, `count_run`, and
  `report_lines` by source and model.
- **`core/loop.py`**: one `usage_view.record` per call, with the research-pass kind; the
  `turn_usage` hand-back removed, with its field in `core/client.py` and the tally in
  `core/memory.py`.
- **`agents/subagent_tool.py`, `core/compaction.py`, `core/reasoning/review.py`,
  `project_init/generator.py`**: the `started` decorators; **`core/reasoning/orchestrator.py`**:
  `count_run` where a run's record is created or reopened.
- **`tui/app.py`**: the app's ledger, `run_worker`, the setter, `/usage`.
- **`cli_commands.py`, `main.py`**: `ChatSession.counting` round each line; `_await_sessions`
  loses `count_usage`.

Tests: `tests/test_usage_view.py` (the ledger, the scope and the report); in
`tests/test_spend_and_size.py`, `TestTheLoopRecordsEveryCall` (a research pass through the
real entry point; a CLI turn and its wake), `TestWhatAThreadStartsIsCountedApart` (the
decorator census, the compactor's retry, the review, a research run counted) and
`TestUsageInEachShell`; `TestASpawnsUsageIsTheSpawningThreads` in
`tests/test_agent_activity.py` (a depth-2 spawn through the real loop and dispatch, on a
pinned model, and `/submodel`'s pair); and `test_its_calls_reach_the_spawning_threads_usage`
in `tests/test_background_subagents.py`. Seventeen mutations, one per line that carries a
decision, were each killed by a failed assertion.

### Gap register

- **Not measured against a live provider.** The cache and thought reads are driven against the
  pinned SDKs' own types and parse paths, not a live response with caching on.
- **An OpenAI-compatible provider that spells its cache counts some other way** reports none,
  and `/usage` says "not reported" for it.
- **Google's `tool_use_prompt_token_count`** (input from the provider's own tool runs) is not
  added to input. The harness calls no provider-side tools.
- ~~**A CLI turn that raises** returns no response, so its calls are not in the CLI's
  `/usage`. The TUI's memory records them.~~ Closed in batch 279 (UF9): each call is recorded
  as it is made, so a turn that raises keeps what it spent.
- **The shell's decision model** (`shell_approval_mode: classified`, §56) is called over its
  own HTTP client, not the loop, and is not in `/usage`.
- **A background child still running for a thread the user left** is counted toward that
  thread's ledger, which was dropped at the switch, so its calls appear in no `/usage` (UF6).
- **`billed` still resets on `/grill-me`'s reload**, which builds a new memory for the same
  thread; the ledger does not (UF6), so after one the usage line reads less than `/usage`'s
  "this thread" section. Found in batch 279, not changed there.
- ~~**A figure for one research run or one pass** is not given: `/usage` counts the runs a
  thread started together. The researcher-feedback proposals ask for one (PW5).~~ Closed in batch
  283 (§108 PW5): `/usage --run <id>`, the run's trace and the research panel's foot.

---

## §96. The container's `/workspace`, read by the file tools

**Added and built in batch 263, from the owner's report** (2026-11-15). Running 0.3.14 in WSL,
with the shell in a container, the owner saw the shell work in `/workspace/...` while `read` and
`write` were handed those same paths, asked to leave the workspace, and then failed.

### What was measured (2026-11-15)

- **The two halves see different machines.** The container mounts the workspace with
  `-v <workspace>:/workspace -w /workspace` (`security/sandbox.py`), so `pwd` and every path a
  build prints there begin `/workspace`. The file tools run on the host. `resolve_path` joined the
  path onto the workspace with `os.path.join`, which keeps an absolute path as it is, so
  `/workspace/notes.txt` stayed `/workspace/notes.txt` on POSIX and became
  `C:\workspace\notes.txt` on Windows.
- **So every such call asked, then failed.** A path outside the workspace always asks (ROADMAP
  §6, which the owner kept on 2026-11-15). After a yes, `read` found no such file and `write` hit a
  permission error: in WSL, `/` is not writable and `/workspace` does not exist.
- **The model is told the spelling whatever the runtime.** `shell`'s description says the
  workspace is mounted at `/workspace`. `shell_background`, `shell_monitor` and
  `shell_interactive` start their commands in the same container.
- **Live, in WSL with Podman** (batch 263). The real sandbox's `pwd` printed `/workspace`. With
  the shell tools off, `read` of `/workspace/notes.txt` asked and then found no such file. With
  them on, it read the file without asking, and a `write` to `/workspace/made.txt` was visible
  to `cat` inside the container.
- **The shell has the same gap from its side.** Measured on Windows and in WSL:
  `cat /workspace/notes.txt` classifies `HOST_READ` and routes to the host, where the path is not
  the workspace, while `cat notes.txt` is `INERT` and runs in the container. §96 leaves the shell
  alone (see below).

### Decisions (CW1-CW3)

| # | Decision |
|---|---|
| **CW1** | **`/workspace/x` is `<workspace>/x` to `read`, `write`, `edit` and `view_image` while a tool that starts commands is enabled** (owner: map it, gated on the shell being enabled). Those tools are `APPROVAL_BY_SHELL_MODE`, asked through `is_tool_allowed`, so a shared hosted deployment, which refuses them, maps nothing. There is no runtime probe: the model learns the spelling from the tool descriptions, which say it whatever a probe would find, and a probe here could put up to 10 s per CLI on the TUI's UI thread, where a `write`'s diff resolves its path. The map lives in `file_ops.resolve_path`, so the approval check, the four handlers, the protected deny and the TUI's diff all resolve the path the same way. The mount point is one constant, `sandbox.CONTAINER_WORKSPACE`, which the container's `-v` and `-w` read too |
| **CW2** | **Only the container's spelling of a workspace file is mapped.** `/workspace` is a whole segment, so `/workspacefoo` is not it, and a run of slashes after it counts as one, as POSIX reads it. The host's own reading wins when it already lands inside the workspace, so a host whose workspace really lives under `/workspace` keeps its meaning. A mapped path that lands outside the workspace (through `..` or a link) is not mapped, and the call asks about the path the host reads, as before. Every other path outside the workspace still asks (owner: keep asking, so no tool says whether a file exists before a yes) |
| **CW3** | **The protected deny is unchanged.** `/workspace/.venastine/...` maps onto the workspace's own `.venastine/` and is refused before approval, in the words a relative path gets. The deny reads the mapped path, so a hard link inside the workspace to a protected file, named through the mount, is refused as well |

CW1's gate and map are the owner's choice. CW2's two host rules and CW3 are adopted defaults the
owner may overturn.

### What §96 deliberately does not change

- **The shell's classifier.** `cat /workspace/x` still reads as leaving the workspace, and runs
  on the host after a prompt. The classifier reads tokens on the host and does not parse
  (ROADMAP_v2 §28, G2), and mapping a token there would change what the gate auto-approves, which
  wants its own decision. Recorded as `TECHNICAL_DEBT` 119.
- **The tool descriptions.** `path` still says relative to the workspace, or absolute. The
  change makes the spelling the model already uses work, and tells it nothing new.
- **The WSL and SSH backends.** They run on the user's machine or a remote one, and mount
  nothing.

### Built (batch 263)

- **`security/sandbox.py`**: `CONTAINER_WORKSPACE`, read by `_docker_argv`.
- **`tools/builtin/file_ops.py`**: `resolve_path` maps the container's spelling, through
  `_container_remainder`, `_shell_starts_commands` and `_inside`.

19 tests in `tests/test_file_ops.py`, against a real workspace on disk, on Windows and in WSL:
the four handlers, the approval check, `registry.dispatch` with no approval callback, the
protected deny and a hard link to a protected file reached through the mount, each tool that turns the map on, and each rule in CW2.

### Gap register

- **Not driven in the owner's own install.** The live check used this branch's code against the
  real sandbox, in WSL with Podman. The TUI's diff was not driven, and it reads `resolve_path`
  as the handlers do.
- **The shell side** is `TECHNICAL_DEBT` 119.

---

## §95. A reply that was all reasoning

**Added and built in batch 256, from the owner's report** (2026-11-14). On a WSL install, one
model served through an OpenAI-compatible provider kept showing tool calls inside its thinking
spans, and one span held a bare `</thinking>` the owner read as a tag the
harness had failed to parse. The owner asked for the issue to be verified and diagnosed from the
install's `app.db` and `app.log`, and fixed in a pull request if it was the harness's.

### What was measured (2026-11-14)

- **The install's own database** (0.3.13, `5f695dd`). 316 assistant turns ran on that provider. 33
  came back with empty `content`, no `tool_calls`, and the model's tool call written out in its
  own call markup inside `reasoning_content`. Every one followed a tool result: 33 of the 266 turns that did, against 0
  of the 50 that followed a person's message. The owner's `</thinking>` turn is one of the 33: the
  model closed its reasoning with that tag, then wrote an answer and a call, and all of it arrived
  as reasoning. `app.log` holds nothing past the HTTP 200s.
- **The harness reads the wire's fields and nothing else.** `call_model_stream`'s
  OpenAI-compatible branch appends `delta.reasoning_content` (or `delta.reasoning`) to the
  reasoning and `delta.content` to the text, and parses no delimiter. The server splits the
  model's output at the delimiter its template uses -- `</think>` appears in none of the 316
  stored records, so the server removes it -- and turns call markup into `tool_calls` only after
  it. `</thinking>` is not that delimiter. Splitting at it would have made the call visible text,
  and the call still would not have run.
- **What the loop did with such a turn.** D20 persisted it, `if not response.tool_calls` ended
  the turn as `complete`, and nothing was said to the person or the model. In chat the person saw
  a thinking span and then the turn's footer. In a research pass, the JSON retry quoted an empty
  "Start of your failed output". In one recorded turn the model read that quote as its reasoning
  being the invalid output, and resolved to stop reasoning.
- **A live replay, with the owner's approval.** It used the installed 0.3.13's own client, with
  the owner's key read in place and never copied or printed. Two of the smallest failing steps
  were each sent 23 times each way: a subagent's at 10 messages and another subagent's at 9.
  Without the model's earlier reasoning echoed back, 8 of 23 replies were reasoning-only, in the
  recorded shape. With `echoes_reasoning` on, 0 of 23 were (one-sided Fisher p = 0.002). The run
  cost 46 calls, 510,768 input tokens and 7,743 output tokens. The installed code rebuilt the
  system prompt rather than reading it from the run, so the replay matches the recorded requests
  in their messages and tools, and only approximately in their prompts.
- **The owner's account of the behaviour, checked against a later snapshot** (2026-11-14,
  03:49 UTC: 358 turns on that provider, 37 lost calls, every one after a tool result). Four
  of its claims held:
  - **Frequency.** A lost call came every few thousand output tokens: median about 4,400,
    middle half 2,200-9,600, estimated from stored characters at four per token.
  - **Instruction.** A plain instruction does not stop it. Told in one session not to put
    tool calls in its thinking, the model lost four more turns that way in the next 34
    minutes.
  - **Domain.** It is not tied to one kind of work: it happened in chat sessions, in four
    different research passes, and in both kinds of subagent.
  - **Other models.** The other reasoning model used on the install had 0 such turns in 66.

  Two were corrected. The calls are written in the model's own markup, not as JSON. And they
  are not drafts: every call is closed, each generation ends at the close of its last call
  with nothing after it, and a turn with several calls holds them back to back. The owner also
  reports a cost beyond the pause: the model carries on as though its unrun writes and
  commands took effect, then spends calls finding out what did. That is the belief the
  ask's first line corrects: "nothing ran" as built, "nothing in that reply ran" since RO2 was
  amended in batch 261.

### Decisions (RO1-RO8)

| # | Decision |
|---|---|
| **RO1** | **A reasoning-only reply** is readable reasoning, through replay's own reader, with no text (whitespace counts as none) and no tool call. A step whose record holds only `redacted_thinking` or a signature lost nothing anyone could read, and completes exactly as before **Amended in batch 301 (2026-11-30), by §126's NR5, the owner's choice:** such a step is still not reasoning-only, and it no longer completes in silence. It is a bare empty reply -- no text, no readable reasoning, no tool call -- and is asked about once in NR5's words, sharing this section's one ask per run |
| **RO2** | **The loop asks once per run** (owner: a notice and one nudge). A harness row says nothing ran and that a call written inside reasoning is not run, and the next step runs. A second reasoning-only reply, or one on the last step `max_steps` allows, ends the turn as `complete` with a notice. The ask is a billed step and counts against `max_steps`; the budget stop stays above it, so an exhausted turn is not asked **Amended in batch 261 (2026-11-15), the owner's choice:** the row's first line says "nothing in that reply ran. Results returned before it are real." instead of "nothing ran". The owner had seen the ask follow a reply that was only thinking, with no call written in it, and was concerned that a bare "nothing ran" could leave the model unsure whether the calls earlier in the turn had gone through. Scoped to the reply, the line keeps the correction it was chosen for, and says the turn's earlier results stand |
| **RO3** | **The ask is a user row that opens no turn.** Its harness record carries `mid_turn: true`, and `storage.starts_turn` is the one rule for which user rows open a turn. Six readers had spelled it `role == "user"`, and each now calls it: the turn list behind `completed_turns`, `compactable_span`'s fold boundaries, the pin cap, the request a cut turn reopens with, and the row a failure is recorded on, in storage and in memory. Read as a turn start, the ask moves the current-turn floor past the turn's own earlier steps while the turn runs -- the floor the mid-turn compaction valve calls safe by construction -- and a cut turn would reopen with the ask instead of the request |
| **RO4** | **Nothing is parsed out of reasoning.** Call markup there is not run, and `</thinking>` is not split at. The markup is each model's own, and a call the harness lifted from text would be one the model never made through the interface. The provider's own parser, which knows the markup, is the place to recover such a call. This decision first also said reasoning is not a commitment, and the later snapshot showed that was wrong here: the lost calls were complete and ended their generations, so they were calls, not drafts. Measured, the split would not have run the call anyway |
| **RO5** | **Shown where it happened, the way replay shows it.** The ask's first line is the live notice's text: the TUI draws it in the `wake` role and the CLI prints it as `Harness:`, which is how replay draws the row. The CLI prints the step the notice describes first, and `finish` does not print it again. The end notice is an ordinary system line and, like every notice, is not replayed |
| **RO6** | **The research JSON retry calls an empty reply empty.** It says there was no text at all, that reasoning is not part of the response, and that a call written there is not run, instead of quoting nothing under "Start of your failed output" **Amended in batch 267 (2026-11-16), the owner's choice:** the two prose passes get the same recovery. The owner saw a research pass whose model replied with reasoning only twice. RO2 ended that turn `complete` with no text, which in chat ends one turn a person is watching. In Pass 1 it handed Pass 2 nothing: measured on the current code, the run wrote an empty `01_raw_response.md` and an empty `report.md`, extracted no claims, and was marked complete. The JSON passes were never exposed, because an empty reply does not parse. Now Pass 1, each ensemble candidate and Final synthesis are asked again in their own thread when they come back with no text (`retry_until_text`), up to `max_json_retries` times, in this row's wording without its JSON half. Still empty, the pass fails saying why, and the run is marked failed. An empty ensemble candidate is skipped like a failed one, and an empty §20 re-synthesis is contained like a failed one, so the run keeps the report its passes produced. RO2 is unchanged: the loop still ends its turn, and the pass is what asks again |
| **RO7** | **`echoes_reasoning` stays opt-in per provider**, so §44 WS4 is unchanged. On an OpenAI-compatible provider that does not echo, the first reasoning-only reply logs one WARNING per (provider, model) naming the flag. The flag is read with the truthiness the request itself gives it |
| **RO8** | **The pipeline trace labels a notice by what it is.** A compaction notice keeps `compaction during <pass>`, and every other notice reads `notice during <pass>`. Before, every notice was called a compaction, `todo_write`'s and `approval_reused` included |

RO1, RO3, RO4 and RO6-RO8 are adopted defaults the owner may overturn. RO2 and RO5's shape is the
owner's choice, and RO7's measurement is the replay the owner approved.

### Built (batch 256)

- **`core/loop.py`**: `_reasoning_only`, `_reasoning_only_reply`, the per-run `nudged` flag at
  the no-tool-calls branch, and the warn-once set `_reasoning_only_warned`, which is registered in
  the suite's process-memo census.
- **`storage.py`**: `starts_turn`, read by `turn_start_ids`, `_turn_opener_index` and
  `mark_turn_failed`. **`core/compaction.py`** reads it at `compactable_span` and
  `pin_measurements`, and **`core/memory.py`** at `mark_turn_failed`.
- **`core/client.py`**: `reasoning_not_echoed`.
- **`main.py`**: `_LiveTurn` flushes the held step before either notice and prints the ask as
  `Harness:`. **`tui/app.py`**: `_render_notice` draws it in the `wake` role.
- **`core/reasoning/json_retry.py`**: the empty-reply corrective. **`core/reasoning/orchestrator.py`**:
  the trace label.

47 tests in `tests/test_reasoning_only.py` and one in `tests/test_storage_e2e.py`, on real SQLite.
The shared doubles changed: `FakeStorage.turn_start_ids` and `mark_turn_failed` call production's
`starts_turn`, and `FakeMemory` gained `add_harness_message`. A mutation pass made 24 mutations,
one per claim, and all 24 were killed against a green control. The persist-before-emit row,
which a sibling test caught first, was re-run against its own test and killed there too.

### Gap register

- **That provider's flag is the owner's to set.** Nothing here writes a `providers.json` entry;
  the WARNING names the flag.
- **The provider documents nothing found on passing reasoning back.** The replay is the
  evidence, on two steps of one model. The model's behaviour is reported to the provider
  separately, outside this repository.
- **The replay's system prompt was rebuilt, not recorded**, and a research pass's steps were not
  replayed.
- **The ask's effect on the live provider is not measured.** The replay measured echoing, not the
  ask; the tests drive a scripted provider. A plain instruction did not stop the behaviour (four
  more lost turns in 34 minutes), so the ask is expected to recover each occurrence, not to
  prevent the next.
- **Batch 267: a prose pass's corrective attempts are not streamed.** They share the JSON
  passes' two §26 limits: a tool call one makes produces no `tool_call` event, and a page one
  fetches reaches no corpus, so a source cited only from such a fetch scores with
  `similarity_method: "llm"`. Pass 1 fetches more than any other pass, so the limit now applies
  where it costs most. **Closed in batch 270 (§99):** every pass's retries stream, and their
  pages reach the corpus.
- **Batch 267: one corrective attempt can cost two model calls.** Each is a fresh run of
  the loop (through the pass's entry point since §99) and gets RO2's own ask, so a pass that never answers spends six
  calls at the default `max_json_retries: 2`. Whether the corrective recovers the measured model
  is not measured: the tests drive the real loop under a scripted provider.
- **A reasoning-only reply cut off by the token limit is asked about the same way.**
  `ModelResponse` carries no provider finish reason, and a step cut off mid-reasoning gets the
  same ask, which is still a reasonable thing to ask.

---

## §93. uv where pip was slow: CI, and the installers when it is there

**Added and built in batch 241, from the owner's request** -- made on the §53 branch, before its
PR -- to see whether uv in place of pip would make the CI runners faster, and to have the curlable
installers use uv "when available (if it wont add extra friction somehow)".

### What was measured (2026-11-07)

- **CI's own timings.** In the last three runs on `main`, the install step took 18-29 s on every
  Ubuntu job (docs-consistency, pytest, integration, live-ssh, py313-info) and 49-54 s on the
  Windows job. In the pytest job's log, 14.5 s of its 23 s was pip's serial "Installing collected
  packages" -- unpacking and compiling bytecode -- after 2 s upgrading pip and 5 s resolving.
- **The same install on a 4-core Ubuntu box** (WSL, `taskset -c 0-3`, Python 3.11, uv 0.13.4,
  three rounds, each tool with its own warm cache): pip 14.1-14.3 s; uv 0.1 s, but its first
  `pytest --collect-only` then took 13.1-15.1 s against pip's 10.8-11.2 s, because uv compiles
  no bytecode by default; uv with `--compile-bytecode` 2.6-2.7 s, and collection as fast as
  pip's. With empty caches, the first-install case: pip 37.0-41.4 s, uv 10.2-13.1 s.
- **Windows, this machine** (Python 3.13): a first install the way `scripts/install.py` builds it
  took 255.6 s and 257.4 s with pip, and 39.7 s and 48.7 s with uv copying and compiling. Warm,
  pip took 258-267 s against CI's 49-54 s for the same files, so this machine's per-file cost
  (antivirus, most likely) is not CI's; uv's ratio held anyway.
- **The same set.** From CI's two requirement files, pip and uv installed the identical 76
  distributions at identical versions, listed by the same tool.
- **The link.** uv's default on Linux and Windows hardlinks each installed file out of its cache:
  a file installed that way had `st_nlink` 2 on both, and 1 with `--link-mode copy`.

### Decisions (UV1-UV7)

| # | Decision |
|---|---|
| **UV1** | **CI installs with uv from PyPI** (owner): `python -m pip install "uv==<pin>"`, then `python -m uv pip install --system --compile-bytecode -r requirements.txt -r requirements-test.txt`, in the seven jobs that install the requirements (tests.yml's four, compat.yml's two, publish.yml's). The pip self-upgrade and setup-python's pip cache are gone; nothing is cached for uv, because the set is all wheels and a uv cache pruned as astral advises for CI keeps only wheels built from source. No third-party action is added |
| **UV2** | **One uv pin, 0.13.4** (owner), the version `deploy-demo.yml` and the hosted bridge already pinned; 0.13.5 was the newest at least two weeks old, and neither has an OSV advisory. `test_uv_has_one_pin_and_every_suite_job_installs_with_it` holds every `uv==` in the workflows and the bridge's requirements to one version, and every requirements install to UV1's form |
| **UV3** | **The installers use uv when it is on PATH, with pip as the fallback** (owner). `python -m venv` as before, so the runtime holds pip, then `uv pip install --link-mode copy --compile-bytecode --python <runtime> -r requirements.txt`, run from a directory outside the caller's project so a project's uv settings are not read. `scripts/install.py`'s `install()` takes uv from `main()`, as it takes PATH, so no test can reach a real uv by accident |
| **UV4** | **Copy, never link.** The runtime lives in `~/.config/venastine/runtime`, which the harness protects from tool writes; a hardlink would make its code one inode with a file under `~/.cache/uv`, which it does not protect, so a sandboxed command in a `$HOME` workspace could rewrite what the harness imports next. Copying cost 0.3-1 s on Linux and under 2 s on Windows. Bytecode is compiled as pip compiles it |
| **UV5** | **A uv that fails costs a fresh venv and a pip install, never the installation** (owner): an old uv, or a mirror only `pip.conf` names, which uv does not read. `VENASTINE_NO_UV=1` (or `--no-uv`) installs with pip; the output says "with uv", the runtime record and the npm stamp carry `installer`, and both doctors print it |
| **UV6** | **The shims ask uv for a Python last** (owner): when PATH has no Python 3.11+, `install.sh` and `install.ps1` try `uv python find --system --no-python-downloads '>=3.11'`, and probe what it names as they probe any candidate. `--system` because without it uv answered with the `.venv` in the current directory, measured on 0.13.4 and 0.12.5; nothing is downloaded, so "it does not install Python" stays true. `VENASTINE_PYTHON` and `VENASTINE_NO_UV` both keep uv out of it |
| **UV7** | **The npm launcher follows UV3-UV5** (owner): the same command, fallback and opt-out, ", with uv" on its consent screen, and `installer` in its venv stamp |

### Built and measured (batch 241, 2026-11-07)

- **`scripts/install.py`**: `install_requirements()` (UV3-UV5), `runtime_python()`, `--no-uv`, and
  `installer` in `.venastine-runtime.json`; **`bin/venastine.py`**'s doctor prints it.
- **`install.sh`, `install.ps1`**: UV6.
- **`bin/venastine.mjs`**: `findUv()`, `installRequirements()`, `installedBy()` for the doctor, and
  `run()` takes spawn options.
- **`.github/workflows/tests.yml`, `compat.yml`, `publish.yml`**: UV1. The integration job's
  separate uv install folded into its install step.

22 tests in `tests/test_installers.py`. Against fakes: the uv command and its working directory,
both kinds of uv failure, the pip path, both failing, the opt-out, the doctor line, `install.sh`
with no Python on PATH (uv's answer, a Python on PATH first, the opt-out, uv knowing none, uv naming one that fails the probe),
`install.ps1` the same way under Windows PowerShell here and `pwsh` on CI's Ubuntu, and the npm
launcher (the command and its directory, a failing uv, the opt-out, the doctor). Three are
`integration` tests against a real uv, the one CI pins, on Linux and Windows: a file copied rather
than linked (`st_nlink` 1, where uv's default made it 2), compiled, with pip still in the venv; a
uv that refuses to start handing over to pip; and the npm launcher. One docs-consistency gate,
UV2's. One existing test moved: the opt-out test's fake `install()` takes the new `uv` argument.

### Gap register

- **CI's saving is measured off the runners.** The baseline is CI's own step timings and the
  comparison a 4-core Ubuntu box; the first runs after this lands are the first on a runner, and
  uv downloads every wheel there, which a home connection could not stand in for.
- **`install.ps1` under PowerShell 7 first runs in CI.** Neither machine here has `pwsh`; Windows
  PowerShell 5.1 ran it locally.
- **The npm launcher's fake-uv tests run on POSIX only.** Windows spawns a script only through a
  shell, so the real uv covers that platform, in the integration job.
- **A uv-managed Python can be uninstalled under the runtime built on it.** UV6 can find one, and
  `uv python uninstall` then breaks that runtime until the installer is run again. uv names its
  minor-version link, which survives patch upgrades.
- **The npm launcher does not ask uv for a Python.** UV6 is the shims', as chosen; the launcher's
  own search is unchanged.
- **lint, bandit and pip-audit still use pip.** Each installs one tool, and pip-audit resolves with
  pip by design.

---

## §92. A page read as its text, and a PDF read at all

**Added and built in batch 240, from the owner's request** -- made on the §53 branch, before its
PR -- to check `web_search` and `fetch_url` for defects, and to strip "noncritical boilerplate and
metadata that adds no context but causes context bloat or model confusion" from what they return.
The owner first confirmed the §53 ceilings ship uncapped (they do: every ceiling is 0), because a
research harness may be asked to download a large model.

### What was measured (2026-11-07)

Both tools, called as they are, on live pages and searches:

- **`fetch_url` returned the decoded body as it arrived.** On seven sites the first 5,000-character
  page was 80-96% markup; the text a person reads was 1-25% of the HTML. Wikipedia's article
  began at HTML character 73,396, past the 64 KB read cap (PG6), so no part of any Wikipedia
  article was retrievable; GitHub's README began on page five.
- **Wikimedia answered httpx's default agent, `python-httpx/0.28.1`, with 403**, and a descriptive
  agent with 200.
- **A PDF came back as binary**: 2,731 replacement and control characters on the first page of
  arXiv's PDF of 1706.03762, which `arxiv_search` offers as a route. No content type was checked,
  so an image or an archive would have been decoded as text too.
- **`web_search` treated an empty search as a failure.** `ddgs` raises `DDGSException("No results
  found.")`; it was retried twice -- each a full multi-backend search -- and reported as "search
  failed after 3 attempts". A rate limit was retried at once, into the limit.
- **A search row carried `published: null` on every result** (ddgs returns no date) and two flags
  that were almost always false: 361 of a result's 2,651 characters. Snippets were cut mid-word.

### Decisions (PT1-PT10)

| # | Decision |
|---|---|
| **PT1** | **An HTML page is read as its main content, with Python's `html.parser` and no new dependency** (owner). The region is the page's `<main>` or `role="main"`, else its first `<article>`, else `<body>`; inside it, page furniture is dropped by tag, ARIA role, hiddenness and a short list of class and id names, and structure is kept as `#` headings, list items, table rows and verbatim `<pre>` blocks (`tools/builtin/_page_text.py`). Measured on the same pages after: Wikipedia 840 KB of HTML to 79,573 characters of article, MDN 210 KB to 1,831, every first page under 6% markup |
| **PT2** | **Links stay in the prose as markers and their URLs are listed per page** (owner). A link gains `[L<n>]` after its text; distinct URLs are numbered once per document, up to 200; each returned page lists the URLs for the markers it carries, up to 30, and says how many more. A link the tool would refuse, or one too long for it to accept, gets no marker |
| **PT3** | **An HTML page is read up to `fetch_max_html_mb` (2 MB), amending PG6** (owner). What is held is the extracted text, so the bound is on the download rather than the memory. A text body that is not HTML -- JSON, plain text, XML -- keeps PG6's 64 KB |
| **PT4** | **A PDF is read with pypdf** (owner, after a measurement put to them). On three arXiv papers pypdf kept every probe sentence whole on a one-column and a two-column paper and ran 0.8% of words together on the 77-page Llama 2 report; markitdown[pdf] ran words together on all three (22% on Llama 2) and turned BERT's two columns into a table of fragments, at 188 MB of dependencies against pypdf's 4.1 MB and none. Pinned at 6.21.4, the owner's choice over the two-weeks-old 6.21.2: pip-audit found seven advisories in 6.21.2 (crafted PDFs that loop forever or exhaust memory, CVE-2026-119203 to -119209), all fixed in 6.21.4, which extracted the three papers identically. Ligatures are expanded, a line-end hyphen before a lower-case letter is joined, and each page is marked `[page N]` |
| **PT5** | **A PDF is parsed in `tools/isolation`'s killable child under `tool_compute_timeout_s`** (owner). PDF parsers have a history of hostile files that spin or exhaust memory, and a thread cannot be stopped. The child imports pypdf before a shared deployment confines it, redacts the whole text before it cuts the window (RB1), and returns only that window |
| **PT6** | **A PDF is downloaded up to `fetch_max_pdf_mb` (32 MB), configurable** (owner). A PDF cannot be read in part, so one past the limit is refused whole, before any of it is read when its Content-Length says so |
| **PT7** | **200,000 characters are held, and the rest is reachable by offset** (owner: "the entire page should be readable even if not retrieved in one pass"). An offset past the held window fetches again and serves the window there. PG5's splice is named rather than risked silently: the held entry carries a digest of the whole document, and a re-fetch whose digest differs says the document changed |
| **PT8** | **`fetch_url` and the scholar lookup send a descriptive User-Agent** naming the project and its public repository -- nothing about the user. Wikimedia's policy asks for one, and refused the default |
| **PT9** | **A body that is not text, HTML or a PDF is refused with a reason**, as soon as its type or first bytes show it, and the reason says a shell command is the way to keep the file. A PDF is recognised by its magic bytes whatever its header claims |
| **PT10** | **`web_search`: an empty search is an answer, a rate limit is reported at once, and a row carries only what it says.** `published` is gone, a truncation flag is present only when true (`arxiv_search`'s shape), and a cut snippet ends at a word with an ellipsis. Measured after: the same search's dead-field characters fell from 361 to 81 |

### Built and measured (batch 240, 2026-11-07)

- **`tools/builtin/_page_text.py`**: the two-pass extractor (find the region, then render it),
  total over malformed HTML -- an end tag closes whatever is open above it, so an unclosed dropped
  element cannot swallow the page -- and the link numbering, the marker helpers and a document
  digest. Pure: no network, no config.
- **`tools/builtin/_pdf_text.py`**: the child's handler, `pdf_window`.
- **`tools/builtin/fetch_url.py`**: the body's kind from its type and first bytes, a bound per kind,
  the held window (`_Held`), the re-fetch past it and the version check, the per-page links, and
  `title`, `format` and `pages` added to the result. Every existing key keeps its meaning.
- **`tools/builtin/web_search.py`**: PT10. ddgs's exceptions are read by class name, as
  `core/provider_errors` reads an SDK's, because the suite installs a fake `ddgs`.
- **`config.yaml`**: `fetch_max_html_mb` and `fetch_max_pdf_mb`. Not authority keys.

87 tests in `tests/test_page_text.py`, one of them through the real isolated child with a PDF built
from raw objects in the test. Four existing tests moved: two flags pinned as `False` are now
absent, and a snippet is cut at the cap and then back to a word (`test_paging.py` twice and
`test_redact_before_cut.py`'s sweep); `test_config_edit.py`'s settable-scalar count went from 156
to 158.

### Gap register

- **The furniture list is heuristic.** A class word like `menu` drops a menu, and would drop a
  page whose prose sat in a `menu` class. Each entry is measured against a real site, and the list
  is short so that a wrong one is findable.
- **A page with no `<main>` or `<article>` keeps more chrome.** Its `<body>` is the region, and only
  its top `<header>` and the furniture rules stand between the reader and the site's own text.
- **A PDF past the held window is downloaded again.** The 13.7 MB Llama 2 report read past
  character 200,000 costs a second 13.7 MB, counted by the §53 meter.
- **pypdf runs some words together on tightly kerned PDFs** (0.8% on Llama 2) and reads no
  scanned page: a PDF with no text layer says so rather than returning page markers.
- **A JSON body past 64 KB is still cut there**, as PG6 always cut it.

---

## §91. A release for every merge, and npm without a token

**Requested and built in batch 237.** After each of the last four merges the
owner asked for the patch to be bumped, then for the tag and the release, and
then asked for that to happen by itself, with a way round it for a release
that needs a minor or a major number. The owner also asked to move npm to
trusted publishing: the `NPM_TOKEN` secret `publish.yml` waited for was never
added, because npm retired token publishing for OIDC, so every tag since
batch 35 had only rehearsed.

**Measured first.**
- `main`'s ruleset refuses deletion and force pushes and nothing else, so a
  workflow may push a fast-forward commit to it.
- A push made with `GITHUB_TOKEN` starts no workflow; §80 recorded it for
  the copyright commit. A release commit pushed that way would get no CI
  run, and §79's gate counts only the tip's own push runs, so the demo would
  wait on every release forever. A tag pushed that way would never start
  `publish.yml`.
- npm's page on trusted publishers (read 2026-11-06): npm CLI 11.5.1 and
  Node 22.14.0 at the least, `id-token: write`, a GitHub-hosted runner, and
  provenance with no flag. The publisher is configured on npmjs.com by
  workflow filename, and expires unless it publishes within two days.
  `publish.yml` ran Node 20.
- Only one Dependabot pull request had ever been merged (#187). The package's
  `repository.url` already names this repository, which npm checks.

**The owner's choices**, each the recommended option: the workflow bumps,
tags and releases; every merged pull request gets a release, Dependabot's
included; a label changes or skips the bump; and npm rehearses until a
repository variable arms it.

**Built.**
- `scripts/release_after_merge.py` decides and does what can be tested away
  from GitHub. `plan` reads the labels, `main`'s version and the tags, and
  says release, skip or refuse. `apply` sets the version through
  `scripts/version.py`, which keeps every refusal it had, commits the two
  fields as "Release X.Y.Z after PR #N" as `github-actions[bot]`, and makes
  the annotated tag.
- `.github/workflows/release.yml` runs it on `pull_request_target` when a
  pull request merges into `main`. It checks out `main`, never the pull
  request's head. It runs the prepublish check for the new tag before
  anything leaves the runner, pushes `main` and then the tag with the deploy
  key, and publishes the GitHub release with generated notes.
- `publish.yml` holds no npm token. It runs Node 24 and pins npm 11.21.1, and
  it is armed by the repository variable `NPM_TRUSTED_PUBLISHING`.

**What the owner sets up**, none of which this repository can do for itself:
1. A deploy key with write access, as the secret `RELEASE_DEPLOY_KEY` of
   environment `release`, with that environment's deployment branches limited
   to `main`.
2. The three labels `release:minor`, `release:major` and `release:skip`.
3. The trusted publisher on npmjs.com, then the variable
   `NPM_TRUSTED_PUBLISHING=on`.

### What §91 deliberately does not change

**The copyright commit.** `copyright-year.yml` still pushes with
`GITHUB_TOKEN`, so its yearly commit still gets no CI and no deploy (§80).
The deploy key could carry that push too; it was not asked for.

**What a release waits for.** It does not wait for the merge commit's CI.
The pull request's checks passed before the owner merged it, the tag's push
runs CI again on the release commit, and `publish.yml` runs the suite, the
secret scan and the prepublish check before it uploads anything. A GitHub
release can therefore exist for a version npm refused; npm's copy is the one
that cannot be replaced.

**`npm stage publish`.** npm recommends limiting a trusted publisher to
staged publishes. `publish.yml` publishes directly, as it always has.

**Merges in quick succession.** GitHub keeps one pending run per concurrency
group and cancels an older pending one, so a run can release two merges at
once under the labels of the later one.

### Design Decisions Record — §91 (A86-A90)

| id | decision |
|---|---|
| **A86** | **Every pull request merged into `main` gets a release**, Dependabot's included: the next version committed on `main` as "Release X.Y.Z after PR #N", the annotated tag `vX.Y.Z`, and the GitHub release, which `.github/workflows/release.yml` makes on `pull_request_target` from `main`'s tip and never from the pull request's head. The version is one part above the newer of `main`'s base version and the newest clean `v*` tag. A clean version on `main` that is newer than every tag was allocated and never released, so a patch release takes it as it is. A tip that already carries a release tag is not released again. The owner's choices: bump, tag and release; every merged pull request. Changes AGENTS.md's "Release allocation is explicit": `scripts/version.py` still allocates nothing, and this workflow is what allocates |
| **A87** | **Labels change the part per pull request**: `release:minor` and `release:major` bump that part instead of the patch, `release:patch` is the default said out loud, and `release:skip` does nothing and leaves the version to the owner. Skip wins over any part. Labels are matched without regard to case, as GitHub matches them. Two parts at once, or a `release:*` label it does not know, refuse: the run fails and nothing is pushed. The owner chose labels over a repository switch, so there is nothing to turn back on afterwards |
| **A88** | **The pushes use a deploy key; `GITHUB_TOKEN` publishes only the GitHub release.** A push made with `GITHUB_TOKEN` starts no workflow, so the release commit would get no CI and §79's gate would never deploy it, and the tag would never start `publish.yml`. The key is `RELEASE_DEPLOY_KEY`, a secret of environment `release` limited to `main`, and `pull_request_target` is what puts the run on `main`'s ref so that rule holds. Without the secret a run plans, says what it would have released, and pushes nothing. `main` is pushed before the tag, and the prepublish check runs before either. This job and `copyright-year.yml` are the workflows with `contents: write`, which amends LY3's "the only workflow" |
| **A89** | **npm publishes through trusted publishing (OIDC), and no token exists.** `publish.yml` runs Node 24 and pins npm 11.21.1, above npm's floor of 11.5.1 and Node 22.14.0. It holds no `NPM_TOKEN` or `NODE_AUTH_TOKEN`, and provenance comes without the flag. It is armed by the repository variable `NPM_TRUSTED_PUBLISHING=on`, set once the trusted publisher exists on npmjs.com for workflow `publish.yml`; until then every run rehearses, as the missing secret made it before. The owner's choice: rehearse until armed. Supersedes the `NPM_TOKEN` arming of batch 35 |
| **A90** | **The decisions live in a script with tests; the workflow only runs it and pushes.** Labels and versions reach `scripts/release_after_merge.py` through `env:` and never inside `run:`, and its messages quote a label with `ascii()`, so neither a label nor a branch name is read as shell or as a workflow command. Its tests cover the version arithmetic, a commit and tag made in a real repository, and the workflow's shape: the trigger, checking out `main`, the environment, every write behind the arming, and the prepublish check before the push |

---

## §90. Disagreement routed to a check, not deducted

**Built in batch 232**, from issue #12, which ROADMAP §10's revisit recorded
as a future section rather than build into itself.

**Measured.** On an ensemble run Pass 5 subtracted `0.15 * (1 - consistency)`
from a factual claim (E8), and nothing else read the signal: D2 routes on
`retry_count`, and no pass consumed `consistency_score`. Swept through
`score_claim`, the penalty changed a tier in exactly the shapes where at most
half the candidates asserted the claim (1 of 2, 1 of 3, 1 or 2 of 4). A
grounded claim fell from HIGH (0.85) to MEDIUM there, which is a judgement.
A partially grounded one fell from MEDIUM (0.60) to LOW (0.50 at 1 of 3),
which is a defect: LOW is flagged, so D1 sent the claim to 6a without saying
why, and 6b re-scored it under the same penalty, because who asserted a
claim does not change when it is reworded. A claim whose grounding never
moved rode the loop to D2's cap and was published UNVERIFIED, at the cost of
every round on the way.

**The owner's choices.** Route instead of deduct: the penalty is retired. A
claim is contested when at most half the candidates asserted it. 6a is told
the count, and not the other candidates' answers.

**Contested.** `score_claim` marks a factual claim `contested` when its
consistency is at most `CONTESTED_SHARE` (0.5), and records the mark in
`score_breakdown` beside the consistency score and its denominator (E12).
The score is the non-ensemble formula with no term for agreement, so §10's
byte-for-byte regression guard now covers the ensemble case too: there is
one formula. E9 stands, enforced in one place, the branch that records the
mark: a speculative or synthesis claim is never asked, and its breakdown
carries no `contested` key (B10). An unreported numerator (B7) is not
contested, and a duplicated or out-of-range one is deduplicated and clamped
first (B8), so `[1, 1]` of three is contested and `[1, 2, 3, 4]` of three is
not.

**D1 routes it.** D1 flags every claim whose tier is flagged, as before, and
every contested claim whatever it scored. It is still pure code: it reads the
mark Pass 5 wrote (`is_contested`), and the loop's existing passes do the
checking, so no gate gains a model call. 6a and 6b are one batched call each
per round, so a contested claim adds tokens to a round that was running
anyway, and two calls only on a run where nothing else was flagged. **Entry
only.** The loop keeps a claim for its tier and never for being contested; a
loop that did would hold every contested claim to D2's cap, which is the
penalty's defect again. A contested claim the check clears leaves after one
round, and one the check fails is flagged on its tier like any other.

**6a is told.** A contested claim's entry in 6a's batch carries
`disagreement_feedback: {"asserted_by": k, "of": n}`, deduplicated and out of
the candidates that produced text. `revise.md` says what to do with it: check
the claim against its grounding, keep the text if the grounding holds it,
narrow it if not, and do not write the disagreement into the claim.
`revalidate.md` says a claim 6a only checked may come back unchanged. D1's
checkpoint says how many claims it took for disagreement.

**The settings key.** `confidence.disagreement_penalty_factor` stays a known
key, as E4 kept `ensemble_n`: unknown keys raise, so removing it would stop
every settings.json that sets it from loading. `effective_confidence` warns
when it is set and applies nothing.

**Tests.** 28 new: 20 in `tests/test_confidence_scoring.py` (the threshold
over ten shares, no share changing a score, the measured MEDIUM case, E9, B7,
B8, the reader, and the retired key) and 8 in `tests/test_orchestrator.py`
(routing end to end, what 6a is sent, the loop's exit both ways, D1's count,
and `revise.md` read against the keys 6a is sent). Ten scoring tests asserted
the penalty; they assert the routing now. Twenty mutations, all red, with a
green control. E9 was first written twice, in the mark's condition and in
the branch that records it, so deleting either changed nothing; it is
enforced once.

### What §90 deliberately does not change

**Non-factual claims** (E9). Whether candidates declining to speculate says
anything about a speculative claim is still a judgment nobody has made.

**The tier of a checked claim.** It comes from 6b's grounding and critique,
as every flagged claim's does. The consistency stays in the breakdown and
`/claims` prints `contested` beside it, so a reader can see that a HIGH claim
was contested and checked. Pass 6c's annotation and the final synthesis are
unchanged.

**What 6a sees.** The count, not the other candidates' answers (owner's
choice): each is a whole answer, every round.

**The threshold.** A module constant, not a settings key (owner's choice).

### Design Decisions Record — §90 (A85)

| id | decision |
|---|---|
| **A85** | **Cross-candidate disagreement routes a claim to the 6a/6b loop instead of lowering its score.** A factual claim asserted by at most half the candidates that produced text (`CONTESTED_SHARE`, after B8's dedupe and clamp; B7's unreported numerator excluded) is `contested`, recorded in `score_breakdown`. D1 flags a claim that is contested or whose tier is flagged; the loop keeps a claim for its tier only. A contested claim's 6a entry carries `disagreement_feedback` with the count. The score has no agreement term on any run. `confidence.disagreement_penalty_factor` stays a known settings key and warns. Supersedes E8; E9 and E12 stand. Resolves issue #12; the owner chose routing over deduction, at most half as the threshold, and the count as 6a's input |

---

## §89. One command catalog, and the CLI's slash commands

**Built in batch 231**, from issue #8 and register item 45. Both are D12's
debt: the CLI is a permanent fallback, and it had no command layer at all.

**Measured.** The TUI registers 32 slash commands. The CLI had none: every
line typed at its prompt went to the model, so `/help` there was a chat
turn, billed. Each feature that wanted the CLI shipped a launch flag instead
(`--summary`, `--ref`, `--memories`, `--forget`, `--init`, `--secrets`),
none usable mid-conversation, and three of the parser's own comments gave
the missing layer as the reason. Register item 45 is the same gap from the
other end: `core/session_view.py` and `core/call_view.py` sit in `core/` so
both shells can read them, and `main.py` imported neither. README said "every
feature is reachable from it" of the CLI.

**The owner's choices.** One catalog, each shell its own handlers. The CLI
gets the commands #8 names as real gaps plus item 45's view (18 of them).
`/call` lists a thread's tool calls and `/call N` opens one. A `/` line that
names nothing is refused, as the TUI has refused one since §16.

**One catalog.** `core/commands.py` declares every command once: name,
summary, usage, aliases, and, for a shell that lacks it, the sentence that
says why. The registry mechanism moved there from `tui/commands.py`
unchanged, because the CLI needs it and must not import from `tui/` to get
it; `tui/commands.py` is the TUI's instance. A shell does not describe a
command, it binds a handler with `bind(name, handler)`, and a shell's
registry refuses at registration a name the catalog lacks, a name declared
absent from that shell, and a description that differs. The catalog refuses
its own collisions when it is built. A command one shell lacks is answered
with the catalog's reason rather than "unknown": `/theme` in the CLI, `/call`
in the TUI. The census test (`tests/test_command_catalog.py`) holds each
shell to exactly what the catalog gives it.

**Thin handlers, shared functions.** A handler is where the shells really
differ (the TUI pushes a modal and runs a worker, the CLI prints and reads a
line), so each keeps its own. What a command decides was moved out of the
TUI's handler into one function both call: `core.connect.model_switch` (and
`configured_providers`, `agent_pin_note`, `MODEL_USAGE`,
`CHATGPT_SIGNED_OUT`), `core.client.effort_choice`,
`core.compaction.parse_compact_args`, `core/claims_view.py` (the renderer
`tui/screens.py` had), `core.replay.thread_row` (the picker's row) and
`tool_lines`, and `core.loop.agent_turn`, which says what an active agent
makes of a turn and replaces the TUI turn's inline copy.

**The CLI's commands.** `cli_commands.py`: `/help`, `/quit` (with `/exit` and
`/bye`), `/threads`, `/resume`, `/new`, `/goal`, `/agent`, `/skill`,
`/grill-me`, `/effort`, `/model`, `/compact`, `/summary`, `/ref`,
`/memories`, `/forget`, `/claims` and `/call`. The TUI's two pickers
(`/threads`, `/ref`) are a numbered list and a question here, and the
question also takes a thread id the list did not show. `run_chat` holds the
session on a `ChatSession` (thread, model, effort, agent, skills), which
every turn reads. The module must not import `main`, which runs as
`__main__`: a second copy would mean a second stdin reader, so `run_chat`
hands it `ask`, `replay` and `show` instead. A handler that raises is
contained and logged, as the TUI's dispatch site contains one (batch 135);
Ctrl+C during a command returns to the prompt.

**What reaches the turn.** `/agent` makes the turn `agent_turn`'s: the
agent's prompt, ToolContext, model and step budget. `/skill`'s activations
reach the prompt through `run_agent_conversation(active_skills=...)` and
`wake_conversation`, into `_conversation_prompt`, where the catalog marks
them and `session_tiers` pins their bodies last (§19 K1). Before this,
`session_tiers` said "The CLI has none to pass". A wake turn runs under the
turn's agent and skills, because it is that turn continuing. `/grill-me` is
`agent_turn(one_shot=True)`: the agent's prompt in the session's run, which
is the TUI's `run_one_shot` assembly, now shared, and the TUI's one-shot
calls it too.

**`/call`, item 45.** The TUI opens a call by ctrl+clicking its `▸` line.
The CLI's lines carry nothing to click, so `/call` numbers them, off
`tool_lines`: the lines a replay prints, so a number names the line the
reader sees. `/call N` routes as `on_call_selected` does: a session's call
shows the session, from the manager while this process holds it and
rebuilt from the archive otherwise (SS18); a spawn prints the run it
started; anything else, or either of those whose target cannot be found,
shows the call (TR12).

**Found on the way.** The TUI's `/model` note for an agent that pins a model
said to switch back with "/agent clear", which `/agent` answers with
"Unknown agent 'clear'". The shared `agent_pin_note` names `/agent default`.

**Tests.** 91 in `tests/test_cli_commands.py`, 24 in
`tests/test_command_catalog.py`, and a wake test in `test_session_cli.py`.
Thirty mutations: 29 red, one equivalent (`/effort` applying a refused
level, which `effort_choice` returns unchanged). Two survived the first pass
and have tests now: a `/grill-me` request not cleared after its turn fires
again only on the next `/` line, and a picker test that chose the last row
could not see an answer off by one.

### What §89 deliberately does not change

**The flags.** `--summary`, `--ref`, `--memories`, `--forget`, `--init` and
`--secrets` stay, for a scripted run. `--memories`, `--forget` and `--ref`
now print and attach through the same helpers as their commands.

**The fifteen the CLI still lacks.** Four by design: `/theme`, `/copy`,
`/mentions` and `/kill`, the last because the CLI's prompt waits until
background sessions finish (**amended in batch 265:** it no longer waits, by SS2 as amended, and
Ctrl+C during the wait still stops them, which is why `/kill` stays out). The other eleven are catalogued as not yet
built, and the CLI's `/help` lists them with where to go instead. (This
said fourteen until batch 232 counted the catalog.)

**`/model` in the CLI is not remembered.** The TUI's choice is stored in its
preference store beside settings.json, which the CLI does not read; the CLI
starts from `--model` or settings.json, and its `/model` says "for this
session".

### Design Decisions Record — §89 (A84)

| id | decision |
|---|---|
| **A84** | **One slash-command catalog, `core/commands.py`, that both shells bind handlers to; the CLI dispatches `/` lines.** Each command's name, summary, usage, aliases and per-shell absence reason are declared once. A shell binds with `bind()`; a shell's `CommandRegistry` refuses an undeclared name, a name declared absent for it, and a description that differs from the catalog's. A name one shell lacks is answered with the catalog's reason. The CLI's handlers are in `cli_commands.py`, which never imports `main`; what a command decides is a shared core function both shells' handlers call. A CLI line starting with `/` is never sent to the model. Amends ROADMAP_v2 §16's registry, which described the TUI only, and M21, whose accepted limit (references attached at launch only) `/ref` lifts. Resolves issue #8's design note; the owner chose one catalog with per-shell handlers, the gaps #8 names, `/call` for item 45, and refusal of an unknown `/` line |

---

## §88. Input typed before a question, and the launcher's stdin

**Built in batch 230**, from register items 44 and 43, neither filed as an
issue. Both are about who reads the terminal, which ROADMAP_v2 §29 (N1) and
batch 121 made a rule: one reader at a time.

**Item 44, measured.** `ask()` drops stale input before a gated question:
"a line typed after a question timed out was an answer to THAT question".
It did that by draining the pump's queue, which holds only what the pump
has already read. Measured with the real `_StdinReader`, in a Windows
console of its own with keys injected by `WriteConsoleInputW`, and on a
real pty under WSL:

| typed | Windows, before | POSIX, before | both, after |
|---|---|---|---|
| a whole line before the first question | answered it (`stale`, 3/3) | dropped (the pump won the race to the drain) | dropped |
| half a line before the first question, the answer after | `stafresh` (2/2) | `stafresh` | `fresh` |
| half a line between two questions, the answer after | `stafresh` (2/2) | `stafresh` | `fresh` |
| the answer after the prompt (control) | `fresh` | `fresh` | `fresh` |

The approvals compare the whole answer with `y`/`yes`, so `yn` denies. But a
stray `y` with no Enter before a prompt, and then Enter to decline, reads as
`y`.

**The owner's choice: an OS-level flush, and on Windows an Escape too.**
`_StdinReader._flush_terminal()` runs at the top of every `ask()`, before
the pump can start and before the queue drain. On POSIX it is
`tcflush(TCIFLUSH)`, which also discards a half line held by the line
discipline. On Windows `FlushConsoleInputBuffer` cleared the first two rows
and not the third: a cooked read already in progress keeps its half line in
its own edit buffer, out of the input buffer's reach. So
`_flush_console_input` then writes one Escape key, which conhost's cooked
read takes as "clear this line", echo included; with no read in progress,
the pump's next read clears an empty line. The owner chose to add it after
the measurement showed the gap. Only a real terminal is flushed: piped stdin
is a script's answers. Best effort, like the drain: a failure is logged and
the question is still asked.

**Item 43, measured.** The npm launcher asks its first-run consent through
Node's `readline`, then runs the harness under itself with the console
inherited. `rl.close()` only asks libuv to stop reading. Reproduced in a
console of its own (the same three calls, and a child reading the console
the way Textual's EventMonitor does), five keys typed at the child reached
it in every run, three as shipped and three with the fix. **The owner's
choice: fix it and measure.** `ask()` now calls `process.stdin.pause()` and
`unref()` after `rl.close()`, so the release is made in so many words; the
measurement shows the old shape lost nothing and the new one loses nothing.

**Tests.** Two pty tests (POSIX; CI's Linux job runs them) for the two half
lines, an ordering test for flush-before-pump, a pipe that is never flushed,
the Windows Escape pinned by shape against a fake `kernel32`, the platform
dispatch, and a source pin on the launcher's `ask()`. Six mutations, every
one red under WSL and the five that Windows can see red there. One test was
rewritten when its mutation survived: a `StringIO` has no descriptor, so the
first "never flushed" test passed with the `isatty` check removed.

### What §88 deliberately does not change

**`readline()`.** The chat prompt keeps type-ahead (N1's mirror image): a line
typed while the model streams is the next message.

**The pump.** It still starts at the first `ask()`, and a deadline still
needs it.

### Design Decisions Record — §88 (A83)

| id | decision |
|---|---|
| **A83** | **`ask()` flushes a real terminal's own input before every gated question, and the npm launcher releases stdin after its one.** `_StdinReader._flush_terminal()` runs before the pump can start and before the queue drain: `tcflush(TCIFLUSH)` on POSIX, and on Windows `FlushConsoleInputBuffer` followed by one Escape key, which clears the edit line of a cooked read in progress. Piped stdin is never flushed. `bin/venastine.mjs`'s consent `ask()` calls `process.stdin.pause()` and `unref()` after `rl.close()`. Amends ROADMAP_v2 §29's `ask()` rule, which drained the queue only. Measured on a Windows console and a WSL pty; the owner chose the flush, then the Escape once the measurement showed a Windows read in progress was out of the flush's reach, and the launcher fix with measurement |

---

## §87. Two provider facts about temperature, answered from the providers' own pages

**Built in batch 229**, from #6 (register item 11). §10's revisit deleted
`ENSEMBLE_TEMPERATURE` and recorded two facts it could not check without a
live key. No key is set on this machine, so both were checked against the
providers' own documentation on 2026-11-03, and the answers are written down
here so the check is not run a third time.

**(a) The default is 1.0.** Google's Gemini 3 guide recommends leaving
`temperature` at its default of 1.0. OpenAI's API reference refused the fetch
(403), and posts quoting it give "defaults to 1"; the installed SDKs (openai
2.45.0, google-genai 2.29.0) describe the parameter and state no default. So
the "raised temperature" that was §10's diversity mechanism sent, on both
providers, the value they would have used anyway, as the register suspected.
Nothing depends on it now.

**(b) OpenAI's reasoning models refuse one.** OpenAI's current model guide:
"When reasoning effort is not `none`, remove `temperature`, `top_p`, and
`top_logprobs`." Forum reports of the error read "Only the default (1) value
is supported". This harness ships `default_effort: high`, and the set
`_sampling_kwargs` consulted listed six Anthropic names, so the backstop
would have let a 400 through on every OpenAI reasoning model.

**(c), found while measuring: two Gemini models ignore one.** Google's page
for Gemini 3.6 Flash and Gemini 3.5 Flash-Lite: "`temperature`, `top_p`, and
`top_k` are deprecated and ignored", "in future model generations, supplying
these parameters returns an HTTP 400 error", and the change applies to
"these models and all future Gemini model releases". Ignored is the one
outcome worse than a 400: no error, and no effect.

**The owner's choices.** For OpenAI, follow OpenAI's rule rather than list
names: on `OPENAI`, `_sampling_kwargs` drops a temperature with its WARNING
whenever a reasoning effort other than `none` is being sent. `call_model_stream`
now passes it the `effort` that `_thinking_for_provider` is about to send, so
the two cannot disagree about the request. There is no model list to go
stale; the current guide already names a GPT-6 family the register never
mentioned. A reasoning model sent no effort at all still reasons at its own
default and still refuses, and that stays the loud 400 an unlisted model has
always been. Another OpenAI-compatible endpoint keeps the set's posture: its
rules are its own. For Google, list the two named models in
`models_rejecting_sampling_params`, so a temperature sent to one is dropped
with the WARNING rather than having no effect, and record that a later Gemini
belongs there when it ships.

Not chosen: listing the GPT-5, GPT-6 and o-series names (drops a temperature
those models accept at effort `none`, and goes stale every release), and
recording without a code change.

Four unit tests and two at the wire, where the OpenAI request that carries
`reasoning_effort: high` carries no `temperature` and one at `none` does.
Seven mutations, each red on its assertion, including the call site passing
no effort, which only the wire test can see.

### What §87 deliberately does not change

**Whether anything passes a temperature.** Nothing does; the function is
still the backstop §10's revisit kept, and the threading through
`core/loop.py` stays for the same reason.

**OpenAI's other sampling parameters.** The harness sends no `top_p` or
`top_logprobs` anywhere, so there is nothing to drop.

### Design Decisions Record — §87 (A82)

| id | decision |
|---|---|
| **A82** | **On OPENAI a temperature is dropped whenever a reasoning effort other than `none` is sent, and the Gemini models that ignore one are listed.** `_sampling_kwargs(provider, model, temperature, effort)` follows OpenAI's documented rule using the effort `call_model_stream` is about to send, with the WARNING the set's drop already logs; a reasoning model sent no effort still fails as a loud 400, and other OpenAI-compatible providers are not covered by the rule. `gemini-3.6-flash` and `gemini-3.5-flash-lite` join `models_rejecting_sampling_params` because they ignore the parameters silently, and Google says later Geminis will too. The default really is 1.0 on OpenAI and Gemini 3, so §10's deleted temperature was a no-op there. Checked from documentation on 2026-11-03, no live key. The owner chose OpenAI's rule over a name list, and listing the two Geminis over recording only **Amended in batch 234**: on ANTHROPIC a temperature is dropped on every model, with the same WARNING. anthropic 2.x sends API version 2026-10-21, which refuses `temperature`, `top_p` and `top_k` on every model even at the default, and 1.0 removed them from `messages.stream()`, so one in the kwargs is a TypeError before anything is sent (measured against a local mock). The set is no longer consulted there; its Claude names stay for Claude reached by its bare name through an OpenAI-compatible gateway, and the five 5.x-generation models it lacked were added. The owner chose the drop and the refreshed list over the drop alone and over removing the parameter from the loop |

---

## §86. A CLI turn printed as it runs, and a second press to stop it

**Built in batch 228**, from #225 (register item 71) and #244 (register item
94). Both live in `main.run_chat`, and they meet there: what a live turn
prints decides what a first press's message has to compete with.

**#225, as measured.** `run_chat` drained the turn through
`run_to_completion()` and printed the notices and the final answer. Resuming
the same thread with `--thread` replayed a `Thinking:` block and a `▸` line
per tool call; `--mode research` narrated its tool calls live. One run,
three renderings, and `core/events.py` gave a draining consumer permission to
ignore `retract` and no permission to ignore anything else. The measurement
found a second casualty: `todo_write`'s one-line summary says it is "for the
CLI, which has no panel", and it rides only the `notice` event the CLI
drained, so the CLI had never printed one.

**What the loop's events allow.** `thinking_delta` and `token_delta` arrive
while a model call streams; `retract` arrives only then, when a transient
failure is about to be retried; and `tool_call_start` arrives only after
the call has finished and D20 has saved the step. So a printer that prints
a step when it FINISHES never has anything to take back.

**The owner's choice for #225: each step as the replay draws it.**
`core.replay.step_entries(reasoning, text, tool_calls)` is the replay's own
rule for one assistant message: reasoning, then text, then a line per call,
through `_tool_marker` and the registry's redacted digest. It is public now,
and `replay_entries` calls it. `main._LiveTurn` is an observer that
`run_to_completion(gen, observe)` hands every event:

- **A step prints at its first `▸`**, from what streamed: the event that
  ends it carries no response.
- **The last step prints at `finish(response)`**, called by the shell with
  the response the turn returned, and read from that response:
  `reasoning_text(response.thinking)` and `response.text`. The answer never
  depends on a provider having streamed it, and a turn whose events were
  never observed still prints its answer.
- **A step that already printed is not printed again.** `max_steps_reached`
  and a stop between tool groups both return a step whose first call was
  announced; `finish` prints only the calls never announced.
- **`retract` drops what the printer held.** Nothing was drawn.
- **A notice prints when it arrives**, and `finish` prints from
  `response.notices` only the ones that never arrived. Held by object, not
  by `id()`: a tool's notice is popped out of its result and referenced by
  nothing else, so its id could be reused.
- **A display failure is logged, never raised.** The observer runs inside
  the loop's consumer, and an exception there would abandon the turn.

A wake turn hands `wake_conversation` the same printer, because a wake is the
run continuing. The `[thread: ...]` line moved below the answer, since above
it would have split a turn's printed steps from its last one. Not chosen:
tool lines with a thinking count (the issue's own suggestion, which leaves
live and replay disagreeing about reasoning), token streaming (a retried
call cannot take back what it printed, and #244's message would land
mid-sentence), and recording the silence as deliberate.

**#244: CN10's first press.** CN10 made the first Ctrl+C during a CLI turn
stop it. A21 had refused exactly that binding for the session wait, on the
owner's measurement that a press aimed at copying can end a turn, and left
CN10 alone because reversing a locked decision is its own batch. This is
that batch. **The owner's choice: two presses inside the window, during the
user's turn and during a wake turn alike.** `main._SecondPress` is the
handler for both:

- the first press changes nothing and prints `[Ctrl+C again within 2s stops
  this turn]`, or for a wake `... stops the background sessions once this
  turn finishes`;
- a second inside `TURN_STOP_CONFIRM_S` acts, once: the turn's token is
  cancelled, or the wake's sessions are marked to stop after it;
- every press after that is ignored, and a press after the window closes
  arms it again, measured from the press that armed it.

`TURN_STOP_CONFIRM_S` is 2.0, the TUI's `QUIT_CONFIRM_S`, and a test holds
them equal. It is not imported from `tui.app`, which would load Textual into
every CLI run. The TUI's copy check does not come with it: the selection
belongs to the terminal, and whether a press over one even reaches the
process depends on which terminal it is. **At the prompt one press still
exits** (the owner left it): nothing is running there, and the thread is
saved and resumable. While merely waiting on sessions one press still stops
them, for the same reason.

**The tests, and what they found.** CN10's CLI handler had no test at all;
`tests/test_cancel.py`'s presses are the TUI's. `tests/test_cli_live_turn.py`
runs a real two-step turn through the real loop, then replays the thread it
wrote, and asserts the same five lines in the same order. Eighteen
mutations went red, each on its assertion. The one that first survived
removed the guard that ignores presses after the handler has acted: the
chat turn's action is idempotent, because `cancel()` is, so its test could
not see a second one, while the wake's action is not. A unit test of the
handler's count now catches it.

### What §86 deliberately does not change

**What is persisted or replayed.** T3, T4 and the replay's policy are as
they were; the live printer calls the replay's function rather than
changing it.

**The research CLI.** It already printed its passes and tool calls live, by
its own volume rule (§22, §26), and still does.

**What a press does once it acts.** CN10's boundary stop and A21's deferred
session stop are unchanged; only the first press is new.

### Design Decisions Record — §86 (A81)

| id | decision |
|---|---|
| **A81** | **A CLI turn prints each model step when it finishes, through the replay's own function, and stops on a second Ctrl+C.** `main._LiveTurn` observes `run_to_completion` and prints a step at its first tool call, from what streamed, and the last step from the returned response, through `core.replay.step_entries`; a wake turn is printed the same way, and a step is never printed while it streams. Ctrl+C during the user's turn or a wake turn acts only on a second press inside `TURN_STOP_CONFIRM_S`, which equals the TUI's `QUIT_CONFIRM_S`; the first press only says what a second would do. Amends §61's CN10 and §64's A21. At the prompt and while merely waiting on sessions one press still acts. The owner chose replay's rendering over a thinking count, token streaming or recorded silence, and two presses for both turns over keeping one |

---

## §85. Six prompt tiers, one assembly

**Built in batch 227**, from #9 (ROADMAP_v2 §23's deferral J11) and register
item 19. A conversation prompt is a base -- the persona and the catalogs, and
for an agent its body and the project hub -- followed by tiers of thread and
session state, each appended outside `with_catalogs()` because that function
feeds `pass_prompt()` (§19's K6). The hazard of one landing in all ten
research passes was hit or narrowly avoided four times, and each instance was
numbered: K6, M13, M19, J11.

**What #9 described, and what was true when it was taken.** The issue named
four tiers in the wrong file. The marathon counted seven, then persona (§58)
and file mentions (§54) were built. #146 had already pinned the rule once,
over a canary table, and §49 had made `RunAgentLoop._conversation_prompt` one
copy for a user's turn and a wake turn. What was left:

- **Three hand-written assemblies**: a loop turn, a TUI turn and the TUI's
  `/grill-me` one-shot. All three appended the same tiers in the same order:
  goal, memories, refs, todos, file mentions, then the active skill bodies,
  which only the TUI has.
- **The memories guard was spelled three ways**: `system_prompt is None` in
  the loop, `self.active_agent is None` in a TUI turn, and simply left out in
  the one-shot, whose prompt is always an agent's.
- **The canary table predated two members.** It had no persona and no file
  mention.

**What a tier is, which register item 19 left to the owner.** The owner chose
thread and session state: the six above. The persona belongs to the base,
composed before the catalogs; the agent body and the project hub belong to
`system_prompt_for()`. "FOURTH instance" in J11 counts the numbered K6
instances, not the tiers, and stays as written.

**The assembly.** `core.loop.session_tiers(prompt, memory, *, agent_built,
mentions=True, mention_text=None, active_skills=())` appends the six in
`SESSION_TIERS`' order, and all three sites call it. `agent_built` is the
guard as one argument: memories only when no agent built the prompt, because
an agent's arrive in `system_prompt_for()` (M13). The refs, the checklist and
the goal are the thread's, so an agent-built prompt still gets them (M19).
`mentions` is off for an internal compaction or review turn (§54 AT7).
`mention_text` is the one-shot's message, written to the thread only later.
The skill bodies stay last (K1). It lives in `core/loop.py` beside the tier
functions it calls, which the owner chose over moving them all to `prompts/`.

**The pin follows the assembly.** `test_prompt_tier_boundary.py`'s canaries
gain the persona and a file mention. Its `TIER_CANARY` must name exactly
`SESSION_TIERS`, so a seventh tier fails the pin until it has a canary. The
invariance test assembles through `session_tiers` itself and first checks
that every tier really arrived. An AST scan fails if any production module
outside `session_tiers` calls a tier function. Mutated: refs made conditional
like memories, the mention flag ignored, the skill bodies moved before the
mentions, a tier with no canary, a tier appended by the TUI again, and the
guard inverted at each of the three sites. All went red, and the last three
were caught by the shell tests already there.

### What §85 deliberately does not change

**The tier functions themselves.** `with_goal`, `with_memories`, `with_refs`,
`with_todos`, `with_file_mentions` and `skills.prompt_fragment` keep their
signatures and their text; only who calls them changed.

**The base.** `with_persona`, `with_catalogs` and `system_prompt_for` compose
it as before. Folding the base in too was the other answer to what a tier is,
and the owner did not choose it.

**A spawned subagent.** Its prompt is `system_prompt_for` plus the persona,
and it runs a thread of its own, so the parent thread's tiers do not apply.

### Design Decisions Record — §85 (A80)

| id | decision |
|---|---|
| **A80** | **A conversation prompt's tiers are six, appended by one function.** `core.loop.SESSION_TIERS` is goal, memories, refs, todos, file mentions and active skill bodies, in that order, and `session_tiers()` is the only production code that appends them: a loop turn, a TUI turn and the TUI's one-shot all call it. The memories are appended only when `agent_built` is false; the other five are not conditioned on it. The persona, the catalogs, an agent's body and the project hub are the base, not tiers. `test_prompt_tier_boundary.py` holds a canary for every name in `SESSION_TIERS`. The owner chose this count over folding the base in, and `core/loop.py` over `prompts/` |

---

## §84. An MCP result with no size bound

**Built in batch 225**, from register item 48, the one open item the review
marathon rated `S2`. An MCP server is third-party code, and whatever its tool
returned reached the thread and the model whole. Every other producer of
third-party text bounds what it hands on: `read` and sandboxed output at
`max_read_chars`, `fetch_url` at `MAX_CONTENT_BYTES`, the math tools at
`max_read_chars` (batch 143). `_normalize` had no size constant at all.

**Measured, batch 225, through the real `_normalize` and the real
`check_output_policy`.** 10 MB of text, 10 MB of structured content and a
10 MB error message each went through whole: `content`, `result` or `error`
held all 10,485,760 characters. The redaction pass on the dispatch path took
1.3 s, 2.0 s and 1.2 s over them, and 2.5 s over a result carrying both
halves. The marathon measured 93 ms for 8 MB in batch 138; redaction has grown
since, which is the cost the entry predicted. `memory.add_tool_result` stores
`str(result)`, so nothing below the producer bounded it either. After the fix
the same four results come back at 126 to 258 characters, the redaction pass
takes under a millisecond, and `_normalize` itself takes 7 to 88 ms, most of
it rendering a 10 MB structured payload to measure it.

**The bound is on the whole result, taken before either key is filled.** The
entry's own amendment asked for that: `structured_content` is the optional
half, and the text join is the half every result takes. The server's text is
cut first. A structured payload is then kept whole if its JSON fits in what
the text left of the bound, and dropped if not. The error path takes the same
cut; its structured detail was already bounded at 500 characters (A32).

**What the measurement of the SDK turned up.** mcp 2.3.0's own server sends a
tool that returns a string as that text AND as `{"result": <the text>}`, and a
typed return as JSON in both places. So the room rule drops the structured
copy of every string result between about half the bound and the bound, and
nothing is lost by it. A note that said only "dropped" would read as missing
data and invite the model to call again, so `_repeats` checks whether the
payload is the text over again, and the note says so when it is.

**A word the cut splits goes too.** The redactor runs after the cut, on the
dispatch path, and cannot match half a credential. A72 made the rule for a
shell session's dropped middle: when the character past the cut is a token
character, the token-character run the cut ends inside goes as well. The
helpers moved from `core/shell_sessions.py` to `safety/policy_enforcement.py`,
beside the redactor, so both cuts read one definition. The rule has no limit
on how far it backs off, on purpose: a credential can sit at the end of a run
of any length, so a text that is one unbroken run, a base64 blob, shows
nothing but the note. The note says the shown text ends at the last word break
inside the bound, so a count of zero explains itself.

### What §84 deliberately does not change

**Refusing an oversized result.** The math tools refuse, because a math result
cut short is a wrong answer. An MCP tool has already run when its result
arrives, so a refusal hides what its side effects produced, and the owner
chose the cut.

**Cutting the structured payload.** It is kept whole or dropped. A JSON
document cut short can read as complete, which is PG5's splice, and the text
usually carries the same data.

**A second setting.** The owner chose `max_read_chars` over a new
`mcp_max_result_chars`. The compaction headroom check measures one read
against `max_read_chars`, so an MCP result held to the same number keeps that
check true with no new wiring.

**`mcp_max_event_bytes`.** It bounds the memory one streamed event can take in
the transport, which is a different question. It stays at 16 MiB.

**Paging.** MCP has no offset to resume from, so a cut result cannot be read
further through the harness. The note gives the size the server sent, which
is what a model needs to call the tool again more narrowly.

### Design Decisions Record — §84 (A79)

| id | decision |
|---|---|
| **A79** | **An MCP tool's whole result is bounded at `max_read_chars` in `_normalize`, by cutting and never by refusing.** The server's text is cut at the bound, less any token-character run the cut splits (`fragment_end`, shared with A72), and a note appended after any non-text note gives the size the server sent. The error path takes the same cut. A structured payload is kept whole if its JSON (measured with `ensure_ascii=False`) fits in what the text left of the bound, and is otherwise dropped with a note, never cut; a payload that cannot be rendered is dropped as unmeasurable. The note says when the payload repeated the text (`_repeats`: `{"result": <text>}`, or the text parsed as JSON). Each cut and each drop logs one WARNING naming the tool. The owner chose the cut over refusing and over cutting everything as one text, and `max_read_chars` over a new key |

---

## §83. A ChatGPT plan, spent in a local install

**Decided with the owner on 2026-10-26, in batch 180; BUILT across batches 184 and 188, and COMPLETE in batch 203.** The owner
asked whether any other major provider now passes HD5's test -- its own
documentation invites a third-party app to sign its users in -- and one does,
for local installs only. OpenAI's Sign in with ChatGPT (DevDay, October 2026)
lets Plus and Pro subscribers spend their ChatGPT plan inside open-source and
locally hosted apps. §79's survey, which found nothing comparable for
OpenAI, is superseded by this section for local installs. For a remotely
hosted or paid app OpenAI asks for its interest form first, and nobody has
filed one.

The same re-survey found nothing else. Anthropic's legal page forbids a
third-party app from offering Claude.ai login. Google's Gemini OAuth guide
covers a project authenticating itself, for testing. GitHub Models was
retired on 2026-07-30, inference API included. Qwen Code's free OAuth tier
ended on 2026-04-15.

**WHAT WAS MEASURED** on 2026-10-26, without an account:

- `https://auth.openai.com/.well-known/openid-configuration` answers with
  issuer `https://auth.openai.com`; authorization at `/api/accounts/authorize`,
  token at `/api/accounts/oauth/token`, revocation at
  `/api/accounts/oauth/revoke`, keys at `/.well-known/jwks.json`; token
  authentication methods including `none`; PKCE `S256` only; grants
  `authorization_code` and `refresh_token`; and no device authorization
  endpoint. So the only way back to the harness is a redirect.
- Its `scopes_supported` lists `openid profile email offline_access` only. The
  two plan scopes the guide asks for are not advertised there, so slice 0
  measures whether they are granted.

**WHAT OPENAI'S PAGES SAY**, read the same day:

- **Registration happens during the first sign-in.** The request carries
  `client_id=dynamic_agent_client`, a host id (`ext_agent_host_id`, a
  `urn:uuid` chosen before the first sign-in and kept) and the app's name
  (`agent_name_hint`). The callback returns an issued client id, saved per
  account and reused. There is no client secret.
- **The redirect is `http://127.0.0.1:<port>/auth/callback`.** The port may
  change between sign-ins; the scheme, host and path may not, and `localhost`
  is not a substitute.
- **Scopes** `openid profile email offline_access resource.invoke
  chatgpt.tokens.use.direct`, resource `https://api.openai.com/v1`. A valid ID
  token alone does not grant plan usage: the granted scopes must include
  `chatgpt.tokens.use.direct`.
- **Access tokens last an hour; refresh tokens last 30 days and rotate on
  every refresh.** Refreshes of one session are to be serialized, because a
  reused refresh token is refused.
- **Inference is `POST /v1/responses` and nothing else.** Every request sends
  `store: false` and `stream: true`, no `previous_response_id`, and no
  system-message item. Hosted tools (file search, code interpreter, image
  generation, computer use, hosted MCP), audio and video input and the Files
  API are unsupported.
- **Errors are `subscription_sharing_*` codes, each with a prescribed
  recovery.** A usage limit is a 429 that is not retried and that points the
  person at ChatGPT's usage settings.
- **Sign-out revokes the refresh token.** When revocation cannot be confirmed,
  the local tokens are cleared anyway and the person is told where to
  disconnect the app in ChatGPT.
- **The UI guidelines set the words:** "Continue with ChatGPT" to start, a
  one-time "You're using your ChatGPT plan" notice, "Using ChatGPT plan" with
  a "Manage usage" link near where the person types, and "Manage usage" as
  the first action on a usage-limit error.

**WHAT NOBODY KNOWS UNTIL SOMEONE SIGNS IN**, which is why slice 0 exists. The
pages do not say whether a plan token takes function tools, image input or a
reasoning effort; what the stream reports as usage; which models a Plus
account lists; the address of ChatGPT's usage settings; or what a limit looks
like before it is reached.

Pages read: `https://developers.openai.com/siwc`,
`https://developers.openai.com/siwc/token-sharing-open-source` and its
`sign-in`, `models-and-inference`, `token-reference`,
`profiles-and-sessions`, `errors-and-recovery`, `preview-limitations` and
`self-hosted-vms` pages, `https://developers.openai.com/siwc/ui-ux-guidelines`,
and `https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt`.

### Slice 0, first run (2026-10-26, batch 181)

The owner ran the probe on their own account: 27 steps on `gpt-6.1-sol`, the
first model listed, signed out at the end. Its guard withheld nothing, and a
separate scan of the results file found no email, token, client id or
account id.

**MEASURED:**

- **The sign-in is as documented.** The callback carried `client_id`
  (`oaiapp_`, 32 characters), `code`, `scope` and `state`, and all six scopes
  were granted. The ID token is RS256 with a `kid`, verified against the
  published keys, with the nonce matched. It names no plan: its namespaced
  claim holds a salt and nothing else. The access token is a JWT for
  `https://api.openai.com/v1`. Both last 3600 seconds.
- **The token response has a field no page mentions, `earliest_refresh_at`.**
  Its value was not recorded. A refresh less than two minutes after sign-in
  succeeded and rotated the refresh token.
- **A reused refresh token was accepted.** Offering the replaced one again
  answered 200, and the newest access and refresh tokens kept working -- not
  the `refresh_token_reused` refusal the pages describe. CG4's lock stays: a
  grace window is the server's choice and not a promise, and nobody has
  measured how long it lasts.
- **Revocation ends the access token as well.** An empty 200, after which the
  access token answered 401 `invalid_token` at once, and the refresh token
  answered `invalid_grant` asking for a fresh sign-in.
- **Seven models are listed, of nine:** `gpt-6.1-sol` with a 500,000-token
  context window, and `gpt-6-astra`, `gpt-6-sol`, `gpt-6-luna`,
  `gpt-5.6-sol`, `gpt-5.6-terra` and `gpt-5.6-luna` at 272,000. Every one
  takes text and image input and parallel tool calls. Each entry also
  carries Codex's own configuration -- its base instructions and model
  messages, `tool_mode: code_mode_only`, a minimum Codex client version --
  which the harness has no use for and does not forward.
- **Refused, conclusively:** `stream: false` (400, "Stream must be set to
  true"); `temperature` (400, an unsupported parameter); efforts `none` and
  `minimal` (400 `unsupported_value`, whose message lists low, medium, high,
  xhigh and max for `gpt-6.1-sol`, while the model list also offers
  `ultra`); and Chat Completions (401 `rejected_by_access_enforcement`),
  which is CG3's premise measured. A refusal comes in either of two shapes,
  `{"detail": ...}` or the standard error object.
- **No rate-limit headers.** `x-codex-*` headers instead, among them
  `x-codex-safety-buffering-enabled: true`, whose meaning no page states.

**NOT MEASURED, BY THE PROBE'S FAULT.** Every request OpenAI admitted --
plain, `instructions`, the system and developer items, `max_output_tokens`,
efforts low to xhigh, encrypted reasoning, the tool call and the image --
answered 200 with a stream that carried no `Content-Type` header. The probe
took a missing type for "not a stream" and discarded the body. A 200 at
admission does not say the stream completed, so what each returned is
unknown: whether a system item is refused inside the stream, whether
function tools work under `code_mode_only`, whether an image is seen, and
what usage the stream reports. The probe is fixed and checked against a
fake that omits the header the same way; it now also tries `max` and
`ultra` and records where `earliest_refresh_at` points. A second run is owed
before slice 2, and so is the address of ChatGPT's usage settings (CG8).

### Slice 0, second run (2026-10-26, batch 182)

The owner ran the fixed probe: 29 steps on `gpt-6.1-sol`, signed out at the
end, and again the guard withheld nothing. Every request OpenAI admitted
streamed to `response.completed`, so the first run's gap is closed. Each
request took three to nine seconds.

**MEASURED:**

- **The stream is the Responses stream, with two additions and no
  `Content-Type`.** Both runs streamed without the header. The events are the
  documented ones plus `response.metadata`, and a message item carries a
  `phase` key the documentation does not describe. A translation has to
  ignore an event or a key it does not know, not fail on it.
- **Usage arrives on `response.completed`:** `input_tokens`, `output_tokens`,
  `total_tokens`, cached and cache-write counts, reasoning tokens, and an
  `attribution` breakdown by item id that nothing here needs.
- **Function tools work, whatever `tool_mode: code_mode_only` means.** One
  request asking for two cities got two `get_weather` calls in one response.
  The calls, handed back verbatim with their item ids and statuses next to
  their results, completed the turn, `store: false` notwithstanding. Since
  that variant worked, the variants without ids were not tried.
- **A system item was accepted and obeyed**, against the preview-limitations
  page: the model answered in French as the item told it to. CG3 still sends
  the system prompt as `instructions`, which also worked; the usage counts
  it under its own heading.
- **Efforts for `gpt-6.1-sol` are low, medium, high, xhigh and max.** `max`
  completed. `ultra`, which the model list offers, is refused as
  `invalid_value`, and the refusal lists the route's whole vocabulary: none,
  minimal, low, medium, high, xhigh and max. `none` and `minimal` are
  refused for this model as in the first run. So the model list's
  `supported_reasoning_levels` is not the route's answer, and slice 2 must
  not take it as one.
- **Encrypted reasoning arrives unasked.** Every response that reasoned
  carried a `reasoning` item with `encrypted_content` of about 1.7 to 2 KB,
  without `include`, and with an empty summary. An `include` of
  `reasoning.encrypted_content` is accepted too. Whether to hand it back on
  later turns is slice 2's question under §44's record.
- **An image is delivered and was misread once.** A data-URL `input_image`
  was accepted, and the model named a colour, so it saw something. The
  image was a solid red 8x8 PNG, checked red pixel by pixel, and the model
  called it "Peach". One swatch shows delivery and says nothing about how
  well a real image is read, so CG7 keeps images off until one is tried.
- **`max_output_tokens` is accepted** (64, on a two-word answer).
- **`earliest_refresh_at` is epoch seconds, about 3,240 seconds after
  issue** -- some six minutes before the hour runs out. It is advice and not
  a floor: a refresh about two minutes after sign-in succeeded in both runs.
  Slice 1 refreshes after it and before expiry, which is CG4's window.
- **A reused refresh token was accepted again**, immediately, with the newest
  tokens still working afterwards, as in the first run.
- **After revocation the access token is refused** with 401 `token_revoked`,
  in the standard error shape this time, where the first run got
  `invalid_token` in the `{"detail": ...}` shape. Either has to read as
  "signed out".
- **No rate-limit headers in either run.** The `x-codex-*` headers repeat,
  naming `gpt-6-luna` as a "faster model" for safety buffering.

**The usage-settings address**, which the API cannot report, was read by
the owner from ChatGPT the same day (batch 183):
`https://chatgpt.com/settings/usage?tab=overview`. CG8's Manage usage link
points there. Slice 0 is complete.

### Slices

- **Slice 0 -- the measurement** (CG7). The owner signs in on their own Plus or
  Pro account and the probe asks what the pages leave open: the model list, a
  plain streamed answer, a function tool and its result handed back, an
  image, each reasoning effort, the usage on the completed event, and the
  usage-settings address. It prints statuses and shapes, never a token. The
  answers are written into this section before slice 2 is.
- **Slice 1 -- signing in, staying signed in, signing out. BUILT in batch 184.** `/connect chatgpt`
  (CG2, CG5, CG6), the token file and its refresh (CG4), the first-sign-in
  notice (CG8), and `/disconnect <name>` for every provider (CG9).
- **Slice 2a -- the shapes a second turn needs** (CG17). A third probe run
  on the owner's account, through the transport slice 2b uses, before any
  translation is written. Planned in batch 186, measured in batch 187.
- **Slice 2b -- the Responses path. BUILT in batch 188.** The CHATGPT translation in
  `core/client.py` (CG3, CG18, CG21, CG22), built against the answers of
  slices 0 and 2a; the error mapping (CG10); the keyless entry (CG20); and
  the "Using ChatGPT plan" indicator and the limit message (CG8, CG19).

### Slice 1, built (batch 184)

`core/chatgpt_auth.py` holds the credential and nothing else: discovery,
the one-shot listener, the code exchange, the ID token check, the token
file under its cross-process lock, the refresh, and the revocation.
`/connect chatgpt` drives it; `/disconnect` is new and covers every
provider. The owner chose six things before it was built (CG11-CG16):
slice 1 ships on its own, with `/model CHATGPT` refused until slice 2; one
ChatGPT account per install, forgettable; a key's removal blanks it and
keeps the entry; `/disconnect` confirms first; the provider in use may go,
and is said to; PyJWT is declared.

**Not measured, and said where it is used:** which tab of ChatGPT's settings
lists connected apps. OpenAI's page says only "in ChatGPT Settings", so the
revoke page is `https://chatgpt.com/settings`, the root of the pages the
owner's usage address showed exist. The owner's live check of slice 1 is
where the tab gets read.

### Slice 1, live check (2026-10-27, batch 185)

The owner ran, in a local TUI on their own account: `/connect chatgpt`,
`/model CHATGPT`, `/disconnect chatgpt`, `/connect chatgpt` again, and
`/disconnect chatgpt --forget`. **The sign-in and the sign-out both worked,
both times.** The token file afterwards, read by its structure alone: the
host id and the four endpoints, with no registration and no session -- what
`--forget` is meant to leave -- and both it and its lock file ignored by git.

**What the check found:** the owner could not tell plain `/disconnect
chatgpt` from `--forget`. Nothing was wrong underneath: the difference shows
only at the NEXT sign-in -- the same client id reused, or a fresh
registration that may be another account and shows the first-sign-in notice
again -- and only `--forget`'s result said anything about the registration.
CG12 is amended accordingly: both forms now say what happens to it.

**Not reported, so not recorded as measured:** whether OpenAI asked for
consent again on the second sign-in, which reused the saved client id; and
which tab of ChatGPT's settings lists connected apps, so the revoke page is
still the settings root.

### Slice 2, planned (batch 186)

The owner chose six things before anything was written (CG17-CG22): measure
first; hand reasoning back and show its summaries; a clickable header; a
keyless `providers.json` entry; the openai SDK as the transport; and effort
levels read from the model list, filtered.

**WHY A THIRD MEASUREMENT.** Slice 0 sent single requests. A conversation's
second turn sends shapes none of them did:

- an earlier assistant reply, as an input item;
- the harness's own function calls, which it stores as `{id, name, input}`:
  no `fc_` item id and no status, the variant slice 0 skipped because the
  verbatim one worked. After a `/model` switch, they also carry call ids
  another provider wrote (`toolu_...`, a uuid4);
- a reasoning item handed back with `store: false`, inside a tool loop and
  before the next user message. Slice 0's tool call reasoned too little to
  produce one, so that variant was never sent;
- the harness's real tool schemas. A function tool sent without `strict`
  may be held to strict mode, the Responses reference's default, and none of
  the fifteen the registry advertises by default meets strict mode's rules
  (measured here: every object would need `additionalProperties: false` and
  every property required). Slice 0's one tool was written to meet them.

Slice 2a also asks for reasoning summaries, with and without an effort; the
model list says every model supports them and defaults them off. It sends
`max_output_tokens` at the harness's 16,000, and effort `none` to every
listed model, whose refusal names that model's levels, to check CG22's rule
on each. It records every event type the SDK yields and every message
`phase`.

**WHAT WAS CHECKED HERE, against the pinned openai 2.45.0, before it was
chosen** (CG21):

- `api_key` may be a callable. `_prepare_options` calls it before every
  request whose options carry `bearer_auth`, the default, so a refreshing
  token needs no other plumbing.
- The stream path never reads `Content-Type`, which the plan route never
  sends.
- The stream raises only on an event whose top-level `error` key is an
  object, so the Responses `error` event and `response.failed` arrive as
  events the translation has to read itself.

**ADOPTED DEFAULTS** (implementation-level; the owner may overturn any):

- A usage limit ends the turn and any pipeline run it is part of. Nothing
  retries it, and the person's next message makes one attempt.
- An ineligible account is told once per session.
- `/model` and `/effort` offer the models the list marks `visibility:
  list`; a hidden one still works when named.
- The context window is the list's `context_window`, not the larger
  `max_context_window`.
- Never sent: Codex's `base_instructions` and `model_messages`,
  `service_tier` and the fast tiers, `previous_response_id`, `temperature`,
  and any hosted tool.

### Slice 2a, measured (2026-10-27, batch 187)

The owner ran the turns probe on their own account: 25 requests on
`gpt-6.1-sol` through the openai SDK, set up as slice 2b will set it up,
then a sign-out. The guard withheld nothing, and a separate scan of the
results file found no token, email, client id or refresh token.

**MEASURED:**

- **An earlier reply goes back as a plain message.** `{"role": "assistant",
  "content": "<text>"}` completed, and the model used it: it named the
  colour the earlier turn was told. Two user messages in a row completed
  too.
- **The harness's own tool schemas are taken as they are.** All fifteen,
  sent without `strict`, completed with a `get_time` call, so strict mode was
  not applied to them although none meets its rules. `strict: false`
  completed the same way. The fifteen cost about 3,600 input tokens a
  request.
- **A call goes back without its item id.** `{type, call_id, name,
  arguments}` with its `function_call_output` completed, and so did the
  same call under a `toolu_...` call id and under a uuid4, which is what a
  thread holds after a switch from Anthropic or Google. The `fc_` id need
  not be kept, so §82's per-call record has no counterpart here.
- **A reasoning item goes back before the next user message**, with its id
  and without it, under `store: false`. As the SDK parses it, with `None`
  fields left out, it holds `content`, `encrypted_content` (about 1.8 KB),
  `id`, `summary` and `type`.
- **A summary is asked for with `reasoning.summary: "auto"`, and it streams
  as `response.reasoning_summary_text.delta`**: 95 deltas and 389
  characters under a bold heading, when it was asked for on its own. Asked
  for beside effort `high`, on the same question, no summary came; both
  answered 200. "auto" leaves the choice to the server, and one sample each
  is not a rule. Neither showed more output tokens than the control.
- **`max_output_tokens: 16000`** is accepted.
- **CG22's rule holds wherever the route answers.** `gpt-6.1-sol` and
  `gpt-6-astra` refuse `none` and name low, medium, high, xhigh and max:
  exactly the list's levels with `ultra` taken out. The other six accept
  `none`, a level their list entries do not name, so there the rule offers
  less than the route takes and never more. Whether each of low to max is
  accepted on those six was not sent.
- **The list names eight models now:** `gpt-6.1-terra` is new, at 500,000
  tokens, beside the seven slice 0 saw.
- **The SDK carries all of it.** The key function was called 25 times for
  25 requests. No stream carried `Content-Type`, and the SDK read every
  one. Its requests send its own `User-Agent` and `x-stainless-*` headers
  and no `OpenAI-Organization` or `OpenAI-Project`; no `OPENAI_*` variable
  is set on the owner's machine, so an install where one is set was not
  seen. The route sets a cookie, and the SDK's client sends it back.
- **An event the SDK does not know is parsed as the wrong class.**
  `response.metadata` came out as a `ResponseAudioDeltaEvent` whose `type`
  still reads `response.metadata`. The translation must dispatch on `type`,
  never on the class.
- **The sign-out is as before.** Revocation answered an empty 200; the
  access token was then refused with 401 `token_revoked`, and the refresh
  token with `invalid_grant`.

**NOT MEASURED:**

- **A reasoning item handed back inside a tool loop.** At xhigh and at max
  the model called `get_time` without reasoning first, so no response
  carried both a reasoning item and a call. The item is accepted as input,
  with or without its id, before a user message; whether slice 2b also
  sends it before a call's output on that evidence is the owner's to decide
  before the build.
- **`none` as an offered effort.** Six models take it and their list
  entries do not name it, so CG22's rule does not offer it. Whether
  `/effort` should is the owner's to decide before the build.
- **A failure inside a stream.** Nothing failed, so neither an `error`
  event nor `response.failed` was seen.

### Slice 2b, built (batch 188)

The plan answers. The owner settled the two things slice 2a left open
(CG23, CG24): reasoning goes back everywhere, the tool loop included, and
`/effort` does not offer `none`.

**WHAT WAS BUILT:**

- **The client** (`_chatgpt_client`) is the openai SDK at
  `chatgpt_auth.RESOURCE`. Never the entry's `API_URL`: the token is minted
  for that resource alone, and a hand edit must not send it elsewhere.
  `api_key` is the function `chatgpt_auth.access_token`, and
  `max_retries=0`. A hosted deployment is refused, as the sign-in is (CG1).
- **The translation:**
  - an earlier reply as a plain assistant message;
  - a call as `{type, call_id, name, arguments}`, with no item id;
  - a result as `function_call_output`, its images replaced by IM5's note
    (CG7);
  - tools in the flat shape, without `strict`;
  - each turn's reasoning items ahead of its text and calls, under
    §44's pair rule (CG18, CG23).
- **The request** carries `instructions`, the whole history in `input`,
  `store: false`, `stream: true`, `max_output_tokens`, `reasoning.summary:
  "auto"` with the effort when one is set, and `include` for the encrypted
  reasoning. A temperature is dropped with a warning.
- **The stream** is dispatched on `type` alone:
  - text deltas become text, and summary deltas become thinking
    (§38);
  - function calls go through `_tool_arguments`;
  - reasoning items go into the record;
  - usage comes off the completed or incomplete event under D21, and
    `max_output_tokens` reads as the cut-off it is;
  - an `error` event or a `response.failed` is read by hand.
- **CG10, code by code:**
  - a usage limit becomes `ChatGPTUsageLimit`, whose sentence starts
    "Manage usage:" and which nothing retries;
  - ineligibility is told in full once per process;
  - an unsupported capability names its param;
  - a 401 refreshes once and the request goes again.
    `access_token(replacing=)` spends a refresh only while the file still
    holds the refused token. A second 401 says to sign in again and keeps
    the tokens;
  - a refresh that could not be made is a `ConnectionError` the loop
    retries;
  - every other 429 and 5xx stays the SDK's error, retried with the loop's
    existing bounded backoff.
- **Effort and the window come off one read of the model list.** The levels
  are the entry's that the route's vocabulary names, with `none` and `ultra`
  never offered; when the list cannot be read, the static table is filtered
  the same way. The window is `context_window`.
- **The keyless entry** (CG20) is written by the sign-in and, for a sign-in
  made before this batch, by the first `/model CHATGPT`. `/disconnect` keeps
  it. `/model CHATGPT` refuses only while signed out, which lifts CG11.
- **The header** (CG19) shows "Using ChatGPT plan" beside the model, and
  Manage usage as a click through an `App.format_title` override. A usage
  limit's line leads with Manage usage wherever it lands: a turn, a one-shot
  or a research run.
- **Replay** shows a stored summary; the ciphertext beside it shows nothing.

**ONE ADOPTED DEFAULT IS MOOT.** `/model` has no picker, so "offer the
models the list marks `visibility: list`" constrains nothing. A hidden model
works when named, and its levels and window come from its own entry.

**OWED: the owner's live check.** Inside it is CG23's one unmeasured case: a
tool-using turn at a high effort whose reasoning goes back before the call's
output.

### Slice 2b, live check (2026-10-27, batch 189)

The owner ran, in a local TUI on their own account: `/connect chatgpt`,
`/model CHATGPT gpt-6-luna` (after a misspelt first try), `/effort xhigh`, a
question about the tools, and a turn asking for a dummy tool call. Read from
the owner's screenshot, and from the stored thread's structure -- block
types and call names, never text or ciphertext:

- **The plan answers.**
  - The sign-in said "Connected the ChatGPT plan as CHATGPT. Choose a
    model".
  - The header read `CHATGPT | gpt-6-luna | Using ChatGPT plan · Manage
    usage`, with Manage usage drawn as a link.
  - The sidebar's window read 272k: gpt-6-luna's `context_window`, off the
    plan's list.
- **Summaries show as thinking**: "Preparing tool list", "Preparing 1+1
  evaluation".
- **A two-turn chat and a tool loop at xhigh both completed**: symbolic_math
  evaluated 1 + 1, and the answer said 2.
- **CG23's unmeasured case passed live.** The assistant row that called
  symbolic_math holds a reasoning record (CHATGPT, gpt-6-luna, one
  `reasoning` block). The request after the tool result handed it back
  before the call's output -- the tool-loop shape slice 2a could not produce
  -- and completed with the final answer. In the same thread, the first
  turn's reasoning went back before the second user message: slice 2a's
  measured shape.

**WHAT THE CHECK FOUND, AND BATCH 189 FIXED:**

- **A false warning.** "CHATGPT has no API_KEY in providers.json -- calls
  will fail unless it is a local endpoint that needs none" appeared in red,
  at launch and after each `/model CHATGPT`, about a plan that was signed in
  and answering. Launch, `/model` and `/critic` / `/embedder` each tested
  the key on their own. There is one test now,
  `credentials.missing_credential_message`: it asks the plan about its
  sign-in and every other provider about its key, and tells a signed-out
  plan to run `/connect chatgpt`.
- **A misleading warning.** The misspelt `gpt-6-luba` fell through to the
  static table's warning, which advised adding a `config.MODEL_EFFORT_LEVELS`
  entry and named `ultra`, a level the CHATGPT filter removes after that
  warning is written. An unlisted name is now said in the plan's own terms:
  it is not in the model list, it will probably be refused, and here is
  what the list does name.

**One observation, not acted on:** the model filled every optional
symbolic_math parameter, with `null` wherever a parameter has no default.
symbolic_math accepted it. Whether every tool's parameter model accepts
`null` for an optional field was not checked.

**Not reported in batch 189:** what Manage usage opened, and
`/disconnect chatgpt` followed by a message. The screenshot ends before
them.

### The plan's nulls, checked (batch 190)

The live check's one open observation, checked offline at the owner's
request. **The model does not send stray nulls.** The symbolic_math call's
arguments are exactly that tool's nine declared defaults, and its nulls are
defaults the schema itself declares: typed `[..., "null"]` with a default of
null. Each tool's arguments were built from its own schema and validated by
its own parameter model, with no tool run:

- **Every optional parameter at its declared default** -- what the model
  did -- is accepted by all sixteen tools that have a parameter model.
- **Every optional parameter null, ignoring the defaults,** would be
  refused by thirteen of them. The live check says the model does not do
  that.
- **The five tools without a parameter model** declared no default for
  their optional parameters, so what the model sends for those is unseen.
  `ask_user` and `read_project_doc` already read a null as absent.
  `pin`/`unpin` refused a null `last_n`, and `remember` a null `scope`, each
  with a readable error that cost a turn.

**Fixed in batch 190, at the owner's request:**

- `pin` and `unpin` declare `last_n: 1`, and `remember` declares `scope:
  "project"` -- the defaults their code already used -- so the model sends
  those.
- An explicit null is read as absent in both handlers. Only null: an empty
  string or any other wrong value is still refused, never coerced.

MCP tools' schemas belong to their servers and were not checked.

### Final owner checks and the header (batch 203, 2026-10-29)

The owner confirmed the two unreported live steps: Manage usage opens the
usage tab for the logged-in user in their browser, and a message after
`/disconnect chatgpt` correctly errors because the plan is signed out.
The owner's screenshot also showed Using ChatGPT plan after disconnect,
and they reported the same label after restarting.

Verified against production code before the fix: `refresh_status` added the
label solely when the selected provider was CHATGPT. Disconnect already
called that refresh and kept the remembered model; startup called it too.
Neither path consulted the token file. Three regressions failed on the old
code: both disconnect forms and a sign-in with no plan access.

`refresh_status` now reads `chatgpt_auth.status()`: signed out shows
`Signed out | use /connect or add API key`; a sign-in without plan scope shows
`Plan access not granted | use /connect or add API key`. Only signed-in plan access
gets Using ChatGPT plan and its Manage usage link. The real sign-in and
sign-out path, with only OpenAI's transport faked, is checked through
restart and reconnect with and without `--forget`.

**§83 is complete.**

### What §83 deliberately does not change

**No hosted deployment offers it** (CG1): not the shared demo, and not a
single-user duplicate, which is remotely hosted too.

**`OPENAI` is untouched.** An API key keeps Chat Completions and keeps being
billed to its own account.

**Identity-only sign-in is not used.** OpenAI offers it to selected commercial
partners, and the harness has no accounts of its own to sign anyone in to.

**Codex's app-server is not used.** OpenAI's guide offers it as another
transport; the harness speaks HTTP to every provider and keeps doing so.

### Design Decisions Record — §83 (CG1-CG24)

| id | decision |
|---|---|
| **CG1** | **Local installs only: no hosted deployment offers the ChatGPT plan.** OpenAI's eligibility names open-source and locally hosted apps and sends a remotely hosted or paid one to its interest form, and its redirect reaches only the machine running the browser. `_signs_in_here` answers no for CHATGPT on every hosted deployment, shared or single-user, and `/connect chatgpt` there says why. HD5's list grows for local installs by HD5's own test; the shared demo's list does not change. Filing the interest form is the owner's call and is not made here. **Amended in batch 195**: on a hosted deployment `/model CHATGPT`, `/critic` and the launch warning say the same sentence, signed in or not, where they said `/connect chatgpt` signs in -- which that deployment refuses. `/model` refuses the switch there too, since a token file carried onto one still cannot reach the plan (`core/client.py`); the sentence is `core/chatgpt_auth.LOCAL_ONLY`, so every place says it in one wording |
| **CG2** | **The ChatGPT plan is its own provider, `CHATGPT`, connected by `/connect chatgpt`; the owner's choice.** Its billing, credential, endpoint and restrictions all differ from an OpenAI API key's, so one name for both would make one provider behave two ways. `/model` moves between the two like any other pair. Declined: a sign-in mode on `OPENAI` |
| **CG3** | **CHATGPT gets a Responses API path in `core/client.py`, used by it alone.** `OPENAI` and every OpenAI-compatible provider stay on Chat Completions. Each CHATGPT request sends `store: false` and `stream: true`, the system prompt as `instructions` and never as a system item, the whole history in `input` with no `previous_response_id`, and only the harness's own function tools -- never a hosted one |
| **CG4** | **The tokens live in their own file beside `providers.json`, 0600 and written atomically; the owner's choice.** `chatgpt_auth.json` holds the host id, the issued client id per account, the access token and its expiry, the granted scopes and the rotating refresh token; `providers.json`'s CHATGPT entry holds no secret. A token is refreshed before its hour is out, under one lock across threads and processes, and the replacement refresh token is written before anything uses it, because a reused one is refused. The file joins `providers.json` in `.gitignore` and in every exclusion that keeps that file out of a bundle or a scan. Declined: the same fields inside `providers.json`, where every hourly refresh would rewrite every stored key; and the `/secrets` store, where the plan would work only after an unlock in each session |
| **CG5** | **A one-shot listener catches the redirect, and a pasted address completes it when the browser is on another machine; the owner's choice.** The listener binds `127.0.0.1` on a free port for one sign-in, answers `/auth/callback` only, and closes after the first callback whose `state` matches, or on cancel or timeout. Over SSH the browser cannot reach it, so the same prompt also takes the address the browser ended on; it is parsed, its `state` is checked the same way, and it is exchanged with the same `redirect_uri`. Declined: the listener alone, which leaves SSH with no sign-in; and Codex's fixed port 1455, which collides with a running Codex |
| **CG6** | **Registration and verification follow OpenAI's page as written.** The host id is a `urn:uuid` made once per install and kept. The first sign-in sends `dynamic_agent_client`, `ext_agent_host_id` and `agent_name_hint=Venastine Research Harness`, the app's own title; the issued client id is saved per account and reused. The ID token is checked against the published keys for issuer, audience, expiry and nonce. Plan usage is on only when `chatgpt.tokens.use.direct` was granted; otherwise the sign-in is kept and the person is told the plan was not shared |
| **CG7** | **Measure before the translation is written; the owner's choice.** Slice 0 runs on the owner's own Plus or Pro account. It prints statuses and shapes and never a token, and nothing it reads reaches a chat. A capability it did not measure ships off -- an image, for one, is not delivered until `accepts_images` is set for CHATGPT on a measurement. Declined: building from the pages and measuring later |
| **CG8** | **The TUI follows OpenAI's UI guidelines; the owner's choice.** The sign-in is offered as "Continue with ChatGPT". The first sign-in with plan usage shows a one-time modal, "You're using your ChatGPT plan", saying that eligible requests use the plan and that usage is managed in ChatGPT's settings, with "Got it". While CHATGPT is the provider, the header shows "Using ChatGPT plan" beside the model with a Manage usage link, and a usage-limit error leads with Manage usage. Declined: the same words as transcript lines only |
| **CG9** | **`/disconnect <name>` removes any provider's stored credential; the owner's choice.** It deletes the entry from `providers.json` or from the session's overlay and forgets the cached client. For CHATGPT it first revokes the refresh token at OpenAI's revocation endpoint -- an empty 200 is success, a network error or a 5xx is retried with backoff -- and when revocation cannot be confirmed it clears the tokens anyway and says where to disconnect the app in ChatGPT. For every other provider the harness cannot revoke, so it says where the person can: the sign-in's page in `_REVOKE_PAGES`, or the preset's key page for a pasted key. Declined: a sign-out for ChatGPT alone |
| **CG10** | **OpenAI's error table is followed code by code, and a passing failure never deletes a credential.** A usage limit (429) pauses plan requests, points at Manage usage and is never retried. An ineligible user (403) is told once, with no retry and no new sign-in. A 503 is retried with bounded backoff. An unsupported capability (400) names its `error.param` and is not resent unchanged. A refresh refused as unusable (`invalid_grant` and its kin) clears the tokens and asks for a new sign-in. A network failure or a 5xx leaves every stored token as it was |
| **CG11** | **Slice 1 ships on its own; the owner's choice.** `/connect chatgpt` and `/disconnect` work before the plan can answer, so the token side can be tried live on the owner's account. `/model CHATGPT` refuses with one sentence saying the plan signs in and answers arrive with slice 2, and no `providers.json` entry is written until then. Declined: one batch with slice 2, and slice 1 hidden from `/connect` until slice 2. **Lifted in batch 188** with slice 2b: `/model CHATGPT` refuses only while signed out, saying how to sign in, and the entry is CG20's |
| **CG12** | **One ChatGPT account per install, and it can be forgotten; the owner's choice.** `/disconnect chatgpt` signs out and keeps the registration -- the host id and the issued client id, which OpenAI says survive revocation -- so the next sign-in reuses it. `/disconnect chatgpt --forget` drops the registration too, so the next sign-in can be another account. A callback naming a client id other than the saved one is refused, as OpenAI's page says. The host id stays even then: it names the install, not an account. Declined: several accounts, switchable. **Amended in batch 185**, after the owner's live check found the two forms indistinguishable on screen: the confirmation and the result of BOTH now say what happens to the registration -- plain `/disconnect chatgpt` that it stays and the next sign-in reuses it without the notice, `--forget` that it is dropped and the next sign-in registers afresh, may be another account and shows the notice again -- from one function, `_registration_clause`, so the two moments cannot disagree |
| **CG13** | **`/disconnect` blanks a key and keeps the entry; the owner's choice.** `credentials.forget_key` empties `API_KEY` and leaves every other field -- the URL, both flags, `echoes_reasoning`, `accepts_images` -- exactly as `save_credentials` keeps them when a key is replaced, so a later `/connect` returns to the same entry. A session-only key (HD5) is dropped from the overlay and the file is never written. Declined: deleting the whole entry |
| **CG14** | **`/disconnect` asks first; the owner's choice.** A `ConfirmScreen`, No focused, names what goes and where the provider's own revoke page is -- the sign-in's, the key page, or both -- because the harness forgets a key it cannot revoke and the key may not be recoverable. Declined: removing at once |
| **CG15** | **The provider in use may be disconnected, and it is said; the owner's choice.** The confirmation and the result both say the next message needs `/model` or `/connect`; nothing switches behind the person's back. Declined: refusing until another provider is chosen, which would also block disconnecting the only one |
| **CG16** | **PyJWT is declared, `>=2.10.1,<3`; the owner's choice.** It checks the ID token (CG6) and was already in the hard closure through mcp, so declaring it adds nothing to an install and stops the check depending on mcp happening to pull it in. Declined: an RS256 check written here on `cryptography` |
| **CG17** | **Slice 2 measures before it translates; the owner's choice.** A third probe run on the owner's account (slice 2a) sends what a conversation's second turn sends -- an earlier reply, the harness's own calls without item ids and with other providers' call ids, a reasoning item handed back, the registry's real schemas -- through the transport slice 2b uses, and its answers are written here before the translation is. CG7's rule, applied to the shapes slice 0 did not send. Declined: building on the documented shapes and letting the live check find what breaks |
| **CG18** | **Reasoning goes back to the model that wrote it, and its summary is shown; the owner's choice.** A response's reasoning items are kept in §44's record (`ModelResponse.thinking`) as the SDK parsed them, and handed back unchanged, ahead of that turn's text and calls, when the record's provider and model are the ones being called; a switch drops them, §44's pair rule. `reasoning.summary` is requested, and its deltas stream as thinking the way every other provider's do (§38). Each half ships only if slice 2a shows the route accepts it. Declined: handing reasoning back without showing a summary; and dropping it, as OPENAI's Chat Completions path does |
| **CG19** | **The header carries the indicator and the link; the owner's choice.** While CHATGPT is the provider the header reads `CHATGPT \| <model> \| Using ChatGPT plan · Manage usage`, and Manage usage is a click. Textual's header cannot hold a URL, so the app overrides `App.format_title` and the words carry one fixed action, `app.manage_usage`, which opens `chatgpt_auth.USAGE_URL` the way the transcript opens a link. The action is a constant: nothing a model or a provider sends reaches it. Declined: a line above the prompt, where OpenAI's guidelines place it; and the words alone, with a `/usage` command **Amended in batch 203**, from the owner's live check: the label and link require both a sign-in and plan access from the token store. A selected but signed-out CHATGPT provider says Signed out with use /connect or add API key; a sign-in without plan scope names the missing access. Disconnect, reconnect and startup share that status producer |
| **CG20** | **CHATGPT gets a keyless `providers.json` entry; the owner's choice.** A completed sign-in writes `API_URL` `https://api.openai.com/v1`, an empty `API_KEY`, `is_v1_compatible: false` and `supports_stream_usage: true`, so `/model`, the launch restore and the per-provider flags read it as they read every other entry, and CG7's `accepts_images` has a place to be set on a measurement. `/disconnect chatgpt` keeps it, as CG13 keeps a key's entry, and signs out; `/model CHATGPT` while signed out says to run `/connect chatgpt`. CG11's refusal is lifted when slice 2b lands. Declined: constants in code, with a CHATGPT case at each reader |
| **CG21** | **The openai SDK carries the requests; the owner's choice.** `client.responses.create(stream=True)` on the pinned openai 2.45.0, with `api_key=chatgpt_auth.access_token` -- a callable the SDK calls before every request, so the hourly refresh rides on it -- and `max_retries=0`, so CG10 decides every retry and the SDK decides none. `test_sdk_conformance.py` pins what this rests on. Declined: httpx by hand, the probe's transport, which would add an SSE reader and a second error vocabulary for `core/provider_errors.py` |
| **CG22** | **Effort levels are the model list's, filtered to the route's vocabulary; the owner's choice.** `/effort` on CHATGPT offers the levels `/v1/models` lists for the model that the route's own vocabulary contains: none, minimal, low, medium, high, xhigh and max, from slice 0's `invalid_value` refusal. For `gpt-6.1-sol` that is low to max, which is what was measured, and `ultra`, listed and refused, drops out. Slice 2a checks the rule on every listed model. Declined: a table of measured models only |
| **CG23** | **Reasoning goes back everywhere, the tool loop included; the owner's choice.** A turn's reasoning items go back ahead of its text and calls whether it ended in text or in calls, on §44's pair rule. Slice 2a measured the item accepted under `store: false`, with its id and without, before a user message. Before a call's output it was never sent, because the model did not reason before a trivial call, so the owner's live check is where that is seen. Declined: only before user messages; and dropping the reasoning and resending once on a refusal. **Seen working in batch 189**, the owner's live check: a symbolic_math call on gpt-6-luna at `/effort xhigh` stored a reasoning item, and the request that handed it back before the call's output completed |
| **CG24** | **`/effort` does not offer `none`; the owner's choice.** Six models accepted it in slice 2a and two refused it, and no list entry names it, so CG22's rule stays whole: a table of the six would go stale with a roster that changed between two runs a day apart. Declined: a measured table of the six |

---

## §82. Gemini 3's thought signatures, and a pin that could not carry them

**Built in batch 172**, found while adding Google to §81's image input. The
owner asked for images on Google, and the live measurement that shape needed
turned up a defect underneath it: no GOOGLE tool loop could finish. Four
decisions, GS1-GS4; the first is the owner's.

**WHAT WAS MEASURED** on 2026-10-25, with the owner's free-tier key, over raw
REST and through the SDK:

- Every model a new account can call is Gemini 3: `gemini-2.5-flash` answers
  404, "no longer available to new users".
- A Gemini 3 response puts a `thoughtSignature` on its function-call part, and
  only on the first call of a parallel batch.
- Replaying that call without it is a 400 -- "Function call is missing a
  thought_signature in functionCall parts" -- on gemini-3.1-flash-lite and
  gemini-3.8-flash alike. Only the CURRENT turn is checked: a call before the
  latest user text passes unsigned.
- google-genai 1.0.0's `Part` has no `thought_signature` field, so the parse
  dropped it. Plain chat and streaming worked; the second request of every
  tool loop failed.
- Google's placeholder, `skip_thought_signature_validator`, is accepted in
  place of a real signature.

**THE SHAPE.** The stream reads each call's signature off the part that carried
it and records it in §44's reasoning record, `ModelResponse.thinking`, one
block per call. The translation hands each call back exactly what it came
with when the turn's record is this model's (§44's pair), and Google's
placeholder on the first call of a turn it did not write. Nothing new is
persisted anywhere new: the record already had a column, and it already
bypassed the redactor, which a base64 signature needs as much as an
Anthropic signed block does.

**WHAT THE BUMP CHANGED BESIDES.**

- `ThinkingConfig.thinking_budget` exists on 2.29.0, so
  `_google_supports_thinking_budget()` answers True and Google effort is on.
  Every budget in `google_thinking_budgets`, 0 included, was accepted on
  gemini-3.1-flash-lite. On gemini-3.8-flash low, medium and max returned 200
  and the rest met 503 "high demand", which is capacity, not a refusal.
  §9's Google implementation was retested live: chat, streaming, the tool
  loop with the real registry's 16 declarations, and effort `high`.
- `Schema` gained `additional_properties`, `defs` and `ref`. The Gemini API
  refused the first -- 400, `Unknown name "additional_properties"` -- and took
  every declaration with it (GS4).
- The transport is httpx, not requests. The classifier already named httpx's
  `TransportError` and `TimeoutException`, so a GOOGLE connection failure is
  still transient. Retries stay the harness's: with no `retry_options`,
  2.29.0 makes one attempt, as 1.0.0 did.

### What §82 deliberately does not change

**Text-part signatures are not kept.** A response without calls may carry a
signature on its last text part. It is not validated, and the neutral
assistant shape holds one text, so there is no part to hand it back on.
Google recommends it for reasoning quality; it does not require it.

**Thought summaries stay off** (§38 O2). `include_thoughts` is unchanged.

**Thinking tokens are still not counted as output.** Gemini reports
`thoughts_token_count` apart from `candidates_token_count`, and the GOOGLE
usage read takes the latter. That was true before this batch; with effort on
it is larger. Recorded here, not fixed here.

**`thinking_level`**, Gemini 3's native control, is not used. Budgets are what
the map sends, and they were accepted.

### Design Decisions Record — §82 (GS1-GS4)

| id | decision |
|---|---|
| **GS1** | **The google-genai pin moves from 1.0.0 to 2.29.0, the owner's choice, exact like every SDK pin.** 2.29.0 (2026-10-07) was the newest release at least two weeks old on the day it was chosen, and it carries `Part.thought_signature`. The alternative was to ship image input on the old pin and leave GOOGLE tool use failing on its second request. The side effect, accepted by the owner: Google effort is on, because 2.29.0 also carries `thinking_budget`. `test_the_thinking_budget_guard_still_describes_the_pin` is inverted rather than deleted, as its own message asked |
| **GS2** | **A call's signature lives in §44's reasoning record, one block per call, including a call that carried none.** `{"type": "thought_signature", "call_id": ..., "signature": base64 or null}` in `ModelResponse.thinking`, persisted in the `thinking` column like Anthropic's signed blocks and never through the redactor. Per call, because Gemini 3 signs only the first call of a parallel batch. Null is recorded because a model that does not think signs nothing, and "this model attached nothing" must not read as "nothing is known", which would earn the placeholder. No `text` or `thinking` key, so replay renders nothing for it |
| **GS3** | **A turn the target model did not write gets Google's placeholder on its first call, and nothing on the rest.** That covers another provider's turn, another Google model's after a /model switch, a row written before this batch, and a signature that will not decode. Gemini 3 validates only the current turn, so this matters after a mid-turn switch and costs nothing elsewhere. A real signature always wins. Measured accepted (`skip_thought_signature_validator`) |
| **GS4** | **The Schema keys sent to Google are a verified list narrowed to the installed SDK, not every field the SDK has.** `_google_schema_keys` read every `Schema` field so that a new one would be carried with no change. 2.29.0 disproved the premise: its `additional_properties` is a Vertex AI field the Gemini API refuses, and because the declarations travel together, one refused key fails every GOOGLE call. `_GOOGLE_SCHEMA_VERIFIED` is the 22 fields 1.0.0 had, verified on the wire by batch 132 and §9. `test_every_VERIFIED_schema_key_is_still_a_field_on_the_pinned_type` names the SDK's extra three, so a new field is a decision to measure rather than a silent omission or a 400 |

---

## §81. An image a tool reads, delivered to a model that can see it

**Built in batch 171** -- on its own branch, as batch 159 and §76, which `main`
used for other work before the branch merged; renumbered on 2026-10-25, the
owner's choice -- from the owner's question whether a multimodal model
behind a compatible API could take non-text input by reading it from the
workspace. It could not. Every path into a conversation was text: a user row
was a string, a tool result was `str(result)`, `read` either ran markitdown or
decoded with `errors="replace"`, `fetch_url` decoded the body, and MCP's
`_normalize` dropped image blocks by decision (A32). The owner asked for the
smallest change that gives a model eyes, with no attachment UI in the harness,
and ruled on the shape before any code was written. Eight decisions, IM1-IM8.

**WHAT MADE IT MORE THAN ONE FUNCTION.** Measured before designing, against the
three pinned SDKs. Anthropic 0.116.0's `tool_result` content is
`str | Iterable[TextBlock | ImageBlock | ...]`, so an image fits inside its own
result. openai 2.45.0's tool message content is
`str | Iterable[ChatCompletionContentPartTextParam]`: text parts ONLY, so an image
from a tool can reach that wire only in a user message. google-genai 1.0.0's
`FunctionResponse` has `id`, `name` and `response` and nothing an image could go
in (batch 173 measured the next pin: 2.29.0 has `FunctionResponse.parts`, and
Gemini 2.5 refuses it -- IM9). So the neutral shape no longer translated nearly 1:1. Separately, every layer
that measures or rewrites the conversation assumed text: the compactor sizes
by characters, the output redactor runs its patterns over every string value,
and thirty-five sites in sixteen modules read a message's `content` as a
string.

**THE SHAPE.** A new tool, `view_image(path)` (IM1), reads the file, judges its
format from its leading bytes (IM7), and hands the base64 to the memory with
`attach_image(call_id, ...)` (IM3). The loop's ordinary `add_tool_result` then
writes the image into a new nullable `MessageLog.images` column of that same
row (IM2). The tool's RESULT is one sentence naming what was attached. So the
bytes never pass the redactor, the `tool_result` event, the transcript, replay
or `/copy`, and `content` stays the string all thirty-five readers expect.
Two readers know the column exists: provider translation (IM4, IM5) and the
compactor's size proxy (IM8).

**WHO IS OFFERED IT.** Whether an image can reach the model is a property of
the run: its provider, and what its thread is. `RunInfo.images` is computed once
by the loop and read twice, by the schema list and by the handler, so the two
cannot disagree (IM6). A provider opts in with `accepts_images: true` in
`providers.json`, on `echoes_reasoning`'s terms. A research pass never gets
the tool, because the pipeline's sources, claims and grounding are all text.

### What §81 deliberately does not change

**MCP image blocks are still dropped.** A32's decline stands, and its in-band
placeholder still tells the model. Passing them through is a separate step, now
a small one: `_normalize` would attach rather than drop, through the memory, as
`view_image` does.

**Google was deferred until batch 173.** Its wire got IM5's note whatever its
entry said, and a flag set on it was warned about once. Batch 172 (§82) made
a GOOGLE tool loop work at all; batch 173 measured the shape and built it: a
harness turn after the batch, like the OpenAI-compatible wire, with a GIF left
as a note (IM9, IM10). The sibling `inline_data` part this paragraph guessed at
was accepted too, and not chosen.

**A thread's images all travel with every request, and nothing bounds their
sum.** The cap (IM7) is per image. Google documents a 20 MB limit on the whole
request (a later Google announcement raises inline data to 100 MB), and
Anthropic's is 32 MB, so a thread holding several maximum-size images can
outgrow a request on every wire. Recorded in batch 173, not handled.

**No attachment UI and no `@` image.** The owner ruled the harness gets no
attachment channel for now, so the only producer is the tool. §54's `@` names a
FILE in the prompt and is unbuilt. When it is built, an image named that way
would reuse IM2's column on a user row rather than invent a second one.

**No downscaling and no dimension parsing.** Both need an imaging dependency the
harness does not carry. The cap (IM7) and the fixed weight (IM8) are what stand
in for them.

**`read` is unchanged.** Its result is pages of text lines with offset and count.
An image is neither, so it gets its own tool and its own permission row.

### Design Decisions Record — §81 (IM1-IM10)

| id | decision |
|---|---|
| **IM1** | **The channel is a dedicated `view_image` tool, not `read`, and it ships disabled like `read`.** `read`'s contract is pages of text lines with `offset` and `count`, which an image has neither of. A separate tool keeps that contract and gets its own rows in both permission tables (D24), so it can be enabled apart from `read`. Both rows ship `false`, because a tool that reads arbitrary workspace files while `read` is off would be a way around that default. The path rules are `read`'s exactly: the same `_file_approval_check`, so outside the workspace asks; the same `_refusal_for` shape; and the protected segment re-tested in the handler, as every file tool re-tests it |
| **IM2** | **The bytes live in a nullable `MessageLog.images` column, in the database, and `content` stays a string.** `thinking`'s precedent: a different kind of thing with different rules, read by two consumers and invisible to the rest, added to existing databases by `ensure_columns()`. Present in the neutral shape ONLY when a row attached one, so every row written before reconstructs exactly as it did, and an unreadable entry costs that entry, never the thread (`_decode_thinking`'s rule). In `app.db` rather than a blob store or a reference to the workspace file. A reference would make a resumed thread send whatever the file holds now. A second store would be a second place `docs/PRIVACY.md`'s "wipe everything" has to name |
| **IM3** | **The image goes from the tool to the memory, never through the tool result.** `view_image` takes the injected `memory` and `call_id`. `attach_image` holds the image under that call id, and `add_tool_result` takes it into the row it writes. So the exemption from redaction that images need is structural rather than a rule. A base64 string run through the secret patterns can be altered, and an altered image is a request the provider rejects. The bytes never enter that path, so the redactor is unchanged and still scans every value of every result. Only first-party code holding the memory can attach; an MCP server's result is a dict and cannot. A call that never gets a result row never gets its image |
| **IM4** | **Delivery is opt-in per provider, and each wire carries the image where its SDK allows.** `accepts_images` in `providers.json`, tested `is True` (A29's reason). Anthropic: image blocks after the text inside the `tool_result`, the text block omitted when empty because the API rejects an empty one. OpenAI-compatible: the tool message keeps its text and says the image follows. One harness-labelled user message carries every image of the batch AFTER the last tool message, because each tool message must directly follow the assistant turn that called it. That message is derived on every request and never persisted, the compaction summary's rule (M8). Google: never, deferred -- until batch 173, which gave it IM9's harness turn. `accepts_images()` in `core/client.py` is the one predicate, read by the loop and by `call_model_stream` |
| **IM5** | **A wire that does not receive an image gets a sentence saying so, never the bytes and never silence.** One rule for a provider not marked `accepts_images`, for a thread that switched to one after the image was attached, and since batch 173 for an image type Google is not sent (IM10). Until then it covered Google whole. A model told nothing answers from a result that reads as complete, which is A32's lesson about MCP's placeholder |
| **IM6** | **Whether a run can deliver an image is decided once, and both the schema list and the handler read that answer.** `RunInfo.images` = the provider accepts images AND the thread is not a research pass (a property of what the thread is, `_derived_compaction_mode`'s argument). `ToolSpec.returns_images` declares the tool. `registry.schemas()` drops it unless told `images=True`, and the parameter DEFAULTS FALSE, so a caller that never heard of images hides the tool rather than offering a result the model cannot see. It is not an `available_check`, which takes no arguments and cannot see the run. A tool the user enabled and the run leaves out is named once in a WARNING (`image_hidden()`, the headless notice's rule). The handler refuses a call made anyway |
| **IM7** | **Format from the bytes, and a cap derived from the smaller wire.** PNG, JPEG, GIF and WEBP, the formats both wires accept, judged by signature and never by extension: a PNG named `.jpg` declared as JPEG is a rejected request. `max_image_bytes` is 3,932,160 (3.75 MiB). Base64 makes that 5 MiB on the wire, which is Anthropic's per-image limit; `CONFIG_ARCHITECTURE.md` carries the arithmetic. A file that grows between the size check and the read is refused, because the read stops one byte past the cap. Google, a wire since batch 173, is sent three of the four (IM10), and its limit is on the whole request rather than per image |
| **IM8** | **The compactor counts an image as a fixed 1,600 tokens, and the summarizer never sees its bytes.** `IMAGE_TOKEN_ESTIMATE` in `core/compaction.py`, beside `CHARS_PER_TOKEN`. Every row-size sum goes through `_row_chars`, and the neutral-shape estimate counts images too, so no floor and no pin cap disagrees about an image. 1,600 is the top of Anthropic's own estimate for an image it has scaled to about 1.15 megapixels, so a large image is counted near its cost and a small one is overcounted. Overcounting folds a little early, where undercounting would let a thread of screenshots run past the window. Counting the base64 LENGTH would read a 1 MB file as 330,000 tokens. `_as_text` reads `content` alone, so a folded image leaves its sentence in the summary and its bytes with the row |
| **IM9** | **Google gets a harness turn after the batch, measured, and the shape Google's own ADK uses (batch 173).** A `FunctionResponse` cannot carry the image on the models a new account can call: google-genai 2.29.0 has `FunctionResponse.parts`, Gemini 2.5 answers "multimodal function responses are not supported for this model", and only Gemini 3 takes it. So one user Content follows the WHOLE batch: per call, a harness-labelled text part, then `inline_data` parts with the DECODED bytes, because `Blob.data` is bytes and a base64 string would be sent as text. Measured on gemini-3.1-flash-lite and gemini-3.8-flash, and through the harness on gemini-3.5-flash-lite. A sibling part inside the function-response Content was accepted too; the turn after the batch was chosen because it leaves the batching predicate alone and is the other wire's rule. Derived per request, never persisted (M8). The owner chose it over bumping the SDK for `FunctionResponse.parts`. A stored copy that will not decode costs that image a note, never the request |
| **IM10** | **On Google, PNG, JPEG and WEBP are sent and a GIF is a note, the owner's choice (batch 173).** Gemini documents PNG, JPEG, WEBP, HEIC and HEIF. Two Gemini 3 models read a GIF correctly when measured, but an undocumented type is not a contract, and an image the endpoint refused would stay in the thread and fail every request after it. `_GOOGLE_IMAGE_TYPES`; the note names the type, and a GIF beside a PNG in one batch leaves the PNG delivered |
---

## §80. The copyright year, kept by a workflow

**Requested and built in batch 169.** LICENSE's appendix and NOTICE both
said `Copyright 2026 Yahya Hammad`, and nothing would ever move either. The
owner asked for a workflow that corrects the year at 23:59 GMT on December 31
so it need not be remembered. `.github/workflows/copyright-year.yml` runs
`scripts/bump_copyright_year.py` then and commits what changed.

### What §80 deliberately does not change

**The holder, the first year and every other line of both files.** The job
touches one line per file, and only when a year is due.

**What a bot commit can start.** A push made with `GITHUB_TOKEN` starts no
workflow, so the New Year commit gets no CI run and no demo deploy
(§79 HD9); the demo's copy catches up with the next human push.

### Design Decisions Record — §80 (LY1-LY3)

| ID | Decision |
|---|---|
| **LY1** | **A range from the first year**, the owner's choice: `2026` becomes `2026-2027`, then `2026-2028`. The first year is the one a copyright notice points at and never moves; a single year replaced each January was the alternative. Never backwards: a year already past the target is left alone |
| **LY2** | **LICENSE and NOTICE together, or neither.** Both carry the line, and NOTICE is where Apache-2.0 attribution lives, so moving one alone would leave them disagreeing. Two files that already disagree, or a file without exactly one copyright line, are refused rather than guessed at, and a test holds the two lines equal |
| **LY3** | **Two schedules and a year that does not depend on which ran.** 23:59 UTC on December 31 is the owner's time; 06:07 on January 1 is the catch-up, because GitHub delays scheduled runs at busy hours and can drop them, and midnight UTC on New Year is the busiest. The year written is next year on December 31 (UTC) and this year on any other day, so an on-time run, a delayed one and the catch-up all write the same, and a second run changes nothing. The job is the only workflow with `contents: write`; if `main` ever requires pull requests or signed commits its push fails and says so, and GitHub disables schedules after 60 days without repository activity |

## §79. A demo nobody has to install

**Requested and designed in batch 163, built across batches 163-169.** The
harness ran where someone installed it -- a clone or the npm package -- and
connecting a model meant copying `providers.json.example` and editing JSON,
which README called "the one setup step they cannot do for you". The owner asked
for a public demo on Hugging Face Spaces and ModelScope Studios, kept current
from `main`, where a visitor can try the harness without installing anything
and connect a model without touching a file. Every decision below was put to
the owner with options and a recommendation before any code was written.

### What was measured or read before anything was designed (2026-10-19)

- **The owner's Hugging Face account is free**, and on a free account the only
  hostable compute Space is a Gradio-SDK app on ZeroGPU, two per account.
  Docker Spaces and the plain CPU tier need a paid plan. ZeroGPU refuses to
  start without at least one `@spaces.GPU` function; a no-op one burns no quota.
  `gr.Server` is a FastAPI subclass, so a Gradio Space can carry custom routes
  and a websocket beside Gradio's own.
- **ModelScope is the international site**, `modelscope.ai`, under the
  organisation `Venastine-Research`. A Studio is fed by a git push to `master`
  (force push prohibited) and redeployed by `POST /openapi/v1/studios/{o}/{r}/deploy`.
  Its free tier is a CPU instance. API-Inference there is
  `https://api-inference.modelscope.ai/v1`, OpenAI-compatible: `/v1/models`
  answered 200 with a live list. A ModelScope access token is account-wide --
  the same token pushes code to the account's repositories. It reports
  streaming usage when `stream_options.include_usage` is sent -- on every
  one of four models measured in batch 167 -- and without it most models
  send usage of zero, so the `/connect` preset sets `supports_stream_usage`.
- **Textual already renders in a browser.** Its web driver
  (`textual.drivers.web_driver:WebDriver`) is what `textual-serve` runs: one
  app subprocess per websocket, framed packets after a `__GANGLION__` line, an
  xterm.js page on the other end. `textual-serve`'s own server is aiohttp-only
  and builds the child's environment with `os.environ.copy()`, so every Space
  secret would reach the child and, through it, the model's tools.
- **Only two providers explicitly invite third-party OAuth in their own
  documentation.** Hugging Face (`https://huggingface.co/docs/hub/oauth`): a
  "Sign in with HF" flow "in any website or App", the `inference-api` scope,
  public apps with no secret, and a device code flow. OpenRouter
  (`https://openrouter.ai/docs/guides/overview/auth/oauth`): "Use OAuth to let
  your users bring their own OpenRouter API key to your app", PKCE, and a mode
  with no callback URL in which the code is shown to copy. Nothing comparable
  was found for ModelScope, Anthropic, OpenAI or Google.
- **A credential used by the harness lives on the server.** The process that
  calls the model runs in the container; the browser only draws the terminal.
  Every visitor shares that container and one Unix user, and a Space has no
  root with which to give each session its own. **Wrong about root, measured
  in batch 165** -- a ZeroGPU Space runs as root; see the next section.
- **The code**: no in-app way to add a provider existed, and
  `credentials.save_credentials()` had no production caller. Any
  OpenAI-compatible endpoint already worked as a hand-written entry. The client
  cache is keyed by provider name for the life of the process, so a key added
  mid-session was ignored until a restart. Shell, `read`, `write` and `edit`
  ship disabled and the host fallback ships off. `/config` writes the
  install tree's `config.yaml`, which every session in a container shares, and
  `/copy --file` writes any path. Every piece of state is redirectable per
  process, which is §60 UH3's supervisor shape exactly.

### What the first deploys measured (2026-10-20)

Batch 165 put the bridge on the owner's private Space before the rest of the
slice was decided, and the Space's own log answered what nothing outside it
could. The bridge writes those answers at every start since
(`deploy/hosted/isolation_report.py`), so a platform that changes them says so.

- **A Space installs `gradio[oauth,mcp]` at the README's `sdk_version`, in the
  same pip command as the bundle's requirements.** Gradio 4.44.0 cannot share
  an environment with the harness at all -- its client wants `websockets<13`,
  `google-genai` wants `>=13` -- and has no `gr.Server`. 6.30.0 resolves, but
  its `mcp` extra wants `mcp<2` and `pydantic<=2.12.5` against the harness's
  deliberate `mcp==2.0.0` and `pydantic==2.13.4`. One environment would run
  the hosted harness on versions CI never tests (HD2, amended). Re-measured
  on 6.32.0 in batch 262: its `mcp` extra still caps pydantic at 2.12.5,
  against the harness's 2.14.2.
- **A ZeroGPU Space runs as root**: uid 0, `HOME=/root` at mode 700, an Amazon
  Linux 6.18 kernel on x86_64, and Docker's default capabilities less
  `NET_RAW` -- `DAC_OVERRIDE`, `KILL`, `SETUID` and `SETGID` among them,
  neither `SYS_PTRACE` nor `SYS_ADMIN`. HD6 holds anyway, because reading a
  non-dumpable process takes `SYS_PTRACE` whatever the uid. `DAC_OVERRIDE` is
  the one that matters: root reads any file, a 0700 directory included. And
  root can become another user, which the bullet above said a Space could not.
- **Landlock is at ABI 7 and a seccomp filter installs.** Both were applied
  from Python through `ctypes`, in a child on the session interpreter, which
  then computed an integral and was refused every read outside its import
  roots, every write, a socket, `fork`, `exec`, a signal, `ptrace` and
  `setuid(0)`.
- **The proxy APPENDS to `X-Forwarded-For`.** A request carrying a
  hand-written TEST-NET-2 entry arrived with it first and the real address
  after it, so the rate limit, which keyed on the first entry, keyed on a
  value the client chose (HD8, amended).
- **A session outlived its bridge** (under WSL): a bridge stopped with SIGTERM
  left `main.py --tui` running, re-parented to init, holding its session
  directory (HD8, amended).

### What the first ModelScope deploy measured (2026-10-22)

Batch 166 deployed the same bundle to a private Studio,
`Venastine-Research/VenastineHarnessDemo`, and no session could open.

- **A Gradio-SDK Studio passes no websocket.** Its gateway -- Envoy in front of
  Alibaba Function Compute, by its `x-envoy-*` and `x-fc-*` headers -- answered
  every websocket upgrade, on every path, a real ticket's included, with an
  empty HTTP 200, while a plain GET to the same paths reached the app. And
  `/` was always ModelScope's own Gradio front end, so the landing page never
  showed (HD2, amended).
- **A Docker-SDK Studio passes both.** The same Studio switched to Docker
  served our `/`, and an upgrade with a bad ticket got the bridge's own
  refusal; a session opened, drew its banner, listed `/connect` and fetched a
  Hugging Face device code, and an idle websocket was still open after 16
  minutes. The builder pulled a `python:3.12-slim` image from Docker Hub by
  digest and installed from pypi.org. Nothing on modelscope.ai asked for a
  linked cloud account first.
- **The bridge never declared its websocket library.** In a clean image uvicorn
  answered every upgrade 404. It had worked only because a Space's own install
  line adds `websockets>=10.4` and ModelScope's image ships it.
- **ModelScope's proxy REPLACES `X-Forwarded-For`.** A hand-written TEST-NET-2
  entry never arrived, twice; the header came as `[client, hop, hop]`, so the
  rate limit, which keys on the last entry, keyed every visitor to one of
  ModelScope's own hops (HD8, amended).
- **Its kernel has no Landlock**: Alibaba's 5.10, uid 0, Docker's default
  capabilities WITH `NET_RAW`. The math tools' self-test fails there and they
  are refused, as HD11 means them to be.
- **Gradio phones home at every start**: `huggingface.co/api/telemetry`,
  `huggingface.co/api/agent-harnesses` and `api.gradio.app/pkg-version`. With
  `GRADIO_ANALYTICS_ENABLED=False` none of the three was made.
- **ModelScope mounts object storage into a Studio**, `/mnt/workspace` and
  Gradio's `/tmp/gradio`, which outlive the container. No session writes to
  either: sessions live in their own directories under the temporary root.

### Slices

1. **`/connect`, batch 163.** A preset catalogue, the two sign-in flows, a
   pasted key for everything else, a key stored in `providers.json` or -- for
   the shared demo -- in the process alone, the client cache forgotten on
   every connect, a link that opens in the reader's own browser under the web
   driver, and the three new credential shapes redacted. Useful to every
   install, which is why it came first.
2. **Hosted modes inside the harness, batch 164.** `security/hosted.py` reads
   `VENASTINE_HOSTED` once; a shared deployment refuses the container-reaching
   tools in `is_tool_allowed` whatever `config.yaml` says, refuses `/config`
   and a pasted key, keeps a connected key in memory, turns `/copy --file` into
   a browser download under the file's name alone, and replaces the launch's
   file-shaped provider warnings with a banner that says what the server holds
   and where to revoke it. Every hosted session calls `prctl(PR_SET_DUMPABLE,
   0)` first thing in `main()`. Measured under WSL before that was relied on: a
   sibling process of the same user read an ordinary process's
   `/proc/<pid>/environ`, secret included, and was refused the same read with
   EACCES once the target had made the call.
3. **The bridge and the bundle, batch 165.** `deploy/hosted/`: a Starlette
   bridge on Gradio's `gr.Server` that speaks Textual's web-driver protocol to
   one `main.py --tui` per tab over an allowlisted environment; the session
   environment built at container start from a hash-locked `session.lock`; the
   single-user gate that asks the app's own public URL whether a stranger can
   reach it; and the startup report of what the container lets a process do.
   `scripts/build_demo_bundle.py` builds what a Space runs from the npm `files`
   allowlist and refuses any `neverDistribute` match. A shared deployment's
   math tools run confined, or not at all (HD11). Deployed by hand to the
   owner's private Space and measured there; nothing deploys from `main` yet.
4. **ModelScope as a Docker Studio, batch 166.** The ModelScope bundle carries
   a generated `Dockerfile`, an allowlist `.dockerignore` and a hashed
   `bridge.lock`, and builds the session environment into the image; the
   bridge declares its websocket library, keys its rate limit on the entry
   each platform's proxy writes, and starts Gradio with its analytics off. A
   shared deployment still takes no pasted key, now as a recorded decision
   that names where a key can go instead (HD12).
5. **ModelScope sign-in, completed by the bridge, batch 167.**
   `deploy/hosted/sign_in.py` completes ModelScope's OAuth for a session
   with the app's client secret, which only the bridge holds: the session
   asks through a meta packet only the bridge can answer
   (`tui/hosted_driver.py`), ModelScope's redirect lands on
   `/oauth/modelscope/callback`, whose page shows a one-time handle only
   that session can redeem, and the token reaches that session's memory
   alone (HD13). A local install connects ModelScope with a pasted key, as
   before. Batch 176 adds modelscope.cn as a second site, with its own
   app, secret and `/oauth/modelscope-cn/callback` (HD13, amended).
   Batch 177 signs the Studio in through ModelScope's Studio OAuth --
   the app the platform creates for it -- and reads every site's
   endpoints from its discovery document (HD13, amended).
6. **The pre-public fixes, batch 168.** A shared deployment refuses
   `/secrets` (HD4); a hosted session draws nothing while idle, which is
   also what lets the bridge's idle limit fire, and a bridge deletes what
   a killed predecessor left of its sessions before it listens (HD8); the
   landing page names `/connect modelscope` where the bridge can complete
   it (HD13); the header and the session banner say what to type until
   a model is connected;
   and OpenRouter's preset defaults to a free model whose endpoint
   answered, `minimax/minimax-m3.1-flash:free`, the owner's choice.
7. **The deploy workflow, batch 169, gated on every CI check** -- the
   owner's rule, which amends HD9. `.github/workflows/deploy-demo.yml`
   wakes each time a CI workflow finishes on a push to `main`, and its
   first job, which holds no secret, asks `scripts/deploy_gate.py`
   whether every check run on the commit passed and the commit is still
   the tip; the run woken by the last workflow to finish deploys the
   Space with `scripts/deploy_demo.py`. The owner deploys the Studio with
   the same script and gate. What exploration found first: `main`'s
   ruleset requires no checks at all, so the gate judges the commit that
   landed rather than leaning on a pull request's; compat's `py313-info`
   may fail without turning its workflow red; pip-audit never ran on a
   push, and its Monday run on main's tip had failed (mcp 2.0.0, which
   this branch fixes) -- the gate, run against the real API, refused that
   commit for exactly that; and codeql and pip-audit put push and
   scheduled runs in one cancelling group. The first audit of the locks a
   bundle installs found what nothing had audited, because a Space
   installs Gradio itself: Gradio 6.30.0, its latest release, holds
   pillow below 13, and pillow 12.3.0 has 35 advisories fixed in 13.0.0.
   Read in Gradio's source, the bridge reaches no pillow decoder -- the
   upload route copies a file, and pillow opens only the deployment's own
   favicon -- and the owner accepted the 35 by ID while that pin holds.
   (Batch 175 accepted two more, published after this slice, on the same
   pin and after the same reading, and batch 192 a third, read again in
   the wheels the lock pins: the deployment sets no favicon, so nothing
   in the bridge's process reaches a pillow decoder, that route
   included.) **Amended in batch 201**, the owner's call: the cap stays
   the bridge's. The harness reaches pillow through matplotlib, with no
   ceiling, so a fresh install got 13.0.0 but an environment built
   before that release kept 12.3.0; `requirements.txt` now floors it at
   13.0.0, and a test holds every accepted version outside what that
   file installs. Two pyproject extras, one per kind of install, were
   weighed and not taken: an extra only adds, so a hosted one would
   carry Gradio and its mcp and pydantic ranges into the harness, which
   is what HD2 separated, and neither platform installs from pyproject.
   And the bridge now logs `serving build <sha>` at start, because a
   private Studio answers an anonymous request with 403 and its log is
   where a deploy can be confirmed. With this slice §79 is complete; the
   public flip of the two deployments is the owner's. Batch 170 closed
   the one gap this slice had stated: an open high or critical code
   scanning alert on `main` now holds the deploy (HD9). **Amended in
   batch 262 (2026-11-15), the owner's call:** three more pillow 12.3.0
   advisories (PYSEC-2026-4363, CVE-2026-128066, CVE-2026-128067, fixed
   in 13.0.0) refused every deploy from 2026-11-14. Gradio 6.32.0, released
   2026-11-12, is the first to allow pillow 13 (`pillow<14`), so
   `GRADIO_VERSION` moved to it and the bridge resolves pillow 13.0.0. The
   four accepted entries, 39 IDs in all, were removed: `ACCEPTED` is empty,
   and the audit refuses every finding until one is triaged again.
   Measured with the deploy's own uv 0.13.4 and pip-audit 2.10.1 first:
   - `gr.Server` and its module are unchanged;
   - the Space's install line resolves with 6.32.0 in it;
   - pip-audit finds nothing in that set or in the bridge's;
   - a dry run of each platform built, scanned and audited clean.

### What §79 deliberately does not change

**The credential split.** Provider keys still live in `providers.json` and
nowhere else on disk; `/connect` is a writer for that file, not a second store.
The session-only overlay holds a key in memory and is never written.

**The shipped tool defaults.** A shared demo offers what a fresh install offers.
The six math tools run confined there (HD11), and are refused only on a host
where that confinement could not be verified -- which is a deployment that
cannot run them safely, not a different default.

**Who may call the model.** `/connect` is a slash command, typed by a person;
nothing in a context window can reach it.

### Design Decisions Record — §79 (HD1-HD13)

| id | decision |
|---|---|
| **HD1** | **The browser draws the TUI through Textual's web driver, and the bridge is ours.** A Starlette bridge speaks `textual-serve`'s framed protocol to one `main.py --tui` child per websocket. The `textual-serve` package, pinned exactly and installed only by the deploy, supplies its xterm.js client assets and nothing else; its aiohttp server is never run, because it copies the whole parent environment into the child. A pseudo-terminal emulator was the alternative and loses Textual's browser-side link opening and file delivery |
| **HD2** | **One app serves both platforms**: Gradio SDK with `gr.Server` mounting the bridge's routes. On Hugging Face the Space runs on ZeroGPU, the only compute a free account can host, with one no-op `@spaces.GPU(duration=1)` function registered through `@app.api` and never stacked on it; no provider call is ever made inside a GPU function. On ModelScope the Studio runs on the free CPU tier. **Amended in batch 165**, by measurement: the Space installs `gradio[oauth,mcp]` at the README's `sdk_version` (6.30.0, on Python 3.12) in the same command as the bundle's requirements, and that extra cannot share an environment with the harness's `mcp` and `pydantic` pins -- so there are TWO environments. The bridge's is the Space's own and holds only `textual-serve`, `uv` and the harness's `textual` pin; the sessions' is built at container start by `deploy/hosted/session_env.py`, with `uv`, from `session.lock` -- the harness's `requirements.txt` compiled by the bundle builder with a hash for every file, installed `--require-hashes --no-build`, and reused while the lock is unchanged (3 s on the Space). As root it lives in `/opt`, where a math child that has become `nobody` can still import from it (HD11). **Amended in batch 166**, by measurement: ModelScope runs the bundle as a **Docker-SDK** Studio, because a Gradio-SDK Studio's gateway answered every websocket upgrade with an empty 200 and served its own Gradio page at `/`, and a Docker Studio passed both. The image is ours: `python:3.12-slim` by digest, the bridge installed from a hashed `bridge.lock` (Gradio at the same version as the Space, plus the bridge's requirements) with `--require-hashes --no-deps --only-binary=:all:`, and the session environment built INTO the image, so a container start installs nothing. Hugging Face stays a Gradio-SDK Space on ZeroGPU: a Docker Space needs a paid plan there |
| **HD3** | **One process per browser tab, isolated by its environment**: a fresh session directory per connection, and `HOME`, `APP_DB_PATH`, `AGENT_LOG_FILE`, `AGENT_WORKSPACE`, `AGENT_OUTPUT_DIR`, `AGENT_PROVIDERS_FILE` and `AGENT_SECRETS_FILE` all inside it. The environment is built from an allowlist, never copied, and never carries `PYTHONPATH`. The directory is deleted when the tab closes, so nothing a visitor did outlives the session. Setting `AGENT_WORKSPACE` here does not contradict the npm launcher's rule against it: that rule exists because a shared directory would become an auto-approved write boundary for every project, and a per-session temporary directory is the opposite |
| **HD4** | **Two hosted modes, read from the real environment only**: `VENASTINE_HOSTED=shared` and `VENASTINE_HOSTED=single-user`. A `.env` cannot set either, by A70. Shared mode only REMOVES capability: `/config` is refused, because it writes a file every session in the container shares; `/copy --file` delivers to the reader's browser instead of writing a server path; and a banner says the session is temporary. **Amended in batch 168**: `/secrets` is refused there too -- the store holds the shell tools' SSH and sudo passwords, which have no use where those tools are refused, and a password typed into a shared server is what HD12 refuses for keys -- and the `[mcp] created ...` startup notice is not shown, because it named a file in a temporary session directory that nothing there can edit. **Amended in batch 174**, when image input (§81) merged into this branch: `view_image` reads a workspace file under `read`'s rules, so it joins the tools a shared deployment refuses whatever `config.yaml` says, and a test now refuses every tool registered with the file approval check, so the next one cannot arrive the same way. **Amended in batch 197**, the owner's request and wording: the banner of either kind of hosted deployment ends with "Like it? Star the repo on GitHub to support its development:" and the repository's address, after whatever it says about connecting a model; a local install shows no banner, so nothing. **Amended in batch 199**, the owner's request and choices: that line is drawn apart from the rest of the banner, which is the harness narrating in dim italic and was read past with it. It has its own role, `invite`: bold in the theme's success colour, its address ctrl+clickable -- the first line the harness itself writes to be clicked -- and left out of `/copy conversation` like the lines around it |
| **HD5** | **In a shared deployment a credential comes only from a scoped sign-in and lives only in the session's process.** `/connect` offers Hugging Face's device code flow -- through a public OAuth app the project owns, its client id in `config.yaml` as `hf_oauth_client_id`, its scopes `openid profile inference-api` on the app's registration -- and OpenRouter's PKCE flow with the code shown to copy. A pasted key is refused there. The credential is held in an in-memory overlay in `credentials.py`, never written, and dropped when the session ends. In a local install, and in single-user mode, both sign-ins are offered and a pasted key is accepted and saved to `providers.json`. OAuth is offered for exactly these two providers because they are the two whose official documentation explicitly invites a third-party app to use it; that list grows only by the same test. **Amended in batch 165**: `hf_oauth_client_id` names the project's own public app, registered by the owner on 2026-10-20, so the sign-in works in every install without anyone registering another. A shared deployment offers -- in its banner, `/connect`'s list and the command panel -- only the sign-ins that work there, because offering Hugging Face with no client id led straight to the pasted-token refusal, measured on the Space. **Amended in batch 167**: a third provider signs in, ModelScope, by the same test -- its app registration offers the scope `api-inference` and invites the app in so many words -- and only where a hosted bridge can complete the flow, because ModelScope's token endpoint takes only a confidential client (HD13). A shared deployment offers it when its bridge says it can, and names its revoke page with the others. **Amended in batch 176**: ModelScope's second site, modelscope.cn, signs in by the same test -- its app form carries the same invitation in its original Chinese ("用户可以通过ModelScope OAuth 授权您的应用获得用户相关的魔搭权限") and offers the same `api-inference` scope, both read 2026-10-26 -- as a sign-in of its own, `/connect modelscope-cn`, because the two sites are separate: each is its own OAuth issuer with its own accounts and its own apps (HD13) |
| **HD6** | **A session cannot read another session's memory.** Every hosted session process marks itself non-dumpable (`prctl(PR_SET_DUMPABLE, 0)`) at startup, after exec, which resets it, so another process of the same user is refused its `/proc/<pid>/mem`, `/proc/<pid>/environ` and a debugger attach. The Hugging Face token arrives from Hugging Face directly into the session and is never typed, so it never crosses the websocket. **Amended in batch 165**, by measurement: a ZeroGPU Space runs every session as root, and this still holds, because reading a non-dumpable process takes `CAP_SYS_PTRACE`, which the Space does not grant. What root does have is `DAC_OVERRIDE`, so a session that could run code could read another's FILES; that is why no tool in a shared deployment reaches the container, and why the one tool family that evaluates what the model sends is walled in (HD11). **Amended in batch 167**: the BRIDGE marks itself non-dumpable too, first thing at start, because it now holds a secret no session may read -- the ModelScope app's (HD13) -- and every session runs as the same user it does |
| **HD7** | **Single-user mode is honoured only when the app is not reachable anonymously**, and fails closed. The bridge requests its own public URL with no credentials -- `SPACE_HOST` on Hugging Face, `VENASTINE_PUBLIC_URL` on ModelScope, where its absence refuses -- at startup and before each session, and an anonymous answer refuses every session with a page saying why. When honoured, a pasted key and a ModelScope token are accepted, an optional `VENASTINE_PROVIDERS_JSON` secret seeds the session's `providers.json`, `/config` and `/copy --file` work, and at bridge start `config.yaml` -- the one location, written with `config_edit`'s comment-preserving writer -- enables `read`, `write`, `edit` and `shell` and the host fallback, because the private container is the sandbox and a `/config` edit would be lost at the next restart. The owner asked for the tools explicitly. Interactive shell sessions still need Docker or Podman and stay unavailable. **Amended in batch 165**: every session of a single-user deployment shares ONE state directory that nothing deletes (`VENASTINE_STATE_DIR`, by default `$TMPDIR/venastine-state`), so the owner's threads survive a reloaded tab until the container restarts; a shared deployment still gives every tab a fresh directory and deletes it **Clarified in batch 193**: only login redirects (301, 302, 303, 307, 308) and access denials (401, 403, 404) count as private responses from that URL. A reply carrying the public health marker refuses whatever its status; every other response, including an unmarked 200, rate limiting and a startup or proxy error, is indeterminate and refuses. The minute cache keeps that refusal, never an approval from a failed check; a later recognized private response can allow the deployment again. **Amended in batch 194**: a redirect is indeterminate too, so only 401, 403 and 404 count. Measured that day: a private Space answers an anonymous `/healthz` with 404 and a private Studio with 403, and Hugging Face answers plain http with a 301 to https before it checks privacy, so an `http://` `VENASTINE_PUBLIC_URL` drew a redirect from a public Space as well. |
| **HD8** | **The bridge bounds what it runs**: a maximum number of concurrent sessions (4 shared, 2 single-user), an idle timeout, a hard lifetime, address-space and CPU limits on the child, and the whole process group killed on stop. A websocket must carry a same-origin `Origin` header and a one-time ticket, and session creation is rate-limited per address. **Amended in batch 165**, three measurements: a session now dies with its bridge -- `prctl(PR_SET_PDEATHSIG, SIGTERM)` at startup, after a SIGTERMed bridge left its sessions running under WSL; the bridge's cleanup of a session is shielded from cancellation and forgets the session only once it has stopped, because a cancelled handler (Starlette's TestClient cancels one when its socket closes; any server does at shutdown) left the child running and its directory in place; and the rate limit keys on the LAST `X-Forwarded-For` entry, the one the platform's proxy appends, where it had keyed on the first, which the client writes. A session that never reaches the handshake has its stderr's tail logged, from a file in the session rather than a pipe nobody reads. **Amended in batch 166**: the entry the rate limit keys on is the one EACH platform's proxy writes, read from `BUILD_INFO.json`'s `platform` -- the last on Hugging Face, which appends, and the FIRST on ModelScope, which replaces the header and rebuilds it as `[client, hop, hop]`; keying on the last there put every visitor behind one of ModelScope's own hops. A platform not measured keeps the last. And `websockets` is a declared, exact requirement of the bridge, because uvicorn upgrades nothing without a websocket library and the bridge had relied on the platforms supplying one. **Amended in batch 168**, by measurement: the idle timeout had never fired. The bridge counts a session's output as activity -- rightly, so a long research run the person is watching is not cut off -- and an idle session's raven blinked at five redraws a second, 6.9 KB/s to a silent tab, with the prompt's cursor adding 0.6 KB/s once the tab had focus; so an abandoned tab held its slot for the full two-hour lifetime. A hosted session now draws nothing while idle -- the raven holds its first frame and the cursor does not blink, 0 bytes over a minute -- and a local install keeps both. And before it listens, the bridge deletes the `venastine-session-*` directories a killed predecessor left in its session root: directories only, never a link, never another user's, never the single-user state, and from `app.py` alone, because the suite builds bridges in parallel over one temporary directory. **Amended in batch 191**, from the owner's pre-public security review: every per-address limit -- the session tickets, and the sign-in callbacks (HD13) -- forgets an address once its newest request has left the 60-second window. Each had gained an entry for every address it ever counted and never lost one -- a probe found 5,000 one-off addresses all still held an hour later -- so a sender with many addresses (an IPv6 /64 is one machine) could grow the bridge until its container restarted, and every visitor's session with it. Forgetting costs no limit, since a forgotten address's requests had all left the window. The sweep runs at most once a window, because sweeping on every request would make each one cost as much as the addresses counted; a book holds at most the last two windows' addresses. **Amended in batch 200**, from PR #265's `compat` check: the idle raven did not always hold its first frame. At a turn's end the app resumes the raven's timer and then sets it idle, which pauses it again, with nothing between -- and Textual's timer task waits on an `asyncio.Event` that the resume had already released, so one tick ran after the frame was reset. After any stream longer than the 0.4s interval, the hosted raven sat still with its eye shut, measured. A tick that arrives while the raven holds its timer paused -- idle on a hosted session, or held for a token stream -- is now dropped |
| **HD9** | **What deploys is a built bundle, only from `main`, only after the tests pass.** The bundle is the npm `files` allowlist -- what an end user runs, already checked against `neverDistribute` -- plus the deploy overlay, a generated per-platform README and requirements, and `BUILD_INFO.json` naming the commit, which the page shows. Never a git mirror: the Space README needs frontmatter the repository's must not carry, and ModelScope forbids the force push a mirror needs. The workflow runs on `workflow_run` of `tests.yml` completing with success, for a `push` event, from this repository, on `main`; a manual run is a dry run unless it is on `main`; a missing secret turns that platform's step into a dry run; gitleaks scans the bundle before anything is uploaded; every action is pinned by commit. Whoever can merge to `main` decides the code that runs beside every live visitor's credential, and this section says so in as many words. **Amended in batch 165**: `scripts/build_demo_bundle.py` builds the bundle. It refuses a `neverDistribute` match more strictly than the npm and pip channels apply the list -- an `exact` pattern at any depth, a `dir` pattern as any directory segment, an unknown match kind loudly -- and generates the root `app.py` shim, the README, the requirements, `.gitattributes` (an upload that deletes everything else keeps a Space's old one) and `session.lock`, recording in `BUILD_INFO.json` whether the build had local changes. The client id is a public value that gitleaks' `generic-api-key` reads as a key, so `.github/gitleaks.toml` allowlists that one line by its shape, and a bundle is scanned from its own root, where its path is `config.yaml`. **Amended in batch 166**: what each bundle carries differs by platform. The Space's has the README frontmatter and a `requirements.txt` the Space installs. The Studio's has a generated `Dockerfile`, `bridge.lock` and a `.dockerignore`, and no `requirements.txt`, which nothing there would install. The `.dockerignore` is an ALLOWLIST generated from the same file list the bundle wrote -- everything left out, then exactly the bundle's files let back in, then caches left out again -- because ModelScope builds from a git clone of the Studio, whose `.git` and anything else in it a denylist would have to anticipate; a path that cannot be named literally in it refuses the build. Measured with `.git`, `providers.json`, a stray file and `__pycache__` planted in the context: the image held exactly the bundle's files, and an integration test repeats that against a real image. The start-up shim turns Gradio's analytics off unless the operator sets the variable, because every start otherwise called huggingface.co and api.gradio.app. **Amended in batch 169**, by the owner's rule: a commit deploys only when EVERY CI check on it passed, not `tests.yml` alone. `scripts/deploy_gate.py` reads GitHub's record of the commit: every check run must be success or skipped -- a job its workflow lets fail and a scheduled run on the same commit included, this workflow's own and GitHub's `dynamic` runs excepted -- every workflow a push to `main` runs must have a successful push run, and the commit must be `main`'s tip. deploy-demo.yml lists exactly those workflows under `workflow_run`, the gate derives them from the files, and a test holds the two together; a push trigger filtered by path is refused, since the gate would wait for it forever. pip-audit runs on a push to `main` for this, and codeql and pip-audit key their concurrency on the event so a schedule cannot cancel a push run. The gate re-checks the trigger itself -- a push, to `main`, in this repository -- because a `workflow_run` job's `github.ref` is always the default branch and the `demo` environment's branch rule therefore cannot; the environment holds `HF_TOKEN`, a fine-grained token for the one Space, and only the deploy job enters it. Before anything is sent, `scripts/deploy_demo.py` scans the bundle from its root, audits the locks it installs -- on Hugging Face the bridge's packages resolved for the platform, since the Space installs Gradio itself -- accepting a finding only by ID while its version is pinned, and asks the gate once more. A Space is deployed when its page names the build. **ModelScope is deployed by the owner** with the same script and gate: its tokens are account-wide and it offers no trusted CI, so no workflow holds one. `--unverified` skips the gate for a private test deploy and the workflow never passes it. **Amended in batch 170**, the owner's choice: an open code scanning alert on `main` of security severity high or critical holds the deploy too. CodeQL on a push uploads its alerts and fails nothing -- the `CodeQL` check is posted on pull requests only -- so batch 169 had recorded that a new alert on a direct push would pass. The gate reads the alerts for `main` with `security-events: read`, and an alert list it cannot read stops the deploy rather than reading as empty; medium and low alerts and quality notes are triaged, not gated. The first triage of all 51 open alerts fixed 19 in code (17 empty `except` blocks given their reason, a dead store, a dead alias) and dismissed 32 with a reason each, and the one high alert, `json_store`'s `0o666` default, led to the consent store that had no mode of its own. **Amended in batch 198**, the owner's request: the Space's README names a cover image as its `thumbnail`, which Hugging Face takes as a URL, for social sharing. `docs/assets/` is not in the bundle, so the address is the file on GitHub's `main` -- the owner's choice over the build's own commit, which an unpushed or rebased commit would break -- and it resolves once the commit adding it has merged there. A Studio's README carries no frontmatter, so nothing here sets a Studio's cover. **Amended in batch 211**, the owner's choice: a release tag's runs no longer strand the deploy. Pushing `vX.Y.Z` re-runs CI on `main`'s tip and the gate counts those runs, as the rule says, but `workflow_run` wakes this workflow for runs on `main` only -- so the last of `main`'s runs found the tag's still going, waited, and nothing woke it again; all seven runs for 4a08b96 (v0.3.3) ended in WAIT, and no release commit had deployed. A wait whose every unfinished run cannot wake the deploy (a tag push's, a schedule's, a manual run's, another app's) is stranded, and the gate asks again every 30 s for up to 20 minutes (`--linger 1200`) instead of ending. Counting the `main` runs alone was the alternative declined: it would have let a failed npm publish or tag run through |
| **HD10** | **Deferred: a model hosted on ZeroGPU, and keys held in the browser.** A ZeroGPU model would spend the visitor's few daily GPU minutes one agent step at a time, each a separate allocation with queueing and a possible cold start, and charging the visitor rather than the Space would mean forwarding their identity header from a subprocess; the no-op GPU function keeps the Space ready for it. Keys held in the browser would mean relaying every model call through the page, which only some providers permit from a browser at all |
| **HD11** | **In a shared deployment the math tools run walled in, or not at all.** SymPy's parser ends in `eval`, and a visitor chooses every expression their own model sends, so `_validate_ast` is the lock and `security/confine.py` is what stands behind it. The child each math call already ran in (H2, H3) puts up four walls after importing the tool and before reading its params: no file may grow past the cap on its two output files (amended in batch 233: zero refused the child's own result once batch 221 made the outputs files) and the process is non-dumpable; a child started as root becomes `nobody`; Landlock allows reading beneath the interpreter's import roots and nothing else, from ABI 4 no TCP and from ABI 6 no signal or abstract socket outside the child; and a seccomp denylist answers process creation, networking, signals, tracing, privilege changes, mounts and the kernel's control surfaces with `EPERM`. A denylist, because which calls CPython, glibc and SymPy's lazy imports need is a property of their versions, and Landlock carries the filesystem. A wall that will not go up means the call does not run. The bridge proves the walls at every start with a self-test on the session interpreter -- an integral computed, then every escape attempted -- and only a clean pass sets `VENASTINE_CONFINEMENT=verified` for its sessions; without it `security/hosted.py` refuses the six tools as it refuses the container tools. Linux on x86_64 only. A local install and a single-user deployment are unchanged: one has its owner at the keyboard, the other a shell already. Measured on the Space before it was relied on (2026-10-20: uid 65534, Landlock ABI 7, eleven escapes and the way back to root all refused), and the verdict is in the Space's log at every start. **Noted in batch 166**: a ModelScope Studio's kernel (Alibaba's 5.10) has no Landlock, so the self-test fails there and a shared Studio refuses the six tools. That is this decision working, not a gap in it; a weaker set of walls for kernels without Landlock would be a decision of its own |
| **HD12** | **A shared deployment takes no pasted key, by decision, and says where a key can go instead.** Holding one safely is not the obstacle -- it could live exactly as a sign-in's does, in the session's memory, in a non-dumpable process, gone at disconnect. What no code here can fix: (1) whoever controls the deployment -- its operator, its platform, anyone who can merge to `main` (HD9) -- can use whatever a session holds, and a sign-in bounds that through the provider (Hugging Face's token is scoped to inference, expires in 8 hours and is listed under the person's connected apps; OpenRouter's key is made for this app on OpenRouter's own consent page), while a pasted key is usually the account's own, unscoped, with no expiry, held where the provider has no record of it; (2) a public Space can be duplicated by anyone and looks identical, and a look-alike gains little from a sign-in, which happens on the provider's page, but would collect pasted keys with nothing to tell it apart -- the demo would be teaching the exact habit a phishing copy needs; (3) the providers' own key guidance stops short of the bar HD5 set for a sign-in: Anthropic's says that whoever needs access should get their own key and to trust a third-party tool with one only as far as its developer, and OpenAI's key-safety article says sharing a key breaks its Terms of Use (read from a search excerpt; the page refused a direct fetch, 2026-10-22); (4) a typed key crosses the platform's TLS-terminating proxy as websocket keystrokes, where a sign-in sends nothing usable. So the refusal stays, and `/connect`, its listing and the landing page name the two places a key is the person's own business: the installed harness, and a private duplicate of the Space in single-user mode (HD7), which takes keys and the `VENASTINE_PROVIDERS_JSON` secret -- in Hugging Face's own steps, private by default, ZeroGPU on a free account. Browser-held keys (HD10) would answer (4) and part of (1), not (2) or (3), since the page's script comes from the deployment. What would reopen this: a provider whose documentation explicitly invites a hosted third-party app to hold a user's key, or a shipped browser-held design that answers (2) |
| **HD13** | **ModelScope's sign-in is completed by the bridge, on hosted deployments only, and its code is copied, not delivered.** ModelScope's OAuth app registration offers the scope `api-inference` ("Invoke API Inference") and says "Users can authorize your application through ModelScope OAuth to obtain ModelScope-related permissions associated with the user" -- the explicit invitation HD5 requires (the published `scopes_supported` leaves that scope out; the registration offers it). Its discovery document, read 2026-10-22, lists the authorization-code grant and nothing else, and a token endpoint that authenticates the app only by `client_secret_basic` or `client_secret_post`: no public client, no device code, no PKCE advertised. So the app's secret is mandatory, and only a deployment can keep one. It is a platform secret, `VENASTINE_MODELSCOPE_CLIENT_SECRET` (Hugging Face does not copy a secret to a duplicate), taken out of the environment by the bridge before it starts anything, after which the bridge makes itself non-dumpable (HD6); it never reaches a session, whose environment is an allowlist (HD3). The client id is public and lives in `deploy/hosted/sign_in.py`, overridable by `VENASTINE_MODELSCOPE_CLIENT_ID` for a fork's own app. A local install connects ModelScope with a pasted key, as before. The flow: `/connect modelscope` asks the bridge for a sign-in through a meta packet -- the bridge is the only writer of a session's stdin and everything a browser sends reaches it as screen input, so only the bridge can answer one (`tui/hosted_driver.py`), and the session still accepts an answer only for the request it is waiting on. The bridge issues a 256-bit state bound to that session for ten minutes and returns ModelScope's consent URL, with the scopes `openid api-inference` and the deployment's own `/oauth/modelscope/callback`. The callback spends the state at its first use and shows a one-time handle -- never the code or anything else the request carried, sent `no-store`, `no-referrer` and under a CSP that lets nothing run, rate-limited per address -- which the person pastes into the terminal. The bridge accepts the handle only from the session that started the flow, five tries at most, then trades ModelScope's code for a token with the secret, refuses an `error` even in an HTTP 200 (ModelScope answers failures that way) and a granted scope without `api-inference`, drops the refresh and id tokens, and hands the token to that session, which keeps it in memory (HD5); it can be revoked at https://www.modelscope.ai/my/settings/apps. The owner chose the copy over delivering the token to the session automatically: with delivery, anyone could start a sign-in, send its link to someone else and receive that person's token when they approved it, and a cookie that would bind the approving browser to the session fails in the embedded Space, where Safari and Firefox partition it. What would change this: a public-client or device-code flow from ModelScope, which would also let a local install sign in. **Amended in batch 167's first live run**: the callback page may be framed by the platform's own site and no other -- `https://www.modelscope.ai` on a Studio, `https://huggingface.co` on a Space -- because ModelScope delivers the redirect to a Studio's host inside its own Studio page, and with `frame-ancestors 'none'` the browser showed the person nothing; the page has nothing to click, so a frame can take nothing from it. **Amended in batch 168**: the landing page names `/connect modelscope`, with its revoke page, only where the bridge holds the secret -- a duplicated Space copies variables but not secrets, and there the command could only refuse. **Amended in batch 176**: ModelScope's second site signs in too. modelscope.cn is a separate site, measured 2026-10-26 -- its own issuer (`https://www.modelscope.cn`), token endpoint and accounts (it signs in through `passport.modelscope.cn`; .ai by email, GitHub or Google) and its own app registry, so an app on one is no client of the other -- with the same discovery document (authorization code only, a client secret at the token endpoint), the same `api-inference` scope and the same invitation on its app form (HD5). So `deploy/hosted/sign_in.py` holds one SITE per ModelScope site, each with its own app id, its own platform secret (`VENASTINE_MODELSCOPE_CN_CLIENT_SECRET`, taken out of the environment with the first) and -- the owner's choice over one shared path with the site bound to the state -- its own callback, `/oauth/modelscope-cn/callback`, so a code is only ever traded with the site that issued it. Built before the app exists, also the owner's choice: registering one takes a modelscope.cn account, and until its id is in the code or in `VENASTINE_MODELSCOPE_CN_CLIENT_ID` and its secret is set, no deployment offers it. A session asks for a site by name (`/connect modelscope-cn`, the preset that took only a pasted key before) and waits for one sign-in at a time: starting one drops any flow it had open on the other site, and its code goes to the site it last started. A deployment offers each site whose pieces it has, and the landing page, banner and revoke links name only those; .cn's revoke page is the same route on its own host, `https://www.modelscope.cn/my/settings/apps`. Not yet measured, for want of the app: .cn's token endpoint's answers, held to .ai's reading since it runs the same server, and whether .cn's API-Inference needs the account linked to Alibaba Cloud first, as secondary guides say. **Amended in batch 177**: a Studio signs in through its own app. ModelScope's Studio OAuth (its docs, "Using OAuth in Studios") creates an app for a Studio whose OAuth settings are on, with the scopes and token lifetime chosen there, and injects `OAUTH_CLIENT_ID`, `OAUTH_CLIENT_SECRET`, `OAUTH_SCOPES`, `OPENID_PROVIDER_URL` and `STUDIO_HOST`; the owner chose it over the app registered by hand, as the platform's own way, wherever it exists. So where those are present the site whose issuer `OPENID_PROVIDER_URL` names signs in through that app -- only if its settings grant `openid` and `api-inference`, asking for those two alone -- returning to `https://{STUDIO_HOST}/auth/callback`, the path those docs give a server-side app; the hand-registered app's secret, if still set there, is logged as unused. The hand-registered app stays for everywhere else, the owner's choice: a Hugging Face Space, which has no Studio OAuth, and modelscope.cn, which a modelscope.ai Studio's app cannot sign in. The copy-code flow stays, also the owner's choice over the docs' Authlib example, which binds a sign-in to a browser cookie and delivers it to whoever approves -- the two things this record already refused. Every site's endpoints now come from its discovery document, read once at start (the owner's choice over fixed paths): both must be https on the issuer's host, the token endpoint must take `client_secret_post`, and a site whose document cannot be read, or names another issuer, is not offered, with the reason logged. `OAUTH_CLIENT_SECRET` is taken out of the environment with the others. And on a Studio the bridge removes `SYSTEM`, which Studio OAuth sets to `spaces` for Gradio's own sign-in button: Gradio 6.30 then takes the Studio for a Hugging Face Space and starts that platform's reload watcher from the `spaces` package, the bridge uses no Gradio sign-in, and those docs say a non-Gradio app should not depend on these variables; `STUDIO_ID` is how a Studio is told from a Space. Not yet measured, for want of the settings being on: which callback paths the platform's app accepts, and what else the injected variables change. **Amended in batch 178**, after the first live start with the settings on (2026-10-26): the Studio injects `OPENID_PROVIDER_URL` as plain `http://www.modelscope.ai`, and the document was read in the clear. Every discovery document is now read over https whatever scheme its provider names, and a provider that is no http or https address with a host is refused. The same start confirmed `SYSTEM=spaces` removed and the .ai sign-in offered through the Studio's own app. **Amended in batch 196**, the owner's choice from the pre-public review: the code page also says "If you did not type /connect in this demo yourself, close this page and share this code with no one." A forwarded consent link still reaches whoever it is sent to, but the code is what hands over their quota, and the page now says so beside it |

---

## §78. A release tag that named one version while the run packed another

**Built in batch 162**, from register item 115, which batch 161 filed while
reading the `v0.3.1` tag's runs. `package.json` and `pyproject.toml` both say
`0.2.0`. They said it under `v0.3.0` at `f836602` and under `v0.3.1` at
`e50fe6e`. The `v0.3.1` `publish (npm)` run packed `@yahyahammad/venastine@0.2.0`,
and `scripts/prepublish-check.mjs` reported "prepublish check passed: v0.2.0".
It uploaded nothing, and only because no `NPM_TOKEN` is configured.

**THE TAG WAS A THIRD COPY OF THE VERSION, AND NOTHING READ IT.** The script
compares the two version files with each other. `tests/test_docs_consistency.py`
pins the same pair. `publish.yml` reads no tag name at all. So once the channel
is armed, a tag push publishes whatever the files say, whatever the tag says, and
`publish.yml`'s own header says why that cannot be undone: a published npm
version "can never be replaced -- only deprecated".

**What npm holds, which the register entry did not measure.** `npm view
@yahyahammad/venastine` lists `0.1.0` (2026-09-03) and `0.2.0` (2026-09-09,
`gitHead` `41b4850`, the `v0.2.0` commit), and neither carries a provenance
attestation, so neither came from this workflow's real publish step. So an armed
`v0.3.1` run would not have published silently: npm refuses to publish over an
existing version, and the step would have gone red. The silent case is the next
one: a tag on a commit whose files name a version npm does not have yet, and
that version goes out under the wrong tag for good. The entry's conclusion
stands, and its example would have failed loudly.

**What the tags were.** `v0.1.0` at `1e92f36` and `v0.2.0` at `41b4850` each
matched their files. `v0.3.0` and `v0.3.1` are lightweight tags on two PR merges,
#200 and #263, and nothing was bumped for either. Asked, the owner ruled them
releases whose bump was missed.

**The check, and where it runs.** `releaseTagProblem()` is the first thing the
script does after reading `package.json`. When `GITHUB_REF_TYPE` is `tag`, it
refuses unless `GITHUB_REF_NAME` is exactly `v` + `package.json`'s version, and it
exits before `npm pack --dry-run`, the script's only packing. On the publish path
it runs twice: at the explicit "Prepublish check" step, and again in `npm
publish`'s `prepublishOnly`, which npm runs before it packs. When a tag was
compared, the pass line now says "(the tag names it)". The `v0.3.1` log said
"passed: v0.2.0" and nothing about the tag.

**How it is tested, and why that is new here.** Every other test of this script
reads its source, because the suite has no JS harness. A tag exists only on the
run it started, so this one runs the real script under Node. A fake `npm` on
`PATH` records that it was called and fails, so nothing is packed and nothing
touches the network. "Refused before anything is packed" then becomes a file that
does or does not exist. Three near misses must be refused without `npm` being
called: a prerelease of the version, the version without its `v`, and an empty
name. Three controls must reach `npm`: the right tag, a branch run, and a run
with neither variable. Without Node the tests skip, except under `GITHUB_ACTIONS`,
where they fail, because a revert check cannot see a test that skips.

### What §78 deliberately does not change

**The version files and the tags.** Both stay where they are, by ruling. npm
received nothing from either `v0.3` tag. The next release bumps both files past
0.3.1 and tags the commit that carries the bump, and a re-run of either old tag
now refuses.

**The channel.** No `NPM_TOKEN`, no retag, no push. Arming stays the owner's act,
in the order `AGENTS.md` gives: public repository first, then the secret.

**`publish.yml`'s steps.** Only its comments changed. A workflow step would fail
before the suite rather than after it, minutes sooner. The owner chose one copy,
in the file that already owns version parity, over a second call site.

**The pair check.** `package.json` against `pyproject.toml` is unchanged, in the
script and in the suite. The tag is compared with `package.json` alone, because
the pair check, which runs next, makes them one fact.

### Design Decisions Record — §78 (A78)

| id | decision |
|---|---|
| **A78** | **On a run from a tag, the tag must name the version that would be published, and that is decided before anything is packed.** `scripts/prepublish-check.mjs`'s `releaseTagProblem()` reads `GITHUB_REF_TYPE` and, for `tag`, refuses unless `GITHUB_REF_NAME` is exactly `v` + `package.json`'s version. It exits before `npm pack --dry-run`. It is keyed on the ref and not the event, so a manual run started from a tag is held to the same rule as a tag push. A branch run or a local `npm publish` names no version and is not compared. The comparison is exact: a prerelease tag starts with the right version, and a tag without its `v` contains it. The owner ruled `v0.3.0` and `v0.3.1` releases whose bump was missed, and left the files and the tags alone. The owner chose the script over a workflow step, which would fail sooner, and over both, which would add a second call site |

---

## §77. The approval wait that gave up before the test that was answering it

**Built in batch 161**, from one red check. The `tests` run on the `v0.3.1` tag
push, at `e50fe6e`, failed
`tests/test_tui.py::TestThePermissionRoundTrip::test_ac2_approving_a_permission_prompt_resumes_the_same_generator`
with "tool never dispatched" -- 1 of 7376 -- after the same commit had passed on
`main`'s push and on PR #263. It was not an unusually slow run: 5:25, against
5:12 for `main`'s.

**WHAT FAILED IS A TIMER, AND SHRINKING IT SAYS SO.** `tests/conftest.py`'s
autouse `shrink_approval_timeout` set `ATTENDED_APPROVAL_TIMEOUT_S` to 5s, so a
modal that drops its answer fails instead of parking for 600. That makes the
worker's `channel.get` a wall-clock window the test must answer inside, and the
answer costs `settle`'s quiesce plus the four `pilot.pause()` calls in a click.
Each measured 21ms idle and 1021ms beside one busy sibling thread, and only
`_wait_for_screen`'s 30s bounds one at all. Forced to 0.1s by a
plugin that sets the value after fixture setup, the test fails with the CI
message exactly; at 0.2s it passes. Across the suite, 0.1s fails **23** tests in
three files (`test_tui.py`, `test_question_tool.py`, `test_project_init.py`).
Each is a pilot test that acts on an open modal, by answering it or by quitting
or crashing with it up, and needs the worker still waiting when it does.
TECHNICAL_DEBT 85's batch-157 note is this shape with a different timer.

**The fixture said "nothing asserts on the value", and that was true from above
only.** 5s was half of `settle`'s own deadline: the test was more patient than
the worker it was answering.

**WHAT THE 5s WAS ALSO HIDING.** Planting the bug the fixture exists for --
`push_screen`'s callback no longer puts the answer -- failed ONE of the three AC2
tests. The deny and Escape tests passed, because the timeout's decline arrived
inside their wait and read as the denial they assert. At 30s all three fail, at
`settle`'s deadline, about 11s each, and the shutdown release unparks the
worker. `tests/BREAKING_CHANGES.md` said that mutation made "the AC2 tests"
fail; it made one.

**The limit of the diagnosis.** The CI log cannot tell an expired wait from a
click that missed its button: both end "tool never dispatched". The timer is the
cause a measurement reproduces. A missed click would still fail after this
change, so a recurrence is evidence for the other cause rather than noise.

### What §77 deliberately does not change

**Production's 600s.** A77 changes only the value the suite sets;
`config.ATTENDED_APPROVAL_TIMEOUT_S` ships unchanged.

**The 23 tests.** None is edited. Pinning 30s in each, the `QUIT_CONFIRM_S`
idiom from batch 157, was the alternative, and the owner ruled against it: the
next test to act on a modal would inherit the window unless it remembered.

**`settle`'s 10s.** The new floor reads that deadline off `settle`'s signature;
it does not set it.

**TECHNICAL_DEBT 82 stays open** (#235). Both bounds still assert the value, not
that the production reader reads it at call time.

### Design Decisions Record — §77 (A77)

| id | decision |
|---|---|
| **A77** | **Under test, a modal's worker outwaits the test that answers it.** `shrink_approval_timeout` sets `ATTENDED_APPROVAL_TIMEOUT_S` to 30s -- three times `settle`'s default deadline -- instead of 5s. `test_the_approval_timeout_is_shrunk_for_tests` pins both bounds: at most 60s, so the fixture is still in effect, and more than `settle`'s `timeout` default, read off its signature. Chosen over pinning 30s in each of the 23 dependent tests, which leaves the next one exposed |

---

## §76. Nine security findings the marathon deferred, and the answer each was waiting for

**Built in batch 160**, from the nine `security`-area issues batch 159 filed
(#205, #206, #209, #211, #240, #243, #245, #249, #252 -- TECHNICAL_DEBT 51, 52,
55, 57, 90, 93, 95, 100 and 104). Each entry was re-checked against `main` at
`f836602` before anything was built, and each was still there. Most were
deferred for the same reason -- "a decision, not a patch" -- so this section is
nine owner rulings, recorded as A68-A76, and the code each one licensed.

**THE TWO THAT WERE ONE CLAUSE EACH.** `f(**mapping)` is `ast.keyword(arg=None)`,
and `keyword` is on the math allowlist for ordinary keyword arguments, so
`sin(**Dict())` walked past `_validate_ast` and was refused by SymPy instead
(A68). And `os.path.realpath("")` is the launch directory, so `AGENT_WORKSPACE=`
made it the auto-approved workspace and -- because `WORKSPACE_DIR_EXPLICIT` reads
the variable's presence -- the project too (A69). Both fixes are where the entry
said they belonged: a refusal in the guard's own loop, and a refusal in
`check_workspace`, which `main()` calls before anything reads the workspace.

**THE `.env` THAT NOTHING HAD LOADED YET.** `env_secrets` called `load_dotenv()`
at import, writing every name in a repository's `.env` into `os.environ` --
`VENASTINE_REDACT_OFF` among them, the switch kept out of `settings.json` so a
cloned repository cannot turn redaction off. Nothing imported the module, so it
had never happened. Now the file is READ by `get_env_secret` and never loaded,
the process environment still answers first, and a `.env` cannot supply an
`AGENT_*` or `VENASTINE_*` name (A70).

**THE VOCABULARY, WIDENED TO ITS CURRENT SIBLINGS.** S05-03 measured 16 of 22
credential shapes surviving `redact_output_text`. The vendor half -- `github_pat_`,
`gho_`/`ghu_`/`ghs_`/`ghr_`, `sk-proj-`/`sk-svcacct-`/`sk-admin-`, `sk_live_`/
`rk_live_`, `npm_` -- joins `_SECRET_PATTERNS` and refuses inputs too, as `ghp_` and
`sk-` always have. The structural half -- an `Authorization` header's value, a
JWT, a PEM block's body and an orphan footer -- is output only, beside the
password shapes (A71). Two things in it were measured rather than designed. A
lazy `BEGIN ... END` match took the prose between two quoted markers, so the body
is LINES now. And a regex for an orphan footer has to start at the first body
line, which is quadratic on a megabyte of base64 with no footer; it is found as a
literal and walked backwards instead, at about 0.2 s a megabyte.

**THE GAP NOTHING COULD REDACT ACROSS.** A session's output buffer drops its
middle as it arrives, so a credential straddling the eviction point showed one
half at the end of the head and the other at the start of the tail -- each page
clean, the pair a leak. The model-facing and display paths now move the word on
each side of the gap into it, when the cut fell inside one; the buffer keeps one
character from each far side to know. The monitor's raw view is unchanged (A72).

**THE HARDLINK THE DENY COULD NOT SEE.** `.venastine/` is the one hard deny, and
it tests a resolved PATH; a hardlink is a second name, so `read` through one
served the protected file. A file with more than one name is now compared by
`(st_dev, st_ino)` against every file under the workspace's and the project's
`.venastine/`, and refused on a match -- measured to work on Windows as well as
POSIX. A file with one name pays one `stat` (A73).

**THE QUARANTINE A SESSION NEVER REACHED.** Both credential-quarantine matchers
read a one-shot's stderr, and a session has none: `_popen_session` merges it into
the stream the session manager owns. The manager now hands `note_exit` the exit
code and the first 4,096 characters, and the matching stays in the sandbox --
gated on the code there, because a session's stream is everything the remote
program printed (A74).

**THE TWO ABOUT WHAT A PERSON IS SHOWN.** An approval prompt now shows a bidi
override, a zero-width character or a TAG character as `<U+202E>`, in the CLI and
the TUI, and nowhere else -- elsewhere those characters are somebody's Arabic,
Persian or emoji (A75). And an MCP tool's description is ruled third-party data:
one sentence in the system prompt says so, present only when the run is offered
an MCP tool (A76).

### What §76 deliberately does not change

**No keyword widening past `password`/`passwd`, and no unquoted values.** Register
item 52 refused both and A71 keeps that refusal: the `Authorization` shape anchors
on the HEADER NAME, so "Bearer tokens expire" is prose and stays.

**The env merge stays generic.** `_overlay_env` still honours a variable that is
set at all, because an empty string is meaningful for some keys; the empty
WORKSPACE is refused where a bad workspace is refused.

**`for_display` is still not a bidi filter.** A75 reveals in the two consent
prompts and changes nothing a transcript, a replay or a progress line shows.

**No `st_nlink > 1` refusal, and no search for other projects' trees.** A73
compares identities against the two `.venastine/` directories this harness reads.

**No envelope round each MCP description.** A76 is one sentence, so every
well-behaved server's tools read exactly as they did.

**The one-shot quarantine is unchanged.** A74 adds the session route; the
one-shot routes keep their own call sites and their ungated matching.

### Design Decisions Record — §76 (A68-A76)

| id | decision |
|---|---|
| **A68** | **`**` unpacking is refused by the math guard itself.** `_validate_ast` refuses an `ast.keyword` whose `arg` is None -- the only spelling of `f(**mapping)` -- with its own message, before evaluation. `ast.keyword` stays on the allowlist: dropping it would be a decision about future expression support, and one clause makes the module's closure argument true. Closes TECHNICAL_DEBT 55 |
| **A69** | **An empty workspace path is refused before it is resolved.** `protected_paths.check_workspace` refuses a blank `workspace_dir`, so `AGENT_WORKSPACE=` (or a blank `workspace_dir` in `config.yaml`) stops startup with a message naming both, instead of resolving to the launch directory and making it the auto-approved workspace and the project. The environment merge stays generic over `ENV_OVERRIDES`. Closes TECHNICAL_DEBT 93 |
| **A70** | **A `.env` is read, never loaded, and may not supply the harness's own names.** `env_secrets` has no import-time side effect: `get_env_secret` answers from the process environment first and then from `dotenv_values()` of the file `AGENT_ENV_FILE` names or `find_dotenv(usecwd=True)` finds, and nothing is written to `os.environ`. A name starting `AGENT_` or `VENASTINE_`, case-folded, is never answered from the file. Closes TECHNICAL_DEBT 57 |
| **A71** | **Vendor tokens are one vocabulary on both sides; structural shapes are output only.** The current vendor siblings join `_SECRET_PATTERNS` and so refuse inputs as well as redact output. An `Authorization` header's value (anchored on the header name, with a digit-and-length floor when no scheme word is present), a JWT, and a PEM block's orphan footer with the base64 lines above it join `_redact_credential_shapes`, which never feeds `check_input_policy`. The PEM header pattern gains an OPTIONAL line-structured body, so it redacts a whole block while matching every input it matched before. Every PEM shape is linear. Closes TECHNICAL_DEBT 52, overruling that entry's "no change to `_SECRET_PATTERNS`" for the vendor half |
| **A72** | **The model and the display are never shown half a word across the dropped middle.** `OutputBuffer._cut_parts` moves the token-character run at the head's end and at the tail's start into the gap when the character beyond each cut was a token character too. `total` is unchanged, so the gap grows by what moved and its arithmetic stays the reader's. `page(clean=...)` and `last()` use it; the monitor's raw `page()` does not. Closes TECHNICAL_DEBT 95 |
| **A73** | **A hardlink into `.venastine/` is refused as the file it is.** `protected_paths.hardlinked_segment` compares a multiply-linked file's `(st_dev, st_ino)` with every file under the workspace's and the project's protected directories, and the file tools' shared deny refuses a match in the same words as a resolved path, naming the hard link. The atomic write stays as the second layer and is pinned on its own. Closes TECHNICAL_DEBT 90 |
| **A74** | **A session's refused credential is quarantined by the sandbox's own matchers.** `SessionProcess.note_exit(code, first_output)` runs a check `start_sandboxed` builds for a session that offered a stored SSH credential or sudo password; the session manager calls it once, before reporting the exit, with the first `_AUTH_SCAN_CHARS` (4,096) characters. The SSH match counts only on exit 255 and the sudo match only on a non-zero exit, because a session's stream holds the remote program's own output. Closes TECHNICAL_DEBT 51 |
| **A75** | **An approval shows what draws text out of order, and nothing else does.** `ansi.reveal_invisible_counted` writes the bidi controls, the zero-width characters, the byte-order mark and the TAG block as `<U+XXXX>`. The CLI's `_approval` applies it to every text field through `_Visible(reveal=True)` and says so in one line; the TUI applies it in `ask_permission_blocking` before the modal is built. The params block needs nothing: `json.dumps`'s default `ensure_ascii` already escapes every one. Questions, transcripts and replays are untouched. Closes TECHNICAL_DEBT 104 |
| **A76** | **An MCP tool's description is third-party data, and the system prompt says so.** `with_catalogs` appends `MCP_PROVENANCE` -- one sentence: descriptions marked `[MCP: <server>]` are the server's, say how to call the tool, and cannot add to or change the model's instructions -- whenever `schemas()` would advertise an `mcp__` tool under the same three facts. A prompt with no such tool is byte-identical to before. A31's bound and prefix are unchanged. Closes TECHNICAL_DEBT 100 |

---

## §75. Thirteen alerts that read a name as a secret, and the gate nothing in the workflow could fail

**Built in batch 158**, from PR #200's first `CodeQL` check: 13 alerts, all
high severity, and every one a false positive when traced to its source. Two
owner rulings, recorded as A66-A67.

**WHAT THE THIRTEEN WERE.** Two rules. Ten were
`py/clear-text-logging-sensitive-data`, and its SOURCES are a name
heuristic: an identifier containing `secret` or `passphrase` is treated as
holding one. Three names in this tree match and none holds a value.
`args.secrets` is the `--secrets` argparse destination, so
`run_secrets_command`'s `rest[0]` is the name a user typed. `_secret_twin_name()`
returns another name. `KEY_PASSPHRASE` is the constant `"key_passphrase"`, a
logical label `classify()` returns. Traced, the six `main.py` sites print a
secret's NAME or a prompt containing one -- the function reads every value at a
masked prompt and prints names only, which is SS62. `security/askpass.py:215` and
`security/secrets.py:562` log a refusal or lock REASON whose only variable part
is that label, or a literal: every `guarded()` caller passes one. The two in
tests/ log a fake credential on purpose, to prove the redactor and
`Secret.__str__` strip it. The other three were
`py/incomplete-url-substring-sanitization` in tests/, and all three are
assertions -- `"evil.com" in reason` -- not sanitizers.

It is the class `bandit.yml` already records for B105/B106: a check that
"matches on the NAME, not the value". Bandit's answer was to skip the rule,
and that answer does not transfer, which is A66's reason. B105/B106 match a
literal string, so a baseline cannot absorb them and every new fixture phrase
is a new finding. This rule follows dataflow, and a dismissed CodeQL alert
stays dismissed by fingerprint -- so the cost that justified bandit's skip is
not present, and the coverage it would give up is real: a future
`print(api_key)` in shipped code is exactly what this rule exists to see.

**WHY tests/ IS SKIPPED AND NOTHING ELSE IS.** `tests/` is outside
`package.json`'s `files` allowlist, so it never reaches a user, and both
rules fire there BY DESIGN -- a redaction test that does not log a secret
tests nothing, so every new one would re-fire. `.github/codeql/codeql-config.yml`
holds `paths-ignore: [tests]` and nothing else, and both jobs read it. The
bound is a relation rather than a list: `test_codeql_ignores_only_what_never_ships`
walks every file `files` ships and fails if any `paths-ignore` entry covers
one, fails on any key but `name` and `paths-ignore`, and parses both `init`
steps so a comment naming the file cannot stand in for the key. Its mutation
pass ran nine rows that break what it reads (each red on its own named
message) and three that break the gate's matcher (each red before and green
after), with a green control.

The eight in shipped code are DISMISSED in GitHub, each with its reason, and
recorded in `DEVLOG.md` batch 158. A dismissal holds for that alert and no
other, so a NEW flow into the same sink is reported again -- which is the
property a rule exclusion would have removed.

**THE GATE TECHNICAL_DEBT 76 COULD NOT SEE.** That entry recorded, as
`suspected`, that nothing in `codeql.yml` can fail a build: `analyze`
uploads SARIF and exits 0, and blocking rests on GitHub's own pull-request
check at a threshold that is a repository setting no token here could read.
PR #200 is the measurement. The check is named `CodeQL` -- not "Code scanning
results", the name the entry expected -- and it failed with
`13 new alerts including 13 high severity security vulnerabilities`. So
high-severity alerts block a pull request. The exact threshold is still
unread (`code-scanning/alerts` returns 403 for this token), and the header
says so rather than guessing. Push runs still fail nothing, and stay that way
(item 76's own "Not:").

**AND THE CONFLICT WAS A RENAME.** `main`'s one new commit, 88631f0, updated
`Venastine_Research_Harness_Demo_Photo.png` at the root; this branch's
7b81259 had moved that file, unchanged, to `docs/assets/`. GitHub reported
the PR `CONFLICTING`. Locally, `git merge-tree --write-tree` under `ort` was
clean and put main's new blob at `docs/assets/` with no root copy, so a merge
commit resolved it and nothing was edited by hand. Why GitHub's merge
disagreed was not measured; a 100-commit branch that moved most of the tree is
the obvious suspect, and it is only a suspect.

### What §75 deliberately does not change

**`py/clear-text-logging-sensitive-data` stays on for shipped code.** See
A66: the bandit precedent's reason does not hold for a dataflow rule.

**No identifier is renamed to dodge the heuristic.** `--secrets` is the
CLI's own vocabulary. Renaming `args.secrets` or `KEY_PASSPHRASE` would
change what the scanner reads and nothing about what the code does, and the
next name to match would need the same treatment.

**No inline `# codeql[...]` suppression comments.** Code scanning does not
reliably honour them without a third-party action that rewrites dismissals
from SARIF, and item 76's shape was "do not add tooling".

**The root `conftest.py` stays scanned.** It does not ship either, but it
raised nothing, and the ruling named `tests/`. The relation would permit it;
nothing asks for it.

### Design Decisions Record — §75 (A66-A67)

| id | decision |
|---|---|
| **A66** | **CodeQL may skip only what never ships, and a false positive in shipped code is dismissed with its reason rather than configured away.** `.github/codeql/codeql-config.yml` carries `name` and `paths-ignore` and no other key, shared by both jobs so the security/quality split stays per job in `codeql.yml`. `paths-ignore` is bounded by `package.json`'s `files`, checked file by file, so the list cannot grow into a way of silencing production code. The rule-level exclusion `bandit.yml` made for B105/B106 was declined for this rule on a measured difference: bandit's matches a literal and re-fires on every fixture, so no baseline absorbs it, while a CodeQL dismissal holds by fingerprint and a new flow still reports. Renames and inline suppression comments were declined with it |
| **A67** | **The CodeQL gate is GitHub's pull-request check, and the tree says so.** `codeql.yml`'s header now states that `analyze` only uploads, that the failing check is the `CodeQL` check GitHub posts on pull requests, that its threshold is a repository setting, and what PR #200 measured of it: 13 high-severity alerts failed it. The exact setting is recorded as unread rather than guessed. Closes TECHNICAL_DEBT 76 on its own prescription, and keeps its "Not:": no post-`analyze` step to fail push runs |

---

## §74. A gate that was green because of what one machine happened to contain

**Built in batch 157**, from the first CI run that covered batches 129-156.
Three check runs came back red -- `tests / docs-consistency`, `tests / pytest`
and `compat / py313-info` -- and all three were the same test, with the same
three samples. Three owner rulings, recorded as A63-A65.

**ONE TEST, THREE JOBS, AND IT HAD NEVER MET A FRESH CLONE.**
`test_the_push_channel_ignores_every_sample_that_claims_it` drives
`git check-ignore` over every `neverDistribute` sample that claims the git
channel. It ran that in ROOT, and `logs/`, `output/` and
`.ipynb_checkpoints/` are DIRECTORY-ONLY patterns: git decides whether a path
is a directory by asking the filesystem. All three exist on a machine that
has run the harness, because the harness creates them. None exists in a
clone. So the gate answered yes here and no there, and the branch it guards
had seventeen batches of green behind it.

Measured in a throwaway repository: with `logs/` in `.gitignore` and nothing
on disk, `logs` is not ignored; after `mkdir logs` it is; and `logs/`, with
the slash written out, is ignored either way. The gate arrived in batch 140
with the rest of S18-01/S18-08, and every batch after it was verified against
a working tree that already had the answer in it.

**THE PROTECTION ITSELF WAS INTACT, WHICH IS WHY THIS IS A FIX TO THE
QUESTION AND NOT TO `.gitignore`.** `git add -A` stages FILES. `logs/app.log`
is ignored whether or not `logs/` exists, because a path's continuation is
what tells git that the component before the slash is a directory -- which is
already why `CLAUDE-SECURITY-2026-01-01/report.md` resolved against
`CLAUDE-SECURITY-*/` while its three siblings resolved against nothing. The
samples the finding broke on were the only ones in the list written as a bare
directory name, and a bare directory name is a shape the risk never takes.
Dropping the trailing slashes in `.gitignore` would have made the gate
answerable and made the patterns wider than they are meant to be: `logs/`
covers a directory, and a file called `logs` is not what any of this is about.

**ONE REAL HOLE FELL OUT OF THE SAME MEASUREMENT.** The `compiled python`
entry declares two patterns, `.pyc` and `__pycache__`, for the git and npm
channels. It sampled only `x.pyc` -- making `__pycache__` the one declared
value in the whole list that no sample reached -- and `.gitignore` carried no
`__pycache__` rule at all. So in a fresh-clone tree `__pycache__/README.txt`
is not ignored, while npm excludes the directory wholesale through the
`!**/__pycache__` guard that `package.json`'s own `files` gate REQUIRES. One
list, three channels, and the channel with the weaker rule was the one no
sample could ask about. The realistic trigger is not a README: CPython writes
its byte-compile temp as `<target>.<pid>` beside the target, inside that
directory, and `*.pyc` does not match a name ending in digits, so an
interrupted compile leaves a file an `add -A` would stage. Latent rather than
live when it was found -- all fifteen `__pycache__` entries in the tree were
`.pyc` files and nothing was tracked under one.

**AND A SECOND ENVIRONMENT LEAK, IN THE OTHER DIRECTION.** A global
`core.excludesFile` also reaches `check-ignore`: measured, by setting one and
watching a path it alone named come back ignored. `.git/info/exclude` does the
same. So the old gate could have been made green by three separate things that
do not ship, and the only one that fired was the working tree.

**WHY THE INFORMATIONAL JOB IS NOT BEING PROMOTED.** `compat / py313-info`
carries `continue-on-error: true`, which is why a workflow reporting overall
success contained one of the three red checks, and why this read as three
failures rather than two. Its own comment offers the flip -- "one flag flip
once the failures it finds are fixed rather than recorded" -- and its first
run ever returned `7182 passed, 29 skipped` on 3.13, identical to 3.11, with
no version-specific failure in it. One run is not the sustained green that
comment sets as the bar, so the flag stays and the number is written down here
instead of being re-derived by whoever asks next.

**AND ONE THING THIS BATCH'S OWN VERIFICATION FOUND**, which is not about the
gate and cost two wrong diagnoses before it was measured. The full suite failed
once, in 373 seconds against the ~71 batch 156 measured, at
`tests/test_tui.py::TestTheQuitGesture::test_a_second_press_inside_the_window_quits`.
The source shape -- a positive assertion after a raw `pilot.pause()` -- is
TECHNICAL_DEBT 85's, so the predicate that entry prescribes went in first. It
was INERT. `settle` polls for state that never arrives, because the defect is
not the message pump: the quit arm is released by `set_timer(QUIT_CONFIRM_S,
self._disarm_quit)` and that is WALL CLOCK at 2.0 seconds, while `pause()`
costs 21ms idle and 1021ms with one busy sibling thread. A loaded run closes
the window between the two presses and the second `ctrl+c` re-arms instead of
quitting.

Item 85's own instrument is what proves the distinction: with `Pilot.pause`
patched to a bare `asyncio.sleep(0)` the ORIGINAL assertion passes, so the pump
reaches the binding inside one loop turn and there was never a race here to add
a predicate for. Shrinking the window instead reproduced the failure
deterministically and named its population in the same measurement -- five of
the ten tests in that class depend on a window none of them pinned, where the
mechanical source scan said eighteen across the file and the sleep(0) patch
said thirty-five, neither of them this. All five now pin it at 30, the value
the class already used once, and the control is a relation rather than a flip:
force the ambient window to 0.001s, which killed five of ten before, and all
ten pass.

**The transferable part is about probes, not about Textual.** Making `pause()`
instant is the opposite of the condition a wall-clock expiry needs, so the
instrument that found item 85's population is systematically blind to this one,
and a test can pass under it with its defect intact. A probe encodes a
hypothesis, and a passing probe clears only that hypothesis.

### What §74 deliberately does not change

**`.gitignore`'s directory-only patterns keep their trailing slashes.** The
patterns are right; the question was wrong. See the third paragraph above.

**The archive gate's `covered()` stays crude.** A nested sample
(`prompts/.ipynb_checkpoints/system.md`) would demonstrate what the `segment`
match means about depth, and it goes red there, because that matcher knows
equality, a directory prefix and a glob and does not look for a segment in the
middle of a path. Its docstring already states that it errs permissive so it
"cannot produce a false red", and teaching it a new trick to accommodate a
sample would be a second implementation of gitattributes matching grown for
the gate's own convenience. The samples stay at the root instead.

**No register item for the residual.** A `.pyc.<pid>` file OUTSIDE a
`__pycache__` directory is still not ignored, and nothing writes one --
CPython puts that temp beside its target, which is inside `__pycache__`.
Widening to `*.pyc*` to cover a shape nothing produces is the move this
section's own reasoning argues against twice.

### Design Decisions Record — §74 (A63-A65)

| id | decision |
|---|---|
| **A63** | **A sample is a path the risk actually takes, so a directory entry is sampled by a file inside it.** `logs` becomes `logs/app.log`, `output` becomes `output/run-1/report.md`, `.ipynb_checkpoints` becomes `.ipynb_checkpoints/system.md`. The bare names are REPLACED and not supplemented, because the gate requires every sample to be ignored and leaving one bare leaves the branch red. The justification is what the channel defends against: `git add -A` stages files, so the question "would this path be staged" is only ever asked about a file, and a path with a component after the slash is the one shape whose answer does not depend on what exists on disk. Measured both ways in a throwaway repository before choosing. Samples stay ROOT-LEVEL because the archive gate shares this list and its matcher is deliberately crude; demonstrating the `segment` match's depth is worth less than keeping that matcher from growing a second implementation of gitattributes matching |
| **A64** | **A gate whose claim is about a fresh clone is measured in one, hermetically.** `_unignored_in_a_fresh_clone` builds a throwaway tree, copies the COMMITTED `.gitignore` into it and drives every `check-ignore` there, with `GIT_CONFIG_GLOBAL` and `GIT_CONFIG_SYSTEM` pointed at paths inside that tree which do not exist -- git reads a missing config file as empty. A non-existent path rather than `os.devnull`, because this suite also runs on win32 where that is `nul` and not a file git will open; verified from Python on both. This is the half that stops the defect recurring rather than the half that fixes it: with the samples reshaped the old ROOT-driven gate would be green again, and green for the same bad reason, because the three things that can answer for the committed file -- the working tree, `.git/info/exclude` and a global `core.excludesFile` -- are all still there. The gate also asserts the tree tracks exactly one `.gitignore`, since a nested one would mean the driver copies too little and under-tests in silence |
| **A65** | **`__pycache__/` is a rule in its own right, and every declared pattern must be demonstrated by a sample.** The rule goes in next to `*.pyc` where a reader looks for it, and the relation -- every `value` in every entry reached by at least one of that entry's own `samples`, through the per-kind matcher the `match` field already names -- is what makes the omission findable rather than inferable. It found exactly one thing when it was written, and that thing was this section's second defect, which is the order B4 asks for: the consequence first, the check second. `test_every_never_distribute_entry_is_well_formed_and_drivable` already required samples to EXIST; this requires them to REACH, which is the difference between a list that can be driven and a list that is |

---

## §73. Three cuts the redactor ran after, and the one result path that never passed it

**Built in batch 156**, from the review marathon's last three `FIX-NOW`
findings, which closes its queue -- **S05-01** (S3), **S05-02** (S3)
and **S03-02** (S4). Five owner rulings, recorded as A58-A62. The marathon's
86 `FIX-NOW` findings are now all closed.

**THE TWO S05 FINDINGS ARE ONE DEFECT WEARING TWO NUMBERS, AND FIXING
EITHER ALONE WOULD HAVE BEEN WORSE THAN FIXING NEITHER.** S05-02 says the
two search tools cut their third-party text and let
`registry.dispatch`'s `check_output_policy` redact the piece that was
kept, so a credential straddling the cut is invisible to both halves --
the kept prefix is not the token and the dropped suffix is gone. S05-01
says four sibling values in the same two functions have no cap at all.
But every cap S05-01 asks for is a NEW CUT, so adding them without
S05-02's ordering would have manufactured four more straddle sites in the
fields being repaired. The ordering lands first; the caps are then free.

Measured through the real `_normalize` and the real `_parse_atom_feed`,
nothing monkeypatched. A `ghp_` token straddling any of the three existing
cuts survived post-hoc redaction at **36 of the 39 offsets it could
straddle**, and redacting the whole value first caught every one.
`param_digest` had already written the reason down -- "truncating first
cuts a credential below the 20 characters its pattern needs" -- and
`fetch_url` had already fixed the same ordering for its own body in §52
(RB1). §52's gap register declined to solve it generally, saying "a future
tool that returns a long body and slices it would have to make the same
choice, and nothing mechanical forces it to". Two such tools were already
in the tree.

**THE FINDING NAMES FOUR FIELDS AND THERE ARE SIX.** Measured: a 5,000-char
`web_search` title, a 5,000-char arXiv author `<name>`, a 5,000-char
category `term` and a 5,021-char pdf `href` all passed through
byte-for-byte while the title in the same entry was cut to 300 with its
flag -- the control proving the probe reached the caps that do exist. The
two the finding does not name are `web_search`'s own `href`, kept at 5,020
characters, and `arxiv_id`, which is not merely displayed: it is the input
to `full_summary_url` and `full_authors_url`, so one uncapped field was
three uncapped values wearing one name, and a 5,000-char `<id>` made each
route 5,022 characters long.

The lists were capped and the values in them were not. 25 authors at
5,000 characters each is 125,000 characters of model-facing text that
every count-based cap reports as bounded -- batch 126's "which axis"
question asked one level down, which is where it had not been asked.

**THE THIRD FINDING MEASURED WORSE THAN ITS RATING, AND THE DOCUMENT HAD
ALREADY CLAIMED THE PROPERTY.** The finding is rated S4 on the premise
that there is "no reachable secret-bearing refusal input, only the
unguarded structural bypass". `dispatch()` has exactly two `return`s --
the refusal early-return and the one at the bottom -- and only the second
passed `check_output_policy`. Driven through it: of the eight tools
carrying a `refusal_check`, seven render a field name and a problem and
never a value, which is `invalid_params`' discipline and holds across
every registered param model and every wrong-typed shape, zero echoes.
The eighth interpolates the model-supplied `agent_name`, so
`spawn_subagent` with a `ghp_` token in it returned **the whole
credential** to the model and the transcript.

And the harness has a scanner for precisely that input.
`check_input_policy` refuses the same params with "an argument contains
what looks like a credential" -- it runs BELOW the refusal return, so one
path skipped both scanners. §25 (R5) argues the input half exists because
"the parameters were chosen by a model reading an attacker's web page";
this is the path that argument was not reaching.

**`docs/ARCHITECTURE.md` asserted the invariant in the same sentence as
the workaround that exists because it did not hold.** Batch 146 wrote
that "every result `dispatch()` returns" passes the output redactor,
"including its own error results -- the refusal path was the first member
of that set", in the parenthesis explaining why `invalid_params` renders
the field and never the value. The refusal path was not a member of that
set. A reader checking the structure found it documented as handled,
which is the most likely reason this was read as S4 rather than measured.

**AND THE REPAIR TURNED UP A FOURTH DEFECT IN THE FUNCTION IT WAS
REWRITING.** `web_search._normalize` did `r.get("title", "(untitled)")`,
which substitutes only for an ABSENT key -- and `{"title": null}` is a
present one with a null value, the lesson `tools/base.py` states for tool
arguments arriving from the provider end instead of the model end.
Measured, a single malformed row raised `ValidationError` out of
`_normalize`, which `run` caught as a failed attempt, **retried twice**,
and reported as "search failed after 3 attempts". Ten good results lost
to one bad one, plus two pointless re-queries. `arxiv._parse_atom_feed`
learned this in batch 117 -- "SKIPPED, NOT RAISED ... Raising here aborted
the whole search over one malformed entry" -- and the cure was one file
over the whole time.

### What §73 deliberately does not change

- **`fetch_url`'s body redaction.** It was already correct, and §52 is
  where it is argued. The only change to that file is that its
  `max_length` now READS the shared constant instead of spelling 400
  again, because the two search tools derive their URL bound from it.
- **`check_output_policy`.** The consumer is not the bug. "Fix at the
  producer" is the rule the two search tools were breaking, and the
  registry change is a call site rather than a change to what the
  function does.
- **The individual refusal strings, including the one that echoed.**
  `spawn_subagent` still names the agent it could not find, because an
  ordinary mistyped name is what makes that refusal actionable; the fix
  is the sink, which is the one place that covers the next tool. Removing
  the name would have passed the test by making the message useless.
- **`tools/base.py`'s rule that a refusal must not echo a value.** Kept,
  with its reason replaced -- see A60. The sentence that made it
  load-bearing is exactly the hole this section closes, and the rule
  survives on a different and weaker-looking argument that is in fact the
  durable one.
- **The list-count caps** (25 authors, 20 categories) and the per-value
  caps' companions: 300 for a title, 600 for an abstract. Those were
  measured in §51 and batch 126 and are not re-derived here.
- **The pattern set itself.** Register item 52 holds the measured table of
  sixteen credential shapes `redact_output_text` does not know, and it is
  the reason A60 keeps the producer-side rule. Widening it is a product
  decision with documented exclusions on both sides and is not this
  section's business.
- **`resolve=False`'s behaviour at the search filter.** Register item 53
  stays open for it. What changed is the COMMENT, which claimed "an IP
  LITERAL is still checked" and is false for `http://2130706433/`,
  `http://0x7f.0.0.1/` and `http://0x7F000001/` -- all allowed there,
  all refused by the only socket-opener in the scope. Leaving a claim
  measured false in the function being rewritten is how a batch creates
  defect shape 9 in the file it is repairing.
- **`content_files()` and the MCP result path.** The first is §72's
  business and the second is register item 48, which is what is left of
  the producer-bound rule after this section closes the built-in
  producers.

### Design Decisions Record — §73 (A58-A62)

| id | decision |
|---|---|
| **A58** | **Every third-party VALUE is bounded, not only the list it sits in -- and a URL-shaped one is DROPPED rather than cut.** Six fields, not the four the finding names: `web_search`'s title and `href`, and arXiv's author `<name>`, category `term`, `pdf_url` and `arxiv_id`. The caps are derived from the longest legitimate shape of each value, because a cap that trims an ordinary entry turns its own flag into noise -- an author byline ("The ATLAS and CMS Collaborations" is 32 characters) gets 200; a category `term` from arXiv's taxonomy, whose longest member is `cond-mat.stat-mech` at 18, gets 40; an id, 17 characters in its longest real form, gets 64. **The URL bound is `fetch_url`'s own `max_length`, read from one constant rather than spelled twice**, and that derivation is the argument for dropping: a URL past it is one THIS HARNESS refuses to fetch, so offering it is offering a route to nowhere. Half an abstract is still an abstract; half a URL is a fetchable-looking string that is not the resource, and `pdf_url` and the `full_*_url` pair exist precisely to BE the route. **A cut `arxiv_id` therefore takes both recovery routes with it**, since they are assembled from it -- PG4 asks for a route to what the model WANTED, and a broken one answers a question nobody asked. Every drop and every cut is flagged (#49): `id_truncated`, `pdf_url_truncated`, `title_truncated` |
| **A59** | **The two search tools redact above every cut, through one helper, and the truncation flag counts REDACTED characters.** RB1's move applied to the two tools RB1 did not reach, in `_net_common.ThirdPartyText` rather than twice -- both were doing the same thing to the same kind of value, and the one that got it wrong got it wrong in the half the other had already fixed. **The ordering lands before the new caps, not after**, because each new cap is a new cut and the repair would otherwise have manufactured four more straddle sites. The flag reads the redacted length, which is RB3's consequence: `[REDACTED]` is ten characters where a `ghp_` token is forty, so redaction can bring a value back under the cap, and a flag measured on the raw length would then claim an abstract was cut AND offer a route to recover text the model already has in full -- measured, 621 characters becoming 591 against a cap of 600. **One warning per call rather than per value** (#49, RB2): redacting here leaves `check_output_policy` nothing to alter, so the obligation to say something WAS altered moves with the redaction, and a feed with twenty-five authors must not produce twenty-five lines |
| **A60** | **The refusal path passes `check_output_policy`, like every other result -- and `tools/base.py`'s rule that a refusal must not echo a value stays, with a new reason.** The sink and not the producer, which is the same split as the handler containment two lines below it in the same function: a refusal string is written by whichever tool owns the gate, and the registry boundary is the one place that covers the gate nobody has written yet. **The rule above it is kept rather than retired, and its basis changes.** As written it said the refusal path "is the one result path that does NOT pass through the output redactor" -- true, and the hole this closes. The rule survives because the redactor it now passes through is a PATTERN GUESS and not a decision procedure: register item 52 measured sixteen of twenty-two credential shapes surviving it, and five of those were re-confirmed this batch against a `ghp_` control it does catch. A refusal that does not echo cannot leak what no pattern knows; one that echoes is covered only for the shapes somebody thought of |
| **A62** | **The row COUNT is bounded to the number the caller asked for, in both tools.** The axis that multiplies every other cap in this section, and the one S05-01's third bullet is really about. Both schemas advertise a bound -- `num_results` is `le=10`, `max_results` is `le=20` -- and neither was enforced on the way OUT: measured (batch 156), a call asking for five results was handed 5,000 rows by the provider and returned all 5,000, so the per-value caps A58 adds were multiplied by a number nothing bounded. **This is a documented bound being kept rather than a new policy**, which is why it is a slice and not a refusal. The finding asks for a byte ceiling on the `ddgs` response and it cannot have one -- the library buffers the body and owns the socket, so nothing above it sees bytes -- but what this layer keeps is the quantity that reaches the model, and that it can bound. **No flag, where every other cut in this section gets one**: nothing is withheld from a caller that asked for five and received five, so the over-delivery is a provider fact for the log rather than a truncation for the result. arXiv's `total_results` is deliberately untouched, because its whole job is saying what was NOT returned and cutting it with the rows would delete the signal that there is more |
| **A61** | **Both search tools are total over whatever the provider emitted, and a malformed row is skipped or substituted rather than fatal.** `arxiv`'s batch-117 rule applied to `web_search`, which had the identical defect for the identical reason: a present key with a null value is not an absent key, so the `"(untitled)"` default never fired and one bad row cost the whole search plus two retries. **The helper answers `None` for a non-string and the CALLER decides what that means**, because the two tools answer differently and should: `web_search` substitutes its existing placeholder for a title and an empty string for a snippet, and drops a row only when the `url` -- the result's identity, the thing that makes it citable and fetchable -- is missing or unusable, which is the call that function already made for a URL its policy filter refuses. Nothing is dropped silently: each skip and each withheld URL names the reason and never the content |

---

## §72. A consent screen the project decided the length of, and three fields a rule was stated over but never applied to

**Built in batch 155**, from the review marathon's config-and-trust
surface: all three `FIX-NOW` findings -- **S08-01** (S3), **S08-02** (S3)
and **S08-03** (S3). Four owner rulings, recorded as A54-A57.

**ONE OF THE THREE WAS ALREADY FIXED AND NOBODY KNEW.** S08-02 reported a
crash: a structurally-broken `config.yaml` makes every `/config` keystroke
and every `/config <key>` raise out of the message-pump path, and per §46
an unhandled exception reaching Textual's `_handle_exception` exits the
whole application. That was true when it was measured, at `96de26e`.
**Batch 135 then fixed S14-02**, which contained `dispatch()` at its call
site in `tui/app.py` and `command.complete` inside
`CommandRegistry.matching` -- the two doors every one of those seven
`config_edit` calls comes through. Re-driven before being fixed, the
report's own recipe now prints *"/config failed. The error is in
logs/app.log; the session is intact."* and the panel offers nothing. No
exit, on any of the four shapes.

So the finding was re-aimed at what was left rather than closed, because
what was left is real: that sentence is the answer a person gets to the
one workflow this project recommends by name. `explain()` prints *"Edit it
in config.yaml"* for every container row, `config.py` binds at import and
nothing re-reads the file (UN1) -- so a hand-edit mid-session is not an
edge case, it is the documented path, and *"the error is in logs/app.log"*
is a true statement that answers a different question.

**The rule this batch is built on: re-drive a finding before fixing it.**
A stale recipe reads two ways -- "already fixed" when the defect merely
moved, and "still broken" when another batch closed it -- and only one of
those costs a wrong fix. This is the first finding in the marathon where
it changed the answer.

### S08-01: the rule was stated in a comment and three fields sat under it

`_parse_md_file` carries this comment, in the agent branch, in these
words: *"ELEMENT TYPES TOO, not just the container. This is the lesson the
skills branch above already paid for with `additional_tools`: a non-string
element parses cleanly here and fails at first consumption, layers away
from the file that caused it."* `additional_tools` and `spawn_targets` are
checked. `approval_overrides`' values were added in batch 150. The three
fields the rule was never applied to are `model`, `provider` and the
elements of `allowed_tools` -- and `allowed_tools`' container check sits
**immediately above** the comment stating the rule.

Measured through the real loader and the real consumers, nothing
monkeypatched:

| frontmatter | loader verdict | where it fails |
|---|---|---|
| `model: [a, b]` | ACCEPTED, `model == ['a', 'b']` | `TypeError: unhashable type: 'list'` from the effort cache's `(provider_name, model)` key |
| `model: 123`, `provider: 123` | ACCEPTED | `ValueError: Unknown provider: 123` out of `client.api_initialization`, naming the provider and not the file |
| `allowed_tools: [read, 123]` | ACCEPTED | nowhere -- `set()` keeps it, every membership test misses it, the whitelist silently holds one entry fewer than it reads as |
| `allowed_tools: [read, [write]]` | ACCEPTED | `TypeError: unhashable type: 'list'` out of `AgentManager.active_context` and `child_context` |

**The report called the `allowed_tools` half silent and measurement found
it half loud.** The single place `AgentDef.allowed_tools` (an
`Optional[list]`) becomes `ToolContext.allowed_tools` (declared
`Optional[set[str]]`) is `set(agent.allowed_tools)`, in both of
`AgentManager`'s composers -- so a *hashable* non-string sits inert and an
*unhashable* one raises there. Both are now pinned, and the loud half is
the one no report named.

`allowed_tools: [read, on]` is the shape worth having a test for on its
own: YAML reads `on`, `yes` and `true` as booleans, so this is a typo
nobody has to type anything non-string-looking to make.

### S08-02: the sentence, not the crash

Four exception shapes reach `config_edit`'s readers and exactly one was a
`ValueError` -- the type the keystroke path already catches:

| edit | shape | caught by the panel's clause |
|---|---|---|
| a key deleted or renamed | `KeyError` | no |
| a table flattened to a scalar | `TypeError` from the SECOND subscript | no |
| the file no longer parses | ruamel `YAMLError` (derives from `Exception`) | no |
| the file is gone or locked | `OSError` | yes |

The `TypeError` is a third shape neither the report nor its probe listed;
it came out of re-driving. All three now become **one `ValueError` naming
the file and the remedy**, which is the shape
`config_schema.read_document` already chose for the same question one
module over, and the diagnosis in it is a conclusion rather than a guess:
`config.py` reads and validates this file at import, so the process could
not have started if it did not parse.

`get_leaf` went with it. It answered exactly the question the new
translating accessor answers, had no caller anywhere in the repository,
and was named by no document -- so leaving it would have made three
copies of one question where there had been two.

### S08-03: a bound on one axis is not a bound

The trust prompt is the informed-consent gate for content that becomes
instructions (D17). It has **four** sections; the finding named one of
them and cited a second as the bounded contrast. Measured:

| section | bound before | what it floods to |
|---|---|---|
| the file listing | none | 20,000 padding files = 20,001 lines, 600 KB |
| the hub (`AGENTS.md`) | §44's **20 lines**, and nothing else | 2 MB in 4 lines (one long line); 2 MB in 23 lines (twenty 100 KB lines) |
| `settings.json` + `mcp.json` | none | 2 x 2.2 MB = **4.5 MB in 30 lines** |
| the agent/skill catalog | A5's 300 chars **per entry** | 3,000 agents = 1 MB in 6,002 lines, every entry individually legal |

In the 4.5 MB case the `mcp.json` command the section exists to show sat
at **99.9994% of the way in**. And the section the finding held up as the
example to copy is bounded on one axis of the two that matter, which is
why copying it was not the fix.

**What the bound buys is not that a buried command becomes visible -- it
is that the burial does.** A project can still push its real command past
the cut. What it can no longer do is decide how long its own consent
screen is, and the marker it gets instead says *"0 more lines and
2,440,000 more characters of mcp.json are not shown here. Trust covers
the whole file, not the part printed."* -- which is itself an answer to
the consent question, and a better one than 4.5 MB of padding.

### What §72 deliberately does not change

- **`content_files()`**, which is unbounded and must stay so. The hash
  and `workspace_trust`'s invariant -- the loader may read no file the
  trust listing omits -- are about that function. What is bounded is what
  the prompt PRINTS of its answer, and the listing test asserts both
  halves so the two cannot be confused later.
- **`agents/manager.py`'s two `set()` calls**, left as they are. The
  loader gate closes every file-borne route; a belt there would be a
  second answer, and the only caller left is a programmatic one with no
  file to lose -- the asymmetry `max_steps` already settled, one field
  over, with its belt in `core/loop._run`.
- **`max_steps`' repair contract** (#45). It still repairs where the
  three new fields skip, and A55 says why the two are different rather
  than inconsistent.
- **`_config_rows`' narrow `except (ValueError, OSError)`**, which is now
  a narrower duplicate of a clause one layer out and stays anyway. Its
  docstring says what it is actually for: the four shapes it names are an
  unreadable FILE rather than a broken completer, and the panel should
  offer nothing without writing a traceback to `app.log` on every
  keystroke while someone edits in another window.
- **The two adjacent consent-text overstatements** S08-03 names and
  declines: that every project agent's description "enters EVERY system
  prompt" when `prompts/system_prompts.py` filters the catalog to
  `spawnable` agents, and that a harness- or user-shadowed entry is
  displayed as the project's. Both are S4 precision about the wording,
  separable from the paste, and both fail in the over-disclosure
  direction.

### Design Decisions Record — §72 (A54-A57)

| id | decision |
|---|---|
| **A54** | **Every section of the trust prompt is bounded on BOTH axes, by one helper, and the marker names what was withheld in both currencies.** `_bounded(source, prefix, what)` takes 60 lines and 6,000 characters, cuts WITHIN a line rather than dropping it whole -- a file flooded onto one line has exactly one line and it is the line the section is about -- and appends a sentence saying how much is unshown and that trust covers the whole file either way. **All four sections, not the two the finding names**, because capping some of them leaves the prompt exactly as floodable and the cap stops being worth having; `_HUB_PREVIEW_LINES` is replaced rather than joined, so §44's line-only cap cannot be the shape a later section copies. The numbers are MEASURED against the largest legitimate shapes rather than picked -- a five-server pretty-printed `mcp.json` is 54 lines and 923 characters, a realistic `settings.json` is 14 and 264, this project's own `AGENTS.md` is 4,033 characters in its first 60 lines -- because a cap that trims ordinary files turns its own marker into noise. The marker is not a courtesy: a cut nobody is told about turns a bounded prompt into one that misrepresents what it covers |
| **A55** | **`model`, `provider` and the elements of `allowed_tools` are typed at the loader, and a bad shape SKIPS the file.** The rule the function already states in a comment, applied to the three fields that sat under it unchecked. **Skip rather than repair to `None`, which is where this parts company with `max_steps` (#45) deliberately rather than by oversight**: `None` is a REAL value for `model` and `provider` and means "inherit the session's", so a repair would leave the agent available and running on a model nobody chose for it -- and an agent file names a model when being a DIFFERENT model is the point, of which §11's critic rationale ("a model checking its own output for errors shares that model's blind spots") is the sharpest case. A bad `max_steps` has no honest reading, so repairing it invents nothing; an unreadable `model` has one, and it is the wrong one. `allowed_tools` skips for `approval_overrides`' stated reason: half a whitelist is worse than no file at all for a field whose job is deciding what an agent may call. The consumers are NOT changed -- every one of them already assumes a string |
| **A56** | **A `config.yaml` read that cannot answer raises ONE `ValueError` naming the file and the remedy, and the shell prints that sentence.** Four shapes reached the readers and one was catchable; the three that were not are translated at the producer, in `document()` and in the one accessor `catalogue()` and `file_value()` now share. **The producer AND the shell, which is not the double containment the finding warns against**: the producer decides what there is to SAY about the file, which is §16's rule for this module, and the shell decides where to put it -- the split that keeps `config_edit` testable without a terminal. The diagnosis in the sentence is a conclusion and not a guess, since `config.py` validated this file at import. The generic *"/config failed. The error is in logs/app.log"* stays underneath as the backstop for everything that is not this. **A `pending_changes(rows)` parameter was written for this path and reverted in the same batch**, by B4 rather than by a test: the story justifying it was an unreadable file answering twice in one command, and that cannot happen, because the read that fails is the first one and it returns |
| **A57** | **The documented settable-scalar figure is pinned by a RELATION to the catalogue, sharing the sweep's own predicate.** A53's shape, applied to the figure that had already earned it: `docs/ARCHITECTURE.md`'s sentence says the sweep covers "all N settable scalars" **and in the same parenthesis records that the figure was written as 113 in batch 84 and left there through five batches that added thirty keys** -- and by batch 155 it had drifted again, to 143 against 145. A sentence that documents its own drift and then drifts is the argument for reading it rather than trusting it. The predicate is factored into one function the sweep and the gate both call, so the gate cannot pass against a figure that is right about a different set of rows |

---

## §71. A guard that compared two spellings of one id, and a cap whose two halves disagreed

**Built in batch 154**, from the review marathon's persistence surface: all
four `FIX-NOW` findings -- **S09-01** (S3), **S09-02** (S3), **S09-03** (S4)
and **S09-04** (S4). Four owner rulings, recorded as A50-A53. Register items
**110** and **111** are new.

Three of the four are the same mistake at three distances. A comparison
whose two sides were written by different people and never once met; a
setting whose two consumers were written by different people and never
agreed; and an enumeration that two later batches each grew past without
either one noticing. **IN ALL THREE THE CODE AND THE CLAIM WERE WRITTEN
SEPARATELY AND NOTHING EVER COMPARED THEM**, which is what the one new gate
in this batch is for.

### S09-01: the authoritative tier matched nothing, ever

Since T2 every research run records the exact thread ids of its passes in
`pass_threads_json`, and #82 made that record authoritative over the
time-window heuristic -- tier 1, "membership was recorded at run time;
there is nothing to infer". The two sides of that comparison are spelt
differently:

| side | written by | spelling |
|---|---|---|
| the record | `orchestrator._record_pass_thread`: `str(thread_id)` | `acb451c5-9c50-4236-a946-7f687d8dab0c` |
| the row | sqlmodel 0.0.39 / SQLAlchemy 2.0.51 over `SELECT id` | `acb451c59c504236a9467f687d8dab0c` |

`'a-b' in {'ab'}` is False for every id there has ever been, so **the tier
everybody trusts has never relabelled a single row**. Driven end to end
against the real modules on real SQLite -- `create_thread` for the stored
spelling, `_record_pass_thread` for the recorded one, the real
`classify_legacy_pass_threads` -- it relabelled **0**; with the id written
in the stored spelling instead, **1**.

**THE CONTROLS CUT THE FIX IN HALF.** It was written normalising both
sides, which reads as the symmetric thing to do; C1 removed the row-side
call and every test stayed green, because the recorded ids are now hex and
the column already was. So that half had no demonstrated consequence over
a spelling nothing in this project has ever written, and what ships is one
normalisation with the remaining assumption pinned in
`tests/test_storage_e2e.py` rather than branched on. The test that keeps
the symmetric version from coming back is
`test_a_thread_whose_own_id_is_not_a_uuid_is_left_alone`, which the tidier
code raises `ValueError` through.

Nothing observable breaks today, which is why this is S3 and not S2: every
pass thread is born `research_pass` at `core/loop.py:2024`, so no producer
creates the recorded-but-`chat` row tier 1 exists to catch. The cost is
that the first future source that records ids without setting kind at
birth -- and the compactor was exactly such a source under §27's own spec
-- returns the §27 picker flood through the tier nobody will think to
check.

**THE ELEVEN CLASSIFICATION TESTS COULD NOT SEE IT, AND THAT IS THE
FINDING UNDER THE FINDING.** All four tier-1 tests hand-wrote one string --
`"recorded"`, `"pass-zero"` -- on both sides of the comparison, so producer
format and storage format agreed by construction. Defect shape 7: a test
that supplies the model's move. The fixture now issues real UUIDs and
spells them the two ways the two sides spell them (`_stored(name)` is hex,
`_recorded(name)` is dashed), so those four tests are the guard they were
named for.

### S09-02: a cap of 0 turned the tool off and the announcement on

`config.yaml` says of `max_injected_memories`: "`0` disables the `remember`
tool rather than injecting nothing". The tool half honours that --
`available_check` is `MAX_INJECTED_MEMORIES > 0`. The injection half did
not: `rows[:0]` is empty, `total (2) > cap (0)` fires the truncation
branch, and the loop over `shown` appends nothing, so every turn carried

```
## Remembered

Showing the 0 most recent of 2. Older ones exist and are not listed here.
```

with a per-turn `WARNING` behind it telling the user to raise a value they
had set on purpose. **The model was told that remembered content exists and
is being withheld, and the tool that could have earned it was not on the
menu.** Measured through the real `prompt_fragment` with two visible rows,
alongside the three controls the fix must not disturb (cap 0 with no rows,
cap 1 of 2 which still truncates and still warns, cap 2 of 2 which does
neither).

### S09-03: a comment naming a failure that cannot happen

`list_threads`' `getattr` carried "a row read back from a database whose
ALTER has not run yet has no attribute at all". It cannot: the mapped class
always has the attribute, and a database missing the column raises
`OperationalError` at the `SELECT`. What the fallback absorbs is a NULL on
a row written before the column existed -- which is what `get_thread`'s
docstring has said **since batch 75**, where commit `47257f3` ("comments
that named the wrong mechanism") deleted this exact sentence from
`get_thread` and `child_threads` and missed the third copy.

*Amended in batch 222 (#257).* For `kind`, the NULL this names is not what a migration leaves: `ensure_columns` adds `kind` with DEFAULT 'chat', so a row older than the column reads 'chat', and only SQL written by hand on a database first migrated between §27 and #26 leaves a NULL. The conclusion stands -- the fallback absorbs a NULL, not a missing column -- and `get_thread`'s docstring now says which one.

### S09-04: the report named three sentences and the claim was in thirteen

`load_pipeline_run` returns **11** keys and the record carries **6** data
columns. T2 added `pass_threads_json` and E13 added `candidates_json`, and
neither batch found anything written about the thing it had grown. Thirteen
live copies across five files: three in `pipeline_storage.py`'s own
docstrings, five claims in four `ARCHITECTURE.md` lines, three in
`test_pipeline_storage.py`'s prose and two `BREAKING_CHANGES.md` rows. The
past-tense accounts in `DEVLOG.md` (three) and `ROADMAP.md` (one) are the
record of what the function was when they were written and are untouched.

**ONE OF THE TWO `BREAKING_CHANGES` ROWS PROMISED A SYMPTOM THE SUITE DOES
NOT PRODUCE.** It said that adding or removing a return field makes
`test_load_pipeline_run_round_trips_all_fields` "fail on a missing/extra
key", and that the contract "is documented in `pipeline_storage.py`'s
docstring". The test asserted nine keys one at a time and never the set, so
a twelfth field was green and a dropped `pass_threads` was green; no
docstring enumerated anything. A row describing a guard that does not exist
is worse than no row: it is the sentence a later reader checks instead of
the code.

### What §71 deliberately does not change

- **The producer keeps writing `str(thread_id)`** (A50). The dashed form is
  what `output_writer.py` ships as `pass_threads.json` and what an operator
  reads; normalising at the comparison is one place, normalising at the
  producer is every artifact ever written.
- **No backfill, no second index.** `ensure_columns` stays additive-only
  (M7) and the classification stays a separate function; §47's deliberate
  absence of a thread-level pass index stands.
- **`0` keeps meaning "off" rather than "unlimited"** (A51). The config
  comment already said so and both halves now agree with it; what a
  negative would mean is unreachable, because `config_schema` types the key
  `NonNegativeInt`.
- **No gate over the field enumeration in the past-tense accounts** (A53).
  DEVLOG and ROADMAP say "returns 9 fields" about a function that did, and
  a gate that read those would have to be taught to tell a record from a
  contract -- the allowlist shape batch 153 refused for the same reason.
- **`list_threads` keeps the `getattr`.** Only the stated reason was wrong;
  NULL -> `"chat"` is the right answer and `get_thread` and `child_threads`
  do the same thing (item 110).

### Design Decisions Record — §71 (A50-A53)

| id | decision |
|---|---|
| **A50** | **Tier 1 compares UUIDs, not strings; it normalises ONE side and PINS the other; and a populated record keeps its run in tier 1 whatever its ids parse as.** `_as_uuid_key` renders every RECORDED id as `UUID(...).hex`, which is the spelling the column already holds, and answers `None` rather than itself for a value that does not parse -- a thread id IS a UUID, and deciding that two unreadable strings denote one thread is the direction that hides a real conversation. **The symmetric version was written first and control C1 refused it**: parsing the row ids too left every test green, so the branch had no demonstrated consequence (B4) over a spelling no build of this project has written -- `sqlmodel==0.0.39` since the pin was introduced. What is left is an assumption about a library rather than about this code, so it is ASSERTED where a real database exists, by `test_a_thread_id_is_stored_in_a_spelling_str_does_not_produce`, which fails naming this function. A pinned dependency beats a branch for a case nobody can reach. The two halves of that rule pull against each other and both are pinned: an unreadable recorded id costs its own entry's membership and **does not** drop its run to the window tier, because a populated `pass_threads_json` is what "post-T2" means -- consulting a modern run's clock is how a concurrent chat thread gets hidden, which is #82's headline and the unrecoverable direction. The fix is at the comparison and not at the producer: `str(thread_id)` is also the artifact and the operator's copy |
| **A51** | **A cap of 0 is OFF in both halves, and off is silent.** `remember`'s `available_check` already hid the tool; the injection half now returns `""` beside the existing `wants_memories` and empty-rows early returns, so there is no header announcing nothing and no WARNING about a state the user configured. The two halves are asserted TOGETHER in one test rather than separately, because the defect was precisely that they disagreed while each was individually defensible |
| **A52** | **A `BREAKING_CHANGES` row names a symptom the suite actually produces; where it does not, the TEST moves.** The row claiming a key-set failure has been there since §5 and the assertion never existed, so the fix is the assertion -- the same sentence the candidates block three lines above it already makes, that asserting the exact shape is what turns a silent change into a red test -- not a softened row. A row that describes a guard which does not exist is read instead of the code, and it is read by exactly the person who was about to change the thing it guards |
| **A53** | **The documented record shape is pinned by a RELATION to the function, over the sentences that have one.** `test_the_documented_record_shape_matches_what_load_returns` reads the count and the field names out of ARCHITECTURE's own prose and compares them to the keys `load_pipeline_run` returns, so a twelfth column cannot land without the sentence moving with it, and the gate cannot be satisfied by editing it to agree with itself. Over §4.14's enumeration and §9's bare count, and no further: the past-tense accounts are the record of what the function was, and a gate that had to tell those apart would need the historical allowlist that would admit the defect |

## §70. A trust grant that could not persist, and a file three documents kept promising about

**Built in batch 153**, from the review marathon's scaffolding-and-prompts
surface: both `FIX-NOW` findings -- **S17-02** (S3) and **S17-05** (S4). Six
owner rulings, recorded as A46-A49 plus two scope decisions below. Register
items **107**, **108** and **109** are new.

The two findings are the same sentence from opposite sides of one command.
**`/init` IS THE ONE PLACE THE HARNESS WRITES INTO SOMEBODY'S REPOSITORY,
AND BOTH HALVES OF WHAT IT TOLD THEM AFTERWARDS COULD BE WRONG** -- S17-02
because the report could be replaced by a traceback, S17-05 because the
document describing what the command authors named a file that had been
deleted thirty-odd batches earlier.

### S17-02: a settle on both paths, outside every handler on both of them

Audit #95 found that a partial `/init` left a project the user had trusted
a moment ago untrusted -- the write moves the D17 content hash, so
`is_trusted()` answers False for content they had just authored -- and put
the trust settle on the success path AND the failure path, with the
`was_trusted` capture taken before the write. That fix is intact. What it
did not notice is that **the settle itself can raise, and the call sits
outside the `try` on both paths.**

`grant_trust` raises `OSError` from either half: `_save_trust_store` writes
the store through `json_store`, and `_content_hash` re-reads every file the
grant covers. So a full disk, a read-only HOME, or one file an editor holds
open took a bare `OSError` out of `generate()`.

Driven through the real function, with the failure injected at the `open`
boundary -- the shape `tests/test_project_init.py`'s own `_fail_write_of`
already uses, so the whole chain runs:

| arrangement | before | after |
|---|---|---|
| success path, store unwritable | raw `OSError`; **both config files on disk, the notice gone, `is_trusted` True -> False** | the notice, warning first, exit 0 |
| write fails AND the store | raw `OSError`; **the whole report discarded, "wrote 1 file before that" with it** | `InitError` carrying the failure, the file list and the trust warning |
| control: write fails alone | `InitError`, full report | unchanged |
| a content file unreadable | raw `PermissionError` **before anything is written** | proceeds as untrusted, says so |

On the CLI the traceback was certain: `run_init_command` catches `InitError`
only, measured by driving it. The TUI's worker catches `Exception` as well,
so there the same defect degraded to `/init failed: [Errno 28] ...` -- an
error line, with the written list and the trust note lost just the same.

**THE REPORT'S EVIDENCE RECIPE NO LONGER REPRODUCES, AND THE DEFECT DOES.**
S17-02 poisoned the save by planting a directory at `<store>.tmp`. Batch 144
gave `_replace_through_temp` a unique `<path>.<hex>.tmp` name -- because
"two writers raced on the one name, and a failed `os.replace` left the
leftover in the install tree forever" -- so that poison is now ignored and
the arrangement passes. The mechanism the finding describes (full disk,
read-only mount) is untouched. An expired recipe is not a fixed defect, and
a batch that had only re-run the report's steps would have closed this one
as stale.

**THE PRE-WRITE HALF HAD ITS OWN ANSWER THREE FUNCTIONS UP.**
`_read_existing_context` catches `OSError` on the project hub, degrades,
logs a warning, and its comment says "Degrade like config_loader does with
an unreadable hub document". `is_trusted()`'s read of that same file, nine
lines later in the same function's flow, killed the command. One function
answering one error two ways is what A47 closes.

### S17-05: one relocation, fifteen live copies of the claim it falsified

AGENTS.md's I10 reads *"Stubs are templates; only `CONTEXT.md` is
generated"*. Section 44 moved the hub to the root `AGENTS.md` and removed
`CONTEXT.md` outright, so that sentence is false twice over: the file does
not exist, and the generated one is the hub.

**The report names one sentence. Measured, the same claim was standing in
fifteen places across eight files, and eleven of them are in the suite** --
which is where a reader goes to CHECK a claim, so the stale copy is the one
they find first. Two of the three AGENTS.md instances are unnamed by the
report and one of them has teeth:

- **I6 promises that `CONTEXT.md` "is never special-cased out of the
  hash"** -- a guarantee about a file that is not in the hash because it
  does not exist, which leaves the guarantee that matters (WS9 put the root
  `AGENTS.md` in the listing precisely so a cloned hub cannot reach a
  system prompt unasked) unstated. A reader checking the promise finds
  nothing to check.
- The durable-memory section still places the third context tier "beside
  `CONTEXT.md`".
- `tests/BREAKING_CHANGES.md` carried four live claims, including the "why"
  column of the grant row for `write_project_doc` -- *"including
  `.venastine/CONTEXT.md`, which is injected into every opted-in agent"*,
  wrong in the path and the name -- and a fifth naming
  `project_docs.CONTEXT_FILENAME`, a symbol that resolves nowhere. That
  last one is batch 152's `_ASK_HANDLERS` shape, one document over and
  PUBLIC rather than private, so that batch's gate cannot see it (item
  109).
- `tests/test_prompt_tier_boundary.py`, whose whole subject is which tier
  leaks into a research pass, named the leaking tier by its removed
  filename six times.
- Three test NAMES: `test_context_md_still_counts_towards_the_hash` tests
  `AGENTS.md` and says so in its docstring, and two in
  `tests/test_config_loader.py` do the same.

Fixed by **naming the tier or the role, not the filename** (A49), so the
next relocation cannot make these sentences wrong again -- which is the
whole defect shape. The past-tense accounts are left exactly as they are:
`docs/DEVLOG.md` (14 mentions) and `docs/ROADMAP_v2.md` (25) are the
append-only record of what happened when the file existed, and AGENTS.md's
own "`CONTEXT.md` is gone outright" is the sentence that says so.

### What §70 deliberately does not change

- **`is_trusted()` keeps raising** (A48, item 107). Its other three
  production callers are contained -- `main.load_project_config` catches
  `(ValueError, OSError)` and exits 1 with one clean line -- and making a
  security control answer "not trusted" where it currently refuses to start
  is a change to D17's posture, not to this command's.
- **No retry, no rollback, no trust-model change.** #95's U7 stands:
  nothing is rolled back, because the hub's previous content is gone by the
  first step, and deleting documents out of someone's project on an error
  path is a worse failure than the one being reported.
- **The `except` set inside the write `try` is not widened.** S17-02 says
  it is audited and correct, and re-reading it agrees: `OSError` from
  `makedirs`, `InitError` from `_write`/`_write_config`, `ToolCallDenied`
  as a dead backstop.
- **`generate()`'s other pre-write calls stay outside the `try`** (item
  108). `manifest.is_blank`, `propose_kind` and `_config_plan` all touch
  the filesystem before it, and an `OSError` from any of them is still a
  traceback on the CLI. That is one handler's worth of work and a different
  claim from this finding's.
- **No gate over the word `CONTEXT.md`** (A49). The token is legitimate in
  the past-tense accounts, so any gate over it needs a historical
  allowlist -- and that allowlist would admit the three defects it was
  built to catch.

### Design Decisions Record — §70 (A46-A49)

| id | decision |
|---|---|
| **A46** | **A trust re-grant that could not persist is REPORTED, not raised, and the warning leads the receipt.** The files are on disk, so the command did what it was asked; what the user cannot see is that the next launch will ask about this project again, so that line goes first and the exit code stays 0. `json_store` argues that "a trust grant that silently did not persist is worse than a crash" -- and that argument is about SILENCE, which this ends rather than softens. A settled run keeps the note LAST, as the footnote it has always been, and both orderings are asserted, so a fix that moved every trust line to the top could not pass. On the failure path the warning stays where the trust note already was, because the first line there is the write failure and that is the primary thing |
| **A47** | **The pre-write trust capture degrades to UNTRUSTED and says so, and `_settle_trust` is total.** `is_trusted()` hashes every file the grant covers, so the capture is a read of somebody else's files and can fail; it sat before the `try`, and one unreadable file killed `/init` before it wrote anything. `_read_existing_context` three functions up catches `OSError` on the same file for the same reason, so this is one function stopping giving two answers to one error. **`False` rather than `True` for an unanswerable question**, which is `core/workspace_trust.py`'s own posture (`_load_trust_store` returns `{}` for anything unreadable and says it fails CLOSED in both senses): reading it as trusted would launder a cloned `.venastine/` in through a door opened by one locked file. No re-grant is attempted, and the reason is reported rather than left to be inferred from a trust prompt on the next launch |
| **A48** | **The fix is at `/init`'s call sites, not inside the trust control.** `is_trusted()` raising is contained everywhere else it is called, and the loudest containment is the right one at startup: refusing to start names a configuration problem, where a fail-closed read would start degraded and say only "not trusted", which is also what an ordinary untrusted project says. Changing that is a D17 posture decision with its own blast radius, and it is filed with the measurement rather than taken on the way past |
| **A49** | **A document names the TIER OR ROLE, not the filename, and the gate goes on the one sentence with a code relation.** "The project hub" is true before and after section 44, so the sentence cannot be falsified by the next relocation -- which is what made fifteen copies of one claim possible. Where the filename is the point, the current one is named. The gate is `test_the_file_agents_md_promises_is_inside_the_trust_hash`: it reads the filename out of I6's promise with a pattern that requires the name to be ADJACENT to the phrase, and checks it against `workspace_trust.content_files()`, which IS the hash's input set by construction. Adjacency is not fussiness -- batch 152 lost a gate twice to a scan that could not tell code from the prose written about it, and the paragraph this one reads from now names the old filename while explaining that it is gone. **No gate over the word itself**: it is legitimate in the past-tense accounts, and the allowlist that would permit those would permit the defect |

## §69. A consent prompt the model could repaint, and a refusal that read as a yes

**Built in batch 152**, from the review marathon's headless-shell surface:
all three `FIX-NOW` findings -- S16-01, S16-02 and S16-03 -- across
`main.py`, `core/ansi.py`, `AGENTS.md`, `tests/test_cli.py`,
`tests/test_interactive_sessions.py` and
`tests/test_docs_consistency.py`.

Two S3s and one S4, and both S3s are the same sentence from opposite ends:
**the CLI is where a human authorises a tool call, and it trusted the text
it was authorising.** S16-02 is the display -- model-supplied escapes
printed raw onto the line the user decides from. S16-01 is the answer --
a line the parser could not read returned the value that means "yes,
grant nothing", which `core/loop.py` spawns on. Neither needed a
privileged position to exploit: a tool call and a mistyped word.

### S16-02: the subject line the model could erase

`_approval` printed the headline, the notice and the agent's stated reason
as plain f-strings. The params block below them was always safe --
`_render_params` runs `json.dumps`, which emits `\u001b` -- which is what
made the raw half easy to miss: the escape IS visible on the screen, in
the block nobody decides from.

Measured through the real channel before the fix, with a headline of
`cat README.md` + CSI `2K` + CR + a second `$ cat
.venastine/settings.json`:

| field | controls reaching stdout |
|---|---|
| approval headline | ESC |
| approval notice | ESC, CR |
| approval rationale | ESC, CR |
| approval `tool_name` | ESC |
| the asker line (§47) | ESC |
| question text, options | ESC, CR |
| sign-off agent, candidates | ESC, CR |
| confirm title, body | ESC, CR |
| choice proposal, reason, options | ESC x3, CR x3 |
| secret title, body | ESC x2, CR x2 |
| review kind, severity, reason, proposed | ESC x4, CR x4 |
| params block | none -- `\u001b`, as text |

**The report's mechanism is right about the outcome and wrong in one
detail, and the detail is a partial defence worth keeping.**
`str.splitlines()` splits on a carriage return as well as a newline, so a
CR inside a HEADLINE never reached the terminal: it became a second line,
and `main.py` prefixes every line with `  $ `, so the forged command
arrived wearing a doubled prefix. What did the damage was the escape
alone -- CSI `2K` erases the row the real command was drawn on. The
fields printed as single f-strings are the worse case, because there the
CR survives and overwrites the row the user is reading, label and all.

**A second privilege-critical site, which the report does not name.**
`_pick_tools_to_grant` prints an MCP server's own description of its tool
and then asks one y/N per tool. Its own docstring says why that is the
whole of the decision -- "MCP exposes no read-only/write metadata, so
nothing can tell the user that one granted tool searches a library and
another posts to a channel" -- and `candidates()` says the population it
exists for IS MCP tools. Measured: `_bounded` at registration collapses
whitespace, so a newline and a CR never arrive, and **the escape does**.
A grant is wider than an approval: it covers every call for the run.

The fix is at the display boundary, which is where the owner's ruling put
it: every untrusted string this shell prints, not only the ones above a
question. `core/ansi.py` already owns the transform for the pty and the
TUI transcript, so the one-shot form lives there and is built out of
`AnsiStripper` -- one scanner, one answer about what a sequence is.
Twenty-odd call sites, one `_Visible` per prompt, and one line above the
question when something was removed.

**The relation found a site reading the function did not.** The sweep over
`_PAYLOADS` failed on `choice` the first time it ran: `_choice` renders
the option list TWICE, and the second rendering -- the `[... is not one
of: ...]` line on the unmatched path -- is not the kind of line a reader
thinks of as display. That is the argument for a relation over the kind
table rather than a list of print sites, because the thing being guarded
against is a print call nobody remembered.

### S16-01: an empty set already meant something

`_signoff`'s per-piece loop ignores anything that is not a candidate
number, prints what it ignored, and falls out with whatever it collected.
For a line in which NOTHING was a number, that is the empty set -- and the
empty set is already taken. It is the explicit `none`, which returns two
branches earlier, and `core/loop.py:440` spawns on `answer is not None`.

Measured through the real channel and the real `decode`:

| typed | `_signoff` returned | the loop | after |
|---|---|---|---|
| (blank) | `None` | refused | unchanged |
| (no answer) | `None` | refused | unchanged |
| `none` | `set()` | spawns, grants nothing | unchanged |
| `all` | both candidates | spawns | unchanged |
| `1` | one candidate | spawns | unchanged |
| `xyz` | **`set()`** | **SPAWNS** | `None`, refused |
| `0 99` | **`set()`** | **SPAWNS** | `None`, refused |
| `1 xyz` | one candidate | spawns | unchanged |

The two shipped rows are a mistyped refusal becoming an authorisation to
run. `0 99` is the one a user reaches by miscounting rather than
mistyping: both pieces are digits, both out of range, so they are dropped
by the bounds check rather than the digit check and arrive at the same
empty set.

The function's own docstring already said what it should do -- "None for
anything unparsed is belt-and-braces" -- and the code did that for a
blank line and not for a line it could not read. The three neighbouring
cells were pinned by tests; the hole between two green cells stayed green
because no test typed a non-blank line that named nothing.

### S16-03: a name that was never there

AGENTS.md section 29 said every kind in `interaction.SAFE_DEFAULTS` must
have a handler in `_ASK_HANDLERS`. There is no such symbol: the CLI's
table is a closure-local `handlers` published for its test as
`channel.rendered_kinds`, and the TUI's is an if-chain in
`VenastineApp._ask_blocking`. `git log -S` returns only the docs commit
that coined the name, so it was **born stale** rather than renamed
without update -- the shape no convention catches, because there was never
a moment when somebody edited code and forgot the document.

The enforceable invariant exists and is green. What did not resolve was
the name it was filed under, and the cost is a fixer who "adds the missing
handler to `_ASK_HANDLERS`" building a third registry beside the two real
ones.

**The gate's resolution rule was chosen by measuring three candidates**
against AGENTS.md's 131 backquoted private identifiers:

| rule | fails on | why |
|---|---|---|
| substring in any `.py` | **1** | the defect, and nothing else |
| this file's existing AST index | 17 | collects `ast.Name` Store targets, not `ast.Attribute`, so every instance attribute the document names reads as undefined, plus four dunders |
| `tokenize` NAME tokens | 8 | correct about prose, but three are not this repository's symbols at all -- `_check_bindings` and `_watch_theme` are Textual's, `__builtins__` is CPython's -- and one is prose about a design the code deliberately did not take |

**And the first form of the gate was defeated by its own prose.** The
control that writes `_ASK_HANDLERS` back into AGENTS.md left it GREEN,
because the gate's comment block explains the finding by name and a
substring scan cannot tell code from the paragraph written to forbid it.
That is batch 151's conftest-header defect one batch later, in the same
session, found the same way -- by the control rather than by reading. The
gate excludes its own file now. It then caught its author a second time:
the replacement sentence in AGENTS.md closed by naming the symbol while
explaining that it does not exist, and the rule is that the document does
not name it at all.

### What §69 deliberately does not change

- **No classifier change.** ESC is not in `_SHELL_METACHARACTERS` and is
  not being added. Rejecting a command for carrying an escape would move
  the problem, not fix the display of every other untrusted field -- and
  `headline_for` returning the command verbatim stays correct, because
  what must be safe is the display and not the value.
- **No registry change**, for the same reason one level down.
- **No TUI change.** Rich `Text` does not interpret ANSI, and
  `tui/widgets.py` has run its three transcript ingresses through
  `AnsiStripper` since batch 145. S15 owns that claim; this batch is the
  shell that never called it.
- **No re-prompt loop** for the sign-off. One question, one answer, fail
  closed. A re-prompt would be a second interaction model in the one
  place §23 says there is exactly one.
- **No bidi or zero-width filtering** (TECHNICAL_DEBT 104). U+202E can
  make a terminal draw text in an order the bytes do not have, which is
  the same class of problem -- but a bidi mark is legitimate content in
  Arabic and Hebrew text, which a control character is never, so the
  answer is not the same answer.
- **The `choice` kind still ANSWERS with the option as it was offered.**
  Only the labels are scrubbed: `decode` validates a choice against the
  list it was given, and a scrubbed answer would fail that check for the
  one reason that is not the user's fault.

### Design Decisions Record — §69 (A40-A45)

| id | decision |
|---|---|
| **A40** | **Untrusted text is made safe at the DISPLAY boundary, and the one-shot filter lives beside the streaming one.** `core/ansi.py` already owned this transform for the pty (SS27) and, since batch 145, for the TUI transcript; a second stripper in `main.py` would be the two-copies-of-one-decision shape that module's own docstring refuses, so `for_display` / `for_display_counted` are built out of `AnsiStripper` rather than beside it -- one scanner, one answer about what a sequence is, both encodings (`ESC [` and U+009B) for free. **Not in the classifier**: ESC is not a shell metacharacter and adding it would move the problem, since the other untrusted fields are not commands. **Not in the registry**: `headline_for` returning the model's command verbatim is correct, and what has to be safe is the display, not the value. `_render_params` stays as the worked example of a path that was always right, and it got there by RENDERING the value instead of trusting it |
| **A41** | **A removed control is said out loud where something is being decided, and silently where nothing is.** One line above the question, naming the count, because a tool call whose headline tries to move the cursor is evidence about the decision being asked -- nothing a tool legitimately needs to do involves redrawing a consent prompt. On a replayed thread, a live answer or a research pass's progress lines the strip is silent: there is no decision for the warning to inform, and a line per stripped delta is the noise that gets a filter turned off. The count is per PROMPT and not per field, because the user is told once that this call tried to repaint, which is the same reason `tui/widgets.py` keeps one count and lets `tui/app.py` read it. Folding CRLF to LF is NOT counted -- it is a normalisation, and counting it would raise the warning on ordinary text that arrived with Windows line endings |
| **A42** | **Every untrusted string this shell prints goes through the filter, not only the ones above a question.** The report's own framing is that the approval headline is "the privilege-critical instance of one shell-wide habit", and fixing one site of a habit is how the next copy gets written. So: the seven kinds, the review prompt, the grant picker, the MCP acknowledgement, replayed threads, live answers and notices, research-pass events, `--memories` rows, server unavailability lines, and the message of any exception that can carry model or tool text. Untrusted means ORIGINATING OUTSIDE this repository's source -- model text, a stored thread's rows, a tool's or server's own strings, a project config's text. The harness's own labels, counts, paths and prompts are not filtered, because filtering them would say the filter is about tidiness |
| **A43** | **A line that names nothing is not the empty set, and the empty set already means something.** `_signoff` returns `None` when no piece of a non-blank line named a candidate, because `set()` is the explicit `none` -- a legitimate answer a user can give -- and the loop spawns on "not None". Measured: `xyz` and `0 99` both spawned. **A mixed line still grants what it named**: `1 xyz` grants candidate 1 and reports the piece it ignored, because refusing over the second half would discard an answer the user did give. **Not a re-prompt loop**: one question, one answer, fail closed, which is §23's shape and `interaction.decode`'s own None-versus-empty contract one layer up. The refusal says WHICH refusal it was, because a user who typed a tool name instead of its number has to be able to tell an answer from a bug |
| **A44** | **A document names what exists, and that is gated over every backquoted private identifier rather than over the sentence that was wrong.** A leading underscore is an unambiguous signal that a backquoted token is code and not English, so nothing has to guess; 131 of them were measured, 130 resolved. The resolution rule is a substring match over every `.py` including tests, chosen by measuring the two stronger candidates and finding that both fail on correct references -- the AST index on 17 (instance attributes), a `tokenize` NAME index on 8, three of which are Textual's or CPython's symbols. **The gate excludes its own file**, because its comment block explains the defect by name and a gate's evidence may not come from its own explanation of what it forbids -- measured: the control that reintroduced the name left the gate green. The domain is asserted in both directions, which is section 11's instruction |
| **A45** | **At a display boundary a lone carriage return is removed; on the pty path it is kept, and the two contracts disagree on purpose.** `core/ansi.py` leaves one in a pty's text because making `working CR done` read as `done` is emulation, and guessing is worse than showing what arrived. That argument inverts where the text is handed to a terminal: a carriage return is not ambiguous there, it returns the cursor to column 0 and the next text overwrites the line being read. The other controls below U+0020 go with it, and DEL, because backspace, vertical tab and form feed move a cursor too; a newline and a tab stay, as the only two a caller means. The unterminated carry takes the transcript's answer (`release_unterminated=False`) for the transcript's reason. Both halves are asserted in ONE test, so a later reader cannot tidy them into agreement |

## §68. Six places the suite described itself, and two guards that could pass while scanning nothing

**Built in batch 151**, from the review marathon's test-infrastructure
surface: all six `FIX-NOW` findings -- S19-01, S19-02, S19-03, S19-04, S19-05
and S19-13 -- across `pytest.ini`, `conftest.py`,
`tests/test_docs_consistency.py`, `tests/test_pilot_wait.py`,
`tests/test_wsl_backend.py`, `tests/test_tui.py`,
`tests/test_storage_e2e.py`, `.github/workflows/compat.yml` and
`docs/TECHNICAL_DEBT.md`. Register items **85** and **97** ride with it,
because both name "whichever batch next touches those files" as their home.

Two S3s and four S4s, and what they share is that **the subject is this
suite itself**. Every other surface in this marathon had a production
defect at the bottom of it; here the production code is fine and what is
wrong is what the suite says about its own machinery -- a worker policy, a
grouping contract, an offline promise, a stub inventory -- plus two guards
that can pass while scanning nothing.

That makes one shape dominant, and it is the one the marathon's own notes
call **shape 9, a claim made false by a change elsewhere**. Six of the eight
things fixed here are that, which is why the batch is mostly subtraction: a
count nobody could keep true is deleted and the rule it decorated is gated
instead.

**The reports were wrong about three of their own rows**, and that is worth
stating first because it changed the work. S19-02 claims five copies of
`tests/test_tui.py`'s class count. Measured: `AGENTS.md` says **71**, gated
and correct; `.github/workflows/tests.yml` and `tests/test_tui.py` say the
183 CLASSLESS tests were gathered into **41** classes, which is a statement
about what batch 114 did and is still true; `docs/TECHNICAL_DEBT.md`'s **62**
is a measurement record of a run ("all 62 classes were run standing
completely alone -- 62 processes, 251s"), true when it was made. One live
stale digit, not five. The finding's sub-claim that "where it was 21"
contradicts `AGENTS.md`'s 41 is also wrong: 21 pre-existing classes plus the
41 the classless tests became is the 62 the same sentence states, so
"correcting" 21 to 41 would have introduced an error into a sentence that
was internally consistent.

### S19-01 -- a count four sentences carried and nobody could keep (A34)

Four places said `real_storage` was the suite's only non-function-scoped
fixture. It stopped being true in **batch 110**, when
`_schema_cache_is_put_back` arrived in the same file. The register's copy is
the sharpest of the four because **it cites the grep that refutes it in the
same sentence** -- `grep -rn 'scope="module"' tests/` returns two.

Batch 128's whole subject was this claim. It fixed two copies and missed
four, and `96de26e`'s commit message records why in a line that predicted
this one: *"The duplicates were found by grepping the sentence rather than
the claim, so two files that phrase it differently survived."* The four
phrasings are "module-scoped" (twice), "such" and "non-function-scoped".

The rule the count decorated is correct, general, and is what a reader
actually needs: **a module- or session-scoped fixture's file must hold no
test class**, because `--dist loadscope` makes a class its own group and a
second group on one worker asks for a second setup --
`Table 'conversationthread' is already defined`. `AGENTS.md` states it, and
says this about itself in the next breath: *"a count written when it was
true, beside a rule that did not need it."*

So the count goes at all four sites and the rule gets a gate.
`test_this_file_declares_no_test_class` pins it for one file and, in the
finding's words, "cannot pin it for a file nobody has written yet"; the new
`test_every_file_with_a_module_scoped_fixture_declares_no_test_class` reads
the DECORATOR rather than grepping `scope="module"`, so
`@pytest.fixture(autouse=True, scope="session")` is found and a string in a
docstring is not.

**A second defect in the same register entry, found while confirming the
first.** Item 30 is closed, its header says batch 114 closed it, and its
body ended with *"What remains open in this item: the 183 classless tests in
`test_tui.py`, and nothing else"* -- which is the thing batch 114 did, as
the RESOLVED section eight lines below states. A closed item named as its
one piece of open work the thing it was closed for.

### S19-02 -- the one live stale digit, and a premise dead for 37 batches (A35)

`pytest.ini`'s addopts comment is the specification for the suite's grouping
contract, and `AGENTS.md` calls `--dist loadscope` *"the one thing here not
to 'optimise'"*. Its worked example said `tests/test_tui.py` "is 62 classes
and so 62 groups"; it is 71. A specification whose worked example is
numerically wrong invites the reader to re-derive the example.

**Option 2 of the finding's two shapes**, which is what the finding's own
doctrine asks for: stop stating the number anywhere but the one place a gate
reads it. The argument that sentence makes needs "the classless group was
the floor and is not any more"; it never needed the integer. The gated copy
is `AGENTS.md`'s, which
`test_agents_md_states_the_real_test_tui_class_count` reads back out of the
sentence and compares against `ast`.

**The second-order instance is the one that could have changed a decision.**
`.github/workflows/compat.yml` chose the parallel default for a stated
reason -- *"the suite is floor-bound on test_tui.py, so asking for the other
30% of the cores is never faster"* -- and `tests.yml` says of that same
sentence, in capitals, `THE FLOOR THAT USED TO BIND IS GONE, AND THIS RUNNER
NEVER FELT IT (batch 114...)`. So compat.yml reached the right conclusion
from a premise retired 37 batches earlier, which is worse than being wrong:
someone who re-measured the floor, found it gone and changed that line would
have been reasoning correctly. The conclusion is now cited to the
measurement that still supports it -- `-n logical` was not faster under
either distribution mode, alternated three runs a side.

### S19-03 -- the file written to kill shape 1, carrying a copy (A36)

`_was_narrowed` decides whether this invocation collected the whole suite,
and it answered by comparing `config.option.markexpr` against the string
literal `"not integration"` -- a copy of what `pytest.ini`'s addopts supply.
`tests/test_docs_consistency.py`'s own header states the rule this breaks:
*"Every check here compares a document against a live value ... never against
another hand-written number."*

Add a marker to addopts -- a two-line change, because `--strict-markers` --
and every full run starts reading as narrowed.
`test_the_documented_count_is_the_real_one`,
`test_the_tree_states_a_correct_count_for_every_collected_test_file` and
`test_agents_md_states_the_real_modal_parametrisation` stop asserting, and
`test_the_subprocess_collection_agrees_with_the_session`, which has no
file-alone fallback, stops running anywhere at all. **Silently**, which is
the direction the guard's own docstring says it most needs to avoid.

**And the guard on the guard could not see it by construction**, which is
the half worth fixing properly: `_FakeOption.__init__` carried the same
literal as its default, so the test asserted that two copies of one string
agreed with each other. Three copies of one expression, and the only one
that decided anything at runtime was `pytest.ini`'s.

`config.getini("addopts")` was measured before being relied on: it returns
the shlex-split list `['-ra', '--strict-markers', '-m', 'not integration',
'-n', 'auto', '--dist', 'loadscope']`, so the parse is "find `-m`, take the
next element", plus the squashed `-mEXPR` spelling.

### S19-04 -- a guard that passed from one directory up (A37)

The guard forbidding a sixth copy of `settle` globbed
`pathlib.Path("tests")`. pytest does not change the working directory and
`rootdir` is resolved from the arguments, so an invocation launched from
anywhere else globbed nothing and the test passed having read zero files.
Measured both ways: 124 files from the repository root, 0 from one directory
up, and the finding drove it through pytest itself.

With no assertion on the domain, **"found nothing" and "looked nowhere" are
the same observation** -- which is `docs/ARCHITECTURE.md` section 11's FIRST
entry, named there as a measured survivor rather than a hypothetical, with
its instruction attached: *"pin the input in both directions."*

What is being guarded is not cosmetic. Five copies of that helper existed
with *"budgets 40/60/120/120/200 and two incompatible orderings"*, two
independent bugs lived in them, and both were *"invisible to 1246 passing
tests"*. The guard exists because *"a convention is what produced five
copies"* -- and the guard was a convention about the working directory.

### S19-05 -- the file that owns the decision, describing the other branch (A38)

Two claims in the root conftest's own prose.

`pytest_xdist_auto_num_workers`' four-dial table is the reference for this
project's worker policy, and it annotated `-n logical` as *"(what CI runs)"*.
CI runs the default. `tests.yml` says so under a comment carrying three runs
of paired measurements and concluding *"So CI runs exactly what a
contributor runs"*; `compat.yml`, `pytest.ini` and `AGENTS.md` say so too.
So the one file that OWNS the `-n auto` decision was the one file describing
CI as taking the other branch, in the line a reader opens to learn what the
dials mean -- and `AGENTS.md` names that conclusion as something *"not to
re-derive from the above"*, which is exactly what a reader would do from
there.

The second is the stub inventory: the header lists seven fakes and
`_install_fake_sdks` installs `markitdown` too. It matters because of what
follows it -- a `NOT faked, by explicit decision` list -- which makes the
first read as the complete set rather than as an example. A reader asking
"is `markitdown` stubbed, or do I need it installed?" got "no" from the
header and "yes" from line 713, and `docs/ARCHITECTURE.md` records the cost:
*"A green local suite is not a green fresh install."*

**The finding says neither is gateable and one of them is.** The inventory is
a list of module names compared against a function that assigns them, which
is a document against a live value -- this file's own instrument. The CI
sentence stays prose and points at `pytest.ini`, because restating a
workflow's invocation in a third file is what produced the finding.

### S19-13 -- an offline promise two things made false (A39)

`pytest.ini` opened with *"-m 'not integration' keeps the DEFAULT run
strictly offline: no process, no socket"*. On Windows a default run spawns
`wsl.exe` eleven times before any test body runs: `needs_wsl` was
`pytest.mark.skipif(not _has_wsl(), ...)`, evaluated at IMPORT, and an xdist
worker performs its own full collection, so the probe ran once per worker,
each call bounded at 20 seconds.

**The finding's preferred outcome is unavailable, and that was measured.**
It says that if the probe moves off collection the sentence can stand as
written, "and that is the better outcome, because it is the stronger claim".
It cannot: the three `needs_wsl` tests drive a real distribution **in their
bodies**, and they are not marked `integration`, so a default Windows run
spawns processes for reasons that have nothing to do with the probe. The
sentence had to be amended whatever happened to the probe -- so it names the
exception instead of claiming a property this suite takes away.

The probe is still the larger half, and the substance is the one the finding
names: *whether three tests run is decided by whether a background service
answers within 20 seconds*. That is the class `TECHNICAL_DEBT 27` closed and
batch 107 measured -- *"the suite's result on the primary platform was a
function of whether a background service happened to be started"* -- and
`isolate_sandbox_probes` cannot reach this one, because a `skipif` condition
evaluated at import is upstream of every fixture.

### Register items 85 and 97, applied where they were measured rather than where they matched

**Item 85 prescribed the same edit at six sites and one of them was right.**
Its rule has two halves: *the last wait before a positive assertion is a raw
`pause()`/`pump()`*, a source pattern that holds at all six; and *the thing
asserted is state only another thread can produce*, a claim about the code
that is **false at five**. Each producing call was read: `exit()` calls
`_release_permission_channel()` inside itself; `on_worker_state_changed` is
called by hand and `logging` fills `caplog` on this thread;
`switch_to_thread()` calls `refresh_todo_panel()` directly;
`action_pick_thread()` runs every read on the UI thread by its own comment;
`restart_for_config()` calls `self.exit(...)`, which sets `return_value`
before returning. Two of the six use `pump` ahead of NEGATIVE assertions,
which is the one thing `AGENTS.md` says `pump` is for.

Driven as well as read: with `Pilot.pause()` replaced by a bare
`asyncio.sleep(0)` -- the idle heuristic gone, the loop still able to turn --
**all six passed**, and the probe's reach was proved by sabotaging the same
monkeypatch and watching them fail inside `Pilot.pause`. `settle` keeps
working under that patch because it polls, which is what lets the probe tell
the two populations apart instead of merely breaking everything.

So the gesture test -- the one that actually failed, in a 635-second run --
takes the predicate, with the correct diagnosis beside it: the state is
produced by the MESSAGE PUMP, not by another thread. Its pair lost its
`pause()` instead of gaining a predicate, because asserting with no wait at
all is what pins the property ARCHITECTURE §4.14 depends on.

**Item 97's resize half** asserted that three `resize_terminal` calls armed
three timers, and a loaded box delivered two `Resize` messages for three
calls -- so the handler had behaved correctly for every message it was
given. The invariant is what is asserted now, with a floor of two rather
than nothing, because one delivery cannot show coalescing and
`assert armed` alone would go vacuous in the direction that hides the bug.
Its secrets half is untouched, as that entry asks in as many words.

### Design Decisions Record — §68 (A34-A39)

| id | decision |
|---|---|
| **A34** | **A suite-wide count that nothing can keep true is deleted, and the rule it decorated is gated for every file.** Four sentences said `real_storage` was the suite's only non-function-scoped fixture; there have been two in that file since batch 110, and the register's copy cited the refuting grep in the same sentence. The count goes at all four sites -- `AGENTS.md` already argues why about itself, "a count written when it was true, beside a rule that did not need it" -- and `test_every_file_with_a_module_scoped_fixture_declares_no_test_class` enforces the rule for the file a reader is writing rather than for the one that happens to hold the fixtures. It reads the fixture DECORATOR rather than grepping `scope="module"`, so a keyword in any order is found and a docstring mention is not. **Not a gated count**: the gate shape exists (`test_agents_md_states_the_real_test_tui_class_count`), and a number read back out of four sentences is four sentences to keep, where the rule is what a reader needs |
| **A35** | **A figure survives in exactly one place, the place a gate reads it; an argument that needs a magnitude states the magnitude and not the integer.** `pytest.ini`'s worked example said `test_tui.py` "is 62 classes and so 62 groups" and it is 71; the sentence needs "the classless group was the floor and is not any more". **Three of the finding's five copies were not copies** and are left alone, which is the other half of this decision: `tests.yml` and `test_tui.py` say the 183 CLASSLESS tests became 41 classes, a statement about what batch 114 did, and the register's 62 is a measurement record of a run. A figure inside a record of a measurement is not drift. Separately, `compat.yml`'s premise is re-cited: it reached the right conclusion from a floor retired 37 batches earlier, and a reader who re-measured that floor and changed the line would have been reasoning correctly |
| **A36** | **A guard that decides whether the whole suite was collected reads the marker expression off the live config, and its fake derives the expected value from its own input.** `_was_narrowed` compared `markexpr` against the literal `"not integration"`, a copy of `pytest.ini`'s addopts -- so adding a marker there made every full run read as NARROWED, four gates stop asserting and one stop running anywhere, with no failure to say so. `config.getini("addopts")` returns the shlex-split list, measured before being relied on, so the parse is "find `-m`, take the next element" plus the squashed `-mEXPR` form. It carried a third clause excluding long options, on the stated grounds that `--strict-markers` also begins with `-m`; it does not -- every long option begins with `--` -- so the clause could never change an answer and was removed in the same batch, by the control that could not kill it. `_FakeConfig` now computes its `markexpr` from its OWN addopts, so a default run is default by construction: the old fake carried the same literal as the function it tested, and asserted that two copies of one string agreed. **Not a test asserting the literal appears in `pytest.ini`**, which closes the drift by adding a fourth copy |
| **A37** | **A suite-wide scan is anchored on `__file__` and asserts its domain before asserting anything about it.** `Path("tests")` is 124 files from the repository root and 0 from one directory up, and pytest does not chdir -- so the no-sixth-copy guard passed from any other working directory having read nothing, and "found nothing" and "looked nowhere" were the same observation. `docs/ARCHITECTURE.md` section 11's first entry is this shape by name, with "pin the input in both directions" attached. The floor is `> 20`, which is `test_the_cited_test_name_guard_can_actually_fail`'s existing instrument, so there is no new idea to review; the new gate in A34 carries the same two assertions, in both directions, because a walk that finds no fixtures passes an `assert not offenders` just as quietly as one that finds no files |
| **A38** | **A mechanism's own file does not restate another file's invocation, and an inventory that can be read back is read back.** The root conftest's four-dial table annotated `-n logical` as "what CI runs" and CI runs the default -- so the file that owns the `-n auto` decision was the one describing CI as taking the other branch, in the line a reader opens to learn what the dials mean. The table points at `pytest.ini` now rather than becoming a fourth copy. The stub inventory omitted `markitdown`, which matters because the paragraph two below it is a `NOT faked, by explicit decision` list that makes the first read as complete; `test_the_root_conftest_header_names_every_module_it_stubs` compares the sentence against what `_install_fake_sdks` assigns, both directions, with a dotted child counted as named by its parent. **The finding says neither is gateable and one of them is** -- a list of module names against a function that assigns them is a document against a live value, which is that file's own instrument |
| **A39** | **The offline contract names its exception rather than claiming a property the suite takes away, and a collection-time probe becomes a setup-time one.** "No process, no socket" was false on Windows for two independent reasons, and the finding names one: eleven `wsl.exe` calls, one per xdist worker, during collection. The other is that the three `needs_wsl` tests drive a real distribution in their BODIES and are not marked `integration` -- so the sentence had to be amended whatever happened to the probe, and the finding's preferred outcome ("the sentence can stay as written") was never available. `needs_wsl` keeps its name and its three call sites and takes a STRING condition, which pytest evaluates in `pytest_runtest_setup`; with `functools.cache` that is one call per process and zero when the three are deselected, both measured, as was the module-globals lookup for a method. **Not marked `integration`**: that would make the claim true as written at the cost of moving three live tests into a set no workflow runs. **Not an environment-variable opt-in** either, which is `test_ssh_backend.py`'s answer and the wrong one here -- WSL is discoverable and an SSH host is not |

### What §68 deliberately does not change

- **What `_has_wsl` measures, or how `needs_wsl` gates** (A39). The probe
  is the honest test for "is there a distribution here", and the
  asymmetry with `test_ssh_backend.py`'s environment variable is
  reasonable: WSL is discoverable and an SSH host is not.
- **The `integration` marker's population** (A39). The three WSL tests
  stay in the default run, where the one box that can execute them does.
- **`_was_narrowed`'s other two conditions** (A36). Both `-k` and the
  args scan discriminate correctly, including for the
  `-n0 -p no:cacheprovider` form this project's own instructions use.
- **`test_the_subprocess_collection_agrees_with_the_session`'s lack of a
  file-alone fallback** (A36). It is correct to want the real session;
  giving it the subprocess on both sides would compare a value to itself.
- **`tests.yml` and `test_tui.py`'s "41 classes"** (A35), and the
  register's "62 classes were run standing alone". Statements about what
  batch 114 did, and a record of a measurement. Neither is drift.
- **The five of item 85's six whose state is produced synchronously.** A
  predicate there would be ceremony implying a race the code does not
  have, which is B4 from the other side.
- **Item 97's secrets half**, which that entry asks to be left until it
  recurs -- "changing a test to chase a failure it has not shown again is
  how a real defect gets hidden behind a louder fixture".
