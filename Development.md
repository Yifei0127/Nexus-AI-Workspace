# Nexus: Version 10

Enterprise security, scalability and a test suite.

Nexus is a unified AI workspace assistant. It gathers tasks and updates from Gmail, Google Calendar, Notion and Slack so users can see what needs doing in one place, instead of checking each app separately.

Versions 6 to 8 were built on low-code platforms (Bubble, Power Automate and Make). Version 9 rebuilt the core screens by hand in plain HTML, CSS and JavaScript. Version 10 adds the things that would have to be true before this could be run for anyone other than ourselves: who may do what, whose data is whose, what happens under load, and a test suite that proves each of those rather than asserting it.

---

## New in Version 10

| Area | What was added |
| --- | --- |
| **Role-based access control** | Every key carries a role — admin, member or viewer. Read is viewer, write is member, deletion and administration are admin. |
| **Tenant isolation** | Each key resolves to its own user. Two keys cannot see each other's items; another tenant's item id returns 404, not 403. |
| **Encryption at rest** | OAuth tokens are encrypted with Fernet before they reach the database, closing a limitation carried since Version 4. |
| **Rate limiting** | Per-key, per-role, with `Retry-After` and remaining-quota headers. |
| **Security headers** | `nosniff`, `DENY` framing, no referrer, a strict CSP, and no server version advertised. |
| **Audit trail** | A seventh table recording refusals and writes, readable by an admin at `/api/audit`. |
| **Testing** | 45 automated tests, a 33-check demonstration script, and a load measurement. |
| **Deployment automation** | GitHub Actions running the tests, a credential scan and the demonstration on every push. |

### Running Version 10

```bash
pip install -r requirements-dev.txt

python -m pytest tests/ -v     # 45 security, encryption and rate-limit tests
python scripts/demo.py         # 33 checks, printed as a walkthrough
python scripts/loadtest.py     # throughput and latency figures
python scripts/check_secrets.py
```

All four run against a throwaway SQLite database with fixture plugins, so none of them needs a Supabase account, a Google credential or a model key.

Configuration is in `.env.example`. The two variables that matter most:

```bash
# role:email:key — the email decides whose rows the key sees
NEXUS_API_KEYS=admin:you@example.com:<key>,viewer:dash@example.com:<key>

# generated with Fernet.generate_key(); losing it makes stored tokens unreadable
NEXUS_ENCRYPTION_KEY=<key>
```

With neither set, the API runs open as a single local user and says so loudly on startup. That keeps the project runnable for review, and makes the unprotected state visible rather than silent.

---

## What's included

| Screen | Status |
| --- | --- |
| Home (`index.html`) | Rebuilt: greeting, question box, today's snapshot, task list with create, edit, complete and filter |
| Settings (`settings.html`) | Rebuilt: profile, preferences and appearance |
| **Needs attention panel** | **New in Version 9** |
| History, Gmail, Calendar, Notion and Slack pages | Not rebuilt in this version |
| Password reset | Not rebuilt: it needs a login system and email service outside the scope of a front-end rebuild |

The approval and email-parsing workflows from Versions 6 and 7 remain on their low-code platforms.

---

## How to run it

Nexus needs two things running: the **backend** (Python, from Version 5) and the **frontend** (this folder), opened through a local server.

### 1. Start the backend

Requires **Python 3.10 or newer**. Run these in a terminal (PowerShell on Windows), from the folder that contains the `backend` folder and `requirements.txt`.

**First time only:**

```
python -m venv .venv
```

**Every time:**

1. Activate the virtual environment.
   - Windows (PowerShell):
     ```
     Set-ExecutionPolicy -Scope Process Bypass
     .venv\Scripts\activate
     ```
     The first line allows the activation script to run in this window only. Without it, PowerShell may show *"running scripts is disabled on this system."*
   - Mac or Linux:
     ```
     source .venv/bin/activate
     ```
   `(.venv)` appears at the start of the line when it's active.

2. **First time only:** install the packages.
   ```
   pip install -r requirements.txt
   ```

3. **First time only:** create a `.env` file in the same folder with the values below. These are not included in the repository, because they are private. Ask a team member for them.
   ```
   DATABASE_URL=[Supabase pooler connection string]
   DEMO_USER_ID=[demo user ID]
   [Any other values the backend requires, such as an API key]
   ```
   Use the Supabase **pooler** connection string. The direct connection is IPv6-only and may not work on every network.

4. Start the server.
   ```
   uvicorn backend.main:app --reload
   ```
   Leave this terminal open. Closing it stops the backend.

5. **Check it's running:** open <http://127.0.0.1:8000/api/health>. It should show `{"status":"ok", ...}`. The full API documentation is at <http://127.0.0.1:8000/docs>.

### 2. Open the frontend

Open the project folder in VS Code, right-click `index.html` and choose **Open with Live Server** (install the *Live Server* extension if you don't have it).

Opening `index.html` directly from the file system also works for the page itself, but a local server is recommended, because browsers restrict some requests from pages opened as files.

### If something doesn't work

| What you see | Likely cause |
| --- | --- |
| The panel says *"Could not reach the server. Is the backend running?"* | The backend isn't running. Repeat step 1. |
| Console: `ERR_CONNECTION_REFUSED` | Same: nothing is running at `127.0.0.1:8000`. |
| Console: `401 Unauthorized` | The backend requires an API key the frontend isn't sending. |
| PowerShell: *"running scripts is disabled"* | Run `Set-ExecutionPolicy -Scope Process Bypass` first. |
| `Could not open requirements file` | The terminal is in the wrong folder. Use `dir` (Windows) or `ls` (Mac) to check. |

---

## New feature: Needs attention panel

### The use case

**User:** a project coordinator, such as Maya, and the team members who own tasks.

**Problem:** the task list shows every open task in one long list. To find what's urgent, the user has to scan the whole list and compare due dates and priorities themselves.

**Feature:** a bell button in the top bar shows how many tasks need attention. Clicking it opens a panel that groups those tasks into three categories, so the user can see what needs doing first at a glance.

### How it decides what needs attention

Only **open** tasks are considered. A completed task never needs attention, however overdue it was.

| Group | Rule |
| --- | --- |
| **Overdue** | The due date has passed |
| **Due soon** | Due by the end of tomorrow |
| **High priority** | Marked high priority |

Two design decisions:

1. **Each task appears in only one group.** A task that is both overdue and high priority would qualify twice, so groups are checked in order (Overdue, then Due soon, then High priority) and the first match wins. Counting it twice would make the total misleading.
2. **"Due soon" means by the end of tomorrow,** not a rolling 24 hours. A rolling window would include tomorrow afternoon but not tomorrow evening at 4 PM, which users wouldn't expect. A day boundary matches what people mean by "soon."

Within each group, tasks are sorted by due date (soonest first), then priority, then title. Tasks with no due date can only appear under High priority.

### How to use it

1. The **bell button** in the top bar shows the number of tasks that need attention.
2. Click it to open the panel. Each group shows its tasks with their due date and priority.
3. Click **Refresh** inside the panel to reload the latest tasks.
4. Close the panel with **Close**, the **Escape** key, or by clicking anywhere outside it.

### Accessibility

- The bell button's accessible name includes the count, for example *"3 tasks need attention,"* so screen readers announce it.
- `aria-expanded` tells screen readers whether the panel is open.
- Opening the panel moves keyboard focus inside it. Closing it with Close or Escape returns focus to the bell.
- The panel's status message is announced by screen readers when tasks load or fail to load.
- Each group is shown with a text heading and count, so color is never the only signal.
- Task titles are always inserted as plain text, never as HTML, so a title cannot inject code into the page.
- Colors come from the app's theme variables, so the panel follows light and dark mode.

---

## How to test it

Start the backend first. Each test lists what should happen.

### The panel

| # | Test | Expected result |
| --- | --- | --- |
| 1 | Load the home page | The bell badge shows the number of tasks needing attention |
| 2 | Click the bell | The panel opens, and focus moves to its Refresh button |
| 3 | Click the bell again | The panel closes |
| 4 | Open the panel and press **Escape** | The panel closes, and focus returns to the bell |
| 5 | Open the panel and click **Close** | The panel closes, and focus returns to the bell |
| 6 | Open the panel and click elsewhere on the page | The panel closes |
| 7 | Keyboard only: Tab to the bell, press Enter, then Escape | Opens and closes without a mouse |
| 8 | Click **Refresh** in the panel | The status shows *"Loading tasks…"*, then the updated count |
| 9 | Compare the badge with the panel | The badge number matches the panel's total |

### The rules

| # | Test | Expected result |
| --- | --- | --- |
| 10 | Add a task due yesterday | It appears under **Overdue** |
| 11 | Add a task due later today | It appears under **Due soon** |
| 12 | Add a high-priority task due next week | It appears under **High priority** |
| 13 | Add a high-priority task due yesterday | It appears **once**, under Overdue |
| 14 | Mark an overdue task as done, then click Refresh | It disappears from the panel |
| 15 | Add a medium-priority task with no due date | It doesn't appear in the panel |

### Edge cases

| # | Test | Expected result |
| --- | --- | --- |
| 16 | No tasks need attention | The panel shows *"No open tasks need attention,"* and the badge is hidden |
| 17 | Stop the backend, then click Refresh | The panel shows *"Could not reach the server. Is the backend running?"* and a **Try again** button |
| 18 | Narrow the browser below 600px | The panel becomes full width and stays on screen |
| 19 | Switch to the light theme in Settings | The panel's colors follow the light theme |

---

## Code organization

```
Nexus_V9/
├── index.html               Home screen
├── settings.html            Settings screen
├── css/
│   ├── styles.css           Theme variables, layout, components, and the bell and panel container
│   └── attention-panel.css  Styles for the panel's contents, using the theme variables
├── js/
│   ├── api-client.js        Data layer for the task list
│   ├── app.js               Home and settings behavior, including the task list
│   ├── api.js               Data layer for the panel: fetching, grouping and sorting
│   ├── attention-panel.js   Builds and refreshes the panel's contents
│   └── attention.js         Connects the bell button, badge and panel
├── backend/                 Version 5 FastAPI backend
├── requirements.txt         Backend dependencies
├── README.md                This file
└── AI_LOG.md                Record of AI tool use
```

The panel is split into three files, each with one job:

- **`api.js`** is the only file that talks to the backend. It decides which group each task belongs to.
- **`attention-panel.js`** only displays what `api.js` returns. It does no fetching, filtering or sorting.
- **`attention.js`** only handles opening, closing and the badge.

So a change to the grouping rules touches one file, and a change to the panel's layout touches another.

### Best practices followed

- **Semantic HTML:** `<nav>`, `<main>`, `<section>`, real `<button>` elements, `<label>` for every input, and headings in order.
- **Structured CSS:** colors, spacing and radii defined once as variables in `styles.css`, with separate files for the page and the panel component.
- **Modular JavaScript:** each file has one responsibility and keeps its variables private, sharing only what other files need (`NexusAttention`, `NexusAttentionPanel`, `NexusAttentionUI`).
- **No frameworks.**

---

## Troubleshooting log

Problems found during development, how each was investigated, and how it was fixed.

| Problem | How we investigated | Cause | Fix |
| --- | --- | --- | --- |
| The panel could never be closed | Toggled the `hidden` attribute in DevTools and saw the panel stay visible | The panel's CSS set `display: flex`, which overrides the browser's built-in rule that hides `hidden` elements | Added `.attention-panel[hidden] { display: none; }` |
| Console: *"Identifier 'NexusAttention' has already been declared"* | Clicked the file name next to the error, then searched all files for `NexusAttention` | Two scripts declared the same global name, so the second one failed to load | [Removed the duplicate script tag / removed the older declaration] |
| Console: `ERR_CONNECTION_REFUSED` from both data layers | Read the stack trace, which showed both `api-client.js` and `api.js` failing at the same address | The backend wasn't running | Started the backend, and confirmed it with `/api/health` |
| PowerShell refused to activate the virtual environment | Read the error message, which named the execution policy | Windows blocks unsigned scripts by default | Ran `Set-ExecutionPolicy -Scope Process Bypass` before activating |
| `pip` couldn't find `requirements.txt` | Listed the folder contents with `dir` | The terminal was in the frontend folder, not the backend folder | Moved to the folder containing `requirements.txt` |
| The panel's contents didn't fill its width | Inspected the panel in DevTools | `align-items: flex-start` on the container shrank its children to fit their text | Changed it to `align-items: stretch` |
| [Add any further problems] | | | |

---

## AI use summary

AI tools were used selectively, for the four purposes the brief allows: boilerplate, debugging, learning and optimization. The full record is in [`AI_LOG.md`](AI_LOG.md).

- **`attention-panel.js`** was developed with Codex assistance by Yifei Huang.
- **Claude** was used for boilerplate for the panel's HTML structure, explanations of CSS positioning and JavaScript concepts while writing `attention.js`, adapting `attention-panel.css` to the theme variables, and explaining console and terminal errors.
- [Other tools and uses]

All AI-assisted code was reviewed, tested and adapted by the team member responsible for that file.

---

## Known limitations

Carried from Version 9:

- **The backend must be running** for the task list and the panel to show data. Without it, the panel shows an error message instead.
- **The backend needs private connection details** in a `.env` file, which isn't included in this submission.
- Only the home and settings screens were rebuilt in this version.
- [The sidebar links to pages that weren't rebuilt.]
- The panel refreshes when the page loads or when **Refresh** is clicked. [It does not yet refresh automatically when a task is added or completed.]
- The "High priority" group includes any open high-priority task, rather than only tasks not yet started.

New in Version 10, and stated rather than hidden:

- **Rate limit counters are per process.** They live in memory, so running two backend instances behind a load balancer doubles the effective allowance. Moving them to Redis is the single change that horizontal scaling needs.
- **A flood of invalid keys can grow the audit table.** Unrecognised keys are deliberately not rate limited — counting an attacker-supplied string would let anyone fill the limiter's own dictionary — so failed authentications are recorded without a bound. The fix belongs at the proxy, where the source address is trustworthy.
- **The front end does not yet send an API key**, so it runs against a backend started without `NEXUS_API_KEYS`. Carrying the key into the browser is the next piece of work, and it needs a sign-in rather than a key pasted into JavaScript.
- **The encryption key has no rotation path.** Re-encrypting under a new key would mean reading every row with the old one; the `enc:v1:` prefix exists so a second version can be introduced without guessing which rows are which, but nothing uses it yet.
- **No deployment job.** CI runs the tests, the credential scan and the demonstration, but there is no hosted environment to deploy to, and a deploy step pointing at nothing would be decoration.
- **Authorisation is checked, authentication is still a shared secret.** An API key identifies a client, not a person. Per-user sign-in is the next step, and `require_api_key` is where it goes.

---

## Team contributions

| Member | Role | Version 9 contributions |
| --- | --- | --- |
| Ghipbumm Choi | Frontend & product | HTML and CSS for the home and settings screens, the bell button and panel container, `attention.js`, adapting the panel styles, the README |
| Sumukh Sachin Pitre | API & integrations | `api.js`: the panel's data layer, grouping rules and sorting |
| Yifei Huang | AI & backend | `attention-panel.js` |

| Member | Role | Version 10 contributions |
| --- | --- | --- |
| Sumukh Sachin Pitre | API & integrations | Role-based access control and tenant isolation (`api/security.py`, `repositories/users.py`), token encryption at rest (`data_access/crypto.py`, `repositories/tokens.py`), rate limiting, security headers, the audit trail, the test suite, the demonstration and load scripts, the CI workflow and the credential scanner |
| Ghipbumm Choi | Frontend & product | Version 10 documentation review, use-case section |
| Yifei Huang | AI & backend | — |
