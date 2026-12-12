"""Metriche (sezione 8): efficienza del sistema, confronto tra profili, sicurezza.

Tutte le metriche escludono il periodo di riscaldamento. I tempi di percorrenza
si contano dall'istante di arrivo all'ingresso (attesa fuori scenario compresa)
per i veicoli arrivati dopo il riscaldamento e usciti prima della fine.
Il ritardo è rispetto al tempo che lo stesso percorso richiede al limite di
velocità (o alla velocità massima del veicolo, se più bassa).
"""

from __future__ import annotations

import numpy as np

SPAZIO_IN_CODA = 2.0      # m tra veicoli fermi, per stimare la lunghezza di una coda


class Misure:
    def __init__(self, sim):
        self.sim = sim
        self.viaggi: list[tuple] = []
        self.rimossi = self.cambi_corsia = self.torti = self.conversioni = 0
        self.ttc = self.pet = self.frenate = 0
        self.frenate_provocate = [0, 0]             # da ligi, da furbetti
        self.rallentamenti, self.tempo_lento = 0, 0.0
        self.somma_v = self.somma_v2 = 0.0
        self.n_v = 0
        self.code: list[float] = []
        self.in_attesa_inizio = None
        self.ogni_campione = max(1, round(1.0 / sim.dt))

    def campiona(self) -> None:
        sim = self.sim
        V, R = sim.veicoli, sim.rete
        lento = (V.v < 0.3 * R.limite[V.corsia]) & ~V.incid
        nuovi = lento & ~V.lento
        V.lento = lento
        if sim.t < sim.riscaldamento:
            return
        if self.in_attesa_inizio is None:
            self.in_attesa_inizio = sim.domanda.in_attesa(sim.t)
        self.rallentamenti += int(nuovi.sum())
        self.tempo_lento += float(lento.sum()) * sim.dt
        if sim.n_passo % self.ogni_campione == 0:
            v = V.v[~V.incid]
            self.somma_v += float(v.sum())
            self.somma_v2 += float((v * v).sum())
            self.n_v += len(v)
            fermi = lento | V.incid
            per_corsia = np.bincount(V.corsia[fermi].astype(np.intp, copy=False),
                                     weights=V.lung[fermi] + SPAZIO_IN_CODA)
            self.code.append(float(per_corsia.max()) if len(per_corsia) else 0.0)

    def registra_uscite(self, indici: np.ndarray) -> None:
        V, t = self.sim.veicoli, self.sim.t
        for i in indici:
            self.viaggi.append((int(V.id[i]), int(V.tipo[i]), int(V.profilo_iniziale[i]), int(V.profilo[i]),
                                float(V.t_arrivo[i]), t, float(V.t_libero[i]), bool(V.marcato[i]),
                                bool(V.mancata[i])))

    # ------------------------------------------------------------------ risultati

    def risultati(self) -> dict:
        sim = self.sim
        ore = (sim.durata - sim.riscaldamento) / 3600.0
        viaggi = np.array(self.viaggi, dtype=float).reshape(-1, 9)
        profilo, t_arrivo, t_uscita, t_libero = viaggi[:, 2], viaggi[:, 4], viaggi[:, 5], viaggi[:, 6]
        usciti_dopo = t_uscita >= sim.riscaldamento
        validi = t_arrivo >= sim.riscaldamento
        tempo = t_uscita - t_arrivo
        n = int(usciti_dopo.sum())
        per_mille = 1000.0 / max(n, 1)

        def media(maschera, valori=tempo):
            return float(valori[maschera].mean()) if maschera.any() else float("nan")

        tempo_ligi, tempo_furbetti = media(validi & (profilo == 0)), media(validi & (profilo == 1))
        incidenti = [x for x in sim.sicurezza.incidenti if x["t"] >= sim.riscaldamento]
        n_furbetti = int((usciti_dopo & (profilo == 1)).sum())
        n_ligi = n - n_furbetti
        marcato = viaggi[:, 7] == 1
        in_attesa_fine = sim.domanda.in_attesa(sim.t)
        varianza_v = self.somma_v2 / max(self.n_v, 1) - (self.somma_v / max(self.n_v, 1)) ** 2

        def conta(tipo):
            return sum(1 for x in incidenti if x["tipo"] == tipo)

        return {
            # --- sistema
            "throughput": n / ore,
            "tempo_medio": media(validi),
            "ritardo_medio": media(validi, tempo - t_libero),
            "velocita_media_kmh": self.somma_v / max(self.n_v, 1) * 3.6,
            "velocita_dev_std_kmh": float(np.sqrt(max(varianza_v, 0.0))) * 3.6,
            "rallentamenti": self.rallentamenti,
            "rallentamenti_durata_media": self.tempo_lento / max(self.rallentamenti, 1),
            "coda_media_m": float(np.mean(self.code)) if self.code else 0.0,
            "coda_max_m": float(np.max(self.code)) if self.code else 0.0,
            "domanda_non_servita": max(0, in_attesa_fine - (self.in_attesa_inizio or 0)) / ore,
            # --- profili
            "tempo_ligi": tempo_ligi,
            "tempo_furbetti": tempo_furbetti,
            "vantaggio_furbetto_s": tempo_ligi - tempo_furbetti,
            "vantaggio_furbetto_pct": 100.0 * (tempo_ligi - tempo_furbetti) / tempo_ligi,
            "frenate_imposte_per_furbetto": self.frenate_provocate[1] / max(n_furbetti, 1),
            "frenate_imposte_per_ligio": self.frenate_provocate[0] / max(n_ligi, 1),
            # --- sicurezza
            "incidenti": len(incidenti),
            "incidenti_per_1000": len(incidenti) * per_mille,
            "tamponamenti": conta("tamponamento"),
            "urti_laterali": conta("urto laterale in cambio corsia"),
            "urti_in_conflitto": conta("urto in zona di conflitto"),
            "incidenti_con_furbetto": sum(1 for x in incidenti if "furbetto" in x["profili"]),
            "incidenti_solo_ligi": sum(1 for x in incidenti if "furbetto" not in x["profili"]),
            "ttc_per_1000": self.ttc * per_mille,
            "pet_per_1000": self.pet * per_mille,
            "quasi_incidenti_per_1000": (self.ttc + self.pet) * per_mille,
            "frenate_brusche_per_1000": self.frenate * per_mille,
            # --- popolazione e imitazione
            "veicoli_usciti": n,
            "quota_furbetti_effettiva": n_furbetti / max(n, 1),
            "quota_furbetti_finale": float((usciti_dopo & (viaggi[:, 3] == 1)).sum()) / max(n, 1),
            "torti_subiti": self.torti,
            "conversioni": self.conversioni,
            "cambi_corsia": self.cambi_corsia,
            "destinazioni_mancate": int(viaggi[:, 8].sum()),
            "tempo_veicolo_marcato": media(marcato),
            # --- conservazione: entrati = usciti + presenti + rimossi per incidente
            "entrati": sum(sim.domanda.prossimo),
            "usciti_totali": len(viaggi),
            "presenti": sim.veicoli.n,
            "rimossi_per_incidente": self.rimossi,
        }
