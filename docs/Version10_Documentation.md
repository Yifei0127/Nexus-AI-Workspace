# Nexus — Version 10

## Enterprise security, scalability and validation

**ITC6250 — Interactive System Design and Web Development**
Group AI-LCNC2 — Ghipbumm Choi, Sumukh Sachin Pitre, Yifei Huang
December 2026

---

## 1. Where Version 10 starts

Versions 3 to 5 built Nexus as a four-tier application: a browser front end, a FastAPI application tier, a data access tier of plugins and repositories, and a database that runs on either SQLite or Supabase. Versions 6 to 8 rebuilt parts of it on low-code platforms. Version 9 returned to hand-written HTML, CSS and JavaScript and added the *Needs attention* panel.

At the end of Version 9, Nexus worked, and it worked for exactly one person. There was one user row, one shared API key, and no way to express that a dashboard should be able to read but not delete. Service tokens sat in the database in clear text, with a note in the source saying they would need encrypting before deployment. Nothing bounded how fast a client could call. There were no automated tests.

Version 10 closes those gaps. The through-line is that none of it required re-architecting: the four-tier split made each change land in one place, which is the argument the tiered design was making in Version 3 and is the first time it has been tested properly.

---

## 2. Week 12 use case

**The reporting dashboard that must not be able to delete anything.**

Ghipbumm's team lead wants a wall display showing outstanding work across the connected services — overdue items, what is due today, how much is open per source. It refreshes every thirty seconds and it is mounted on a screen in a shared room, so anyone walking past can see it, and the machine driving it is not locked.

Before Version 10 this could not be built safely. There was one API key, and that key could do everything: create, edit, delete, clear the cache, run a sync that spends the team's model quota. Putting it on an unattended machine in a shared room meant putting full write access there.

In Version 10 the dashboard gets its own key with the `viewer` role:

```
NEXUS_API_KEYS=admin:ghipbumm@nexus.app:<key>,viewer:dashboard@nexus.app:<key>
```

The viewer key reads items, plugins, history and metrics. It cannot create, edit, delete, sync, ask a question or clear the cache. If the display is left showing the key in a console, or someone copies it off the screen, the worst they can do is read — and read only the rows belonging to `dashboard@nexus.app`. Its request allowance is 60 a minute, which is ample for a thirty-second refresh and not enough to be useful as an engine for scraping.

This is the use case the role model was designed against, and it is why the roles are ordered rather than arbitrary: there was no requirement for a role that may delete but not read.

**A second case that drove tenant isolation.** The same mechanism makes the November demonstration safe. Three team members each hold a key issued to their own email, so what Yifei creates while testing does not appear in Sumukh's list during a presentation — which, before Version 10, it did.

---

## 3. Security features

Each feature below lists what it does, why it was chosen, and what was rejected.

### 3.1 Role-based access control

**What.** Every API key carries one of three roles. Each route declares the minimum role that may call it, next to the route itself:

```python
viewer = Depends(require_role(Role.VIEWER))
member = Depends(require_role(Role.MEMBER))
admin  = Depends(require_role(Role.ADMIN))

@app.get("/api/items")
def read_items(principal: Principal = viewer): ...

@app.post("/api/items", status_code=201)
def create_item(payload: ItemCreate, principal: Principal = member): ...

@app.delete("/api/items/{item_id}", status_code=204)
def delete_item(item_id: int, principal: Principal = admin): ...
```

| Role | May do |
| --- | --- |
| `viewer` | Read items, plugins, history, preferences, metrics |
| `member` | Everything a viewer may, plus create, edit, replace, sync, ask |
| `admin` | Everything a member may, plus delete, clear the cache, read the audit trail and the user list |

**Why these boundaries.** Two decisions are worth defending rather than assuming.

*Deletion is admin, while every other item operation is member.* Deletion is the only action here that cannot be undone — an item marked done is recoverable, a deleted row is not. It is held above the work people do every day for that reason alone.

*Asking a question is member, not viewer, even though it only reads.* A question can trigger a sync and a language-model call, so it spends a shared third-party quota. A read-only key should not be able to spend the team's quota.

**What was rejected.** A permission matrix — a table of role against operation — is more flexible and was not used. Three ordered roles cover every operation this API exposes, and an ordering is one comparison rather than a table that has to be kept in step with the routes as they change. The trade is recorded in `security.py`: if a requirement ever appears that an ordering cannot express, `require_role` is the only function that changes.

**Verified by.** `test_viewer_cannot_write`, `test_member_cannot_delete`, `test_member_cannot_read_the_audit_trail`, `test_admin_can_delete`, `test_roles_are_ordered`.

### 3.2 Tenant isolation

**What.** Each key is issued to an email, and the rows a request sees are that user's rows. Another tenant's item is invisible in a list and returns 404 by id.

**How, and why it was almost free.** The schema has carried a `user_id` on `work_items`, `oauth_tokens` and `query_history` since Version 4, and every repository query has filtered on it. What was missing was a `user_id` that varied by caller — `current_user_id()` always returned the same local row. The whole of isolation at the API tier is now one function:

```python
def _user_id(principal: Principal) -> int:
    user = users.ensure(principal.email, role=principal.role.value)
    return int(user["id"])
```

That this was a four-line change rather than a rewrite is the clearest evidence the tier boundaries were drawn in the right place.

**404, not 403.** Fetching another tenant's item by id returns 404. Returning 403 would confirm that the id exists, which turns the route into a way of counting how much other people have. The distinction is tested, not just intended.

**Admin does not cross tenants.** The obvious mistake when adding an admin role is to let it see everything. Here, a higher role grants more *operations*, not other people's *data* — the two axes stay independent. `test_admin_role_does_not_cross_tenants` exists because this is the kind of thing that is true when written and quietly stops being true later.

**Verified by.** `test_one_tenant_cannot_list_anothers_items`, `test_another_tenants_item_is_404_not_403`, `test_another_tenants_item_cannot_be_modified`, `test_admin_role_does_not_cross_tenants`, `test_each_key_resolves_to_its_own_user`.

### 3.3 Encryption of service tokens at rest

**What.** OAuth access and refresh tokens are encrypted with Fernet before they are written, and decrypted on read. `backend/data_access/crypto.py`.

**The threat being addressed, precisely.** Not an attacker who has compromised the running server — that process has to decrypt tokens to use them, and nothing here stops it. The threat is a copy of the database leaking *without* the application: a dump committed by mistake, a backup file, a table exported to debug something, reused hosted-database credentials. In all of those the key is not in the copy, and tokens that would otherwise grant access to someone's mail are unreadable.

This project came close to exactly that in Version 5, when the Supabase connection string — which contains the password — was pasted into a terminal, a chat message, and nearly a configuration file.

**Why Fernet.** AES-128-CBC with an HMAC-SHA256 tag and a random IV per message, from the reviewed `cryptography` package. Two properties matter here. It is *authenticated*, so a row altered in the database fails to decrypt rather than returning altered plaintext. It is *not deterministic*, so the same token encrypted twice gives different ciphertext — without which someone holding the database could tell that two users had connected with the same credential, and could recognise a token they had seen before, without decrypting anything.

**Two decisions that look like compromises and are deliberate.**

*With no key configured, values are stored in clear text and a warning is logged.* Refusing to start would mean the project could not be run or marked without a key being distributed, and the plugins currently hold fixture placeholders rather than real credentials. The warning, and the `token_encryption` field on `/api/health`, make the state visible rather than silent.

*Decryption accepts an unencrypted value and returns it unchanged.* A database written by Version 9 holds clear text, and a read path that raised on it would make the upgrade a migration rather than a deployment. Every encrypted value carries an `enc:v1:` prefix, so "is this encrypted" is a string test and never a guess at whether arbitrary bytes happen to parse.

**What is not encrypted, and why.** `expires_at`, `scopes` and the service name stay readable. They are not secrets, and leaving them in clear text means a query can find tokens about to expire, or every token holding a given scope, without decrypting every row.

**Verified by.** Thirteen tests in `test_encryption.py`, including `test_no_token_appears_anywhere_in_a_database_dump`, which dumps every value in every table and asserts the token is in none of them — which also catches a token leaking into the audit trail, the query history or the response cache.

### 3.4 Rate limiting

**What.** A fixed sixty-second window per API key, with the allowance set per role: 240 for admin, 120 for member, 60 for viewer, each overridable from the environment. Refusals return 429 with `Retry-After`; every response carries `X-RateLimit-Limit` and `X-RateLimit-Remaining`.

**Why it is at the boundary.** A question asked of Nexus can fan out into calls to several external services and one model call. A client in a retry loop therefore does not merely load this server — it burns a shared third-party quota the whole team depends on. Rejecting at the boundary stops that before any plugin or model call is made.

**Why by key, not by IP address.** Several clients can sit behind one address. Throttling by address would let one noisy client exhaust the allowance of everyone behind the same proxy.

**Why a fixed window.** A sliding window is fairer — a fixed window permits a burst of up to twice the limit across a boundary — but it needs a timestamp list per caller. At this scale the simpler structure is easier to reason about and to demonstrate. The choice is recorded in the module rather than left to be rediscovered.

**Health is never throttled.** Rate-limiting the endpoint that reports whether the service is alive would turn a load spike into a false outage alarm.

**Verified by.** Ten tests in `test_rate_limit.py`. The counter is tested with an injected clock, so crossing a window boundary does not require sleeping for a minute.

### 3.5 Security response headers

Every response, including errors, carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer` and `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`. The `Server` header is overwritten, because uvicorn's own names the version and tells an attacker which published vulnerabilities are worth trying.

These are defence in depth. The API returns only JSON and takes no user-supplied markup, so none is load-bearing today. They matter because they hold even if a later change introduces the mistake the header guards against.

**HSTS is sent only over HTTPS.** Setting it on a plain HTTP response has no effect by specification, and setting it during local development pins a developer's browser to HTTPS for localhost — a problem that outlasts removing the header by a year. There is a test asserting it is *absent* over HTTP.

### 3.6 Audit trail

A seventh table, `audit_log`, recording authentication failures, authorisation refusals, and every successful write or delete: who, what, when, allowed or denied.

**Separate from the application log on purpose.** `logs/nexus-api.log` exists to diagnose a fault and rotates away after a few megabytes. The audit trail answers a different question — who did what — and has to survive long enough to be read after the fact.

**The actor is recorded, not the payload.** Storing request bodies would copy item titles and anything a user typed into a second table that then needs the same protection as the first, for information `work_items` already holds.

**An audit write never fails a request.** Every call is wrapped; a failure is logged and swallowed. A 500 because the audit insert failed would turn a logging fault into an outage.

### 3.7 Credential scanning

`scripts/check_secrets.py` fails the build if a connection string with an inline password, a Google or Slack token, or an assignment to `NEXUS_API_KEYS` or `NEXUS_ENCRYPTION_KEY` appears in the working tree. Documentation placeholders are allowed, otherwise the README would fail its own check.

It is a floor, not a replacement for gitleaks or trufflehog — it does not look at history. It exists because it needs nothing installed, runs in under a second, and catches the specific mistake this project was placed to make. It found a real match on its first run, in a test fixture.

---

## 4. Scalability

### 4.1 What was already there

The caching, logging and connection work from Versions 4 and 5 is scalability work, and Version 10 did not need to repeat it:

- **Response cache.** Service responses are cached by service and date window, so a repeated sync does not re-query the provider.
- **Request logging with correlation IDs.** Every response carries `X-Request-ID`; the log rotates at 1 MB with three backups.
- **Connection pooling.** Supabase is reached through its transaction pooler on port 6543. This was originally a fix for the direct host resolving to IPv6 only, which the home connection could not route — but the pooler is also what makes many short-lived connections viable, which is exactly the access pattern of a per-query connection model.
- **Indexes** on `(user_id, due_at)`, `(user_id, status)` and `(user_id, source)` — every column the item queries filter on.

### 4.2 Horizontal scaling and load balancing

The API is stateless. Nothing is held between requests except the rate-limit counters, and the database is the only shared state, so more instances can be run behind a load balancer with no sticky sessions and no coordination.

One thing blocks this, and it is named rather than glossed: **the rate-limit counters are in memory, so they are per process.** Two instances means double the effective allowance. Moving the counters to Redis is the single change horizontal scaling needs, and it is confined to `RateLimiter.check`.

A load balancer could not be demonstrated in this environment — there is one machine and no hosted deployment — so this section claims that the architecture permits it and names the one thing in the way, rather than claiming it was shown.

### 4.3 Deployment automation

`.github/workflows/ci.yml` runs on every push and pull request to `main`:

| Job | What it does |
| --- | --- |
| `security` | Installs dependencies, runs all 45 tests |
| `secrets` | Runs the credential scanner |
| `demo` | Runs the end-to-end demonstration — gated on `security` passing |

Everything runs against SQLite with fixture plugins, so the pipeline needs no Supabase account, no Google credential and no model key. That was a design goal from Version 3 — the fixture plugins exist partly so the system can be run by someone holding none of our accounts — and CI is where it pays off.

There is no deploy job, because there is no hosted environment to deploy to. A deploy step pointing at nothing would be decoration rather than automation. What it would contain is known: build, run the same tests, apply the schema, deploy behind a health check, roll back if `/api/health` does not answer.

### 4.4 Measured performance

From `scripts/loadtest.py` — 400 requests across 8 concurrent workers, 150 seeded items, SQLite, measured through the ASGI test client. Median of three runs:

| Path | Throughput | Median | p95 |
| --- | --- | --- | --- |
| `/api/health` (no auth, no database) | 639 req/s | 12.1 ms | 17.8 ms |
| `/api/items?limit=100` (full security path) | 247 req/s | 30.9 ms | 53.6 ms |
| `/api/items/{id}` | 392 req/s | 19.8 ms | 30.5 ms |
| Unauthenticated, 401 | 772 req/s | 9.9 ms | 14.2 ms |
| Invalid key, 403 | 314 req/s | 24.8 ms | 30.2 ms |

p95 is reported rather than the mean because the mean hides the tail, and the tail is what a user notices.

**Three findings worth stating.**

*The security layer is not the bottleneck.* Fetching one item through authentication, the role check, the rate limiter and the header middleware runs at 392 req/s against 639 for health, which does none of them. Most of the difference is the database query, not the checks.

*An unauthenticated request is the cheapest thing the API does* — 772 req/s, faster than health — because it is rejected before the route runs. This is the right shape: a flood of unauthenticated requests costs less than real traffic.

*An invalid key costs more than a valid one* — 314 req/s against 392. That is the audit write. Recording failed authentications has a price, and it is paid on exactly the requests an attacker controls. Combined with unknown keys not being rate limited (§5), this is the clearest residual weakness in the design.

**Caching.** The cold-to-warm effect on `/api/ask` measured between 5% and 63% faster across runs. The variance is honest and has a cause: the cold call sometimes reaches the live public-holidays API over the network and sometimes finds it fast. A single headline figure would be more impressive and less true.

**What these numbers are not.** Measured through the test client, so network time is excluded. They are useful for comparing one version of the code with another; they are not a prediction of what a deployed instance serves over the internet.

---

## 5. Testing and validation

### 5.1 What was run

| Suite | Count | Result |
| --- | --- | --- |
| `tests/test_security.py` | 22 | pass |
| `tests/test_encryption.py` | 13 | pass |
| `tests/test_rate_limit.py` | 10 | pass |
| **Total automated** | **45** | **pass** |
| `scripts/demo.py` | 33 checks | 33 passed, 0 failed |
| `scripts/check_secrets.py` | — | clean |
| `scripts/loadtest.py` | 2,000 requests | no failed responses |

```
$ python -m pytest tests/ -q
.............................................                      [100%]
45 passed in 0.28s

$ python scripts/demo.py
Result
──────
33 passed, 0 failed
```

### 5.2 Testing from Week 12 (Version 9)

Version 9's *Needs attention* panel was tested by hand against the cases listed in its README: an item that is both overdue and high priority appearing once rather than twice; "due soon" meaning the end of tomorrow rather than a rolling 24 hours; an item with no due date sorting last rather than being dropped; the panel showing a message rather than an empty list when the backend is not running.

Those rules now have a home in code — `NexusAttention.bucket` takes an injectable `now` precisely so they can be tested against a fixed date — but they are not yet in the automated suite. That is listed below as the next piece of test work.

### 5.3 What the tests found

Writing them was not a formality. Three things were found that review had not.

**A middleware ordering defect.** The rate limiter was originally the outermost middleware, on the reasoning that a flood should be refused before the body is parsed. `test_a_flood_is_refused_with_429` also asserts that a 429 carries the `nosniff` header, and it failed: a 429 is returned by the limiter itself and never reaches an inner middleware, so every refusal went out without the hardening headers that every other response carried. The order is now security headers outermost, and the reason is a comment in `main.py` so it is not undone.

**A false claim in a comment.** `security.py` stated that the rate limiter bounds how fast the audit table can be grown by failed authentications. It does not: the limiter counts by key, and an unrecognised key is deliberately not counted, because counting an attacker-supplied string would let anyone fill the limiter's own dictionary. The load measurement made the cost of a refusal visible, which made the gap obvious. The comment now states the real situation, and it is a listed limitation.

**A true positive from the credential scanner**, on a test fixture using a realistic token shape. Resolved by requiring such values to contain `FAKE` in the string itself — a visible choice in the value, rather than something that can be applied to a whole file by accident.

### 5.4 What is deliberately not tested

There is no test asserting that a successful list returns a particular item title. That is covered by the demonstration script, and a test that re-checks already-working behaviour is cheaper to write than one that checks a property nobody has verified. The 45 tests are the ones that would have to pass before this service could be exposed beyond localhost.

Not yet automated: the Version 9 bucketing rules (§5.2); anything touching Supabase, since the suite runs on SQLite; and the front end, which has no test harness.

---

## 6. Limitations

Stated rather than hidden, with the fix for each.

| Limitation | Fix |
| --- | --- |
| Rate-limit counters are per process, so two instances double the allowance | Move counters to Redis — confined to `RateLimiter.check` |
| Unknown keys are not rate limited, so a flood of bad keys grows the audit table | Count failures per source address at the proxy, where the address is trustworthy |
| The front end sends no API key, so it needs a backend started without `NEXUS_API_KEYS` | Per-user sign-in; a key pasted into JavaScript is not a solution |
| No rotation path for the encryption key | The `enc:v1:` prefix exists for a second version; a re-encryption pass is still needed |
| No deployment job in CI | Add one when a hosted environment exists |
| An API key identifies a client, not a person | Per-user sign-in, at `require_api_key` |
| Four of five plugins read fixtures | Google restricted scopes and Slack marketplace rules, as documented since Version 4 |

---

## 7. Reflection

*(160 words)*

The part of Version 10 that surprised me was how little of it was new construction. Role checks, per-tenant rows and encrypted tokens all sounded like a rewrite, and almost none of it was: isolation came down to one function returning a different user id, because every repository query had been filtering on `user_id` since Version 4. The tier boundaries we argued about in Version 3 paid for themselves here, and this is the first version where that claim was actually tested rather than asserted.

The tests were the real lesson. I expected writing them to be a formality after the code worked, and instead the first run found that every rate-limit refusal was going out without the security headers every other response carried — a middleware ordering mistake invisible in review, because each piece was individually correct. Running the load measurement then exposed a comment of mine that was simply wrong about what the limiter bounds. Writing something down carefully is not the same as checking it.

---

## 8. AI use disclosure

| Tool | Used for | How the output was checked |
| --- | --- | --- |
| Claude | Drafting the security, rate-limit and encryption modules; drafting the test suite; drafting this document | Every test was run. The middleware ordering defect in §5.3 was in generated code and was caught by a generated test, which is the honest version of events. The claim in §5.3 about the rate limiter bounding audit writes was also generated, was wrong, and was corrected after the load measurement contradicted it. Nothing here was accepted because it looked right. |
| GitHub Copilot | Line completion while editing | Rejected where it guessed at FastAPI dependency syntax, which it got wrong for `Depends` inside a closure |

All figures in §4.4 and §5.1 are from runs on this code, reproducible with the commands shown.
