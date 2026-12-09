import {defineConfig} from 'vite';
import path from 'node:path';

export default defineConfig({
	root: path.resolve(__dirname),
	// Rendered MP4s/PNGs are served at /<componentId>/<file>
	publicDir: path.resolve(__dirname, '../samples'),
	server: {port: 5199, fs: {allow: [path.resolve(__dirname, '..')]}},
	build: {outDir: path.resolve(__dirname, '../dist-gallery'), emptyOutDir: true},
});
