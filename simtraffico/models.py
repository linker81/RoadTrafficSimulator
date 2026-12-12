"""Modelli di guida pubblicati su cui si basa il simulatore.

* IDM (Intelligent Driver Model, Treiber et al. 2000) per il moto longitudinale;
* MOBIL (Kesting et al. 2007) per il cambio corsia;
* accettazione del varco (gap acceptance) per i nodi.

Sono funzioni pure, vettoriali con NumPy, senza stato: il motore le applica
a tutti i veicoli insieme e i test le verificano una per una.
"""

from __future__ import annotations

import numpy as np

ESPONENTE_IDM = 4.0


def idm_libera(v, v0, a, b):
    """Accelerazione a strada libera: tende alla velocità desiderata v0.

    Sopra v0 si rallenta, ma mai più della frenata confortevole b."""
    return np.maximum(a * (1.0 - (v / v0) ** ESPONENTE_IDM), -b)


def idm_interazione(v, distanza, dv, T, s0, a, b):
    """Termine di frenata dell'IDM verso un ostacolo davanti (valore <= 0).

    ``distanza`` è lo spazio libero dall'ostacolo, ``dv`` la velocità di
    avvicinamento (propria meno quella dell'ostacolo)."""
    s_desiderata = s0 + np.maximum(0.0, v * T + v * dv / (2.0 * np.sqrt(a * b)))
    return -a * (s_desiderata / np.maximum(distanza, 0.05)) ** 2


def idm(v, distanza, dv, v0, T, s0, a, b):
    """IDM completo: dv/dt = a [1 - (v/v0)^4 - (s*/s)^2]."""
    return idm_libera(v, v0, a, b) + idm_interazione(v, distanza, dv, T, s0, a, b)


def mobil_incentivo(guadagno_proprio, danno_nuovo_seguente, danno_vecchio_seguente, cortesia):
    """Guadagno totale di MOBIL: il proprio più quello (pesato) degli altri.

    I due «danni» sono variazioni di accelerazione (dopo - prima) dei veicoli
    che seguono nella corsia d'arrivo e in quella di partenza. Con cortesia = 0
    il conducente guarda solo a sé stesso."""
    return guadagno_proprio + cortesia * (danno_nuovo_seguente + danno_vecchio_seguente)


def mobil_sicuro(acc_nuovo_seguente, acc_propria_nuova, frenata_imposta, varco_davanti, varco_dietro, varco_minimo):
    """Vincolo di sicurezza di MOBIL: non imporre a chi segue (né a sé) una frenata
    oltre ``frenata_imposta``, e non infilarsi in varchi più corti di ``varco_minimo``."""
    return ((acc_nuovo_seguente >= -frenata_imposta) & (acc_propria_nuova >= -frenata_imposta)
            & (varco_davanti > varco_minimo) & (varco_dietro > varco_minimo))


def varco_accettato(tempo_al_conflitto, varco_critico):
    """Accettazione del varco: si entra solo se il prossimo veicolo con precedenza
    arriva al punto di conflitto dopo più del proprio varco critico."""
    return tempo_al_conflitto > varco_critico


def tempo_di_percorrenza(distanza, v, a, v_max):
    """Tempo per coprire ``distanza`` partendo da v e accelerando con a fino a v_max."""
    if distanza <= 0:
        return 0.0
    v_max = max(v_max, v, 0.5)
    spazio_accelerazione = (v_max ** 2 - v ** 2) / (2 * a)
    if distanza <= spazio_accelerazione:
        return (-v + (v * v + 2 * a * distanza) ** 0.5) / a
    return (v_max - v) / a + (distanza - spazio_accelerazione) / v_max
