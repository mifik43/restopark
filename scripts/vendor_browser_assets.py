"""Reproduce the local browser assets after npm ci --ignore-scripts in vendor/."""
from pathlib import Path
import re
import shutil
import sys
ROOT=Path(__file__).resolve().parents[1]
MODULES=Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'vendor/node_modules'
OUT=ROOT/'static/vendor'
files={
'bootstrap/dist/css/bootstrap.min.css':'bootstrap/bootstrap.min.css',
'bootstrap/dist/js/bootstrap.bundle.min.js':'bootstrap/bootstrap.bundle.min.js',
'bootstrap/LICENSE':'bootstrap/LICENSE',
'bootstrap-icons/font/bootstrap-icons.min.css':'bootstrap-icons/bootstrap-icons.min.css',
'bootstrap-icons/font/fonts/bootstrap-icons.woff2':'bootstrap-icons/fonts/bootstrap-icons.woff2',
'bootstrap-icons/LICENSE':'bootstrap-icons/LICENSE',
'@fortawesome/fontawesome-free/css/fontawesome.min.css':'fontawesome/css/fontawesome.min.css',
'@fortawesome/fontawesome-free/css/solid.min.css':'fontawesome/css/solid.min.css',
'@fortawesome/fontawesome-free/webfonts/fa-solid-900.woff2':'fontawesome/webfonts/fa-solid-900.woff2',
'@fortawesome/fontawesome-free/LICENSE.txt':'fontawesome/LICENSE.txt',
'chart.js/dist/chart.umd.min.js':'chartjs/chart.umd.min.js',
'chart.js/LICENSE.md':'chartjs/LICENSE.md',
}
for src,dst in files.items():
    source=MODULES/src;target=OUT/dst
    target.parent.mkdir(parents=True,exist_ok=True)
    if src.endswith(('.css','.js')):
        text=source.read_text(encoding='utf-8')
        # Only WOFF2 is shipped; modern browsers don't need .ttf/.woff fallback.
        # Removing the fallback and source map comments does not alter glyphs.
        text=re.sub(r',url\([^)]*\.(?:ttf|woff)(?:\?[^)]*)?\)\s*format\("[^"]+"\)', '',text)
        text=re.sub(r'/\*# sourceMappingURL=[^*]*\*/','',text)
        text=re.sub(r'(?m)^//# sourceMappingURL=.*$','',text)
        target.write_text(text.rstrip()+'\n',encoding='utf-8')
    else:shutil.copyfile(source,target)
