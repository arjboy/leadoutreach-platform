import { crudRouter } from "../crud";

const S = (name: string, max: number, required = false) => ({ name, kind: "string" as const, max, required });

export const content = crudRouter({
  table: "content_items",
  feature: "content_studio",
  fields: [S("kind", 40), S("title", 200), S("body", 20000), { name: "status", kind: "enum", values: ["draft", "ready", "archived"], default: "draft" }],
  filters: ["status", "kind"],
});

export const media = crudRouter({
  table: "media_assets",
  feature: "media_library",
  fields: [
    S("name", 200, true),
    { name: "url", kind: "url", max: 2000, required: true },
    { name: "kind", kind: "enum", values: ["image", "video", "document", "other"], default: "image" },
    S("tags", 300),
  ],
  filters: ["kind"],
});

const PLATFORMS = ["facebook", "instagram", "linkedin", "x", "youtube", "google", "tiktok", "other"] as const;

export const social = crudRouter({
  table: "social_posts",
  feature: "social",
  fields: [
    { name: "platform", kind: "enum", values: PLATFORMS, default: "other" },
    S("content", 5000),
    { name: "scheduled_at", kind: "datetime", nullable: true },
    { name: "status", kind: "enum", values: ["draft", "planned", "archived"], default: "draft" },
  ],
  filters: ["status", "platform"],
});

export const ads = crudRouter({
  table: "ad_drafts",
  feature: "ads",
  fields: [
    { name: "platform", kind: "enum", values: PLATFORMS, default: "other" },
    S("name", 200, true),
    S("headline", 300),
    S("copy", 3000),
    S("audience", 1000),
    S("budget_note", 500),
    { name: "status", kind: "enum", values: ["draft", "planned", "archived"], default: "draft" },
  ],
  filters: ["status", "platform"],
});

export const campaigns = crudRouter({
  table: "campaigns",
  feature: "campaigns",
  fields: [
    S("name", 200, true),
    S("objective", 1000),
    { name: "status", kind: "enum", values: ["draft", "active", "paused", "completed"], default: "draft" },
    { name: "sequence_id", kind: "ref", table: "sequences", nullable: true },
    S("notes", 5000),
  ],
  filters: ["status"],
});
