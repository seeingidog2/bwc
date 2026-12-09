import React, {useEffect, useState} from 'react';
import type {z} from 'zod';

/** Big fixture blobs (basemap, tracks) stay out of the editor; everything else is editable. */
export const splitProps = (props: Record<string, unknown>) => {
	const editable: Record<string, unknown> = {};
	const fixed: Record<string, unknown> = {};
	for (const [k, v] of Object.entries(props)) (JSON.stringify(v ?? null).length > 1500 ? fixed : editable)[k] = v;
	return {editable, fixed};
};

type Def = {type: string; innerType?: z.ZodTypeAny; entries?: Record<string, string>; shape?: Record<string, z.ZodTypeAny>};
const defOf = (s: z.ZodTypeAny): Def => (s as unknown as {def: Def}).def;

/** Peel default/optional/nullable wrappers (zod 4) */
const unwrap = (s: z.ZodTypeAny): z.ZodTypeAny => {
	let cur = s;
	for (let i = 0; i < 6; i++) {
		const d = defOf(cur);
		if ((d.type === 'default' || d.type === 'optional' || d.type === 'nullable') && d.innerType) cur = d.innerType;
		else break;
	}
	return cur;
};

const JsonField: React.FC<{value: unknown; onChange: (v: unknown) => void}> = ({value, onChange}) => {
	const [text, setText] = useState(JSON.stringify(value, null, 1));
	const [err, setErr] = useState<string | null>(null);
	useEffect(() => setText(JSON.stringify(value, null, 1)), [value]);
	return (
		<>
			<textarea
				value={text}
				rows={Math.min(10, text.split('\n').length + 1)}
				style={{width: '100%', resize: 'vertical'}}
				onChange={(e) => {
					setText(e.target.value);
					try {
						onChange(JSON.parse(e.target.value));
						setErr(null);
					} catch (x) {
						setErr((x as Error).message);
					}
				}}
			/>
			{err ? <div style={{color: '#ff9b7a', fontSize: 12}}>{err}</div> : null}
		</>
	);
};

export const SchemaForm: React.FC<{schema: z.ZodTypeAny; value: Record<string, unknown>; onChange: (v: Record<string, unknown>) => void}> = ({schema, value, onChange}) => {
	const shape = (schema as unknown as {shape: Record<string, z.ZodTypeAny>}).shape ?? {};
	const set = (k: string, v: unknown) => onChange({...value, [k]: v});
	return (
		<div style={{display: 'grid', gridTemplateColumns: 'minmax(90px, auto) 1fr', gap: '8px 12px', alignItems: 'center'}}>
			{Object.keys(value).map((k) => {
				const field = shape[k] ? unwrap(shape[k]) : undefined;
				const d = field ? defOf(field) : undefined;
				const v = value[k];
				let input: React.ReactNode;
				if (d?.type === 'enum' && d.entries) {
					input = (
						<select value={String(v)} onChange={(e) => set(k, e.target.value)}>
							{Object.values(d.entries).map((o) => (
								<option key={o}>{o}</option>
							))}
						</select>
					);
				} else if (d?.type === 'number') {
					input = <input type="number" step="any" value={Number(v)} onChange={(e) => set(k, e.target.value === '' ? 0 : Number(e.target.value))} />;
				} else if (d?.type === 'boolean') {
					input = <input type="checkbox" checked={Boolean(v)} onChange={(e) => set(k, e.target.checked)} style={{justifySelf: 'start'}} />;
				} else if (d?.type === 'string' && typeof v === 'string') {
					input = <input value={v} onChange={(e) => set(k, e.target.value)} />;
				} else {
					input = <JsonField value={v} onChange={(nv) => set(k, nv)} />;
				}
				return (
					<React.Fragment key={k}>
						<label title={shape[k]?.description} style={{fontSize: 12.5, color: '#A9A79F', fontFamily: 'ui-monospace, monospace', alignSelf: 'start', paddingTop: 6}}>
							{k}
						</label>
						{input}
					</React.Fragment>
				);
			})}
		</div>
	);
};
