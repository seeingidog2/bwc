import React from 'react';
import {AbsoluteFill, useVideoConfig} from 'remotion';
import {T} from '../theme/tokens';
import {safeArea} from '../theme/safe';
import {useEnvelope} from './motion';

/** Full-screen card: scrim over the footage, content inside title-safe. Shared by case-file, outcome and advisory cards. */
export const FullCard: React.FC<{children: React.ReactNode; scrim?: string; align?: 'center' | 'left'}> = ({children, scrim = T.color.scrim, align = 'left'}) => {
	const {width, height} = useVideoConfig();
	const safe = safeArea(width, height);
	const env = useEnvelope(0, 12, 10);
	return (
		<AbsoluteFill style={{background: scrim, opacity: env}}>
			<AbsoluteFill
				style={{
					padding: `${safe.top}px ${safe.right}px ${safe.bottom}px ${safe.left}px`,
					justifyContent: 'center',
					alignItems: align === 'center' ? 'center' : 'stretch',
				}}
			>
				{children}
			</AbsoluteFill>
		</AbsoluteFill>
	);
};

/** Staggered line entrance: index n enters n × stagger frames after the card. */
export const useLine = (n: number, base = 6) => {
	const p = useEnvelope(base + n * T.motion.staggerFrames);
	return {opacity: p, transform: `translateY(${(1 - p) * 10}px)`} as React.CSSProperties;
};
