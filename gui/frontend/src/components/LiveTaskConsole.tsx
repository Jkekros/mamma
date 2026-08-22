import { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronDown, ChevronUp, Copy, Pause, Play, RefreshCw, Trash2 } from 'lucide-react';
import { toast } from 'sonner';
import { formatTaskId } from './shared/formatTaskId';

export interface ConsoleTaskOption {
  taskId: string;
  captureName: string;
  active: boolean;
  streams: ConsoleStreamOption[];
}

export interface ConsoleStreamOption {
  id: string;
  label: string;
  kind: 'runner' | 'stdout' | 'stderr';
  processId?: string;
}

interface ConsoleChunk {
  taskId: string;
  content: string;
  nextOffset: number;
  fileSize: number;
  exists: boolean;
  reset: boolean;
  truncated: boolean;
}

const POLL_MS = 1000;
const MAX_CLIENT_CHARS = 500_000;
const ANSI_ESCAPE = /\x1b\[[0-?]*[ -/]*[@-~]/g;

export function LiveTaskConsole({
  tasks,
  selectedTaskId,
  onSelectTask,
  selectedStreamId,
  onSelectStream,
  collapsed,
  onToggleCollapsed,
}: {
  tasks: ConsoleTaskOption[];
  selectedTaskId: string | null;
  onSelectTask: (taskId: string) => void;
  selectedStreamId: string;
  onSelectStream: (streamId: string) => void;
  collapsed: boolean;
  onToggleCollapsed: () => void;
}) {
  const [content, setContent] = useState('');
  const [offset, setOffset] = useState(0);
  const [exists, setExists] = useState(false);
  const [paused, setPaused] = useState(false);
  const [follow, setFollow] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [truncated, setTruncated] = useState(false);
  const viewportRef = useRef<HTMLDivElement>(null);
  const offsetRef = useRef(0);
  const fetchingRef = useRef(false);

  const resetConsole = useCallback(() => {
    offsetRef.current = 0;
    setOffset(0);
    setContent('');
    setExists(false);
    setError(null);
    setTruncated(false);
  }, []);

  useEffect(() => resetConsole(), [selectedTaskId, selectedStreamId, resetConsole]);

  const selectedTask = tasks.find(task => task.taskId === selectedTaskId);
  const streams = selectedTask?.streams ?? [];
  const selectedStream = streams.find(stream => stream.id === selectedStreamId) ?? streams[0];

  const fetchChunk = useCallback(async () => {
    if (!selectedTaskId || fetchingRef.current) return;
    fetchingRef.current = true;
    try {
      const streamParams = selectedStream?.kind === 'runner'
        ? '&stream=runner'
        : `&processId=${encodeURIComponent(selectedStream?.processId ?? '')}&stream=${selectedStream?.kind ?? 'stdout'}`;
      const response = await fetch(
        `/api/tasks/${encodeURIComponent(selectedTaskId)}/console?offset=${offsetRef.current}${streamParams}`,
        { cache: 'no-store' },
      );
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.error || `HTTP ${response.status}`);
      }
      const chunk = await response.json() as ConsoleChunk;
      const clean = chunk.content.replace(ANSI_ESCAPE, '');
      setExists(chunk.exists);
      setTruncated(previous => previous || chunk.truncated);
      setContent(previous => {
        const next = chunk.reset ? clean : previous + clean;
        return next.length > MAX_CLIENT_CHARS ? next.slice(-MAX_CLIENT_CHARS) : next;
      });
      offsetRef.current = chunk.nextOffset;
      setOffset(chunk.nextOffset);
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : 'Console unavailable');
    } finally {
      fetchingRef.current = false;
    }
  }, [selectedTaskId, selectedStream]);

  useEffect(() => {
    if (!selectedTaskId || paused || collapsed) return;
    fetchChunk();
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') fetchChunk();
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [selectedTaskId, paused, collapsed, fetchChunk]);

  useEffect(() => {
    if (follow && viewportRef.current) {
      viewportRef.current.scrollTop = viewportRef.current.scrollHeight;
    }
  }, [content, follow]);

  const clear = () => {
    setContent('');
    setTruncated(false);
    // Keep the current byte offset: Clear means "show new output from now".
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(content);
      toast.success('Console output copied.');
    } catch {
      toast.error('Could not copy console output.');
    }
  };

  return (
    <section className="mb-6 overflow-hidden rounded-xl border border-border bg-surface-1 shadow-sm shadow-black/20">
      <div className="flex flex-wrap items-center gap-2 border-b border-border-subtle px-3 py-2.5">
        <button
          type="button"
          onClick={onToggleCollapsed}
          className="rounded p-1 text-foreground-muted hover:bg-surface-2 hover:text-foreground"
          aria-label={collapsed ? 'Expand live console' : 'Collapse live console'}
        >
          {collapsed ? <ChevronDown className="h-4 w-4" /> : <ChevronUp className="h-4 w-4" />}
        </button>
        <div className="flex items-center gap-2">
          <span className="font-mono text-xs font-medium text-foreground">Live console</span>
          <span className={`h-1.5 w-1.5 rounded-full ${paused ? 'bg-status-pending' : 'bg-status-completed animate-pulse'}`} />
        </div>

        <select
          value={selectedTaskId ?? ''}
          onChange={event => {
            onSelectTask(event.target.value);
            onSelectStream('runner');
          }}
          className="min-w-0 max-w-sm rounded-md border border-border bg-surface-2 px-2 py-1 text-xs text-foreground focus:border-primary/60 focus:outline-none"
          aria-label="Console task"
          disabled={!tasks.length}
        >
          {!tasks.length && <option value="">No tasks</option>}
          {tasks.map(task => (
            <option key={task.taskId} value={task.taskId}>
              {formatTaskId(task.taskId)} · {task.captureName}{task.active ? ' · running' : ''}
            </option>
          ))}
        </select>

        <select
          value={selectedStreamId}
          onChange={event => onSelectStream(event.target.value)}
          className="min-w-0 max-w-md rounded-md border border-border bg-surface-2 px-2 py-1 text-xs text-foreground focus:border-primary/60 focus:outline-none"
          aria-label="Console output stream"
          disabled={!streams.length}
        >
          {streams.map(stream => (
            <option key={stream.id} value={stream.id}>{stream.label}</option>
          ))}
        </select>

        <div className="ml-auto flex items-center gap-1">
          {!collapsed && (
            <>
              <button
                type="button"
                onClick={() => setPaused(value => !value)}
                className="console-control"
                title={paused ? 'Resume live output' : 'Pause live output'}
              >
                {paused ? <Play className="h-3.5 w-3.5" /> : <Pause className="h-3.5 w-3.5" />}
                <span className="hidden sm:inline">{paused ? 'Resume' : 'Pause'}</span>
              </button>
              <button type="button" onClick={fetchChunk} className="console-control" title="Refresh now">
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
              <button type="button" onClick={copy} disabled={!content} className="console-control" title="Copy output">
                <Copy className="h-3.5 w-3.5" />
              </button>
              <button type="button" onClick={clear} disabled={!content} className="console-control" title="Clear local console">
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </>
          )}
        </div>
      </div>

      {!collapsed && (
        <>
          <div
            ref={viewportRef}
            className="h-72 overflow-auto bg-[oklch(0.115_0.012_252)] p-3 font-mono text-[11px] leading-[1.55]"
            onScroll={event => {
              const element = event.currentTarget;
              const atBottom = element.scrollHeight - element.scrollTop - element.clientHeight < 24;
              setFollow(atBottom);
            }}
          >
            {error ? (
              <div className="text-status-failed">Console error: {error}</div>
            ) : content ? (
              <ConsoleLines content={content} />
            ) : (
              <div className="text-foreground-faint">
                {!selectedTaskId
                  ? 'Select a task to view its output.'
                  : exists
                    ? 'Waiting for output…'
                    : 'The runner has not created its log yet. Queued tasks will appear here when they start.'}
              </div>
            )}
          </div>
          <div className="flex items-center justify-between border-t border-border-subtle bg-surface-1 px-3 py-1.5 text-[10px] text-foreground-faint">
            <span>{selectedStream?.label ?? 'Output'}{truncated ? ' · older output truncated' : ''}</span>
            <button
              type="button"
              onClick={() => setFollow(value => !value)}
              className={follow ? 'text-status-completed' : 'hover:text-foreground'}
            >
              Auto-follow {follow ? 'on' : 'off'} · {offset.toLocaleString()} bytes
            </button>
          </div>
        </>
      )}
    </section>
  );
}

function ConsoleLines({ content }: { content: string }) {
  return (
    <pre className="whitespace-pre-wrap break-words">
      {content.split(/(?<=\n)/).map((line, index) => {
        const isError = /(?:traceback|error|exception|failed|fatal|cuda out of memory)/i.test(line);
        const isWarning = /(?:warning|warn:)/i.test(line);
        return (
          <span
            key={index}
            className={isError ? 'text-red-300' : isWarning ? 'text-amber-300' : 'text-slate-300'}
          >
            {line}
          </span>
        );
      })}
    </pre>
  );
}
