"""Profili di conducente e parametri individuali.

Un profilo («ligio», «furbetto») è un insieme di parametri raggruppati per
comportamento (config/profili.yaml). Per ogni conducente:

1. si parte dai valori del ligio;
2. per ogni comportamento attivo, se il conducente è furbetto, ci si sposta
   verso i valori del furbetto in proporzione all'intensità (i comportamenti
   sì/no vengono adottati con probabilità pari all'intensità);
3. si applica la variabilità individuale: non esistono due conducenti identici.

Le estrazioni casuali di ciascun conducente (vettore ``z``) arrivano dalla
generazione della domanda, così a parità di seme lo stesso veicolo ha le stesse
estrazioni qualunque sia la quota di furbetti (numeri casuali comuni).
"""

from __future__ import annotations

import numpy as np

# parametro del profilo -> campo dello stato dei veicoli
CAMPO = {
    "distacco": "T", "distanza_minima": "s_min", "fattore_velocita": "fatt_vel",
    "sorpasso_a_destra": "sorpasso_dx", "rientro_a_destra": "bias_dx", "cortesia": "cortesia",
    "soglia_cambio": "soglia", "frenata_imposta": "b_imposta", "durata_cambio": "durata_cambio",
    "intervallo_cambi": "intervallo_cambi", "frenata_imposta_obbligo": "b_imposta_obbl",
    "distanza_accodamento": "dist_accod", "cede_il_passo": "cede", "varco_critico": "varco",
    "si_ferma_allo_stop": "ferma_stop", "prob_violazione": "p_viol",
    "passa_col_giallo": "passa_giallo", "rosso_tollerato": "rosso_toll",
    "varco_critico_rotonda": "varco_rot", "freccia": "freccia",
    "uso_emergenza": "uso_emergenza", "taglio_rotonda": "taglio_rotonda",
}
# Parametri con variabilità individuale: campo -> (posizione in z, dispersione relativa
# espressa come multiplo di conducente.variabilita).
VARIABILI = {"T": (0, 1.0), "fatt_vel": (1, 0.4), "varco": (2, 1.0), "varco_rot": (3, 1.0),
             "dist_accod": (4, 1.0), "s_min": (5, 1.0)}
Z_REAZIONE = 6
N_NORMALI = 8             # estrazioni normali per conducente
COMPORTAMENTI = ["distanza", "velocita", "sorpasso", "cambio_corsia", "immissione", "salto_coda",
                 "stop_precedenza", "semaforo", "rotonda", "freccia"]
N_Z = N_NORMALI + len(COMPORTAMENTI)   # più un'estrazione uniforme per comportamento


def estrai_z(rng: np.random.Generator, n: int) -> np.ndarray:
    normali = np.clip(rng.standard_normal((n, N_NORMALI)), -2.0, 2.0)
    return np.hstack([normali, rng.random((n, len(COMPORTAMENTI)))])


def parametri_conducente(cfg: dict, furbetto: bool, z: np.ndarray, richieste_rete: list[str]) -> dict:
    """Valori dei campi «conducente» per un singolo veicolo."""
    pop, cond = cfg["popolazione"], cfg["conducente"]
    ligio = cfg["profili"][pop.get("profilo_base", "ligio")]
    furbo = cfg["profili"][pop.get("profilo_scorretto", "furbetto")]
    intensita = float(pop["intensita"])
    valori = {}
    for g, gruppo in enumerate(COMPORTAMENTI):
        attivo = furbetto and pop["comportamenti"][gruppo]
        for nome, base in ligio[gruppo].items():
            scorretto = furbo[gruppo][nome]
            if not attivo:
                valore = base
            elif isinstance(base, bool):
                valore = scorretto if z[N_NORMALI + g] < intensita else base
            else:
                valore = base + intensita * (scorretto - base)
            valori[CAMPO[nome]] = valore
    cv = float(cond["variabilita"])
    for campo, (pos, peso) in VARIABILI.items():
        valori[campo] *= 1.0 + cv * peso * z[pos]
    reazione = float(cond["tempo_reazione"]) * (1.0 + cv * z[Z_REAZIONE])
    valori["ritardo"] = int(round(reazione / cfg["simulazione"]["passo"]))
    # Classe di instradamento: 1 se il conducente usa i percorsi riservati agli scorretti
    # presenti in questa rete (corsia d'emergenza, uscita dalla corsia interna della rotonda).
    usa = {k: bool(v) for k, v in valori.items() if isinstance(v, bool)}
    valori.pop("uso_emergenza", None)
    valori.pop("taglio_rotonda", None)
    valori["classe"] = int(bool(richieste_rete) and all(usa.get(r, False) for r in richieste_rete))
    valori["profilo"] = int(furbetto)
    return valori


def passi_memoria(cfg: dict) -> int:
    """Lunghezza della memoria dei comandi: copre il tempo di reazione più lungo possibile."""
    cond = cfg["conducente"]
    massimo = cond["tempo_reazione"] * (1.0 + 2.0 * cond["variabilita"])
    return int(round(massimo / cfg["simulazione"]["passo"])) + 3
