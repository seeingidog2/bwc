import React from 'react';
import {useVideoConfig} from 'remotion';
import {z} from 'zod';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {FullCard, useLine} from '../../lib/card';

export const caseFileCardSchema = z.object({
	title: z.string(),
	/** e.g. "Vehicle pursuit / felony arrest" */
	type: z.string(),
	/** e.g. "Marlow Springs, FL · Mar 14, 2026" */
	where: z.string(),
	agency: z.string(),
	/** Roles, never faces or (uncharged) names */
	people: z.array(z.object({label: z.string(), side: z.enum(['subject', 'agency', 'civilian']), detail: z.string().optional()})),
	charges: z.array(z.object({statute: z.string(), description: z.string(), degree: z.string().optional(), against: z.string()})),
	/** Shown under the charges. Charges are allegations until a court says otherwise. */
	presumption: z.string().default('Charges are accusations, not findings of guilt. Every defendant is presumed innocent unless proven guilty in court.'),
});
export type CaseFileCardProps = z.infer<typeof caseFileCardSchema>;

const sideColor = {subject: T.color.subject, agency: T.color.unit, civilian: T.color.ink} as const;
const sideShape = {subject: 'diamond', agency: 'square', civilian: 'circle'} as const;

const Marker: React.FC<{side: keyof typeof sideColor; size: number}> = ({side, size}) => {
	const c = sideColor[side];
	const s = sideShape[side];
	return (
		<svg width={size} height={size} viewBox="0 0 10 10" style={{flex: 'none'}}>
			{s === 'diamond' ? <path d="M5 0.5 L9.5 5 L5 9.5 L0.5 5 Z" fill={c} /> : s === 'square' ? <rect x="1" y="1" width="8" height="8" fill="none" stroke={c} strokeWidth="1.8" /> : <circle cx="5" cy="5" r="4" fill="none" stroke={c} strokeWidth="1.8" />}
		</svg>
	);
};

/**
 * Who's involved and what's alleged. Charges wear an outlined "ALLEGED" tag,
 * never a filled/alarm style, and the presumption line is part of the card.
 */
export const CaseFileCard: React.FC<CaseFileCardProps> = (p) => {
	const {width, height} = useVideoConfig();
	const portrait = height > width;
	const L = useLine;
	return (
		<FullCard>
			<div style={{display: 'flex', flexDirection: portrait ? 'column' : 'row', gap: portrait ? 44 : 80, color: T.color.ink}}>
				{/* the case */}
				<div style={{flex: portrait ? undefined : '0 0 30%'}}>
					<div style={{...capsStyle(-1), color: T.color.accent, ...L(0)}}>Case file</div>
					<div style={{fontFamily: T.font.display, fontWeight: 700, fontSize: typeSize(portrait ? 3 : 4), lineHeight: 1.05, marginTop: 10, ...L(1)}}>{p.title}</div>
					<div style={{fontFamily: T.font.body, fontSize: typeSize(0), color: T.color.inkMuted, marginTop: 14, ...L(2)}}>{p.type}</div>
					<div style={{fontFamily: T.font.mono, fontSize: typeSize(-1), color: T.color.inkMuted, marginTop: 18, lineHeight: 1.5, ...L(3)}}>
						{p.where}
						<br />
						{p.agency}
					</div>
				</div>
				{/* people */}
				<div style={{flex: portrait ? undefined : '0 0 24%'}}>
					<div style={{...capsStyle(-2), color: T.color.inkMuted, borderBottom: `1px solid ${T.color.hairline}`, paddingBottom: 8, ...L(2)}}>Involved</div>
					{p.people.map((x, i) => (
						<div key={x.label} style={{display: 'flex', alignItems: 'center', gap: 14, padding: '11px 0', borderBottom: `1px solid ${T.color.hairline}`, ...L(3 + i)}}>
							<Marker side={x.side} size={typeSize(-2) * 0.8} />
							<span style={{fontFamily: T.font.display, fontWeight: 600, fontSize: typeSize(0), color: sideColor[x.side]}}>{x.label}</span>
							{x.detail ? <span style={{fontFamily: T.font.mono, fontSize: typeSize(-2), color: T.color.inkMuted, marginLeft: 'auto'}}>{x.detail}</span> : null}
						</div>
					))}
				</div>
				{/* charges */}
				<div style={{flex: 1}}>
					<div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', borderBottom: `1px solid ${T.color.hairline}`, paddingBottom: 8, ...L(2)}}>
						<span style={{...capsStyle(-2), color: T.color.inkMuted}}>Charges</span>
						<span style={{...capsStyle(-3), color: T.color.ink, border: `1.5px dashed ${T.color.inkMuted}`, padding: '3px 10px', borderRadius: T.radius}}>Alleged</span>
					</div>
					{p.charges.map((c, i) => (
						<div key={c.statute + i} style={{padding: '12px 0', borderBottom: `1px solid ${T.color.hairline}`, ...L(4 + i)}}>
							<div style={{fontFamily: T.font.body, fontWeight: 500, fontSize: typeSize(0), lineHeight: 1.25}}>{c.description}</div>
							<div style={{fontFamily: T.font.mono, fontSize: typeSize(-2), color: T.color.inkMuted, marginTop: 5}}>
								{c.statute}
								{c.degree ? ` · ${c.degree}` : ''} · {c.against}
							</div>
						</div>
					))}
					<div style={{fontFamily: T.font.body, fontStyle: 'italic', fontSize: typeSize(-1), color: T.color.inkMuted, marginTop: 16, lineHeight: 1.4, ...L(5 + p.charges.length)}}>{p.presumption}</div>
				</div>
			</div>
		</FullCard>
	);
};
