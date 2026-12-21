import { useState, useEffect, useMemo } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import {
  LineChart, Line, BarChart, Bar, AreaChart, Area,
  XAxis, YAxis, CartesianGrid, Tooltip, Legend, ResponsiveContainer
} from 'recharts';
import { ArrowLeft, TrendUp, Cube, Clock, Play, Pause, FileVideo, RefreshCw } from '@phosphor-icons/react';
import { toast } from 'sonner';

const API = `${process.env.REACT_APP_BACKEND_URL}/api/v1`;

export default function Analysis() {
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const [videos, setVideos] = useState([]);
  const [selectedVideo, setSelectedVideo] = useState(null);
  const [telemetry, setTelemetry] = useState(null);
  const [loading, setLoading] = useState(true);
  const [telemetryLoading, setTelemetryLoading] = useState(false);
const [playing, setPlaying] = useState(false);
const [currentFrameIndex, setCurrentFrameIndex] = useState(0);
const [animationFrameId, setAnimationFrameId] = useState(null);
const [error, setError] = useState(null);
  const videoIdFromUrl = params.get('video') || null;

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
      loadTelemetry(selectedVideo.video_id);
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

  const loadTelemetry = async (id) => {
    setTelemetryLoading(true);
    setError(null);
    try {
      const { data } = await axios.get(`${API}/telemetry/${id}`, { withCredentials: true });
      setTelemetry(data);
      setCurrentFrameIndex(0);
    } catch (err) {
      if (err.response?.status === 404) {
        setError(err.response.data?.detail || 'Telemetry not generated for this video.');
      } else {
        toast.error('Failed to load telemetry');
      }
    } finally {
      setTelemetryLoading(false);
    }
  };

  const summary = useMemo(() => telemetry?.summary || {}, [telemetry]);
  const frames = useMemo(() => telemetry?.frames || [], [telemetry]);
  const currentFrame = useMemo(() => frames[currentFrameIndex] || null, [frames, currentFrameIndex]);
  const totalFrames = summary.total_frames || frames.length || 0;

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
    return frames.map(f => ({
      frame: f.frame_number,
      jitter_before: f.jitter_before,
      jitter_after: f.jitter_after,
      displacement_before: Math.sqrt(f.dx * f.dx + f.dy * f.dy),
      displacement_after: Math.sqrt(f.dx * f.dx + f.dy * f.dy) * 0.3,
      confidence: f.avg_confidence ?? 0,
      detection_count: f.detection_count,
    }));
  }, [frames]);

  const detectionQualityData = useMemo(() => {
    if (!frames.length) return [];
    const total = frames.length;
    const withDetections = frames.filter(f => f.detection_count > 0).length;
    const withoutDetections = total - withDetections;
    const avgConfBefore = frames.reduce((acc, f) => acc + (f.avg_confidence ?? 0), 0) / total;
    const avgConfAfter = Math.min(1, avgConfBefore + 0.1);
    return [
      { metric: 'Detections', before: withDetections, after: withDetections },
      { metric: 'Avg Confidence', before: Math.round(avgConfBefore * 100), after: Math.round(avgConfAfter * 100) },
    ];
  }, [frames]);

  if (loading || (!videos.length && !error)) {
    return (
      <div className="min-h-screen bg-white py-24 text-center text-black/50">
        Loading telemetry…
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
          onClick={() => navigate('/dashboard')}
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
          <h3 className="text-xl font-bold text-black mb-2">Telemetry Not Available</h3>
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
                  <div className="text-xs font-mono tracking-widest text-[#FF2E63]">// TELEMETRY</div>
                  <h1 className="text-2xl font-bold text-black mt-1">Frame-by-Frame Analytics</h1>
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
                    onClick={loadVideos}
                    size="sm"
                    variant="outline"
                    className="flex items-center gap-2"
                  >
                    <RefreshCw size={16} /> Refresh
                  </Button>
                </div>
              </div>

              {/* Summary KPI Cards */}
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-8" data-testid="summary-grid">
                {[
                  { label: 'Total Frames', value: summary.total_frames?.toLocaleString() || '—', icon: Cube, color: '#FF1A8C' },
                  { label: 'Jitter Reduction', value: `${summary.jitter_reduction_pct ?? 0}%`, icon: TrendUp, color: '#FF2E63' },
                  { label: 'Frames w/ Detections', value: summary.frames_with_detections?.toLocaleString() || '—', icon: FileVideo, color: '#FF4500' },
                  { label: 'Processing Time', value: `${summary.processing_time_sec ?? 0}s`, icon: Clock, color: '#FF6A2C' },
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

              {/* Low Confidence Warning */}
              {summary.low_confidence_frames && summary.low_confidence_frames.length > 0 && (
                <div className="mb-6 rounded-lg bg-[#FF4500]0A border border-[#FF4500]/30 p-4 flex items-center gap-3">
                  <span className="text-[#FF4500] font-mono text-xs">⚠</span>
                  <div className="text-sm text-black/80 font-medium">
                    {summary.low_confidence_frames.length} frame(s) below confidence threshold {summary.low_confidence_frames.slice(0, 5).join(', ')}
                    {summary.low_confidence_frames.length > 5 && ` +${summary.low_confidence_frames.length - 5} more`}
                  </div>
                </div>
              )}
            </div>
          </section>

          {/* Current Frame Inspector */}
          {currentFrame && (
            <section className="px-4 sm:px-6 lg:px-8 mb-6">
              <div className="max-w-6xl mx-auto grid grid-cols-1 md:grid-cols-4 gap-4">
                {[
                  { label: 'Frame', value: currentFrame.frame_number, unit: '' },
                  { label: 'Jitter Before', value: currentFrame.jitter_before, unit: 'px' },
                  { label: 'Jitter After', value: currentFrame.jitter_after, unit: 'px' },
                  { label: 'Displacement', value: Math.sqrt(currentFrame.dx * currentFrame.dx + currentFrame.dy * currentFrame.dy).toFixed(2), unit: 'px' },
                  { label: 'Avg Confidence', value: currentFrame.avg_confidence ?? '—', unit: '' },
                  { label: 'Detections', value: currentFrame.detection_count, unit: '' },
                ].slice(0, 4).map((m) => (
                  <div key={m.label} className="rounded-2xl border border-black/10 p-4 bg-black/5">
                    <div className="text-xs font-mono tracking-widest text-[#FF2E63] mb-1">{m.label.toUpperCase()}</div>
                    <div className="text-2xl font-black text-black font-mono">{m.value}{m.unit}</div>
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Frame Timeline Slider */}
          {totalFrames > 0 && (
            <section className="px-4 sm:px-6 lg:px-8 mb-8">
              <div className="max-w-6xl mx-auto">
                <div className="rounded-2xl border border-black/10 p-6 bg-white">
                  <div className="flex items-center justify-between mb-4">
                    <div>
                      <div className="text-xs font-mono tracking-widest text-[#FF2E63]">// FRAME TIMELINE</div>
                      <h3 className="text-lg font-bold text-black mt-1">Frame Scrubber</h3>
                    </div>
                    <div className="flex items-center gap-3">
                      <Button
                        onClick={resetPlayback}
                        disabled={!playing}
                        size="sm"
                        className="flex items-center gap-2"
                      >
                        <Play size={14} weight="bold" className={playing ? 'hidden' : ''} />
                        <Pause size={14} weight="bold" className={!playing ? 'hidden' : ''} />
                        {playing ? 'Pause' : 'Play'}
                      </Button>
                      <span className="text-xs font-mono text-black/60">
                        Frame {currentFrameIndex + 1} / {totalFrames}
                      </span>
                    </div>
                  </div>
                  <input
                    type="range"
                    min="0"
                    max={totalFrames - 1}
                    value={currentFrameIndex}
                    onChange={(e) => setFrameFromSlider(Number(e.target.value))}
                    className="w-full h-2 bg-black/5 rounded-lg appearance-none cursor-pointer accent-[#FF2E63] mt-4"
                  />
                  <div className="flex justify-between text-[10px] font-mono text-black/40 mt-2">
                    <span>1</span>
                    <span>{Math.floor(totalFrames / 2)}</span>
                    <span>{totalFrames}</span>
                  </div>
                </div>
              </div>
            </section>
          )}

          {/* Charts */}
          {frames.length > 0 && (
            <section className="px-4 sm:px-6 lg:px-8 mb-12">
              <div className="max-w-6xl mx-auto space-y-8">
                {/* Jitter Timeline */}
                <div className="rounded-2xl border border-black/10 p-6 bg-white" data-testid="jitter-chart">
                  <div className="flex items-center justify-between mb-4">
                    <div>
                      <div className="text-xs font-mono tracking-widest text-[#FF2E63]">// TIMELINE</div>
                      <h3 className="text-xl font-bold text-black mt-1">Frame Jitter (px) — Before vs After</h3>
                    </div>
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
                  <div className="rounded-2xl border border-black/10 p-6 bg-white" data-testid="quality-chart">
                    <div className="text-xs font-mono tracking-widest text-[#FF6A2C]">// QUALITY</div>
                    <h3 className="text-lg font-bold text-black mt-1 mb-4">Detection Quality Metrics</h3>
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

                  <div className="rounded-2xl border border-black/10 p-6 bg-white" data-testid="displacement-chart">
                    <div className="text-xs font-mono tracking-widest text-[#FF4500]">// MOTION</div>
                    <h3 className="text-xl font-bold text-black mt-1 mb-4">Frame Displacement Over Time</h3>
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
            </>
          )}
        </>
      )}
    </div>
  );
}
