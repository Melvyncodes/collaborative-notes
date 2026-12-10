'use strict';

const byId = id => document.getElementById(id);
const draft = byId('draft');
const status = message => { byId('status').textContent = message; };
const session = Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
const id = new URL(location.href).searchParams.get('note');
const api = '/api/notes/' + encodeURIComponent(id || '');
const jsonHeaders = {'Content-Type': 'application/json'};
let displayName = 'Guest ' + session.slice(0, 4);
let base = {body: '', revision: -1};
let remote;
let conflict;
let timer;
let saving = false;
let watchRequest;

function showConflict(note) {
  conflict = note;
  byId('latest').value = note.body;
  byId('conflict').hidden = false;
  status('Draft needs your review.');
}

function resolveConflict(useLatest) {
  base = conflict;
  conflict = undefined;
  byId('conflict').hidden = true;
  if (useLatest) {
    draft.value = base.body;
    status('Latest version loaded.');
  } else {
    save();
  }
}

function reconcile() {
  if (!remote || remote.revision <= base.revision || saving) return;
  const note = remote;
  remote = undefined;
  if (draft.value === note.body || (!conflict && draft.value === base.body)) {
    draft.value = note.body;
    base = note;
    conflict = undefined;
    byId('conflict').hidden = true;
    status('Up to date.');
  } else {
    showConflict(note);
  }
}

function scheduleSave(delay = 350) {
  clearTimeout(timer);
  timer = setTimeout(save, delay);
}

async function save() {
  if (saving || conflict || draft.value === base.body) return;
  saving = true;
  let retryDelay;
  status('Saving…');
  try {
    const response = await fetch(api, {
      method: 'PUT', headers: jsonHeaders,
      body: JSON.stringify({body: draft.value, revision: base.revision})
    });
    const note = await response.json();
    if (response.status === 409) showConflict(note);
    else if (response.ok) {
      base = note;
      status('Saved.');
      retryDelay = 350;
    } else {
      status(note.error || 'Could not save. Your draft is still here.');
      if (response.status >= 500) retryDelay = 1500;
    }
  } catch {
    status('Connection lost. Your draft is here, and saving will retry.');
    retryDelay = 1500;
  } finally {
    saving = false;
    reconcile();
    if (retryDelay && !conflict && draft.value !== base.body) scheduleSave(retryDelay);
  }
}

async function watch() {
  let cursor = '';
  while (true) {
    watchRequest = new AbortController();
    try {
      const params = new URLSearchParams({session, name: displayName, cursor});
      const response = await fetch(api + '/watch?' + params, {signal: watchRequest.signal});
      const snapshot = await response.json();
      if (response.status === 404) {
        status(snapshot.error);
        return;
      }
      if (!response.ok) throw new Error(snapshot.error);
      cursor = snapshot.cursor;
      byId('peers').textContent = snapshot.peers.length ? 'Also here: ' + snapshot.peers.join(', ') : 'Only you are here.';
      if (base.revision < 0) {
        base = snapshot;
        draft.value = snapshot.body;
        draft.disabled = false;
        status('Up to date.');
      } else {
        remote = snapshot;
        reconcile();
        if (byId('status').textContent === 'Reconnecting…') status('Connected.');
      }
    } catch (error) {
      if (error.name === 'AbortError') {
        cursor = '';
        continue;
      }
      if (!saving && !conflict && draft.value === base.body) status('Reconnecting…');
      await new Promise(resolve => setTimeout(resolve, 1200));
    }
  }
}

byId('create').onclick = async () => {
  byId('create').disabled = true;
  try {
    const response = await fetch('/api/notes', {method: 'POST', headers: jsonHeaders});
    const note = await response.json();
    if (!response.ok) throw new Error(note.error);
    location.search = new URLSearchParams({note: note.id}).toString();
  } catch (error) {
    status(error.message);
    byId('create').disabled = false;
  }
};

byId('share').onclick = async () => {
  try {
    await navigator.clipboard.writeText(location.href);
    status('Invite link copied.');
  } catch {
    status('Copy the invite link from your address bar.');
  }
};

if (id) {
  byId('home').hidden = true;
  byId('workspace').hidden = false;
  byId('share').hidden = false;
  byId('name').value = displayName;
  byId('identity').onsubmit = event => {
    event.preventDefault();
    const name = byId('name').value.trim();
    if (name) {
      displayName = name;
      watchRequest?.abort();
    }
  };
  draft.oninput = () => {
    if (!conflict) {
      status('Unsaved changes…');
      scheduleSave();
    }
  };
  byId('take-latest').onclick = () => resolveConflict(true);
  byId('keep-draft').onclick = () => resolveConflict(false);
  watch();
}
