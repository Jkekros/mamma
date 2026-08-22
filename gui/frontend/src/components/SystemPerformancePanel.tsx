import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Activity, Cpu, MemoryStick, RefreshCw, X, Zap } from 'lucide-react';

interface GpuMetrics {
  index: number | null;
  name: string;
  utilizationPercent: number | null;
  memoryUsedMiB: number | null;
  memoryTotalMiB: number | null;
  memoryPercent: number | null;
  temperatureC: number | null;
  powerDrawW: number | null;
}

interface SystemMetrics {
  timestamp: number;
  cpu: {
    utilizationPercent: number;
    logicalCores: number | null;
    physicalCores: number | null;
  };
  memory: {
    usedBytes: number;
    totalBytes: number;
    availableBytes: number;
    utilizationPercent: number;
  };
  gpus: GpuMetrics[];
  gpuError: string | null;
}

const POLL_MS = 2000;

function clampPercent(value: number | null | undefined) {
  return Math.max(0, Math.min(100, value ?? 0));
}

function percent(value: number | null | undefined) {
  return value == null ? '—' : `${Math.round(value)}%`;
}

function bytes(value: number | null | undefined) {
  if (value == null) return '—';
  return `${(value / 1024 ** 3).toFixed(1)} GB`;
}

function mib(value: number | null | undefined) {
  if (value == null) return '—';
  return value >= 1024 ? `${(value / 1024).toFixed(1)} GB` : `${value} MB`;
}

/** Always-mounted navbar monitor with a detailed click-through popover. */
export function SystemPerformancePanel() {
  const [metrics, setMetrics] = useState<SystemMetrics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const containerRef = useRef<HTMLDivElement>(null);

  const refresh = useCallback(async (showSpinner = false) => {
    if (showSpinner) setRefreshing(true);
    try {
      const response = await fetch('/api/system/metrics', { cache: 'no-store' });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      setMetrics(await response.json());
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Metrics unavailable');
    } finally {
      if (showSpinner) setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    const poll = window.setInterval(() => {
      if (document.visibilityState === 'visible') refresh();
    }, POLL_MS);
    return () => window.clearInterval(poll);
  }, [refresh]);

  useEffect(() => {
    if (!open) return;
    const closeOnOutsideClick = (event: MouseEvent) => {
      if (!containerRef.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', closeOnOutsideClick);
    return () => document.removeEventListener('mousedown', closeOnOutsideClick);
  }, [open]);

  const totalVram = useMemo(() => {
    const known = metrics?.gpus.filter(gpu => gpu.memoryUsedMiB != null && gpu.memoryTotalMiB != null) ?? [];
    if (!known.length) return null;
    const used = known.reduce((sum, gpu) => sum + (gpu.memoryUsedMiB ?? 0), 0);
    const total = known.reduce((sum, gpu) => sum + (gpu.memoryTotalMiB ?? 0), 0);
    return { used, total, percent: total ? 100 * used / total : 0 };
  }, [metrics]);

  return (
    <div ref={containerRef} className="relative ml-auto">
      <button
        type="button"
        onClick={() => setOpen(value => !value)}
        className="inline-flex items-center gap-2 rounded-md border border-border bg-surface-2 px-2.5 py-1.5 text-xs text-foreground-muted transition-colors hover:border-border-strong hover:bg-surface-3 hover:text-foreground"
        aria-expanded={open}
        title="Live system performance"
      >
        <Activity className={`h-3.5 w-3.5 ${error ? 'text-status-failed' : 'text-status-completed'}`} />
        <span className="hidden lg:inline">CPU {percent(metrics?.cpu.utilizationPercent)}</span>
        <span className="hidden xl:inline text-foreground-faint">·</span>
        <span className="hidden xl:inline">RAM {percent(metrics?.memory.utilizationPercent)}</span>
        {totalVram && (
          <>
            <span className="hidden 2xl:inline text-foreground-faint">·</span>
            <span className="hidden 2xl:inline">VRAM {percent(totalVram.percent)}</span>
          </>
        )}
      </button>

      {open && (
        <div className="absolute right-0 z-40 mt-2 w-[min(24rem,calc(100vw-2rem))] overflow-hidden rounded-xl border border-border bg-surface-1 shadow-xl shadow-black/40 ring-1 ring-inset ring-white/[0.03]">
          <div className="flex items-center justify-between border-b border-border-subtle px-4 py-3">
            <div>
              <div className="text-sm font-medium text-foreground">System performance</div>
              <div className="mt-0.5 text-[11px] text-foreground-faint">Updates every 2 seconds</div>
            </div>
            <div className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => refresh(true)}
                className="rounded-md p-1.5 text-foreground-muted hover:bg-surface-2 hover:text-foreground"
                aria-label="Refresh metrics"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${refreshing ? 'animate-spin' : ''}`} />
              </button>
              <button
                type="button"
                onClick={() => setOpen(false)}
                className="rounded-md p-1.5 text-foreground-muted hover:bg-surface-2 hover:text-foreground"
                aria-label="Close performance panel"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          <div className="space-y-4 p-4">
            {error && !metrics && (
              <div className="rounded-md border border-destructive/30 bg-destructive-muted p-3 text-xs text-status-failed">
                Cannot reach system metrics: {error}
              </div>
            )}

            {metrics && (
              <>
                <MetricBar
                  icon={<Cpu className="h-4 w-4" />}
                  label="CPU"
                  value={metrics.cpu.utilizationPercent}
                  detail={`${percent(metrics.cpu.utilizationPercent)} · ${metrics.cpu.logicalCores ?? '—'} logical cores`}
                />
                <MetricBar
                  icon={<MemoryStick className="h-4 w-4" />}
                  label="System RAM"
                  value={metrics.memory.utilizationPercent}
                  detail={`${bytes(metrics.memory.usedBytes)} / ${bytes(metrics.memory.totalBytes)}`}
                />

                <div className="border-t border-border-subtle pt-4">
                  <div className="mb-3 flex items-center gap-2 text-xs font-medium text-foreground-muted">
                    <Zap className="h-4 w-4" />
                    GPU {metrics.gpus.length > 1 ? `(${metrics.gpus.length})` : ''}
                  </div>
                  {metrics.gpus.length ? (
                    <div className="space-y-4">
                      {metrics.gpus.map((gpu, position) => (
                        <GpuCard key={`${gpu.index ?? position}-${gpu.name}`} gpu={gpu} />
                      ))}
                    </div>
                  ) : (
                    <div className="rounded-md border border-border-subtle bg-surface-2 px-3 py-2 text-xs text-foreground-subtle">
                      {metrics.gpuError || 'No GPU metrics available'}
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function MetricBar({ icon, label, value, detail }: {
  icon: React.ReactNode;
  label: string;
  value: number | null;
  detail: string;
}) {
  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between gap-3 text-xs">
        <div className="flex items-center gap-2 text-foreground-muted">{icon}<span>{label}</span></div>
        <span className="font-mono text-[11px] text-foreground">{detail}</span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-surface-3">
        <div className="h-full rounded-full bg-primary transition-[width] duration-500" style={{ width: `${clampPercent(value)}%` }} />
      </div>
    </div>
  );
}

function GpuCard({ gpu }: { gpu: GpuMetrics }) {
  return (
    <div className="rounded-lg border border-border-subtle bg-surface-2 p-3">
      <div className="mb-3 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="truncate text-xs font-medium text-foreground">{gpu.name}</div>
          <div className="mt-0.5 text-[11px] text-foreground-faint">GPU {gpu.index ?? '—'}</div>
        </div>
        <div className="shrink-0 text-right text-[11px] text-foreground-subtle">
          {gpu.temperatureC != null && <span>{gpu.temperatureC}°C</span>}
          {gpu.temperatureC != null && gpu.powerDrawW != null && <span> · </span>}
          {gpu.powerDrawW != null && <span>{gpu.powerDrawW.toFixed(0)} W</span>}
        </div>
      </div>
      <div className="space-y-3">
        <MetricBar label="GPU load" icon={<Activity className="h-3.5 w-3.5" />} value={gpu.utilizationPercent} detail={percent(gpu.utilizationPercent)} />
        <MetricBar
          label="VRAM"
          icon={<MemoryStick className="h-3.5 w-3.5" />}
          value={gpu.memoryPercent}
          detail={`${mib(gpu.memoryUsedMiB)} / ${mib(gpu.memoryTotalMiB)}`}
        />
      </div>
    </div>
  );
}
