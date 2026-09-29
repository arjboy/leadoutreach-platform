import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { addEdge, Background, Controls, Handle, MarkerType, Position, ReactFlow, useEdgesState, useNodesState, type Connection, type Edge, type Node, type NodeProps, type ReactFlowInstance } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { PIPELINES, wsApi, type Rec } from "../api";
import { errText, Notice, Page, useWs } from "../PageBits";

const EMPTY_GRAPH = { nodes: [{ id: "trigger", type: "trigger", data: {}, position: { x: 250, y: 0 } }], edges: [] };

export function WorkflowsPage() {
  const ws = useWs();
  const navigate = useNavigate();
  const [items, setItems] = useState<Rec[]>([]);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (ws) wsApi.get<{ items: Rec[] }>(ws, "workflows").then((r) => setItems(r.items)).catch((e) => setErr(errText(e))); }, [ws]);
  const create = async () => {
    try {
      const wf = await wsApi.post(ws, "workflows", { name: "Untitled workflow", graph: EMPTY_GRAPH });
      navigate(`/workflows/${wf.id}`);
    } catch (e) { setErr(errText(e)); }
  };
  return (
    <Page title="Workflows" actions={<button onClick={create}>New workflow</button>}>
      {err && <p className="error">{err}</p>}
      {items.length === 0 && <div className="empty-state"><h3>No workflows yet</h3><p className="muted">Automate what happens to a lead: create tasks, move the pipeline, enroll in a sequence.</p></div>}
      {items.length > 0 && (
        <table className="data-table">
          <thead><tr><th>Name</th><th>Trigger</th><th>Status</th></tr></thead>
          <tbody>{items.map((w) => <tr key={w.id} onClick={() => navigate(`/workflows/${w.id}`)}><td>{w.name}</td><td>{w.trigger_kind}</td><td>{w.status}</td></tr>)}</tbody>
        </table>
      )}
    </Page>
  );
}

const LABELS: Record<string, string> = {
  trigger: "Trigger", create_task: "Create task", set_pipeline: "Set pipeline", add_note: "Add note",
  enroll_sequence: "Enroll in sequence", condition: "Condition", ai_note: "AI note",
};

function FlowNode({ data, type, selected }: NodeProps) {
  const d = data as Rec;
  const summary = type === "create_task" ? d.title : type === "set_pipeline" ? d.pipeline : type === "add_note" ? d.note : type === "ai_note" ? d.prompt : type === "condition" ? `${d.field} ${d.op} ${d.value ?? ""}` : type === "enroll_sequence" ? d.sequence_id : "";
  return (
    <div className={`flow-node${selected ? " sel" : ""}`}>
      {type !== "trigger" && <Handle type="target" position={Position.Top} />}
      <div className="flow-node-title">{LABELS[type ?? ""] ?? type}</div>
      <div className="flow-node-sub">{String(summary ?? "").slice(0, 40)}</div>
      {type === "condition" ? (
        <>
          <Handle type="source" id="true" position={Position.Bottom} style={{ left: "30%" }} />
          <Handle type="source" id="false" position={Position.Bottom} style={{ left: "70%" }} />
          <div className="flow-cond"><span>yes</span><span>no</span></div>
        </>
      ) : (
        <Handle type="source" position={Position.Bottom} />
      )}
    </div>
  );
}

export function WorkflowEditor() {
  const { id = "" } = useParams();
  const ws = useWs();
  const navigate = useNavigate();
  const nodeTypes = useMemo(() => Object.fromEntries(Object.keys(LABELS).map((k) => [k, FlowNode])), []);
  const [wf, setWf] = useState<Rec | null>(null);
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [sel, setSel] = useState<string | null>(null);
  const [rf, setRf] = useState<ReactFlowInstance | null>(null);
  const [seqs, setSeqs] = useState<Rec[]>([]);
  const [leads, setLeads] = useState<Rec[]>([]);
  const [runLead, setRunLead] = useState("");
  const [runOut, setRunOut] = useState<Rec | null>(null);
  const [runs, setRuns] = useState<Rec[]>([]);
  const [aiText, setAiText] = useState("");
  const [msg, setMsg] = useState<{ t: string; bad: boolean } | null>(null);
  const flash = (t: string, bad = false) => setMsg({ t, bad });

  const load = useCallback(async () => {
    const w = await wsApi.get(ws, `workflows/${id}`);
    setWf(w);
    const g = JSON.parse(w.graph);
    setNodes(g.nodes.map((n: Rec) => ({ ...n, position: n.position ?? { x: 0, y: 0 } })));
    setEdges(g.edges.map((e: Rec, i: number) => ({ id: e.id ?? `e${i}`, ...e, markerEnd: { type: MarkerType.ArrowClosed } })));
    wsApi.get<{ items: Rec[] }>(ws, `workflows/${id}/runs`).then((r) => setRuns(r.items));
  }, [ws, id, setNodes, setEdges]);

  useEffect(() => {
    if (!ws) return;
    load().catch((e) => flash(errText(e), true));
    wsApi.get<{ items: Rec[] }>(ws, "sequences").then((r) => setSeqs(r.items));
    wsApi.get<{ leads: Rec[] }>(ws, "leads?limit=100").then((r) => setLeads(r.leads));
  }, [ws, load]);

  const onConnect = useCallback((c: Connection) => setEdges((es) => addEdge({ ...c, markerEnd: { type: MarkerType.ArrowClosed } }, es)), [setEdges]);
  const selected = nodes.find((n) => n.id === sel);
  const setData = (patch: Rec) => setNodes((ns) => ns.map((n) => (n.id === sel ? { ...n, data: { ...n.data, ...patch } } : n)));
  const refit = () => setTimeout(() => rf?.fitView({ duration: 200 }), 50);
  const add = (type: string) => { refit(); setNodes((ns) => [...ns, { id: `n${Date.now().toString(36)}`, type, data: type === "set_pipeline" ? { pipeline: "contacted" } : type === "condition" ? { field: "pipeline", op: "eq", value: "new" } : {}, position: { x: 250, y: 100 + ns.length * 90 } }]); };

  const graphOut = () => ({
    nodes: nodes.map((n) => ({ id: n.id, type: n.type, data: n.data, position: n.position })),
    edges: edges.map((e) => ({ id: e.id, source: e.source, target: e.target, sourceHandle: e.sourceHandle ?? null })),
  });
  const save = async (patch: Rec = {}) => {
    try {
      const w = await wsApi.put(ws, `workflows/${id}`, { name: wf?.name, status: wf?.status, trigger_kind: wf?.trigger_kind, graph: graphOut(), ...patch });
      setWf(w);
      flash("Saved.");
    } catch (e) { flash(errText(e), true); }
  };
  const del = async () => { if (confirm("Delete this workflow?")) { await wsApi.del(ws, `workflows/${id}`); navigate("/workflows"); } };
  const run = async () => {
    try { await save(); setRunOut(await wsApi.post(ws, `workflows/${id}/run`, { lead_id: runLead })); wsApi.get<{ items: Rec[] }>(ws, `workflows/${id}/runs`).then((r) => setRuns(r.items)); } catch (e) { flash(errText(e), true); }
  };
  const generate = async () => {
    try {
      const r = await wsApi.post(ws, "workflows/generate", { description: aiText });
      setNodes(r.graph.nodes.map((n: Rec) => ({ ...n, position: n.position ?? { x: 0, y: 0 } })));
      setEdges(r.graph.edges.map((e: Rec, i: number) => ({ id: `e${i}`, ...e, markerEnd: { type: MarkerType.ArrowClosed } })));
      refit();
      flash("Generated. Review it, then Save.");
    } catch (e) { flash(errText(e), true); }
  };

  if (!wf) return <Page title="Workflow">{msg && <p className="error">{msg.t}</p>}</Page>;
  const d = (selected?.data ?? {}) as Rec;
  return (
    <Page title={wf.name} actions={<><button className="ghost" onClick={() => navigate("/workflows")}>All workflows</button><button onClick={() => save()}>Save</button></>}>
      {msg && <p className={msg.bad ? "error" : "muted small"}>{msg.t}</p>}
      <div className="admin-inline-form">
        <input value={wf.name} onChange={(e) => setWf({ ...wf, name: e.target.value })} />
        <select value={wf.trigger_kind} onChange={(e) => setWf({ ...wf, trigger_kind: e.target.value })}>
          <option value="manual">Trigger: run manually</option>
          <option value="lead_created">Trigger: when a lead is created</option>
        </select>
        <select value={wf.status} onChange={(e) => setWf({ ...wf, status: e.target.value })}>
          <option value="draft">draft</option><option value="active">active</option>
        </select>
        <button className="ghost" onClick={del}>Delete</button>
      </div>
      <div className="admin-inline-form">
        {Object.keys(LABELS).filter((k) => k !== "trigger").map((k) => <button key={k} className="ghost" onClick={() => add(k)}>+ {LABELS[k]}</button>)}
      </div>
      <div className="flow-wrap">
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange} onEdgesChange={onEdgesChange} onConnect={onConnect} onNodeClick={(_, n) => setSel(n.id)} onInit={setRf} onPaneClick={() => setSel(null)} deleteKeyCode={["Backspace", "Delete"]} fitView>
          <Background /><Controls />
        </ReactFlow>
      </div>
      {selected && selected.type !== "trigger" && (
        <div className="admin-form" style={{ marginTop: 16 }}>
          <strong>{LABELS[selected.type ?? ""]}</strong> <span className="faint small">(select a node and press Delete to remove it)</span>
          {selected.type === "create_task" && <><label>Task title<input value={d.title ?? ""} onChange={(e) => setData({ title: e.target.value })} /></label><label>Due in (days)<input type="number" min={0} value={d.due_in_days ?? ""} onChange={(e) => setData({ due_in_days: e.target.value === "" ? undefined : Number(e.target.value) })} /></label></>}
          {selected.type === "set_pipeline" && <label>Pipeline<select value={d.pipeline} onChange={(e) => setData({ pipeline: e.target.value })}>{PIPELINES.map((p) => <option key={p}>{p}</option>)}</select></label>}
          {selected.type === "add_note" && <label>Note<input value={d.note ?? ""} onChange={(e) => setData({ note: e.target.value })} /></label>}
          {selected.type === "ai_note" && <label>Prompt (runs on your AI key)<input value={d.prompt ?? ""} onChange={(e) => setData({ prompt: e.target.value })} /></label>}
          {selected.type === "enroll_sequence" && <label>Sequence<select value={d.sequence_id ?? ""} onChange={(e) => setData({ sequence_id: e.target.value })}><option value="">Choose…</option>{seqs.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>}
          {selected.type === "condition" && (
            <div className="admin-inline-form">
              <select value={d.field} onChange={(e) => setData({ field: e.target.value })}>{["pipeline", "niche", "city", "has_email", "has_phone"].map((f) => <option key={f}>{f}</option>)}</select>
              <select value={d.op} onChange={(e) => setData({ op: e.target.value })}><option value="eq">is</option><option value="neq">is not</option><option value="contains">contains</option></select>
              <input value={d.value ?? ""} onChange={(e) => setData({ value: e.target.value })} placeholder="value (true/false for has_*)" />
            </div>
          )}
        </div>
      )}
      <h2 className="admin-h2">Build with AI</h2>
      <Notice>Describes → drafts a graph using your own AI key. It's only a draft: review, then Save.</Notice>
      <div className="admin-inline-form">
        <input placeholder="e.g. When a lead is created in Bhopal, create a call task and enroll them in my intro sequence" value={aiText} onChange={(e) => setAiText(e.target.value)} />
        <button onClick={generate} disabled={!aiText.trim()}>Generate</button>
      </div>
      <h2 className="admin-h2">Run on a lead</h2>
      <div className="admin-inline-form">
        <select value={runLead} onChange={(e) => setRunLead(e.target.value)}><option value="">Choose a lead…</option>{leads.map((l) => <option key={l.id} value={l.id}>{l.name}</option>)}</select>
        <button onClick={run} disabled={!runLead}>Save &amp; run</button>
      </div>
      {runOut && <pre className="admin-pre">{runOut.status}{"\n"}{runOut.log.map((l: Rec) => `${l.ok ? "✓" : "✗"} ${l.type}: ${l.detail}`).join("\n")}</pre>}
      <h2 className="admin-h2">Recent runs</h2>
      {runs.length === 0 ? <p className="muted small">No runs yet.</p> : (
        <table className="data-table static"><tbody>{runs.map((r) => <tr key={r.id}><td className="muted small">{new Date(r.ts).toLocaleString()}</td><td>{r.status}</td><td className="muted small">{r.log.map((l: Rec) => l.type).join(" → ")}</td></tr>)}</tbody></table>
      )}
    </Page>
  );
}
