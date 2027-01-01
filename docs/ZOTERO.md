# Reading your own Zotero library

A paper you already have in [Zotero](https://www.zotero.org/) is a paper a
paywall cannot refuse. This connects the harness to the Zotero app on your
computer, so the model can search your library and read the text of the
files in it. It can read; it cannot change anything.

It goes through an MCP server,
[zotero-fulltext](https://github.com/statzhero/zotero-fulltext), rather than
through `fetch_url`, which refuses addresses on your own machine by design.
This is ROADMAP_v3 §113's WT4.

## Setting it up

1. **In Zotero** (version 10; 8 and 9 work with a limit, given under
   [What it does not do](#what-it-does-not-do)), open Settings, then Advanced, and
   tick "Allow other applications on this computer to communicate with
   Zotero". Leave Zotero running while you use the harness.
2. **Install [uv](https://docs.astral.sh/uv/getting-started/installation/)**
   if you do not have it. Its `uvx` command runs the server.
3. **Fetch the server once.** This is the only step that uses the network.
   Every launch after it runs the copy this leaves on your computer:

   ```
   uvx --exclude-newer 2026-12-22T00:00:00Z --from zotero-fulltext==0.6.2 python -c "print('ready')"
   ```

4. **Add this to `~/.config/venastine/mcp.json`**, beside any server already
   there. The same text is in [zotero-mcp.json](zotero-mcp.json):

   ```json
   {
     "mcpServers": {
       "zotero": {
         "command": "uvx",
         "args": ["--offline", "--exclude-newer", "2026-12-22T00:00:00Z", "zotero-fulltext==0.6.2"],
         "env": {
           "ZOTERO_MAX_FULLTEXT_CHARS": "36000",
           "ZOTERO_STARTUP_SYNC": "false"
         }
       }
     }
   }
   ```

5. **Start the harness.** It shows the command and asks once whether to run
   it. `/doctor` then lists `zotero` with five tools.

## What each setting is for

| setting | why |
|---|---|
| `zotero-fulltext==0.6.2` | The version that was read and tested. It is a small project, so a new version is worth reading before you move to it |
| `--exclude-newer` | Holds the packages the server depends on to those published by that date. Move both on purpose, together, and run step 3 with the new ones |
| `--offline` | Runs what step 3 fetched and asks nobody. Without it `uvx` checks the package index (PyPI) again at most launches, and the server does not start when that cannot be reached |
| `ZOTERO_MAX_FULLTEXT_CHARS` | **Do not leave this out.** The server's own page is 60,000 characters, and the harness cuts one MCP result at `max_tool_output_chars` (50,000). The cut page still says to go on from the end of the whole one, so the paragraphs in between are never read. If you lower `max_tool_output_chars`, set this to 14,000 less than it: what surrounds the paragraphs takes room too |
| `ZOTERO_STARTUP_SYNC` | Off, the server answers at once and reads your library's list on the first call, which has three minutes. On, it reads the list before it answers, and a large library can miss the 20 seconds |

No API key belongs here. Zotero's local API needs none to read, and
without one it refuses every change.

## The tools

| tool | what it does |
|---|---|
| `mcp__zotero__search` | finds papers by author, title, year or indexed text |
| `mcp__zotero__lookup` | one paper's details, by its citation key |
| `mcp__zotero__collections` | lists your collections |
| `mcp__zotero__fulltext` | a paper's text, a page at a time |
| `mcp__zotero__fulltext_search` | the passages of one paper that match some words |

In chat, each call asks you first, as every MCP tool does. Adding
`"autoApprove": true` to the entry stops the questions for all five.

## In a research run

A research run hides a tool it would have to ask about, so name the ones it
may use:

```
python main.py --mode research --grant-tools mcp__zotero__search,mcp__zotero__lookup,mcp__zotero__fulltext,mcp__zotero__fulltext_search "your question"
```

`--grant` shows a list to pick from instead, and in the TUI it is
`/research --grant <question>`. The model decides when to use them; saying
in the question that your Zotero library has papers on it helps.

## What it does not do

- **The harness does not check quotes against a paper read this way.** It
  checks quotes against pages it fetched and files you supplied, and an MCP
  result is neither. For a paper a claim will rest on, put the PDF in the
  run's `supplied/` folder when the run asks for sources.
- **It reads what Zotero has indexed.** A scan with no text layer has
  nothing to read, and Zotero indexes only a file's first 100 pages unless
  you raise that in its settings. The answer says when that happened.
- **It loses text from a paper with several hundred authors.** Every page
  carries the whole author list, and the harness cuts what does not fit
  from the end, which is the text. Pages were whole at 500 authors and cut
  at 700. The answer says it was cut; put such a paper in `supplied/`.
- **On Zotero 8 and 9, it does not see a paper you have just added** until
  Zotero syncs, and never does if you do not sync. Those versions do not
  tell other programs that something changed. Use Zotero 10, or close the
  harness, delete the folder named under
  [Where your papers go](#where-your-papers-go) and start again.
- **It reads your personal library.** For a group library, add
  `ZOTERO_LIBRARY_TYPE` (`group`), `ZOTERO_LIBRARY_ID` and a
  `ZOTERO_CACHE_DIR` of its own (`~/.cache/zotero-fulltext-group`, say) to
  `env`. The server does not record which library its saved list came from,
  so two libraries sharing one folder get mixed up.

## Where your papers go

The server talks only to Zotero on your computer; step 3 is what contacts
PyPI. What it returns goes to the model you are using, like any tool
result, so text from your library reaches that model's provider.

The server also saves a list of your library, unencrypted, in
`~/.cache/zotero-fulltext/`: each item's title, authors, **abstract, tags**,
date, DOI, link, collections and keys, and the titles of its attachments.
It does not save the papers' text. Delete the folder to remove the list.

## If it does not work

| what you see | what to do |
|---|---|
| `zotero` is named at launch as failed | run step 3 again with a network connection, then start the harness. Clearing uv's cache removes what step 3 fetched |
| it still fails after step 3 | if your shell sets `XDG_CACHE_HOME` or a variable starting `UV_`, copy it into the entry's `env`. The harness does not pass your shell's variables on to a server, so step 3 and the launch can look in different places |
| "Unable to reach the Zotero local API" | start Zotero |
| "failed with status 403" | tick the box in step 1 |
| `NO_FULLTEXT_INDEX` | right-click the item in Zotero and choose Reindex Item |
| `NO_ATTACHMENT` | the item has no file in your library |
