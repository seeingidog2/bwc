import {Config} from '@remotion/cli/config';
Config.setVideoImageFormat('jpeg');
Config.setOverwriteOutput(true);
// WebGL via ANGLE so a MapLibre basemap (if chosen) can render headlessly.
Config.setChromiumOpenGlRenderer('angle');
