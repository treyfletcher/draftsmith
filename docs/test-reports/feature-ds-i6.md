# Test report — feature/ds-i6, increment 6 of the hosted demo (R47–R69, AC16–AC26)

Tester: tester-agent
Date: 2026-12-18
Spec: `docs/specs/draftsmith-hosted-demo.md` (APPROVED, with its Amendments)
Scope: increment 6 only — AC16 to AC26 and AC38 over R47–R69. Nothing was
written for increments 7 and 8.

**Follow-up (third amendment, `637397c`).** The PM ruled on BUG-12 and S35–S41
and the coder implemented the rulings (`a766fd9`, `7f9bef5`, `d5248b1`).
BUG-12 is fixed. Six tests asserted behaviour the amendment changed; each is
accounted for under "The third amendment" below. New coverage for R52 (a) and
(b), R55 (f), the R59 UTF-8 case, S40 and AC38 is in the coverage table, the
new mutants in the mutation table, the rulings beside each flag. Where this
report's first version says something the follow-up changed, the text below
says so in place.

**`tests_dynamodb/` has not been executed against DynamoDB Local.** Docker Hub,
the AWS download host and Maven Central are all blocked from the sandbox this
was written in, so no DynamoDB Local of any version could be obtained. The tree
*was* executed end to end through `boto3` against a different independent
DynamoDB implementation (the `moto` server, on loopback, in scratch virtualenvs
on Python 3.12 and 3.13): 51 passed. That proves the tree's own wiring — the
fixtures, the real client, botocore's error shapes, the CI command line — and
it is a second opinion on the expression semantics. It is **not** the evidence
R61 asks for. The first run against DynamoDB Local will be the `dynamodb` job
on GitHub; what could differ there is listed under "The DynamoDB tree" below.

## Result summary

**At the branch head (after the follow-up):**

- **Offline (`tests/`), identical on Python 3.11.18, 3.12.3 and 3.13.18, with
  every credential variable unset and neither SDK installed: 4,078 passed,
  6 skipped, 4 deselected, 0 failed, 0 xfailed (4,088 collected).** No
  strict expected-failure names a bug, and the zero-known-bugs test passes
  unedited (S37's rule for the merged head).
- **Browser: 74 passed**, floor 74, unchanged by the rulings (the hosted page
  loads its assets from `/static/*.css|js|woff2`, follows no redirect and uses
  only canonical session ids).
- **`tests_dynamodb/`: 51 collected, floor 51, 51 passed against the `moto`
  stand-in** on 3.12 and 3.13. Still **not run against DynamoDB Local**. No
  change was needed: its session ids are canonical.
- `ruff check .` clean; `mypy` clean.
- **No open bug.** BUG-12 fixed in `a766fd9`.
- Mutation check: 18 more mutants for the three new rules and 2 controls; all
  18 killed, both controls survive.

**At the end of the first pass (`52a8ae4`), kept for the record:**

- **Offline (`tests/`), identical on Python 3.11.18, 3.12.3 and 3.13.18, with
  every credential variable unset and neither SDK installed:
  3,640 passed, 1 failed, 6 skipped, 1 xfailed, 4 deselected (3,652
  collected).** 1,117 tests are new, in ten modules; three helper modules
  carry the double, the contract and the shared builders.
  - The **1 xfailed** is BUG-12 (strict).
  - The **1 failed** is the pre-existing
    `tests/test_t14_docs.py::TestCaseStudyClaims::test_t14_the_zero_known_bugs_claim_holds`.
    It fails *because* BUG-12's marker exists: it scans the suite for strict
    expected-failures naming a bug and holds `docs/CASE-STUDY.md`'s "0 known
    bugs at release" to the answer. That is the test working as designed, it is
    not mine to edit, and neither is the sentence. It goes green when BUG-12 is
    fixed or ruled accepted (S37).
  - The 6 skips and 4 deselections are the baseline's, unchanged.
- **Browser (`tests_browser/`): 74 passed** (51 before, 23 new), three
  consecutive runs. `COLLECTION_FLOOR` raised from 51 to 74.
- **DynamoDB tree (`tests_dynamodb/`): 51 collected, floor 51.** Not run
  against DynamoDB Local (above). 51 passed against the stand-in.
- `ruff check .` clean. `mypy` clean (38 source files; tests are outside its
  scope).
- **One bug, BUG-12, low severity:** a hosted app serves the unmodified
  `index.html` — localhost banner, no hosted notice — at `/static/index.html`,
  marked cacheable.
- **Mutation check: 68 single-change mutants, 3 cosmetic controls.** 65 were
  killed by the suite as first written. Two survived and each exposed a real
  gap, now closed (M45, M49). One survives offline by design and is killed in
  `tests_dynamodb/` (M61). The three controls survive.
- The pre-existing suite passes with no assertion edited. The coder changed no
  file under `tests/` or `tests_browser/` (`git diff 0456aba f103810 -- tests
  tests_browser` is empty); I edited two existing files, each in the one
  permitted way: the number in `docs/CASE-STUDY.md` (2,533 → 3,652) and
  `COLLECTION_FLOOR`. `git diff f103810 -- draftsmith hosting .github
  pyproject.toml README.md docs/specs docs/prs` is empty.
- Under `draftsmith/web/static/` only `app.js` differs from the pre-increment
  tree (`git diff --stat 0456aba`), as R66 requires.

Two things about the commits, stated rather than left to be found:
`b334ba7` carries the CASE-STUDY count of its successor (the next file was
already in the working tree when the count was taken), so the count test fails
at that one commit; and `69c1609` left one over-long comment line that `ruff`
rejects, fixed in `56f1554`. Every other commit leaves `tests/` in the state
described above. The CASE-STUDY count was updated in each commit that changed
it, not in one final commit.

In the follow-up the count was updated once, in the last commit, as the
coordinator asked and as the spec's Ordering rule describes ("updated by the
tester as the last step of each increment"). So the follow-up's intermediate
commits — `d69aff4`, `ebb4cc4`, `77677bd` and the report commit — fail
`test_t14_the_stated_test_count_matches_the_repository` and nothing else; the
head passes in full. Strictly, S37's rule permits a red intermediate commit
only on the zero-known-bugs test; the PM may want the rule to name the count
test as well, or the tester to update the count in every commit as in the
first pass.

## The third amendment: the six tests that observed the old behaviour

Verified, not taken from the PR description: at `6e35ad7` the offline suite was
6 failed, 3,636 passed on 3.13, and the six were exactly the coder's list.
None of the six was weakened; each now asserts the amended requirement and
keeps its control.

| # | Test | Why it failed | What it is now |
| --- | --- | --- | --- |
| 1 | `test_r50_r52_hosted_http.py::TestHostedBannerR50::test_ac17_no_hosted_url_serves_the_localhost_sentence` | XPASS(strict): BUG-12 fixed | The `xfail` is removed; the body is unchanged. A plain test. |
| 2 | `test_t14_docs.py::TestCaseStudyClaims::test_t14_the_zero_known_bugs_claim_holds` | Read BUG-12's marker | Unedited. Passes once (1) carries no marker. |
| 3 | `…::TestHostedBannerR50::test_ac17_the_search_above_requests_real_files` | Asserted at least 7 files served; `index.html` is now refused, so 6 | The premise now derives the servable files from the directory with the test's own reading of R52 (a) (not `.html`/`.htm`, any case), requires the served list to **equal** that list, and requires `index.html` to be among the files walked — so an empty offender list in (1) means the page was asked for and refused, not that it was never asked for. A hard-coded "6" would have passed if a font went missing; this does not. |
| 4 | `…::TestHostedHeaderMatrixR51::test_ac17_every_response_class_carries_exactly_its_headers[static-redirect]` | Expected hosted `/static` to be 307; R52 (b) makes it 404 | The class is renamed `static-no-slash` and expects 404; a new class `static-index-html` expects 404. Both differ in localhost mode, so the localhost run of the same table takes a per-mode expectation (`LOCALHOST_STATUS`: 307 and 200). `assert_hosted_headers` now also refuses a redirect status and any `Location`, on every matrix response; the localhost run shows that check fails on the localhost 307 (its control). The coverage test that required a 307 in the hosted table now requires that it has none. |
| 5 | `test_r56_r60_dynamo_store.py::TestImpossibleIdsAC20::test_ac20_control_through_the_api_a_2048_byte_id_is_looked_up` | Sent a 2048-`k` id through the API expecting one `get_item`; R55 (f) refuses it first | Now `test_ac20_control_a_2048_byte_id_reaches_the_client_from_the_store_only`: the 2048-byte id reaches the client **from the store** (the key bound is a bound, not "refuse everything"); through the API the same id is refused with no call; the API control is a well-formed unknown id, which makes exactly one `get_item`. |
| 6 | `…::TestImpossibleIdsAC20::test_r60_without_the_shortcut_such_an_id_would_have_been_an_outage` | Removed the store shortcut and expected a 503 through the API; R55 (f) answers first | The outage is now shown **on the store**: shortcut removed, `load` of a 2049-byte id makes one call, raises `StoreUnavailableError` and logs `STORE_FAILURE_LOG`. A new test, `test_r55f_the_api_refuses_such_an_id_before_the_store_whatever_the_store_does`, shows the API is 404 with no call and no log even with the shortcut removed — and the 503 again when `is_session_id` is removed too. Each barrier is shown to be sufficient on its own. Its docstring also stopped claiming the shared contract holds the key bound (S38 moved that out). |

Two further edits in the same file followed from the same amendment: the
matrix's coverage test (described in row 4), and three unpaired-surrogate ids
added to `IMPOSSIBLE_IDS` (AC20 as amended), whose size check now treats "not
encodable" as a case.

## The DynamoDB tree: what ran, what did not, and what the first CI run could show

**Design.** `tests/dynamo_contract.py` is one class, `DynamoStoreContract`, of
42 cases that never mention a backend. It is subclassed twice:
`tests/test_r61_dynamo_double.py` runs it over the double, and
`tests_dynamodb/test_store_contract.py` — an empty subclass — runs it over
DynamoDB Local through `boto3`. Each tree supplies one fixture, `table`
(a client, a table name, and raw read / seed / count by a path that is not the
store's). `tests/test_dynamodb_suite_wiring.py` fails if the two trees collect
different cases or if the subclass body stops being empty.

**The tree's three rules, and how each was exercised here** (all from the
offline interpreter, which has no `boto3`, and again from the SDK virtualenvs):

| Situation | Outcome |
| --- | --- |
| `DRAFTSMITH_DYNAMODB_ENDPOINT` unset | pytest usage error, exit 4, no test run |
| endpoint is `http://dynamodb.us-east-1.amazonaws.com`, an RFC 1918 address, `https://…`, `http://127.0.0.1@example.com:8000`, `http://localhost.example.com:8000` | exit 4, no test run |
| loopback endpoint, nothing listening | exit 4 after the bounded wait (60 s by default; `DRAFTSMITH_DYNAMODB_WAIT_SECONDS` overrides, 0 < s ≤ 600, a malformed value is refused) |
| loopback port that accepts TCP and never speaks HTTP | not taken as an answer (`wait_for_endpoint` raises) |
| run narrowed below the floor by a path, `--deselect` or `-m` | exit 4 (`-k` alone is exempt, as in the browser tree) |
| a test that skips, `skipif`s, `importorskip`s or `xfail`s | reported failed/error, never skipped (run against the tree's real `conftest.py`, copied beside sample tests) |
| endpoint answers but `boto3` is missing | every test errors at its fixture; nothing skips |

The refusals happen in `pytest_configure` and `pytest_collection_finish`, so
they end the run before a test starts rather than producing 51 identical
errors. The loopback decision is made on spelling alone — an IP literal in
`127.0.0.0/8` or `::1`, or the literal `localhost`; nothing is resolved — and
the client is always built with an explicit `endpoint_url` and explicit dummy
credentials, so nothing in the environment can redirect it or be sent anywhere.

**What needs no change from the coder.** The CI command works as written:
`python -m pytest tests_dynamodb` from the repository root, in a virtualenv
built with `pip install -e ".[dev,hosted]"`, with the job's four environment
variables, was run here on Python 3.12 and 3.13. The shared contract is
imported as `tests.dynamo_contract`; `python -m pytest` puts the root on the
path and `tests/` is a package, so no packaging or workflow change is needed.

**What the first run against DynamoDB Local could show that no run here could.**
Each is my belief about DynamoDB Local, not an observation:

1. *Readiness probe.* The tree waits for any HTTP response to a bare
   `GET /`. DynamoDB Local is expected to answer 400. If it does not answer a
   plain GET at all, the job fails after 60 s with "nothing answered HTTP".
2. *Per-test tables.* `create_table` with `BillingMode=PAY_PER_REQUEST`, the
   `table_exists` waiter, `scan(Select="COUNT")`, `delete_table`.
3. *Credential namespacing.* Without `-sharedDb` DynamoDB Local keeps a
   separate database per access key id and region. Every client in the tree
   uses the same dummy key and `us-east-1` for that reason, including the
   default client under test (the environment is set to the same values).
4. *The dummy key id* `notarealkey` being acceptable (letters only).
5. *Contract cases that are refusals:* an unused expression placeholder is a
   `ValidationException`; a missing table is a `ResourceNotFoundException`; a
   failed condition is a `ConditionalCheckFailedException`; a condition on a
   missing attribute is false, so `replace` of an absent item creates nothing.
   The stand-in agreed on all of them; real DynamoDB documents all of them.
6. *Keys of exactly 2048 bytes*, one-, two- and four-byte characters, are
   storable. (The other direction is deliberately not asserted — S38.)

If the job is red on its first run, the failing case names say which of these
it was; a failure in `test_store_contract.py` with the same case green in
`tests/` is, by construction, the double disagreeing with DynamoDB Local.

**The default client (R63), which the PM listed as readable only with the SDK
installed.** Asserted in `tests_dynamodb/test_hosted_on_dynamodb_local.py`:
`build_dynamo_client()`'s effective configuration is connect timeout 2 s, read
timeout 3 s, `{"total_max_attempts": 2, "mode": "standard"}`; pointed at a
loopback port where nothing listens it sends **exactly two** requests before
giving up (the "at most 2 attempts, the first included" of R63, on the wire);
and, pointed at the loopback endpoint through botocore's own
`AWS_ENDPOINT_URL_DYNAMODB`, it serves a whole session through
`create_handler` and canned events and leaves exactly R57's five attributes at
version 6. Before any call is made through a client built from the
environment, the test asserts that its endpoint is loopback.

## Coverage table

| AC | What is asserted, and the control that shows the check can fail | Tests | Result |
| --- | --- | --- | --- |
| **AC16** (R47–R49) | Four sentinels, one per variable, no eight-character piece of any in the message; all four variables named. The message is **identical** for two environments that break the same rules with different values, and for ten hostile values in each variable. All fifteen combinations of violations name exactly the violated variables. R49's cases one by one: 11 refused provider values, 6 accepted; whitespace-only model and key refused; 20 malformed table names (absent, short, long, forbidden character, trailing and leading newline, non-ASCII digits) refused, 8 that fit returned unchanged. Reads exactly the four keys (a recording mapping), never the process environment. **Control:** the leak detector reports a value interpolated whole, truncated, or mid-sentence; a trailing-newline name is shown to pass the `^…$` pattern the full match replaces. | `test_r47_r49_hosted_lock.py::TestHostedSettingsNeverEchoesAValueAC16`, `TestProviderVariableR49`, `TestModelAndKeyVariablesR49`, `TestTableVariableR49`, `TestHostedSettingsShapeR49` (102) | PASS |
| AC16, provider lock | `type(app.state.context.engine._client) is DemoLLMClient` under three process environments that select a real provider. No parameter a client could arrive through (six names, and a second positional). **Control (the one AC16 names):** the same variables given to `create_app_from_env` through the process environment do not yield a demo-client app; without them it does. | `TestFactorySignatureR47`, `TestProviderLockCodePathR48` (18) | PASS |
| AC16, syntax tree | `web/hosted.py` imports no adapter and references none of `build_llm_client`, `create_app_from_env`, `resolve_provider`; `DemoLLMClient()` is called once, with no argument, inside `create_hosted_app`; no `os`; the provider variable names appear in no string literal. **Control:** ten samples — an adapter imported at module scope, in a function, under an alias; provider selection reached three ways; a docstring that only mentions them — each classified correctly. | `TestHostedModuleOnTheSyntaxTreeR48` (16) | PASS |
| **AC17** (R51) | One table of **44 response classes** — the page, 8 served static responses (200, HEAD, 304, 206), 7 static responses that served nothing (404, directory, 405, 416, 307), each API success, each download, 5 API errors, router 404/405, three over-size bodies (declared, chunked, on a route that reads none), four invalid bodies, a forced raise — each asserted to carry the four fixed headers and the one `Cache-Control`, **each exactly once**. Plus 409 `session_conflict` and 503 `store_unavailable`. `cache_control` as a pure function: 3 cacheable statuses, 16 others, 13 look-alike paths. Inner headers are replaced, not appended. No route added (route tables equal). **Control:** the same 44 requests to a localhost app carry none of the three hosted headers (this is also R68 d). | `test_r50_r52_hosted_http.py::TestHostedHeaderMatrixR51`, `TestLocalhostCarriesNoneOfThemR68`, `TestCacheControlRuleR51`, `TestHeadersReplaceNotAppendR51`, `TestNoRouteIsAddedR51` (158) | PASS |
| AC17 (R50) | `GET /` carries the R50 element once, not `Do not expose this port`; putting the localhost element back reproduces `index.html` byte for byte; computed once at build (the file is rewritten afterwards, the page does not change); `web/static/` is untouched. `HostedPageError` (a `ValueError`, fixed text) for ten pages: element removed, duplicated, tripled, already hosted as well, already hosted instead, reworded, extra attribute, entity changed, empty, unrelated. Missing file → `OSError`. **Controls:** the localhost page is the file and says the other thing; a valid custom directory does build; the localhost factory accepts the same broken directory. | `TestHostedBannerR50` (22 of its 23) | PASS |
| AC17, "the localhost sentence cannot be served by a hosted app" | Every file the static mount can reach is requested; none may carry the sentence. Premise: the files served equal the directory's non-HTML files, and `index.html` was among those requested. | `test_ac17_no_hosted_url_serves_the_localhost_sentence`, `test_ac17_the_search_above_requests_real_files` | PASS (was XFAIL — BUG-12, fixed in `a766fd9`) |
| AC17, R52 (a) (third amendment) | `/static/index.html` is 404 `not_found`, `no-store`, no page bytes, by nine raw spellings (`./`, `//`, `fonts/../`, `../static/`, `%69ndex`, `index%2Ehtml`, `%2e`, every letter encoded) as ASGI scopes and as Function URL events (path as sent and decoded), and with a query string, `HEAD`, `If-None-Match`, `If-Modified-Since`, `Range`. In a `static_dir` copy `extra.html`, `EXTRA.HTM`, `fonts/page.Html`, `mixed.hTm` and a symlink `alias.txt → index.html` are 404, while `styles.css`, `app.js`, `page.xhtml`, `notes.html.txt` and a file called `html` are 200 with their bytes. `GET /` still serves the page. Over both stores. **Controls:** in localhost mode each spelling is 200 with the file's bytes, the `If-None-Match` tag gives 304, and every file in the copy is served. | `test_r52_hosted_static_rules.py::TestNoHtmlUnderStaticR52a`, `TestAnyHtmlFileR52a` (34) | PASS |
| AC17, R52 (b) (third amendment) | `GET`/`HEAD /static`, `POST /api/sessions/`, `GET /api/sessions/`, `/api/sessions/{id}/`, `…/messages/`, `…/select/`, `…/deliverables/`, `…/deliverables/architecture.md/`: 404 `not_found`, `no-store`, no `Location`, nothing written, over both stores and through the Lambda handler. A 304 is still answered. **Controls:** localhost still answers `/static` and `POST /api/sessions/` with 307 and a `Location`; without the slash every route answers. | `TestNoRedirectsR52b` (30) | PASS |
| AC17 (R52) | 14 raw paths beginning `/static/` aimed at a live session — `..`, `%2e%2e`, `%2f`, both, double-encoded, doubled slashes, a backslash, through `fonts/` — delivered as raw ASGI scopes (hosted and localhost) and as Function URL events (path as sent, and as decoded): 404, no session id, no marker, `no-store`. 8 paths aimed at files outside the directory: 404. **Controls:** the unprefixed path returns the session through the same delivery; `TestClient` is shown to collapse the dot segments itself, which is why it is not used. | `TestStaticPathsNeverCarrySessionDataR52` (68) | PASS |
| **AC18** (R55, R62) | A complete session with **each of its 11 requests on a newly built hosted app** over one double, both candidates: pinned stage progression, `deliverables_ready` false ×6 then true, three downloads byte-identical to localhost mode's. 50 sessions through one instance: no lock entry, no cached bundle, the session id nowhere in the context. **Controls:** the other candidate's downloads differ; over `InMemorySessionStore` the same walk *does* leave a lock and a bundle. | `test_r53_r55_versioned_api.py::TestAFreshAppPerRequestAC18`, `TestNoPerSessionStateR55` (9) | PASS |
| AC18 (R54, R55 a–d) | Over a recording in-memory implementation of the R54 protocol, under the localhost factory with a scripted client: exactly one `load` per reading route and no `get`; commit at the version read, on a copy; a failed stage, a wrong stage and an unknown candidate write nothing; create is two `put`s (version 2); a failed opening turn or second `put` deletes the reservation; if the delete fails too the answer is the store's 503 and the reservation stays. | `TestVersionedStoreProtocolR54`, `TestTwoErrorCodesR53`, `TestOneLoadPerRequestR55`, `TestCommitDisciplineR55`, `TestStoreOutageDuringCreateR55` (31) | PASS |
| AC18 (R62) | Generate requires COMPLETE, renders once, marks, stores no bytes (the item gains one BOOL); a bundle that fails to render is never marked; a session that vanishes before the marker is 404; download answers in v1's order; one render per download; over a non-versioned store the bundle is still cached. | `TestDeliverablesR62` (12) | PASS |
| **AC19** (R54, R55, R58) | Two instances, one session; the second has read when the first commits. Second gets 409 `session_conflict`, `retryable: true`; the stored transcript holds the first answer once and the second not at all; sent again it succeeds. **Control (the one AC19 names):** the same race on a double that ignores conditions ends with both told 200 and the first answer missing, and the test's own detector reports it. Also a lost `select`, and a session deleted mid-request (conflict, not resurrection). | `TestLostUpdateAC19` (5) | PASS |
| **AC20** (R56–R59) | Raw item attributes and DynamoDB types exactly R57's; version 1, +1 per `put`/`replace`, unchanged by the marker and by a lost conflict; `expires_at` = floored clock + TTL over 7 clocks including `.25` and `.999999`; pinned requests and the four expressions; every name and value through a placeholder; the store's calls equal the builders' output; only three client attributes ever looked up during a whole session. At `expires_at` the item is `None` to readers **and still in the table**; all five routes answer 404. 57 invalid items — every R59 way, 12 non-digit forms for each number — each `None`, one fixed log line, 404; unknown extra attributes served. Ids of 0 and 2049+ bytes (five forms): `None`, no-op, `False`, **no client call, no log**; through the API 404 on five routes. Worst case (3 × 4000 four-byte characters) under 64 KB; a further answer, an over-long answer and a hostile candidate id write nothing. **Controls:** one millisecond before expiry the item is served; the valid item the 57 were made from is served; 2048 bytes (three encodings) *does* reach the client; with the shortcut removed the same request is a 503 and a log line. | `test_r56_r60_dynamo_store.py::TestClientProtocolR56`, `TestPinnedRequestsR58`, `TestItemShapeAC20`, `TestExpiryAC20`, `TestInvalidItemsAC20`, `TestImpossibleIdsAC20`, `TestWorstCaseSessionAC20` (125) | PASS |
| AC20, the R59 UTF-8 case (third amendment) | Three ids holding an unpaired surrogate — inside text, alone, at the end of a UUID — are `None`, a no-op and `False` from `load`, `get`, `delete` and `mark_deliverables_generated`, with no client call and no log record; `is_possible_key` is false. The rewritten tests 5 and 6 above carry the 2048-byte control and the outage demonstration on the store. | `TestImpossibleIdsAC20` (18) | PASS |
| **AC38** (R55 (f), R59; third amendment) | `is_session_id` accepts 10,000 `new_session_id()` outputs and rejects 22 forms: upper case (whole and one letter), no hyphens, braces, `urn:uuid:`, trailing `\n`, `\r`, space, NUL, leading space, versions 1 and 5, variants `c` and `7`, a short and a long group, a full-width digit, empty, 2049 bytes, `..`, two surrogate ids. A full match, shown against `re.match` and a `$` anchor. Each rejected id on each of the five routes (raw ASGI, valid bodies): 404 `unknown_session`, `no-store`, **no client call, no record at INFO**, and on a recording versioned store **no `load`** (which the store's own shortcut cannot fake). The surrogate as Function URL events on all five routes. A bad id with an invalid body is still 422; before an unknown deliverable it is `unknown_session`. **Controls:** a well-formed unknown id is exactly one `get_item` (one `load`) and a 404 on each route; with both new barriers removed the surrogate is a 503 and a log line again; localhost answers each id 404 `unknown_session` as v1 and still serves a session stored under a non-canonical id. The empty id cannot be a path parameter and is answered `not_found` by the router (S42). | `test_r55f_session_ids.py` (362) | PASS |
| **AC21** (R53, R60) | 14 failure shapes carrying a marker where AWS puts its text (three throttling and rate codes, access denied with an ARN, missing table, validation, internal, an unrecognized client, two timeouts with an endpoint URL, a connection reset, three bare exceptions). At the store: `StoreUnavailableError` with the module constant, `__cause__` and `__context__` both `None`, the marker absent from the formatted traceback, one fixed WARNING. Through the API: 9 route/operation pairs × 4 kinds — 503, the pinned body, the marker in neither body nor headers nor any record, the table name and session ids in no record, exactly one `STORE_FAILURE_LOG` per failed client call, nothing stored changed. Only the exact code in the exact shape is a condition failure (7 near-misses). **Controls:** the marker *is* in `str()` of the injected exception; the same nine requests through a wrapper that never fails answer 2xx and log nothing. | `TestStoreFailuresR60`, `TestStoreFailuresThroughTheApiAC21` (84) | PASS |
| **AC22** (R61), the double | The contract (42 cases) over the double. The double refuses, **and records**, 19 requests real DynamoDB accepts and R58 does not contain (a third update expression, `REMOVE`, arithmetic instead of `ADD`, `if_not_exists`, other conditions, an unconditional marker, `ReturnValues`, `AttributeUpdates`, list/map/binary values, a null condition), 3 extended reads, 4 inconsistent reads, 2 conditional deletes; has no other operation (11 names). It refuses what DynamoDB refuses (undefined/unused placeholders, malformed values, bad keys, keys outside 1–2048 bytes) as a validation error. Its expressions are restated, not imported. **Controls:** R58's own three requests are accepted; a store sending an unmodelled expression gets a 503 *and* leaves a record — every fixture that hands the double out asserts that record is empty at teardown; the condition-ignoring variant fails four contract cases. | `test_r61_dynamo_double.py` (120) | PASS |
| AC22, the tree and the job | Both trees collect the same 42 contract cases; the Local subclass is empty; the contract names no backend. The tree's refusals and its no-skips rule are **run** (table above). The `dynamodb` job runs `pytest tests_dynamodb` and nothing narrower, has no `continue-on-error` and no `if:`, pins its image to an `x.y.z` tag or a 64-hex digest, hands the tree a loopback endpoint on the published port, uses credentials shaped like no real key and no repository secret, installs `.[dev,hosted]`; the offline job names neither the tree nor the SDK. **Controls:** each reader is shown a narrowed line, a floating image (7 forms), a non-blocking job; the escape-hatch scan and the module-scope import scan each have samples. | `test_dynamodb_suite_wiring.py` (119) | PASS |
| AC22, S40 as ratified (third amendment) | The tree refuses to start, in a subprocess, for `https://127.0.0.1`, `https://localhost`, the CI service name `dynamodb-local` and four other names; a run narrowed by `-m` or `--deselect` is refused; a run narrowed by `-k` alone starts and runs fewer tests than the floor. | `TestTheTreeRefusesToStart` (16) | PASS |
| AC22, "the double and DynamoDB Local disagree on no contract case" | — | `tests_dynamodb/` (51) | **NOT RUN against DynamoDB Local.** 51 passed against a stand-in. |
| **AC23** (R63, R64) | Each event R64 lists, through the handler and through `TestClient` on a copy of the same table (one fixed clock, one fixed next session id): equal status, **equal header dict**, equal decoded body, equal tables afterwards. Both fonts and the archive are base64-flagged and decode to the exact bytes (the archive unzips to three files); a message delivered plain and base64-encoded, ASCII, non-ASCII and with escapes; create with an empty and with a declared-empty body; unknown paths 404 in the R36 shape; 413 from a declared length on a route that reads no body, and from an undeclared body where the body is read, plain and base64. `create_handler`: frozen signature, returns `Mangum` with `lifespan="off"` over a hosted app, table from the mapping, default mapping is `os.environ`, a refused environment builds nothing, an injected client means the default is never built, log levels fixed. `handler` builds once and reuses; a failing build raises every time. **Controls:** the same base64 bytes with the flag off are a 422; a body just under the cap is accepted. | `test_r63_r64_lambda_entry.py::TestEventFidelityAC23`, `TestCreateHandlerR63`, `TestHandlerCachingR63` (47) | PASS |
| AC23, "imported with no AWS SDK" | In a fresh interpreter whose import system refuses `boto3`, `botocore` and `anthropic`: the module imports, a handler over an injected double answers, no SDK and no `uvicorn` is ever loaded, and asking for the default client is what fails. On the syntax tree: the SDK is imported inside `build_dynamo_client` and nowhere else, `mangum` at module scope, no server. `hosting/` is not a package and nothing imports `hosting.…`. **Control:** the blocker is shown to block; five samples of an import guarded at module scope (`try`, `if`, class, `with`, `for`) are seen. | `TestEntryModuleImportsR63` (13) | PASS |
| **AC24** (R65) | A handler built by `create_handler`, driven by events (no HTTP client, so nothing is filtered), root logger lowered to INFO. A full session whose first answer is the marker: **zero records**. Nine refusals a visitor can provoke at will (unknown id, 2049-byte id, traversal, wrong method, invalid and over-size bodies): zero records. A forced store failure: `STORE_FAILURE_LOG` once per failed client call (and twice for the two failed calls of one create), nothing else. A forced exception whose message embeds the marker, the session id and the path: bare 500, **exactly one** record — ERROR, fixed template, `(500, "RuntimeError", locations)`, no `exc_info`, locations matching `file:line in function`, at most six. `str`, `repr` of the exception are never called. Eight class names: logged only if they pass the guard. The application has exactly three log statements (syntax tree); no factory sets a level. **Premise checks (those AC24 names):** the marker is in `str()` of the injected exception; with the `mangum` logger at INFO there are 12 records carrying the path and the session id; with `mangum` unset and the root at its default that line is hidden by inheritance alone, which is why the capture lowers the root; a localhost app behind the same adapter hands the exception — marker, id and path — to the adapter's logger. | `test_r65_hosted_logging.py::TestSuccessPathLogsNothingAC24`, `TestStoreFailureLogsOneFixedLineAC24`, `TestUnexpectedExceptionAC24`, `TestFrameLocations`, `TestTheThreeLogStatementsR65` (35) | PASS |
| AC24, the two guards | The hosted class-name guard and the adapters' give the same verdict on 44 shared names, including v1's BUG-9 cases with and without a suffix; the list exercises both verdicts; the two patterns are separate objects. | `TestClassNameGuardAC24` (46) | PASS |
| **AC25** (R66, R67) | In Chromium, hosted app behind the unchanged `serve()` on 127.0.0.1 with one recording ASGI layer of the test's own. Hosted page shows the R50 text and not the localhost sentence; localhost page the reverse; the two rendered pages differ in that one element and nowhere else. A complete walk — three answers (the first non-ASCII), a choice, generation, a preview, **three downloads by clicking the links** — with no console or page error, served throughout with the hosted headers. **Six POSTs**, each header equal to the SHA-256 of the bytes **the server received**, the two body-less ones equal to the empty digest; Playwright's view of each request equals the server's. No widening at 390, 900 and 1280 through all four stages, and the banner is shown to wrap at 390. With Web Crypto removed before the script runs — `crypto.subtle` absent, and `crypto` absent — the error box says `no_web_crypto`, no retry is offered, and no POST leaves the page or reaches the server. A retried request carries the digest again. **Controls:** a body altered in flight is reported by the same detector; with an init script that removes nothing the POST is sent and signed; for the non-ASCII answer bytes and characters differ and two other digests are shown not to match. | `tests_browser/test_hosted_page.py` (23) | PASS |
| AC25, floor and guard | Floor 74 = collected 74 ≥ defined; `tests/test_browser_suite_wiring.py` green, unedited. Offline half of R66: a POST is answered identically for eight header values (absent, correct, wrong, garbage…) in three modes; no shipped Python mentions the header. | `tests/test_browser_suite_wiring.py` (existing), `tests/test_r66_page_digest.py` (30) | PASS |
| **AC26** (R68, R69) | Import rules on the syntax tree: no adapter in `hosted.py`/`dynamo.py`; `mangum` nowhere under the package and in exactly one shipped module; the AWS SDK in exactly two; the entry module's package imports within the three allowed; nothing under `hosting/` imports an adapter; no server anywhere new. `assemble_app`: referenced by `create_app`, by `create_hosted_app`, and by nothing else in shipped code; `create_hosted_app` called only by `create_handler`. `create_app`'s signature is v1's; `assemble_app` adds three keyword-only mechanisms defaulting to v1; no parameter names a mode. **An app from `assemble_app` given only `create_app`'s arguments answers a 23-request conversation (seven status classes) exactly as one from `create_app`.** No environment variable (seven hosted-looking ones), header (eight) or query turns a localhost app hosted or a hosted app localhost. `serve` refuses three non-loopback hosts for both kinds of app without importing a server. `pyproject.toml`: the `hosted` extra, `mangum` in `dev`, no SDK in `dev`, base dependencies, `testpaths`, mypy scope. No module under `tests/` imports an SDK; the new modules import with every SDK blocked. **Controls:** nine import samples; eight spellings of a third `assemble_app` caller (direct, through the module, aliased, by `getattr`, from a method). | `test_r68_r69_boundaries.py` (56), `TestLocalhostCarriesNoneOfThemR68` (44, counted under AC17) | PASS |
| AC26, "passes with no assertion edited" | A statement about the diff, made in the summary above. | — | PASS |

## Bugs found

### BUG-12 — a hosted app serves the localhost page at `/static/index.html` — FIXED

**Status: fixed in `a766fd9`** (R52 (a), ruled in `637397c`: no file whose
name ends `.html`/`.htm` is served under `/static/` in hosted mode, decided on
the resolved file). The strict expected-failure became a plain test in
`d69aff4`; the reproduction below now gives 404 `not_found`, `no-store`.
The original finding:

**Where:** `draftsmith/web/app.py::assemble_app` mounts the whole static
directory, `index.html` included, for both factories; `web/hosted.py` replaces
only what `GET /` answers.
**Requirement:** R50 — "a hosted page with the localhost banner, or with none,
must be impossible to serve"; AC17 — "Fails if … the localhost sentence can be
served by a hosted app."
**Severity:** low.

```python
>>> from fastapi.testclient import TestClient
>>> from draftsmith.web.hosted import create_hosted_app
>>> from draftsmith.web.store import InMemorySessionStore
>>> r = TestClient(create_hosted_app(InMemorySessionStore())).get("/static/index.html")
>>> r.status_code, r.headers["cache-control"]
(200, 'public, max-age=300, s-maxage=86400')
>>> b"Do not expose this port" in r.content, b"Public demo" in r.content
(True, False)
```

Expected: no URL of a hosted app answers with the localhost posture sentence.
Actual: `/static/index.html` answers 200 with the file exactly as it is on
disk — "Localhost demo — no authentication. Do not expose this port." and no
"do not enter confidential information" — and marks it cacheable, so the edge
would keep it for a day.

Why low: the copy is inert. `index.html` refers to its stylesheet and script
by relative path (`static/styles.css`, `static/app.js`), which from
`/static/index.html` resolve to `/static/static/…` and are 404; the page at
that address is unstyled and has no script, so no visitor can use the demo
there and miss the notice. It is a wrong statement at a guessable public URL,
not a working page without its warning.

Why it is a bug and not a conflict in the spec: R52 allows a `/static/` path to
answer "either the bytes of a file inside the static directory or a 404", so a
404 for this one path in hosted mode satisfies R50, R52 and R66 ("no file is
added, `index.html` … untouched") together. Nothing forces the file to be
served. The PM may still prefer to rule it accepted — see S35.

Marked by `tests/test_r50_r52_hosted_http.py::TestHostedBannerR50::test_ac17_no_hosted_url_serves_the_localhost_sentence`
(strict xfail). Beside it, `test_ac17_the_search_above_requests_real_files`
shows the walk does fetch the seven files, so an empty result would mean
something.

## Mutation check

**Follow-up: the three new rules.** 18 mutants and 2 controls, same method
(scratch copy, the relevant tests, then all of `tests/` if nothing failed).
All 18 killed by the follow-up's tests; the controls survive.

| # | Req | Mutant (one change) | File | Result | First test to fail |
| --- | --- | --- | --- | --- | --- |
| N01 | R52a | HTML check on the raw request string instead of the resolved file | `web/hosted.py` | killed | `test_ac17_every_spelling_of_index_html_is_a_404_in_hosted_mode[all-encoded]` |
| N02 | R52a | HTML check on the decoded request path instead of the resolved file | `web/hosted.py` | killed | `test_ac17_the_rule_is_on_the_file_served_not_on_the_name_asked_for` |
| N03 | R52a | `.htm` not covered | `web/hosted.py` | killed | `test_ac17_html_files_in_a_static_dir_copy_are_404_and_styles_css_is_200` |
| N04 | R52a | suffix compared case-sensitively | `web/hosted.py` | killed | `test_ac17_html_files_in_a_static_dir_copy_are_404_and_styles_css_is_200` |
| N05 | R52a | the no-HTML mount never installed | `web/hosted.py` | killed | `test_ac17_every_spelling_of_index_html_is_a_404_in_hosted_mode` |
| N06 | R52a | only the name `index.html` refused | `web/hosted.py` | killed | `test_ac17_html_files_in_a_static_dir_copy_are_404_and_styles_css_is_200` |
| N07 | R52b | `redirect_slashes` left on | `web/hosted.py` | killed | `test_ac17_a_trailing_slash_miss_is_a_404_with_no_location[create]` |
| N08 | R52b, R68 | redirects switched off for localhost too (in `assemble_app`) | `web/app.py` | killed | `test_ac17_control_localhost_still_redirects` |
| N09 | R55f | `match` instead of `fullmatch` | `web/store.py` | killed | `test_ac38_a_malformed_id_is_rejected[long-group]` |
| N10 | R55f | `$` anchor (trailing newline accepted) | `web/store.py` | killed | `test_ac38_a_malformed_id_is_rejected[trailing-newline]` |
| N11 | R55f | version nibble unchecked | `web/store.py` | killed | `test_ac38_a_malformed_id_is_rejected[version-1]` |
| N12 | R55f | variant nibble unchecked | `web/store.py` | killed | `test_ac38_a_malformed_id_is_rejected[variant-7]` |
| N13 | R55f | upper case accepted (`re.IGNORECASE`) | `web/store.py` | killed | `test_ac38_a_malformed_id_is_rejected[one-upper-letter]` |
| N14 | R55f | id check placed after the store call | `web/api.py` | killed | `test_ac38_each_rejected_id_on_each_route_is_404_with_no_call_and_no_log` |
| N15 | R55f | id check removed | `web/api.py` | killed | `test_ac38_each_rejected_id_on_each_route_is_404_with_no_call_and_no_log` |
| N16 | R59 | `errors="replace"` restored in `is_possible_key` | `web/dynamo.py` | killed | `test_ac20_an_id_that_cannot_be_a_key_is_absent_with_no_call_and_no_log[lone-low-surrogate]` |
| N17 | R59 | a non-UTF-8 id treated as possible | `web/dynamo.py` | killed | same |
| N18 | R55f, R68 | the id check applied in localhost mode too | `web/api.py` | killed | `test_ac38_localhost_has_no_id_check` |
| C04 | — | CONTROL: `is_html_file` computes the name in two steps | `web/hosted.py` | survived (as it must) | — |
| C05 | — | CONTROL: `is_session_id` written as `bool(…)` | `web/store.py` | survived (as it must) | — |

N14 is the one a client-side check alone would not have caught for every id:
for an id over 2048 bytes or with a surrogate the store's own shortcut also
makes no client call. It is killed by the ids the store would look up
(upper case and the rest) and, independently, by the recording store's
"no `load`" assertion.

**First pass:**

68 mutants, one change each, applied to a scratch copy of the tree (the
working copy was never edited) and run against the tests for the module
changed, then against all of `tests/` if nothing failed. 61 are in the
application (`M`), 6 in the CI workflow and the DynamoDB tree's own guard
(`W`), 1 in packaging (`P`); 3 cosmetic controls (`C`) must survive.

**Survivors, and what was done.**

- **M45 — `boto3` imported at module scope of the entry module, inside
  `try`/`except ImportError`.** Survived. Every behavioural check passes where
  the SDK is absent, and my two syntax-tree checks looked only at the module's
  top-level statements, so an import one level down inside a `try` was not
  "module scope" to them. This is the project's characteristic defect in my
  own test. Fixed: `module_scope_imports` now reports any import outside a
  function body, with five samples (`try`, `if`, class, `with`, `for`); the
  same blind spot was in the DynamoDB tree's guard and is fixed there too.
  Re-run: killed. (For the reviewer: the v1 scan at
  `tests/test_r40_r41_adapters.py:256` says "top level only" and has the same
  property for the adapters. It is not mine to edit.)
- **M49 — the containment layer placed outside the header layer.** Survived.
  Through the whole app the framework's own handler always answers first, so
  the order of the two layers is unobservable — and with it R51's "the
  last-resort 500". Fixed with a unit test on `hosted_outermost` itself: given
  an inner app that raises before sending anything, the 500 must carry the
  four headers and `no-store`. Re-run: killed.
- **M61 — the default client given `max_attempts` (two retries) instead of
  `total_max_attempts` (two attempts).** Survives offline, by design: the PM
  placed this in `tests_dynamodb/`. Applied there, two tests fail
  (`…carries_the_pinned_timeouts_and_attempts`,
  `…two_including_the_first`). A read timeout of 60 s is killed there too,
  and so is a store mutant (`#version >= :expected`) through the real client.

| # | Req | Mutant (one change) | File | Result | First test to fail |
| --- | --- | --- | --- | --- | --- |
| M01 | R48 | provider lock: the hosted factory takes its client from provider selection (the environment) | `web/hosted.py` | killed | `test_ac16_the_engine_client_is_the_demo_client_whatever_the_environment` |
| M02 | R48 | provider lock: demo client unless the provider variable is set | `web/hosted.py` | killed | `test_ac16_the_engine_client_is_the_demo_client_whatever_the_environment` |
| M03 | R49 | hosted_settings accepts a set API key | `web/hosted.py` | killed | `test_ac16_all_four_violations_are_named_and_no_sentinel_appears` |
| M04 | R49 | hosted_settings accepts a whitespace-only model (strips before testing) | `web/hosted.py` | killed | `test_ac16_a_set_model_or_key_is_refused_whitespace_included` |
| M05 | R49 | provider comparison made case-insensitive (Fixture accepted) | `web/hosted.py` | killed | `test_ac16_a_provider_other_than_fixture_is_refused` |
| M06 | R49 | table name matched with ^...$ instead of a full match (trailing newline accepted) | `web/hosted.py` | killed | `test_ac16_a_malformed_table_name_is_refused` |
| M07 | R49 | the config error echoes the model variable's value | `web/hosted.py` | killed | `test_ac16_all_four_violations_are_named_and_no_sentinel_appears` |
| M08 | R49 | only the first violation is reported | `web/hosted.py` | killed | `test_ac16_all_four_violations_are_named_and_no_sentinel_appears` |
| M09 | R50 | banner check accepts a page without the localhost element | `web/hosted.py` | killed | `test_ac17_a_page_that_cannot_be_made_hosted_builds_no_app` |
| M10 | R50 | banner check no longer refuses a page that already carries the hosted element | `web/hosted.py` | killed | `test_ac17_a_page_that_cannot_be_made_hosted_builds_no_app` |
| M11 | R51 | no Cache-Control at all on error responses (no-store missing from an API error) | `web/hosted.py` | killed | `test_ac17_every_response_class_carries_exactly_its_headers` |
| M12 | R51 | a static 404 is marked cacheable (status no longer consulted) | `web/hosted.py` | killed | `test_ac17_every_response_class_carries_exactly_its_headers` |
| M13 | R51 | cacheable for any path that merely contains /static/ | `web/hosted.py` | killed | `test_r51_no_other_path_is_cacheable_whatever_the_status` |
| M14 | R51 | X-Robots-Tag dropped from the hosted headers | `web/hosted.py` | killed | `test_ac17_every_response_class_carries_exactly_its_headers` |
| M15 | R55/R58 | replace loses its condition (sends the unconditional put) | `web/dynamo.py` | killed | `test_r58_the_store_sends_exactly_what_the_builders_build` |
| M16 | R57 | the version is not incremented (ADD 0) | `web/dynamo.py` | killed | `test_r58_put_has_no_condition_key_at_all` |
| M17 | R59 | expires_at is not checked on read | `web/dynamo.py` | killed | `test_ac20_at_expires_at_the_item_is_gone_to_readers_but_still_in_the_table` |
| M18 | R59 | an item is still served at exactly expires_at (<= became <) | `web/dynamo.py` | killed | `test_ac20_at_expires_at_the_item_is_gone_to_readers_but_still_in_the_table` |
| M19 | R57 | expires_at rounds the clock instead of flooring it | `web/dynamo.py` | killed | `test_ac20_expires_at_is_the_clock_floored_plus_the_ttl` |
| M20 | R60 | the client's exception text is logged | `web/dynamo.py` | killed | `test_r60_without_the_shortcut_such_an_id_would_have_been_an_outage` |
| M21 | R60 | the store's exception message names the table | `web/dynamo.py` | killed | `test_r60_any_client_failure_becomes_unavailable_with_the_constant_message` |
| M22 | R53/R60 | the 503 body passes the store's own message through | `web/api.py` | killed | `test_r53_an_unavailable_store_is_503_with_the_pinned_body_whatever_it_said` |
| M23 | R59/R60 | the impossible-id shortcut is removed (every id is 'possible') | `web/dynamo.py` | killed | `test_ac20_an_id_that_cannot_be_a_key_is_absent_with_no_call_and_no_log` |
| M24 | R59 | the key bound is off by one (2048 bytes no longer reaches the client) | `web/dynamo.py` | killed | `test_ac20_control_an_id_inside_the_bound_does_reach_the_client` |
| M25 | R59 | an item whose payload is for another session is served | `web/dynamo.py` | killed | `test_ac20_an_invalid_item_is_absent_logged_once_and_a_404` |
| M26 | R59 | a marker that is not a BOOL is tolerated | `web/dynamo.py` | killed | `test_ac20_an_invalid_item_is_absent_logged_once_and_a_404` |
| M27 | R58 | the read is not strongly consistent | `web/dynamo.py` | killed | `test_r58_get` |
| M28 | R60 | a failed condition in replace is reported as an outage, not a conflict | `web/dynamo.py` | killed | `test_ac20_the_version_is_1_then_plus_one_per_put_or_replace` |
| M29 | R62 | the deliverables marker is ignored on download | `web/api.py` | killed | `test_r55a_nothing_is_remembered_from_an_earlier_request` |
| M30 | R62 | generate marks without rendering first | `web/api.py` | killed | `test_r62_generate_renders_once_marks_and_stores_no_bytes` |
| M31 | R62 | generate ignores a marker call that reports the session gone | `web/api.py` | killed | `test_r62_a_session_that_vanishes_before_the_marker_is_unknown` |
| M32 | R55a | a route reads the session twice (get, then load) | `web/api.py` | killed | `test_r55a_every_route_that_reads_a_session_loads_exactly_once` |
| M33 | R55e | the versioned commit takes the per-session lock (state kept in the process) | `web/api.py` | killed | `test_ac18_fifty_sessions_leave_no_lock_and_no_cached_bundle` |
| M34 | R55b | the engine is handed the stored object, not a copy | `web/api.py` | killed | `test_r55b_the_engine_runs_on_a_copy_and_commits_at_the_version_read` |
| M35 | R55d | a failed create no longer deletes its reservation | `web/api.py` | killed | `test_r53_an_unavailable_store_is_503_with_the_pinned_body_whatever_it_said` |
| M36 | R53 | session_conflict is answered as not retryable | `web/api.py` | killed | `test_r53_a_conflict_is_409_with_the_pinned_body` |
| M37 | R65 | the Mangum logger is left at INFO (not in QUIET_LOGGERS) | `hosting/lambda_handler.py` | killed | `test_r63_it_fixes_the_log_level` |
| M38 | R65 | create_handler does not call configure_logging() | `hosting/lambda_handler.py` | killed | `test_r63_it_fixes_the_log_level` |
| M39 | R65 | the escaped exception's message is logged in place of its class name | `web/hosted.py` | killed | `test_ac24_an_escaped_exception_is_one_sanitized_record_and_a_bare_500` |
| M40 | R65 | the class-name guard is bypassed (raw class name logged) | `web/hosted.py` | killed | `test_ac24_the_class_name_is_logged_only_if_it_looks_like_one` |
| M41 | R65 | the escaped exception is re-raised into the adapter after being logged | `web/hosted.py` | killed | `test_ac24_an_escaped_exception_is_one_sanitized_record_and_a_bare_500` |
| M42 | R65 | the hosted guard drifts from the adapters' (uniform-case run check dropped) | `web/hosted.py` | killed | `test_ac24_the_class_name_is_logged_only_if_it_looks_like_one` |
| M43 | R63 | the handler is rebuilt on every invocation | `hosting/lambda_handler.py` | killed | `test_r63_the_handler_is_built_on_first_invocation_and_reused` |
| M44 | R63 | Mangum's lifespan left at auto | `hosting/lambda_handler.py` | killed | `test_r63_it_returns_the_adapter_over_a_hosted_app` |
| M45 | R63 | boto3 imported at module scope | `hosting/lambda_handler.py` | **survived at first**; killed after the scan was fixed | `test_r63_the_sdk_is_imported_inside_build_dynamo_client_and_nowhere_else` |
| M46 | R63 | the default client is built even when one is injected | `hosting/lambda_handler.py` | killed | `test_r63_control_an_accepted_environment_builds_the_default_client_once` |
| M47 | R69 | assemble_app called from a third place (create_app_from_env) | `web/provider.py` | killed | `test_ac26_assemble_app_is_called_by_the_two_factories_and_by_nothing_else` |
| M48 | R68 | create_app delegates with the hosted page mechanism switched on (page=b'') | `web/app.py` | killed | `test_ac26_given_only_create_apps_arguments_it_answers_exactly_as_create_app` |
| M49 | R51/R65 | containment placed outside the header layer | `web/hosted.py` | **survived at first**; killed after a test was added | `test_r51_a_500_made_by_the_outside_layers_themselves_carries_the_headers` |
| M50 | R66 | the body sent is not the bytes that were digested | `web/static/app.js` | killed | `test_six_posts_each_with_the_digest_of_the_bytes_the_server_received` |
| M51 | R66 | without Web Crypto the POST is sent unsigned instead of refused | `web/static/app.js` | killed | `test_the_error_box_says_no_web_crypto_and_no_post_is_sent` |
| M52 | R66 | the digest is upper-case hexadecimal | `web/static/app.js` | killed | `test_six_posts_each_with_the_digest_of_the_bytes_the_server_received` |
| M53 | R66 | a POST without a body sends no header | `web/static/app.js` | killed | `test_six_posts_each_with_the_digest_of_the_bytes_the_server_received` |
| M54 | R47 | create_hosted_app grows a client parameter | `web/hosted.py` | killed | `test_r47_the_signature_is_exactly_the_pinned_one` |
| M55 | R62 | the versioned generate path caches the bundle in the process | `web/api.py` | killed | `test_ac18_fifty_sessions_leave_no_lock_and_no_cached_bundle` |
| M56 | R62 | readiness over a versioned store is read from process memory | `web/api.py` | killed | `test_r62_readiness_is_the_stored_marker_in_every_view` |
| M57 | R60 | a failed condition on the marker is reported as success | `web/dynamo.py` | killed | `test_ac20_marking_an_unknown_id_returns_false_and_creates_no_item` |
| M58 | R60 | the invalid-item log line carries the session id | `web/dynamo.py` | killed | `test_ac20_an_invalid_item_is_absent_logged_once_and_a_404` |
| M59 | R59 | version 0 is accepted as a valid item | `web/dynamo.py` | killed | `test_ac20_an_invalid_item_is_absent_logged_once_and_a_404` |
| M60 | R58 | the marker also refreshes the expiry | `web/dynamo.py` | killed | `test_r58_the_four_expressions` |
| M61 | R63 | the default client allows two retries (max_attempts) instead of two attempts | `hosting/lambda_handler.py` | survives offline **by design**; killed in `tests_dynamodb/` | `test_r63_the_default_client_carries_the_pinned_timeouts_and_attempts`, `test_r63_at_most_two_attempts_means_two_including_the_first` |
| C01 | - | a local variable renamed in hosted_page | `web/hosted.py` | survived (as it must) | — |
| C02 | - | a docstring reworded in dynamo.py | `web/dynamo.py` | survived (as it must) | — |
| C03 | - | two independent statements reordered in create_handler | `hosting/lambda_handler.py` | survived (as it must) | — |
| P01 | R69 | pyproject.toml: boto3 added to the dev extra | `pyproject.toml` | killed | `test_r69_boto3_and_the_other_sdk_are_not_in_dev` |
| W01 | R61 | ci.yml: the dynamodb job made non-blocking | `.github/workflows/ci.yml` | killed | `test_ac22_the_dynamodb_job_is_blocking` |
| W02 | R61 | ci.yml: the DynamoDB Local image floats on latest | `.github/workflows/ci.yml` | killed | `test_ac22_the_image_is_pinned_to_an_explicit_version_or_digest` |
| W03 | R61 | ci.yml: the dynamodb job deselects part of the tree | `.github/workflows/ci.yml` | killed | `test_ac22_a_dynamodb_job_runs_the_whole_tree` |
| W04 | R61 | ci.yml: the endpoint handed to the tree is not loopback | `.github/workflows/ci.yml` | killed | `test_ac22_the_job_gives_the_tree_a_loopback_endpoint_on_the_published_port` |
| W05 | R61 | tests_dynamodb/conftest.py: a skip is left a skip | `tests_dynamodb/conftest.py` | killed | `test_ac22_a_skip_of_any_kind_is_reported_as_a_failure` |
| W06 | R61 | tests_dynamodb/endpoint.py: any host containing 127.0.0.1 is called loopback | `tests_dynamodb/endpoint.py` | killed | `test_ac22_anything_else_is_refused` |

## Spec flags for the pm-planner (continuing S1–S34)

Rulings (third amendment, `637397c`), and what the follow-up did with each:

| Flag | Ruling | Follow-up |
| --- | --- | --- |
| S35 / BUG-12 | R50 stands for every URL; new R52 (a): no HTML under `/static/` in hosted mode, decided on the resolved file | Fixed (`a766fd9`); tested (AC17 rows) |
| S36 | New R55 (f): only `new_session_id()`-form ids reach a versioned store; R59 adds the UTF-8 case as a second barrier; AC38 | Fixed (`7f9bef5`); tested (AC20, AC38 rows) |
| S37 | Process rule: intermediate commits may be red on the zero-known-bugs test only, because of such a marker; the merged head must pass in full | The head passes in full |
| S38 | No change; A27 names the key bounds among DynamoDB Local behaviours nothing relies on | Nothing asserts them in `tests_dynamodb/` |
| S39 | New R52 (b): no redirects in hosted mode; a trailing-slash miss is 404 | Fixed (`d5248b1`); tested (AC17 row) |
| S40 | Ratified as written | Asserted explicitly (AC22 row) |
| S41 | The ceiling table now says at most two failed store calls per request | Nothing to test |

**S42 (new) — AC38 says every rejected id on every route is 404
`unknown_session`; for the empty id that cannot hold, and the answer is
`not_found`.** An empty string cannot be a `{session_id}` path parameter: the
route pattern needs at least one character, so `/api/sessions/` and
`/api/sessions//messages` match no route and the router answers 404
`not_found` (in hosted mode now without a redirect, R52 (b)). The property that
matters holds — 404, no client call, no `load`, no log record — and that is
what the test asserts for it; only the error code differs. One word in AC38
("404 `unknown_session`, or `not_found` for an id that cannot be a path
parameter") would make the criterion true as written. No code change is
suggested.

The first pass's flags, as raised:

**S35 — R50 and R52 meet at `/static/index.html` (BUG-12).** *Ruled: R52 (a); fixed.* R50 says a hosted
page with the localhost banner must be impossible to serve; R52 says a static
path serves the bytes of a file in the directory, or a 404; R66 says nothing
is added to the directory and `index.html` is untouched. The code can satisfy
all three (404 for that path in hosted mode), which is why I filed a bug. If
the ruling is instead that `/static/index.html` is acceptable — it is inert —
then R50's parenthesis and AC17's last clause need "`GET /`" written into them,
and I will turn the expected-failure into a test that pins the accepted
behaviour, including that the copy stays inert.

**S36 — R59's definition of "an id that cannot be a key" is a list of two, and
there is a third.** *Ruled: R55 (f) and the R59 UTF-8 case; fixed.* A string containing an unpaired surrogate has no UTF-8
encoding at all. `is_possible_key` counts its bytes with `errors="replace"`,
calls it possible, and it reaches the client:

```python
>>> handler(function_url_event("GET", "/api/sessions/abc\ud800def"), None)["statusCode"]
503          # and one STORE_FAILURE_LOG record
```

That is exactly the outcome amended R60 says an impossible id must not have —
"neither a retryable 503 nor a log line that any visitor could trigger at
will". I did not file it as a bug, for two reasons: R59 enumerates the cases
and the code satisfies the enumeration; and whether a visitor *can* deliver
such a path is live-only. Through uvicorn they cannot (the path is decoded
with replacement). Through a Function URL it depends on what the platform
does with `%ED%A0%80`, which is A27's "canned events match what AWS sends".
One line in R59 ("or is not encodable as UTF-8") and one in `is_possible_key`
would close it either way. I wrote no test for it, since the spec does not
say which answer is right.

**S37 — an open bug turns an unrelated existing test red, and the tester can
touch neither side.** *Ruled: a process rule under Dependencies → Ordering.* The project's idiom for an open defect is a strict
expected-failure naming it; `test_t14_the_zero_known_bugs_claim_holds` reads
those markers and compares them with `docs/CASE-STUDY.md`. So from the commit
that marks BUG-12, `tests/` has one failure by construction, in all three
interpreters, and the offline CI job will be red until BUG-12 is fixed or
ruled on. That is arguably the guard doing its job. But the standing rule
"every commit leaves `tests/` passing, strict expected-failures aside" cannot
be met in an increment that finds a bug. Either the rule should say so, or
the case study's claim should be scoped to a release.

**S38 — the PM's "if DynamoDB Local enforces it, show it" could not be
decided, so nothing asserts it.** *Ruled: no change; recorded in A27.* The double refuses a key of 0 or more than
2048 bytes (AWS documents the bound), and that is tested as the double's own
behaviour. I first wrote it as a case of the shared contract; the stand-in
server does not enforce it on reads, and I cannot know from here whether
DynamoDB Local does. In a tree that allows no skip and no expected-failure, an
assertion about a third-party server that I cannot run is a red blocking job
waiting to happen, and the store never sends such a key, so nothing about the
store depends on the answer. It is therefore outside the contract. The other
direction — every id the store calls possible *is* storable — is in the
contract, because the shortcut is only safe if that holds. If the first CI
run is green and the PM wants the bound shown, it is six lines in
`tests_dynamodb/`.

**S39 — `GET /static` (no trailing slash) redirects to an absolute URL built
from the `Host` header.** *Ruled: R52 (b); fixed.* Behind CloudFront with the managed
`AllViewerExceptHostHeader` policy (R78) the host the function sees is the
Function URL's, so the 307 would send a browser to the Function URL, which
refuses unsigned requests. No requirement covers it, the response is
`no-store`, and nothing links there. Noted for increment 7's smoke check.

**S40 — two decisions of mine in the DynamoDB tree's guard, for ratification.** *Ratified.*
R61 says "a loopback endpoint". I accept `http://` only (not `https://`), and
decide "loopback" by spelling — an IP literal or the literal `localhost`, with
no name resolved. Both are stricter than the sentence requires; both remove a
way for the tree to reach somewhere it should not. And the floor counts tests
*selected*, so `-m` and `--deselect` are refused as well as a shrunken tree;
`-k` alone is exempt, mirroring the browser tree.

**S41 — R55 (d) names an outcome the spec's ceiling table words differently.** *Ruled: the table now says two.*
The table says "one fixed line per failed store call (at most three in a
request)". The most I could produce is two (create: the second `put` fails,
then the cleanup `delete` fails). If "three" is a bound rather than a claim it
is harmless; if it is a claim, I could not find the third.

## Notes on things I deliberately did not assert

The PM's list, each left alone in `tests/`:

- R65's two residuals — an exception after a response has started, and one
  raised by Mangum outside the app. Not asserted either way.
- The function's platform log level (increment 7, live only).
- `build_dynamo_client()`'s effective timeouts and attempts: asserted in
  `tests_dynamodb/` only. `tests/` pins the four module constants and nothing
  more.
- DynamoDB's rejection of an impossible key: `tests/` shows the store makes no
  call; see S38 for why `tests_dynamodb/` does not show the rest.
- The real Function URL event shape; and no 304 was added to R64's list.
- The DynamoDB Local image tag: only the job starting proves it. The guard
  checks that it is *a* pin, not that it exists.
- Web Crypto on a real insecure origin: removed by script in the browser test,
  in the two forms a page can meet.
- **Mangum's `DeprecationWarning`** ("There is no current event loop", from
  `mangum/adapter.py`, on construction on Python 3.12 and 3.13). It is the
  library's. It appears as one warning in the run summary; the suite sets no
  `filterwarnings = error` and none of my tests turns warnings into failures.
  A run with `-W error` would fail on it, and that would not be a defect here.

And three of my own:

- Offline tests open no connection off the machine. The DynamoDB tree's guard
  does bind loopback sockets — a throwaway `http.server` on `127.0.0.1` and a
  port that is bound and freed — to exercise "answering" and "not answering".
- The 44-name agreement between the two class-name guards is agreement on that
  list, not equivalence of two regular expressions.
- `tests/test_r66_page_digest.py` checks three string constants in `app.js`
  and says so. That the page behaves is shown only in the browser tree.

One observation from the follow-up, not a flag: a `HEAD` answered 404
through the Lambda adapter carries the R36 body, because the app writes it and
Mangum passes it on (an HTTP server would drop it; CloudFront drops it for
`HEAD`). This is v1's behaviour and no requirement speaks to it; the R52 (b)
tests accept either an empty body or the R36 body for `HEAD`.

## For the coder

Nothing has to change for the two non-offline trees to run in CI.

- BUG-12 and S36 were done (`a766fd9`, `7f9bef5`, `d5248b1`). Nothing is
  open.
- `create_handler` offers no way to inject a clock, and two tests had to set
  the store's private `_clock` to compare two handlers deterministically
  (`on_one_clock` in `tests/test_r63_r64_lambda_entry.py`). The signature is
  frozen, so this is an observation, not a request.

## How to run

```bash
python3 -m pip install -e ".[dev]"
python3 -m ruff check .                               # clean
python3 -m mypy                                       # clean, 38 files
python3 -m pytest -m "not live_eval"                  # 4078 passed, 6 skipped, 4 deselected
```

The browser tree (needs Playwright and Chromium):

```bash
python3 -m pytest tests_browser                       # 74 passed
```

The DynamoDB tree (needs the `hosted` extra and DynamoDB Local on loopback):

```bash
python3 -m pip install -e ".[dev,hosted]"
DRAFTSMITH_DYNAMODB_ENDPOINT=http://127.0.0.1:8000 \
AWS_ACCESS_KEY_ID=notarealkey AWS_SECRET_ACCESS_KEY=notarealsecret AWS_DEFAULT_REGION=us-east-1 \
python3 -m pytest tests_dynamodb                      # 51 collected; exit 4 if the endpoint is missing,
                                                      # not loopback, or not answering within 60 s
```

Its last line names the server that answered ("…which identifies itself as:
…"), so a log shows what the contract actually ran against.
