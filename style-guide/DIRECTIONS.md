# Design directions (pick one)

All three stills show the **same frame from the same fixture** (`fixtures/case-0417-pursuit.json`, t = 295 s, Deputy A's BWC): source badge, location lower-third, a dialogue caption with a muted word, and the chapter bar. That's 4 overlays at once, which is deliberately more than the final budget allows (the style guide will probably cap it at 2–3). It's there so you can judge density as well as style.

The background is a procedural stand-in for footage (`src/plates/BodycamPlate.tsx`). It has low light, a blown-out headlight in the bottom-left (the worst case for a lower-third), sodium street lamps, grain, handheld drift and a generic device burn-in top-right. Drop a real frame grab into `public/` and pass `src` to test against real footage.

Stills: `samples/directions/{evidence,newsdesk,fieldnotes}.png` · side by side: `samples/directions/_contact-sheet.png`

---

## A · Evidence Room (`evidence`)

**IBM Plex Sans Condensed + IBM Plex Mono · amber `#F2B33D` · translucent dark slabs, hairlines, mono metadata.**

It treats every overlay like an exhibit label: quiet, precise, and plainly *documentation* rather than entertainment. The condensed sans fits long labels ("Deputy B · BWC", statute descriptions) into narrow slabs without shrinking the type. The mono is used only for data (times, case numbers, CAD), so the viewer learns that monospace means "from the record." The slab gives guaranteed contrast over any footage at the cost of covering more of it. Amber reads as an evidence tag, stays distinct from blue under deuteranopia, and avoids the red/blue emergency-light cliché. Best fit if the channel's brand is "rigorous, sourced, court-outcome-driven."

## B · Night Desk (`newsdesk`)

**Archivo (display) + Inter Tight (body) · signal orange `#FF7A1A` · opaque light bars, heavy caps.**

This is a broadcast newsroom grammar: opaque paper-white bars with near-black text give the strongest contrast of the three and survive YouTube compression and phone screens best. Archivo's heavy weight makes place names read at thumbnail size. The trade-off is that it feels the most "TV". Opaque bars are the heaviest visual weight on footage, and the light bars glare a little in a dark scene. Best fit if you want maximum legibility on mobile and a punchy, packaged feel.

## C · Field Notes (`fieldnotes`)

**Atkinson Hyperlegible Next + Atkinson Hyperlegible Mono · sodium yellow `#E8C547` · no boxes; text on a soft wide shadow.**

This is the minimal documentary option, where the footage is the subject and overlays get out of the way. Atkinson Hyperlegible was designed by the Braille Institute for low-vision readers. Its letterforms are deliberately disambiguated (I/l/1, O/0, rn/m), which matters on grainy, compressed, low-light footage. With no panels, you see the most footage. A three-layer shadow does the contrast work instead of a box. The risk is that legibility depends on that shadow, so it's the weakest of the three over a blown-out highlight (compare the lower-third over the headlight bloom). We'd add an automatic "plate fallback" for bright regions. Best fit if you want a restrained, prestige-doc tone.

---

### Things that hold regardless of direction

- One accent hue. Speaker tags use **accent for civilians/subjects** and **a pale blue for law enforcement**, and the tag *text* always names the role, so color is never the only signal.
- ~~Overlays never cover the device burn-in~~ Superseded by D12 (2026-12-07): overlays may cover it.
- Mixing is possible: for example, B's opaque captions (the most legible) with A's or C's restraint everywhere else.
