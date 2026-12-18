/* Nexus V9: presentation/controller only. Sumukh's api.js owns fetching,
   classification and sorting. This file was developed with Codex assistance. */
(function (global) {
  'use strict';
  const mounted = new WeakMap();
  const groups = [
    ['overdue', 'Overdue', 'Past their due date'],
    ['dueSoon', 'Due soon', 'Due by the end of tomorrow'],
    ['highPriority', 'High priority', 'Marked high priority and not started']
  ];

  function validate(result) {
    if (!result || result.ok !== true || !result.buckets) throw new Error('Invalid task data. Please try again.');
    const seen = new Set();
    let count = 0;
    for (const [key] of groups) {
      const items = result.buckets[key]?.items;
      if (!Array.isArray(items)) throw new Error('Invalid task data. Please try again.');
      for (const item of items) {
        if (!item || !['string', 'number'].includes(typeof item.id) ||
            String(item.id).trim() === '' || typeof item.title !== 'string' ||
            seen.has(String(item.id))) throw new Error('Invalid or duplicate task data. Please try again.');
        seen.add(String(item.id));
        count++;
      }
    }
    if (!Number.isSafeInteger(result.total) || result.total !== count) throw new Error('Task counts do not match. Please try again.');
    return count;
  }

  function mount(root, options = {}) {
    if (!root || typeof root.replaceChildren !== 'function') throw new TypeError('A dedicated panel container is required.');
    if (!options.api || typeof options.api.getAttentionItems !== 'function') throw new TypeError('Pass NexusAttention as the api option.');
    mounted.get(root)?.destroy();
    const doc = root.ownerDocument;
    const api = options.api;
    let generation = 0;
    let destroyed = false;
    const node = (tag, text, className) => {
      const el = doc.createElement(tag);
      if (text !== undefined) el.textContent = text;
      if (className) el.className = className;
      return el;
    };
    const panel = node('section', undefined, 'nx-attention');
    panel.setAttribute('aria-label', 'Needs attention');
    const header = node('div', undefined, 'nx-attention__header');
    const heading = node('h2', 'Needs attention');
    const refreshButton = node('button', 'Refresh', 'nx-attention__refresh');
    refreshButton.type = 'button';
    refreshButton.setAttribute('aria-label', 'Refresh needs attention tasks');
    header.append(heading, refreshButton);
    const status = node('p', 'Ready to load.', 'nx-attention__status');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-atomic', 'true');
    const errorBox = node('p', '', 'nx-attention__error');
    errorBox.setAttribute('role', 'alert');
    errorBox.hidden = true;
    const content = node('div', undefined, 'nx-attention__content');
    content.setAttribute('aria-busy', 'false');
    panel.append(header, status, errorBox, content);
    root.replaceChildren(panel);

    function dueText(item) {
      // Formatting only: no filtering, sorting or deadline classification here.
      const date = item.dueAt;
      if (!date || typeof date.getTime !== 'function' || !Number.isFinite(date.getTime())) return 'No due date';
      return 'Due ' + new Intl.DateTimeFormat('en-US', {
        dateStyle: 'medium', timeStyle: 'short'
      }).format(date);
    }

    function render(result) {
      const count = validate(result);
      const fragment = doc.createDocumentFragment();
      if (!count) {
        fragment.append(node('p', 'No open tasks need attention.', 'nx-attention__empty'));
      } else {
        for (const [key, label, description] of groups) {
          const items = result.buckets[key].items;
          const section = node('section', undefined, 'nx-attention__group');
          section.dataset.bucket = key;
          section.append(node('h3', `${label} (${items.length})`), node('p', description, 'nx-attention__hint'));
          if (!items.length) section.append(node('p', 'No tasks in this group.', 'nx-attention__empty'));
          else {
            const list = node('ul', undefined, 'nx-attention__list');
            for (const item of items) {
              const li = node('li', undefined, 'nx-attention__task');
              li.dataset.taskId = String(item.id);
              li.append(node('p', item.title.trim() || 'Untitled task', 'nx-attention__title'));
              const priority = ['high', 'medium', 'low'].includes(item.priority) ? item.priority : 'unspecified';
              li.append(node('p', `${dueText(item)} · Priority: ${priority}`, 'nx-attention__meta'));
              // No raw HTML or task URLs are inserted. Task titles are always text.
              list.append(li);
            }
            section.append(list);
          }
          fragment.append(section);
        }
      }
      content.replaceChildren(fragment);
      status.textContent = `${count} ${count === 1 ? 'task needs' : 'tasks need'} attention.`;
    }

    async function refresh() {
      if (destroyed) return;
      const current = ++generation;
      panel.dataset.state = 'loading';
      content.setAttribute('aria-busy', 'true');
      content.replaceChildren();
      errorBox.hidden = true;
      errorBox.textContent = '';
      status.textContent = 'Loading tasks…';
      refreshButton.textContent = 'Refresh again';
      try {
        const result = await api.getAttentionItems();
        if (destroyed || current !== generation) return;
        if (result?.ok === false) throw new Error(typeof result.error === 'string' && result.error ? result.error : 'Could not load tasks. Please try again.');
        render(result);
        panel.dataset.state = 'ready';
      } catch (error) {
        if (destroyed || current !== generation) return;
        content.replaceChildren();
        panel.dataset.state = 'error';
        status.textContent = 'Tasks could not be loaded.';
        errorBox.textContent = error instanceof Error ? error.message : 'Could not load tasks. Please try again.';
        errorBox.hidden = false;
      } finally {
        if (!destroyed && current === generation) {
          content.setAttribute('aria-busy', 'false');
          refreshButton.textContent = panel.dataset.state === 'error' ? 'Try again' : 'Refresh';
        }
      }
    }
    const clickRefresh = () => { void refresh(); };
    refreshButton.addEventListener('click', clickRefresh);
    const controller = {
      refresh,
      destroy() {
        if (destroyed) return;
        destroyed = true;
        generation++;
        refreshButton.removeEventListener('click', clickRefresh);
        if (mounted.get(root) === controller) {
          root.replaceChildren();
          mounted.delete(root);
        }
      }
    };
    mounted.set(root, controller);
    if (options.autoLoad !== false) void refresh();
    return controller;
  }
  global.NexusAttentionPanel = Object.freeze({ mount });
})(typeof window !== 'undefined' ? window : globalThis);
