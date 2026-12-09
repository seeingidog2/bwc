import React, {useEffect, useMemo, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Player, Thumbnail} from '@remotion/player';
import {COMPONENTS, SAMPLES, withBackground, type Sample} from '../src/registry';
import {StyleGuidePage} from './StyleGuidePage';
import {SchemaForm, splitProps} from './SchemaForm';

const WRAPPED = new Map(SAMPLES.map((s) => [s.id, withBackground(s.component, s.background)]));

const useHash = () => {
	const [hash, setHash] = useState(location.hash.slice(1) || '/');
	useEffect(() => {
		const on = () => setHash(location.hash.slice(1) || '/');
		addEventListener('hashchange', on);
		return () => removeEventListener('hashchange', on);
	}, []);
	return hash;
};

const Shell: React.FC<{children: React.ReactNode}> = ({children}) => (
	<div style={{display: 'grid', gridTemplateColumns: '250px 1fr', minHeight: '100vh'}}>
		<nav style={{borderRight: '1px solid #24272b', padding: '20px 18px', position: 'sticky', top: 0, height: '100vh', overflow: 'auto'}}>
			<a href="#/" style={{color: '#ECEAE3', fontWeight: 700, letterSpacing: '0.12em', fontSize: 12, textTransform: 'uppercase'}}>
				Overlay gallery
			</a>
			<div style={{marginTop: 18}}>
				<a href="#/style-guide">Style guide</a>
			</div>
			{[...new Set(COMPONENTS.map((c) => c.group))].map((g) => (
				<div key={g} style={{marginTop: 22}}>
					<div style={{fontSize: 11, letterSpacing: '0.14em', textTransform: 'uppercase', color: '#6F6E69', marginBottom: 6}}>{g}</div>
					{COMPONENTS.filter((c) => c.group === g).map((c) => (
						<div key={c.id} style={{margin: '4px 0'}}>
							<a href={`#/c/${c.id}`}>
								<span style={{color: '#6F6E69', fontFamily: 'ui-monospace, monospace'}}>{String(c.number).padStart(2, '0')}</span> {c.title}
							</a>
						</div>
					))}
				</div>
			))}
			{COMPONENTS.length < 15 ? (
				<div style={{marginTop: 28, fontSize: 12, color: '#6F6E69'}}>
					Components {COMPONENTS.length + 1}–15 not built yet.
				</div>
			) : null}
		</nav>
		<main style={{padding: '28px 36px', maxWidth: 1500}}>{children}</main>
	</div>
);

const Index: React.FC = () => (
	<>
		<h1 style={{fontWeight: 600, margin: '0 0 6px'}}>Overlay components</h1>
		<p style={{color: '#A9A79F', marginTop: 0}}>Evidence Room direction. Every preview is rendered live from the fixture case file through the same code the pipeline uses.</p>
		<div style={{display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(380px, 1fr))', gap: 22, marginTop: 24}}>
			{COMPONENTS.map((c) => {
				const s = SAMPLES.find((x) => x.componentId === c.id)!;
				return (
					<a key={c.id} href={`#/c/${c.id}`} style={{color: 'inherit', textDecoration: 'none', background: '#141618', border: '1px solid #24272b', borderRadius: 4, overflow: 'hidden'}}>
						<Thumbnail
							component={WRAPPED.get(s.id)!}
							inputProps={s.props}
							compositionWidth={s.width ?? 1920}
							compositionHeight={s.height ?? 1080}
							durationInFrames={s.durationInFrames}
							fps={30}
							frameToDisplay={s.stills[Math.floor(s.stills.length / 2)]}
							style={{width: '100%'}}
						/>
						<div style={{padding: '12px 14px'}}>
							<div style={{fontWeight: 600}}>
								<span style={{color: '#6F6E69', fontFamily: 'ui-monospace, monospace'}}>{String(c.number).padStart(2, '0')}</span> {c.title}
							</div>
							<div style={{color: '#A9A79F', fontSize: 13, marginTop: 4}}>{c.summary}</div>
						</div>
					</a>
				);
			})}
		</div>
	</>
);

const SampleView: React.FC<{s: Sample}> = ({s}) => {
	const {editable, fixed} = useMemo(() => splitProps(s.props), [s]);
	const [edited, setEdited] = useState<Record<string, unknown>>(editable);
	const merged = useMemo(() => ({...fixed, ...edited}), [fixed, edited]);
	const parsed = useMemo(() => s.schema.safeParse(merged), [s, merged]);
	const [lastGood, setLastGood] = useState<Record<string, unknown>>(s.props);
	useEffect(() => {
		if (parsed.success) setLastGood(parsed.data as Record<string, unknown>);
	}, [parsed]);
	const portrait = (s.height ?? 1080) > (s.width ?? 1920);

	return (
		<section style={{marginTop: 26, paddingTop: 22, borderTop: '1px solid #24272b'}}>
			<div style={{display: 'flex', alignItems: 'baseline', gap: 12, marginBottom: 10}}>
				<h3 style={{margin: 0, fontWeight: 600}}>{s.title}</h3>
				<code style={{color: '#6F6E69'}}>{s.id}</code>
			</div>
			<div style={{display: 'grid', gridTemplateColumns: portrait ? '360px 1fr' : 'minmax(0, 2.2fr) minmax(320px, 1fr)', gap: 22, alignItems: 'start'}}>
				<div>
					<Player
						component={WRAPPED.get(s.id)!}
						inputProps={lastGood}
						compositionWidth={s.width ?? 1920}
						compositionHeight={s.height ?? 1080}
						durationInFrames={s.durationInFrames}
						fps={30}
						controls
						loop
						autoPlay={false}
						clickToPlay
						style={{width: '100%', background: '#000'}}
					/>
					<div style={{fontSize: 12.5, color: '#A9A79F', marginTop: 8, display: 'flex', gap: 14, flexWrap: 'wrap'}}>
						<span>
							Rendered: <a href={`/${s.componentId}/${s.id}.mp4`}>mp4</a>
							{s.stills.map((f) => (
								<React.Fragment key={f}>
									{' · '}
									<a href={`/${s.componentId}/${s.id}.f${String(f).padStart(4, '0')}.png`}>f{f}</a>
								</React.Fragment>
							))}
						</span>
						<code>node scripts/render-sample.mjs {s.id}</code>
					</div>
				</div>
				<div style={{background: '#141618', border: '1px solid #24272b', borderRadius: 4, padding: 14}}>
					<div style={{fontSize: 11, letterSpacing: '0.14em', textTransform: 'uppercase', color: '#6F6E69', marginBottom: 10}}>Props</div>
					<SchemaForm schema={s.schema} value={edited} onChange={setEdited} />
					{Object.keys(fixed).length ? (
						<div style={{fontSize: 12, color: '#6F6E69', marginTop: 10}}>
							From fixture (not editable here): {Object.keys(fixed).map((k) => <code key={k}>{k} </code>)}
						</div>
					) : null}
					{!parsed.success ? (
						<pre style={{color: '#ff9b7a', whiteSpace: 'pre-wrap', marginTop: 10}}>{parsed.error.issues.map((i) => `${i.path.join('.')}: ${i.message}`).join('\n')}</pre>
					) : null}
					<div style={{display: 'flex', gap: 8, marginTop: 12}}>
						<button onClick={() => setEdited(editable)}>Reset</button>
						<button onClick={() => navigator.clipboard.writeText(JSON.stringify(merged, null, 2))}>Copy props JSON</button>
					</div>
				</div>
			</div>
		</section>
	);
};

const ComponentPage: React.FC<{id: string}> = ({id}) => {
	const c = COMPONENTS.find((x) => x.id === id);
	if (!c) return <p>Unknown component {id}</p>;
	return (
		<>
			<div style={{color: '#6F6E69', fontSize: 12, letterSpacing: '0.14em', textTransform: 'uppercase'}}>
				{c.group} · {String(c.number).padStart(2, '0')}
			</div>
			<h1 style={{fontWeight: 600, margin: '4px 0 6px'}}>{c.title}</h1>
			<p style={{color: '#A9A79F', marginTop: 0}}>{c.summary}</p>
			{SAMPLES.filter((s) => s.componentId === id).map((s) => (
				<SampleView key={s.id} s={s} />
			))}
		</>
	);
};

const App: React.FC = () => {
	const hash = useHash();
	let page: React.ReactNode = <Index />;
	if (hash.startsWith('/c/')) page = <ComponentPage key={hash} id={hash.slice(3)} />;
	if (hash === '/style-guide') page = <StyleGuidePage />;
	return <Shell>{page}</Shell>;
};

createRoot(document.getElementById('root')!).render(<App />);
