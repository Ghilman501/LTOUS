import { useMemo, useState, useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { Slider } from '@/components/ui/slider';
import { Switch } from '@/components/ui/switch';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog';
import { LineChart, Line, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer } from 'recharts';
import {
  Upload, Download, Sparkle, ChartLine, Cpu, Target, Crosshair, Eye, Database,
  Anchor, Export, MagnifyingGlass, Gear, Share, ChatCircle, FileVideo, Clock, Trash, Play
} from '@phosphor-icons/react';

import { toast } from 'sonner';
import UpgradeProModal from '@/components/UpgradeProModal';


const SIDEBAR_MODULES = [
  { id: 'ai', label: 'AI', icon: Sparkle, route: '/ai-query' },
  { id: 'data', label: 'Streams', icon: ChartLine, route: '/streams' },
  { id: 'model', label: 'Model', icon: Cpu, route: null },
  { id: 'stab', label: 'Stabilize', icon: Target, route: '/stabilize' },
  { id: 'detect', label: 'Detection', icon: Eye, route: '/detection' },
  { id: 'track', label: 'Tracking', icon: Crosshair, route: null },
  { id: 'telem', label: 'Telemetry', icon: Database, route: null },
  { id: 'analysis', label: 'Analysis', icon: Anchor, route: '/analysis' },
  { id: 'export', label: 'Export', icon: Export, route: null },
];

const API = `${process.env.REACT_APP_BACKEND_URL}/api/v1`;

export default function Dashboard() {
  const navigate = useNavigate();
  const { user, logout, runPipelineWithQuota } = useAuth();
  const [showUpgradeModal, setShowUpgradeModal] = useState(false);
  const [upgradeReason, setUpgradeReason] = useState('manual');
  const [videoFile, setVideoFile] = useState(null);
  const [videoPreviewUrl, setVideoPreviewUrl] = useState(null);
  const [videoId, setVideoId] = useState(null);
  const [totalFrames, setTotalFrames] = useState(600);
  const [currentFrame, setCurrentFrame] = useState(0);
  const [videoRef, setVideoRef] = useState(null);
  const [showTelemetry, setShowTelemetry] = useState(false);
  const [telemetryData, setTelemetryData] = useState(null);
  const [chartData, setChartData] = useState(null);
  const [confidenceThreshold, setConfidenceThreshold] = useState([0.7]);
  const [iouThreshold, setIouThreshold] = useState([0.5]);
  const [disStrength, setDisStrength] = useState([0.8]);
  const [kalmanEnabled, setKalmanEnabled] = useState(true);
  const [opticalFlowEnabled, setOpticalFlowEnabled] = useState(true);
  const [processing, setProcessing] = useState(false);
  const [activeModule, setActiveModule] = useState('ai');
  const [frameRange, setFrameRange] = useState([0, 600]);
  const [videos, setVideos] = useState([]);
  const [videosLoading, setVideosLoading] = useState(false);
  const [videoThumbnails, setVideoThumbnails] = useState({});
  const [showSavePrompt, setShowSavePrompt] = useState(false);
  const [showSettings, setShowSettings] = useState(false);
  const [darkMode, setDarkMode] = useState(true);
  const [pendingVideo, setPendingVideo] = useState(null);

  const mockTelemetry = useMemo(() => {
    return {
      frame_drop_rate: 3.2,
    };
  }, []);


  const mockCharts = useMemo(() => {
    const jitter_data = Array.from({ length: 40 }).map((_, i) => {
      const frame = i * 15;
      const before = 1.5 + Math.sin(i / 4) * 1.2 + (i % 7) * 0.08;
      const after = 0.7 + Math.cos(i / 5) * 0.6 + (i % 9) * 0.05;
      return { frame, before: Number(before.toFixed(2)), after: Number(after.toFixed(2)) };
    });

    const classes = ['Person', 'Vehicle', 'Drone', 'Object'];
    const detection_data = classes.map((c, idx) => ({
      class: c,
      count: [42, 19, 11, 27][idx] ?? 0,
    }));

    return { jitter_data, detection_data };
  }, []);

  useEffect(() => {
    if (user) {
      loadVideos();
    }
  }, [user]);

  const loadVideos = async () => {
    if (!user) return;
    setVideosLoading(true);
    try {
      const { data } = await axios.get(`${API}/videos`, { withCredentials: true });
      setVideos(data.videos || []);
      loadThumbnails(data.videos || []);
    } catch (_) {
      setVideos([]);
    } finally {
      setVideosLoading(false);
    }
  };

  const loadThumbnails = async (videoList) => {
    const newThumbnails = {};
    for (const video of videoList) {
      try {
        const res = await axios.get(`${API}/videos/${video.video_id}/thumbnail`, {
          withCredentials: true,
          responseType: 'blob',
        });
        const url = URL.createObjectURL(res.data);
        newThumbnails[video.video_id] = url;
      } catch (_) {
        // Fallback to generic icon if thumbnail fails
      }
    }
    setVideoThumbnails(newThumbnails);
  };

  const loadVideoFromStream = async (video) => {
    try {
      const res = await axios.get(`${API}/videos/${video.video_id}/stream`, {
        withCredentials: true,
        responseType: 'blob',
      });
      const url = URL.createObjectURL(res.data);
      setVideoFile(video.filename);
      setVideoPreviewUrl(url);
      setVideoId(video.video_id);
      setProcessing(false);
      setTotalFrames(600);
      setFrameRange([0, 600]);
      setCurrentFrame(120);
      setPendingVideo(null);
    } catch (_) {
      toast.error('Failed to load video');
      setPendingVideo(null);
    }
  };

  const handleLibraryVideoClick = (video) => {
    if (videoFile && video.video_id !== videoId) {
      setPendingVideo(video);
      setShowSavePrompt(true);
    } else {
      loadVideoFromStream(video);
    }
  };

  const confirmSwitchVideo = () => {
    if (videoPreviewUrl) {
      URL.revokeObjectURL(videoPreviewUrl);
    }
    loadVideoFromStream(pendingVideo);
    setShowSavePrompt(false);
  };

  const discardCurrentVideo = () => {
    if (videoPreviewUrl) {
      URL.revokeObjectURL(videoPreviewUrl);
    }
    setVideoFile(null);
    setVideoPreviewUrl(null);
    setVideoId(null);
    setProcessing(false);
    setFrameRange([0, 600]);
    setCurrentFrame(120);
    setTotalFrames(600);
    setPendingVideo(null);
    setShowSavePrompt(false);
  };

  const handleVideoUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;

    try {
      // Upload only (reserve quota). Pipeline runs when user clicks "Run Pipeline".
      const formData = new FormData();
      formData.append('file', file);
      const { data } = await axios.post(`${API}/videos/upload`, formData, { withCredentials: true });
      const uploaded = data.video;

      setVideoFile(uploaded?.filename || file.name);
      setVideoPreviewUrl(URL.createObjectURL(file));
      setVideoId(uploaded?.video_id || null);
      setProcessing(false);
      setTotalFrames(600);
      setFrameRange([0, 600]);
      setCurrentFrame(0);
      toast.success('Video uploaded. Click "Run Pipeline" to stabilize + detect.');
      loadVideos();
    } catch (err) {
      const detail = err?.response?.data?.detail;
      const msg = typeof detail === 'string' ? detail : detail?.message;
      if (detail?.code === 'FREE_LIMIT_REACHED') {
        setUpgradeReason('limit');
        setShowUpgradeModal(true);
      }
      toast.error(msg || 'Upload failed');
    } finally {
      e.target.value = '';
    }
  };

  const loadTelemetryData = async () => {
    if (!videoId) {
      toast.error('Upload a video first to see telemetry');
      return;
    }

    setTelemetryData(mockTelemetry);
    setChartData(mockCharts);
    setShowTelemetry(true);
  };

  const pollPipelineStatus = async (id) => {
    for (let i = 0; i < 600; i++) { // up to ~20 min
      await new Promise((r) => setTimeout(r, 2000));
      const { data } = await axios.get(`${API}/stabilize/${id}/status`, { withCredentials: true });
      if (data.status === 'completed') return data;
      if (data.status === 'failed') throw new Error(data.error || 'Pipeline failed');
    }
    throw new Error('Pipeline timed out');
  };

  const handleRunPipeline = async () => {
    if (!videoId) {
      toast.error('Upload a video first');
      return;
    }
    setProcessing(true);
    try {
      await axios.post(`${API}/stabilize/${videoId}`, null, {
        withCredentials: true,
        params: { confidence: confidenceThreshold[0], iou: iouThreshold[0] },
      });
      toast.success('Pipeline started: stabilizing then detecting…');
      await pollPipelineStatus(videoId);
      // Reload the processed (stabilized+detected) video into the player
      const res = await axios.get(`${API}/videos/${videoId}/stream`, {
        withCredentials: true,
        responseType: 'blob',
      });
      const url = URL.createObjectURL(res.data);
      if (videoPreviewUrl) URL.revokeObjectURL(videoPreviewUrl);
      setVideoPreviewUrl(url);
      toast.success('Pipeline complete — stabilized & detected video ready');
      loadVideos();
    } catch (err) {
      const msg = err?.response?.data?.detail || err?.message || 'Pipeline failed';
      toast.error(typeof msg === 'string' ? msg : 'Pipeline failed');
    } finally {
      setProcessing(false);
    }
  };

  const handleModuleClick = (mod) => {
    setActiveModule(mod.id);
    if (mod.id === 'telem') {
      loadTelemetryData();
      return;
    }
    if (mod.route) {
      navigate(mod.route + (videoId ? `?video=${videoId}` : ''));
    }
  };

  return (
    <div className="min-h-screen dark-workspace flex" style={{ backgroundColor: darkMode ? '#0E0E0E' : '#FFFFFF', fontFamily: 'Inter, sans-serif', color: darkMode ? '#FFFFFF' : '#000000' }}>
      {/* Sidebar */}
      <aside className="w-24 border-r border-white/5 flex flex-col items-center py-5 gap-1 sticky top-0 h-screen" style={{ backgroundColor: '#0A0A0A' }}>
        <div className="w-9 h-9 rounded-lg fluid-gradient-static mb-4" data-testid="sidebar-logo" />
        {SIDEBAR_MODULES.map((mod) => {
          const Icon = mod.icon;
          return (
            <button
              key={mod.id}
              data-testid={`sidebar-${mod.id}`}
              onClick={() => handleModuleClick(mod)}
              className={`w-full flex flex-col items-center gap-1.5 py-3 transition-colors ${
                activeModule === mod.id ? 'text-white' : 'text-white/50 hover:text-white/90'
              }`}
            >
              <div className={`p-2 rounded-lg transition-colors ${activeModule === mod.id ? 'bg-white/10' : ''}`}>
                <Icon size={22} weight={activeModule === mod.id ? 'fill' : 'regular'} />
              </div>
              <span className="text-[11px] font-medium">{mod.label}</span>
            </button>
          );
        })}
        <button
          data-testid="sidebar-search"
          className="mt-auto p-2 rounded-lg text-white/50 hover:text-white hover:bg-white/10 transition-colors"
          title="Search"
        >
          <MagnifyingGlass size={20} weight="bold" />
        </button>
      </aside>

      {/* Main Content */}
      <div className="flex-1 flex flex-col">
        {/* Header */}
        <header className="border-b border-white/5 px-6 py-3 flex items-center justify-between" style={{ backgroundColor: '#0A0A0A' }}>
          <div className="flex items-center gap-4">
            <button className="text-white/60 hover:text-white text-sm flex items-center gap-1.5">
              <span className="text-white/40">New Folder</span>
              <span className="text-white/30">›</span>
              <span className="text-white" data-testid="dashboard-video-name">
                {videoFile ? videoFile.name : 'Untitled Mission'}
              </span>
            </button>
            <span className="text-xs text-white/40 font-mono">
              {processing ? '· Processing 30 FPS' : '· Ready'}
            </span>
          </div>

          <div className="flex items-center gap-3">
            {user?.plan_type === 'pro' ? (
              <span
                data-testid="plan-status-badge"
                className="px-3 py-1.5 rounded-full text-xs font-mono font-semibold text-white"
                style={{ background: 'linear-gradient(135deg, #FF1A8C 0%, #FF4500 100%)' }}
              >
                Pro Plan: Unlimited
              </span>
            ) : (
              <button
                type="button"
                data-testid="plan-status-badge"
                onClick={() => {
                  setUpgradeReason((user?.videos_used ?? 0) >= (user?.free_video_limit ?? 5) ? 'limit' : 'manual');
                  setShowUpgradeModal(true);
                }}
                className="px-3 py-1.5 rounded-full text-xs font-mono font-semibold border border-white/15 bg-white/5 text-white/90 hover:border-[#FF2E63] transition-colors"
                title="Click to upgrade to Pro"
              >
                Free Trial: {user?.videos_used ?? 0}/{user?.free_video_limit ?? 5} videos used
              </button>
            )}
            <span className="text-xs text-white/40 hidden sm:inline">Last edited 3 minutes ago</span>
            <button data-testid="header-chat-btn" className="p-2 text-white/60 hover:text-white transition-colors">
              <ChatCircle size={18} weight="regular" />
            </button>
            <button data-testid="header-settings-btn" onClick={() => setShowSettings(!showSettings)} className="p-2 text-white/60 hover:text-white transition-colors relative">
              <Gear size={18} weight="regular" />
              {showSettings && (
                <div className="absolute right-0 top-10 w-48 rounded-xl border border-white/10 bg-[#1a1a1a] shadow-xl z-50 py-2">
                  <button onClick={() => { setDarkMode(!darkMode); setShowSettings(false); }} className="w-full text-left px-4 py-2 text-sm text-white/80 hover:bg-white/10 transition-colors">
                    {darkMode ? 'Switch to Light Mode' : 'Switch to Dark Mode'}
                  </button>
                  <button onClick={() => { window.location.reload(); }} className="w-full text-left px-4 py-2 text-sm text-white/80 hover:bg-white/10 transition-colors">
                    Refresh App
                  </button>
                </div>
              )}
            </button>
            <Button data-testid="header-share-btn" variant="ghost" className="text-white/80 hover:text-white hover:bg-white/10 rounded-lg gap-1.5">
              <Share size={16} weight="bold" />
              Share
            </Button>
            <Button
              data-testid="export-data-button"
              className="rounded-lg text-white font-semibold pill-lift"
              style={{
                background: 'linear-gradient(135deg, #FF1A8C 0%, #FF4500 100%)',
              }}
            >
              <Download size={16} weight="bold" className="mr-2" />
              Export Project
            </Button>
            <button
              data-testid="logout-button"
              onClick={logout}
              className="ml-1 w-9 h-9 rounded-full bg-gradient-to-br from-[#FF1A8C] to-[#FF4500] text-white text-xs font-bold flex items-center justify-center"
              title="Logout"
            >
              {(user?.name || 'U').slice(0,1).toUpperCase()}
            </button>
          </div>
        </header>

        {/* Workspace */}
        <div className="flex-1 flex">
          {/* Video Player Area */}
          <main className="flex-1 p-6 flex flex-col">
            <div className="relative flex-1 rounded-2xl overflow-hidden border border-white/5 bg-black flex items-center justify-center" data-testid="video-workspace">
              {!videoFile ? (
                <div className="flex flex-col lg:flex-row items-center gap-12 p-12">
                  <div className="text-center lg:text-left max-w-xs">
                    <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-2">// READY</div>
                    <h2 className="text-2xl font-bold text-white">Start with a mission video</h2>
                    <p className="text-white/50 text-sm mt-2">Or paste a video URL to begin analysis</p>
                    <div className="flex gap-2 mt-5 flex-wrap">
                      {['21:9', '16:9', '1:1', '4:5', '9:16'].map(r => (
                        <button key={r} className="px-3 py-2 rounded-lg bg-white/5 hover:bg-white/10 text-white/70 text-xs font-mono transition-colors">
                          {r}
                        </button>
                      ))}
                    </div>
                  </div>
                  <label className="cursor-pointer">
                    <input
                      type="file"
                      accept="video/*"
                      onChange={handleVideoUpload}
                      className="hidden"
                      data-testid="video-upload-input"
                    />
                    <div className="w-80 h-56 rounded-2xl border-2 border-dashed border-white/15 hover:border-[#FF2E63] flex flex-col items-center justify-center gap-3 transition-colors">
                      <Upload size={32} weight="bold" className="text-white" />
                      <div className="text-white font-bold">Click to upload</div>
                      <div className="text-white/40 text-sm">or, drag and drop a file here</div>
                    </div>
                  </label>
                  
                </div>
              ) : (
                <div className="relative w-full h-full">
                  <video
                    ref={(el) => setVideoRef(el)}
                    src={videoPreviewUrl}
                    className="w-full h-full object-cover"
                    controls
                    autoPlay
                    muted
                    onLoadedMetadata={() => {
                      if (videoRef) {
                        const duration = videoRef.duration;
                        const estimatedFrames = Math.max(Math.round(duration * 30), 1);
                        setTotalFrames(estimatedFrames);
                        setCurrentFrame(0);
                      }
                    }}
                    onTimeUpdate={() => {
                      if (videoRef && totalFrames > 0) {
                        const progress = videoRef.currentTime / videoRef.duration;
                        const frame = Math.round(progress * (totalFrames - 1));
                        setCurrentFrame(frame);
                      }
                    }}
                  />
                  <button
                    onClick={() => navigate(`/analysis?video=${videoId}`)}
                    className="absolute bottom-6 right-6 z-20 flex items-center gap-2 px-4 py-2 rounded-full bg-black/70 backdrop-blur-md text-white hover:bg-white/10 border border-white/20 transition-colors"
                  >
                    <Play size={14} weight="bold" />
                    Analyze Telemetry
                  </button>
                  {processing && (
                    <>
                      {/* Active Bounding Box */}
                      <div
                        className="absolute top-[28%] left-[34%] w-48 h-48 border-2 border-[#FF2E63]"
                        style={{ boxShadow: '0 0 25px rgba(255,46,99,0.7)' }}
                        data-testid="tracking-bounding-box"
                      >
                        <div className="absolute -top-8 left-0 text-white text-xs font-mono font-bold backdrop-blur-md bg-[#FF2E63] px-3 py-1 rounded">
                          Target [ID_01] — 94%
                        </div>
                      </div>
                      {/* Secondary detection */}
                      <div
                        className="absolute top-[55%] left-[60%] w-24 h-24 border-2 border-[#FF6A2C]"
                        style={{ boxShadow: '0 0 18px rgba(255,106,44,0.6)' }}
                      >
                        <div className="absolute -top-7 left-0 text-white text-[10px] font-mono font-bold backdrop-blur-md bg-[#FF6A2C] px-2 py-0.5 rounded">
                          [ID_02] — 87%
                        </div>
                      </div>
                      {/* Stabilization Grid */}
                      <svg className="absolute inset-0 w-full h-full pointer-events-none" style={{ opacity: 0.15 }}>
                        <defs>
                          <pattern id="grid" width="50" height="50" patternUnits="userSpaceOnUse">
                            <path d="M 50 0 L 0 0 0 50" fill="none" stroke="#FF2E63" strokeWidth="0.5" />
                          </pattern>
                        </defs>
                        <rect width="100%" height="100%" fill="url(#grid)" />
                      </svg>
                      {/* Telemetry HUD overlays */}
                      <div className="absolute bottom-4 left-4 backdrop-blur-md bg-black/70 px-4 py-3 rounded-lg text-white font-mono text-xs space-y-1 border border-white/10">
                        <div className="text-[#FF6A2C] font-bold">FRAME DROP 3.2%</div>
                      </div>

                      <div className="absolute top-4 right-4 backdrop-blur-md bg-black/70 px-3 py-2 rounded-lg text-white font-mono text-xs border border-white/10 flex items-center gap-2">
                        <span className="inline-block w-2 h-2 rounded-full bg-[#FF2E63] animate-pulse" />
                        REC · 30 FPS
                      </div>
                    </>
                  )}
                </div>
              )}
            </div>

            {/* Frame Range Timeline */}
            {videoFile && (
              <div className="mt-4 rounded-2xl border border-white/5 p-4" style={{ backgroundColor: '#0A0A0A' }} data-testid="dashboard-timeline">
                <div className="flex items-center justify-between mb-3">
                  <div className="flex items-center gap-3">
                    <div className="text-xs font-mono tracking-widest text-[#FF2E63]">// FRAMES</div>
                    <div className="text-white text-sm font-bold">
                      <span className="font-mono text-[#FF6A2C]">{currentFrame}</span>
                      <span className="text-white/40 mx-2">/</span>
                      <span className="font-mono text-[#FF6A2C]">{totalFrames}</span>
                    </div>
                  </div>
                  <button
                    data-testid="open-analysis-button"
                    onClick={() => navigate('/analysis' + (videoId ? `?video=${videoId}` : ''))}
                    className="text-xs font-medium text-white/70 hover:text-white px-3 py-1.5 rounded-lg border border-white/10 hover:border-[#FF2E63]/40 transition-colors"
                  >
                    Analyze Outcome →
                  </button>
                </div>
                <div className="relative pt-1 pb-1">
                  <input
                    type="range"
                    min="0"
                    max={Math.max(totalFrames - 1, 0)}
                    value={currentFrame}
                    onChange={(e) => {
                      const frame = Number(e.target.value);
                      setCurrentFrame(frame);
                      const videoEl = document.querySelector('video');
                      if (videoEl && totalFrames > 0) {
                        videoEl.currentTime = (frame / Math.max(totalFrames, 1)) * videoEl.duration;
                      }
                    }}
                    className="w-full h-2 bg-black/5 rounded-lg appearance-none cursor-pointer accent-[#FF2E63] mt-4"
                  />
                  <div
                    className="absolute top-1 -translate-x-1/2 pointer-events-none"
                    style={{ left: `${(currentFrame / Math.max(totalFrames, 1)) * 100}%` }}
                  >
                    <div className="w-0.5 h-5 bg-[#FF2E63]" />
                  </div>
                </div>
                <div className="mt-3 flex items-center justify-between text-[10px] font-mono text-white/40">
                  <span>0</span><span>{Math.floor(totalFrames / 4)}</span><span>{Math.floor(totalFrames / 2)}</span><span>{Math.floor(totalFrames * 0.75)}</span><span>{totalFrames}</span>
                </div>
              </div>
            )}
          {videosLoading ? (
            <div className="mt-6 text-center py-8 text-white/40">Loading your videos…</div>
          ) : videos.length === 0 ? (
            <div className="mt-6 text-center py-8 text-white/40">
              <p>No videos in your library yet. Upload your first mission video above.</p>
            </div>
          ) : (
            <div className="mt-6">
              <div className="flex items-center justify-between mb-4">
                <h3 className="text-white font-bold text-lg">Your Videos</h3>
                <span className="text-xs text-white/40 font-mono">{videos.length} {videos.length === 1 ? 'video' : 'videos'}</span>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                {videos.map((video) => (
                  <div key={video.video_id} className="rounded-xl border border-white/10 p-4 bg-black/30 hover:border-[#FF2E63]/50 transition-colors">
                    <div className="relative h-32 rounded-lg overflow-hidden bg-white/10 mb-3 cursor-pointer" onClick={() => handleLibraryVideoClick(video)}>
                      {videoThumbnails[video.video_id] ? (
                        <img
                          src={videoThumbnails[video.video_id]}
                          alt={video.filename}
                          className="w-full h-full object-cover"
                        />
                      ) : (
                        <div className="absolute inset-0 flex items-center justify-center">
                          <FileVideo size={32} weight="duotone" color="#FFFFFF" className="text-white/40" />
                        </div>
                      )}
                      <div className="absolute top-2 right-2 backdrop-blur-md bg-black/60 px-2 py-1 rounded text-[10px] font-mono text-white">
                        {video.status?.toUpperCase()}
                      </div>
                    </div>
                    <div className="font-bold text-white text-sm truncate cursor-pointer" title={video.filename} onClick={(e) => { e.stopPropagation(); handleLibraryVideoClick(video); }}>{video.filename}</div>
                    <div className="text-xs text-white/40 mt-1 font-mono">
                      <Clock size={12} weight="bold" />{' '}
                      {new Date(video.upload_time).toLocaleString()}
                    </div>
                    <div className="mt-3 flex gap-2">
                      <button
                        onClick={(e) => { e.stopPropagation(); navigate(`/stabilize?video=${video.video_id}`); }}
                        className="flex-1 py-2 rounded-lg bg-[#FF2E63] text-white text-xs font-bold hover:bg-[#FF2E63]/90 transition-colors"
                      >
                        Stabilize
                      </button>
                      <button
                        onClick={(e) => { e.stopPropagation(); navigate(`/analysis?video=${video.video_id}`); }}
                        className="flex-1 py-2 rounded-lg border border-white/15 text-white/70 text-xs font-medium hover:bg-white/10 transition-colors"
                      >
                        Analyze
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </main>

          {/* Controls Panel */}
          <aside className="w-80 border-l border-white/5 p-6 space-y-7 overflow-y-auto" style={{ backgroundColor: '#0A0A0A' }}>
            <div data-testid="stabilization-controls">
              <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// MODULE</div>
              <h3 className="text-white font-bold text-base mb-4">Stabilization Algorithm</h3>
              <div className="space-y-4">
                <div className="flex items-center justify-between">
                  <label className="text-white/70 text-sm">Kalman Filter</label>
                  <Switch data-testid="toggle-kalman-filter" checked={kalmanEnabled} onCheckedChange={setKalmanEnabled} />
                </div>
                <div className="flex items-center justify-between">
                  <label className="text-white/70 text-sm">Optical Flow</label>
                  <Switch data-testid="toggle-optical-flow" checked={opticalFlowEnabled} onCheckedChange={setOpticalFlowEnabled} />
                </div>
                <div>
                  <div className="flex items-center justify-between mb-2">
                    <label className="text-white/70 text-sm">DIS Strength</label>
                    <span className="text-[#FF6A2C] text-sm font-mono">{disStrength[0].toFixed(2)}</span>
                  </div>
                  <Slider
                    data-testid="dis-strength-slider"
                    value={disStrength}
                    onValueChange={setDisStrength}
                    min={0}
                    max={1}
                    step={0.05}
                  />
                </div>
              </div>
            </div>

            <div className="h-px bg-white/5" />

            <div data-testid="detection-controls">
              <div className="text-xs font-mono tracking-widest text-[#FF6A2C] mb-1">// MODULE</div>
              <h3 className="text-white font-bold text-base mb-4">Object Detection (YOLOv8)</h3>
              <div className="space-y-5">
                <div>
                  <div className="flex items-center justify-between mb-2">
                    <label className="text-white/70 text-sm">Confidence</label>
                    <span className="text-[#FF2E63] text-sm font-mono">{confidenceThreshold[0].toFixed(2)}</span>
                  </div>
                  <Slider
                    data-testid="confidence-threshold-slider"
                    value={confidenceThreshold}
                    onValueChange={setConfidenceThreshold}
                    min={0} max={1} step={0.05}
                  />
                </div>
                <div>
                  <div className="flex items-center justify-between mb-2">
                    <label className="text-white/70 text-sm">IoU Threshold</label>
                    <span className="text-[#FF2E63] text-sm font-mono">{iouThreshold[0].toFixed(2)}</span>
                  </div>
                  <Slider
                    data-testid="iou-threshold-slider"
                    value={iouThreshold}
                    onValueChange={setIouThreshold}
                    min={0} max={1} step={0.05}
                  />
                </div>
                <div className="p-3 rounded-lg bg-white/5">
                  <div className="text-white/40 text-xs font-mono tracking-widest">CLASS</div>
                  <div className="text-white text-sm font-mono mt-1">Person</div>
                </div>
              </div>
            </div>

            <div className="h-px bg-white/5" />

            <button
              data-testid="open-telemetry-btn"
              onClick={loadTelemetryData}
              className="w-full rounded-xl text-white font-semibold py-3 transition-all pill-lift"
              style={{ background: 'linear-gradient(135deg, #FF1A8C 0%, #FF4500 100%)' }}
            >
              View Telemetry & Analytics
            </button>
            <button
              data-testid="run-pipeline-btn"
              onClick={handleRunPipeline}
              disabled={!videoId || processing}
              className="w-full rounded-xl text-white font-semibold py-3 transition-all pill-lift mt-3 disabled:opacity-50"
              style={{ background: 'linear-gradient(135deg, #FF4500 0%, #FF6A2C 100%)' }}
            >
              {processing ? 'Processing…' : 'Run Pipeline'}
            </button>
          </aside>
        </div>
      </div>

      {/* Telemetry Modal */}
      <Dialog open={showTelemetry} onOpenChange={setShowTelemetry}>
        <DialogContent
          className="max-w-5xl border-none p-0 bg-transparent shadow-none"
          data-testid="telemetry-modal"
        >
          <div className="rounded-3xl border border-white/10 p-8" style={{ background: 'rgba(14,14,14,0.92)', backdropFilter: 'blur(24px)', boxShadow: '0 0 60px rgba(255,46,99,0.25)' }}>
            <DialogHeader className="text-left">
              <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// ANALYTICS</div>
              <DialogTitle className="text-white text-3xl font-black tracking-tight">
                Flight Telemetry & <span className="display-italic text-[#FF6A2C]">Model</span> Performance
              </DialogTitle>
              <DialogDescription className="text-white/60 mt-1">
                Real-time analytics from the latest mission frame buffer.
              </DialogDescription>
            </DialogHeader>

            {telemetryData && chartData && (
              <div className="mt-6 space-y-6">
                {/* Telemetry Grid */}
                <div className="flex items-center justify-center">
                  <div className="w-full max-w-md p-6 rounded-2xl border border-white/10 bg-white/[0.02]">
                    <div className="text-xs tracking-widest font-mono text-center" style={{ color: '#FF6A2C' }}>FRAME DROP</div>
                    <div className="text-white text-4xl font-bold mt-2 font-mono text-center">{telemetryData.frame_drop_rate}%</div>
                  </div>
                </div>


                {/* Charts */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
                  <div className="p-5 rounded-xl border border-white/10 bg-white/[0.02]">
                    <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// JITTER</div>
                    <h4 className="text-white font-bold mb-3">Frame Displacement (px)</h4>
                    <ResponsiveContainer width="100%" height={200}>
                      <LineChart data={chartData.jitter_data}>
                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                        <XAxis dataKey="frame" stroke="#888" style={{ fontSize: '11px' }} />
                        <YAxis stroke="#888" style={{ fontSize: '11px' }} />
                        <Tooltip contentStyle={{ backgroundColor: '#1A1A1A', border: '1px solid #FF2E63', borderRadius: 8 }} />
                        <Legend />
                        <Line type="monotone" dataKey="before" stroke="#FF1A8C" strokeWidth={2} name="Before" dot={false} />
                        <Line type="monotone" dataKey="after" stroke="#FF6A2C" strokeWidth={2} name="After" dot={false} />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                  <div className="p-5 rounded-xl border border-white/10 bg-white/[0.02]">
                    <div className="text-xs font-mono tracking-widest text-[#FF6A2C] mb-1">// DETECTIONS</div>
                    <h4 className="text-white font-bold mb-3">YOLOv8 Class Counts</h4>
                    <ResponsiveContainer width="100%" height={200}>
                      <BarChart data={chartData.detection_data}>
                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(255,255,255,0.06)" />
                        <XAxis dataKey="class" stroke="#888" style={{ fontSize: '11px' }} />
                        <YAxis stroke="#888" style={{ fontSize: '11px' }} />
                        <Tooltip contentStyle={{ backgroundColor: '#1A1A1A', border: '1px solid #FF4500', borderRadius: 8 }} />
                        <Bar dataKey="count" fill="#FF4500" radius={[6, 6, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>

      {/* Save / Discard Prompt */}
      <Dialog open={showSavePrompt} onOpenChange={setShowSavePrompt}>
        <DialogContent
          className="max-w-md border-none p-0 bg-transparent shadow-none"
          data-testid="save-prompt-modal"
        >
          <div className="rounded-3xl border border-white/10 p-8" style={{ background: 'rgba(14,14,14,0.92)', backdropFilter: 'blur(24px)', boxShadow: '0 0 60px rgba(255,46,99,0.25)' }}>
            <DialogHeader className="text-left">
              <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// SAVE CHANGES</div>
              <DialogTitle className="text-white text-3xl font-black tracking-tight">
                Save current video?
              </DialogTitle>
              <DialogDescription className="text-white/60 mt-1">
                You have an active video loaded. Save it to your library before switching to <span className="font-mono text-white">{pendingVideo?.filename}</span>?
              </DialogDescription>
            </DialogHeader>
            <div className="mt-8 flex gap-3">
              <button
                onClick={discardCurrentVideo}
                className="flex-1 py-3 rounded-xl bg-white/5 text-white/60 hover:bg-white/10 hover:text-white transition-colors font-semibold text-sm"
              >
                Discard
              </button>
              <button
                onClick={confirmSwitchVideo}
                className="flex-1 py-3 rounded-xl bg-[#FF2E63] text-white hover:bg-[#FF2E63]/90 transition-colors font-semibold text-sm"
              >
                Save & Switch
              </button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <UpgradeProModal
        open={showUpgradeModal}
        onOpenChange={setShowUpgradeModal}
        reason={upgradeReason}
      />
    </div>
  );
}
