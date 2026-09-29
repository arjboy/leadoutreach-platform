import { readBody, paging, wsIdOf, wsRouter, type WsApp } from "./gate";
import { json, newId } from "./util";

export type Field =
  | { name: string; kind: "string"; max: number; required?: boolean }
  | { name: string; kind: "url"; max: number; required?: boolean }
  | { name: string; kind: "enum"; values: readonly string[]; default: string }
  | { name: string; kind: "datetime"; nullable: true }
  | { name: string; kind: "int"; min: number; max: number; default: number }
  | { name: string; kind: "json"; maxBytes: number; default: string }
  | { name: string; kind: "ref"; table: string; nullable: true }; // id must belong to the same workspace

export interface CrudOptions {
  table: string;
  fields: Field[];
  feature?: string;
  /** Extra validation over the merged values; return an error string or null. */
  validate?: (values: Record<string, unknown>) => string | null;
  /** Called after a successful create/update. */
  after?: (c: import("./gate").WsCtx, row: Record<string, unknown>, op: "create" | "update") => Promise<void>;
  /** Extra query filters allowed on the list endpoint (must be field names). */
  filters?: string[];
}

export function crudRouter(opts: CrudOptions): WsApp {
  const r = wsRouter(opts.feature);
  const { table, fields } = opts;

  async function coerce(
    c: import("./gate").WsCtx,
    body: Record<string, unknown>,
    current: Record<string, unknown> | null,
  ): Promise<{ values: Record<string, unknown> } | { error: string }> {
    const values: Record<string, unknown> = {};
    for (const f of fields) {
      const present = f.name in body;
      const cur = current ? current[f.name] : undefined;
      if (!present) {
        if (current) values[f.name] = cur;
        else if (f.kind === "string" || f.kind === "url") {
          if (f.required) return { error: `${f.name} is required` };
          values[f.name] = "";
        } else if (f.kind === "enum" || f.kind === "int" || f.kind === "json") values[f.name] = f.default;
        else values[f.name] = null;
        continue;
      }
      const v = body[f.name];
      switch (f.kind) {
        case "string": {
          if (typeof v !== "string") return { error: `${f.name} must be a string` };
          const t = v.trim();
          if (f.required && !t) return { error: `${f.name} is required` };
          if (t.length > f.max) return { error: `${f.name} must be ${f.max} characters or fewer` };
          values[f.name] = t;
          break;
        }
        case "url": {
          if (typeof v !== "string") return { error: `${f.name} must be a string` };
          const t = v.trim();
          if (f.required && !t) return { error: `${f.name} is required` };
          if (t) {
            try {
              const u = new URL(t);
              if (u.protocol !== "https:" && u.protocol !== "http:") throw new Error();
            } catch {
              return { error: `${f.name} must be a valid http(s) URL` };
            }
          }
          if (t.length > f.max) return { error: `${f.name} is too long` };
          values[f.name] = t;
          break;
        }
        case "enum":
          if (typeof v !== "string" || !f.values.includes(v)) return { error: `${f.name} must be one of: ${f.values.join(", ")}` };
          values[f.name] = v;
          break;
        case "datetime":
          if (v === null || v === "") values[f.name] = null;
          else if (typeof v === "string" && !Number.isNaN(Date.parse(v))) values[f.name] = new Date(v).toISOString();
          else return { error: `${f.name} must be an ISO date-time or null` };
          break;
        case "int":
          if (typeof v !== "number" || !Number.isInteger(v) || v < f.min || v > f.max) return { error: `${f.name} must be an integer between ${f.min} and ${f.max}` };
          values[f.name] = v;
          break;
        case "json": {
          const s = typeof v === "string" ? v : JSON.stringify(v);
          if (s === undefined || s.length > f.maxBytes) return { error: `${f.name} is too large` };
          try {
            JSON.parse(s);
          } catch {
            return { error: `${f.name} must be valid JSON` };
          }
          values[f.name] = s;
          break;
        }
        case "ref": {
          if (v === null || v === "") {
            values[f.name] = null;
            break;
          }
          if (typeof v !== "string") return { error: `${f.name} must be an id or null` };
          const ok = await c.env.DB.prepare(`SELECT id FROM ${f.table} WHERE id = ?1 AND workspace_id = ?2`).bind(v, wsIdOf(c)).first();
          if (!ok) return { error: `${f.name} not found in this workspace` };
          values[f.name] = v;
          break;
        }
      }
    }
    const err = opts.validate?.(values) ?? null;
    return err ? { error: err } : { values };
  }

  const out = (row: Record<string, unknown> | null) => row;

  r.get("/", async (c) => {
    const { limit, offset } = paging(c);
    const where = ["workspace_id = ?1"];
    const binds: unknown[] = [wsIdOf(c)];
    for (const f of opts.filters ?? []) {
      const q = c.req.query(f);
      if (q) {
        binds.push(q);
        where.push(`${f} = ?${binds.length}`);
      }
    }
    const rows = await c.env.DB.prepare(
      `SELECT * FROM ${table} WHERE ${where.join(" AND ")} ORDER BY created_at DESC, id DESC LIMIT ${limit} OFFSET ${offset}`,
    )
      .bind(...binds)
      .all();
    const total = await c.env.DB.prepare(`SELECT COUNT(*) AS c FROM ${table} WHERE ${where.join(" AND ")}`)
      .bind(...binds)
      .first<{ c: number }>();
    return json({ items: rows.results ?? [], total: total?.c ?? 0 });
  });

  r.post("/", async (c) => {
    const body = await readBody(c);
    if (!body) return json({ error: "Invalid request body" }, 400);
    const res = await coerce(c, body, null);
    if ("error" in res) return json({ error: res.error }, 400);
    const id = newId(table.slice(0, 4));
    const now = new Date().toISOString();
    const cols = ["id", "workspace_id", ...fields.map((f) => f.name), "created_by", "created_at", "updated_at"];
    const vals = [id, wsIdOf(c), ...fields.map((f) => res.values[f.name]), c.get("ws").user.id, now, now];
    await c.env.DB.prepare(`INSERT INTO ${table} (${cols.join(",")}) VALUES (${cols.map((_, i) => `?${i + 1}`).join(",")})`)
      .bind(...vals)
      .run();
    const row = await c.env.DB.prepare(`SELECT * FROM ${table} WHERE id = ?1`).bind(id).first<Record<string, unknown>>();
    if (row && opts.after) await opts.after(c, row, "create");
    return json(out(row), 201);
  });

  r.get("/:id", async (c) => {
    const row = await c.env.DB.prepare(`SELECT * FROM ${table} WHERE id = ?1 AND workspace_id = ?2`).bind(c.req.param("id"), wsIdOf(c)).first();
    if (!row) return json({ error: "Not found" }, 404);
    return json(out(row));
  });

  r.put("/:id", async (c) => {
    const id = c.req.param("id");
    const current = await c.env.DB.prepare(`SELECT * FROM ${table} WHERE id = ?1 AND workspace_id = ?2`).bind(id, wsIdOf(c)).first<Record<string, unknown>>();
    if (!current) return json({ error: "Not found" }, 404);
    const body = await readBody(c);
    if (!body) return json({ error: "Invalid request body" }, 400);
    const res = await coerce(c, body, current);
    if ("error" in res) return json({ error: res.error }, 400);
    const now = new Date().toISOString();
    const sets = fields.map((f, i) => `${f.name} = ?${i + 3}`).join(", ");
    await c.env.DB.prepare(`UPDATE ${table} SET ${sets}, updated_at = ?${fields.length + 3} WHERE id = ?1 AND workspace_id = ?2`)
      .bind(id, wsIdOf(c), ...fields.map((f) => res.values[f.name]), now)
      .run();
    const row = await c.env.DB.prepare(`SELECT * FROM ${table} WHERE id = ?1`).bind(id).first<Record<string, unknown>>();
    if (row && opts.after) await opts.after(c, row, "update");
    return json(out(row));
  });

  r.delete("/:id", async (c) => {
    const res = await c.env.DB.prepare(`DELETE FROM ${table} WHERE id = ?1 AND workspace_id = ?2`).bind(c.req.param("id"), wsIdOf(c)).run();
    if (!res.meta.changes) return json({ error: "Not found" }, 404);
    return json({ ok: true });
  });

  return r;
}
