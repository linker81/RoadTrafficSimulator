"""Stato e limiti fisici dei veicoli.

Lo stato di tutti i veicoli presenti è tenuto in vettori NumPy paralleli
(«struttura di vettori»): l'elemento i di ogni vettore descrive il veicolo i.
È ciò che permette al motore di aggiornare tutti i veicoli insieme.
"""

from __future__ import annotations

import numpy as np

# nome del campo -> (tipo, valore iniziale)
CAMPI = {
    # identità e fisica del veicolo
    "id": (np.int64, 0), "tipo": (np.int64, 0), "lung": (float, 4.5), "v_max": (float, 36.0),
    "a_max": (float, 1.5), "b_conf": (float, 2.0), "b_emerg": (float, 8.0),
    # conducente (vedi drivers.py)
    "profilo": (np.int64, 0), "profilo_iniziale": (np.int64, 0), "classe": (np.int64, 0),
    "T": (float, 1.5), "s_min": (float, 2.0), "fatt_vel": (float, 1.0),
    "sorpasso_dx": (bool, False), "bias_dx": (float, 0.3), "cortesia": (float, 0.5),
    "soglia": (float, 0.2), "b_imposta": (float, 2.0), "durata_cambio": (float, 3.0),
    "intervallo_cambi": (float, 4.0), "b_imposta_obbl": (float, 2.5), "dist_accod": (float, 800.0),
    "cede": (bool, True), "varco": (float, 5.5), "ferma_stop": (bool, True), "p_viol": (float, 0.0),
    "passa_giallo": (bool, False), "rosso_toll": (float, 0.0), "varco_rot": (float, 4.0),
    "freccia": (bool, True), "ritardo": (np.int64, 10),
    # stato dinamico
    "s_entrata": (float, -np.inf),      # progressiva a cui è entrato nella corsia attuale
    "corsia_prec": (np.int64, -1),      # corsia di provenienza (per orientare la coda a cavallo di un raccordo)
    "s_prec_usc": (float, 0.0),         # progressiva d'uscita su corsia_prec
    "corsia": (np.int64, 0), "s": (float, 0.0), "v": (float, 0.0), "a": (float, 0.0),
    "dest": (np.int64, 0), "err_s": (float, 0.0), "err_v": (float, 0.0),
    "a_vista": (float, 0.0),            # accelerazione come la percepiscono gli altri (smorzata)
    "a_ist": (float, 0.0),              # accelerazione «istantanea» (senza ritardo), usata da MOBIL
    # cambio corsia: fase 0 = nessuno, 1 = freccia accesa, 2 = manovra in corso
    "lc_fase": (np.int64, 0), "lc_timer": (float, 0.0), "lc_dir": (np.int64, 0),
    "lc_obbl": (bool, False), "corsia_vecchia": (np.int64, 0), "corsia_arrivo": (np.int64, 0),
    "t_cambio": (float, -100.0),
    # nodi
    "permesso": (np.int64, -1),         # corsia di raccordo per cui ha ottenuto il via libera
    "viola": (np.int64, 0),             # 0 non deciso, 1 rispetta, 2 ignora la precedenza
    "t_nodo": (float, np.inf),          # istante d'ingresso nel nodo che sta attraversando
    "attesa": (float, 0.0), "muro_nodo": (float, np.inf), "prof_causa_nodo": (np.int64, -1),
    # incidenti
    "incid": (bool, False), "t_rimozione": (float, np.inf),
    # infrazione in corso (bit: vedi safety.py)
    "infrazioni": (np.int64, 0),
    # contabilità del viaggio
    "ingresso": (np.int64, 0), "t_arrivo": (float, 0.0), "t_inserito": (float, 0.0),
    "t_libero": (float, 0.0), "in_ttc": (bool, False), "in_frenata": (bool, False),
    "lento": (bool, False), "prof_causa": (np.int64, -1), "mancata": (bool, False),
    "marcato": (bool, False),
}


class Veicoli:
    """Vettori paralleli con lo stato dei veicoli presenti nello scenario."""

    def __init__(self, passi_memoria: int):
        for nome, (tipo, _) in CAMPI.items():
            setattr(self, nome, np.empty(0, dtype=tipo))
        # Memoria circolare dei comandi di accelerazione e del profilo che li causa:
        # serve al tempo di reazione (il comando deciso ora viene applicato «ritardo» passi dopo).
        self.memoria = np.zeros((passi_memoria, 0))
        self.memoria_causa = np.full((passi_memoria, 0), -1, dtype=np.int64)
        self.z = np.zeros((0, 0))       # estrazioni individuali, per ricalcolare i parametri

    @property
    def n(self) -> int:
        return len(self.id)

    def aggiungi(self, z: np.ndarray, **valori) -> None:
        for nome, (tipo, iniziale) in CAMPI.items():
            vettore = getattr(self, nome)
            setattr(self, nome, np.append(vettore, np.asarray(valori.get(nome, iniziale), dtype=tipo)))
        self.memoria = np.hstack([self.memoria, np.zeros((self.memoria.shape[0], 1))])
        self.memoria_causa = np.hstack([self.memoria_causa, np.full((self.memoria_causa.shape[0], 1), -1, dtype=np.int64)])
        self.z = z[None, :] if self.z.size == 0 else np.vstack([self.z, z])

    def tieni(self, maschera: np.ndarray) -> None:
        """Rimuove i veicoli per cui la maschera è falsa."""
        for nome in CAMPI:
            setattr(self, nome, getattr(self, nome)[maschera])
        self.memoria = self.memoria[:, maschera]
        self.memoria_causa = self.memoria_causa[:, maschera]
        self.z = self.z[maschera]


def tabella_tipi(cfg_veicoli: dict) -> tuple[list[str], dict[str, np.ndarray]]:
    """Trasforma la configurazione dei tipi di veicolo in vettori indicizzabili per tipo."""
    nomi = list(cfg_veicoli)
    def colonna(chiave, scala=1.0):
        return np.array([cfg_veicoli[n][chiave] * scala for n in nomi], dtype=float)
    return nomi, {
        "lung": colonna("lunghezza"), "larghezza": colonna("larghezza"),
        "v_max": colonna("velocita_max_kmh", 1 / 3.6), "a_max": colonna("accelerazione_max"),
        "b_conf": colonna("frenata_confortevole"), "b_emerg": colonna("frenata_emergenza"),
    }
