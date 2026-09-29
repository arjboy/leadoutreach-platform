-- Onboarding: business profile answers collected right after signup. One row per workspace, created lazily
-- on first save. onboarding_completed_at IS NOT NULL is the single "onboarding done" signal used by routing.
CREATE TABLE workspace_profiles (
  workspace_id TEXT PRIMARY KEY REFERENCES workspaces(id) ON DELETE CASCADE,
  business_name TEXT NOT NULL DEFAULT '',
  industry TEXT NOT NULL DEFAULT '',
  location TEXT NOT NULL DEFAULT '',
  offering TEXT NOT NULL DEFAULT '',            -- what they sell / offer, free text
  goals TEXT NOT NULL DEFAULT '[]',             -- JSON array of goal keys
  onboarding_completed_at TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
