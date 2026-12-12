"""Lettura e validazione dei file di configurazione YAML.

La configurazione completa di una simulazione è un unico dizionario ottenuto
sovrapponendo, nell'ordine: predefiniti, tipi di veicolo, profili, scenario,
eventuali sovrascritture (file di esperimento o riga di comando).
"""

from __future__ import annotations

import copy
from pathlib import Path

import yaml

from .drivers import COMPORTAMENTI

CARTELLA = Path(__file__).resolve().parent.parent / "config"
SCENARI = ["rettilineo", "immissione", "incrocio", "rotonda", "uscita", "restringimento_2_1", "restringimento_3_2"]


class ErroreConfigurazione(ValueError):
    pass


def leggi(percorso) -> dict:
    with open(percorso, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def fondi(base: dict, extra: dict) -> dict:
    """Sovrappone ``extra`` a ``base`` (in profondità), senza modificare gli originali."""
    risultato = copy.deepcopy(base)
    for chiave, valore in (extra or {}).items():
        if isinstance(valore, dict) and isinstance(risultato.get(chiave), dict):
            risultato[chiave] = fondi(risultato[chiave], valore)
        else:
            risultato[chiave] = copy.deepcopy(valore)
    return risultato


def da_riga_di_comando(assegnazioni: list[str]) -> dict:
    """Trasforma ["popolazione.quota_furbetti=0.3", ...] in un dizionario annidato."""
    risultato: dict = {}
    for voce in assegnazioni or []:
        if "=" not in voce:
            raise ErroreConfigurazione(f"sovrascrittura non valida «{voce}»: usare chiave.sottochiave=valore")
        chiave, valore = voce.split("=", 1)
        nodo = risultato
        *percorso, ultima = chiave.split(".")
        for parte in percorso:
            nodo = nodo.setdefault(parte, {})
        nodo[ultima] = yaml.safe_load(valore)
    return risultato


def carica(scenario: str, sovrascritture: dict | None = None) -> dict:
    """Configurazione completa per uno scenario (nome in config/scenari oppure percorso di un file)."""
    file_scenario = Path(scenario)
    if not file_scenario.suffix:
        file_scenario = CARTELLA / "scenari" / f"{scenario}.yaml"
    if not file_scenario.exists():
        raise ErroreConfigurazione(f"scenario non trovato: {file_scenario}")
    cfg = leggi(CARTELLA / "predefiniti.yaml")
    cfg["veicoli"] = leggi(CARTELLA / "veicoli.yaml")
    cfg["profili"] = leggi(CARTELLA / "profili.yaml")
    cfg["scenario"] = leggi(file_scenario)
    cfg["scenario"]["id"] = file_scenario.stem
    # Uno scenario può ritoccare i predefiniti (es. durata del blocco) con la chiave «predefiniti».
    cfg = fondi(cfg, cfg["scenario"].pop("predefiniti", {}))
    cfg = fondi(cfg, sovrascritture or {})
    return valida(cfg)


def valida(cfg: dict) -> dict:
    def controlla(condizione: bool, messaggio: str) -> None:
        if not condizione:
            raise ErroreConfigurazione(messaggio)

    sim, pop, cond, inc = cfg["simulazione"], cfg["popolazione"], cfg["conducente"], cfg["incidenti"]
    controlla(0.05 <= sim["passo"] <= 0.5, "simulazione.passo deve stare tra 0,05 e 0,5 s")
    controlla(0 <= sim["riscaldamento"] < sim["durata"], "il riscaldamento deve essere più breve della durata")
    controlla(0 <= pop["quota_furbetti"] <= 1, "popolazione.quota_furbetti deve stare tra 0 e 1")
    controlla(0 <= pop["intensita"] <= 1, "popolazione.intensita deve stare tra 0 e 1")
    controlla(all(0 <= q <= 1 for q in pop["quota_per_tipo"].values()), "quota_per_tipo: valori tra 0 e 1")
    sconosciuti = (set(pop["composizione"]) | set(pop["quota_per_tipo"])) - set(cfg["veicoli"])
    controlla(not sconosciuti, f"tipi di veicolo non definiti: {sorted(sconosciuti)}")
    controlla(sum(pop["composizione"].values()) > 0, "popolazione.composizione è vuota")
    controlla(0.3 <= cond["tempo_reazione"] <= 2.0, "conducente.tempo_reazione fuori intervallo (0,3–2 s)")
    controlla(0 <= cond["errore_stima"] <= 0.2, "conducente.errore_stima deve stare tra 0 e 0,20")
    controlla(0 <= inc["durata_blocco"] <= 1800, "incidenti.durata_blocco deve stare tra 0 e 1800 s")
    controlla(0 <= cfg["imitazione"]["torto_subito"]["probabilita"] <= 0.5,
              "imitazione.torto_subito.probabilita deve stare tra 0 e 0,5")
    controlla(set(pop["comportamenti"]) == set(COMPORTAMENTI),
              f"popolazione.comportamenti deve elencare esattamente: {COMPORTAMENTI}")
    solo = pop.get("solo_comportamento")
    if solo:
        controlla(solo in COMPORTAMENTI, f"solo_comportamento «{solo}» sconosciuto: {COMPORTAMENTI}")
        pop["comportamenti"] = {nome: nome == solo for nome in COMPORTAMENTI}
    riferimento = cfg["profili"]["ligio"]
    for chiave in ("profilo_base", "profilo_scorretto"):
        nome = pop.get(chiave, "ligio" if chiave == "profilo_base" else "furbetto")
        controlla(nome in cfg["profili"], f"popolazione.{chiave} «{nome}» non definito in profili.yaml")
    for profilo, dati in cfg["profili"].items():
        for gruppo in COMPORTAMENTI:
            controlla(gruppo in dati and set(dati[gruppo]) == set(riferimento[gruppo]),
                      f"profilo «{profilo}», gruppo «{gruppo}»: parametri diversi da quelli del ligio")
    return cfg
