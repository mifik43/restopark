# Local browser assets

Pin official npm packages in package.json / package-lock.json. On a clean developer checkout, run:

```bash
cd vendor
npm ci --ignore-scripts
npm audit --omit=dev
cd ..
python scripts/vendor_browser_assets.py
```

The reproducible static outputs are committed so a restaurant's browser has no
runtime dependence on an external CDN. Only WOFF2 font files are emitted; source
map comments and legacy font fallbacks are removed. Distribution licenses remain
beside each artifact under static/vendor. Font Awesome Free 6.7.2 includes
SIL OFL 1.1 fonts, CC BY 4.0 icons and MIT code; see LICENSE.txt.
