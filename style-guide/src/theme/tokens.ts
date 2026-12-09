import {loadFont as loadPlexCond} from '@remotion/google-fonts/IBMPlexSansCondensed';
import {loadFont as loadPlexMono} from '@remotion/google-fonts/IBMPlexMono';

const plexCond = loadPlexCond('normal', {weights: ['400', '500', '600', '700'], subsets: ['latin']});
const plexMono = loadPlexMono('normal', {weights: ['400', '500', '600'], subsets: ['latin']});

/**
 * Design tokens: "Evidence Room" direction (chosen 2026-12-07, see DIRECTIONS.md).
 * Components read ONLY from here: no literal colors, fonts or durations in components.
 *
 * Color rules:
 * - Text is never pure #FFF on footage; warm off-white reduces halation next to
 *   headlights and flashlights.
 * - ONE accent (evidence-tag amber). Not red/blue: those read as emergency lights.
 * - Subject vs. law enforcement is amber vs. pale blue (distinct under deutan/protan)
 *   AND always differs in shape/label too, so color is never the only cue.
 */
export const T = {
	name: 'Evidence Room',
	font: {
		display: plexCond.fontFamily,
		body: plexCond.fontFamily,
		mono: plexMono.fontFamily,
	},
	color: {
		ink: '#ECEAE3',
		inkMuted: '#A9A79F',
		inkFaint: '#6F6E69',
		surface: 'rgba(14,15,16,0.80)',
		surfaceStrong: '#121314',
		hairline: 'rgba(236,234,227,0.28)',
		accent: '#F2B33D',
		onAccent: '#121314',
		subject: '#F2B33D',
		unit: '#9EC5E8',
		scrim: 'rgba(6,7,8,0.72)',
		map: {
			land: '#141618',
			water: '#1F2C39',
			road: '#2E3134',
			roadMajor: '#45494D',
			roadCasing: '#0C0D0E',
			label: '#8E8C86',
			labelHalo: '#141618',
		},
	},
	type: {
		base: 30,
		ratio: 1.25,
		tracking: {caps: '0.14em', body: '0.005em'},
	},
	radius: 2,
	/** Accent rule on the leading edge of slabs */
	ruleWidth: 4,
	motion: {
		/** frames @30fps */
		inFrames: 9,
		outFrames: 7,
		/** Stagger between child elements entering */
		staggerFrames: 3,
		/** ease-out: fast start, gentle landing, so overlays never "bounce" over footage */
		ease: [0.2, 0, 0, 1] as [number, number, number, number],
	},
} as const;

export type Theme = typeof T;

/** Modular type scale: step 0 = base (30px @1080p). */
export const typeSize = (step: number) => Math.round(T.type.base * Math.pow(T.type.ratio, step));

export const capsStyle = (step: number, weight = 600): React.CSSProperties => ({
	fontFamily: T.font.display,
	fontSize: typeSize(step),
	letterSpacing: T.type.tracking.caps,
	textTransform: 'uppercase',
	fontWeight: weight,
});
