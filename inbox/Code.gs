/**
 * @OnlyCurrentDoc
 *
 * The daughter-pages inbox. It lives in a Google Sheet of the site owner's, so finds can go on the wall without
 * anyone needing an account. The join page posts each find here: the page, its number c, two hashes, and, if the
 * finder gave a name, that name sealed with the owner's review key. Then it starts the
 * "Record finds" workflow on GitHub, which reads new rows back, proves each find again, and records it.
 *
 * Nothing here is secret: a row holds what the public repository would. Setup: open a new Google Sheet,
 * Extensions > Apps Script, paste this file over what's there, then Deploy > New deployment > Web app,
 * "Who has access: Anyone", Deploy, and allow access. The web app URL goes in the join page's config.js and in
 * the workflow. To switch it off: Deploy > Manage deployments > Archive.
 *
 * Each find starts the workflow as it arrives. In case that fails, every 5 minutes this looks for finds GitHub hasn't
 * read, and starts it again if there are any (GitHub runs its own timers hours late). For that: in Project Settings > Script properties add GITHUB_TOKEN, a fine-grained token for
 * the daughter-pages repository only, with Actions: Read and write. Then run setUp once. The token is never sent
 * anywhere but api.github.com. To switch it off: delete the trigger under Triggers, and the token on GitHub.
 */
const PAGES = 2499;               // pages in the book
const MAX_BODY = 1200;            // a find with a sealed name is about 560 characters
const PER_MINUTE = 120;           // posts per minute, all visitors together
const PER_PAGE_HOUR = 12;         // posts per hour about one page
const PRUNE_AT = 20000;           // past this many rows, rows older than a day are removed (long since recorded)
const MAX_ROWS = 200000;          // a hard stop, far below what a Sheet holds
const DAY = 86400000;

function reply_(o) {
  return ContentService.createTextOutput(JSON.stringify(o)).setMimeType(ContentService.MimeType.JSON);
}

// A find has exactly this shape; anything else is turned away before it touches the Sheet.
function valid_(body) {
  if (typeof body !== 'string' || body.length > MAX_BODY) return null;
  let m;
  try { m = JSON.parse(body); } catch (e) { return null; }
  if (!m || typeof m !== 'object' || Array.isArray(m)) return null;
  const allowed = { page: 1, c: 1, h1: 1, h2: 1, sealed: 1, s1: 1 };
  if (Object.keys(m).some(function (k) { return !allowed[k]; })) return null;
  if (!Number.isInteger(m.page) || m.page < 0 || m.page >= PAGES) return null;
  if (!Number.isInteger(m.c) || m.c < 1 || m.c >= 4294967296) return null;
  const hex = function (v, n) { return typeof v === 'string' && v.length === n && /^[0-9a-f]+$/.test(v); };
  if ('h1' in m && !hex(m.h1, 64)) return null;
  if ('h2' in m && !hex(m.h2, 64)) return null;
  if ('s1' in m && !hex(m.s1, 32)) return null;
  if ('sealed' in m && !(typeof m.sealed === 'string' && /^[A-Za-z0-9+\/]{342}==$/.test(m.sealed))) return null;
  const out = { page: m.page, c: m.c };                // rebuilt, so only these keys, in this order, are stored
  ['h1', 'h2', 'sealed', 's1'].forEach(function (k) { if (k in m) out[k] = m[k]; });
  return out;
}

function sheet_() {
  return SpreadsheetApp.getActiveSpreadsheet().getSheets()[0];
}

// The join page sends here. The find is kept first; then GitHub is told, so it reaches the wall in about a minute.
function doPost(e) {
  const kept = keep_(e);
  if (kept.ok) {
    try {
      const cache = CacheService.getScriptCache();
      if (!cache.get('telling')) { cache.put('telling', '1', 5); tellGitHub(); }      // finds seconds apart share a run; the timer picks up any left over
    } catch (err) { console.error(err); }              // the find is safe in the Sheet, and the timer tries again
  }
  return reply_(kept);
}

// Each row: a running number, the time, the find as JSON.
function keep_(e) {
  const m = valid_(String((e && e.postData && e.postData.contents) || ''));
  if (!m) return { ok: false, why: 'not a find' };
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(10000)) return { ok: false, why: 'busy' };
  try {
    const cache = CacheService.getScriptCache(), now = Date.now();
    const mk = 'm' + Math.floor(now / 60000), pk = 'p' + m.page + '-' + Math.floor(now / 3600000);
    const minute = Number(cache.get(mk) || 0), page = Number(cache.get(pk) || 0);
    if (minute >= PER_MINUTE || page >= PER_PAGE_HOUR) return { ok: false, why: 'busy' };
    const sh = sheet_();
    let last = sh.getLastRow();
    if (last > PRUNE_AT) {                             // drop the oldest rows, at most 5,000 at a time
      const times = sh.getRange(1, 2, Math.min(5000, last), 1).getValues();
      let old = 0;
      while (old < times.length && now - Number(times[old][0]) > DAY) old++;
      if (old) { sh.deleteRows(1, old); last -= old; }
    }
    if (last >= MAX_ROWS) return { ok: false, why: 'full' };
    const props = PropertiesService.getScriptProperties(), seq = Number(props.getProperty('seq') || 0) + 1;
    sh.getRange(last + 1, 1, 1, 3).setNumberFormats([['0', '0', '@']]).setValues([[seq, now, JSON.stringify(m)]]);
    props.setProperty('seq', String(seq));
    cache.put(mk, String(minute + 1), 120);
    cache.put(pk, String(page + 1), 3700);
    return { ok: true };
  } finally {
    lock.releaseLock();
  }
}

// The workflow reads from here: one JSON line per find after number "since", at most 5,000 at a time.
function doGet(e) {
  const since = Math.max(0, Math.floor(Number(e && e.parameter && e.parameter.since) || 0));
  const sh = sheet_(), last = sh.getLastRow();
  let lines = [];
  if (last > 0) {
    const first = Number(sh.getRange(1, 1).getValue());
    const from = Math.max(1, since - first + 2);       // the row of number since + 1; rows are numbered in order
    if (from <= last) {
      lines = sh.getRange(from, 1, Math.min(last - from + 1, 5000), 3).getValues().map(function (r) {
        const n = Number(r[0]);
        return JSON.stringify({ id: 'i' + ('000000000' + n).slice(-10), seq: n, time: Math.floor(Number(r[1]) / 1000), event: 'message', message: String(r[2]) });
      });
    }
  }
  return ContentService.createTextOutput(lines.join('\n')).setMimeType(ContentService.MimeType.TEXT);
}

const REPO = 'elijahcroft/daughter-pages';
const AGAIN = 15 * 60000;         // finds still unread this long after GitHub was told: tell it again

// Every 5 minutes. Does nothing unless a find is waiting that GitHub hasn't read yet.
function tellGitHub() {
  const props = PropertiesService.getScriptProperties(), now = Date.now();
  const seq = Number(props.getProperty('seq') || 0), told = Number(props.getProperty('told') || 0);
  if (seq <= told) {                                   // told already: only make sure it was read
    if (seq <= Number(props.getProperty('read') || 0) || now - Number(props.getProperty('toldAt') || 0) < AGAIN) return 'nothing new';
    const got = UrlFetchApp.fetch('https://raw.githubusercontent.com/' + REPO + '/main/cursor.json', { muteHttpExceptions: true });
    const read = got.getResponseCode() === 200 ? Number(JSON.parse(got.getContentText()).seq || 0) : 0;
    props.setProperty('read', String(read));
    if (seq <= read) return 'all read';
  }
  const token = props.getProperty('GITHUB_TOKEN');
  if (!token) throw new Error('Add GITHUB_TOKEN under Project Settings > Script properties.');
  const r = UrlFetchApp.fetch('https://api.github.com/repos/' + REPO + '/actions/workflows/names.yml/dispatches', {
    method: 'post', contentType: 'application/json', payload: JSON.stringify({ ref: 'main' }), muteHttpExceptions: true, followRedirects: false,
    headers: { Authorization: 'Bearer ' + token.trim(), Accept: 'application/vnd.github+json' },
  });
  const code = r.getResponseCode();
  if (code !== 204 && code !== 200) throw new Error('GitHub answered ' + code + '. The token may be wrong or expired.');
  props.setProperties({ told: String(seq), toldAt: String(now) });
  return 'told GitHub';
}

// Run once, by hand: starts the 5-minute timer, and checks that the token works by telling GitHub right away.
function setUp() {
  if (!PropertiesService.getScriptProperties().getProperty('GITHUB_TOKEN')) throw new Error('Add GITHUB_TOKEN under Project Settings > Script properties first.');
  ScriptApp.getProjectTriggers().forEach(function (t) { if (t.getHandlerFunction() === 'tellGitHub') ScriptApp.deleteTrigger(t); });
  PropertiesService.getScriptProperties().setProperty('told', '0');
  console.log(tellGitHub());
  ScriptApp.newTrigger('tellGitHub').timeBased().everyMinutes(5).create();
  console.log('The 5-minute timer is on.');
}
