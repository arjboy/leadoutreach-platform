#!/usr/bin/env node
/**
 * LeadGen WhatsApp engine: ONE process, N Baileys sockets (one per account id), a tiny local HTTP API.
 *
 *  - binds 127.0.0.1 on a random free port; the port is announced on stdout as {"event":"listening","port":N}
 *  - every request needs `Authorization: Bearer <LEADGEN_WA_TOKEN>` (token generated per launch by the parent)
 *  - exits when stdin closes (the parent died) or on SIGTERM/SIGINT
 *  - logs are JSON lines on stderr; no message text, QR strings or phone numbers beyond the last 4 digits
 *  - inbound messages are kept in memory only (short text + metadata), never written to disk here
 *
 * Endpoints (all JSON):
 *   GET  /health
 *   GET  /accounts                              -> every known account's status
 *   POST /accounts/:id/connect      {authDir}
 *   GET  /accounts/:id/status
 *   POST /accounts/:id/pair-code    {phone}
 *   POST /accounts/:id/logout
 *   POST /accounts/:id/disconnect
 *   POST /accounts/:id/check        {numbers:[...]}
 *   POST /accounts/:id/send         {to, text, typingMs?}
 *   GET  /accounts/:id/receipt/:messageId
 *   GET  /accounts/:id/inbox?since=<seq>
 */
import http from 'node:http';
import path from 'node:path';
import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { timingSafeEqual } from 'node:crypto';
import pino from 'pino';
import {
  makeWASocket, useMultiFileAuthState, fetchLatestBaileysVersion, makeCacheableSignalKeyStore,
} from '@whiskeysockets/baileys';
import {
  normalizeJid, digitsOf, decideReconnect, redactId, scrubFields, redactLine, RingMap, SeqRing, statusName,
  betterStatus, extractText, mapSendError, mapAckError, sleep, withTimeout, createSerialQueue, parseClientRevision,
} from './helpers.js';

const TOKEN = process.env.LEADGEN_WA_TOKEN || '';
const SEND_TIMEOUT_MS = parseInt(process.env.LEADGEN_WA_SEND_TIMEOUT_MS || '45000', 10);
const ACK_WAIT_MS = parseInt(process.env.LEADGEN_WA_ACK_WAIT_MS || '1500', 10);
const MAX_TYPING_MS = 15000;
const MAX_CHECK_BATCH = 200;
const STARTED_AT = Date.now();
// Defence in depth: when the parent names the folder that holds every account's auth state, an authDir outside it is
// refused (an authenticated caller could otherwise point connect/logout - which wipes the folder - at any directory).
const AUTH_ROOT = process.env.LEADGEN_WA_AUTH_ROOT ? path.resolve(process.env.LEADGEN_WA_AUTH_ROOT) : '';
function checkAuthDir(dir) {
  const abs = path.resolve(String(dir));
  if (AUTH_ROOT) {
    const rel = path.relative(AUTH_ROOT, abs);
    if (!rel || rel.startsWith('..') || path.isAbsolute(rel)) {
      const e = new Error('authDir must be inside the LeadGen WhatsApp accounts folder');
      e.status = 400; e.code = 'bad_auth_dir';
      throw e;
    }
  }
  return abs;
}

// ---------------------------------------------------------------- logging (privacy: see helpers.scrubFields)
function log(level, event, fields = {}) {
  try {
    process.stderr.write(redactLine(JSON.stringify({ t: new Date().toISOString(), level, event, ...scrubFields(fields) })) + '\n');
  } catch { /* stderr closed */ }
}
const baileysLogger = pino({ level: 'warn' }, { write: (line) => { try { process.stderr.write(redactLine(String(line))); } catch { /* */ } } });

// ---------------------------------------------------------------- WhatsApp Web version
// WhatsApp retires old WhatsApp Web version numbers every few weeks (connection code 405). The number LeadOutreach
// presents is PINNED (wa_version.json, else the Baileys default that ships in node_modules) and is only refreshed
// when WhatsApp actually rejects it, or the user presses "Look up and retry":
//   1. the current number is read from WhatsApp's OWN site (https://web.whatsapp.com/sw.js, the same host the engine
//      already talks to, so no third party sees anything),
//   2. only if that fails, from the public Baileys file on GitHub (raw.githubusercontent.com, via fetchLatestBaileysVersion).
// The newest number found is remembered in <data>/wa_version_cache.json so the next start needs no lookup. A lookup can
// never move the version BACKWARDS below the pin (GitHub's copy lags behind WhatsApp).
//   - explicit: connect body {fetchVersion: true} (the user pressed "Look up and retry"), or
//   - automatic: connect body {versionFallback: 'auto'} AND WhatsApp answered the connection with 405.
const WA_SW_URL = 'https://web.whatsapp.com/sw.js';
function validVersion(v) {
  return Array.isArray(v) && v.length === 3 && v.every((n) => Number.isInteger(n)) ? v : null;
}
function newest(a, b) {
  if (!a) return b;
  if (!b) return a;
  for (let i = 0; i < 3; i++) if (a[i] !== b[i]) return a[i] > b[i] ? a : b;
  return a;
}
function loadPinned() {
  try {
    return validVersion(JSON.parse(readFileSync(new URL('./wa_version.json', import.meta.url), 'utf8')).version);
  } catch { return null; /* fall through to the library default */ }
}
const CACHE_FILE = AUTH_ROOT ? path.join(path.dirname(AUTH_ROOT), 'wa_version_cache.json') : '';
function loadCached() {
  try { return CACHE_FILE ? validVersion(JSON.parse(readFileSync(CACHE_FILE, 'utf8')).version) : null; } catch { return null; }
}
function saveCached(v) {
  try { if (CACHE_FILE) writeFileSync(CACHE_FILE, JSON.stringify({ version: v, saved: new Date().toISOString() })); } catch { /* best effort */ }
}
const PINNED_VERSION = newest(loadPinned(), loadCached());   // never older than what a past lookup found
let cachedVersion = null;                                    // only ever set by a lookup in this process
async function fetchWaWebVersion() {
  const r = await withTimeout(fetch(WA_SW_URL, { headers: { 'user-agent': 'Mozilla/5.0 LeadOutreach' } }), 8000, 'version fetch');
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const v = parseClientRevision(await withTimeout(r.text(), 8000, 'version read'));
  if (!v) throw new Error('no client_revision in the page');
  return v;
}
async function resolveVersion() {
  let found = null;
  try {
    log('info', 'version_lookup', { reason: 'explicit fallback', source: 'web.whatsapp.com' });
    found = await fetchWaWebVersion();
  } catch (e) {
    log('warn', 'version_fetch_failed', { source: 'web.whatsapp.com', detail: String(e?.message || e) });
  }
  if (!found) {
    try {
      log('info', 'version_lookup', { reason: 'explicit fallback', source: 'github' });
      found = validVersion((await withTimeout(fetchLatestBaileysVersion(), 8000, 'version fetch')).version);
    } catch (e) {
      log('warn', 'version_fetch_failed', { source: 'github', detail: String(e?.message || e), cached: !!cachedVersion });
    }
  }
  if (found) {
    cachedVersion = newest(found, PINNED_VERSION);
    if (PINNED_VERSION === null || cachedVersion !== PINNED_VERSION) saveCached(cachedVersion);
  }
  return cachedVersion;
}
async function versionFor(a) {
  if (a.fetchVersion) {
    const v = await resolveVersion();
    if (v) return v;
  }
  return cachedVersion || PINNED_VERSION;   // null = the library's bundled default (still no network)
}

// ---------------------------------------------------------------- accounts
/** @type {Map<string, any>} */
const accounts = new Map();

function getAccount(id) {
  let a = accounts.get(id);
  if (!a) {
    a = {
      id, authDir: null, state: 'logged_out', qr: null, phone: '', name: '', detail: '', pairCode: null,
      sock: null, gen: 0, attempts: 0, timer: null, wantConnected: false, sawQr: false, pairWaiters: [],
      pendingPair: null, fetchVersion: false, versionAuto: false, versionOutdated: false, enqueue: createSerialQueue(), receipts: new RingMap(2000), inbox: new SeqRing(500),
      jidCache: new RingMap(2000), sentIds: new RingMap(2000), lastSendAt: 0,
    };
    accounts.set(id, a);
  }
  return a;
}

function statusOf(a) {
  return { id: a.id, state: a.state, qr: a.qr, phone: a.phone, name: a.name, detail: a.detail,
    pairCode: a.pairCode, hasAuth: !!a.authDir, versionOutdated: !!a.versionOutdated };
}

function setState(a, state, detail = '') {
  if (a.state !== state || a.detail !== detail) log('info', 'state', { account: a.id, state, detail });
  a.state = state;
  a.detail = detail;
  if (state !== 'qr' && state !== 'pairing') a.qr = null;
  if (state !== 'pairing') a.pairCode = null;
}

function closeSocket(a) {
  const s = a.sock;
  a.sock = null;
  a.gen++;
  if (a.timer) { clearTimeout(a.timer); a.timer = null; }
  if (s) {
    try { s.ev.removeAllListeners(); } catch { /* */ }
    try { s.end(undefined); } catch { /* */ }
    try { s.ws?.close?.(); } catch { /* */ }
  }
}

async function startSocket(a) {
  if (!a.authDir) throw new Error('no auth dir');
  closeSocket(a);
  const gen = a.gen;
  a.wantConnected = true;
  if (a.state !== 'qr' && a.state !== 'pairing') setState(a, 'connecting', 'Connecting to WhatsApp...');
  mkdirSync(a.authDir, { recursive: true });
  const { state, saveCreds } = await useMultiFileAuthState(a.authDir);
  const version = await versionFor(a);
  if (gen !== a.gen) return; // superseded while awaiting
  const sock = makeWASocket({
    ...(version ? { version } : {}),
    auth: { creds: state.creds, keys: makeCacheableSignalKeyStore(state.keys, baileysLogger) },
    logger: baileysLogger,
    printQRInTerminal: false,
    browser: ['LeadGen', 'Chrome', '120.0'],
    syncFullHistory: false,
    markOnlineOnConnect: false,
    connectTimeoutMs: 30000,
    keepAliveIntervalMs: 25000,
    getMessage: async () => ({ conversation: '' }),
  });
  a.sock = sock;
  a.registered = !!state.creds.registered;
  const live = () => gen === a.gen;

  sock.ev.on('creds.update', () => { if (live()) Promise.resolve(saveCreds()).catch((e) => log('error', 'save_creds_failed', { detail: String(e?.message || e) })); });

  sock.ev.on('connection.update', (u) => {
    if (!live()) return;
    if (u.qr) {
      a.sawQr = true;
      if (a.state !== 'pairing') { a.qr = u.qr; setState(a, 'qr', 'Scan this QR code with WhatsApp on your phone.'); a.qr = u.qr; }
      if (a.pendingPair) flushPairRequest(a);
    }
    if (u.connection === 'connecting' && a.state !== 'qr' && a.state !== 'pairing') {
      setState(a, 'connecting', 'Connecting to WhatsApp...');
    }
    if (u.connection === 'open') {
      a.attempts = 0;
      a.sawQr = false;
      a.registered = true;
      const me = sock.user || {};
      a.phone = digitsOf(me.id);
      a.name = me.name || me.verifiedName || '';
      setState(a, 'connected', 'WhatsApp is connected.');
      log('info', 'connected', { account: a.id, phone: redactId(a.phone) });
    }
    if (u.connection === 'close') onClose(a, gen, u.lastDisconnect?.error);
  });

  sock.ev.on('messages.update', (updates) => {
    if (!live()) return;
    for (const { key, update } of updates || []) {
      if (!key?.id || !key.fromMe || update?.status === undefined) continue;
      const prev = a.receipts.get(key.id) || { status: 'unknown' };
      const st = statusName(update.status);
      const rec = { ...prev, status: betterStatus(prev.status, st), ts: Date.now() };
      if (st === 'error') rec.error = mapAckError(update.messageStubParameters);
      a.receipts.set(key.id, rec);
    }
  });

  sock.ev.on('messages.upsert', ({ messages, type }) => {
    if (!live() || type !== 'notify') return;
    for (const m of messages || []) {
      const k = m.key || {};
      if (k.fromMe || !k.remoteJid) continue;
      if (/@(g\.us|broadcast|newsletter)$/.test(k.remoteJid)) continue;
      const pn = k.remoteJidAlt || k.senderPn || (k.remoteJid.endsWith('@s.whatsapp.net') ? k.remoteJid : '');
      a.inbox.push({
        id: k.id, from: digitsOf(pn || k.remoteJid), lidOnly: !pn, ts: Number(m.messageTimestamp || 0) * 1000 || Date.now(),
        text: extractText(m.message),
      });
    }
  });
}

function onClose(a, gen, err) {
  if (gen !== a.gen) return;
  const code = err?.output?.statusCode ?? err?.data?.statusCode;
  const inQrPhase = a.state === 'qr' || a.state === 'pairing';
  const d = decideReconnect(code, { attempts: a.attempts, inQrPhase });
  log('info', 'closed', { account: a.id, statusCode: code ?? 'none', action: d.action });
  closeSocket(a);
  rejectPairWaiters(a, 'connection closed');
  if (d.action === 'logged_out') {
    a.wantConnected = false;
    wipeAuth(a);
    setState(a, 'logged_out', d.detail);
    return;
  }
  if (d.action === 'version_rejected') {
    if (a.versionAuto && !a.fetchVersion) {          // the user opted in to the automatic GitHub fallback
      a.fetchVersion = true;
      a.wantConnected = true;
      setState(a, 'connecting', 'WhatsApp rejected the built-in version - looking up the current one once...');
      a.timer = setTimeout(() => { a.timer = null; startSocket(a).catch((e) => onStartFailure(a, e)); }, 500);
      return;
    }
    a.wantConnected = false;
    a.versionOutdated = true;
    setState(a, 'error', d.detail);
    return;
  }
  if (d.action === 'error') {
    a.wantConnected = false;
    setState(a, 'error', d.detail);
    return;
  }
  if (d.bumpAttempts) a.attempts++;
  if (!inQrPhase) setState(a, 'connecting', d.detail);
  a.timer = setTimeout(() => {
    a.timer = null;
    if (!a.wantConnected) return;
    startSocket(a).catch((e) => onStartFailure(a, e));
  }, d.delayMs);
}

function onStartFailure(a, e) {
  log('error', 'start_failed', { account: a.id, detail: String(e?.message || e) });
  a.attempts++;
  if (!a.wantConnected) return;
  setState(a, 'connecting', 'Could not reach WhatsApp - retrying...');
  const delay = decideReconnect(undefined, { attempts: a.attempts }).delayMs;
  a.timer = setTimeout(() => { a.timer = null; startSocket(a).catch((x) => onStartFailure(a, x)); }, delay);
}

function wipeAuth(a) {
  if (!a.authDir) return;
  try {
    for (const f of readdirSync(a.authDir)) rmSync(path.join(a.authDir, f), { recursive: true, force: true });
  } catch { /* dir may not exist */ }
}

// ---------------------------------------------------------------- pairing by phone number
function rejectPairWaiters(a, msg) {
  const w = a.pairWaiters.splice(0);
  for (const { reject } of w) reject(new Error(msg));
  a.pendingPair = null;
}

async function flushPairRequest(a) {
  const phone = a.pendingPair;
  if (!phone || !a.sock) return;
  a.pendingPair = null;
  try {
    const raw = await withTimeout(a.sock.requestPairingCode(phone), 20000, 'pairing code');
    const code = String(raw).replace(/(.{4})(?=.)/, '$1-');
    a.pairCode = code;
    setState(a, 'pairing', 'Enter the code in WhatsApp > Settings > Linked devices > Link with phone number.');
    a.pairCode = code;
    for (const { resolve } of a.pairWaiters.splice(0)) resolve(code);
  } catch (e) {
    rejectPairWaiters(a, String(e?.message || e));
  }
}

function requestPairCode(a, phone) {
  const digits = String(phone || '').replace(/\D/g, '');
  if (digits.length < 7 || digits.length > 15) throw httpError(400, 'bad_phone', 'Enter the phone number with country code.');
  if (a.registered) throw httpError(409, 'already_linked', 'This account is already linked.');
  if (!a.sock) throw httpError(409, 'not_started', 'Start the connection first.');
  return new Promise((resolve, reject) => {
    a.pairWaiters.push({ resolve, reject });
    a.pendingPair = digits;
    if (a.state === 'qr' || a.sawQr) flushPairRequest(a);       // transport is live: request now, else on next qr event
    setTimeout(() => reject(new Error('pairing code timed out')), 30000);
  });
}

// ---------------------------------------------------------------- operations
function httpError(status, code, message) {
  const e = new Error(message || code);
  e.status = status;
  e.code = code;
  return e;
}

async function opConnect(id, body) {
  const a = getAccount(id);
  const authDir = String(body?.authDir || a.authDir || '');
  if (!authDir) throw httpError(400, 'no_auth_dir', 'authDir is required');
  if (a.sock && a.authDir === authDir && a.wantConnected) return statusOf(a);
  a.authDir = checkAuthDir(authDir);
  a.attempts = 0;
  a.sawQr = false;
  a.versionOutdated = false;
  a.fetchVersion = body?.fetchVersion === true;          // explicit, user-approved GitHub lookup for this connect
  a.versionAuto = body?.versionFallback === 'auto';      // user opted in to the automatic fallback
  setState(a, 'starting', 'Starting...');
  startSocket(a).catch((e) => onStartFailure(a, e));
  return statusOf(a);
}

async function opDisconnect(id) {
  const a = getAccount(id);
  a.wantConnected = false;
  rejectPairWaiters(a, 'disconnected');
  closeSocket(a);
  setState(a, 'logged_out', 'Disconnected.');
  return statusOf(a);
}

async function opLogout(id, body) {
  const a = getAccount(id);
  if (body?.authDir && !a.authDir) a.authDir = checkAuthDir(body.authDir);
  const sock = a.sock;
  a.wantConnected = false;
  rejectPairWaiters(a, 'logged out');
  if (sock && a.state === 'connected') {
    try { await withTimeout(sock.logout(), 8000, 'logout'); } catch (e) { log('warn', 'logout_failed', { detail: String(e?.message || e) }); }
  }
  closeSocket(a);
  wipeAuth(a);
  a.phone = '';
  a.name = '';
  a.registered = false;
  setState(a, 'logged_out', 'Logged out. You can also remove this device under Linked devices on your phone.');
  return statusOf(a);
}

function requireConnected(a) {
  if (!a.sock || a.state !== 'connected') throw httpError(409, 'not_connected', 'WhatsApp is not connected.');
}

async function opCheck(id, body) {
  const a = getAccount(id);
  requireConnected(a);
  const nums = (Array.isArray(body?.numbers) ? body.numbers : []).slice(0, MAX_CHECK_BATCH);
  const wanted = nums.map((n) => ({ number: String(n), digits: String(n).replace(/\D/g, '') }));
  const valid = wanted.filter((w) => w.digits.length >= 7 && w.digits.length <= 15);
  let found = [];
  if (valid.length) {
    found = (await withTimeout(a.sock.onWhatsApp(...valid.map((w) => `${w.digits}@s.whatsapp.net`)), 20000, 'check')) || [];
  }
  const byDigits = new Map(found.filter((f) => f.exists).map((f) => [digitsOf(f.jid), f.jid]));
  const results = wanted.map((w) => {
    let jid = byDigits.get(w.digits);
    if (!jid && valid.length === 1 && byDigits.size === 1 && valid[0] === w) jid = [...byDigits.values()][0];
    if (jid) a.jidCache.set(w.digits, jid);
    return { number: w.number, exists: !!jid, jid: jid || null };
  });
  return { results };
}

async function opSend(id, body) {
  const a = getAccount(id);
  const text = String(body?.text ?? '');
  if (!text.trim()) throw httpError(400, 'empty_message', 'Message is empty.');
  const digits = digitsOf(body?.to);
  const jid = a.jidCache.get(digits) || normalizeJid(body?.to);
  if (!jid) throw httpError(400, 'bad_number', 'That is not a valid phone number.');
  const typingMs = Math.max(0, Math.min(MAX_TYPING_MS, Number(body?.typingMs) || 0));
  return a.enqueue(async () => {
    requireConnected(a);
    const sock = a.sock;
    const t0 = Date.now();
    try {
      if (typingMs > 0) {
        try { await sock.sendPresenceUpdate('composing', jid); } catch { /* presence is cosmetic */ }
        await sleep(typingMs);
        try { await sock.sendPresenceUpdate('paused', jid); } catch { /* */ }
      }
      const sent = await withTimeout(sock.sendMessage(jid, { text }), SEND_TIMEOUT_MS, 'send');
      const messageId = sent?.key?.id || '';
      if (!messageId) throw new Error('no message id returned');
      if (!a.receipts.has(messageId)) a.receipts.set(messageId, { status: 'pending', ts: Date.now() });
      // brief window for an immediate negative ack (e.g. account restricted) before we call it sent
      const until = Date.now() + ACK_WAIT_MS;
      let rec = a.receipts.get(messageId);
      while (Date.now() < until && rec && rec.status === 'pending') { await sleep(75); rec = a.receipts.get(messageId); }
      if (rec?.status === 'error') {
        log('warn', 'send_nacked', { account: id, to: redactId(jid), reason: rec.error });
        return { ok: false, messageId, error: rec.error || 'send_failed', ack: 'error' };
      }
      a.lastSendAt = Date.now();
      const ack = rec && rec.status !== 'pending' ? rec.status : 'sent';
      log('info', 'sent', { account: id, to: redactId(jid), ms: Date.now() - t0, ack });
      return { ok: true, messageId, ack, ms: Date.now() - t0 };
    } catch (e) {
      const code = e?.status ? e.code : mapSendError(e);
      log('warn', 'send_failed', { account: id, to: redactId(jid), reason: code, detail: String(e?.message || e) });
      if (e?.status) throw e;
      return { ok: false, error: code, ack: 'error' };
    }
  });
}

function opReceipt(id, messageId) {
  const a = getAccount(id);
  const r = a.receipts.get(messageId);
  return r ? { messageId, status: r.status, error: r.error || null, ts: r.ts } : { messageId, status: 'unknown', error: null };
}

function opInbox(id, since) {
  const a = getAccount(id);
  const items = a.inbox.since(Number(since) || 0);
  return { items, next: a.inbox.seq };
}

// ---------------------------------------------------------------- HTTP
function authorized(req) {
  if (!TOKEN) return false;
  const h = String(req.headers.authorization || '');
  const given = Buffer.from(h.startsWith('Bearer ') ? h.slice(7) : '');
  const want = Buffer.from(TOKEN);
  return given.length === want.length && timingSafeEqual(given, want);
}

async function readJson(req) {
  const chunks = [];
  let n = 0;
  for await (const c of req) {
    n += c.length;
    if (n > 1_000_000) throw httpError(413, 'too_large', 'Request too large.');
    chunks.push(c);
  }
  if (!n) return {};
  try { return JSON.parse(Buffer.concat(chunks).toString('utf8')); } catch { throw httpError(400, 'bad_json', 'Invalid JSON.'); }
}

function reply(res, status, obj) {
  const data = JSON.stringify(obj);
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8', 'Content-Length': Buffer.byteLength(data) });
  res.end(data);
}

async function route(req, res) {
  const url = new URL(req.url, 'http://127.0.0.1');
  const host = String(req.headers.host || '');
  if (!/^(127\.0\.0\.1|localhost)(:\d+)?$/.test(host)) return reply(res, 403, { ok: false, error: 'bad_host' });
  if (!authorized(req)) return reply(res, 401, { ok: false, error: 'unauthorized' });
  const p = url.pathname.replace(/\/+$/, '');
  const m = req.method;

  if (m === 'GET' && p === '/health') {
    return reply(res, 200, { ok: true, uptimeMs: Date.now() - STARTED_AT, accounts: accounts.size,
      pid: process.pid, node: process.version, rss: process.memoryUsage().rss });
  }
  if (m === 'GET' && p === '/accounts') return reply(res, 200, { ok: true, accounts: [...accounts.values()].map(statusOf) });

  const mm = p.match(/^\/accounts\/([A-Za-z0-9_-]{1,64})\/([a-z-]+)(?:\/([A-Za-z0-9_.-]+))?$/);
  if (!mm) return reply(res, 404, { ok: false, error: 'not_found' });
  const [, id, action, arg] = mm;
  if (m === 'GET') {
    if (action === 'status') return reply(res, 200, { ok: true, ...statusOf(getAccount(id)) });
    if (action === 'receipt' && arg) return reply(res, 200, { ok: true, ...opReceipt(id, arg) });
    if (action === 'inbox') return reply(res, 200, { ok: true, ...opInbox(id, url.searchParams.get('since')) });
    return reply(res, 404, { ok: false, error: 'not_found' });
  }
  if (m !== 'POST') return reply(res, 405, { ok: false, error: 'method_not_allowed' });
  const body = await readJson(req);
  switch (action) {
    case 'connect': return reply(res, 200, { ok: true, ...(await opConnect(id, body)) });
    case 'disconnect': return reply(res, 200, { ok: true, ...(await opDisconnect(id)) });
    case 'logout': return reply(res, 200, { ok: true, ...(await opLogout(id, body)) });
    case 'check': return reply(res, 200, { ok: true, ...(await opCheck(id, body)) });
    case 'send': {
      const r = await opSend(id, body);
      return reply(res, 200, r);
    }
    case 'pair-code': {
      const a = getAccount(id);
      const code = await requestPairCode(a, body?.phone);
      return reply(res, 200, { ok: true, code });
    }
    default: return reply(res, 404, { ok: false, error: 'not_found' });
  }
}

const server = http.createServer((req, res) => {
  route(req, res).catch((e) => {
    const status = e?.status || 500;
    if (!e?.status) log('error', 'request_failed', { detail: String(e?.message || e) });
    if (!res.headersSent) reply(res, status, { ok: false, error: e?.code || (status === 500 ? 'internal' : 'error'), message: String(e?.message || e) });
  });
});
server.requestTimeout = 120000;
server.headersTimeout = 10000;
server.keepAliveTimeout = 5000;

// ---------------------------------------------------------------- lifecycle
let shuttingDown = false;
function shutdown(reason) {
  if (shuttingDown) return;
  shuttingDown = true;
  log('info', 'shutdown', { reason });
  for (const a of accounts.values()) { a.wantConnected = false; try { closeSocket(a); } catch { /* */ } }
  try { server.close(); } catch { /* */ }
  setTimeout(() => process.exit(0), 300).unref?.();
  process.exit(0);
}
process.on('SIGTERM', () => shutdown('SIGTERM'));
process.on('SIGINT', () => shutdown('SIGINT'));
process.on('SIGBREAK', () => shutdown('SIGBREAK'));
process.stdin.on('end', () => shutdown('stdin closed'));
process.stdin.on('close', () => shutdown('stdin closed'));
process.stdin.on('error', () => shutdown('stdin error'));
process.stdin.resume();
process.on('uncaughtException', (e) => log('error', 'uncaught', { detail: String(e?.stack || e).slice(0, 500) }));
process.on('unhandledRejection', (e) => log('error', 'unhandled', { detail: String(e?.message || e).slice(0, 300) }));

if (!TOKEN) {
  process.stdout.write(JSON.stringify({ event: 'fatal', error: 'LEADGEN_WA_TOKEN missing' }) + '\n');
  process.exit(2);
}
server.listen(0, '127.0.0.1', () => {
  process.stdout.write(JSON.stringify({ event: 'listening', port: server.address().port, pid: process.pid }) + '\n');
  log('info', 'listening', { port: server.address().port });
});
