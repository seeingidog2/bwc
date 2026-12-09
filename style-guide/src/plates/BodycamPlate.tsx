import React from 'react';
import {AbsoluteFill, Img, random, staticFile, useCurrentFrame} from 'remotion';

/**
 * Stand-in for real footage so overlays are judged against a *hard* background:
 * low light, sodium/LED street lighting, a blown-out headlight hotspot, heavy
 * grain, wide-angle vignette and a generic device burn-in. If `src` is given
 * (a still or a frame grab in /public), it's used instead of the procedural scene.
 */
export type PlateScene = 'bwc' | 'dashcam' | 'bwc-alt';

/** Handheld drift in px at a frame (chest-mounted wobble). Exported so fixture trackers can follow the scene. */
export const plateDrift = (frame: number, seed = 1, scene: PlateScene = 'bwc') => {
	const steady = scene === 'dashcam' ? 0.15 : 1;
	return {
		dx: (Math.sin(frame / 23 + seed) * 6 + Math.sin(frame / 7) * 1.5) * steady,
		dy: (Math.cos(frame / 31 + seed) * 4 + Math.sin(frame / 5) * 1) * steady,
	};
};

/** Where a point of the 1920×1080 'bwc' scene lands on screen at a frame (drift + 1.04 zoom about center). */
export const plateToScreen = (x: number, y: number, frame: number, seed = 1) => {
	const {dx, dy} = plateDrift(frame, seed);
	return {x: 960 + (x - 960) * 1.04 + dx, y: 540 + (y - 540) * 1.04 + dy};
};

/** Scene coordinates of the opt-in standing figure's face (for fixture tracks). */
export const FIGURE_FACE = {x: 1392, y: 548, rx: 30, ry: 40};

/**
 * `scene` gives multi-angle samples visibly different stand-ins:
 * bwc = chest cam at the driver's door; dashcam = steady, wider, hood in frame;
 * bwc-alt = second deputy from the passenger side (mirrored, desaturated).
 */
export const BodycamPlate: React.FC<{src?: string; burnIn?: boolean; burnInText?: string; seed?: number; scene?: PlateScene; freeze?: boolean; figure?: boolean}> = ({
	src,
	burnIn = true,
	burnInText = 'BWC-X0417',
	seed = 1,
	scene = 'bwc',
	freeze = false,
	figure = false,
}) => {
	const liveFrame = useCurrentFrame();
	const frame = freeze ? 0 : liveFrame;
	// Handheld drift: low-frequency wobble like a chest-mounted camera
	const {dx, dy} = plateDrift(frame, seed, scene);
	const grainSeed = Math.floor(random(`g${seed}-${frame}`) * 1000);

	return (
		<AbsoluteFill style={{backgroundColor: '#07080a', overflow: 'hidden'}}>
			<AbsoluteFill
				style={{
					transform: `translate(${dx}px, ${dy}px) scale(${scene === 'dashcam' ? 0.9 : 1.04}) ${scene === 'bwc-alt' ? 'scaleX(-1) rotate(-2deg)' : ''}`,
					filter: `blur(1.6px) contrast(1.08) saturate(0.85)${scene === 'bwc-alt' ? ' saturate(0.45) brightness(0.92)' : ''}`,
				}}
			>
				{src ? (
					<Img src={staticFile(src)} style={{width: '100%', height: '100%', objectFit: 'cover'}} />
				) : (
					<ProceduralNightScene figure={figure} />
				)}
			</AbsoluteFill>
			{scene === 'dashcam' && !src ? <DashHood /> : null}
			{/* Sensor grain */}
			<svg width="100%" height="100%" style={{position: 'absolute', inset: 0, mixBlendMode: 'screen', opacity: 0.22}}>
				<filter id="grain">
					<feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="2" seed={grainSeed} />
					<feColorMatrix type="matrix" values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  0 0 0 1.6 -0.55" />
				</filter>
				<rect width="100%" height="100%" filter="url(#grain)" />
			</svg>
			{/* Wide-angle vignette */}
			<AbsoluteFill
				style={{background: 'radial-gradient(ellipse 75% 70% at 50% 48%, transparent 45%, rgba(0,0,0,0.85) 100%)'}}
			/>
			{burnIn ? <DeviceBurnIn text={burnInText} /> : null}
		</AbsoluteFill>
	);
};

const ProceduralNightScene: React.FC<{figure?: boolean}> = ({figure}) => (
	<svg viewBox="0 0 1920 1080" width="100%" height="100%" preserveAspectRatio="xMidYMid slice">
		<defs>
			<radialGradient id="sky" cx="50%" cy="0%" r="90%">
				<stop offset="0" stopColor="#2a2620" />
				<stop offset="1" stopColor="#0b0c0e" />
			</radialGradient>
			<radialGradient id="lamp" cx="50%" cy="50%" r="50%">
				<stop offset="0" stopColor="#ffd9a0" stopOpacity="0.95" />
				<stop offset="0.25" stopColor="#d89a4a" stopOpacity="0.45" />
				<stop offset="1" stopColor="#d89a4a" stopOpacity="0" />
			</radialGradient>
			<radialGradient id="headlight" cx="50%" cy="50%" r="50%">
				<stop offset="0" stopColor="#ffffff" stopOpacity="1" />
				<stop offset="0.18" stopColor="#f4f6ff" stopOpacity="0.9" />
				<stop offset="1" stopColor="#9fb4ff" stopOpacity="0" />
			</radialGradient>
			<linearGradient id="road" x1="0" y1="0" x2="0" y2="1">
				<stop offset="0" stopColor="#1b1a18" />
				<stop offset="1" stopColor="#2b2824" />
			</linearGradient>
			<filter id="blur8"><feGaussianBlur stdDeviation="8" /></filter>
			<filter id="blur2"><feGaussianBlur stdDeviation="2.2" /></filter>
		</defs>
		<rect width="1920" height="1080" fill="url(#sky)" />
		{/* treeline / buildings */}
		<path d="M0 560 Q60 520 120 548 Q180 505 250 540 Q330 515 400 552 L560 556 L560 520 L640 520 L640 556 Q760 530 860 560 Q980 528 1100 556 Q1240 520 1360 552 Q1500 515 1640 548 Q1780 525 1920 550 L1920 610 L0 610 Z" fill="#0e0f10" />
		{/* road */}
		<path d="M0 1080 L780 600 L1140 600 L1920 1080 Z" fill="url(#road)" />
		<path d="M955 610 L965 610 L1000 1080 L920 1080 Z" fill="#6b5f3a" opacity="0.35" filter="url(#blur2)" />
		{/* parked sedan, rear 3/4 */}
		<g filter="url(#blur2)">
			<path d="M690 760 Q700 640 820 620 L1080 615 Q1180 625 1210 700 L1230 800 L690 815 Z" fill="#24272b" />
			<path d="M760 650 Q800 600 860 595 L1050 592 Q1120 600 1150 650 Z" fill="#0d0f12" />
			<rect x="720" y="735" width="90" height="30" rx="6" fill="#ff3b2f" opacity="0.85" />
			<rect x="1110" y="735" width="90" height="30" rx="6" fill="#ff3b2f" opacity="0.85" />
			<rect x="905" y="750" width="110" height="38" fill="#c8c6bd" opacity="0.55" />
			<rect x="700" y="800" width="520" height="40" fill="#08090a" />
		</g>
		{/* street lamps */}
		<circle cx="1480" cy="300" r="260" fill="url(#lamp)" />
		<circle cx="300" cy="360" r="160" fill="url(#lamp)" opacity="0.6" />
		{/* patrol headlight bloom bottom-left (blown highlight: worst case for text) */}
		<circle cx="160" cy="980" r="420" fill="url(#headlight)" filter="url(#blur8)" opacity="0.9" />
		{figure ? (
			<g filter="url(#blur2)">
				{/* person standing by the car, lit by a flashlight (fictional stand-in) */}
				<path d="M1340 1000 L1350 700 Q1352 620 1392 606 Q1432 620 1436 700 L1446 1000 Z" fill="#17181a" />
				<path d="M1352 640 Q1392 600 1432 640 L1440 720 L1344 720 Z" fill="#2b2a28" />
				<ellipse cx={FIGURE_FACE.x} cy={FIGURE_FACE.y} rx={FIGURE_FACE.rx} ry={FIGURE_FACE.ry} fill="#8a7462" />
				<ellipse cx={FIGURE_FACE.x - 10} cy={FIGURE_FACE.y - 6} rx="5" ry="3" fill="#2a2018" />
				<ellipse cx={FIGURE_FACE.x + 12} cy={FIGURE_FACE.y - 6} rx="5" ry="3" fill="#2a2018" />
				<path d={`M${FIGURE_FACE.x - 30} ${FIGURE_FACE.y - 22} Q${FIGURE_FACE.x} ${FIGURE_FACE.y - 58} ${FIGURE_FACE.x + 30} ${FIGURE_FACE.y - 22}`} fill="#1a1612" />
			</g>
		) : null}
		{/* officer's arm / flashlight edge in frame */}
		<path d="M1920 860 Q1720 900 1650 1080 L1920 1080 Z" fill="#0a0b0c" />
	</svg>
);

/** Generic device burn-in (no vendor branding). */
const DeviceBurnIn: React.FC<{text: string}> = ({text}) => (
	<div
		style={{
			position: 'absolute',
			top: 28,
			right: 40,
			fontFamily: 'Menlo, monospace',
			fontSize: 26,
			color: 'rgba(255,255,255,0.82)',
			textAlign: 'right',
			letterSpacing: '0.04em',
			textShadow: '0 0 2px #000',
		}}
	>
		2026-03-15 03:41:52 Z<br />
		{text}
	</div>
);

/** Patrol-car hood + windshield edge for the dashcam stand-in. */
const DashHood: React.FC = () => (
	<svg viewBox="0 0 1920 1080" width="100%" height="100%" style={{position: 'absolute', inset: 0}} preserveAspectRatio="none">
		<path d="M0 1080 L0 960 Q960 880 1920 960 L1920 1080 Z" fill="#050607" />
		<path d="M0 962 Q960 884 1920 962" stroke="#2a2d31" strokeWidth="3" fill="none" opacity="0.7" />
		<rect x="0" y="0" width="1920" height="1080" fill="none" stroke="#000" strokeWidth="60" opacity="0.5" />
	</svg>
);
