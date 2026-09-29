import { Hono } from "hono";
import { cors } from "hono/cors";
import admin from "./routes/admin";
import auth from "./routes/auth";
import { leads, tasksRouter } from "./routes/leads";
import onboarding from "./routes/onboarding";
import plans from "./routes/plans";
import type { Env } from "./types";
import { json } from "./util";

const app = new Hono<{ Bindings: Env }>();

// The frontend (platform-web) runs on a different origin and needs cookies sent cross-origin, so we read
// the allowed origin from env rather than hardcoding it, and never use "*" together with credentials.
app.use(
  "/api/*",
  cors({
    origin: (origin, c) => (origin === c.env.WEB_ORIGIN ? origin : null),
    credentials: true,
    allowMethods: ["GET", "POST", "PUT", "DELETE"],
    allowHeaders: ["content-type", "x-bootstrap-admin-token"],
  }),
);

app.route("/api/auth", auth);
app.route("/api/admin", admin);
app.route("/api/plans", plans);
app.route("/api/workspaces/:workspaceId/onboarding", onboarding);
app.route("/api/workspaces/:workspaceId/leads", leads);
app.route("/api/workspaces/:workspaceId/tasks", tasksRouter);

app.notFound((c) => json({ error: "Not found" }, 404));

app.onError((err, c) => {
  console.error(JSON.stringify({ level: "error", msg: "unhandled error", path: c.req.path, error: String(err) }));
  return json({ error: "Unexpected server error" }, 500);
});

export default app;
