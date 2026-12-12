"""Test della rete: costruzione degli scenari, instradamento, conflitti, precedenze, semaforo."""

import pytest

from simtraffico import config
from simtraffico.network import GIALLO, ROSSO, VERDE, Rete


def rete(scenario, **scenario_extra):
    return Rete(config.carica(scenario, {"scenario": scenario_extra})["scenario"])


@pytest.mark.parametrize("scenario", config.SCENARI)
def test_tutti_gli_scenari_si_costruiscono_e_ogni_ingresso_raggiunge_le_sue_destinazioni(scenario):
    r = rete(scenario)
    assert len(config.SCENARI) == 7
    for ingresso in r.ingressi:
        assert ingresso.corsie
        for dest in ingresso.destinazioni:
            assert min(r.costo[0, c, dest] for c in ingresso.corsie) < float("inf")


def test_uscita_chi_e_a_sinistra_deve_spostarsi_a_destra_prima_dello_svincolo():
    r = rete("uscita")
    destra, sinistra = r.per_nome["carreggiata.0"], r.per_nome["carreggiata.1"]
    uscita, dritto = r.destinazioni.index("uscita"), r.destinazioni.index("est")
    assert r.costo[0, destra, uscita] == 0 and r.costo[0, sinistra, uscita] == 1
    assert r.dir_obbl[0, sinistra, uscita] == -1
    assert r.s_lim[0, sinistra, uscita] == pytest.approx(2000)
    assert r.s_usc[0, destra, uscita] == pytest.approx(2000)
    assert r.costo[0, sinistra, dritto] == 0 and r.dir_obbl[0, sinistra, dritto] == 0


def test_immissione_la_corsia_di_emergenza_esiste_solo_per_chi_la_usa():
    r = rete("immissione")
    accelerazione = r.per_nome["carreggiata.0"]
    est = r.destinazioni.index("est")
    assert r.richieste == ["uso_emergenza"]
    assert r.fine[0, accelerazione] == pytest.approx(1200) and r.fine[1, accelerazione] == pytest.approx(1500)
    assert r.s_lim[0, accelerazione, est] == pytest.approx(1200)
    assert r.s_lim[1, accelerazione, est] == pytest.approx(1500)
    assert r.dir_obbl[0, accelerazione, est] == 1                       # obbligo di spostarsi a sinistra


def test_restringimenti_la_corsia_di_sinistra_finisce():
    for nome, chiusa in (("restringimento_2_1", "strada.1"), ("restringimento_3_2", "strada.2")):
        r = rete(nome)
        k = r.per_nome[chiusa]
        assert r.dir_obbl[0, k, 0] == -1 and r.s_lim[0, k, 0] == pytest.approx(2000)


def _conflitto(r, nome_a, nome_b):
    a, b = r.per_nome[nome_a], r.per_nome[nome_b]
    for cf in r.conflitti:
        if (cf.corsia_a, cf.corsia_b) == (a, b):
            return cf.vince == 1
        if (cf.corsia_a, cf.corsia_b) == (b, a):
            return cf.vince == 2
    raise AssertionError(f"nessun conflitto tra {nome_a} e {nome_b}")


def test_incrocio_con_stop_la_secondaria_cede_e_chi_svolta_a_sinistra_cede_a_chi_viene_di_fronte():
    r = rete("incrocio")
    assert sum(cf.tipo != "sfioramento" for cf in r.conflitti) == 28
    assert sum(cf.tipo == "sfioramento" for cf in r.conflitti) == 4
    # la principale (est-ovest) vince sulla secondaria con lo stop
    assert _conflitto(r, "est_in.0>ovest_out.0", "nord_in.0>sud_out.0")
    assert _conflitto(r, "ovest_in.0>est_out.0", "sud_in.0>ovest_out.0")
    # sulla principale, chi svolta a sinistra cede a chi arriva di fronte
    assert _conflitto(r, "ovest_in.0>est_out.0", "est_in.0>sud_out.0")
    controllate = {r.corsie[c.a].nome for c in r.connessioni if c.controllata}
    assert "nord_in.0>sud_out.0" in controllate and "est_in.0>sud_out.0" in controllate
    assert "est_in.0>ovest_out.0" not in controllate


def test_incrocio_con_precedenza_a_destra():
    r = rete("incrocio", regolazione="destra")
    # chi viene da nord è alla destra di chi viene da est (che viaggia verso ovest)
    assert _conflitto(r, "nord_in.0>sud_out.0", "est_in.0>ovest_out.0")
    assert _conflitto(r, "est_in.0>ovest_out.0", "sud_in.0>nord_out.0")


def test_incrocio_con_semaforo_fasi_alternate():
    r = rete("incrocio", regolazione="semaforo")
    assert r.fase_corsia[r.per_nome["est_in.0"]] == 0 and r.fase_corsia[r.per_nome["nord_in.0"]] == 1
    stati = [tuple(s[0] for s in r.stato_semaforo(t)) for t in (5, 31, 40, 62)]
    assert stati == [(VERDE, ROSSO), (GIALLO, ROSSO), (ROSSO, VERDE), (ROSSO, GIALLO)]
    for t in range(0, 64):                               # mai verde (o giallo) insieme
        a, b = (s[0] for s in r.stato_semaforo(t))
        assert ROSSO in (a, b)


def test_regolazione_sconosciuta_e_un_errore():
    with pytest.raises(ValueError):
        rete("incrocio", regolazione="vigile")


def test_rotonda_chi_entra_cede_all_anello_e_il_taglio_e_riservato():
    r = rete("rotonda")
    assert r.giro[r.per_nome["anello.0"]] == pytest.approx(109.9, abs=0.3)
    assert _conflitto(r, "anello.0", "est_in.0>anello.0")
    assert _conflitto(r, "anello.0", "anello.1>nord_out.0")            # chi taglia dall'interno cede
    interna, est = r.per_nome["anello.1"], r.destinazioni.index("est")
    assert r.costo[0, interna, est] == 1 and r.costo[1, interna, est] == 0
    assert r.richieste == ["taglio_rotonda"]
