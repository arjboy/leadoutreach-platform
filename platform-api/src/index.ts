import { Hono } from "hono";
import { cors } from "hono/cors";
import admin from "./routes/admin";
import auth from "./routes/auth";
import { leads, tasksRouter } from "./routes/leads";
import ai from "./routes/ai";
import analytics from "./routes/analytics";
import { ads, campaigns, content, media, social } from "./routes/marketing";
import onboarding from "./routes/onboarding";
import { outreach, sequences } from "./routes/outreach";
import { billing, razorpayWebhook } from "./routes/billing";
import workflows from "./routes/workflows";
import settings from "./routes/workspace-settings";
import { processDue } from "./outreach";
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
app.route("/api/workspaces/:workspaceId/ai", ai);
app.route("/api/workspaces/:workspaceId/analytics", analytics);
app.route("/api/workspaces/:workspaceId/content", content);
app.route("/api/workspaces/:workspaceId/media", media);
app.route("/api/workspaces/:workspaceId/social", social);
app.route("/api/workspaces/:workspaceId/ads", ads);
app.route("/api/workspaces/:workspaceId/campaigns", campaigns);
app.route("/api/workspaces/:workspaceId/sequences", sequences);
app.route("/api/workspaces/:workspaceId/outreach", outreach);
app.route("/api/workspaces/:workspaceId/workflows", workflows);
app.route("/api/workspaces/:workspaceId/settings", settings);
app.route("/api/workspaces/:workspaceId/billing", billing);
app.route("/api/webhooks/razorpay", razorpayWebhook);
app.route("/api/workspaces/:workspaceId/leads", leads);
app.route("/api/workspaces/:workspaceId/tasks", tasksRouter);

app.notFound((c) => json({ error: "Not found" }, 404));

app.onError((err, c) => {
  console.error(JSON.stringify({ level: "error", msg: "unhandled error", path: c.req.path, error: String(err) }));
  return json({ error: "Unexpected server error" }, 500);
});

export default {
  fetch: app.fetch,
  // Cron: send due outreach steps for every workspace (no-op unless an email provider is configured).
  async scheduled(_event: ScheduledController, env: Env, ctx: ExecutionContext) {
    ctx.waitUntil(processDue(env, null, 200).then((r) => console.log(JSON.stringify({ level: "info", msg: "outreach cron", ...r }))));
  },
};
