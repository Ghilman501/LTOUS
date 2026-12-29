import { useState, useEffect, useCallback } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { Slider } from '@/components/ui/slider';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog';
import {
  ArrowLeft, Play, FastForward, Rewind, Pause, Target, FlagBanner, ArrowsClockwise,
  Download, FileVideo, CheckCircle
} from '@phosphor-icons/react';
import { toast } from 'sonner';
import { useAuth } from '@/context/AuthContext';
import UpgradeProModal from '@/components/UpgradeProModal';

const API = `${process.env.REACT_APP_BACKEND_URL}/api/v1`;
const ALGORITHMS = [
  { id: 'blue_guard', label: 'Blue Guard Tracking', desc: 'User method: HSV blue tracking + clean border' },
  { id: 'kalman', label: 'Kalman Filter', desc: 'Predictive motion smoothing' },
  { id: 'optical_flow', label: 'Optical Flow', desc: 'Pixel-level frame alignment' },
  { id: 'dis', label: 'Digital Image Stab.', desc: 'Real-time DIS pipeline' },
];

const EXPORT_FORMATS = ['mp4', 'mov', 'avi', 'webm', 'mkv'];

export default function StabilizeOnly() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const videoId = params.get('video');
  const { user, runPipelineWithQuota } = useAuth();
  const [showUpgradeModal, setShowUpgradeModal] = useState(false);

  const [algorithm, setAlgorithm] = useState('blue_guard');
  const [strength, setStrength] = useState([0.8]);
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

  useEffect(() => {
    if (!playing) return;
    const id = setInterval(() => {
      setCurrentFrame((f) => {
        if (f >= frameRange[1]) { setPlaying(false); return frameRange[1]; }
        return f + 2;
      });
    }, 60);
    return () => clearInterval(id);
  }, [playing, frameRange]);

  useEffect(() => {
    if (!processing) return;
    const id = setInterval(() => {
      setProgress((p) => {
        if (p >= 100) { setProcessing(false); return 100; }
        return p + 4;
      });
    }, 180);
    return () => clearInterval(id);
  }, [processing]);

  // Load video info
  useEffect(() => {
    if (!videoId || !user) return;
    loadVideoInfo();
  }, [videoId, user]);

  const loadVideoInfo = async () => {
    try {
      const { data } = await axios.get(`${API}/videos`, { withCredentials: true });
      const video = (data.videos || []).find(v => v.video_id === videoId);
      setVideoInfo(video);
    } catch (_) {
      // Video may not be in list yet, that's ok
    }
  };

  // Poll stabilization status (stops once completed/failed)
  useEffect(() => {
    if (!videoId || processing || stabilizeStatus?.status === 'completed' || stabilizeStatus?.status === 'failed') return;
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
          toast.success('Stabilization complete!');
        } else if (data.status === 'failed') {
          toast.error('Stabilization failed');
          setProcessing(false);
          setProgress(0);
        }
      } catch (_) {
        // Ignore polling errors
      }
    }, 2000);
    return () => clearInterval(interval);
  }, [videoId, processing, stabilizeStatus?.status]);

  const runStabilization = async () => {
    if (!videoId) {
      toast.error('Select a video from Stream Manager first');
      return;
    }
    try {
      // Check quota via pipeline endpoint (for free user limits)
      const quota = await runPipelineWithQuota({
        file: null,
        video_id: videoId,
        algorithm: algorithm,
        strength: strength[0],
      });
      if (!quota.allowed) {
        setShowUpgradeModal(true);
        toast.error(quota.message || 'Free trial limit reached (5/5). Upgrade to Pro!');
        return;
      }
    } catch (_) {
      // Quota check failed, proceed anyway
    }

    setProcessing(true);
    setProgress(0);
    try {
      await axios.post(`${API}/stabilize/${videoId}`, {}, { withCredentials: true });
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
      const link = document.createElement('a');
      link.href = url;
      link.download = stabilizedVideo?.filename || `stabilized_${videoId}.${exportFormat}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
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
    <div className="min-h-screen dark-workspace flex flex-col" style={{ backgroundColor: '#0E0E0E', fontFamily: 'Inter, sans-serif' }}>
      {/* Header */}
      <header className="border-b border-white/5 px-6 py-3 flex items-center justify-between" style={{ backgroundColor: '#0A0A0A' }}>
        <div className="flex items-center gap-4">
          <button
            data-testid="back-button"
            onClick={goBackToStreams}
            className="text-white/60 hover:text-white transition-colors flex items-center gap-2"
          >
            <ArrowLeft size={18} weight="bold" />
            <span className="text-sm">Streams</span>
          </button>
          <div className="text-white/30">›</div>
          <div>
            <div className="text-xs font-mono tracking-widest text-[#FF2E63]">// MODE</div>
            <div className="text-white font-bold">Video Stabilization Only</div>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <span className="text-xs text-white/40 font-mono">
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

      <div className="flex-1 flex">
        {/* Video Preview */}
        <main className="flex-1 p-6 flex flex-col">
          <div className="relative flex-1 rounded-2xl overflow-hidden border border-white/5 bg-black flex items-center justify-center" data-testid="stabilize-preview">
            {videoInfo ? (
              <video
                key={videoKey}
                src={`${API}/videos/${videoId}/stream`}
                className="w-full h-full object-cover"
                controls
              />
            ) : (
              <img
                src="https://images.pexels.com/photos/24244227/pexels-photo-24244227.jpeg"
                alt="Mission Footage"
                className="w-full h-full object-cover"
                style={{
                  transform: `translate(${Math.sin(currentFrame / 10) * (1 - strength[0]) * 12}px, ${Math.cos(currentFrame / 8) * (1 - strength[0]) * 8}px)`,
                  transition: 'transform 0.15s ease'
                }}
              />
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

          {/* Timeline / Frame Range */}
          <div className="mt-5 rounded-2xl border border-white/5 p-5" style={{ backgroundColor: '#0A0A0A' }} data-testid="timeline-section">
            <div className="flex items-center justify-between mb-3">
              <div>
                <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// TIMELINE</div>
                <div className="text-white text-sm font-bold">
                  Frame Range — <span className="font-mono text-[#FF6A2C]">{frameRange[0]}</span> to <span className="font-mono text-[#FF6A2C]">{frameRange[1]}</span>
                  <span className="text-white/40 ml-2">({frameRange[1] - frameRange[0]} frames)</span>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  data-testid="rewind-button"
                  onClick={() => setCurrentFrame(frameRange[0])}
                  className="p-2 rounded-lg bg-white/5 hover:bg-white/10 text-white transition-colors"
                >
                  <Rewind size={14} weight="fill" />
                </button>
                <button
                  data-testid="play-button"
                  onClick={() => setPlaying(!playing)}
                  className="p-2.5 rounded-lg text-white transition-colors"
                  style={{ background: 'linear-gradient(135deg, #FF1A8C 0%, #FF4500 100%)' }}
                >
                  {playing ? <Pause size={14} weight="fill" /> : <Play size={14} weight="fill" />}
                </button>
                <button
                  data-testid="forward-button"
                  onClick={() => setCurrentFrame(frameRange[1])}
                  className="p-2 rounded-lg bg-white/5 hover:bg-white/10 text-white transition-colors"
                >
                  <FastForward size={14} weight="fill" />
                </button>
                <button
                  data-testid="add-anchor-button"
                  onClick={addKeyframe}
                  className="ml-2 px-3 py-2 rounded-lg bg-white/5 hover:bg-white/10 text-white text-xs font-medium transition-colors flex items-center gap-1.5"
                >
                  <FlagBanner size={14} weight="fill" className="text-[#FF6A2C]" />
                  Add Anchor
                </button>
              </div>
            </div>

            <div className="relative pt-6 pb-4">
              {keyframes.map((k) => (
                <button
                  key={k}
                  data-testid={`anchor-${k}`}
                  onClick={() => removeKeyframe(k)}
                  className="absolute top-0 -translate-x-1/2 group"
                  style={{ left: `${(k / totalFrames) * 100}%` }}
                  title={`Click to remove anchor at frame ${k}`}
                >
                  <FlagBanner size={16} weight="fill" className="text-[#FF6A2C] hover:text-[#FF2E63] transition-colors" />
                  <span className="absolute -bottom-5 left-1/2 -translate-x-1/2 text-[10px] font-mono text-white/50 group-hover:text-white">{k}</span>
                </button>
              ))}
              <Slider
                data-testid="frame-range-slider"
                value={frameRange}
                onValueChange={setFrameRange}
                min={0}
                max={totalFrames}
                step={1}
                minStepsBetweenThumbs={10}
              />
              <div
                className="absolute top-6 -translate-x-1/2 pointer-events-none"
                style={{ left: `${(currentFrame / totalFrames) * 100}%` }}
              >
                <div className="w-0.5 h-6 bg-white" />
              </div>
            </div>

            <div className="mt-6">
              <div className="flex items-center justify-between mb-2">
                <span className="text-xs text-white/60 font-mono">SCRUB</span>
                <span className="text-xs text-white font-mono">Frame {currentFrame}</span>
              </div>
              <Slider
                data-testid="scrub-slider"
                value={[currentFrame]}
                onValueChange={(v) => setCurrentFrame(v[0])}
                min={frameRange[0]}
                max={frameRange[1]}
                step={1}
              />
            </div>
          </div>

          {/* Export Section */}
          {stabilizedVideo && (
            <div className="mt-6 rounded-2xl border border-[#FF2E63]/30 p-5 bg-[#FF2E63]/5">
              <div className="flex items-center justify-between mb-4">
                <div>
                  <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// EXPORT</div>
                  <h3 className="text-white font-bold text-lg">Stabilized Video Ready</h3>
                  <p className="text-white/60 text-sm mt-1">{stabilizedVideo.filename}</p>
                </div>
              <div className="flex items-center gap-2 text-xs text-white/60">
                <span className="flex items-center gap-1">
                  <FileVideo size={12} weight="bold" color="#FF2E63" />
                  STABILIZED
                </span>
              </div>

              {/* Stabilized Video Preview */}
              {stabilizedVideo && (
                <div className="mt-4 rounded-xl border border-white/10 p-4 bg-black/20">
                  <div className="relative h-32 rounded-lg overflow-hidden bg-black mb-3 flex items-center justify-center">
                    <video
                      key={videoKey}
                      src={`${API}/videos/${videoId}/stream`}
                      className="w-full h-full object-cover"
                      controls
                    />
                  </div>
                  <div className="text-xs text-white/60 font-mono text-center mb-2">
                    {stabilizedVideo.filename}
                  </div>
                </div>
              )}

              <div className="grid grid-cols-5 gap-2 mb-4">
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
        <aside className="w-80 border-l border-white/5 p-6 space-y-6 overflow-y-auto" style={{ backgroundColor: '#0A0A0A' }}>
          <div>
            <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// ALGORITHM</div>
            <h3 className="text-white font-bold text-base mb-4">Choose Stabilizer</h3>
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
                  <div className={`font-semibold text-sm ${algorithm === a.id ? 'text-[#FF6A2C]' : 'text-white'}`}>{a.label}</div>
                  <div className="text-xs text-white/50 mt-0.5">{a.desc}</div>
                </button>
              ))}
            </div>
          </div>

          <div className="h-px bg-white/5" />

          <div>
            <div className="text-xs font-mono tracking-widest text-[#FF6A2C] mb-1">// TUNING</div>
            <h3 className="text-white font-bold text-base mb-4">Stabilization Strength</h3>
            <div className="flex items-center justify-between mb-3">
              <span className="text-white/60 text-sm">Aggressiveness</span>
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
            <div className="flex justify-between text-[10px] text-white/40 font-mono mt-2">
              <span>Subtle</span>
              <span>Aggressive</span>
            </div>
          </div>

          <div className="h-px bg-white/5" />

          <div className="rounded-xl border border-white/10 bg-white/[0.02] p-4">
            <div className="text-xs font-mono tracking-widest text-white/40 mb-2">ANCHORS</div>
            <div className="text-2xl font-bold text-white font-mono">{keyframes.length}</div>
            <div className="text-xs text-white/50 mt-1">Click flag markers on the timeline to remove</div>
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
    </div>
  );
}
