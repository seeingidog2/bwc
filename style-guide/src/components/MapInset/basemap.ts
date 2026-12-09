import {z} from 'zod';

/**
 * Basemap = a small GeoJSON FeatureCollection, produced once per case by
 * `scripts/fetch-basemap.mjs` (real cases, from OSM via Overpass) or
 * `scripts/gen-synthetic-basemap.mjs` (fictional fixtures).
 * Coordinates are [lng, lat] per GeoJSON.
 */
const Pos = z.tuple([z.number(), z.number()]);

export const RoadClassSchema = z.enum(['major', 'minor', 'service']);

export const BasemapSchema = z.object({
	type: z.literal('FeatureCollection'),
	attribution: z.string(),
	bbox: z.tuple([z.number(), z.number(), z.number(), z.number()]),
	features: z.array(
		z.union([
			z.object({
				type: z.literal('Feature'),
				properties: z.object({kind: z.literal('road'), class: RoadClassSchema, name: z.string().optional(), ref: z.string().optional()}),
				geometry: z.object({type: z.literal('LineString'), coordinates: z.array(Pos)}),
			}),
			z.object({
				type: z.literal('Feature'),
				properties: z.object({kind: z.literal('water'), name: z.string().optional()}),
				geometry: z.object({type: z.literal('Polygon'), coordinates: z.array(z.array(Pos))}),
			}),
		]),
	),
});
export type Basemap = z.infer<typeof BasemapSchema>;

// ---- Projection: spherical Web Mercator, meters ----
const R = 6378137;
export const project = (lng: number, lat: number): [number, number] => {
	const x = (R * lng * Math.PI) / 180;
	const y = R * Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));
	return [x, -y]; // screen y grows downward
};

/** Mercator scale factor at latitude: projected meters per ground meter */
export const mercatorScale = (lat: number) => 1 / Math.cos((lat * Math.PI) / 180);
