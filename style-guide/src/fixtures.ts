import {CaseFileSchema} from './schema/casefile';
import {BasemapSchema} from './components/MapInset/basemap';
import {EditPlanSchema} from './derive';
import pursuit from '../fixtures/case-0417-pursuit.json';
import pursuitBasemap from '../fixtures/basemaps/case-0417.basemap.json';
import pursuitEdit from '../fixtures/case-0417-edit.json';
import pursuitEpisode from '../fixtures/case-0417-episode.json';
import {EditSchema} from './schema/edit';

// Validated at load: a bad fixture fails loudly in Studio, the gallery and renders.
export const FIXTURES = {
	pursuit: {
		caseFile: CaseFileSchema.parse(pursuit),
		basemap: BasemapSchema.parse(pursuitBasemap),
		edit: EditPlanSchema.parse(pursuitEdit),
		episode: EditSchema.parse(pursuitEpisode),
	},
};
