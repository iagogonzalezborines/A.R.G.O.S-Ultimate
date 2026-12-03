export const OBSIDIAN_TAB = 'obsidian-vault';
const DEFAULT_NOTE = 'Project.md';

export async function renderNotes(w, options) {
  if (w.id === OBSIDIAN_TAB || w.spec.text?.startsWith('project:')) {
    return renderVault(w, options);
  }
  const {make} = options;
  const status = make('p', 'file-status');
  const pre = make('pre', 'note-body');
  const copy = make('button', '', 'Copy document');
  let documentText = '', disposed = false;
  w.body.append(copy, status, pre);
  copy.onclick = async () => {
    await window.argosDesktop.copyText(documentText);
    status.textContent = 'Document copied.';
  };
  async function refresh() {
    try {
      const value = await window.argosDesktop.capability({tool:'notes', arguments:{action:'read', ...(w.spec.text ? {id:w.spec.text} : {})}});
      if (disposed) return;
      documentText = value.document;
      pre.textContent = documentText;
      status.textContent = value.entry_count + ' entries · saved in Hermes';
      w.spec.text = value.id;
    } catch (error) {
      if (!disposed) status.textContent = error.message;
    }
  }
  const off = window.argosDesktop.onRuntimeEvent(e => {
    if (e.type === 'notes.changed' && (!w.spec.text || w.spec.text === e.id)) refresh();
  });
  w.dispose = () => { disposed = true; off(); };
  await refresh();
}

function webLink(value) {
  if (value.length > 2000 || !/^https:\/\//i.test(value) || /[\s\\\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]/.test(value)) return null;
  try {
    const url = new URL(value);
    const host = url.hostname.replace(/\.$/, '');
    if (!host.includes('.') || /^[\d.]+$/.test(host) || host.startsWith('[')
        || /(^|\.)(localhost|local|internal|test|invalid)$/.test(host)
        || url.username || url.password || (url.port && url.port !== '443')) return null;
    return url.href;
  } catch { return null; }
}

const unescapeMarkdown = value => value.replace(/\\([!-/:-@\[-`{-~])/g, '$1');
const headingAnchor = value => value.normalize('NFKC').trim().toLowerCase()
  .replace(/[^\p{L}\p{M}\p{N}_\s-]/gu, '').replace(/\s+/g, '-');

function vaultLink(value, notes, currentNote) {
  const hash = value.indexOf('#');
  const file = (hash < 0 ? value : value.slice(0, hash)).trim();
  const fragment = hash < 0 ? '' : value.slice(hash + 1);
  try {
    const anchor = headingAnchor(decodeURIComponent(fragment));
    if (!file) return anchor ? {note:currentNote, anchor} : null;
    const name = decodeURIComponent(file).replace(/^\.\//, '');
    if (/[\\/:?#\[\]\x00-\x1f]/.test(name) || name.startsWith('.')) return null;
    const stem = filename => filename.normalize('NFKC').replace(/\.md$/i, '').toLowerCase();
    const matches = notes.filter(filename => stem(filename) === stem(name));
    return matches.length === 1 ? {note:matches[0], anchor} : null;
  } catch { return null; }
}

function matchingDelimiter(source, start, opening, closing) {
  let depth = 1;
  const limit = Math.min(source.length, start + 4096);
  for (let cursor = start; cursor < limit; cursor++) {
    const char = source[cursor];
    if (char === '\\') cursor++;
    else if (char === opening && ++depth > 16) return -1;
    else if (char === closing && --depth === 0) return cursor;
  }
  return -1;
}

function markdownLink(source, start) {
  const labelEnd = matchingDelimiter(source, start + 1, '[', ']');
  if (labelEnd < 0 || source[labelEnd + 1] !== '(') return null;
  const close = matchingDelimiter(source, labelEnd + 2, '(', ')');
  if (close < 0) return null;
  const destination = source.slice(labelEnd + 2, close).trim();
  const angled = /^<([^<>]+)>(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?$/.exec(destination);
  const bare = /^(\S+?)(?:\s+(?:"[^"]*"|'[^']*'|\([^()]*\)))?$/.exec(destination);
  return {end:close + 1, label:source.slice(start + 1, labelEnd),
    target:unescapeMarkdown(angled?.[1] || bare?.[1] || ''), image:source[start - 1] === '!'};
}

function plainURL(source, start) {
  if (start && /[\p{L}\p{N}_@:/]/u.test(source[start - 1])) return '';
  const value = /^[^\s<>"'`]+/.exec(source.slice(start))?.[0] || '';
  const pairs = {')':'(', ']':'[', '}':'{'};
  const depth = {'(':0, ')':0, '[':0, ']':0, '{':0, '}':0};
  for (const char of value) if (Object.hasOwn(depth, char)) depth[char]++;
  let end = value.length;
  while (end) {
    const tail = value[end - 1];
    if (/[.,!?:;…]/.test(tail) || (pairs[tail] && depth[tail] > depth[pairs[tail]])) {
      if (pairs[tail]) depth[tail]--;
      end--;
    } else break;
  }
  return value.slice(0, end);
}

function renderMarkdown(preview, text, {make, notes, currentNote, openNote, openLink}) {
  preview.replaceChildren();
  let code = null, list = null;
  const anchors = new Set(), anchorCounts = new Map();
  function inline(element, value, allowLinks = true, depth = 0) {
    let cursor = 0;
    const markers = /\\[!-/:-@\[-`{-~]|`+|\*\*|\[\[|\[|<|https?:\/\//gi;
    for (let match; (match = markers.exec(value));) {
      const start = match.index;
      const marker = match[0];
      let end, node;
      if (marker.startsWith('\\')) {
        end = start + marker.length;
        node = document.createTextNode(marker[1]);
      } else if (marker.startsWith('`') || marker === '**') {
        const close = value.indexOf(marker, start + marker.length);
        if (close <= start + marker.length) continue;
        end = close + marker.length;
        const formatted = value.slice(start + marker.length, close);
        const code = marker.startsWith('`');
        node = make(code ? 'code' : 'strong');
        if (code || depth >= 3) node.textContent = formatted;
        else inline(node, formatted, allowLinks, depth + 1);
      } else if (allowLinks) {
        let link;
        if (marker === '[[') {
          const wiki = /^\[\[([^\]|\n]{1,240})(?:\|([^\]\n]+))?\]\]/.exec(value.slice(start));
          if (wiki) link = {end:start + wiki[0].length, label:wiki[2] || wiki[1], target:wiki[1], wiki:true};
        } else if (marker === '[') {
          link = markdownLink(value, start);
        } else if (marker === '<') {
          const angle = /^<([^<>]{1,2048})>/.exec(value.slice(start));
          if (angle) link = {end:start + angle[0].length, label:angle[1], target:angle[1], externalOnly:true};
        } else {
          const target = plainURL(value, start);
          if (target) link = {end:start + target.length, label:target, target, externalOnly:true};
        }
        if (!link) continue;
        end = link.end;
        const external = !link.image && !link.wiki && webLink(link.target);
        const local = !link.image && !link.externalOnly && !external && vaultLink(link.target, notes, currentNote);
        if (external && openLink) {
          node = make('a', 'obsidian-web-link');
          node.href = external;
          node.rel = 'noopener noreferrer';
          const follow = event => {
            event.preventDefault();
            if (event.type === 'click' || event.button === 1) openLink(external);
          };
          node.addEventListener('click', follow);
          node.addEventListener('auxclick', follow);
        } else if (local) {
          node = make('button', 'project-note-link');
          node.type = 'button';
          node.onclick = () => openNote(local.note, local.anchor);
        }
        if (node) inline(node, link.label, false, depth + 1);
        else node = document.createTextNode(value.slice(start, end));
      } else continue;
      element.append(document.createTextNode(value.slice(cursor, start)), node);
      cursor = markers.lastIndex = end;
    }
    element.append(document.createTextNode(value.slice(cursor)));
  }
  for (const line of text.split('\n')) {
    if (/^\s*```/.test(line)) {
      if (code) { preview.append(make('pre', '', code.join('\n'))); code = null; }
      else code = [];
      list = null;
    } else if (code) code.push(line);
    else if (!line.trim()) list = null;
    else {
      const heading = /^(#{1,6})\s+(.+)$/.exec(line);
      const item = /^\s*([-*+]|\d+\.)\s+(.+)$/.exec(line);
      if (item) {
        const kind = /\d/.test(item[1]) ? 'ol' : 'ul';
        if (list?.kind !== kind) { list = {kind, element:make(kind)}; preview.append(list.element); }
        const entry = make('li');
        const checkbox = /^\[([ xX])\]\s+(.+)$/.exec(item[2]);
        if (checkbox) {
          entry.className = 'obsidian-checklist-item';
          const check = make('input');
          check.type = 'checkbox'; check.disabled = true; check.checked = checkbox[1] !== ' ';
          entry.append(check);
        }
        inline(entry, checkbox ? checkbox[2] : item[2]);
        list.element.append(entry);
      } else {
        list = null;
        const block = make(heading ? 'h' + heading[1].length : 'p');
        inline(block, heading ? heading[2] : line);
        if (heading) {
          const base = headingAnchor(block.textContent);
          let duplicate = anchorCounts.get(base) || 0;
          let anchor = duplicate ? base + '-' + duplicate : base;
          while (anchors.has(anchor)) anchor = base + '-' + ++duplicate;
          anchors.add(anchor);
          anchorCounts.set(base, duplicate + 1);
          block.dataset.noteAnchor = anchor;
          block.tabIndex = -1;
        }
        preview.append(block);
      }
    }
  }
  if (code) preview.append(make('pre', '', code.join('\n')));
}

async function renderVault(w, {make, onSelection = () => {}, openLink}) {
  const shell = make('div', 'obsidian-vault');
  const sidebar = make('aside', 'obsidian-sidebar');
  const projectPicker = make('select');
  projectPicker.setAttribute('aria-label', 'Obsidian project');
  const projectField = make('label', 'obsidian-project-field');
  projectField.append(make('span', 'obsidian-project-label', 'Project'), projectPicker);
  const search = make('input');
  search.type = 'search'; search.placeholder = 'Find a note'; search.setAttribute('aria-label', 'Find a note');
  const files = make('ul', 'obsidian-files');
  files.setAttribute('aria-label', 'Vault notes');
  const newNote = make('form', 'obsidian-new');
  newNote.hidden = true;
  const newName = make('input');
  newName.placeholder = 'Note name'; newName.maxLength = 116; newName.setAttribute('aria-label', 'New note name');
  const create = make('button', 'action-button', 'Open draft');
  newNote.append(newName, create);
  const plus = make('button', 'obsidian-add', '+');
  plus.title = 'New note'; plus.setAttribute('aria-label', 'New note'); plus.setAttribute('aria-expanded', 'false');
  const searchRow = make('div', 'obsidian-search');
  const searchIcon = make('span', 'obsidian-search-icon');
  searchIcon.setAttribute('aria-hidden', 'true');
  searchRow.append(searchIcon, search, plus);
  const libraryHeading = make('div', 'obsidian-library-heading');
  const noteCount = make('span', 'obsidian-note-count', '0');
  libraryHeading.append(make('h3', '', 'Notes'), noteCount);
  sidebar.append(make('h2', 'obsidian-sidebar-title', 'Vault'), projectField, searchRow, newNote, libraryHeading, files);

  const content = make('section', 'obsidian-content');
  const header = make('header', 'obsidian-note-header');
  const identity = make('div', 'obsidian-note-identity');
  const projectName = make('small', 'obsidian-project-name');
  projectName.hidden = true;
  const title = make('h2', 'obsidian-note-title', 'Obsidian');
  const toolbar = make('div', 'obsidian-toolbar');
  const toggle = make('button', '', 'Reading view');
  toggle.setAttribute('aria-pressed', 'false');
  const refresh = make('button', '', 'Reload');
  const save = make('button', 'action-button', 'Save');
  save.title = 'Save note (Ctrl+S)';
  toolbar.append(toggle, refresh, save);
  const status = make('p', 'obsidian-status', 'Loading projects…');
  status.setAttribute('role', 'status');
  status.dataset.state = 'loading';
  identity.append(projectName, title, status);
  header.append(identity, toolbar);
  const editor = make('textarea', 'project-notes-editor obsidian-editor');
  editor.setAttribute('aria-label', 'Project note Markdown');
  editor.spellcheck = false;
  editor.placeholder = 'Write, or ask ARGOS to add a note…';
  const preview = make('article', 'project-notes-preview');
  preview.setAttribute('aria-label', 'Project note reading view');
  content.append(header, editor, preview);
  shell.append(sidebar, content); w.body.append(shell);

  let disposed = false, pending = null, previewing = false, preferReading = null, noteExists = false;
  let projects = [], project = '', note = DEFAULT_NOTE, notes = [], revision = null, saved = '';
  const dirty = () => editor.value !== saved;
  const nameOf = filename => filename.replace(/\.md$/i, '');
  const lastNoteKey = id => 'argos-project-note:' + id;
  function setStatus(state, message) {
    status.dataset.state = state;
    status.textContent = message;
  }
  function showDocumentStatus() {
    if (dirty()) setStatus('dirty', 'Unsaved changes');
    else if (noteExists) setStatus('saved', 'Saved in the project vault');
    else setStatus('draft', 'Save to add this note to the project vault.');
  }
  const call = async (tool, args) => {
    if (!window.argosDesktop) throw Error('The local ARGOS workspace is unavailable.');
    const value = await window.argosDesktop.capability({tool, arguments:args});
    if (!value || value.ok === false) throw Error(value?.error || value?.message || 'The vault request failed.');
    return value;
  };
  function syncControls() {
    const ready = revision !== null;
    const busy = pending !== null;
    projectPicker.disabled = busy || !projects.length;
    for (const element of [search, plus, create, editor, toggle]) element.disabled = busy || !ready;
    refresh.disabled = busy;
    save.disabled = busy || !ready || !dirty();
    editor.hidden = !ready || previewing;
    preview.hidden = !ready || !previewing;
    shell.dataset.mode = ready ? (previewing ? 'reading' : 'editing') : 'empty';
    toggle.textContent = previewing ? 'Edit Markdown' : 'Reading view';
    toggle.setAttribute('aria-pressed', String(previewing));
  }
  function refreshFiles() {
    const query = search.value.trim().toLowerCase();
    files.replaceChildren();
    const visible = revision === null ? [] : [...new Set([...notes, note])].filter(name => nameOf(name).toLowerCase().includes(query));
    noteCount.textContent = String(visible.length);
    for (const filename of visible) {
      const row = make('li');
      const button = make('button', 'obsidian-file');
      const fileIcon = make('span', 'obsidian-file-icon');
      fileIcon.setAttribute('aria-hidden', 'true');
      button.append(fileIcon, make('span', 'obsidian-file-label', nameOf(filename)));
      button.title = filename;
      if (filename === note) button.setAttribute('aria-current', 'page');
      button.onclick = () => selectNote(project, filename);
      row.append(button); files.append(row);
    }
    if (query && !visible.length) files.append(make('li', 'obsidian-empty', 'No matching notes'));
  }
  function repaint() {
    refreshFiles(); syncControls();
    if (previewing && revision !== null) {
      renderMarkdown(preview, editor.value, {make, notes, currentNote:note, openNote:followVaultLink, openLink:openLink && followWebLink});
    }
  }
  async function followVaultLink(filename, anchor) {
    const targetProject = project;
    if (filename !== note) await selectNote(project, filename);
    if (!anchor || disposed || !previewing || note !== filename || project !== targetProject) return;
    const heading = [...preview.querySelectorAll('[data-note-anchor]')].find(item => item.dataset.noteAnchor === anchor);
    if (!heading) { setStatus('error', 'Section not found in this note.'); return; }
    preview.scrollTop += heading.getBoundingClientRect().top - preview.getBoundingClientRect().top - 12;
    heading.focus({preventScroll:true});
  }
  async function followWebLink(url) {
    try { await openLink(url); }
    catch (error) { if (!disposed) setStatus('error', error.message || 'This link could not be opened.'); }
  }
  function show(value) {
    if (disposed) return;
    if (typeof value.document !== 'string' || typeof value.revision !== 'string' || typeof value.note !== 'string') throw Error('ARGOS could not read this note.');
    const targetProject = value.project || project;
    if (revision === null || project !== targetProject || note !== value.note) {
      previewing = Boolean(value.exists) && (preferReading ?? true);
    }
    project = targetProject;
    note = value.note;
    noteExists = Boolean(value.exists);
    if (Array.isArray(value.notes)) notes = value.notes;
    if (value.exists && !notes.includes(note)) notes = [...notes, note];
    projectPicker.value = project;
    localStorage.setItem('argos-obsidian-project', project);
    if (value.exists) localStorage.setItem(lastNoteKey(project), note);
    saved = value.document.replace(/\r\n?/g, '\n');
    editor.value = saved;
    revision = value.revision;
    title.textContent = nameOf(note);
    projectName.textContent = value.title || projects.find(item => item.id === project)?.name || '';
    projectName.hidden = !projectName.textContent;
    showDocumentStatus();
    const selection = 'project:' + project + (note === DEFAULT_NOTE ? '' : '\n' + note);
    if (w.vaultProject !== project || w.spec.text !== selection) {
      w.vaultProject = project;
      w.spec.text = selection;
      onSelection();
    }
    repaint();
  }
  async function run(operation, message = 'Loading note…') {
    if (disposed || pending) return;
    setStatus('loading', message);
    pending = Promise.resolve().then(operation);
    syncControls();
    try { await pending; }
    catch (error) { if (!disposed) setStatus('error', error.message); }
    finally { pending = null; if (!disposed) syncControls(); }
  }
  function read(targetProject, targetNote) {
    return call('notes', {action:'vault_read', project:targetProject, note:targetNote, include_notes:true});
  }
  async function selectNote(targetProject, targetNote = localStorage.getItem(lastNoteKey(targetProject)) || DEFAULT_NOTE) {
    if (pending) await pending.catch(() => {});
    if (disposed || !targetProject) return;
    if (dirty()) {
      projectPicker.value = project;
      setStatus('dirty', 'Save or reload your draft before opening another note.');
      return;
    }
    if (targetProject !== project) search.value = '';
    await run(async () => show(await read(targetProject, targetNote)));
    if (!disposed) projectPicker.value = project;
  }
  function selectVault(selection = '') {
    const [scope, requestedNote] = selection.split('\n', 2);
    const requestedProject = scope.startsWith('project:') ? scope.slice(8) : '';
    return selectNote(requestedProject || project || projectPicker.value, requestedNote);
  }
  w.selectVault = selectVault;
  projectPicker.onchange = () => selectNote(projectPicker.value);
  search.oninput = refreshFiles;
  plus.onclick = () => {
    newNote.hidden = !newNote.hidden;
    plus.setAttribute('aria-expanded', String(!newNote.hidden));
    if (!newNote.hidden) newName.focus();
  };
  newNote.onsubmit = async event => {
    event.preventDefault();
    const name = newName.value.trim();
    if (!name) return;
    const target = nameOf(name) + '.md';
    await selectNote(project, target);
    if (note === target && !dirty()) {
      newName.value = ''; newNote.hidden = true; plus.setAttribute('aria-expanded', 'false');
      previewing = false; repaint(); editor.focus();
    }
  };
  editor.oninput = () => {
    showDocumentStatus();
    syncControls();
  };
  toggle.onclick = () => { previewing = !previewing; preferReading = previewing; repaint(); };
  save.onclick = () => run(async () => show(await call('notes', {action:'vault_save', project, note, text:editor.value, expected_revision:revision})), 'Saving note…');
  refresh.onclick = () => {
    if (project) return run(async () => show(await read(project, note)));
    return loadProjects();
  };
  shell.addEventListener('keydown', event => {
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== 's') return;
    event.preventDefault();
    if (!save.disabled) save.click();
  });
  const update = () => { if (!dirty() && project && !pending) refresh.onclick(); };
  const off = window.argosDesktop?.onRuntimeEvent(event => {
    if (event.type === 'notes.changed' && event.id === 'project:' + project) update();
  });
  window.addEventListener('focus', update);
  w.dispose = () => { disposed = true; off?.(); window.removeEventListener('focus', update); };
  async function loadProjects() {
    await run(async () => {
      const value = await call('projects', {action:'list'});
      if (disposed) return;
      projects = (value.projects || []).filter(item => typeof item.id === 'string' && typeof item.name === 'string');
      const empty = make('option', '', 'Choose a project'); empty.value = '';
      projectPicker.replaceChildren(empty);
      for (const item of projects) {
        const option = make('option', '', item.name); option.value = item.id; projectPicker.append(option);
      }
      setStatus('empty', projects.length ? 'Choose a project to browse its notes.' : 'Register a project to start a vault.');
    }, 'Loading projects…');
    if (!disposed && !project) {
      const preferred = localStorage.getItem('argos-obsidian-project') || localStorage.getItem('argos-project-selection');
      const selection = w.spec.text?.startsWith('project:') ? w.spec.text : '';
      if (selection) await selectVault(selection);
      else if (projects.some(item => item.id === preferred)) await selectNote(preferred);
      else if (projects.length === 1) await selectNote(projects[0].id);
    }
  }
  syncControls(); await loadProjects();
}
