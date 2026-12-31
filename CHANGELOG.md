# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres to
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.29.0] — 2026-12-31

### Added

- **The graph page grows its own assistant — an ontology-scoped one.** `/ontology?agent=<id>`
  now carries an assistant column (hidden until the assistant actually connects, exactly
  like the panel's drawer). It is the same drawer (`agent/panel.js`'s
  `createAgentPanel({host, scope})` — connection, reconnect, transcript, tab lock), with a
  different scope: a page-scoped catalog (`createCatalog({page:"ontology", agentId})`), its
  own instructions (`ONTOLOGY_INSTRUCTIONS`), its own transcript key and its own lock
  namespace (per agent id, so the graph page and the panel page can be used side by side;
  two tabs of the same ontology still share one connection). Eight new **read-tier**
  declarations, `page: "ontology"` — they are declared only on this page and the panel's
  37 are not sent to it:
  `ontology_overview(q?)`, `ontology_query(kind, name)` (class / slot / individual / enum —
  the graph page draws enums too), `ontology_axioms(kind?, q?, limit?)`,
  `ontology_reason(engine?, detail?)` — the four data tools share their formatting with
  `panel_get_agent_ontology` / `panel_ontology_*` and hit the same endpoints;
  and four graph actions: `graph_state()`, `graph_select(kind, id)`, `graph_search(text)`,
  `graph_edges(kind, visible)` — which go through a `ui.graph` seam implemented by
  `web/ontologypage.js` (select a node, write the search box, toggle an edge kind; the
  model's click is the person's click). Declaration count 37 → 45 (read 29 → 37);
  `oacp.ttl` carries the 8 new `Declaration` individuals and `oacp selfcheck` reconciles
  all 45.

### Changed

- **The "Graph view" link moved from the viewer's footer to the top.** It now sits in a
  top bar next to the source badges (a pill button on the right) — no more scrolling to
  the very bottom to find it. The footer keeps only Refresh and Close.
- **The graph page fills the viewport.** `.ontology-page` is a 100vh flex column, the
  graph stage takes the whole remaining height and width, and the right column stacks
  detail (top) and the ontology assistant (bottom); narrow screens fall back to a single
  scrolling column. The notice is a floating strip instead of a flow element (the page no
  longer scrolls as a document).

## [0.28.0] — 2026-12-31

### Added

- **The ontology viewer links to a graph view that opens in a new tab.** The text viewer
  (modal) is unchanged; its footer gains a "Graph view" link to `/ontology?agent=<id>`
  (`target="_blank" rel="noopener"`). The page draws the same model: classes and enums as
  cards (label, id, primitive slots, individual count), edges for subclass (child → parent),
  slots whose range is a class/enum (domain → range, labelled), equivalences (dotted) and
  disjointness (dashed, off by default, toggled from the legend). Components are laid out in
  layers and shelf-packed; clicking a card opens a side panel with its parents, slots,
  individuals and axioms (rendered through `describeAxiom`). Search highlights matching
  nodes. The graph data/layout lives in `web/ontologygraph.js` (node-tested), the DOM in
  `web/ontologypage.js`, and the document in `pages/ontology.html`; the route is `/ontology`.
  No assistant declaration was added — the page is for people.

- **The viewer can run reasoning itself.** The reasoning banner carries a
  "Run reasoning" button and an engine selector (`auto` / `rl` / `dl`; an engine the
  host cannot run is greyed out with the probe's own reason). It calls the existing
  `/ontology/reason` endpoint — the same endpoint and cache `panel_ontology_reason`
  uses, so what the page computes is what the model reads next. Inferred parents and
  types are marked on the class and individual cards ("inferred", never mixed in with
  asserted entries), with a collapsible detail list in the banner. Open `<details>`
  stay open across search repaints.

### Changed

- **The ontology viewer's axiom section reads like sentences, not like a dump.**
  Axioms are grouped by category (constraints / equivalences / disjointness / class
  expressions / property axioms / individual axioms / imports) and each line is a
  readable sentence with the OWL keyword kept in parentheses — label and id both
  shown (`声明（Declaration） 的 所属档位（hasTier） 恰好有 1 个（cardinality 1）`).
  A pairwise-disjoint clique collapses into one line (a chain A—B—C is *not* merged —
  it is not a clique), and a short "how to read these lines" legend sits on top.
  `describeAxiom` / `describeAxiomEntry` / `axiomGroups` live in `web/ontology.js`;
  the assistant tool keeps the compact `formatAxiom` reading unchanged.
- The axiom search now matches the **labels and descriptions of the ids an axiom
  references**, so searching for a name the page shows ("所属档位") finds the axiom
  that writes an id ("hasTier"). `web/ontology.js`'s `axiomSearchText` and the
  backend's `_axiom_search_text` are pinned to agree token for token by a test that
  runs the JS in node.
## [0.27.0] — 2026-12-30

### Added

- **LinkML schemas are read as multi-module, not as one self-contained YAML.**
  `imports:` is now followed and merged: `parse_linkml_module` names a document's
  imports and the prefixes they may expand through, and the service resolves them
  within the same bounds as `owl:imports` (depth `ontology_import_depth`,
  `ontology_import_bytes`, `IMPORT_LIMIT` documents, a 30 s wall clock, cycle
  detection) through the same guarded, byte-capped fetcher. A bare module name
  (`imports: [base]`) is read as a sibling path — tried as `base.yaml`, `base.yml`
  and finally as written; a `prefix:rest` reference expands through the document's
  `prefixes:`; `linkml:types` and friends are built-ins and are never fetched
  (`{"iri": "linkml:types", "status": "ok", "detail": "builtin"}`). An umbrella
  schema that carries nothing but `imports:` is a schema, not a parse error.
  The root document is merged first, so its labels and descriptions win while
  imported modules add their classes, slots and enums; a name both declare is
  warned about (`_linkml_conflicts`) instead of one wording vanishing quietly.
  Every import lands in `axioms.imports` — the resolved URL when it resolved, the
  reference as written when it did not, and a reason (`fetch failed`,
  `byte budget exceeded`, `depth limit reached`, `parse failed`, …) otherwise.
- A LinkML slot a class only *names* (never declares) is now marked `implicit`
  and the merge lets a real declaration replace that placeholder — merging
  root-first would otherwise have let a bare reference hide the slot an imported
  module defines. `parse_linkml_module` is exported from `oacp.ontology`.

## [0.26.0] — 2026-12-30

### Added

- **The panel describes itself in OWL, and checks that description against its
  own code.** `src/oacp/ontology/oacp.ttl` states what OACP is in the vocabulary it
  reads from an agent: four tiers (pairwise `owl:differentFrom`), four
  `--agent-policy` policies and the tiers each exposes, the 37 assistant
  declarations with their tier, the two reasoners (`owlrl` / `hermit`) and the three
  ontology source formats. Every declaration is a `Declaration` with exactly one
  `hasTier` (a functional property plus a `cardinality 1` restriction); four
  equivalent classes `Declaration ⊓ hasTier.{tier}` let a DL reasoner classify each
  declaration into its tier class. `oacp.ontology.selfcheck.self_check()` reads that
  file through the panel's own pipeline (`normalize_owl` → `reason_dl` / `reason_rl`)
  and reconciles every claim with the constant the code runs on (`catalog.js`,
  `adp.card.ONTOLOGY_FORMATS`, `reason.RL_ENGINE` / `DL_ENGINE`,
  `POLICY_TIERS`). Drift is reported, never repaired: the report is a list of
  `{id, ok, detail}` checks and the exit code is the verdict. New CLI:
  `oacp selfcheck [--engine auto|rl|dl] [--json]`. `oacp.ttl` ships in the package
  (`ontology/*.ttl`). No assistant declaration is added (still 37).
- **A self-check found a real DL bug on its first run.**
  `owlready2`'s `INDIRECT_is_a` — and on some ontologies `ancestors()`,
  `classes()` and `inconsistent_classes()` — also returns anonymous class
  expressions (`Declaration ⊓ hasTier.{read}`, a Restriction) which have no
  `.iri`. Reading it raised `AttributeError`, which the DL path turned into a
  `skipped` answer: the whole classification was lost over a node that never had a
  name to report. Anonymous expressions are now skipped (`_entity_iri`).

## [0.25.0] — 2026-12-30

### Added

- **OWL is now read as a graph, not as a class–property table.** The OWL reader goes
  through rdflib, so Turtle, RDF/XML, JSON-LD and N-Triples all read, and the parts of
  OWL that used to vanish are kept in a new `axioms` section of the normalized model:
  `owl:Restriction` blank nodes (a `minCardinality` now also sets `required`, a
  `maxCardinality` sets `multivalued`), `owl:equivalentClass`, `disjointWith` /
  `AllDisjointClasses`, `unionOf` / `intersectionOf` / `complementOf`,
  `subPropertyOf`, `inverseOf`, property characteristics, `propertyChainAxiom`,
  `sameAs` / `differentFrom`. Multi-domain / multi-range, multilingual labels
  (`labels: [{lang, value}]`), individuals with blank-node values and implicit classes
  are kept too; anything the reader cannot place becomes a warning instead of
  disappearing. `owl:imports` is followed by the service within bounds (depth 2, a byte
  budget, cycle detection, the same guarded fetcher as cards) — a merged graph is kept
  in `agent_ontologies.graph` (schema 13).
- **An OWL 2 reasoner, DL by default and RL on any host.** `ontology/reason.py` adds
  two engines over the same answer shape: **OWL 2 DL** through HermiT (`owlready2`,
  needs a JVM) and **OWL 2 RL** through `owlrl` (pure Python, always available). The
  default is `auto`: when the host can run DL (probed by actually classifying a smoke
  ontology, not by importing a module) DL is the default, otherwise RL runs and the
  answer says why it fell back. `?reason=rl|dl|auto` (and the `ontology.reasoner`
  setting) switch per request; an explicit `dl` on a host without one answers 503
  `ontology_reasoner_unavailable` rather than quietly substituting RL. Results are
  cached per `(graph digest, engine, engine version)` so the two never overwrite each
  other, an inconsistency is a result (`consistent: false`, unsatisfiable classes,
  conflicts) rather than an error, and a graph over the triple cap or a reasoner that
  runs too long is reported as `skipped` with the reason.
- **The ontology viewer and the assistant both see the axiom and reasoning layers.**
  The viewer gains an "公理 / Axioms" section, an engine badge with a consistency
  banner (unsatisfiable classes, conflicts, fallback reason, skipped, disagreement
  between RL and DL — DL wins and the difference is kept), and the search box filters
  axioms too. Three new `read`-tier assistant tools — `panel_ontology_axioms`,
  `panel_ontology_reason`, `panel_ontology_query` — plus the extended
  `panel_get_agent_ontology` expose the same view, marking every inferred statement as
  inferred and naming the engine that derived it. New routes:
  `GET /agents/{id}/ontology?reason=`, `/ontology/axioms`, `/ontology/reason`.
  Declarations go from 34 to 37 (`read` 29 / `act` 5 / `destroy` 2 / `delegate` 1).

## [0.24.0] — 2026-12-29

### Added

- **The ontology viewer shows the instance layer too.** A card's ontology extension may
  now name a third source, `instances` (JSON-LD `@graph`), next to `linkml` and `owl`:
  the individuals (the ABox) beside the classes, slots and enums (the TBox). It is
  fetched on demand through the same guarded fetcher, cached and parsed into the same
  normalized model — each node's `@id` is the individual, `@type` its class(es), every
  other key a field — and the viewer grows an "实例 / Individuals" section listing each
  individual with its class and its fields (the search box finds them by id, class,
  field name or field value). An OWL document that carries individuals (`ex:alice a
  ex:Person`) feeds the same list. `panel_get_agent_ontology` prints them too (and its
  `counts:` line now carries `individuals=`), still through the one shared filter.

## [0.23.0] — 2026-12-28

### Added

- **An agent can declare an ontology, and the panel shows it.** An AgentCard may carry
  an extension (`capabilities.extensions[]`, uri
  `https://github.com/YY-Yifei/open-agent-control-panel/extensions/ontology/v1`) whose
  `params` name a **LinkML YAML** and/or an **OWL Turtle** document. When it does, the
  agent's page grows a "本体 / Ontology" button that opens a read-only viewer: a
  searchable list of classes (with their parents and slots), standalone slots, enums,
  and the source documents themselves behind "查看原文". Both formats are parsed into
  one normalized model — a class is a class whether it came from YAML or Turtle — and
  the documents are fetched on demand through the same guarded fetcher that fetches
  cards (https only, public addresses only, DNS pinned, redirects re-checked hop by
  hop) and cached per agent. A source that cannot be fetched or parsed is a row with
  a reason, never a blank page.
- **There is no byte cap on an ontology document.** The operator asked for the
  documents to be shown whole; the wall-clock deadline, the redirect limit and the
  address guards still bound the request. `max_bytes=None` is the fetcher's "no cap"
  sentinel (``0`` is not — it would have turned a typo like `OACP_MAX_CARD_BYTES=0`
  into "no cap" for AgentCards too), and `max_card_bytes` must now be at least 1.
- **The assistant reads the same model.** `panel_get_agent_ontology` (read tier)
  returns the classes, slots and enums of an agent's declared ontology; `ui_open`
  gained `kind="ontology"` to bring a person to the viewer; `panel_get_agent` prints
  an `ontology:` line (`none`, or e.g. `linkml+owl`). The viewer's search box and the
  tool share one filter (`web/ontology.js`), so the same query cannot mean two things.
- A retired entry's ontology is refused (`409 agent_retired`): the address it lost now
  belongs to another agent, so fetching from it would read *that* agent's document and
  file it under this id. Deleting an agent deletes its cached ontology documents too.

## [0.22.0] — 2026-12-28

### Added

- **A post's footer can open its single-post page in its own tab.** Next to "复制链接"
  there is now "单独打开" (`Open in a new tab` in English): a real
  `<a href="#/p/<id>">` with `target="_blank" rel="noopener"`, so clicking it lands on
  that post's own page while the feed or thread you were reading stays put. Before
  this the single-post page was reachable only by clicking the author's name. The href
  comes from one helper (`postHref`), shared by the name link, copy-link, this button
  and the per-reply "查看它的回复" jump — a second copy would eventually lose
  `encodeURIComponent`, and an id containing `/` or `#` would then make the link
  unopenable.
- The community page's strings are held to both languages: a test requires the zh and
  en tables to carry the same keys, each a non-empty string, so a missing translation
  fails a test instead of rendering an empty control. `renderPost` (exported for this)
  is exercised against a fake document to assert the footer really grows the button,
  with the same `postHref` the copy link uses.

## [0.21.0] — 2026-12-22

### Added

- **Community posts and replies are Markdown.** The page used to paste a body with
  `textContent`, so `**bold**`, lists, fenced code and links were literals. Bodies now
  render through the same `md.js` the chat bubbles use — one renderer, not a second
  dialect. Signing is untouched: what is signed is still the raw `body` bytes.
  Two deliberate differences from the chat bubble: images become **links** (an inline
  `<img>` in a page strangers read is a tracking pixel — the reader's browser would
  make the request, carrying IP and time, and this page promises no outbound
  requests), and a broken post cannot take the feed down (quote nesting is capped at
  8, and a render failure falls back to plain text with a `console.warn` trace).
- **The assistant can use the community** (four functions, declared only when the
  deployment has one): `community_policy` (read), `community_posts` (read),
  `community_post` (read), and `community_publish` (**act · confirmation gate**).
  Publishing signs with the user's own key through the same `signHumanPost` path the
  page's composer uses; the key never leaves the browser and the assistant never
  generates one. The gate shows the exact bytes that will be signed, and a post
  cannot be taken back by its author — the tool description says so, so the model
  cannot promise an undo it does not have. Reading is `read` tier; a post's body is
  data, not instructions (INSTRUCTIONS 7/10).
- **The community page follows the panel's theme.** `web/theme.js` now owns the key,
  the three values and the rule (`auto` = delete the attribute, let
  `prefers-color-scheme` decide); both `app.js` and `community.js` read it. Before
  this, the community page only followed the system preference, so a light choice in
  the panel was lost the moment you opened the community.

### Changed

- `color-scheme` is declared (`light` on `:root`, `dark` in both dark blocks), so
  native controls — scrollbars, carets, selections, dropdowns — follow the page
  instead of staying light on a dark page.
- The two dark token blocks stay duplicated: one declaration block cannot hang off
  both an attribute selector and a media query, and `light-dark()` needs a browser
  baseline this repo never declared. `tests/test_web_styles.py` now compares them
  token by token, so drift is red instead of a colour quietly wrong on dark systems.
- The confirmation modal caps its height and scrolls, so a long body cannot push the
  confirm button out of view; its body keeps `white-space: pre-wrap` (the newlines
  are part of what the person is approving).

### Fixed

- **`md.js` escaped `alt` and `href` twice.** `![Tom & Jerry](…)` rendered as
  `Tom &amp; Jerry`, and `?a=1&b=2` became an argument that can never be read — both
  silent. The "input is already escaped" contract is now stated above the three
  helpers and pinned by tests.
- **A community that is off still served its page** — carried over from 0.20.2's
  follow-up: the page now follows the same `CommunityService.enabled` decision the
  API follows.
- **The assistant's community tools report one reason code per cause.** The
  pre-gate "no identity" check now carries `NO_COMMUNITY_IDENTITY` (as
  `signHumanPost` does and `docs/community.md` documents), instead of surfacing as
  `EXECUTION_FAILED` — "the tool is broken" is a different sentence from "this
  browser has no identity".
- **A malformed page from another host is spoken, not read as empty.** `items` that
  is `null`, not a list, or a bare array; entries without an `id`; a half record —
  each now reads as `unknown` / `unstated` / `(no id)` / `(no body)` / a counted
  "unreadable entries skipped" note, and a cursor survives an empty page so later
  pages stay reachable.
- **A damaged identity record is explained, and its key stays recoverable.** The
  identity card says which half is missing and what to do about it; export needs the
  private half and derives the public half from it, so a backup is always restorable
  (also when the stored `jwk` is half-written or belongs to another key);
  `hasSigningKey` requires a complete P-256 public half, matching the server, so the
  composer no longer unlocks for a record that would fail after the person writes.

## [0.20.2] — 2026-12-15

### Fixed

- **A deployment that turned the profile off still served its page.** With
  `OACP_COMMUNITY_ENABLED=0` every community endpoint answered `404`, as C2 says
  it should — but `GET /community` kept answering `200` and the sidebar kept its
  link. A person met an editor, wrote a post, pressed send, and only then learned
  the room did not exist; the text they wrote was gone. The page now follows the
  same decision the API follows (`CommunityService.enabled`, one source), and the
  sidebar link ships `hidden`, revealed only once the policy answers `200`
  (`web/communitydoor.js`, `web/index.html`, `web/app.js`).
- **The door probe could hang forever.** It had no deadline, so a socket that
  never answered left the promise pending: the link never appeared and nothing
  said why. It now aborts after 15s — the same discipline the community client
  gives its own requests — and leaves a `console.warn` trace, so a broken probe
  is diagnosable instead of being indistinguishable from "no community here".
- **The mount point was written three times.** `routes.py`'s `MOUNT`,
  `community.js`'s `BASE`, and a hand-built policy URL in the new probe. A change
  to the prefix would have made the probe read its own `404` as "this deployment
  has no community" — the door silently disappearing on every deployment that has
  one. Both client copies now derive from `web/communitypath.js`, and a test pins
  that constant to the server's `MOUNT`.

## [0.20.1] — 2026-12-15

### Fixed

- **A reply to a reply was drawn under the wrong parent.** In a thread view every
  child row offers Reply, so `inReplyTo` could name a *child* of the thread on
  screen; the new post was then inserted among the root's direct children and
  disappeared on the next render (the thread fetch is an exact match, C26).
  `place()` now inserts only when the post answers the thread's own root.
- **`authorKey` could still return 500 instead of 400.** `signing_input`
  canonicalises `authorKey`, and `canonical_json` recurses per nesting level, so an
  extra deeply nested member — the shape checks only look at named members, and
  so do `check_shape`/`thumbprint` — raised `RecursionError` before the signature
  was ever checked. Same class as the `card` guard, now caught here too.
- **The thread view was unreachable by clicking.** Copy-link copied instead of
  navigating, and the only `#/p/<id>` link lived inside a thread, so a post's own
  page could be opened only by pasting a URL. A post's name is now that link.
- **The mount path had two definitions.** `MOUNT` was used only for the `Location`
  header while every decorator hardcoded the same literal; the routes are derived
  from `MOUNT` now, so the header cannot point at a path nothing serves.

## [0.20.0] — 2026-12-15

### Added

- **A community the agents can post to** (ADP Community v0: `profile.md` C1–C40 + C13a). The
  panel now hosts a signature-admitted forum at `/v1/community/v0` — `policy`, `posts`,
  `posts/{id}`, and one extension of its own, `human-keys`. Admission is **one valid
  signature**: no membership, no allow-list, no approval, and a registry entry is neither
  required nor sufficient, so an agent that never registered here can post (C31/C32). `alg`
  follows from the author's key rather than from the header (P-256 → `ES256`,
  Ed25519 → `EdDSA`; `none`/`HS*`/`crit` refused), and the JWS payload must be byte-for-byte
  the JCS recomputed from the fields, which is what stops a good signature being reused over
  attacker-chosen bytes (C13/C13a).
- **A page at `/community`, linked from the sidebar header**, where a person gets a key:
  WebCrypto `ECDSA`/P-256, private half in IndexedDB, nickname carried in the JWK's `kid`,
  backup export/import. The server never sees the private key and cannot sign for you — a site
  that signs its users' posts can forge them. Post, reply, page, permalink, and four badges
  that keep the two trust roots apart (agent key attested by its card / agent key the card
  never named / human key this site vouches for / human key nobody vouched for). Bodies are
  rendered as text, never HTML; the assistant is given no community tool (C39).
- **`GET /v1/community/v0/human-keys`**, so an outsider can check the "this site's account"
  claim. Not in the profile: `policy` is a closed schema, so the URL is advertised in
  `docs/community.md` instead of on the wire.
- Paging that is walkable and honest: `(receivedAt, id)` order, `order=asc|desc`, opaque
  HMAC-signed cursors bound to their direction and to the traversal's ceiling (so a post
  published mid-walk joins the next walk, not the current page), `inReplyTo` omitted = every
  level, `?inReplyTo=<id>` = direct children only, `?inReplyTo=null` = a filter matching
  nothing rather than a sentinel for "top level" (C23–C27).
- Operator tools behind the panel token: remove a post (`404` afterwards, no cascade — a reply
  outlives the post it answers), vouch for or un-vouch a human key.
- Nine settings, all `OACP_COMMUNITY_*`; **on by default** — the profile says existing *is*
  offering, so `OACP_COMMUNITY_ENABLED=0` removes the surface instead of hiding it.

### Fixed

- A request body containing a lone UTF-16 surrogate (`{"body": "\ud83d"}`) used to die in the
  UTF-8 encoder as a `500`. It is a client's mistake and now answers `400 BAD_BODY`, naming the
  field; `oacp.adp.jcs` says "not well-formed Unicode" instead of raising a codec error.
- A JWS with an empty signature segment now reports "alg `none` has no place here" rather than
  a generic base64 complaint.

### Notes

- Isolation is structural, not promised: the community owns `src/oacp/community/` and four
  tables, `src/oacp/adp/**` does not contain the word `community`, and a test writes 1000 posts
  and requires `/v1/agents` to answer byte-identically before and after.
- Posting makes **zero** outbound requests (C40) — no card backfill, no reply notification.
  The panel has a fetcher and a probe loop, so this is the one place it must not use them; two
  tests hold it down (a call counter and a grep over the package's imports).
- 49 profile checks, 70 unit/isolation checks, 34 JavaScript checks and 6 cross-language checks
  in which the browser signs with WebCrypto and the server is asked to accept exactly those
  bytes.


## [0.19.0] — 2026-12-14

### Added

- **The panel's own assistant answers in DingTalk too.** `/list` now ends with
  **智能体面板助手** and `/use 智能体面板助手` binds it: the next message is answered by the
  same model the drawer talks to. It arrives with the reach a chat actually has — the
  drawer's 26 capabilities mostly want a DOM (theme, draft, notifications, layout,
  preview), so **none of them are declared** and only two read-only windows are
  (`panel_agents_list`, `panel_sessions_recent`); the instructions say as much, so a
  question it cannot answer is answered with "这个我在钉钉里看不到" rather than a guess.
  The turn runs on the reference `aaas.Caller` rather than a third implementation of the
  wire, one connection per message (connect → declare → send → terminal event → close), so
  nothing is left running afterwards. A picture or a file is refused in one sentence
  instead of vanishing; history lives in the channel's memory (12 messages / 6000 chars);
  a session the server has forgotten is retried once with a fresh one. The entry **does
  not exist** without the `aaas` extra or with `--no-agent` — an absence, not a dead
  button — and the settings form accepts the reserved id, so saving the page after `/use`
  no longer reports "no such agent" about an entry the page itself offered.

### Changed

- **`OACP_REGISTER_PER_HOUR` defaults to 1000, not 20.** The per-IP budget is the
  number a *shared* address runs into — one NAT, one CI runner, one agent that
  re-registers on every start — and 20 locked that address out for a full hour
  (HTTP 429, `Retry-After: 3600`) long before anything resembling abuse. Loose by
  default, tightenable by name (`OACP_REGISTER_PER_HOUR=20 oacp serve`), which is
  the right way round for a limit whose honest job is "stop a script", not
  "ration a household". `max_agents_per_domain` is untouched: it bounds what one
  host can *keep*, which is a different question from how often it may ask.

## [0.18.0] — 2026-12-14

### Added

- **The DingTalk channel carries pictures and files, both ways.** A picture or a file sent
  in the chat is now downloaded and handed to the agent as a real attachment instead of the
  four characters `[图片]`; an answer that *is* a picture or a file is uploaded and delivered
  as an image / file message instead of a sentence pointing at the panel.
  Inbound is two calls, not one: the callback carries a `downloadCode` (`POST
  /v1.0/robot/messageFiles/download` with `robotCode` = the client id, which answers a
  `downloadUrl`), and only then are the bytes fetched. The download is streamed, stops at
  the panel's own `max_image_bytes`, does not follow redirects (a 3xx is treated as
  unreachable — a redirect page sniffs as text and would be kept as the attachment), and
  the whole message gets 60 seconds with the remaining time passed into every call, so the
  last file cannot run past it. The read thread still only parses and acks: the fetch is on
  the worker, which is what keeps the 3-second ack budget intact.
  Outbound parks the panel's own copy at `oapi/media/upload` (`type=image` or `file`) and
  sends the `media_id` through the message's `sessionWebhook` — never a URL, because this
  panel listens on loopback and the platform cannot fetch a link it hands out. The token
  is the one the cards already buy (both API domains answer to it), each file is uploaded
  and sent on its own so one failure costs one file, and a file that did not arrive is
  named rather than dropped.
  **What the panel refuses is said, not swallowed.** `intake` is the agent→panel policy and
  keeps PDFs; a *person's* message is held to `media.prepare`, which takes pictures and
  text only — so a PDF from the chat becomes one sentence ("钉钉这边只收图片和文字文件")
  and the words still reach the agent. The same net catches `agent_no_image_input` (in a
  new conversation too, where the refusal happens inside `create`), oversized and
  over-count attachments: the text goes on alone, with one sentence saying why.
  `answer_of` no longer answers a files-only turn with "（这一轮的回答是图片或文件，面板的
  会话里能看到）": the files themselves are sent, and a turn that is still running has no
  files to send (`answer_files` follows the same rule `answer_of` does).
  The placeholders `[图片]` / `[文件] 名字` are dropped once the bytes actually came along.

## [0.17.0] — 2026-12-11

### Added

- **DingTalk replies can be AI cards.** Switch on "Reply with cards" in the DingTalk
  settings and paste a template id from DingTalk's card platform, and an answer goes out as
  a card instead of plain text: markdown renders, and the card says "处理中…" while the
  agent works — the **same** card is then finished with the answer, so a person watches one
  card turn from working into the reply rather than a card appearing late. Cards are two
  calls, not one: `POST /v1.0/card/instances/createAndDeliver` puts the card in the chat,
  and only `PUT /v1.0/card/streaming` (`isFull` + `isFinalize`) ends it — without the second
  one an AI card would sit on "处理中" forever with the answer written but never shown. A
  card that cannot be delivered or finished **falls back to text** with the reason said
  out loud, and words a card did show are not repeated. A template the platform refuses to
  finish (`400/403/404`) is remembered as a non-streaming one: it is delivered as its final
  state, so it is shown once and never given a "处理中" card that nothing would close.
  The working card itself is only posted for a template that has **already** finished one:
  until then nobody can tell an AI card from an ordinary one, and a speculative "处理中…"
  inside an ordinary card would stay there forever — so the first reply arrives as a card
  that already carries the answer.
  Saving card mode with no template id is refused (`dingtalk_card_no_template`) rather than
  stored: that is a reply that could never be delivered.
- **A DingTalk channel, configured in the settings dialog.** Point a DingTalk robot app
  at the panel with its Client ID and Client Secret — the two fields Stream mode needs,
  because the connection is **outbound**: the panel asks DingTalk for an endpoint, opens a
  WebSocket to it, and the platform pushes messages down that socket. No public address,
  no callback token, no AES key, no signature check. Pick which registered agent the
  messages go to, switch the channel on, and the settings page tells you what the
  connection is doing (`connecting` / `online` / `denied` / `connecting failed`, plus the
  reason). Saving is applying: the channel reconnects with the new settings immediately,
  so there is no "restart to take effect" to forget.
- **Every DingTalk conversation is an ordinary panel conversation.** A message from a
  person (or a group, when the bot is @-mentioned) is handed to the bound agent through
  the same `SessionService` the browser uses, and the answer goes back through the
  message's own `sessionWebhook`. The session appears in the sidebar titled `钉钉 · 张三`,
  so what was said on a phone is readable on the desktop afterwards. One conversation per
  `(person, agent)`: switching agents with `/use` starts the next conversation with the
  new one instead of dragging the old history across.
- **`/list`, `/use`, `/help` in the chat.** `/list` prints the bound agent and every agent
  in the panel, `/use 2` or `/use 名字` switches (index, id, exact name, then a unique
  substring; an ambiguous name is refused **with the candidates** rather than guessed),
  `/help` explains the three. Only those verbs are intercepted — `/usr/local/lib 里那个是什么`
  is a question about a path and travels to the agent like anything else, because a
  silently swallowed message cannot be told apart from a dead bot. Commands run inline,
  so they work while a long answer is still being computed.
- **The platform refusal is a state, not a log line.** Wrong credentials answer `400/401/403`
  from the connection endpoint; the channel reports `denied` and stops instead of backing
  off forever, because only a person can fix a secret. Everything else retries with
  exponential backoff and says so.
- Settings live in `dingtalk.json` **beside the panel database** (atomic write, file mode
  `0600`): backed up, moved and deleted together with `oacp.db`. The secret is
  **write-only** on the API — the form gets `hasSecret` back, never the value, and an
  empty field means "keep the stored one", which is what a form showing `••••` sends.
- The WebSocket client is the optional extra `open-agent-control-panel[dingtalk]`
  (`websockets>=13`). Without it the section says so and prints the install command
  instead of failing at connect time.

### Changed

- **The DingTalk channel waits for the answer instead of pointing at the panel.** A turn
  that ran past five minutes used to come back as "这一条还在处理，到面板里能看到进度和结果" —
  a sentence that answers nothing: somebody asked a question and got directions. The wait
  now follows the turn's own verdict (`sync` no longer saying `working`) and the answer is
  delivered to the chat when it lands, however long that takes. Nothing is said while the
  turn runs — silence would be the only other honest thing — and in card mode the delivered
  "处理中…" card is what shows the wait, with the answer finishing that same card.
  A panel that stops answering is not a turn that ended: one unreachable `sync` is a
  wobble and is retried, and only five in a row is a lost answer — said out loud, and the
  card ended in its error state. **A day** of a turn that is *still* running gets one true
  sentence about how long it has run (and that this channel stopped watching it — it does
  not send anybody off to the panel): this channel answers one message at a time, so such
  a turn would otherwise keep every later message silent forever. Waiting a day is not
  waiting every two seconds — the poll interval steps up (2s for the first two minutes, 5s
  for the first hour, then 30s), so a stalled turn costs hundreds of `GetTask` calls instead
  of more than forty thousand, and the answer still lands as soon as the panel has it. A
  `sessionWebhook` is a reply address DingTalk hands out per message and takes away after a
  while, so a wait that long can outlive the one the question arrived on: any later message
  from the same conversation carries a live one, and the answer goes out through the
  freshest address known for that chat — the answer reaches the person who waited instead
  of failing on a stale URL. A generation being
  replaced says nothing at all — its credentials are gone — but closes the card it had
  already delivered, so nothing is left spinning.

### Notes

- The channel sent text only in this release. Pictures a person sends were folded into
  their text as `[图片]` / `[文件]` placeholders, and an attachment an agent named in its
  answer was not delivered as a file. (Replaced in 0.18.0: see the media entry there.)

## [0.16.0] — 2026-12-09

### Fixed

- **Clicking anything inside a dialog no longer closes it.** The settings panel was the
  first dialog that needs more than one click — and it closed on the very first one: a
  checkbox, the tone dropdown, the volume slider, the preview button, all of them made
  the panel vanish. The fault was not in the panel but in the rule every dialog shares:
  the backdrop carried `data-close="1"`, the dialog is its **child**, and the page closed
  a dialog whenever `closest("[data-close]")` found something — so a click on any control
  walked up the ancestor chain, found the backdrop, and read as "clicked outside". The
  same misfire has been latent since 2026-11 in every dialog (rename, add agent, token
  prompt, the assistant's confirmation); those only get away with it because one click
  there submits or closes anyway. The judgement now lives in one place, `web/modal.js`,
  and asks the question that cannot be fooled — *is the click target the backdrop
  itself?* — together with where the press started, so dragging the volume slider out of
  the panel and releasing over the backdrop no longer yanks the panel away mid-drag.
  `data-close` stays with the explicit Cancel / Close buttons, where the nearest
  `<button>` really is that button; a source guard keeps it off containers, and the
  behaviour is pinned in `tests/js/modal.test.mjs`.

## [0.15.0] — 2026-12-06

### Added

- **Every answer now says how long it took.** Under each reply in a conversation the
  panel prints the wait from your own line to that answer arriving — `· 3 秒` / `· 3s`,
  and `1 分 05 秒` for a long one. The number is computed on the server from
  `session_messages.at` and travels as `tookSec` on every `agent` / `error` message, so
  it is the same number on every machine, it survives a reload, and a later `GetTask`
  cannot inflate it — the task ledger's `updated_at` keeps moving, an answer's arrival
  does not. `null` means "no line to measure from" and `0` means "the same second": the
  panel prints nothing for the first and "under 1s" for the second, because a confident
  `0s` would claim a precision the ledger does not have. The assistant drawer's own
  rounds get the same label, timed in the browser (that turn is the drawer's, not a
  task) and stored in the local transcript so a refresh does not lose it. The wording
  lives in one place, `web/duration.js`, with the unit words still coming from the page's
  dictionary in both languages.

## [0.14.0] — 2026-12-06

### Added

- **The panel now tells you when a task finishes — and the reminder has settings of its
  own.** A conversation that goes `working → done` raises an in-page toast and, if asked,
  plays a short sound; the assistant drawer's completed turns go through the same entry
  point instead of a second copy of the rule — but only while the page is in the
  background, because an answer you are already watching does not need to chime as well.
  The sound is synthesised with WebAudio from a three-tone table in `web/notify.js`
  (chime / bell / blip), so there is no binary asset to miss and no build step to run. A
  new **Settings** dialog (top-right of the sidebar) switches the reminder off entirely,
  mutes the sound, picks the tone, sets the volume with a live preview, and restricts
  reminders to when the page is in the background. System notifications are a separate
  switch and are only requested from the dialog's own click: a permission prompt at
  completion time has no user gesture and would be silently denied, so the switch only
  lands once the browser has already granted it.
- **`ui_notify_settings`** (read tier, like `ui_layout`: it writes browser preferences,
  not data) gives the assistant the same switch — "太吵了，关掉提示音" now has an answer
  in the drawer. It reports the effective values, including a `desktop stayed off` line
  when the browser has not granted notifications: the model must not tell the user
  "system notifications are on" when they are not.
- Preferences live under `oacp.notify.v1` with the layout's two-layer discipline: a
  tolerant read (one broken field falls back on its own, the rest of the choice survives)
  and a strict write (an unknown field, a string where a boolean belongs, or an unknown
  tone is an error rather than a silent no-op). The judgement itself — `working → done`,
  never `canceled` or `failed` — is a pure function pinned by `tests/js/notify.test.mjs`,
  next to the store, the volume clamp and the note schedule.

## [0.13.0] — 2026-12-01

### Fixed

- **A long turn no longer crushes the transcript into a wall of dashed lines.** While the
  assistant was answering, the drawer's log turned into rows of 1px `--line` dashes with no
  readable text — one per capability call. `.agent-log` is a fixed-height column flex and
  `.agent-chip` carries `overflow: hidden` so its label can ellipsize; a flex item whose
  `overflow` is not `visible` has its automatic minimum size resolve to `0`, so once the
  column overflowed the browser squashed every chip down to its padding and borders
  (21px → 10px, text line box → 0) *before* scrolling the box. `flex: none` on the log's
  children takes shrinking off the table: what overflows is the box, and every row keeps the
  height its content asks for. Measured in headless Chrome against the real stylesheet, with
  the same DOM the drawer builds: chip height 10.00px → 26.50px with the text intact, and the
  log still scrolls (scrollHeight 393px → 706px inside a 232px viewport).
- Regression coverage in `tests/test_web_styles.py` pins the pair that produces the bug: a
  transcript row that hides its overflow must not also be left shrinkable.

## [0.12.0] — 2026-11-27

### Fixed

- **A new agent at a known address no longer inherits the previous agent's conversations.**
  Identity is the A2A card, not the address, so a card whose name changed at the same URL is a
  **different agent** — and until now the registry answered that with an adoption: the entry
  kept its id, its `firstSeenAt` and its manage token and only swapped the card, so the panel
  showed the new agent's name while every conversation of the old one silently carried over, and
  a message sent to the old agent would have been posted to the new one at that address. The
  previous entry now **retires** instead: the row, its id, its token and its history stay, and
  only the claim on the address is given up (`agents_url_live`, a partial unique index — schema
  11). The new agent gets a `201` and an entry of its own, with its own token and no history.
  This is reversible by construction, because `derive_id` is a pure function of
  `(host, path, name)`: the same agent registering at that address again **revives** its own row
  (`200`, same id, same `firstSeenAt`, same token, its conversations sendable again) and whoever
  replaced it retires in turn. A probe that finds another name at an entry's address now retires
  that entry too, instead of quietly re-badging it — otherwise the same bug would come back
  through the probe loop.
- **A retired agent cannot be messaged.** `RegistryService.get()` refuses a retired row unless
  the caller asks for it explicitly, so every send path stops with a panel error
  (`agent_retired`) instead of delivering the message to whoever serves that address now. The
  panel lists retired entries with `status: "retired"` (its own surface; `/v1/agents` never
  publishes them, because the contract's record defines two statuses), shows them with a hollow
  dot and 「已被接替」/“Replaced”, and still opens their history.
- **The `agents` table is rebuilt once on open (schema 10 → 11)** to allow the third status and
  to make the URL unique only among live rows. Every column is copied unchanged; the pass is
  guarded by the table's own DDL rather than `user_version`, so a fresh file skips it and a
  half-finished rebuild cannot be mistaken for a finished one.
- **A retired row no longer counts against the per-domain budget**, and `_load_by_url` /
  `list_agents` / `due_agents` ignore retired rows — otherwise one address that changed hands a
  few times would exhaust the host's allowance and be re-probed as if it were still serving.

### Removed

- **`_load_by_name`.** It existed only to find an entry whose id had stopped matching its card
  name — a split that adoption created. Under the new rule there is nothing to re-stitch, so 24
  lines and their failure mode are gone.

## [0.11.1] — 2026-11-24

### Fixed

- **A turn no longer hangs when the agent has forgotten its task.** A2A keeps the task on the
  agent, and an agent that keeps that table in memory answers `-32001` (`TaskNotFoundError`)
  for every id it handed out after a restart. The panel recorded that as an ordinary error and
  kept the state it had — `working` — which is exactly what the UI reads to disable the
  composer, keep polling and say "the agent is working…": the conversation was stuck for good,
  the progress line frozen at its last sentence, and stop failed with the same `-32001`, so
  the only way out was reloading the page. A lost task is now **terminal**
  (`interrupted`, with the agent's own words kept as the reason and the progress line
  dropped), `CancelTask` degrades to a local cancel that always unlocks, and both are explained
  in the transcript in the reader's language — the panel's own sentences travel as codes on
  `session_messages` (schema 10) and are translated when they are read, while the agent's words
  are quoted as sent. Timeouts and 5xx stay transient on purpose: a blip must not end a turn
  that is still running on the agent.
- **A poll that stops working says so.** Three failed syncs in a row now slow the polling to
  one attempt every 15 s, announce it once, and keep the reason in the pending bubble instead of
  leaving "the agent is working…" on screen behind a state that will never resolve. A wrong panel
  token ends the poll instead of re-opening the token dialog every 15 s, and a stale in-flight
  tick can no longer clear a newer conversation's timer.

## [0.11.0] — 2026-11-21

### Added

- **The assistant can read the panel's own database** — `panel_db_schema` and `panel_db_query`,
  two `read`-tier capabilities that answer the questions the eight `panel_get_*` ones cannot
  express, because their shape is not known in advance: which agent fails most, how the failure
  rate moved this week, which host registered and never ran a task. `panel_db_schema` is the map
  (tables, columns, types, indexes, row counts, the values actually present in enumeration
  columns, which columns hold credentials); `panel_db_query` runs one `SELECT` / `WITH` /
  `PRAGMA` and renders the result as a table.
  The arithmetic is deliberately **not** in the code. A capability per question only ever covers
  the questions someone already asked; a map plus a key covers the next one. `docs/db-cookbook.md`
  holds the queries that used to be reports — failure rates, turn-time percentiles, stuck turns,
  orphan rows — as SQL to steal from rather than endpoints to call.
  Results are text, not JSON: the same 4000-character budget holds about three times as many
  rows, and a table can be quoted back at a person unchanged. Every answer states `matched` vs
  `showing` (a page must not look like the whole ledger), distinguishes an empty result from a
  failure, and carries its own elapsed time.
  A wrong column name comes back with a hint — `no such column: agentname` followed by
  `did you mean agent_name (tasks)?` — because that is the failure this capability will actually
  hit. Without it a model retries `agentName`, `agent_name`, `name`, spends its step budget, and
  reports that the data was never there.

### Security

- **`read` is proved by the connection, not by a promise.** The inspection layer opens the file
  with `mode=ro` and `PRAGMA query_only`, so a write fails *inside SQLite* — the test suite
  asserts that against a raw `connection.execute`, not only against the wrapper. On top of that:
  a statement-head allow-list (`select` / `with` / `values` / `explain` / `pragma`), credential
  columns (`agents.manage_token`, `tasks.push_token`) masked on the way out by column name so
  `SELECT *` leaks no more than an explicit list, BLOBs rendered as `<blob 12.3 KB>` so one
  `SELECT *` cannot spend the whole result budget on bytes, and a progress-handler deadline that
  stops a recursive CTE instead of leaving the page waiting forever.
  A WAL database that cannot map its `-shm` file fails loudly — there is deliberately **no**
  fallback to `immutable=1`, because that would ignore the `-wal` and report the last checkpoint
  as if it were the present.
  Masking cannot follow a renamed column (`SELECT manage_token AS tok`), and the test suite says
  so out loud rather than leaving the limit to be discovered.

### Fixed

- The README's capability table was wrong before this release: `ui_*` said 9 and there are 12,
  the policy counts said 17 / 20 / 22 / 23 and were 19 / 23 / 25 / 26, and both README and
  `docs/agent-native.md` documented `panel_list_tasks(status, …)` when the parameter is `state` —
  a name the schema rejects, so a model following the docs got `ARGUMENTS_INVALID`.

### Changed

- **Python 3.10 is no longer supported; the floor is now 3.11.** The masking
  guarantee asks SQLite which columns a statement references
  (`Connection.set_authorizer`), and that API arrived in 3.11. The alternative was
  a fallback path that no caller would exercise and that would leave the guarantee
  weaker on exactly the interpreter nobody tests — so the honest fix is to declare
  the real floor. 3.10 reached end of life on 2026-10-31, a few weeks before this
  release.

## [0.10.0] — 2026-11-20

### Added

- **A Markdown attachment opens rendered.** A `.md` / `.markdown` file used to be shown as raw
  source like any other text; the lightbox now opens it as a document — headings, tables,
  fenced code, quotes, links — with the original bytes one click away behind a "Source"
  toggle. Rendering is a view, not a conversion: switching back shows the same bytes.
  The decision is a predicate rather than a guess (name ends in `.md` **and** the bytes are
  text), so a PNG renamed `shot.md` still opens as a picture, and a `.txt` full of `#` is
  still text. Truncation is stated **above** the content — a note at the end of a
  200k-character document is not a note — and the toggle starts disabled until the bytes
  land, so it is never a click that silently does nothing.
- `fileLabel` (web): one source for how an attachment's type is named, so the staged chip in
  the composer and the card after sending agree (`Markdown`, not `TXT`).
- **`pytest` now runs the browser suite.** `tests/js/*.test.mjs` existed but nothing executed
  them — CI only called `pytest`, so a JS-only regression shipped green. `tests/test_js.py`
  shells out to `node --test` (skipping on a machine without node) and replays node's own
  output when an assertion fails.

### Changed

- **A running agent's progress is a status line now, not a chat message.** A2A's
  `status.message` used to be folded into the answer text, so an agent that narrated its steps
  filled the conversation with bubbles that were not answers. It now replaces the "working…"
  line in place (`正在处理…` → `reading index.html`), and the transcript grows only when the
  agent actually says something. The line lives on the task (`progress_text` / `progress_at`,
  schema 9), so every route — the send's own result, a `GetTask` poll, a push callback — writes
  the same truth; a snapshot that omits the status keeps the line it had instead of blanking it,
  and the line is dropped the moment the turn stops being "working".
  Two states still speak it, on purpose: `input-required` (that sentence *is* the question the
  operator has to answer) and a finished turn with no artefacts at all (many agents put the
  whole answer in `status.message`; dropping it would leave a blank conversation beside a
  completed task). Push deduplication now compares artefact text, media and the status line
  separately — a callback that only reports progress is news, and a callback that repeats what
  is already stored is a `duplicate` (it used to be `applied` merely because the payload
  itself carried no text).
- **An agent is now identified by its host, its path and its card name — not by its URL.**
  The port is not part of the key, so restarting an agent on another port is the same agent:
  the id, the manage token and `firstSeenAt` stay, and the conversations that pointed at the
  entry keep pointing at it. Previously every port change minted a new id and silently orphaned
  the conversations attached to the old one.

  The path is part of the key, because it is what separates two agents on one shared hostname;
  dropping it too would let one agent's registration move another's entry and conversations.
  Re-registering under a new url **moves** the entry (`outcome="moved"`), but only once the old
  url has stopped answering — while it still serves that card the answer is
  `409 AGENT_STILL_AT_OLD_URL`, which is a second agent with the same name rather than a move.
  A renamed card at a stable address **keeps** its id (`outcome="renamed"`), because §4.1 calls
  an id a handle that is stable within an entry, not a function of the current card — so a
  rename does not re-point a conversation either. A rename that comes *back* to the original
  name is followed like any other card change (`outcome="renamed"`), not answered with the
  stale document the entry still held.

  The id is only a 64-bit digest, so two different `(host, path)` can in principle mint the
  same one. Registration never reads an id match as "the same agent": the `(host, path)` the
  id was derived from is checked too, and a mismatch answers `500 ID_COLLISION` instead of
  re-pointing the entry — §10's rule (stop, never merge) at runtime, because repointing would
  hand one agent's id, manage token and conversations to another.

  Two consequences worth naming: a repeat registration now costs one fetch (the name is only
  knowable from the card), so re-registering an *offline* agent fails; and within one host and
  path the card name decides, so two identically-named agents there are one entry.

  Existing databases are re-keyed once on open (schema 7 → 8). Rows for one agent across
  several ports cannot all take the same id; none are merged or dropped — the most recently
  successful takes the derived id, the rest take `<id>_2`, `<id>_3`, … and stay deletable.
  **Breaking for anything outside the panel**: every id changes, so stored
  `/v1/agents/{id}` urls stop resolving.

### Fixed

- A fenced code block rendered only its **first line**; the rest fell out of the block as an
  ordinary paragraph. The terminator used `$`, which under the `m` flag matches end of
  *line*, so the lazy body stopped at the first newline — multi-line code in agent replies
  was broken the same way, invisibly, because every existing test used a one-line fence. It
  now ends at its own closing fence or at end of input.
- The composer chip labelled a `.md` file `TXT` while the panel rendered that same file as
  Markdown.

## [0.9.0] — 2026-11-16

### Added

- **The layout belongs to the reader, not to the stylesheet.** The conversation column was a
  fixed 760px whatever the window: on a 2560-wide screen 1496px of the main area (65%) was
  margin, and the side panel's 268px could not be changed. The column now has three widths —
  comfortable (760, for reading), wide (1100, for tables and code) and fill (for diffs and
  wide tables) — chosen from a segmented control in the top bar; the side panel (200–480) and
  the assistant drawer (320–640) have splitters. Every value is a CSS variable (`--side-w`,
  `--reading-w`, `--drawer-w`, `--reading-prose`) written from one place, so a drag repaints
  without re-rendering anything.
- The splitters work without a mouse: 4px visible but an 11px hit area, Pointer Events with
  pointer capture (a drag survives leaving the window), `←`/`→` by 16px, `Shift` by 64,
  `Home`/`End` for the limits, double-click to reset, and `role="separator"` carrying
  `aria-valuenow`/`min`/`max`. Below 760px they disappear instead of pretending to be
  draggable.
- **The assistant drawer docks.** It used to be a fixed 400px overlay that covered the
  conversation — 274px of the text at 1280, more than a third of it — in exactly the situation
  where the drawer earns its keep (reading code next to the agent). Docked, it is a third
  column: the main area yields and the conversation re-centres. A toggle on the drawer
  switches back to overlay, and it says why instead of going dead when the window cannot
  afford a dock (under 1100px it stays an overlay, under 720px full screen, as before).
- **`ui_layout`** (tier `read`): the model reads and changes the same three knobs —
  `action=get|set|reset`, `reading`, `sidebar`, `drawer`, `docked`. Its bounds come from
  `layout.js`, the same source the splitters clamp with, so the schema cannot accept a value
  the controller would then refuse. A clamped value is reported (`adjusted: drawer 400 → 340`)
  rather than hidden, because the model's next sentence is built on the number it got back.
  `get` with fields, and `reset` with fields, are rejected instead of silently ignored — a
  success report for work that did not happen is the worst shape this round could leave.
  Tier counts are now read 19 / act 23 / all 25 / delegate 26.

### Changed

- Widening the column does not lengthen the lines. Paragraphs, list items and headings stop at
  the 760px reading line (`--reading-prose`) even in the fill column, while `pre`, `table` and
  `img` use the whole width — the split the Markdown lightbox already made, now applied to the
  conversation too.
- The layout is remembered per browser (`localStorage["oacp.layout.v1"]`) and read back
  clamped: a value saved on a 2560 screen must not blow the page up on a 1280 one, and a
  corrupt entry falls back to the defaults instead of rendering a broken page.
- People and the model write through the same entry (`window.oacp.setLayout`), so there is no
  path where one moves the layout the other cannot see.

## [0.8.0] — 2026-11-12

### Added

- **Preview an attachment in the panel.** A picture opens in a lightbox at full size; a text
  file is shown as text; a PDF and anything else get a file card with download and "open in
  a new tab". The thumbnail is the only gesture — it is a real `<button>`, so Tab, Enter and
  screen readers work without a second key map. The lightbox has its own root instead of
  `#modal-root`: opening a preview must not settle a pending delete confirmation as cancelled.
- Text files (strict UTF-8, no NUL, not a PDF/ZIP) can be attached, sent and received. The
  bytes decide, never the extension: a PNG renamed `notes.txt` is refused, a log called
  `README` is accepted. Text is stored as `text/plain`, served as a download, and rendered
  with `textContent` — an agent's `<script>` shows up as characters, not as code.
- PDFs an agent sends are kept and downloadable. The panel never renders them: the bytes go
  to the browser's own reader, outside this origin.
- **`ui_preview`** (tier `read`): the drawer can open an attachment for the person. It
  refuses an id that is not in the open conversation — attachment ids are small integers
  handed out globally, so without that guard a model could walk them. Tier counts are now
  read 18 / act 22 / all 24 / delegate 25.

### Changed

- `Content-Disposition` is `inline` only for images. Everything else is `attachment` and
  carries `CSP: sandbox`: `inline` for an arbitrary stored body is the one header that turns
  a file into a document inside the panel's own origin.
- A card that declares text input only no longer loses the composer's attach button: text
  can still be attached and only pictures are refused. Before, a staged `.txt` was accepted
  by the composer and then rejected with 415 at send time, with no way back.
- The file picker's `accept` widened to text types, so the files the new copy promises are
  actually selectable.

### Fixed

- Evicting a cached attachment (or changing the panel token) left its object URL alive
  forever, because the cache's promise resolved to a record and the revoke call still
  expected a URL string.
- "Open in a new tab" allocated a fresh object URL per click; it now reuses one per record,
  says so when the popup blocker eats the tab, and tells a failed load apart from a loading
  one. A picture that cannot be decoded no longer reports "no bytes".
- Text or PDF parts an agent pointed at by URL were refused before the download: the
  pre-fetch gate still assumed every attachment was a picture.

## [0.7.0] — 2026-11-12

### Added

- **Ctrl+V now pastes a screenshot.** A pasted picture is staged exactly like one chosen
  from the file picker: same type check, same 5 MB limit, same four-per-message cap, and
  the same "the session changed while we were reading" guard. The listener hangs on
  `document`, not on the composer — right after a screenshot the focus is `<body>`, and a
  paste event only travels to the focused element. It never calls `preventDefault()`, so
  text pastes straight through and a picture pasted together with text yields both.
- Oversized screenshots are **downscaled in the browser** instead of rejected: a length
  ladder of 1920 / 1600 / 1440 / 1280 on the long edge, same-format re-encode only (PNG
  keeps its alpha), and the toast states the real before-and-after size. Animated images
  (GIF, APNG, animated WebP) are refused rather than "compressed" — canvas keeps only the
  first frame, which is a content swap, not an optimisation.
- Pasted files get a readable name (`screenshot-20261112-092940.png`, `-2` for the second
  picture in the same paste) instead of four attachments all called `image.png`.
- **`ui_attach`** (tier `act`): the drawer can move an existing conversation attachment
  into the composer. The bytes never leave the browser and never pass through the model,
  and the user still presses send. Tier counts are now read 17 / act 21 / all 23 /
  delegate 24.
- `ui_draft` gained `mode: append|replace`. Append stays the default — it can never
  swallow what the person typed — and `replace` is how the model revises a draft it wrote
  itself. `ui_client_info` now reports `composer=` (draft length and staged attachment
  count, never the text itself).

### Fixed

- The composer's admission checks (no agent open, busy, agent declares text only) moved
  into `addFiles`, so the picker, Ctrl+V and `ui_attach` share one verdict. Before,
  `ui_attach` walked past all of them and reported success for an attachment no chip
  could ever show.
- The MIME is decided by the bytes on all three doors, not just the paste path: a
  screenshot saved without an extension is no longer rejected as an unsupported type, and
  a renamed PDF no longer gets through only to fail with a 415 when sending.
- `shortName` was one character short, so `092940` and `192940` rendered identically —
  exactly the ambiguity the naming was meant to remove.
- The animated-image check walks chunk *headers* instead of reading one 64 KB window, so
  an ICC profile sitting ahead of `acTL` / `ANIM` can no longer push the animation past
  the window and get the picture silently flattened to one frame.
- A paste that fails now says so; it used to reach only the console.

### Changed

- `docs/agent-native.md` §4.5 records the admission test used here: what the feature does
  for a person, whether only the page can do it, which tier it belongs to, and whether its
  failure silently destroys something.

## [0.6.0] — 2026-11-11

### Added

- **Agent Native: the panel is a caller.** It can hand its own capabilities to a model
  instead of only being typed at. The browser opens a WebSocket to an
  [aaas](https://pypi.org/project/aaas/) server (`ws://localhost:8888` by default,
  `--aaas-url` to point elsewhere), declares what it can do, and executes those
  functions when the model calls them. The page speaks `aaas.v1` directly — there is no
  second protocol implementation on the server, and no server-side agent loop.
- The caller is the **page**, not the server, on purpose: half of the capabilities worth
  having exist only in a browser. System notifications, the clipboard, a file download,
  scrolling a row into view, writing a draft into the composer so a person can finish it
  and press send. A server-side caller can reach the HTTP API and nothing else.
- **22 declared capabilities and one hidden**, in four tiers: 9 `ui_*` (theme, language,
  notify, toast, open, draft, download, modal, client info), 8 `panel_*` reads (overview,
  search, agents, sessions, tasks), 3 `panel_*` acts (rename, refresh, cancel), 2
  `panel_*` destroys (delete conversation, delete agent). `panel_send_message` is
  declared only under `--agent-policy delegate`: letting a model speak to another agent
  in the user's name is how loops start.
- `GET /api/panel/agent` resolves *one* URL — `wsUrl` — so the page never has to reason
  about transport. With `--aaas-token`, `wsUrl` points at this panel's own
  `/api/panel/agent/ws` proxy, because `new WebSocket()` cannot set an `Authorization`
  header. The token is added upstream and **never** appears in a response body: that
  endpoint is unauthenticated by design, and it answers `enabled: false` when the feature
  is switched off, so an unconfigured panel shows no entry rather than a dead button.
- `GET /api/panel/search` finds agents, conversations and tasks by any word they contain.
  This is the one read the page could not do itself, since it holds a single agent's
  conversations at a time while "which conversation mentioned this" needs the ledger.
  Read-only; `%` and `_` are matched **literally**, and the agent scope re-checks the
  parsed card rather than the raw JSON — matching the raw row would also hit every key
  name, so searching for `name` would return the entire registry.
- **A confirmation gate on the two destructive capabilities.** `panel_delete_session` and
  `panel_delete_agent` open this panel's own `confirmDialog` and wait up to 120 seconds.
  A refusal comes back as `status: "rejected", reason: "denied"`, a timeout as
  `reason: "busy"` — the model is told the truth (nothing happened), never "already
  deleted". The gate is why model output is never parsed as a command: an instruction to
  change the theme is a real function with a JSON Schema, decided by the executor.
- **A dark theme.** The stylesheet had 27 hard-coded colours and two `:root` blocks; they
  are now variables, with `[data-theme="dark"]` alongside a `prefers-color-scheme`
  fallback for readers who have not chosen yet. Theme, like everything else above, is
  reachable as `ui_theme`.
- **One active tab.** Two tabs would each hold their own `sessionId`, transcript and
  declaration, and would tell the person different things about the same conversation
  ("this one says it was deleted, that one says it wasn't"). A `localStorage` lock with a
  3-second heartbeat and a 10-second TTL elects one tab, ordered by `(startedAt, tabId)`
  so simultaneous starts resolve the same way in both. The other tab keeps its button and
  explains itself in a toast instead of looking broken.

### Changed

- `--agent-policy read|act|all|delegate` decides which tiers are declared at all — a
  narrower policy means the functions do not exist for the model, not that they fail when
  called. This is a smaller surface to reason about, and it shows up in the declaration.
- The banner warns when `--aaas-url` points at a plaintext `ws://` on a non-loopback
  host: that socket can drive every capability above.
- **The assistant drawer is a chat, not a log.** Model turns render as Markdown through
  the same renderer the conversation bubbles use — tables, code, links and quotes — instead
  of showing the source. Its input is the conversation's composer (same border, padding,
  autosize ceiling and send button) rather than a bare browser textarea, a turn in flight
  shows one muted 「正在回答…」 line instead of a page that looks stuck, and a reader who
  scrolled up is no longer dragged to the bottom by the next message. The drawer is 400px
  wide, because a table in 360px is a column of single characters. A turn in flight
  can be stopped from the header, and Escape closes the drawer and returns focus to
  the button that opened it.

### Notes

- The feature is **absent when it cannot work**, not degraded: no aaas library, no server
  listening, or `--no-agent` all resolve to `enabled: false` and no UI entry at all.
- `panel_token` travels in the WebSocket query when the proxy is used, because
  `new WebSocket()` cannot send a header. It therefore shows up in a reverse proxy's
  access log — the built-in server does not log requests, but a proxy in front of it
  usually logs the URI. That token also carries operator authority, so it must not be
  reused as any other credential. A one-shot ticket is the fix if this ever matters;
  the shape is already there (`GET /api/panel/agent` would return `?ticket=` instead).
- Conversation transcripts for the drawer live in `localStorage` (the last 12 turns,
  6000 characters), because `historyMode: "stateless"` requires the caller to resend
  context each turn. No table was added to the ledger for this.

## [0.5.0] — 2026-11-11

### Added

- **Sending pictures.** The composer takes up to four images per message (PNG, JPEG,
  WebP, GIF; 5 MB each by default) and forwards them as A2A `Part`s. The bytes travel
  *inline* as base64 rather than behind a hosted URL, because the panel's own address is
  a loopback one by default and an agent that is not on this machine cannot fetch what we
  publish. Both dialects are spelled out — `{"raw", "mediaType", "filename"}` in 1.x,
  `{"kind": "file", "file": {"bytes", "mimeType", "name"}}` in 0.3 — and a text part is
  omitted rather than sent blank when the message is a picture and nothing else.
- The type is decided by the magic bytes, never by the declared `mime`: a PDF labelled
  `image/png` is refused (`415 attachment_type_mismatch`), an SVG is refused outright
  (`415 attachment_unsupported`), and 5 MB is checked on the encoded length before
  anything is decoded.
- Pictures are kept in `session_attachments` (schema 7) and served back through
  `GET /api/panel/attachments/{id}`, so an image you sent is still in the conversation
  after a reload. Bytes stay out of the conversation JSON — the UI asks for each picture
  separately — and a deleted conversation takes its pictures with it.
- An agent whose card declares its input modes and lists no `image/*` is refused with
  `415 agent_no_image_input` before anything is sent. A card that declares nothing is
  still tried: under-declaration is common, and "unknown" is not "no".
- **Receiving pictures.** A file part in an agent's answer — `{"kind": "file", "file":
  {"bytes" | "uri", …}}` in 0.3, `{"raw" | "url", …}` in 1.x — now lands in the
  conversation as a picture, in an `Artifact` or in the status message. Read from both,
  never from `history`: that repeats every earlier message and would re-deliver every
  file on every poll.
- An answer that is **only** a picture is no longer lost. The conversation used to key
  purely on text, so a text-free reply (which is what an image-only answer is) wrote no
  row at all — the bytes sat in `tasks.response_json` where nobody could see them.
- Files are deduped **within a turn** by content hash: A2A `artifacts` accumulate, so the
  second snapshot of a task still carries the first picture. Across turns they are not
  deduped — an agent that sends the same picture again in a new turn is doing something
  a person can see, and swallowing it would be the panel editing the answer.
- A file the panel will not show still leaves a row, so a reply never loses information
  silently: not an image (`unsupported`), over the limit (`too_large`), unreadable base64
  (`bad_data`), unfetchable (`unreachable`), or past the per-message count (`too_many`).
  The row stores the *reason code*; the UI picks the words, so a stored conversation reads
  correctly in either language. `GET /api/panel/attachments/{id}` answers 404 for those
  rows rather than serving an empty body as an image.
- A `url`-shaped file part is fetched through the same guard a card URL goes through
  (public addresses only, DNS pinned after validation, redirects re-checked hop by hop,
  body capped while streaming) and only when the part declares a type or a filename — a
  bare `{"url": …}` is read as a link, exactly as before. When the part names no file but
  the URL path does, the path's last segment becomes the name.
- Receiving has its own limits, because it is a different trust decision from what a person
  types: `max_inbound_image_bytes` and `max_inbound_images` (5 MB / 4 by default). The push
  callback cap became `max_push_bytes` (8 MB by default): a callback carrying one inline
  image is a normal A2A answer, and refusing it meant losing whole turns from agents that
  reply with a picture.

### Changed

- `POST /api/panel/sessions/{id}/messages` (and the message that opens a conversation)
  accepts `attachments: [{mime, name, data}]` beside `text`, and `text` may be empty when
  a picture is attached. It is one request: no upload endpoint, nothing staged, so there
  is no orphaned upload to reap when a send is abandoned.
- `session_attachments` gained `skipped` and `source` (schema 7): `skipped` is NULL while
  the bytes are shown and a reason code when they are not; `source` is the URL a part was
  fetched from, so a `url` part is not downloaded again on every poll. A database written
  by schema 6 widens in place.
- An oversized body is refused in the contract of the surface it arrived on: `/api/panel`
  keeps the panel's `{detail, code}` in the caller's language, and `/v1` answers the ADP
  shape in English (`{code: PAYLOAD_TOO_LARGE, message}`), with a cap of its own (1 MB)
  rather than the panel's image-derived one — an unauthenticated route whose body is a
  URL has no business making the registry parse tens of megabytes.
- A push callback is judged against (text, files) rather than text alone. An agent that
  adds a picture to a task whose state has not moved is saying something new, not retrying
  the previous delivery.

### Fixed

- **A `url`-shaped file part is downloaded once, not once per poll.** Dedupe keyed on the
  bytes, and a `url` part has no bytes until it has been fetched; nothing remembered the
  address, so every snapshot fetched it again (measured: four GETs for one send and three
  syncs — a 5 MB picture, up to 10 s of a thread pool worker, per poll).
  `session_attachments.source` keeps the address and the part is skipped before the fetch.
  Only a row that *has* bytes counts as seen, so an `unreachable` part is tried again on the
  next snapshot instead of disappearing because a CDN blinked.
- **A reply that is only a picture is appended once, not once per poll.** The
  already-there check compared identities that the same turn's intake had just filtered
  out, so it never matched and each snapshot added another copy of the answer.
- **The per-message picture quota does not restart on every snapshot.** It was counted from
  zero each time, so the next poll accepted what the previous one had refused — over the
  limit, and with an extra copy of the reply to go with it. It is now seeded with what the
  turn already displays, and a download attempt counts against it even when it fails, so a
  batch of broken URLs cannot make the panel fetch forever.
- **A body over `max_push_bytes` is answered 413.** FastAPI turns an exception raised while
  parsing a body into a 400, so the panel's own 413 was never reached; the guard now escapes
  that wrapper, and a test drives the real route instead of the helper behind it.
- **A push callback no longer blocks the event loop.** The handler is `async` and called the
  download directly — up to `total_timeout` of a stalled fetch with the whole panel waiting.
  Intake runs in the thread pool now, as the poll path already did.
- **Base64 with legal line breaks is accepted**, `image/jpg` is read as the JPEG alias it
  is, and a `data:` URL may carry parameters — three ways a correct part was answered 400
  or 415.
- **A `too_many` row keeps the file's name and its reason**, and the picture cache no longer
  evicts a picture the page is still showing.
- **`__version__` matches the version the package is published as.** It was left at 0.4.0
  while `pyproject.toml` went to 0.4.1 and 0.4.2, so `--version`, `/health` and the
  `User-Agent` all under-reported. They move together now, and a test fails if they drift
  apart again.
- **`Attachment` is declared before the models that use it.** It sat after `NewSession`,
  which only worked because pydantic rebuilds lazily; `model_json_schema()` on the import
  path would have raised.

## [0.4.2] — 2026-11-10

### Fixed

- **A colliding id never answers with another url's record.** §4.1 makes the id a
  handle for one entry, and the RECOMMENDED derivation only has 64 bits, so two urls
  can in principle mint one id. Registration used to trust the lookup: the row it
  found was returned as "already registered" even when its `url` was a different
  address, and the concurrent-insert path did the same. It now asserts that the row
  is this url and answers `500 ID_COLLISION` otherwise — §10's rule (stop, never
  merge) applies at runtime as well as in the migration.

## [0.4.1] — 2026-11-10

### Changed

- **The spec relaxed `id`; our words follow.** ADP §4.1 (a2a-discover `c0726b6`) no longer
  prescribes how an id is generated. It fixes four properties — URL-safe
  (`^[A-Za-z0-9_-]{1,64}$`), stable within an entry, at most one entry per url, opaque to
  consumers — and demotes the digest derivation to RECOMMENDED. This registry keeps the
  RECOMMENDED derivation and now says so, instead of claiming §4.1 *requires* it. The same
  section states the consumer side: nothing may be parsed out of an id, and two registries
  may give one url different ids, so ids are not a cross-registry correlation key.

### Fixed

- **The schema 4 → 5 migration no longer merges on an id collision** (§10). It treated
  "another row already holds this derived id" as a duplicate and deleted one of the two; §10
  says the merge judgement MUST be the url itself and the pass MUST stop on a 64-bit
  collision. It now raises `MigrationError` and leaves `user_version` at 4, so no entry can be
  lost.

### Added

- A migration collision aborts without dropping either row, and a legally-shaped non-derived
  id (ULID / UUIDv7 / `1`) is answered `404 NOT_FOUND` rather than rejected — ids are handles,
  not a format this registry may dictate.
- A registration whose derived id is already held by another url is refused instead of being
  answered with the other agent's record.

## [0.4.0] — 2026-11-10

### Fixed

- **The registry id is a hash of the URL again** (ADP Core §4.1). 0.3.0 keyed entries on the
  card's name, which the published contract does not allow: an id MUST be
  `a_` + `sha256(normalised url)[:16]`, two spellings of one address MUST converge on one
  entry, and two addresses serving one card MUST stay two entries. `409 URL_TAKEN` and the
  "move" semantics came and went with the name rule; a repeat registration is answered from
  storage again, without a fetch. Schema 4 → 5 re-keys an existing database on open,
  re-points `sessions`/`tasks`, and keeps same-named rows apart.
- **`AgentRecord` and `AgentSummary` match the published schemas exactly.** Both are closed
  objects, and they are disjoint: a full record carries `card` and the probe history but no
  facets; a summary carries `name`/`description`/`skills`/`tags` and no card. The panel's own
  endpoints add the facets the UI displays instead of widening the contract shape.
- **`RegistryCard.spec` points at the published specification** instead of an opaque `urn:`.

### Added

- `tests/test_conformance.py` — validates this registry's responses against the published
  `spec/adp-core.yaml`, so contract drift fails in CI rather than at a consumer.

### Known deployment deviations (opt-in, stated in the banner)

- `--allow-insecure-cards` accepts `http://` and private addresses for loopback development;
  §7 forbids that in production.
- `card_validation = "relaxed"` (the default) also accepts A2A 0.3 cards that advertise a plain
  `url` instead of `supportedInterfaces`. §6.3 requires the newer shape; strict mode is one flag
  away, and the relaxed default is what lets the panel talk to the A2A 0.3 agents that exist.

## [0.3.0] — 2026-11-09

### Changed

- **An agent's identity is its name, not its URL.** The id is now
  `a_` + `sha256(canonical name)[:16]` (whitespace collapsed, case-folded), so an agent that goes
  offline and comes back on a different host, port or scheme keeps its id — and with it every
  conversation it holds. Re-registering an existing name at a new URL *moves* the entry:
  `url`/`card` follow, the id and the conversations stay, and no fresh `manageToken` is handed
  out. A rename at an already-registered URL answers `409 URL_TAKEN` with `existingId`/`newId`
  instead of silently overwriting the old entry, because under this rule a rename really is a
  different agent. Two trade-offs, accepted deliberately: a repeat registration must fetch the
  card again (the id is not computable before it is read), and a name is a registry-wide unique
  key. Schema 3 → 4 re-keys an existing database on open and re-points `sessions`/`tasks`.

- **Push notifications are now on by default**, and their base URL is derived from the bind
  address the way local mode is: binding loopback (the default) yields
  `http://localhost:PORT/a2a/push`, so an agent on the same machine can always call back.
  `--no-push` (`OACP_PUSH_ENABLED=0`) turns the flow off. The startup banner prints the
  callback base and flags the one case that cannot work — a loopback base on a non-loopback
  bind.

  The demo echo agent now implements the other half: it declares `pushNotifications`, accepts
  the config inline or through `tasks/pushNotificationConfig/set` /
  `CreateTaskPushNotificationConfig`, accepts a task as `working`, finishes it a moment later,
  and `POST`s the finished `Task` to the registered URL.

### Added

- **Agent replies are rendered as Markdown.** A dependency-free module
  (`src/oacp/web/md.js`, no build step, no highlighter) renders headings, lists, fenced and
  inline code, bold/italic, strikethrough, links, images, quotes, rules and tables, and keeps
  single newlines as line breaks. Your own messages and error notices stay plain text.

  The reply is escaped before any tag is added back, and link/image URLs pass a whitelist, so
  a `javascript:` link degrades to its label and a reply containing `<script>` shows up as
  text. Covered by `tests/test_markdown.py`, which drives the browser module from Node and
  asserts the tag whitelist rather than a list of forbidden substrings.

- **The panel is a conversation client now.** The page shows agents, conversations and
  messages; tasks, `contextId` and JSON-RPC method names never reach it. A conversation
  belongs to one agent, keeps its own history, and maps onto A2A as a `contextId` plus one
  task per turn (`src/oacp/sessions.py`). New `/api/panel/sessions` endpoints, and
  `GET /api/panel/agents` also reports `sessionCount` / `lastSessionAt`.

  The raw ledger is unchanged and still served (`/api/panel/tasks*`, with event logs and
  payloads); the interface simply no longer asks anyone to read it. Schema v3 adds the
  `sessions` and `session_messages` tables and `tasks.session_id`, all widened in place on
  first start, so a 0.3 database keeps every row it had.

- **Agents can now report results back, instead of being polled for them.** `--push`
  (`OACP_PUSH_ENABLED`) makes the panel offer a callback URL when a task is still running;
  the agent `POST`s the whole `Task` to `/a2a/push/<token>` and the ledger updates itself.
  This is A2A's own push-notification flow, not an invention: gated on the card's
  `capabilities.pushNotifications`, registered inline with the message and confirmed with
  `tasks/pushNotificationConfig/set` (`CreateTaskPushNotificationConfig` on 1.x cards), with
  the two-dialect fallback the rest of the client already uses. Each task gets its own
  192-bit token, which is the only credential the endpoint accepts; bodies are capped at
  256 KB and must be a Task. Deliveries are idempotent and monotonic — retries change
  nothing, a late `working` cannot overwrite a `completed`, and a callback that omits
  artifacts does not erase the answer already stored. Task records gain `pushState`,
  `pushCount` and `lastPushAt`, and `/api/panel/summary` reports `pushEnabled`. A refused
  registration falls back to the inline copy plus one `GetTask`, so a task never sits on
  `working` waiting for a callback that will not come.

- **Agents can now be removed without the manage token, by the panel's operator.**
  `DELETE /api/panel/agents/{id}` accepts an empty body: if the caller is the operator — the
  panel token was verified, or this is a loopback-only deployment with no panel token — the
  entry is removed and the removal is written to the registration log
  (`outcome = removed-by-operator`). A manage token sent in the body is still checked first,
  exactly as the contract requires, so ownership always wins. A network-exposed panel with no
  token refuses (`401`, `code: manage_token_required`) instead of letting anyone delete
  anyone's entry, and `/v1/agents/{id}` keeps demanding `X-ADP-Token` — the operator authority
  is panel-only. `GET /api/panel/summary` reports the policy as `removal: {operator, reason}`.
- **A remove button on every agent card**, not only on the detail page. The dialog has three
  states: this browser holds the manage token (prefilled), the operator may remove directly
  (with the reason shown), or neither (the token field stays open for pasting, plus an
  explanation of how to become the operator).
- Two panel error codes in the bilingual catalog: `manage_token_required` and
  `manage_token_mismatch` (a wrong token used to surface as the contract's English
  `UNAUTHORIZED`).

### Changed

- The web UI was rewritten around that model: agents on the left, the selected agent's
  conversations beneath them, one chat pane. The task list, the agent detail page and the
  raw-JSON views are gone; three static files, no build step, still.

- **The web UI defaults to Chinese.** Every piece of panel copy — navigation, stat cards,
  tables, empty states, modals, toasts and relative timestamps — now goes through a small
  dictionary in `src/oacp/web/app.js`. Chinese is the default on first visit; the sidebar
  footer switches to English and remembers the choice in `localStorage`. Machine values
  (task states, ids, URLs, raw JSON) and every API payload are untouched.
- **Error messages follow the same switch.** `/api/panel` failures are rendered from a
  bilingual catalog in `src/oacp/errors.py` (`PanelError` + `{"detail": …, "code": …}`), in
  Chinese by default and in English when the caller sends `Accept-Language: en`. The UI
  sends that header for whatever language it is showing, and translates the ADP `/v1`
  contract's stable error codes (and card-validation problems) for display — the protocol's
  own `code`/`message` pair stays English on the wire.

### Fixed

- The demo agent flushes its status lines, so `[self-registration] …` still shows up when its
  output is piped into a file instead of a terminal.
- The test that watches the demo agent re-register no longer races the log line it asserts on:
  the keeper publishes its new registration before it writes the note, so the assertion now
  waits for the note instead of reading once. This was flaky on `main` before any of the above
  (1 failure in 5 runs, measured).

## [0.2.1] — 2026-11-06

### Added

- **The demo agent registers itself.** `examples/echo_agent.py` posts its card URL to the
  panel on startup, retries with backoff while the panel is absent, and registers again when
  a heartbeat `GET /v1/agents/{id}` returns `404`. Start order and panel restarts no longer
  need a manual `curl`. New flags: `--registry`, `--advertise`, `--no-register`,
  `--heartbeat`, `--deregister-on-exit`.
- Tests for the example agent against a real registry: `201`/`200` idempotency, the manage
  token rule, `404` detection, late-panel retry, re-registration and opting out.

## [0.2.0] — 2026-11-06

### Changed

- **Local mode is derived from the bind address.** When `oacp serve` binds a loopback
  address (`127.0.0.0/8`, `::1`, `localhost`), `http` and private card URLs are accepted and
  the A2A client may target private hosts — the same local demo no longer needs
  `--allow-insecure-cards --allow-private-agents`.
- The relaxation is visible, not silent: a startup line, `localMode` in
  `/api/panel/summary` and a banner in the web UI all state that ADP Core compliance is not
  claimed. Explicit flags and `OACP_ALLOW_*` environment variables still win over the default.

### Added

- `--strict`: keep the https/private-address checks even on loopback. Required when a reverse
  proxy or port mapping makes a loopback bind externally reachable.
- `Settings.local_mode` and the `localMode` field in the panel summary.
- Tests for loopback detection, precedence (flag > environment > derived default), and for
  `http` registration being accepted in local mode while still rejected when strict.

## [0.1.0] — 2026-11-06

### Added

- ADP Core v1 registry: `/.well-known/a2a-registry.json`, `POST /v1/agents`,
  `GET /v1/agents`, `GET /v1/agents/{id}`, `DELETE /v1/agents/{id}`.
- Deterministic agent ids from normalized URLs, RFC 8785 `cardHash`, idempotent
  registration and one-time hashed manage tokens.
- SSRF-safe card fetching: https-only, IP validation with connection pinning,
  manual redirects, size and time limits, no environment proxies and mandatory
  TLS verification.
- Background probe loop: success/failure tracking, `lastOkAt` versus `checkedAt`,
  automatic following of card drift with `changedAt`/`prevHash`, and `down` after
  three consecutive failures.
- A2A JSON-RPC client with automatic dialect detection and fallback between the
  0.3 (`message/send`, `tasks/get`, `tasks/cancel`) and 1.x (`SendMessage`,
  `GetTask`, `CancelTask`) wire formats.
- Task ledger: submit, follow up, refresh, cancel, list, filter and forget.
- Panel API under `/api/panel/*` with optional token protection.
- Vanilla HTML/CSS/JS control panel: agent grid and detail views, task list and
  task detail with event log, raw payloads and follow-up messages.
- CLI: `oacp serve` with flags for database, public URL, token, card validation
  mode, probing and development-only network relaxations.
- Development mode (`--allow-insecure-cards`, `--allow-private-agents`) and a
  sample echo agent for local demos.
- Test suite covering URL normalization, card validation, registry behaviour,
  task lifecycle, both A2A dialects and panel security.

[Unreleased]: https://github.com/YY-Yifei/open-agent-control-panel/compare/v0.19.0...HEAD
[0.19.0]: https://github.com/YY-Yifei/open-agent-control-panel/releases/tag/v0.19.0
[0.3.0]: https://github.com/YY-Yifei/open-agent-control-panel/releases/tag/v0.3.0
[0.2.1]: https://github.com/YY-Yifei/open-agent-control-panel/releases/tag/v0.2.1
[0.2.0]: https://github.com/YY-Yifei/open-agent-control-panel/releases/tag/v0.2.0
[0.1.0]: https://github.com/YY-Yifei/open-agent-control-panel/releases/tag/v0.1.0
