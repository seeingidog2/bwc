/**
 * Honest gap wording for time jumps. Rounds DOWN so the label never claims
 * more time passed than did ("+4 min" for 4:50, never "+5 min").
 */
export type Gap = {
	/** Big number, e.g. "+4" */
	value: string;
	/** Unit word, e.g. "min", "days" */
	unit: string;
	/** Full phrase, e.g. "4 min later" */
	phrase: string;
	/** Exact elapsed for the record line, e.g. "04:12" or "90 d 0 h" */
	exact: string;
	/** Long gaps show dates instead of clock times */
	scale: 'seconds' | 'minutes' | 'hours' | 'days' | 'months';
	/** Numeric value for the counter roll */
	n: number;
};

const pad = (n: number) => String(n).padStart(2, '0');

/**
 * @param calendarDays for multi-day gaps, the difference in local calendar dates,
 *   so "+90 days" agrees with the "Mar 14 → Jun 12" dates shown beside it.
 */
export const describeGap = (seconds: number, calendarDays?: number): Gap => {
	const s = Math.max(0, Math.round(seconds));
	const mk = (n: number, unit: string, scale: Gap['scale'], exact: string): Gap => ({value: `+${n}`, unit, phrase: `${n} ${unit} later`, exact, scale, n});
	if (s < 60) return mk(s, 'sec', 'seconds', `00:${pad(s)}`);
	if (s < 3600) return mk(Math.floor(s / 60), 'min', 'minutes', `${pad(Math.floor(s / 60))}:${pad(s % 60)}`);
	const h = Math.floor(s / 3600);
	const m = Math.floor((s % 3600) / 60);
	if (s < 86400 * 2) return mk(h, h === 1 ? 'hour' : 'hours', 'hours', `${h}:${pad(m)}:${pad(s % 60)}`);
	const d = calendarDays ?? Math.floor(s / 86400);
	if (d < 120) return mk(d, 'days', 'days', `${d} d ${Math.floor((s % 86400) / 3600)} h`);
	const months = Math.floor(d / 30.44);
	return mk(months, months === 1 ? 'month' : 'months', 'months', `${d} days`);
};

/** Whole local calendar days between two incident-clock instants. */
export const calendarDaysBetween = (t0: string, a: number, b: number, timeZone: string) => {
	const ymd = (t: number) => new Intl.DateTimeFormat('en-CA', {timeZone, year: 'numeric', month: '2-digit', day: '2-digit'}).format(new Date(Date.parse(t0) + t * 1000));
	return Math.round((Date.parse(ymd(b)) - Date.parse(ymd(a))) / 86400000);
};
