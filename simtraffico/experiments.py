"""Esperimenti in batch (sezione 9): griglie di parametri, repliche in parallelo, raccolta dei risultati.

* ``esegui_griglia``: l'esperimento base. Quote di furbetti x livelli di domanda x
  repliche (x eventuali varianti), con numeri casuali comuni: la replica r usa lo
  stesso seme per tutte le quote, quindi gli stessi arrivi.
* ``esegui_singolo``: un solo furbetto in un traffico di ligi, confrontato con sé
  stesso da ligio nella stessa identica simulazione.
* ``esegui_imitazione``: imitazione a turni (sezione 4).

I livelli di domanda sono frazioni della capacità dello scenario, misurata con
soli ligi saturando gli ingressi (``misura_capacita``).
"""

from __future__ import annotations

import datetime
import json
import multiprocessing
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from . import __version__, config
from .engine import Simulazione


def esegui_una(compito: dict) -> dict:
    """Una simulazione: funzione di primo livello, così può girare in un processo separato."""
    cfg = config.carica(compito["scenario"], compito["sovrascritture"])
    sim = Simulazione(cfg)
    riga = dict(compito["etichette"])
    riga.update(sim.esegui())
    riga["_incidenti"] = sim.sicurezza.incidenti
    return riga


def _in_parallelo(compiti: list[dict], processi: int | None, messaggio: str = "") -> list[dict]:
    processi = processi or multiprocessing.cpu_count()
    risultati = []
    if processi == 1 or len(compiti) == 1:
        iteratore = map(esegui_una, compiti)
        pool = None
    else:
        pool = multiprocessing.Pool(processi)
        iteratore = pool.imap_unordered(esegui_una, compiti)
    for n, riga in enumerate(iteratore, 1):
        risultati.append(riga)
        if messaggio and (n % max(1, len(compiti) // 20) == 0 or n == len(compiti)):
            print(f"  {messaggio}: {n}/{len(compiti)}", flush=True)
    if pool:
        pool.close()
        pool.join()
    return risultati


def _sovrascritture(*livelli: dict) -> dict:
    risultato: dict = {}
    for livello in livelli:
        risultato = config.fondi(risultato, livello or {})
    return risultato


def misura_capacita(scenario: str, base: dict, opzioni: dict, processi: int | None = None) -> dict:
    """Capacità con soli ligi: throughput quando la domanda satura tutti gli ingressi."""
    opzioni = {"fattore": 3.0, "durata": 1500, "riscaldamento": 300, "repliche": 2, **(opzioni or {})}
    compiti = [{
        "scenario": scenario, "etichette": {},
        "sovrascritture": _sovrascritture(base, {
            "popolazione": {"quota_furbetti": 0.0, "furbetto_singolo": False},
            "domanda": {"fattore": opzioni["fattore"]},
            "simulazione": {"durata": opzioni["durata"], "riscaldamento": opzioni["riscaldamento"], "seme": 9000 + r},
        })} for r in range(opzioni["repliche"])]
    capacita = float(np.mean([r["throughput"] for r in _in_parallelo(compiti, processi)]))
    flusso_base = sum(i["flusso"] for i in config.carica(scenario, base)["scenario"]["ingressi"])
    return {"capacita": capacita, "flusso_base": flusso_base}


def _salva(cartella: Path, nome: str, righe: list[dict], esperimento: dict, extra: dict) -> pd.DataFrame:
    """Scrive risultati per replica, incidenti, configurazione usata e metadati (RF-15, RNF-07)."""
    cartella.mkdir(parents=True, exist_ok=True)
    incidenti = []
    etichette = [k for k in ("scenario", "variante", "turno", "quota", "livello_domanda", "replica", "seme")
                 if righe and k in righe[0]]
    for riga in righe:
        for inc in riga.pop("_incidenti", []):
            incidenti.append({**{k: riga[k] for k in etichette}, **{
                k: (" + ".join(" / ".join(x) if isinstance(x, list) else str(x) for x in v) if isinstance(v, list) else v)
                for k, v in inc.items()}})
    tabella = pd.DataFrame(righe)
    if etichette:
        tabella = tabella.sort_values(etichette).reset_index(drop=True)
    tabella.to_csv(cartella / f"{nome}.csv", index=False)
    pd.DataFrame(incidenti).to_csv(cartella / f"{nome}_incidenti.csv", index=False)
    with open(cartella / "config_usata.yaml", "w", encoding="utf-8") as f:
        yaml.safe_dump({"esperimento": esperimento,
                        "predefiniti": config.leggi(config.CARTELLA / "predefiniti.yaml"),
                        "veicoli": config.leggi(config.CARTELLA / "veicoli.yaml"),
                        "profili": config.leggi(config.CARTELLA / "profili.yaml")},
                       f, allow_unicode=True, sort_keys=False)
    with open(cartella / "metadati.json", "w", encoding="utf-8") as f:
        json.dump({"versione_codice": __version__, "data": datetime.datetime.now().isoformat(timespec="seconds"),
                   "tipo": nome, **extra}, f, indent=2, ensure_ascii=False)
    return tabella


def esegui_griglia(esperimento: dict, cartella, processi: int | None = None) -> pd.DataFrame:
    cartella = Path(cartella)
    base = esperimento.get("sovrascritture", {})
    varianti = esperimento.get("varianti") or {"base": {}}
    seme_base = int(esperimento.get("seme_base", 1))
    capacita, compiti = {}, []
    for scenario in esperimento["scenari"]:
        print(f"{scenario}: misuro la capacità con soli ligi...", flush=True)
        capacita[scenario] = misura_capacita(scenario, base, esperimento.get("capacita"), processi)
        cap = capacita[scenario]
        print(f"  capacità {cap['capacita']:.0f} veic/h (flusso di base dello scenario {cap['flusso_base']:.0f})")
        for variante, ritocchi in varianti.items():
            for livello in esperimento["livelli_domanda"]:
                fattore = livello * cap["capacita"] / cap["flusso_base"]
                for quota in esperimento["quote"]:
                    for replica in range(int(esperimento["repliche"])):
                        seme = seme_base + replica
                        compiti.append({
                            "scenario": scenario,
                            "etichette": {"scenario": scenario, "variante": variante, "quota": quota,
                                          "livello_domanda": livello, "fattore_domanda": round(fattore, 4),
                                          "replica": replica, "seme": seme},
                            "sovrascritture": _sovrascritture(base, ritocchi, {
                                "popolazione": {"quota_furbetti": quota}, "domanda": {"fattore": fattore},
                                "simulazione": {"seme": seme}})})
    print(f"{len(compiti)} simulazioni da eseguire", flush=True)
    righe = _in_parallelo(compiti, processi, "simulazioni")
    return _salva(cartella, "risultati", righe, esperimento, {"capacita": capacita})


def esegui_singolo(scenario: str, base: dict, cartella, repliche: int = 20, seme_base: int = 1,
                   processi: int | None = None) -> pd.DataFrame:
    """Furbetto singolo: stesso veicolo, stessa simulazione, una volta ligio e una volta furbetto."""
    compiti = []
    for replica in range(repliche):
        for singolo in (False, True):
            compiti.append({
                "scenario": scenario,
                "etichette": {"scenario": scenario, "replica": replica, "seme": seme_base + replica,
                              "furbetto_singolo": singolo},
                "sovrascritture": _sovrascritture(base, {
                    "popolazione": {"quota_furbetti": 0.0, "furbetto_singolo": singolo},
                    "simulazione": {"seme": seme_base + replica}})})
    righe = _in_parallelo(compiti, processi, "simulazioni")
    tabella = _salva(Path(cartella), "singolo", righe, {"scenario": scenario, "sovrascritture": base}, {})
    return tabella


def riassunto_singolo(tabella: pd.DataFrame) -> dict:
    """Vantaggio individuale medio (H1) con intervallo di confidenza, dal confronto appaiato."""
    perno = tabella.pivot(index="replica", columns="furbetto_singolo", values="tempo_veicolo_marcato").dropna()
    differenza = perno[False] - perno[True]
    from .report import media_e_ic
    media, ic = media_e_ic(differenza.to_numpy())
    return {"coppie": len(differenza), "tempo_da_ligio": float(perno[False].mean()),
            "tempo_da_furbetto": float(perno[True].mean()), "vantaggio_s": media, "ic95": ic}


def esegui_imitazione(scenario: str, base: dict, cartella, processi: int | None = None) -> pd.DataFrame:
    """Imitazione a turni: dopo ogni turno (un «giorno») una parte dei conducenti adotta il
    profilo che in quel turno ha impiegato meno tempo, in proporzione al vantaggio osservato."""
    cfg = config.carica(scenario, base)
    opzioni = cfg["imitazione"]["a_turni"]
    quota = float(opzioni["quota_iniziale"])
    seme_base = int(cfg["simulazione"]["seme"])
    righe = []
    for turno in range(int(opzioni["turni"])):
        compiti = []
        for r in range(int(opzioni["repliche_per_turno"])):
            seme = seme_base + 1000 * (turno + 1) + r
            compiti.append({
                "scenario": scenario,
                "etichette": {"scenario": scenario, "turno": turno, "quota": quota, "replica": r, "seme": seme},
                "sovrascritture": _sovrascritture(base, {
                    "popolazione": {"quota_furbetti": quota},
                    "simulazione": {"seme": seme}})})
        esiti = _in_parallelo(compiti, processi)
        righe.extend(esiti)
        ligi = np.nanmean([e["tempo_ligi"] for e in esiti]) if quota < 1 else np.nan
        furbetti = np.nanmean([e["tempo_furbetti"] for e in esiti]) if quota > 0 else np.nan
        print(f"  turno {turno + 1}: quota {quota:.1%}, tempo ligi {ligi:.0f} s, furbetti {furbetti:.0f} s", flush=True)
        if np.isfinite(ligi) and np.isfinite(furbetti):
            vantaggio = (ligi - furbetti) / ligi                # > 0: conviene fare il furbo
            # Cambia profilo una quota dei conducenti «perdenti» proporzionale al vantaggio.
            perdenti = (1.0 - quota) if vantaggio > 0 else quota
            quota = float(np.clip(quota + opzioni["velocita"] * (vantaggio / 0.10) * perdenti, 0.0, 1.0))
    return _salva(Path(cartella), "imitazione", righe, {"scenario": scenario, "sovrascritture": base}, {})


def riassunto_imitazione(tabella: pd.DataFrame) -> dict:
    """Quota di equilibrio (media dell'ultimo quinto dei turni) e confronto col turno iniziale."""
    per_turno = tabella.groupby("turno")[["quota", "throughput", "tempo_medio"]].mean()
    coda = per_turno.tail(max(1, len(per_turno) // 5))
    return {"quota_iniziale": float(per_turno["quota"].iloc[0]),
            "quota_equilibrio": float(coda["quota"].mean()),
            "throughput_iniziale": float(per_turno["throughput"].iloc[0]),
            "throughput_equilibrio": float(coda["throughput"].mean()),
            "tempo_iniziale": float(per_turno["tempo_medio"].iloc[0]),
            "tempo_equilibrio": float(coda["tempo_medio"].mean())}
