"""Incidenti e quasi-incidenti (sezione 6).

Un incidente NON è un evento estratto a sorte: avviene quando le sagome di due
veicoli si sovrappongono, cioè quando un conducente si è messo in una situazione
che tempo di reazione e limite di frenata non gli permettono più di risolvere.

Dopo l'urto i veicoli restano fermi dove sono per ``durata_blocco`` secondi,
bloccando la corsia, poi vengono rimossi (durata 0 = spariscono subito).

I quasi-incidenti sono indicatori surrogati, molto più frequenti: tempo alla
collisione (TTC) sotto soglia, PET sotto soglia ai punti di conflitto (lo
calcola nodes.py), frenate brusche.
"""

from __future__ import annotations

import numpy as np

# Infrazioni in corso, un bit ciascuna (campo ``infrazioni`` dei veicoli).
ECCESSO, DISTANZA, SENZA_FRECCIA, A_DESTRA, FORZATO, ROSSO_BIT, PRECEDENZA, EMERGENZA = (
    1, 2, 4, 8, 16, 32, 64, 128)
NOMI_INFRAZIONI = {
    ECCESSO: "eccesso di velocità", DISTANZA: "distanza di sicurezza ridotta",
    SENZA_FRECCIA: "cambio corsia senza freccia", A_DESTRA: "sorpasso a destra",
    FORZATO: "ingresso forzato", ROSSO_BIT: "passaggio col rosso",
    PRECEDENZA: "precedenza ignorata", EMERGENZA: "uso della corsia d'emergenza",
}
REALE, OMBRA, ANNUNCIO = 0, 1, 2
MARGINE_SAGOMA = 0.05     # m di tolleranza per lato sul test 2D delle sagome (OBB)


def _obb_si_toccano(dx: float, dy: float, a1: float, b1: float, c1: float, s1: float,
                    a2: float, b2: float, c2: float, s2: float) -> bool:
    """Separating Axis Theorem (2D): vero se i due rettangoli orientati si sovrappongono."""
    cuu = abs(c1 * c2 + s1 * s2)
    cuv = abs(-c1 * s2 + s1 * c2)
    if abs(dx * c1 + dy * s1) >= a1 + a2 * cuu + b2 * cuv:
        return False
    if abs(-dx * s1 + dy * c1) >= b1 + a2 * cuv + b2 * cuu:
        return False
    if abs(dx * c2 + dy * s2) >= a2 + a1 * cuu + b1 * cuv:
        return False
    if abs(-dx * s2 + dy * c2) >= b2 + a1 * cuv + b1 * cuu:
        return False
    return True


class Sicurezza:
    def __init__(self, sim):
        self.sim = sim
        cfg = sim.cfg["incidenti"]
        self.durata_blocco = float(cfg["durata_blocco"])
        self.soglia_ttc = float(cfg["soglia_ttc"])
        self.soglia_pet = float(cfg["soglia_pet"])
        self.soglia_frenata = float(cfg["soglia_frenata"])
        self.incidenti: list[dict] = []

    # ------------------------------------------------------------------ collisioni

    def collisioni(self) -> bool:
        """Sovrapposizione tra veicoli consecutivi nella stessa corsia (inclusa chiusura anelli)."""
        sim = self.sim
        V, R = sim.veicoli, sim.rete
        # Le collisioni 1D valgono tra veicoli nella stessa corsia (e ombre laterali di cambio corsia);
        # le ombre longitudinali (corsia_prec) appartengono a corsie diverse e sono verificate in 2D.
        veh_o = sim.o_veh[:-1]
        in_corsia = (sim.o_genere[:-1] == REALE) | (
            (sim.o_genere[:-1] == OMBRA) & (V.lc_fase[veh_o] == 2) & (sim.o_corsia[:-1] == V.corsia_vecchia[veh_o]))
        fisici = np.flatnonzero(in_corsia)
        dietro, davanti = fisici[:-1], fisici[1:]
        urto = ((sim.o_corsia[dietro] == sim.o_corsia[davanti]) & (sim.o_s[dietro] > sim.o_coda_in_corsia[davanti])
                & (sim.o_veh[dietro] != sim.o_veh[davanti]))
        coppie: list[tuple[int, int, int, float]] = [
            (int(sim.o_veh[dietro[p]]), int(sim.o_veh[davanti[p]]), int(sim.o_corsia[dietro[p]]),
             float(sim.o_coda_in_corsia[davanti[p]]))
            for p in np.flatnonzero(urto)
        ]
        # Negli anelli chiusi (rotonda), controlla anche la coppia tra l'ultimo prima di s=giro e il primo dopo s=0.
        if sim.ha_anelli and fisici.size >= 2:
            corsie_f = sim.o_corsia[fisici]
            cambi = np.flatnonzero(np.diff(corsie_f)) + 1
            inizi = np.concatenate([[0], cambi])
            fini = np.concatenate([cambi - 1, [fisici.size - 1]])
            for a, b in zip(inizi, fini):
                if a == b:
                    continue
                corsia = int(corsie_f[a])
                giro = float(R.giro[corsia])
                if giro > 0:
                    pa, pb = int(fisici[a]), int(fisici[b])
                    if sim.o_veh[pb] != sim.o_veh[pa] and sim.o_s[pb] > sim.o_coda_in_corsia[pa] + giro:
                        coppie.append((int(sim.o_veh[pb]), int(sim.o_veh[pa]), corsia,
                                       float(sim.o_coda_in_corsia[pa] + giro)))
        avvenute = False
        for i, j, corsia, coda_davanti in coppie:
            if V.lc_fase[i] == 2 or V.lc_fase[j] == 2:
                tipo = "urto laterale in cambio corsia"
            elif R.in_nodo[corsia]:
                tipo = "urto in zona di conflitto"
            else:
                tipo = "tamponamento"
            if self.registra(i, j, tipo, coda_davanti=coda_davanti):
                avvenute = True
        if self._collisioni_sagome():
            avvenute = True
        return avvenute

    def _collisioni_sagome(self) -> bool:
        """Sovrapposizione 2D delle sagome intere (lunghezza x larghezza) tra corsie diverse
        nei nodi, nelle confluenze, sugli anelli e durante i cambi corsia."""
        sim = self.sim
        V, R = sim.veicoli, sim.rete
        n = V.n
        if n < 2:
            return False
        k = V.corsia
        attivi = (R.in_nodo[k] | (R.giro[k] > 0) | (V.lc_fase == 2) | (V.corsia_prec >= 0)
                  | ((V.s - V.lung) < (R.s0[k] + 2.0))
                  | ((R.fine[V.classe, k] - V.s) < 10.0))
        cand = np.flatnonzero(attivi)
        if cand.size == 0:
            return False
        xf, yf, ang = sim.posizioni()
        ca, sa = np.cos(ang), np.sin(ang)
        hx = np.maximum(0.5 * V.lung - MARGINE_SAGOMA, 0.1)
        hy = np.maximum(0.5 * sim.tipi["larghezza"][V.tipo] - MARGINE_SAGOMA, 0.1)
        cx = xf - 0.5 * V.lung * ca
        cy = yf - 0.5 * V.lung * sa
        rad = np.hypot(hx, hy)

        # Filtro rapido a cerchi circoscritti (vettorizzato): controlla tutte le coppie su corsie diverse,
        # più le coppie nella stessa corsia su anelli o a cavallo di confluenze (dove la coda 1D è troncata).
        dx_m = cx[cand, None] - cx[None, :]
        dy_m = cy[cand, None] - cy[None, :]
        dist2 = dx_m * dx_m + dy_m * dy_m
        r_somma = rad[cand, None] + rad[None, :]
        stessa_ma_2d = (R.giro[k[cand, None]] > 0) | (V.corsia_prec[cand, None] >= 0) | (V.corsia_prec[None, :] >= 0)
        coppia_valida = (cand[:, None] != np.arange(n)[None, :]) & ((k[cand, None] != k[None, :]) | stessa_ma_2d)
        vicini = (dist2 < r_somma * r_somma) & coppia_valida & ~(V.incid[cand, None] & V.incid[None, :])
        ri, rj = np.nonzero(vicini)
        if ri.size == 0:
            return False

        avvenute = False
        visti: set[tuple[int, int]] = set()
        for idx_c, j_raw in zip(ri.tolist(), rj.tolist()):
            i = int(cand[idx_c])
            j = int(j_raw)
            chiave = (i, j) if i < j else (j, i)
            if chiave in visti:
                continue
            visti.add(chiave)
            if V.incid[i] and V.incid[j]:
                continue
            if _obb_si_toccano(float(cx[j] - cx[i]), float(cy[j] - cy[i]),
                               float(hx[i]), float(hy[i]), float(ca[i]), float(sa[i]),
                               float(hx[j]), float(hy[j]), float(ca[j]), float(sa[j])):
                if V.lc_fase[i] == 2 or V.lc_fase[j] == 2:
                    tipo = "urto laterale in cambio corsia"
                elif V.corsia[i] == V.corsia[j] and not R.in_nodo[V.corsia[i]]:
                    tipo = "tamponamento"
                else:
                    tipo = "urto in zona di conflitto"
                if self.registra(i, j, tipo):
                    avvenute = True
        return avvenute

    def infrazioni_di(self, i: int) -> list[str]:
        """Quali regole stava violando il veicolo i in questo momento."""
        V, R = self.sim.veicoli, self.sim.rete
        k = V.corsia[i]
        bit = int(V.infrazioni[i])
        if V.v[i] > 1.1 * R.limite[k]:
            bit |= ECCESSO
        if V.T[i] < 1.0:
            bit |= DISTANZA
        if V.s[i] > R.fine[0, k] and R.fine[1, k] > R.fine[0, k]:
            bit |= EMERGENZA
        return [nome for b, nome in NOMI_INFRAZIONI.items() if bit & b]

    def registra(self, i: int, j: int, tipo: str, coda_davanti: float | None = None) -> bool:
        sim = self.sim
        V, R = sim.veicoli, sim.rete
        if V.incid[i] and V.incid[j]:
            return False                        # già registrato
        x, y, ang = sim.posizioni()
        dvx = float(V.v[i]) * float(np.cos(ang[i])) - float(V.v[j]) * float(np.cos(ang[j]))
        dvy = float(V.v[i]) * float(np.sin(ang[i])) - float(V.v[j]) * float(np.sin(ang[j]))
        v_rel_kmh = round(float(np.hypot(dvx, dvy)) * 3.6, 1)
        self.incidenti.append({
            "t": round(sim.t, 2), "x": round(float(x[i]), 1), "y": round(float(y[i]), 1),
            "corsia": R.corsie[V.corsia[i]].nome, "tipo": tipo,
            "velocita_relativa_kmh": v_rel_kmh,
            "veicoli": [sim.nomi_tipi[V.tipo[i]], sim.nomi_tipi[V.tipo[j]]],
            "profili": ["furbetto" if V.profilo[x_] else "ligio" for x_ in (i, j)],
            "infrazioni": [self.infrazioni_di(i), self.infrazioni_di(j)],
            "id": [int(V.id[i]), int(V.id[j])],
        })
        # Urto in corsia: chi tampona non può attraversare fisicamente chi precede.
        if coda_davanti is not None and V.corsia[i] == V.corsia[j]:
            k = int(V.corsia[i])
            V.v[i] = min(V.v[i], V.v[j])
            giro = float(R.giro[k])
            if giro > 0:
                V.s[i] = min(V.s[i], coda_davanti) % giro
            else:
                V.s[i] = max(float(R.s0[k]), min(V.s[i], coda_davanti))
        for x_ in (i, j):
            if not V.incid[x_]:
                V.incid[x_] = True
                V.t_rimozione[x_] = sim.t + self.durata_blocco
        return True

    # ------------------------------------------------------------------ quasi-incidenti

    def quasi_incidenti(self) -> None:
        """Conta gli episodi (non i passi) di TTC sotto soglia e di frenata brusca."""
        sim = self.sim
        V, M = sim.veicoli, sim.misure
        avvicinamento = V.v - sim.v_guida
        ttc = np.where(avvicinamento > 0.1, sim.varco / np.maximum(avvicinamento, 0.1), np.inf)
        sotto = (ttc < self.soglia_ttc) & (sim.varco > 0) & ~V.incid
        nuovi_ttc = sotto & ~V.in_ttc
        V.in_ttc = sotto
        frena = (V.a < -self.soglia_frenata) & ~V.incid
        nuove_frenate = frena & ~V.in_frenata
        V.in_frenata = frena
        if sim.t >= sim.riscaldamento:
            M.ttc += int(nuovi_ttc.sum())
            M.frenate += int(nuove_frenate.sum())
            # Costo imposto: frenate brusche provocate da un veicolo di un certo profilo.
            M.frenate_provocate[0] += int((nuove_frenate & (V.prof_causa == 0)).sum())
            M.frenate_provocate[1] += int((nuove_frenate & (V.prof_causa == 1)).sum())
