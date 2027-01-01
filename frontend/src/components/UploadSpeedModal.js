import { useState, useEffect } from 'react';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';

const PRESETS = [
  { value: 1, label: '1x', sub: 'Normal' },
  { value: 0.5, label: '0.5x', sub: 'Half' },
  { value: 0.25, label: '0.25x', sub: 'Quarter' },
  { value: 0.2, label: '0.2x', sub: 'Slow' },
  { value: 0.1, label: '0.1x', sub: 'Ultra Slow' },
];

export default function UploadSpeedModal({ open, files, uploading, onCancel, onConfirm }) {
  const [speed, setSpeed] = useState(1);
  const [duration, setDuration] = useState(null);

  useEffect(() => {
    if (!open || !files?.length) return;
    setSpeed(1);
    setDuration(null);
    const url = URL.createObjectURL(files[0]);
    const v = document.createElement('video');
    v.preload = 'metadata';
    v.onloadedmetadata = () => {
      if (Number.isFinite(v.duration) && v.duration > 0) setDuration(v.duration);
    };
    v.src = url;
    return () => { v.src = ''; URL.revokeObjectURL(url); };
  }, [open, files]);

  const count = files?.length || 0;
  const label = count > 1 ? `${count} videos selected` : (files?.[0]?.name || 'video');
  const speedText = Number(speed).toFixed([1, 0.5, 0.2, 0.1].includes(speed) ? 1 : 2).replace(/\.0$/, '') + 'x';
  const outDur = duration ? (duration / speed).toFixed(1) : null;

  return (
    <Dialog open={open} onOpenChange={(v) => { if (!v && !uploading) onCancel(); }}>
      <DialogContent className="bg-[#0F0F0F] border border-white/10 text-white max-w-md">
        <DialogHeader>
          <DialogTitle className="text-base font-semibold">Upload Video Speed</DialogTitle>
          <DialogDescription className="text-xs text-white/60 truncate">{label}</DialogDescription>
        </DialogHeader>
        <div className="space-y-4 pt-1">
          <div className="grid grid-cols-5 gap-2">
            {PRESETS.map((p) => {
              const active = Math.abs(speed - p.value) < 0.001;
              return (
                <button key={p.value} type="button" disabled={uploading} onClick={() => setSpeed(p.value)}
                  className={`rounded-lg border px-1.5 py-2 text-center transition-colors ${active ? 'border-[#FF2E63] bg-[#FF2E63]/15 text-white' : 'border-white/10 bg-white/5 text-white/70 hover:bg-white/10'}`}>
                  <div className="text-xs font-bold">{p.label}</div>
                  <div className="text-[10px] text-white/50">{p.sub}</div>
                </button>
              );
            })}
          </div>
          <div className="space-y-1.5">
            <div className="flex items-center justify-between text-xs">
              <span className="text-white/60">Fine-tune speed</span>
              <span className="font-mono font-semibold text-[#FF6A2C]">{speedText}</span>
            </div>
            <input type="range" min="0.1" max="1" step="0.05" value={speed} disabled={uploading}
              onChange={(e) => setSpeed(parseFloat(e.target.value))} className="w-full accent-[#FF2E63] cursor-pointer" />
          </div>
          <div className="rounded-lg border border-white/10 bg-black/50 px-3 py-2 text-xs space-y-1">
            {duration ? (
              <div className="flex items-center justify-between font-mono">
                <span className="text-white/60">Original: {duration.toFixed(1)}s</span>
                <span className="text-white">Saved as: <span className="text-[#FF6A2C] font-semibold">{outDur}s</span></span>
              </div>
            ) : (
              <div className="text-white/50">Selected speed: <span className="font-mono text-white">{speedText}</span></div>
            )}
            <p className="text-[11px] text-white/45 leading-snug">
              {speed < 1 ? 'Video file is re-timed with ffmpeg keeping every original frame (fast AI processing, audio removed).' : 'Uploads the original video without re-encoding.'}
            </p>
          </div>
          <div className="flex items-center justify-end gap-2 pt-1">
            <Button type="button" variant="outline" disabled={uploading} onClick={onCancel} className="border-white/15 text-white/80 hover:bg-white/10">Cancel</Button>
            <Button type="button" disabled={uploading} onClick={() => onConfirm(speed)} className="bg-[#FF2E63] hover:bg-[#FF2E63]/90 text-white font-semibold">
              {uploading ? `Uploading (${speedText})...` : (speed < 1 ? `Upload at ${speedText}` : 'Upload Video')}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
