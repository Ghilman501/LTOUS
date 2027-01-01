import { useMemo, useState, useEffect, useRef } from 'react';
import UploadSpeedModal from '../components/UploadSpeedModal';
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
  { id: 'data', label: 'Streams', icon: ChartLine, route: '/streams' },
  { id: 'model', label: 'Model', icon: Cpu, route: null },
  { id: 'stab', label: 'Stabilize', icon: Target, route: '/stabilize' },
  { id: 'detect', label: 'Detection', icon: Eye, route: '/detection' },
  { id: 'track', label: 'Tracking', icon: Crosshair, route: null },
  { id: 'telem', label: 'Telemetry', icon: Database, route: null },
  { id: 'analysis', label: 'Analysis', icon: Anchor, route: '/analysis' },
];

const API = `${process.env.REACT_APP_BACKEND_URL}/api/v1`;

const DASH_STATE_KEY = 'ltous_dashboard_state';
const readDashState = () => { try { return JSON.parse(sessionStorage.getItem(DASH_STATE_KEY) || 'null'); } catch (_) { return null; } };
const writeDashState = (patch) => { try { sessionStorage.setItem(DASH_STATE_KEY, JSON.stringify({ ...(readDashState() || {}), ...patch })); } catch (_) {} };
const clearDashState = () => { try { sessionStorage.removeItem(DASH_STATE_KEY); } catch (_) {} };

export default function Dashboard() {
  const navigate = useNavigate();
  const { user, logout, runPipelineWithQuota } = useAuth();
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
  const [upgradeReason, setUpgradeReason] = useState('manual');
  const [videoFile, setVideoFile] = useState(null);
  const [videoPreviewUrl, setVideoPreviewUrl] = useState(null);
  const [pendingUploadFiles, setPendingUploadFiles] = useState(null);
  const [uploadSubmitting, setUploadSubmitting] = useState(false);
  const [outputVideoUrl, setOutputVideoUrl] = useState(null);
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
  const [showExportModal, setShowExportModal] = useState(false);
  const [showShareModal, setShowShareModal] = useState(false);
  const [showSearchModal, setShowSearchModal] = useState(false);
  const [showTrackingModal, setShowTrackingModal] = useState(false);
  const [trackingProcessing, setTrackingProcessing] = useState(false);
  const [trackingProgress, setTrackingProgress] = useState(0);
  const [trackingStatus, setTrackingStatus] = useState(null);
  const [trackingVideoKey, setTrackingVideoKey] = useState(0);
  const [searchQuery, setSearchQuery] = useState('');
  const [shareLink, setShareLink] = useState('');
  const [exportFormat, setExportFormat] = useState('mp4');
  const [exportingProject, setExportingProject] = useState(false);
  const [darkMode, setDarkMode] = useState(() => {
    try {
      return ( /* LTOUS_MOBILE_WRAP */localStorage.getItem('ltous_theme') || 'dark') !== 'light';
    } catch (_) {
      return true;
    }
  });

  useEffect(() => {
    const mode = darkMode ? 'dark' : 'light';
    try {
      localStorage.setItem('ltous_theme', mode);
    } catch (_) {}
    document.documentElement.dataset.theme = mode;
    document.body.dataset.theme = mode;
  }, [darkMode]);
  const [pendingVideo, setPendingVideo] = useState(null);
  const [lastEditedAt, setLastEditedAt] = useState(null);
  const [, setClockTick] = useState(0);

  useEffect(() => {
    const id = setInterval(() => setClockTick((t) => t + 1), 30000);
    return () => clearInterval(id);
  }, []);

  const formatLastEdited = (ts) => {
    if (!ts) return 'Ready';
    const ms = typeof ts === 'number' ? ts : new Date(ts).getTime();
    if (!Number.isFinite(ms)) return 'Ready';
    const diffSec = Math.max(0, Math.floor((Date.now() - ms) / 1000));
    if (diffSec < 60) return 'Last edited just now';
    const mins = Math.floor(diffSec / 60);
    if (mins < 60) return `Last edited ${mins} ${mins === 1 ? 'minute' : 'minutes'} ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24) return `Last edited ${hrs} ${hrs === 1 ? 'hour' : 'hours'} ago`;
    const days = Math.floor(hrs / 24);
    return `Last edited ${days} ${days === 1 ? 'day' : 'days'} ago`;
  };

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
  // eslint-disable-next-line react-hooks/exhaustive-deps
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

  useEffect(() => {
    const saved = readDashState();
    const urlVid = new URLSearchParams(window.location.search).get('video');
    const targetId = urlVid || saved?.videoId;
    if (!targetId) return;
    const same = String(saved?.videoId || '') === String(targetId);
    if (same && saved?.disStrength) setDisStrength(saved.disStrength);
    if (same && saved?.confidenceThreshold) setConfidenceThreshold(saved.confidenceThreshold);
    if (same && saved?.iouThreshold) setIouThreshold(saved.iouThreshold);
    let cancelled = false;
    (async () => {
      try {
        const inRes = await axios.get(`${API}/videos/${targetId}/stream`, { withCredentials: true, params: { variant: 'original', t: Date.now() }, responseType: 'blob' });
        const inUrl = URL.createObjectURL(inRes.data);
        if (cancelled) { URL.revokeObjectURL(inUrl); return; }
        setVideoId(targetId);
        setVideoFile(same && saved?.videoFile ? saved.videoFile : `Video ${targetId}`);
        setVideoPreviewUrl((prev) => { if (prev) URL.revokeObjectURL(prev); return inUrl; });
        setLastEditedAt(same && saved?.lastEditedAt ? saved.lastEditedAt : Date.now());
        setCurrentFrame(0);
        setIsComparing(false);
        const outVar = same ? saved?.outputVariant : null;
        if (outVar) {
          const params = { t: Date.now() };
          if (outVar === 'detected' || outVar === 'stabilized') params.variant = outVar;
          const outRes = await axios.get(`${API}/videos/${targetId}/stream`, { withCredentials: true, params, responseType: 'blob' });
          const outUrl = URL.createObjectURL(outRes.data);
          if (cancelled) { URL.revokeObjectURL(outUrl); return; }
          setOutputVideoUrl((prev) => { if (prev) URL.revokeObjectURL(prev); return outUrl; });
        }
      } catch (_) {
        if (!cancelled && (!urlVid || same)) clearDashState();
      }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (videoId) writeDashState({ disStrength, confidenceThreshold, iouThreshold });
  }, [videoId, disStrength, confidenceThreshold, iouThreshold]);

  useEffect(() => {
    if (!videoId || !videos.length) return;
    const match = videos.find((v) => String(v.video_id) === String(videoId));
    if (match?.filename && videoFile !== match.filename) {
      setVideoFile(match.filename);
      writeDashState({ videoFile: match.filename });
    }
  }, [videoId, videos, videoFile]);

  const loadVideoFromStream = async (video) => {
    try {
      const res = await axios.get(`${API}/videos/${video.video_id}/stream`, {
        withCredentials: true,
        params: { variant: 'original', t: Date.now() },
        responseType: 'blob',
      });
      const url = URL.createObjectURL(res.data);
      const outVar = video.detected_path ? 'detected' : (video.stabilized_path ? 'stabilized' : null);
      setVideoFile(video.filename);
      setVideoPreviewUrl(url);
      setOutputVideoUrl((prev) => { if (prev) URL.revokeObjectURL(prev); return null; }); setIsComparing(false);
      setVideoId(video.video_id);
      writeDashState({ videoId: video.video_id, videoFile: video.filename, outputVariant: outVar, lastEditedAt: video.updated_at || video.upload_time || Date.now() });
      if (outVar) { axios.get(`${API}/videos/${video.video_id}/stream`, { withCredentials: true, params: { variant: outVar, t: Date.now() }, responseType: 'blob' }).then((r) => { const ou = URL.createObjectURL(r.data); setOutputVideoUrl((prev) => { if (prev) URL.revokeObjectURL(prev); return ou; }); }).catch(() => {}); }
      setProcessing(false);
      setTotalFrames(600);
      setFrameRange([0, 600]);
      setCurrentFrame(120);
      setLastEditedAt(video.updated_at || video.upload_time || Date.now());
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
    setOutputVideoUrl((prev) => { if (prev) URL.revokeObjectURL(prev); return null; }); setIsComparing(false);
    setVideoId(null);
    clearDashState();
    setProcessing(false);
    setFrameRange([0, 600]);
    setCurrentFrame(120);
    setTotalFrames(600);
    setPendingVideo(null);
    setShowSavePrompt(false);
  };

  const handleVideoUpload = (e) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (file) setPendingUploadFiles([file]);
  };

  const confirmVideoUpload = async (speed = 1) => {
    const file = pendingUploadFiles?.[0];
    if (!file) return;
    setUploadSubmitting(true);
    const tid = speed !== 1 ? toast.loading(`Applying ${speed}x speed & uploading...`) : null;

    try {
      // Upload only (reserve quota). Pipeline runs when user clicks "Run Pipeline".
      const formData = new FormData();
      formData.append('file', file);
      formData.append('speed', String(speed));
      const { data } = await axios.post(`${API}/videos/upload`, formData, { withCredentials: true });
      const uploaded = data.video;

      setVideoFile(uploaded?.filename || file.name);
      let previewUrl = URL.createObjectURL(file);
      if (speed !== 1 && uploaded?.video_id) {
        try {
          const inRes = await axios.get(`${API}/videos/${uploaded.video_id}/stream`, { withCredentials: true, params: { variant: 'original', t: Date.now() }, responseType: 'blob' });
          URL.revokeObjectURL(previewUrl);
          previewUrl = URL.createObjectURL(inRes.data);
        } catch (_) {}
      }
      setVideoPreviewUrl((prev) => { if (prev) URL.revokeObjectURL(prev); return previewUrl; });
      setPendingUploadFiles(null);
      setOutputVideoUrl((prev) => { if (prev) URL.revokeObjectURL(prev); return null; }); setIsComparing(false);
      setVideoId(uploaded?.video_id || null);
      if (uploaded?.video_id) writeDashState({ videoId: uploaded.video_id, videoFile: uploaded?.filename || file.name, outputVariant: null, lastEditedAt: uploaded?.updated_at || uploaded?.upload_time || Date.now() });
      setProcessing(false);
      setTotalFrames(600);
      setFrameRange([0, 600]);
      setCurrentFrame(0);
      setLastEditedAt(uploaded?.updated_at || uploaded?.upload_time || Date.now());
      toast.success(speed !== 1 ? `Uploaded at ${speed}x (${Number(uploaded?.duration || 0).toFixed(1)}s). Click "Run Pipeline".` : 'Video uploaded. Click "Run Pipeline" to stabilize + detect.', tid ? { id: tid } : undefined);
      loadVideos();
    } catch (err) {
      if (tid) toast.dismiss(tid);
      setPendingUploadFiles(null);
      const detail = err?.response?.data?.detail;
      const msg = typeof detail === 'string' ? detail : detail?.message;
      if (detail?.code === 'FREE_LIMIT_REACHED') {
        setUpgradeReason('limit');
        setShowUpgradeModal(true);
      }
      toast.error(msg || 'Upload failed');
    } finally {
      setUploadSubmitting(false);
    }
  };

  const loadTelemetryData = async () => {
    if (!videoId) {
      toast.error('Upload a video first to see telemetry');
      return;
    }
    try {
      const { data } = await axios.get(`${API}/analysis/${videoId}`, { withCredentials: true });
      const beforeFrames = data?.before?.frames || [];
      const afterFrames = data?.after?.frames || [];
      const comp = data?.comparison || {};
      const afterSummary = data?.after?.summary || {};

      const len = Math.max(beforeFrames.length, afterFrames.length);
      const jitter_data = Array.from({ length: len }, (_, i) => {
        const b = beforeFrames[i] || {};
        const a = afterFrames[i] || {};
        return {
          frame: b.frame_number ?? a.frame_number ?? i + 1,
          before: Number((b.jitter_before ?? 0).toFixed(2)),
          after: Number((a.jitter_after ?? b.jitter_before ?? 0).toFixed(2)),
        };
      });

      const totalDet = afterFrames.reduce((sum, f) => sum + (f.detection_count || 0), 0);
      const uniqueIds = Number(comp.unique_tracks ?? afterSummary.unique_tracks ?? 0);
      const totalFramesReal = afterSummary.total_frames || beforeFrames.length || 0;
      const avgPerFrame = totalFramesReal > 0 ? Number((totalDet / totalFramesReal).toFixed(2)) : 0;
      const detection_data = [
        { class: 'Total Detections', count: totalDet },
        { class: 'Unique IDs', count: uniqueIds },
        { class: 'Avg / Frame', count: avgPerFrame },
      ];
      const detectedFrames = comp.frames_with_detections_after ?? afterSummary.frames_with_detections ?? 0;
      const missedPct = totalFramesReal > 0
        ? Number((((totalFramesReal - detectedFrames) / totalFramesReal) * 100).toFixed(1))
        : 0;

      setTelemetryData({ frame_drop_rate: missedPct });
      setChartData({ jitter_data, detection_data });
      setShowTelemetry(true);
    } catch (err) {
      const msg = err?.response?.data?.detail || 'Failed to load real telemetry';
      toast.error(typeof msg === 'string' ? msg : 'Failed to load real telemetry');
    }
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

  const buildShareUrl = () => {
    const base = window.location.origin;
    return videoId ? `${base}/analysis?video=${videoId}` : `${base}/dashboard`;
  };

  const handleOpenShare = async () => {
    const url = buildShareUrl();
    setShareLink(url);
    setShowShareModal(true);
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(url);
        toast.success('Share link copied to clipboard');
      }
    } catch (_) {
      // Modal still shows the link for manual copy
    }
  };

  const handleCopyShareLink = async () => {
    const url = shareLink || buildShareUrl();
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(url);
      } else {
        const el = document.createElement('textarea');
        el.value = url;
        document.body.appendChild(el);
        el.select();
        document.execCommand('copy');
        el.remove();
      }
      toast.success('Link copied');
    } catch (_) {
      toast.error('Copy failed — select and copy manually');
    }
  };

  const handleExportProject = async () => {
    if (!videoId) {
      toast.error('Load or upload a video first to export');
      return;
    }
    setExportingProject(true);
    try {
      const url = `${API}/stabilize/${videoId}/export?format=${encodeURIComponent(exportFormat)}`;
      const res = await axios.post(url, {}, { withCredentials: true, responseType: 'blob' });
      const blob = new Blob([res.data], { type: res.headers?.['content-type'] || 'application/octet-stream' });
      const blobUrl = URL.createObjectURL(blob);
      const baseName = (typeof videoFile === 'string' ? videoFile : videoFile?.name || `ltous_${videoId}`).replace(/\.[^/.]+$/, '');
      const link = document.createElement('a');
      link.href = blobUrl;
      link.download = `${baseName}_export.${exportFormat}`;
      document.body.appendChild(link);
      link.click();
      link.remove();
      URL.revokeObjectURL(blobUrl);
      toast.success(`Exported as .${exportFormat}`);
      setShowExportModal(false);
    } catch (err) {
      const msg = err?.response?.data?.detail || 'Export failed';
      toast.error(typeof msg === 'string' ? msg : 'Export failed');
    } finally {
      setExportingProject(false);
    }
  };

  const runTrackingOnly = async () => {
    if (!videoId) {
      toast.error('Upload or select a video first for tracking');
      return;
    }
    setTrackingProcessing(true);
    setTrackingProgress(5);
    setTrackingStatus({ status: 'processing', stage: 'botsort_tracking' });
    try {
      await axios.post(`${API}/detect/${videoId}`, null, {
        withCredentials: true,
        params: {
          confidence: confidenceThreshold[0],
          iou: iouThreshold[0],
          tracker: 'botsort',
        },
      });
      toast.success('BoT-SORT tracking started…');

      let completed = false;
      for (let i = 0; i < 300; i++) {
        await new Promise((r) => setTimeout(r, 2000));
        const { data } = await axios.get(`${API}/detect/${videoId}/status`, { withCredentials: true });
        setTrackingStatus(data);
        if (data.status === 'completed') {
          completed = true;
          setTrackingProgress(100);
          break;
        }
        if (data.status === 'failed') {
          throw new Error(data.error || 'Tracking failed');
        }
        setTrackingProgress((prev) => Math.min(95, prev + 4));
      }
      if (!completed) throw new Error('Tracking timed out');

      const res = await axios.get(`${API}/videos/${videoId}/stream`, {
        withCredentials: true,
        params: { variant: 'detected', t: Date.now() },
        responseType: 'blob',
      });
      const url = URL.createObjectURL(res.data);
      setOutputVideoUrl((prev) => { if (prev) URL.revokeObjectURL(prev); return url; }); setIsComparing(false);
      writeDashState({ videoId, videoFile, outputVariant: 'detected', lastEditedAt: Date.now() });
      setTrackingVideoKey(Date.now());
      setLastEditedAt(Date.now());
      toast.success('Tracking complete — BoT-SORT output loaded');
      loadVideos();
    } catch (err) {
      const msg = err?.response?.data?.detail || err?.message || 'Tracking failed';
      toast.error(typeof msg === 'string' ? msg : 'Tracking failed');
      setTrackingProgress(0);
    } finally {
      setTrackingProcessing(false);
    }
  };

  const handleRunPipeline = async () => {
    if (!videoId) {
      toast.error('Upload a video first');
      return;
    }
    setProcessing(true);
    try {
      const formData = new FormData();
      formData.append('video_id', String(videoId));
      formData.append('algorithm', 'blue_guard_tracking');
      formData.append('strength', String(disStrength?.[0] ?? 0.8));
      formData.append('confidence_threshold', String(confidenceThreshold?.[0] ?? 0.25));
      formData.append('iou_threshold', String(iouThreshold?.[0] ?? 0.5));

      await axios.post(`${API}/pipeline/process`, formData, {
        withCredentials: true,
      });
      toast.success('Pipeline complete: stabilized + detected output ready');
      // Reload the processed (stabilized+detected) video into the player
      const res = await axios.get(`${API}/videos/${videoId}/stream?t=${Date.now()}`, {
        withCredentials: true,
        responseType: 'blob',
      });
      const url = URL.createObjectURL(res.data);
      setOutputVideoUrl((prev) => { if (prev) URL.revokeObjectURL(prev); return url; }); setIsComparing(false);
      writeDashState({ videoId, videoFile, outputVariant: 'pipeline', lastEditedAt: Date.now() });
      setLastEditedAt(Date.now());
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
    if (mod.id === 'track') {
      if (!videoId) {
        toast.error('Upload or select a video first for tracking');
        return;
      }
      setShowTrackingModal(true);
      return;
    }
    if (mod.id === 'telem') {
      loadTelemetryData();
      return;
    }
    if (mod.route) {
      navigate(mod.route + (videoId ? `?video=${videoId}` : ''));
    }
  };

  return (
    <div data-testid="dashboard-page" className="h-screen overflow-hidden dark-workspace flex" style={{ backgroundColor: darkMode ? '#0E0E0E' : '#FFFFFF', fontFamily: 'Inter, sans-serif', color: darkMode ? '#FFFFFF' : '#000000' }}>
      {/* Sidebar */}
      <aside className="w-24 shrink-0 border-r border-white/5 flex flex-col items-center py-4 gap-1 h-screen overflow-y-auto" style={{ backgroundColor: '#0A0A0A' }}>
        <button
          type="button"
          data-testid="sidebar-logo"
          onClick={() => navigate('/')}
          className="w-9 h-9 rounded-full overflow-x-hidden flex items-center justify-center border border-white/15 bg-black mb-4 shrink-0"
          title="LTOUS"
        >
          <img
            src="/LTOUS_logo.png"
            alt="LTOUS Logo"
            className="w-full h-full object-cover"
            onError={(e) => {
              e.currentTarget.style.display = 'none';
            }}
          />
        </button>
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
          type="button"
          data-testid="sidebar-search"
          onClick={() => {
            setSearchQuery('');
            setShowSearchModal(true);
          }}
          className="mt-auto p-2 rounded-lg text-white/50 hover:text-white hover:bg-white/10 transition-colors"
          title="Search Videos"
        >
          <MagnifyingGlass size={20} weight="bold" />
        </button>
      </aside>

      {/* Main Content */}
      <div className="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden">
        {/* Header */}
        <header className="shrink-0 border-b border-white/5 px-6 py-2.5 flex items-center justify-between flex-wrap gap-2 max-w-full" style={{ backgroundColor: '#0A0A0A' }}>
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
            <span className="text-xs text-white/40 hidden sm:inline" data-testid="last-edited-label">{formatLastEdited(lastEditedAt)}</span>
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
            <Button data-testid="header-share-btn" onClick={handleOpenShare} variant="ghost" className="text-white/80 hover:text-white hover:bg-white/10 rounded-lg gap-1.5">
              <Share size={16} weight="bold" />
              Share
            </Button>
            <Button
              data-testid="export-data-button"
              onClick={() => {
                if (!videoId) {
                  toast.error('Load or upload a video first to export');
                  return;
                }
                setShowExportModal(true);
              }}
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
        <div className="flex-1 min-h-0 flex overflow-hidden">
          {/* Video Player Area */}
          <main className="flex-1 min-w-0 min-h-0 p-4 flex flex-col overflow-hidden">
            <div className="relative flex-1 min-h-[180px] rounded-2xl overflow-hidden border border-white/5 bg-black flex items-center justify-center" data-testid="video-workspace">
              {!videoFile ? (
                <div className="flex flex-col lg:flex-row items-center gap-8 p-6">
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
                    <div className="w-72 h-44 rounded-2xl border-2 border-dashed border-white/15 hover:border-[#FF2E63] flex flex-col items-center justify-center gap-3 transition-colors">
                      <Upload size={32} weight="bold" className="text-white" />
                      <div className="text-white font-bold">Click to upload</div>
                      <div className="text-white/40 text-sm">or, drag and drop a file here</div>
                    </div>
                  </label>
                  
                </div>
              ) : (
                <div className="relative w-full h-full">
                  <div className="absolute inset-0 z-30 flex flex-col bg-black min-h-0"><div className="flex-1 min-h-0 grid grid-cols-1 sm:grid-cols-2 divide-y sm:divide-y-0 sm:divide-x divide-white/15 bg-black"><div className="relative min-h-0 min-w-0 bg-black flex items-center justify-center overflow-hidden"><span className="pointer-events-none absolute top-2 left-2 z-10 px-2 py-0.5 rounded bg-black/75 border border-white/15 text-[10px] font-semibold text-white/90 uppercase">Input Video</span><video
 key={`${videoId}-${lastEditedAt || 0}`}
 
 src={videoPreviewUrl}
 
 controls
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
 }} preload="metadata" className="w-full h-full object-contain bg-black" ref={(el)=>{inputVideoRef.current=el;setVideoRef(el);}} onEnded={()=>setIsComparing(false)} onPause={()=>setIsComparing(false)} /></div><div className="relative min-h-0 min-w-0 bg-black flex items-center justify-center overflow-hidden"><span className="pointer-events-none absolute top-2 left-2 z-10 px-2 py-0.5 rounded bg-black/75 border border-white/15 text-[10px] font-semibold text-[#FF6A2C] uppercase">Output Video</span>{outputVideoUrl ? (<video key={outputVideoUrl} ref={outputVideoRef} src={outputVideoUrl} controls preload="metadata" onEnded={()=>setIsComparing(false)} onPause={()=>setIsComparing(false)} className="w-full h-full object-contain bg-black" />) : (<div className="text-center px-4 text-xs text-white/40">Output video will appear here after Run Pipeline</div>)}</div></div><div className="shrink-0 px-3 py-1.5 bg-[#0A0A0A] border-t border-white/10 flex items-center justify-between gap-2"><span className="text-[11px] font-mono text-white/50 truncate">Side-by-Side Comparison</span><div className="flex items-center gap-2 shrink-0"><button type="button" data-testid="compare-restart-button" disabled={!outputVideoUrl} onClick={()=>syncPlay(true)} className="px-2.5 py-1 rounded-md border border-white/15 text-[11px] font-semibold text-white/80 hover:bg-white/10 disabled:opacity-40 disabled:cursor-not-allowed">Restart Both</button><button type="button" data-testid="compare-play-button" disabled={!outputVideoUrl} onClick={()=>syncPlay(false)} className="px-3 py-1 rounded-md bg-[#FF2E63] hover:bg-[#FF2E63]/90 text-[11px] font-bold text-white disabled:opacity-40 disabled:cursor-not-allowed">{isComparing ? "Pause Both" : "Compare / Play Both"}</button></div></div></div>
                  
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
              <div className="mt-1.5 shrink-0 rounded-2xl border border-white/5 px-3 py-1.5" style={{ backgroundColor: '#0A0A0A' }} data-testid="dashboard-timeline">
                <div className="flex items-center justify-between mb-1">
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
                    className="w-full h-2 bg-black/5 rounded-lg appearance-none cursor-pointer accent-[#FF2E63] mt-1.5"
                  />
                  <div
                    className="absolute top-1 -translate-x-1/2 pointer-events-none"
                    style={{ left: `${(currentFrame / Math.max(totalFrames, 1)) * 100}%` }}
                  >
                    <div className="w-0.5 h-5 bg-[#FF2E63]" />
                  </div>
                </div>
                <div className="mt-1.5 flex items-center justify-between text-[10px] font-mono text-white/40">
                  <span>0</span><span>{Math.floor(totalFrames / 4)}</span><span>{Math.floor(totalFrames / 2)}</span><span>{Math.floor(totalFrames * 0.75)}</span><span>{totalFrames}</span>
                </div>
              </div>
            )}
          {videosLoading ? (
            <div className="mt-2 shrink-0 text-center py-3 text-sm text-white/40">Loading your videos…</div>
          ) : videos.length === 0 ? (
            <div className="mt-2 shrink-0 text-center py-3 text-sm text-white/40">
              <p>No videos in your library yet. Upload your first mission video above.</p>
            </div>
          ) : (
            <div className="mt-3 shrink-0 flex flex-col max-h-[42%] min-h-0">
              <div className="flex items-center justify-between mb-2 shrink-0">
                <h3 className="text-white font-bold text-lg">Your Videos</h3>
                <span className="text-xs text-white/40 font-mono">{videos.length} {videos.length === 1 ? 'video' : 'videos'}</span>
              </div>
              <div className="flex-1 min-h-0 overflow-y-auto pr-1 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                {videos.map((video) => (
                  <div key={video.video_id} className="rounded-xl border border-white/10 p-3 bg-black/30 hover:border-[#FF2E63]/50 transition-colors">
                    <div className="relative h-24 rounded-lg overflow-hidden bg-white/10 mb-2 cursor-pointer" onClick={() => handleLibraryVideoClick(video)}>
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
          <aside className="w-80 shrink-0 min-h-0 border-l border-white/5 p-4 pb-0 space-y-3.5 overflow-y-auto" style={{ backgroundColor: '#0A0A0A' }}>
            <div data-testid="stabilization-controls">
              <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// MODULE</div>
              <h3 className="text-white font-bold text-base mb-4">Stabilization Algorithm</h3>
              <div className="space-y-4">
                <div className="rounded-xl border border-[#FF2E63]/50 bg-[#FF2E63]/10 p-3" data-testid="algo-blue-guard">
                  <div className="text-sm font-semibold text-[#FF6A2C]">Blue Guard Tracking</div>
                  <div className="text-xs text-white/60 mt-0.5">User method: HSV blue tracking + clean border</div>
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

            <div data-testid="tracking-controls">
              <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// MODULE</div>
              <h3 className="text-white font-bold text-base mb-4">Tracking (BoT-SORT)</h3>
              <div className="space-y-3">
                <div className="rounded-xl border border-[#FF2E63]/50 bg-[#FF2E63]/10 p-3">
                  <div className="flex items-center justify-between">
                    <span className="text-sm font-semibold text-[#FF6A2C]">BoT-SORT</span>
                    <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-white/10 text-white/80">ID Lock</span>
                  </div>
                  <div className="text-xs text-white/60 mt-1">Canonical ID recovery for CanSat jitter</div>
                </div>
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-2">
                  <div className="p-3 rounded-lg bg-white/5">
                    <div className="text-white/40 text-[10px] font-mono tracking-widest">LOW THRESH</div>
                    <div className="text-white text-xs font-mono mt-1">0.10</div>
                  </div>
                  <div className="p-3 rounded-lg bg-white/5">
                    <div className="text-white/40 text-[10px] font-mono tracking-widest">NEW TRACK</div>
                    <div className="text-white text-xs font-mono mt-1">0.75</div>
                  </div>
                </div>
                <div className="p-3 rounded-lg bg-white/5 flex items-center justify-between">
                  <span className="text-white/40 text-[10px] font-mono tracking-widest">RE-ID</span>
                  <span className="text-white/80 text-xs font-mono">Disabled</span>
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
            <div className="sticky bottom-0 z-10 -mx-4 px-4 py-3 border-t border-white/5" style={{ backgroundColor: '#0A0A0A' }}>
              <button
              data-testid="run-pipeline-btn"
              onClick={handleRunPipeline}
              disabled={!videoId || processing}
              className="w-full rounded-xl text-white font-semibold py-3 transition-all pill-lift mt-3 disabled:opacity-50"
              style={{ background: 'linear-gradient(135deg, #FF4500 0%, #FF6A2C 100%)' }}
            >
              {processing ? 'Processing…' : 'Run Pipeline'}
            </button>
            </div>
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
                <div className="grid grid-cols-1 md:grid-cols-1 lg:grid-cols-2 gap-5">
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

      <Dialog open={showShareModal} onOpenChange={setShowShareModal}>
        <DialogContent
          className="max-w-md border-none p-0 bg-transparent shadow-none"
          data-testid="share-link-modal"
        >
          <div className="rounded-3xl border border-white/10 p-8" style={{ background: 'rgba(14,14,14,0.94)', backdropFilter: 'blur(24px)', boxShadow: '0 0 60px rgba(255,46,99,0.25)' }}>
            <DialogHeader className="text-left">
              <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// SHARE</div>
              <DialogTitle className="text-white text-2xl font-black tracking-tight">
                Shareable link
              </DialogTitle>
              <DialogDescription className="text-white/60 mt-1">
                {videoId
                  ? 'Direct link to this mission video analysis page.'
                  : 'No video selected — sharing workspace link.'}
              </DialogDescription>
            </DialogHeader>
            <div className="mt-5 flex items-center gap-2">
              <input
                type="text"
                readOnly
                value={shareLink}
                onFocus={(e) => e.target.select()}
                className="flex-1 rounded-xl border border-white/15 bg-black/50 px-3.5 py-2.5 text-xs font-mono text-white outline-none focus:border-[#FF2E63]"
              />
              <button
                type="button"
                onClick={handleCopyShareLink}
                className="px-4 py-2.5 rounded-xl text-white text-xs font-bold transition-all shrink-0"
                style={{ background: 'linear-gradient(135deg, #FF1A8C 0%, #FF4500 100%)' }}
              >
                Copy
              </button>
            </div>
            <div className="mt-5 flex gap-3">
              <button
                type="button"
                onClick={() => window.open(shareLink, '_blank', 'noopener,noreferrer')}
                className="flex-1 py-2.5 rounded-xl bg-white/5 text-white/80 hover:bg-white/10 hover:text-white transition-colors font-semibold text-sm"
              >
                Open Link
              </button>
              <button
                type="button"
                onClick={() => setShowShareModal(false)}
                className="flex-1 py-2.5 rounded-xl bg-[#FF2E63] text-white hover:bg-[#FF2E63]/90 transition-colors font-semibold text-sm"
              >
                Done
              </button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={showExportModal} onOpenChange={setShowExportModal}>
        <DialogContent
          className="max-w-md border-none p-0 bg-transparent shadow-none"
          data-testid="export-project-modal"
        >
          <div className="rounded-3xl border border-white/10 p-8" style={{ background: 'rgba(14,14,14,0.94)', backdropFilter: 'blur(24px)', boxShadow: '0 0 60px rgba(255,46,99,0.25)' }}>
            <DialogHeader className="text-left">
              <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// EXPORT PROJECT</div>
              <DialogTitle className="text-white text-2xl font-black tracking-tight">
                Choose export format
              </DialogTitle>
              <DialogDescription className="text-white/60 mt-1">
                Export current video: <span className="font-mono text-white">{typeof videoFile === 'string' ? videoFile : videoFile?.name || videoId}</span>
              </DialogDescription>
            </DialogHeader>
            <div className="mt-6 grid grid-cols-1 lg:grid-cols-5 gap-2">
              {['mp4', 'mov', 'avi', 'webm', 'mkv'].map((fmt) => (
                <button
                  key={fmt}
                  type="button"
                  onClick={() => setExportFormat(fmt)}
                  className={`py-2.5 rounded-xl font-bold text-xs uppercase transition-all ${
                    exportFormat === fmt ? 'bg-[#FF2E63] text-white' : 'bg-white/5 text-white/60 hover:bg-white/10'
                  }`}
                >
                  {fmt}
                </button>
              ))}
            </div>
            <div className="mt-6 flex gap-3">
              <button
                type="button"
                onClick={() => setShowExportModal(false)}
                className="flex-1 py-3 rounded-xl bg-white/5 text-white/70 hover:bg-white/10 hover:text-white transition-colors font-semibold text-sm"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleExportProject}
                disabled={exportingProject}
                className="flex-1 py-3 rounded-xl text-white font-bold text-sm transition-all disabled:opacity-50"
                style={{ background: 'linear-gradient(135deg, #FF1A8C 0%, #FF4500 100%)' }}
              >
                {exportingProject ? 'Exporting…' : `Export .${exportFormat}`}
              </button>
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={showSearchModal} onOpenChange={setShowSearchModal}>
        <DialogContent
          className="max-w-lg border-none p-0 bg-transparent shadow-none"
          data-testid="search-videos-modal"
        >
          <div className="rounded-3xl border border-white/10 p-8" style={{ background: 'rgba(14,14,14,0.94)', backdropFilter: 'blur(24px)', boxShadow: '0 0 60px rgba(255,46,99,0.25)' }}>
            <DialogHeader className="text-left">
              <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// SEARCH</div>
              <DialogTitle className="text-white text-2xl font-black tracking-tight">
                Search videos
              </DialogTitle>
              <DialogDescription className="text-white/60 mt-1">
                Find any uploaded mission video by name or status.
              </DialogDescription>
            </DialogHeader>
            <div className="mt-5">
              <input
                type="text"
                autoFocus
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Type video name (e.g. input2, cansat)…"
                className="w-full rounded-xl border border-white/15 bg-black/50 px-4 py-3 text-sm text-white placeholder-white/40 outline-none focus:border-[#FF2E63]"
              />
            </div>
            <div className="mt-4 max-h-64 overflow-y-auto space-y-2">
              {videos
                .filter((v) => {
                  const q = searchQuery.trim().toLowerCase();
                  if (!q) return true;
                  return (
                    (v.filename || '').toLowerCase().includes(q) ||
                    (v.status || '').toLowerCase().includes(q) ||
                    (v.video_id || '').toLowerCase().includes(q)
                  );
                })
                .map((v) => (
                  <button
                    key={v.video_id}
                    type="button"
                    onClick={() => {
                      handleLibraryVideoClick(v);
                      setShowSearchModal(false);
                    }}
                    className="w-full text-left p-3 rounded-xl border border-white/10 bg-white/[0.03] hover:border-[#FF2E63]/60 hover:bg-white/[0.06] transition-colors flex items-center justify-between gap-3"
                  >
                    <div className="min-w-0">
                      <div className="text-sm font-semibold text-white truncate">{v.filename}</div>
                      <div className="text-[11px] font-mono text-white/40 mt-0.5">
                        {v.status?.toUpperCase() || 'UPLOADED'}
                      </div>
                    </div>
                    <span className="text-xs font-mono text-[#FF6A2C] shrink-0">Open →</span>
                  </button>
                ))}
              {videos.filter((v) => {
                const q = searchQuery.trim().toLowerCase();
                if (!q) return true;
                return (
                  (v.filename || '').toLowerCase().includes(q) ||
                  (v.status || '').toLowerCase().includes(q) ||
                  (v.video_id || '').toLowerCase().includes(q)
                );
              }).length === 0 && (
                <div className="text-center py-8 text-sm text-white/40">
                  No matching videos found.
                </div>
              )}
            </div>
          </div>
        </DialogContent>
      </Dialog>

      <Dialog open={showTrackingModal} onOpenChange={setShowTrackingModal}>
        <DialogContent
          className="max-w-lg border-none p-0 bg-transparent shadow-none"
          data-testid="tracking-only-modal"
        >
          <div className="rounded-3xl border border-white/10 p-8" style={{ background: 'rgba(14,14,14,0.95)', backdropFilter: 'blur(24px)', boxShadow: '0 0 60px rgba(255,46,99,0.25)' }}>
            <DialogHeader className="text-left">
              <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">// TRACKING ONLY</div>
              <DialogTitle className="text-white text-2xl font-black tracking-tight">
                BoT-SORT Object Tracking
              </DialogTitle>
              <DialogDescription className="text-white/60 mt-1">
                Runs tracking without stabilization on <span className="font-mono text-white">{typeof videoFile === 'string' ? videoFile : videoFile?.name || videoId}</span>.
              </DialogDescription>
            </DialogHeader>

            <div className="mt-5 space-y-4">
              <div className="rounded-xl bg-white/5 border border-white/10 p-3 flex items-center justify-between">
                <div>
                  <div className="text-[10px] font-mono text-white/40">TRACKER</div>
                  <div className="text-xs font-mono text-[#FF6A2C] mt-0.5">BoT-SORT</div>
                </div>
                <span className="text-[11px] font-mono text-white/60">ID Lock</span>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-1 lg:grid-cols-2 gap-3">
                <div className="p-3.5 rounded-xl bg-white/5 border border-white/10">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[10px] font-mono text-white/40 tracking-widest">CONF</span>
                    <span className="text-xs font-mono text-[#FF2E63]">{confidenceThreshold[0].toFixed(2)}</span>
                  </div>
                  <Slider
                    data-testid="tracking-modal-conf-slider"
                    value={confidenceThreshold}
                    onValueChange={setConfidenceThreshold}
                    min={0}
                    max={1}
                    step={0.05}
                  />
                </div>
                <div className="p-3.5 rounded-xl bg-white/5 border border-white/10">
                  <div className="flex items-center justify-between mb-2">
                    <span className="text-[10px] font-mono text-white/40 tracking-widest">IOU</span>
                    <span className="text-xs font-mono text-[#FF6A2C]">{iouThreshold[0].toFixed(2)}</span>
                  </div>
                  <Slider
                    data-testid="tracking-modal-iou-slider"
                    value={iouThreshold}
                    onValueChange={setIouThreshold}
                    min={0}
                    max={1}
                    step={0.05}
                  />
                </div>
              </div>

              {trackingProcessing && (
                <div className="p-4 rounded-xl bg-white/5 border border-[#FF2E63]/40">
                  <div className="flex items-center justify-between text-xs font-mono text-white mb-2">
                    <span>{trackingStatus?.stage || 'TRACKING'}</span>
                    <span>{Math.round(trackingProgress)}%</span>
                  </div>
                  <div className="w-full h-2 rounded-full bg-white/10 overflow-x-hidden">
                    <div
                      className="h-full transition-all"
                      style={{
                        width: `${trackingProgress}%`,
                        background: 'linear-gradient(135deg, #FF1A8C 0%, #FF4500 100%)',
                      }}
                    />
                  </div>
                </div>
              )}

              {trackingVideoKey > 0 && !trackingProcessing && (
                <div className="text-xs font-mono text-emerald-400">
                  Latest tracked output synced to workspace player.
                </div>
              )}
            </div>

            <div className="mt-6 flex gap-3">
              <button
                type="button"
                onClick={() => setShowTrackingModal(false)}
                className="flex-1 py-3 rounded-xl bg-white/5 text-white/70 hover:bg-white/10 hover:text-white transition-colors font-semibold text-sm"
              >
                Close
              </button>
              <button
                type="button"
                onClick={runTrackingOnly}
                disabled={trackingProcessing || !videoId}
                className="flex-1 py-3 rounded-xl text-white font-bold text-sm transition-all disabled:opacity-50"
                style={{ background: 'linear-gradient(135deg, #FF1A8C 0%, #FF4500 100%)' }}
              >
                {trackingProcessing ? `Tracking ${Math.round(trackingProgress)}%…` : 'Run Tracking Only'}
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
          <UploadSpeedModal open={Boolean(pendingUploadFiles?.length)} files={pendingUploadFiles} uploading={uploadSubmitting} onCancel={() => setPendingUploadFiles(null)} onConfirm={confirmVideoUpload} />
    </div>
  );
}
