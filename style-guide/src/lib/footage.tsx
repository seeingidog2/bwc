import React from 'react';
import {Img, OffthreadVideo, staticFile, useVideoConfig} from 'remotion';
import {BodycamPlate, type PlateScene} from '../plates/BodycamPlate';

export const resolveSrc = (s: string) => (/^(https?:|blob:|data:)/.test(s) ? s : staticFile(s));

/**
 * Full-frame source footage: a video/image file if given, else the stand-in plate.
 * `tStart` + `offset` trim the video so frame 0 = incident tStart.
 */
export const Footage: React.FC<{src?: string; tStart?: number; offset?: number; scene?: PlateScene; figure?: boolean; muted?: boolean; volume?: number | ((frame: number) => number)}> = ({src, tStart = 0, offset = 0, scene = 'bwc', figure, muted = true, volume}) => {
	const {fps} = useVideoConfig();
	if (!src) return <BodycamPlate scene={scene} figure={figure} />;
	if (/\.(png|jpe?g|webp)$/i.test(src)) return <Img src={resolveSrc(src)} style={{width: '100%', height: '100%', objectFit: 'cover'}} />;
	return <OffthreadVideo src={resolveSrc(src)} trimBefore={Math.max(0, Math.round((tStart - offset) * fps))} muted={muted} volume={volume} style={{width: '100%', height: '100%', objectFit: 'cover'}} />;
};
