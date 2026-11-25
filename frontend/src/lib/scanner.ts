import { getStoragePublicUrl, supabase } from '@/lib/supabase';
import { newUuidHex } from '@/lib/utils';

export const SCANNER_ID = import.meta.env.VITE_SCANNER_ID || 'cap-scanner';
const PREFIX = `remote/${SCANNER_ID}`;
export type ScannerOperation =
  | 'prepare_paper'
  | 'change_paper_key'
  | 'export_pdf'
  | 'upload_scan'
  | 'capture'
  | 'paper_attempts'
  | 'sync'
  | 'sync_conflicts'
  | 'resolve_conflict';
export interface PaperAttempt {
  id: string;
  exam_id: string;
  student_ref: string;
  assignment_ref: string;
  captured_at: string;
  page_count: number;
  received_pages: number[];
  submission_ref: string | null;
  superseded?: boolean;
  name: string;
  student_code: string;
  page_images?: Record<string, string>;
}
export interface ScannerStatus {
  scanner_id: string;
  updated_at: string;
  camera_available: boolean | null;
  sync: {
    total_pending: number;
    open_conflicts: number;
    last_sync_at: string | null;
    last_error: string | null;
  };
  paper_attempts: PaperAttempt[];
}

export async function readScannerStatus(): Promise<ScannerStatus | null> {
  if (!supabase) return null;
  const url = getStoragePublicUrl(`${PREFIX}/status.json`);
  if (!url) return null;
  const response = await fetch(`${url}?t=${Date.now()}`, {
    cache: 'no-store',
    signal: AbortSignal.timeout(8000),
  });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error('Could not read scanner status');
  return response.json();
}

export function scannerIsOnline(status: ScannerStatus | null): boolean {
  if (!status) return false;
  const age = Date.now() - new Date(status.updated_at).getTime();
  return age >= -30_000 && age < 45_000;
}

export async function requestScanner<T = Record<string, unknown>>(
  operation: ScannerOperation,
  payload: Record<string, unknown>,
  file?: File,
  onQueued?: (id: string) => void,
): Promise<T> {
  if (!supabase) throw new Error('Supabase is not configured');
  const id = newUuidHex();
  if (file) {
    if (file.size > 10 * 1024 * 1024 || !/image\/jpeg/.test(file.type)) {
      throw new Error('Upload a JPEG no larger than 10 MiB');
    }
    const { error } = await supabase.storage
      .from(import.meta.env.VITE_SUPABASE_BUCKET || 'exam-scans')
      .upload(`${PREFIX}/uploads/${id}.jpg`, file, { contentType: 'image/jpeg', upsert: false });
    if (error) throw error;
  }
  const bucket = supabase.storage.from(import.meta.env.VITE_SUPABASE_BUCKET || 'exam-scans');
  const request = {
    id,
    operation,
    payload,
    expires_at: new Date(Date.now() + 300_000).toISOString(),
  };
  const { error } = await bucket.upload(`${PREFIX}/requests/${id}.json`, JSON.stringify(request), {
    contentType: 'application/json',
    upsert: false,
    cacheControl: '0',
  });
  if (error) throw error;
  onQueued?.(id);
  const deadline = Date.now() + 180_000;
  while (Date.now() < deadline) {
    const { data: files, error: listError } = await bucket.list(`${PREFIX}/results`, {
      search: `${id}.json`,
      limit: 1,
    });
    if (listError) throw listError;
    if (files?.some((entry) => entry.name === `${id}.json`)) {
      const { data, error: downloadError } = await bucket.download(`${PREFIX}/results/${id}.json`);
      if (downloadError) throw downloadError;
      const result = JSON.parse(await data.text()) as {
        id: string;
        ok: boolean;
        data: T;
        error?: string;
      };
      if (result.id !== id) throw new Error('Scanner response ID mismatch');
      if (!result.ok) throw new Error(result.error || 'Scanner request failed');
      return result.data;
    }
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
  throw new Error(
    `Scanner request ${id} is still pending. Check saved papers/submissions before resubmitting; the request expires after five minutes.`,
  );
}
