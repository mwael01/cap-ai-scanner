import { useCallback, useEffect, useState } from 'react';
import { Activity, CheckCircle2, Cpu, RefreshCw, WifiOff } from 'lucide-react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import type { EndpointSettings } from '@/types/domain';

interface CalibrationHubProps {
  endpoints: EndpointSettings;
}

export function CalibrationHub({ endpoints }: CalibrationHubProps) {
  const [edgeHealth, setEdgeHealth] = useState<Record<string, unknown> | null>(null);
  const [edgeCalib, setEdgeCalib] = useState<Record<string, unknown> | null>(null);
  const [backendMetrics, setBackendMetrics] = useState<Record<string, unknown> | null>(null);
  const [loading, setLoading] = useState(false);

  const loadLiveMetrics = useCallback(async () => {
    setLoading(true);
    try {
      if (endpoints.edgeUrl) {
        const base = endpoints.edgeUrl.replace(/\/+$/, '');
        const [hRes, cRes] = await Promise.allSettled([
          fetch(`${base}/health`).then((r) => (r.ok ? r.json() : null)),
          fetch(`${base}/calibration/status`).then((r) => (r.ok ? r.json() : null)),
        ]);
        setEdgeHealth(hRes.status === 'fulfilled' ? hRes.value : null);
        setEdgeCalib(cRes.status === 'fulfilled' ? cRes.value : null);
      } else {
        setEdgeHealth(null);
        setEdgeCalib(null);
      }

      if (endpoints.backendUrl) {
        const base = endpoints.backendUrl.replace(/\/+$/, '');
        const mRes = await fetch(`${base}/calibration/metrics`)
          .then((r) => (r.ok ? r.json() : null))
          .catch(() => null);
        setBackendMetrics(mRes);
      } else {
        setBackendMetrics(null);
      }
    } finally {
      setLoading(false);
    }
  }, [endpoints.backendUrl, endpoints.edgeUrl]);

  useEffect(() => {
    void loadLiveMetrics();
  }, [loadLiveMetrics]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold text-slate-900">
            Sensor Calibration &amp; AI Accuracy Hub
          </h2>
          <p className="text-xs text-slate-500">
            Displays live measured telemetry when connected to the Raspberry Pi Edge Node and Heavy AI Microservice.
          </p>
        </div>
        <Button variant="outline" size="sm" onClick={() => void loadLiveMetrics()} disabled={loading}>
          <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} /> Refresh Live Metrics
        </Button>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        {/* Edge Camera & Calibration */}
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-indigo-600" /> Edge Sensor &amp; Lens Calibration
              </CardTitle>
              {edgeHealth ? (
                <Badge variant="success">
                  <CheckCircle2 className="h-3 w-3" /> Connected
                </Badge>
              ) : (
                <Badge variant="outline">
                  <WifiOff className="h-3 w-3" /> Not Connected
                </Badge>
              )}
            </div>
            <CardDescription>
              {endpoints.edgeUrl
                ? `Target: ${endpoints.edgeUrl}`
                : 'Configure Edge URL in top-bar Connections to inspect live Pi calibration.'}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {edgeHealth || edgeCalib ? (
              <pre className="max-h-72 overflow-auto rounded-lg bg-slate-950 p-3 text-slate-100">
                {JSON.stringify({ health: edgeHealth, calibration: edgeCalib }, null, 2)}
              </pre>
            ) : (
              <div className="rounded-lg border border-dashed border-slate-200 p-6 text-center text-slate-500">
                No live Pi Edge node connected. Physical lens distortion ($K, D$), Laplacian focus curve,
                and 3×3 illumination uniformity are measured directly from the hardware rig.
              </div>
            )}
          </CardContent>
        </Card>

        {/* Heavy AI Accuracy & Confusion Matrices */}
        <Card>
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle className="flex items-center gap-2">
                <Cpu className="h-4 w-4 text-indigo-600" /> Heavy AI Model Evaluation (≥85% Target)
              </CardTitle>
              {backendMetrics ? (
                <Badge variant="success">
                  <CheckCircle2 className="h-3 w-3" /> Metrics Loaded
                </Badge>
              ) : (
                <Badge variant="outline">
                  <WifiOff className="h-3 w-3" /> Not Connected
                </Badge>
              )}
            </div>
            <CardDescription>
              {endpoints.backendUrl
                ? `Target: ${endpoints.backendUrl}/calibration/metrics`
                : 'Configure Heavy AI Backend URL in Connections to load Colab/HF evaluation artifacts.'}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs">
            {backendMetrics ? (
              <pre className="max-h-72 overflow-auto rounded-lg bg-slate-950 p-3 text-slate-100">
                {JSON.stringify(backendMetrics, null, 2)}
              </pre>
            ) : (
              <div className="rounded-lg border border-dashed border-slate-200 p-6 text-center text-slate-500">
                No Heavy AI Microservice connected. Held-out OMR, TrOCR, and DeBERTa-v3 evaluation
                metrics (`omr_eval_metrics.json`, `trocr_eval_metrics.json`, `essay_eval_metrics.json`)
                appear here once exported from Colab and served via `backend/`.
              </div>
            )}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
