import React from 'react';
import {useVideoConfig} from 'remotion';
import {z} from 'zod';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {FullCard, useLine} from '../../lib/card';

export const advisoryCardSchema = z.object({
	title: z.string().default('Viewer advisory'),
	/** case file `advisory` */
	items: z.array(z.string()).min(1),
	/** How the video handles sensitive material, e.g. "Faces of bystanders are blurred. Strong language is muted." */
	handling: z.string().optional(),
});
export type AdvisoryCardProps = z.infer<typeof advisoryCardSchema>;

/** Calm and plain: a heading, what's in the video, how it's handled. No warning-sign iconography or red. */
export const AdvisoryCard: React.FC<AdvisoryCardProps> = (p) => {
	const {width, height} = useVideoConfig();
	const portrait = height > width;
	const L = useLine;
	return (
		<FullCard scrim="rgba(8,9,10,0.94)">
			<div style={{maxWidth: portrait ? undefined : 1100, marginLeft: portrait ? 0 : '8%', color: T.color.ink}}>
				<div style={{...capsStyle(-1), color: T.color.accent, ...L(0)}}>{p.title}</div>
				<div style={{fontFamily: T.font.display, fontWeight: 600, fontSize: typeSize(portrait ? 1 : 2), marginTop: 12, ...L(1)}}>This video contains</div>
				<div style={{marginTop: 22}}>
					{p.items.map((x, i) => (
						<div key={x} style={{display: 'flex', gap: 18, alignItems: 'baseline', padding: '12px 0', borderTop: `1px solid ${T.color.hairline}`, ...L(2 + i)}}>
							<span style={{width: 10, height: 10, background: T.color.accent, flex: 'none', transform: 'translateY(-3px)'}} />
							<span style={{fontFamily: T.font.body, fontWeight: 500, fontSize: typeSize(portrait ? 0 : 1), lineHeight: 1.25}}>{x}</span>
						</div>
					))}
				</div>
				{p.handling ? <div style={{fontFamily: T.font.body, fontStyle: 'italic', fontSize: typeSize(-1), color: T.color.inkMuted, marginTop: 26, lineHeight: 1.4, ...L(3 + p.items.length)}}>{p.handling}</div> : null}
			</div>
		</FullCard>
	);
};
