const URL_PATH = 'api/bulk-transfer';
const TYPES = {
  setting: 'Settings', effect: 'Effects', map: 'Maps', scene: 'Scenes and device setup',
  playlist: 'Playlists', schedule: 'Schedules', category: 'Categories', arrangement: 'Arrangements',
};
const ACTIONS = { overwrite: 'Overwrite', merge: 'Merge', skip: 'Skip' };

const $ = (selector) => document.querySelector(selector);
function el(tag, props, ...children) {
  const element = Object.assign(document.createElement(tag), props);
  element.append(...children);
  return element;
}

async function request(query = '', options) {
  const response = await fetch(URL_PATH + query, options);
  const info = await response.json().catch(() => ({}));
  if (response.status === 401) { location.reload(); }
  if (!response.ok) { throw new Error(info.error || `Bulk transfer request failed (HTTP ${response.status}).`); }
  return info;
}

function post(body) {
  return { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
}

function size(bytes) {
  for (const unit of ['B', 'KiB', 'MiB', 'GiB']) {
    if (bytes < 1024 || unit === 'GiB') { return `${Number(bytes.toFixed(1))} ${unit}`; }
    bytes /= 1024;
  }
}

function transfer(query, body, contentType, progress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const downloading = body === null;
    xhr.open(downloading ? 'GET' : 'POST', URL_PATH + query);
    if (contentType) { xhr.setRequestHeader('Content-Type', contentType); }
    xhr.responseType = downloading ? 'blob' : 'json';
    if (downloading) {
      xhr.onprogress = (event) => progress('Downloading ZIP', event);
    } else {
      xhr.upload.onprogress = (event) => progress('Uploading ZIP', event);
      xhr.upload.onload = () => progress('Reading the archive…');
    }
    xhr.onload = async () => {
      const contentType = xhr.getResponseHeader('Content-Type')?.split(';')[0].trim().toLowerCase();
      if (xhr.status >= 200 && xhr.status < 300) {
        if (downloading && (contentType !== 'application/zip' || !xhr.response?.size)) {
          reject(new Error(`The server did not return a ZIP archive (HTTP ${xhr.status}).`));
        } else {
          resolve(xhr.response);
        }
        return;
      }
      if (xhr.status === 401) { location.reload(); }
      let info = xhr.response;
      if (downloading && info) {
        try {
          if (contentType === 'text/plain') {
            info = { error: (await info.slice(0, 512).text()).trim() };
          } else if (contentType === 'application/json') {
            info = JSON.parse(await info.text());
          }
        } catch { info = null; }
      }
      const action = downloading ? 'export' : 'upload';
      const detail = typeof info?.error === 'string' && info.error ? ` ${info.error}` : '';
      reject(new Error(`Bulk ${action} failed (HTTP ${xhr.status}).${detail}`));
    };
    xhr.onerror = () => reject(new Error('The connection was lost during the transfer.'));
    xhr.send(body);
  });
}

export function bindBulkTransfer() {
  const dialog = $('#bulk-dialog'), close = $('#bulk-close'), all = $('#bulk-all');
  const exportPanel = $('#bulk-export-panel'), importPanel = $('#bulk-import-panel');
  const exportTab = $('#bulk-show-export'), importTab = $('#bulk-show-import');
  const download = $('#bulk-export'), upload = $('#bulk-import'), file = $('#bulk-file');
  const restart = $('#bulk-restart'), cancel = $('#bulk-cancel'), meter = $('#bulk-progress');
  const note = $('#bulk-note'), newPort = $('#bulk-new-port');
  let mode, groups = [], importGroups = [], draft, status = {}, busy = false;
  let exportNote = {}, importNote = {};
  let inventoryLoaded = false;
  const choices = new Map();

  function message(text = '', bad = false) {
    note.textContent = text;
    note.classList.toggle('bad', bad);
  }

  function progress(label, event) {
    if (event?.lengthComputable) {
      meter.value = event.loaded / event.total;
      message(`${label} · ${Math.floor(meter.value * 100)}% · ${size(event.loaded)} of ${size(event.total)}`);
    } else {
      meter.removeAttribute('value');
      message(event ? `${label} · ${size(event.loaded)}` : label);
    }
  }

  function setBusy(value, showProgress = value) {
    busy = value;
    exportPanel.disabled = importPanel.disabled = exportTab.disabled = importTab.disabled = close.disabled = value;
    meter.hidden = !showProgress;
    if (!value) { meter.removeAttribute('value'); }
  }

  function showMode(next) {
    mode = next;
    for (const [tab, panel, name] of [[exportTab, exportPanel, 'export'], [importTab, importPanel, 'import']]) {
      const active = name === mode;
      tab.classList.toggle('primary', active);
      tab.setAttribute('aria-pressed', active);
      panel.hidden = !active;
    }
    const current = mode === 'export' ? exportNote : importNote;
    message(current.text, current.bad);
    newPort.hidden = mode !== 'import' || !status.restarting || !$('#bulk-reopen').hasAttribute('href');
  }

  function selectState(input, checked, count) {
    input.checked = checked > 0 && checked === count;
    input.indeterminate = checked > 0 && checked < count;
  }

  function countSelection(sections) {
    let selected = 0, total = 0;
    for (const { box, inputs, summary, kind } of sections) {
      const count = inputs.filter(input => input.checked).length;
      selectState(box, count, inputs.length);
      summary.textContent = `${TYPES[kind]} (${count} of ${inputs.length})`;
      selected += count;
      total += inputs.length;
    }
    return { selected, total };
  }

  function updateSelection() {
    const { selected, total } = countSelection(groups);
    all.disabled = !total;
    selectState(all, selected, total);
    download.disabled = !selected;
    $('#bulk-count').textContent = total ? `${selected} of ${total} selected` : '';
  }

  function updateImportSelection() {
    countSelection(importGroups);
    upload.disabled = !importGroups.some(({ kind, inputs }) =>
      choices.get(kind).value !== 'skip' && inputs.some(input => input.checked));
  }

  function objectGroups(objects, container, update, importing = false) {
    const groups = [];
    const byType = new Map(Object.keys(TYPES).map(kind => [kind, []]));
    for (const row of objects) { byType.get(row.type)?.push(row); }
    const sections = [];
    for (const [kind, rows] of byType) {
      if (!rows.length) { continue; }
      const box = el('input', { type: 'checkbox', checked: true });
      box.setAttribute('aria-label', `Select all ${TYPES[kind].toLowerCase()}`);
      const summary = el('summary', {});
      const inputs = [];
      const list = el('div', { className: 'bulk-objects' });
      const duplicates = new Set(), labels = new Set();
      for (const row of rows) {
        const label = [row.name, row.detail].join(' · ');
        if (labels.has(label)) { duplicates.add(label); }
        labels.add(label);
      }
      for (const row of rows.sort((a, b) => a.name.localeCompare(b.name))) {
        const input = el('input', { type: 'checkbox', checked: true, value: importing ? row.index : row.key });
        const detail = duplicates.has([row.name, row.detail].join(' · '))
          ? [row.detail, JSON.parse(row.key)[2]].filter(Boolean).join(' · ') : row.detail;
        const name = el('span', {}, row.name);
        if (detail) { name.append(el('span', { className: 'bulk-detail' }, ` · ${detail}`)); }
        inputs.push(input);
        list.append(el('label', { className: 'bulk-check' }, input, name));
      }
      box.addEventListener('change', () => {
        for (const input of inputs) { input.checked = box.checked; }
        update();
      });
      list.addEventListener('change', update);
      const section = el('div', { className: 'bulk-type' }, box, el('details', {}, summary, list));
      if (importing) {
        const select = el('select', {}, ...Object.entries(ACTIONS).map(([value, text]) =>
          el('option', { value, textContent: text })));
        select.value = 'overwrite';
        select.setAttribute('aria-label', `Import action for ${TYPES[kind].toLowerCase()}`);
        select.addEventListener('change', update);
        choices.set(kind, select);
        section.append(select);
      }
      sections.push(section);
      groups.push({ box, inputs, summary, kind });
    }
    container.replaceChildren(...sections);
    return groups;
  }

  function showStatus(info) {
    status = info;
    $('#bulk-pending').hidden = !info.pending;
    file.disabled = !!info.pending;
    restart.disabled = cancel.disabled = !!info.restarting;
    $('#bulk-actions').hidden = !draft || !!info.pending;
    const count = `${info.objects} object${info.objects === 1 ? '' : 's'}`;
    const text = info.error || (info.state === 'queued' ? `${count} queued. Restart LED Studio to apply the import.`
      : info.state === 'applied' ? `Imported ${count}.` : '');
    importNote = { text: [text, info.warning].filter(Boolean).join(' '), bad: !!info.error };
    if (mode === 'import') { showMode(mode); }
  }

  async function open(initialMode) {
    if (dialog.open) { return; }
    showMode(initialMode);
    dialog.showModal();
    setBusy(true);
    progress(initialMode === 'import' ? 'Checking import status…' : 'Loading objects…');
    inventoryLoaded = false;
    const [inventory, current] = await Promise.allSettled([request('?inventory=1'), request()]);
    if (inventory.status === 'fulfilled') {
      groups = objectGroups(inventory.value.objects, $('#bulk-types'), updateSelection);
      exportNote = { text: inventory.value.objects.length ? '' : 'There are no objects to export.' };
      inventoryLoaded = true;
    } else {
      groups = objectGroups([], $('#bulk-types'), updateSelection);
      exportNote = { text: inventory.reason.message, bad: true };
    }
    updateSelection();
    showStatus(current.status === 'fulfilled' ? current.value : { error: current.reason.message });
    setBusy(false);
    showMode(initialMode === 'import' || status.pending ? 'import' : 'export');
    close.focus();
    if (status.restarting) { waitForRestart(status.studio); }
  }

  $('#bulk-open').addEventListener('click', () => open('export'));
  close.addEventListener('click', () => dialog.close());
  dialog.addEventListener('cancel', event => { if (busy) { event.preventDefault(); } });
  exportTab.addEventListener('click', () => showMode('export'));
  importTab.addEventListener('click', () => showMode('import'));
  all.addEventListener('change', () => {
    for (const { inputs } of groups) {
      for (const input of inputs) { input.checked = all.checked; }
    }
    updateSelection();
  });

  download.addEventListener('click', async () => {
    if (!inventoryLoaded || busy) { return; }
    const objects = groups.flatMap(group => group.inputs.filter(input => input.checked).map(input => input.value));
    setBusy(true);
    progress('Creating the ZIP archive…');
    try {
      const { token } = await request('?export=1', post({ objects }));
      const query = `?export=${encodeURIComponent(token)}`;
      while (!(await request(query)).ready) {
        await new Promise(resolve => setTimeout(resolve, 2000));
      }
      progress('Downloading ZIP…');
      const archive = await transfer(query + '&download=1', null, null, progress);
      const url = URL.createObjectURL(archive);
      const now = new Date();
      const date = new Date(now - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
      const link = el('a', { href: url, download: `led-studio-${date}.zip` });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      exportNote = { text: `ZIP ready · ${size(archive.size)}` };
    } catch (err) {
      exportNote = { text: err.message, bad: true };
    } finally {
      setBusy(false);
      showMode('export');
      download.focus();
    }
  });

  file.addEventListener('change', async () => {
    const archive = file.files[0];
    if (!archive || busy) { return; }
    draft = null;
    $('#bulk-actions').hidden = true;
    setBusy(true);
    progress('Uploading ZIP…');
    try {
      draft = await transfer('?inspect=1', archive, 'application/zip', progress);
      choices.clear();
      importGroups = objectGroups(draft.objects, $('#bulk-import-types'), updateImportSelection, true);
      $('#bulk-actions').hidden = false;
      updateImportSelection();
      importNote = {};
    } catch (err) {
      file.value = '';
      importNote = { text: err.message, bad: true };
    } finally {
      setBusy(false);
      showMode('import');
      (draft ? choices.values().next().value : file).focus();
    }
  });

  upload.addEventListener('click', async () => {
    setBusy(true);
    progress('Validating objects and preparing the import…');
    try {
      const actions = Object.fromEntries([...choices].map(([kind, select]) => [kind, select.value]));
      const objects = importGroups.flatMap(({ kind, inputs }) => actions[kind] === 'skip' ? []
        : inputs.filter(input => input.checked).map(input => Number(input.value)));
      const info = await request('?apply=1', post({ token: draft.token, actions, objects }));
      draft = null;
      file.value = '';
      showStatus(info);
    } catch (err) {
      importNote = { text: err.message, bad: true };
      file.value = '';
    } finally {
      setBusy(false);
      showMode('import');
      (status.pending ? restart : file).focus();
    }
  });

  cancel.addEventListener('click', async () => {
    setBusy(true, false);
    try { showStatus(await request('', { method: 'DELETE' })); }
    catch (err) { importNote = { text: err.message, bad: true }; }
    finally { setBusy(false); showMode('import'); (status.pending ? cancel : file).focus(); }
  });

  async function waitForRestart(port) {
    const page = new URL(location.href);
    page.searchParams.set('bulk', 'import');
    const currentPort = Number(page.port || (page.protocol === 'https:' ? 443 : 80));
    const moved = port && port !== currentPort;
    setBusy(true);
    progress('Restarting LED Studio and applying the import…');
    if (moved) {
      page.port = port;
      $('#bulk-reopen').href = page.href;
      newPort.hidden = false;
    }
    for (let attempt = 0; attempt < 30; attempt++) {
      await new Promise(resolve => setTimeout(resolve, 1500));
      try {
        const info = await request('', { signal: AbortSignal.timeout(2500) });
        if (!info.restarting && (info.state === 'applied' || info.state === 'failed')) {
          page.port = location.port;
          location.replace(page.href);
          return;
        }
      } catch { /* The old listener may be down while the server starts. */ }
      if (moved && attempt === 9) {
        message('The server may be ready on the imported port. Open Studio there to see the result.');
      }
    }
    setBusy(false);
    importNote = { text: moved ? 'Open Studio on the imported port to check the result.'
      : 'Studio has not reported the import result yet. Reopen the dialog to check again.' };
    showMode('import');
    restart.disabled = cancel.disabled = true;
    close.focus();
  }

  restart.addEventListener('click', async () => {
    setBusy(true);
    progress('Requesting a server restart…');
    try {
      const info = await request('?restart=1', post({}));
      status.restarting = true;
      await waitForRestart(info.studio);
    } catch (err) {
      setBusy(false);
      importNote = { text: err.message, bad: true };
      showMode('import');
    }
  });
  return open;
}
