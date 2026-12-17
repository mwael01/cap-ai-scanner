import { useState } from 'react';
import {
  Activity,
  BarChart3,
  BookOpen,
  FileSearch,
  RefreshCw,
  Settings,
  ScanLine,
  Users,
} from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import {
  hasSupabaseConfig,
  loadEndpointSettings,
  saveEndpointSettings,
  useDashboardData,
} from '@/lib/supabase';
import { formatDateTime } from '@/lib/utils';
import { AnalyticsHub } from '@/pages/AnalyticsHub';
import { CalibrationHub } from '@/pages/CalibrationHub';
import { ExamsPage } from '@/pages/ExamsPage';
import { StudentsPage } from '@/pages/StudentsPage';
import { SubmissionStudio } from '@/pages/SubmissionStudio';
import type { EndpointSettings } from '@/types/domain';

type WorkspaceTab = 'analytics' | 'students' | 'exams' | 'studio' | 'calibration';

const TABS: { id: WorkspaceTab; label: string; icon: typeof BarChart3 }[] = [
  { id: 'analytics', label: 'Overview', icon: BarChart3 },
  { id: 'students', label: 'Students', icon: Users },
  { id: 'exams', label: 'Exams', icon: BookOpen },
  { id: 'studio', label: 'Submissions', icon: FileSearch },
  { id: 'calibration', label: 'Diagnostics', icon: Activity },
];

export function App() {
  const { dataset, loading, error, lastSyncedAt, refresh } = useDashboardData();
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('analytics');
  const [selectedStudentId, setSelectedStudentId] = useState<string | null>(null);
  const [selectedSubmissionId, setSelectedSubmissionId] = useState<string | null>(null);

  const [endpoints, setEndpoints] = useState<EndpointSettings>(() => loadEndpointSettings());
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [draftEdgeUrl, setDraftEdgeUrl] = useState(endpoints.edgeUrl);
  const [draftBackendUrl, setDraftBackendUrl] = useState(endpoints.backendUrl);

  const handleSaveSettings = () => {
    const next = {
      edgeUrl: draftEdgeUrl.trim(),
      backendUrl: draftBackendUrl.trim(),
    };
    setEndpoints(next);
    saveEndpointSettings(next);
    setSettingsOpen(false);
  };

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      {/* Top Bar */}
      <header className="sm:sticky top-0 z-30 border-b border-slate-200 bg-white/95 backdrop-blur no-print">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600 text-white font-bold text-sm">
              <ScanLine aria-hidden="true" size={23} />
            </div>
            <div>
              <h1 className="text-base font-bold tracking-tight text-slate-900">
                CAP AI Scanner
              </h1>
              <p className="text-xs text-slate-500">
                Last updated {formatDateTime(lastSyncedAt)}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={error ? 'danger' : loading ? 'warning' : hasSupabaseConfig ? 'success' : 'danger'}>
              {error ? 'Cloud connection error' : loading ? 'Updating…' : hasSupabaseConfig ? 'Connected' : 'Cloud setup required'}
            </Badge>
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setDraftEdgeUrl(endpoints.edgeUrl);
                setDraftBackendUrl(endpoints.backendUrl);
                setSettingsOpen(true);
              }}
            >
              <Settings className="h-3.5 w-3.5" /> Connections
            </Button>
            <Button size="sm" variant="outline" onClick={() => void refresh()} disabled={loading}>
              <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
            </Button>
          </div>
        </div>

        {/* Workspace Navigation */}
        <nav className="mx-auto grid max-w-7xl grid-cols-3 gap-1 px-3 pb-2 sm:flex sm:px-4">
          {TABS.map((tab) => {
            const Icon = tab.icon;
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                aria-current={active ? "page" : undefined}
                type="button"
                onClick={() => { setActiveTab(tab.id); window.scrollTo(0, 0); }}
                className={`inline-flex flex-col items-center justify-center gap-1.5 rounded-lg px-1 py-2 text-xs sm:flex-row sm:px-3 sm:text-sm font-medium transition-colors cursor-pointer ${
                  active
                    ? 'bg-indigo-50 text-indigo-800 ring-1 ring-inset ring-indigo-200'
                    : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                }`}
              >
                <Icon className="h-4 w-4" />
                {tab.label}
              </button>
            );
          })}
        </nav>
      </header>

      {/* Main Content */}
      <main className="mx-auto max-w-7xl px-4 py-6">
        {error && (
          <div className="mb-4 rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-700">
            {error}
          </div>
        )}

        <h2 className="mb-5 text-2xl font-bold tracking-tight sm:text-3xl">
          {{analytics: 'Class overview', students: 'Students', exams: 'Exams', studio: 'Submissions', calibration: 'Diagnostics'}[activeTab]}
        </h2>
        {activeTab === 'analytics' && (
          <AnalyticsHub
            onOpenExams={() => setActiveTab('exams')}
            loading={loading}
            dataset={dataset}
            lastSyncedAt={lastSyncedAt}
            onSelectStudent={(id) => {
              setSelectedStudentId(id);
              setActiveTab('students');
            }}
            onSelectSubmission={(id) => {
              setSelectedSubmissionId(id);
              setActiveTab('studio');
            }}
          />
        )}

        {activeTab === 'students' && (
          <StudentsPage
            dataset={dataset}
            lastSyncedAt={lastSyncedAt}
            selectedStudentId={selectedStudentId}
            onSelectStudentId={setSelectedStudentId}
            onRefresh={refresh}
            onSelectSubmission={(id) => {
              setSelectedSubmissionId(id);
              setActiveTab('studio');
            }}
          />
        )}

        {activeTab === 'exams' && (
          <ExamsPage dataset={dataset} endpoints={endpoints} onRefresh={refresh} />
        )}

        {activeTab === 'studio' && (
          <SubmissionStudio
            dataset={dataset}
            endpoints={endpoints}
            selectedSubmissionId={selectedSubmissionId}
            onSelectSubmissionId={setSelectedSubmissionId}
            onRefresh={refresh}
          />
        )}

        {activeTab === 'calibration' && <CalibrationHub endpoints={endpoints} />}
      </main>

      {/* Connections Dialog */}
      <Dialog open={settingsOpen} onOpenChange={setSettingsOpen}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Connections</DialogTitle>
            <DialogDescription>
              Exam papers and scans use the cloud connection. Optional diagnostic addresses are saved in this browser.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-3">
            <div>
              <label htmlFor="scanner-url" className="text-xs font-medium text-slate-700">
                Scanner URL (HTTPS)
              </label>
              <Input
                id="scanner-url" value={draftEdgeUrl}
                onChange={(e) => setDraftEdgeUrl(e.target.value)}
                placeholder="https://scanner.example.org"
              />
            </div>
            <div>
              <label htmlFor="metrics-url" className="text-xs font-medium text-slate-700">
                Evaluation service URL (optional)
              </label>
              <Input
                id="metrics-url" value={draftBackendUrl}
                onChange={(e) => setDraftBackendUrl(e.target.value)}
                placeholder="https://metrics.example.org"
              />
            </div>
            <div className="flex justify-end gap-2 pt-2">
              <Button variant="outline" onClick={() => setSettingsOpen(false)}>
                Cancel
              </Button>
              <Button onClick={handleSaveSettings}>Save</Button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default App;
