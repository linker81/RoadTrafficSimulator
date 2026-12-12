"""Nodi: incroci, rotonde, confluenze.

Due meccanismi, entrambi basati sulle zone di conflitto della rete:

* **Via libera** (accettazione del varco). Chi deve dare precedenza si ferma
  alla linea e imbocca il nodo solo se il prossimo veicolo con precedenza
  arriva al punto di conflitto dopo più del suo varco critico, e se nessun
  veicolo già impegnato nel nodo passerà di lì nello stesso momento.
* **Reazione a chi è nel nodo**. Chiunque (anche con precedenza) stia per
  arrivare a un punto di conflitto dopo un altro veicolo, troppo a ridosso,
  lo tratta come un ostacolo e frena. È così che il costo di un ingresso
  forzato ricade su chi aveva la precedenza.

Qui si usano cicli Python espliciti: i veicoli coinvolti sono pochi e la
leggibilità conta più della velocità.
"""

from __future__ import annotations

import numpy as np

from .models import tempo_di_percorrenza, varco_accettato
from .network import STOP
from .safety import PRECEDENZA

ORIZZONTE = 120.0     # m: fin dove si guarda a monte di un punto di conflitto
MEZZA_ZONA = 2.0      # m: semi-ampiezza della zona di conflitto usata per i tempi
MEZZA_SAGOMA = 0.9    # m: semi-larghezza di un veicolo che attraversa (per gli urti)
DISTANZA_ARRESTO = 4.5  # m prima del punto di conflitto a cui ci si ferma per lasciar passare
DISTANZA_CONFLUENZA = 8.0  # m prima di una confluenza (curve convergenti fino a 12 m)
MARGINE = 1.0         # s di margine tra due passaggi
ACCELERAZIONE_ALTRUI = 1.5   # m/s²: accelerazione attribuita a chi sta ripartendo
ATTESA_STALLO = 3.0   # s di fermo del «primo» dopo i quali si passa all'ordine d'ingresso nel nodo
QUOTA_RESIDUA = 0.4   # parte del varco critico che deve restare dopo il proprio arrivo al conflitto
REALE, ANNUNCIO = 0, 2


class GestoreNodi:
    def __init__(self, sim):
        self.sim = sim
        R = sim.rete
        cond = sim.cfg["conducente"]
        self.riduzione = float(cond["riduzione_varco_attesa"])
        self.varco_min_rel = float(cond["varco_minimo_relativo"])
        n = len(R.conflitti)
        self.occupante = [[-1, -1] for _ in range(n)]
        self.t_lascia = [[-1e9, -1e9] for _ in range(n)]
        self.chi_lascia = [[-1, -1] for _ in range(n)]
        self.torti_contati: set[tuple[int, int]] = set()
        self.ordine: dict[int, tuple] = {}      # per conflitto: (coppia, chi passa prima, da quando è fermo, stallo)
        self.per_corsia: dict[int, list[tuple[int, float]]] = {}

    def aggiorna(self) -> None:
        sim = self.sim
        V = sim.veicoli
        V.muro_nodo[:] = np.inf
        V.prof_causa_nodo[:] = -1
        fisici = sim.o_genere[:-1] != ANNUNCIO
        veicoli = sim.o_veh[:-1][fisici]
        corsie = sim.o_corsia[:-1][fisici]
        pos_s = sim.o_s[:-1][fisici]
        tagli = np.flatnonzero(np.diff(corsie)) + 1
        inizi = np.concatenate([[0], tagli])
        self.per_corsia = {
            int(c): list(zip(gv.tolist(), gs.tolist()))
            for c, gv, gs in zip(corsie[inizi], np.split(veicoli, tagli), np.split(pos_s, tagli))
        }
        # Chi è fermo alla linea senza via libera: non sta arrivando da nessuna parte.
        self.in_attesa = sim.rete.ctrl[V.classe, V.corsia, V.dest] & (V.permesso != sim.succ)
        if sim.n_passo % sim.ogni_decisione == 0:
            self._varchi()
        self._conflitti()

    # ------------------------------------------------------------------ via libera

    def _varchi(self) -> None:
        sim = self.sim
        V, R = sim.veicoli, sim.rete
        c, k, d = V.classe, V.corsia, V.dest
        chiuso = self.in_attesa & ~V.incid
        dist = sim.dist_usc
        # Allo stop il ligio decide solo da fermo sulla linea; negli altri casi si decide
        # avvicinandosi (il furbetto tratta lo stop come un «dare precedenza»).
        da_fermo = (R.regola_conn[c, k, d] == STOP) & V.ferma_stop
        pronto = np.where(da_fermo, (V.v < 0.5) & (dist < V.s_min + 2.5), dist < np.maximum(15.0, 3.0 * V.v))
        primo_alla_linea = sim.varco >= dist
        for i in np.flatnonzero(chiuso & pronto & primo_alla_linea).tolist():
            if V.viola[i] == 0:
                V.viola[i] = 2 if V.p_viol[i] > 0 and sim.rng_eventi.random() < V.p_viol[i] else 1
            if self._via_libera(i):
                V.permesso[i] = sim.succ[i]
                if V.viola[i] == 2:
                    V.infrazioni[i] |= PRECEDENZA

    def _via_libera(self, i: int) -> bool:
        sim = self.sim
        V, R = sim.veicoli, sim.rete
        raccordo = int(sim.succ[i])
        d_linea, v, a, lung = float(sim.dist_usc[i]), float(V.v[i]), float(V.a_max[i]), float(V.lung[i])
        v_nodo = min(V.fatt_vel[i] * R.limite[raccordo], V.v_max[i])
        varco = float(V.varco_rot[i] if R.raccordo_rotonda[raccordo] else V.varco[i])
        # Aggressività crescente con l'attesa: il varco critico si riduce (vale per tutti).
        varco *= max(self.varco_min_rel, 1.0 - self.riduzione * V.attesa[i] / 10.0)
        ignora_precedenza = V.viola[i] == 2
        reazione = float(V.ritardo[i]) * sim.dt      # prima di muoversi passa il tempo di reazione

        for pos_mia, altra, pos_altra, cedo, _ in R.conflitti_di[raccordo]:
            d_mia = d_linea + pos_mia
            t_arrivo = reazione + tempo_di_percorrenza(d_mia - MEZZA_ZONA, v, a, v_nodo)
            t_libero = reazione + tempo_di_percorrenza(d_mia + lung + MEZZA_ZONA, v, a, v_nodo)
            for j, dj, impegnato in self._in_arrivo(altra, pos_altra):
                if j == i:
                    continue
                vj = float(V.v[j])
                if V.incid[j]:
                    if dj < MEZZA_ZONA + 1.0:
                        return False            # veicolo incidentato sul punto di conflitto
                    continue
                if impegnato:                   # è già nel nodo: non ci si deve incrociare
                    # Arriva al più presto alla velocità che ha ora; libera il punto al più tardi
                    # alla velocità (più bassa) con cui percorrerà la curva.
                    t_arr_j = (dj - MEZZA_ZONA) / max(vj, 1.0)
                    t_lib_j = (dj + V.lung[j] + MEZZA_ZONA) / max(min(vj, float(R.limite[altra])), 1.0)
                    if not (t_libero + MARGINE < t_arr_j or t_lib_j + MARGINE < t_arrivo):
                        return False
                if cedo and not ignora_precedenza:
                    if self.in_attesa[j] and not impegnato:
                        continue                # fermo alla propria linea d'arresto, in attesa del via libera
                    # Tempo che gli serve per arrivare al conflitto: chi è lento o fermo ma ha
                    # strada libera (una coda che riparte) si suppone che acceleri.
                    t_suo = tempo_di_percorrenza(dj, vj, ACCELERAZIONE_ALTRUI, float(R.limite[V.corsia[j]]))
                    # Il varco si misura da quando arriverò io al punto di conflitto: deve
                    # restare almeno una parte del varco critico tra il mio arrivo e il suo.
                    if not varco_accettato(t_suo, max(varco, t_arrivo + QUOTA_RESIDUA * varco)):
                        return False
        return True

    def _in_arrivo(self, corsia: int, pos: float):
        """Veicoli che stanno per passare dal punto ``pos`` della corsia: (indice, distanza, impegnato).

        Si guarda sulla corsia stessa e sulle corsie che vi confluiscono. Di chi non
        mette la freccia non si sa dove andrà: lo si considera comunque in arrivo."""
        sim = self.sim
        V, R = sim.veicoli, sim.rete
        giro = float(R.giro[corsia])
        nel_nodo = bool(R.in_nodo[corsia])
        trovati = []
        for j, sj in self.per_corsia.get(corsia, ()):
            dj = pos - sj
            if giro:
                dj %= giro
                if dj > giro - V.lung[j] - MEZZA_ZONA:
                    dj -= giro                  # appena passato: la coda è ancora sul punto
            if dj < -(V.lung[j] + MEZZA_ZONA) or dj > ORIZZONTE:
                continue
            if V.corsia[j] == corsia and sim.dist_usc[j] < dj - 0.1 and V.freccia[j]:
                continue                        # lascia la corsia prima, e lo segnala
            trovati.append((j, dj, nel_nodo or dj < 6.0))
        for monte, partenza, arrivo in R.predecessori[corsia]:
            if monte == corsia:
                continue
            tratto = (pos - arrivo) % giro if giro else pos - arrivo
            if tratto < 0:
                continue
            fila_ferma = False
            for j, sj in reversed(self.per_corsia.get(monte, ())):      # dal primo della fila all'indietro
                if sj > partenza or V.incid[j] or V.corsia[j] != monte:
                    continue
                # Chi è in coda dietro a un veicolo fermo alla linea non sta arrivando.
                if self.in_attesa[j] and V.permesso[j] != corsia:
                    fila_ferma = True
                elif fila_ferma and V.v[j] < 1.0:
                    continue
                else:
                    fila_ferma = False
                dj = partenza - sj + tratto
                if dj > ORIZZONTE:
                    continue
                diretto_qui = sim.succ[j] == corsia
                if not diretto_qui and V.freccia[j]:
                    continue
                trovati.append((j, dj, bool(R.in_nodo[monte]) or V.permesso[j] == corsia))
        return trovati

    # ------------------------------------------------------------------ dentro il nodo

    def _prossimo(self, corsia: int, pos: float):
        """Il veicolo più vicino a passare dal punto: (indice, distanza, sulla corsia stessa)."""
        sim = self.sim
        V, R = sim.veicoli, sim.rete
        giro = float(R.giro[corsia])
        migliore = None
        for j, sj in reversed(self.per_corsia.get(corsia, ())):
            dj = pos - sj
            if giro:
                dj %= giro
                if dj > giro - V.lung[j] - MEZZA_SAGOMA:
                    dj -= giro
                if dj > 60.0:
                    continue
            if dj < -(V.lung[j] + MEZZA_SAGOMA):
                continue                        # già passato
            if V.corsia[j] == corsia and sim.dist_usc[j] < dj - 0.1:
                continue                        # lascia la corsia prima del punto
            if V.incid[j] and dj > MEZZA_ZONA:
                continue                        # incidentato lontano dal punto: non arriverà
            if migliore is None or dj < migliore[1]:
                migliore = (j, dj, True)
            if not giro:
                break
        if migliore is not None or not R.in_nodo[corsia]:
            return migliore
        for monte, partenza, arrivo in R.predecessori[corsia]:
            for j, sj in reversed(self.per_corsia.get(monte, ())):
                if sj > partenza or V.corsia[j] != monte:
                    continue
                if sim.succ[j] != corsia:
                    break                       # il primo della fila va altrove: dietro di lui nessuno è in arrivo
                c = V.classe[j]
                if V.incid[j] or (R.ctrl[c, monte, V.dest[j]] and V.permesso[j] != corsia):
                    break                       # fermo alla linea: non è in arrivo
                dj = partenza - sj + pos - arrivo
                if migliore is None or dj < migliore[1]:
                    migliore = (j, dj, False)
                break
        return migliore

    def _conflitti(self) -> None:
        sim = self.sim
        V, R, t = sim.veicoli, sim.rete, sim.t
        for k, cf in enumerate(R.conflitti):
            lati = (self._prossimo(cf.corsia_a, cf.pos_a), self._prossimo(cf.corsia_b, cf.pos_b))
            occupa = [x is not None and x[2] and x[1] < MEZZA_SAGOMA for x in lati]

            # PET: tempo tra l'uscita di un veicolo dal punto e l'arrivo di uno dell'altra corsia.
            for lato in (0, 1):
                ora = int(V.id[lati[lato][0]]) if occupa[lato] else -1
                if ora != self.occupante[k][lato]:
                    if self.occupante[k][lato] != -1:
                        self.t_lascia[k][lato] = t
                        self.chi_lascia[k][lato] = self.occupante[k][lato]
                    if ora != -1 and t - self.t_lascia[k][1 - lato] < sim.sicurezza.soglia_pet \
                            and self.chi_lascia[k][1 - lato] != ora and t >= sim.riscaldamento:
                        sim.misure.pet += 1
                    self.occupante[k][lato] = ora

            if lati[0] is None or lati[1] is None:
                continue
            (ja, da, a_nel_nodo), (jb, db, b_nel_nodo) = lati
            if occupa[0] and occupa[1]:
                if cf.tipo == "incrocio":
                    sim.sicurezza.registra(ja, jb, "urto in zona di conflitto")
                continue
            if min(da, db) > 60.0:
                continue
            # Chi arriva dopo, se arriva troppo a ridosso, vede l'altro come un ostacolo.
            ta = max(da - MEZZA_ZONA, 0.0) / max(V.v[ja], 1.0)
            tb = max(db - MEZZA_ZONA, 0.0) / max(V.v[jb], 1.0)
            # Chi passa per primo. Lo si decide quando i due si «incontrano» (chi arriverebbe
            # prima) e poi non si cambia idea a ogni passo, altrimenti i due avanzano a scatti
            # alternati fino a toccarsi. Due eccezioni: chi ha già il muso oltre il punto passa
            # comunque; e se il «primo» resta fermo a lungo (attese in cerchio) vale un ordine
            # unico per tutti i conflitti, che non può creare cerchi: chi è entrato prima nel nodo.
            coppia = (int(V.id[ja]), int(V.id[jb]))
            memoria = self.ordine.get(k)
            if memoria is not None and memoria[0] == coppia:
                _, a_primo, fermo_da, stallo = memoria
            else:
                a_primo, fermo_da, stallo = (ta < tb if ta != tb else cf.vince != 2), t, False
            if not stallo:
                if V.v[ja if a_primo else jb] > 0.3:
                    fermo_da = t
                elif t - fermo_da > ATTESA_STALLO:
                    stallo = True
            if stallo:
                a_primo = (not a_nel_nodo, V.t_nodo[ja], coppia[0]) < (not b_nel_nodo, V.t_nodo[jb], coppia[1])
            self.ordine[k] = (coppia, a_primo, fermo_da, stallo)
            sul_punto = (a_nel_nodo and da <= 0.0, b_nel_nodo and db <= 0.0)
            if sul_punto[0] != sul_punto[1]:
                a_primo = sul_punto[0]
            primo, d_primo, secondo, d_secondo, t_secondo = (ja, da, jb, db, tb) if a_primo else (jb, db, ja, da, ta)
            d_arr = DISTANZA_CONFLUENZA if cf.tipo == "confluenza" else DISTANZA_ARRESTO
            t_arrivo_sec = max(d_secondo - d_arr, 0.0) / max(V.v[secondo], 1.0)
            t_libero = (d_primo + V.lung[primo] + MEZZA_ZONA) / max(V.v[primo], 1.0)
            if t_arrivo_sec < t_libero + MARGINE and t_arrivo_sec < 6.0:
                muro = max(d_secondo - d_arr, 0.05)
                if muro < V.muro_nodo[secondo]:
                    V.muro_nodo[secondo] = muro
                    V.prof_causa_nodo[secondo] = V.profilo[primo]
                # Torto subito: chi aveva la precedenza è costretto a frenare forte.
                aveva_precedenza = cf.vince == (2 if a_primo else 1)
                if aveva_precedenza and V.v[secondo] ** 2 / (2.0 * muro) > 2.0:
                    coppia = (int(V.id[secondo]), int(V.id[primo]))
                    if coppia not in self.torti_contati:
                        self.torti_contati.add(coppia)
                        sim.subisce_torto(np.array([secondo]))
