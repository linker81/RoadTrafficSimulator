"""Bridge asincrono in-browser (Pyodide) compatibile 1:1 con l'API JSON di ``simtraffico.gui``.

Gira interamente dentro un Web Worker (senza server né multiprocessing):
- Avvio leggero: richiede solo ``numpy`` e ``pyyaml`` (Simulazione singola, Animazione 2D,
  esportazione HTML/CSV/JSON e Misura capacità sono subito pronti).
- Caricamento pigro: ``pandas`` e ``matplotlib`` vengono caricati su richiesta solo al primo
  utilizzo di Esperimenti batch, Furbetto singolo, Imitazione a turni o rigenerazione rapporti.
- Cede periodicamente il controllo con ``await asyncio.sleep(0)`` così il progresso si aggiorna
  in tempo reale e il pulsante Ferma/Annulla interrompe subito il calcolo.
"""

from __future__ import annotations

import asyncio
import csv
import datetime
import io
import json
import math
import re
import time
import urllib.parse
import uuid
from pathlib import Path

import numpy as np
import yaml

from simtraffico import __version__, config, viz
from simtraffico.drivers import COMPORTAMENTI
from simtraffico.engine import Simulazione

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


def _traccia_csv_senza_pandas(sim: Simulazione) -> str:
    """Genera la stessa traccia CSV di ``viz.scrivi_traccia`` senza richiedere pandas."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["t", "id", "tipo", "profilo", "corsia", "s", "v", "a", "x", "y", "incidentato"])
    nomi_corsie = [c.nome for c in sim.rete.corsie]
    nomi_tipi = list(sim.nomi_tipi)
    for f in sim.fotogrammi:
        t_val = round(float(f["t"]), 2)
        ids = f["id"].tolist()
        tipi = f["tipo"].tolist()
        prof = f["profilo"].tolist()
        cor = f["corsia"].tolist()
        s_v = np.round(f["s"], 2).tolist()
        v_v = np.round(f["v"], 2).tolist()
        a_v = np.round(f["a"], 2).tolist()
        x_v = np.round(f["x"], 2).tolist()
        y_v = np.round(f["y"], 2).tolist()
        inc = f["incid"].tolist()
        for idx in range(len(ids)):
            w.writerow([
                t_val, ids[idx], nomi_tipi[tipi[idx]],
                "furbetto" if prof[idx] == 1 else "ligio",
                nomi_corsie[cor[idx]], s_v[idx], v_v[idx], a_v[idx], x_v[idx], y_v[idx], bool(inc[idx]),
            ])
    return buf.getvalue()


class BridgeWeb:
    """Implementa in memoria (dentro Pyodide) gli stessi endpoint REST di ``simtraffico.gui``."""

    def __init__(self, radice_risultati: Path | str = "/tmp/simtraffico_risultati", carica_extra=None) -> None:
        self.radice_risultati = Path(radice_risultati)
        self.radice_risultati.mkdir(parents=True, exist_ok=True)
        self._carica_extra = carica_extra
        self._extra_pronti = False
        self._lavori: dict[str, dict] = {}
        self._simulazioni: dict[str, Simulazione] = {}
        self._ordine_sim: list[str] = []
        self._tasks: dict[str, asyncio.Task] = {}

    async def _assicura_extra(self, jid: str | None = None) -> None:
        if self._extra_pronti:
            return
        if self._carica_extra is not None:
            if jid:
                self._aggiorna(jid, 0.02, "Caricamento pandas e matplotlib nel browser (solo la prima volta)...",
                               "Caricamento pacchetti scientifici nel browser...")
            await self._carica_extra()
        self._extra_pronti = True

    # ------------------------------------------------------------------ utilità archivio

    def _nome_cartella_sicuro(self, nome: str, predefinito: str) -> Path:
        pulito = re.sub(r"[^a-zA-Z0-9_\-]", "_", (nome or "").strip()).strip("_") or predefinito
        return self.radice_risultati / pulito

    def _scopri_scenari(self) -> list[dict]:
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
                "nome": dati.get("nome", sid),
                "descrizione": dati.get("descrizione", ""),
                "ufficiale": sid in config.SCENARI,
                "regolazione": dati.get("regolazione"),
                "varianti": sorted((dati.get("varianti") or {}).keys()),
                "limite_kmh": dati.get("limite_kmh", 50),
                "flusso_base": sum(float(i["flusso"]) for i in dati.get("ingressi", [])),
            })
        return elenco

    def _scopri_esperimenti_preset(self) -> list[dict]:
        cartella = config.CARTELLA / "esperimenti"
        if not cartella.exists():
            return []
        out = []
        for p in sorted(cartella.glob("*.yaml")):
            dati = config.leggi(p)
            out.append({"id": p.stem, "file": p.name, "config": _pulisci_json(dati)})
        return out

    def _scopri_archivi(self) -> list[dict]:
        trovati = []
        if not self.radice_risultati.exists():
            return trovati
        for cartella in sorted(self.radice_risultati.iterdir()):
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
                "id": f"sessione:{cartella.name}",
                "origine": "sessione browser",
                "nome": cartella.name,
                "percorso": str(cartella),
                "tipo": tipo,
                "data": meta.get("data", ""),
                "versione": meta.get("versione_codice", ""),
                "ha_rapporto": (cartella / "rapporto.html").exists(),
                "file": file_scaricabili,
            })
        return trovati

    def _risolvi_archivio(self, archivio_id: str) -> Path | None:
        if ":" not in archivio_id:
            return None
        _, nome = archivio_id.split(":", 1)
        if not nome or "/" in nome or "\\" in nome or ".." in nome:
            return None
        cartella = (self.radice_risultati / nome).resolve()
        try:
            cartella.relative_to(self.radice_risultati.resolve())
        except ValueError:
            return None
        return cartella if cartella.is_dir() else None

    # ------------------------------------------------------------------ gestione lavori

    def _aggiorna(self, jid: str, progresso: float | None = None, messaggio: str | None = None,
                  riga_log: str | None = None) -> None:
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

    def _registra_simulazione(self, jid: str, sim: Simulazione) -> None:
        self._simulazioni[jid] = sim
        self._ordine_sim.append(jid)
        while len(self._ordine_sim) > 4:
            vecchio = self._ordine_sim.pop(0)
            self._simulazioni.pop(vecchio, None)

    def _avvia_lavoro(self, tipo: str, coro_fn, payload: dict) -> str:
        jid = uuid.uuid4().hex[:10]
        rec = {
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
            "annulla": False,
        }
        self._lavori[jid] = rec

        async def _runner():
            try:
                esito = await coro_fn(jid, payload)
                if rec["annulla"]:
                    rec["stato"] = "annullato"
                    rec["messaggio"] = "Annullato dall'utente"
                else:
                    rec["stato"] = "completato"
                    rec["progresso"] = 1.0
                    rec["messaggio"] = "Completato"
                    rec["esito"] = _pulisci_json(esito)
            except Exception as exc:
                rec["stato"] = "errore"
                rec["errore"] = str(exc)
                rec["messaggio"] = f"Errore: {exc}"
            finally:
                rec["fine"] = time.time()
                self._tasks.pop(jid, None)

        self._tasks[jid] = asyncio.create_task(_runner())
        return jid

    def _stato_lavoro(self, jid: str) -> dict | None:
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

    # ------------------------------------------------------------------ esecuzione asincrona cooperativa

    async def _esegui_sim_async(self, sim: Simulazione, jid: str, su_progresso=None) -> dict:
        rec = self._lavori[jid]
        n_passi = max(1, int(round(sim.durata / sim.dt)))
        cedi_ogni = max(25, min(100, n_passi // 40))
        for k in range(1, n_passi + 1):
            if rec["annulla"]:
                return {}
            sim.passo()
            if k % cedi_ogni == 0 or k == n_passi:
                if su_progresso:
                    su_progresso(k / n_passi, sim)
                await asyncio.sleep(0)
        return sim.misure.risultati()

    async def _lavoro_singola(self, jid: str, payload: dict) -> dict:
        scenario = payload["scenario"]
        sovrascritture = payload.get("sovrascritture") or {}
        registra_anim = bool(payload.get("registra_animazione", True))
        finestra_raw = payload.get("finestra")
        finestra = tuple(float(x) for x in finestra_raw) if finestra_raw else None

        cfg = config.carica(scenario, sovrascritture)
        sim = Simulazione(cfg, traccia=registra_anim, finestra=finestra)
        self._aggiorna(jid, 0.01, f"Simulazione {cfg['scenario']['nome']} in corso...",
                       f"Avvio «{scenario}» (quota {cfg['popolazione']['quota_furbetti']:.0%}, durata {sim.durata:.0f} s)")
        inizio = time.perf_counter()
        risultati = await self._esegui_sim_async(
            sim, jid,
            lambda p, s: self._aggiorna(jid, p * 0.98, f"t = {s.t:.0f} / {s.durata:.0f} s ({s.veicoli.n} veicoli presenti)"),
        )
        if self._lavori[jid]["annulla"]:
            return {}
        durata_calc = round(time.perf_counter() - inizio, 2)
        self._registra_simulazione(jid, sim)
        self._aggiorna(jid, 1.0, "Completato",
                       f"Completata in {durata_calc} s ({risultati['veicoli_usciti']} usciti, {risultati['incidenti']} incidenti)")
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

    async def _lavoro_capacita(self, jid: str, payload: dict) -> dict:
        scenario = payload["scenario"]
        sovrascritture = payload.get("sovrascritture") or {}
        opzioni = payload.get("opzioni") or {}
        opz = {"fattore": 3.0, "durata": 1500, "riscaldamento": 300, "repliche": 2, **opzioni}
        dur_cap = float(opz["durata"])
        risc_cap = float(opz["riscaldamento"])
        if risc_cap >= dur_cap:
            risc_cap = round(dur_cap * 0.25, 1)
        repliche = int(opz["repliche"])
        self._aggiorna(jid, 0.02, f"Misura capacità per {scenario}...", f"Avvio misura capacità ({scenario})")

        tp_list = []
        for r in range(repliche):
            if self._lavori[jid]["annulla"]:
                return {}
            cfg = config.carica(scenario, config.fondi(sovrascritture, {
                "popolazione": {"quota_furbetti": 0.0, "furbetto_singolo": False},
                "domanda": {"fattore": float(opz["fattore"])},
                "simulazione": {"durata": dur_cap, "riscaldamento": risc_cap, "seme": 9000 + r},
            }))
            sim = Simulazione(cfg)
            res = await self._esegui_sim_async(
                sim, jid,
                lambda p, s, idx=r: self._aggiorna(jid, (idx + p) / repliche, f"Capacità replica {idx + 1}/{repliche} (t={s.t:.0f} s)"),
            )
            if self._lavori[jid]["annulla"]:
                return {}
            tp_list.append(res["throughput"])

        capacita = float(np.mean(tp_list))
        cfg = config.carica(scenario, sovrascritture)
        flusso_base = sum(float(i["flusso"]) for i in cfg["scenario"]["ingressi"])
        self._aggiorna(jid, 1.0, "Completato", f"{scenario}: capacità {capacita:.0f} veic/h (base {flusso_base:.0f})")
        return {"scenario": scenario, "nome": cfg["scenario"]["nome"], "capacita": round(capacita, 1),
                "flusso_base": round(flusso_base, 1), "repliche": repliche}

    async def _esegui_compiti_async(self, compiti: list[dict], jid: str, prog_da: float, prog_a: float,
                                    prefisso: str) -> list[dict]:
        righe = []
        tot = max(1, len(compiti))
        for idx, compito in enumerate(compiti):
            if self._lavori[jid]["annulla"]:
                return []
            cfg = config.carica(compito["scenario"], compito["sovrascritture"])
            sim = Simulazione(cfg)
            res = await self._esegui_sim_async(
                sim, jid,
                lambda p, s, i=idx: self._aggiorna(
                    jid, prog_da + (prog_a - prog_da) * (i + p) / tot,
                    f"{prefisso}: {i + 1}/{tot} (t={s.t:.0f}/{s.durata:.0f} s)",
                ),
            )
            if self._lavori[jid]["annulla"]:
                return []
            riga = dict(compito["etichette"])
            riga.update(res)
            riga["_incidenti"] = sim.sicurezza.incidenti
            righe.append(riga)
        return righe

    async def _lavoro_esperimento(self, jid: str, payload: dict) -> dict:
        await self._assicura_extra(jid)
        from simtraffico import experiments, report

        esperimento = payload["esperimento"]
        cartella = self._nome_cartella_sicuro(payload.get("uscita") or esperimento.get("nome", "esperimento"), "esperimento")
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
        for sc in scenari:
            for ritocchi in varianti.values():
                config.carica(sc, config.fondi(base, ritocchi or {}))

        capacita, compiti = {}, []
        opz_cap = {"fattore": 3.0, "durata": 1500, "riscaldamento": 300, "repliche": 2,
                   **(esperimento.get("capacita") or {})}
        cap_dur = float(opz_cap["durata"])
        cap_risc = min(float(opz_cap["riscaldamento"]), max(0.0, cap_dur - 10.0))
        for idx_s, scenario in enumerate(scenari):
            if self._lavori[jid]["annulla"]:
                return {}
            self._aggiorna(jid, 0.05 + 0.15 * idx_s / len(scenari),
                           f"Misuro capacità con soli ligi: {scenario}...", f"Misura capacità scenario «{scenario}»")
            cap_compiti = [{
                "scenario": scenario, "etichette": {},
                "sovrascritture": config.fondi(base, {
                    "popolazione": {"quota_furbetti": 0.0, "furbetto_singolo": False},
                    "domanda": {"fattore": float(opz_cap["fattore"])},
                    "simulazione": {"durata": cap_dur, "riscaldamento": cap_risc, "seme": 9000 + r},
                }),
            } for r in range(int(opz_cap["repliche"]))]
            cap_esiti = await self._esegui_compiti_async(
                cap_compiti, jid,
                0.05 + 0.15 * idx_s / len(scenari),
                0.05 + 0.15 * (idx_s + 1) / len(scenari),
                f"Capacità {scenario}",
            )
            if self._lavori[jid]["annulla"]:
                return {}
            cap_val = float(np.mean([r["throughput"] for r in cap_esiti]))
            flusso_base = sum(float(i["flusso"]) for i in config.carica(scenario, base)["scenario"]["ingressi"])
            capacita[scenario] = {"capacita": cap_val, "flusso_base": flusso_base}
            self._aggiorna(jid, None, None, f"  {scenario}: capacità {cap_val:.0f} veic/h (base {flusso_base:.0f})")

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

        self._aggiorna(jid, 0.2, f"Esecuzione griglia: 0/{len(compiti)}...",
                       f"Avvio griglia di {len(compiti)} simulazioni in {cartella.name}")
        righe = await self._esegui_compiti_async(compiti, jid, 0.2, 0.92, "Simulazioni")
        if self._lavori[jid]["annulla"]:
            return {}

        self._aggiorna(jid, 0.94, "Generazione grafici e rapporto HTML...", "Generazione grafici e rapporto")
        await asyncio.sleep(0)
        experiments._salva(cartella, "risultati", righe, esperimento, {"capacita": capacita})
        report.scrivi_rapporto(cartella)
        archivio_id = f"sessione:{cartella.name}"
        self._aggiorna(jid, 1.0, "Completato", f"Esperimento salvato in sessione ({cartella.name})")
        return {"cartella": str(cartella), "archivio_id": archivio_id, "nome": cartella.name,
                "n_simulazioni": len(righe), "capacita": capacita}

    async def _lavoro_singolo(self, jid: str, payload: dict) -> dict:
        await self._assicura_extra(jid)
        import pandas as pd
        from simtraffico import experiments

        scenario = payload["scenario"]
        base = payload.get("sovrascritture") or {}
        repliche = int(payload.get("repliche", 8))
        seme_base = int(payload.get("seme_base", 1))
        cartella = self._nome_cartella_sicuro(payload.get("uscita") or f"singolo_{scenario}", f"singolo_{scenario}")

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

        self._aggiorna(jid, 0.05, f"Furbetto singolo ({scenario}): 0/{len(compiti)}...",
                       f"Avvio {repliche} coppie appaiate su {scenario}")
        righe = await self._esegui_compiti_async(compiti, jid, 0.05, 0.95, "Coppie appaiate")
        if self._lavori[jid]["annulla"]:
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
        return {"cartella": str(cartella), "archivio_id": f"sessione:{cartella.name}", "nome": cartella.name,
                "riassunto": riassunto, "coppie": coppie}

    async def _lavoro_imitazione(self, jid: str, payload: dict) -> dict:
        await self._assicura_extra(jid)
        from simtraffico import experiments, report

        scenario = payload["scenario"]
        base = payload.get("sovrascritture") or {}
        cartella = self._nome_cartella_sicuro(payload.get("uscita") or f"imitazione_{scenario}", f"imitazione_{scenario}")
        cfg = config.carica(scenario, base)["imitazione"]["a_turni"]
        turni = int(cfg["turni"])
        repliche = int(cfg["repliche_per_turno"])
        quota = float(cfg["quota_iniziale"])
        velocita = float(cfg["velocita"])
        righe = []

        self._aggiorna(jid, 0.04, f"Imitazione a turni ({scenario}): 0/{turni}...",
                       f"Avvio imitazione ({turni} turni × {repliche} repliche su {scenario})")
        for turno in range(turni):
            if self._lavori[jid]["annulla"]:
                return {}
            compiti = [{
                "scenario": scenario,
                "etichette": {"scenario": scenario, "turno": turno, "quota": round(quota, 4),
                              "replica": r, "seme": 1000 * turno + r + 1},
                "sovrascritture": config.fondi(base, {
                    "popolazione": {"quota_furbetti": quota},
                    "simulazione": {"seme": 1000 * turno + r + 1},
                }),
            } for r in range(repliche)]
            del_turno = await self._esegui_compiti_async(
                compiti, jid,
                0.04 + 0.88 * turno / turni,
                0.04 + 0.88 * (turno + 1) / turni,
                f"Turno {turno + 1}/{turni} (quota {quota:.0%})",
            )
            if self._lavori[jid]["annulla"]:
                return {}
            righe.extend(del_turno)
            t_ligi = [r["tempo_ligi"] for r in del_turno if np.isfinite(r["tempo_ligi"])]
            t_furbi = [r["tempo_furbetti"] for r in del_turno if np.isfinite(r["tempo_furbetti"])]
            if t_ligi and t_furbi:
                ml, mf = float(np.mean(t_ligi)), float(np.mean(t_furbi))
                quota = float(np.clip(quota + velocita * (ml - mf) / max(ml, 1.0), 0.0, 1.0))
            self._aggiorna(jid, 0.04 + 0.88 * (turno + 1) / turni,
                           f"Turno {turno + 1}/{turni} completato (nuova quota {quota:.0%})",
                           f"Turno {turno + 1}/{turni}: quota → {quota:.1%}")

        self._aggiorna(jid, 0.94, "Generazione rapporto imitazione...", "Generazione grafici e rapporto")
        await asyncio.sleep(0)
        tabella = experiments._salva(cartella, "imitazione", righe, {"scenario": scenario, "sovrascritture": base}, {})
        report.scrivi_rapporto(cartella)
        riassunto = experiments.riassunto_imitazione(tabella)
        media = tabella.groupby("turno", as_index=False).mean(numeric_only=True)
        serie = [
            {"turno": int(row["turno"]), "quota": float(row["quota"]),
             "tempo_ligi": float(row["tempo_ligi"]) if np.isfinite(row["tempo_ligi"]) else None,
             "tempo_furbetti": float(row["tempo_furbetti"]) if np.isfinite(row["tempo_furbetti"]) else None,
             "tempo_medio": float(row["tempo_medio"]), "throughput": float(row["throughput"])}
            for _, row in media.iterrows()
        ]
        return {"cartella": str(cartella), "archivio_id": f"sessione:{cartella.name}", "nome": cartella.name,
                "riassunto": riassunto, "turni": serie}

    # ------------------------------------------------------------------ router API + file

    async def richiesta_api(self, url: str, metodo: str = "GET", corpo: dict | None = None) -> dict:
        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)
        metodo = (metodo or "GET").upper()

        if metodo == "GET":
            if path == "/api/stato":
                return _pulisci_json({
                    "versione": __version__,
                    "cpu": 1,
                    "scenari": self._scopri_scenari(),
                    "profili": config.leggi(config.CARTELLA / "profili.yaml"),
                    "veicoli": config.leggi(config.CARTELLA / "veicoli.yaml"),
                    "comportamenti": [{"id": c, "etichetta": ETICHETTE_COMPORTAMENTI.get(c, c)} for c in COMPORTAMENTI],
                    "esperimenti_preset": self._scopri_esperimenti_preset(),
                    "predefiniti": config.leggi(config.CARTELLA / "predefiniti.yaml"),
                    "archivi": self._scopri_archivi(),
                    "animazioni": [],
                })
            m = re.fullmatch(r"/api/lavori/([a-f0-9]+)", path)
            if m:
                st = self._stato_lavoro(m.group(1))
                if st is None:
                    raise KeyError("Lavoro non trovato")
                return _pulisci_json(st)
            m = re.fullmatch(r"/api/lavori/([a-f0-9]+)/animazione\.json", path)
            if m:
                sim = self._simulazioni.get(m.group(1))
                if sim is None or not sim.fotogrammi:
                    raise KeyError("Animazione non disponibile")
                return _pulisci_json(viz.dati_animazione(sim))
            if path == "/api/archivio/dati":
                aid = (qs.get("id") or [""])[0]
                cartella = self._risolvi_archivio(aid)
                if cartella is None:
                    raise KeyError("Archivio non trovato")
                await self._assicura_extra()
                import pandas as pd
                from simtraffico import experiments
                if (cartella / "singolo.csv").exists():
                    df = pd.read_csv(cartella / "singolo.csv")
                    perno = df.pivot(index="replica", columns="furbetto_singolo", values="tempo_veicolo_marcato").reset_index()
                    coppie = [
                        {"replica": int(row["replica"]),
                         "ligio": float(row[False]) if (False in perno.columns and pd.notna(row[False])) else None,
                         "furbetto": float(row[True]) if (True in perno.columns and pd.notna(row[True])) else None,
                         "vantaggio": (float(row[False] - row[True])
                                       if (False in perno.columns and True in perno.columns and pd.notna(row[False]) and pd.notna(row[True]))
                                       else None)}
                        for _, row in perno.iterrows()
                    ]
                    return _pulisci_json({"tipo": "singolo", "riassunto": experiments.riassunto_singolo(df), "coppie": coppie})
                if (cartella / "imitazione.csv").exists():
                    df = pd.read_csv(cartella / "imitazione.csv")
                    return _pulisci_json({"tipo": "imitazione", "riassunto": experiments.riassunto_imitazione(df)})
                return _pulisci_json({"tipo": "risultati", "ha_rapporto": (cartella / "rapporto.html").exists()})
            raise KeyError(f"Endpoint non trovato: {path}")

        if metodo == "POST":
            payload = corpo or {}
            if path == "/api/esegui":
                jid = self._avvia_lavoro("singola", self._lavoro_singola, payload)
                return {"job_id": jid}
            if path == "/api/capacita":
                jid = self._avvia_lavoro("capacita", self._lavoro_capacita, payload)
                return {"job_id": jid}
            if path == "/api/esperimento":
                jid = self._avvia_lavoro("esperimento", self._lavoro_esperimento, payload)
                return {"job_id": jid}
            if path == "/api/singolo":
                jid = self._avvia_lavoro("singolo", self._lavoro_singolo, payload)
                return {"job_id": jid}
            if path == "/api/imitazione":
                jid = self._avvia_lavoro("imitazione", self._lavoro_imitazione, payload)
                return {"job_id": jid}
            m = re.fullmatch(r"/api/lavori/([a-f0-9]+)/annulla", path)
            if m:
                rec = self._lavori.get(m.group(1))
                ok = bool(rec and rec["stato"] == "in_corso")
                if ok:
                    rec["annulla"] = True
                    rec["messaggio"] = "Annullamento in corso..."
                return {"annullato": ok}
            if path == "/api/archivio/rigenera":
                cartella = self._risolvi_archivio(payload.get("id", ""))
                if cartella is None:
                    raise KeyError("Archivio non trovato")
                await self._assicura_extra()
                from simtraffico import report
                report.scrivi_rapporto(cartella)
                return {"ok": True}
            raise KeyError(f"Endpoint non trovato: {path}")

        raise ValueError(f"Metodo non supportato: {metodo}")

    async def richiesta_file(self, url: str) -> dict:
        parsed = urllib.parse.urlparse(url)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        m = re.fullmatch(r"/api/lavori/([a-f0-9]+)/animazione\.html", path)
        if m:
            sim = self._simulazioni.get(m.group(1))
            if sim is None or not sim.fotogrammi:
                raise KeyError("Animazione non disponibile")
            dati = json.dumps(viz.dati_animazione(sim), separators=(",", ":"), ensure_ascii=False)
            pagina = viz.MODELLO.read_text(encoding="utf-8").replace("/*DATI*/null", dati.replace("</", "<\\/"))
            return {"contenuto": pagina, "mime": "text/html; charset=utf-8", "nome": f"animazione_{m.group(1)}.html"}

        m = re.fullmatch(r"/api/lavori/([a-f0-9]+)/traccia\.csv", path)
        if m:
            sim = self._simulazioni.get(m.group(1))
            if sim is None or not sim.fotogrammi:
                raise KeyError("Traccia non disponibile")
            return {"contenuto": _traccia_csv_senza_pandas(sim), "mime": "text/csv; charset=utf-8",
                    "nome": f"traccia_{m.group(1)}.csv"}

        if path == "/api/archivio/rapporto":
            cartella = self._risolvi_archivio((qs.get("id") or [""])[0])
            if cartella is None or not (cartella / "rapporto.html").exists():
                raise KeyError("Rapporto non trovato")
            return {"contenuto": (cartella / "rapporto.html").read_text(encoding="utf-8"),
                    "mime": "text/html; charset=utf-8", "nome": "rapporto.html"}

        if path == "/api/archivio/file":
            cartella = self._risolvi_archivio((qs.get("id") or [""])[0])
            nome = (qs.get("nome") or [""])[0]
            if cartella is None or not nome or "/" in nome or "\\" in nome or ".." in nome:
                raise KeyError("File non trovato")
            p = cartella / nome
            if not p.is_file():
                raise KeyError("File non trovato")
            mime = {".csv": "text/csv; charset=utf-8", ".json": "application/json; charset=utf-8",
                    ".yaml": "text/yaml; charset=utf-8", ".html": "text/html; charset=utf-8"}.get(p.suffix, "text/plain; charset=utf-8")
            return {"contenuto": p.read_text(encoding="utf-8"), "mime": mime, "nome": nome}

        raise KeyError(f"File non trovato: {path}")
