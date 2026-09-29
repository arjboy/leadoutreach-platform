import { useEffect, useRef, useState } from "react";
import { wsApi, type Rec } from "../api";
import { errText, Notice, Page, useWs } from "../PageBits";

export default function Assistant() {
  const ws = useWs();
  const [msgs, setMsgs] = useState<Rec[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<{ msg: string; noKey: boolean } | null>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (ws) wsApi.get<{ messages: Rec[] }>(ws, "ai/messages").then((r) => setMsgs(r.messages)).catch((e) => setErr({ msg: errText(e), noKey: false }));
  }, [ws]);
  useEffect(() => end.current?.scrollIntoView(), [msgs]);

  const send = async () => {
    const message = text.trim();
    if (!message || busy) return;
    setBusy(true);
    setErr(null);
    setMsgs((m) => [...m, { id: "tmp", role: "user", content: message }]);
    setText("");
    try {
      const r = await wsApi.post<{ reply: string }>(ws, "ai/chat", { message });
      setMsgs((m) => [...m, { id: "r" + m.length, role: "assistant", content: r.reply }]);
    } catch (e) {
      setMsgs((m) => m.slice(0, -1));
      setText(message);
      setErr({ msg: errText(e), noKey: /Settings/.test(errText(e)) });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Page
      title="AI Assistant"
      actions={
        <button className="ghost" onClick={async () => { await wsApi.del(ws, "ai/messages"); setMsgs([]); }}>
          Clear
        </button>
      }
    >
      <Notice>Chat only — it can advise and draft, but it doesn't take actions in your account. It runs on your own AI key (Settings → AI).</Notice>
      <div className="chat">
        {msgs.length === 0 && <p className="muted">Ask about your leads, outreach copy, or strategy.</p>}
        {msgs.map((m, i) => (
          <div key={m.id + i} className={`chat-msg ${m.role}`}>
            {m.content}
          </div>
        ))}
        <div ref={end} />
      </div>
      {err && <p className="error">{err.msg}</p>}
      <div className="admin-inline-form">
        <input
          placeholder="Message…"
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && send()}
        />
        <button onClick={send} disabled={busy || !text.trim()}>
          {busy ? "…" : "Send"}
        </button>
      </div>
    </Page>
  );
}
