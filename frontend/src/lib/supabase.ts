import { createClient, type SupabaseClient } from '@supabase/supabase-js';
import { useCallback, useEffect, useRef, useState } from 'react';
import type { DashboardDataset, EndpointSettings } from '@/types/domain';

const ENV_SUPABASE_URL = import.meta.env.VITE_SUPABASE_URL ?? '';
const ENV_SUPABASE_ANON_KEY = import.meta.env.VITE_SUPABASE_ANON_KEY ?? '';
const ENV_SUPABASE_BUCKET = import.meta.env.VITE_SUPABASE_BUCKET || 'exam-scans';
const ENDPOINT_STORAGE_KEY = 'cap_ai_scanner_endpoints_v1';

export const hasSupabaseConfig = Boolean(ENV_SUPABASE_URL && ENV_SUPABASE_ANON_KEY);

export const supabase: SupabaseClient | null = hasSupabaseConfig
  ? createClient(ENV_SUPABASE_URL, ENV_SUPABASE_ANON_KEY)
  : null;

export function getStoragePublicUrl(storagePath: string): string | null {
  if (!supabase || !storagePath) return null;
  const clean = storagePath.replace(/^\/+/, '');
  const { data } = supabase.storage.from(ENV_SUPABASE_BUCKET).getPublicUrl(clean);
  return data?.publicUrl ?? null;
}

export function loadEndpointSettings(): EndpointSettings {
  const defaults: EndpointSettings = {
    edgeUrl: import.meta.env.VITE_EDGE_URL ?? '',
    backendUrl: import.meta.env.VITE_BACKEND_URL ?? '',
  };
  try {
    const raw = localStorage.getItem(ENDPOINT_STORAGE_KEY);
    if (!raw) return defaults;
    const parsed = JSON.parse(raw) as Partial<EndpointSettings>;
    return {
      edgeUrl: typeof parsed.edgeUrl === 'string' ? parsed.edgeUrl : defaults.edgeUrl,
      backendUrl: typeof parsed.backendUrl === 'string' ? parsed.backendUrl : defaults.backendUrl,
    };
  } catch {
    return defaults;
  }
}

export function saveEndpointSettings(next: EndpointSettings): void {
  try {
    localStorage.setItem(ENDPOINT_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore storage errors in restricted contexts
  }
}

export const EMPTY_DATASET: DashboardDataset = {
  students: [],
  classes: [],
  subjects: [],
  enrollments: [],
  assessments: [],
  exams: [],
  exam_assignments: [],
  exam_assignment_classes: [],
  submissions: [],
  grading_revisions: [],
  submission_answers: [],
  submission_images: [],
  student_link_events: [],
};

export async function fetchDashboardDataset(): Promise<DashboardDataset> {
  if (!supabase) return EMPTY_DATASET;
  const entries = await Promise.all(Object.keys(EMPTY_DATASET).map(async (table) => {
    const rows: unknown[] = [];
    const order = table === 'exam_assignment_classes' ? ['assignment_ref', 'class_ref']
      : table === 'submission_answers' ? ['submission_id', 'question_id']
      : table === 'submission_images' ? ['submission_id', 'name'] : ['id'];
    for (;;) {
      let query = supabase!.from(table).select('*');
      for (const column of order) query = query.order(column);
      const { data, error } = await query.range(rows.length, rows.length + 499);
      if (error) throw new Error(`${table}: ${error.message}`);
      rows.push(...(data ?? []));
      if (!data || data.length < 500) break;
    }
    return [table, rows];
  }));
  const dataset = Object.fromEntries(entries) as DashboardDataset;
  dataset.students.sort((a, b) => a.student_code.localeCompare(b.student_code));
  dataset.classes.sort((a, b) => a.code.localeCompare(b.code));
  dataset.subjects.sort((a, b) => a.code.localeCompare(b.code));
  dataset.assessments.sort((a, b) => b.created_at.localeCompare(a.created_at));
  dataset.exams.sort((a, b) => b.created_at.localeCompare(a.created_at));
  dataset.submissions.sort((a, b) => b.created_at.localeCompare(a.created_at));
  // The scanner publishes incomplete packet metadata without creating fake grades.
  try {
    const prefix = `remote/${import.meta.env.VITE_SCANNER_ID || 'cap-scanner'}`;
    const { data } = await supabase.storage.from(ENV_SUPABASE_BUCKET).download(`${prefix}/status.json`);
    if (data) dataset.paper_attempts = JSON.parse(await data.text()).paper_attempts ?? [];
  } catch { /* Saved cloud grades remain usable when the scanner has never connected. */ }
  return dataset;
}

export function useDashboardData() {
  const [dataset, setDataset] = useState<DashboardDataset>(EMPTY_DATASET);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [lastSyncedAt, setLastSyncedAt] = useState<string>('');
  const inFlight = useRef(false);

  const refresh = useCallback(async () => {
    if (inFlight.current) return;
    inFlight.current = true;
    setLoading(true);
    setError(null);
    try {
      const next = await fetchDashboardDataset();
      setDataset(next);
      setLastSyncedAt(new Date().toISOString());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load Supabase data');
    } finally {
      setLoading(false);
      inFlight.current = false;
    }
  }, []);

  useEffect(() => {
    void refresh();
    if (!supabase) return undefined;

    let debounce: ReturnType<typeof setTimeout>;
    const channel = supabase.channel('dashboard-realtime')
      .on('postgres_changes', { event: '*', schema: 'public' }, () => {
        clearTimeout(debounce);
        debounce = setTimeout(() => void refresh(), 500);
      }).subscribe();
    // Polling also works when the cloud Realtime publication isn't configured.
    const timer = setInterval(() => { if (!document.hidden) void refresh(); }, 15_000);
    return () => {
      clearTimeout(debounce); clearInterval(timer);
      void supabase.removeChannel(channel);
    };
  }, [refresh]);

  return { dataset, loading, error, lastSyncedAt, refresh };
}
