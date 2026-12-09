import React from 'react';
import {T, typeSize} from '../src/theme/tokens';
import {safeArea} from '../src/theme/safe';
import {PAIRS} from '../src/guide/pairs';
import {DONTS} from '../src/guide/donts';

// ---- WCAG contrast ----
const parse = (c: string): [number, number, number, number] => {
	if (c.startsWith('#')) {
		const h = c.slice(1);
		return [parseInt(h.slice(0, 2), 16), parseInt(h.slice(2, 4), 16), parseInt(h.slice(4, 6), 16), 1];
	}
	const m = c.match(/[\d.]+/g)!.map(Number);
	return [m[0], m[1], m[2], m[3] ?? 1];
};
const over = (fg: string, bg: string) => {
	const [r, g, b, a] = parse(fg);
	const [R, G, B] = parse(bg);
	return [r * a + R * (1 - a), g * a + G * (1 - a), b * a + B * (1 - a)];
};
const lum = ([r, g, b]: number[]) => {
	const f = (v: number) => {
		v /= 255;
		return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
	};
	return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
};
const contrast = (a: number[], b: number[]) => {
	const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
	return (x + 0.05) / (y + 0.05);
};
// Worst-case footage behind a translucent slab: a blown-out headlight (near white)
const FOOTAGE_HOT = '#F0F0F0';
const FOOTAGE_DARK = '#0A0A0A';

const H2: React.FC<{children: React.ReactNode}> = ({children}) => <h2 style={{fontWeight: 600, marginTop: 40, borderBottom: '1px solid #24272b', paddingBottom: 8}}>{children}</h2>;

const SafeDiagram: React.FC<{w: number; h: number; label: string}> = ({w, h, label}) => {
	const s = safeArea(w, h);
	const k = 300 / Math.max(w, h);
	return (
		<figure style={{margin: 0}}>
			<svg width={w * k} height={h * k} style={{background: '#1a1c1e', display: 'block'}}>
				<rect x={s.left * k} y={s.top * k} width={(w - s.left - s.right) * k} height={(h - s.top - s.bottom) * k} fill="none" stroke={T.color.accent} strokeDasharray="4 3" />
				{h > w ? (
					<>
						<rect x={0} y={(h - s.bottom) * k} width={w * k} height={s.bottom * k} fill="rgba(158,197,232,0.18)" />
						<rect x={(w - s.right) * k} y={s.top * k} width={s.right * k} height={(h - s.top - s.bottom) * k} fill="rgba(158,197,232,0.18)" />
						<text x={(w / 2) * k} y={(h - s.bottom / 2) * k} fontSize={10} fill={T.color.unit} textAnchor="middle">
							Shorts UI
						</text>
					</>
				) : null}
			</svg>
			<figcaption style={{fontSize: 12.5, color: '#A9A79F', marginTop: 6}}>
				{label}: insets T{s.top} R{s.right} B{s.bottom} L{s.left}
			</figcaption>
		</figure>
	);
};

export const StyleGuidePage: React.FC = () => {
	const colors = Object.entries(T.color).filter(([, v]) => typeof v === 'string') as [string, string][];
	return (
		<>
			<div style={{color: '#6F6E69', fontSize: 12, letterSpacing: '0.14em', textTransform: 'uppercase'}}>Style guide · living tokens</div>
			<h1 style={{fontWeight: 600, margin: '4px 0 6px'}}>{T.name}</h1>
			<p style={{color: '#A9A79F', marginTop: 0, maxWidth: 760}}>
				Rendered from <code>src/theme/tokens.ts</code>, so it can't drift from the components. The written rules are in <code>STYLE_GUIDE.md</code>; the do/don't
				stills below are rendered by <code>npm run render</code> (componentId <code>style-guide</code>).
			</p>

			<H2>Color</H2>
			<table style={{borderCollapse: 'collapse', fontSize: 13}}>
				<thead>
					<tr style={{color: '#6F6E69', textAlign: 'left'}}>
						<th style={{padding: 6}}>token</th>
						<th style={{padding: 6}}>value</th>
						<th style={{padding: 6}}>on slab over dark footage</th>
						<th style={{padding: 6}}>on slab over headlight</th>
					</tr>
				</thead>
				<tbody>
					{colors.map(([k, v]) => {
						const slabDark = over(T.color.surface, FOOTAGE_DARK);
						const slabHot = over(T.color.surface, FOOTAGE_HOT);
						const fgD = over(v, `rgb(${slabDark.join(',')})`);
						const fgH = over(v, `rgb(${slabHot.join(',')})`);
						const cD = contrast(fgD, slabDark);
						const cH = contrast(fgH, slabHot);
						const fmt = (c: number) => (
							<span style={{color: c >= 4.5 ? '#9fe0a0' : c >= 3 ? '#e8d27a' : '#ff9b7a'}}>
								{c.toFixed(1)}:1 {c >= 4.5 ? 'AA' : c >= 3 ? 'AA-large' : '—'}
							</span>
						);
						const isText = ['ink', 'inkMuted', 'inkFaint', 'accent', 'subject', 'unit'].includes(k);
						return (
							<tr key={k} style={{borderTop: '1px solid #1f2225'}}>
								<td style={{padding: 6}}>
									<span style={{display: 'inline-block', width: 18, height: 18, background: v, verticalAlign: 'middle', marginRight: 8, border: '1px solid #333'}} />
									<code>{k}</code>
								</td>
								<td style={{padding: 6}}>
									<code>{v}</code>
								</td>
								<td style={{padding: 6}}>{isText ? fmt(cD) : null}</td>
								<td style={{padding: 6}}>{isText ? fmt(cH) : null}</td>
							</tr>
						);
					})}
				</tbody>
			</table>

			<H2>Type scale</H2>
			<p style={{color: '#A9A79F'}}>
				Base {T.type.base}px @1080p, ratio {T.type.ratio}. IBM Plex Sans Condensed for words, IBM Plex Mono for anything from the record (times, case numbers, CAD).
			</p>
			<div style={{background: '#000', padding: 20}}>
				{[4, 3, 2, 1, 0, -1, -2, -3].map((step) => (
					<div key={step} style={{display: 'flex', alignItems: 'baseline', gap: 18, margin: '6px 0'}}>
						<code style={{width: 90, color: '#6F6E69'}}>
							{step >= 0 ? '+' : ''}
							{step} · {typeSize(step)}px
						</code>
						<span style={{fontFamily: T.font.display, fontSize: typeSize(step) / 2, fontWeight: 600}}>Marlow Springs, FL</span>
						<span style={{fontFamily: T.font.mono, fontSize: typeSize(step) / 2, color: T.color.inkMuted}}>11:41 PM EDT</span>
					</div>
				))}
				<div style={{fontSize: 12, color: '#6F6E69', marginTop: 8}}>(shown at 50%: a 1080p frame in a ~960px window)</div>
			</div>

			<H2>Motion</H2>
			<ul style={{color: '#A9A79F'}}>
				<li>
					Enter {T.motion.inFrames}f ({Math.round((T.motion.inFrames / 30) * 1000)} ms), exit {T.motion.outFrames}f, stagger {T.motion.staggerFrames}f between lines.
				</li>
				<li>
					Ease <code>cubic-bezier({T.motion.ease.join(', ')})</code>: fast out, soft landing, no overshoot or bounce.
				</li>
				<li>Movement ≤ 16px. Overlays slide a little and fade; they never fly across the footage.</li>
				<li>Maps: camera is a pure function of time (windowed average), so zoom never snaps and re-renders are identical.</li>
			</ul>

			<H2>Safe areas</H2>
			<div style={{display: 'flex', gap: 40, alignItems: 'flex-start'}}>
				<SafeDiagram w={1920} h={1080} label="16:9 · 1920×1080" />
				<SafeDiagram w={1080} h={1920} label="9:16 Shorts · 1080×1920" />
			</div>

			<H2>Overlay budget: less is more</H2>
			<ul style={{color: '#A9A79F', maxWidth: 900, lineHeight: 1.6}}>
				<li>
					<b style={{color: '#ECEAE3'}}>Footage first.</b> At most <b style={{color: '#ECEAE3'}}>two persistent</b> overlays (map, chapter line, speed HUD) plus captions.
				</li>
				<li>
					<b style={{color: '#ECEAE3'}}>One transient at a time</b> (lower-third, time jump, CAD panel, callout). Queue them; never stack them.
				</li>
				<li>Full-screen cards (advisory, case file, 911, outcome) replace everything else while they're up.</li>
				<li>One inset at a time: corner map OR PiP, never both.</li>
				<li>If the moment is about what's in the frame, drop the map and HUD for it.</li>
			</ul>

			<H2>Do / don't</H2>
			<div style={{display: 'grid', gap: 28}}>
				{PAIRS.map((p) => {
					const d = DONTS[p.id];
					return (
						<div key={p.id}>
							<div style={{fontWeight: 600, marginBottom: 8}}>{p.title}</div>
							<div style={{display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 14}}>
								<figure style={{margin: 0}}>
									<img src={`/${p.do.img}`} style={{width: '100%', display: 'block', borderTop: '4px solid #6fbf73'}} loading="lazy" />
									<figcaption style={{fontSize: 13, color: '#A9A79F', marginTop: 6}}>
										<b style={{color: '#9fe0a0'}}>Do.</b> {p.do.note}
									</figcaption>
								</figure>
								<figure style={{margin: 0}}>
									<img src={`/${p.dont.img}`} style={{width: '100%', display: 'block', borderTop: '4px solid #e0705a'}} loading="lazy" />
									<figcaption style={{fontSize: 13, color: '#A9A79F', marginTop: 6}}>
										<b style={{color: '#ff9b7a'}}>Don't: {d?.title}.</b> {d?.why}
									</figcaption>
								</figure>
							</div>
						</div>
					);
				})}
			</div>
		</>
	);
};
