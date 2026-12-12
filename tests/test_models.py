"""Test dei modelli di guida: IDM, MOBIL, accettazione del varco (RNF-06)."""

import numpy as np
import pytest

from simtraffico import models

V0, T, S0, A, B = 30.0, 1.5, 2.0, 1.5, 2.0


def test_idm_strada_libera_accelera_fino_alla_velocita_desiderata():
    assert models.idm(0.0, np.inf, 0.0, V0, T, S0, A, B) == pytest.approx(A)
    assert models.idm(V0, np.inf, 0.0, V0, T, S0, A, B) == pytest.approx(0.0)
    assert models.idm(1.2 * V0, np.inf, 0.0, V0, T, S0, A, B) < 0


def test_idm_sopra_il_limite_non_frena_oltre_la_frenata_confortevole():
    assert models.idm_libera(3 * V0, V0, A, B) == pytest.approx(-B)


def test_idm_distanza_di_equilibrio():
    v = 20.0
    equilibrio = (S0 + v * T) / np.sqrt(1 - (v / V0) ** 4)
    assert models.idm(v, equilibrio, 0.0, V0, T, S0, A, B) == pytest.approx(0.0, abs=1e-9)
    assert models.idm(v, 0.5 * equilibrio, 0.0, V0, T, S0, A, B) < 0
    assert models.idm(v, 2.0 * equilibrio, 0.0, V0, T, S0, A, B) > 0


def test_idm_frena_di_piu_se_ci_si_avvicina():
    fermo = models.idm(20.0, 50.0, 0.0, V0, T, S0, A, B)
    in_avvicinamento = models.idm(20.0, 50.0, 10.0, V0, T, S0, A, B)
    assert in_avvicinamento < fermo


def test_idm_da_fermo_dietro_a_un_ostacolo_non_parte():
    assert models.idm(0.0, S0, 0.0, V0, T, S0, A, B) == pytest.approx(0.0)


def test_idm_distacco_ridotto_segue_piu_da_vicino():
    """Il furbetto (T = 0,6 s) accetta distanze a cui il ligio (T = 1,5 s) frena."""
    assert models.idm(25.0, 25.0, 0.0, 40.0, 0.6, S0, A, B) > 0 > models.idm(25.0, 25.0, 0.0, 40.0, 1.5, S0, A, B)


def test_mobil_il_cortese_rinuncia_dove_l_egoista_cambia():
    guadagno, danno_nuovo, danno_vecchio = 0.6, -1.5, 0.2
    egoista = models.mobil_incentivo(guadagno, danno_nuovo, danno_vecchio, cortesia=0.0)
    cortese = models.mobil_incentivo(guadagno, danno_nuovo, danno_vecchio, cortesia=0.5)
    assert egoista == pytest.approx(0.6) and egoista > 0.2
    assert cortese == pytest.approx(-0.05) and cortese < 0.2


def test_mobil_vincolo_di_sicurezza():
    assert models.mobil_sicuro(-1.0, 0.0, 2.0, 10.0, 10.0, 1.0)
    assert not models.mobil_sicuro(-3.0, 0.0, 2.0, 10.0, 10.0, 1.0)      # frenata imposta eccessiva
    assert models.mobil_sicuro(-3.0, 0.0, 4.0, 10.0, 10.0, 1.0)          # il furbetto la accetta
    assert not models.mobil_sicuro(0.0, 0.0, 2.0, 10.0, 0.5, 1.0)        # varco dietro troppo corto
    assert not models.mobil_sicuro(0.0, -5.0, 2.0, 10.0, 10.0, 1.0)      # dovrei inchiodare io


def test_accettazione_del_varco():
    assert models.varco_accettato(6.0, 5.5)
    assert not models.varco_accettato(4.0, 5.5)
    assert models.varco_accettato(4.0, 2.5)          # varco critico da furbetto


def test_tempo_di_percorrenza():
    assert models.tempo_di_percorrenza(0.0, 5.0, 1.5, 10.0) == 0.0
    assert models.tempo_di_percorrenza(8.0, 0.0, 1.0, 10.0) == pytest.approx(4.0)        # s = a t² / 2
    assert models.tempo_di_percorrenza(100.0, 10.0, 1.0, 10.0) == pytest.approx(10.0)    # velocità costante
    assert models.tempo_di_percorrenza(100.0, 0.0, 2.0, 10.0) == pytest.approx(5.0 + 75.0 / 10.0)
