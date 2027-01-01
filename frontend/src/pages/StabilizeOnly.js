import { useState, useEffect, useCallback, useRef } from 'react';
import UploadSpeedModal from '../components/UploadSpeedModal';
import { useNavigate, useSearchParams } from 'react-router-dom';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { Slider } from '@/components/ui/slider';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog';
import {
  ArrowLeft, Play, FastForward, Rewind, Pause, Target, FlagBanner, ArrowsClockwise,
  Download, FileVideo, CheckCircle, Upload, Gear
} from '@phosphor-icons/react';
import { toast } from 'sonner';
import { useAuth } from '@/context/AuthContext';
import UpgradeProModal from '@/components/UpgradeProModal';

const API = `${process.env.REACT_APP_BACKEND_URL}/api/v1`;
const ALGORITHMS = [
  { id: 'blue_guard', label: 'Blue Guard Tracking', desc: 'User method: HSV blue tracking + clean border' },
  { id: 'rootsift_mosaic', label: 'RootSIFT + ECC Mosaic', desc: 'YOLO person mask + RootSIFT/ECC + mosaic border' },
];

const EXPORT_FORMATS = ['mp4', 'mov', 'avi', 'webm', 'mkv'];

const PS_KEY = 'ltous_stabilize_state';
const readPS = () => { try { return JSON.parse(sessionStorage.getItem(PS_KEY) || 'null'); } catch (_) { return null; } };
const writePS = (patch) => { try { sessionStorage.setItem(PS_KEY, JSON.stringify({ ...(readPS() || {}), ...patch })); } catch (_) {} };

export default function StabilizeOnly() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const videoId = params.get('video') || readPS()?.videoId || null;
  const { user } = useAuth();
  const [showUpgradeModal, setShowUpgradeModal] = useState(false);
  const inputVideoRef = useRef(null);
  const outputVideoRef = useRef(null);
  const [isComparing, setIsComparing] = useState(false);
  const syncPlay = (restart) => {
    const a = inputVideoRef.current, b = outputVideoRef.current;
    if (!a || !b) return;
    if (!restart && (!a.paused || !b.paused)) { a.pause(); b.pause(); setIsComparing(false); return; }
    if (restart || a.ended || b.ended) { a.currentTime = 0; b.currentTime = 0; }
    else { try { b.currentTime = a.currentTime; } catch (_) {} }
    Promise.all([a.play().then(()=>1).catch(()=>0), b.play().then(()=>1).catch(()=>0)]).then(r=>setIsComparing(r.some(Boolean)));
  };

  const [algorithm, setAlgorithm] = useState(() => readPS()?.algorithm || 'blue_guard');
  const [strength, setStrength] = useState(() => Array.isArray(readPS()?.strength) ? readPS().strength : [0.8]);
  const [frameRange, setFrameRange] = useState([0, 600]);
  const [currentFrame, setCurrentFrame] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [progress, setProgress] = useState(0);
  const [keyframes, setKeyframes] = useState([]);
  const [stabilizeStatus, setStabilizeStatus] = useState(null);
  const [stabilizedVideo, setStabilizedVideo] = useState(null);
  const [exportFormat, setExportFormat] = useState('mp4');
  const [exporting, setExporting] = useState(false);
  const [videoInfo, setVideoInfo] = useState(null);
  const [videoKey, setVideoKey] = useState(0);
  const [videos, setVideos] = useState([]);
  const [uploading, setUploading] = useState(false);
  const [pendingUploadFiles, setPendingUploadFiles] = useState(null);
  const [showSettings, setShowSettings] = useState(false);
  const [themeMode, setThemeMode] = useState(() => {
    try {
      return localStorage.getItem('ltous_theme') || 'dark';
    } catch (_) {
      return 'dark';
    }
  });

  useEffect(() => {
    try {
      localStorage.setItem('ltous_theme', themeMode);
    } catch (_) {}
    document.documentElement.dataset.theme = themeMode;
    document.body.dataset.theme = themeMode;
  }, [themeMode]);

  const isLight = themeMode === 'light';

  useEffect(() => {
    if (!playing) return;
    const id = setInterval(() => {
      setCurrentFrame((f) => {
        if (f >= frameRange[1]) { setPlaying(false); return frameRange[1]; }
        return f + 2;
      });
    }, 60);
    return ( /* LTOUS_MOBILE_WRAP */) => clearInterval(id);
  }, [playing, frameRange]);

  useEffect(() => {
    if (!processing) return;
    // Fake animation while the backend reports the real stage. The polling effect
    // drives `progress` from the actual stage; this only keeps the bar moving
    // between poll ticks so it never looks frozen.
    const id = setInterval(() => {
      setProgress((p) => {
        if (p >= 99) return 99;
        return Math.min(99, p + 2);
      });
    }, 400);
    return () => clearInterval(id);
  }, [processing]);

  const loadVideos = async () => {
    if (!user) return;
    try {
      const { data } = await axios.get(`${API}/videos`, { withCredentials: true });
      setVideos(data.videos || []);
      return data.videos || [];
    } catch (_) {
      return [];
    }
  };

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const loadVideoInfo = async () => {
    try {
      const { data } = await axios.get(`${API}/videos`, { withCredentials: true });
      const video = (data.videos || []).find(v => v.video_id === videoId);
      setVideoInfo(video);
      if (video) {
        writePS({ videoId: video.video_id });
        if (video.stabilized_path) {
          setStabilizedVideo((prev) => prev || { video_id: video.video_id, filename: video.stabilized_filename || video.filename, path: video.stabilized_path });
          setProgress(100);
        }
      }
    } catch (_) {
      // Video may not be in list yet, that's ok
    }
  };

  // Load video info
  useEffect(() => {
    if (!videoId || !user) return;
    loadVideoInfo();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [videoId, user]);

  useEffect(() => { if (videoId) writePS({ videoId }); }, [videoId]);
  useEffect(() => { writePS({ algorithm, strength }); }, [algorithm, strength]);
  useEffect(() => {
    if (!videoId || !user) return;
    let cancelled = false;
    setStabilizedVideo(null); setStabilizeStatus(null); setProgress(0); setIsComparing(false);
    axios.get(`${API}/stabilize/${videoId}/status`, { withCredentials: true }).then(({ data }) => {
      if (cancelled) return;
      if (data?.status === 'completed' && data?.stabilized_path) {
        setStabilizeStatus(data);
        setStabilizedVideo({ video_id: videoId, filename: data.stabilized_filename, path: data.stabilized_path });
        setProgress(100); setVideoKey((k) => k + 1);
      } else if (data?.status === 'processing') {
        setStabilizeStatus(data); setProcessing(true);
      }
    }).catch(() => {});
    return () => { cancelled = true; };
  }, [videoId, user]);

  useEffect(() => {
    if (user) {
      loadVideos();
    }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  const handleVideoUpload = (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (file) setPendingUploadFiles([file]);
  };

  const confirmVideoUpload = async (speed = 1) => {
    const file = pendingUploadFiles?.[0];
    if (!file) return;
    setUploading(true);
    const tid = speed !== 1 ? toast.loading(`Applying ${speed}x speed & uploading...`) : null;
    try {
      const formData = new FormData();
      formData.append('file', file);
      formData.append('speed', String(speed));
      const { data } = await axios.post(`${API}/videos/upload`, formData, { withCredentials: true });
      const targetId = data?.video?.video_id;
      toast.success(speed !== 1 ? `Uploaded ${file.name} at ${speed}x` : `Uploaded ${file.name}`, tid ? { id: tid } : undefined);
      setPendingUploadFiles(null);
      if (targetId) { await loadVideos(); writePS({ videoId: targetId }); navigate(`/stabilize?video=${targetId}`); return; }
      const updatedVideos = await loadVideos();
      const newVideo = updatedVideos.find(v => v.filename === file.name);
      if (newVideo) {
        writePS({ videoId: newVideo.video_id });
        navigate(`/stabilize?video=${newVideo.video_id}`);
      }
    } catch (err) {
      if (tid) toast.dismiss(tid);
      setPendingUploadFiles(null);
      toast.error('Upload failed');
    } finally {
      setUploading(false);
    }
  };

  // Poll stabilization status (stops once completed/failed).
  // Runs whenever a job is in flight; keyed on `processing` + videoId so polling
  // starts immediately after the POST is fired (not one render late).
  useEffect(() => {
    if (!videoId || !processing) return;
    if (stabilizeStatus?.status === 'completed' || stabilizeStatus?.status === 'failed') return;
    const interval = setInterval(async () => {
      try {
        const { data } = await axios.get(`${API}/stabilize/${videoId}/status`, { withCredentials: true });
        setStabilizeStatus(data);
        if (data.status === 'completed' && data.stabilized_path) {
          setStabilizedVideo({
            video_id: videoId,
            filename: data.stabilized_filename,
            path: data.stabilized_path,
          });
          setVideoKey((k) => k + 1); // remount video element to load stabilized file
          loadVideoInfo(); // refresh video info so stream serves stabilized file
          setProcessing(false);
          setProgress(100);
          toast.success('Stabilization complete!');
        } else if (data.status === 'failed') {
          toast.error('Stabilization failed');
          setProcessing(false);
          setProgress(0);
        } else if (data.status === 'processing') {
          // Keep polling until the backend reports a terminal state
          setProgress((p) => Math.min(99, p + 4));
        }
      } catch (_) {
        // Ignore polling errors
      }
    }, 2000);
    return () => clearInterval(interval);
  }, [videoId, processing, stabilizeStatus?.status, loadVideoInfo]);

  const runStabilization = async () => {
    if (!videoId) {
      toast.error('Select a video from Stream Manager first');
      return;
    }
    setProcessing(false);
    setProgress(0);
    setStabilizeStatus(null);
    setStabilizedVideo(null);
    try {
      await axios.post(`${API}/stabilize/${videoId}`, { algorithm }, { params: { algorithm }, withCredentials: true });
      // Start polling only after the backend accepted the job.
      setProcessing(true);
    } catch (err) {
      toast.error('Stabilization job failed to start');
      setProcessing(false);
      setProgress(0);
    }
  };

  const addKeyframe = () => {
    if (keyframes.includes(currentFrame)) return;
    setKeyframes([...keyframes, currentFrame].sort((a, b) => a - b));
    toast.success(`Anchor set at frame ${currentFrame}`);
  };

  const removeKeyframe = (k) => setKeyframes(keyframes.filter(x => x !== k));

  const handleExport = async () => {
    if (!videoId) return;
    setExporting(true);
    try {
      const url = `${API}/stabilize/${videoId}/export?format=${encodeURIComponent(exportFormat)}`;
      const res = await axios.post(url, {}, { withCredentials: true, responseType: 'blob' });
      const blob = new Blob([res.data], { type: res.headers?.['content-type'] || 'application/octet-stream' });
      const blobUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = blobUrl;
      link.download = stabilizedVideo?.filename || `stabilized_${videoId}.${exportFormat}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(blobUrl);
      toast.success(`Exporting as .${exportFormat}`);
    } catch (err) {
      toast.error('Export failed');
    } finally {
      setExporting(false);
    }
  };

  const goBackToStreams = () => {
    navigate('/streams');
  };

  const totalFrames = 600;

  if (!user) {
    return null;
  }

  return (
    <div data-testid="stabilize-page" className={`h-screen overflow-hidden flex flex-col ${isLight ? 'bg-white text-black' : 'dark-workspace text-white'}`} style={{ backgroundColor: isLight ? '#FFFFFF' : '#0E0E0E', color: isLight ? '#000000' : '#FFFFFF', fontFamily: 'Inter, sans-serif' }}>
      {/* Header */}
      <header className={`shrink-0 border-b px-6 py-2.5 flex items-center justify-between ${isLight ? 'border-black/10' : 'border-white/5'}`} style={{ backgroundColor: isLight ? '#FFFFFF' : '#0A0A0A' }}>
        <div className="flex items-center gap-4">
          <button
            data-testid="back-button"
            onClick={goBackToStreams}
            className={`transition-colors flex items-center gap-2 ${isLight ? 'text-black/70 hover:text-black' : 'text-white/60 hover:text-white'}`}
          >
            <ArrowLeft size={18} weight="bold" />
            <span className="text-sm">Streams</span>
          </button>
          <div className="text-white/30">›</div>
          <div>
            <div className="text-xs font-mono tracking-widest text-[#FF2E63]">// MODE</div>
            <div className="font-bold ">Video Stabilization Only</div>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <span className={`text-xs font-mono ${isLight ? 'text-black/60' : 'text-white/40'}`}>
            {videoId ? `video_id: ${videoId.slice(0, 8)}…` : 'No video selected'}
          </span>
          {stabilizedVideo && (
            <Button
              data-testid="refresh-streams-button"
              onClick={() => {
                toast.success('Stabilized video saved to your library');
                navigate('/streams');
              }}
              size="sm"
              className="flex items-center gap-2"
            >
              <CheckCircle size={14} weight="bold" />
              Save to Library
            </Button>
          )}
          <div className="relative">
            <button
              type="button"
              data-testid="header-settings-btn"
              onClick={() => setShowSettings((s) => !s)}
              className={`p-2 rounded-lg border transition-colors ${
                isLight
                  ? 'border-black/15 text-black/80 hover:bg-black/5'
                  : 'border-white/10 text-white/70 hover:text-white hover:bg-white/10'
              }`}
              title="Appearance Settings"
            >
              <Gear size={18} weight="bold" />
            </button>
            {showSettings && (
              <div
                className={`absolute right-0 top-11 w-52 rounded-xl border shadow-2xl z-50 py-2 ${
                  isLight
                    ? 'bg-white border-black/15 text-black'
                    : 'bg-[#171717] border-white/15 text-white'
                }`}
              >
                <div className={`px-4 py-1.5 text-[10px] font-mono uppercase tracking-widest ${isLight ? 'text-black/50' : 'text-white/40'}`}>
                  Theme Mode
                </div>
                <button
                  type="button"
                  onClick={() => { setThemeMode('light'); setShowSettings(false); }}
                  className={`w-full text-left px-4 py-2 text-sm flex items-center justify-between ${
                    isLight ? 'bg-black/5 font-semibold text-black' : 'text-white/80 hover:bg-white/10'
                  }`}
                >
                  <span>Light Mode</span>
                  {isLight && <span>✓</span>}
                </button>
                <button
                  type="button"
                  onClick={() => { setThemeMode('dark'); setShowSettings(false); }}
                  className={`w-full text-left px-4 py-2 text-sm flex items-center justify-between ${
                    !isLight ? 'bg-white/10 font-semibold text-white' : 'text-black/80 hover:bg-black/5'
                  }`}
                >
                  <span>Dark Mode</span>
                  {!isLight && <span>✓</span>}
                </button>
              </div>
            )}
          </div>
          <Button
            data-testid="run-stabilize-button"
            onClick={runStabilization}
            disabled={processing || !videoId}
            className="rounded-lg text-white font-semibold pill-lift disabled:opacity-50"
            style={{ background: 'linear-gradient(135deg, #FF1A8C 0%, #FF4500 100%)' }}
          >
            {processing ? (
              <>
                <ArrowsClockwise size={16} weight="bold" className="mr-2 animate-spin" />
                {Math.round(progress)}%
              </>
            ) : (
              <>
                <Target size={16} weight="bold" className="mr-2" />
                Run Stabilization
              </>
            )}
          </Button>
        </div>
      </header>

      <div className="flex-1 min-h-0 flex overflow-hidden">
        {/* Video Preview */}
        <main className="flex-1 min-w-0 min-h-0 p-4 flex flex-col gap-3 overflow-y-auto">
          <div className="relative flex-1 min-h-[180px] rounded-2xl overflow-hidden border border-white/5 bg-black flex items-center justify-center" data-testid="stabilize-preview">
            {videoInfo ? (
              <div className="absolute inset-0 z-30 flex flex-col bg-black min-h-0"><div className="flex-1 min-h-0 grid grid-cols-1 sm:grid-cols-2 divide-y sm:divide-y-0 sm:divide-x divide-white/15 bg-black"><div className="relative min-h-0 min-w-0 bg-black flex items-center justify-center overflow-hidden"><span className="pointer-events-none absolute top-2 left-2 z-10 px-2 py-0.5 rounded bg-black/75 border border-white/15 text-[10px] font-semibold text-white/90 uppercase">Input Video</span><video
 key={videoId}
 src={`${API}/videos/${videoId}/stream?variant=original`}
 
 controls preload="metadata" className="w-full h-full object-contain bg-black" ref={inputVideoRef} onEnded={()=>setIsComparing(false)} onPause={()=>setIsComparing(false)} /></div><div className="relative min-h-0 min-w-0 bg-black flex items-center justify-center overflow-hidden"><span className="pointer-events-none absolute top-2 left-2 z-10 px-2 py-0.5 rounded bg-black/75 border border-white/15 text-[10px] font-semibold text-[#FF6A2C] uppercase">Output Video</span>{Boolean(stabilizedVideo) ? (<video ref={outputVideoRef} src={`${API}/videos/${videoId}/stream?variant=${stabilizedVideo ? 'stabilized' : 'original'}&t=${videoKey}`} controls preload="metadata" onEnded={()=>setIsComparing(false)} onPause={()=>setIsComparing(false)} className="w-full h-full object-contain bg-black" />) : (<div className="text-center px-4 text-xs text-white/40">Output video will appear here after processing</div>)}</div></div><div className="shrink-0 px-3 py-1.5 bg-[#0A0A0A] border-t border-white/10 flex items-center justify-between gap-2"><span className="text-[11px] font-mono text-white/50 truncate">Side-by-Side Comparison</span><div className="flex items-center gap-2 shrink-0"><button type="button" data-testid="compare-restart-button" disabled={!(Boolean(stabilizedVideo))} onClick={()=>syncPlay(true)} className="px-2.5 py-1 rounded-md border border-white/15 text-[11px] font-semibold text-white/80 hover:bg-white/10 disabled:opacity-40 disabled:cursor-not-allowed">Restart Both</button><button type="button" data-testid="compare-play-button" disabled={!(Boolean(stabilizedVideo))} onClick={()=>syncPlay(false)} className="px-3 py-1 rounded-md bg-[#FF2E63] hover:bg-[#FF2E63]/90 text-[11px] font-bold text-white disabled:opacity-40 disabled:cursor-not-allowed">{isComparing ? "Pause Both" : "Compare / Play Both"}</button></div></div></div>
            ) : (
              <label className="cursor-pointer flex flex-col items-center justify-center h-full w-full p-6">
                <input
                  type="file"
                  accept="video/*"
                  onChange={handleVideoUpload}
                  className="hidden"
                />
                <div className="w-48 h-48 rounded-2xl border-2 border-dashed border-white/15 hover:border-[#FF2E63] flex flex-col items-center justify-center gap-3 transition-colors">
                  <Upload size={32} weight="bold" className="text-white" />
                  {uploading ? (
                    <div className="font-bold  animate-pulse">Uploading…</div>
                  ) : (
                    <div className="font-bold ">Click to upload</div>
                  )}
                  <div className="text-white/40 text-sm">or, drag and drop a file here</div>
                </div>
              </label>
            )}
            {/* Stabilization grid */}
            <svg className="absolute inset-0 w-full h-full pointer-events-none" style={{ opacity: 0.12 }}>
              <defs>
                <pattern id="stabgrid" width="60" height="60" patternUnits="userSpaceOnUse">
                  <path d="M 60 0 L 0 0 0 60" fill="none" stroke="#FF2E63" strokeWidth="0.5" />
                </pattern>
              </defs>
              <rect width="100%" height="100%" fill="url(#stabgrid)" />
            </svg>
            {/* HUD */}
            <div className="absolute top-4 left-4 backdrop-blur-md bg-black/70 px-3 py-2 rounded-lg text-white font-mono text-xs border border-white/10">
              FRAME {currentFrame} / {totalFrames}
            </div>
            <div className="absolute top-4 right-4 backdrop-blur-md bg-black/70 px-3 py-2 rounded-lg font-mono text-xs border border-white/10 flex items-center gap-2">
              <span className="text-white/60">ALGO:</span>
              <span className="text-[#FF6A2C] font-bold uppercase">{algorithm.replace('_', ' ')}</span>
            </div>
            <div className="absolute bottom-4 left-4 backdrop-blur-md bg-black/70 px-3 py-2 rounded-lg font-mono text-xs border border-white/10">
              <span className="text-white/60">STRENGTH:</span>
              <span className="text-[#FF2E63] font-bold ml-2">{strength[0].toFixed(2)}</span>
            </div>
            {processing && (
              <div className="absolute bottom-4 right-4 backdrop-blur-md bg-black/80 px-4 py-2 rounded-lg border border-[#FF2E63]/50">
                <div className="flex items-center gap-2 text-xs text-white font-mono">
                  <span className="inline-block w-2 h-2 rounded-full bg-[#FF2E63] animate-pulse" />
                  PROCESSING {Math.round(progress)}%
                </div>
              </div>
            )}
          </div>

          {/* Export Section */}
          {stabilizedVideo && (
            <div className="mt-6 rounded-2xl border border-[#FF2E63]/30 p-5 bg-[#FF2E63]/5">
              <div className="flex items-center justify-between mb-4">
                <div>
                  <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// EXPORT</div>
                  <h3 className="font-bold  text-lg">Stabilized Video Ready</h3>
                  <p className="text-white/60 text-sm mt-1">{stabilizedVideo.filename}</p>
                </div>
                <div className="flex items-center gap-2 text-xs text-white/60">
                  <span className="flex items-center gap-1">
                    <FileVideo size={12} weight="bold" color="#FF2E63" />
                    STABILIZED
                  </span>
                </div>
              </div>

              {/* Stabilized Video Preview */}
              <div className="mb-4 rounded-xl border border-white/10 p-4 bg-black/20">
                <div className="relative h-24 rounded-lg overflow-hidden bg-black mb-2 flex items-center justify-center">
                  <video
                    key={videoKey}
                    src={`${API}/videos/${videoId}/stream?variant=${stabilizedVideo ? 'stabilized' : 'original'}&t=${videoKey}`}
                    className="w-full h-full object-cover"
                    controls preload="metadata" />
                </div>
                <div className="text-xs text-white/60 font-mono text-center">
                  {stabilizedVideo.filename}
                </div>
              </div>

              <div className="grid grid-cols-1 lg:grid-cols-5 gap-2 mb-4">
                {EXPORT_FORMATS.map(f => (
                  <button
                    key={f}
                    data-testid={`export-format-${f}`}
                    onClick={() => setExportFormat(f)}
                    className={`py-2.5 rounded-xl font-bold text-xs uppercase transition-all ${
                      exportFormat === f ? 'bg-[#FF2E63] text-white' : 'bg-white/5 text-white/60 hover:bg-white/10'
                    }`}
                  >
                    {f}
                  </button>
                ))}
              </div>
              <Button
                data-testid="export-button"
                onClick={handleExport}
                disabled={exporting}
                className="w-full h-12 rounded-full bg-[#FF2E63] text-white hover:bg-[#FF2E63]/90 font-bold transition-all flex items-center justify-center gap-2"
              >
                {exporting ? <ArrowsClockwise size={16} weight="bold" className="animate-spin" /> : <Download size={16} weight="bold" />}
                {exporting ? 'Exporting…' : `Export as .${exportFormat}`}
              </Button>
            </div>
          )}
        </main>

        {/* Controls Panel */}
        <aside className={`w-80 shrink-0 min-h-0 border-l p-4 space-y-4 overflow-y-auto ${isLight ? 'border-black/10' : 'border-white/5'}`} style={{ backgroundColor: isLight ? '#FFFFFF' : '#0A0A0A' }}>
          <div>
            <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// ALGORITHM</div>
            <h3 className="font-bold  text-base mb-4">Choose Stabilizer</h3>
            <div className="space-y-2">
              {ALGORITHMS.map(a => (
                <button
                  key={a.id}
                  data-testid={`algo-${a.id}`}
                  onClick={() => setAlgorithm(a.id)}
                  className={`w-full text-left p-3 rounded-xl border transition-all ${
                    algorithm === a.id
                      ? 'border-[#FF2E63] bg-[#FF2E63]/10'
                      : 'border-white/10 bg-white/[0.02] hover:border-white/20'
                  }`}
                >
                  <div className={`font-semibold text-sm ${algorithm === a.id ? 'text-[#FF6A2C]' : (isLight ? 'text-black' : 'text-white')}`}>{a.label}</div>
                  <div className="text-xs text-white/50 mt-0.5">{a.desc}</div>
                </button>
              ))}
            </div>
          </div>

          <div className={`h-px ${isLight ? 'bg-black/10' : 'bg-white/5'}`} />

          <div>
            <div className="text-xs font-mono tracking-widest text-[#FF6A2C] mb-1">// TUNING</div>
            <h3 className="font-bold  text-base mb-4">Stabilization Strength</h3>
            <div className="flex items-center justify-between mb-3">
              <span className={`text-sm ${isLight ? 'text-black/70' : 'text-white/60'}`}>Aggressiveness</span>
              <span className="text-[#FF2E63] font-mono text-sm">{strength[0].toFixed(2)}</span>
            </div>
            <Slider
              data-testid="strength-slider"
              value={strength}
              onValueChange={setStrength}
              min={0}
              max={1}
              step={0.05}
            />

          </div>



          {stabilizedVideo ? (
            <Button
              data-testid="goto-analysis"
              onClick={() => navigate(`/analysis${videoId ? `?video=${videoId}` : ''}`)}
              variant="ghost"
              className="w-full text-white/70 hover:text-white hover:bg-white/5 rounded-xl border border-white/10"
            >
              View Analysis Graphs →
            </Button>
          ) : (
            <Button
              data-testid="goto-analysis"
              onClick={() => navigate(`/analysis${videoId ? `?video=${videoId}` : ''}`)}
              variant="ghost"
              disabled={!stabilizedVideo}
              className="w-full text-white/40 hover:text-white hover:bg-white/5 rounded-xl border border-white/10 opacity-50"
            >
              View Analysis Graphs →
            </Button>
          )}
        </aside>
      </div>

      <UpgradeProModal
        open={showUpgradeModal}
        onOpenChange={setShowUpgradeModal}
        reason="limit"
      />
          <UploadSpeedModal open={Boolean(pendingUploadFiles?.length)} files={pendingUploadFiles} uploading={uploading} onCancel={() => setPendingUploadFiles(null)} onConfirm={confirmVideoUpload} />
    </div>
  );
}
