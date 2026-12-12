"""Animazione e traccia di una singola simulazione (RF-17, RF-18).

Il motore non sa nulla di grafica: salva solo dei «fotogrammi» (posizioni dei
veicoli a intervalli regolari). Questo modulo li trasforma in:

* una pagina HTML autonoma (``scrivi_animazione``) che riproduce la traccia nel
  browser, vista dall'alto, con ligi e furbetti in colori diversi e gli incidenti
  evidenziati: si apre con un doppio clic, senza server né installazioni;
* un file di traiettorie CSV o Parquet (``scrivi_traccia``) per analisi e riproduzione.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

MODELLO = Path(__file__).with_name("viz_modello.html")


def dati_animazione(sim) -> dict:
    """Traccia compatta: per ogni fotogramma una lista piatta di interi, 6 per veicolo."""
    fotogrammi = []
    for f in sim.fotogrammi:
        # stato: bit 0 furbetto, bit 1 incidentato, bit 2 frenata brusca, bit 3 convertito (ex ligio)
        stato = (f["profilo"] | (f["incid"] << 1) | (f["frena"] << 2)
                 | ((f["profilo"] != f["profilo_iniziale"]) << 3))
        veicoli = np.column_stack([f["id"], np.round(f["x"] * 10), np.round(f["y"] * 10),
                                   np.round(np.degrees(f["ang"])), f["tipo"], stato]).astype(np.int64)
        fotogrammi.append([round(f["t"], 2), f["semafori"], veicoli.ravel().tolist()])
    pop = sim.cfg["popolazione"]
    return {
        "rete": sim.rete.descrizione_grafica(),
        "tipi": [{"nome": nome, "lung": float(sim.tipi["lung"][i]), "larg": float(sim.tipi["larghezza"][i])}
                 for i, nome in enumerate(sim.nomi_tipi)],
        "fotogrammi": fotogrammi,
        "incidenti": sim.sicurezza.incidenti,
        "info": {"quota": pop["quota_furbetti"], "seme": sim.cfg["simulazione"]["seme"],
                 "fattore_domanda": sim.cfg["domanda"]["fattore"],
                 "regolazione": sim.cfg["scenario"].get("regolazione")},
    }


def scrivi_animazione(sim, percorso) -> Path:
    percorso = Path(percorso)
    dati = json.dumps(dati_animazione(sim), separators=(",", ":"), ensure_ascii=False)
    pagina = MODELLO.read_text(encoding="utf-8").replace("/*DATI*/null", dati.replace("</", "<\\/"))
    percorso.parent.mkdir(parents=True, exist_ok=True)
    percorso.write_text(pagina, encoding="utf-8")
    return percorso


def scrivi_traccia(sim, percorso) -> Path:
    """Traiettorie complete: una riga per veicolo e per fotogramma."""
    import pandas as pd
    percorso = Path(percorso)
    nomi_corsie = np.array([c.nome for c in sim.rete.corsie])
    nomi_tipi = np.array(sim.nomi_tipi)
    blocchi = []
    for f in sim.fotogrammi:
        blocchi.append(pd.DataFrame({
            "t": round(f["t"], 2), "id": f["id"], "tipo": nomi_tipi[f["tipo"]],
            "profilo": np.where(f["profilo"] == 1, "furbetto", "ligio"), "corsia": nomi_corsie[f["corsia"]],
            "s": np.round(f["s"], 2), "v": np.round(f["v"], 2), "a": np.round(f["a"], 2),
            "x": np.round(f["x"], 2), "y": np.round(f["y"], 2), "incidentato": f["incid"]}))
    tabella = pd.concat(blocchi, ignore_index=True) if blocchi else pd.DataFrame()
    percorso.parent.mkdir(parents=True, exist_ok=True)
    if percorso.suffix == ".parquet":
        tabella.to_parquet(percorso, index=False)
    else:
        tabella.to_csv(percorso, index=False)
    return percorso
