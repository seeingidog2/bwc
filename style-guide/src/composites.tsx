/**
 * Sample-only pairings: components that are designed to sit together, shown
 * together so their placement can be judged. Each part keeps its own schema.
 */
import React from 'react';
import {AbsoluteFill} from 'remotion';
import {z} from 'zod';
import {MapInset, mapInsetSchema} from './components/MapInset/MapInset';
import {SpeedHud, speedHudSchema} from './components/SpeedHud/SpeedHud';
import {Captions, captionsSchema} from './components/Captions/Captions';
import {MuteIndicator, muteIndicatorSchema} from './components/MuteIndicator/MuteIndicator';

export const mapWithHudSchema = z.object({map: mapInsetSchema, hud: z.array(speedHudSchema)});
export const MapWithHud: React.FC<z.infer<typeof mapWithHudSchema>> = ({map, hud}) => (
	<AbsoluteFill>
		<MapInset {...map} />
		{hud.map((h, i) => (
			<AbsoluteFill key={h.label} style={{transform: `translateY(${i * 118}px)`}}>
				<SpeedHud {...h} />
			</AbsoluteFill>
		))}
	</AbsoluteFill>
);

export const captionsWithMuteSchema = z.object({captions: captionsSchema, mute: muteIndicatorSchema});
export const CaptionsWithMute: React.FC<z.infer<typeof captionsWithMuteSchema>> = ({captions, mute}) => (
	<AbsoluteFill>
		<Captions {...captions} />
		<MuteIndicator {...mute} />
	</AbsoluteFill>
);
