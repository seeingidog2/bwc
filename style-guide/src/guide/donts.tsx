/**
 * "Don't" stills for the style guide: common mistakes, built either from our own
 * components with bad inputs (so the failure is real) or as small mocks of what
 * we deliberately avoid. Never shipped; rendered to samples/style-guide/.
 */
import React from 'react';
import {AbsoluteFill} from 'remotion';
import {FIXTURES} from '../fixtures';
import {BodycamPlate} from '../plates/BodycamPlate';
import {MapInset} from '../components/MapInset/MapInset';
import {SpeedHud} from '../components/SpeedHud/SpeedHud';
import {Redaction} from '../components/Redaction/Redaction';
import {CadTicker} from '../components/CadTicker/CadTicker';
import {LocationLowerThird} from '../components/LocationLowerThird/LocationLowerThird';
import {Captions} from '../components/Captions/Captions';
import {ChapterBar} from '../components/ChapterBar/ChapterBar';
import {MultiAngle} from '../components/MultiAngle/MultiAngle';
import {cadFromCase, captionsFromCase, chapterBarFromCase, locationFromCase, mapInsetFromCase, multiAngleFromCase, redactionFromCase, speedFromCase} from '../derive';

const {caseFile: cf, basemap, edit} = FIXTURES.pursuit;
const impact = 'Impact, "Arial Black", sans-serif';
const Plate = () => <BodycamPlate />;
const At: React.FC<{s: React.CSSProperties; children: React.ReactNode}> = ({s, children}) => <div style={{position: 'absolute', ...s}}>{children}</div>;

export const DONTS: Record<string, {title: string; why: string; C: React.FC}> = {
	'map-inset': {
		title: 'Oversized, unlabeled corner map over the action',
		why: 'At ~45% width it hides the footage it should explain; with no marker tags, amber vs. blue is the only cue.',
		C: () => (
			<AbsoluteFill>
				<Plate />
				<AbsoluteFill style={{transform: 'scale(1.55)', transformOrigin: '95% 5%'}}>
					<MapInset {...mapInsetFromCase(cf, basemap, {variant: 'corner', tStart: 430})} markerLabels={false} />
				</AbsoluteFill>
			</AbsoluteFill>
		),
	},
	'location-lower-third': {
		title: 'Pure white, no slab, everything at once',
		why: 'Halates next to the headlight and disappears over it; coordinates and weather are noise.',
		C: () => (
			<AbsoluteFill>
				<Plate />
				<At s={{left: 60, bottom: 120, color: '#fff', fontFamily: 'Arial', textShadow: '0 0 2px #000'}}>
					<div style={{fontSize: 64, fontWeight: 700}}>MARLOW SPRINGS, CALDER COUNTY, FLORIDA</div>
					<div style={{fontSize: 30}}>29.0412° N, 82.1537° W · 11:41 PM · 68°F, clear · Orchard Rd & Bell Ave · Saturday</div>
				</At>
			</AbsoluteFill>
		),
	},
	'chapter-bar': {
		title: 'Heavy, always-on, siren-colored bar',
		why: 'A 40px bar in red/blue reads as emergency lights and competes with captions for the whole video.',
		C: () => (
			<AbsoluteFill>
				<Plate />
				<At s={{left: 0, right: 0, bottom: 0, height: 60, display: 'flex', fontFamily: impact, fontSize: 26, color: '#fff'}}>
					{['CALL', 'CONTACT', 'ESCALATION', 'ARREST', 'COURT'].map((x, i) => (
						<div key={x} style={{flex: 1, background: i % 2 ? '#1d4ed8' : '#dc2626', display: 'flex', alignItems: 'center', justifyContent: 'center', opacity: i === 2 ? 1 : 0.75}}>
							{x}
						</div>
					))}
				</At>
			</AbsoluteFill>
		),
	},
	'time-jump': {
		title: '"Moments later" with no time',
		why: 'Vague, and often false. The viewer can\'t tell if 30 seconds or 30 minutes were cut.',
		C: () => (
			<AbsoluteFill>
				<Plate />
				<AbsoluteFill style={{alignItems: 'center', justifyContent: 'center', background: 'rgba(0,0,0,0.5)'}}>
					<div style={{fontFamily: '"Brush Script MT", cursive', fontSize: 140, color: '#fff'}}>Moments later...</div>
				</AbsoluteFill>
			</AbsoluteFill>
		),
	},
	'multi-angle': {
		title: 'No badges; active angle marked by a red border only',
		why: 'Viewers can\'t tell whose camera is whose, and red-only is invisible to many colorblind viewers.',
		C: () => {
			const p = multiAngleFromCase(cf, {sourceIds: ['bwc-a', 'bwc-b', 'dash-12', 'dash-7'], tStart: 586, active: [{t: 586, sourceId: 'bwc-b'}]});
			return (
				<AbsoluteFill>
					<MultiAngle {...p} angles={p.angles.map((a) => ({...a, badge: ''}))} />
					<At s={{left: 966, top: 0, width: 954, height: 534, border: '3px solid #e11d1d'}}>{null}</At>
				</AbsoluteFill>
			);
		},
	},
	'call-visualizer': {
		title: 'Red pulsing waveform, no speaker, shouty caption',
		why: 'Sensational, and the viewer can\'t tell caller from dispatcher.',
		C: () => (
			<AbsoluteFill style={{background: '#000', alignItems: 'center', justifyContent: 'center'}}>
				<svg width={1700} height={420}>
					{Array.from({length: 120}, (_, i) => {
						const h = 40 + Math.abs(Math.sin(i * 0.7) * Math.cos(i * 0.23)) * 360;
						return <rect key={i} x={i * 14} y={(420 - h) / 2} width={9} height={h} fill="#ff2a2a" />;
					})}
				</svg>
				<div style={{fontFamily: impact, fontSize: 60, color: '#ff2a2a', marginTop: 30}}>"HE ALMOST HIT ME TWICE!!"</div>
			</AbsoluteFill>
		),
	},
	'cad-ticker': {
		title: 'Full-screen "hacker terminal" log',
		why: 'Green-on-black at 16px is unreadable on a phone and buries the one line that matters.',
		C: () => (
			<AbsoluteFill style={{background: '#000', padding: 40, fontFamily: 'Menlo, monospace', fontSize: 16, color: '#22ff55', lineHeight: 1.25}}>
				{Array.from({length: 48}, (_, i) => (
					<div key={i}>
						23:{String(30 + (i % 30)).padStart(2, '0')}:{String((i * 7) % 60).padStart(2, '0')} UNIT{(i % 9) + 1} STATUS {['ENRT', 'ONSC', 'AVAIL', '10-8', '10-97'][i % 5]} LOC GRID {100 + i * 3} REF#{20260314000 + i * 17}
					</div>
				))}
			</AbsoluteFill>
		),
	},
	'case-file-card': {
		title: 'Charges styled as a verdict',
		why: 'A filled red "CHARGED" stamp over a person reads as guilt. Charges are allegations.',
		C: () => (
			<AbsoluteFill>
				<Plate />
				<AbsoluteFill style={{background: 'rgba(0,0,0,0.75)', alignItems: 'center', justifyContent: 'center'}}>
					<div style={{width: 360, height: 440, background: '#333', display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#777', fontFamily: 'Arial', fontSize: 28}}>[ PHOTO ]</div>
					<div style={{position: 'absolute', transform: 'rotate(-12deg)', border: '10px solid #e11d1d', color: '#e11d1d', fontFamily: impact, fontSize: 120, padding: '0 30px'}}>CRIMINAL</div>
					<div style={{fontFamily: impact, color: '#fff', fontSize: 44, marginTop: 30}}>FLEEING · DUI · RESISTING</div>
				</AbsoluteFill>
			</AbsoluteFill>
		),
	},
	'outcome-card': {
		title: 'Editorial headline, no source',
		why: '"Justice served" is our opinion, not the record, and without court + case number nobody can check it.',
		C: () => (
			<AbsoluteFill style={{background: '#000', alignItems: 'center', justifyContent: 'center', fontFamily: impact, color: '#fff', textAlign: 'center'}}>
				<div style={{fontSize: 130}}>JUSTICE SERVED ⚖️</div>
				<div style={{fontSize: 48, color: '#ffcc00', marginTop: 20}}>HE GOT WHAT HE DESERVED</div>
			</AbsoluteFill>
		),
	},
	callout: {
		title: 'Clip-art arrow on moving footage',
		why: 'The target drifts out from under it, nothing says the frame is frozen (it isn\'t), and "LOOK!!" says nothing.',
		C: () => (
			<AbsoluteFill>
				<Plate />
				<svg width={1920} height={1080} style={{position: 'absolute'}}>
					<circle cx={1250} cy={700} r={110} fill="none" stroke="#ff1f1f" strokeWidth={14} />
					<path d="M1600 300 L1330 610" stroke="#ff1f1f" strokeWidth={26} />
					<path d="M1300 640 L1300 560 L1380 600 Z" fill="#ff1f1f" />
				</svg>
				<At s={{left: 1480, top: 200, fontFamily: impact, color: '#ffeb3b', fontSize: 90, textShadow: '4px 4px 0 #000'}}>LOOK!!</At>
			</AbsoluteFill>
		),
	},
	'speed-hud': {
		title: 'An estimate shown as a measurement',
		why: 'The suspect\'s speed is estimated, but marking it GPS shows an exact "measured" number the record doesn\'t support.',
		C: () => {
			const sus = cf.route.find((r) => r.id === 'suspect')!;
			return (
				<AbsoluteFill>
					<Plate />
					<MapInset {...mapInsetFromCase(cf, basemap, {variant: 'corner', tStart: 486})} />
					<SpeedHud {...speedFromCase(cf, 'suspect', {tStart: 486})} points={sus.points.map((p) => (p.speedMph ? {...p, speedSource: 'gps' as const, speedMph: p.speedMph + 3} : p))} />
				</AbsoluteFill>
			);
		},
	},
	captions: {
		title: 'Shadow-only white caps, no speaker, asterisk censoring',
		why: 'Lost over the headlight, nobody knows who\'s talking, and "H***" still says the word.',
		C: () => (
			<AbsoluteFill>
				<Plate />
				<At s={{left: 0, right: 0, bottom: 70, textAlign: 'center', fontFamily: 'Arial', fontSize: 52, color: '#fff', textShadow: '1px 1px 2px #000', fontWeight: 700}}>NAH, I'M NOT DOING THIS. GET THE H*** OFF MY CAR.</At>
			</AbsoluteFill>
		),
	},
	redaction: {
		title: 'Tight, raw tracker box',
		why: 'No padding or smoothing: jitter exposes edges of the face and plate frame to frame.',
		C: () => <Redaction {...redactionFromCase(cf, 'bwc-a', {tStart: 225})} pad={-0.12} smooth={0} />,
	},
	'mute-indicator': {
		title: 'A "BLEEP" stamp',
		why: 'Turns a mute into a gag and covers the footage; the cue should be quiet and exactly as long as the mute.',
		C: () => (
			<AbsoluteFill>
				<Plate />
				<Captions {...captionsFromCase(cf, {tStart: 295.5})} />
				<At s={{left: 660, top: 300, transform: 'rotate(-8deg)', background: '#ff00aa', color: '#fff', fontFamily: impact, fontSize: 150, padding: '0 40px', border: '8px solid #fff'}}>BLEEP!</At>
			</AbsoluteFill>
		),
	},
	'advisory-card': {
		title: 'Flashing warning signs and all-caps alarm',
		why: 'Reads as clickbait (and flashing red can be a photosensitivity risk); the advisory should inform, calmly.',
		C: () => (
			<AbsoluteFill style={{background: '#7a0000', alignItems: 'center', justifyContent: 'center', fontFamily: impact, color: '#fff', textAlign: 'center'}}>
				<div style={{fontSize: 200}}>⚠️⚠️⚠️</div>
				<div style={{fontSize: 110}}>WARNING!!! GRAPHIC!!!</div>
				<div style={{fontSize: 50, color: '#ffeb3b'}}>VIEWER DISCRETION IS ADVISED</div>
			</AbsoluteFill>
		),
	},
	budget: {
		title: 'Six overlays at once',
		why: 'Map, speed HUD, CAD log, lower-third, captions and a labeled chapter bar all compete; the footage is the least visible thing on screen.',
		C: () => (
			<AbsoluteFill>
				<Plate />
				<MapInset {...mapInsetFromCase(cf, basemap, {variant: 'corner', tStart: 430})} />
				<SpeedHud {...speedFromCase(cf, 'u12', {tStart: 430})} />
				<CadTicker {...cadFromCase(cf, {tStart: 330, rate: 1})} />
				<LocationLowerThird {...locationFromCase(cf, 430, 'SR 40 eastbound')} />
				<Captions {...captionsFromCase(cf, {tStart: 291})} />
				<ChapterBar {...chapterBarFromCase(cf, edit, {startAt: 381, mode: 'persistent'})} />
			</AbsoluteFill>
		),
	},
};

/** The budget DO: footage first, at most two persistent overlays (map + chapter line) plus captions. */
export const BudgetDo: React.FC = () => (
	<AbsoluteFill>
		<Plate />
		<MapInset {...mapInsetFromCase(cf, basemap, {variant: 'corner', tStart: 430})} />
		<Captions {...captionsFromCase(cf, {tStart: 291})} />
		<ChapterBar {...chapterBarFromCase(cf, edit, {startAt: 395})} />
	</AbsoluteFill>
);
