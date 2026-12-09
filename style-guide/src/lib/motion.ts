import {Easing, interpolate, useCurrentFrame, useVideoConfig} from 'remotion';
import {T} from '../theme/tokens';

export const ease = Easing.bezier(...T.motion.ease);

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;

/**
 * Enter/exit envelope 0→1→0 over the current Sequence.
 * `delay` staggers child elements; exit is shared so everything leaves together.
 */
export const useEnvelope = (delay = 0, inFrames: number = T.motion.inFrames, outFrames: number = T.motion.outFrames) => {
	const frame = useCurrentFrame();
	const {durationInFrames} = useVideoConfig();
	const inP = interpolate(frame, [delay, delay + inFrames], [0, 1], {...clamp, easing: ease});
	const outP = interpolate(frame, [durationInFrames - outFrames, durationInFrames], [1, 0], {...clamp, easing: ease});
	return Math.min(inP, outP);
};

/** Map incident-clock time to the current frame: tStart at frame 0, `rate` incident-s per video-s. */
export const useIncidentTime = (tStart: number, rate = 1) => {
	const frame = useCurrentFrame();
	const {fps} = useVideoConfig();
	return tStart + (frame / fps) * rate;
};

export const formatLocal = (t0: string, tSec: number, timeZone: string, opts: Intl.DateTimeFormatOptions) =>
	new Intl.DateTimeFormat('en-US', {timeZone, ...opts}).format(new Date(Date.parse(t0) + tSec * 1000));
