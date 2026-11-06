"use client";
import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import type { Session } from "@supabase/supabase-js";
import { sb } from "@/lib/supabase";

export interface Profile { display_name: string; signature: string; country_code: string; theme: string; onboarded: boolean }
export interface Project { id: number; name: string }
interface Ctx {
  session: Session; profile: Profile; projects: Project[]; projectId: number | null; settings: Record<string, string>;
  setProjectId: (id: number | null) => void; reload: () => Promise<void>;
  saveSettings: (kv: Record<string, string>) => Promise<void>; saveProfile: (p: Partial<Profile>) => Promise<void>; signOut: () => Promise<void>;
}
const C = createContext<Ctx | null>(null);
export const useApp = () => { const c = useContext(C); if (!c) throw new Error("outside provider"); return c; };

export function applyTheme(mode: string) {
  try { localStorage.setItem("lo-theme", mode); } catch {}
  const t = mode === "system" ? (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark") : mode;
  document.documentElement.dataset.theme = t;
}

/** Auth guard + single-device guard. A session that is no longer the active one is signed out immediately. */
export function SessionProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const path = usePathname();
  const [session, setSession] = useState<Session | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setPid] = useState<number | null>(null);
  const [settings, setSettings] = useState<Record<string, string>>({});
  const ending = useRef(false);

  const kick = useCallback(async (reason: string) => {
    if (ending.current) return;
    ending.current = true;
    await sb().auth.signOut().catch(() => {});
    router.replace(`/login?reason=${reason}`);
  }, [router]);

  const load = useCallback(async () => {
    const { data: s } = await sb().auth.getSession();
    if (!s.session) { router.replace("/login"); return; }
    const { data: active, error } = await sb().rpc("lo_is_active");
    if (error) return;
    if (!active) { await kick("other_device"); return; }
    setSession(s.session);
    let { data: p } = await sb().from("lo_profiles").select("*").eq("user_id", s.session.user.id).maybeSingle();
    if (!p) {
      await sb().from("lo_profiles").insert({ user_id: s.session.user.id });
      p = (await sb().from("lo_profiles").select("*").eq("user_id", s.session.user.id).single()).data;
    }
    setProfile(p as Profile);
    if (p?.theme) applyTheme(p.theme);
    const [pr, st] = await Promise.all([sb().from("lo_projects").select("id,name").order("name"), sb().from("lo_settings").select("key,value")]);
    setProjects((pr.data as Project[]) || []);
    setSettings(Object.fromEntries(((st.data as { key: string; value: string }[]) || []).map((r) => [r.key, r.value])));
    try { const v = localStorage.getItem("lo-project"); setPid(v ? Number(v) : null); } catch {}
  }, [router, kick]);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    const check = async () => {
      const { data: s } = await sb().auth.getSession();
      if (!s.session) return;
      const { data: active, error } = await sb().rpc("lo_is_active");
      if (!error && !active) kick("other_device");
    };
    const t = setInterval(check, 20000);
    const onFocus = () => check();
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    const { data: sub } = sb().auth.onAuthStateChange((ev) => { if (ev === "SIGNED_OUT" && !ending.current) router.replace("/login"); });
    return () => { clearInterval(t); window.removeEventListener("focus", onFocus); document.removeEventListener("visibilitychange", onFocus); sub.subscription.unsubscribe(); };
  }, [kick, router]);

  useEffect(() => {
    if (profile && !profile.onboarded && path !== "/onboarding") router.replace("/onboarding");
  }, [profile, path, router]);

  const setProjectId = (id: number | null) => { setPid(id); try { id == null ? localStorage.removeItem("lo-project") : localStorage.setItem("lo-project", String(id)); } catch {} };
  const saveSettings = async (kv: Record<string, string>) => {
    const rows = Object.entries(kv).map(([key, value]) => ({ key, value, user_id: session!.user.id }));
    const { error } = await sb().from("lo_settings").upsert(rows, { onConflict: "user_id,key" });
    if (error) throw error;
    setSettings((s) => ({ ...s, ...kv }));
  };
  const saveProfile = async (p: Partial<Profile>) => {
    const { error } = await sb().from("lo_profiles").update(p).eq("user_id", session!.user.id);
    if (error) throw error;
    setProfile((x) => (x ? { ...x, ...p } : x));
    if (p.theme) applyTheme(p.theme);
  };
  const signOut = async () => { ending.current = true; await sb().auth.signOut(); router.replace("/login"); };

  if (!session || !profile) return <div className="auth"><div className="skel" style={{ width: 240, height: 12 }} /></div>;
  return <C.Provider value={{ session, profile, projects, projectId, settings, setProjectId, reload: load, saveSettings, saveProfile, signOut }}>{children}</C.Provider>;
}
