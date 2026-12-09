import React from 'react';
import {AbsoluteFill, useVideoConfig} from 'remotion';
import {z} from 'zod';
import {capsStyle, T} from '../../theme/tokens';
import {Redaction, redactionSchema} from './Redaction';

export const redactionCompareSchema = redactionSchema;

/** 2×2: blur, pixelate, solid bar (all padded + smoothed), and the DON'T: raw tracker box, no padding. */
export const RedactionCompare: React.FC<z.infer<typeof redactionSchema>> = (p) => {
	const {width: W, height: H} = useVideoConfig();
	const G = 12;
	const w = (W - G) / 2;
	const h = (H - G) / 2;
	const tiles = [
		{label: 'Blur', props: {...p, style: 'blur' as const}},
		{label: 'Pixelate', props: {...p, style: 'pixelate' as const}},
		{label: 'Solid bar', props: {...p, style: 'bar' as const}},
		{label: "Don't: raw track, no padding", props: {...p, style: 'blur' as const, pad: 0, smooth: 0}, dont: true},
	];
	return (
		<AbsoluteFill style={{background: T.color.surfaceStrong}}>
			{tiles.map((tile, i) => (
				<div key={tile.label} style={{position: 'absolute', left: (i % 2) * (w + G), top: Math.floor(i / 2) * (h + G), width: w, height: h, overflow: 'hidden'}}>
					<div style={{width: W, height: H, transform: `scale(${w / W}, ${h / H})`, transformOrigin: '0 0'}}>
						<Redaction {...tile.props} regions={tile.props.regions.map((r) => ({...r, style: undefined}))} />
					</div>
					<div style={{position: 'absolute', left: 18, bottom: 16, background: tile.dont ? '#5a1f1a' : T.color.surface, padding: '6px 12px', borderRadius: T.radius, ...capsStyle(-2), color: T.color.ink}}>{tile.label}</div>
				</div>
			))}
		</AbsoluteFill>
	);
};
