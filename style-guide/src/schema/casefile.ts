import {z} from 'zod';

/**
 * Case file: the single input contract between the records pipeline and every
 * overlay component. Components take *slices* of this (or values derived from
 * it) as props, so the render pipeline can fill them programmatically.
 *
 * Time model:
 * - `t` fields are seconds on the *incident clock*, relative to `incident.t0`
 *   (an ISO timestamp with offset). The edit maps incident time → video frames.
 * - Wall-clock strings are always derivable from t0 + t; we never store both.
 */

export const RoleSchema = z.enum([
	'deputy',
	'officer',
	'sergeant',
	'dispatcher',
	'caller',
	'suspect',
	'passenger',
	'witness',
	'victim',
	'bystander',
	'narrator',
]);

export const PersonSchema = z.object({
	id: z.string(),
	/** On-screen label. Roles, not real names, for anyone not publicly charged. */
	label: z.string(),
	role: RoleSchema,
	/** e.g. "Unit 12", "K-9 Unit 4" */
	unit: z.string().optional(),
	/** Age is commonly reported for charged adults; omit otherwise. */
	age: z.number().int().optional(),
});

export const SourceKindSchema = z.enum(['bwc', 'dashcam', '911', 'cad', 'report', 'aerial', 'cctv']);

export const SourceSchema = z.object({
	id: z.string(),
	kind: SourceKindSchema,
	/** Person id of the wearer / unit owner, if any */
	personId: z.string().optional(),
	/** Badge text, e.g. "Deputy A · BWC" */
	badge: z.string(),
	/** Offset (s) of this source's t=0 relative to incident t0 (from audio sync) */
	offset: z.number().default(0),
});

export const ActSchema = z.enum(['call', 'contact', 'escalation', 'arrest', 'court']);

export const TimelineEventSchema = z.object({
	t: z.number(),
	act: ActSchema,
	title: z.string(),
	detail: z.string().optional(),
	sourceId: z.string().optional(),
});

export const TranscriptSegmentSchema = z.object({
	t: z.number(),
	end: z.number(),
	speakerId: z.string(),
	text: z.string(),
	sourceId: z.string().optional(),
	/** Character ranges in `text` that are muted (profanity). Rendered as ▮▮▮ */
	muted: z.array(z.tuple([z.number(), z.number()])).default([]),
});

export const CadEntrySchema = z.object({
	t: z.number(),
	unit: z.string().optional(),
	code: z.string().optional(),
	text: z.string(),
});

export const RoutePointSchema = z.object({
	t: z.number(),
	lat: z.number(),
	lng: z.number(),
	/** mph; only set where supported by a source (GPS log, radar, report) */
	speedMph: z.number().optional(),
	speedSource: z.enum(['gps', 'radar', 'report', 'estimated']).optional(),
});

export const RouteTrackSchema = z.object({
	id: z.string(),
	kind: z.enum(['suspect', 'unit']),
	label: z.string(),
	points: z.array(RoutePointSchema).min(2),
});

/** A detail worth pointing at in a source's frame (freeze + zoom + circle/arrow). x/y/r normalized to the frame. */
export const AnnotationSchema = z.object({
	id: z.string(),
	/** incident-clock second of the frame to freeze on */
	t: z.number(),
	sourceId: z.string(),
	x: z.number().min(0).max(1),
	y: z.number().min(0).max(1),
	/** radius as a fraction of frame width */
	r: z.number().default(0.05),
	shape: z.enum(['circle', 'arrow', 'box']).default('circle'),
	label: z.string(),
	detail: z.string().optional(),
});

/** Region to redact, from the tracker. Boxes normalized to the source frame, keyed on the incident clock. */
export const RedactionTrackSchema = z.object({
	id: z.string(),
	sourceId: z.string(),
	kind: z.enum(['face', 'plate', 'screen', 'document', 'other']),
	style: z.enum(['blur', 'pixelate', 'bar']).optional(),
	boxes: z.array(z.object({t: z.number(), x: z.number(), y: z.number(), w: z.number(), h: z.number()})).min(1),
});

/**
 * Exact audio mute window on the incident clock, from the records pipeline's word
 * timings and human-confirmed flags. The pipeline has already silenced these in the
 * media it hands over; this is what MuteIndicator draws. Takes precedence over the
 * estimate from transcript character ranges (D19, D20).
 */
export const MuteSchema = z.object({
	t: z.number(),
	end: z.number(),
	sourceId: z.string(),
	kind: z.enum(['language', 'pii']),
});

export const ChargeSchema = z.object({
	statute: z.string(),
	description: z.string(),
	degree: z.string().optional(),
	personId: z.string(),
});

export const OutcomeSchema = z.object({
	status: z.enum(['pending', 'convicted', 'pleaded', 'acquitted', 'dismissed', 'diverted']),
	disposition: z.string(),
	sentence: z.string().optional(),
	date: z.string().optional(),
	court: z.string(),
	caseNumber: z.string(),
});

export const CaseFileSchema = z.object({
	$schema: z.string().optional(),
	id: z.string(),
	fictional: z.boolean().default(false).describe('true for invented fixture data; real-data tools (fetch-basemap) refuse fictional cases'),
	incident: z.object({
		title: z.string(),
		type: z.string(),
		t0: z.string().describe('ISO-8601 with offset, e.g. 2026-03-14T23:38:00-04:00'),
		timezone: z.string(),
		location: z.object({
			city: z.string(),
			county: z.string(),
			state: z.string(),
			stateAbbr: z.string(),
			lat: z.number(),
			lng: z.number(),
		}),
		agency: z.string(),
	}),
	advisory: z.array(z.string()).default([]),
	people: z.array(PersonSchema),
	sources: z.array(SourceSchema),
	timeline: z.array(TimelineEventSchema),
	transcript: z.array(TranscriptSegmentSchema),
	cad: z.array(CadEntrySchema).default([]),
	route: z.array(RouteTrackSchema).default([]),
	annotations: z.array(AnnotationSchema).default([]),
	redactions: z.array(RedactionTrackSchema).default([]),
	mutes: z.array(MuteSchema).default([]),
	charges: z.array(ChargeSchema).default([]),
	outcome: OutcomeSchema.optional(),
});

export type CaseFile = z.infer<typeof CaseFileSchema>;
export type Person = z.infer<typeof PersonSchema>;
export type TranscriptSegment = z.infer<typeof TranscriptSegmentSchema>;
export type Act = z.infer<typeof ActSchema>;
export type Mute = z.infer<typeof MuteSchema>;
