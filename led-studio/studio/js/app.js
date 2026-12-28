import { TreeViewer } from './viewer.js';
import { openSetup } from './setup.js';
import { createWizard, compositionOf } from './wizard.js';
import { createBuilder, okToLoad } from './builder.js';
import { publishDesign } from './publish.js';
import { bindPreviewScene, loadRoom, partsFor, sliceOf, deviceData, showRoom } from './room.js';
import { isFlat, sceneShape, thumbDots, thumbFit } from './shape.js';
import { ask, tell, askText } from './dialogs.js';
import { createSolids } from './solid.js';
import { createShows } from './shows.js';
import { qrSvg } from './qr.js';
import { openExclusions } from './exclusions.js';

const VIEW_KEY = 'led-studio-view';       // View settings saved between visits.
try {
  const old = 'twin' + 'kly-studio-view', was = localStorage.getItem(old);      // Key from an earlier version.
  if (was !== null) { if (localStorage.getItem(VIEW_KEY) === null) { localStorage.setItem(VIEW_KEY, was); } localStorage.removeItem(old); }
} catch (err) { /* Without storage, keep the settings for this visit. */ }

const $ = (s) => document.querySelector(s);
function el(tag, props, ...kids) {
  const node = document.createElement(tag);
  Object.assign(node, props || {});
  for (const k of kids) { node.append(k); }
  return node;
}

// If the Studio PIN session is absent or expired, the server returns HTTP 401.
// Reload the page to show the keypad.
const plainFetch = window.fetch.bind(window);
window.fetch = async (...args) => {
  const res = await plainFetch(...args);
  if (res.status === 401) { location.reload(); }
  return res;
};

const NAME_RE = /^[A-Za-z0-9 _\-()']{1,60}$/;

// Scene geometry
// A controller map normalizes width, height, and depth independently.
// shape.js supplies the display proportions for all views.
// The server saves the Height setting as "tall" with the map. Cards and the Remote use the same height.
// For a flat map, use a front view without rotation or depth shading.
const heightFor = (coords, strings, kept) => sceneShape(coords, strings, kept).tall;
const depthFor = (coords, strings) => sceneShape(coords, strings).deep;

// Earlier versions stored the height in each browser. Use only the height from the scene map.
try { localStorage.removeItem('led-studio-heights'); } catch (err) { /* no storage */ }

// Save a Height slider change for the scene. Update the positions in Remote previews.
// Use RGBW if any device has a white LED. Use RGB to show warm white on other devices.
const profileFor = (layout) => (layout && (layout.devices || []).some((d) => d.profile === 'RGBW') ? 'rgbw' : 'rgb');

// Use a tree with 400 LEDs from the base to the top before setup.
function exampleLayout() {
  const n = 400, coords = [];
  for (let i = 0; i < n; i++) {
    const t = i / (n - 1), a = t * Math.PI * 2 * 16, r = 0.96 * (1 - t) + 0.03;
    coords.push(+(r * Math.cos(a)).toFixed(5), +t.toFixed(5), +(r * Math.sin(a)).toFixed(5));
  }
  return { ledCount: n, strings: [[0, n]], coords, devices: [{ name: 'Example lights', ip: '', product: '', leds: n, offset: 0, profile: 'RGB', frameRate: 12, movieCapacity: 0 }] };
}

let heightTimer = 0;
function keepHeight() {
  state.layout.tall = viewer.opts.yScale;
  thumbs.clear();
  clearTimeout(heightTimer);
  if (state.none) { return; }                               // (example lights: there is no scene to keep it with)
  const sceneId = state.sceneId, tall = viewer.opts.yScale, revision = state.layout.revision;
  heightTimer = setTimeout(async () => {
    try {
      const res = await fetch('api/layout/tall', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Scene': sceneId, 'X-Map-Mark': revision }, body: JSON.stringify({ tall }) });
      if (!res.ok) { throw new Error(await res.text()); }
      if (sceneId === state.sceneId) { await sendShape(sceneId, state.layout); }
    } catch (err) { publishNote('The height could not be saved: ' + err.message, 'bad'); }
  }, 500);
}

// Send the current preview positions to the Remote.
// The server can update the image positions without a new render. Skip previews with matching positions.
async function sendShape(sceneId, layout) {
  const coords = Float64Array.from(layout.coords), dots = thumbDots(coords, layout.ledCount, sceneShape(coords, layout.strings, layout.tall));
  await fetch('api/remote/shape', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Scene': sceneId, ...(layout.revision ? { 'X-Map-Mark': layout.revision } : {}) }, body: JSON.stringify({ count: dots.leds.length, xy: dots.xy }) });
}
// Set the main preview geometry when the page opens or the scene map changes.
function applyShape() {
  state.flat = isFlat(state.coords);
  editor.flatShown = null;                                  // the editor's picture follows the saved map again
  viewer.opts.zScale = depthFor(state.coords, state.layout && state.layout.strings);
  viewer.setOption('yScale', heightFor(state.coords, state.layout && state.layout.strings, state.layout && state.layout.tall));
  const tick = (key, on) => { viewer.setOption(key, on); const box = document.querySelector(`[data-opt="${key}"]`); if (box) { box.checked = on; } };
  if (state.flat) { tick('hideFar', false); tick('autoRotate', false); }
  const height = document.querySelector('[data-opt="yScale"]');
  if (height) { height.value = viewer.opts.yScale; }
  viewer.resetCamera();
  if (state.flat) { viewer.yaw = 0; viewer.pitch = 0.03; }
}
const RUN_TIMEOUT_MS = 20000;

const state = {
  layout: null, coords: null, capacity: 0,
  mine: [],
  current: null, code: '', original: '',
  settings: null, settingsSig: '',
  anim: null, shownFrame: -1, shownAnim: null,
  playing: true, t: 0, speed: 1,
  fps: 12, profile: 'rgb',
  query: '',
  errorLine: null
};

let viewer = null;                // made in init(), so a browser without WebGL gets a message instead of a dead page
let rgb = null;
let worker = null, runId = 0, runTimer = 0, rerunTimer = 0;

// Studio navigation
// The sidebar selects effects, the Effect Wizard, tools, settings, or an open workspace.

const ui = { page: 'effects' };
const builder = createBuilder({ confirmDelete: (what, detail) => confirmDelete(what, detail), withPin: (answer) => withPin(answer) });
// Playlists and Schedule use shows.js. Read page data when it is necessary.
const shows = createShows({
  $, el, ask, askText, confirmDelete: (what, detail) => confirmDelete(what, detail), withPin: (answer) => withPin(answer),
  effects: () => state.mine.map((e) => e.name), get cats() { return cats; }, get thumbs() { return thumbs; }, wantThumbs: () => fillThumbs()
});

// The scene selector normally shows the current device group.
// In the Scene Builder, it shows the loaded arrangement.
// A loaded arrangement name stays until another selection replaces it.
function showPillName() {
  const here = scenes.list.find((s) => s.id === scenes.current);
  // Show the empty-scene label before device setup. Keep the name of a saved Scene Builder arrangement.
  if (here && here.setup === false && ui.page !== 'builder' && !onRoom() && !pillScene()) { return; }
  const name = ui.page === 'builder' ? builder.sceneName() || 'Whole scene' : onRoom() ? state.roomName : pillScene() || (here ? here.name : '');
  if (name) { $('#lights-count').textContent = name; }
}
const pageKey = () => (ui.page === 'work' && state.current ? 'work:' + state.current.id : ui.page);
const pillScene = () => (state.pillScene && state.pillScene.at === pageKey() ? state.pillScene.name : '');

// Load a saved arrangement without leaving the page.
// Update the scene selector and render new previews for whole-scene effects. current identifies the selected scene.
async function sceneHere(name, current) {
  const at = pageKey();
  if (name) {
    try {
      const res = await fetch('api/builder', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ load: name }) });
      if (!res.ok) { throw new Error(await res.text()); }
    } catch (err) {
      const text = 'That scene could not be loaded: ' + (err.message || 'the server did not answer.');
      setStatus(text, 'error');
      if (ui.page === 'effects') { $('#effects-sub').textContent = text; }        // each page says it where it says such things
      if (ui.page === 'devices') { $('#device-note').className = 'note bad'; $('#device-note').textContent = text; }
      return;
    }
    rearranged();
  }
  state.pillScene = { at, name: name || current || 'Whole scene' };
  showPillName();
}

// The scene selector has Devices and Scenes lists.
// Devices selects a light group. Scenes loads a saved Scene Builder arrangement on the current page.
// The Effect Wizard and Transitions use the arrangement. Other pages show its name in the selector.
async function pillMenu(button) {
  const old = document.querySelector('.wz-pop');
  if (old) { if (old.shut) { old.shut(); } else { old.remove(); } if (old.dataset.k === 'pill') { return; } }
  const pop = el('div', { className: 'wz-pop pill-pop' });
  pop.dataset.k = 'pill';
  pop.setAttribute('role', 'dialog');
  pop.setAttribute('aria-label', 'Devices and scenes');
  const away = (e) => { if (!pop.contains(e.target) && !button.contains(e.target)) { shut(); } };
  const onKey = (e) => { if (e.key === 'Escape') { shut(); } };
  const shut = () => { pop.remove(); document.removeEventListener('pointerdown', away, true); document.removeEventListener('keydown', onKey); };
  pop.shut = shut;
  const list = el('div', { className: 'pill-list' });
  const tabs = el('div', { className: 'pill-tabs' });
  let built = null, turn = 0;
  const row = (text, on, note, go) => {
    const b = el('button', { type: 'button', className: 'sb-pop-open' + (on ? ' on' : '') }, el('span', { textContent: text }), note ? el('small', { textContent: note }) : '');
    b.addEventListener('click', () => { shut(); go(); });
    list.append(b);
  };
  const fill = async (which) => {
    const mine = ++turn;                                    // a slow answer must not fill a tab that has been left
    for (const b of tabs.children) { b.classList.toggle('on', b.dataset.tab === which); b.setAttribute('aria-selected', String(b.dataset.tab === which)); }
    list.textContent = '';
    if (which === 'devices') {
      for (const s of scenes.list) { row(s.name, s.id === scenes.current && !onRoom() && !pillScene(), awayText(s) ? awayText(s) : `${s.leds.toLocaleString()} lights`, () => { if (s.id !== scenes.current) { switchScene(s.id); } else if (onRoom()) { state.roomAgain = false; leaveRoom(); showPillName(); runTransitions(); } else if (pillScene()) { state.pillScene = null; showPillName(); } }); }
      return;
    }
    if (!built) { try { built = await (await fetch('api/builder')).json(); } catch (err) { built = { saved: [] }; } }
    if (mine !== turn) { return; }
    const open = async (name) => {
      if (ui.page === 'wizard') { await wizard.loadScene(name); return; }      // the effect being made is built on that scene (it asks, and redraws)
      if (ui.page === 'work' && state.current && state.current.id === 'tool:transitions') {
        if (name && !await okToLoad(name)) { return; }
        await roomTransitions(name);
        if (name) { rearranged(); }                         // the arrangement changed: effects for the whole scene are drawn again
        return;
      }
      if (ui.page === 'builder') { if (name) { await builder.openScene(name); } return; }
      if (name && !await okToLoad(name)) { return; }
      await sceneHere(name, built.current);
    };
    const shown = ui.page === 'builder' || onRoom() || !!pillScene();        // a scene is what is on screen
    row('Current scene', shown && !built.current, '', () => open(''));
    for (const name of built.saved || []) { row(name, shown && built.current === name, '', () => open(name)); }
  };
  for (const [id, text] of [['devices', 'Devices'], ['scenes', 'Scenes']]) {
    const b = el('button', { type: 'button', className: 'pill-tab', textContent: text });
    b.dataset.tab = id;
    b.setAttribute('role', 'tab');
    b.addEventListener('click', () => fill(id));
    tabs.append(b);
  }
  pop.append(tabs, list);
  document.body.append(pop);
  await fill(ui.page === 'builder' ? 'scenes' : 'devices');
  const at = button.getBoundingClientRect();
  pop.style.minWidth = Math.max(240, at.width) + 'px';
  pop.style.left = Math.max(8, Math.min(window.innerWidth - pop.offsetWidth - 8, at.left + at.width / 2 - pop.offsetWidth / 2)) + 'px';
  pop.style.top = (at.bottom + 6) + 'px';
  document.addEventListener('pointerdown', away, true);
  document.addEventListener('keydown', onKey);
}

// Reload for a different device group and map.
// Keep the open page, effect, tool, or Wizard draft across the reload.
const RETURN_KEY = 'led-return';
async function switchScene(id) {
  if (ui.page === 'work' && state.current && state.current.id === 'tool:strays' && editorChanged()
      && !await ask('Open another scene? The changes you have not saved to this map will be dropped.', { save: saveMapNow })) {
    $('#scene-pick').value = scenes.current;
    return;
  }
  if (state.code !== state.original) {
    if (!await ask('Open another set of lights? The changes to this effect have not been saved.', { yes: 'Open' })) { $('#scene-pick').value = scenes.current; return; }
  }
  if (!keepScriptUpdates()) { $('#scene-pick').value = scenes.current; return; }
  state.original = state.code;                              // answered: the browser need not ask again as the page reloads
  const back = { page: ui.page };
  if (ui.page === 'work' && state.current) { back[state.current.kind === 'tool' ? 'tool' : 'effect'] = state.current.kind === 'tool' ? state.current.id : state.current.name; }
  if (ui.page === 'wizard') { back.wizard = wizard.hold(); }
  try { sessionStorage.setItem(RETURN_KEY, JSON.stringify(back)); } catch (err) { /* it opens on the first page instead */ }
  useScene(id);
  location.reload();
}
async function returnToScreen() {
  let back = null;
  try { back = JSON.parse(sessionStorage.getItem(RETURN_KEY) || 'null'); sessionStorage.removeItem(RETURN_KEY); } catch (err) { back = null; }
  if (!back || !back.page) { return; }
  if (back.page === 'work') {
    const entry = back.tool ? TOOLS.find((x) => x.id === back.tool) : state.mine.find((e) => e.name === back.effect);
    if (entry) { if (back.tool) { await fetchScenes().catch(() => {}); } selectEffect(entry); }
    return;
  }
  if (!document.querySelector(`.nav-item[data-nav="${back.page}"]`)) { return; }
  showPage(back.page);
  if (back.page === 'wizard' && back.wizard && back.wizard.comp) { await wizard.resume(back.wizard); }
}

// Put the current scene selector on the active page's title line.
// Hide it on server settings pages. Update its placement when the active page changes.
const NO_SCENE_BAR = ['tools', 'sync', 'mobile', 'protect', 'advanced', 'playlists', 'schedule'];
function placeSceneBar() {
  const bar = $('#scene-bar');
  const head = [...document.querySelectorAll('#wz-bar, #work-bar, #content .page-head')].find((h) => h.offsetParent !== null || h.contains(bar) && h.getClientRects().length);
  showPillName();
  const off = !head || NO_SCENE_BAR.includes(ui.page);
  if (bar.hidden !== off) { bar.hidden = off; }             // only when it changes: setting it is itself watched
  if (!head || bar.hidden) { return; }
  const before = head.querySelector(':scope > .work-actions, :scope > .page-actions') || (head.children.length > 1 ? head.lastElementChild : null);
  if (bar.parentElement !== head || bar.nextElementSibling !== before) { head.insertBefore(bar, before === bar ? null : before); }
}
let sceneBarSoon = 0;
function watchSceneBar() {
  new MutationObserver(() => { clearTimeout(sceneBarSoon); sceneBarSoon = setTimeout(placeSceneBar, 0); })
    .observe($('#content'), { subtree: true, attributes: true, attributeFilter: ['hidden'] });
  placeSceneBar();
}

function showPage(page) {
  if (page !== ui.page && tree.previewing) { stopTreePreview(); }
  if (page !== 'work' && state.room) { leaveRoom(); }       // the whole scene is only shown on Transitions (it comes back with it)
  ui.page = page;
  $('#page-effects').hidden = page !== 'effects';
  $('#page-wizard').hidden = page !== 'wizard';
  $('#page-tools').hidden = page !== 'tools';
  $('#page-mobile').hidden = page !== 'mobile';
  $('#page-sync').hidden = page !== 'sync';
  $('#page-playlists').hidden = page !== 'playlists';
  $('#page-schedule').hidden = page !== 'schedule';
  if (page === 'playlists') { shows.showPlaylists(); } else { shows.hidden(); }
  if (page === 'schedule') { shows.showSchedule(); }
  $('#page-devices').hidden = page !== 'devices';
  $('#page-builder').hidden = page !== 'builder';
  // After the Scene Builder saves positions, render whole-scene effects again.
  if (page === 'builder') { builder.shown(); } else {
    builder.hidden().then(() => {
      if (!builder.takeMoved()) { return; }
      rearranged();
      // The Wizard may already have opened with the last saved arrangement.
      if (ui.page === 'wizard') { wizard.roomChanged(); }
    });
  }
  $('#page-advanced').hidden = page !== 'advanced';
  if (page === 'advanced') { $('#port-note').textContent = ''; loadPorts(); loadLogging(); loadBulkTransfer(); }
  $('#page-protect').hidden = page !== 'protect';
  if (page === 'protect') { loadProtect(); }
  if (page === 'mobile') { loadMobile(); }
  if (page === 'sync' || page === 'devices') { loadScenes(); }
  if (page === 'wizard') { wizard.shown(); }
  $('#workspace').hidden = page !== 'work';
  const cur = state.current;
  const where = page !== 'work' ? page : !cur || cur.kind !== 'tool' ? 'effects' : cur.id === 'tool:transitions' ? 'transitions' : 'tools';
  for (const b of document.querySelectorAll('.nav-item[data-nav]')) { b.classList.toggle('on', b.dataset.nav === where); }
  if (page === 'effects') { renderGallery(); }
}

// My effects preview cards

const thumbs = new Map();       // effect name -> { fps, frames, count, xy, bytes, seconds } once drawn, or { error }
let cards = [], thumbJob = 0, thumbClock = 0;

function renderGallery() {
  const q = state.query.trim().toLowerCase();
  const match = (e) => !q || e.name.toLowerCase().includes(q);
  const inCat = (e) => !cats.filter || (cats.effects[e.name] || []).includes(cats.filter);
  renderCatRow();
  const grid = $('#effect-grid'), mine = state.mine.filter((e) => match(e) && inCat(e));
  grid.textContent = '';
  cards = [];
  for (const e of mine) {
    const canvas = el('canvas', { width: 220, height: 206 });
    const meta = el('span', { className: 'card-meta', textContent: 'Drawing…' });
    const swatch = el('span', { className: 'swatch' });
    swatch.setAttribute('aria-hidden', 'true');
    const card = el('button', { type: 'button', className: 'card' + (state.current && state.current.id === e.id ? ' on' : '') },
      canvas, swatch, el('span', { className: 'card-body' }, el('span', { className: 'card-name' }, el('span', { textContent: e.name })), meta));
    card.addEventListener('click', () => selectEffect(e));
    grid.append(card);
    cards.push({ entry: e, card, canvas, meta, swatch, shown: -1 });
  }
  $('#nav-count').textContent = state.mine.length || '';
  $('#effects-sub').textContent = !state.mine.length ? 'Nothing saved yet.'
    : q || cats.filter ? `${mine.length} of ${state.mine.length} effects${cats.filter ? ' in ' + cats.filter : ''}${q ? ' match "' + state.query.trim() + '"' : ''}.`
    : `${state.mine.length} effect${state.mine.length === 1 ? '' : 's'} ready to play on your lights.`;
  const none = $('#effects-empty');
  none.hidden = mine.length > 0;
  none.textContent = !state.mine.length ? 'You have no effects yet. Open the Effect Wizard on the left to make your first one.'
    : cats.filter && !q ? 'Nothing is in this category yet. Open an effect and tick the category on the right.' : 'No effects match.';

  for (const c of cards) { labelCard(c); }
  drawThumbs(true);
  fillThumbs();
}
const renderList = () => { if (ui.page === 'effects') { renderGallery(); } else { $('#nav-count').textContent = state.mine.length || ''; } };

// Order the effect colors by frequency. Show each swatch at full brightness to group shades of the same color.
function paletteOf(t) {
  if (t.palette) { return t.palette; }
  const bins = new Map(), stepF = Math.max(1, Math.floor(t.frames / 24)), stepL = Math.max(1, Math.floor(t.count / 300));
  for (let f = 0; f < t.frames; f += stepF) {
    for (let i = 0; i < t.count; i += stepL) {
      const at = (f * t.count + i) * 3, r = t.bytes[at], g = t.bytes[at + 1], b = t.bytes[at + 2], top = Math.max(r, g, b);
      if (top < 60) { continue; }
      const k = 255 / top, R = r * k, G = g * k, B = b * k, key = (R >> 5) << 6 | (G >> 5) << 3 | (B >> 5);
      const e = bins.get(key) || [0, 0, 0, 0];
      e[0] += R; e[1] += G; e[2] += B; e[3]++;
      bins.set(key, e);
    }
  }
  t.palette = [...bins.values()].sort((a, b) => b[3] - a[3]).slice(0, 5).map((e) => `rgb(${Math.round(e[0] / e[3])},${Math.round(e[1] / e[3])},${Math.round(e[2] / e[3])})`);
  return t.palette;
}

function labelCard(c) {
  const t = thumbs.get(c.entry.name);
  if (!t) { return; }
  if (!t.error && c.swatch && !c.swatch.firstChild) { for (const color of paletteOf(t)) { const chip = el('i'); chip.style.background = color; c.swatch.append(chip); } }
  c.card.classList.toggle('bad', !!t.error);
  const tags = (cats.effects[c.entry.name] || []).join(', ');
  c.meta.textContent = t.error ? 'Has an error' : `${t.seconds.toFixed(t.seconds < 10 ? 1 : 0)} s loop${tags ? ' · ' + tags : ''}`;
  if (t.error) { c.meta.title = t.error; }
}

// Render missing previews one at a time to keep the page responsive.
async function fillThumbs() {
  const job = ++thumbJob;
  for (const e of state.mine.slice()) {
    if (job !== thumbJob || !state.coords) { return; }
    if (thumbs.has(e.name)) { continue; }
    let t;
    try {
      t = await wholeCard(e);                     // an effect made for the whole scene is pictured on the whole scene
      if (!t) {
        const a = (await drawDesign(e))[0];
        const p = previewOf(Object.assign({ ledCount: state.layout.ledCount }, a));
        t = { fps: p.fps, frames: p.frames, count: p.count, xy: p.xy, bytes: p.bytes, seconds: a.frameCount / a.fps };
      }
    } catch (err) { t = { error: err.message }; }
    if (job !== thumbJob) { return; }             // drawn for what has since changed: the newer round draws it
    thumbs.set(e.name, t);
    const c = cards.find((x) => x.entry.name === e.name);
    if (c) { labelCard(c); c.shown = -1; }
  }
}

// Assign effects for My whole scene to their own category.
// Show all light groups in their previews.
const WHOLE = 'Whole scene';
let cardRoom = null;

// Clear whole-scene previews after an arrangement change. Render them again for Studio and the Remote.
// Also clear failed preview cards, which can include whole-scene effects. Clear the previous arrangement name.
function rearranged() {
  cardRoom = null;
  state.pillScene = null;
  thumbJob++;                                     // a picture being drawn now is of the old arrangement
  for (const [name, t] of thumbs) { if (t.whole || t.error) { thumbs.delete(name); } }
  publishAll();
  if (ui.page === 'effects') { renderGallery(); } else { fillThumbs(); }
  showPillName();
}
async function inWholeCategory(name) {
  // Use this category only if it exists. The Effect Wizard adds it on the first whole-scene save.
  // A preview render does not restore a category that the user deleted.
  if ((cats.effects[name] || []).includes(WHOLE) || !cats.categories.includes(WHOLE)) { return; }
  cats.effects[name] = (cats.effects[name] || []).concat(WHOLE);
  await saveCats();
  if (ui.page === 'effects') { renderCatRow(); }
}

// Draw a whole-scene preview from the front and slightly above.
// Objects closer to the viewer appear lower. Return no preview for a single-scene effect.
async function wholeCard(entry) {
  const res = await fetch(entry.url);
  if (!res.ok) { throw new Error('Could not load ' + entry.name + '.'); }
  const script = await res.text(), comp = compositionOf(script);
  if (!comp || !comp.room) { return null; }
  inWholeCategory(entry.name);
  cardRoom = cardRoom || loadRoom();
  let room = null;
  try { room = await cardRoom; } catch (err) { cardRoom = null; }
  if (!room || room.parts.length < 2) { return null; }
  const a = (await drawScript(script, null, null, room)).anim, n = room.count, v = room.view;
  const stepLed = Math.max(1, Math.ceil(n / 1100)), stepFrame = Math.max(1, Math.ceil(a.frameCount / 120)), frames = Math.ceil(a.frameCount / stepFrame);
  const leds = [], raw = [];
  let lo = Infinity, hi = -Infinity;
  for (let i = 0; i < n; i += stepLed) {
    const y = v[3 * i + 1] + v[3 * i + 2] * 0.3;                  // seen from a little above: what stands nearer sits lower
    leds.push(i); raw.push(v[3 * i], y);
    lo = Math.min(lo, y); hi = Math.max(hi, y);
  }
  const xy = raw.map((value) => +value.toFixed(3));              // across and up in the same unit: the painter fits it to the card
  const bytes = new Uint8Array(frames * leds.length * 3);
  for (let f = 0, o = 0; f < frames; f++) {
    for (const i of leds) {
      const s = (f * stepFrame * n + i) * 4, w = a.data[s + 3];
      bytes[o++] = Math.min(255, a.data[s] + w); bytes[o++] = Math.min(255, a.data[s + 1] + (w * 178 >> 8)); bytes[o++] = Math.min(255, a.data[s + 2] + (w * 111 >> 8));      // (the white LED is a warm white: #ffb16e at full, the white of 3000 K)
    }
  }
  return { fps: +(a.fps / stepFrame).toFixed(3), frames, count: leds.length, xy, bytes, seconds: a.frameCount / a.fps, whole: true };
}

// Render visible cards. Use one point for each LED and a front view.
function drawThumbs(force) {
  const now = performance.now();
  if (!force && now - thumbClock < 70) { return; }
  thumbClock = now;
  const view = $('#page-effects .page-body').getBoundingClientRect();
  for (const c of cards) {
    const t = thumbs.get(c.entry.name);
    if (!t || t.error) { continue; }
    const box = c.card.getBoundingClientRect();
    if (box.bottom < view.top || box.top > view.bottom) { continue; }
    const f = Math.floor(now / 1000 * t.fps) % t.frames;
    if (f === c.shown && !force) { continue; }
    c.shown = f;
    paintThumb(c.canvas, t, f);
  }
}

// Draw one preview frame with a point for each LED in a front view.
function paintThumb(canvas, t, f) {
  const ctx = canvas.getContext('2d'), W = canvas.width, H = canvas.height, base = f * t.count * 3;
  ctx.globalCompositeOperation = 'source-over';
  ctx.clearRect(0, 0, W, H);
  ctx.globalCompositeOperation = 'lighter';
  const [k, x0, y0] = thumbFit(t.xy, W, H);              // the scene's own proportions, whatever the shape of the card
  for (let i = 0; i < t.count; i++) {
    const r = t.bytes[base + 3 * i], g = t.bytes[base + 3 * i + 1], b = t.bytes[base + 3 * i + 2];
    if (r + g + b < 30) { continue; }
    ctx.fillStyle = `rgb(${r},${g},${b})`;
    const dot = t.whole ? 1.375 : 1.875;                 // small, as lights are in the 3D pictures (a quarter larger than they first were)
    ctx.fillRect(x0 + k * t.xy[2 * i] - dot / 2, y0 - k * t.xy[2 * i + 1] - dot / 2, dot, dot);
  }
}

// Remote name and PIN settings

function showMobile(m) {
  $('#pin-pill').textContent = m.pin ? 'On' : 'Off';
  $('#pin-pill').classList.toggle('on', m.pin);
  $('#pin-set').textContent = m.pin ? 'Change PIN' : 'Set PIN';
  $('#pin-remove').hidden = !m.pin;
  $('#pin-studio').disabled = !m.pin;
  $('#pin-studio').checked = m.pinStudio;
}

// Make a QR code in the page for the phone camera. See qr.js.
const QR_BOXES = [['#mobile-qr', '#mobile-url', '#mobile-qr-box'], ['#mobile-secure-qr', '#mobile-secure-url', '#mobile-secure-qr-box']];
function showQr(button, field, box, on) {
  const picture = on ? qrSvg($(field).value, 232) : '';
  $(box).innerHTML = picture;
  $(box).hidden = !picture;
  $(button).textContent = picture ? 'Hide QR Code' : 'Show QR Code to address';
  $(button).setAttribute('aria-expanded', String(!!picture));
}

// Show the HTTP Remote address and the HTTPS camera mapping address.
// Use the server's network address for phones, including when Studio uses a local address.
async function loadMobile() {
  await loadPorts();
  const here = /^(localhost|127\.\d+\.\d+\.\d+|\[::1\])$/.test(location.hostname);
  const host = here && ports.address ? ports.address : location.hostname;
  $('#mobile-url').value = ports.remote ? `http://${host}:${ports.remote}/` : location.origin + '/';
  $('#mobile-secure').hidden = !ports.secure;
  $('#mobile-secure-url').value = ports.secure ? `https://${host}:${ports.secure}/` : '';
  for (const [button, field, box] of QR_BOXES) { showQr(button, field, box, !$(box).hidden); }      // (a code that is showing follows its address)
  try { showMobile(await (await fetch('api/mobile')).json()); } catch (err) { /* the cards keep what they showed */ }
}

async function saveMobile(change, note, done) {
  note.className = 'note';
  try {
    const send = (body) => fetch('api/mobile', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    let res = await send(change);
    if (res.status === 403) {                     // this browser has not entered the PIN: changing it takes the current one
      const current = ((await askText('Enter the current PIN to change it:', '', { secret: true, digits: true, max: 4 })) || '').trim();
      if (!current) { note.textContent = ''; return; }
      res = await send(Object.assign({ current }, change));
    }
    if (!res.ok) { throw new Error(await res.text()); }
    showMobile(await res.json());
    note.classList.add('good');
    note.textContent = done;
  } catch (err) { note.classList.add('bad'); note.textContent = err.message || 'That did not save.'; }
}

function bindMobile() {
  for (const box of ['#mobile-url', '#mobile-secure-url']) { $(box).addEventListener('focus', () => $(box).select()); }      // (a click takes hold of the whole address)
  for (const [button, field, box] of QR_BOXES) { $(button).addEventListener('click', () => showQr(button, field, box, $(box).hidden)); }
  $('#pin-new').addEventListener('input', () => { $('#pin-new').value = $('#pin-new').value.replace(/\D/g, '').slice(0, 4); });
  $('#pin-set').addEventListener('click', async () => {
    const pin = $('#pin-new').value, note = $('#pin-note');
    if (!/^\d{4}$/.test(pin)) { note.className = 'note bad'; note.textContent = 'Type four digits.'; $('#pin-new').focus(); return; }
    await saveMobile({ pin, pinStudio: $('#pin-studio').checked }, note, 'PIN set. Every phone will be asked for it; this browser stays signed in.');
    $('#pin-new').value = '';
  });
  $('#pin-new').addEventListener('keydown', (e) => { if (e.key === 'Enter') { $('#pin-set').click(); } });
  $('#pin-remove').addEventListener('click', () => saveMobile({ pin: '' }, $('#pin-note'), 'PIN removed. The mobile view is open to everyone on your WiFi again.'));
  $('#pin-studio').addEventListener('change', () => saveMobile({ pinStudio: $('#pin-studio').checked }, $('#pin-note'),
    $('#pin-studio').checked ? 'LED Studio now asks for the PIN too.' : 'LED Studio no longer asks for the PIN.'));
}

// Scenes and sync groups

const scenes = { list: [], current: '' };
const useScene = (id) => { document.cookie = 'led_studio_scene=' + encodeURIComponent(id) + '; path=/; max-age=31536000; samesite=lax'; };
let rateWrite = 0;

async function readScenes(signal) {
  const res = await fetch('api/scenes', { signal });
  if (!res.ok) { throw new Error('Cannot read the list of scenes.'); }
  const got = await res.json();
  const build = got.version ? 'v' + got.version : '';
  if ($('#build-version').textContent !== build) { $('#build-version').textContent = build; }
  return got;
}

async function fetchScenes() {
  try {
    const before = rateWrite;
    const got = await readScenes();
    if (before !== rateWrite) { return scenes; }
    scenes.list = got.scenes; scenes.current = state.sceneId || got.current;
    refreshRates(got.scenes);
  } catch (err) { /* an older server: there is just the one set of lights */ }
  const pick = $('#scene-pick');
  pick.hidden = scenes.list.length < 2;
  pick.textContent = '';
  for (const s of scenes.list) { pick.add(new Option(s.name + (awayText(s) ? ' (' + awayText(s).toLowerCase() + ')' : ''), s.id, false, s.id === scenes.current)); }
  showConnection();
  return scenes;
}

// Device connection status
// The server checks devices also during idle periods. Show the active scene status in the corner.
// Mark offline scenes in the selector. Show Not connected on the Devices page.

const awayText = (s) => {
  const n = (s.devices || []).length, away = s.away || 0;
  return !away ? '' : away >= n ? 'Not connected' : `${away} of ${n} not connected`;
};

function showConnection() {
  const here = scenes.list.find((s) => s.id === scenes.current);
  const dot = $('#lights-dot'), line = $('#lights-away');
  const n = here ? (here.devices || []).length : 0, away = here ? here.away || 0 : 0;
  dot.classList.toggle('some', away > 0 && away < n);
  dot.classList.toggle('away', n > 0 && away >= n);
  line.hidden = !away;
  line.textContent = !away ? '' : away >= n
    ? 'Not connected. Check the lights are powered on and connected to WiFi.'
    : awayText(here) + ': ' + here.devices.filter((d) => d.online === false).map((d) => d.name).join(', ');
}

// Poll the server at intervals. Update lists only after a change and outside a name edit.
let connectionSeen = '', watching = false;
const connectionKey = list => JSON.stringify(list.map(s => [s.id, s.name, s.away || 0,
  (s.devices || []).map(d => [d.target, d.ip, d.name, d.online !== false]),
  s.frameRates?.devices.map(d => [d.index, d.target, d.name, d.fps])]));
async function watchConnection() {
  if (watching) { return; }
  watching = true;
  let got;
  const before = rateWrite;
  const giveUp = new AbortController(), timer = setTimeout(() => giveUp.abort(), 20000);
  try { got = await readScenes(giveUp.signal); } catch (err) { return; }
  finally { clearTimeout(timer); watching = false; }
  if (before !== rateWrite) { return; }
  refreshRates(got.scenes);
  // Let a timing notice appear or clear even while a picker is open or a name is being typed.
  for (const scene of got.scenes) {
    for (const device of scene.frameRates?.devices || []) {
      const warning = document.getElementById(rateWarningId(scene, device));
      if (warning) { showRateWarning(warning, device); }
    }
  }
  const seen = connectionKey(got.scenes);
  if (seen === connectionSeen) { return; }
  connectionSeen = seen;
  const typing = document.activeElement && document.activeElement.closest && document.activeElement.closest('#device-list, #scene-list');
  const picking = document.activeElement === $('#scene-pick');
  if (typing || picking) { connectionSeen = ''; return; }       // try again next time round
  scenes.list = got.scenes; scenes.current = state.sceneId || got.current;
  const pick = $('#scene-pick');
  pick.textContent = '';
  for (const s of scenes.list) { pick.add(new Option(s.name + (awayText(s) ? ' (' + awayText(s).toLowerCase() + ')' : ''), s.id, false, s.id === scenes.current)); }
  showConnection();
  drawDevices();
}

// Send one scene rename, removal, or sync change. Refresh the affected pages and show the result.
async function changeScenes(path, body, done, headers, noteAt) {
  let ok = true, text = done;
  try {
    const res = await fetch(path, { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, headers || {}), body: JSON.stringify(body) });
    if (!res.ok) { throw new Error(await res.text()); }
  } catch (err) { ok = false; text = err.message || 'That did not save.'; }
  await loadScenes();
  const note = $(noteAt || '#sync-note');
  note.className = 'note ' + (ok ? 'good' : 'bad');
  note.textContent = text;
}

async function loadScenes() {
  await fetchScenes();
  const here = scenes.list.find((s) => s.id === scenes.current);
  if (here && state.layout) { showPillName(); }
  drawSync();
  drawDevices();
}

// The Sync page assigns each scene to one group or to no group.
// Scenes with the same group number play in step.
function drawSync() {
  const box = $('#scene-list');
  box.textContent = '';
  const ready = scenes.list.filter((s) => s.setup);
  for (const s of scenes.list) {
    const pick = el('select', { disabled: !s.setup });
    pick.setAttribute('aria-label', 'Sync group for ' + s.name);
    pick.append(new Option('None', '0', false, !s.group));
    for (let g = 1; g <= 9; g++) { pick.append(new Option('Group ' + g, String(g), false, s.group === g)); }
    const partners = s.with || [];
    const state = !s.setup ? 'No lights yet. Open it from the Devices page and run the Setup Wizard.'
      : !s.group ? 'Plays on its own.'
      : partners.length > 3 ? `In step with ${partners.length} other scenes.`      // their names are in the tip: a dozen in a row is a wall of words
      : partners.length ? `In step with ${partners.join(' and ')}.`
      : `Alone in group ${s.group} so far. Put another scene in group ${s.group} to sync them.`;
    box.append(el('div', { className: 'scene-row' + (s.synced ? ' synced' : '') },
      el('label', { className: 'tick' }, 'Sync', pick),
      el('strong', { className: 'scene-title', textContent: s.name }),
      el('div', { className: 'scene-meta', title: partners.length > 3 ? 'In step with ' + partners.join(', ') : '', textContent: (s.setup ? `${s.leds.toLocaleString()} lights · ` : '') + state + (s.playing && s.playing.on && s.playing.name ? ` Playing ${s.playing.name}.` : '') })));
    pick.addEventListener('change', () => {
      const group = Number(pick.value), others = scenes.list.filter((x) => x !== s && x.setup && x.group === group).map((x) => x.name);
      changeScenes('api/sync', { scene: s.id, group },
        !group ? `${s.name} now plays on its own.` : others.length ? `${s.name} now plays in step with ${others.join(' and ')}.` : `${s.name} is in group ${group}. Put another scene in group ${group} to sync them.`);
    });
  }
  const note = $('#sync-note');
  note.className = 'note';
  note.textContent = ready.length < 2 ? 'Sync needs at least two scenes with lights. Add another from the Devices page.' : '';
}

// The fastest device sets the frame count for the shared render.
// A change to a slower device rate does not require a new render.
async function refreshRates(list) {
  const key = JSON.stringify(list.filter(s => s.frameRates?.fps).map(s => [s.id, s.frameRates.fps]));
  const previous = publishing.rates;
  publishing.rates = key;
  if (!state.layout) { return; }
  // Scene lists and the current layout arrive independently on startup. Also
  // compare the loaded rate so a failed or out-of-order read can recover.
  const here = list.find(s => s.id === state.sceneId);
  const changed = !state.none && here?.frameRates?.fps && here.frameRates.fps !== state.layout.playbackFps;
  const redraw = previous && previous !== key;
  if (redraw) { publishAll(); }
  if (!redraw && !changed) { return; }
  if (changed) {
    const old = state.layout;
    if (publishing.rateRead?.key === key && publishing.rateRead.layout === old) { return; }
    const read = publishing.rateRead = { key, layout: old };
    let fresh;
    try {
      fresh = await sceneLayout(here);
      if (publishing.rateRead !== read || publishing.rates !== key || state.layout !== old ||
          fresh.playbackFps !== here.frameRates.fps) { return; }
    } catch (err) { return; }      // Retry when the next scene list arrives.
    finally { if (publishing.rateRead === read) { publishing.rateRead = null; } }
    // Never give unsaved map edits a newer revision if the underlying map also changed.
    if (JSON.stringify(old.memberKeys) !== JSON.stringify(fresh.memberKeys) ||
        old.coords.length !== fresh.coords.length || old.coords.some((v, i) => v !== fresh.coords[i])) {
      publishNote('The map changed. Reload LED Studio.', 'bad');
      return;
    }
    state.layout = fresh;
  }
  designCache.clear();
  cardRoom = null;
  if (tree.previewing && (changed || treeAnim()?.roomMark)) { stopTreePreview(); }
  if (changed) { wizard.mapChanged(); }
  else { wizard.roomChanged(); }
  if (onRoom()) { roomTransitions(); }
  else if (ui.page === 'work' && state.current?.id === 'tool:transitions') { runTransitions(); }
  else if (changed && ui.page === 'work' && state.current && state.current.kind !== 'tool') { run(true, false); }
}

const rateWarningId = (scene, device) => 'rate-warning-' + scene.id + '-' + device.target;
const frameRateOptions = [9, 12, 15, 20, 25, 30, 40];
function showRateWarning(warning, device) {
  let text = device.timingWarning ? 'Frame timing issues detected.' : '';
  if (text && device.fps > frameRateOptions[0]) { text += ' Try lowering FPS for this device.'; }
  if (device.streamError) { text = device.streamError; }
  if (warning.textContent !== text) { warning.textContent = text; }
}

function frameRatePicker(scene, device) {
  const pick = el('select');
  const warning = el('small', { className: 'dev-rate-warning', id: rateWarningId(scene, device) });
  warning.setAttribute('role', 'status');
  showRateWarning(warning, device);
  pick.setAttribute('aria-label', 'Frame rate for ' + device.name);
  pick.setAttribute('aria-describedby', warning.id);
  for (const fps of frameRateOptions) {
    pick.add(new Option(fps === 20 ? '20 fps (Recommended)' : fps + ' fps', fps, false, fps === device.fps));
  }
  pick.addEventListener('change', async () => {
    const fps = Number(pick.value);
    if (pick.disabled || device.fps === fps) { return; }
    pick.disabled = true;
    const note = $('#device-note');
    note.className = 'note';
    note.textContent = 'Saving frame rate…';
    try {
      const res = await fetch('api/frame-rate', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Scene': scene.id },
        body: JSON.stringify({ target: device.target, fps }) });
      const saved = await res.json();
      if (!res.ok) { throw new Error(saved.error || 'Could not save the frame rate.'); }
      const row = saved.devices.find(d => d.target === device.target);
      if (!row) { throw new Error('Choose the device again.'); }
      device.fps = row.fps;
      showRateWarning(warning, row);
      const current = scenes.list.find(s => s.id === scene.id);
      if (current) {
        current.frameRates = saved;
        if (current.maps && saved.map) { current.maps.revision = saved.map; }
        await refreshRates(scenes.list);
      }
      note.className = 'note good';
      note.textContent = device.name + ' · ' + row.fps + ' fps saved.';
    } catch (err) {
      note.className = 'note bad';
      note.textContent = err.message || 'Could not save the frame rate.';
    } finally {
      ++rateWrite;                                  // Ignore any poll issued before the response.
      pick.value = String(device.fps);
      pick.disabled = false;
      await loadScenes();
    }
  });
  return [el('label', { className: 'dev-fps' }, 'Frame rate', pick), warning];
}

// Show each scene's devices and their names on the Devices page.
// The Remote uses the same names. A rename changes server files only.
function drawDevices() {
  connectionSeen = connectionKey(scenes.list);
  const box = $('#device-list');
  box.textContent = '';
  const nameField = (value, label, onSave) => {
    const input = el('input', { type: 'text', value, maxLength: 40 });
    input.setAttribute('aria-label', label);
    const save = el('button', { type: 'button', textContent: 'Rename', disabled: true });
    const changed = () => !!input.value.trim() && input.value.trim() !== value;
    const go = () => { if (changed()) { save.disabled = true; onSave(input.value.trim()); } };
    input.addEventListener('input', () => { save.disabled = !changed(); });
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { go(); } });
    save.addEventListener('click', go);
    return el('div', { className: 'dev-name' }, input, save);
  };
  for (const s of scenes.list) {
    const devices = s.devices || [];
    const open = el('button', { type: 'button', textContent: s.id === scenes.current ? 'Open now' : 'Open in LED Studio', disabled: s.id === scenes.current });
    const remove = el('button', { type: 'button', textContent: 'Remove', disabled: scenes.list.length < 2 && !s.setup });      // (the last one too: an empty scene takes its place)
    const map = el('button', { type: 'button', textContent: shownMaps.has(s.id) ? 'Hide map' : 'Show map', disabled: !s.setup });
    const mapBox = el('div', { className: 'dev-map', hidden: true });
    map.addEventListener('click', () => {
      if (shownMaps.has(s.id)) { shownMaps.delete(s.id); } else { shownMaps.add(s.id); }
      map.textContent = shownMaps.has(s.id) ? 'Hide map' : 'Show map';
      showMap(s, mapBox);
    });
    open.addEventListener('click', () => { if (keepScriptUpdates()) { useScene(s.id); location.reload(); } });
    remove.addEventListener('click', async () => {
      const sure = await confirmDelete(`the scene "${s.name}"`, 'This only removes the device from LED Studio.');
      if (!sure) { return; }
      const wasOpen = s.id === scenes.current;              // (asked before it goes: afterwards another scene is the open one)
      await changeScenes('api/scenes', { remove: s.id }, `"${s.name}" was removed.`, withPin(sure), '#device-note');
      if (wasOpen && !scenes.list.some((x) => x.id === s.id) && keepScriptUpdates()) { location.reload(); }
    });
    const card = el('div', { className: 'dev-card' },
      el('div', { className: 'dev-head' },
        nameField(s.name, 'Name of this scene', (name) => changeScenes('api/scenes', { rename: s.id, name }, `The scene is now called "${name}". The Remote shows the new name within a few seconds.`, null, '#device-note')),
        el('div', { className: 'scene-acts' }, map, open, remove)),
      el('p', { className: 'dev-meta' }, s.setup
        ? `Scene · ${s.leds.toLocaleString()} lights on ${devices.length} device${devices.length === 1 ? '' : 's'}${s.synced ? ' · sync group ' + s.group : ''}`
        : 'Scene · no lights yet. Open it and run the Setup Wizard.',
        awayText(s) ? el('span', { className: 'dev-away', textContent: '· ' + awayText(s) }) : ''));
    // Show available controller and camera maps. Provide a controller map refresh.
    const maps = s.maps || { from: '', maps: [], refresh: false };
    if (s.setup && (maps.maps.length > 1 || maps.refresh)) {
      const row = el('div', { className: 'dev-maps' });
      if (maps.maps.length > 1) {
        const pick = el('select');
        pick.setAttribute('aria-label', 'Map in use for ' + s.name);
        for (const m of maps.maps) {
          const from = m.from === 'studio' ? 'LED Studio' : maps.refresh ? 'Controller' : 'Setup Wizard';
          const label = m.when ? `${from} · ${m.when}` : from;
          pick.append(new Option(m.review ? label + ' · Review' : label, m.from, false, m.from === maps.from));
        }
        pick.addEventListener('change', () => pickMap(s, pick));
        row.append(el('label', { className: 'tick' }, 'Map', pick));
      }
      if (maps.refresh) {
        const again = el('button', { type: 'button', textContent: 'Refresh map from controller' });
        again.addEventListener('click', () => { again.disabled = true; again.textContent = 'Reading…'; changeMap(s, 'api/maps/refresh', {}); });
        row.append(again);
      }
      card.append(row);
    }
    for (const [index, d] of devices.entries()) {
      const rate = s.frameRates?.devices.find(row => row.index === index);
      card.append(el('div', { className: 'dev-row' },
        nameField(d.name, 'Name of this device', (name) => renameDevice(s, d, name)),
        el('span', { className: 'dev-info', textContent: `${d.leds.toLocaleString()} lights · ${d.type === 'hue' ? 'Hue area' : d.type === 'govee' ? 'Govee light' : d.kind} · ${String(d.ip).split('#')[0]}` }),
        d.online === false ? el('span', { className: 'dev-away', title: 'It is not answering. Check it is powered on and connected to WiFi; it is picked up again by itself when it comes back.', textContent: 'Not connected' }) : '',
        ...(rate ? frameRatePicker(s, rate) : [])));
    }
    card.append(mapBox);
    box.append(card);
    if (s.setup && shownMaps.has(s.id)) { showMap(s, mapBox); }
  }
}

// Switch the active map or refresh the controller map from Devices.
// If the active map changes, update preview positions.
// Reload the page to render designs again for the open scene.
function reviewMap(review, original = false) {
  const question = original ? 'Restore the original map and undo later edits?' : 'Reconnect this older map?';
  return ask(`${question} Only continue if the devices, Govee sections and Hue channels are unchanged. Saved for ${review.names.join(', ')}.`,
    { yes: original ? 'Restore' : 'Reconnect' });
}

async function pickMap(scene, pick) {
  pick.disabled = true;
  const from = pick.value, review = scene.maps.maps.find(m => m.from === from)?.review;
  if (review && !await reviewMap(review)) {
    pick.value = scene.maps.from;
    pick.disabled = false;
    return;
  }
  await changeMap(scene, 'api/maps/use', { from, reconnect: review?.tag });
}

async function changeMap(scene, path, body) {
  let ok = true, text = path.endsWith('refresh') ? 'Map read from the controller.' : 'Map changed.';
  try {
    const res = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Scene': scene.id, 'X-Map-Mark': scene.maps.revision }, body: JSON.stringify(body) });
    if (!res.ok) { throw new Error(res.status === 409 ? (await res.json()).error : await res.text()); }
    if ((await res.json()).changed !== false) {
      const got = await fetch('data/layout.json?t=' + Date.now(), { headers: { 'X-Scene': scene.id } });
      if (got.ok) { await sendShape(scene.id, await got.json()).catch(() => {}); }
      if (scene.id === scenes.current) {
        if (!keepScriptUpdates()) { return; }
        try { sessionStorage.setItem(RETURN_KEY, JSON.stringify({ page: 'devices' })); } catch (err) { /* it opens on the first page instead */ }
        location.reload();
        return;
      }
    }
  } catch (err) { ok = false; text = err.message || 'That did not work.'; }
  await loadScenes();
  const note = $('#device-note');
  note.className = 'note ' + (ok ? 'good' : 'bad');
  note.textContent = text;
}

// Show map opens the scene map in its card. Use one color per device.
// Stop rendering if the map closes or changes.
const shownMaps = new Set();
async function showMap(scene, box) {
  box.textContent = '';
  box.hidden = !shownMaps.has(scene.id);
  if (box.hidden) { return; }
  let L = null;
  try {
    const res = await fetch('data/layout.json?t=' + Date.now(), { headers: { 'X-Scene': scene.id } });
    if (res.ok) { L = await res.json(); }
  } catch (err) { L = null; }
  if (!box.isConnected || box.hidden) { return; }
  if (!L || !L.coords || !L.ledCount) { box.append(el('p', { className: 'dev-meta', textContent: 'This scene has no map yet.' })); return; }
  const canvas = el('canvas', { className: 'setup-view' });
  box.append(canvas);
  const coords = Float64Array.from(L.coords), flat = isFlat(coords);
  const strings = L.devices && L.devices.length ? L.devices.map((d) => [d.offset, d.leds]) : [[0, L.ledCount]];
  const rgb = new Uint8Array(L.ledCount * 3);
  strings.forEach((st, k) => {
    const c = strings.length > 1 ? STRING_COLORS[k % STRING_COLORS.length].rgb : [255, 214, 150];
    for (let i = st[0]; i < st[0] + st[1] && i < L.ledCount; i++) { rgb.set(c, 3 * i); }
  });
  const view = new TreeViewer(canvas);
  view.setLayout(coords, L.strings);
  view.opts.zScale = depthFor(coords, L.strings);
  view.setOption('yScale', heightFor(coords, L.strings, L.tall));
  view.setOption('hideFar', false);
  view.setOption('autoRotate', !flat);
  view.resetCamera();
  if (flat) { view.yaw = 0; view.pitch = 0.03; }
  view.setColors(rgb);
  if (strings.length > 1) {
    const devices = L.devices;
    box.append(el('p', { className: 'dev-key' }, ...strings.map((st, k) => el('span', {},
      el('i', { style: `background: rgb(${STRING_COLORS[k % STRING_COLORS.length].rgb.join(',')})` }),
      (devices[k] && devices[k].name) || `Device ${k + 1}`))));
  }
  let last = performance.now();
  const turn = (now) => {
    if (!canvas.isConnected) { return; }
    if (canvas.offsetParent) { view.render(Math.min(0.1, (now - last) / 1000)); }
    last = now;
    requestAnimationFrame(turn);
  };
  requestAnimationFrame(turn);
}

async function renameDevice(scene, device, name) {
  let ok = true, text = `The device is now called "${name}". The Remote shows the new name within a few seconds.`;
  try {
    const res = await fetch('api/device/rename', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Scene': scene.id }, body: JSON.stringify({ target: device.target, name }) });
    if (res.status === 409) { throw new Error('The device changed. Reload and try again.'); }
    if (!res.ok) { throw new Error(await res.text()); }
    const at = state.layout?.memberKeys?.indexOf(device.target) ?? -1;
    if (scene.id === scenes.current && at >= 0 && state.layout.devices[at]) {       // the map on screen carries the names too
      state.layout.devices[at].name = name;
      $('#tree-summary').parentElement.title = state.layout.devices.map((d) => `${d.name}: ${d.leds} lights`).join('\n');
    }
  } catch (err) { ok = false; text = err.message || 'That did not save.'; }
  await loadScenes();
  const note = $('#device-note');
  note.className = 'note ' + (ok ? 'good' : 'bad');
  note.textContent = text;
}

// Automatic Remote publication
// Publish effects from My effects for each scene's lights.
// At startup, publish effects that are missing or have an updated script.
// Also publish after a save or settings change. Keep user settings from the Remote after a script change.

// by identifies this browser page for render claims. A reload keeps this value and its current claims.
function pageMark() {
  let mark = '';
  // Remove the page ID from storage after reading it. Save it again when the page closes.
  // A duplicated active tab gets a new ID.
  try { mark = sessionStorage.getItem('led-page-mark') || ''; sessionStorage.removeItem('led-page-mark'); } catch (err) { /* no storage: a new one each time */ }
  if (!/^studio-[a-z0-9]{4,12}$/.test(mark)) { mark = 'studio-' + Math.random().toString(36).slice(2, 10); }
  window.addEventListener('pagehide', () => { try { sessionStorage.setItem('led-page-mark', mark); } catch (err) { /* as above */ } });
  return mark;
}
const publishing = { busy: false, again: false, pending: new Map(), timer: 0, by: pageMark() };
function publishNote(text, kind) {
  const n = $('#publish-note');
  n.textContent = text;
  n.className = kind || '';
}

// Render one script for one scene. overrides gives settings or null for script defaults.
// edited indicates that the script changed after the settings save.
// room gives the full-scene positions from the Scene Builder.
function drawScript(script, layout, overrides, room, edited, liveSeconds, fps = state.fps) {
  return new Promise((resolve, reject) => {
    const w = new Worker('js/effect-worker.js');
    const giveUp = setTimeout(() => { w.terminate(); reject(new Error('it took too long to draw')); }, RUN_TIMEOUT_MS);
    w.onmessage = (e) => {
      clearTimeout(giveUp); w.terminate();
      const m = e.data;
      if (m.type === 'error') { reject(new Error(m.message)); }
      else { resolve({ anim: { fps: m.fps, frameCount: m.frameCount, ledCount: room ? room.count : layout.ledCount, data: new Uint8Array(m.data) }, settings: m.settings }); }
    };
    w.onerror = (e) => { clearTimeout(giveUp); w.terminate(); reject(new Error(e.message || 'it could not be drawn')); };
    const liveFps = (room || layout).playbackFps;
    w.postMessage({ script, coords: room ? room.coords : Float64Array.from(layout.coords), maxFrameRate: liveFps || fps,
      liveFps, liveSeconds,
      movieCapacity: room ? room.capacity : Math.min(...layout.devices.map((d) => d.movieCapacity || 2000)), profile: room ? room.profile : profileFor(layout), overrides: overrides || null,
      edited: edited === true, parts: room ? partsFor(room) : null, ...deviceData(room || layout) });
  });
}

// Render the script for the selected scene. For My whole scene, render all lights in one pass.
// Use the local slice of those frames for this scene.
// job caches the positions and render during this publication.
async function drawFor(script, layout, overrides, sceneId, job, edited, liveSeconds) {
  const comp = compositionOf(script);
  if (comp && comp.room) {
    const room = job.room || (job.room = await loadRoom());
    const part = room.parts.find((p) => p.id === sceneId);
    if (!part) { return null; }  // Removed in Scene Builder. Never draw it as a standalone device.
    if (layout.revision !== part.layout.revision) {
      publishing.again = true;
      throw new Error('The map changed. Refreshing designs.');
    }
    const key = JSON.stringify([script, overrides || null, edited === true, liveSeconds]);
    if (job.cache?.key !== key) {
      job.cache = null;
      const result = await drawScript(script, layout, overrides, room, edited, liveSeconds);
      job.cache = { key, result };
    }
    const { anim, settings } = job.cache.result;
    const slice = sliceOf(room, anim, sceneId);
    if (!slice) { throw new Error('The scene changed during drawing.'); }
    return { anim: slice, settings, roomMark: room.revision };
  }
  return drawScript(script, layout, overrides, null, edited, liveSeconds);
}

async function uploadDesign(name, a, layout, script, settings, sceneId, roomMark, redrawBy, copyId) {
  const preview = previewOf(a, Float64Array.from(layout.coords), sceneId, layout);
  preview.v = 2;
  try {
    const path = copyId ? 'api/remote/copy' : 'api/remote/publish';
    return await publishDesign(path, sceneId, layout, { id: copyId, name, script, settings: settings || [] }, a, preview, roomMark, redrawBy);
  } catch (err) {
    if (err.status === 409) { publishing.again = true; }
    throw err;
  }
}

// Fetch the revision and coordinates together. A phone may have remapped this scene since Studio opened.
async function sceneLayout(s) {
  const res = await fetch('api/remote/layout', { headers: { 'X-Scene': s.id } });
  if (!res.ok) { throw new Error('Could not read the current map.'); }
  return res.json();
}

// Publish missing or outdated designs for all scenes.
// Compare device maps and whole-scene revisions. Keep unrelated designs and their saved duration.
async function publishAll() {
  if (publishing.busy) { publishing.again = true; return; }
  publishing.busy = true;
  let done = 0;
  const failed = [], job = {};
  try {
    await fetchScenes();
    const rates = publishing.rates;
    const batches = new Map();
    for (const s of scenes.list.filter((x) => x.setup)) {
      const to = { 'X-Scene': s.id };
      const status = await (await fetch('api/remote/status', { headers: to })).json();
      const todo = status.filter((x) => x.state !== 'ok');
      let layout = null;
      try { layout = await sceneLayout(s); } catch (err) { if (todo.length) { failed.push(`${s.name} (its lights have no map yet)`); } continue; }      // the other scenes still get theirs
      to['X-Map-Mark'] = layout.revision;
      try { await sendShape(s.id, layout); } catch (err) { /* its pictures stay as they were until the next time */ }
      for (const x of todo) {
        // Matching room slices share one drawing. A phone's copy belongs to just that one scene.
        const key = JSON.stringify([x.id, x.settings || null, x.edited === true, x.liveSeconds, x.mobile ? s.id : null]);
        if (!batches.has(key)) { batches.set(key, []); }
        const group = batches.get(key);
        if (x.playing) { group.unshift({ s, to, layout, x }); }
        else { group.push({ s, to, layout, x }); }
      }
    }
    const priority = batch => batch[0].x.playing ? 1 : 0;
    const ordered = Array.from(batches.values()).sort((a, b) => priority(b) - priority(a));
    for (const batch of ordered) {
      if (rates !== publishing.rates) { publishing.again = true; break; }
      let script;
      job.cache = null;
      for (const { s, to, layout, x } of batch) {
        if (rates !== publishing.rates) { break; }
        // A phone can also claim a render for a new map. Skip each design with a valid claim from another page.
        try {
          const claim = await fetch('api/remote/claim', { method: 'POST', headers: Object.assign({ 'Content-Type': 'application/json' }, to), body: JSON.stringify({ id: x.id, by: publishing.by, generation: x.generation }) });
          if (claim.status === 409) { publishing.again = true; continue; }
          if (!claim.ok) { throw new Error('Could not reserve this design.'); }
          if (!(await claim.json()).ok) { continue; }
        } catch (err) { failed.push(x.name); continue; }
        publishNote(`Putting effects on the mobile view… ${++done}`);
        try {
          if (x.mobile) {
            const source = await fetch('api/remote/copy/' + encodeURIComponent(x.id), { headers: to });
            if (!source.ok) { throw new Error('Could not read this copy.'); }
            script = (await source.json()).script;
          } else if (script === undefined) {
            const source = await fetch('my-effects/' + encodeURIComponent(x.name) + '.js?t=' + Date.now());
            if (!source.ok) { throw new Error('Could not read this effect.'); }
            script = await source.text();
          }
          const r = x.mobile ? await drawScript(script, layout, x.settings || null, null, false, x.liveSeconds, x.fps)
            : await drawFor(script, layout, x.settings || null, s.id, job, x.edited === true, x.edited ? undefined : x.liveSeconds);
          if (r) { await uploadDesign(x.name, r.anim, layout, script, r.settings, s.id, r.roomMark, publishing.by, x.mobile ? x.id : undefined); }
        } catch (err) { failed.push(`${x.name} (${err.message})`); }
      }
    }
    if (failed.length) { publishNote(`${failed.length} effect${failed.length === 1 ? '' : 's'} could not be put on the mobile view: ${failed.slice(0, 2).join('; ')}`, 'bad'); }
    else if (done) { publishNote('The mobile view is up to date.', 'good'); setTimeout(() => { if (!publishing.busy) { publishNote(''); } }, 6000); }
  } catch (err) { publishNote('Could not update the mobile view: ' + err.message, 'bad'); }
  publishing.busy = false;
  if (publishing.again) { publishing.again = false; publishAll(); }
}

// Queue the script and its choices, never a whole movie per editor. If the
// preview no longer belongs to this edit, draw again from the saved choices.
async function publishCurrent() {
  if (!publishing.pending.size) { return; }
  if (publishing.busy) { scheduleUpdates(); return; }
  const [name, edit] = publishing.pending.entries().next().value;
  const { script, settings, session, liveSeconds } = edit, job = {};
  const shown = session && session === state.editSession && !session.pending && state.code === script ? state.anim : null;
  const failed = [];
  publishing.busy = true;
  try {
    if (edit.restored) {
      // Reopen only the exact saved source. Never execute a script from storage
      // if the gallery entry has changed or disappeared during the reload.
      const entry = state.mine.find(e => e.name === name);
      const source = entry && await fetch(entry.url + '?t=' + Date.now());
      if (!source?.ok || await source.text() !== script) { throw new Error('Reopen the saved effect to check its settings.'); }
      edit.restored = false;
    }
    await fetchScenes();
    const targets = scenes.list.filter(s => s.setup && (!edit.targets || edit.targets.includes(s.id)));
    edit.targets = targets.map(s => s.id);
    for (const s of targets) {
      if (publishing.pending.get(name) !== edit) { break; }
      try {
        const layout = await sceneLayout(s);
        const whole = !!(compositionOf(script) || {}).room;
        const unchanged = shown && s.id === state.sceneId && !whole && state.layout && layout.revision === state.layout.revision && shown.mapMark === layout.revision &&
          layout.coords.length === state.layout.coords.length && layout.coords.every((v, i) => v === state.layout.coords[i]);
        const result = unchanged ? { anim: Object.assign({ ledCount: layout.ledCount }, shown) } : await drawFor(script, layout, settings, s.id, job, false, liveSeconds);
        if (publishing.pending.get(name) !== edit) { break; }
        if (result) { await uploadDesign(name, result.anim, layout, script, settings, s.id, result.roomMark); }
        edit.targets = edit.targets.filter(id => id !== s.id);
      } catch (err) { failed.push(s.name + ' (' + err.message + ')'); }
    }
    if (publishing.pending.get(name) === edit) {
      if (failed.length) { throw new Error(failed.join('; ')); }
      publishNote(`"${name}" updated on the mobile view.`, 'good');
      setTimeout(() => { if (!publishing.busy) { publishNote(''); } }, 5000);
    }
  } catch (err) { publishNote(`"${name}" could not be updated on the mobile view: ${err.message}`, 'bad'); }
  publishing.busy = false;
  if (publishing.pending.get(name) === edit) {
    publishing.pending.delete(name);
    // Retry only failed scenes once, after any other queued edits.
    if (failed.length && !edit.retried) { edit.retried = true; publishing.pending.set(name, edit); }
  }
  if (publishing.pending.size) { scheduleUpdates(); }
  if (publishing.again) { publishing.again = false; publishAll(); }
}
function scheduleUpdates() {
  clearTimeout(publishing.timer);
  publishing.timer = setTimeout(publishCurrent, 1500);
}
function publishSoon() {
  const cur = state.current;
  if (!cur?.mine || state.code !== state.original) { return; }
  const settings = JSON.parse(JSON.stringify(state.settings || []));
  publishing.pending.set(cur.name, { script: state.code, settings, session: state.editSession, liveSeconds: editorSeconds() });
  scheduleUpdates();
}

// Switching devices reloads Studio. Carry only unfinished work to this tab's
// next page, including sliders still waiting for their first preview frame.
const UPDATE_KEY = 'led-script-updates';
function keepScriptUpdates() {
  if (state.editSession?.pending) { publishSoon(); }
  if (!publishing.pending.size) { return true; }
  const ids = scenes.list.filter(s => s.setup).map(s => s.id);
  const edits = Array.from(publishing.pending, ([name, { script, settings, liveSeconds, targets }]) =>
    ({ name, script, settings, liveSeconds, targets: targets || ids }));
  try { sessionStorage.setItem(UPDATE_KEY, JSON.stringify(edits)); return true; }
  catch (err) { publishNote('Wait for the mobile view to finish updating before switching devices.', 'bad'); return false; }
}
function resumeScriptUpdates() {
  let edits;
  try {
    edits = JSON.parse(sessionStorage.getItem(UPDATE_KEY) || '[]');
    sessionStorage.removeItem(UPDATE_KEY);
  } catch (err) { return; }
  if (!Array.isArray(edits)) { return; }
  for (const edit of edits) {
    if (typeof edit?.script !== 'string' || !Array.isArray(edit.settings) || !Array.isArray(edit.targets)) { continue; }
    const { name, script, settings, liveSeconds, targets } = edit;
    publishing.pending.set(name, { script, settings, liveSeconds, targets, restored: true });
  }
  if (publishing.pending.size) { scheduleUpdates(); }
}

// Effect categories

const cats = { categories: [], effects: {}, filter: '' };

async function loadCats() {
  try {
    const got = await (await fetch('api/categories')).json();
    cats.categories = got.categories || []; cats.effects = got.effects || {}; cats.revision = got.revision;
  } catch (err) { /* an older server: no categories */ }
  if (!cats.categories.includes(cats.filter)) { cats.filter = ''; }
}

let categorySave = Promise.resolve(), categoryEpoch = 0, latestCategorySave = 0;
function saveCats(headers, rename) {
  for (const name of Object.keys(cats.effects)) {
    cats.effects[name] = cats.effects[name].filter((c) => cats.categories.includes(c));
    if (!cats.effects[name].length) { delete cats.effects[name]; }
  }
  // Rapid ticks build on the preceding edit. An external revision conflict invalidates the whole queue.
  const snapshot = JSON.parse(JSON.stringify({ categories: cats.categories, effects: cats.effects, rename }));
  const epoch = categoryEpoch, mine = ++latestCategorySave;
  categorySave = categorySave.then(async () => {
    if (epoch !== categoryEpoch) { return 'The categories changed. Check the list and try again.'; }
    try {
      const res = await fetch('api/categories', { method: 'POST', headers: { 'Content-Type': 'application/json', ...headers },
        body: JSON.stringify({ ...snapshot, revision: cats.revision }) });
      if (!res.ok) { throw new Error(await res.text() || 'That did not save.'); }
      const kept = await res.json();
      cats.revision = kept.revision;
      if (mine === latestCategorySave) { cats.categories = kept.categories; cats.effects = kept.effects || {}; }
      return '';
    } catch (err) {
      await loadCats();
      ++categoryEpoch;
      return err.message || 'That did not save.';
    }
  });
  return categorySave;
}

// Select a category above the cards to show its effects. You can add, rename, and delete categories.
function renderCatRow() {
  const row = $('#cat-row');
  row.textContent = '';
  const chip = (label, value) => {
    const b = el('button', { type: 'button', className: 'chip' + (cats.filter === value ? ' on' : ''), textContent: label });
    b.addEventListener('click', () => { cats.filter = value; renderGallery(); });
    return b;
  };
  row.append(chip('All', ''));
  for (const c of cats.categories) { row.append(chip(c, c)); }
  const add = el('button', { type: 'button', className: 'chip plain', textContent: '+ New category' });
  add.addEventListener('click', async () => {
    const name = ((await askText('Name of the new category (for example Halloween):', '', { max: 24 })) || '').trim().slice(0, 24);
    if (!name) { return; }
    if (cats.categories.some((c) => c.toLowerCase() === name.toLowerCase())) { await tell('There is already a category called "' + name + '".'); return; }
    cats.categories.push(name);
    cats.filter = name;
    await saveCats();
    renderGallery();
  });
  row.append(add);
  if (cats.filter) {
    const rename = el('button', { type: 'button', className: 'chip plain', textContent: 'Rename' });
    rename.addEventListener('click', async () => {
      const old = cats.filter, name = ((await askText('New name for "' + old + '":', old, { max: 24 })) || '').trim().slice(0, 24);
      if (!name || name === old) { return; }
      if (cats.categories.some((c) => c !== old && c.toLowerCase() === name.toLowerCase())) { await tell('There is already a category called "' + name + '".'); return; }
      cats.categories = cats.categories.map((c) => (c === old ? name : c));
      for (const k of Object.keys(cats.effects)) { cats.effects[k] = cats.effects[k].map((c) => (c === old ? name : c)); }
      cats.filter = name;
      const problem = await saveCats(undefined, { from: old, to: name });
      if (problem) { cats.filter = old; await tell(problem); }
      renderGallery();
    });
    const drop = el('button', { type: 'button', className: 'chip plain', textContent: 'Delete' });
    drop.addEventListener('click', async () => {
      const sure = await confirmDelete(`the category "${cats.filter}"`, 'The effects in it are not deleted; they just stop being in this category.');
      if (!sure) { return; }
      cats.categories = cats.categories.filter((c) => c !== cats.filter);
      cats.filter = '';
      const problem = await saveCats(withPin(sure));
      renderGallery();
      if (problem) { await tell('Not deleted. ' + problem); }
    });
    row.append(el('span', { className: 'chip-gap' }), rename, drop);
  }
}

// In the workspace, show the categories of the active effect. Select a category to add or remove the effect.
function renderEffectCats() {
  const cur = state.current, box = $('#effect-cats');
  const saved = !!(cur && cur.mine);
  $('#cats-section').hidden = !saved;
  box.textContent = '';
  if (!saved) { return; }
  const mine = cats.effects[cur.name] || [];
  for (const c of cats.categories) {
    const b = el('button', { type: 'button', className: 'chip' + (mine.includes(c) ? ' on' : ''), textContent: c });
    b.setAttribute('aria-pressed', String(mine.includes(c)));
    b.addEventListener('click', async () => {
      const now = cats.effects[cur.name] || [];
      cats.effects[cur.name] = now.includes(c) ? now.filter((x) => x !== c) : now.concat(c);
      renderEffectCats();
      if (await saveCats()) { renderEffectCats(); }           // it did not save: show what is really kept
    });
    box.append(b);
  }
  if (!cats.categories.length) { box.append(el('p', { className: 'empty-note', textContent: 'No categories yet. Make one on the My effects page.' })); }
}

// Deletion confirmation and Preset Protection

const protect = { on: false };
async function loadProtect() {
  try { protect.on = !!(await (await fetch('api/protect')).json()).on; } catch (err) { /* an older server: no protection */ }
  const pill = $('#protect-pill');
  pill.textContent = protect.on ? 'On' : 'Off';
  pill.classList.toggle('on', protect.on);
  $('#protect-current').hidden = !protect.on;
  $('#protect-set').textContent = protect.on ? 'Change PIN' : 'Set PIN';
  $('#protect-remove').hidden = !protect.on;
}

// Ask for deletion confirmation twice. If Preset Protection is on, ask for its PIN.
// Return { pin } to proceed, or null if the user cancels.
function confirmDelete(what, detail) {
  return new Promise((resolve) => {
    const title = el('h2', { tabIndex: -1 }), text = el('p'), pin = el('input', { type: 'password', inputMode: 'numeric', maxLength: 4, placeholder: '••••', autocomplete: 'off', hidden: true });
    pin.setAttribute('aria-label', 'Preset Protection PIN');
    pin.addEventListener('input', () => { pin.value = pin.value.replace(/\D/g, '').slice(0, 4); });
    const note = el('p', { className: 'dialog-note' });
    const cancel = el('button', { type: 'button', textContent: 'Cancel' }), go = el('button', { type: 'button', className: 'danger' });
    const box = el('div', { className: 'dialog-card' }, title, text, pin, note, el('div', { className: 'dialog-buttons' }, cancel, go));
    const root = el('div', { className: 'dialog' }, box);
    root.setAttribute('role', 'alertdialog');
    root.setAttribute('aria-modal', 'true');
    const done = (answer) => { root.remove(); document.removeEventListener('keydown', onKey); resolve(answer); };
    const onKey = (e) => { if (e.key === 'Escape') { done(null); } else if (e.key === 'Enter' && step === 2 && !pin.hidden) { go.click(); } };
    let step = 1;
    const show = () => {
      if (step === 1) {
        title.textContent = `Delete ${what}?`;
        text.textContent = detail;
        go.textContent = 'Delete';
      } else {
        title.textContent = 'Are you sure?';
        text.textContent = `${what[0].toUpperCase() + what.slice(1)} will be deleted. This cannot be undone.` + (protect.on ? ' Preset Protection is on, so the PIN is needed.' : '');
        pin.hidden = !protect.on;
        go.textContent = 'Yes, delete it';
      }
      (step === 2 && protect.on ? pin : cancel).focus();
    };
    cancel.addEventListener('click', () => done(null));
    root.addEventListener('click', (e) => { if (e.target === root) { done(null); } });
    go.addEventListener('click', () => {
      if (step === 1) { step = 2; show(); return; }
      if (protect.on && !/^\d{4}$/.test(pin.value)) { note.textContent = 'Type the four-digit PIN.'; pin.focus(); return; }
      done({ pin: protect.on ? pin.value : '' });
    });
    document.addEventListener('keydown', onKey);
    document.body.append(root);
    loadProtect().then(show);
  });
}
const withPin = (answer) => (answer && answer.pin ? { 'X-Protect-Pin': answer.pin } : {});

function bindProtect() {
  const note = $('#protect-note');
  const send = async (body, done) => {
    note.className = 'note';
    try {
      const res = await fetch('api/protect', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      if (!res.ok) { throw new Error(await res.text()); }
      note.classList.add('good');
      note.textContent = done;
      $('#protect-new').value = ''; $('#protect-current').value = '';
    } catch (err) { note.classList.add('bad'); note.textContent = err.message || 'That did not save.'; }
    loadProtect();
  };
  for (const field of [$('#protect-new'), $('#protect-current')]) {
    field.addEventListener('input', () => { field.value = field.value.replace(/\D/g, '').slice(0, 4); });
  }
  $('#protect-set').addEventListener('click', () => {
    if (!/^\d{4}$/.test($('#protect-new').value)) { note.className = 'note bad'; note.textContent = 'Type four digits for the new PIN.'; $('#protect-new').focus(); return; }
    send({ pin: $('#protect-new').value, current: $('#protect-current').value }, 'Preset Protection is on. The PIN will be asked for before anything is deleted.');
  });
  $('#protect-remove').addEventListener('click', () => send({ pin: '', current: $('#protect-current').value }, 'Preset Protection is off.'));
}

// Advanced port configuration
// Both pages can share one port. The server first opens the new ports and keeps the old ports.
// Confirm the change after this page reaches the new ports. If confirmation fails, the server closes the new ports.

const ports = { remote: 0, studio: 0, fixed: false, default: 8080 };
const pageAt = (port, path) => `${location.protocol}//${location.hostname}:${port}${path}`;

function showPorts(p) {
  Object.assign(ports, p);
  if (document.activeElement !== $('#hosts')) { $('#hosts').value = (p.hosts || []).join(', '); }
  const same = ports.remote === ports.studio;
  $('#port-remote').value = ports.remote;
  $('#port-studio').value = ports.studio;
  $('#port-same').checked = same;
  $('#port-studio').disabled = same || ports.fixed;
  for (const id of ['#port-remote', '#port-same', '#port-save', '#port-reset']) { $(id).disabled = ports.fixed; }
  $('#port-reset').textContent = `Back to ${ports.default}`;
  $('#port-reset').hidden = same && ports.remote === ports.default;
  $('#port-fixed').hidden = !ports.fixed;
  $('#about-remote').textContent = pageAt(ports.remote, '/');
  $('#about-studio').textContent = pageAt(ports.studio, '/studio/');
  $('#about-folder').textContent = p.data && p.data !== p.folder ? `${p.folder} (its data: ${p.data})` : p.folder || '';
  // URLs that open the Remote from Studio.
  for (const a of document.querySelectorAll('a.remote-link[href]')) { a.href = pageAt(ports.remote, '/'); }
  $('#mobile-url').value = pageAt(ports.remote, '/');
}

async function loadPorts() {
  try { showPorts(await (await fetch('api/advanced')).json()); } catch (err) { /* an older server: one port, as the address bar shows */ }
}

// Check whether the server responds at this port. The response body is not necessary.
async function reachable(port) {
  const stop = new AbortController(), timer = setTimeout(() => stop.abort(), 6000);
  try { await fetch(pageAt(port, '/studio/api/ping?t=' + Date.now()), { mode: 'no-cors', cache: 'no-store', signal: stop.signal }); return true; }
  catch (err) { return false; }
  finally { clearTimeout(timer); }
}

async function savePorts(remote, studio) {
  const note = $('#port-note');
  const say = (text, kind) => { note.className = 'note ' + (kind || ''); note.textContent = text; };
  const send = async (body) => {
    const res = await fetch('api/advanced', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    if (!res.ok) { throw new Error(await res.text()); }
    return await res.json();
  };
  if (![remote, studio].every((p) => Number.isInteger(p) && p >= 1024 && p <= 65535)) { say('A port is a whole number from 1024 to 65535.', 'bad'); return; }
  if (studio !== ports.studio && wizard.dirty() && !await ask('LED Studio will move to a new address, and the unsaved effect in the Effect Wizard will not come with it. Carry on?', { save: wizard.save })) { return; }
  const was = ports.studio;
  $('#port-save').disabled = true;
  say('Trying the new port…');
  try {
    const first = await send({ remote, studio });
    if (first.same) { say('Those are the ports already in use.'); showPorts(first); return; }
    const fresh = [...new Set([remote, studio])].filter((p) => p !== ports.remote && p !== ports.studio);
    const reached = (await Promise.all(fresh.map(reachable))).every(Boolean);
    if (!reached) {
      await send({ cancel: true });
      say(`This computer could not reach the server on port ${fresh.join(' or ')} (a firewall on the server may be blocking it). Nothing was changed.`, 'bad');
      return;
    }
    const moved = studio !== was;
    showPorts(await send({ confirm: true }));
    say(moved ? 'Saved. Taking you to the new address…' : 'Saved. The Remote is now at ' + pageAt(remote, '/'), 'good');
    if (moved) { setTimeout(() => { location.href = pageAt(studio, '/studio/'); }, 1200); }
  } catch (err) { say(err.message || 'That did not save.', 'bad'); }
  finally { $('#port-save').disabled = ports.fixed; }
}

// Download the logs and system information as one problem report.
async function loadLogging() {
  try {
    const info = await (await fetch('api/logging')).json();
    $('#log-folder').textContent = info.working ? `The log itself is kept in ${info.folder}` : 'The server could not open its log file, so the report will only describe the setup.';
  } catch (err) { /* an older server: no log to offer */ }
}

function bindLogging() {
  $('#report-get').addEventListener('click', () => { location.href = 'api/report'; });
}

const BULK_URL = 'api/bulk-transfer';

function showBulkTransfer(info) {
  const note = $('#bulk-note');
  $('#bulk-cancel').hidden = !info.pending;
  $('#bulk-import').disabled = !!info.pending;
  note.className = info.error ? 'note bad' : 'note';
  const count = `${info.objects} object${info.objects === 1 ? '' : 's'}`;
  const message = info.error || (info.state === 'queued' ? `${count} queued. Restart LED Studio to apply the import.`
    : info.state === 'applied' ? `Imported ${count}.` : '');
  note.textContent = [message, info.warning].filter(Boolean).join(' ');
}

async function bulkRequest(url, options) {
  const response = await fetch(url, options);
  const info = await response.json().catch(() => ({}));
  if (!response.ok) { throw new Error(info.error || 'The bulk transfer request failed.'); }
  return info;
}

async function loadBulkTransfer() {
  try { showBulkTransfer(await bulkRequest(BULK_URL)); }
  catch (err) { showBulkTransfer({ error: err.message }); }
}

function bindBulkTransfer() {
  const download = $('#bulk-export'), file = $('#bulk-file'), upload = $('#bulk-import'), cancel = $('#bulk-cancel');
  const types = Array.from(document.querySelectorAll('#bulk-types input'));
  const selectedTypes = () => types.filter(input => input.checked);
  $('#bulk-types').addEventListener('change', () => {
    const count = selectedTypes().length;
    $('#bulk-type-summary').textContent = !count || count === types.length ? 'All' : `${count} selected`;
  });
  function filters() {
    const params = new URLSearchParams();
    for (const input of selectedTypes()) { params.append('type', input.value); }
    const name = $('#bulk-name').value.trim();
    if (name) { params.set('name', name); }
    return params;
  }
  download.addEventListener('click', () => {
    const params = filters();
    params.set('download', '1');
    download.href = `${BULK_URL}?${params}`;
  });
  upload.addEventListener('click', () => file.click());
  file.addEventListener('change', async () => {
    const archive = file.files[0];
    file.value = '';
    if (!archive) { return; }
    try {
      const params = filters();
      if (!await ask('Queue this bulk import? Matching objects will be replaced the next time LED Studio starts.', { yes: 'Queue import' })) { return; }
      upload.disabled = true;
      const note = $('#bulk-note');
      note.className = 'note';
      note.textContent = 'Uploading and checking the archive…';
      showBulkTransfer(await bulkRequest(`${BULK_URL}?${params}`, {
        method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: archive
      }));
    } catch (err) {
      await loadBulkTransfer();
      await tell(err.message);
    }
  });
  cancel.addEventListener('click', async () => {
    cancel.disabled = true;
    try { showBulkTransfer(await bulkRequest(BULK_URL, { method: 'DELETE' })); }
    catch (err) { await tell(err.message); }
    finally { cancel.disabled = false; }
  });
}

function bindAdvanced() {
  bindLogging();
  bindBulkTransfer();
  const remote = $('#port-remote'), studio = $('#port-studio'), same = $('#port-same');
  remote.addEventListener('input', () => { if (same.checked) { studio.value = remote.value; } });
  same.addEventListener('change', () => { studio.disabled = same.checked; if (same.checked) { studio.value = remote.value; } else { studio.focus(); } });
  $('#port-save').addEventListener('click', () => savePorts(Number(remote.value), Number(same.checked ? remote.value : studio.value)));
  $('#hosts-save').addEventListener('click', async () => {
    const note = $('#hosts-note');
    try {
      const res = await fetch('api/advanced', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ hosts: $('#hosts').value }) });
      if (!res.ok) { throw new Error(await res.text()); }
      showPorts(await res.json());
      note.className = 'note good'; note.textContent = 'Saved.';
    } catch (err) { note.className = 'note bad'; note.textContent = err.message || 'That did not save.'; }
  });
  $('#port-reset').addEventListener('click', () => savePorts(ports.default, ports.default));
}

// Light and dark display modes

function bindTheme() {
  const root = document.documentElement;
  const label = () => { $('#theme-label').textContent = root.dataset.theme === 'light' ? 'Dark mode' : 'Light mode'; };
  label();
  $('#theme-toggle').addEventListener('click', () => {
    root.dataset.theme = root.dataset.theme === 'light' ? 'dark' : 'light';
    try { localStorage.setItem('led-theme-studio', root.dataset.theme); } catch (err) { /* private browsing: lasts until the page closes */ }
    label();
  });
}

// Tools page

function renderTools() {
  const grid = $('#tool-grid');
  grid.textContent = '';
  for (const t of TOOLS.filter((x) => x.about)) {
    const ico = el('span', { className: 'ico' });
    ico.innerHTML = t.icon;
    const about = Array.isArray(t.about) ? el('ul', {}, ...t.about.map((line) => el('li', { textContent: line }))) : el('p', { textContent: t.about });
    const card = el('button', { type: 'button', className: 'tool-card' }, ico, el('strong', { textContent: t.name }), about, el('span', { className: 'go', textContent: 'Open' }));
    card.addEventListener('click', () => t.open ? t.open() : selectEffect(t));
    grid.append(card);
  }
}

async function loadMine() {
  const names = await (await fetch('api/my-effects')).json();
  state.mine = names.map((name) => ({ id: 'my:' + name, name, mine: true, url: 'my-effects/' + encodeURIComponent(name) + '.js' }));
}

// Strand-end tool
// Find strand ends helps identify strings before removal.
// Light the far end of each strand. Use the same color for both ends on one controller.

const TOOLS = [
  { id: 'tool:exclude', name: 'Exclude LEDs', kind: 'tool', open: () => openExclusions(),
    about: 'Keep individual LEDs or a range dark in every LED Studio design. Preview the selection on your lights.',
    icon: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="4" cy="12" r="2"/><circle cx="12" cy="12" r="4"/><path d="m9 15 6-6"/><circle cx="20" cy="12" r="2"/></svg>' },
  { id: 'tool:ends', name: 'Find strand ends (Twinkly only for now)', kind: 'tool',
    about: 'Lights the far end of every strand in its own color, so you can see where each string stops. Handy when the lights come down.',
    icon: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 18c3-9 6 3 9-6s4-5 7-6"/><circle cx="4" cy="18" r="1.6"/><circle cx="20" cy="6" r="1.6"/></svg>' },
  { id: 'tool:strays', name: '3D map editor', kind: 'tool',
    about: ['Flatten map', 'Fix stray lights', 'Adjust LEDs individually'],
    icon: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="7" cy="16" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="17" cy="8" r="1.5"/><circle cx="18.5" cy="18" r="1.5"/><path d="M17.4 16.9 13.2 13"/></svg>' },
  { id: 'tool:map', name: 'Update 3D Map', kind: 'tool',
    about: 'Fetches the 3D map again if you have updated it since the initial mapping.',
    icon: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v11M7.5 10.5 12 15l4.5-4.5"/><path d="M5 19h14"/></svg>' },
  { id: 'tool:transitions', name: 'Transitions', kind: 'tool' }
];
const STRING_COLORS = [
  { name: 'red', rgb: [255, 0, 0] }, { name: 'green', rgb: [0, 255, 0] }, { name: 'blue', rgb: [0, 90, 255] },
  { name: 'yellow', rgb: [255, 190, 0] }, { name: 'pink', rgb: [255, 0, 170] }, { name: 'cyan', rgb: [0, 220, 220] }
];

// The Transitions page shows the Remote's changes between designs.
// Apply the calculations from engine.py to two selected effects in the 3D view.
const TRANSITION_KINDS = [
  { id: 'fade', name: 'Fade', seconds: 3 }, { id: 'rise', name: 'Rise from the bottom', seconds: 3.6 },
  { id: 'fall', name: 'Fall from the top', seconds: 3.6 }, { id: 'spin', name: 'Sweep round', seconds: 3.6 },
  { id: 'spiral', name: 'Spiral', seconds: 3.6 }, { id: 'sparkle', name: 'Sparkle', seconds: 3 }
];
const designCache = new Map();
// Clear render cache entries after an effect save or deletion.
function forgetDrawn(id) {
  for (const key of Array.from(designCache.keys())) { if (key === id || key.startsWith(id + '\n')) { designCache.delete(key); } }
}

// Cache one render of a selected effect for each device group in the preview.
function renderDesign(entry, room) {
  const key = entry.id + (room ? '\n' + room.key : '');
  if (designCache.has(key)) { return designCache.get(key); }
  const job = drawDesign(entry, room);
  designCache.set(key, job);
  const forget = () => { if (designCache.get(key) === job) { designCache.delete(key); } };
  job.then(result => { if (!room && result[0]?.roomMark) { forget(); } }, forget);
  return job;
}

// Select an arrangement under Scenes in the scene selector.
// The Transitions preview uses all its light positions from the Scene Builder.
const onRoom = () => !!state.room && ui.page === 'work' && !!state.current && state.current.id === 'tool:transitions';
let roomSolids = null;
async function roomTransitions(name) {
  const here = () => ui.page === 'work' && !!state.current && state.current.id === 'tool:transitions';     // still on Transitions?
  if (name) {
    try {
      const res = await fetch('api/builder', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ load: name }) });
      if (!res.ok) { throw new Error(await res.text()); }
    } catch (err) { setStatus('That scene could not be loaded: ' + (err.message || 'the server did not answer.'), 'error'); return; }
  }
  let room = null, built = null;
  try { room = await loadRoom(); built = await (await fetch('api/builder')).json(); } catch (err) { room = null; }
  if (!here()) { return; }                                  // something else was opened while it loaded
  if (!room || !room.count) { setStatus('That scene could not be loaded.', 'error'); return; }
  if (!state.room) { state.roomBack = Object.assign({}, viewer.opts); }
  state.room = room;
  state.roomAgain = true;
  state.roomName = name || (built && built.current) || 'Whole scene';
  state.anim = null;
  Object.assign(viewer.opts, { zScale: 1, yScale: 1, size: 0.3, exposure: 1, halo: 0.5, closest: 0.25, hideFar: false, autoRotate: false, showOff: true, showWire: false });
  rgb = new Uint8Array(room.count * 3);
  if (!roomSolids && room.parts.some(p => p.solid)) { roomSolids = createSolids(viewer.gl); }
  showRoom(viewer, room, roomSolids, () => rgb);
  viewer.resetCamera();
  viewer.yaw = 0.3; viewer.pitch = 0.3; viewer.pan = [0, room.high / 2 - 0.5, 0];        // a room is seen from a little above
  showViewOptions();
  showPillName();
  runTransitions();
}

// Set the view controls to the current preview settings.
function showViewOptions() {
  for (const input of document.querySelectorAll('#view-options [data-opt], #transport [data-opt]')) {
    const v = viewer.opts[input.dataset.opt];
    if (v === undefined) { continue; }
    if (input.type === 'checkbox') { input.checked = !!v; } else { input.value = v; }
  }
}

// Return to the selected device group.
function leaveRoom() {
  if (!state.room) { return; }
  state.room = null; state.roomLive = null; state.anim = null;
  Object.assign(viewer.opts, state.roomBack || {});
  viewer.solids = null;
  rgb = new Uint8Array(state.layout.ledCount * 3);
  viewer.setLayout(state.coords, state.layout.strings);
  applyShape();
  showViewOptions();
}

// Render a script for the supplied lights with default settings.
function drawOn(name, script, coords, capacity, parts, source = state.layout) {
  return new Promise((resolve, reject) => {
    const w = new Worker('js/effect-worker.js');
    const giveUp = setTimeout(() => { w.terminate(); reject(new Error(name + ' took too long to draw.')); }, RUN_TIMEOUT_MS);
    w.onmessage = (e) => {
      clearTimeout(giveUp); w.terminate();
      const m = e.data;
      if (m.type === 'error') { reject(new Error(name + ': ' + m.message)); }
      else { resolve({ fps: m.fps, frameCount: m.frameCount, data: new Uint8Array(m.data) }); }
    };
    w.onerror = (e) => { clearTimeout(giveUp); w.terminate(); reject(new Error(e.message || name + ' could not be drawn.')); };
    w.postMessage({ script, coords, maxFrameRate: source.playbackFps || 12, movieCapacity: capacity, liveFps: source.playbackFps,
      profile: source.profile || profileFor(source), overrides: null, parts: parts || null, ...deviceData(source) });
  });
}

// Get preview data for each device group: { fps, frameCount, data, n, off }.
// n is the number of lights in a frame. off is the group's first LED in that frame.
// Render a whole-scene effect once across the full scene. Render other effects separately for each group.
async function drawDesign(entry, room) {
  const res = await fetch(entry.url);
  if (!res.ok) { throw new Error('Could not load ' + entry.name + '.'); }
  const script = await res.text();
  if (!room) {
    if (compositionOf(script)?.room) {
      const result = await drawFor(script, state.layout, null, state.sceneId, {});
      if (!result) { throw new Error('These lights are outside the scene.'); }
      return [{ ...result.anim, n: state.layout.ledCount, off: 0 }];
    }
    const d = await drawOn(entry.name, script, state.coords, state.capacity);
    return [Object.assign(d, { n: state.layout.ledCount, off: 0 })];
  }
  if ((compositionOf(script) || {}).room) {
    const d = await drawOn(entry.name, script, room.coords, room.capacity, partsFor(room), room);
    return room.parts.map((p) => ({ fps: d.fps, frameCount: d.frameCount, data: d.data, n: room.count, off: p.first }));
  }
  const out = [];
  for (const p of room.parts) {
    const d = await drawOn(entry.name, script, Float64Array.from(p.own), p.capacity, null, p);
    out.push(Object.assign(d, { n: p.count, off: 0 }));
  }
  return out;
}

// Calculate each LED's order in a transition. A value of 0 is first and 1 is last.
function transitionQueue(kind, c, n) {
  const q = new Float64Array(n);
  const xs = [], ys = [], zs = [];
  for (let i = 0; i < n; i++) { xs.push(c[3 * i]); ys.push(c[3 * i + 1]); zs.push(c[3 * i + 2]); }
  xs.sort((a, b) => a - b); ys.sort((a, b) => a - b); zs.sort((a, b) => a - b);
  const cx = xs[n >> 1], cz = zs[n >> 1], lo = ys[Math.floor(n * 0.01)], hi = ys[Math.floor(n * 0.99)];
  let seed = 2512;
  for (let i = 0; i < n; i++) {
    const rise = Math.min(1, Math.max(0, (c[3 * i + 1] - lo) / ((hi - lo) || 1)));
    const spin = ((Math.atan2(c[3 * i + 2] - cz, c[3 * i] - cx) / (2 * Math.PI)) % 1 + 1) % 1;
    seed = (seed * 16807) % 2147483647;
    q[i] = kind === 'rise' ? rise : kind === 'fall' ? 1 - rise : kind === 'spin' ? spin : kind === 'spiral' ? (spin + 2 * rise) % 1 : seed / 2147483647;
  }
  return q;
}

async function runTransitions() {
  const id = ++runId, mapMark = state.layout.revision;
  state.anim = state.roomLive = null;
  state.errorLine = null;
  renderSettings(false);
  $('#tool-section').hidden = true;                 // nothing to explain here: the settings above say it all
  $('#tool-legend').textContent = '';
  $('#tool-actions').textContent = '';
  $('#tool-note').textContent = '';
  const kind = TRANSITION_KINDS[state.settings[0].defaultValue], A = state.mine[state.settings[1].defaultValue], B = state.mine[state.settings[2].defaultValue];
  if (!A || !B) { setStatus('Save at least two effects of your own to see a change between them.', 'warn'); return; }
  setStatus(`Drawing ${A.name} and ${B.name}…`);
  let a, b;
  const room = state.room;
  try { [a, b] = await Promise.all([renderDesign(A, room), renderDesign(B, room)]); }
  catch (err) { if (id === runId) { setStatus(err.message, 'error'); } return; }
  if (id !== runId || room !== state.room) { return; }
  if (a[0]?.roomMark && b[0]?.roomMark && a[0].roomMark !== b[0].roomMark) {
    setStatus('The scene changed. Try again.', 'error');
    return;
  }

  // Use the map and transition order of each device group.
  const sets = room ? room.parts.map((p) => ({ first: p.first, count: p.count, own: p.own })) : [{ first: 0, count: state.layout.ledCount, own: state.coords }];
  const n = room ? room.count : state.layout.ledCount, fps = (room || state.layout).playbackFps || 12, hold = 2, frames = Math.round((hold * 2 + kind.seconds) * fps);
  const queue = kind.id === 'fade' ? null : new Float64Array(n), sparkle = kind.id === 'sparkle';
  if (queue) { for (const s of sets) { queue.set(transitionQueue(kind.id, s.own, s.count), s.first); } }
  const soft = sparkle ? 0.14 : 0.22, glow = sparkle ? 120 : 45;
  // Convert to controller values for blending, then convert back for the preview.
  const toLed = new Float64Array(256), toEye = new Uint8Array(256);
  for (let v = 0; v < 256; v++) { toLed[v] = Math.pow(v / 255, 2.5) * 255; toEye[v] = Math.round(Math.pow(v / 255, 0.4) * 255); }
  const data = new Uint8Array(frames * n * 4);
  for (let f = 0; f < frames; f++) {
    const t = f / fps, part = (t - hold) / kind.seconds;
    const fade = part * part * (3 - 2 * part), edge = part * (1 + soft);
    for (let k = 0; k < sets.length; k++) {
      const s = sets[k], pa = a[k], pb = b[k], out = (f * n + s.first) * 4, len = s.count * 4;
      const fa = ((Math.floor(t * pa.fps) % pa.frameCount) * pa.n + pa.off) * 4, fb = ((Math.floor(Math.max(0, t - hold) * pb.fps) % pb.frameCount) * pb.n + pb.off) * 4;
      if (part <= 0) { data.set(pa.data.subarray(fa, fa + len), out); continue; }
      if (part >= 1) { data.set(pb.data.subarray(fb, fb + len), out); continue; }
      for (let i = 0; i < s.count; i++) {
        let w = fade, flash = 0;
        if (queue) {
          w = Math.min(1, Math.max(0, (edge - queue[s.first + i]) / soft));
          flash = w > 0 && w < 1 ? Math.sin(Math.PI * w) * glow : 0;      // a bright edge where the change is happening
        }
        for (let c = 0; c < 4; c++) {
          const o = i * 4 + c, v = toLed[pa.data[fa + o]] * (1 - w) + toLed[pb.data[fb + o]] * w + (c < 3 ? flash : 0);
          data[out + o] = toEye[Math.min(255, Math.round(v))];
        }
      }
    }
  }
  state.anim = { fps, frameCount: frames, ledCount: n, data, mapMark, roomMark: a[0]?.roomMark || b[0]?.roomMark };
  state.roomLive = room ? sliceOf(room, state.anim, room.current) : null;       // "Preview on lights" shows this set's own part
  $('#scrub').max = frames - 1;
  setStatus('');
  $('#tool-section').hidden = false;
  $('#tool-title').textContent = 'Transition time';
  $('#tool-note').textContent = `${kind.seconds} seconds`;
}

function toolSettings() {
  if (state.current && state.current.id === 'tool:transitions') {
    const names = state.mine.map((e) => e.name), pick = (want, other) => { const at = names.indexOf(want); return at >= 0 ? at : Math.min(other, Math.max(0, names.length - 1)); };
    return [
      { paramName: 'kind', title: 'Transition', type: 'select', defaultValue: 1, options: TRANSITION_KINDS.map((k) => k.name) },
      { paramName: 'from', title: 'From', type: 'select', defaultValue: pick('Candy Cane', 0), options: names },
      { paramName: 'to', title: 'To', type: 'select', defaultValue: pick('Frozen Aurora', 1), options: names }
    ];
  }
  if (state.current && state.current.id === 'tool:map') { return []; }
  if (state.current && state.current.id === 'tool:strays') {
    return [{ paramName: 'far', title: 'How far out counts as stray (cm)', type: 'slider', defaultValue: 30, minValue: 8, maxValue: 100 }];
  }
  return [
    { paramName: 'show', title: 'Show', type: 'select', defaultValue: 0, options: ['Far ends only', 'Far ends, with the controller ends in white', 'Far ends bright, whole string dim'] },
    { paramName: 'count', title: 'LEDs lit at each end', type: 'slider', defaultValue: 3, minValue: 1, maxValue: 10 },
    { paramName: 'blink', title: 'Blink', type: 'select', defaultValue: 0, options: ['Steady', 'Blinking'] }
  ];
}

// Fix stray lights corrects LED positions that exceed the physical strand length.
// With 8 cm spacing, an LED k positions away cannot be farther than k × 8 cm.
// Split a strand at gaps that exceed the limit. Use long segments as initial valid positions.
// Compare LEDs in the gaps with the valid positions on both sides. Interpolate those outside the possible range.
// Keep positions that pass the check. Use five-LED intervals as well as single steps to estimate spacing.
// Also check distance from the midpoint of neighboring LEDs to detect errors within an unsplit segment.
const LED_SPACING_CM = 8, STRAY_MAX_RUN = 6;
// Omit rigid lights from stray detection.
// These include Twinkly stars with a TWTT model code, Hue areas, and Govee devices.
const FIXED_SHAPE = /^(TWTT|Hue |Govee )/i;

function findStrays(L, coords, cm) {
  const dist = (i, j) => Math.hypot(coords[3 * i] - coords[3 * j], coords[3 * i + 1] - coords[3 * j + 1], coords[3 * i + 2] - coords[3 * j + 2]);
  const found = [];
  for (const [a, n] of L.strings) {
    if (n < 12) { continue; }
    const device = (L.devices || []).find((x) => a >= x.offset && a < x.offset + x.leds);
    if (device && FIXED_SHAPE.test(device.product || '')) { continue; }
    const d = [];
    for (let k = 0; k < n - 1; k++) { d.push(dist(a + k, a + k + 1)); }
    const middle = (list) => list.slice().sort((x, y) => x - y)[list.length >> 1];
    const five = [];
    for (let k = 0; k + 5 < n; k++) { five.push(dist(a + k, a + k + 5) / 5); }
    const u = Math.min(middle(d), 1.5 * middle(five));             // the usual step between lights: stands for 8 cm
    if (!(u > 0)) { continue; }
    const T = cm / LED_SPACING_CM * u;
    const runs = [];
    let start = 0;
    for (let k = 0; k < n - 1; k++) { if (d[k] > u + T) { runs.push([start, k]); start = k + 1; } }
    runs.push([start, n - 1]);
    // Find the nearest midpoint of pairs one, two, and three positions away.
    // At a strand end, check distance beyond the possible length of the string.
    const off = new Float64Array(n), bad = new Uint8Array(n);
    for (let k = 0; k < n; k++) {
      let least = Infinity;
      for (let s = 1; s <= 3; s++) {
        const i = a + k - s, j = a + k + s, me = a + k;
        if (k - s >= 0 && k + s < n) {
          least = Math.min(least, Math.hypot((coords[3 * i] + coords[3 * j]) / 2 - coords[3 * me], (coords[3 * i + 1] + coords[3 * j + 1]) / 2 - coords[3 * me + 1], (coords[3 * i + 2] + coords[3 * j + 2]) / 2 - coords[3 * me + 2]));
        } else if (k - s >= 0 || k + s < n) {
          least = Math.min(least, Math.max(0, dist(me, k - s >= 0 ? i : j) - s * u));
        }
      }
      off[k] = least;
      bad[k] = least > T ? 1 : 0;
    }
    if (runs.length === 1 && !bad.some((x) => x)) { continue; }
    // Start with long valid segments. If all segments are short, use the longest one.
    const most = Math.max(...runs.map((r) => r[1] - r[0] + 1));
    const good = new Uint8Array(n);
    for (const [s, e] of runs) { if (e - s + 1 > STRAY_MAX_RUN || e - s + 1 === most) { for (let k = s; k <= e; k++) { good[k] = bad[k] ? 0 : 1; } } }
    const reach = (i, j) => dist(a + i, a + j) <= Math.abs(i - j) * u + T;      // could the string get from one to the other?
    const nextGood = (k) => { for (let j = k + 1; j < n; j++) { if (good[j]) { return j; } } return -1; };
    // Expand from the valid segments. Accept LEDs within reach of known positions on each side.
    let before = -1;
    for (let k = 0; k < n; k++) {
      if (good[k]) { before = k; continue; }
      const after = nextGood(k);
      if (!bad[k] && (before < 0 || reach(k, before)) && (after < 0 || reach(k, after))) { good[k] = 1; before = k; }
    }
    for (let k = 0; k < n; k++) {
      if (good[k]) { continue; }
      let s = k, e = k;
      while (e + 1 < n && !good[e + 1]) { e++; }
      const p = s - 1, q = e + 1 < n ? e + 1 : -1;                  // the good lights either side, if any
      const A = p >= 0 ? a + p : -1, B = q >= 0 ? a + q : -1;
      for (let i = a + s; i <= a + e; i++) {
        const reachOut = Math.max(A >= 0 ? dist(i, A) - (i - A) * u : -Infinity, B >= 0 ? dist(i, B) - (B - i) * u : -Infinity);
        const out = Math.max(off[i - a], isFinite(reachOut) ? reachOut : 0) / u * LED_SPACING_CM;
        let to = null;
        if (A >= 0 && B >= 0) {
          const w = (i - A) / (B - A);
          to = [0, 1, 2].map((c) => coords[3 * A + c] + (coords[3 * B + c] - coords[3 * A + c]) * w);
        } else if (A >= 0 || B >= 0) {
          // At an end, continue in the direction of the last valid positions.
          const anchor = A >= 0 ? A : B, dir = A >= 0 ? -1 : 1;
          let steps = 0;
          while (steps < 3 && anchor + dir * (steps + 1) >= a && anchor + dir * (steps + 1) < a + n && good[anchor + dir * (steps + 1) - a]) { steps++; }
          const far = Math.abs(i - anchor);
          if (steps) {
            const back = anchor + dir * steps;
            to = [0, 1, 2].map((c) => coords[3 * anchor + c] + (coords[3 * anchor + c] - coords[3 * back + c]) / steps * far);
          }
        }
        found.push({ led: i, out, to, between: [A, B] });
      }
      k = e;
    }
  }
  return found;
}

const editHeaders = () => ({ 'X-Scene': state.sceneId, 'X-Map-Mark': state.layout.revision || '' });
async function saveLayout(path, body, reconnect) {
  const headers = editHeaders();
  if (reconnect) { headers['X-Reconnect-Map'] = reconnect; }
  if (body) { headers['Content-Type'] = 'application/json'; }
  const res = await fetch(path, { method: 'POST', headers, body });
  const reply = await res.json().catch(() => ({}));
  if (!res.ok) { throw new Error(reply.error || 'The studio could not save the mapping.'); }
  const layout = await sceneLayout({ id: headers['X-Scene'] });
  if (tree.previewing) { stopTreePreview(); }
  state.layout = layout;
  state.coords = Float64Array.from(layout.coords);
  designCache.clear();
  thumbs.clear();
  publishAll();
  viewer.setLayout(state.coords, layout.strings);
  applyShape();
  wizard.mapChanged();
  return reply;
}

// 3D map editor
// Each tool shows edits in the preview before a save.
// Flatten puts the LEDs at one depth. Fix stray lights moves incorrect positions toward their neighbors.
// Move lights lets the user drag an LED.
// Save map replaces the active map. The server keeps the first map and dated copies of previous maps.
// Go back to the original map restores the first map.
const editor = { open: false, wasTurning: false, flatShown: null, flatten: false, strays: false, hand: false, moved: new Map(), found: [], drag: null, turning: null };

function editedCoords() {
  const c = state.layout.coords.slice();
  if (editor.strays) { for (const s of editor.found) { if (s.to) { for (let k = 0; k < 3; k++) { c[3 * s.led + k] = +s.to[k].toFixed(5); } } } }
  for (const [led, p] of editor.moved) { c[3 * led] = p[0]; c[3 * led + 1] = p[1]; c[3 * led + 2] = p[2]; }
  if (editor.flatten) { for (let i = 2; i < c.length; i += 3) { c[i] = 0; } }
  return c;
}
const editorChanged = () => editor.moved.size > 0 || (editor.flatten && !isFlat(state.layout.coords)) || (editor.strays && editor.found.some((s) => s.to));

// Preview the geometry and colors of the proposed map.
// Incorrect positions blink red and corrected positions show green. Manual moves show amber. Other LEDs are dim.
// For Flatten, use the original proportions in a fixed front view. Restore the 3D view if the user clears Flatten.
function shapeEditor(flat, edited) {
  const shown = editor.flatShown === null ? !!state.flat : editor.flatShown;
  if (flat === shown) { return; }
  editor.flatShown = flat;
  const box = document.querySelector('[data-opt="autoRotate"]');
  if (flat) {
    viewer.opts.yScale = heightFor(state.coords, state.layout.strings, state.layout.tall);      // only the depth goes: the height stays
    viewer.opts.zScale = 1;
    viewer.opts.autoRotate = false;
    viewer.resetCamera();
    viewer.yaw = 0; viewer.pitch = 0.03;
  } else {
    viewer.opts.yScale = heightFor(state.coords, state.layout.strings, state.layout.tall);
    viewer.opts.zScale = depthFor(edited, state.layout.strings);
    viewer.resetCamera();
    viewer.yaw = 0; viewer.pitch = 0.03;
  }
  if (box) { box.checked = viewer.opts.autoRotate; }
  const height = document.querySelector('[data-opt="yScale"]');
  if (height) { height.value = viewer.opts.yScale; }
}

function paintEditor() {
  const n = state.layout.ledCount, data = new Uint8Array(n * 4 * 2);
  for (let i = 0; i < n; i++) { for (const f of [0, 1]) { data.fill(48, (f * n + i) * 4, (f * n + i) * 4 + 3); } }
  for (const s of editor.found) {
    if (editor.strays && s.to) { for (const f of [0, 1]) { data.set([40, 210, 90, 0], (f * n + s.led) * 4); } }
    else { data.set([255, 30, 20, 0], s.led * 4); data.set([90, 0, 0, 0], (n + s.led) * 4); }
  }
  for (const led of editor.moved.keys()) { for (const f of [0, 1]) { data.set([255, 170, 40, 0], (f * n + led) * 4); } }
  state.anim = { fps: 2, frameCount: 2, ledCount: n, data, mapMark: state.layout.revision };
  const edited = Float64Array.from(editedCoords());
  viewer.coords = edited;
  shapeEditor(isFlat(edited), edited);
  viewer.rebuild();
  const changed = editorChanged(), fixable = editor.found.filter((s) => s.to).length;
  for (const b of document.querySelectorAll('#tool-actions .needs-change')) { b.disabled = !changed; }
  $('#tool-warn').hidden = !editor.strays;
  const parts = [];
  if (editor.found.length) { parts.push(`${editor.found.length} stray light${editor.found.length === 1 ? '' : 's'}${editor.strays ? (fixable ? ' put back in line (green)' : '') : ' (blinking red)'}`); }
  if (editor.moved.size) { parts.push(`${editor.moved.size} moved by hand (amber)`); }
  if (editor.flatten) { parts.push('shown flat'); }
  setStatus((parts.join(' · ') || 'This is the map as it is saved.') + (changed ? ' · not saved yet' : ''));
}

// Exit the editor, discard unsaved changes, and show the active map.
function closeEditor() {
  if (editor.turning !== null) { viewer.setOption('autoRotate', editor.turning); editor.turning = null; }
  const dirty = editor.moved.size || editor.flatten || editor.strays || editor.hand;
  editor.flatten = editor.strays = editor.hand = false; editor.moved.clear(); editor.found = []; editor.drag = null;
  if (dirty && state.coords) { viewer.coords = state.coords; shapeEditor(!!state.flat, state.coords); viewer.rebuild(); }
  editor.flatShown = null;
  if (editor.open) {
    editor.open = false;
    viewer.setOption('autoRotate', !!editor.wasTurning && !state.flat);
    const box = document.querySelector('[data-opt="autoRotate"]');
    if (box) { box.checked = viewer.opts.autoRotate; }
    viewer.resetCamera();
    if (state.flat) { viewer.yaw = 0; viewer.pitch = 0.03; }
  }
}

function setHand(on) {
  editor.hand = on;
  if (on && editor.turning === null) { editor.turning = viewer.opts.autoRotate; viewer.setOption('autoRotate', false); }       // a turning picture cannot be dragged on
  if (!on && editor.turning !== null) { viewer.setOption('autoRotate', editor.turning); editor.turning = null; }
  const box = document.querySelector('[data-opt="autoRotate"]');
  if (box) { box.checked = viewer.opts.autoRotate; }
  $('#view').style.cursor = on ? 'crosshair' : '';
}

// Save the map from the exit dialog. Return the save status.
const saveMapNow = async () => { await saveEdited(); return !editorChanged(); };

async function saveEdited() {
  if (!editorChanged()) { return; }
  const coords = editedCoords().map((v) => +v.toFixed(5));
  try {
    // Keep the height from the 3D preview when the map becomes flat.
    const extra = editor.flatten && !isFlat(state.layout.coords) ? { tall: +heightFor(state.coords, state.layout.strings, state.layout.tall).toFixed(2) } : {};
    const reply = await saveLayout('api/layout/save', JSON.stringify({ coords, ...extra }));
    editor.moved.clear(); editor.flatten = editor.strays = false;
    run(true);
    setStatus(`Saved. The map it replaced is kept in ${reply.backup}.`);
  } catch (err) { setStatus(err.message, 'error'); }
}

async function restoreLayout() {
  const review = scenes.list.find(s => s.id === state.sceneId)?.maps?.reviewOriginal;
  const ok = review ? await reviewMap(review, true)
    : await ask('Bring back the map as it was first read from the lights? Everything changed since then is undone.');
  if (!ok) { return; }
  try {
    await saveLayout('api/layout/restore', undefined, review?.tag);
    editor.moved.clear(); editor.flatten = editor.strays = false;
    run(true);
    setStatus('The original map is back.');
  } catch (err) { setStatus(err.message, 'error'); }
}

function runStrays() {
  ++runId;
  if (!editor.open) {
    // Use a fixed front view for flat maps.
    // An angle or rotation can make a flat map look like a different shape.
    editor.open = true;
    editor.wasTurning = viewer.opts.autoRotate;
    viewer.setOption('autoRotate', false);
    viewer.resetCamera();
    viewer.yaw = 0; viewer.pitch = 0.03;
    const box = document.querySelector('[data-opt="autoRotate"]');
    if (box) { box.checked = false; }
  }
  state.errorLine = null;
  const L = state.layout, cm = state.settings[0].defaultValue;
  // Check the saved map with the current manual position changes.
  const base = state.layout.coords.slice();
  for (const [led, p] of editor.moved) { base[3 * led] = p[0]; base[3 * led + 1] = p[1]; base[3 * led + 2] = p[2]; }
  editor.found = findStrays(L, base, cm);
  const already = isFlat(L.coords);
  if (already) { editor.flatten = false; }
  $('#settings-section').hidden = true;                 // its one setting sits with "Fix stray lights" below
  $('#scrub').max = 1;
  $('#tool-title').textContent = scenes.list.filter((s) => s.setup).length > 1 ? 'Select Map' : 'Edit Map';
  const box = $('#tool-legend');
  box.textContent = '';
  // Reload Studio with the selected scene map, then reopen this editor.
  const maps = scenes.list.filter((s) => s.setup);
  if (maps.length > 1) {
    const pick = el('select', { id: 'ed-map' });
    pick.setAttribute('aria-label', 'Select Map');
    for (const s of maps) { pick.add(new Option(`${s.name} (${s.leds.toLocaleString()} lights)`, s.id, false, s.id === scenes.current)); }
    pick.addEventListener('change', async () => {
      if (editorChanged() && !await ask('Open another map? The changes you have not saved to this one will be dropped.', { save: saveMapNow })) { pick.value = scenes.current; return; }
      if (!keepScriptUpdates()) { pick.value = scenes.current; return; }
      try { sessionStorage.setItem('led-open-tool', 'tool:strays'); } catch (err) { /* it opens on the first page instead */ }
      useScene(pick.value);
      location.reload();
    });
    box.append(el('div', { className: 'ed-map' }, pick));
  } else if (!scenes.list.length) {
    fetchScenes().then(() => { if (state.current && state.current.id === 'tool:strays' && scenes.list.filter((s) => s.setup).length > 1 && !document.querySelector('#ed-map')) { run(true); } }).catch(() => {});
  }
  const toggle = (label, hint, on, change, off) => {
    const input = el('input', { type: 'checkbox', checked: on, disabled: !!off });
    input.addEventListener('change', () => change(input.checked));
    box.append(el('label', { className: 'ed-toggle' + (off ? ' off' : '') }, input, el('span', {}, el('b', { textContent: label }), el('small', { textContent: hint }))));
  };
  toggle('Flatten', already ? 'This map is already flat.' : 'Every light at the same depth: for lights on a wall, a window, a fence or a mantelpiece.', editor.flatten, (v) => { editor.flatten = v; paintEditor(); }, already);
  toggle('Manually adjust individual LED', 'Drag any light to where it really is. Drag the empty space to turn the picture; the wheel zooms.', editor.hand, (v) => { setHand(v); paintEditor(); });
  // Show the stray correction control, distance limit, and detected LEDs in a scrollable panel.
  const setting = state.settings[0];
  const strayHint = el('small'), strayList = el('div', { className: 'ed-strays' });
  const strayBox = el('input', { type: 'checkbox', checked: editor.strays });
  const fillStrays = () => {
    const far = setting.defaultValue, can = editor.found.filter((s) => s.to).length;
    strayHint.textContent = editor.found.length ? `${can} of ${editor.found.length} light${editor.found.length === 1 ? '' : 's'} out of place can be put back in line with ${can === 1 ? 'its' : 'their'} neighbors.` : `No light is more than ${far} cm from where its neighbors put it.`;
    strayBox.disabled = !can;
    if (!can && editor.strays) { editor.strays = false; strayBox.checked = false; }
    strayList.textContent = '';
    strayList.hidden = !editor.found.length;
    for (const s of editor.found) {
      const dev = L.devices.find((d) => s.led >= d.offset && s.led < d.offset + d.leds);
      const sw = el('i'); sw.style.background = s.to ? 'rgb(255,30,20)' : 'rgb(120,120,120)';
      const where = `${dev ? dev.name : 'LED'} light ${s.led - (dev ? dev.offset : 0) + 1}: about ${Math.round(s.out)} cm out`;
      strayList.append(el('div', { className: 'legend-row' }, sw, el('span', { textContent: where + (s.to ? '' : ' · left alone, its neighbors do not agree') })));
    }
  };
  strayBox.addEventListener('change', () => { editor.strays = strayBox.checked; paintEditor(); });
  const farOut = el('output', { textContent: setting.defaultValue });
  const far = el('input', { type: 'range', min: setting.minValue, max: setting.maxValue, step: 1, value: setting.defaultValue });
  far.setAttribute('aria-label', setting.title);
  far.addEventListener('input', () => {
    // Update results during slider movement without replacing the slider.
    setting.defaultValue = Number(far.value);
    farOut.textContent = far.value;
    const from = state.layout.coords.slice();
    for (const [led, p] of editor.moved) { from[3 * led] = p[0]; from[3 * led + 1] = p[1]; from[3 * led + 2] = p[2]; }
    editor.found = findStrays(L, from, setting.defaultValue);
    fillStrays();
    paintEditor();
  });
  fillStrays();
  box.append(el('div', { className: 'ed-block' },
    el('label', { className: 'ed-toggle' }, strayBox, el('span', {}, el('b', { textContent: 'Fix stray lights' }), strayHint)),
    el('div', { className: 'setting ed-far' }, el('div', { className: 'setting-head' }, el('span', { textContent: setting.title }), farOut), far),
    strayList));
  const actions = $('#tool-actions');
  actions.textContent = '';
  const save = el('button', { type: 'button', className: 'needs-change', textContent: 'Save map' });
  save.addEventListener('click', saveEdited);
  const undo = el('button', { type: 'button', className: 'restore needs-change', textContent: 'Undo' });
  undo.addEventListener('click', () => { editor.moved.clear(); editor.flatten = editor.strays = false; run(true); });
  actions.append(save, undo);
  fetch('api/layout/backup', { headers: editHeaders() }).then((r) => r.json()).then((b) => {
    if (!b.original || state.current.id !== 'tool:strays' || actions.querySelector('.original')) { return; }
    const back = el('button', { type: 'button', className: 'restore original', textContent: 'Revert to original map' });
    back.addEventListener('click', restoreLayout);
    actions.append(back);
  }).catch(() => {});
  $('#tool-note').textContent = '';
  paintEditor();
}

// Move a selected LED across the view with the pointer. Keep its depth relative to the camera.
function bindEditorDrag() {
  const canvas = $('#view');
  const inEditor = () => ui.page === 'work' && state.current && state.current.id === 'tool:strays' && editor.hand;
  const moveTo = (led, dx, dy) => {
    const v = viewer, cp = Math.cos(v.pitch), z = [Math.sin(v.yaw) * cp, Math.sin(v.pitch), Math.cos(v.yaw) * cp];
    const xl = Math.hypot(z[2], z[0]) || 1, x = [z[2] / xl, 0, -z[0] / xl], y = [z[1] * x[2], z[2] * x[0] - z[0] * x[2], -z[1] * x[0]];
    const at = [v.pan[0], v.opts.yScale * 0.5 + v.pan[1], v.pan[2]], eye = at.map((a, k) => a + z[k] * v.dist);
    const p = [v.pos[3 * led], v.pos[3 * led + 1], v.pos[3 * led + 2]];
    const away = (eye[0] - p[0]) * z[0] + (eye[1] - p[1]) * z[1] + (eye[2] - p[2]) * z[2];
    const k = Math.max(0.05, away) * Math.tan(0.35) * 2 / (canvas.clientHeight || 1);
    const q = p.map((a, i) => a + x[i] * dx * k - y[i] * dy * k), keep = (n) => Math.max(-3, Math.min(3, +n.toFixed(5)));
    return [keep(q[0]), keep(q[1] / v.opts.yScale), keep((v.opts.mirror ? q[2] : -q[2]) / (v.opts.zScale || 1))];
  };
  canvas.addEventListener('pointerdown', (e) => {
    if (!inEditor() || e.button !== 0) { return; }
    const r = canvas.getBoundingClientRect(), led = viewer.pick(e.clientX - r.left, e.clientY - r.top);
    if (led < 0) { return; }                              // not on a light: the picture turns as usual
    e.stopImmediatePropagation();
    e.preventDefault();
    canvas.setPointerCapture(e.pointerId);
    editor.drag = { led, x: e.clientX, y: e.clientY };
  }, true);
  canvas.addEventListener('pointermove', (e) => {
    const d = editor.drag;
    if (!d) { return; }
    e.stopImmediatePropagation();
    const to = moveTo(d.led, e.clientX - d.x, e.clientY - d.y);
    d.x = e.clientX; d.y = e.clientY;
    editor.moved.set(d.led, to);
    const c = editedCoords();
    viewer.coords[3 * d.led] = c[3 * d.led]; viewer.coords[3 * d.led + 1] = c[3 * d.led + 1]; viewer.coords[3 * d.led + 2] = c[3 * d.led + 2];
    viewer.rebuild();
  }, true);
  const end = (e) => {
    if (!editor.drag) { return; }
    e.stopImmediatePropagation();
    editor.drag = null;
    run(true);                                            // strays are judged again with the light where it now is
  };
  canvas.addEventListener('pointerup', end, true);
  canvas.addEventListener('pointercancel', end, true);
}

// Update 3D Map reads the map that the Twinkly app stores on the controllers.
// Use this map saves the new map and makes a backup of the previous map. The read operation alone changes no map.
let mapRead = null;      // { coords, moved: [led indexes], devices } as last read, until used or dropped

async function readTreeMap() {
  const go = $('#tool-actions button');
  if (go) { go.disabled = true; }
  setStatus('Reading the map from the controllers…');
  try {
    const headers = editHeaders();
    const res = await fetch('api/tree/layout', { headers });
    if (!res.ok) { throw new Error(await res.text() || 'The controllers could not be reached.'); }
    const got = await res.json(), L = state.layout;
    if (got.ledCount !== L.ledCount || got.coords.length !== L.coords.length) {
      throw new Error(`The controllers gave a map for ${got.ledCount} lights, but this scene is set up with ${L.ledCount}. Nothing was changed.`);
    }
    const moved = [];
    for (let i = 0; i < L.ledCount; i++) {
      if ([0, 1, 2].some((k) => Math.abs(got.coords[3 * i + k] - L.coords[3 * i + k]) > 0.0005)) { moved.push(i); }
    }
    if (L.revision !== headers['X-Map-Mark']) { throw new Error('The map changed. Read it again.'); }
    mapRead = { comparison: got.comparison, moved, devices: got.devices, layout: L };
  } catch (err) {
    mapRead = null;
    if (state.current.id === 'tool:map') { runMap(); }
    setStatus(err.message, 'error');
    return;
  }
  if (state.current.id === 'tool:map') { runMap(); }
}

async function useTreeMap() {
  if (!mapRead) { return; }
  try {
    if (mapRead.layout !== state.layout) { throw new Error('The map changed. Read it again.'); }
    const reply = await saveLayout('api/layout/import', JSON.stringify({ comparison: mapRead.comparison }));
    mapRead = null;
    run(true);
    setStatus(`The studio now uses the map from the controllers. The mapping it replaced is kept in ${reply.backup}.`);
  } catch (err) { setStatus(err.message, 'error'); }
}

function runMap() {
  ++runId;
  state.errorLine = null;
  const L = state.layout, n = L.ledCount;
  // Dim the whole tree. Show LEDs with changed positions in green.
  const data = new Uint8Array(n * 4 * 2);
  for (let i = 0; i < n; i++) { for (const f of [0, 1]) { data.fill(34, (f * n + i) * 4, (f * n + i) * 4 + 3); } }
  for (const i of (mapRead ? mapRead.moved : [])) { for (const f of [0, 1]) { data.set([40, 230, 130, 0], (f * n + i) * 4); } }
  state.anim = { fps: 2, frameCount: 2, ledCount: n, data, mapMark: state.layout.revision };
  renderSettings(false);
  $('#scrub').max = 1;
  $('#tool-title').textContent = 'The map kept on the controllers';
  const box = $('#tool-legend'), actions = $('#tool-actions');
  box.textContent = '';
  actions.textContent = '';
  if (mapRead) {
    for (const d of mapRead.devices) {
      const count = mapRead.moved.filter((i) => i >= d.offset && i < d.offset + d.leds).length;
      const sw = el('i'); sw.style.background = count ? 'rgb(40,230,130)' : 'rgb(120,120,120)';
      box.append(el('div', { className: 'legend-row' }, sw, el('span', { textContent: `${d.name}: ${d.leds} lights, ${count ? count + ' in a different place' : 'same as now'}${d.source && d.source !== '3d' ? ' · not a 3D map (' + d.source + ')' : ''}` })));
    }
    if (mapRead.moved.length) {
      const use = el('button', { type: 'button', textContent: 'Use this map' });
      use.addEventListener('click', useTreeMap);
      actions.append(use);
    }
  }
  const go = el('button', { type: 'button', textContent: mapRead ? 'Read it again' : 'Read the map from the lights' });
  go.addEventListener('click', readTreeMap);
  actions.append(go);
  $('#tool-note').textContent = 'When the lights are mapped in their own app, that app stores the map on the controllers. Reading it only asks each controller for its copy; nothing on the lights changes. Use this after re-mapping them in the app. Using the map replaces the studio\'s mapping, including any stray lights fixed here, and keeps a backup of what it replaced.';
  if (!mapRead) { setStatus('Press "Read the map from the lights" to compare the controllers\' map with the one the studio is using.'); }
  else if (mapRead.moved.length) { setStatus(`${mapRead.moved.length} light${mapRead.moved.length === 1 ? ' is' : 's are'} in a different place in the controllers' map. They are lit green in the view. Nothing is saved until you press "Use this map".`); }
  else { setStatus('The controllers\' map is the same as the one the studio is using. Nothing to change.'); }
}

function runTool() {
  $('#tool-section').hidden = false;
  $('#tool-warn').hidden = state.current.id !== 'tool:strays' || !editor.strays;
  if (state.current.id === 'tool:map') { runMap(); return; }
  if (state.current.id === 'tool:strays') { runStrays(); return; }
  if (state.current.id === 'tool:transitions') { if (state.roomAgain && !state.room) { roomTransitions(''); } else { runTransitions(); } return; }
  $('#tool-title').textContent = 'Which color is which string';
  $('#tool-actions').textContent = '';
  $('#tool-note').textContent = 'Each controller sits in the middle of its string with one strand running each way. The colored ends are the far tips, furthest from the controller.';
  ++runId;
  state.errorLine = null;
  const L = state.layout, n = L.ledCount;
  const show = state.settings[0].defaultValue, count = state.settings[1].defaultValue, blink = state.settings[2].defaultValue === 1;
  const on = new Uint8Array(n * 4), legend = [];
  const paint = (i, rgb, scale) => { on[i * 4] = rgb[0] * scale; on[i * 4 + 1] = rgb[1] * scale; on[i * 4 + 2] = rgb[2] * scale; };
  L.devices.forEach((d, di) => {
    const color = STRING_COLORS[di % STRING_COLORS.length];
    const strands = L.strings.filter(([first]) => first >= d.offset && first < d.offset + d.leds);
    if (strands.length < 2) { return; }   // a single-strand piece such as the star topper has no pair of ends to find
    const ends = [];
    for (const [first, len] of strands) {
      if (show === 2) { for (let i = first; i < first + len; i++) { paint(i, color.rgb, 0.45); } }
      if (show === 1) { for (let k = 0; k < Math.min(count, len); k++) { paint(first + k, [255, 255, 255], 1); } }
      for (let k = 0; k < Math.min(count, len); k++) { paint(first + len - 1 - k, color.rgb, 1); }
      ends.push(first + len - 1 - d.offset + 1);   // counted from 1 on that controller, as people count
    }
    legend.push({ color, name: d.name, strands: strands.length, ends, leds: d.leds });
  });
  // Use two frames per second. Either repeat the same frame or alternate on and off.
  const data = new Uint8Array(n * 4 * 2);
  data.set(on, 0);
  if (!blink) { data.set(on, n * 4); }
  state.anim = { fps: 2, frameCount: 2, ledCount: n, data, mapMark: state.layout.revision };
  renderSettings(false);
  $('#scrub').max = 1;
  const box = $('#tool-legend');
  box.textContent = '';
  for (const row of legend) {
    const sw = el('i'); sw.style.background = `rgb(${row.color.rgb.join(',')})`;
    const where = row.strands === 1 ? `one strand, end at LED ${row.ends[0]}` : `${row.strands} strands, ends at LEDs ${row.ends.join(' and ')}`;
    box.append(el('div', { className: 'legend-row' }, sw, el('span', { textContent: `${row.name}: ${row.color.name} · ${where}` })));
  }
  setStatus(`Lights the last ${count} LED${count === 1 ? '' : 's'} of every strand, one color per controller.\nPress "Preview on lights" to see it there.`);
}

async function selectEffect(entry) {
  const opening = state.opening = {};
  if (state.code !== state.original && !await ask('Discard your unsaved edits to "' + state.current.name + '"?', { save: async () => { await save(); return state.code === state.original; } })) { return; }
  if (state.current && state.current.id === 'tool:strays' && editorChanged() && !await ask('Leave the 3D map editor? The changes you have not saved will be dropped.', { save: saveMapNow })) { return; }
  if (opening !== state.opening) { return; }
  closeEditor();
  const isTool = entry.kind === 'tool';
  let code = '';
  if (!isTool) {
    const before = state.code;
    const res = await fetch(entry.url + '?t=' + Date.now());
    if (opening !== state.opening || before !== state.code) { return; }
    if (!res.ok) { setStatus('Could not load ' + entry.name, 'error'); return; }
    code = await res.text();
    if (opening !== state.opening || before !== state.code) { return; }
    // Open a Wizard effect as layers in the Effect Wizard.
    const comp = compositionOf(code);
    if (comp) {
      const open = wizard.current();
      if (wizard.dirty() && !(open && open.name === entry.name) && !await ask('Open "' + entry.name + '"? The effect in the Effect Wizard has changes that are not saved.', { save: wizard.save })) { return; }
      if (opening !== state.opening || before !== state.code) { return; }
      if (!(open && open.name === entry.name)) { wizard.open(entry, comp); }
      showPage('wizard');
      return;
    }
  }
  document.body.classList.toggle('tool-effect', isTool);
  if (tree.previewing) { stopTreePreview(); }
  // A slider may still be waiting for the debounce or preview worker.
  if (state.editSession?.pending) { publishSoon(); }
  ++runId;
  state.anim = state.roomLive = null;
  if (entry.id !== 'tool:transitions') { leaveRoom(); }          // the whole scene is only shown on Transitions
  state.current = entry;
  const session = state.editSession = { source: code };
  state.code = state.original = code;
  state.settings = isTool ? toolSettings() : null;
  $('#code').value = code;
  $('#code').scrollTop = 0;
  $('#effect-name').textContent = entry.name;
  $('#save-name').value = entry.name;
  $('#delete').hidden = !entry.mine;
  $('#save-status').textContent = '';
  updateDirty();
  renderEffectCats();
  $('#work-back-label').textContent = isTool && entry.id !== 'tool:transitions' ? 'Tools' : 'My effects';
  $('#work-back').hidden = entry.id === 'tool:transitions';
  showPage('work');
  // Open a saved effect with its Remote settings, including changes from a phone.
  let published = null;
  if (entry.mine) {
    try {
      const status = await (await fetch('api/remote/status', { headers: { 'X-Scene': state.sceneId } })).json();
      const saved = status.find((x) => !x.mobile && x.name === entry.name);
      published = saved?.settings || null;
      session.seconds = saved?.liveSeconds;
    } catch (err) { /* open with the script's own settings */ }
    if (session !== state.editSession) { return; }
    const pending = publishing.pending.get(entry.name);
    if (pending?.script === code) {
      published = JSON.parse(JSON.stringify(pending.settings));
      session.seconds = pending.liveSeconds;
    }
  }
  if (Array.isArray(published) && published.length) { state.settings = published; run(true, false); }
  else { run(false); }
}

// Effect rendering

function setStatus(text, kind) {
  const s = $('#status');
  s.textContent = text;
  s.className = kind || '';
}

function run(keepSettings, publish = keepSettings) {
  clearTimeout(rerunTimer);
  rerunTimer = 0;
  clearTimeout(runTimer);
  if (worker) { worker.terminate(); worker = null; }
  if (state.current && state.current.kind === 'tool') { runTool(); return; }
  // A rate refresh may replace either the slider debounce or the worker that
  // is rendering a user's change. The replacement worker still owes that save.
  const session = state.editSession;
  if (publish) { session.pending = true; }
  const id = ++runId, mapMark = state.layout.revision;
  worker = new Worker('js/effect-worker.js');
  setStatus('Running…');
  runTimer = setTimeout(() => {
    if (id !== runId) { return; }
    worker.terminate(); worker = null;
    state.errorLine = null;
    setStatus('Stopped: the script ran for more than ' + RUN_TIMEOUT_MS / 1000 + ' seconds (endless loop?).', 'error');
  }, RUN_TIMEOUT_MS);
  worker.onmessage = (e) => {
    if (id !== runId) { return; }
    clearTimeout(runTimer);
    const m = e.data;
    if (m.type === 'error') {
      state.errorLine = m.line;
      setStatus((m.line ? 'Line ' + m.line + ': ' : '') + m.message, 'error');
      return;
    }
    state.errorLine = null;
    state.anim = { fps: m.fps, frameCount: m.frameCount, ledCount: m.ledCount, data: new Uint8Array(m.data), mapMark };
    // Keep the settings object that the controls use.
    // Replacing it with the worker response leaves later changes on an old object.
    const shape = (list) => JSON.stringify((list || []).map((s) => [s.paramName, s.type, s.minValue, s.maxValue, (s.options || []).length]));
    if (!keepSettings || !state.settings || shape(m.settings) !== shape(state.settings)) { state.settings = m.settings; }
    if (session.seconds && session.timing === undefined && state.code === session.source) { session.timing = editorTiming(m.settings); }
    renderSettings(false);
    const a = state.anim;
    $('#scrub').max = a.frameCount - 1;
    const secs = a.frameCount / a.fps;
    const base = `${secs.toFixed(1)} s loop · ${a.frameCount} frames · ${+a.fps.toFixed(2)} fps`;
    setStatus(base);
    if (session === state.editSession && session.pending && !rerunTimer) {
      publishSoon();
      session.pending = false;
    }
    if (m.logs.length) { console.log('[effect log]\n' + m.logs.join('\n')); }
  };
  worker.onerror = (e) => {
    if (id !== runId) { return; }
    clearTimeout(runTimer);
    state.errorLine = null;
    setStatus(e.message || 'The effect runner failed to start.', 'error');
  };
  worker.postMessage({
    script: state.code, coords: state.coords, maxFrameRate: state.layout.playbackFps || state.fps, movieCapacity: state.capacity, liveFps: state.layout.playbackFps,
    liveSeconds: editorSeconds(), profile: state.profile, overrides: keepSettings ? state.settings : null, ...deviceData(state.layout)
  });
}

function editorTiming(settings) {
  return JSON.stringify((settings || []).filter(s => s && /^(speed|seconds|duration)$/i.test(s.paramName))
    .map(s => [s.paramName, s.defaultValue]));
}
function editorSeconds() {
  const session = state.editSession;
  if (!session.seconds || session.source !== state.code) { return; }
  return session.timing === undefined || session.timing === editorTiming(state.settings) ? session.seconds : undefined;
}

function rerunSoon() {
  clearTimeout(rerunTimer);
  const session = state.editSession;
  session.pending = true;
  rerunTimer = setTimeout(() => { if (session === state.editSession) { run(true); } }, 120);
}

// ---------- settings ----------

function parseHex(h) {
  const m = /^(0x|#)?([0-9a-f]{6})([0-9a-f]{2})?$/i.exec(String(h).trim());
  if (!m) { return null; }
  const v = parseInt(m[2], 16), w = m[3] ? parseInt(m[3], 16) : 0;
  return { prefix: m[1] || '', rgb: m[2], ww: m[3] || '', r: v >> 16, g: (v >> 8) & 255, b: v & 255, w };
}
function cssOf(h) {
  const p = parseHex(h);
  if (!p) { return '#000'; }
  return `rgb(${Math.min(255, p.r + p.w)}, ${Math.min(255, p.g + p.w)}, ${Math.min(255, p.b + p.w)})`;
}

function renderSettings(force) {
  const list = state.settings || [];
  $('#settings-section').hidden = !!state.current && state.current.id === 'tool:strays';      // the 3D map editor keeps its one setting in its own panel
  const sig = (state.current ? state.current.id : '') + JSON.stringify(list.map((s) => [s.paramName, s.type, s.minValue, s.maxValue, (s.options || []).length]));
  if (!force && sig === state.settingsSig && list === state.settingsBound) { return; }
  state.settingsSig = sig;
  state.settingsBound = list;
  const box = $('#settings');
  box.textContent = '';
  if (!list.length) { box.append(el('p', { className: 'empty', textContent: 'This effect has no settings.' })); return; }

  list.forEach((s, i) => {
    const title = s.title || s.paramName || 'Setting ' + (i + 1);
    const wrap = el('div', { className: 'setting' });
    if (s.type === 'slider') {
      const whole = [s.minValue, s.maxValue, s.defaultValue].every(Number.isInteger);
      const out = el('output', { textContent: s.defaultValue });
      const input = el('input', { type: 'range', min: s.minValue, max: s.maxValue, step: whole ? 1 : 0.01, value: s.defaultValue });
      input.setAttribute('aria-label', title);
      input.addEventListener('input', () => {
        s.defaultValue = Number(input.value);
        out.textContent = input.value;
        rerunSoon();
      });
      wrap.append(el('div', { className: 'setting-head' }, el('span', { textContent: title }), out), input);
    } else if (s.type === 'select') {
      const sel = el('select');
      sel.setAttribute('aria-label', title);
      s.options.forEach((label, oi) => sel.append(el('option', { value: oi, textContent: label, selected: oi === s.defaultValue })));
      sel.addEventListener('change', () => { s.defaultValue = Number(sel.value); rerunSoon(); });
      wrap.append(el('div', { className: 'setting-head' }, el('span', { textContent: title }), sel));
    } else if (s.type === 'color-well' && Array.isArray(s.options)) {
      wrap.append(el('div', { className: 'setting-head' }, el('span', { textContent: title })));
      const row = el('div', { className: 'palettes' });
      s.options.forEach((pal, pi) => {
        const colors = Array.isArray(pal) ? pal : [pal];
        const b = el('button', { type: 'button', className: 'palette' + (pi === s.defaultValue ? ' on' : ''), title: 'Palette ' + (pi + 1) });
        colors.forEach((c) => { const sw = el('i'); sw.style.background = cssOf(c); b.append(sw); });
        b.addEventListener('click', () => { s.defaultValue = pi; renderSettings(true); rerunSoon(); });
        row.append(b);
      });
      wrap.append(row);
      const chosen = s.options[s.defaultValue];
      if (Array.isArray(chosen)) {
        const edit = el('div', { className: 'palette-edit' }, el('span', { textContent: 'Edit:' }));
        chosen.forEach((c, ci) => {
          const p = parseHex(c);
          if (!p) { return; }
          const input = el('input', { type: 'color', value: '#' + p.rgb.toLowerCase() });
          input.setAttribute('aria-label', title + ' color ' + (ci + 1));
          input.addEventListener('input', () => {
            chosen[ci] = p.prefix + input.value.slice(1).toUpperCase() + p.ww;
            const sw = row.children[s.defaultValue].children[ci];
            if (sw) { sw.style.background = cssOf(chosen[ci]); }
            rerunSoon();
          });
          edit.append(input);
        });
        wrap.append(edit);
      }
    } else {
      wrap.append(el('div', { className: 'setting-head' }, el('span', { textContent: title }),
        el('output', { textContent: String(s.type) + ' (not editable here)' })));
    }
    box.append(wrap);
  });
}

// Preview on devices
// Preview streams frames without storing the effect on the controllers.
const tree = { session: null, stopping: null, get previewing() { return !!this.session; } };

// Use the current render from the open effect or the Effect Wizard for the physical lights.
const treeAnim = () => (ui.page === 'wizard' ? wizard.liveAnim() : ui.page !== 'work' ? null : state.room ? state.roomLive || null : state.anim);

function setTreeStatus(text, kind) {
  for (const s of [$('#tree-status'), $('#wz-tree-status')]) {
    s.textContent = text;
    s.className = kind || '';
  }
}
function treeButtons(on) {
  for (const [id, off] of [['#tree-preview', 'Preview on lights'], ['#wz-tree', 'Preview on lights']]) {
    $(id).textContent = on ? 'Stop preview' : off;
    $(id).classList.toggle('on', on);
  }
  $('#tree-link').classList.toggle('live', on);
}

async function treeCall(session, path, body, roomMark) {
  const headers = { ...session.headers };
  if (roomMark) { headers['X-Room-Mark'] = roomMark; }
  const res = await fetch('api/tree/' + path, { method: 'POST', headers, body, keepalive: path === 'stop' });
  if (res.status === 413) {
    throw new Error('The preview exceeds the upload limit (HTTP 413). If you use a reverse proxy, check its maximum request body size.');
  }
  const text = await res.text();
  if (!res.ok) { throw new Error(text || 'The lights did not answer.'); }
  return text ? JSON.parse(text) : {};
}

async function sendPreview(session, a) {
  if (tree.session !== session || session.page !== ui.page || a !== treeAnim() || session.sending) { return; }
  if (a.mapMark !== session.headers['X-Map-Mark'] || state.sceneId !== session.headers['X-Scene']) {
    stopTreePreview();
    return;
  }
  session.sending = true;
  try {
    const r = await treeCall(session, 'preview?fps=' + a.fps + (session.sent ? '&update=1' : ''), a.data, a.roomMark);
    if (tree.session !== session) { return; }
    session.sent = a;
    session.sending = false;
    setTreeStatus(`Playing live on ${r.controllers} controller${r.controllers === 1 ? '' : 's'}. Nothing is being stored.\nChanges you make here show on the lights.`, 'good');
    treeFollow(); // Edits made during the upload are sent in order.
  } catch (err) {
    if (tree.session !== session) { return; }
    await stopTreePreview();
    if (tree.previewing) { return; }
    setTreeStatus('Could not start the preview: ' + err.message, 'error');
  }
}

async function startTreePreview() {
  if (ui.page === 'work' && state.room && state.anim && !state.roomLive) {
    setTreeStatus('These lights are not part of this scene, so there is nothing of it to show on them.', 'warn');
    return;
  }
  const a = treeAnim();
  if (!a || tree.previewing || tree.stopping) { return; }
  const headers = editHeaders();
  if (a.mapMark !== headers['X-Map-Mark']) {
    setTreeStatus('The map changed. Reopen the effect before previewing.', 'warn');
    return;
  }
  headers['X-Preview-Session'] = crypto.getRandomValues(new Uint32Array(3)).join('-');
  const session = tree.session = { headers, page: ui.page };
  treeButtons(true);
  setTreeStatus('Connecting to the lights…');
  // The server stops the stream if heartbeats stop, such as after a page closes or a PC sleeps.
  session.beatTimer = setInterval(async () => {
    if (tree.session !== session || !session.sent) { return; }
    try {
      const b = await treeCall(session, 'beat');
      if (tree.session === session && !b.running) {
        stopTreePreview(false);
        setTreeStatus(b.error ? 'Preview stopped: ' + b.error : 'Preview ended; the lights are back on what they were playing.', b.error ? 'error' : '');
      }
    } catch (err) { /* the next check-in will try again */ }
  }, 3000);
  await sendPreview(session, a);
}

async function stopTreePreview(tellLights) {
  const session = tree.session;
  if (!session) { return; }
  tree.session = null;
  clearInterval(session.beatTimer); clearTimeout(session.sendTimer);
  treeButtons(false);
  if (tellLights === false) { return; }
  setTreeStatus('Stopping…');
  try {
    tree.stopping = treeCall(session, 'stop');
    const r = await tree.stopping;
    setTreeStatus(r.error ? 'Stopped, but: ' + r.error : 'Preview stopped; the lights are back on what they were playing.', r.error ? 'error' : '');
  } catch (err) { setTreeStatus('Could not confirm the stop: ' + err.message, 'error'); }
  finally { tree.stopping = null; }
}

// Update the live preview when a new animation is ready.
function treeFollow() {
  const session = tree.session, a = treeAnim();
  if (!session || session.page !== ui.page || !a || session.sending || session.sent === a) { return; }
  clearTimeout(session.sendTimer);
  session.sendTimer = setTimeout(() => sendPreview(session, a), 350);
}

// A small moving picture of an effect: a few hundred LEDs seen from the front. Used for the cards on the
// My effects page, the Effect Wizard's starting points and the mobile view.
function previewOf(a, coords, sceneId, layout) {
  const c = coords || state.coords, own = layout || (c === state.coords ? state.layout : null);       // the map these lights came from, if known
  const n = a.ledCount;
  const { leds, xy, seen } = thumbDots(c, n, sceneShape(c, own ? own.strings : null, own ? own.tall : undefined));
  const stepFrame = Math.max(1, Math.ceil(a.frameCount / 120)), frames = Math.ceil(a.frameCount / stepFrame);
  const rgbBytes = new Uint8Array(frames * leds.length * 3);
  for (let f = 0, o = 0; f < frames; f++) {
    const base = f * stepFrame * n * 4;
    for (let q = 0; q < leds.length; q++) {
      const s = base + leds[q] * 4, w = a.data[s + 3], vis = seen[q];
      rgbBytes[o++] = Math.min(255, a.data[s] + w) * vis; rgbBytes[o++] = Math.min(255, a.data[s + 1] + (w * 178 >> 8)) * vis; rgbBytes[o++] = Math.min(255, a.data[s + 2] + (w * 111 >> 8)) * vis;
    }
  }
  return { fps: +(a.fps / stepFrame).toFixed(3), frames, count: leds.length, xy, bytes: rgbBytes };
}

// ---------- playback ----------

function showFrame(f) {
  const a = state.anim, n = a.ledCount, d = a.data, base = f * n * 4;
  for (let i = 0, o = base, p = 0; i < n; i++, o += 4, p += 3) {
    const w = d[o + 3];
    rgb[p] = Math.min(255, d[o] + w); rgb[p + 1] = Math.min(255, d[o + 1] + (w * 178 >> 8)); rgb[p + 2] = Math.min(255, d[o + 2] + (w * 111 >> 8));
  }
  viewer.setColors(rgb);
  state.shownFrame = f; state.shownAnim = a;
  // A still picture, or one that only blinks (two frames), has nothing to step through: the bar and the counter
  // would only jump back and forth, so they are put away.
  const still = a.frameCount <= 2;
  $('#transport').classList.toggle('still', still);
  if (still) { return; }
  $('#scrub').value = f;
  $('#frame-label').textContent = `${f + 1} / ${a.frameCount} · ${(f / a.fps).toFixed(1)} s`;
}

let last = performance.now();
function tick(now) {
  const dt = Math.min(0.1, (now - last) / 1000);
  last = now;
  const a = state.anim;
  if (a) {
    const dur = a.frameCount / a.fps;
    if (state.playing) { state.t += dt * state.speed; }
    if (state.t >= dur) { state.t %= dur; }
    const f = Math.min(a.frameCount - 1, Math.floor(state.t * a.fps + 1e-6));
    if (a !== state.shownAnim) { treeFollow(); }
    if (f !== state.shownFrame || a !== state.shownAnim) { showFrame(f); }
  }
  if (ui.page === 'work') { viewer.render(dt); }
  else if (ui.page === 'effects') { drawThumbs(false); }
  else if (ui.page === 'wizard') { wizard.tick(dt); }
  requestAnimationFrame(tick);
}

function setPlaying(on) {
  state.playing = on;
  $('#play').textContent = on ? 'Pause' : 'Play';
}

// ---------- editor ----------

function updateDirty() {
  $('#dirty').hidden = state.code === state.original;
}

function jumpToLine(line) {
  const ta = $('#code'), lines = ta.value.split('\n');
  if (!line || line > lines.length) { return; }
  let start = 0;
  for (let i = 0; i < line - 1; i++) { start += lines[i].length + 1; }
  ta.focus();
  ta.setSelectionRange(start, start + lines[line - 1].length);
  ta.scrollTop = Math.max(0, (line - 6) * 18);
}

async function save() {
  const name = $('#save-name').value.trim();
  const note = $('#save-status');
  note.className = '';
  if (!NAME_RE.test(name)) {
    note.className = 'error';
    note.textContent = 'Give it a name using letters, numbers, spaces, - _ ( ).';
    $('#save-name').focus();
    return;
  }
  // Names differing only in capitals are one effect (they share one design on the Remote), so save over the one that is there.
  const hit = state.mine.find((e) => e.name.toLowerCase() === name.toLowerCase());
  const same = !!hit && state.current.mine && state.current.name === hit.name;
  if (hit && !same && !await ask('Replace your existing effect "' + hit.name + '"?')) { return; }
  const submitted = state.code, opened = state.current;
  const res = await fetch('api/my-effects/' + encodeURIComponent(hit ? hit.name : name), { method: 'PUT', body: submitted });
  if (!res.ok) { note.className = 'error'; note.textContent = 'Could not save: ' + (await res.text()); return; }
  const before = opened.mine ? opened.name : null;
  await loadMine();
  if (opened !== state.current) { return; }
  state.original = submitted;
  state.current = state.mine.find((e) => e.name.toLowerCase() === name.toLowerCase()) || state.current;
  $('#effect-name').textContent = state.current.name;
  $('#delete').hidden = false;
  state.settingsSig = '';
  renderSettings(false);
  updateDirty();
  thumbs.delete(state.current.name);
  forgetDrawn(state.current.id);
  if (before && before !== state.current.name && cats.effects[before] && !cats.effects[state.current.name]) {
    cats.effects[state.current.name] = cats.effects[before].slice();        // a copy starts in the same categories
    saveCats();
  }
  renderEffectCats();
  renderList();
  note.textContent = state.code === submitted ? 'Saved to My effects as "' + state.current.name + '".' : 'Saved. Newer edits are still unsaved.';
  run(true);
}

// Refresh the shared library even after the user opened a different editor.
// Only the editor that started the deletion may close itself or clear a draft.
async function removedEffect(entry) {
  await loadMine();
  thumbs.delete(entry.name);
  forgetDrawn(entry.id);
  const removed = !state.mine.some(e => e.name === entry.name);
  if (removed) { publishing.pending.delete(entry.name); }
  if (removed && cats.effects[entry.name]) { delete cats.effects[entry.name]; saveCats(); }
  renderList();
  return removed;
}

async function remove() {
  const cur = state.current;
  if (!cur || !cur.mine) { return; }
  const session = state.editSession;
  const here = () => state.current === cur && state.editSession === session;
  const sure = await confirmDelete(`the effect "${cur.name}"`, 'It is removed from My effects and from the mobile view of every scene.');
  if (!sure || !here() || ui.page !== 'work') { return; }
  const submitted = state.code;
  const res = await fetch('api/my-effects/' + encodeURIComponent(cur.name), { method: 'DELETE', headers: withPin(sure) });
  if (!res.ok) {
    const why = await res.text();
    if (here()) { $('#save-status').className = 'error'; $('#save-status').textContent = 'Not deleted. ' + (why || ''); }
    return;
  }
  if (!await removedEffect(cur) || !here()) { return; }
  state.original = submitted;
  if (state.code !== submitted) {
    state.current = { ...cur, mine: false };
    $('#delete').hidden = true;
    $('#save-status').textContent = 'Deleted. Newer edits are still unsaved.';
    updateDirty();
    return;
  }
  state.current = null;
  if (ui.page === 'work') { showPage('effects'); }
}

// Effect Wizard integration
// Supply Studio services to wizard.js.

const wizard = createWizard({
  currentDevice: () => scenes.current,
  $, el, NAME_RE, cats, confirmDelete, withPin, previewOf, paintThumb,
  rearranged,                                               // a kept scene was loaded: the arrangement in use has changed
  treeSay(text) { setTreeStatus(text, 'warn'); },
  layout: () => state.layout, coords: () => state.coords, capacity: () => state.capacity, fps: () => state.fps, profile: () => state.profile,
  mine: () => state.mine, viewOpts: () => viewer.opts, flat: () => !!state.flat, showing: () => ui.page === 'wizard',
  setCats(name, list) {
    if (list.length) { cats.effects[name] = list.slice(); } else { delete cats.effects[name]; }
    saveCats();
  },
  // An effect was saved from the wizard: list it, draw its card again and put it on the mobile view.
  async saved(name, list) {
    await loadMine();
    const entry = state.mine.find((e) => e.name.toLowerCase() === name.toLowerCase());
    if (!entry) { throw new Error('Saved effect unavailable.'); }
    thumbs.delete(entry.name);
    forgetDrawn(entry.id);
    if (list.length) { cats.effects[entry.name] = list.slice(); } else { delete cats.effects[entry.name]; }
    saveCats();
    renderList();
    publishAll();
    return entry;
  },
  removed: removedEffect, showEffects: () => showPage('effects'),
  treeOn: () => tree.previewing, treeStart: () => startTreePreview(), treeStop: () => stopTreePreview(), treeFollow: () => treeFollow()
});

// ---------- wiring ----------

function bindUi() {
  $('#search').addEventListener('input', (e) => { state.query = e.target.value; renderList(); });
  for (const b of document.querySelectorAll('.nav-item[data-nav]')) {
    b.addEventListener('click', () => {
      if (b.dataset.nav === 'transitions') { selectEffect(TOOLS.find((t) => t.id === 'tool:transitions')); }
      else { showPage(b.dataset.nav); }
    });
  }
  $('#work-back').addEventListener('click', async () => {
    const tool = state.current && state.current.kind === 'tool';
    if (state.current && state.current.id === 'tool:strays') {
      if (editorChanged() && !await ask('Leave the 3D map editor? The changes you have not saved will be dropped.', { save: saveMapNow })) { return; }
      closeEditor();
      state.current = null;
    }
    showPage(tool ? 'tools' : 'effects');
  });
  bindEditorDrag();
  const step = (by) => {
    const at = state.mine.findIndex((e) => state.current && e.id === state.current.id);
    if (state.mine.length) { selectEffect(state.mine[(Math.max(0, at) + by + state.mine.length) % state.mine.length]); }
  };
  $('#work-prev').addEventListener('click', () => step(-1));
  $('#work-next').addEventListener('click', () => step(1));
  renderTools();
  bindMobile();
  bindProtect();
  bindAdvanced();
  // Check timing every five seconds on Devices. Elsewhere the connection indicators refresh every fifteen.
  let connectionTick = 0;
  setInterval(() => { if (++connectionTick % 3 === 0 || ui.page === 'devices') { watchConnection(); } }, 5000);
  $('#device-add').addEventListener('click', () => $('#setup-open').click());

  $('#play').addEventListener('click', () => setPlaying(!state.playing));
  $('#scrub').addEventListener('input', (e) => {
    if (!state.anim) { return; }
    setPlaying(false);
    state.t = Number(e.target.value) / state.anim.fps;
  });
  $('#speed').addEventListener('change', (e) => { state.speed = Number(e.target.value); });

  const code = $('#code');
  code.addEventListener('input', () => { state.code = code.value; updateDirty(); });
  code.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); run(true); }
    else if (e.key === 'Tab' && !e.shiftKey && !e.ctrlKey && !e.altKey) {
      e.preventDefault();
      code.setRangeText('  ', code.selectionStart, code.selectionEnd, 'end');
      state.code = code.value; updateDirty();
    }
  });
  $('#run').addEventListener('click', () => run(true));
  $('#revert').addEventListener('click', () => {
    if (state.code === state.original) { return; }
    state.code = state.original; code.value = state.code; updateDirty(); run(true);
  });
  $('#save').addEventListener('click', save);
  $('#delete').addEventListener('click', remove);
  $('#status').addEventListener('click', () => jumpToLine(state.errorLine));
  $('#tree-preview').addEventListener('click', () => (tree.previewing ? stopTreePreview() : startTreePreview()));
  window.addEventListener('pagehide', () => stopTreePreview());
  $('#gen-fps').addEventListener('change', (e) => {
    const v = Math.max(1, Math.min(60, Math.round(Number(e.target.value) || 12)));
    e.target.value = v; state.fps = v; run(true);
  });
  $('#gen-profile').addEventListener('change', (e) => { state.profile = e.target.value; run(false); });

  document.addEventListener('keydown', (e) => {
    if (e.key !== ' ' || /^(INPUT|TEXTAREA|SELECT|BUTTON)$/.test(document.activeElement.tagName)) { return; }
    e.preventDefault();
    if (ui.page === 'wizard') { wizard.togglePlay(); } else { setPlaying(!state.playing); }
  });
  window.addEventListener('beforeunload', (e) => { if (state.code !== state.original) { e.preventDefault(); } });

  // View options, remembered between visits. (Auto-rotate is one of them; its tick box sits in the play bar.)
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(VIEW_KEY) || '{}'); } catch (err) { saved = {}; }
  // The usual size of a light is now the smallest the slider goes. A size kept from before that (most often the old
  // usual one, never chosen by anyone) is let go once; one chosen afterwards is kept as ever.
  try { if (localStorage.getItem('led-studio-small-lights') !== '1') { delete saved.size; localStorage.setItem('led-studio-small-lights', '1'); } } catch (err) { /* no storage */ }
  for (const input of document.querySelectorAll('#view-options [data-opt], #transport [data-opt]')) {
    const key = input.dataset.opt, isCheck = input.type === 'checkbox';
    if (key in saved && key !== 'yScale' && typeof saved[key] === typeof viewer.opts[key]) { viewer.setOption(key, saved[key]); }      // (height is the scene's own: applyShape)
    if (isCheck) { input.checked = viewer.opts[key]; } else { input.value = viewer.opts[key]; }
    input.addEventListener('input', () => {
      viewer.setOption(key, isCheck ? input.checked : Number(input.value));
      if (state.room) { return; }                             // the whole scene on Transitions: for this look at it only
      if (key === 'yScale') { keepHeight(); }                 // height belongs to the scene
      // What a flat scene forces (no turning, no dimming) is not kept as the choice for every scene, and height
      // is the scene's own.
      const keep = Object.assign({}, viewer.opts);
      delete keep.yScale;
      if (state.flat) { let was = {}; try { was = JSON.parse(localStorage.getItem(VIEW_KEY) || '{}'); } catch (err) { was = {}; } for (const k of ['hideFar', 'autoRotate']) { if (k in was) { keep[k] = was[k]; } else { delete keep[k]; } } }
      localStorage.setItem(VIEW_KEY, JSON.stringify(keep));
    });
  }

  // Hover an LED to see which one it is.
  const canvas = $('#view'), tip = $('#tooltip');
  canvas.addEventListener('pointermove', (e) => {
    if (viewer.dragging) { tip.hidden = true; return; }
    const r = canvas.getBoundingClientRect();
    const i = viewer.pick(e.clientX - r.left, e.clientY - r.top);
    if (i < 0) { tip.hidden = true; return; }
    tip.textContent = '';
    if (state.room) {                                         // the whole scene: which set the light belongs to
      const part = state.room.parts.find((p) => i >= p.first && i < p.first + p.count);
      if (!part) { tip.hidden = true; return; }
      tip.append(el('b', { textContent: part.name }), el('span', { textContent: ` · light ${i - part.first + 1}` }));
    } else {
      const dev = state.layout.devices.find((d) => i >= d.offset && i < d.offset + d.leds), c = state.coords;
      if (!dev || 3 * i + 2 >= c.length) { tip.hidden = true; return; }
      tip.append(el('b', { textContent: 'LED ' + (i + 1) }),
        el('span', { textContent: ` · ${dev.name} #${i - dev.offset + 1} · x ${c[3 * i].toFixed(2)}  y ${c[3 * i + 1].toFixed(2)}  z ${c[3 * i + 2].toFixed(2)}` }));
    }
    tip.hidden = false;
    const x = Math.min(e.clientX - r.left + 14, r.width - tip.offsetWidth - 8);
    tip.style.left = Math.max(8, x) + 'px';
    tip.style.top = (e.clientY - r.top + 16) + 'px';
  });
  canvas.addEventListener('pointerleave', () => { tip.hidden = true; });
}

async function init() {
  viewer = new TreeViewer($('#view'));
  // The first time, nothing is set up: the wizard finds the lights and reads their map, then the page reloads.
  let setup = null;
  try { setup = await (await fetch('api/setup/status')).json(); } catch (err) { /* an older server: carry on as before */ }
  $('#setup-open').addEventListener('click', () => openSetup(setup, false));
  bindTheme();
  fetchScenes();
  loadPorts();
  $('#scene-pick').addEventListener('change', () => switchScene($('#scene-pick').value));
  document.querySelector('.scene-pill').addEventListener('click', (e) => pillMenu(e.currentTarget));
  // The Scene Builder has another scene loaded: a scene named in the bar on some other page is no longer the one in use.
  document.addEventListener('led-scene', (e) => { if (state.pillScene && state.pillScene.name !== (e.detail || 'Whole scene')) { state.pillScene = null; } showPillName(); });
  state.sceneId = (setup && setup.scene) || scenes.current || 'main';
  bindPreviewScene(state.sceneId);
  const mapped = await fetch('data/layout.json', { headers: { 'X-Scene': state.sceneId } });
  // With no lights set up the page works all the same, on example lights (a tree): effects can be looked at and
  // made before any lights are found. The example is this page's alone: nothing of it is kept on the server.
  state.none = !mapped.ok || !!(setup && !setup.configured);
  const layout = state.none ? exampleLayout() : await mapped.json();
  state.layout = layout;
  state.profile = profileFor(layout);
  $('#gen-fps').parentElement.hidden = !!layout.playbackFps;   // Twinkly rates belong to Devices.
  $('#gen-profile').value = state.profile;
  state.coords = Float64Array.from(layout.coords);
  state.capacity = Math.min(...layout.devices.map((d) => d.movieCapacity || 2000));      // (a bridge or a Govee light stores no effects: 0)
  rgb = new Uint8Array(layout.ledCount * 3);
  viewer.setLayout(state.coords, layout.strings);
  if (state.none) {
    $('#tree-summary').textContent = 'Run the Setup Wizard to begin.';
    setStatus('');
  } else {
    $('#lights-count').textContent = (setup && setup.name) || `${layout.ledCount.toLocaleString()} lights`;
    $('#lights-dot').classList.add('ready');
    $('#tree-summary').textContent = `${layout.ledCount.toLocaleString()} lights · ${layout.devices.length} controller${layout.devices.length === 1 ? '' : 's'}`;
    $('#tree-summary').parentElement.title = layout.devices.map((d) => `${d.name}: ${d.leds} lights`).join('\n');
  }

  await loadMine();
  await loadCats();
  resumeScriptUpdates();
  setTimeout(() => publishAll(), 2500);
  // (and every minute after that while this page is in view: a phone may have mapped the lights again meanwhile)
  setInterval(() => { if (!document.hidden && !publishing.busy) { publishAll(); } }, 60000);
  bindUi();
  applyShape();
  if (scenes.list.length) { refreshRates(scenes.list); }
  watchSceneBar();
  showPage('effects');
  if (state.none) { openSetup(setup, true); }             // nothing is set up: the wizard is offered first, and can be closed
  // The 3D map editor asked for this scene: carry on in it.
  let reopen = '';
  try { reopen = sessionStorage.getItem('led-open-tool') || ''; sessionStorage.removeItem('led-open-tool'); } catch (err) { reopen = ''; }
  if (reopen) { await fetchScenes().catch(() => {}); const tool = TOOLS.find((x) => x.id === reopen); if (tool) { selectEffect(tool); } }
  else { await returnToScreen(); }
  requestAnimationFrame(tick);
}

window.ledStudioAnim = () => state.anim;
// For checking frames from the browser console: draws chosen frames side by side into an overlay.
window.ledStudioContactSheet = function (frameList, yaw, tileWidth) {
  let sheet = document.getElementById('contact-sheet');
  if (!frameList) { if (sheet) { sheet.remove(); } return; }
  const gl = $('#view'), tw = tileWidth || 200, th = Math.round(tw * gl.clientHeight / gl.clientWidth);
  if (!sheet) {
    sheet = el('canvas', { id: 'contact-sheet' });
    sheet.style.cssText = 'position:fixed;left:0;top:0;z-index:9999;background:#000';
    document.body.append(sheet);
  }
  sheet.width = tw * frameList.length; sheet.height = th;
  const ctx = sheet.getContext('2d'), auto = viewer.opts.autoRotate, oldYaw = viewer.yaw;
  viewer.opts.autoRotate = false;
  frameList.forEach((f, i) => {
    if (yaw !== undefined) { viewer.yaw = Array.isArray(yaw) ? yaw[i] : yaw; }
    showFrame(Math.min(state.anim.frameCount - 1, f));
    viewer.render(0);
    ctx.drawImage(gl, i * tw, 0, tw, th);
  });
  viewer.opts.autoRotate = auto; viewer.yaw = oldYaw;
  return { tiles: frameList.length, width: sheet.width, height: sheet.height };
};

// Lets every saved effect be checked from the browser console: await ledStudioSelfTest()
window.ledStudioSelfTest = async function () {
  const results = [];
  for (const e of state.mine) {
    const script = await (await fetch(e.url)).text();
    results.push(await new Promise((resolve) => {
      const w = new Worker('js/effect-worker.js');
      const timer = setTimeout(() => { w.terminate(); resolve({ name: e.name, id: e.id, ok: false, error: 'timeout' }); }, RUN_TIMEOUT_MS);
      w.onmessage = (ev) => {
        clearTimeout(timer); w.terminate();
        const m = ev.data;
        if (m.type === 'error') { resolve({ name: e.name, id: e.id, ok: false, error: (m.line ? 'L' + m.line + ' ' : '') + m.message }); return; }
        const d = new Uint8Array(m.data);
        let lit = 0;
        for (let i = 0; i < d.length; i += 97) { if (d[i]) { lit++; } }
        resolve({ name: e.name, id: e.id, ok: true, frames: m.frameCount, fps: +m.fps.toFixed(2), ms: m.ms, lit: lit > 0 });
      };
      w.onerror = (ev) => { clearTimeout(timer); w.terminate(); resolve({ name: e.name, id: e.id, ok: false, error: ev.message }); };
      w.postMessage({ script, coords: state.coords, maxFrameRate: state.layout.playbackFps || state.fps, movieCapacity: state.capacity, liveFps: state.layout.playbackFps, profile: state.profile, overrides: null, ...deviceData(state.layout) });
    }));
  }
  return results;
};

init().catch((err) => {
  const text = 'LED Studio could not start: ' + err.message + (/WebGL/.test(err.message) ? ' Turn on hardware acceleration in the browser' + "'s settings, or try another browser." : '');
  setStatus(text, 'error');
  $('#effects-sub').textContent = text;         // the page that is showing
  console.error(err);
});
