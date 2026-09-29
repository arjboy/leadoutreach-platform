import { useState } from "react";
import { wsApi } from "../api";
import { errText, Notice, Page, useWs } from "../PageBits";
import Resource from "./Resource";

const PLATFORMS = ["facebook", "instagram", "linkedin", "x", "youtube", "google", "tiktok", "other"];

export function ContentPage() {
  const ws = useWs();
  const [prompt, setPrompt] = useState("");
  const [kind, setKind] = useState("post");
  const [out, setOut] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [key, setKey] = useState(0);
  const generate = async () => {
    setBusy(true);
    setErr(null);
    try {
      setOut((await wsApi.post<{ text: string }>(ws, "ai/generate", { kind, prompt })).text);
    } catch (e) {
      setErr(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const save = async () => {
    await wsApi.post(ws, "content", { kind, title: prompt.slice(0, 80), body: out });
    setOut("");
    setKey((k) => k + 1);
  };
  return (
    <>
      <Page title="AI copy generator">
        <Notice>Uses your own AI key (Settings → AI). Nothing is generated or billed by us without it.</Notice>
        <div className="admin-inline-form">
          <select value={kind} onChange={(e) => setKind(e.target.value)}>
            {["post", "email", "ad", "caption", "blog"].map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
          <input placeholder="What should it be about?" value={prompt} onChange={(e) => setPrompt(e.target.value)} />
          <button onClick={generate} disabled={busy || !prompt.trim()}>
            {busy ? "Generating…" : "Generate"}
          </button>
        </div>
        {err && <p className="error">{err}</p>}
        {out && (
          <div className="admin-form" style={{ marginBottom: 24 }}>
            <textarea rows={8} value={out} onChange={(e) => setOut(e.target.value)} />
            <div className="modal-actions">
              <button onClick={save}>Save to library</button>
            </div>
          </div>
        )}
      </Page>
      <Resource
        key={key}
        title="Content library"
        path="content"
        fields={[
          { name: "title", label: "Title", column: true },
          { name: "kind", label: "Kind", column: true },
          { name: "status", label: "Status", type: "select", options: ["draft", "ready", "archived"], column: true },
          { name: "body", label: "Body", type: "textarea" },
        ]}
      />
    </>
  );
}

export const MediaPage = () => (
  <Resource
    title="Media library"
    path="media"
    banner="Links to assets hosted elsewhere. Direct file upload isn't available yet (it needs storage that hasn't been provisioned)."
    fields={[
      { name: "name", label: "Name", required: true, column: true },
      { name: "url", label: "URL (https://…)", required: true, column: true },
      { name: "kind", label: "Kind", type: "select", options: ["image", "video", "document", "other"], column: true },
      { name: "tags", label: "Tags" },
    ]}
  />
);

export const SocialPage = () => (
  <Resource
    title="Social"
    path="social"
    banner="Planning and drafts only. Publishing to networks needs each platform's developer approval and isn't connected — nothing here is posted anywhere."
    fields={[
      { name: "platform", label: "Platform", type: "select", options: PLATFORMS, column: true },
      { name: "content", label: "Post", type: "textarea", column: true },
      { name: "scheduled_at", label: "Planned for", type: "datetime", column: true },
      { name: "status", label: "Status", type: "select", options: ["draft", "planned", "archived"], column: true },
    ]}
  />
);

export const AdsPage = () => (
  <Resource
    title="Ads"
    path="ads"
    banner="Ad drafts and planning only. Launching ads needs ad-platform approval and isn't connected."
    fields={[
      { name: "name", label: "Name", required: true, column: true },
      { name: "platform", label: "Platform", type: "select", options: PLATFORMS, column: true },
      { name: "headline", label: "Headline" },
      { name: "copy", label: "Ad copy", type: "textarea" },
      { name: "audience", label: "Audience" },
      { name: "budget_note", label: "Budget note" },
      { name: "status", label: "Status", type: "select", options: ["draft", "planned", "archived"], column: true },
    ]}
  />
);

export const CampaignsPage = () => (
  <Resource
    title="Campaigns"
    path="campaigns"
    fields={[
      { name: "name", label: "Name", required: true, column: true },
      { name: "objective", label: "Objective", column: true },
      { name: "status", label: "Status", type: "select", options: ["draft", "active", "paused", "completed"], column: true },
      { name: "notes", label: "Notes", type: "textarea" },
    ]}
  />
);
