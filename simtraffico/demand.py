"""Generazione dei veicoli agli ingressi.

Gli arrivi di ogni ingresso sono un processo di Poisson; tipo di veicolo,
destinazione ed estrazioni individuali del conducente sono generati tutti
all'inizio, da un flusso di numeri casuali dedicato. Così, a parità di seme,
gli arrivi sono identici per ogni quota di furbetti: cambia solo chi, tra gli
stessi veicoli, guida in modo scorretto (quelli con ``u_profilo`` sotto la quota).

Un veicolo entra quando c'è spazio in corsia; altrimenti aspetta in una coda
«verticale» fuori scenario. Chi resta lì è la domanda non servita.
"""

from __future__ import annotations

import numpy as np

from .drivers import estrai_z, parametri_conducente


class Domanda:
    def __init__(self, cfg: dict, rete, nomi_tipi: list[str], rng: np.random.Generator):
        self.cfg, self.rete = cfg, rete
        sim, pop = cfg["simulazione"], cfg["popolazione"]
        durata = float(sim["durata"])
        quote_tipi = np.array([pop["composizione"].get(nome, 0.0) for nome in nomi_tipi], dtype=float)
        quote_tipi /= quote_tipi.sum()
        self.quota_tipo = np.array([pop["quota_per_tipo"].get(nome, pop["quota_furbetti"])
                                    for nome in nomi_tipi], dtype=float)
        self.arrivi = []                    # per ingresso: vettori paralleli dei veicoli previsti
        for ingresso in rete.ingressi:
            tasso = ingresso.flusso * float(cfg["domanda"]["fattore"]) / 3600.0
            n_max = int(tasso * durata * 1.5 + 50)
            tempi = np.cumsum(rng.exponential(1.0 / max(tasso, 1e-9), n_max))
            n = int(np.searchsorted(tempi, durata))
            dest = np.array(list(ingresso.destinazioni))
            prob = np.array(list(ingresso.destinazioni.values()))
            # Le estrazioni avvengono sempre su n_max elementi: i numeri usati non
            # dipendono da quanti veicoli stanno nella durata simulata.
            tipo = rng.choice(len(nomi_tipi), n_max, p=quote_tipi)
            destinazione = dest[rng.choice(len(dest), n_max, p=prob / prob.sum())]
            u_profilo, z = rng.random(n_max), estrai_z(rng, n_max)
            self.arrivi.append({"t": tempi[:n], "tipo": tipo[:n], "dest": destinazione[:n],
                                "u": u_profilo[:n], "z": z[:n]})
        self.prossimo = [0] * len(rete.ingressi)
        self.generati_al_riscaldamento = sum(
            int(np.searchsorted(a["t"], sim["riscaldamento"])) for a in self.arrivi)
        self.marcato = self._scegli_marcato(float(sim["riscaldamento"]), int(pop["veicolo_marcato"]))
        self.singolo = bool(pop["furbetto_singolo"])

    def _scegli_marcato(self, riscaldamento: float, ennesimo: int):
        """(ingresso, indice) dell'n-esimo veicolo generato dopo il riscaldamento."""
        candidati = sorted((t, i, k) for i, a in enumerate(self.arrivi)
                           for k, t in enumerate(a["t"]) if t >= riscaldamento)
        return candidati[ennesimo][1:] if len(candidati) > ennesimo else None

    def in_attesa(self, t: float) -> int:
        """Veicoli già «arrivati» ma non ancora entrati nello scenario."""
        return sum(int(np.searchsorted(a["t"], t, side="right")) - p
                   for a, p in zip(self.arrivi, self.prossimo))

    def inserisci(self, sim) -> None:
        """Passo 1 del ciclo: fa entrare i veicoli arrivati, se c'è spazio."""
        V, rete, t = sim.veicoli, self.rete, sim.t
        for i, (ingresso, arrivi) in enumerate(zip(rete.ingressi, self.arrivi)):
            occupate = set()                # al più un inserimento per corsia a ogni passo
            while self.prossimo[i] < len(arrivi["t"]) and arrivi["t"][self.prossimo[i]] <= t:
                k = self.prossimo[i]
                tipo, dest, z = int(arrivi["tipo"][k]), int(arrivi["dest"][k]), arrivi["z"][k]
                marcato = self.marcato == (i, k)
                furbetto = marcato if self.singolo else arrivi["u"][k] < self.quota_tipo[tipo]
                valori = parametri_conducente(self.cfg, bool(furbetto), z, rete.richieste)
                lung = sim.tipi["lung"][tipo]
                scelta = self._scegli_corsia(V, ingresso, valori["classe"], dest, lung, occupate)
                if scelta is None:
                    break                   # ingresso bloccato: si riprova al prossimo passo
                corsia, spazio, v_davanti = scelta
                # Si entra alla velocità di chi precede (o a quella desiderata), e solo se lo
                # spazio basta per tenerla con il proprio distacco: niente ingressi «a spinta».
                v0 = min(valori["fatt_vel"] * rete.limite[corsia], sim.tipi["v_max"][tipo])
                velocita = min(v0, v_davanti)
                if spazio < 1.05 * (valori["s_min"] + velocita * valori["T"]):
                    break
                occupate.add(corsia)
                V.aggiungi(z, id=i * 1_000_000 + k, tipo=tipo, lung=lung,
                           v_max=sim.tipi["v_max"][tipo], a_max=sim.tipi["a_max"][tipo],
                           b_conf=sim.tipi["b_conf"][tipo], b_emerg=sim.tipi["b_emerg"][tipo],
                           profilo_iniziale=valori["profilo"], corsia=corsia,
                           s=rete.s0[corsia] + lung, v=velocita, dest=dest, ingresso=i,
                           t_arrivo=arrivi["t"][k], t_inserito=t, marcato=marcato, **valori)
                self.prossimo[i] += 1

    def _scegli_corsia(self, V, ingresso, classe: int, dest: int, lung: float, occupate: set):
        """Tra le corsie d'ingresso che richiedono meno cambi corsia, quella con più spazio."""
        rete = self.rete
        costi = [rete.costo[classe, c, dest] for c in ingresso.corsie]
        migliore = None
        for corsia, costo in zip(ingresso.corsie, costi):
            if costo > min(costi) or corsia in occupate:
                continue
            in_corsia = (V.corsia == corsia) | ((V.lc_fase == 2) & (V.corsia_vecchia == corsia))
            if in_corsia.any():
                ultimo = np.flatnonzero(in_corsia)[np.argmin(V.s[in_corsia] - V.lung[in_corsia])]
                spazio, v_davanti = V.s[ultimo] - V.lung[ultimo] - (rete.s0[corsia] + lung), V.v[ultimo]
            else:
                spazio, v_davanti = np.inf, np.inf
            if spazio > 1.0 and (migliore is None or spazio > migliore[1]):
                migliore = (corsia, spazio, v_davanti)
        return migliore
