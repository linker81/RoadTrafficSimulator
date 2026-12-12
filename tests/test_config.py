"""Test di configurazione, profili e domanda."""

import numpy as np
import pytest

from simtraffico import config
from simtraffico.demand import Domanda
from simtraffico.drivers import N_Z, parametri_conducente
from simtraffico.network import Rete
from simtraffico.vehicles import tabella_tipi


def test_sovrascritture_da_riga_di_comando():
    extra = config.da_riga_di_comando(["popolazione.quota_furbetti=0.3", "incidenti.durata_blocco=0",
                                       "scenario.regolazione=semaforo"])
    cfg = config.carica("incrocio", extra)
    assert cfg["popolazione"]["quota_furbetti"] == 0.3
    assert cfg["incidenti"]["durata_blocco"] == 0
    assert cfg["scenario"]["regolazione"] == "semaforo"
    assert cfg["simulazione"]["passo"] == 0.1                      # il resto resta ai valori predefiniti


@pytest.mark.parametrize("voce", ["popolazione.quota_furbetti=1.5", "simulazione.passo=2",
                                  "incidenti.durata_blocco=5000", "popolazione.solo_comportamento=clacson"])
def test_valori_fuori_intervallo_sono_rifiutati(voce):
    with pytest.raises(config.ErroreConfigurazione):
        config.carica("rettilineo", config.da_riga_di_comando([voce]))


def test_scenario_inesistente():
    with pytest.raises(config.ErroreConfigurazione):
        config.carica("autostrada_del_sole")


def test_default_della_sezione_7():
    cfg = config.carica("rettilineo")
    assert cfg["popolazione"]["composizione"] == {"auto": 0.75, "moto": 0.08, "furgone": 0.10, "camion": 0.05, "autobus": 0.02}
    assert (cfg["simulazione"]["durata"], cfg["simulazione"]["riscaldamento"]) == (3600, 600)
    assert cfg["incidenti"] == {"durata_blocco": 300, "soglia_ttc": 1.5, "soglia_pet": 1.0, "soglia_frenata": 4.0}
    assert cfg["veicoli"]["camion"]["velocita_max_kmh"] == 80


def test_profili_ligio_e_furbetto():
    cfg = config.carica("rettilineo")
    z = np.zeros(N_Z)
    ligio = parametri_conducente(cfg, False, z, [])
    furbo = parametri_conducente(cfg, True, z, [])
    assert ligio["T"] == pytest.approx(1.5) and furbo["T"] == pytest.approx(0.6)
    assert ligio["cortesia"] == 0.5 and furbo["cortesia"] == 0.0
    assert ligio["freccia"] and not furbo["freccia"]
    assert not ligio["sorpasso_dx"] and furbo["sorpasso_dx"]
    assert furbo["fatt_vel"] == pytest.approx(1.25)
    assert ligio["ritardo"] == furbo["ritardo"] == 10              # stesso tempo di reazione: tutti imperfetti


def test_intensita_interpola_tra_i_profili():
    cfg = config.carica("rettilineo", {"popolazione": {"intensita": 0.5}})
    furbo = parametri_conducente(cfg, True, np.zeros(N_Z), [])
    assert furbo["T"] == pytest.approx(1.05)
    assert furbo["fatt_vel"] == pytest.approx(1.125)


def test_ogni_comportamento_si_spegne_da_solo():
    cfg = config.carica("rettilineo", {"popolazione": {"comportamenti": {"distanza": False}}})
    furbo = parametri_conducente(cfg, True, np.zeros(N_Z), [])
    assert furbo["T"] == pytest.approx(1.5) and furbo["fatt_vel"] == pytest.approx(1.25)
    cfg = config.carica("rettilineo", {"popolazione": {"solo_comportamento": "velocita"}})
    furbo = parametri_conducente(cfg, True, np.zeros(N_Z), [])
    assert furbo["fatt_vel"] == pytest.approx(1.25) and furbo["T"] == pytest.approx(1.5) and furbo["freccia"]


def test_variabilita_individuale():
    cfg = config.carica("rettilineo")
    z = np.zeros(N_Z)
    z[0] = 1.0
    assert parametri_conducente(cfg, False, z, [])["T"] == pytest.approx(1.5 * 1.1)


def test_classe_di_instradamento_solo_se_la_rete_lo_prevede():
    cfg = config.carica("immissione")
    z = np.zeros(N_Z)
    assert parametri_conducente(cfg, True, z, ["uso_emergenza"])["classe"] == 1
    assert parametri_conducente(cfg, False, z, ["uso_emergenza"])["classe"] == 0
    assert parametri_conducente(cfg, True, z, [])["classe"] == 0


def _domanda(quota, seme=3):
    cfg = config.carica("immissione", {"popolazione": {"quota_furbetti": quota}, "simulazione": {"seme": seme}})
    rete = Rete(cfg["scenario"])
    nomi, _ = tabella_tipi(cfg["veicoli"])
    return Domanda(cfg, rete, nomi, np.random.default_rng(np.random.SeedSequence(seme).spawn(3)[0]))


def test_numeri_casuali_comuni_stessi_arrivi_per_ogni_quota():
    a, b = _domanda(0.0), _domanda(0.6)
    for x, y in zip(a.arrivi, b.arrivi):
        for campo in ("t", "tipo", "dest", "u", "z"):
            assert np.array_equal(x[campo], y[campo])


def test_arrivi_di_poisson_con_il_flusso_richiesto():
    d = _domanda(0.0)
    tangenziale = d.arrivi[0]["t"]
    assert len(tangenziale) == pytest.approx(2600, rel=0.06)       # 2.600 veic/h per un'ora
    intervalli = np.diff(tangenziale)
    assert intervalli.std() == pytest.approx(intervalli.mean(), rel=0.1)   # esponenziali: media = dev. std


def test_profilo_personalizzato_da_config():
    import copy
    base = config.carica("rettilineo")
    prudente = copy.deepcopy(base["profili"]["ligio"])
    prudente["distanza"]["distacco"] = 2.2
    cfg = config.carica("rettilineo", {
        "profili": {"prudente": prudente},
        "popolazione": {"profilo_base": "prudente"},
    })
    assert parametri_conducente(cfg, False, np.zeros(N_Z), [])["T"] == pytest.approx(2.2)
    with pytest.raises(config.ErroreConfigurazione):
        config.carica("rettilineo", {"popolazione": {"profilo_base": "inesistente"}})
