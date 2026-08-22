import { useEffect, useMemo, useState } from 'react';
import {
  Box, Camera, Check, ChevronRight, CircleAlert, Download, FileVideo,
  Grid3X3, Layers3, LoaderCircle, MapPinned, Plus, RefreshCw, Ruler,
  ScanLine, Settings2, Trash2,
} from 'lucide-react';
import { toast } from 'sonner';

type TargetType = 'ground_array' | 'planar' | 'cube';
type IntrinsicsMode = 'recordings' | 'reuse';

interface GroundBoard { name: string; xMm: number; yMm: number; yawDeg: number }

interface TargetConfig {
  type: TargetType;
  dictionary: string;
  squaresX: number;
  squaresY: number;
  squareLengthMm: number;
  markerLengthMm: number;
  cubeSizeMm: number;
  dpi: number;
  boards?: GroundBoard[];
}

interface SamplingConfig {
  maxFrames: number;
  minCorners: number;
  minViews: number;
  anchorSearchFrames: number;
  anchorFrame: number | null;
}

interface VideoInfo {
  name: string;
  path: string;
  width: number;
  height: number;
  frameCount: number;
  fps: number;
  durationSeconds: number | null;
  selected?: boolean;
}

interface IntrinsicClip extends VideoInfo { cameraName: string }

interface CameraResult {
  name: string;
  intrinsicSource: 'recordings' | 'reused';
  views: number;
  rejectedViews: number;
  intrinsicRms: number | null;
  medianViewError: number | null;
  coverage: number | null;
  anchorFrame: number;
  anchorCorners: number;
  anchorInliers: number;
  anchorError: number;
  previewPath: string;
}

interface CalibrationResult {
  outputPath: string;
  artifactsDir: string;
  anchorFrame: number | null;
  anchorFrames: Record<string, number>;
  targetType: TargetType;
  generatedAt: string;
  cameras: CameraResult[];
}

interface CalibrationJob {
  id: string;
  status: 'queued' | 'running' | 'completed' | 'failed';
  stage: string;
  progress: number;
  message: string;
  error?: string | null;
  result?: CalibrationResult | null;
}

interface OptionsResponse {
  repoRoot: string;
  defaultOutputPath: string;
  dictionaries: string[];
  defaults: { target: TargetConfig; sampling: SamplingConfig };
}

const starterBoards: GroundBoard[] = [
  { name: 'BOARD_01', xMm: -1000, yMm: 0, yawDeg: 0 },
  { name: 'BOARD_02', xMm: 0, yMm: 0, yawDeg: 0 },
  { name: 'BOARD_03', xMm: 1000, yMm: 0, yawDeg: 0 },
  { name: 'BOARD_04', xMm: -1000, yMm: 1200, yawDeg: 0 },
  { name: 'BOARD_05', xMm: 0, yMm: 1200, yawDeg: 0 },
  { name: 'BOARD_06', xMm: 1000, yMm: 1200, yawDeg: 0 },
];

const inputClass = 'w-full rounded-md border border-border bg-surface-2 px-3 py-2 text-sm text-foreground outline-none transition focus:border-primary/60 focus:ring-2 focus:ring-primary/15 disabled:opacity-50';
const labelClass = 'mb-1.5 block text-xs font-medium text-foreground-muted';

export function Calibration() {
  const [options, setOptions] = useState<OptionsResponse | null>(null);
  const [target, setTarget] = useState<TargetConfig>({
    type: 'ground_array', dictionary: 'DICT_5X5_1000', squaresX: 5, squaresY: 7,
    squareLengthMm: 30, markerLengthMm: 21, cubeSizeMm: 400, dpi: 300,
    boards: starterBoards,
  });
  const [sampling, setSampling] = useState<SamplingConfig>({
    maxFrames: 80, minCorners: 8, minViews: 8, anchorSearchFrames: 60,
    anchorFrame: null,
  });
  const [extrinsicDirectory, setExtrinsicDirectory] = useState('');
  const [extrinsicVideos, setExtrinsicVideos] = useState<VideoInfo[]>([]);
  const [intrinsicsMode, setIntrinsicsMode] = useState<IntrinsicsMode>('recordings');
  const [intrinsicDirectory, setIntrinsicDirectory] = useState('');
  const [intrinsicClips, setIntrinsicClips] = useState<IntrinsicClip[]>([]);
  const [reusePath, setReusePath] = useState('');
  const [outputPath, setOutputPath] = useState('');
  const [scanningExtrinsics, setScanningExtrinsics] = useState(false);
  const [scanningIntrinsics, setScanningIntrinsics] = useState(false);
  const [packing, setPacking] = useState(false);
  const [job, setJob] = useState<CalibrationJob | null>(null);

  useEffect(() => {
    fetch('/api/calibration/options')
      .then(async response => {
        if (!response.ok) throw new Error('Could not load calibration defaults.');
        return response.json();
      })
      .then((data: OptionsResponse) => {
        setOptions(data);
        setTarget({ ...data.defaults.target, boards: data.defaults.target.boards || starterBoards });
        setSampling(data.defaults.sampling);
        setOutputPath(data.defaultOutputPath);
      })
      .catch(error => toast.error(error.message));
  }, []);

  useEffect(() => {
    if (!job || !['queued', 'running'].includes(job.status)) return;
    const timer = window.setInterval(async () => {
      try {
        const response = await fetch(`/api/calibration/jobs/${job.id}`, { cache: 'no-store' });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Could not read calibration status.');
        setJob(data);
        if (data.status === 'completed') toast.success('Calibration YAML is ready.');
        if (data.status === 'failed') toast.error(data.error || 'Calibration failed.');
      } catch (error) {
        toast.error(error instanceof Error ? error.message : 'Calibration status failed.');
      }
    }, 1000);
    return () => window.clearInterval(timer);
  }, [job?.id, job?.status]);

  const selectedExtrinsics = useMemo(
    () => extrinsicVideos.filter(video => video.selected !== false), [extrinsicVideos],
  );
  const cameraNames = useMemo(
    () => selectedExtrinsics.map(video => video.name.trim()).filter(Boolean),
    [selectedExtrinsics],
  );
  const selectedIntrinsics = useMemo(
    () => intrinsicClips.filter(video => video.selected !== false), [intrinsicClips],
  );
  const intrinsicCounts = useMemo(() => Object.fromEntries(
    cameraNames.map(name => [name, selectedIntrinsics.filter(clip => clip.cameraName === name).length]),
  ), [cameraNames, selectedIntrinsics]);
  const targetWidth = target.squaresX * target.squareLengthMm;
  const targetHeight = target.squaresY * target.squareLengthMm;
  const printWidth = targetWidth + 24;
  const printHeight = targetHeight + 36;
  const fitsA4 = (printWidth <= 210 && printHeight <= 297)
    || (printWidth <= 297 && printHeight <= 210);
  const targetFitsCube = target.type !== 'cube'
    || target.cubeSizeMm >= Math.max(targetWidth + 24, targetHeight + 36);
  const running = job?.status === 'queued' || job?.status === 'running';
  const fpsSpread = selectedExtrinsics.length
    ? Math.max(...selectedExtrinsics.map(item => item.fps)) - Math.min(...selectedExtrinsics.map(item => item.fps))
    : 0;

  const updateTarget = <K extends keyof TargetConfig>(key: K, value: TargetConfig[K]) => {
    setTarget(current => ({ ...current, [key]: value }));
  };
  const updateSampling = <K extends keyof SamplingConfig>(key: K, value: SamplingConfig[K]) => {
    setSampling(current => ({ ...current, [key]: value }));
  };

  const scanExtrinsics = async () => {
    if (!extrinsicDirectory.trim()) return toast.error('Enter the extrinsic recording folder.');
    setScanningExtrinsics(true);
    try {
      const data = await scanDirectory(extrinsicDirectory, false);
      setExtrinsicDirectory(data.directory);
      setExtrinsicVideos(data.videos.map(video => ({ ...video, selected: true })));
      toast.success(`Found ${data.videos.length} camera recordings.`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Video scan failed.');
    } finally {
      setScanningExtrinsics(false);
    }
  };

  const scanIntrinsics = async () => {
    if (!intrinsicDirectory.trim()) return toast.error('Enter the intrinsic recording folder.');
    if (!cameraNames.length) return toast.error('Scan the camera recordings first.');
    setScanningIntrinsics(true);
    try {
      const data = await scanDirectory(intrinsicDirectory, true);
      setIntrinsicDirectory(data.directory);
      setIntrinsicClips(data.videos.map(video => ({
        ...video, selected: true, cameraName: matchCamera(video.name, cameraNames),
      })));
      toast.success(`Found ${data.videos.length} intrinsic clips.`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Intrinsic scan failed.');
    } finally {
      setScanningIntrinsics(false);
    }
  };

  const downloadTargetPack = async () => {
    setPacking(true);
    try {
      const response = await fetch('/api/calibration/target-pack', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ target }),
      });
      if (!response.ok) {
        const data = await response.json();
        throw new Error(data.error || 'Target generation failed.');
      }
      const blob = await response.blob();
      const href = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = href;
      anchor.download = `mamma_charuco_${target.type}.zip`;
      anchor.click();
      URL.revokeObjectURL(href);
      toast.success('Printable target pack generated.');
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Target generation failed.');
    } finally {
      setPacking(false);
    }
  };

  const startCalibration = async () => {
    if (selectedExtrinsics.length < 2) return toast.error('Select at least two camera recordings.');
    if (new Set(cameraNames).size !== cameraNames.length) return toast.error('Camera names must be unique.');
    if (!targetFitsCube) return toast.error('The board and margin are larger than the cube face.');
    if (target.type === 'ground_array' && (target.boards?.length || 0) < 2) return toast.error('Add at least two surveyed ground boards.');
    if (intrinsicsMode === 'recordings') {
      const unassigned = selectedIntrinsics.filter(clip => !cameraNames.includes(clip.cameraName));
      if (unassigned.length) return toast.error('Assign every selected intrinsic clip to a camera.');
      const missing = cameraNames.filter(name => !intrinsicCounts[name]);
      if (missing.length) return toast.error(`Missing intrinsic clips for: ${missing.join(', ')}`);
    } else if (!reusePath.trim()) return toast.error('Choose an existing intrinsic calibration.');
    if (!outputPath.trim()) return toast.error('Choose the output YAML path.');

    setJob(null);
    try {
      const response = await fetch('/api/calibration/jobs', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          videos: selectedExtrinsics.map(({ name, path }) => ({ name, path })),
          target, sampling, outputPath, intrinsicsMode,
          intrinsicVideos: intrinsicsMode === 'recordings'
            ? selectedIntrinsics.map(({ cameraName, path }) => ({ cameraName, path })) : undefined,
          intrinsicCalibrationPath: intrinsicsMode === 'reuse' ? reusePath : undefined,
        }),
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'Could not start calibration.');
      setJob(data);
      toast.success('Calibration started.');
    } catch (error) {
      toast.error(error instanceof Error ? error.message : 'Could not start calibration.');
    }
  };

  const boards = target.boards || [];
  return (
    <div className="mx-auto max-w-7xl px-6 py-10" data-testid="calibration-workspace">
      <div className="mb-8 flex flex-col justify-between gap-5 lg:flex-row lg:items-end">
        <div>
          <div className="mb-3 inline-flex items-center gap-2 rounded-full border border-primary/25 bg-primary-muted px-3 py-1 text-xs font-medium text-primary">
            <ScanLine className="h-3.5 w-3.5" /> OpenCV calibration workspace
          </div>
          <h1 className="text-3xl font-semibold tracking-tight">Small targets, complete camera rig</h1>
          <p className="mt-2 max-w-3xl text-sm leading-6 text-foreground-muted">
            Calibrate intrinsics with one handheld printable board, then establish a shared
            metric world from a measured array of small boards on the ground.
          </p>
        </div>
        <div className="flex items-center gap-2 text-xs text-foreground-subtle">
          <span className="rounded-md bg-surface-2 px-2.5 py-1.5">intrinsics</span>
          <ChevronRight className="h-3.5 w-3.5" />
          <span className="rounded-md bg-surface-2 px-2.5 py-1.5">ground world</span>
          <ChevronRight className="h-3.5 w-3.5" />
          <span className="rounded-md bg-surface-2 px-2.5 py-1.5">MAMMA YAML</span>
        </div>
      </div>

      <section className="mb-6 overflow-hidden rounded-xl border border-border bg-surface-1">
        <StepHeader number="1" icon={<Grid3X3 className="h-4 w-4" />} title="Generate small targets"
          description="Every print has a unique marker range; dimensions and layout are saved with the pack." />
        <div className="border-t border-border-subtle p-6">
          <div className="mb-6 grid gap-2 rounded-lg bg-surface-2 p-1 md:grid-cols-3">
            <TargetButton active={target.type === 'ground_array'} onClick={() => updateTarget('type', 'ground_array')}
              icon={<MapPinned className="h-4 w-4" />} title="Ground array" detail="Recommended · many small prints" />
            <TargetButton active={target.type === 'cube'} onClick={() => updateTarget('type', 'cube')}
              icon={<Box className="h-4 w-4" />} title="Six-face cube" detail="One synchronized rigid target" />
            <TargetButton active={target.type === 'planar'} onClick={() => updateTarget('type', 'planar')}
              icon={<Grid3X3 className="h-4 w-4" />} title="Single board" detail="All cameras share one view" />
          </div>

          <div className="grid gap-6 lg:grid-cols-[1fr_340px]">
            <div>
              <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                <Field label="Dictionary">
                  <select className={inputClass} value={target.dictionary}
                    onChange={event => updateTarget('dictionary', event.target.value)}>
                    {(options?.dictionaries || ['DICT_5X5_1000']).map(item => <option key={item}>{item}</option>)}
                  </select>
                </Field>
                <NumberField label="Squares X" value={target.squaresX} min={3} max={20}
                  onChange={value => updateTarget('squaresX', value)} />
                <NumberField label="Squares Y" value={target.squaresY} min={3} max={20}
                  onChange={value => updateTarget('squaresY', value)} />
                <NumberField label="Square size (mm)" value={target.squareLengthMm} min={5} step={0.5}
                  onChange={value => updateTarget('squareLengthMm', value)} />
                <NumberField label="Marker size (mm)" value={target.markerLengthMm} min={3} step={0.5}
                  onChange={value => updateTarget('markerLengthMm', value)} />
                {target.type === 'cube' ? (
                  <NumberField label="Cube edge (mm)" value={target.cubeSizeMm} min={20}
                    onChange={value => updateTarget('cubeSizeMm', value)} />
                ) : (
                  <NumberField label="Print DPI" value={target.dpi} min={100} max={1200} step={50}
                    onChange={value => updateTarget('dpi', value)} />
                )}
              </div>
              {target.type === 'ground_array' && (
                <GroundLayout boards={boards} onChange={value => updateTarget('boards', value)} />
              )}
              {!targetFitsCube && <InlineWarning>The board plus white detection margin does not fit the cube face.</InlineWarning>}
              {target.markerLengthMm >= target.squareLengthMm && <InlineWarning>Marker size must be smaller than square size.</InlineWarning>}
              {target.type === 'ground_array' && !fitsA4 && <InlineWarning>This target needs about {printWidth.toFixed(0)} × {printHeight.toFixed(0)} mm per sheet, which is larger than A4. Use the A4 preset or choose smaller squares.</InlineWarning>}
              <div className="mt-5 flex flex-wrap items-center gap-3">
                <button data-testid="download-target-pack" onClick={downloadTargetPack}
                  disabled={packing || !targetFitsCube || target.markerLengthMm >= target.squareLengthMm}
                  className="mamma-cta inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:cursor-not-allowed disabled:opacity-40">
                  {packing ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
                  Generate printable pack
                </button>
                {target.type === 'ground_array' && <button onClick={() => setTarget(current => ({ ...current, squaresX: 5, squaresY: 7, squareLengthMm: 30, markerLengthMm: 21 }))} className="rounded-md border border-border-strong bg-surface-2 px-3 py-2 text-xs font-medium text-foreground-muted hover:bg-surface-3">Use A4 preset</button>}
                <span className="text-xs text-foreground-subtle">Pattern: {targetWidth.toFixed(0)} × {targetHeight.toFixed(0)} mm · sheet about {printWidth.toFixed(0)} × {printHeight.toFixed(0)} mm{fitsA4 ? ' · fits A4' : ''}</span>
              </div>
            </div>
            {target.type === 'ground_array' ? <GroundMap boards={boards} /> : <TargetGuide type={target.type} />}
          </div>
        </div>
      </section>

      <section className="mb-6 overflow-hidden rounded-xl border border-border bg-surface-1">
        <StepHeader number="2" icon={<MapPinned className="h-4 w-4" />} title={target.type === 'ground_array' ? 'Add static-array camera footage' : 'Add shared-target camera footage'}
          description={target.type === 'ground_array' ? 'One recording per camera; recordings need not start together if no ground board moves.' : 'One synchronized recording per camera; filenames become camera names.'} />
        <div className="border-t border-border-subtle p-6">
          <DirectoryScan value={extrinsicDirectory} onChange={setExtrinsicDirectory} onScan={scanExtrinsics}
            loading={scanningExtrinsics} testId="scan-calibration-videos" placeholder="D:\calibration\ground_array" />
          {extrinsicVideos.length > 0 && (
            <VideoTable videos={extrinsicVideos} onChange={setExtrinsicVideos} />
          )}
          {target.type !== 'ground_array' && fpsSpread > 0.05 && (
            <InlineWarning>These recordings report different frame rates. Cube/single-board extrinsics require frame-accurate synchronization.</InlineWarning>
          )}
          {target.type === 'ground_array' && (
            <InfoNote icon={<Ruler className="h-4 w-4" />}>
              Measure every board centre and rotation before recording. Each camera may see a different subset, but the boards must remain fixed.
            </InfoNote>
          )}
        </div>
      </section>

      <section className="mb-6 overflow-hidden rounded-xl border border-border bg-surface-1">
        <StepHeader number="3" icon={<Camera className="h-4 w-4" />} title="Provide camera intrinsics"
          description="A small handheld board is enough—bring it close to each camera and cover the image." />
        <div className="border-t border-border-subtle p-6">
          <div className="mb-5 grid grid-cols-2 gap-2 rounded-lg bg-surface-2 p-1">
            <TargetButton active={intrinsicsMode === 'recordings'} onClick={() => setIntrinsicsMode('recordings')}
              icon={<FileVideo className="h-4 w-4" />} title="New small-board recordings" detail="One or more clips per camera" />
            <TargetButton active={intrinsicsMode === 'reuse'} onClick={() => setIntrinsicsMode('reuse')}
              icon={<Layers3 className="h-4 w-4" />} title="Reuse existing intrinsics" detail="Same lens, focus and resolution" />
          </div>

          {intrinsicsMode === 'recordings' ? (
            <>
              <DirectoryScan value={intrinsicDirectory} onChange={setIntrinsicDirectory} onScan={scanIntrinsics}
                loading={scanningIntrinsics} testId="scan-intrinsic-videos" placeholder="D:\calibration\intrinsics" disabled={!cameraNames.length} />
              <p className="mt-2 text-xs text-foreground-subtle">
                Name clips like <code>A001_take01.mp4</code> for automatic assignment. Subfolders are scanned recursively.
              </p>
              {intrinsicClips.length > 0 && (
                <IntrinsicTable clips={intrinsicClips} cameras={cameraNames} onChange={setIntrinsicClips} />
              )}
              {cameraNames.length > 0 && (
                <div className="mt-4 flex flex-wrap gap-2">
                  {cameraNames.map(name => (
                    <span key={name} className={`rounded-full px-2.5 py-1 text-xs ${intrinsicCounts[name] ? 'bg-status-completed-bg text-status-completed' : 'bg-status-failed-bg text-status-failed'}`}>
                      {name}: {intrinsicCounts[name] || 0} clip{intrinsicCounts[name] === 1 ? '' : 's'}
                    </span>
                  ))}
                </div>
              )}
              <InfoNote icon={<Camera className="h-4 w-4" />}>
                Use BOARD_01 as the handheld target. Record 15–30 tilted views per camera, filling the centre, edges and corners. Synchronization is not needed.
              </InfoNote>
            </>
          ) : (
            <div className="grid gap-4 lg:grid-cols-[1fr_360px]">
              <Field label="Existing OpenCV Brown/radtan calibration">
                <input className={inputClass} value={reusePath} onChange={event => setReusePath(event.target.value)}
                  placeholder="D:\mamma\configs\examples\calib\previous.yaml" />
              </Field>
              <InfoNote icon={<Layers3 className="h-4 w-4" />} compact>
                Camera names and resolution must match. Reuse only if zoom, focus and lens settings are unchanged.
              </InfoNote>
            </div>
          )}
        </div>
      </section>

      <section className="mb-6 overflow-hidden rounded-xl border border-border bg-surface-1">
        <StepHeader number="4" icon={<Settings2 className="h-4 w-4" />} title="Solve and save"
          description="Calibrate or load intrinsics, solve each camera pose, and validate every overlay." />
        <div className="grid gap-6 border-t border-border-subtle p-6 lg:grid-cols-[1fr_1.25fr]">
          <div className="grid grid-cols-2 gap-4">
            <NumberField label="Intrinsic frames / camera" value={sampling.maxFrames} min={8} max={1000}
              onChange={value => updateSampling('maxFrames', value)} />
            <NumberField label="Minimum corners / view" value={sampling.minCorners} min={4}
              onChange={value => updateSampling('minCorners', value)} />
            <NumberField label="Minimum intrinsic views" value={sampling.minViews} min={5}
              onChange={value => updateSampling('minViews', value)} />
            <NumberField label="Extrinsic search samples" value={sampling.anchorSearchFrames} min={1} max={1000}
              onChange={value => updateSampling('anchorSearchFrames', value)} />
            <Field label="Extrinsic frame (optional)" className="col-span-2">
              <input className={inputClass} type="number" min={0}
                placeholder={target.type === 'ground_array' ? 'Auto — best frame chosen per camera' : 'Auto — shared synchronized frame'}
                value={sampling.anchorFrame ?? ''} onChange={event => updateSampling('anchorFrame', event.target.value === '' ? null : Number(event.target.value))} />
            </Field>
          </div>
          <div>
            <Field label="MAMMA calibration YAML">
              <input data-testid="calibration-output-path" className={inputClass} value={outputPath}
                onChange={event => setOutputPath(event.target.value)} />
            </Field>
            <InfoNote icon={<Camera className="h-4 w-4" />}>
              {target.type === 'ground_array'
                ? 'The solver independently chooses each camera’s clearest static-array frame. World XY comes from the measured layout and Z points up.'
                : target.type === 'cube'
                  ? 'Hold the cube still with TOP upward at one synchronized frame.'
                  : 'Lay the board flat and keep it visible in every camera at one synchronized frame.'}
            </InfoNote>
            <button data-testid="start-calibration" onClick={startCalibration} disabled={running || selectedExtrinsics.length < 2 || !targetFitsCube}
              className="mamma-cta mt-4 inline-flex w-full items-center justify-center gap-2 rounded-md bg-primary px-4 py-2.5 text-sm font-semibold text-primary-foreground disabled:cursor-not-allowed disabled:opacity-40">
              {running ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <ScanLine className="h-4 w-4" />}
              {running ? 'Calibration running…' : 'Run two-stage calibration'}
            </button>
          </div>
        </div>
        {job && <JobProgress job={job} />}
      </section>

      {job?.status === 'completed' && job.result && <Results jobId={job.id} result={job.result} />}
    </div>
  );
}

async function scanDirectory(directory: string, recursive: boolean): Promise<{ directory: string; videos: VideoInfo[] }> {
  const response = await fetch('/api/calibration/videos', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ directory, recursive }),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Video scan failed.');
  return data;
}

function matchCamera(stem: string, cameras: string[]) {
  const lower = stem.toLowerCase();
  const candidates = cameras.filter(name => {
    const camera = name.toLowerCase();
    return lower === camera || lower.startsWith(`${camera}_`) || lower.startsWith(`${camera}-`);
  }).sort((a, b) => b.length - a.length);
  return candidates[0] || (cameras.length === 1 ? cameras[0] : '');
}

function StepHeader({ number, icon, title, description }: { number: string; icon: React.ReactNode; title: string; description: string }) {
  return <div className="flex items-center gap-3 px-6 py-4"><div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary-muted text-primary">{icon}</div><div><h2 className="text-sm font-semibold"><span className="mr-2 text-primary">{number}.</span>{title}</h2><p className="mt-0.5 text-xs text-foreground-subtle">{description}</p></div></div>;
}

function TargetButton({ active, onClick, icon, title, detail }: { active: boolean; onClick: () => void; icon: React.ReactNode; title: string; detail: string }) {
  return <button onClick={onClick} className={`rounded-md px-3 py-2.5 text-left transition ${active ? 'bg-surface-4 text-foreground shadow-sm ring-1 ring-border-strong' : 'text-foreground-muted hover:bg-surface-3'}`}><span className="flex items-center gap-2 text-sm font-medium">{icon}{title}</span><span className="mt-0.5 block pl-6 text-[11px] text-foreground-subtle">{detail}</span></button>;
}

function Field({ label, children, className = '' }: { label: string; children: React.ReactNode; className?: string }) {
  return <label className={className}><span className={labelClass}>{label}</span>{children}</label>;
}

function NumberField({ label, value, onChange, min, max, step = 1 }: { label: string; value: number; onChange: (value: number) => void; min?: number; max?: number; step?: number }) {
  return <Field label={label}><input className={inputClass} type="number" value={value} min={min} max={max} step={step} onChange={event => onChange(Number(event.target.value))} /></Field>;
}

function DirectoryScan({ value, onChange, onScan, loading, testId, placeholder, disabled = false }: { value: string; onChange: (value: string) => void; onScan: () => void; loading: boolean; testId: string; placeholder: string; disabled?: boolean }) {
  return <div className="flex flex-col gap-3 sm:flex-row"><input className={`${inputClass} flex-1`} placeholder={placeholder} value={value} disabled={disabled} onChange={event => onChange(event.target.value)} onKeyDown={event => { if (event.key === 'Enter') onScan(); }} /><button data-testid={testId} onClick={onScan} disabled={loading || disabled} className="mamma-cta inline-flex shrink-0 items-center justify-center gap-2 rounded-md border border-border-strong bg-surface-2 px-4 py-2 text-sm font-medium hover:bg-surface-3 disabled:opacity-40">{loading ? <LoaderCircle className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}Scan folder</button></div>;
}

function GroundLayout({ boards, onChange }: { boards: GroundBoard[]; onChange: (boards: GroundBoard[]) => void }) {
  const update = (index: number, patch: Partial<GroundBoard>) => onChange(boards.map((board, boardIndex) => boardIndex === index ? { ...board, ...patch } : board));
  const add = () => onChange([...boards, { name: `BOARD_${String(boards.length + 1).padStart(2, '0')}`, xMm: 0, yMm: 0, yawDeg: 0 }]);
  return (
    <div className="mt-6 overflow-hidden rounded-lg border border-border">
      <div className="flex items-center justify-between bg-surface-2 px-3 py-2.5"><div><div className="text-xs font-medium">Surveyed ground layout</div><div className="text-[11px] text-foreground-subtle">Coordinates are board centres; yaw is the printed right edge from +X.</div></div><div className="flex gap-2"><button onClick={() => onChange(starterBoards)} className="rounded border border-border px-2 py-1 text-[11px] text-foreground-muted hover:bg-surface-3">Starter grid</button><button onClick={add} className="inline-flex items-center gap-1 rounded bg-primary-muted px-2 py-1 text-[11px] font-medium text-primary"><Plus className="h-3 w-3" />Board</button></div></div>
      <div className="grid grid-cols-[minmax(100px,1fr)_110px_110px_100px_36px] gap-2 border-t border-border bg-surface-2/60 px-3 py-2 text-[10px] uppercase tracking-wide text-foreground-subtle"><span>Name</span><span>X (mm)</span><span>Y (mm)</span><span>Yaw (°)</span><span /></div>
      {boards.map((board, index) => <div key={`${index}-${board.name}`} className="grid grid-cols-[minmax(100px,1fr)_110px_110px_100px_36px] items-center gap-2 border-t border-border-subtle px-3 py-2"><input className={inputClass} value={board.name} onChange={event => update(index, { name: event.target.value })} /><input className={inputClass} type="number" value={board.xMm} onChange={event => update(index, { xMm: Number(event.target.value) })} /><input className={inputClass} type="number" value={board.yMm} onChange={event => update(index, { yMm: Number(event.target.value) })} /><input className={inputClass} type="number" value={board.yawDeg} onChange={event => update(index, { yawDeg: Number(event.target.value) })} /><button aria-label={`Remove ${board.name}`} onClick={() => onChange(boards.filter((_, boardIndex) => boardIndex !== index))} disabled={boards.length <= 2} className="rounded p-2 text-foreground-faint hover:bg-destructive-muted hover:text-destructive disabled:opacity-20"><Trash2 className="h-4 w-4" /></button></div>)}
      <div className="border-t border-border bg-status-pending-bg px-3 py-2 text-[11px] text-status-pending">Changing the order or coordinates requires regenerating the print pack and `ground_layout.csv`.</div>
    </div>
  );
}

function GroundMap({ boards }: { boards: GroundBoard[] }) {
  const xs = boards.map(board => board.xMm); const ys = boards.map(board => board.yMm);
  const minX = Math.min(...xs, -1); const maxX = Math.max(...xs, 1); const minY = Math.min(...ys, -1); const maxY = Math.max(...ys, 1);
  return <div className="rounded-lg border border-border bg-surface-2 p-5"><div className="mb-3 flex items-center gap-2 text-xs font-medium"><MapPinned className="h-4 w-4 text-primary" />Ground array preview</div><div className="relative aspect-square overflow-hidden rounded-md border border-border bg-[linear-gradient(var(--border-subtle)_1px,transparent_1px),linear-gradient(90deg,var(--border-subtle)_1px,transparent_1px)] bg-[size:24px_24px]">{boards.map(board => { const left = 10 + 80 * (board.xMm - minX) / Math.max(1, maxX - minX); const top = 90 - 80 * (board.yMm - minY) / Math.max(1, maxY - minY); return <div key={board.name} className="absolute -translate-x-1/2 -translate-y-1/2" style={{ left: `${left}%`, top: `${top}%` }} title={`${board.name}: ${board.xMm}, ${board.yMm} mm`}><div className="h-7 w-9 rounded-sm border-2 border-primary bg-primary-muted shadow" style={{ transform: `rotate(${-board.yawDeg}deg)` }} /><span className="absolute left-1/2 top-8 -translate-x-1/2 whitespace-nowrap text-[9px] text-foreground-muted">{board.name}</span></div>; })}<span className="absolute bottom-2 right-2 text-[9px] text-foreground-faint">+X → · +Y ↑</span></div><p className="mt-4 text-xs leading-5 text-foreground-muted">Each camera only needs a clear subset. Wider board spacing improves the ground pose when markers remain large enough to detect.</p></div>;
}

function VideoTable({ videos, onChange }: { videos: VideoInfo[]; onChange: (videos: VideoInfo[]) => void }) {
  return <div className="mt-5 overflow-x-auto rounded-lg border border-border"><div className="min-w-[760px]"><div className="grid grid-cols-[42px_150px_minmax(260px,1fr)_110px_100px_80px] gap-3 bg-surface-2 px-3 py-2 text-[10px] uppercase tracking-wide text-foreground-subtle"><span /><span>Camera</span><span>Recording</span><span>Resolution</span><span>Frames</span><span>FPS</span></div>{videos.map((video, index) => <div key={`${video.path}-${index}`} className="grid grid-cols-[42px_150px_minmax(260px,1fr)_110px_100px_80px] items-center gap-3 border-t border-border-subtle px-3 py-2.5"><input type="checkbox" checked={video.selected !== false} aria-label={`Use ${video.name}`} onChange={event => onChange(videos.map((item, itemIndex) => itemIndex === index ? { ...item, selected: event.target.checked } : item))} className="h-4 w-4 accent-[var(--primary)]" /><input className={inputClass} value={video.name} onChange={event => onChange(videos.map((item, itemIndex) => itemIndex === index ? { ...item, name: event.target.value } : item))} /><span className="truncate text-xs text-foreground-muted" title={video.path}>{video.path}</span><span className="text-xs text-foreground-muted">{video.width}×{video.height}</span><span className="text-xs text-foreground-muted">{video.frameCount.toLocaleString()}</span><span className="text-xs text-foreground-muted">{video.fps.toFixed(2)}</span></div>)}</div></div>;
}

function IntrinsicTable({ clips, cameras, onChange }: { clips: IntrinsicClip[]; cameras: string[]; onChange: (clips: IntrinsicClip[]) => void }) {
  return <div className="mt-5 overflow-x-auto rounded-lg border border-border"><div className="min-w-[760px]"><div className="grid grid-cols-[42px_170px_180px_minmax(260px,1fr)_100px] gap-3 bg-surface-2 px-3 py-2 text-[10px] uppercase tracking-wide text-foreground-subtle"><span /><span>Assign camera</span><span>Clip</span><span>Path</span><span>Frames</span></div>{clips.map((clip, index) => <div key={`${clip.path}-${index}`} className="grid grid-cols-[42px_170px_180px_minmax(260px,1fr)_100px] items-center gap-3 border-t border-border-subtle px-3 py-2.5"><input type="checkbox" checked={clip.selected !== false} aria-label={`Use intrinsic clip ${clip.name}`} onChange={event => onChange(clips.map((item, itemIndex) => itemIndex === index ? { ...item, selected: event.target.checked } : item))} className="h-4 w-4 accent-[var(--primary)]" /><select className={inputClass} value={clip.cameraName} onChange={event => onChange(clips.map((item, itemIndex) => itemIndex === index ? { ...item, cameraName: event.target.value } : item))}><option value="">Choose…</option>{cameras.map(camera => <option key={camera} value={camera}>{camera}</option>)}</select><span className="truncate text-xs font-medium">{clip.name}</span><span className="truncate text-xs text-foreground-muted" title={clip.path}>{clip.path}</span><span className="text-xs text-foreground-muted">{clip.frameCount.toLocaleString()}</span></div>)}</div></div>;
}

function InlineWarning({ children }: { children: React.ReactNode }) { return <div className="mt-3 flex items-center gap-2 rounded-md bg-status-pending-bg px-3 py-2 text-xs text-status-pending"><CircleAlert className="h-4 w-4 shrink-0" />{children}</div>; }
function InfoNote({ icon, children, compact = false }: { icon: React.ReactNode; children: React.ReactNode; compact?: boolean }) { return <div className={`${compact ? '' : 'mt-4'} flex items-start gap-2 rounded-lg border border-border bg-surface-2 p-3 text-xs leading-5 text-foreground-muted`}><span className="mt-0.5 shrink-0 text-primary">{icon}</span><span>{children}</span></div>; }

function TargetGuide({ type }: { type: Exclude<TargetType, 'ground_array'> }) {
  return <div className="rounded-lg border border-border bg-surface-2 p-5"><div className="mb-4 flex items-center gap-2 text-xs font-medium">{type === 'cube' ? <Box className="h-4 w-4 text-primary" /> : <Grid3X3 className="h-4 w-4 text-primary" />}{type === 'cube' ? 'Rigid cube target' : 'Single planar target'}</div><div className="mx-auto grid aspect-[5/7] max-h-48 max-w-36 grid-cols-5 overflow-hidden border-4 border-white bg-white shadow-xl">{Array.from({ length: 35 }, (_, index) => <div key={index} className={(Math.floor(index / 5) + index) % 2 ? 'bg-white' : 'bg-foreground-faint'} />)}</div><p className="mt-4 text-center text-xs leading-5 text-foreground-muted">{type === 'cube' ? 'Attach all six labelled faces exactly as documented.' : 'At the shared extrinsic frame, lay the printed face upward.'}</p></div>;
}

function JobProgress({ job }: { job: CalibrationJob }) {
  return <div className="border-t border-border p-6" data-testid="calibration-job-status"><div className="mb-2 flex items-center justify-between gap-4 text-sm"><div className="flex items-center gap-2 font-medium">{job.status === 'completed' ? <Check className="h-4 w-4 text-status-completed" /> : job.status === 'failed' ? <CircleAlert className="h-4 w-4 text-status-failed" /> : <LoaderCircle className="h-4 w-4 animate-spin text-primary" />}{job.status === 'completed' ? 'Calibration complete' : job.status === 'failed' ? 'Calibration failed' : job.message}</div><span className="font-mono text-xs text-foreground-subtle">{Math.round(job.progress * 100)}%</span></div><div className="h-2 overflow-hidden rounded-full bg-surface-3"><div className={`h-full rounded-full transition-all duration-500 ${job.status === 'failed' ? 'bg-status-failed' : 'bg-primary'}`} style={{ width: `${Math.max(2, job.progress * 100)}%` }} /></div><p className={`mt-2 text-xs ${job.status === 'failed' ? 'text-status-failed' : 'text-foreground-subtle'}`}>{job.error || job.message}</p></div>;
}

function quality(camera: CameraResult) {
  if (camera.intrinsicSource === 'reused') return camera.anchorError <= 1.0
    ? { label: 'Good', className: 'bg-status-completed-bg text-status-completed' }
    : camera.anchorError <= 2.0
      ? { label: 'Review', className: 'bg-status-pending-bg text-status-pending' }
      : { label: 'Weak', className: 'bg-status-failed-bg text-status-failed' };
  if ((camera.intrinsicRms ?? Infinity) <= 0.8 && camera.anchorError <= 1.0 && (camera.coverage ?? 0) >= 0.35) return { label: 'Good', className: 'bg-status-completed-bg text-status-completed' };
  if ((camera.intrinsicRms ?? Infinity) <= 1.5 && camera.anchorError <= 2.0 && (camera.coverage ?? 0) >= 0.18) return { label: 'Review', className: 'bg-status-pending-bg text-status-pending' };
  return { label: 'Weak', className: 'bg-status-failed-bg text-status-failed' };
}

function Results({ jobId, result }: { jobId: string; result: CalibrationResult }) {
  return <section className="overflow-hidden rounded-xl border border-status-completed/25 bg-surface-1" data-testid="calibration-results"><div className="flex flex-col justify-between gap-4 border-b border-border px-6 py-5 sm:flex-row sm:items-center"><div><div className="flex items-center gap-2 text-sm font-semibold"><Check className="h-5 w-5 text-status-completed" />Calibration ready</div><p className="mt-1 break-all text-xs text-foreground-subtle">{result.outputPath}</p></div><a href={`/api/calibration/jobs/${jobId}/download`} className="mamma-cta inline-flex items-center justify-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground"><Download className="h-4 w-4" />Download YAML</a></div><div className="grid grid-cols-2 gap-px bg-border-subtle sm:grid-cols-4"><Metric label="Cameras" value={String(result.cameras.length)} /><Metric label="Extrinsic frames" value={result.anchorFrame == null ? 'best per camera' : `shared ${result.anchorFrame}`} /><Metric label="Target" value={result.targetType.replace('_', ' ')} /><Metric label="Units / up axis" value="metres / +Z" /></div><div className="flex items-start gap-2 border-t border-border bg-primary-muted/40 px-5 py-3 text-xs leading-5 text-foreground-muted"><CircleAlert className="mt-0.5 h-4 w-4 shrink-0 text-primary" /><span>Use this YAML as the capture calibration and enable <code className="rounded bg-surface-3 px-1 py-0.5 text-foreground">undistort: true</code> in the task preset.</span></div><div className="overflow-x-auto border-t border-border"><table className="w-full min-w-[880px] text-left text-xs"><thead className="bg-surface-2 text-[10px] uppercase tracking-wide text-foreground-subtle"><tr><th className="px-4 py-2.5">Camera</th><th>Quality</th><th>Intrinsics</th><th>Coverage</th><th>Intrinsic RMS</th><th>Frame</th><th>Extrinsic error</th><th>Corners</th></tr></thead><tbody>{result.cameras.map(camera => { const status = quality(camera); return <tr key={camera.name} className="border-t border-border-subtle"><td className="px-4 py-3 font-medium">{camera.name}</td><td><span className={`rounded-full px-2 py-1 text-[11px] font-medium ${status.className}`}>{status.label}</span></td><td>{camera.intrinsicSource === 'reused' ? 'existing file' : `${camera.views} views`}</td><td>{camera.coverage == null ? '—' : `${Math.round(camera.coverage * 100)}%`}</td><td>{camera.intrinsicRms == null ? '—' : `${camera.intrinsicRms.toFixed(3)} px`}</td><td>{camera.anchorFrame}</td><td>{camera.anchorError.toFixed(3)} px</td><td>{camera.anchorCorners} <span className="text-foreground-faint">({camera.anchorInliers} inliers)</span></td></tr>; })}</tbody></table></div><div className="grid gap-4 border-t border-border p-6 sm:grid-cols-2">{result.cameras.map(camera => <figure key={camera.name} className="overflow-hidden rounded-lg border border-border bg-surface-2"><img src={`/api/calibration/jobs/${jobId}/preview/${encodeURIComponent(camera.name)}`} alt={`${camera.name} extrinsic detection`} className="aspect-video w-full bg-black object-contain" /><figcaption className="flex items-center justify-between px-3 py-2 text-xs"><span className="font-medium">{camera.name}</span><span className="text-foreground-subtle">frame {camera.anchorFrame} · {camera.anchorCorners} corners</span></figcaption></figure>)}</div></section>;
}

function Metric({ label, value }: { label: string; value: string }) { return <div className="bg-surface-2/60 px-5 py-4"><div className="text-[10px] uppercase tracking-wide text-foreground-subtle">{label}</div><div className="mt-1 text-sm font-medium capitalize">{value}</div></div>; }
