/**
 * Safe areas. Values are px insets for the composition size in use.
 *
 * 16:9 (1920×1080): 5% horizontal / 5% vertical title-safe.
 * 9:16 (1080×1920, Shorts): YouTube's UI covers the bottom (title, channel,
 *   subscribe), the right rail (like/comment/share) and the top (search/menu).
 *
 * The device's own timestamp/serial burn-in (usually top-right) is NOT reserved:
 * overlays such as the corner map may cover it (decision D12). Our own overlays
 * show incident-local time wherever time matters.
 */
export type Insets = {top: number; right: number; bottom: number; left: number};

export const safeArea = (width: number, height: number): Insets => {
	if (height > width) {
		// 9:16 Shorts
		return {top: 220, right: 150, bottom: 420, left: 60};
	}
	return {top: Math.round(height * 0.05), right: Math.round(width * 0.05), bottom: Math.round(height * 0.05), left: Math.round(width * 0.05)};
};
