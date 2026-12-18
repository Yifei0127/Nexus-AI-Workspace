/* ==========================================================================
   Nexus — Version 9
   api.js — data layer for the "Needs attention" panel

   The only file in the front end that knows the backend exists. The view
   receives three sorted arrays and renders them; it does not fetch, filter,
   sort or interpret dates. That boundary is carried forward from Version 5,
   where all backend knowledge was isolated in one module so a change of
   endpoint or of bucketing rule touches this file and nothing else.

   Two design decisions are worth stating, because both were judgement
   calls rather than requirements:

   1. An item appears in exactly one bucket. A task that is both overdue
      and high priority qualifies for two, so buckets are evaluated in
      order of urgency and the first match wins. Showing it twice would
      make a total count such as "6 items need attention" misleading,
      since the user does not have six things to do.

   2. "Due soon" means due before the end of tomorrow, not within a
      rolling 24 hours. Rolling is simpler to implement and harder to
      explain: at 4pm it would include tomorrow afternoon but exclude
      tomorrow evening, which no user would predict. A day boundary is
      what people mean by "soon".
   ========================================================================== */

const NexusAttention = (() => {
  'use strict';

  const BASE_URL = 'http://127.0.0.1:8000';
  const TIMEOUT_MS = 6000;

  /* Buckets in urgency order. The first match claims the item, so the
     order of this array is the priority rule — changing the rule means
     reordering here rather than editing the matching logic. */
  const BUCKETS = [
    {
      key: 'overdue',
      label: 'Overdue',
      description: 'Past their due date',
      test: (item, now) => item.dueAt !== null && item.dueAt < now
    },
    {
      key: 'dueSoon',
      label: 'Due soon',
      description: 'Due by the end of tomorrow',
      test: (item, now) => item.dueAt !== null && item.dueAt <= endOfTomorrow(now)
    },
    {
      key: 'highPriority',
      label: 'High priority',
      description: 'Marked high priority and not started',
      test: (item) => item.priority === 'high'
    }
  ];

  /* ------------------------------------------------------------------
     Dates

     Due dates arrive as ISO strings and may be absent. Every comparison
     goes through these helpers so date handling is in one place; a
     malformed value becomes null rather than an Invalid Date that
     silently fails every comparison it touches.
     ------------------------------------------------------------------ */

  function parseDate(value) {
    if (!value) return null;
    const parsed = new Date(value);
    return Number.isNaN(parsed.getTime()) ? null : parsed;
  }

  function endOfTomorrow(now) {
    const boundary = new Date(now);
    boundary.setDate(boundary.getDate() + 2);
    boundary.setHours(0, 0, 0, 0);
    return boundary;
  }

  /* ------------------------------------------------------------------
     Fetching
     ------------------------------------------------------------------ */

  async function request(path) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
    try {
      const response = await fetch(BASE_URL + path, {
        signal: controller.signal,
        headers: { 'Content-Type': 'application/json' }
      });
      if (!response.ok) {
        throw new Error(`API returned ${response.status}`);
      }
      return await response.json();
    } finally {
      clearTimeout(timer);
    }
  }

  /* Normalises one API row into the shape the view consumes. Dates are
     parsed once here rather than repeatedly during sorting, and the
     original string is kept so the view can format it for display
     without re-deriving it. */
  function normalise(row) {
    return {
      id: row.id,
      title: row.title,
      source: row.source,
      priority: row.priority,
      status: row.status,
      dueAtRaw: row.due_at || null,
      dueAt: parseDate(row.due_at),
      url: row.url || null
    };
  }

  /* ------------------------------------------------------------------
     Bucketing
     ------------------------------------------------------------------ */

  /* Soonest first, then by priority, then by title. Items with no due
     date sort last rather than being dropped: a high-priority task with
     no deadline still needs attention. */
  const PRIORITY_ORDER = { high: 0, medium: 1, low: 2 };

  function compare(a, b) {
    const aTime = a.dueAt ? a.dueAt.getTime() : Infinity;
    const bTime = b.dueAt ? b.dueAt.getTime() : Infinity;
    if (aTime !== bTime) return aTime - bTime;

    const aPriority = PRIORITY_ORDER[a.priority] ?? 3;
    const bPriority = PRIORITY_ORDER[b.priority] ?? 3;
    if (aPriority !== bPriority) return aPriority - bPriority;

    return a.title.localeCompare(b.title);
  }

  /* Assigns each item to its first matching bucket. `now` is injectable
     so the bucketing can be tested against a fixed date rather than
     whenever the test happens to run. */
  function bucket(items, now = new Date()) {
    const result = {};
    BUCKETS.forEach((b) => {
      result[b.key] = { label: b.label, description: b.description, items: [] };
    });

    items.forEach((item) => {
      const match = BUCKETS.find((b) => b.test(item, now));
      if (match) {
        result[match.key].items.push(item);
      }
    });

    BUCKETS.forEach((b) => result[b.key].items.sort(compare));
    return result;
  }

  /* ------------------------------------------------------------------
     Public interface
     ------------------------------------------------------------------ */

  /**
   * Returns the three attention buckets, each with a label and a sorted
   * array of items, plus a total.
   *
   * Only open tasks are considered: a completed task is not something
   * that needs attention, however overdue it was.
   *
   * On failure the error is returned rather than thrown, so the panel can
   * show a message in place of the list instead of the caller needing a
   * try/catch around every render.
   */
  async function getAttentionItems(now = new Date()) {
    try {
      const rows = await request('/api/items?status=open&limit=200');
      const items = rows.map(normalise);
      const buckets = bucket(items, now);

      const total = Object.values(buckets)
        .reduce((sum, b) => sum + b.items.length, 0);

      return { ok: true, buckets, total, error: null };
    } catch (error) {
      return {
        ok: false,
        buckets: null,
        total: 0,
        error: error.name === 'AbortError'
          ? 'The server took too long to respond.'
          : 'Could not reach the server. Is the backend running?'
      };
    }
  }

  /* Exposed for the view's own formatting, and so the bucketing rules can
     be tested without a network call. */
  return {
    getAttentionItems,
    bucket,
    parseDate,
    BUCKETS
  };
})();

/* Available as a module where one is in use, and on the global object
   where the page loads this with a plain script tag, as Version 5 does. */
if (typeof module !== 'undefined' && module.exports) {
  module.exports = NexusAttention;
}
