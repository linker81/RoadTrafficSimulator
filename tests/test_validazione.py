"""Criteri di accettazione della sezione 12: prima di credere ai risultati sui furbetti,
il simulatore deve riprodurre un traffico plausibile con soli conducenti ligi."""

import numpy as np
import pytest

from simtraffico import config
from simtraffico.engine import Simulazione

from conftest import SOLO_AUTO

UNA_CORSIA = {
    "nome": "una corsia", "limite_kmh": 130,
    "tratti": [{"id": "strada", "corsie": 1, "geometria": [[0, 0], [3000, 0]]}],
    "connessioni": [],
    "ingressi": [{"nome": "ovest", "tratto": "strada", "flusso": 1000, "destinazioni": {"est": 1.0}}],
    "uscite": [{"nome": "est", "tratto": "strada"}],
}


def simulazione_su(scenario: dict, **sovrascritture) -> Simulazione:
    cfg = config.carica("rettilineo", sovrascritture)
    cfg["scenario"] = scenario
    return Simulazione(cfg)


@pytest.mark.parametrize("scenario", ["rettilineo", "immissione", "uscita", "restringimento_2_1", "incrocio", "rotonda"])
def test_traffico_di_soli_ligi_senza_incidenti(simula, scenario):
    sim, r = simula(scenario, durata=900, riscaldamento=0)
    assert r["incidenti"] == 0
    assert r["veicoli_usciti"] > 50


@pytest.mark.parametrize("regolazione", ["destra", "semaforo"])
def test_incrocio_destra_e_semaforo_soli_ligi_senza_incidenti(regolazione):
    cfg = config.carica("incrocio", {
        "scenario": {"regolazione": regolazione},
        "simulazione": {"durata": 600, "riscaldamento": 0},
    })
    r = Simulazione(cfg).esegui()
    assert r["incidenti"] == 0
    assert r["veicoli_usciti"] > 50


def test_soli_ligi_senza_incidenti_anche_in_forte_congestione(simula):
    sim, r = simula("restringimento_3_2", durata=900, riscaldamento=0, domanda={"fattore": 1.5})
    assert r["incidenti"] == 0


def test_capacita_di_una_corsia(simula):
    """Flusso massimo di una corsia autostradale di sole auto: circa 1.800-2.200 veic/h."""
    scenario = dict(UNA_CORSIA, ingressi=[dict(UNA_CORSIA["ingressi"][0], flusso=3000)])
    sim = simulazione_su(scenario, simulazione={"durata": 1500, "riscaldamento": 300},
                         popolazione={"composizione": SOLO_AUTO})
    throughput = sim.esegui()["throughput"]
    assert 1700 <= throughput <= 2200


def _anello(n_veicoli: int, secondi: float = 240.0) -> tuple[float, float]:
    """n veicoli su un anello chiuso di 1 km: restituisce (flusso veic/h, dev. std delle velocità)."""
    scenario = {
        "nome": "anello di prova", "limite_kmh": 100,
        "tratti": [{"id": "anello", "corsie": 1, "arco": {"centro": [0, 0], "raggio": 159.155, "da_gradi": 0, "a_gradi": 360}},
                   {"id": "via", "corsie": 1, "geometria": [[159.155, 0], [400, 0]]}],
        "connessioni": [{"da": "anello.0", "partenza": 999.0, "a": "via.0"}],
        "ingressi": [{"nome": "nessuno", "tratto": "via", "flusso": 1e-6, "destinazioni": {"via": 1.0}}],
        "uscite": [{"nome": "via", "tratto": "via"}],
    }
    sim = simulazione_su(scenario, popolazione={"composizione": SOLO_AUTO})
    k = sim.rete.per_nome["anello.0"]
    sim.rete.succ[:, k, :], sim.rete.s_usc[:, k, :] = k, np.inf      # anello chiuso: nessuno esce
    for i in range(n_veicoli):
        sim.aggiungi_veicolo("anello.0", s=5.0 + i * 1000.0 / n_veicoli, v=5.0)
    velocita = []
    for passo in range(int(secondi / sim.dt)):
        sim.passo()
        if passo * sim.dt > secondi / 2:
            velocita.append(sim.veicoli.v.copy())
    assert not sim.sicurezza.incidenti
    velocita = np.array(velocita)
    return n_veicoli * velocita.mean() * 3.6, float(velocita.std())


def test_relazione_flusso_densita():
    """Il flusso cresce con la densità fino a un massimo e poi cala."""
    flussi = {densita: _anello(densita)[0] for densita in (8, 20, 60, 110)}
    assert flussi[8] < flussi[20]
    assert flussi[110] < flussi[60] or flussi[110] < flussi[20]
    assert max(flussi.values()) > 1400
    assert flussi[110] < 0.8 * max(flussi.values())


def test_conservazione_dei_veicoli(simula):
    """Veicoli entrati = usciti + presenti + rimossi per incidente."""
    for quota in (0.0, 0.5):
        sim, r = simula("restringimento_2_1", durata=900, popolazione={"quota_furbetti": quota})
        assert r["entrati"] == r["usciti_totali"] + r["presenti"] + r["rimossi_per_incidente"]
        assert r["entrati"] + sim.domanda.in_attesa(sim.t) == sum(len(a["t"]) for a in sim.domanda.arrivi)


def test_riproducibilita(simula):
    """Stessa configurazione e stesso seme: risultati identici (RNF-01)."""
    extra = {"popolazione": {"quota_furbetti": 0.3}, "simulazione": {"seme": 7}}
    _, a = simula("immissione", durata=400, **extra)
    _, b = simula("immissione", durata=400, **extra)
    assert a == b or all(x == y or (x != x and y != y) for x, y in zip(a.values(), b.values()))
    _, c = simula("immissione", durata=400, popolazione={"quota_furbetti": 0.3}, simulazione={"seme": 8})
    assert c["tempo_medio"] != a["tempo_medio"]


def test_dimezzando_il_passo_le_metriche_cambiano_poco(simula):
    """Passo 0,1 s contro 0,05 s: differenze sotto il 5%."""
    esiti = [simula("rettilineo", durata=600, simulazione={"passo": passo, "seme": 2},
                    conducente={"errore_stima": 0.0})[1] for passo in (0.1, 0.05)]
    for metrica in ("throughput", "tempo_medio", "velocita_media_kmh"):
        assert esiti[1][metrica] == pytest.approx(esiti[0][metrica], rel=0.05)


def test_veicolo_isolato_raggiunge_la_velocita_desiderata():
    sim = simulazione_su(UNA_CORSIA, domanda={"fattore": 1e-9})
    sim.aggiungi_veicolo("strada.0", s=10.0, v=0.0)
    for _ in range(int(80 / sim.dt)):
        sim.passo()
    assert sim.veicoli.v[0] == pytest.approx(130 / 3.6, rel=0.02)


def test_veicolo_isolato_si_ferma_allo_stop_senza_superare_la_linea():
    cfg = config.carica("incrocio", {"domanda": {"fattore": 1e-9}})
    sim = Simulazione(cfg)
    k = sim.rete.per_nome["nord_in.0"]
    linea = sim.rete.fine[0, k]
    sim.aggiungi_veicolo("nord_in.0", s=100.0, v=12.0, destinazione="sud")
    minima, s_alla_minima, passato = np.inf, 0.0, False
    for _ in range(int(60 / sim.dt)):
        sim.passo()
        V = sim.veicoli
        if V.n == 0 or V.corsia[0] != k:
            passato = True
            break
        assert V.s[0] < linea, "ha superato la linea d'arresto senza via libera"
        if V.v[0] < minima:
            minima, s_alla_minima = V.v[0], V.s[0]
    assert minima < 0.5, "il veicolo ligio deve fermarsi allo stop"
    assert linea - s_alla_minima < 4.0, "deve fermarsi a ridosso della linea"
    assert passato, "dopo lo stop deve ripartire"


def test_il_furbetto_non_si_ferma_allo_stop_se_la_strada_e_libera():
    sim = Simulazione(config.carica("incrocio", {"domanda": {"fattore": 1e-9}}))
    k = sim.rete.per_nome["nord_in.0"]
    sim.aggiungi_veicolo("nord_in.0", s=100.0, v=12.0, destinazione="sud", furbetto=True)
    minima = np.inf
    for _ in range(int(40 / sim.dt)):
        sim.passo()
        if sim.veicoli.n and sim.veicoli.corsia[0] == k:
            minima = min(minima, sim.veicoli.v[0])
    assert minima > 1.0


def test_semaforo_il_ligio_si_ferma_col_rosso():
    cfg = config.carica("incrocio", {"domanda": {"fattore": 1e-9}, "scenario": {"regolazione": "semaforo"}})
    sim = Simulazione(cfg)
    k = sim.rete.per_nome["nord_in.0"]          # fase 1: rosso nei primi 34 s del ciclo
    sim.aggiungi_veicolo("nord_in.0", s=120.0, v=12.0, destinazione="sud")
    for _ in range(int(25 / sim.dt)):
        sim.passo()
    V = sim.veicoli
    assert V.corsia[0] == k and V.v[0] < 0.2 and V.s[0] < sim.rete.fine[0, k]
    for _ in range(int(30 / sim.dt)):           # col verde riparte
        sim.passo()
    assert sim.veicoli.n == 0 or sim.veicoli.corsia[0] != k


def test_tamponamento_fisico_viene_rilevato_e_blocca_la_corsia():
    """Un incidente è una sovrapposizione di sagome, e i veicoli coinvolti restano sul posto."""
    sim = simulazione_su(UNA_CORSIA, domanda={"fattore": 1e-9}, incidenti={"durata_blocco": 50})
    sim.aggiungi_veicolo("strada.0", s=500.0, v=0.0)
    sim.aggiungi_veicolo("strada.0", s=494.0, v=30.0)        # a 1,5 m dalla coda: urto inevitabile
    for _ in range(int(10 / sim.dt)):
        sim.passo()
    assert len(sim.sicurezza.incidenti) == 1
    assert sim.sicurezza.incidenti[0]["tipo"] == "tamponamento"
    assert sim.veicoli.n == 2 and sim.veicoli.incid.all() and (sim.veicoli.v == 0).all()
    for _ in range(int(50 / sim.dt)):
        sim.passo()
    assert sim.veicoli.n == 0 and sim.misure.rimossi == 2


def test_prestazioni_un_ora_con_500_veicoli_in_meno_di_60_secondi():
    """RNF-02, verificato su un minuto simulato con 500 veicoli presenti (poi riportato all'ora)."""
    import time
    cfg = config.carica("rettilineo", {"domanda": {"fattore": 1e-9}})
    cfg["scenario"]["limite_kmh"] = 50
    sim = Simulazione(cfg)
    for corsia in range(3):
        for i in range(167):
            sim.aggiungi_veicolo(f"strada.{corsia}", s=20.0 + 17.0 * i, v=10.0, furbetto=i % 3 == 0)
    inizio, presenti = time.perf_counter(), []
    for _ in range(int(60 / sim.dt)):
        sim.passo()
        presenti.append(sim.veicoli.n)
    per_ora = (time.perf_counter() - inizio) * 60 * 500 / np.mean(presenti)
    assert np.mean(presenti) > 400
    assert per_ora < 60, f"un'ora simulata con 500 veicoli richiederebbe {per_ora:.0f} s"
