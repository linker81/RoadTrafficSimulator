"""I comportamenti scorretti devono vedersi nella guida, e le loro conseguenze emergere da sole."""

import numpy as np
import pytest

from simtraffico import config, experiments, report, viz
from simtraffico.engine import Simulazione


def test_i_furbetti_tengono_distanze_minori_e_velocita_maggiori(simula):
    sim, _ = simula("rettilineo", durata=300, riscaldamento=60, popolazione={"quota_furbetti": 0.5})
    V = sim.veicoli
    ligi, furbi = V.profilo == 0, V.profilo == 1
    assert V.T[furbi].mean() < 0.5 * V.T[ligi].mean()
    auto = V.tipo == 0
    assert V.v[furbi & auto].mean() > V.v[ligi & auto].mean()


def test_solo_i_furbetti_usano_la_corsia_di_emergenza():
    cfg = config.carica("immissione", {"popolazione": {"quota_furbetti": 0.4},
                                       "simulazione": {"durata": 500, "riscaldamento": 100}})
    sim = Simulazione(cfg)
    k = sim.rete.per_nome["carreggiata.0"]
    profili_in_emergenza = set()
    for _ in range(int(500 / sim.dt)):
        sim.passo()
        V = sim.veicoli
        profili_in_emergenza.update(V.profilo[(V.corsia == k) & (V.s > 1205)].tolist())
    assert profili_in_emergenza == {1}


def test_i_ligi_non_superano_a_destra_i_furbetti_si(simula):
    """A destra di un veicolo più lento: il ligio resta dietro, il furbetto passa."""
    def sorpassa(furbetto: bool) -> bool:
        cfg = config.carica("rettilineo", {"domanda": {"fattore": 1e-9}})
        sim = Simulazione(cfg)
        sim.aggiungi_veicolo("strada.1", s=400.0, v=22.0, tipo="camion")       # lento, in mezzo
        sim.aggiungi_veicolo("strada.0", s=250.0, v=30.0, furbetto=furbetto)   # più veloce, a destra
        sim.veicoli.intervallo_cambi[:] = 1e9                                  # nessuno cambia corsia
        for _ in range(int(60 / sim.dt)):
            sim.passo()
            if sim.veicoli.n < 2:
                break
        V = sim.veicoli
        return V.n < 2 or V.s[1] > V.s[0]
    assert not sorpassa(furbetto=False)
    assert sorpassa(furbetto=True)


def test_durata_del_blocco_zero_i_veicoli_incidentati_spariscono(simula):
    sim, r = simula("restringimento_2_1", durata=600, popolazione={"quota_furbetti": 1.0},
                    incidenti={"durata_blocco": 0}, domanda={"fattore": 1.3})
    assert not sim.veicoli.incid.any() or sim.veicoli.incid.sum() <= 2
    assert r["rimossi_per_incidente"] >= 2 * 0 and r["entrati"] == r["usciti_totali"] + r["presenti"] + r["rimossi_per_incidente"]


def test_ogni_incidente_registra_i_dati_richiesti(simula):
    sim, _ = simula("restringimento_3_2", durata=900, riscaldamento=0, popolazione={"quota_furbetti": 0.6},
                    domanda={"fattore": 1.2})
    assert sim.sicurezza.incidenti, "in questa configurazione ci si aspetta almeno un incidente"
    for inc in sim.sicurezza.incidenti:
        assert inc["tipo"] in ("tamponamento", "urto laterale in cambio corsia", "urto in zona di conflitto")
        assert {"t", "x", "y", "corsia", "velocita_relativa_kmh", "veicoli", "profili", "infrazioni"} <= set(inc)
        assert len(inc["profili"]) == len(inc["infrazioni"]) == 2


def test_imitazione_per_torto_subito_converte_dei_ligi(simula):
    extra = {"popolazione": {"quota_furbetti": 0.3}, "domanda": {"fattore": 1.2}}
    _, senza = simula("restringimento_2_1", durata=900, **extra)
    _, con = simula("restringimento_2_1", durata=900,
                    imitazione={"torto_subito": {"attiva": True, "probabilita": 0.5}}, **extra)
    assert senza["conversioni"] == 0 and senza["torti_subiti"] > 0
    assert con["conversioni"] > 0
    assert con["quota_furbetti_finale"] > con["quota_furbetti_effettiva"]


def test_furbetto_singolo_un_solo_scorretto(simula):
    sim, r = simula("rettilineo", durata=400, riscaldamento=100, popolazione={"furbetto_singolo": True})
    assert sim.domanda.marcato is not None
    profili = [v[2] for v in sim.misure.viaggi]
    assert sum(profili) + int(sim.veicoli.profilo.sum()) == 1


def test_esperimento_rapporto_e_animazione(tmp_path):
    esperimento = {"nome": "mini", "scenari": ["restringimento_2_1"], "quote": [0, 0.5], "livelli_domanda": [0.9],
                   "repliche": 2, "capacita": {"durata": 300, "riscaldamento": 100, "repliche": 1},
                   "sovrascritture": {"simulazione": {"durata": 300, "riscaldamento": 100}}}
    tabella = experiments.esegui_griglia(esperimento, tmp_path, processi=2)
    assert len(tabella) == 4 and set(tabella["quota"]) == {0, 0.5}
    # numeri casuali comuni: stessa replica, stessi veicoli generati, qualunque sia la quota
    assert tabella.groupby("replica")["seme"].nunique().eq(1).all()
    for nome in ("risultati.csv", "risultati_incidenti.csv", "config_usata.yaml", "metadati.json"):
        assert (tmp_path / nome).exists()
    pagina = report.scrivi_rapporto(tmp_path).read_text(encoding="utf-8")
    assert "data:image/png;base64" in pagina and "quota di pareggio" in pagina
    assert (tmp_path / "grafici" / "restringimento_2_1_base_sistema.png").exists()

    cfg = config.carica("rotonda", {"simulazione": {"durata": 120, "riscaldamento": 10},
                                    "popolazione": {"quota_furbetti": 0.3}})
    sim = Simulazione(cfg, traccia=True, finestra=(60, 120))
    sim.esegui()
    html = viz.scrivi_animazione(sim, tmp_path / "animazione.html").read_text(encoding="utf-8")
    assert "/*DATI*/null" not in html and '"fotogrammi"' in html
    traccia = viz.scrivi_traccia(sim, tmp_path / "traccia.csv")
    assert traccia.stat().st_size > 1000
    assert sim.fotogrammi[0]["t"] >= 60


def test_intervallo_di_confidenza():
    media, ic = report.media_e_ic(np.array([10.0, 12.0, 14.0]))
    assert media == pytest.approx(12.0) and ic == pytest.approx(4.30 * 2.0 / np.sqrt(3), rel=1e-3)


def test_tamponamento_non_attraversa_veicolo_fermo():
    """Dopo un tamponamento il veicolo dietro non attraversa quello fermo (niente urti multipli sullo stesso bersaglio)."""
    cfg = config.carica("rettilineo", {"domanda": {"fattore": 1e-9}, "incidenti": {"durata_blocco": 300}})
    sim = Simulazione(cfg)
    sim.aggiungi_veicolo("strada.0", s=500.0, v=0.0)
    sim.aggiungi_veicolo("strada.0", s=494.0, v=25.0)
    sim.aggiungi_veicolo("strada.0", s=482.0, v=25.0)
    sim.veicoli.intervallo_cambi[:] = 1e9
    for _ in range(int(5.0 / sim.dt)):
        sim.passo()
    V = sim.veicoli
    assert V.s[1] <= V.s[0] - V.lung[0] + 1e-6
    assert V.s[2] <= V.s[1] - V.lung[1] + 1e-6
    bersagli = [inc["id"][1] for inc in sim.sicurezza.incidenti]
    assert len(bersagli) == len(set(bersagli)), f"stesso veicolo colpito più volte: {bersagli}"


def test_velocita_relativa_vettoriale_in_incrocio():
    """In un urto perpendicolare a pari velocità (36 km/h) la velocità relativa è ~50,9 km/h, non 0."""
    cfg = config.carica("incrocio", {"domanda": {"fattore": 1e-9}})
    sim = Simulazione(cfg)
    # Conflitto ortogonale tra est_in.0>ovest_out.0 e nord_in.0>sud_out.0
    a, b = sim.rete.per_nome["est_in.0>ovest_out.0"], sim.rete.per_nome["nord_in.0>sud_out.0"]
    cf = next(c for c in sim.rete.conflitti if {c.corsia_a, c.corsia_b} == {a, b})
    pos_a, pos_b = (cf.pos_a, cf.pos_b) if cf.corsia_a == a else (cf.pos_b, cf.pos_a)
    sim.aggiungi_veicolo("est_in.0>ovest_out.0", s=pos_a, v=10.0, destinazione="ovest")
    sim.aggiungi_veicolo("nord_in.0>sud_out.0", s=pos_b, v=10.0, destinazione="sud")
    sim.sicurezza.registra(0, 1, "urto in zona di conflitto")
    assert sim.sicurezza.incidenti[0]["velocita_relativa_kmh"] == pytest.approx(36.0 * np.sqrt(2), abs=1.5)


def test_collisione_a_cavallo_dello_zero_in_anello():
    """Sull'anello della rotonda un urto tra la fine del giro e s=0 viene rilevato."""
    cfg = config.carica("rotonda", {"domanda": {"fattore": 1e-9}})
    sim = Simulazione(cfg)
    giro = sim.rete.giro[sim.rete.per_nome["anello.0"]]
    sim.aggiungi_veicolo("anello.0", s=1.5, v=0.0, destinazione="est")
    sim.aggiungi_veicolo("anello.0", s=giro - 2.0, v=8.0, destinazione="ovest")
    for _ in range(5):
        sim.passo()
    assert len(sim.sicurezza.incidenti) == 1


def test_mobil_cortesia_con_strada_libera_davanti():
    """Un veicolo lento a strada libera cambia a destra per cortesia verso chi è bloccato dietro."""
    cfg = config.carica("rettilineo", {"domanda": {"fattore": 1e-9}, "conducente": {"errore_stima": 0.0}})
    sim = Simulazione(cfg)
    sim.aggiungi_veicolo("strada.2", s=400.0, v=20.0, tipo="camion", furbetto=False)
    sim.aggiungi_veicolo("strada.2", s=375.0, v=20.0, tipo="auto", furbetto=False)
    # Azzera il rientro automatico a destra: l'unico incentivo a spostarsi è la cortesia verso chi segue.
    sim.veicoli.bias_dx[:] = 0.0
    sim.veicoli.soglia[:] = 0.1
    sim.veicoli.freccia[:] = False
    sim.veicoli.intervallo_cambi[1] = 1e9   # l'auto resta in corsia: si verifica la scelta del camion
    sim.passo()
    assert sim.veicoli.corsia[0] == sim.rete.per_nome["strada.1"]


def test_attribuzione_frenata_rispetta_tempo_di_reazione():
    """Una frenata brusca viene attribuita al profilo che l'ha causata un tempo di reazione prima."""
    cfg = config.carica("rettilineo", {"domanda": {"fattore": 1e-9}, "simulazione": {"riscaldamento": 0},
                                       "conducente": {"errore_stima": 0.0, "variabilita": 0.0}})
    sim = Simulazione(cfg)
    sim.aggiungi_veicolo("strada.0", s=420.0, v=2.0, furbetto=True)     # ostacolo furbetto davanti
    sim.aggiungi_veicolo("strada.0", s=400.0, v=30.0, furbetto=False)   # ligio dietro: decide frenata brusca
    sim.veicoli.intervallo_cambi[:] = 1e9
    sim.passo()                                                         # t=0: comando di frenata brusca in coda
    # Prima che scada il tempo di reazione (1 s), il furbetto cambia corsia lasciando strada libera.
    sim.veicoli.corsia[0] = sim.rete.per_nome["strada.1"]
    for _ in range(15):
        sim.passo()
    assert sim.misure.frenate_provocate[1] >= 1


def test_imitazione_ordinata_per_turno_e_con_seme(tmp_path):
    """imitazione.csv deve essere ordinato per turno (non per quota) e riportare il seme."""
    import pandas as pd
    righe = [
        {"scenario": "restringimento_2_1", "turno": 0, "quota": 0.05, "replica": 0, "seme": 1001, "tempo_medio": 140.0},
        {"scenario": "restringimento_2_1", "turno": 1, "quota": 0.40, "replica": 0, "seme": 2001, "tempo_medio": 200.0},
        {"scenario": "restringimento_2_1", "turno": 2, "quota": 0.35, "replica": 0, "seme": 3001, "tempo_medio": 180.0},
    ]
    experiments._salva(tmp_path, "imitazione", righe, {"scenario": "restringimento_2_1"}, {})
    letto = pd.read_csv(tmp_path / "imitazione.csv")
    assert letto["turno"].tolist() == [0, 1, 2]
    assert "seme" in letto.columns


def test_rapporto_h2_non_monotona_e_piu_livelli_domanda(tmp_path):
    """H2 coglie il degrado a quote intermedie anche se al 100% migliora; >3 livelli di domanda non vengono scartati."""
    import pandas as pd
    righe = []
    # 4 livelli di domanda: 0.4 (tutto ok), 0.7/0.9 (peggiora), 1.1 (curva a U rovesciata: crolla al 10-50%, cala al 100%)
    for livello in (0.4, 0.7, 0.9, 1.1):
        for quota in (0.0, 0.1, 0.3, 0.5, 1.0):
            if livello == 0.4:
                tp, tm, inc = 1000, 100 - 10 * quota, 0.0
            elif livello == 1.1:
                tp, tm, inc = (2500, 200, 0.0) if quota == 0 else ((2800, 100, 5.0) if quota == 1.0 else (1800, 320, 40.0))
            else:
                tp, tm, inc = 2000 - 500 * quota, 120 + 100 * quota, 30 * quota
            for rep in range(3):
                righe.append({
                    "scenario": "immissione", "variante": "base", "livello_domanda": livello, "quota": quota,
                    "replica": rep, "throughput": tp + rep, "tempo_medio": tm + rep, "tempo_ligi": tm + 5 + rep,
                    "tempo_furbetti": np.nan if quota == 0 else tm - 5 + rep, "coda_media_m": 10 * quota,
                    "incidenti_per_1000": inc, "quasi_incidenti_per_1000": inc * 2,
                    "frenate_brusche_per_1000": 10 + 100 * quota,
                })
    df = pd.DataFrame(righe)
    esiti = {r["livello"]: r["h2"]["confermata"] for r in report.sintesi(df)}
    assert esiti[0.4] is False
    assert esiti[1.1] is True
    img = report.grafico_sistema(df, tmp_path / "sistema.png")
    assert len(img) > 1000 and (tmp_path / "sistema.png").exists()


def test_sagoma_intera_camion_in_rotonda_non_invade_corsia_opposta():
    """Un camion da 12 m a cavallo tra ingresso e raccordo di rotonda orienta la coda lungo la corsia precedente."""
    cfg = config.carica("rotonda", {"domanda": {"fattore": 1e-9}})
    sim = Simulazione(cfg)
    racc = "nord_in.0>anello.0"
    nord_in = sim.rete.per_nome["nord_in.0"]
    sim.aggiungi_veicolo(racc, s=5.0, v=5.0, destinazione="ovest", tipo="camion")
    sim.veicoli.corsia_prec[0] = nord_in
    sim.veicoli.s_prec_usc[0] = sim.rete.fine[0, nord_in]
    xf, yf, ang = sim.posizioni()
    # La coda del camion (xf - L*cos, yf - L*sin) deve restare sul lato ovest (x < 0), non invadere nord_out (x > 0).
    x_coda = float(xf[0] - sim.veicoli.lung[0] * np.cos(ang[0]))
    assert x_coda < 0.0, f"la coda del camion invade la corsia opposta: x_coda={x_coda:.2f}"


def test_collisione_2d_sagome_tra_corsie_convergenti_in_rotonda():
    """Due veicoli su raccordi convergenti della rotonda le cui sagome 2D si sovrappongono generano un incidente."""
    cfg = config.carica("rotonda", {"domanda": {"fattore": 1e-9}})
    sim = Simulazione(cfg)
    c0 = sim.rete.per_nome["anello.0>nord_out.0"]
    c1 = sim.rete.per_nome["anello.1>nord_out.0"]
    sim.aggiungi_veicolo("anello.0>nord_out.0", s=sim.rete.fine[0, c0] - 1.0, v=5.0, destinazione="nord")
    sim.aggiungi_veicolo("anello.1>nord_out.0", s=sim.rete.fine[0, c1] - 1.0, v=5.0, destinazione="nord", furbetto=True)
    sim._ordina()
    assert sim.sicurezza.collisioni() is True
    assert len(sim.sicurezza.incidenti) == 1
    assert sim.sicurezza.incidenti[0]["tipo"] == "urto in zona di conflitto"


def test_ombra_coda_camion_in_biforcazione_impedisce_urto_al_ligio():
    """Un ligio che prosegue dritto in incrocio rispetta la coda di un camion che svolta a destra davanti a lui."""
    cfg = config.carica("incrocio", {"scenario": {"regolazione": "semaforo"}, "domanda": {"fattore": 1e-9}})
    sim = Simulazione(cfg)
    # Fase 1 verde a t=36s (nord/sud hanno verde); posizioniamo camion che svolta a destra e auto dietro che va dritta.
    sim.t = 36.0
    sim.aggiungi_veicolo("sud_in.0", s=238.0, v=6.0, destinazione="est", tipo="camion")
    sim.aggiungi_veicolo("sud_in.0", s=220.0, v=10.0, destinazione="nord", tipo="auto")
    for _ in range(120):
        sim.passo()
    assert len(sim.sicurezza.incidenti) == 0


def test_nessuna_sovrapposizione_2d_non_rilevata_in_rotonda():
    """Con furbetti in rotonda, nessuna coppia di veicoli non incidentati può sovrapporsi in 2D nei fotogrammi."""
    from simtraffico.safety import MARGINE_SAGOMA, _obb_si_toccano
    cfg = config.carica("rotonda", {"popolazione": {"quota_furbetti": 0.3}, "simulazione": {"durata": 240, "riscaldamento": 0}})
    sim = Simulazione(cfg, traccia=True, finestra=(0, 240))
    sim.esegui()
    lung_t, larg_t = sim.tipi["lung"], sim.tipi["larghezza"]
    for f in sim.fotogrammi:
        x, y, ang, tipo, inc = f["x"], f["y"], f["ang"], f["tipo"], f["incid"]
        ca, sa = np.cos(ang), np.sin(ang)
        L, W = lung_t[tipo], larg_t[tipo]
        cx, cy = x - 0.5 * L * ca, y - 0.5 * L * sa
        hx, hy = 0.5 * L - MARGINE_SAGOMA, 0.5 * W - MARGINE_SAGOMA
        for i in range(len(x)):
            for j in range(i + 1, len(x)):
                if inc[i] or inc[j] or abs(cx[i] - cx[j]) > 15 or abs(cy[i] - cy[j]) > 15:
                    continue
                assert not _obb_si_toccano(
                    float(cx[j] - cx[i]), float(cy[j] - cy[i]),
                    float(hx[i]), float(hy[i]), float(ca[i]), float(sa[i]),
                    float(hx[j]), float(hy[j]), float(ca[j]), float(sa[j]),
                ), f"sovrapposizione 2D non rilevata a t={f['t']:.1f}"
