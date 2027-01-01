# Third-Party Notices

This project is licensed under the **Apache License 2.0** — see [LICENSE](../LICENSE) and [NOTICE](../NOTICE) (Copyright 2026 Yahya Hammad).
The one exception is [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md), adapted from the Contributor
Covenant 3.0 and therefore licensed under CC BY-SA 4.0 (see *Non-code third-party material* below).

> **License history.** The repository was published under the MIT License from its first commit
> (2026-07-09) until commit `c6c7dc4` (2026-07-31), which replaced it with Apache-2.0. Every commit
> before the change was written by the project's author, under either of the two names its history
> shows (the `SolenopsisCampo` account and Yahya Hammad), and contained no code or text taken from
> elsewhere, so the sole copyright holder made the change and nobody else's permission was needed.
> No release or tag was made under MIT. Those 23 commits remain available under MIT as they were
> published; everything from `c6c7dc4` on is Apache-2.0.

The tables record the declared core, test, optional, build and hosted dependencies.
Their project-level licenses are permissive; this is not a license assessment of
all transitive packages or embedded native libraries. Declarations and the
license corrections below were checked on 2026-11-07 against the manifests,
PyPI release metadata and the relevant wheel license files; the core table was
re-checked on 2026-12-01 (batch 308) against the installed wheels' metadata and
license files. Since then `tests/test_dependency_notices.py` holds every table's
names and versions to the file that declares them, and each installed package's
declared license to its row, so a pin that moves or a dependency that relicenses
fails the suite until this file says so.

> **Distribution scope.** Git source archives, the GitHub installers and npm
> carry first-party source and notices; Python dependencies are fetched separately.
> The hosted terminal **does deliver third-party JavaScript and CSS** to browsers.
> Its notices accompany the JavaScript response and are linked from the terminal.
> A built ModelScope container contains installed dependencies and Debian packages;
> distributing that image requires a separate review of the exact image layers.

> **Transitive dependencies.** These tables are not a full resolved inventory.
> For example, HTTP clients bring certifi (MPL-2.0), hosted installs bring tqdm
> (MPL-2.0 AND MIT) and Gradio brings meteorjson (MPL-2.0 AND (Apache-2.0 OR MIT)).
> SQLAlchemy (MIT) is imported directly by the harness but supplied
> transitively by SQLModel.
> Versions selected by ranges can change; use the exact installed artifacts
> when reviewing a redistributed environment.

## Runtime / core dependencies

| Package | Version (as pinned) | Primary License | Apache 2.0 Compatible | Source |
|---|---|---|---|---|
| anthropic | `==2.5.0` | Apache-2.0 (relicensed from MIT at 2.0.0; the wheel also ships `LICENSE-MIT`, which still covers every release made under MIT and the outside contributions merged before the change) | Yes | https://pypi.org/project/anthropic/ |
| ddgs | `==9.16.1` | MIT | Yes | https://pypi.org/project/ddgs/ |
| httpx | `==0.28.1` | BSD-3-Clause | Yes | https://pypi.org/project/httpx/ |
| httpx2 | `>=2.12.0,<3` | BSD-3-Clause AND MIT | Yes | https://pypi.org/project/httpx2/ |
| openai | `==3.45.0` | Apache-2.0 | Yes | https://pypi.org/project/openai/ |
| google-genai | `==2.34.0` | Apache-2.0 | Yes | https://pypi.org/project/google-genai/ |
| pydantic | `==2.14.2` | MIT | Yes | https://pypi.org/project/pydantic/ |
| sympy | `==1.14.0` | BSD-3-Clause | Yes | https://pypi.org/project/sympy/ |
| sqlmodel | `==0.0.48` | MIT | Yes | https://pypi.org/project/sqlmodel/ |
| python-dotenv | `==1.2.4` | BSD-3-Clause | Yes | https://pypi.org/project/python-dotenv/ |
| pyyaml | `==6.0.5` | MIT | Yes | https://pypi.org/project/PyYAML/ |
| ruamel.yaml | `==0.19.1` | MIT | Yes | https://pypi.org/project/ruamel.yaml/ |
| textual | `==8.2.8` | MIT | Yes | https://pypi.org/project/textual/ |
| rich | `>=15.0.0,<16` | MIT | Yes | https://pypi.org/project/rich/ |
| mcp | `==2.3.0` | MIT | Yes | https://pypi.org/project/mcp/ |
| google-re2 | `==1.1.20261208` | BSD-3-Clause | Yes | https://pypi.org/project/google-re2/ |
| cryptography | `>=50.0.2,<52` | Apache-2.0 OR BSD-3-Clause | Yes | https://pypi.org/project/cryptography/ |
| PyJWT | `>=2.15.1,<3` | MIT | Yes | https://pypi.org/project/PyJWT/ |
| defusedxml | `==0.7.1` | PSF-2.0 | Yes | https://pypi.org/project/defusedxml/ |
| pypdf | `==7.4.2` | BSD-3-Clause | Yes | https://pypi.org/project/pypdf/ |
| keyring | `==25.7.0` | MIT | Yes | https://pypi.org/project/keyring/ |

`google-re2` and `cryptography` ship compiled native code. RE2's wheels
include the RE2 C++ library (BSD-3-Clause) and Abseil (Apache-2.0).
Cryptography's wheels include a Rust extension and OpenSSL (Apache-2.0).
The source installers fetch these wheels onto the user's machine; a distributor
of an installed environment must inspect their bundled notices separately.
Declaring cryptography did not introduce it to the install closure: Google
Auth already required it through Google Gen AI.

`keyring` (ROADMAP_v3 §124, batch 298) brings `jaraco.classes`,
`jaraco.context`, `jaraco.functools` and `more-itertools` (all MIT) everywhere;
`pywin32-ctypes` (BSD-3-Clause) on Windows; and `SecretStorage` (BSD-3-Clause)
and `jeepney` (MIT) on Linux. All are pure Python. It talks to the OS keystore
the machine already has and ships none of its own.

`pillow` was declared on 2026-10-28 (batch 201), as a floor under what `matplotlib` pulled in, and removed with `matplotlib` in batch 212: the default harness install no longer reaches it; optional document/PDF dependencies can still bring it. The hosted demo's Gradio bridge still installs it, in an environment of its own (`deploy/hosted/requirements.txt`).

## Test dependencies (not used by end users during runtime, only for CI and developer testing)

| Package | Version (as pinned) | Primary License | Apache 2.0 Compatible |
|---|---|---|---|
| pytest | `>=8.0` | MIT | Yes |
| pytest-mock | `>=3.14` | MIT | Yes |
| pytest-asyncio | `>=1.0` | Apache-2.0 | Yes |
| pytest-xdist | `>=3.6` | MIT | Yes |
| starlette | `>=0.40` | BSD-3-Clause | Yes |
| packaging | `>=24` | Apache-2.0 OR BSD-2-Clause | Yes |
| execnet | transitive (via `pytest-xdist`) | MIT | Yes |

`execnet` is listed although nothing declares it: it is `pytest-xdist`'s only dependency and the process that actually runs each worker, so a reader auditing what a `pip install -r requirements-test.txt` puts on the machine would otherwise have to go and find it. It belongs to the test environment rather than the default runtime.

## Optional dependencies (`pyproject.toml` extras)

| Package | Version (as pinned) | Primary License | Apache 2.0 Compatible | Notes |
|---|---|---|---|---|
| markitdown | `==0.1.9` (extra `documents`) | MIT | Yes | Permissive; only reachable behind `read`/`write`/`edit` (globally denied). |
| protobuf | `==7.36.2` (extra `documents`) | BSD-3-Clause | Yes | Permissive; transitive via `markitdown`→`onnxruntime`. |
| markdown | unpinned (extra `pdf`) | BSD-3-Clause | Yes | Permissive |
| weasyprint | unpinned (extra `pdf`) | BSD-3-Clause (package) | Yes (with caveats) | Package itself BSD-3-Clause; Pyphen has alternative GPL/LGPL/MPL code terms and separate dictionary terms; system libraries have their own licenses. |

`weasyprint` is BSD-3-Clause itself. Its Python closure includes Pyphen with
alternative GPL/LGPL/MPL code licenses and separately licensed dictionaries.
Its native stack includes Pango (LGPL) and HarfBuzz (MIT-style); current
WeasyPrint uses pydyf for PDF output. Review exact Python and OS artifacts
before redistributing a PDF-capable environment. Windows MCP installs also
bring pywin32, whose adodbapi component has LGPL-2.1 terms.

## Build backend

| Package | Declaration | Primary License | Source |
|---|---|---|---|
| setuptools | `>=77` in `pyproject.toml` | MIT, with separate vendor notices | https://pypi.org/project/setuptools/ |

## Hosted demo (`deploy/`, ROADMAP_v3 §79)

The bridge runs separately from the harness's session environment. These
packages are installed by the hosting platform or generated Docker build;
`deploy/` is excluded from npm and the metadata-only Python wheel. Installing
packages on the server and sending their assets to browsers are distinct paths.

| Package | Version (as pinned) | Primary License | Apache 2.0 Compatible | Where |
|---|---|---|---|---|
| textual-serve | `==1.1.3` | MIT | Yes | `deploy/hosted/requirements.txt`; its browser assets only, its server never runs |
| uv | `==0.13.4` | MIT OR Apache-2.0 | Yes | `deploy/hosted/requirements.txt`; builds the session environment |
| websockets | `==17.3` | BSD-3-Clause | Yes | `deploy/hosted/requirements.txt`; the websocket upgrade every session is |
| gradio | `==6.33.1` | Apache-2.0 | Yes | installed by the Space at the README's `sdk_version`; in the Studio's `bridge.lock` |
| spaces | `==0.51.3` | Apache-2.0 | Yes | installed by the Space itself; in the Studio's `bridge.lock` |

### Browser assets

The bridge serves only `js/textual.js`, `css/xterm.css`, the wheel's two
Roboto Mono fonts and `NOTICE.txt` under `/venastine-static/`. It does not
expose the wheel's background image. Since batch 309 (ROADMAP_v3 §134, HG2,
the owner's choice) the terminal's font is the wheel's copy, served unmodified;
before that the page loaded Roboto Mono from Google Fonts, which saw every
visitor's address. Both fonts' name tables read "Copyright 2015 The Roboto Mono
Project Authors" and "Licensed under the Apache License, Version 2.0" (read on
2026-12-01); the browser notices carry that line and the full license text.

**Gradio's own browser files are not served** (§134, HG1). Gradio's server
registers its compiled frontend (`/assets`, `/static`, `/svelte`), its favicon
and theme, its run-history and monitoring pages, and FastAPI's `/docs` and
`/redoc`; none of the bridge's pages uses them. The bridge answers 404 for every
path that is not its own or Gradio's API, and turns those pages and FastAPI's
docs off at the source, so a visitor receives no Gradio frontend code and no
notice for it is owed.

The reviewed wheel SHA-256 is
`207a472bc6604e725b1adab4ab8bf12f4c4dc25b04eea31e4d04731d8bf30f18`.
The bridge checks the original JS, CSS and font hashes before serving them and adds
[full browser notices](../deploy/hosted/browser-NOTICES.txt) to every JS response.
The same text is available at `/venastine-static/NOTICE.txt` and linked from the
terminal. The CSS retains its full MIT notice. Embedded components identified
in the JS include xterm.js and its addons (MIT), js-base64 3.7.7 (BSD-3-Clause),
and webpack loader/runtime code (MIT), as well as Textual Serve (MIT).
Upstream supplies no frontend lockfile, so exact versions of every embedded
component are not established. A changed asset hash requires a renewed review.

### Installed images and native components

The ModelScope recipe installs the bridge and session packages into a
Debian-based Python image. **The project never supplies that image to anyone.**
What a deploy uploads is source: the generated `Dockerfile`, the two hashed
locks and the harness. ModelScope's own builder pulls the base image from
Docker Hub and the wheels from PyPI and builds the image on its platform;
visitors receive only web responses (and the browser assets above).
`scripts/build_demo_bundle.py` and `scripts/deploy_demo.py` export no image,
and nothing in CI pushes one. This review did not obtain the deployed image or
establish ModelScope's terms for it. It therefore makes no claim of image compliance
or violation. Before supplying an image copy, inspect its exact wheels and OS
packages, preserve bundled LICENSE/NOTICE files, and satisfy applicable source
availability and license requirements for MPL/LGPL/GPL-covered components.
Include OpenSSL, Abseil, native libraries bundled in wheels and Debian packages
in that review. Platform-managed Hugging Face packages, including GPU wheels,
are not a fixed inventory established by the source manifests alone.

## Development and deployment tooling

These tools run in CI or the operator's environment; they are not npm runtime
dependencies. Entries describe the primary project licenses, not every vendored
component or service agreement.

| Package | Declaration / use | Primary License |
|---|---|---|
| huggingface_hub | `==2.2.0`, deployment CI | Apache-2.0 |
| pip-audit | `==2.10.1`, dependency audit | Apache-2.0 |
| bandit | `==1.9.4`, security scan | Apache-2.0 |
| ruff | `==0.15.21`, lint | MIT |
| uv | `==0.13.4`, CI and hosted setup | MIT OR Apache-2.0 |
| modelscope | optional operator login CLI, unpinned | Apache-2.0 |
| gitleaks | `8.30.1`, secret scan | MIT |

CPython, Node.js/npm, GitHub Actions, CodeQL and optional Docker/Podman and SSH
helpers have their own project, bundled-component and, for CodeQL, service/tool
terms. They are execution tools rather than dependencies embedded in the source
package. Do not infer their complete license inventory from the Python tables.

## Benchmark runner (`bench/`, ROADMAP_v4)

The benchmark runner (`bench/README.md`) runs on [Harbor](https://github.com/harbor-framework/harbor),
which needs Python 3.12+. It is installed into an environment of its own, never into the
harness's runtime, and is left out of the npm tarball and the Python wheel. Nothing in the
repository vendors Harbor or its dependencies: they are fetched from PyPI onto the user's
machine, as the harness's own are.

| Package | Version (as pinned) | Primary License | Apache 2.0 Compatible | Where |
|---|---|---|---|---|
| harbor | `==0.28.0` | Apache-2.0 | Yes | `bench/requirements.txt`; runs the benchmark tasks |

Harbor's wheel ships its Apache-2.0 `LICENSE` and no `NOTICE` file (read 2026-12-12), so no
Apache section 4(d) notice is owed for it. Resolved on Python 3.12 on 2026-12-12, the pin
installs 114 distributions. All declare permissive licenses except three under MPL-2.0
(`certifi`, `pathspec`, and `tqdm`, which is MPL-2.0 AND MIT), the same weak-copyleft terms
the harness's own closure already carries, used unmodified. Among them `litellm` (MIT) is the
model client Harbor's own agents use. Its license reserves a `litellm/enterprise/` directory
for separate terms, and the 1.113.3 wheel contains no such directory. `tokenizers` and
`cryptography` ship compiled native code with their own bundled notices.

Each task runs in a Docker container that Harbor builds or pulls from the benchmark's own
image. Those images, and the uv binary the adapter downloads into them (MIT OR Apache-2.0,
checked against a pinned SHA-256), are fetched onto the user's machine at run time and never
redistributed by this project.

**Benchmark datasets keep their own terms.** Harbor downloads each suite's tasks from its
registry at run time; the repository holds no task, test or solution files. `bench/README.md`
lists each suite with its license as its publisher states it. A result published from a suite
is subject to that suite's terms, and some benchmarks ask that their tasks not be published
or used for training, to keep them uncontaminated.

## Non-code third-party material

The repository does not vendor dependency wheels, third-party fonts or browser
bundles. The hosted bridge reads the browser bundle from its installed wheel
and adds the reproduced license texts in `deploy/hosted/browser-NOTICES.txt`.
The cover image contains rendered glyphs from Cascadia Mono (SIL Open Font
License); it does not carry the font file.

What the repository *does* reproduce is third-party **text**:

| Material | Where it lives | Origin | Licensing |
|---|---|---|---|
| **Contributor Covenant, v3.0** | `docs/CODE_OF_CONDUCT.md` (adapted: the reporting channel and the note above the enforcement ladder are ours, and the file lists every change) | Stewarded by the Organization for Ethical Source. https://www.contributor-covenant.org/version/3/0/ , taken from upstream commit `8d00b9180c88` of `EthicalSource/contributor_covenant` | **CC BY-SA 4.0**, stated in the text itself; so the adapted file is CC BY-SA 4.0 too, not Apache-2.0 |
| **Mozilla's code of conduct team** | Credited in the Covenant's own attribution as the inspiration for its enforcement ladder; no Mozilla text is reproduced | https://github.com/mozilla/inclusion | Credit only |
| **Apache License 2.0 text** | `LICENSE` | https://www.apache.org/licenses/LICENSE-2.0 | Reproduced verbatim, which is what the licence itself directs; the appendix boilerplate is filled in with this project's copyright |

> **Why 3.0 (batch 308).** Until batch 308 the file was adapted from version 2.1, whose text carries
> no licence: the 2.1 page and its source name none, and upstream issue
> [#1583](https://github.com/EthicalSource/contributor_covenant/issues/1583), which asks for one,
> was still open on 2026-12-01 (a proposal of 2026-11-18 to apply CC BY-SA 4.0 to the 2.x texts had
> no maintainer answer). The original author said there that the Covenant is under Creative Commons
> and the website under the Hippocratic License 3.0, which covers the site and its code, not the
> text. Version 3.0 states its licence in its own attribution, so the owner chose to adopt it. Its
> share-alike term is why the adapted file carries CC BY-SA 4.0 and a list of what was changed.

## What this means

* The harness's Apache-2.0 license does not replace the licenses of dependencies,
  browser components, fonts or native libraries. Permissive direct dependencies
  do not imply that the full installed closure contains no copyleft components.
* The source channels fetch Python packages separately. The npm launcher uses
  Node built-ins and declares no npm dependencies or bundled dependencies.
  Do not add wheels or installed dependency directories to the npm tarball.
* Hosted JS and CSS are copies delivered to visitors. Their notices must
  accompany those copies; a LICENSE file only in server-side wheel metadata
  does not accompany the browser response.
* A redistributed installed image needs its own artifact inventory, notices
  and any applicable source availability arrangements. A source-only assessment
  does not establish compliance for that image.
* The root [NOTICE](../NOTICE) describes these delivery paths. The first-party
  copyright notice is voluntary; recipients must still retain applicable
  third-party notices when redistributing their covered components.

## How to regenerate

Read `requirements.txt`, `requirements-test.txt`, the build backend and extras
in `pyproject.toml`, `deploy/hosted/requirements.txt`, `bench/requirements.txt`, and generated platform
inputs in `scripts/build_demo_bundle.py`. Inspect the exact resolved wheels
and their license files, including vendor notices; metadata alone can omit them.
`pip-licenses --format markdown --with-urls --with-license-file` can help list
an installed environment, but does not inventory browser bundles or OS layers.

When a declaration changes, update its table row and review the actual delivery
path. For a Textual Serve repin, inspect the bundle components and fonts, update
browser notices and the reviewed asset hashes, and verify the served responses.

*Last checked: 2026-12-01 (the core table, the Contributor Covenant and the license history);
2026-11-07 for everything else.*
