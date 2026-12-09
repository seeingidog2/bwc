import {z} from 'zod';

/**
 * Edit (cut list): the second input contract from the records pipeline (casefile). The
 * Episode composition plays `shots` in order; video time is derived, never stored.
 *
 * - footage shots name an incident-clock range [in, out) and the sources to show;
 * - card shots are full-screen cards that replace everything (style guide §5.3);
 * - narration clips sit on a shot at `at` seconds into it.
 *
 * Every narration clip carries `draft` and its citations. A render containing any draft
 * narration is watermarked "DRAFT NARRATION" (D21); a final render refuses drafts.
 */

export const LayoutSchema = z.enum(['single', 'split', 'pip', 'grid']);

export const FootageShotSchema = z.object({
	id: z.string(),
	kind: z.literal('footage'),
	/** Incident-clock seconds */
	in: z.number(),
	out: z.number(),
	/** Source ids shown, in tile order. single: 1, split/pip: 2, grid: 3-4 */
	sources: z.array(z.string()).min(1).max(4),
	layout: LayoutSchema.default('single'),
	/** The source whose audio plays and that is full-frame / highlighted. Defaults to sources[0]. */
	active: z.string().optional(),
	captions: z.boolean().default(true),
	/** Show the location lower-third at the start of this shot, with this finer place (or "" for city only) */
	location: z.string().optional(),
	/** Optional one-line reason shown on the time-jump tag when this shot skips time */
	jumpNote: z.string().optional(),
});

export const CardShotSchema = z.object({
	id: z.string(),
	kind: z.literal('card'),
	card: z.enum(['advisory', 'casefile', 'outcome']),
	duration: z.number().positive(),
});

export const ShotSchema = z.discriminatedUnion('kind', [FootageShotSchema, CardShotSchema]);

export const CitationSchema = z.object({
	/** What the claim rests on, human-readable: "Agent A BWC 2:13", "Incident report p. 4" */
	label: z.string(),
	/** Machine reference in the pipeline, e.g. "segment:812", "asset:3@133.2", "report:7#p4", a URL */
	ref: z.string(),
});

export const NarrationSchema = z.object({
	id: z.string(),
	shotId: z.string(),
	/** Seconds into the shot */
	at: z.number().min(0),
	text: z.string().min(1),
	/** Audio file (path in /public or URL). Omit = not voiced yet: the text shows as a caption only. */
	audio: z.string().optional(),
	/** Seconds; required with audio */
	duration: z.number().positive().optional(),
	/** LLM-written or unapproved text. Draft narration is watermarked in every render. */
	draft: z.boolean(),
	author: z.enum(['human', 'llm']),
	citations: z.array(CitationSchema).default([]),
});

export const EditSchema = z.object({
	$schema: z.string().optional(),
	caseId: z.string(),
	fps: z.literal(30).default(30),
	/** Footage volume under narration (0-1) */
	duck: z.number().min(0).max(1).default(0.25),
	/** Skip in incident time between consecutive footage shots that counts as a time jump (s) */
	jumpThreshold: z.number().default(2),
	shots: z.array(ShotSchema).min(1),
	narration: z.array(NarrationSchema).default([]),
});

export type Edit = z.infer<typeof EditSchema>;
export type Shot = z.infer<typeof ShotSchema>;
export type FootageShot = z.infer<typeof FootageShotSchema>;
export type CardShot = z.infer<typeof CardShotSchema>;
export type Narration = z.infer<typeof NarrationSchema>;
