import React from 'react';
import {useVideoConfig} from 'remotion';
import {z} from 'zod';
import {OutcomeSchema} from '../../schema/casefile';
import {capsStyle, T, typeSize} from '../../theme/tokens';
import {FullCard, useLine} from '../../lib/card';

export const outcomeCardSchema = z.object({
	status: OutcomeSchema.shape.status,
	disposition: z.string(),
	sentence: z.string().optional(),
	/** YYYY-MM-DD */
	date: z.string().optional(),
	court: z.string(),
	caseNumber: z.string(),
	/** Whose outcome, by role, e.g. "Driver" */
	subject: z.string().optional(),
	/** Extra source line, e.g. "Court records obtained Jul 2026" */
	sourceNote: z.string().optional(),
});
export type OutcomeCardProps = z.infer<typeof outcomeCardSchema>;

const STATUS: Record<OutcomeCardProps['status'], string> = {
	pending: 'Case pending',
	convicted: 'Convicted',
	pleaded: 'Plea entered',
	acquitted: 'Acquitted',
	dismissed: 'Charges dismissed',
	diverted: 'Pretrial diversion',
};

const fmtDate = (d?: string) => (d ? new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC'}).format(new Date(`${d}T00:00:00Z`)) : undefined);

/** The ending. Plain statement of the disposition, then the sentence, then where it comes from. */
export const OutcomeCard: React.FC<OutcomeCardProps> = (p) => {
	const {width, height} = useVideoConfig();
	const portrait = height > width;
	const L = useLine;
	const date = fmtDate(p.date);
	const sentenceParts = p.sentence ? p.sentence.split(/,\s*/) : [];
	return (
		<FullCard>
			<div style={{maxWidth: portrait ? undefined : 1180, color: T.color.ink}}>
				<div style={{display: 'flex', gap: 18, alignItems: 'baseline', ...L(0)}}>
					<span style={{...capsStyle(-1), color: T.color.accent}}>Outcome</span>
					<span style={{...capsStyle(-2), color: T.color.inkMuted}}>
						{STATUS[p.status]}
						{p.subject ? ` · ${p.subject}` : ''}
					</span>
				</div>
				<div style={{fontFamily: T.font.display, fontWeight: 700, fontSize: typeSize(portrait ? 2 : 3), lineHeight: 1.12, marginTop: 14, ...L(1)}}>{p.disposition}</div>
				{p.status === 'pending' ? (
					<div style={{fontFamily: T.font.body, fontStyle: 'italic', fontSize: typeSize(0), color: T.color.inkMuted, marginTop: 18, ...L(2)}}>
						The defendant is presumed innocent unless proven guilty in court.
					</div>
				) : null}
				{sentenceParts.length ? (
					<div style={{marginTop: 34, borderTop: `1px solid ${T.color.hairline}`, ...L(2)}}>
						<div style={{...capsStyle(-2), color: T.color.inkMuted, marginTop: 14}}>Sentence</div>
						{sentenceParts.map((s, i) => (
							<div key={s} style={{fontFamily: T.font.body, fontWeight: 500, fontSize: typeSize(portrait ? 0 : 1), marginTop: 10, display: 'flex', gap: 14, ...L(3 + i)}}>
								<span style={{width: 18, height: 2, background: T.color.accent, marginTop: '0.62em', flex: 'none'}} />
								{s.charAt(0).toUpperCase() + s.slice(1)}
							</div>
						))}
					</div>
				) : null}
				{/* citation: where this comes from */}
				<div style={{fontFamily: T.font.mono, fontSize: typeSize(-2), color: T.color.inkMuted, marginTop: 40, lineHeight: 1.6, ...L(4 + sentenceParts.length)}}>
					Source: {p.court} · Case No. {p.caseNumber}
					{date ? ` · ${date}` : ''}
					{p.sourceNote ? (
						<>
							<br />
							{p.sourceNote}
						</>
					) : null}
				</div>
			</div>
		</FullCard>
	);
};
