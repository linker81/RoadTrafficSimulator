"""Interfaccia grafica web locale unificata per ``simtraffico``.

Avvio:
    python -m simtraffico gui
    python -m simtraffico gui --porta 8765 --senza-browser

Usa solo la libreria standard Python (``http.server`` + ``threading``) per non
introdurre dipendenze aggiuntive e mantiene il motore completamente separato
dalla grafica (RNF-05).
"""

from __future__ import annotations

import datetime
import io
import json
import math
import multiprocessing
import os
import re
import tempfile
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from . import __version__, config, experiments, report, viz
from .drivers import COMPORTAMENTI
from .engine import Simulazione

PAGINA_HTML = Path(__file__).with_name("gui_app.html")
RADICE_PROGETTO = Path(__file__).resolve().parent.parent

ETICHETTE_COMPORTAMENTI = {
    "distanza": "Distanza di sicurezza ridotta",
    "velocita": "Eccesso di velocità",
    "sorpasso": "Sorpasso a destra e zigzag",
    "cambio_corsia": "Cambio corsia egoista e forzato",
    "immissione": "Immissione forzata e corsia d'emergenza",
    "salto_coda": "Salto della coda e taglio all'ultimo",
    "stop_precedenza": "Stop ignorato e mancata precedenza",
    "semaforo": "Passaggio col giallo e rosso",
    "rotonda": "Ingresso forzato e taglio in rotonda",
    "freccia": "Cambio corsia senza freccia",
}


def _pulisci_json(obj):
    """Converte tipi NumPy e sostituisce NaN/Inf con None per JSON valido."""
    t = type(obj)
    if t is int or t is str or t is bool or obj is None:
        return obj
    if t is float:
        return obj if math.isfinite(obj) else None
    if t is dict:
        return {str(k): _pulisci_json(v) for k, v in obj.items()}
    if t is list or t is tuple:
        return [_pulisci_json(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [_pulisci_json(v) for v in obj.tolist()]
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.floating):
        v = float(obj)
        return v if math.isfinite(v) else None
    if isinstance(obj, dict):
        return {str(k): _pulisci_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_pulisci_json(v) for v in obj]
    return obj


def _json_bytes(dati) -> bytes:
    return json.dumps(_pulisci_json(dati), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _nome_cartella_sicuro(nome: str, predefinito: str) -> Path:
    pulito = re.sub(r"[^a-zA-Z0-9_\-]", "_", (nome or "").strip()).strip("_") or predefinito
    return RADICE_PROGETTO / "risultati" / pulito


def _scopri_scenari() -> list[dict]:
    cartella = config.CARTELLA / "scenari"
    ordinati = list(config.SCENARI)
    extra = sorted(p.stem for p in cartella.glob("*.yaml") if p.stem not in ordinati)
    elenco = []
    for sid in ordinati + extra:
        percorso = cartella / f"{sid}.yaml"
        if not percorso.exists():
            continue
        dati = config.leggi(percorso)
        elenco.append({
            "id": sid,
            "ufficiale": sid in config.SCENARI,
            "nome": dati.get("nome", sid),
            "descrizione": (dati.get("descrizione") or "").strip(),
            "limite_kmh": dati.get("limite_kmh", 50),
            "regolazione": dati.get("regolazione"),
            "varianti": sorted((dati.get("varianti") or {}).keys()),
            "semaforo": dati.get("semaforo"),
            "flusso_base": sum(float(i.get("flusso", 0)) for i in dati.get("ingressi", [])),
            "ingressi": [
                {"nome": i.get("nome", ""), "flusso": float(i.get("flusso", 0))}
                for i in dati.get("ingressi", [])
            ],
        })
    return elenco


def _scopri_preset_esperimenti() -> list[dict]:
    cartella = config.CARTELLA / "esperimenti"
    elenco = []
    if cartella.exists():
        for p in sorted(cartella.glob("*.yaml")):
            dati = config.leggi(p)
            elenco.append({"id": p.stem, "file": p.name, "config": dati})
    return elenco


def _radici_risultati() -> list[tuple[str, Path]]:
    radici = [("locale", RADICE_PROGETTO / "risultati")]
    sims = RADICE_PROGETTO.parent / "sims" / "simulatore-furbetti" / "risultati"
    if sims.exists():
        radici.append(("archivio sims", sims))
    return radici


def _radici_animazioni() -> list[tuple[str, Path]]:
    radici = [("locale", RADICE_PROGETTO / "uscite")]
    sims = RADICE_PROGETTO.parent / "sims" / "simulatore-furbetti" / "uscite"
    if sims.exists():
        radici.append(("archivio sims", sims))
    return radici


def _scopri_archivi() -> list[dict]:
    trovati = []
    for origine, base in _radici_risultati():
        if not base.exists():
            continue
        for cartella in sorted(base.iterdir()):
            if not cartella.is_dir():
                continue
            tipo = None
            for candidato in ("risultati", "imitazione", "singolo"):
                csv_p = cartella / f"{candidato}.csv"
                if csv_p.exists() and csv_p.stat().st_size > 10:
                    tipo = candidato
                    break
            if tipo is None:
                continue
            meta = {}
            if (cartella / "metadati.json").exists():
                try:
                    meta = json.loads((cartella / "metadati.json").read_text(encoding="utf-8"))
                except Exception:
                    meta = {}
            file_scaricabili = sorted(
                p.name for p in cartella.iterdir()
                if p.is_file() and p.suffix in (".csv", ".yaml", ".json", ".html")
            )
            trovati.append({
                "id": f"{origine}:{cartella.name}",
                "origine": origine,
                "nome": cartella.name,
                "percorso": str(cartella),
                "tipo": tipo,
                "data": meta.get("data", ""),
                "versione": meta.get("versione_codice", ""),
                "ha_rapporto": (cartella / "rapporto.html").exists(),
                "file": file_scaricabili,
            })
    return trovati


def _scopri_animazioni() -> list[dict]:
    trovate = []
    for origine, base in _radici_animazioni():
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.html")):
            rel = p.relative_to(base).as_posix()
            trovate.append({
                "id": f"{origine}:{rel}",
                "origine": origine,
                "nome": rel,
                "percorso": str(p),
                "dimensione_kb": round(p.stat().st_size / 1024.0, 1),
            })
    return trovate


class GestoreLavori:
    """Esegue simulazioni ed esperimenti in thread separati con progresso e annullamento."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lavori: dict[str, dict] = {}
        self._simulazioni: dict[str, Simulazione] = {}
        self._ordine_sim: list[str] = []

    def avvia(self, tipo: str, funzione, *args) -> str:
        jid = uuid.uuid4().hex[:10]
        record = {
            "id": jid,
            "tipo": tipo,
            "stato": "in_corso",
            "progresso": 0.0,
            "messaggio": "Avvio...",
            "log": [],
            "inizio": time.time(),
            "fine": None,
            "esito": None,
            "errore": None,
            "annulla": threading.Event(),
        }
        with self._lock:
            self._lavori[jid] = record

        def _esegui():
            try:
                esito = funzione(jid, record["annulla"], *args)
                with self._lock:
                    if record["annulla"].is_set():
                        record["stato"] = "annullato"
                        record["messaggio"] = "Annullato dall'utente"
                    else:
                        record["stato"] = "completato"
                        record["progresso"] = 1.0
                        record["messaggio"] = "Completato"
                        record["esito"] = _pulisci_json(esito)
                    record["fine"] = time.time()
            except Exception as exc:
                with self._lock:
                    record["stato"] = "errore"
                    record["errore"] = str(exc)
                    record["messaggio"] = f"Errore: {exc}"
                    record["fine"] = time.time()

        threading.Thread(target=_esegui, daemon=True).start()
        return jid

    def aggiorna(self, jid: str, progresso: float | None = None, messaggio: str | None = None,
                 riga_log: str | None = None) -> None:
        with self._lock:
            rec = self._lavori.get(jid)
            if not rec:
                return
            if progresso is not None:
                rec["progresso"] = max(0.0, min(1.0, float(progresso)))
            if messaggio is not None:
                rec["messaggio"] = messaggio
            if riga_log:
                ora = datetime.datetime.now().strftime("%H:%M:%S")
                rec["log"].append(f"[{ora}] {riga_log}")
                if len(rec["log"]) > 200:
                    rec["log"] = rec["log"][-200:]

    def registra_simulazione(self, jid: str, sim: Simulazione) -> None:
        with self._lock:
            self._simulazioni[jid] = sim
            self._ordine_sim.append(jid)
            while len(self._ordine_sim) > 5:
                vecchio = self._ordine_sim.pop(0)
                self._simulazioni.pop(vecchio, None)

    def simulazione(self, jid: str) -> Simulazione | None:
        with self._lock:
            return self._simulazioni.get(jid)

    def annulla(self, jid: str) -> bool:
        with self._lock:
            rec = self._lavori.get(jid)
            if not rec or rec["stato"] != "in_corso":
                return False
            rec["annulla"].set()
            rec["messaggio"] = "Annullamento in corso..."
            return True

    def stato(self, jid: str) -> dict | None:
        with self._lock:
            rec = self._lavori.get(jid)
            if not rec:
                return None
            fine = rec["fine"] or time.time()
            return {
                "id": rec["id"],
                "tipo": rec["tipo"],
                "stato": rec["stato"],
                "progresso": round(rec["progresso"], 4),
                "messaggio": rec["messaggio"],
                "log": list(rec["log"]),
                "durata_s": round(fine - rec["inizio"], 2),
                "esito": rec["esito"],
                "errore": rec["errore"],
            }


def _esegui_parallelo_con_progresso(compiti: list[dict], processi: int | None, annulla: threading.Event,
                                    su_passo) -> list[dict]:
    """Versione con avanzamento e annullamento dell'esecuzione batch."""
    if not compiti:
        return []
    processi = max(1, int(processi or (os.cpu_count() or 1)))
    risultati = []
    if processi == 1 or len(compiti) == 1:
        for k, compito in enumerate(compiti, 1):
            if annulla.is_set():
                break
            risultati.append(experiments.esegui_una(compito))
            su_passo(k, len(compiti))
        return risultati

    pool = multiprocessing.Pool(processi)
    try:
        for k, riga in enumerate(pool.imap_unordered(experiments.esegui_una, compiti), 1):
            risultati.append(riga)
            su_passo(k, len(compiti))
            if annulla.is_set():
                pool.terminate()
                break
        else:
            pool.close()
    finally:
        pool.join()
    return risultati


def _lavoro_esegui(gestore: GestoreLavori, jid: str, annulla: threading.Event, payload: dict) -> dict:
    scenario = payload["scenario"]
    sovrascritture = payload.get("sovrascritture") or {}
    registra_anim = bool(payload.get("registra_animazione", True))
    finestra_raw = payload.get("finestra")
    finestra = (float(finestra_raw[0]), float(finestra_raw[1])) if finestra_raw else None

    cfg = config.carica(scenario, sovrascritture)
    sim = Simulazione(cfg, traccia=registra_anim, finestra=finestra)
    passi_totali = int(round(sim.durata / sim.dt))
    ogni_agg = max(1, passi_totali // 100)
    gestore.aggiorna(jid, 0.0, f"Simulazione {cfg['scenario']['nome']}...",
                     f"Avviata {scenario} (durata {sim.durata:.0f} s, quota {cfg['popolazione']['quota_furbetti']:.0%})")

    inizio = time.perf_counter()
    for p in range(passi_totali):
        if annulla.is_set():
            return {}
        sim.passo()
        if p % ogni_agg == 0 or p == passi_totali - 1:
            gestore.aggiorna(jid, (p + 1) / passi_totali,
                             f"t = {sim.t:.0f} / {sim.durata:.0f} s ({sim.veicoli.n} veicoli presenti)")

    durata_calc = round(time.perf_counter() - inizio, 2)
    risultati = sim.misure.risultati()
    gestore.registra_simulazione(jid, sim)
    gestore.aggiorna(jid, 1.0, "Completato", f"Completata in {durata_calc} s ({risultati['veicoli_usciti']} usciti, {risultati['incidenti']} incidenti)")
    return {
        "job_id": jid,
        "scenario": scenario,
        "nome_scenario": cfg["scenario"]["nome"],
        "tempo_calcolo_s": durata_calc,
        "risultati": risultati,
        "incidenti": sim.sicurezza.incidenti,
        "ha_traccia": bool(registra_anim and sim.fotogrammi),
        "n_fotogrammi": len(sim.fotogrammi) if sim.fotogrammi else 0,
        "config_usata": {
            "simulazione": cfg["simulazione"],
            "popolazione": cfg["popolazione"],
            "domanda": cfg["domanda"],
            "conducente": cfg["conducente"],
            "incidenti": cfg["incidenti"],
            "imitazione": cfg["imitazione"],
            "regolazione": cfg["scenario"].get("regolazione"),
        },
    }


def _lavoro_capacita(gestore: GestoreLavori, jid: str, annulla: threading.Event, payload: dict) -> dict:
    scenario = payload["scenario"]
    sovrascritture = payload.get("sovrascritture") or {}
    opzioni = payload.get("opzioni") or {}
    processi = payload.get("processi")
    gestore.aggiorna(jid, 0.1, f"Misura capacità per {scenario}...", f"Avvio misura capacità ({scenario})")
    opz = {"fattore": 3.0, "durata": 1500, "riscaldamento": 300, "repliche": 2, **opzioni}
    dur_cap = float(opz["durata"])
    risc_cap = float(opz["riscaldamento"])
    if risc_cap >= dur_cap:
        risc_cap = round(dur_cap * 0.25, 1)
    compiti = [{
        "scenario": scenario,
        "etichette": {},
        "sovrascritture": config.fondi(sovrascritture, {
            "popolazione": {"quota_furbetti": 0.0, "furbetto_singolo": False},
            "domanda": {"fattore": float(opz["fattore"])},
            "simulazione": {"durata": dur_cap, "riscaldamento": risc_cap, "seme": 9000 + r},
        }),
    } for r in range(int(opz["repliche"]))]
    esiti = _esegui_parallelo_con_progresso(
        compiti, processi, annulla,
        lambda k, tot: gestore.aggiorna(jid, k / tot, f"Repliche capacità: {k}/{tot}"),
    )
    if annulla.is_set():
        return {}
    capacita = float(np.mean([r["throughput"] for r in esiti]))
    cfg = config.carica(scenario, sovrascritture)
    flusso_base = sum(float(i["flusso"]) for i in cfg["scenario"]["ingressi"])
    gestore.aggiorna(jid, 1.0, "Completato", f"{scenario}: capacità {capacita:.0f} veic/h (base {flusso_base:.0f})")
    return {"scenario": scenario, "nome": cfg["scenario"]["nome"], "capacita": round(capacita, 1),
            "flusso_base": round(flusso_base, 1), "repliche": int(opz["repliche"])}


def _lavoro_esperimento(gestore: GestoreLavori, jid: str, annulla: threading.Event, payload: dict) -> dict:
    esperimento = payload["esperimento"]
    processi = payload.get("processi")
    cartella = _nome_cartella_sicuro(payload.get("uscita") or esperimento.get("nome", "esperimento"), "esperimento")

    base = esperimento.get("sovrascritture") or {}
    varianti = esperimento.get("varianti") or {"base": {}}
    seme_base = int(esperimento.get("seme_base", 1))
    scenari = list(esperimento.get("scenari") or [])
    quote = [float(q) for q in (esperimento.get("quote") or [])]
    livelli = [float(l) for l in (esperimento.get("livelli_domanda") or [])]
    repliche = int(esperimento.get("repliche") or 0)
    if not scenari:
        raise config.ErroreConfigurazione("Selezionare almeno uno scenario")
    if not quote or any(not (0.0 <= q <= 1.0) for q in quote):
        raise config.ErroreConfigurazione("Inserire almeno una quota di furbetti valida (tra 0 e 1)")
    if not livelli or any(l <= 0.0 for l in livelli):
        raise config.ErroreConfigurazione("Inserire almeno un livello di domanda positivo")
    if repliche < 1:
        raise config.ErroreConfigurazione("Il numero di repliche deve essere almeno 1")
    # Valida subito configurazione e varianti prima di avviare calcoli lunghi
    for sc in scenari:
        for ritocchi in varianti.values():
            config.carica(sc, config.fondi(base, ritocchi or {}))

    capacita = {}
    compiti = []
    opz_cap = {"fattore": 3.0, "durata": 1500, "riscaldamento": 300, "repliche": 2,
               **(esperimento.get("capacita") or {})}
    cap_dur = float(opz_cap["durata"])
    cap_risc = min(float(opz_cap["riscaldamento"]), max(0.0, cap_dur - 10.0))
    for idx_s, scenario in enumerate(scenari):
        if annulla.is_set():
            return {}
        gestore.aggiorna(jid, 0.05 + 0.15 * idx_s / len(scenari),
                         f"Misuro capacità con soli ligi: {scenario}...",
                         f"Misura capacità scenario «{scenario}»")
        cap_compiti = [{
            "scenario": scenario, "etichette": {},
            "sovrascritture": config.fondi(base, {
                "popolazione": {"quota_furbetti": 0.0, "furbetto_singolo": False},
                "domanda": {"fattore": float(opz_cap["fattore"])},
                "simulazione": {"durata": cap_dur, "riscaldamento": cap_risc, "seme": 9000 + r},
            }),
        } for r in range(int(opz_cap["repliche"]))]
        cap_esiti = _esegui_parallelo_con_progresso(cap_compiti, processi, annulla, lambda k, t: None)
        if annulla.is_set():
            return {}
        cap_val = float(np.mean([r["throughput"] for r in cap_esiti]))
        flusso_base = sum(float(i["flusso"]) for i in config.carica(scenario, base)["scenario"]["ingressi"])
        capacita[scenario] = {"capacita": cap_val, "flusso_base": flusso_base}
        gestore.aggiorna(jid, None, None, f"  {scenario}: capacità {cap_val:.0f} veic/h (base {flusso_base:.0f})")

        for variante, ritocchi in varianti.items():
            for livello in livelli:
                fattore = livello * cap_val / flusso_base
                for quota in quote:
                    for replica in range(repliche):
                        seme = seme_base + replica
                        compiti.append({
                            "scenario": scenario,
                            "etichette": {"scenario": scenario, "variante": variante, "quota": float(quota),
                                          "livello_domanda": float(livello), "fattore_domanda": round(fattore, 4),
                                          "replica": replica, "seme": seme},
                            "sovrascritture": config.fondi(
                                config.fondi(base, ritocchi or {}),
                                {"popolazione": {"quota_furbetti": float(quota)},
                                 "domanda": {"fattore": fattore},
                                 "simulazione": {"seme": seme}},
                            ),
                        })

    gestore.aggiorna(jid, 0.2, f"Esecuzione griglia: 0/{len(compiti)} simulazioni...",
                     f"Avvio griglia di {len(compiti)} simulazioni in {cartella.name}")
    righe = _esegui_parallelo_con_progresso(
        compiti, processi, annulla,
        lambda k, tot: gestore.aggiorna(jid, 0.2 + 0.72 * k / tot, f"Simulazioni completate: {k}/{tot}"),
    )
    if annulla.is_set():
        return {}

    gestore.aggiorna(jid, 0.94, "Salvataggio risultati e generazione rapporto HTML...", "Generazione grafici e rapporto")
    experiments._salva(cartella, "risultati", righe, esperimento, {"capacita": capacita})
    report.scrivi_rapporto(cartella)
    archivio_id = f"locale:{cartella.name}"
    gestore.aggiorna(jid, 1.0, "Completato", f"Esperimento salvato in {cartella}")
    return {"cartella": str(cartella), "archivio_id": archivio_id, "nome": cartella.name,
            "n_simulazioni": len(righe), "capacita": capacita}


def _lavoro_singolo(gestore: GestoreLavori, jid: str, annulla: threading.Event, payload: dict) -> dict:
    scenario = payload["scenario"]
    base = payload.get("sovrascritture") or {}
    repliche = int(payload.get("repliche", 10))
    seme_base = int(payload.get("seme_base", 1))
    processi = payload.get("processi")
    cartella = _nome_cartella_sicuro(payload.get("uscita") or f"singolo_{scenario}", f"singolo_{scenario}")

    compiti = []
    for replica in range(repliche):
        for singolo in (False, True):
            compiti.append({
                "scenario": scenario,
                "etichette": {"scenario": scenario, "replica": replica, "seme": seme_base + replica,
                              "furbetto_singolo": singolo},
                "sovrascritture": config.fondi(base, {
                    "popolazione": {"quota_furbetti": 0.0, "furbetto_singolo": singolo},
                    "simulazione": {"seme": seme_base + replica},
                }),
            })

    gestore.aggiorna(jid, 0.05, f"Furbetto singolo ({scenario}): 0/{len(compiti)}...",
                     f"Avvio {repliche} coppie appaiate su {scenario}")
    righe = _esegui_parallelo_con_progresso(
        compiti, processi, annulla,
        lambda k, tot: gestore.aggiorna(jid, k / tot * 0.95, f"Simulazioni: {k}/{tot}"),
    )
    if annulla.is_set():
        return {}

    tabella = experiments._salva(cartella, "singolo", righe, {"scenario": scenario, "sovrascritture": base}, {})
    riassunto = experiments.riassunto_singolo(tabella)
    perno = tabella.pivot(index="replica", columns="furbetto_singolo", values="tempo_veicolo_marcato").reset_index()
    coppie = [
        {"replica": int(row["replica"]),
         "ligio": float(row[False]) if (False in perno.columns and pd.notna(row[False])) else None,
         "furbetto": float(row[True]) if (True in perno.columns and pd.notna(row[True])) else None,
         "vantaggio": (float(row[False] - row[True])
                       if (False in perno.columns and True in perno.columns and pd.notna(row[False]) and pd.notna(row[True]))
                       else None)}
        for _, row in perno.iterrows()
    ]
    gestore.aggiorna(jid, 1.0, "Completato",
                     f"Vantaggio medio: {riassunto['vantaggio_s']:.1f} s (±{riassunto['ic95']:.1f} s)")
    return {"cartella": str(cartella), "archivio_id": f"locale:{cartella.name}",
            "riassunto": riassunto, "coppie": coppie}


def _lavoro_imitazione(gestore: GestoreLavori, jid: str, annulla: threading.Event, payload: dict) -> dict:
    scenario = payload["scenario"]
    base = payload.get("sovrascritture") or {}
    processi = payload.get("processi")
    cartella = _nome_cartella_sicuro(payload.get("uscita") or f"imitazione_{scenario}", f"imitazione_{scenario}")

    cfg = config.carica(scenario, base)
    opzioni = cfg["imitazione"]["a_turni"]
    n_turni = int(opzioni["turni"])
    quota = float(opzioni["quota_iniziale"])
    seme_base = int(cfg["simulazione"]["seme"])
    righe = []
    serie_turni = []

    gestore.aggiorna(jid, 0.02, f"Imitazione a turni ({scenario}): turno 1/{n_turni}...",
                     f"Avvio imitazione su {scenario}: {n_turni} turni, quota iniziale {quota:.0%}")
    for turno in range(n_turni):
        if annulla.is_set():
            return {}
        compiti = []
        for r in range(int(opzioni["repliche_per_turno"])):
            seme = seme_base + 1000 * (turno + 1) + r
            compiti.append({
                "scenario": scenario,
                "etichette": {"scenario": scenario, "turno": turno, "quota": quota, "replica": r, "seme": seme},
                "sovrascritture": config.fondi(base, {
                    "popolazione": {"quota_furbetti": quota},
                    "simulazione": {"seme": seme},
                }),
            })
        esiti = _esegui_parallelo_con_progresso(compiti, processi, annulla, lambda k, t: None)
        if annulla.is_set():
            return {}
        righe.extend(esiti)
        ligi = float(np.nanmean([e["tempo_ligi"] for e in esiti])) if quota < 1 else float("nan")
        furbetti = float(np.nanmean([e["tempo_furbetti"] for e in esiti])) if quota > 0 else float("nan")
        tp = float(np.nanmean([e["throughput"] for e in esiti]))
        tm = float(np.nanmean([e["tempo_medio"] for e in esiti]))
        serie_turni.append({
            "turno": turno + 1, "quota": quota, "tempo_ligi": ligi,
            "tempo_furbetti": furbetti, "tempo_medio": tm, "throughput": tp,
        })
        s_ligi = f"{ligi:.0f} s" if np.isfinite(ligi) else "–"
        s_furb = f"{furbetti:.0f} s" if np.isfinite(furbetti) else "–"
        s_tm = f"{tm:.0f} s" if np.isfinite(tm) else "–"
        gestore.aggiorna(
            jid, 0.92 * (turno + 1) / n_turni,
            f"Turno {turno + 1}/{n_turni} — quota {quota:.1%}, tempo medio {s_tm}",
            f"Turno {turno + 1}: quota {quota:.1%}, ligi {s_ligi}, furbetti {s_furb}, throughput {tp:.0f} veic/h",
        )
        if np.isfinite(ligi) and np.isfinite(furbetti):
            vantaggio = (ligi - furbetti) / ligi
            perdenti = (1.0 - quota) if vantaggio > 0 else quota
            quota = float(np.clip(quota + float(opzioni["velocita"]) * (vantaggio / 0.10) * perdenti, 0.0, 1.0))

    gestore.aggiorna(jid, 0.95, "Salvataggio risultati e generazione rapporto...")
    tabella = experiments._salva(cartella, "imitazione", righe, {"scenario": scenario, "sovrascritture": base}, {})
    report.scrivi_rapporto(cartella)
    riassunto = experiments.riassunto_imitazione(tabella)
    gestore.aggiorna(jid, 1.0, "Completato", f"Quota equilibrio: {riassunto['quota_equilibrio']:.1%}")
    return {"cartella": str(cartella), "archivio_id": f"locale:{cartella.name}",
            "riassunto": riassunto, "turni": serie_turni}


def _dati_archivio(cartella: Path, tipo: str) -> dict:
    meta = {}
    if (cartella / "metadati.json").exists():
        meta = json.loads((cartella / "metadati.json").read_text(encoding="utf-8"))
    out: dict = {"tipo": tipo, "metadati": meta, "ha_rapporto": (cartella / "rapporto.html").exists()}
    if tipo == "singolo" and (cartella / "singolo.csv").exists():
        tab = pd.read_csv(cartella / "singolo.csv")
        out["riassunto"] = experiments.riassunto_singolo(tab)
        perno = tab.pivot(index="replica", columns="furbetto_singolo", values="tempo_veicolo_marcato").reset_index()
        out["coppie"] = [
            {"replica": int(row["replica"]),
             "ligio": float(row[False]) if (False in perno.columns and pd.notna(row[False])) else None,
             "furbetto": float(row[True]) if (True in perno.columns and pd.notna(row[True])) else None,
             "vantaggio": (float(row[False] - row[True])
                           if (False in perno.columns and True in perno.columns and pd.notna(row[False]) and pd.notna(row[True]))
                           else None)}
            for _, row in perno.iterrows()
        ]
    elif tipo == "imitazione" and (cartella / "imitazione.csv").exists():
        tab = pd.read_csv(cartella / "imitazione.csv")
        out["riassunto"] = experiments.riassunto_imitazione(tab)
        per_t = tab.groupby("turno")[["quota", "tempo_medio", "tempo_ligi", "tempo_furbetti", "throughput"]].mean().reset_index()
        out["turni"] = [
            {"turno": int(r["turno"]) + 1, "quota": float(r["quota"]), "tempo_medio": float(r["tempo_medio"]),
             "tempo_ligi": float(r["tempo_ligi"]), "tempo_furbetti": float(r["tempo_furbetti"]),
             "throughput": float(r["throughput"])}
            for _, r in per_t.iterrows()
        ]
    elif tipo == "risultati" and (cartella / "risultati.csv").exists():
        tab = pd.read_csv(cartella / "risultati.csv")
        out["n_righe"] = int(len(tab))
        out["scenari"] = list(dict.fromkeys(tab["scenario"].tolist()))
    return out


def crea_server(host: str = "127.0.0.1", porta: int = 8765) -> ThreadingHTTPServer:
    gestore = GestoreLavori()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return  # evita rumore in console

        def _invia(self, stato: int, corpo: bytes, content_type: str, headers_extra: dict | None = None):
            self.send_response(stato)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (headers_extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(corpo)

        def _invia_json(self, dati, stato: int = HTTPStatus.OK):
            self._invia(stato, _json_bytes(dati), "application/json; charset=utf-8")

        def _leggi_json(self) -> dict:
            lung = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(lung) if lung > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        @staticmethod
        def _trova_archivio(archivio_id: str) -> dict | None:
            for voce in _scopri_archivi():
                if voce["id"] == archivio_id:
                    return voce
            return None

        @staticmethod
        def _trova_animazione(anim_id: str) -> dict | None:
            for voce in _scopri_animazioni():
                if voce["id"] == anim_id:
                    return voce
            return None

        def do_GET(self):
            try:
                self._gestisci_get()
            except Exception as exc:
                self._invia_json({"errore": f"Errore interno: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _gestisci_get(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/" or path == "/index.html":
                self._invia(HTTPStatus.OK, PAGINA_HTML.read_bytes(), "text/html; charset=utf-8")
                return

            if path == "/api/stato":
                self._invia_json({
                    "versione": __version__,
                    "cpu": os.cpu_count() or 1,
                    "scenari": _scopri_scenari(),
                    "predefiniti": config.leggi(config.CARTELLA / "predefiniti.yaml"),
                    "veicoli": config.leggi(config.CARTELLA / "veicoli.yaml"),
                    "profili": config.leggi(config.CARTELLA / "profili.yaml"),
                    "comportamenti": [{"id": c, "etichetta": ETICHETTE_COMPORTAMENTI.get(c, c)} for c in COMPORTAMENTI],
                    "esperimenti_preset": _scopri_preset_esperimenti(),
                    "archivi": _scopri_archivi(),
                    "animazioni": _scopri_animazioni(),
                })
                return

            if path.startswith("/api/lavori/"):
                parti = path.split("/")
                jid = parti[3] if len(parti) > 3 else ""
                if len(parti) == 4:
                    stato = gestore.stato(jid)
                    if stato is None:
                        self._invia_json({"errore": "Lavoro non trovato"}, HTTPStatus.NOT_FOUND)
                    else:
                        self._invia_json(stato)
                    return
                if len(parti) == 5 and parti[4] == "animazione.json":
                    sim = gestore.simulazione(jid)
                    if sim is None or not sim.fotogrammi:
                        self._invia_json({"errore": "Animazione non disponibile"}, HTTPStatus.NOT_FOUND)
                        return
                    dati = viz.dati_animazione(sim)
                    corpo = json.dumps(dati, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")
                    self._invia(HTTPStatus.OK, corpo, "application/json; charset=utf-8")
                    return
                if len(parti) == 5 and parti[4] in ("animazione.html", "traccia.csv"):
                    sim = gestore.simulazione(jid)
                    if sim is None or not sim.fotogrammi:
                        self._invia_json({"errore": "Traccia non disponibile per questa simulazione"}, HTTPStatus.NOT_FOUND)
                        return
                    with tempfile.TemporaryDirectory() as tmp:
                        tmp_path = Path(tmp) / parti[4]
                        if parti[4] == "animazione.html":
                            viz.scrivi_animazione(sim, tmp_path)
                            ctype = "text/html; charset=utf-8"
                        else:
                            viz.scrivi_traccia(sim, tmp_path)
                            ctype = "text/csv; charset=utf-8"
                        nome_dl = f"{sim.cfg['scenario']['id']}_{parti[4]}"
                        self._invia(HTTPStatus.OK, tmp_path.read_bytes(), ctype,
                                    {"Content-Disposition": f'attachment; filename="{nome_dl}"'})
                    return

            if path == "/api/archivio/rapporto":
                aid = (qs.get("id") or [""])[0]
                voce = self._trova_archivio(aid)
                if not voce:
                    self._invia_json({"errore": "Archivio non trovato"}, HTTPStatus.NOT_FOUND)
                    return
                rapporto = Path(voce["percorso"]) / "rapporto.html"
                if not rapporto.exists():
                    self._invia(HTTPStatus.NOT_FOUND, b"Rapporto non presente in questa cartella.",
                                "text/plain; charset=utf-8")
                    return
                self._invia(HTTPStatus.OK, rapporto.read_bytes(), "text/html; charset=utf-8")
                return

            if path == "/api/archivio/dati":
                aid = (qs.get("id") or [""])[0]
                voce = self._trova_archivio(aid)
                if not voce:
                    self._invia_json({"errore": "Archivio non trovato"}, HTTPStatus.NOT_FOUND)
                    return
                self._invia_json(_dati_archivio(Path(voce["percorso"]), voce["tipo"]))
                return

            if path == "/api/archivio/file":
                aid = (qs.get("id") or [""])[0]
                nome = (qs.get("nome") or [""])[0]
                voce = self._trova_archivio(aid)
                if not voce or nome not in voce["file"]:
                    self._invia_json({"errore": "File non trovato"}, HTTPStatus.NOT_FOUND)
                    return
                percorso = Path(voce["percorso"]) / nome
                ctype = {
                    ".csv": "text/csv; charset=utf-8",
                    ".yaml": "text/yaml; charset=utf-8",
                    ".json": "application/json; charset=utf-8",
                    ".html": "text/html; charset=utf-8",
                }.get(percorso.suffix, "application/octet-stream")
                self._invia(HTTPStatus.OK, percorso.read_bytes(), ctype,
                            {"Content-Disposition": f'attachment; filename="{nome}"'})
                return

            if path == "/api/animazione_file":
                aid = (qs.get("id") or [""])[0]
                voce = self._trova_animazione(aid)
                if not voce:
                    self._invia_json({"errore": "Animazione non trovata"}, HTTPStatus.NOT_FOUND)
                    return
                self._invia(HTTPStatus.OK, Path(voce["percorso"]).read_bytes(), "text/html; charset=utf-8")
                return

            self._invia_json({"errore": "Risorsa non trovata"}, HTTPStatus.NOT_FOUND)

        def do_POST(self):
            try:
                self._gestisci_post()
            except Exception as exc:
                self._invia_json({"errore": f"Errore interno: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

        def _gestisci_post(self):
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                payload = self._leggi_json()
            except Exception as exc:
                self._invia_json({"errore": f"JSON non valido: {exc}"}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/esegui":
                jid = gestore.avvia("esegui", lambda i, a, p: _lavoro_esegui(gestore, i, a, p), payload)
                self._invia_json({"job_id": jid}, HTTPStatus.ACCEPTED)
                return

            if path == "/api/esperimento":
                jid = gestore.avvia("esperimento", lambda i, a, p: _lavoro_esperimento(gestore, i, a, p), payload)
                self._invia_json({"job_id": jid}, HTTPStatus.ACCEPTED)
                return

            if path == "/api/singolo":
                jid = gestore.avvia("singolo", lambda i, a, p: _lavoro_singolo(gestore, i, a, p), payload)
                self._invia_json({"job_id": jid}, HTTPStatus.ACCEPTED)
                return

            if path == "/api/imitazione":
                jid = gestore.avvia("imitazione", lambda i, a, p: _lavoro_imitazione(gestore, i, a, p), payload)
                self._invia_json({"job_id": jid}, HTTPStatus.ACCEPTED)
                return

            if path == "/api/capacita":
                jid = gestore.avvia("capacita", lambda i, a, p: _lavoro_capacita(gestore, i, a, p), payload)
                self._invia_json({"job_id": jid}, HTTPStatus.ACCEPTED)
                return

            if path.startswith("/api/lavori/") and path.endswith("/annulla"):
                jid = path.split("/")[3]
                self._invia_json({"annullato": gestore.annulla(jid)})
                return

            if path == "/api/archivio/rigenera":
                aid = payload.get("id", "")
                voce = self._trova_archivio(aid)
                if not voce:
                    self._invia_json({"errore": "Archivio non trovato"}, HTTPStatus.NOT_FOUND)
                    return
                try:
                    percorso = report.scrivi_rapporto(Path(voce["percorso"]))
                    self._invia_json({"ok": True, "rapporto": str(percorso)})
                except Exception as exc:
                    self._invia_json({"errore": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
                return

            self._invia_json({"errore": "Endpoint non trovato"}, HTTPStatus.NOT_FOUND)

    return ThreadingHTTPServer((host, porta), Handler)


def avvia_gui(host: str = "127.0.0.1", porta: int = 8765, apri_browser: bool = True) -> None:
    server = crea_server(host, porta)
    porta_effettiva = server.server_address[1]
    url = f"http://{host}:{porta_effettiva}/"
    print(f"Interfaccia grafica simtraffico attiva su {url}", flush=True)
    print("Premi Ctrl+C per chiudere.", flush=True)
    if apri_browser:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nChiusura server GUI.", flush=True)
    finally:
        server.server_close()
