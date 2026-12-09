import React from 'react';
import {AbsoluteFill, Img, interpolate, random, staticFile, useCurrentFrame, useVideoConfig} from 'remotion';
import {getWaveformPortion, useAudioData} from '@remotion/media-utils';
import {z} from 'zod';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {safeArea} from '../../theme/safe';
import {formatLocal, useEnvelope} from '../../lib/motion';
import {revealChars, splitMuted} from '../../lib/transcript';
import {BodycamPlate} from '../../plates/BodycamPlate';

export const callSegmentSchema = z.object({
	t: z.number(),
	end: z.number(),
	/** On-screen speaker tag, e.g. "Dispatcher", "911 Caller" (roles, never names) */
	label: z.string(),
	side: z.enum(['caller', 'agency']),
	text: z.string(),
	muted: z.array(z.tuple([z.number(), z.number()])).default([]),
});

export const callVisualizerSchema = z.object({
	segments: z.array(callSegmentSchema),
	/** Incident-clock second the call connected (911 source offset) */
	callStart: z.number(),
	/** Incident-clock second at frame 0 */
	tStart: z.number(),
	t0: z.string(),
	timezone: z.string(),
	eyebrow: z.string().default('911 call'),
	/** Call audio (URL or /public path). Its t=0 = callStart. Omit to synthesize a level from the transcript timing. */
	audioSrc: z.string().optional(),
	/** Still to dim behind the panel (URL or /public path). Omit to use the stand-in plate. */
	still: z.string().optional(),
	/** reveal: words appear as spoken. block: whole line at once. */
	captionMode: z.enum(['reveal', 'block']).default('reveal'),
	windowSeconds: z.number().default(8),
});
export type CallVisualizerProps = z.infer<typeof callVisualizerSchema>;
type Seg = z.infer<typeof callSegmentSchema>;

const BARS = 96;
const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;
const resolve = (s: string) => (/^(https?:|blob:|data:)/.test(s) ? s : staticFile(s));
const segAt = (segs: Seg[], t: number) => segs.find((s) => t >= s.t && t < s.end);
const sideColor = (side: Seg['side'] | undefined) => (side === 'agency' ? T.color.unit : side === 'caller' ? T.color.ink : T.color.hairline);

/** Deterministic speech-like level from transcript timing (stand-in when there's no audio file). */
const synthLevel = (segs: Seg[], t: number) => {
	const s = segAt(segs, t);
	if (!s) return 0.04 + 0.03 * random(`n${Math.floor(t * 12)}`);
	const edge = Math.min(1, (t - s.t) / 0.15, (s.end - t) / 0.15);
	const syllable = 0.55 + 0.45 * Math.abs(Math.sin(t * 9.3 + s.t));
	const gap = random(`g${Math.floor(t * 5)}`) < 0.12 ? 0.25 : 1; // pauses between words
	return edge * syllable * gap * (0.45 + 0.55 * random(`a${Math.floor(t * 14)}`));
};

const Wave: React.FC<{levels: number[]; times: number[]; segs: Seg[]; width: number; height: number}> = ({levels, times, segs, width, height}) => {
	const bw = width / BARS;
	return (
		<svg width={width} height={height} style={{display: 'block'}}>
			<line x1={0} x2={width} y1={height / 2} y2={height / 2} stroke={T.color.hairline} strokeWidth={1} />
			{levels.map((l, i) => {
				const h = Math.max(3, l * height * 0.92);
				const side = segAt(segs, times[i])?.side;
				// older bars fade toward the left edge
				const age = i / (BARS - 1);
				return <rect key={i} x={i * bw + bw * 0.2} y={(height - h) / 2} width={bw * 0.6} height={h} rx={bw * 0.3} fill={sideColor(side)} opacity={side ? 0.35 + 0.65 * age : 0.5} />;
			})}
		</svg>
	);
};

const SynthWave: React.FC<{segs: Seg[]; t: number; win: number; width: number; height: number}> = ({segs, t, win, width, height}) => {
	const times = Array.from({length: BARS}, (_, i) => t - win + ((i + 1) / BARS) * win);
	return <Wave levels={times.map((x) => synthLevel(segs, x))} times={times} segs={segs} width={width} height={height} />;
};

const AudioWave: React.FC<{src: string; callStart: number; segs: Seg[]; t: number; win: number; width: number; height: number}> = ({src, callStart, segs, t, win, width, height}) => {
	const data = useAudioData(resolve(src));
	const times = Array.from({length: BARS}, (_, i) => t - win + ((i + 1) / BARS) * win);
	if (!data) return <Wave levels={times.map(() => 0)} times={times} segs={segs} width={width} height={height} />;
	const start = t - win - callStart;
	const bars = getWaveformPortion({audioData: data, startTimeInSeconds: Math.max(0, start), durationInSeconds: win, numberOfSamples: BARS, normalize: true});
	const levels = times.map((x, i) => (x - callStart < 0 ? 0 : (bars[i]?.amplitude ?? 0)));
	return <Wave levels={levels} times={times} segs={segs} width={width} height={height} />;
};

const Caption: React.FC<{seg: Seg; t: number; mode: CallVisualizerProps['captionMode']; size: number}> = ({seg, t, mode, size}) => {
	const p = mode === 'block' ? 1 : (t - seg.t) / Math.max(0.5, seg.end - seg.t - 0.3);
	const n = revealChars(seg.text, p);
	let at = 0;
	return (
		<span>
			{splitMuted(seg.text, seg.muted).map((run, i) => {
				const start = at;
				at += run.text.length;
				const visible = Math.max(0, Math.min(run.text.length, n - start));
				if (run.muted)
					return visible > 0 ? (
						<span key={i} style={{display: 'inline-block', width: `${run.text.length * 0.52}em`, height: '0.62em', background: T.color.inkMuted, opacity: 0.55, borderRadius: 2, verticalAlign: 'baseline'}} />
					) : null;
				return (
					<span key={i}>
						{run.text.slice(0, visible)}
						<span style={{opacity: 0}}>{run.text.slice(visible)}</span>
					</span>
				);
			})}
		</span>
	);
};

/**
 * 911 audio as a picture: a rolling level meter colored by who is talking
 * (caller = warm white circle, dispatcher/agency = pale blue square), the
 * live caption with its speaker tag, and the call clock, over a dimmed still.
 */
export const CallVisualizer: React.FC<CallVisualizerProps> = (p) => {
	const frame = useCurrentFrame();
	const {width: W, height: H, fps} = useVideoConfig();
	const safe = safeArea(W, H);
	const portrait = H > W;
	const env = useEnvelope(0, 12, 10);
	const l1 = useEnvelope(T.motion.staggerFrames);
	const l2 = useEnvelope(T.motion.staggerFrames * 2);
	const l3 = useEnvelope(T.motion.staggerFrames * 3);
	const t = p.tStart + frame / fps;
	const segs = [...p.segments].sort((a, b) => a.t - b.t);

	// current caption: the segment being spoken, held 1.2 s after it ends
	const cur = segAt(segs, t) ?? [...segs].reverse().find((s) => s.end <= t && t - s.end < 1.2);
	const fade = cur ? Math.min(interpolate(t - cur.t, [0, 0.15], [0, 1], clamp), interpolate(t - cur.end, [0.9, 1.2], [1, 0], clamp)) : 0;
	const speaking = segAt(segs, t);

	const elapsed = Math.max(0, t - p.callStart);
	const mmss = `${String(Math.floor(elapsed / 60)).padStart(2, '0')}:${String(Math.floor(elapsed % 60)).padStart(2, '0')}`;
	const when = formatLocal(p.t0, p.callStart, p.timezone, {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', timeZoneName: 'short'});

	// distinct speakers, in order of first appearance
	const speakers: Seg[] = [];
	for (const s of segs) if (!speakers.some((x) => x.label === s.label)) speakers.push(s);

	const panelW = portrait ? W - safe.left * 2 : 1240;
	const waveH = portrait ? 220 : 200;
	const line = (prog: number): React.CSSProperties => ({opacity: prog, transform: `translateY(${(1 - prog) * 8}px)`});

	return (
		<AbsoluteFill>
			{/* dimmed still */}
			<AbsoluteFill style={{filter: 'blur(10px) brightness(0.32) saturate(0.6)', transform: 'scale(1.06)'}}>
				{p.still ? <Img src={resolve(p.still)} style={{width: '100%', height: '100%', objectFit: 'cover'}} /> : <BodycamPlate freeze burnIn={false} />}
			</AbsoluteFill>
			<AbsoluteFill style={{alignItems: 'center', justifyContent: 'center', opacity: env, paddingBottom: portrait ? safe.bottom - safe.top : 40}}>
				<div style={{width: panelW}}>
					{/* header */}
					<div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', ...line(l1)}}>
						<div style={{display: 'flex', alignItems: 'baseline', gap: 16}}>
							<span style={{...capsStyle(portrait ? -1 : 0), color: T.color.accent}}>{p.eyebrow}</span>
							<span style={{fontFamily: T.font.mono, fontSize: typeSize(-2), color: T.color.inkMuted}}>{when}</span>
						</div>
						<span style={{fontFamily: T.font.mono, fontSize: typeSize(portrait ? 0 : 1), color: T.color.ink, fontVariantNumeric: 'tabular-nums'}}>{mmss}</span>
					</div>
					{/* waveform */}
					<div style={{marginTop: 18, ...line(l2)}}>
						{p.audioSrc ? (
							<AudioWave src={p.audioSrc} callStart={p.callStart} segs={segs} t={t} win={p.windowSeconds} width={panelW} height={waveH} />
						) : (
							<SynthWave segs={segs} t={t} win={p.windowSeconds} width={panelW} height={waveH} />
						)}
					</div>
					{/* speakers: shape + color + text, so color is never the only cue */}
					<div style={{display: 'flex', gap: 28, marginTop: 16, ...line(l2)}}>
						{speakers.map((s) => {
							const on = speaking?.label === s.label;
							const c = sideColor(s.side);
							const sz = typeSize(-3);
							return (
								<div key={s.label} style={{display: 'flex', alignItems: 'center', gap: 10, opacity: on ? 1 : 0.55}}>
									<span style={{width: sz * 0.7, height: sz * 0.7, background: on ? c : 'transparent', border: `2px solid ${c}`, borderRadius: s.side === 'caller' ? '50%' : 1}} />
									<span style={{...capsStyle(-2), color: on ? c : T.color.inkMuted}}>{s.label}</span>
								</div>
							);
						})}
					</div>
					{/* live caption */}
					<div
						style={{
							marginTop: 22,
							minHeight: typeSize(1) * 1.3 * 2 + 36,
							background: T.color.surface,
							borderLeft: `${T.ruleWidth}px solid ${cur ? sideColor(cur.side) : 'transparent'}`,
							borderRadius: T.radius,
							padding: '16px 22px',
							...line(l3),
						}}
					>
						{cur ? (
							<div style={{opacity: fade}}>
								<div style={{...capsStyle(-3), color: sideColor(cur.side), marginBottom: 6}}>{cur.label}</div>
								<div style={{fontFamily: T.font.body, fontWeight: 500, fontSize: typeSize(portrait ? 0 : 1), lineHeight: 1.3, color: T.color.ink}}>
									<Caption seg={cur} t={t} mode={p.captionMode} size={typeSize(1)} />
								</div>
							</div>
						) : null}
					</div>
				</div>
			</AbsoluteFill>
		</AbsoluteFill>
	);
};
