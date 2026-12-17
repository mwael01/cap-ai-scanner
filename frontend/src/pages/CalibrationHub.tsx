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
        <Button variant="outline" size="sm" onClick={() => void loadLiveMetrics()} disabled={loading}>
          <RefreshCw className={`h-4 w-4 ${loading ? 'animate-spin' : ''}`} /> Refresh diagnostics
        </Button>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        {/* Edge Camera & Calibration */}
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2">
                <Activity className="h-4 w-4 text-indigo-600" /> Scanner and lens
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
                : 'Add the scanner URL in Connections.'}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs empty:hidden">
            {edgeHealth || edgeCalib ? (
              <pre className="max-h-72 overflow-auto rounded-lg bg-slate-950 p-3 text-slate-100">
                {JSON.stringify({ health: edgeHealth, calibration: edgeCalib }, null, 2)}
              </pre>
            ) : null}
          </CardContent>
        </Card>

        {/* Heavy AI Accuracy & Confusion Matrices */}
        <Card>
          <CardHeader>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <CardTitle className="flex items-center gap-2">
                <Cpu className="h-4 w-4 text-indigo-600" /> Model evaluation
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
                : 'Add an evaluation service in Connections.'}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3 text-xs empty:hidden">
            {backendMetrics ? (
              <pre className="max-h-72 overflow-auto rounded-lg bg-slate-950 p-3 text-slate-100">
                {JSON.stringify(backendMetrics, null, 2)}
              </pre>
            ) : null}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
