import React from 'react';
import {Composition, Folder} from 'remotion';
import {COMPONENTS, SAMPLES, withBackground} from './registry';
import {Episode, calculateEpisodeMetadata, episodeSchema} from './episode/Episode';
import {FIXTURES} from './fixtures';

// Wrap once at module load so component identity is stable across renders.
const WRAPPED = new Map(SAMPLES.map((s) => [s.id, withBackground(s.component, s.background)]));

export const RemotionRoot: React.FC = () => (
	<>
		{COMPONENTS.map((c) => (
			<Folder key={c.id} name={`${String(c.number).padStart(2, '0')}-${c.id}`}>
				{SAMPLES.filter((s) => s.componentId === c.id).map((s) => (
					<Composition
						key={s.id}
						id={s.id}
						component={WRAPPED.get(s.id)!}
						schema={s.schema as any}
						defaultProps={s.props as any}
						durationInFrames={s.durationInFrames}
						fps={30}
						width={s.width ?? 1920}
						height={s.height ?? 1080}
					/>
				))}
			</Folder>
		))}
		{/* Full episode from a case file + cut list (casefile export). Default props: the fixture case with stand-in plates. */}
		<Composition
			id="Episode"
			component={Episode}
			schema={episodeSchema as any}
			defaultProps={{caseFile: FIXTURES.pursuit.caseFile, edit: FIXTURES.pursuit.episode, media: {}, base: '', final: false} as any}
			calculateMetadata={calculateEpisodeMetadata as any}
			durationInFrames={300}
			fps={30}
			width={1920}
			height={1080}
		/>
		<Folder name="00-style-guide">
			{SAMPLES.filter((s) => s.componentId === 'style-guide').map((s) => (
				<Composition key={s.id} id={s.id} component={WRAPPED.get(s.id)!} durationInFrames={s.durationInFrames} fps={30} width={1920} height={1080} />
			))}
		</Folder>
	</>
);
