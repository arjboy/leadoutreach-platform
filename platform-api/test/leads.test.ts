import { beforeEach, describe, expect, it } from "vitest";
import { call, get, post, resetDb, signupAndGetCookie } from "./helpers";

beforeEach(async () => {
  await resetDb();
});

const put = (path: string, data: unknown, extra: any = {}) => call(path, { method: "PUT", body: JSON.stringify(data), ...extra });
const del = (path: string, extra: any = {}) => call(path, { method: "DELETE", ...extra });

async function setup(email = "owner@example.com") {
  const { cookie, body } = await signupAndGetCookie(email);
  return { cookie, userId: body.user.id as string, workspaceId: body.workspace.id as string };
}

function leadsPath(wsId: string, suffix = "") {
  return `/api/workspaces/${wsId}/leads${suffix}`;
}

async function createLead(cookie: string, wsId: string, overrides: Record<string, unknown> = {}) {
  return post(leadsPath(wsId), { name: "Ada Lovelace", ...overrides }, { cookie });
}

// ------------------------------------------------------------------------------------------- tenant isolation

describe("tenant isolation", () => {
  it("rejects access to a workspace the user isn't a member of with 403", async () => {
    const a = await setup("iso-a@example.com");
    const b = await setup("iso-b@example.com");

    const r = await get(leadsPath(b.workspaceId), { cookie: a.cookie });
    expect(r.status).toBe(403);
    expect(r.body.error).toBe("Not a member of this workspace");
  });

  it("returns 401 with no session at all", async () => {
    const a = await setup("iso-nosession@example.com");
    const r = await get(leadsPath(a.workspaceId));
    expect(r.status).toBe(401);
  });

  it("never leaks a lead's existence or data across workspaces (404, not 403, on direct access)", async () => {
    const a = await setup("iso-c@example.com");
    const b = await setup("iso-d@example.com");

    const created = await createLead(a.cookie, a.workspaceId, { name: "Secret Lead", phone: "555-0001" });
    expect(created.status).toBe(201);
    const leadId = created.body.id;

    // b is not a member of a's workspace -- listing/reading/updating/deleting through b's OWN workspace path
    // must never expose a's lead, and reading it via a's workspace id (with b's session) must 403, never leak.
    const viaOwnWorkspace = await get(leadsPath(b.workspaceId, `/${leadId}`), { cookie: b.cookie });
    expect(viaOwnWorkspace.status).toBe(404);
    expect(JSON.stringify(viaOwnWorkspace.body)).not.toContain("Secret Lead");

    const viaOthersWorkspace = await get(leadsPath(a.workspaceId, `/${leadId}`), { cookie: b.cookie });
    expect(viaOthersWorkspace.status).toBe(403);

    const updateAttempt = await put(leadsPath(b.workspaceId, `/${leadId}`), { name: "Hijacked" }, { cookie: b.cookie });
    expect(updateAttempt.status).toBe(404);

    const deleteAttempt = await del(leadsPath(b.workspaceId, `/${leadId}`), { cookie: b.cookie });
    expect(deleteAttempt.status).toBe(404);

    // Confirm the lead is untouched from a's own perspective.
    const stillThere = await get(leadsPath(a.workspaceId, `/${leadId}`), { cookie: a.cookie });
    expect(stillThere.status).toBe(200);
    expect(stillThere.body.name).toBe("Secret Lead");
  });

  it("a's list never includes b's leads even when both search the same term", async () => {
    const a = await setup("iso-list-a@example.com");
    const b = await setup("iso-list-b@example.com");

    await createLead(a.cookie, a.workspaceId, { name: "Overlap Co", company: "Overlap Co" });
    await createLead(b.cookie, b.workspaceId, { name: "Overlap Co", company: "Overlap Co", phone: "555-9999" });

    const listA = await get(leadsPath(a.workspaceId, "?q=Overlap"), { cookie: a.cookie });
    expect(listA.status).toBe(200);
    expect(listA.body.total).toBe(1);

    const listB = await get(leadsPath(b.workspaceId, "?q=Overlap"), { cookie: b.cookie });
    expect(listB.status).toBe(200);
    expect(listB.body.total).toBe(1);
  });
});

// ------------------------------------------------------------------------------------------------- CRUD

describe("leads CRUD", () => {
  it("full create -> read -> update -> delete round-trip", async () => {
    const { cookie, workspaceId, userId } = await setup("crud@example.com");

    const create = await createLead(cookie, workspaceId, {
      company: "Acme",
      phone: "(555) 123-4567",
      email: "ada@acme.test",
      city: "London",
      rating: 4.5,
      reviews: 10,
      deal_value: 5000,
    });
    expect(create.status).toBe(201);
    expect(create.body).toMatchObject({
      name: "Ada Lovelace",
      company: "Acme",
      phone: "(555) 123-4567",
      phone_norm: "5551234567",
      source: "manual",
      pipeline: "new",
      rating: 4.5,
      reviews: 10,
      deal_value: 5000,
      created_by: userId,
    });
    const leadId = create.body.id;

    const read = await get(leadsPath(workspaceId, `/${leadId}`), { cookie });
    expect(read.status).toBe(200);
    expect(read.body.company).toBe("Acme");

    const update = await put(leadsPath(workspaceId, `/${leadId}`), { company: "Acme Corp", city: "Paris" }, { cookie });
    expect(update.status).toBe(200);
    expect(update.body.company).toBe("Acme Corp");
    expect(update.body.city).toBe("Paris");
    expect(update.body.name).toBe("Ada Lovelace"); // untouched fields survive a partial update

    const del1 = await del(leadsPath(workspaceId, `/${leadId}`), { cookie });
    expect(del1.status).toBe(200);

    const readAfterDelete = await get(leadsPath(workspaceId, `/${leadId}`), { cookie });
    expect(readAfterDelete.status).toBe(404);
  });

  it("rejects an empty name on create and update", async () => {
    const { cookie, workspaceId } = await setup("noname@example.com");
    const create = await post(leadsPath(workspaceId), { name: "   " }, { cookie });
    expect(create.status).toBe(400);

    const created = await createLead(cookie, workspaceId);
    const update = await put(leadsPath(workspaceId, `/${created.body.id}`), { name: "" }, { cookie });
    expect(update.status).toBe(400);
  });

  it("writes a 'created' activity row on lead creation", async () => {
    const { cookie, workspaceId } = await setup("activity-create@example.com");
    const created = await createLead(cookie, workspaceId);
    const activity = await get(leadsPath(workspaceId, `/${created.body.id}/activity`), { cookie });
    expect(activity.status).toBe(200);
    expect(activity.body.total).toBe(1);
    expect(activity.body.activity[0].kind).toBe("created");
  });
});

// -------------------------------------------------------------------------------------------- phone dedupe

describe("phone dedupe", () => {
  it("returns 409 creating a second lead with the same phone in the same workspace", async () => {
    const { cookie, workspaceId } = await setup("dedupe-create@example.com");
    const first = await createLead(cookie, workspaceId, { phone: "555-1000" });
    expect(first.status).toBe(201);

    const second = await createLead(cookie, workspaceId, { name: "Someone Else", phone: "555-1000" });
    expect(second.status).toBe(409);
    expect(second.body.error).toBe("A lead with this phone number already exists in this workspace");
  });

  it("treats differently-formatted phones with the same digits as duplicates", async () => {
    const { cookie, workspaceId } = await setup("dedupe-format@example.com");
    const first = await createLead(cookie, workspaceId, { phone: "555-1000" });
    expect(first.status).toBe(201);
    const second = await createLead(cookie, workspaceId, { name: "Other", phone: "(555) 1000" });
    expect(second.status).toBe(409);
  });

  it("allows the same phone across two different workspaces", async () => {
    const a = await setup("dedupe-ws-a@example.com");
    const b = await setup("dedupe-ws-b@example.com");
    const first = await createLead(a.cookie, a.workspaceId, { phone: "555-2000" });
    expect(first.status).toBe(201);
    const second = await createLead(b.cookie, b.workspaceId, { phone: "555-2000" });
    expect(second.status).toBe(201);
  });

  it("returns 409 updating a lead's phone to collide with another lead", async () => {
    const { cookie, workspaceId } = await setup("dedupe-update@example.com");
    const l1 = await createLead(cookie, workspaceId, { phone: "555-3000" });
    const l2 = await createLead(cookie, workspaceId, { name: "Other", phone: "555-3001" });

    const update = await put(leadsPath(workspaceId, `/${l2.body.id}`), { phone: "555-3000" }, { cookie });
    expect(update.status).toBe(409);

    // l1 keeping its own phone on update is NOT a collision with itself.
    const selfUpdate = await put(leadsPath(workspaceId, `/${l1.body.id}`), { phone: "555-3000", city: "Rome" }, { cookie });
    expect(selfUpdate.status).toBe(200);
  });
});

// ------------------------------------------------------------------------------------------------- pipeline

describe("pipeline", () => {
  it("rejects an invalid pipeline value on create-query-filter and on update", async () => {
    const { cookie, workspaceId } = await setup("pipeline-bad@example.com");
    const badFilter = await get(leadsPath(workspaceId, "?pipeline=not_a_stage"), { cookie });
    expect(badFilter.status).toBe(400);

    const created = await createLead(cookie, workspaceId);
    const badUpdate = await put(leadsPath(workspaceId, `/${created.body.id}`), { pipeline: "not_a_stage" }, { cookie });
    expect(badUpdate.status).toBe(400);
  });

  it("writes a pipeline_changed activity row with 'old -> new' detail when pipeline changes", async () => {
    const { cookie, workspaceId } = await setup("pipeline-change@example.com");
    const created = await createLead(cookie, workspaceId);
    const leadId = created.body.id;

    const update = await put(leadsPath(workspaceId, `/${leadId}`), { pipeline: "contacted" }, { cookie });
    expect(update.status).toBe(200);
    expect(update.body.pipeline).toBe("contacted");

    const activity = await get(leadsPath(workspaceId, `/${leadId}/activity`), { cookie });
    const change = activity.body.activity.find((a: any) => a.kind === "pipeline_changed");
    expect(change).toBeTruthy();
    expect(change.detail).toBe("new -> contacted");

    // Setting it again to the SAME value must not write another activity row.
    const noop = await put(leadsPath(workspaceId, `/${leadId}`), { pipeline: "contacted" }, { cookie });
    expect(noop.status).toBe(200);
    const activity2 = await get(leadsPath(workspaceId, `/${leadId}/activity`), { cookie });
    expect(activity2.body.activity.filter((a: any) => a.kind === "pipeline_changed").length).toBe(1);
  });
});

// -------------------------------------------------------------------------------------- search/filter/pagination

describe("list: search, filter, pagination", () => {
  it("filters by pipeline and searches name/company/city/niche", async () => {
    const { cookie, workspaceId } = await setup("list-search@example.com");
    const l1 = await createLead(cookie, workspaceId, { name: "Bob Builder", company: "BuildCo", city: "Austin", phone: "555-4001" });
    await createLead(cookie, workspaceId, { name: "Carol Client", company: "OtherCo", city: "Denver", phone: "555-4002" });

    await put(leadsPath(workspaceId, `/${l1.body.id}`), { pipeline: "qualified" }, { cookie });

    const byPipeline = await get(leadsPath(workspaceId, "?pipeline=qualified"), { cookie });
    expect(byPipeline.status).toBe(200);
    expect(byPipeline.body.total).toBe(1);
    expect(byPipeline.body.leads[0].name).toBe("Bob Builder");

    const bySearch = await get(leadsPath(workspaceId, "?q=austin"), { cookie });
    expect(bySearch.body.total).toBe(1);
    expect(bySearch.body.leads[0].city).toBe("Austin");

    const noMatch = await get(leadsPath(workspaceId, "?q=nonexistent"), { cookie });
    expect(noMatch.body.total).toBe(0);
  });

  it("escapes LIKE wildcards in the search term", async () => {
    const { cookie, workspaceId } = await setup("list-escape@example.com");
    // Both contain the substring "50", but only one contains the literal "50%". If the search term's "%"
    // were not escaped, it would act as a SQL wildcard and "50%" would match anything containing just "50".
    await createLead(cookie, workspaceId, { name: "50% Off Sale", phone: "555-4100" });
    await createLead(cookie, workspaceId, { name: "The 50 Club", phone: "555-4101" });

    const search = await get(leadsPath(workspaceId, "?q=" + encodeURIComponent("50%")), { cookie });
    expect(search.status).toBe(200);
    expect(search.body.total).toBe(1);
    expect(search.body.leads[0].name).toBe("50% Off Sale");
  });

  it("paginates with limit/offset and caps limit at 200", async () => {
    const { cookie, workspaceId } = await setup("list-page@example.com");
    for (let i = 0; i < 5; i++) {
      await createLead(cookie, workspaceId, { name: `Lead ${i}`, phone: `555-500${i}` });
    }

    const page1 = await get(leadsPath(workspaceId, "?limit=2&offset=0"), { cookie });
    expect(page1.body.leads.length).toBe(2);
    expect(page1.body.total).toBe(5);

    const page2 = await get(leadsPath(workspaceId, "?limit=2&offset=2"), { cookie });
    expect(page2.body.leads.length).toBe(2);

    const overLimit = await get(leadsPath(workspaceId, "?limit=99999"), { cookie });
    expect(overLimit.status).toBe(200);
    expect(overLimit.body.leads.length).toBe(5); // only 5 exist, but the cap itself must not error
  });
});

// ------------------------------------------------------------------------------------------------------ notes

describe("notes", () => {
  it("appends notes with a timestamp separator and writes a note_added activity row", async () => {
    const { cookie, workspaceId } = await setup("notes@example.com");
    const created = await createLead(cookie, workspaceId);
    const leadId = created.body.id;

    const first = await post(leadsPath(workspaceId, `/${leadId}/notes`), { note: "Called, left voicemail" }, { cookie });
    expect(first.status).toBe(200);
    expect(first.body.notes).toContain("Called, left voicemail");

    const second = await post(leadsPath(workspaceId, `/${leadId}/notes`), { note: "Follow up next week" }, { cookie });
    expect(second.status).toBe(200);
    expect(second.body.notes).toContain("Called, left voicemail");
    expect(second.body.notes).toContain("Follow up next week");

    const activity = await get(leadsPath(workspaceId, `/${leadId}/activity`), { cookie });
    const noteEvents = activity.body.activity.filter((a: any) => a.kind === "note_added");
    expect(noteEvents.length).toBe(2);
  });

  it("rejects an empty note", async () => {
    const { cookie, workspaceId } = await setup("notes-empty@example.com");
    const created = await createLead(cookie, workspaceId);
    const r = await post(leadsPath(workspaceId, `/${created.body.id}/notes`), { note: "  " }, { cookie });
    expect(r.status).toBe(400);
  });
});

// ------------------------------------------------------------------------------------------------- CSV import

describe("CSV import", () => {
  function importCsv(cookie: string, workspaceId: string, csv: string) {
    return post(leadsPath(workspaceId, "/import"), { csv }, { cookie });
  }

  it("imports valid rows and reports a row missing name in errors instead of failing the batch", async () => {
    const { cookie, workspaceId } = await setup("csv-basic@example.com");
    const csv = [
      "name,company,phone,city",
      "Grace Hopper,Navy,555-6001,Arlington",
      ",NoName Co,555-6002,Somewhere",
      "Margaret Hamilton,NASA,555-6003,Houston",
    ].join("\n");

    const r = await importCsv(cookie, workspaceId, csv);
    expect(r.status).toBe(200);
    expect(r.body.imported).toBe(2);
    expect(r.body.skipped).toBe(1);
    expect(r.body.errors).toEqual([{ row: 3, reason: "name is required" }]);

    const list = await get(leadsPath(workspaceId), { cookie });
    expect(list.body.total).toBe(2);
    expect(list.body.leads.every((l: any) => l.source === "csv_import")).toBe(true);
  });

  it("skips a duplicate phone within the same CSV batch, and one that matches an existing lead", async () => {
    const { cookie, workspaceId } = await setup("csv-dedupe@example.com");
    await createLead(cookie, workspaceId, { name: "Existing Lead", phone: "555-7000" });

    const csv = [
      "name,phone",
      "Row One,555-7001",
      "Row Two Duplicate,555-7001",
      "Row Three Existing,555-7000",
    ].join("\n");

    const r = await importCsv(cookie, workspaceId, csv);
    expect(r.status).toBe(200);
    expect(r.body.imported).toBe(1); // only "Row One"
    expect(r.body.skipped).toBe(2); // in-batch duplicate + collision with existing lead

    const list = await get(leadsPath(workspaceId, "?q=Row"), { cookie });
    expect(list.body.total).toBe(1);
    expect(list.body.leads[0].name).toBe("Row One");
  });

  it("handles malformed CSV (unbalanced quotes) without a 500", async () => {
    const { cookie, workspaceId } = await setup("csv-malformed@example.com");
    const csv = 'name,company\n"Unterminated Quote,Acme\nSecond Row,Beta';

    const r = await importCsv(cookie, workspaceId, csv);
    expect(r.status).not.toBe(500);
    expect([200, 400]).toContain(r.status);
  });

  it("parses RFC 4180 quoted fields with embedded commas and escaped quotes", async () => {
    const { cookie, workspaceId } = await setup("csv-quoted@example.com");
    const csv = 'name,company,notes\n"Smith, John","Acme ""The Best""","Line1\nLine2"';

    const r = await importCsv(cookie, workspaceId, csv);
    expect(r.status).toBe(200);
    expect(r.body.imported).toBe(1);

    const list = await get(leadsPath(workspaceId), { cookie });
    expect(list.body.leads[0].name).toBe("Smith, John");
    expect(list.body.leads[0].company).toBe('Acme "The Best"');
    expect(list.body.leads[0].notes).toBe("Line1\nLine2");
  });

  it("rejects a missing csv field and a csv with no 'name' column", async () => {
    const { cookie, workspaceId } = await setup("csv-invalid@example.com");
    const noCsv = await post(leadsPath(workspaceId, "/import"), {}, { cookie });
    expect(noCsv.status).toBe(400);

    const noNameCol = await importCsv(cookie, workspaceId, "company,phone\nAcme,555-8000");
    expect(noNameCol.status).toBe(400);
  });

  it("rejects a csv body over the 2MB limit", async () => {
    const { cookie, workspaceId } = await setup("csv-toobig@example.com");
    const big = "name\n" + "A".repeat(2 * 1024 * 1024 + 100);
    const r = await importCsv(cookie, workspaceId, big);
    expect(r.status).toBe(400);
  });
});

// ------------------------------------------------------------------------------------------------------- tasks

describe("tasks", () => {
  it("full task CRUD round-trip on a lead, and 404s for a task under the wrong lead/workspace", async () => {
    const a = await setup("tasks-a@example.com");
    const b = await setup("tasks-b@example.com");
    const lead = await createLead(a.cookie, a.workspaceId);

    const create = await post(leadsPath(a.workspaceId, `/${lead.body.id}/tasks`), { title: "Follow up" }, { cookie: a.cookie });
    expect(create.status).toBe(201);
    expect(create.body.done).toBe(0);
    const taskId = create.body.id;

    const update = await put(
      leadsPath(a.workspaceId, `/${lead.body.id}/tasks/${taskId}`),
      { title: "Follow up ASAP" },
      { cookie: a.cookie },
    );
    expect(update.status).toBe(200);
    expect(update.body.title).toBe("Follow up ASAP");

    // Wrong workspace entirely -> 404, no leak.
    const wrongWs = await put(leadsPath(b.workspaceId, `/${lead.body.id}/tasks/${taskId}`), { done: true }, { cookie: b.cookie });
    expect(wrongWs.status).toBe(404);

    const del1 = await del(leadsPath(a.workspaceId, `/${lead.body.id}/tasks/${taskId}`), { cookie: a.cookie });
    expect(del1.status).toBe(200);
    const del2 = await del(leadsPath(a.workspaceId, `/${lead.body.id}/tasks/${taskId}`), { cookie: a.cookie });
    expect(del2.status).toBe(404);
  });

  it("writes a task_created activity row on creation and a task_done row when done transitions to true", async () => {
    const { cookie, workspaceId } = await setup("tasks-activity@example.com");
    const lead = await createLead(cookie, workspaceId);
    const create = await post(leadsPath(workspaceId, `/${lead.body.id}/tasks`), { title: "Call back" }, { cookie });
    const taskId = create.body.id;

    let activity = await get(leadsPath(workspaceId, `/${lead.body.id}/activity`), { cookie });
    expect(activity.body.activity.some((a: any) => a.kind === "task_created")).toBe(true);

    const markDone = await put(leadsPath(workspaceId, `/${lead.body.id}/tasks/${taskId}`), { done: true }, { cookie });
    expect(markDone.status).toBe(200);
    expect(markDone.body.done).toBe(1);

    activity = await get(leadsPath(workspaceId, `/${lead.body.id}/activity`), { cookie });
    expect(activity.body.activity.some((a: any) => a.kind === "task_done")).toBe(true);

    // Flipping done -> done again must not duplicate the activity row.
    await put(leadsPath(workspaceId, `/${lead.body.id}/tasks/${taskId}`), { done: true }, { cookie });
    activity = await get(leadsPath(workspaceId, `/${lead.body.id}/activity`), { cookie });
    expect(activity.body.activity.filter((a: any) => a.kind === "task_done").length).toBe(1);
  });

  it("rejects an invalid due_at", async () => {
    const { cookie, workspaceId } = await setup("tasks-baddue@example.com");
    const lead = await createLead(cookie, workspaceId);
    const r = await post(leadsPath(workspaceId, `/${lead.body.id}/tasks`), { title: "x", due_at: "not-a-date" }, { cookie });
    expect(r.status).toBe(400);
  });

  it("workspace-wide task list sorts due_at ASC with NULLs last, and filters by done", async () => {
    const { cookie, workspaceId } = await setup("tasks-list@example.com");
    const lead1 = await createLead(cookie, workspaceId, { name: "Lead One", phone: "555-9001" });
    const lead2 = await createLead(cookie, workspaceId, { name: "Lead Two", phone: "555-9002" });

    await post(leadsPath(workspaceId, `/${lead1.body.id}/tasks`), { title: "No due date" }, { cookie });
    await post(leadsPath(workspaceId, `/${lead2.body.id}/tasks`), { title: "Due later", due_at: "2030-06-01T00:00:00.000Z" }, { cookie });
    const early = await post(
      leadsPath(workspaceId, `/${lead1.body.id}/tasks`),
      { title: "Due earlier", due_at: "2030-01-01T00:00:00.000Z" },
      { cookie },
    );

    const list = await get(`/api/workspaces/${workspaceId}/tasks`, { cookie });
    expect(list.status).toBe(200);
    expect(list.body.total).toBe(3);
    const titles = list.body.tasks.map((t: any) => t.title);
    expect(titles).toEqual(["Due earlier", "Due later", "No due date"]);

    await put(leadsPath(workspaceId, `/${lead1.body.id}/tasks/${early.body.id}`), { done: true }, { cookie });

    const doneOnly = await get(`/api/workspaces/${workspaceId}/tasks?done=true`, { cookie });
    expect(doneOnly.body.total).toBe(1);
    expect(doneOnly.body.tasks[0].title).toBe("Due earlier");

    const notDone = await get(`/api/workspaces/${workspaceId}/tasks?done=false`, { cookie });
    expect(notDone.body.total).toBe(2);
  });

  it("enforces tenant isolation on the workspace-wide task list", async () => {
    const a = await setup("tasks-iso-a@example.com");
    const b = await setup("tasks-iso-b@example.com");
    const r = await get(`/api/workspaces/${a.workspaceId}/tasks`, { cookie: b.cookie });
    expect(r.status).toBe(403);
  });
});
