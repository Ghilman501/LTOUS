import { useState, useEffect, useMemo, useRef, useCallback } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import {
  LineChart, Line, BarChart, Bar, AreaChart, Area,
  XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer
} from 'recharts';
import { ArrowLeft, TrendUp, Cube, Clock, Play, Pause, FileVideo, DownloadSimple } from '@phosphor-icons/react';
import { toast } from 'sonner';
import { toPng } from 'html-to-image';

const API = `${process.env.REACT_APP_BACKEND_URL}/api/v1`;

export default function Analysis() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [videos, setVideos] = useState([]);
  const [selectedVideo, setSelectedVideo] = useState(null);
  const [analysis, setAnalysis] = useState(null);
  const [loading, setLoading] = useState(true);
  const [analysisLoading, setAnalysisLoading] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [currentFrameIndex, setCurrentFrameIndex] = useState(0);
  const [animationFrameId, setAnimationFrameId] = useState(null);
  const [error, setError] = useState(null);
  const videoIdFromUrl = params.get('video') || null;

  const jitterChartRef = useRef(null);
  const qualityChartRef = useRef(null);
  const displacementChartRef = useRef(null);

  useEffect(() => {
    loadVideos();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (videoIdFromUrl && videos.length > 0) {
      const found = videos.find(v => v.video_id === videoIdFromUrl);
      if (found) setSelectedVideo(found);
      else setSelectedVideo(videos[0] || null);
    } else if (!videoIdFromUrl && videos.length > 0 && !selectedVideo) {
      setSelectedVideo(videos[0]);
    }
  }, [videos, videoIdFromUrl, selectedVideo]);

  useEffect(() => {
    if (selectedVideo) {
      loadAnalysis(selectedVideo.video_id);
    }
  }, [selectedVideo]);

  const loadVideos = async () => {
    try {
      const { data } = await axios.get(`${API}/videos`, { withCredentials: true });
      const list = data.videos || [];
      setVideos(list);
      if (videoIdFromUrl) {
        const found = list.find(v => v.video_id === videoIdFromUrl);
        if (found) setSelectedVideo(found);
        else if (list.length > 0) setSelectedVideo(list[0]);
      } else if (list.length > 0) {
        setSelectedVideo(list[0]);
      }
    } catch (_) {
      setVideos([]);
    } finally {
      setLoading(false);
    }
  };

  const loadAnalysis = async (id) => {
    setAnalysisLoading(true);
    setError(null);
    try {
      const { data } = await axios.get(`${API}/analysis/${id}`, { withCredentials: true });
      setAnalysis(data);
      setCurrentFrameIndex(0);
    } catch (err) {
      if (err.response?.status === 404) {
        setError(err.response.data?.detail || 'Analysis not generated for this video.');
      } else {
        toast.error('Failed to load analysis');
      }
    } finally {
      setAnalysisLoading(false);
    }
  };

  const summary = useMemo(() => analysis?.comparison || {}, [analysis]);
  const beforeFrames = useMemo(() => analysis?.before?.frames || [], [analysis]);
  const afterFrames = useMemo(() => analysis?.after?.frames || [], [analysis]);
  const frames = useMemo(() => afterFrames, [afterFrames]);
  const currentFrame = useMemo(() => frames[currentFrameIndex] || null, [frames, currentFrameIndex]);
  const totalFrames = afterFrames.length || beforeFrames.length || 0;

  useEffect(() => {
    if (!playing || !frames.length) return;
    const id = requestAnimationFrame(() => {
      setCurrentFrameIndex(prev => {
        if (prev >= frames.length - 1) {
          setPlaying(false);
          return frames.length - 1;
        }
        return prev + 1;
      });
    });
    setAnimationFrameId(id);
    return () => cancelAnimationFrame(id);
  }, [playing, frames.length]);

  useEffect(() => {
    return () => {
      if (animationFrameId) cancelAnimationFrame(animationFrameId);
    };
  }, []);

  const togglePlay = () => setPlaying(!playing);
  const resetPlayback = () => {
    setPlaying(false);
    setCurrentFrameIndex(0);
  };
  const setFrameFromSlider = (val) => {
    setPlaying(false);
    setCurrentFrameIndex(Math.round(val));
  };

  const chartData = useMemo(() => {
    const len = Math.max(beforeFrames.length, afterFrames.length);
    return Array.from({ length: len }, (_, i) => {
      const before = beforeFrames[i] || {};
      const after = afterFrames[i] || {};
      return {
        frame: before.frame_number ?? after.frame_number ?? i,
        jitter_before: before.jitter_before ?? 0,
        jitter_after: after.jitter_after ?? after.jitter_before ?? 0,
        displacement_before: Math.sqrt((before.dx ?? 0) ** 2 + (before.dy ?? 0) ** 2),
        displacement_after: Math.sqrt((after.dx ?? 0) ** 2 + (after.dy ?? 0) ** 2),
        confidence: after.avg_confidence ?? before.avg_confidence ?? 0,
        detection_count: after.detection_count ?? before.detection_count ?? 0,
      };
    });
  }, [beforeFrames, afterFrames]);

  const detectionQualityData = useMemo(() => {
    if (!afterFrames.length && !beforeFrames.length) return [];
    const total = Math.max(beforeFrames.length, afterFrames.length);
    const beforeDetections = beforeFrames.filter(f => (f.detection_count ?? 0) > 0).length;
    const afterDetections = afterFrames.filter(f => (f.detection_count ?? 0) > 0).length;
    const avgConfBefore = beforeFrames.length
      ? beforeFrames.reduce((acc, f) => acc + (f.avg_confidence ?? 0), 0) / beforeFrames.length
      : 0;
    const avgConfAfter = afterFrames.length
      ? afterFrames.reduce((acc, f) => acc + (f.avg_confidence ?? 0), 0) / afterFrames.length
      : 0;
    return [
      { metric: 'Detections', before: beforeDetections, after: afterDetections },
      { metric: 'Avg Confidence', before: Math.round(avgConfBefore * 100), after: Math.round(avgConfAfter * 100) },
    ];
  }, [beforeFrames, afterFrames]);

  const downloadChart = useCallback(async (ref, name) => {
    if (!ref.current) return;
    try {
      const dataUrl = await toPng(ref.current, { cacheBust: true, backgroundColor: '#ffffff' });
      const link = document.createElement('a');
      link.download = `${name}.png`;
      link.href = dataUrl;
      link.click();
      toast.success('Chart downloaded');
    } catch (err) {
      toast.error('Failed to download chart');
    }
  }, []);

  if (loading || (!videos.length && !error)) {
    return (
      <div className="min-h-screen bg-white py-24 text-center text-black/50">
        Loading analysis…
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-white">
      {/* Header */}
      <header className="w-full px-8 lg:px-12 py-5 flex items-center justify-between bg-white sticky top-0 z-50 border-b border-black/5">
        <div className="flex items-center gap-2">
          <div className="w-7 h-7 rounded-md fluid-gradient-static" />
          <span className="text-xl font-black tracking-tight text-black">LTOUS</span>
        </div>
          <Button
          data-testid="back-button"
          onClick={() => navigate(-1)}
          variant="ghost"
          className="rounded-full text-black hover:bg-black/5"
        >
          <ArrowLeft size={18} weight="bold" className="mr-2" />
          Back to Workspace
        </Button>
      </header>

      {/* Error State */}
      {error && (
        <div className="px-4 sm:px-6 lg:px-8 py-20 text-center">
          <div className="w-16 h-16 rounded-full bg-black/5 mx-auto mb-4 flex items-center justify-center">
            <FileVideo size={32} weight="duotone" color="#FF4500" className="text-[#FF4500]" />
          </div>
          <h3 className="text-xl font-bold text-black mb-2">Analysis Not Available</h3>
          <p className="text-black/60 max-w-md mx-auto">{error}</p>
          <div className="mt-6 flex gap-3 justify-center">
            <Button onClick={() => navigate('/dashboard')} variant="outline">
              Back to Workspace
            </Button>
          </div>
        </div>
      )}

      {!error && (
        <>
          {/* Video Selector */}
          <section className="px-4 sm:px-6 lg:px-8 py-6">
            <div className="max-w-6xl mx-auto">
              <div className="flex items-center justify-between mb-6">
                <div>
                  <div className="text-xs font-mono tracking-widest text-[#FF2E63]">// ANALYSIS</div>
                  <h1 className="text-2xl font-bold text-black mt-1">Stabilization Analysis — Before vs After</h1>
                </div>
                <div className="flex items-center gap-3">
                  <select
                    value={selectedVideo?.video_id || ''}
                    onChange={(e) => {
                      const v = videos.find(vid => vid.video_id === e.target.value);
                      if (v) setSelectedVideo(v);
                    }}
                    className="rounded-lg border border-black/10 bg-black/5 px-4 py-2 text-sm text-black focus:outline-none focus:border-[#FF2E63]"
                  >
                    {videos.map(v => (
                      <option key={v.video_id} value={v.video_id}>
                        {v.filename}
                      </option>
                    ))}
                  </select>
                  <Button
                    onClick={() => selectedVideo && loadAnalysis(selectedVideo.video_id)}
                    size="sm"
                    variant="outline"
                    className="flex items-center gap-2"
                  >
                    Refresh
                  </Button>
                </div>
              </div>

              {/* Summary KPI Cards */}
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-8" data-testid="summary-grid">
                {[
                  { label: 'Jitter Reduction', value: `${summary.jitter_reduction_pct ?? 0}%`, icon: TrendUp, color: '#FF2E63' },
                  { label: 'Jitter Before', value: `${(summary.avg_jitter_before ?? 0).toFixed(2)} px`, icon: Cube, color: '#FF1A8C' },
                  { label: 'Jitter After', value: `${(summary.avg_jitter_after ?? 0).toFixed(2)} px`, icon: FileVideo, color: '#FF6A2C' },
                  { label: 'Processing Time', value: `${summary.processing_time_sec ?? 0}s`, icon: Clock, color: '#FF4500' },
                ].map((m) => {
                  const Icon = m.icon;
                  return (
                    <div key={m.label} className="rounded-2xl border border-black/10 p-5 hover:border-[#FF2E63]/30 transition-colors">
                      <div className="flex items-start justify-between">
                        <div>
                          <div className="text-xs font-mono tracking-widest" style={{ color: m.color }}>{m.label.toUpperCase()}</div>
                          <div className="text-3xl font-black text-black mt-2 font-mono">{m.value}</div>
                        </div>
                        <div className="w-9 h-9 rounded-lg flex items-center justify-center" style={{ backgroundColor: `${m.color}15` }}>
                          <Icon size={18} weight="bold" color={m.color} />
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </section>

          {/* Charts */}
          {chartData.length > 0 && (
            <section className="px-4 sm:px-6 lg:px-8 mb-12">
              <div className="max-w-6xl mx-auto space-y-8">
                {/* Jitter Timeline */}
                <div ref={jitterChartRef} className="rounded-2xl border border-black/10 p-6 bg-white" data-testid="jitter-chart">
                  <div className="flex items-center justify-between mb-4">
                    <div>
                      <div className="text-xs font-mono tracking-widest text-[#FF2E63]">// TIMELINE</div>
                      <h3 className="text-xl font-bold text-black mt-1">Frame Jitter (px) — Before vs After</h3>
                    </div>
                    <div className="flex items-center gap-4">
                      <div className="flex items-center gap-4 text-xs font-medium">
                        <div className="flex items-center gap-2">
                          <span className="w-3 h-3 rounded-full" style={{ backgroundColor: '#FF1A8C' }} />
                          <span className="text-black/60">Before</span>
                        </div>
                        <div className="flex items-center gap-2">
                          <span className="w-3 h-3 rounded-full" style={{ backgroundColor: '#FF6A2C' }} />
                          <span className="text-black/60">After</span>
                        </div>
                      </div>
                      <Button size="sm" variant="outline" onClick={() => downloadChart(jitterChartRef, 'jitter_comparison')}>
                        <DownloadSimple size={14} weight="bold" className="mr-1" /> Save Image
                      </Button>
                    </div>
                  </div>
                  <ResponsiveContainer width="100%" height={280}>
                    <AreaChart data={chartData}>
                      <defs>
                        <linearGradient id="beforeGrad" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="0%" stopColor="#FF1A8C" stopOpacity={0.4} />
                          <stop offset="100%" stopColor="#FF1A8C" stopOpacity={0} />
                        </linearGradient>
                        <linearGradient id="afterGrad" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="0%" stopColor="#FF6A2C" stopOpacity={0.4} />
                          <stop offset="100%" stopColor="#FF6A2C" stopOpacity={0} />
                        </linearGradient>
                      </defs>
                      <CartesianGrid strokeDasharray="3 3" stroke="rgba(0,0,0,0.06)" />
                      <XAxis dataKey="frame" stroke="#888" style={{ fontSize: '11px' }} />
                      <YAxis stroke="#888" style={{ fontSize: '11px' }} />
                      <Tooltip contentStyle={{ backgroundColor: '#fff', border: '1px solid #FF2E63', borderRadius: 12 }} />
                      <Area type="monotone" dataKey="jitter_before" stroke="#FF1A8C" strokeWidth={2} fill="url(#beforeGrad)" name="Before" />
                      <Area type="monotone" dataKey="jitter_after" stroke="#FF6A2C" strokeWidth={2} fill="url(#afterGrad)" name="After" />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>

                {/* Detection Quality & Displacement */}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
                  <div ref={qualityChartRef} className="rounded-2xl border border-black/10 p-6 bg-white" data-testid="quality-chart">
                    <div className="flex items-center justify-between mb-4">
                      <div>
                        <div className="text-xs font-mono tracking-widest text-[#FF6A2C]">// QUALITY</div>
                        <h3 className="text-lg font-bold text-black mt-1">Detection Quality Metrics</h3>
                      </div>
                      <Button size="sm" variant="outline" onClick={() => downloadChart(qualityChartRef, 'detection_quality')}>
                        <DownloadSimple size={14} weight="bold" className="mr-1" /> Save Image
                      </Button>
                    </div>
                    <ResponsiveContainer width="100%" height={240}>
                      <BarChart data={detectionQualityData}>
                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(0,0,0,0.06)" />
                        <XAxis dataKey="metric" stroke="#888" style={{ fontSize: '11px' }} />
                        <YAxis stroke="#888" style={{ fontSize: '11px' }} />
                        <Tooltip contentStyle={{ backgroundColor: '#fff', border: '1px solid #FF4500', borderRadius: 12 }} />
                        <Legend />
                        <Bar dataKey="before" fill="#FF1A8C" radius={[6, 6, 0, 0]} name="Before" />
                        <Bar dataKey="after" fill="#FF4500" radius={[6, 6, 0, 0]} name="After" />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>

                  <div ref={displacementChartRef} className="rounded-2xl border border-black/10 p-6 bg-white" data-testid="displacement-chart">
                    <div className="flex items-center justify-between mb-4">
                      <div>
                        <div className="text-xs font-mono tracking-widest text-[#FF4500]">// MOTION</div>
                        <h3 className="text-xl font-bold text-black mt-1 mb-4">Frame Displacement Over Time</h3>
                      </div>
                      <Button size="sm" variant="outline" onClick={() => downloadChart(displacementChartRef, 'frame_displacement')}>
                        <DownloadSimple size={14} weight="bold" className="mr-1" /> Save Image
                      </Button>
                    </div>
                    <ResponsiveContainer width="100%" height={240}>
                      <LineChart data={chartData}>
                        <CartesianGrid strokeDasharray="3 3" stroke="rgba(0,0,0,0.06)" />
                        <XAxis dataKey="frame" stroke="#888" style={{ fontSize: '11px' }} />
                        <YAxis stroke="#888" style={{ fontSize: '11px' }} />
                        <Tooltip contentStyle={{ backgroundColor: '#fff', border: '1px solid #FF2E63', borderRadius: 12 }} />
                        <Legend />
                        <Line type="monotone" dataKey="displacement_before" stroke="#FF1A8C" strokeWidth={2.5} dot={false} name="Before Stabilization" />
                        <Line type="monotone" dataKey="displacement_after" stroke="#FF6A2C" strokeWidth={2.5} dot={false} name="After Stabilization" />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}
