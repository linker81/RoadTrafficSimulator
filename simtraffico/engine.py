"""Ciclo di simulazione.

A ogni passo di tempo il motore esegue, nell'ordine (sezione 11 dello studio):

1. inserimento dei nuovi veicoli agli ingressi;
2. percezione: ogni conducente trova chi ha davanti e lo «vede» con il proprio errore;
3. decisioni discrete: via libera ai nodi, cambio corsia;
4. calcolo dell'accelerazione, limitata dalla fisica del veicolo;
5. aggiornamento simultaneo di posizioni e velocità di tutti i veicoli;
6. rilevamento di collisioni e quasi-incidenti;
7. aggiornamento delle metriche e rimozione dei veicoli usciti.

Tutto lo stato sta in vettori NumPy (vedi vehicles.py) e ogni passo opera su
tutti i veicoli insieme: nessun veicolo vede lo stato «già aggiornato» di un
altro, quindi il risultato non dipende dall'ordine di elaborazione.

Il tempo di reazione è realizzato ritardando il comando: l'accelerazione
calcolata ora, sulla base di ciò che il conducente vede ora, viene applicata
dopo ``ritardo`` passi. È equivalente ad agire su informazioni vecchie.

Nota pratica: le collisioni del passo 6 vengono rilevate all'inizio del passo
successivo, quando i veicoli sono già ordinati per corsia e posizione.
"""

from __future__ import annotations

import numpy as np

from . import models
from .demand import Domanda
from .drivers import parametri_conducente, passi_memoria
from .metrics import Misure
from .network import GIALLO, ROSSO, USCITA_RETE, Rete
from .nodes import GestoreNodi
from .safety import (A_DESTRA, FORZATO, PRECEDENZA, ROSSO_BIT, SENZA_FRECCIA, Sicurezza)
from .vehicles import Veicoli, tabella_tipi

TEMPO_PERCEZIONE_FRENATA = 0.5   # s: costante di tempo con cui si coglie la frenata altrui
ORIZZONTE_STIMA = 5.0   # s: scala l'errore sulla velocità altrui (errore = err * distanza / 5 s)
BASE = 1.0e6      # chiave di ordinamento = corsia * BASE + progressiva
REALE, OMBRA, ANNUNCIO = 0, 1, 2
# Ogni veicolo occupa la propria corsia (REALE). Durante un cambio corsia occupa
# anche quella che sta lasciando (OMBRA). Chi ha la freccia accesa compare, per chi
# gli cede il passo, anche nella corsia in cui vuole entrare (ANNUNCIO, non fisico).


class Simulazione:
    def __init__(self, cfg: dict, traccia: bool = False, finestra: tuple[float, float] | None = None):
        """``traccia`` salva i fotogrammi per animazione e analisi, eventualmente solo
        nella ``finestra`` di tempo (inizio, fine) indicata."""
        self.cfg = cfg
        sim, cond = cfg["simulazione"], cfg["conducente"]
        self.dt = float(sim["passo"])
        self.durata = float(sim["durata"])
        self.riscaldamento = float(sim["riscaldamento"])
        self.t, self.n_passo = 0.0, 0
        self.rete = Rete(cfg["scenario"])
        self.nomi_tipi, self.tipi = tabella_tipi(cfg["veicoli"])

        # Flussi casuali separati: domanda (identica per ogni quota di furbetti),
        # dinamica (errori di percezione), eventi (violazioni, imitazione).
        semi = np.random.SeedSequence(int(sim["seme"])).spawn(3)
        self.domanda = Domanda(cfg, self.rete, self.nomi_tipi, np.random.default_rng(semi[0]))
        self.rng = np.random.default_rng(semi[1])
        self.rng_eventi = np.random.default_rng(semi[2])

        self.veicoli = Veicoli(passi_memoria(cfg))
        self.misure = Misure(self)
        self.sicurezza = Sicurezza(self)
        self.nodi = GestoreNodi(self) if self.rete.conflitti else None

        self.ogni_decisione = max(1, round(float(sim["passo_decisione"]) / self.dt))
        self.ogni_traccia = max(1, round(float(sim["intervallo_traccia"]) / self.dt))
        self.rho = np.exp(-self.dt / float(cond["tempo_correlazione_errore"]))
        self.sigma = float(cond["errore_stima"]) * np.sqrt(1.0 - self.rho ** 2)
        self.v_critica = float(cond["velocita_critica_sorpasso_kmh"]) / 3.6
        self.anticipo_freccia = float(cond["anticipo_freccia"])
        imit = cfg["imitazione"]["torto_subito"]
        self.p_conversione = float(imit["probabilita"]) if imit["attiva"] else 0.0

        self.ha_anelli = bool((self.rete.giro > 0).any())
        self.ha_semafori = bool((self.rete.fase_corsia >= 0).any())
        self.ha_cambi = bool((self.rete.sx >= 0).any())
        self.fotogrammi = [] if traccia else None
        self.finestra = finestra or (0.0, np.inf)
        self._avvii = None

    def aggiungi_veicolo(self, corsia: str, s: float, v: float = 0.0, destinazione: str | None = None,
                         tipo: str = "auto", furbetto: bool = False) -> None:
        """Mette a mano un veicolo «medio» (senza variabilità individuale) in un punto della rete.
        Serve per i test e per costruire situazioni dimostrative."""
        from .drivers import N_Z
        R, V = self.rete, self.veicoli
        k, i = R.per_nome[corsia], self.nomi_tipi.index(tipo)
        z = np.zeros(N_Z)
        valori = parametri_conducente(self.cfg, furbetto, z, R.richieste)
        dest = R.destinazioni.index(destinazione) if destinazione else int(R.ripiego[valori["classe"], k])
        V.aggiungi(z, id=10_000_000 + V.n, tipo=i, corsia=k, s=s, v=v, dest=dest, t_arrivo=self.t,
                   t_inserito=self.t, profilo_iniziale=valori["profilo"],
                   **{campo: self.tipi[campo][i] for campo in ("lung", "v_max", "a_max", "b_conf", "b_emerg")},
                   **valori)

    # ------------------------------------------------------------------ ciclo

    def esegui(self) -> dict:
        for _ in range(int(round(self.durata / self.dt))):
            self.passo()
        return self.misure.risultati()

    def passo(self) -> None:
        self.domanda.inserisci(self)                        # 1
        V = self.veicoli
        if V.n and (V.t_rimozione <= self.t).any():
            self.misure.rimossi += int((V.t_rimozione <= self.t).sum())
            V.tieni(V.t_rimozione > self.t)
        if V.n:
            self._ordina()
            if self.sicurezza.collisioni():                 # 6 (del passo precedente)
                self._ordina()                              # aggiorna l'ordinamento dopo l'arresto da urto
            self._percezione()                              # 2
            if self.nodi:
                self.nodi.aggiorna()                        # 3 (nodi)
            self._accelerazioni()                           # 4
            self.sicurezza.quasi_incidenti()                # 6
            if self.ha_cambi and self.n_passo % self.ogni_decisione == 0:
                self._cambi_corsia()                        # 3 (cambio corsia)
            if self.fotogrammi is not None and self.n_passo % self.ogni_traccia == 0 \
                    and self.finestra[0] <= self.t <= self.finestra[1]:
                self._fotografa()
            self.misure.campiona()                          # 7
            self._aggiorna()                                # 5 e 7
        self.t += self.dt
        self.n_passo += 1

    # ------------------------------------------------------------------ ordinamento

    def _ordina(self) -> None:
        """Ordina le «presenze» in corsia per (corsia, progressiva): chi ha davanti
        ciascuno è semplicemente l'elemento successivo."""
        V, R = self.veicoli, self.rete
        n = V.n
        # L'ombra laterale dura la prima metà del cambio corsia: poi il veicolo ha liberato la vecchia corsia.
        ombre = np.flatnonzero((V.lc_fase == 2) & (V.lc_timer > 0.5 * V.durata_cambio))
        # L'ombra longitudinale resta su corsia_prec finché la coda non libera del tutto il raccordo/biforcazione.
        prec_idx = np.flatnonzero(V.corsia_prec >= 0)
        if prec_idx.size:
            k_p = V.corsia[prec_idx]
            avanz = V.s[prec_idx] - V.s_entrata[prec_idx]
            giro_k = R.giro[k_p]
            avanz = np.where((giro_k > 0) & (avanz < 0), avanz + giro_k, avanz)
            s_omb_prec = V.s_prec_usc[prec_idx] + avanz
            giro_p = R.giro[V.corsia_prec[prec_idx]]
            s_omb_prec = np.where(giro_p > 0, s_omb_prec % np.where(giro_p > 0, giro_p, 1.0), s_omb_prec)
        else:
            s_omb_prec = np.empty(0, dtype=float)
        annunci = np.flatnonzero(V.lc_fase == 1)
        veicolo = np.concatenate([np.arange(n), ombre, prec_idx, annunci])
        corsia = np.concatenate([V.corsia, V.corsia_vecchia[ombre], V.corsia_prec[prec_idx], V.corsia_arrivo[annunci]])
        s_pres = np.concatenate([V.s, V.s[ombre], s_omb_prec, V.s[annunci]])
        genere = np.concatenate([np.zeros(n, int), np.full(len(ombre) + len(prec_idx), OMBRA),
                                 np.full(len(annunci), ANNUNCIO)])
        chiave = corsia * BASE + s_pres
        ordine = np.argsort(chiave, kind="stable")
        m = len(ordine)
        self.m = m
        self.o_chiave = chiave[ordine]
        # Vettori con una sentinella in fondo: l'indice m (o -1) significa «nessuno».
        self.o_veh = np.append(veicolo[ordine], -1)
        self.o_corsia = np.append(corsia[ordine], -1)
        self.o_genere = np.append(genere[ordine], REALE)
        self.o_s = np.append(s_pres[ordine], np.inf)
        self.o_coda = np.append(
            self.o_s[:-1] - V.lung[self.o_veh[:-1]] / R.scala_s[self.o_corsia[:-1]], np.inf)
        # Chi sta entrando in una corsia da un'altra (confluenza) ha ancora la coda fuori:
        # per chi è già in corsia, il suo ingombro comincia dal punto d'ingresso.
        entrata = np.append(V.s_entrata[self.o_veh[:-1]], np.inf)
        entrando = (genere[ordine] == REALE) & (self.o_s[:-1] >= entrata[:-1]) & (self.o_coda[:-1] < entrata[:-1])
        self.o_coda_in_corsia = self.o_coda.copy()
        self.o_coda_in_corsia[:-1][entrando] = entrata[:-1][entrando]
        self.o_entrando = np.append(entrando, False)
        fisico = self.o_genere[:-1] != ANNUNCIO
        indici = np.arange(m)
        # succ_reale[k]: prima presenza fisica in posizione >= k; prec_reale[k]: ultima in posizione < k.
        self.succ_reale = np.append(np.minimum.accumulate(np.where(fisico, indici, m)[::-1])[::-1], m)
        self.prec_reale = np.concatenate([[-1], np.maximum.accumulate(np.where(fisico, indici, -1))])
        self.pos = np.empty(n, int)
        principali = self.o_genere[:-1] == REALE
        self.pos[self.o_veh[:-1][principali]] = indici[principali]
        # Presenze secondarie per badare anche a chi si ha davanti lì:
        # - annunci e ombre laterali di cambio corsia;
        # - ombre longitudinali di biforcazione finché il muso non si è ancora scostato lateralmente.
        veh_o = self.o_veh[:-1]
        gen_o = self.o_genere[:-1]
        cor_o = self.o_corsia[:-1]
        omb_lc = (gen_o == OMBRA) & (V.lc_fase[veh_o] == 2) & (cor_o == V.corsia_vecchia[veh_o])
        omb_prec = (gen_o == OMBRA) & (V.corsia_prec[veh_o] >= 0) & (cor_o == V.corsia_prec[veh_o])
        if omb_prec.any():
            vp = veh_o[omb_prec]
            kp = V.corsia[vp]
            av = V.s[vp] - V.s_entrata[vp]
            gk = R.giro[kp]
            av = np.where((gk > 0) & (av < 0), av + gk, av)
            omb_prec_attive = np.zeros(m, dtype=bool)
            omb_prec_attive[omb_prec] = av < R.ingombro_conn[V.corsia_prec[vp], kp]
        else:
            omb_prec_attive = omb_prec
        secondarie = (gen_o == ANNUNCIO) | omb_lc | omb_prec_attive
        self.altrove, self.pos_altrove = veh_o[secondarie], indici[secondarie]

    def _davanti(self, inizio, corsia, s_rif, da_fuori=False):
        """Prima presenza fisica nella corsia a partire dalla posizione ordinata ``inizio``.

        Restituisce (posizione ordinata, distanza tra ``s_rif`` e la sua coda);
        distanza infinita se non c'è nessuno. Negli anelli si prosegue oltre il giro."""
        # Chi guarda da un'altra corsia dello stesso percorso (da_fuori) vede la coda vera.
        code = self.o_coda if da_fuori else self.o_coda_in_corsia
        j = self.succ_reale[inizio]
        trovato = self.o_corsia[j] == corsia
        dist = np.where(trovato, code[j] - s_rif, np.inf)
        if self.ha_anelli:
            giro = self.rete.giro[corsia]
            manca = ~trovato & (giro > 0)
            if manca.any():
                j = j.copy()
                primo = self.succ_reale[np.searchsorted(self.o_chiave, corsia[manca] * BASE)]
                c_e = self.o_corsia[primo] == corsia[manca]
                j[manca] = primo
                dist[manca] = np.where(c_e, code[primo] + giro[manca] - s_rif[manca], np.inf)
        return j, dist

    def _dietro(self, inizio, corsia, s_coda):
        """Ultima presenza fisica nella corsia prima della posizione ordinata ``inizio``."""
        j = self.prec_reale[inizio]
        trovato = self.o_corsia[j] == corsia
        dist = np.where(trovato, s_coda - self.o_s[j], np.inf)
        if self.ha_anelli:
            giro = self.rete.giro[corsia]
            manca = ~trovato & (giro > 0)
            if manca.any():
                j = j.copy()
                ultimo = self.prec_reale[np.searchsorted(self.o_chiave, (corsia[manca] + 1) * BASE)]
                c_e = self.o_corsia[ultimo] == corsia[manca]
                j[manca] = ultimo
                dist[manca] = np.where(c_e, s_coda[manca] + giro[manca] - self.o_s[ultimo], np.inf)
        return j, dist

    # ------------------------------------------------------------------ 2. percezione

    def _percezione(self) -> None:
        """Trova per ogni veicolo il veicolo che lo precede lungo il suo percorso."""
        V, R = self.veicoli, self.rete
        c, k = V.classe, V.corsia

        # Chi non può più raggiungere la destinazione (es. uscita mancata) ripiega su un'altra.
        d_lim = R.s_lim[c, k, V.dest] - V.s
        persa = ~np.isfinite(R.costo[c, k, V.dest]) | (
            (R.dir_obbl[c, k, V.dest] != 0) & (R.giro[k] == 0) & (d_lim < -3.0) & (V.s < R.fine[c, k] - 3.0))
        if persa.any():
            V.dest[persa] = R.ripiego[c[persa], k[persa]]
            V.mancata[persa] = True
        d = V.dest

        self.succ = R.succ[c, k, d]
        self.s_usc = R.s_usc[c, k, d]
        dist_usc = self.s_usc - V.s
        if self.ha_anelli:
            giro = R.giro[k]
            dist_usc = np.where((giro > 0) & (dist_usc < 0), dist_usc + giro, dist_usc)
        self.dist_usc = dist_usc

        # Nella propria corsia: il successivo nell'ordinamento, purché prima del punto in cui la lascio
        # (incluso l'eventuale tratto di separazione laterale su biforcazioni o raccordi gemelli).
        j, dist = self._davanti(self.pos + 1, k, V.s)
        margine_usc = np.where(self.succ >= 0, R.ingombro_conn[k, np.maximum(self.succ, 0)], 0.0)
        trovato = dist < dist_usc + margine_usc
        guida = np.where(trovato, self.o_veh[j], -1)
        varco = np.where(trovato, dist, np.inf)
        # Finché chi precede sta ancora entrando, il suo ingombro in corsia non avanza.
        ingombro_fermo = trovato & self.o_entrando[j]

        # Altrimenti si guarda nelle corsie successive del percorso (fino a tre).
        idx = np.flatnonzero(~trovato & (self.succ >= 0) & (self.succ != k))
        percorso, cors = dist_usc[idx], k[idx]
        for _ in range(3):
            if idx.size == 0:
                break
            prossima = R.succ[c[idx], cors, d[idx]]
            arrivo = R.p_arr[c[idx], cors, d[idx]]
            inizio = np.searchsorted(self.o_chiave, prossima * BASE + arrivo)
            j2, dist2 = self._davanti(inizio, prossima, arrivo, da_fuori=True)
            resto = R.s_usc[c[idx], prossima, d[idx]] - arrivo
            if self.ha_anelli:
                giro2 = R.giro[prossima]
                resto = np.where((giro2 > 0) & (resto < 0), resto + giro2, resto)
            ok = dist2 < resto
            guida[idx[ok]] = self.o_veh[j2[ok]]
            varco[idx[ok]] = percorso[ok] + dist2[ok]
            avanti = ~ok & (R.succ[c[idx], prossima, d[idx]] >= 0) & (prossima != cors)
            percorso, cors, idx = percorso[avanti] + resto[avanti], prossima[avanti], idx[avanti]

        self.guida, self.varco = guida, varco
        self.v_guida = np.where(guida >= 0, np.where(ingombro_fermo, 0.0, V.v[guida]), V.v)

    # ------------------------------------------------------------------ 4. accelerazione

    def _muri(self) -> np.ndarray:
        """Distanza dall'ostacolo fisso più vicino: fine corsia, linea d'arresto, semaforo, nodo."""
        V, R = self.veicoli, self.rete
        c, k, d = V.classe, V.corsia, V.dest
        muro = V.muro_nodo.copy()
        # Corsia che finisce (o ultimo punto utile per il cambio corsia obbligato).
        obbligo = (R.dir_obbl[c, k, d] != 0) & (R.giro[k] == 0)
        muro = np.where(obbligo, np.minimum(muro, R.s_lim[c, k, d] - V.s), muro)
        # Precedenza da dare: ci si ferma alla linea finché non si ha il via libera.
        self.varco_chiuso = R.ctrl[c, k, d] & (V.permesso != self.succ)
        muro = np.where(self.varco_chiuso, np.minimum(muro, self.dist_usc), muro)
        if self.ha_semafori:
            fase = R.fase_corsia[k]
            i = np.flatnonzero(fase >= 0)
            self.semaforo_rosso = np.zeros(V.n, bool)
            if i.size:
                stati = R.stato_semaforo(self.t)
                colore = np.array([stati[0][0], stati[1][0]])[fase[i]]
                da_rosso = np.array([stati[0][1], stati[1][1]])[fase[i]]
                frenata_necessaria = V.v[i] ** 2 / (2.0 * np.maximum(self.dist_usc[i], 0.1))
                # Giallo: il ligio si ferma se può farlo con una frenata confortevole.
                # Rosso: ci si ferma, a meno di essere ormai troppo vicini; il furbetto
                # passa comunque nei primi secondi.
                chiuso = ((colore == GIALLO) & ~V.passa_giallo[i] & (frenata_necessaria <= V.b_conf[i])) | (
                    (colore == ROSSO) & (da_rosso >= V.rosso_toll[i]) & (frenata_necessaria <= V.b_emerg[i]))
                muro[i] = np.where(chiuso, np.minimum(muro[i], self.dist_usc[i]), muro[i])
                self.semaforo_rosso[i] = colore == ROSSO
        return muro

    def _accelerazioni(self) -> None:
        V, R = self.veicoli, self.rete
        n, v, k = V.n, V.v, V.corsia

        # Errore di stima: varia lentamente nel tempo (processo autoregressivo).
        V.err_s = self.rho * V.err_s + self.sigma * self.rng.standard_normal(n)
        V.err_v = self.rho * V.err_v + self.sigma * self.rng.standard_normal(n)
        varco_percepito = self.varco * (1.0 + V.err_s)
        # La velocità relativa si giudica peggio da lontano che da vicino: l'errore sulla velocità
        # di chi precede cresce con la distanza (come nel Human Driver Model).
        v_guida_percepita = self.v_guida + V.err_v * np.where(np.isfinite(self.varco), self.varco, 0.0) / ORIZZONTE_STIMA

        # Velocità desiderata: limite della corsia per il fattore del conducente,
        # anticipando la corsia successiva se è più lenta (curve nei nodi).
        v0 = np.minimum(V.fatt_vel * R.limite[k], V.v_max)
        prossima = np.where(self.succ >= 0, self.succ, k)
        v0_dopo = np.minimum(V.fatt_vel * R.limite[prossima], V.v_max)
        v0 = np.minimum(v0, np.sqrt(v0_dopo ** 2 + 2.0 * V.b_conf * np.maximum(self.dist_usc, 0.0)))
        self.v0 = v0

        # Anticipazione (Human Driver Model, Treiber et al. 2006): sapendo di reagire in
        # ritardo, il conducente estrapola la situazione al momento in cui il comando avrà
        # effetto. La propria velocità la prevede con i comandi che ha già dato e che devono
        # ancora agire; gli altri li suppone a velocità costante.
        tau = V.ritardo * self.dt
        self.tau = tau
        memoria = V.memoria
        riga = self.n_passo % memoria.shape[0]
        eta = (riga - np.arange(memoria.shape[0])) % memoria.shape[0]     # «età» in passi di ogni riga
        in_attesa = (eta[:, None] >= 1) & (eta[:, None] <= V.ritardo[None, :])
        v_prev = np.maximum(v + self.dt * (np.clip(memoria, -V.b_emerg, V.a_max) * in_attesa).sum(axis=0), 0.0)
        # Se chi precede sta frenando (luci di stop), si suppone che continui a farlo. La
        # frenata altrui si coglie in qualche decimo di secondo, non all'istante (media mobile).
        frenata_guida = np.where(self.guida >= 0, np.minimum(V.a_vista[self.guida], 0.0), 0.0)
        v_guida_prev = np.maximum(v_guida_percepita + frenata_guida * tau, 0.0)
        varco_prev = varco_percepito - tau * 0.5 * ((v + v_prev) - (v_guida_percepita + v_guida_prev))
        libera = models.idm_libera(v_prev, v0, V.a_max, V.b_conf)
        per_guida = models.idm_interazione(v_prev, varco_prev, v_prev - v_guida_prev, V.T, V.s_min, V.a_max, V.b_conf)
        muro = self._muri()
        per_muro = models.idm_interazione(v_prev, muro - tau * 0.5 * (v + v_prev), v_prev, V.T, V.s_min, V.a_max, V.b_conf)
        freno = np.minimum(per_guida, per_muro)
        if self.altrove.size:
            # Durante un cambio corsia o una biforcazione si bada anche a chi si ha davanti
            # nella corsia che si lascia; con la freccia accesa, a chi si avrà davanti in quella d'arrivo.
            i = self.altrove
            j, dist = self._davanti(self.pos_altrove + 1, self.o_corsia[self.pos_altrove], self.o_s[self.pos_altrove])
            dist = np.where(self.o_veh[j] == i, np.inf, dist)
            v_altro = np.where(np.isfinite(dist), V.v[self.o_veh[j]], v[i])
            anche = models.idm_interazione(v_prev[i], dist * (1.0 + V.err_s[i]) - tau[i] * (0.5 * (v[i] + v_prev[i]) - v_altro),
                                           v_prev[i] - v_altro, V.T[i], V.s_min[i], V.a_max[i], V.b_conf[i])
            # Verso la corsia d'arrivo ci si adatta con dolcezza: non è ancora un obbligo.
            anche = np.where(self.o_genere[self.pos_altrove] == ANNUNCIO, np.maximum(anche, -V.b_conf[i]), anche)
            np.minimum.at(freno, i, anche)
        comando = libera + freno
        self.libera, self.per_guida = libera, per_guida

        # Chi cede il passo rallenta (senza frenate brusche) per chi ha messo la freccia.
        dopo = self.pos + 1
        i = np.flatnonzero((self.o_genere[dopo] == ANNUNCIO) & (self.o_corsia[dopo] == k) & V.cede)
        if i.size:
            altro = self.o_veh[dopo[i]]
            spazio = self.o_coda[dopo[i]] - V.s[i]
            cortese = np.maximum(libera[i] + models.idm_interazione(
                v[i], spazio, v[i] - V.v[altro], V.T[i], V.s_min[i], V.a_max[i], V.b_conf[i]), -V.b_conf[i])
            # Si cede solo a chi è davvero davanti: se si è affiancati, passa prima chi è in corsia.
            comando[i] = np.where(spazio > 1.0, np.minimum(comando[i], cortese), comando[i])

        # Divieto di sorpasso a destra: chi lo rispetta non supera il veicolo che ha
        # davanti nella corsia di sinistra (salvo traffico lento, sotto la velocità critica).
        if self.ha_cambi:
            sx = R.sx[k]
            c, d = V.classe, V.dest
            i = np.flatnonzero(~V.sorpasso_dx & (sx >= 0) & (v > self.v_critica)
                               & (R.costo[c, sx, d] <= R.costo[c, k, d]))
            if i.size:
                inizio = np.searchsorted(self.o_chiave, sx[i] * BASE + V.s[i])
                j, dist = self._davanti(inizio, sx[i], V.s[i])
                v_sx = V.v[self.o_veh[j]]
                vale = (dist > 0) & np.isfinite(dist) & (v_sx > self.v_critica) & (v[i] > v_sx)
                limite = np.maximum(libera[i] + models.idm_interazione(
                    v[i], dist, v[i] - v_sx, V.T[i], V.s_min[i], V.a_max[i], V.b_conf[i]), -0.5 * V.b_conf[i])
                comando[i] = np.where(vale, np.minimum(comando[i], limite), comando[i])

        fermi = V.incid
        comando[fermi] = 0.0
        V.a_ist = comando
        # Chi sta causando la frenata: il veicolo davanti oppure quello nel nodo.
        causa_ist = np.where(per_guida <= per_muro, np.where(self.guida >= 0, V.profilo[self.guida], -1),
                             np.where(muro == V.muro_nodo, V.prof_causa_nodo, -1))

        # Tempo di reazione: si applica il comando deciso «ritardo» passi fa (con la causa di quell'istante).
        memoria[riga] = comando
        V.memoria_causa[riga] = causa_ist
        indice_ritardo = (riga - V.ritardo) % memoria.shape[0]
        ritardato = memoria[indice_ritardo, np.arange(n)]
        V.prof_causa = V.memoria_causa[indice_ritardo, np.arange(n)]
        V.a = np.clip(ritardato, -V.b_emerg, V.a_max)       # limiti fisici del veicolo
        V.a[fermi] = -V.b_emerg[fermi]                      # dopo un urto si frena fino a fermarsi
        V.a_vista += (V.a - V.a_vista) * min(1.0, self.dt / TEMPO_PERCEZIONE_FRENATA)

    # ------------------------------------------------------------------ 3. cambio corsia

    def _cambi_corsia(self) -> None:
        """MOBIL per tutti i veicoli, più il cambio corsia obbligato vicino alla fine corsia."""
        V, R, t = self.veicoli, self.rete, self.t
        c, k, d, s = V.classe, V.corsia, V.dest, V.s
        libero = (V.lc_fase == 0) & (t - V.t_cambio >= V.intervallo_cambi)
        pronto = (V.lc_fase == 1) & (V.lc_timer <= 0)           # freccia messa da abbastanza tempo
        candidato = (libero | pronto) & ~V.incid & ~R.in_nodo[k]
        if not candidato.any():
            return

        # Zona d'obbligo: mancano meno di «distanza di accodamento» metri (per ogni cambio
        # ancora necessario) all'ultimo punto utile. È qui che ligi e furbetti si distinguono.
        costo_qui = R.costo[c, k, d]
        d_lim = R.s_lim[c, k, d] - s
        giro = R.giro[k]
        d_lim = np.where(giro > 0, d_lim % np.where(giro > 0, giro, 1.0), d_lim)
        dir_obbl = R.dir_obbl[c, k, d]
        in_zona = (dir_obbl != 0) & (d_lim < V.dist_accod * costo_qui)

        n = V.n
        scelta = np.zeros(n, np.int64)
        punteggio = np.full(n, -np.inf)
        arrivo = np.zeros(n, np.int64)
        richiesta = np.zeros(n, np.int64)
        acc_seguente = np.zeros(n)
        acc_propria = np.zeros(n)
        seguente = np.full(n, -1, dtype=np.int64)

        # Chi mi segue ora, e come starebbe se me ne andassi.
        jo = self.prec_reale[self.pos]
        ha_o = self.o_corsia[jo] == k
        vo = self.o_veh[jo]
        varco_o = np.where(ha_o, s - V.lung - self.o_s[jo], np.inf)
        acc_o_dopo = models.idm(V.v[vo], varco_o + V.lung + self.varco, V.v[vo] - self.v_guida,
                                self.v0[vo], V.T[vo], V.s_min[vo], V.a_max[vo], V.b_conf[vo])
        danno_o = np.where(ha_o, acc_o_dopo - V.a_ist[vo], 0.0)

        for verso, vicine in ((1, R.sx), (-1, R.dx)):
            tl = vicine[k]
            i = np.flatnonzero(candidato & (tl >= 0) & (~pronto | (V.lc_dir == verso)))
            if i.size == 0:
                continue
            tl, si, vi = tl[i], s[i], V.v[i]
            esiste = (si - V.lung[i] >= R.s0[tl]) & (si <= R.fine[c[i], tl] - 1.0)
            inizio = np.searchsorted(self.o_chiave, tl * BASE + si)
            jl, dist_l = self._davanti(inizio, tl, si)
            jf, dist_f = self._dietro(inizio, tl, si - V.lung[i])
            davanti, dietro = self.o_veh[jl], self.o_veh[jf]
            ha_l, ha_f = np.isfinite(dist_l), np.isfinite(dist_f)
            stima_s = 1.0 + V.err_s[i]
            v_davanti = V.v[davanti] + V.err_v[i] * np.where(ha_l, dist_l, 0.0) / ORIZZONTE_STIMA
            v_dietro = V.v[dietro] + V.err_v[i] * np.where(ha_f, dist_f, 0.0) / ORIZZONTE_STIMA

            # La mia accelerazione nella corsia d'arrivo.
            acc_nuova = self.libera[i] + np.where(ha_l, models.idm_interazione(
                vi, dist_l * stima_s, vi - v_davanti, V.T[i], V.s_min[i], V.a_max[i], V.b_conf[i]), 0.0)
            costo_tl = R.costo[c[i], tl, d[i]]
            d_lim_tl = R.s_lim[c[i], tl, d[i]] - si
            finisce = (R.dir_obbl[c[i], tl, d[i]] != 0) & (R.giro[tl] == 0)
            acc_nuova = np.where(finisce, np.minimum(acc_nuova, self.libera[i] + models.idm_interazione(
                vi, d_lim_tl, vi, V.T[i], V.s_min[i], V.a_max[i], V.b_conf[i])), acc_nuova)
            if verso == -1:     # chi rispetta il divieto non guadagna nulla superando a destra
                rispetta = ~V.sorpasso_dx[i] & (self.v_guida[i] > self.v_critica) & (self.guida[i] >= 0)
                acc_nuova = np.where(rispetta, np.minimum(acc_nuova, self.libera[i] + self.per_guida[i]), acc_nuova)

            # L'accelerazione di chi mi ritroverei dietro.
            # Chi segue reagirà in ritardo: si valuta il varco che resterà dopo il suo tempo di reazione.
            dist_f_utile = dist_f * stima_s - self.tau[dietro] * np.maximum(v_dietro - vi, 0.0)
            acc_f = np.where(ha_f, models.idm(
                V.v[dietro], dist_f_utile, v_dietro - vi, self.v0[dietro],
                V.T[dietro], V.s_min[dietro], V.a_max[dietro], V.b_conf[dietro]), 0.0)
            # Chi segue è fermo (coda): non gli si impone alcuna frenata, basta che ci sia posto.
            fermo_dietro = ha_f & (V.v[dietro] < 0.5) & (dist_f > 1.0)
            acc_f = np.where(fermo_dietro, 0.0, acc_f)
            dist_f_utile = np.where(fermo_dietro, np.inf, dist_f_utile)
            danno_f = np.where(ha_f, acc_f - V.a_ist[dietro], 0.0)

            guadagno = models.mobil_incentivo(acc_nuova - V.a_ist[i], danno_f, danno_o[i], V.cortesia[i])
            obbligato = in_zona[i] & (dir_obbl[i] == verso)
            # Vietato: allontanarsi dalla corsia giusta quando si è già in zona d'obbligo,
            # o entrare in una corsia che sta per finire.
            if self.ha_anelli:
                giro_tl = R.giro[tl]
                d_lim_tl = np.where(giro_tl > 0, d_lim_tl % np.where(giro_tl > 0, giro_tl, 1.0), d_lim_tl)
            vietato = ~esiste | (in_zona[i] & ~obbligato) | (
                (costo_tl > costo_qui[i]) & (d_lim_tl < V.dist_accod[i] * costo_tl))
            frenata = np.where(obbligato, V.b_imposta_obbl[i], V.b_imposta[i])
            sicuro = models.mobil_sicuro(acc_f, acc_nuova, frenata, dist_l * stima_s, dist_f_utile,
                                         0.5 * V.s_min[i])
            soglia = V.soglia[i] + verso * V.bias_dx[i]      # a sinistra serve più guadagno, a destra meno
            va = ~vietato & sicuro & (obbligato | pronto[i] | (guadagno > soglia))
            voto = np.where(obbligato, 1e3, guadagno - soglia)
            meglio = va & (voto > punteggio[i])
            m = i[meglio]
            scelta[m], punteggio[m], arrivo[m] = verso, voto[meglio], tl[meglio]
            acc_seguente[m], seguente[m] = acc_f[meglio], np.where(ha_f, dietro, -1)[meglio]
            acc_propria[m] = acc_nuova[meglio]
            chiede = i[obbligato & ~va & esiste]
            richiesta[chiede], arrivo[chiede] = verso, tl[obbligato & ~va & esiste]

        parte = scelta != 0
        # Chi segnala mette la freccia e parte dopo l'anticipo; chi non segnala parte subito.
        mette_freccia = libero & parte & V.freccia
        # Chi è bloccato a fine corsia chiede strada: con la freccia, o «mettendo il muso» da quasi fermo.
        chiede_strada = libero & ~parte & (richiesta != 0) & (V.freccia | (V.v < 2.0))
        annuncia = mette_freccia | chiede_strada
        V.lc_fase[annuncia] = 1
        V.lc_timer[annuncia] = self.anticipo_freccia
        V.lc_dir[annuncia] = np.where(mette_freccia, scelta, richiesta)[annuncia]
        V.corsia_arrivo[annuncia] = arrivo[annuncia]
        # Freccia accesa ma varco non sicuro: si rinuncia, a meno che il cambio sia obbligato.
        rinuncia = pronto & ~parte & (richiesta != V.lc_dir)
        V.lc_fase[rinuncia] = 0
        V.t_cambio[rinuncia] = t - V.intervallo_cambi[rinuncia] + 2.0

        avvia = np.flatnonzero(parte & (pronto | ~V.freccia))
        if avvia.size:
            obbl = in_zona[avvia] & (dir_obbl[avvia] == scelta[avvia])
            self._avvii = (avvia, arrivo[avvia], scelta[avvia], obbl, seguente[avvia], acc_seguente[avvia],
                           acc_propria[avvia])

    def _avvia_cambi(self, passa: np.ndarray) -> None:
        """Inizio delle manovre decise in questo passo (applicate insieme all'aggiornamento)."""
        V, t = self.veicoli, self.t
        idx, arrivo, verso, obbl, dietro, acc_dietro, acc_propria = self._avvii
        self._avvii = None
        tieni = ~passa[idx]
        # Due veicoli che puntano allo stesso spazio nella stessa corsia: parte solo il primo.
        ordine = np.lexsort((V.s[idx], arrivo))
        vicini = (np.diff(arrivo[ordine]) == 0) & (np.diff(V.s[idx][ordine]) < 15.0 + 2.0 * V.v[idx][ordine][:-1])
        tieni[ordine[1:][vicini]] = False
        idx, arrivo, verso, obbl, dietro, acc_dietro, acc_propria = (
            x[tieni] for x in (idx, arrivo, verso, obbl, dietro, acc_dietro, acc_propria))
        if idx.size == 0:
            return
        supera_a_destra = (verso == -1) & ~obbl & (self.guida[idx] >= 0) & (
            self.v_guida[idx] > self.v_critica) & (V.v[idx] > self.v_guida[idx])
        V.infrazioni[idx] |= (np.where(V.freccia[idx], 0, SENZA_FRECCIA) | np.where(supera_a_destra, A_DESTRA, 0)
                              | np.where(acc_dietro < -3.0, FORZATO, 0))
        V.corsia_vecchia[idx] = V.corsia[idx]
        V.corsia[idx] = arrivo
        V.corsia_prec[idx] = -1
        V.lc_fase[idx] = 2
        V.lc_timer[idx] = V.durata_cambio[idx]
        V.lc_dir[idx] = verso
        V.lc_obbl[idx] = obbl
        # La manovra è una scelta, non una sorpresa: chi cambia corsia regola subito la velocità
        # su chi avrà davanti (il tempo di reazione vale per gli eventi inattesi).
        V.memoria[:, idx] = np.minimum(V.memoria[:, idx], acc_propria)
        self.misure.cambi_corsia += idx.size
        # Torti subiti da chi si ritrova dietro: frenata imposta, o sorpasso da parte di chi salta la coda.
        ha = dietro >= 0
        torto = ha & ((acc_dietro < -2.0) | (obbl & V.lento[dietro]))
        self.subisce_torto(dietro[torto])

    def subisce_torto(self, vittime: np.ndarray) -> None:
        """Imitazione per reazione: un ligio che subisce un torto può diventare furbetto."""
        self.misure.torti += len(vittime)
        if self.p_conversione <= 0 or len(vittime) == 0:
            return
        V = self.veicoli
        for i in np.unique(vittime):
            if V.profilo[i] == 0 and self.rng_eventi.random() < self.p_conversione:
                nuovi = parametri_conducente(self.cfg, True, V.z[i], self.rete.richieste)
                for campo, valore in nuovi.items():
                    getattr(V, campo)[i] = valore
                self.misure.conversioni += 1

    # ------------------------------------------------------------------ 5. aggiornamento

    def _aggiorna(self) -> None:
        V, R, dt = self.veicoli, self.rete, self.dt
        k, a, v = V.corsia, V.a, V.v
        v_nuova = v + a * dt
        # Se la frenata porta a fermarsi entro il passo, ci si ferma (niente retromarcia).
        spazio = np.where(v_nuova < 0, v * v / np.maximum(-2.0 * a, 1e-9), v * dt + 0.5 * a * dt * dt)
        # Un veicolo incidentato che sta ancora rallentando non può attraversare chi lo precede.
        bloccato = V.incid & (spazio > np.maximum(self.varco, 0.0))
        spazio = np.where(bloccato, np.maximum(self.varco, 0.0), spazio)
        V.v = np.where(bloccato, np.minimum(np.maximum(v_nuova, 0.0), self.v_guida), np.maximum(v_nuova, 0.0))
        s_prima = V.s
        s_dopo_grezzo = s_prima + spazio
        s_dopo = s_dopo_grezzo
        V.t_libero += spazio / np.minimum(R.limite[k], V.v_max)
        V.attesa += np.where(self.varco_chiuso & (v < 0.5), dt, 0.0)

        passa_prima = (s_prima < self.s_usc) & (s_dopo_grezzo >= self.s_usc)
        if self.ha_anelli:
            giro = R.giro[k]
            oltre = (giro > 0) & (s_dopo_grezzo >= giro)
            s_dopo = np.where(oltre, s_dopo_grezzo - giro, s_dopo_grezzo)
            s_prima_avv = np.where(oltre, s_prima - giro, s_prima)
            passa = passa_prima | (oltre & (s_prima_avv < self.s_usc) & (s_dopo >= self.s_usc))
        else:
            passa = passa_prima
        esce = passa & (self.succ == USCITA_RETE)
        cambia = passa & (self.succ >= 0)
        cieco = passa & (self.succ == -1)                 # fine corsia senza sbocco: ci si ferma lì
        s_dopo = np.where(cieco, self.s_usc - 0.01, s_dopo)
        V.v[cieco] = 0.0

        if self._avvii is not None:
            self._avvia_cambi(passa)

        if cambia.any():
            i = np.flatnonzero(cambia)
            if self.ha_semafori:
                V.infrazioni[i] |= np.where((R.fase_corsia[k[i]] >= 0) & self.semaforo_rosso[i], ROSSO_BIT, 0)
            lascia_nodo = R.in_nodo[k[i]] & ~R.in_nodo[self.succ[i]]
            V.infrazioni[i] &= np.where(lascia_nodo, ~(ROSSO_BIT | PRECEDENZA), -1)
            eccedenza = np.where(passa_prima[i], s_dopo_grezzo[i], s_dopo[i]) - self.s_usc[i]
            s_dopo[i] = R.p_arr[V.classe[i], k[i], V.dest[i]] + eccedenza
            V.s_entrata[i] = R.p_arr[V.classe[i], k[i], V.dest[i]]
            V.corsia_prec[i] = k[i]
            V.s_prec_usc[i] = self.s_usc[i]
            V.t_nodo[i] = np.where(R.in_nodo[self.succ[i]], np.where(R.in_nodo[k[i]], V.t_nodo[i], self.t), np.inf)
            V.corsia[i] = self.succ[i]
            V.permesso[i], V.viola[i], V.attesa[i] = -1, 0, 0.0
            V.lc_fase[i] = 0
        V.s = s_dopo

        # Quando la coda ha liberato del tutto la corsia precedente (e l'eventuale biforcazione), spegne l'ombra.
        con_prec = np.flatnonzero(V.corsia_prec >= 0)
        if con_prec.size:
            k_p = V.corsia[con_prec]
            avanz = V.s[con_prec] - V.s_entrata[con_prec]
            giro_k = R.giro[k_p]
            avanz = np.where((giro_k > 0) & (avanz < 0), avanz + giro_k, avanz)
            soglie = V.lung[con_prec] + R.ingombro_conn[V.corsia_prec[con_prec], k_p]
            liberata = avanz >= soglie
            if liberata.any():
                V.corsia_prec[con_prec[liberata]] = -1

        # Avanzamento delle manovre di cambio corsia.
        in_corso = (V.lc_fase > 0) & ~V.incid
        V.lc_timer[in_corso] -= dt
        finita = (V.lc_fase == 2) & (V.lc_timer <= 0) & ~V.incid
        if finita.any():
            V.lc_fase[finita] = 0
            V.t_cambio[finita] = self.t
            V.infrazioni[finita] &= ~(SENZA_FRECCIA | A_DESTRA | FORZATO)

        if esce.any():
            self.misure.registra_uscite(np.flatnonzero(esce))
            V.tieni(~esce)

    # ------------------------------------------------------------------ traccia

    def posizioni(self):
        """Coordinate (x, y, angolo) del muso di tutti i veicoli.

        L'angolo segue la corda reale tra coda (s - lung) e muso (s), risalendo
        alla corsia precedente quando il veicolo è a cavallo di un raccordo:
        così i veicoli lunghi seguono la curva senza sbandare fuori carreggiata
        e la sagoma 2D coincide con quella usata per le collisioni."""
        V, R = self.veicoli, self.rete
        k, s = V.corsia, V.s
        x, y, ang = R.xy(k, s)
        lc = np.flatnonzero(V.lc_fase == 2)
        if lc.size:
            xv, yv, _ = R.xy(V.corsia_vecchia[lc], s[lc])
            fatto = np.clip(1.0 - V.lc_timer[lc] / V.durata_cambio[lc], 0.0, 1.0)
            x[lc] = xv + fatto * (x[lc] - xv)
            y[lc] = yv + fatto * (y[lc] - yv)

        # Posizione della coda (s - lung / scala_s) per calcolare l'angolo reale del corpo sulle curve.
        lung_s = V.lung / R.scala_s[k]
        s_coda = s - lung_s
        s0 = R.s0[k]
        giro = R.giro[k]
        s_rif = np.where(np.isfinite(V.s_entrata), V.s_entrata, s0)
        avanz = s - s_rif
        avanz = np.where((giro > 0) & (avanz < 0), avanz + giro, avanz)
        a_cavallo = (V.corsia_prec >= 0) & (avanz < lung_s)
        dentro = ~a_cavallo & (s_coda >= s0)
        su_anello = ~a_cavallo & ~dentro & (giro > 0)
        ha_coda = dentro | su_anello | a_cavallo
        if ha_coda.any():
            idx = np.flatnonzero(ha_coda)
            kc = k[idx].copy()
            sc = s_coda[idx].copy()
            m_anello = su_anello[idx]
            if m_anello.any():
                sc[m_anello] = sc[m_anello] % giro[idx[m_anello]]
            m_cav = a_cavallo[idx]
            if m_cav.any():
                ic = idx[m_cav]
                cp = V.corsia_prec[ic]
                sp = V.s_prec_usc[ic] - (V.lung[ic] - avanz[ic] * R.scala_s[k[ic]]) / R.scala_s[cp]
                gp = R.giro[cp]
                sp = np.where(gp > 0, sp % np.where(gp > 0, gp, 1.0), np.maximum(sp, R.s0[cp]))
                kc[m_cav] = cp
                sc[m_cav] = sp
            xc, yc, _ = R.xy(kc, sc)
            if lc.size:
                # Anche la coda partecipa allo spostamento laterale durante il cambio corsia.
                m_lc = (V.lc_fase[idx] == 2) & dentro[idx]
                if m_lc.any():
                    il = idx[m_lc]
                    xcv, ycv, _ = R.xy(V.corsia_vecchia[il], sc[m_lc])
                    fatto_c = np.clip(1.0 - V.lc_timer[il] / V.durata_cambio[il], 0.0, 1.0)
                    xc[m_lc] = xcv + fatto_c * (xc[m_lc] - xcv)
                    yc[m_lc] = ycv + fatto_c * (yc[m_lc] - ycv)
            dx, dy = x[idx] - xc, y[idx] - yc
            validi = (dx * dx + dy * dy) > 0.04
            ang[idx[validi]] = np.arctan2(dy[validi], dx[validi])
        return x, y, ang

    def _fotografa(self) -> None:
        V = self.veicoli
        x, y, ang = self.posizioni()
        semafori = [s[0] for s in self.rete.stato_semaforo(self.t)] if self.ha_semafori else []
        self.fotogrammi.append({
            "t": self.t, "id": V.id.copy(), "x": x, "y": y, "ang": ang, "tipo": V.tipo.copy(),
            "profilo": V.profilo.copy(), "profilo_iniziale": V.profilo_iniziale.copy(),
            "incid": V.incid.copy(), "frena": V.a < -self.sicurezza.soglia_frenata,
            "corsia": V.corsia.copy(), "s": V.s.copy(), "v": V.v.copy(), "a": V.a.copy(),
            "semafori": semafori})
