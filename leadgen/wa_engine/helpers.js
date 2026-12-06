// Pure helpers for the LeadGen WhatsApp engine (no I/O; unit-tested with `node --test`).

/** '+91 98765-43210' -> '919876543210@s.whatsapp.net'. Passes through existing JIDs (device suffix stripped). */
export function normalizeJid(input) {
  const raw = String(input ?? '').trim();
  if (!raw) return null;
  if (raw.includes('@')) {
    const [user, domain] = raw.split('@', 2);
    const bare = user.split(':', 1)[0];
    if (!bare || !domain) return null;
    return `${bare}@${domain === 'c.us' ? 's.whatsapp.net' : domain}`;
  }
  const digits = raw.replace(/\D/g, '');
  if (digits.length < 7 || digits.length > 15) return null;
  return `${digits}@s.whatsapp.net`;
}

export function digitsOf(jidOrNumber) {
  return String(jidOrNumber ?? '').split('@')[0].split(':')[0].replace(/\D/g, '');
}

// Baileys DisconnectReason codes we care about
export const CODE = {
  loggedOut: 401, forbidden: 403, timedOut: 408, badSession: 500, connectionClosed: 428,
  connectionReplaced: 440, multideviceMismatch: 411, restartRequired: 515, unavailable: 503,
  versionRejected: 405,   // WhatsApp refuses the client version we present (our pinned version went stale)
};

/**
 * What to do when a socket closes.
 * @returns {{action:'reconnect'|'logged_out'|'error', delayMs:number, detail:string, bumpAttempts:boolean}}
 */
export function decideReconnect(code, { attempts = 0, inQrPhase = false } = {}) {
  if (code === CODE.loggedOut) {
    return { action: 'logged_out', delayMs: 0, bumpAttempts: false,
      detail: 'This device was logged out of WhatsApp. Link it again with a new QR code.' };
  }
  if (code === CODE.restartRequired) { // normal right after pairing
    return { action: 'reconnect', delayMs: 500, bumpAttempts: false, detail: 'Restarting the connection...' };
  }
  if (code === CODE.connectionReplaced) {
    return { action: 'error', delayMs: 0, bumpAttempts: false,
      detail: 'WhatsApp was opened for this login somewhere else, so this connection was replaced.' };
  }
  if (code === CODE.forbidden) {
    return { action: 'error', delayMs: 0, bumpAttempts: false,
      detail: 'WhatsApp refused this connection (the number may be restricted or banned).' };
  }
  if (code === CODE.versionRejected) {
    return { action: 'version_rejected', delayMs: 0, bumpAttempts: false,
      detail: "WhatsApp did not accept the WhatsApp Web version number built into LeadOutreach. Allow a one-time "
        + "lookup of the current number from WhatsApp's own site (web.whatsapp.com) to retry." };
  }
  if (code === CODE.multideviceMismatch) {
    return { action: 'error', delayMs: 0, bumpAttempts: false,
      detail: 'WhatsApp needs this device to be linked again.' };
  }
  if (inQrPhase) { // QR expired unscanned: just show a fresh one
    return { action: 'reconnect', delayMs: 1000, bumpAttempts: false, detail: 'Refreshing the QR code...' };
  }
  const base = Math.min(30000, 1000 * 2 ** Math.min(attempts, 5));
  return { action: 'reconnect', delayMs: base, bumpAttempts: true, detail: 'Connection lost - reconnecting...' };
}

/** '***1234' for anything phone/JID-like. Never returns more than the last 4 digits. */
export function redactId(value) {
  const raw = String(value ?? '').trim();
  if (!raw) return '';
  const digits = raw.split('@')[0].split(':')[0].replace(/\D/g, '');
  return digits ? `***${digits.slice(-4)}` : '***';
}

const SECRET_KEYS = /^(text|body|message|msg|qr|token|code|pairingcode|caption|authorization|content)$/i;

/** Any run of >= 7 digits becomes '***last4' (phone numbers, ids, JIDs). */
export function maskDigits(s) {
  return String(s).replace(/\d{7,}/g, (m) => `***${m.slice(-4)}`);
}

/** Copy of a log-fields object that is safe to write: secrets dropped, long digit runs masked. */
export function scrubFields(fields) {
  const out = {};
  for (const [k, v] of Object.entries(fields || {})) {
    if (SECRET_KEYS.test(k)) { out[k] = '[redacted]'; continue; }
    if (typeof v === 'string') out[k] = maskDigits(v);
    else if (v && typeof v === 'object' && !Array.isArray(v)) out[k] = scrubFields(v);
    else out[k] = v;
  }
  return out;
}

export function redactLine(line) {
  return maskDigits(line);
}

/** Map with a max size that drops the oldest entries. */
export class RingMap {
  constructor(max = 2000) { this.max = max; this.m = new Map(); }
  set(k, v) {
    if (this.m.has(k)) this.m.delete(k);
    this.m.set(k, v);
    while (this.m.size > this.max) this.m.delete(this.m.keys().next().value);
  }
  get(k) { return this.m.get(k); }
  has(k) { return this.m.has(k); }
  get size() { return this.m.size; }
}

/** Append-only ring of items with monotonically increasing seq numbers. */
export class SeqRing {
  constructor(max = 500) { this.max = max; this.items = []; this.seq = 0; }
  push(item) {
    const it = { ...item, seq: ++this.seq };
    this.items.push(it);
    if (this.items.length > this.max) this.items.splice(0, this.items.length - this.max);
    return it;
  }
  since(seq = 0) { return this.items.filter((i) => i.seq > seq); }
}

// proto.WebMessageInfo.Status
export function statusName(n) {
  switch (n) {
    case 0: return 'error';
    case 1: return 'pending';
    case 2: return 'sent';
    case 3: return 'delivered';
    case 4: return 'read';
    case 5: return 'read';
    default: return 'unknown';
  }
}
const RANK = { unknown: 0, pending: 1, sent: 2, delivered: 3, read: 4, error: 9 };
export function betterStatus(prev, next) {
  if (next === 'error') return 'error';
  return (RANK[next] ?? 0) > (RANK[prev] ?? 0) ? next : prev;
}

export function extractText(message, max = 300) {
  if (!message) return '';
  const m = message.ephemeralMessage?.message || message.viewOnceMessage?.message || message;
  const t = m.conversation || m.extendedTextMessage?.text || m.imageMessage?.caption
    || m.videoMessage?.caption || m.buttonsResponseMessage?.selectedDisplayText
    || m.listResponseMessage?.title || '';
  return String(t).slice(0, max);
}

/** Translate a send failure into a stable machine code the Python side maps to plain language. */
export function mapSendError(err) {
  const msg = String(err?.message || err || '');
  const status = err?.output?.statusCode ?? err?.data;
  if (/timed out|timeout/i.test(msg)) return 'timeout';
  if (/not connected|connection closed|stream errored/i.test(msg)) return 'not_connected';
  if (/463|restrict|reachout|timelock|rate.?limit|429|too many/i.test(msg) || status === 429) return 'rate_limited';
  if (/logged out|401/i.test(msg)) return 'logged_out';
  return 'send_failed';
}

/** ack error codes carried by messages.update stub parameters -> our error codes */
export function mapAckError(params) {
  const p = (params || []).map(String).join(' ');
  if (/463|reachout|restrict|timelock|479/i.test(p)) return 'rate_limited';
  return 'send_failed';
}

export function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

export function withTimeout(promise, ms, label = 'operation') {
  let t;
  const timeout = new Promise((_, rej) => { t = setTimeout(() => rej(new Error(`${label} timed out`)), ms); });
  return Promise.race([promise, timeout]).finally(() => clearTimeout(t));
}

/** Serialises async tasks: one at a time, in order. A failed task never blocks the next. */
export function createSerialQueue() {
  let tail = Promise.resolve();
  return function enqueue(fn) {
    const task = tail.then(() => fn(), () => fn());
    tail = task.catch(() => {});
    return task;
  };
}

/** The current WhatsApp Web version, read from the text of web.whatsapp.com/sw.js (its `client_revision`).
 *  Returns [2, 3000, revision] or null when the page has no plausible revision. */
export function parseClientRevision(text) {
  const m = /client_revision\\?"?\s*[:=]\s*(\d{7,12})/.exec(String(text ?? ''));
  if (!m) return null;
  const rev = parseInt(m[1], 10);
  return Number.isSafeInteger(rev) && rev > 1000000000 ? [2, 3000, rev] : null;
}
