# LLM.md — hanzoai/python-sdk

**What this is:** the flagship, most-complete Hanzo SDK — a `uv` workspace of 65
packages: the typed cloud client (`hanzoai`), agents, MCP server + tools, memory,
distributed compute, and the `hanzo` CLI. `pip install hanzo`.

**Canonical role (one-way SDK model):** Hanzo ships two SDK lines per language —
(1) the full cloud SDK generated from OpenAPI, (2) the AI/agents library. This repo
is the Python flagship of line 2, the reference for every other language.
Completeness: Python → Rust → C++ → Go. One impl, one place; discovery repos link
OUT, never duplicate. Full spec: `~/work/hanzo/SDK-ARCHITECTURE.md`.

## Install / run
```bash
pip install hanzoai==3.2.13  # the current client
pip install hanzo            # agents + MCP + orchestration helpers
uv sync --all-packages       # dev: whole workspace
uv run pytest tests/ -v      # tests
```

**PyPI serves this tree again.** `hanzoai` had sat at **3.2.1** while v3.2.3 …
v3.2.12 were tagged with nothing published, and the gap was not cosmetic: 3.2.1
predates the default version leaving the operation ids, so it carries
`get_v1_keys`/`get_v1_tools` (182 api modules, 2172 models) plus the retired flat
`hanzoai/api` tree. **3.2.13** carries `get_keys`/`get_tools` and is what the
README's quickstart runs on. The same tag published 13 sibling packages that had
also drifted behind — `hanzo-mcp` 0.15.14, `hanzo-tools` 0.3.5, `hanzo-kms`
1.1.1, `hanzo-network` 0.1.4, seven `hanzo-tools-*`, and first releases of
`hanzo-flags` and `hanzo-research`.

**Two faults stopped them.** Six of the eight tags never started the lane at all;
the two that did, failed.

`hanzo.yml` declares `client.version:`, so the release is cut by the pipeline —
regenerate, bump, tag, then push `HEAD:main` and `refs/tags/v<next>` in one push.
`actions/checkout` leaves an `http.<host>.extraheader` behind, that config is
multi-valued, and the server honours the first `Authorization` it reads, so the
push travelled as the Factory's own Actions user (uid **-2**) rather than as
`FACTORY_TOKEN`. The Factory starts no run for a ref that user pushed — loop
prevention, working as designed. So the tag was on the remote, `publish-pypi.yml`
was in the tree at that commit, its `push: tags:` matched it, and there was no
event to match: v3.2.3, v3.2.4, v3.2.6, v3.2.7, v3.2.8 and v3.2.10 have zero runs
between them. `js-sdk` v2.2.6 carries the same signature, while the tags on either
side of it have two runs each. `hanzoai/ci` now clears every
`http.*.extraheader` before setting its own, so one credential goes on the wire;
this repo pins `build.yml@v1.0.54`, which carries that.

**A tag pushed by automation is not the same event as a tag pushed by a person.**
A green pipeline that ends "cut v<next>" says nothing about whether the publish
ran. Read `trigger_user_id` on the run, or `act_user_id` in the repo's activity
feed — uid `-2` means the push started nothing — and push a hand-cut tag with a
real account.

The two that did start, v3.2.5 and v3.2.9, then failed on a route, which reads
like a missing secret and is not one. The job asked KMS for
`/v1/kms/orgs/hanzo/secrets/<path>/<key>` and parsed `.secret.value`. KMS serves
`GET /v1/kms/secrets/<path>/<key>?env=<env>` and answers `{"env","name","value"}`,
taking the org from the caller's own token claim. A wrong route 404s exactly like
an unseeded path, so the log said "KMS holds no PyPI token" about a token that was
sitting at `hanzo`/`prod`/`python-sdk-publish`/`PYPI_TOKEN` the whole time. The
route the kms-operator uses is the one that answers; check a read against a secret
known to exist before believing a 404.

## Console-script law — only the native binary is called `hanzo`

The `hanzo` command is the Rust CLI (`curl -fsSL https://hanzo.sh | sh`). No
package in this workspace may declare a `hanzo` console script.

Both `hanzo` and `hanzo-cli` used to, and `hanzo` depends on `hanzo-cli`, so
`pip install hanzo` installed two distributions fighting over one name — whichever
landed last won. Measured on a clean venv at 0.4.3: `hanzo --help` printed
*hanzo-cli's* program (bot/deploy/iam/k8s/kms/login/logout/paas/s3/whoami), not
the one `pkg/hanzo/README.md` documented. And if the native CLI was already on
PATH, `hanzo login` meant one of three different things depending on install
order — the real CLI reads a bare `hanzo login` as an AI task, since the verb
there is `hanzo auth login`.

Now: `hanzo` ships `hanzo-py`, `hanzo-cli` ships `hanzo-cli`. Script named after
its distribution, one canonical `hanzo`.

`hanzo-node` on PyPI is also **not** the `hanzo-node` command. That command is a
symlink to the Hanzo CLI, installed by hanzo.sh. The PyPI package fetches a
different Rust binary from `hanzoai/node` — a private repo, so its release assets
404 for anyone outside the org. Both READMEs say so rather than implying one
product.

## Who a tool acts as — `pkg/hanzo-login`, the one credential resolver

A person signs in once, with the native `hanzo` CLI, and every Python tool follows. Order, in
`hanzo_login.credential()` and nowhere else: `HANZO_API_KEY` → the CLI's login (`hanzo auth token`,
or `--as <owner/name>`) → `apiKey` in `~/.hanzo/config.json` LAST (legacy). A stale `sk-` key for
another account used to beat the login because the file was read before the CLI was asked.

- The CLI is `~/.local/bin/hanzo`, never a lookup on PATH: Debian's hanzo-ide package puts a GUI at
  `/usr/bin/hanzo` that opens a window on any arguments. The CLI owns its identity store and the
  refresh; nothing here reads or writes `~/.hanzo/identities.json`. A login's JWT is kept 300 s per
  identity (a failure 10 s), so a key pinned at construction is wrong for a long-lived tool: resolve
  on each request (`HanzoCloud` does).
- Naming an identity (`as` on a router call, `hanzo_login.use` for the process) always asks the
  login, even with a key set, and never falls through to another account. `use` is this process
  only; `switch` is `hanzo auth switch`, global to the machine. Identities are validated
  (`valid()`) before they reach argv.
- `hanzo(service="auth", action=whoami|list|use|switch)` answers locally through the CLI and never
  returns a token or key (a key shows as its prefix). `as` and `org` (header `X-Org-Id`) ride on
  every router call. `hanzo-research` and `hanzo-tools-auth` call the same resolver.
- `identities()` runs `hanzo auth list --json` (the one flag spelling; `-o json` is gone from the
  CLI, so a `hanzo` older than the verb release fails here). Run `hanzo-login` and
  `hanzo-tools-api` tests with `PYTHONPATH=pkg/hanzo-login:pkg/hanzo-tools-api`: `hanzo-tools`
  pulls a PyPI `hanzo-login` that shadows a `--with ./pkg/hanzo-login` build.
- Stdlib only, on purpose: `hanzo-research` imports it and must stay importable with no
  dependencies of its own. Tests for anything that resolves a credential point `hanzo_login.cli` at
  a stub script and `HOME` at an empty directory; they must not read this machine's login.
- Test a package before its siblings are on the index with `uv run --no-project --with-editable .
  --with-editable ../hanzo-login --with-editable ../hanzo-tools --with pytest python -m pytest`.
  Release order is the dependency order: `hanzo-login`, `hanzo-tools`, then the rest.
- Not routed through it, on purpose: `pkg/hanzo` and `pkg/hanzo-cli` (the Python CLIs, `hanzo-py`
  and `hanzo-cli`, own `~/.hanzo/auth.json` and the hanzo-iam store), `hanzo-tools-mcp`'s
  `platform_auth` (a Platform API key for platform.hanzo.ai), `hanzo-tools-api`'s generic `api`
  tool (its own per-provider store), and the SDK libraries that only read the key from the
  environment (`hanzo-kai`, `hanzo-sandbox`, `hanzo-tasks`).

## Brand rules (hard — enforce in all docs)
- Never "LLM gateway"; never position against LiteLLM. Hanzo is a full AI SDK / AI
  cloud, not a proxy.
- Zen models are our own family — never name upstream models.
- Paths are `/v1/…`, never `/api/…`. Base host: `https://api.hanzo.ai`.
- Voice: "Hanzo — the Open AI Cloud." Crisp, developer-first, no emoji-spam.

## Codegen — this repo PULLS, it never pushes
```
hanzoai/cloud    emits its own router spec    -> cloud/openapi.yaml  [the ONE SDK input]
hanzoai/openapi  generate.py + sdks.yaml      -> the invocation, as data
this repo        owns its test + bump + release, and pins what it projected
```
The client is a projection of **cloud's document directly**, and `.spec-lock`
names the commit and sha256 it was cut from. `generate.py` passes
`--skip-validate-spec`, so the 1012 missing-`responses` errors that once made
cloud's emission write zero files no longer stop it; `hanzo.yaml` is out of this
SDK's path (it still feeds the doc site and the skills plane). Regenerate with
the document by value:
```bash
cd ~/work/hanzo/openapi && uv run --with pyyaml python3 generate.py python \
  --repo ~/work/hanzo/python-sdk --spec ~/work/hanzo/cloud/openapi.yaml
```
Current `pkg/hanzoai/cloud/` is **1814 paths / 2479 operations** → 192 api
modules + 2460 model modules, 2659 importable modules in total. The document
carries 191 tags; the 192nd module is `default_api`, which holds the 50
operations that carry no tag (`/`, `/.well-known/agent-skills/*`, …).

**834 of the 2479 operations model no response body** — 716 declare no
`responses` at all and 118 declare responses with no `content` — so those methods
are typed `-> None` and the payload is reachable only through the generated
`*_without_preload_content` variant. `examples/money` is the worked example of
reading one honestly, including the part that is easy to miss: the raw variant
does not raise on a 4xx, because raising is part of the typed deserialization
those operations do not have.

**Two renamings arrived with the lineage, and neither is a defect to undo.**
IAM's types are namespace-qualified — `iam.Role`, `iam.Application`, 95 of them
— because a bare `Role` had been two unrelated shapes under one name (IAM's
14-property role, and a 2-property `{role, user}` row from another service).
Both exist now and each says which it is. And the `<svc>_` operationId prefix is
gone, so every method lost it: `cloud_get_v1_tools` → `get_v1_tools` → `get_tools` (the default version
left the id at 3.2.10; the wire never carried it),
`AIApi`/`APIKeysApi`/`MCPApi` → `AiApi`/`KeysApi`/`McpApi`,
`AdminApi.plugin_admin_plugins` → `admin_plugins`.
`pkg/hanzoai/cloud/` is **generated — never hand-edit it.** `generate.py` does
`rmtree(dst) + copytree(src)`, so anything written there dies on the next run. Regenerate
only from hanzoai/openapi (`python3 generate.py python`) — never from here. The old
`scripts/generate.sh` was a second, destructive driver (`rm -rf pkg/hanzoai`, which would
have eaten the hand-written `config/mcp/protocols/session/zap` modules); it is deleted.
Consumed at 3.1.3: cloud `8143fc0e`, openapi `2861089`. Regenerate whenever either moves —
openapi `3300cda` dropped `{org}` from the KMS secrets routes (`/v1/kms/orgs/{org}/secrets`
-> `/v1/kms/secrets`; the org is read from the token), which silently stranded 3.1.2 on a
path the server no longer serves.

**The case-variant tag defect is CLOSED.** `hanzo.yaml` used to carry 23 tag groups
differing only by case (`AI`/`ai`, `Users`/`users`, …); openapi-generator mapped both
spellings onto one module and 127 of the 411 operations in those groups never reached the
client. Fixed upstream in the per-service specs, as that note predicted. Verified on the
document this tree is pinned to: **191 tags → 191 api modules, 1:1**, plus `default_api`
for the untagged 50, so nothing collapses, and `generate.py python --check` reports
`[python] clean` with no local strip of any kind.

## The client authenticates itself — CLOSED, and it was fixed in the document

`Configuration(access_token=…)` sends the credential. cloud's document declares
`components.securitySchemes.bearer` (`type: http`, `scheme: bearer`) and applies
it document-wide with `security: [{bearer: []}]`, so openapi-generator wrote a
populated `Configuration.auth_settings()` —

    auth['bearer'] = {'type': 'bearer', 'in': 'header',
                      'key': 'Authorization', 'value': 'Bearer ' + self.access_token}

— and `_auth_settings: List[str] = ['bearer']` into **2498 call sites**.
`ApiClient._apply_auth_params` reads that and sets the header. Four call sites
carry an empty list instead, and they are exactly the operations the document
marks `security: []`: `get_models`, `get_models_providers`, `get_commands`,
`get_openapi_json`.

Before this, the document declared no scheme at all: `auth_settings()` returned
`{}`, `update_params_for_auth` returned on its first line, and a Configuration
built with `access_token="sk-test"` produced a request with **no `Authorization`
header**. `examples/client.py` compensated with `ApiClient`'s
`header_name`/`header_value` pair. That compensation is gone — the flows pass
`access_token` and nothing else, which is the shape a reader of any other
openapi-generator client already expects.

Proven on the wire, not by reading: `python -m examples.hello` against
api.hanzo.ai returns the caller's keys with a real `sk-`, and the same command
with a bogus one returns `HTTP 403 {"code":"forbidden","error":"sign in to
manage API keys"}`. Two different answers to the same code means the credential
is reaching the server.

## A `pk-` is not a read key

`cloud.APIKeyPrefixes` is `{"pk-", "sk-"}`, and it is tempting to read that pair
as a permission split — publishable for reads, secret for writes. It is not one.
`middleware_identity.go` returns nil for **any** `pk-` before it ever consults the
key store: "a key meant for a browser bundle must not read … resolvable, not
authenticating". A `pk-` resolves to an org so an analytics beacon can be
attributed to a tenant, and that is the whole of it.

So every route these examples use refuses a valid `pk-` exactly as it refuses no
key at all — `/v1/tools` says why in as many words, `"a validated principal is
required"` — and the 403 that comes back reads like a revoked key rather than the
wrong shape of key. `examples/client.py` rejects a `pk-` up front for that reason:
an unauthenticating credential produces the same misleading refusal as a revoked
one, so it is caught before the request goes out.

**Two spec defects were found and fixed upstream while regenerating at 3.1.5.** Neither was
patched here; both are in `hanzoai/openapi` main:
- `fc0c17a` — 35 `/v1/platform` operations carried no `responses`. OAS 3.x requires it and
  openapi-generator aborts the entire document, so `hanzo.yaml` was producing no client in
  *any* language, not just Python.
- `07783f5` — `ChatCompletionResponse.choices` was `items: {type: object}`, so
  `choices[0].message.content` was `List[object]` and unusable without a cast. Now an
  `ai_ChatChoice` schema.

The rule holds in both directions: a generated tree is never hand-repaired, and a defect
found by generating is fixed in the spec, where every other language gets the fix too.

## Examples — eight flows, and nothing loose beside them

`examples/{models,hello,money,store,agent,tools,chat,base}` plus `examples/six`, one
directory each, with `examples/client.py` as the single place a base URL or an env var is
resolved. Run one with `python -m examples.hello` from the repo root.

`models` and `base` (`GET /v1/base/health`) need no credential — `GET /v1/models` is one of
the operations the document marks `security: []` — so `models` is the install check a reader
can run before they have a key, and the flow that proves the package reaches api.hanzo.ai at
all. `client.py` exposes it as `public()` beside the credentialled `client()`.

`chat` returned once `POST /v1/chat/completions` gained typed `OpenaiChatCompletionRequest`
and response schemas in cloud's `openapi.yaml`, paired with `hanzoai.stream` for sync and
`asyncio` SSE streaming; `hanzo.yml` resolves all eight flows against `hanzoai.cloud`.

Five loose scripts used to sit beside the flows (`using_grok.py`, `unified_ai_example.py`,
`self_learning_agent.py`, `parallel_ai_doc_editing.py`, `worktree_orchestration.py`) and all
five were dead: they imported `hanzoai.Hanzo`, `hanzoai.cluster`, `hanzoai.agents`,
`hanzoai.completion` — none of which exist — or were dict-literal sketches captioned "in
practice this would be called through the MCP interface". `compileall` passed them all,
because syntax is not a claim. They are deleted. `examples/` is the flows.

Each flow's call sits behind `if __name__ == "__main__":` on purpose. That is what lets CI
*import* all six to prove every `from hanzoai.cloud import X` still resolves, without an API
key and without opening a socket — so a spec change that renames or drops an operation goes
red in the gate instead of in a user's app.

They are a gate, not decoration. The TypeScript twin of the `chat` flow is what surfaced the
`choices` defect above: the generated tree imported and built perfectly, because building
generated code only proves it is internally consistent. Only calling it proves the surface
is usable.

## CI

Fleet convention: root `hanzo.yml` (the `test:` gate and `pypi:`) plus
`.github/workflows/cicd.yml`, which calls `hanzoai/ci/.github/workflows/build.yml@v2` and runs
on GitHub. The gate is four blocks — import every generated module (for generated
code that IS the build step; there is no compiler to catch a bad `$ref`), report the imports
no package declares (report only), read the syntax tree for duplicate fields the import
cannot see, then resolve and import the six flows. Each provisions an interpreter with `uv`
when the runner lacks one.

Scope is deliberate: the cloud client and its flows, not all 65 packages. A red gate should
mean "the client the spec just produced is broken", not "something, somewhere".

**Publishing is hanzoai/ci's `Publish to PyPI` step, on a tag only.** `v*` publishes every
`pypi: [., pkg/*]` project whose version PyPI lacks (`twine --skip-existing`);
`<name>-v<version>` publishes the one whose pyproject `name` matches. Each wheel is installed
alone in a clean venv and imported before upload, with the tokens KMS holds at
`python-sdk-publish` (`PYPI_TOKEN`, then `HANZO_AI_PYPI_TOKEN`). The publish job runs the
client check first: it regenerates `pkg/hanzoai/cloud` from `https://api.hanzo.ai/v1/openapi.json`
and fails on any drift, so once production's document moves past `.spec-lock` no package here
publishes until the projection is moved (`workflow_dispatch` with a `spec-ref`); a tag on a
drifted tree publishes nothing.

The `examples` step used to import the flows and stop there, and the comment beside it said
so honestly — a method name is looked up at call time, so a renamed operation passed the
import and failed in a user's app. It now resolves them: the syntax tree gives every
attribute access on a `*Api`-bound name, and the class is asked whether it has it. Ten names
resolve today, and a stale `get_v1_tools` fails the step in the same second the import
passes.

## Prose is checked the same way as code

Three docs under `docs/` were fabrication, not drift: `FEATURES.md`
(`from hanzoai import cluster/agents/mcp` — none exist), `QUICKSTART.md` and
`GPT5_ORCHESTRATION.md` (invented console output for CLI flags and models that were never
ours). None were in the mkdocs nav, so nothing rendered them and nothing checked them.
Deleted. `pkg/hanzo-agent` told the reader to `pip install hanzoai` and
`from hanzoai import Agent, Runner` — the cloud client has no `Agent` — and its own `full`
extra resolved to `hanzoai[web3,tee,marketplace,cli]`, extras the cloud client does not
declare, so it installed the client and none of the extensions. Both corrected to
`hanzo-agent` / `from agents import`.

`pyproject.toml` said `BSD-3-Clause` while `LICENSE` is the Apache 2.0 text, so the wheel's
metadata contradicted the file inside it. Metadata now matches the file: `Apache-2.0`.

`tests/test_smoke.py` imported `hanzoai.cloud.api.tracker_api`; no `/v1/tracker` path is
emitted any more, so the suite had a failing test that named a module the client does not
have. It reads `analytics_api` now, off the client.

## The unified `hanzo` tool offers what the FLEET offers, not what the contract lists

`hanzo-tools-api`'s `hanzo_tool.py` is the one unified tool: one MCP tool over
every service cloud serves, its service/action surface derived from
`/v1/openapi.json` at runtime with a disk cache, so a newly mounted app is
callable the moment cloud serves it.

**The contract is not the agent surface, and that gap was live.** cloud keeps an
operation off the agent surface when its name discloses a bearer secret at any
verb, or when a mutating verb acts on identity or authority. `/v1/openapi.json`
carries them anyway, because it describes the API rather than what a model is
handed — measured: `post_iam_users` is in the contract (2,265 operations) and is
refused at `/v1/mcp`. So this tool offered an identity mutation the fleet declines.

`spec.py` now filters by `catalog.json`, generated out of cloud's own typed
operations by `plugin/gen-mcp-catalog`, which asks `fleet.Withheld` — the same
predicate the endpoint asks. Two facts, one source each: the document supplies
each operation's METHOD and PATH, which a caller needs to make the request, and
the catalog supplies which operations are OFFERED. The rule itself is never
restated here. An unreadable catalog offers NOTHING rather than everything, since
failing open would widen the surface silently.

It is the same file `@hanzo/mcp` and the Rust `hanzo-mcp` crate embed. Refresh
every runtime's copy at once with `pnpm sync:catalog` in `hanzoai/mcp`.

**Two aliases pointed at names the fleet had left behind** — `platform -> paas`
and `identity -> iam` — so they mapped a caller off the live surface. A synonym
may only point AT a name the fleet serves; `knowledge`/`rag -> kb` stay.

**A test fixture that names no operations is not exercising the offer rule**, and
says so: `test_spec_catalog.py` and `test_api_tools.py` pass an explicit
everything-allow for their synthetic specs, and the rule gets its own test
(`test_the_offer_rule_filters`) rather than the default being weakened to keep
them green.

**A model was handed secrets, and the fleet had already said no.** Nine per-service
packages registered a `hanzo.tools` entry point AND sat in `hanzo-mcp`'s default
dependencies, so `pip install hanzo-mcp` put them in a model's tool list — beside
the unified tool, and without its filter. What that offered:

| package | actions reaching a model | what the fleet offers an agent |
|---|---|---|
| `hanzo-tools-kms` | `list get set delete inject` | `get_kms_config`, `get_kms_health` — and nothing else |
| `hanzo-tools-iam` | `create_user delete_user update_user tokens sessions roles` | the reads; every one of those is withheld |
| `hanzo-tools-team` | `create_workspace delete_workspace invite` | the reads |

`inject` is the sharp one: it lists a path and reads every secret at it, in one
call. cloud's rule exists to prevent exactly this — "a tool is not projected when
its name discloses a bearer secret at any verb, or when a mutating verb acts on an
identity or authority object" — and these packages were a second, unfiltered way
to the same API, so the rule held on one path and not the other.

**The auto-registration is withdrawn, not the packages.** `iam`, `kms`, `team`,
`billing`, `commerce`, `ingress`, `paas` and `s3` no longer declare
`[project.entry-points."hanzo.tools"]` and no longer ship in `hanzo-mcp`. They
stay importable for a human at a CLI, which is where reading a secret is a
legitimate act. An agent reaches all eight through the unified `hanzo` tool, whose
surface is filtered — verified against the live document: iam 41 operations, kms
2, team 7, billing 35, commerce 5, ingress 18, platform 34, s3 6.

**Two stay registered, for reasons worth stating.** `hanzo-tools-mpc` has NO
equivalent in the fleet catalog, so unregistering it would remove capability with
nothing to replace it. `hanzo-tools-auth` is a login and session tool — it reads
the CALLER's own claims and verifies tokens against the IdP's signing keys, which
is not another identity's secret and which no catalog replaces.

**`paas` is the name the fleet left behind.** It is `platform` there, which is why
the retired alias mattered: a caller typing the old name was mapped off the live
surface rather than onto it.

## devserver — running dev servers as MCP nodes

`pkg/hanzo-tools-devserver` registers `devserver` (`index`, `call`, `errors`, `help`).
`hanzo_tools.devserver.discover()` is the seam: plain `DevServer` records (port, url,
pid, framework, version, root, command, mcp, tools), one per listening port — the
shape a ZAP node of kind devserver takes.

- **Identification**: argv basename (Next renames its server `next-server (vX)`), the
  nearest package.json naming a framework (most specific first, `vite` last), and
  psutil's listening ports for the process.
- **MCP**: Next 16 serves streamable HTTP at `/_next/mcp`; the Vite family serves SSE at
  `/__mcp/sse` only with `vite-plugin-mcp` / `nuxt-mcp-dev`. A probe tries http, then
  https, and caches the scheme that answered per port.
- **One client**: `mcp_proxy.MCPServerConfig(url=…)` gives `MCPServerConnection` an
  HTTP/SSE transport through the SDK (`http_session`); a loopback URL skips TLS
  verification.
- **Next's `get_errors` answers for connected browser sessions only** (measured on
  16.3.7). At `load` the session is connected but has not reported the build error yet;
  at `networkidle` it has. So `errors` opens the app through the `browser` tool with
  `state=networkidle` before asking.
- **Vite writes a transform error to its overlay, not the console.** `errors` reads the
  `vite-error-overlay` shadow root. A plain `.js` syntax error is no transform error in
  Vite 8; it reaches the browser and surfaces as a page error.
- The browser keeps console messages and page errors across page loads, so `errors`
  counts them before navigating and returns only the new ones.
- Tests run MCP servers in a subprocess: the SDK's streamable HTTP server leaves memory
  streams unclosed, and in-process the warnings-as-errors config blames the client.

## hanzo-kai — the Kai decisions client

`pkg/hanzo-kai` (`import hanzo_kai`) is the Python client for Kai: `POST /v1/decisions`
(`Kai.decide`, `AsyncKai.decide` → `Decision`) and `GET /v1/models` narrowed to the models whose
`outputs` include `decision`. It depends on httpx and pydantic ≥ 2.10 (the first to read its
PEP 695 aliases) and nothing else; Python ≥ 3.12.

Its surface is one surface with the TypeScript `@hanzo/kai`: typesafe-sdk 0.7.2's call shapes
under Kai names (`Kai`/`AsyncKai`, `decide`, `Decision`, `Choice`/`Noul`/`Score`, the `APIError`
family, `RetryPolicy`, `HANZO_API_KEY`, `HANZO_BASE_URL`, `KAI_MODEL`, `KAI_LOG_LEVEL`).
`tests/test_surface.py` pins the names and signatures, so a rename fails here before it splits
the two. The client checks only what the server cannot see (at least one question, a score's
criteria a list, a choice's a map or list); every other rule is the server's 422, and its
sentence becomes `error.message`. `hanzo/kai` bodies arrive with sorted keys, so answers are
read by name, and score maps are keyed and ordered by int level.

`hanzo_kai.jev` is the Jev-compatibility layer: `Client.system_one` on `POST /v1/systemone`, Jev's
body as `Response`, FastAPI errors as the same classes, and `models.list()` presenting the decision
models of `data` in Jev's shape, because api.hanzo.ai keeps the `models` key empty. `from
hanzo_kai.jev import Choice, Noul, Score, Client as TypeSafeClient` ports a TypeSafe program. A
refusal over reach is `422` with `error.code` a name on both paths (`state_too_long`,
`question_too_long`, `option_too_long`, `request_too_long`), as hanzoai/decision's
`decision/src/error.rs` writes it.

Tests: `cd pkg/hanzo-kai && uv run pytest`, over `httpx.MockTransport` with no network, each
client test on both flavours; they are outside `hanzo.yml`'s gate, whose scope is the cloud
client. `tests/conformance/*.json` states one contract rule per file for both paths: the suite
runs them against `conformance/fake.py`, and `uv run python tests/live_conformance.py` runs them
against api.hanzo.ai and prints pass or fail per rule. Release: tag `hanzo-kai-v<version>`, and
`https://pypi.org/pypi/hanzo-kai/json` is the proof, not a green run.

## hanzo-research — evals on the cloud, reads of `/v1/research` and `/v1/benchmark`

Worker placement reads the current fleet activity's history length and server heartbeat time.
A live record must match both. An activity restart can leave older events at higher sequence
numbers. A fleet node takes precedence over the same host's desktop registration. Cloud
authorizes fleet submissions. Personal devices still require `run_jobs`.

`hanzo-research jobs submit --pool dgx,evo,isis,ra` selects a single consenting device from fresh worker heartbeats. Explicit placement requires the requested capacity, backend and model pins. No match leaves the job unsubmitted. Scored runs go through Eval.

`pkg/hanzo-research` (`import hanzo_research`, command `hanzo-research`) is the Python peer
of the Rust crate `hanzo-research` (hanzoai/ml). **A scored run has one producer, the eval
service** (`POST /v1/eval/runs {benchmark, model, arms?, n?, candidate?, hypothesis?, study?}` + optional
`Idempotency-Key` → 202 `{id, status}`; `GET /v1/eval/runs/{id}` → `queued|running|done|partial|failed`,
per-arm counts, Wilson interval, `served` digest, ledger `run`/`receipt`, and the `pair`): `eval.run(...)` / `Research().eval.run` /
`hanzo-research eval run` / the hanzo-mcp `research` tool's `eval` action are thin calls on the
caller's own IAM credential plus a poll loop (no default timeout). No client function takes a
score, an item, an expected answer, a completion or a time (`tests/test_eval.py` pins the
signatures and the exact request body); an arm is a catalog model name, nothing else. The ledger refuses a run, a score or a
receipt from a client (422): `Research.record` files benchmarks, studies and papers only, and
`record_run`, `measure`, `Run.put`, `Provenance.apply`, `Arena.post_claims`, `ExperimentRecordV2.to_run`
and the run in `sync_to_cloud` are deleted. `Research` still covers the reads of
`apps/research` (`benchmarks`, `runs`, `studies`, `papers`, `get_run`, `compare`; `grant`,
`revise` and `retract` of a benchmark, study or paper), `Arena` the reads of `apps/benchmark`,
`provenance.capture()` reads harness commit (and the diff's SHA-256 when dirty), model,
weights SHA-256 (a file, a directory checked against its SHA256SUMS, or a value), host, CPU, GPU,
device, dtype, Python and packages (`Provenance.note()` is its sentence and digest, for an artifact).
Open doors a client no longer reaches but the server may still serve: `POST /v1/benchmark/claims`,
the experiment plane (`/v1/research/experiments`), and kinds with no server-side producer yet
(dataset, training, neural-edit).
Standard library only, Python ≥ 3.10. Tests: `uv run --no-project --with pytest pytest
pkg/hanzo-research` over an in-process fake of both apps (`tests/fake.py`); `-m integration`
reads api.hanzo.ai with no credential. The README's worked example is executed by the
suite, and the docs page (`docs/content/docs/research.mdx`) must show the same code.

What the server does that a client has to know (read in `research.go`, `record.go`,
`claims.go`, and on the wire):
- **Writes are batches**: `{"benchmarks": [...]}`, `{"studies": ...}`, `{"papers": ...}`,
  at most 20,000 (a `{"runs": [...]}` batch is the eval service's, refused to a client); zero is 400 `nothing to record`. Every write lands
  private; only `POST /v1/research/grants` moves visibility and consents.
- **`GET /v1/research/runs?org=X` is a public read only for a caller with NO org.** A
  credentialled caller gets its own org's runs whatever `org` says, so `runs(org=...)`
  sends no credential.
- **The acting org is the server's reading of the token, never `owner`.** A person's home
  is the first of its signed `orgs` (`owner` is the org of the app it signed in through);
  `X-Org-Id` switches only to another org that set names, any org for a SuperAdmin (home
  `admin`); a machine token (no `orgs`, or `type: application`) acts in its `owner` and
  never switches; an `sk-` key acts in the org it was minted in. A switch the server would
  not honour silently files under the home org, so the client refuses it before the
  request. The project is the token's `project` claim, `default` for a key or a token
  naming none; a client asking another is refused, and a write the server answers under
  another project raises.
- **A run id is unique only within a project**, and a listing with no `project` spans the
  org: `get_run` reads the client's project, and `revise`/`retract` refuse a record from
  another project.
- **Typed ops refuse in RFC 7807** (`{"detail", "status", "title", "type"}`); the blob
  route and the gateway answer `{"error"}`. Read `detail` first.
- The leaderboard's claims are org `admin`'s public ones only; `claims` shows every org's
  public ones and the caller's private ones; `history`/`compare` read the arena's attempts
  plane, not research runs; `POST /v1/benchmark/runs` queues a paid run (`confirm=True`).

The Rust crate at hanzoai/ml 7c967bf79 differs from the server in four places, none
patched here: `post_run`/`post_benchmark` send a bare record where the server reads a
batch (400), `post_batch` sends benchmarks inside the runs body (ignored; Python's
`record` posts them first), `Comparison`
reads `differences` where the server writes `config`, and its 8 MiB answer cap refuses the
hanzo org's run listing at about 1,800 runs (1.5 MB at 330 today). Its canonical numbers
are Rust `Display`, not RFC 8785, past 1e21 and below 1e-6 and for `-0.0`
(`tests/vectors/rust.json` pins both).

One verb per operation, the same on `hanzo` (Rust CLI), `hanzo-research` and the hanzo-mcp `research`
tool; there is no twin spelling, and `--json` is accepted on every command (JSON is the only format):

| operation | `hanzo science` (CLI) | hanzo-mcp `research` | `hanzo-research` | answer |
|---|---|---|---|---|
| runs | `runs` | `runs` | `runs` | `{data, total, ...}` |
| studies | `studies` | `studies` | `studies` | a list here, `{data, total}` there |
| one id (run, study or job) | `status ID` | `status id=` | `status ID` | `{kind, id, data}` |
| cloud evidence | `ledger` | `ledger` | `ledger` | `{data, total}` |
| the local write-ahead ledger, filed to the cloud | | | `sync` | |
| machines | `machines` | `machines` | `machines` | `{count, data}` |
| GPU jobs | `jobs`, `jobs cancel ID` | `jobs` (`list`, `cancel`, `submit`) | `jobs` (`list`, `cancel`, `submit`, `dupes`, ...) | `{namespace, count, data}` |
| recurring jobs | | `schedule` | `schedule` (`create`, `list`, `describe`, `trigger`, `pause`, `resume`, `delete`) | |
| managed Science job | `dispatch`, `cancel ID` | `dispatch`, `cancel` | `dispatch`, `cancel ID` | the receipt |
| write | `start study\|run` | `eval` (a scored run) | `eval run` (a scored run), `post` (definitions) | |

`dispatch` is the managed Science job (`POST /v1/research/dispatch`) on every surface; a command queued on a
machine is `jobs submit`. `ledger` is the cloud evidence on every surface; the local write-ahead log is read
with `query --dir` and filed with `sync`. `--limit N` takes the first N records; `jobs` defaults to 20. A word
that is no verb is refused in one line that names the right one (`argparse` errors go through `cli.Parser.error`
and `cli.MEANT`). The reads of `studies`, `benchmarks` and `papers` answer a list here and `{data, total}` in
the CLI and the MCP tool.

Release: version by hand in `pkg/hanzo-research/pyproject.toml` (the package reads it back
from its metadata), tag `hanzo-research-v<version>`, pushed by a person.

## Plan usage — `hanzoai.usage`

`read_usage(headers)` → `Usage(usage, usage_class, paid_by, fallback, served, reason)` from
the `X-Hanzo-*` headers, case-insensitive; an absent header is `None`. `UsageLimitError`
(a `Fault`) with one subclass per AI-router refusal code — `PlanAllowanceUsedError`,
`PaidPlanRequiredError`, `FreePlanCapError`, `ModelCapError`, `UsageCapExceededError`,
`InsufficientBalanceError`, the JS and Go names, plus `window` (the spent session or day). `refusal(reply)` reads only the router's
nested `{"error": {code, ...}}` body (or a controller's `{status: "error", code, msg}`); the money gate's flat body stays `Denied`.
`Client.send` and `Client.response_deserialize` raise it, so every generated operation run
through `hanzoai.Client` does; a bare generated `ApiClient` still raises `ApiException`.

The rest is generated, typed, and needs nothing hand-written: `AiApi.ai_limits` /
`ai_set_limits`, `SyncApi.get_sync` / `get_sync_by_id` / `post_sync` /
`post_sync_by_id_run`, `AiApi.post_decisions`, `AiApi.get_models` (`ModelInfo.var_class`
is the wire's `class`; `pricing.variable`). `/v1/models` ignores `?class=`, so filter
client-side. Headers: the `*_with_http_info` variant's `.headers` into `read_usage`.
`ai.DecisionsChoice.criteria` is an object in cloud's document, so the `[label, ...]` form
the server also takes cannot be sent through the generated client.

**Hand-written root modules ship with the next cloud fanout.** The root version is
cloud's; the fanout's `v8.5.N` tag publishes whatever `pkg/hanzoai` holds at that commit.
Never cut a root version by hand.

**Commit with `LEFTHOOK=0`.** The global hook falls through to `uv run lefthook -h`, which
re-locks `uv.lock` with the local uv and syncs a `.venv` on every checkout and commit.

## hanzo-gen — the Python conformance sketch of the Rust harness

`pkg/hanzo-gen` (`import hanzo_gen`) is a stdlib-only sketch of the harness kernels in
hanzoai/gen, the authoritative Rust crate behind the `hanzo` CLI. Users run `hanzo`
(`hanzo eval`, `hanzo gen`, `hanzo dev`); nothing here runs a model. What is mirrored:
opt-in step, spend, token and wall limits with no default and no ceiling, the repeat-failure note (`budget`), SSE reassembly and the retry judge
(`sse`, `retry`), eval manifests, `graderFiles` and grading with the per-run marker
(`suite`), sealed receipts, sample provenance and trainable, which needs a confined run
(`receipt`), Wilson, exact McNemar with its Newcombe interval (method 10, corrected phi, so 12/0/0/12 has width), comparison refusals and
`inconclusive` comparisons (`stats`), the select/report
split by family (`split`), RecursiveSI vocabulary, seal and analysis (`rsi`), the autopilot
cache key and decontamination (`autopilot`), the checkpoint pin and identity gate
(`identity`). Not mirrored: the turn loop, tool dispatch, the live RSI executor, the WSP
primitive numerics.

The contract is hanzoai/gen `spec/`, vendored byte for byte under
`pkg/hanzo-gen/hanzo_gen/spec/`. `spec/ORIGIN` names the gen commit it came from
(`hanzoai/gen <40 hex>`) and `PINNED_DIGEST` in `hanzo_gen/spec.py` pins it (SHA-256 over
`"<sha256>  <path>\n"` for every file but `DIGEST` and `ORIGIN`, sorted by path);
`tests/test_spec.py` fails when either moves alone, and the `hanzo-gen` step in `hanzo.yml`
runs `check_origin.py`, which fetches `spec/DIGEST` at the ORIGIN commit from
raw.githubusercontent.com and fails unless it equals the vendored digest. To take a new
spec: copy gen's `spec/` over, write the gen commit to `ORIGIN` (a commit that is on
GitHub, or the check cannot read it), set the pin to `spec.digest()`, make the tests pass.
If gen squash-merges, `ORIGIN` moves to the commit on main. Never edit a vendored fixture
here; change it in gen. The validator in `spec.py` mirrors gen's keyword list (`pattern`
only as `^[class]{n}$`, `exclusiveMinimum`, `not`, `allOf`, `if/then/else`); a schema keyword it does not
know raises.

Tests: `cd pkg/hanzo-gen && uv run --no-project --python 3.12 --with pytest pytest -q`.
The package is a uv workspace member and has a CI step, but it is NOT on the PyPI publish
list: `hanzo.yml` `pypi:` is the root plus `pkg/*` minus `pkg/hanzo-gen` (the publish lane
takes shell globs and has no exclusion, so `hanzo-g*` is split), and `tests/test_origin.py`
expands that list and fails unless it equals exactly that set. Taking it off the exclusion
is the owner's call, not a refactor.

`hanzo_wsp.recursive_si` and `hanzo_wsp.autopilot` are older sketches and DIVERGE from
the Rust crate: six arms named `A0_BASE`..`A5_FULL_RECURSIVE` against gen's six named
arms, a different attribution formula, `local-sandbox` allowed as a sandbox, an HMAC
`VerifierSeal` against gen's `AntiTamperSeal`, a 7-tuple `canonical_digest` cache key
against gen's length-prefixed SHA-256, and different decontamination tokenization. They
are not touched; take `hanzo_gen` for anything that must agree with the `hanzo` CLI.
`hanzo_research.testing` has its own `wilson_ci95` and `paired_mcnemar` (fields `lo`/`hi`);
it was not run against the fixtures.

## Key entry points
- `pkg/hanzoai/` — the client (`ApiClient`, `Configuration`, `*Api`) under `cloud/`, plus
  seven hand-written modules beside it (`config`, `mcp`, `protocols`, `session`, `zap`, …).
  `pkg/hanzoai/{api,models}` is GONE from git; if a checkout still shows `resources/` or
  `types/` on disk they are untracked leftovers of that surface, and the wheel excludes them
  — the published 3.2.13 wheel is 2667 files of `hanzoai/cloud/` and those seven modules,
  nothing else.
- `pkg/hanzo/src/hanzo/cli.py` — the `hanzo` CLI command tree.
- `pkg/hanzo-mcp/` — MCP server; tools via `[project.entry-points."hanzo.tools"]`.
- `pkg/hanzo-tools-*/` — one concern each; 30 of the 39 register a `TOOLS` list under the
  `hanzo.tools` entry point (`hanzo-tools-core` is the shared base, and the eight service
  packages withdrawn above register none).
- `pkg/hanzo-{agents,agent,network,memory}/` — agent/compute/memory libraries.
- `pkg/hanzo-kms/` — KMS client. The server is **luxfi/kms** (`kms.hanzo.ai`,
  `kms.lux.cloud`) and its whole surface is `/v1/kms/auth/login` plus
  `/v1/kms/orgs/{org}/secrets[/{path}/{name}]`. `/api/*` is Infisical's and was
  never served — it looked like a decode error rather than a 404 only because old
  builds answered every unmatched path with the console SPA (200 text/html).
  A secret is (org, path, name, env), one value each — no versions. The server
  splits the trailing URL at its LAST slash into (path, name), so escape each
  segment individually. `pkg/hanzo-kms/tests/` pins all of it.

**Rules for agents:** update THIS file with significant discoveries; never write
random summary files; keep the README cross-link block intact.

## Eval receipts

`feat/run-receipt` is superseded by `POST /v1/eval/runs` (the cloud picks the items, grades, and files the run) and must not merge. Clients here read the run; they never post a score.

## `who`, `msg` and `job` (hanzo-mcp)

`who {}` lists who is here and what each works on; `msg {to, body}` sends and `msg {}` reads what waits; `job {}` lists
the work, `{title, goal, touches}` adds, `{id, take: true}` takes, `{id, result | failed | back}` ends. They are clients
of Hanzo Cloud: two streams of `/v1/mq`, and tasks of type `job` at `/v1/flows/engine/activities`. Nothing is kept
locally. What came for a session goes first on the result of its next tool call; a tool never waits for it. The same
as hanzoai/mcp's Rust and TypeScript servers, whose LLM.md says more. `hanzo_mcp/schema/` is a copy of hanzoai/mcp
`schema/`, checked against it in CI; change it there first. `EnhancedFastMCP` declares no output schemas (a result is
its content blocks) and lists `exec` as `shell`.

## Canonical Standards (HIP-1528)

- **Naming:** Plain CS/systems nouns only (`db`, `lease`, `id`, `idempotency`, `redact`, `geo`, `meter`, `drain`, `rpc`, `cluster`, `testutil`). Never invent poetic or thesaurus-Latin identifiers (`locus`, `tenure`, `mint`, `once`, `scrub`, `locate`, `supply`, `plane`, `coord`, `kit`, `seam`, `wire`, `forge`).
- **Endpoints & Transport:** First-party HTTP routes use `/v1/` only (including `/v1/machines`; never `/api/`). Native binary traffic runs over unified Pure-PQ mTLS 1.3 ZAP (`:9999`, `zap://<host>.zt` with no port numbers in config) and ZAP over UDS locally — zero legacy ports (`:9182`, `:2380`, `:9631`, `:19653`).
- **Stack & Coordination:** TypeScript (`.ts`/`.tsx`) with `bun`, Python with `uv`. Coordinate multi-agent work through `hanzo-mcp` (`memory`, `tracker`, `agent`, `think`, `research`).
- **Git Hosting:** Hanzo Factory (`git@git.zt` / `https://factory.hanzo.ai`) is canonical for pushes, PRs, issues, releases, and CI — never push to GitHub. Keep private org references and internal hostnames out of OSS repos.
- **Project Memory:** `LLM.md` is the only tracked memory file; `CLAUDE.md`, `AGENTS.md`, `GEMINI.md`, and `QWEN.md` are gitignored local symlinks to `LLM.md`.
