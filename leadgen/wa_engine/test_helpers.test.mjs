import test from 'node:test';
import assert from 'node:assert/strict';
import { normalizeJid, decideReconnect, redactId, scrubFields, maskDigits, RingMap, SeqRing, statusName,
  betterStatus, extractText, mapSendError, createSerialQueue, CODE, parseClientRevision } from './helpers.js';

test('jid normalization', () => {
  assert.equal(normalizeJid('919876543210'), '919876543210@s.whatsapp.net');
  assert.equal(normalizeJid('+91 98765-43210'), '919876543210@s.whatsapp.net');
  assert.equal(normalizeJid('919876543210:12@s.whatsapp.net'), '919876543210@s.whatsapp.net');
  assert.equal(normalizeJid('919876543210@c.us'), '919876543210@s.whatsapp.net');
  assert.equal(normalizeJid('12345'), null);
  assert.equal(normalizeJid(''), null);
  assert.equal(normalizeJid(null), null);
});

test('reconnect decision table', () => {
  assert.equal(decideReconnect(CODE.loggedOut).action, 'logged_out');
  const r515 = decideReconnect(515, { attempts: 3 });
  assert.deepEqual([r515.action, r515.delayMs, r515.bumpAttempts], ['reconnect', 500, false]);
  assert.equal(decideReconnect(440).action, 'error');
  assert.equal(decideReconnect(403).action, 'error');
  assert.equal(decideReconnect(408, { inQrPhase: true }).delayMs, 1000);
  const a0 = decideReconnect(428, { attempts: 0 });
  const a3 = decideReconnect(428, { attempts: 3 });
  const a99 = decideReconnect(undefined, { attempts: 99 });
  assert.equal(a0.delayMs, 1000);
  assert.equal(a3.delayMs, 8000);
  assert.equal(a99.delayMs, 30000);
  assert.ok(a0.bumpAttempts && a99.action === 'reconnect');
});

test('log redaction keeps at most the last 4 digits', () => {
  assert.equal(redactId('919876543210@s.whatsapp.net'), '***3210');
  assert.equal(maskDigits('sent to 919876543210 ok, 12 apples'), 'sent to ***3210 ok, 12 apples');
  const f = scrubFields({ text: 'hello there', to: '919876543210@s.whatsapp.net', qr: 'abc', n: 3,
    nested: { body: 'x', id: '9198765432100' } });
  assert.equal(f.text, '[redacted]');
  assert.equal(f.qr, '[redacted]');
  assert.equal(f.to, '***3210@s.whatsapp.net');
  assert.equal(f.n, 3);
  assert.equal(f.nested.body, '[redacted]');
  assert.ok(!JSON.stringify(f).includes('9198765432'));
});

test('ring buffers are bounded', () => {
  const r = new RingMap(3);
  for (let i = 0; i < 6; i++) r.set('k' + i, i);
  assert.equal(r.size, 3);
  assert.ok(!r.has('k0') && r.has('k5'));
  const s = new SeqRing(2);
  s.push({ a: 1 }); s.push({ a: 2 }); s.push({ a: 3 });
  assert.deepEqual(s.since(0).map((i) => i.seq), [2, 3]);
  assert.deepEqual(s.since(2).map((i) => i.a), [3]);
});

test('status mapping and never downgrading', () => {
  assert.equal(statusName(2), 'sent');
  assert.equal(statusName(3), 'delivered');
  assert.equal(statusName(4), 'read');
  assert.equal(betterStatus('delivered', 'sent'), 'delivered');
  assert.equal(betterStatus('sent', 'read'), 'read');
  assert.equal(betterStatus('read', 'error'), 'error');
});

test('text extraction and error mapping', () => {
  assert.equal(extractText({ conversation: 'hi' }), 'hi');
  assert.equal(extractText({ extendedTextMessage: { text: 'stop' } }), 'stop');
  assert.equal(extractText({ conversation: 'x'.repeat(999) }).length, 300);
  assert.equal(extractText(null), '');
  assert.equal(mapSendError(new Error('sendMessage timed out')), 'timeout');
  assert.equal(mapSendError(new Error('Connection Closed')), 'not_connected');
  assert.equal(mapSendError(new Error('reachout timelock')), 'rate_limited');
  assert.equal(mapSendError(new Error('boom')), 'send_failed');
});

test('serial queue never overlaps and survives failures', async () => {
  const q = createSerialQueue();
  let running = 0;
  let maxRunning = 0;
  const job = (fail) => q(async () => {
    running++; maxRunning = Math.max(maxRunning, running);
    await new Promise((r) => setTimeout(r, 10));
    running--;
    if (fail) throw new Error('x');
    return 'ok';
  });
  const res = await Promise.allSettled([job(false), job(true), job(false), job(false)]);
  assert.equal(maxRunning, 1);
  assert.deepEqual(res.map((r) => r.status), ['fulfilled', 'rejected', 'fulfilled', 'fulfilled']);
});

test('version rejected (405) is its own decision, never a blind retry', () => {
  const d = decideReconnect(CODE.versionRejected, { attempts: 0 });
  assert.equal(d.action, 'version_rejected');
  assert.equal(d.delayMs, 0);
  assert.match(d.detail, /one-time/);
  assert.equal(CODE.versionRejected, 405);
});

test('parseClientRevision reads the WhatsApp Web revision from sw.js text', () => {
  assert.deepEqual(parseClientRevision('x{\\"client_revision\\":1056547348,\\"y\\":1}'), [2, 3000, 1056547348]);
  assert.deepEqual(parseClientRevision('{"client_revision":1057616471}'), [2, 3000, 1057616471]);
  assert.equal(parseClientRevision('client_revision:12'), null);        // implausibly small: not a revision
  assert.equal(parseClientRevision('no revision here'), null);
  assert.equal(parseClientRevision(null), null);
});
