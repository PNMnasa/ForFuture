# Modern Web Guidance (`website/`)

Guidelines for maintaining the static GitHub Pages site under `website/` so it stays
fast, accessible, consistent across operating systems, and free of fragile Unicode
icons or external CDN dependencies.

## 1. Use SVG Icons — Never Unicode Emojis or Arrows

Do **not** use Unicode characters (emojis like `🤖`, `⌨️`, `🌧️`, `💡`, `🎂`, or
typographic arrows like `→` / `←`) for UI icons or navigation affordances.

Why:
- Emoji glyphs render inconsistently across Windows, macOS, Linux, and mobile devices.
- Unicode arrows/symbols cannot inherit stroke weight, size, or exact color tokens cleanly.
- Screen readers announce emoji descriptions unless hidden properly.

### Standard pattern

Use crisp inline Lucide-style `24×24` stroke SVGs with the shared `.icon` utility class
defined in `website/style.css`:

```html
<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">
  <path d="M5 12h14"/>
  <path d="m12 5 7 7-7 7"/>
</svg>
```

Inline SVGs are preferred over external icon fonts or CDNs because:
- Zero extra HTTP requests and zero flash of unstyled content.
- Works both on GitHub Pages (`https://`) and when opened locally via `file://` (no
  CORS restrictions on `<use href="icons.svg#...">`).
- Inherits `currentColor` directly from CSS tokens.

### CSS utility rules (`website/style.css`)

- `.icon`: `1em × 1em`, `fill: none`, `stroke: currentColor`, `stroke-width: 2`,
  `stroke-linecap: round`, `stroke-linejoin: round`, `flex-shrink: 0`.
- `.card-icon .icon`: sized to `20px × 20px`.
- `.float-chip .icon`: sized to `14px × 14px` inside an `inline-flex` chip.
- `.reqs-note .icon`: sized to `16px × 16px` aligned to the top of the note text.
- `.icon-group`: `inline-flex` wrapper for multi-icon rows (such as oshi marks).
- For decorative CSS list markers (like `.reqs li::before`), use pure CSS border
  shapes (rotated chevron) instead of `content: "→"`.

## 2. Accessibility Rules

- Decorative icons next to visible text **must** have `aria-hidden="true"`.
- Standalone icon groups that convey meaning without adjacent text **must** provide
  an `aria-label` (for example, `aria-label="keyboard, rain, coffee"`).
- Always keep proper heading hierarchy, focus-visible styles, and descriptive `alt`
  text on images.

## 3. Performance & Offline Hygiene

- Keep zero external font/icon CDN dependencies — the site ships as plain static HTML,
  CSS, and JS under `website/`.
- Specify `width` and `height` attributes on `<img>` elements to avoid layout shift.
- Prefer modern CSS layout primitives (`grid`, `flex`, `gap`, custom properties) and
  respect `prefers-reduced-motion`.

## 4. Responsive Design (All Screen Sizes)

The site must render cleanly from 320px phones up to ultrawide/4K displays and print:

- **Viewport & safe areas**: Every HTML page uses
  `<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">`.
  Small-screen layouts pad with `env(safe-area-inset-*)` so notched devices never clip UI.
- **Breakpoints (`website/style.css` & `profile.html`)**:
  - `min-width: 1440px`: Expanded `.container` (`max-width: 1280px`) and relaxed vertical rhythm.
  - `max-width: 1020px`: Tablet landscape / small laptop — single-column heroes, 2-column card grids, 3-column stats.
  - `max-width: 860px`: Collapsible hamburger navigation drawer with full-width links.
  - `max-width: 680px`: Mobile — single-column grids and pager, left-aligned pager labels, `44px` minimum tap targets on interactive controls, `overflow-wrap: anywhere` on cards/code.
  - `max-width: 480px`: Small phones — single-column stats, wrapped `.code-head`, stacked `.float-chip` badges (no overlap on narrow viewports), 2×2 countdown grid in `profile.html`.
  - `@media print`: Hides decorative chrome (`.nav`, `.bg-glow`, `.hero-actions`, `.copy-btn`, `.cta-section`) and uses clean dark-on-light colors.
- **Overflow hygiene**: Images stay `max-width: 100%; height: auto;`, code blocks scroll horizontally (`overflow-x: auto`), and cards wrap long strings instead of triggering horizontal page scroll.

## 5. Verification

Before committing website changes, confirm no Unicode icon/arrow glyphs crept back
into `website/*.html` or `website/style.css`:

```bash
python -c "
import pathlib
for p in sorted(pathlib.Path('website').glob('*.html')) + [pathlib.Path('website/style.css')]:
    for i, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1):
        chars = sorted({ch for ch in line if ord(ch) > 127 and ch not in '—–’‘“”·…°'})
        if chars:
            print(f'{p}:{i} [{chr(0).join(chars)}]: {line.strip()[:90]}')
"
```
