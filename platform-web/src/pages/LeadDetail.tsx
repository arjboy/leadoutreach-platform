import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import AppShell from "../AppShell";
import { useAuth } from "../AuthContext";
import {
  api,
  ApiError,
  PIPELINES,
  type Lead,
  type LeadActivity,
  type LeadTask,
  type Pipeline,
} from "../api";

const TEXT_FIELDS: Array<{ key: keyof FormState; label: string }> = [
  { key: "name", label: "Name" },
  { key: "company", label: "Company" },
  { key: "phone", label: "Phone" },
  { key: "email", label: "Email" },
  { key: "website", label: "Website" },
  { key: "city", label: "City" },
  { key: "niche", label: "Niche" },
];

interface FormState {
  name: string;
  company: string;
  phone: string;
  email: string;
  website: string;
  address: string;
  city: string;
  niche: string;
  rating: string;
  reviews: string;
  deal_value: string;
}

function toFormState(lead: Lead): FormState {
  return {
    name: lead.name,
    company: lead.company,
    phone: lead.phone,
    email: lead.email,
    website: lead.website,
    address: lead.address,
    city: lead.city,
    niche: lead.niche,
    rating: lead.rating === null || lead.rating === undefined ? "" : String(lead.rating),
    reviews: lead.reviews === null || lead.reviews === undefined ? "" : String(lead.reviews),
    deal_value: lead.deal_value === null || lead.deal_value === undefined ? "" : String(lead.deal_value),
  };
}

function formatTs(ts: string): string {
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleString();
}

export default function LeadDetail() {
  const { id } = useParams<{ id: string }>();
  const { workspaces } = useAuth();
  const workspaceId = workspaces[0]?.id;
  const navigate = useNavigate();

  const [lead, setLead] = useState<Lead | null>(null);
  const [loading, setLoading] = useState(true);
  const [notFound, setNotFound] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [form, setForm] = useState<FormState | null>(null);
  const [savingForm, setSavingForm] = useState(false);
  const [formSaved, setFormSaved] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const [pipelineSaving, setPipelineSaving] = useState(false);
  const [pipelineSaved, setPipelineSaved] = useState(false);
  const [pipelineError, setPipelineError] = useState<string | null>(null);

  const [noteText, setNoteText] = useState("");
  const [addingNote, setAddingNote] = useState(false);
  const [noteError, setNoteError] = useState<string | null>(null);

  const [tasks, setTasks] = useState<LeadTask[]>([]);
  const [tasksLoading, setTasksLoading] = useState(true);
  const [tasksError, setTasksError] = useState<string | null>(null);
  const [newTaskTitle, setNewTaskTitle] = useState("");
  const [newTaskDue, setNewTaskDue] = useState("");
  const [addingTask, setAddingTask] = useState(false);
  const [taskBusy, setTaskBusy] = useState<Record<string, boolean>>({});

  const [activity, setActivity] = useState<LeadActivity[]>([]);
  const [activityLoading, setActivityLoading] = useState(true);
  const [activityError, setActivityError] = useState<string | null>(null);

  const [deleting, setDeleting] = useState(false);

  const loadLead = () => {
    if (!workspaceId || !id) return;
    setLoading(true);
    setNotFound(false);
    setLoadError(null);
    api
      .getLead(workspaceId, id)
      .then((l) => {
        setLead(l);
        setForm(toFormState(l));
      })
      .catch((err) => {
        if (err instanceof ApiError && err.status === 404) {
          setNotFound(true);
        } else {
          setLoadError(err instanceof ApiError ? err.message : "Failed to load lead.");
        }
      })
      .finally(() => setLoading(false));
  };

  const loadTasks = () => {
    if (!workspaceId || !id) return;
    setTasksLoading(true);
    setTasksError(null);
    api
      .listWorkspaceTasks(workspaceId, { limit: 200 })
      .then((res) => setTasks(res.tasks.filter((t) => t.lead_id === id)))
      .catch((err) => setTasksError(err instanceof ApiError ? err.message : "Failed to load tasks."))
      .finally(() => setTasksLoading(false));
  };

  const loadActivity = () => {
    if (!workspaceId || !id) return;
    setActivityLoading(true);
    setActivityError(null);
    api
      .getLeadActivity(workspaceId, id, { limit: 100 })
      .then((res) => setActivity(res.activity))
      .catch((err) => setActivityError(err instanceof ApiError ? err.message : "Failed to load activity."))
      .finally(() => setActivityLoading(false));
  };

  useEffect(() => {
    loadLead();
    loadTasks();
    loadActivity();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceId, id]);

  if (!workspaceId) {
    return (
      <AppShell>
        <div className="app-main">
          <p className="muted">No workspace found for this account.</p>
        </div>
      </AppShell>
    );
  }

  if (notFound) {
    return (
      <AppShell>
        <div className="app-main">
          <div className="empty-state">
            <h3>Lead not found</h3>
            <p className="muted">It may have been deleted, or it doesn't belong to this workspace.</p>
            <div className="actions">
              <Link to="/leads">
                <button>Back to leads</button>
              </Link>
            </div>
          </div>
        </div>
      </AppShell>
    );
  }

  const setField = (key: keyof FormState, value: string) => {
    setForm((prev) => (prev ? { ...prev, [key]: value } : prev));
    setFormSaved(false);
  };

  const saveForm = async (e: FormEvent) => {
    e.preventDefault();
    if (!form || !lead) return;
    if (!form.name.trim()) {
      setFormError("Name is required.");
      return;
    }
    setSavingForm(true);
    setFormError(null);
    try {
      const rating = form.rating.trim() === "" ? null : Number(form.rating);
      const reviews = form.reviews.trim() === "" ? null : Number(form.reviews);
      const dealValue = form.deal_value.trim() === "" ? null : Number(form.deal_value);
      if (rating !== null && Number.isNaN(rating)) throw new Error("Rating must be a number.");
      if (reviews !== null && Number.isNaN(reviews)) throw new Error("Reviews must be a number.");
      if (dealValue !== null && Number.isNaN(dealValue)) throw new Error("Deal value must be a number.");

      const updated = await api.updateLead(workspaceId, lead.id, {
        name: form.name.trim(),
        company: form.company,
        phone: form.phone,
        email: form.email,
        website: form.website,
        address: form.address,
        city: form.city,
        niche: form.niche,
        rating,
        reviews,
        deal_value: dealValue,
      });
      setLead(updated);
      setForm(toFormState(updated));
      setFormSaved(true);
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : err instanceof Error ? err.message : "Failed to save.");
    } finally {
      setSavingForm(false);
    }
  };

  const changePipeline = async (pipeline: Pipeline) => {
    if (!lead) return;
    setPipelineSaving(true);
    setPipelineError(null);
    setPipelineSaved(false);
    try {
      const updated = await api.updateLead(workspaceId, lead.id, { pipeline });
      setLead(updated);
      setPipelineSaved(true);
      loadActivity();
    } catch (err) {
      setPipelineError(err instanceof ApiError ? err.message : "Failed to update pipeline.");
    } finally {
      setPipelineSaving(false);
    }
  };

  const addNote = async (e: FormEvent) => {
    e.preventDefault();
    if (!lead || !noteText.trim()) return;
    setAddingNote(true);
    setNoteError(null);
    try {
      const updated = await api.addLeadNote(workspaceId, lead.id, noteText.trim());
      setLead(updated);
      setNoteText("");
      loadActivity();
    } catch (err) {
      setNoteError(err instanceof ApiError ? err.message : "Failed to add note.");
    } finally {
      setAddingNote(false);
    }
  };

  const addTask = async (e: FormEvent) => {
    e.preventDefault();
    if (!lead || !newTaskTitle.trim()) return;
    setAddingTask(true);
    setTasksError(null);
    try {
      const dueIso = newTaskDue ? new Date(newTaskDue).toISOString() : undefined;
      await api.createLeadTask(workspaceId, lead.id, { title: newTaskTitle.trim(), due_at: dueIso });
      setNewTaskTitle("");
      setNewTaskDue("");
      loadTasks();
      loadActivity();
    } catch (err) {
      setTasksError(err instanceof ApiError ? err.message : "Failed to add task.");
    } finally {
      setAddingTask(false);
    }
  };

  const toggleTask = async (task: LeadTask) => {
    if (!lead) return;
    setTaskBusy((b) => ({ ...b, [task.id]: true }));
    try {
      await api.updateLeadTask(workspaceId, lead.id, task.id, { done: !task.done });
      loadTasks();
      loadActivity();
    } catch (err) {
      setTasksError(err instanceof ApiError ? err.message : "Failed to update task.");
    } finally {
      setTaskBusy((b) => ({ ...b, [task.id]: false }));
    }
  };

  const deleteLead = async () => {
    if (!lead) return;
    if (!window.confirm(`Delete ${lead.name}? This cannot be undone.`)) return;
    setDeleting(true);
    try {
      await api.deleteLead(workspaceId, lead.id);
      navigate("/leads");
    } catch (err) {
      setLoadError(err instanceof ApiError ? err.message : "Failed to delete lead.");
      setDeleting(false);
    }
  };

  return (
    <AppShell>
      <div className="app-main">
        {loading && <p className="muted">Loading…</p>}
        {loadError && <p className="error">{loadError}</p>}

        {lead && form && (
          <>
            <div className="page-header">
              <h1>{lead.name}</h1>
              <div className="actions">
                <select
                  value={lead.pipeline}
                  disabled={pipelineSaving}
                  onChange={(e) => changePipeline(e.target.value as Pipeline)}
                >
                  {PIPELINES.map((p) => (
                    <option key={p} value={p}>
                      {p}
                    </option>
                  ))}
                </select>
                <button className="ghost" onClick={deleteLead} disabled={deleting}>
                  {deleting ? "Deleting…" : "Delete lead"}
                </button>
              </div>
            </div>
            {pipelineSaving && <p className="muted small">Saving…</p>}
            {pipelineSaved && !pipelineSaving && <p className="muted small">Saved</p>}
            {pipelineError && <p className="error">{pipelineError}</p>}

            <div className="detail-grid">
              <div>
                <form className="detail-card" onSubmit={saveForm}>
                  <h2>Details</h2>
                  <div className="field-grid">
                    {TEXT_FIELDS.map(({ key, label }) => (
                      <label key={key}>
                        {label}
                        <input value={form[key]} onChange={(e) => setField(key, e.target.value)} />
                      </label>
                    ))}
                    <label>
                      Rating (0-5)
                      <input value={form.rating} onChange={(e) => setField("rating", e.target.value)} />
                    </label>
                    <label>
                      Reviews
                      <input value={form.reviews} onChange={(e) => setField("reviews", e.target.value)} />
                    </label>
                    <label>
                      Deal value
                      <input value={form.deal_value} onChange={(e) => setField("deal_value", e.target.value)} />
                    </label>
                  </div>
                  <label>
                    Address
                    <input value={form.address} onChange={(e) => setField("address", e.target.value)} />
                  </label>
                  {formError && <p className="error">{formError}</p>}
                  <div className="modal-actions">
                    {formSaved && !savingForm && <span className="muted small">Saved</span>}
                    <button type="submit" disabled={savingForm}>
                      {savingForm ? "Saving…" : "Save"}
                    </button>
                  </div>
                </form>

                <div className="detail-card">
                  <h2>Notes</h2>
                  <form onSubmit={addNote}>
                    <textarea
                      rows={3}
                      style={{ width: "100%" }}
                      placeholder="Add a note…"
                      value={noteText}
                      onChange={(e) => setNoteText(e.target.value)}
                    />
                    {noteError && <p className="error">{noteError}</p>}
                    <div className="modal-actions">
                      <button type="submit" disabled={addingNote || !noteText.trim()}>
                        {addingNote ? "Adding…" : "Add note"}
                      </button>
                    </div>
                  </form>
                  {lead.notes ? (
                    <div className="notes-history">{lead.notes}</div>
                  ) : (
                    <p className="muted small">No notes yet.</p>
                  )}
                </div>

                <div className="detail-card">
                  <h2>Tasks</h2>
                  {tasksLoading && <p className="muted small">Loading tasks…</p>}
                  {tasksError && <p className="error">{tasksError}</p>}
                  {!tasksLoading && !tasksError && tasks.length === 0 && (
                    <p className="muted small">No tasks yet.</p>
                  )}
                  {tasks.map((task) => (
                    <div key={task.id} className={`task-row${task.done ? " done" : ""}`}>
                      <input
                        type="checkbox"
                        checked={!!task.done}
                        disabled={!!taskBusy[task.id]}
                        onChange={() => toggleTask(task)}
                      />
                      <span className="task-title">{task.title}</span>
                      {task.due_at && <span className="faint small">{formatTs(task.due_at)}</span>}
                    </div>
                  ))}
                  <form className="inline-form" onSubmit={addTask}>
                    <label>
                      Title
                      <input value={newTaskTitle} onChange={(e) => setNewTaskTitle(e.target.value)} />
                    </label>
                    <label>
                      Due date
                      <input type="date" value={newTaskDue} onChange={(e) => setNewTaskDue(e.target.value)} />
                    </label>
                    <button type="submit" disabled={addingTask || !newTaskTitle.trim()}>
                      {addingTask ? "Adding…" : "Add task"}
                    </button>
                  </form>
                </div>
              </div>

              <div>
                <div className="detail-card">
                  <h2>Activity</h2>
                  {activityLoading && <p className="muted small">Loading…</p>}
                  {activityError && <p className="error">{activityError}</p>}
                  {!activityLoading && !activityError && activity.length === 0 && (
                    <p className="muted small">No activity yet.</p>
                  )}
                  {activity.map((a) => (
                    <div key={a.id} className="activity-row">
                      <div>
                        <strong className="small">{a.kind.replace(/_/g, " ")}</strong>
                      </div>
                      {a.detail && <div className="muted small">{a.detail}</div>}
                      <div className="faint small">{formatTs(a.ts)}</div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </>
        )}
      </div>
    </AppShell>
  );
}
