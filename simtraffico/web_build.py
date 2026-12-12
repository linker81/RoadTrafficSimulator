"""Genera il sito web statico pronto per GitHub Pages (modalità Pyodide nel browser).

Uso:
    python -m simtraffico build-web
    python -m simtraffico build-web --uscita docs

Produce una cartella completamente statica (HTML + JS + zip del motore Python) che:
- si pubblica direttamente su GitHub Pages senza alcun server;
- lascia invariata al 100% la modalità locale su PC (``python -m simtraffico gui``).
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

RADICE_PACCHETTO = Path(__file__).resolve().parent
RADICE_PROGETTO = RADICE_PACCHETTO.parent
CARTELLA_WEB = RADICE_PACCHETTO / "web"
GUI_HTML = RADICE_PACCHETTO / "gui_app.html"

# File del pacchetto esclusi dal bundle browser (server HTTP locale, builder e grafica HTML duplicata).
ESCLUDI_MODULI = {"gui.py", "web_build.py"}


def costruisci_sito(uscita: str | Path = "docs") -> Path:
    """Costruisce il sito statico Pyodide nella cartella ``uscita``."""
    dest = Path(uscita)
    if not dest.is_absolute():
        dest = RADICE_PROGETTO / dest
    dest.mkdir(parents=True, exist_ok=True)

    # 1. index.html generato direttamente da gui_app.html attivando la modalità Pyodide.
    html = GUI_HTML.read_text(encoding="utf-8")
    marcatore = "<script>"
    if marcatore not in html:
        raise RuntimeError("Marcatore <script> non trovato in gui_app.html")
    iniezione = "<script>window.SIMTRAFFICO_MODALITA = 'pyodide';</script>\n<script>"
    (dest / "index.html").write_text(html.replace(marcatore, iniezione, 1), encoding="utf-8")

    # 2. Worker JS e bridge Python.
    shutil.copy2(CARTELLA_WEB / "pyodide_worker.js", dest / "pyodide_worker.js")
    shutil.copy2(CARTELLA_WEB / "pyodide_bridge.py", dest / "pyodide_bridge.py")

    # 3. Archivio ZIP compatto con simtraffico/ + config/ da decomprimere in Pyodide.
    percorso_zip = dest / "simtraffico_bundle.zip"
    with zipfile.ZipFile(percorso_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for p in sorted(RADICE_PACCHETTO.glob("*.py")):
            if p.name in ESCLUDI_MODULI:
                continue
            zf.write(p, f"simtraffico/{p.name}")
        modello = RADICE_PACCHETTO / "viz_modello.html"
        if modello.exists():
            zf.write(modello, "simtraffico/viz_modello.html")
        cartella_cfg = RADICE_PROGETTO / "config"
        for p in sorted(cartella_cfg.rglob("*.yaml")):
            rel = p.relative_to(RADICE_PROGETTO).as_posix()
            zf.write(p, rel)

    # 4. Disabilita Jekyll su GitHub Pages.
    (dest / ".nojekyll").write_text("", encoding="utf-8")
    return dest


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Genera il sito statico Pyodide per GitHub Pages")
    p.add_argument("--uscita", default="docs", help="cartella di destinazione (predefinita: docs)")
    a = p.parse_args()
    out = costruisci_sito(a.uscita)
    print(f"Sito statico generato in: {out}")
