import { createClient, type SupabaseClient } from '@supabase/supabase-js';
import { useCallback, useEffect, useState } from 'react';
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

  const [
    studentsRes,
    classesRes,
    subjectsRes,
    enrollmentsRes,
    assessmentsRes,
    examsRes,
    assignmentsRes,
    assignClassesRes,
    submissionsRes,
    revisionsRes,
    answersRes,
    imagesRes,
    linkEventsRes,
  ] = await Promise.all([
    supabase.from('students').select('*').order('student_code'),
    supabase.from('classes').select('*').order('code'),
    supabase.from('subjects').select('*').order('code'),
    supabase.from('enrollments').select('*'),
    supabase.from('assessments').select('*').order('created_at', { ascending: false }),
    supabase.from('exams').select('*').order('created_at', { ascending: false }),
    supabase.from('exam_assignments').select('*'),
    supabase.from('exam_assignment_classes').select('*'),
    supabase.from('submissions').select('*').order('created_at', { ascending: false }),
    supabase.from('grading_revisions').select('*').order('revision_number', { ascending: false }),
    supabase.from('submission_answers').select('*'),
    supabase.from('submission_images').select('*'),
    supabase.from('student_link_events').select('*').order('created_at', { ascending: false }),
  ]);

  const errors = [
    studentsRes.error,
    classesRes.error,
    subjectsRes.error,
    enrollmentsRes.error,
    assessmentsRes.error,
    examsRes.error,
    assignmentsRes.error,
    assignClassesRes.error,
    submissionsRes.error,
    revisionsRes.error,
    answersRes.error,
    imagesRes.error,
    linkEventsRes.error,
  ].filter(Boolean);

  if (errors.length > 0) {
    throw new Error(errors.map((e) => e!.message).join('; '));
  }

  return {
    students: studentsRes.data ?? [],
    classes: classesRes.data ?? [],
    subjects: subjectsRes.data ?? [],
    enrollments: enrollmentsRes.data ?? [],
    assessments: assessmentsRes.data ?? [],
    exams: examsRes.data ?? [],
    exam_assignments: assignmentsRes.data ?? [],
    exam_assignment_classes: assignClassesRes.data ?? [],
    submissions: submissionsRes.data ?? [],
    grading_revisions: revisionsRes.data ?? [],
    submission_answers: answersRes.data ?? [],
    submission_images: imagesRes.data ?? [],
    student_link_events: linkEventsRes.data ?? [],
  };
}

export function useDashboardData() {
  const [dataset, setDataset] = useState<DashboardDataset>(EMPTY_DATASET);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [lastSyncedAt, setLastSyncedAt] = useState<string>(new Date().toISOString());

  const refresh = useCallback(async () => {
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
    }
  }, []);

  useEffect(() => {
    void refresh();
    if (!supabase) return undefined;

    const channel = supabase
      .channel('dashboard-realtime')
      .on('postgres_changes', { event: '*', schema: 'public', table: 'submissions' }, () => {
        void refresh();
      })
      .on('postgres_changes', { event: '*', schema: 'public', table: 'grading_revisions' }, () => {
        void refresh();
      })
      .on('postgres_changes', { event: '*', schema: 'public', table: 'students' }, () => {
        void refresh();
      })
      .on('postgres_changes', { event: '*', schema: 'public', table: 'assessments' }, () => {
        void refresh();
      })
      .subscribe();

    return () => {
      void supabase.removeChannel(channel);
    };
  }, [refresh]);

  return { dataset, loading, error, lastSyncedAt, refresh };
}
