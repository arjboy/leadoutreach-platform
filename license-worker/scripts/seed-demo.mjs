// Fills the LOCAL D1 database with fake demo data (for screenshots / trying the dashboard).
//   node scripts/seed-demo.mjs         (needs `wrangler d1 migrations apply leadgen-license --local` first)
// Never point this at a remote database: it only ever passes --local.
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { randomBytes } from "node:crypto";

let seed = 42;
const rnd = () => ((seed = (seed * 1664525 + 1013904223) % 4294967296) / 4294967296);
const pick = (a) => a[Math.floor(rnd() * a.length)];
const hex = (n) => randomBytes(n).toString("hex");
const q = (v) => (v === null || v === undefined ? "NULL" : typeof v === "number" ? String(v) : "'" + String(v).replace(/'/g, "''") + "'");
const DAY = 86400;
const now = Math.floor(Date.now() / 1000);
const day = (ts) => new Date(ts * 1000).toISOString().slice(0, 10);

const names = ["Priya Sharma", "Marco Rossi", "Elena Petrova", "Jonas Weber", "Amira Khan", "Luis Ortega", "Chen Wei", "Sara Lindqvist", "Tom Becker", "Nadia Haddad", "Kofi Mensah", "Ines Duarte", "Owen Clarke", "Yuki Tanaka", "Grace Okafor"];
const countries = ["US", "IN", "DE", "GB", "BR", "AE", "ES", "NG", "FR", "CA"];
const versions = ["1.3.0", "1.3.0", "1.3.0", "1.2.4", "1.2.4", "1.1.0", "1.0.2"];
const oses = ["Windows 11", "Windows 11", "Windows 10"];
const sql = ["DELETE FROM usage_daily;", "DELETE FROM usage_reports;", "DELETE FROM activation_log;", "DELETE FROM devices;", "DELETE FROM licenses;", "DELETE FROM announcements;", "DELETE FROM releases;", "DELETE FROM admin_audit;", "DELETE FROM email_log;"];

const plans = ["year", "year", "year", "week", "lifetime", "week", "year", "lifetime"];
let devId = 0;
for (let i = 0; i < 46; i++) {
  const id = "lic_" + hex(6);
  const plan = plans[i % plans.length];
  const roll = rnd();
  let status = "active";
  if (i >= 36) status = "unused";
  else if (roll < 0.08) status = "revoked";
  else if (plan === "week" && roll > 0.55) status = "expired";
  const created = now - Math.floor((10 + rnd() * 80) * DAY);
  const activated = status === "unused" ? null : created + Math.floor(rnd() * 5 * DAY);
  const term = plan === "week" ? 7 * DAY : plan === "year" ? 365 * DAY : null;
  let expires = activated && term ? activated + term : null;
  if (status === "expired" && activated) expires = Math.min(expires, now - Math.floor(rnd() * 20 * DAY));
  if (status === "expired" && activated && expires <= activated) expires = activated + 7 * DAY;
  const cust = i % 3 === 2 ? null : pick(names);
  const email = cust ? cust.toLowerCase().replace(/[^a-z]+/g, ".") + "@example.com" : null;
  const optIn = rnd() > 0.3;
  const lastSeen = activated ? now - Math.floor(rnd() * (status === "expired" ? 30 : 3) * DAY) : null;
  const ver = pick(versions), cc = pick(countries), os = pick(oses);
  const leads = optIn && activated ? Math.floor(rnd() * 4000) : null;
  const usage = optIn && activated ? JSON.stringify({ launches_since_last: 3, active_days_30: Math.floor(rnd() * 25) + 3, leads_total: leads, leads_added_since_last: 40, messages_sent_since_last: 25, messages_failed_since_last: 1, projects_count: Math.floor(rnd() * 8) + 1, whatsapp_accounts: 1 + Math.floor(rnd() * 2), email_accounts: Math.floor(rnd() * 2), os, app_version: ver }) : null;
  const machine = activated ? hex(32) : null;
  const redeem = status === "unused" && i % 2 === 0 ? now + Math.floor((3 + rnd() * 20) * DAY) : null;
  sql.push(`INSERT INTO licenses (id,key_hash,key_hint,plan,status,redeem_by,created_at,activated_at,expires_at,machine_hash,machine_parts_json,activation_count,last_seen_at,last_country,app_version,os,stats_opt_in,usage_json,customer_name,customer_email,notes,batch_id,emailed_at,emailed_to) VALUES (${[
    q(id), q(hex(32)), q(hex(2).toUpperCase().replace(/[^0-9A-Z]/g, "0").slice(0, 4)), q(plan), q(status), q(redeem), q(created), q(activated), q(expires), q(machine), q(machine ? JSON.stringify({ guid: hex(32), cpu: hex(32) }) : null), activated ? 1 + Math.floor(rnd() * 3) : 0,
    q(lastSeen), q(activated ? cc : null), q(activated ? ver : null), q(activated ? os : null), optIn && activated ? 1 : 0, q(usage), q(cust), q(email), q(i % 5 === 0 ? "Launch giveaway" : null), q("batch_" + (i < 20 ? "a1b2c3d4e5f6" : "f6e5d4c3b2a1")), q(cust && activated ? created + 600 : null), q(cust && activated ? email : null)].join(",")});`);
  if (activated) {
    devId++;
    sql.push(`INSERT INTO devices (id,license_id,machine_hash,parts_json,first_seen,last_seen,country,app_version,os,released_at) VALUES (${[devId, q(id), q(machine), q("{}"), activated, lastSeen, q(cc), q(ver), q(os), "NULL"].join(",")});`);
    sql.push(`INSERT INTO activation_log (license_id,ts,event,machine_hash,ip_hash,country,app_version,result) VALUES (${[q(id), activated, q("activate"), q(machine), q(hex(8)), q(cc), q(ver), q("ok")].join(",")});`);
    // usage days
    const heavy = rnd() > 0.8 ? 4 : 1;
    for (let d = 0; d < 60; d++) {
      const ts = now - d * DAY;
      if (ts < activated || ts > (expires ?? now + DAY) || (lastSeen && ts > lastSeen + DAY)) continue;
      if (rnd() > 0.55) continue;
      const added = optIn ? Math.floor(rnd() * 60 * heavy) : 0;
      const sent = optIn ? Math.floor(rnd() * 40 * heavy) : 0;
      sql.push(`INSERT OR IGNORE INTO usage_daily (day,device_id,license_id,heartbeats,launches,leads_added,messages_sent,messages_failed,leads_total,opted_in) VALUES (${[q(day(ts)), devId, q(id), 2 + Math.floor(rnd() * 3), optIn ? 1 + Math.floor(rnd() * 4) : 0, added, sent, optIn ? Math.floor(sent * 0.05) : 0, leads ?? 0, optIn ? 1 : 0].join(",")});`);
    }
  }
}
const t = (d) => now - d * DAY;
sql.push(`INSERT INTO announcements (id,title,body,level,url,starts_at,expires_at,min_version,max_version,plan,enabled,created_at,updated_at) VALUES ('a_${hex(6)}','LeadGen 1.3 is here','Faster lead import, a new scheduler and many fixes. Update from the download page when convenient.','info','https://example.com/download',${t(2)},NULL,NULL,'1.2.9',NULL,1,${t(2)},${t(2)});`);
sql.push(`INSERT INTO announcements (id,title,body,level,url,starts_at,expires_at,min_version,max_version,plan,enabled,created_at,updated_at) VALUES ('a_${hex(6)}','WhatsApp maintenance window','Sending may pause briefly on Saturday 02:00-03:00 UTC while we update the engine.','warning',NULL,${t(-1)},${t(-3)},NULL,NULL,NULL,1,${t(1)},${t(1)});`);
sql.push(`INSERT INTO announcements (id,title,body,level,url,starts_at,expires_at,min_version,max_version,plan,enabled,created_at,updated_at) VALUES ('a_${hex(6)}','Security update required','Versions before 1.1.0 must be updated to keep receiving license checks.','critical','https://example.com/security',${t(20)},${t(6)},NULL,'1.0.9',NULL,1,${t(20)},${t(20)});`);
sql.push(`INSERT INTO releases (latest_version,min_supported,download_url,notes,mandatory,created_at) VALUES ('1.2.4','1.0.0','https://example.com/download','Bug fixes.',0,${t(30)});`);
sql.push(`INSERT INTO releases (latest_version,min_supported,download_url,notes,mandatory,created_at) VALUES ('1.3.0','1.1.0','https://example.com/download','Faster imports, scheduler improvements, WhatsApp reconnect fixes.',0,${t(2)});`);
for (const [a, tg, d] of [["generate_keys", "batch_a1b2c3d4e5f6", '{"count":20,"plan":"year"}'], ["generate_keys", "batch_f6e5d4c3b2a1", '{"count":26,"plan":"week"}'], ["revoke", "lic_demo", '{"was":"active"}'], ["reset_device", "lic_demo2", '{"was_status":"active"}'], ["release_update", "1.3.0", '{"mandatory":false}'], ["auth_failed", null, null]])
  sql.push(`INSERT INTO admin_audit (ts,actor,action,target,detail_json,ip_hash) VALUES (${now - Math.floor(rnd() * 20 * DAY)},'admin',${q(a)},${q(tg)},${q(d)},${q(hex(8))});`);
sql.push(`INSERT INTO email_log (ts,license_id,to_email,mode,status,error,subject) VALUES (${now - 3600},'lic_demo','priya@example.com','template','prepared',NULL,'Your LeadGen license key');`);

mkdirSync(".e2e-tmp", { recursive: true });
writeFileSync(".e2e-tmp/seed.sql", sql.join("\n") + "\n");
execFileSync(process.platform === "win32" ? "npx.cmd" : "npx", ["wrangler", "d1", "execute", "leadgen-license", "--local", "--file=.e2e-tmp/seed.sql"], { stdio: "inherit", shell: process.platform === "win32" });
console.log("Demo data loaded into the LOCAL database.");
