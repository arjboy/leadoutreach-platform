"use client";
import { useState } from "react";
import QueueTab from "@/components/outreach/QueueTab";
import TemplatesTab from "@/components/outreach/TemplatesTab";
import AccountsTab from "@/components/outreach/AccountsTab";
import SuppressionTab from "@/components/outreach/SuppressionTab";
import HistoryTab from "@/components/outreach/HistoryTab";

const TABS = [["queue", "Queue"], ["templates", "Templates"], ["accounts", "Accounts"], ["suppression", "Do not contact"], ["history", "Send log"]] as const;

export default function Outreach() {
  const [tab, setTab] = useState<(typeof TABS)[number][0]>("queue");
  return (
    <div className="col" style={{ gap: 16 }}>
      <div className="page-head"><div className="grow"><h1>Outreach</h1><div className="muted">WhatsApp and email, with caps, delays and a hard no-double-send rule.</div></div></div>
      <div className="banner" role="note"><div><b>Your data and privacy.</b> Your leads, messages, templates and accounts are stored in your private LeadOutreach workspace, protected so only your signed-in account can read them. Email passwords and API keys are encrypted before storage and are never shown again. Nothing is sold or shared, and there is no tracking. Data leaves LeadOutreach only when <i>you</i> search, or send through your own email/WhatsApp accounts. <span className="faint">Honest limits: WhatsApp automation can get a number restricted, email providers cap sending, and delivery isn't guaranteed — LeadOutreach is built to fail safe.</span></div></div>
      <div className="tabs" role="tablist">{TABS.map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}</div>
      {tab === "queue" && <QueueTab />}{tab === "templates" && <TemplatesTab />}{tab === "accounts" && <AccountsTab />}{tab === "suppression" && <SuppressionTab />}{tab === "history" && <HistoryTab />}
    </div>
  );
}
