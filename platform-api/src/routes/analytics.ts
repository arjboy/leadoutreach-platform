import { wsIdOf, wsRouter } from "../gate";
import { json } from "../util";

const analytics = wsRouter("analytics");

// GET / -- every number is a direct query over the workspace's own data. No estimates, no placeholders.
analytics.get("/", async (c) => {
  const ws = wsIdOf(c);
  const db = c.env.DB;
  const days = Math.min(Math.max(Number(c.req.query("days")) || 30, 1), 365);
  const since = new Date(Date.now() - days * 86400000).toISOString();

  const [pipeline, sources, niches, cities, daily, totals, tasks, outreach, seqPerf] = await Promise.all([
    db.prepare(`SELECT pipeline, COUNT(*) AS count, COALESCE(SUM(deal_value), 0) AS deal_value FROM leads WHERE workspace_id = ?1 GROUP BY pipeline`).bind(ws).all(),
    db.prepare(`SELECT source, COUNT(*) AS count FROM leads WHERE workspace_id = ?1 GROUP BY source`).bind(ws).all(),
    db.prepare(`SELECT niche, COUNT(*) AS count, SUM(CASE WHEN pipeline = 'won' THEN 1 ELSE 0 END) AS won FROM leads WHERE workspace_id = ?1 AND niche != '' GROUP BY niche ORDER BY count DESC LIMIT 10`).bind(ws).all(),
    db.prepare(`SELECT city, COUNT(*) AS count, SUM(CASE WHEN pipeline = 'won' THEN 1 ELSE 0 END) AS won FROM leads WHERE workspace_id = ?1 AND city != '' GROUP BY city ORDER BY count DESC LIMIT 10`).bind(ws).all(),
    db.prepare(`SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS count FROM leads WHERE workspace_id = ?1 AND created_at >= ?2 GROUP BY day ORDER BY day`).bind(ws, since).all(),
    db.prepare(`SELECT COUNT(*) AS leads, SUM(CASE WHEN pipeline = 'won' THEN 1 ELSE 0 END) AS won, SUM(CASE WHEN pipeline = 'lost' THEN 1 ELSE 0 END) AS lost,
                COALESCE(SUM(CASE WHEN pipeline = 'won' THEN deal_value END), 0) AS won_value FROM leads WHERE workspace_id = ?1`).bind(ws).first(),
    db.prepare(`SELECT COUNT(*) AS total, SUM(CASE WHEN done = 1 THEN 1 ELSE 0 END) AS done, SUM(CASE WHEN done = 0 AND due_at IS NOT NULL AND due_at < ?2 THEN 1 ELSE 0 END) AS overdue FROM lead_tasks WHERE workspace_id = ?1`).bind(ws, new Date().toISOString()).first(),
    db.prepare(`SELECT status, COUNT(*) AS count FROM outreach_messages WHERE workspace_id = ?1 AND ts >= ?2 GROUP BY status`).bind(ws, since).all(),
    // Attribution: outcome of leads by the sequence that contacted them.
    db.prepare(`SELECT s.id AS sequence_id, s.name AS name, COUNT(DISTINCT e.lead_id) AS enrolled,
                COUNT(DISTINCT CASE WHEN l.pipeline IN ('replied','interested','qualified','meeting','proposal','won') THEN l.id END) AS engaged,
                COUNT(DISTINCT CASE WHEN l.pipeline = 'won' THEN l.id END) AS won
                FROM sequences s JOIN sequence_enrollments e ON e.sequence_id = s.id JOIN leads l ON l.id = e.lead_id
                WHERE s.workspace_id = ?1 GROUP BY s.id ORDER BY enrolled DESC`).bind(ws).all(),
  ]);

  return json({
    days,
    totals,
    pipeline: pipeline.results ?? [],
    sources: sources.results ?? [],
    top_niches: niches.results ?? [],
    top_cities: cities.results ?? [],
    leads_per_day: daily.results ?? [],
    tasks,
    outreach_by_status: outreach.results ?? [],
    attribution_by_sequence: seqPerf.results ?? [],
  });
});

export default analytics;
