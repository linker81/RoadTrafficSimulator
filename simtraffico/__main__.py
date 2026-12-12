"""Riga di comando del simulatore.

    python -m simtraffico gui
    python -m simtraffico build-web
    python -m simtraffico scenari
    python -m simtraffico esegui rettilineo --set popolazione.quota_furbetti=0.3 --animazione uscite/demo.html
    python -m simtraffico esperimento config/esperimenti/base.yaml --uscita risultati/base
    python -m simtraffico rapporto risultati/base
    python -m simtraffico singolo immissione --uscita risultati/singolo
    python -m simtraffico imitazione restringimento_2_1 --uscita risultati/imitazione
    python -m simtraffico capacita rotonda
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from . import config, experiments


def _sovrascritture(args) -> dict:
    return config.da_riga_di_comando(args.set)


def cmd_scenari(args) -> None:
    for nome in config.SCENARI:
        scenario = config.leggi(config.CARTELLA / "scenari" / f"{nome}.yaml")
        print(f"{nome:22s} {scenario['nome']}")


def cmd_esegui(args) -> None:
    from .engine import Simulazione
    from . import viz
    cfg = config.carica(args.scenario, _sovrascritture(args))
    serve_traccia = bool(args.animazione or args.traccia)
    sim = Simulazione(cfg, traccia=serve_traccia, finestra=tuple(args.finestra) if args.finestra else None)
    inizio = time.time()
    risultati = sim.esegui()
    if args.json:
        print(json.dumps(risultati, indent=2))
    else:
        print(f"{cfg['scenario']['nome']} — quota di furbetti {cfg['popolazione']['quota_furbetti']:.0%}, "
              f"seme {cfg['simulazione']['seme']} ({time.time() - inizio:.1f} s di calcolo)")
        for chiave, valore in risultati.items():
            print(f"  {chiave:32s} {valore:10.2f}" if isinstance(valore, float) else f"  {chiave:32s} {valore:>10}")
        for inc in sim.sicurezza.incidenti:
            print(f"  incidente a {inc['t']:7.1f} s in {inc['corsia']}: {inc['tipo']}, {' + '.join(inc['profili'])}")
    if args.animazione:
        print("animazione:", viz.scrivi_animazione(sim, args.animazione))
    if args.traccia:
        print("traccia:", viz.scrivi_traccia(sim, args.traccia))


def cmd_esperimento(args) -> None:
    from . import report
    esperimento = config.leggi(args.file)
    esperimento["sovrascritture"] = config.fondi(esperimento.get("sovrascritture", {}), _sovrascritture(args))
    uscita = args.uscita or f"risultati/{esperimento.get('nome', 'esperimento')}"
    inizio = time.time()
    experiments.esegui_griglia(esperimento, uscita, args.processi)
    print(f"risultati in {uscita} ({(time.time() - inizio) / 60:.1f} minuti)")
    print("rapporto:", report.scrivi_rapporto(uscita))


def cmd_rapporto(args) -> None:
    from . import report
    print("rapporto:", report.scrivi_rapporto(args.cartella))


def cmd_singolo(args) -> None:
    uscita = args.uscita or f"risultati/singolo_{args.scenario}"
    tabella = experiments.esegui_singolo(args.scenario, _sovrascritture(args), uscita, args.repliche, 1, args.processi)
    r = experiments.riassunto_singolo(tabella)
    print(f"Furbetto singolo in «{args.scenario}» ({r['coppie']} confronti appaiati):")
    print(f"  tempo da ligio {r['tempo_da_ligio']:.1f} s, da furbetto {r['tempo_da_furbetto']:.1f} s")
    print(f"  vantaggio individuale {r['vantaggio_s']:.1f} s (IC 95%: ±{r['ic95']:.1f} s)")


def cmd_imitazione(args) -> None:
    from . import report
    uscita = args.uscita or f"risultati/imitazione_{args.scenario}"
    tabella = experiments.esegui_imitazione(args.scenario, _sovrascritture(args), uscita, args.processi)
    r = experiments.riassunto_imitazione(tabella)
    print(f"Imitazione a turni in «{args.scenario}»: quota da {r['quota_iniziale']:.0%} a {r['quota_equilibrio']:.0%}; "
          f"throughput da {r['throughput_iniziale']:.0f} a {r['throughput_equilibrio']:.0f} veic/h; "
          f"tempo medio da {r['tempo_iniziale']:.0f} a {r['tempo_equilibrio']:.0f} s")
    print("rapporto:", report.scrivi_rapporto(uscita))


def cmd_capacita(args) -> None:
    r = experiments.misura_capacita(args.scenario, _sovrascritture(args), None, args.processi)
    print(f"{args.scenario}: capacità con soli ligi {r['capacita']:.0f} veic/h "
          f"(flusso di base dello scenario: {r['flusso_base']:.0f} veic/h)")


def cmd_gui(args) -> None:
    from . import gui
    gui.avvia_gui(host=args.host, porta=args.porta, apri_browser=not args.senza_browser)


def cmd_build_web(args) -> None:
    from . import web_build
    dest = web_build.costruisci_sito(args.uscita)
    print(f"Sito statico (Pyodide) generato in: {dest}")
    print("Per provarlo in locale: python -m http.server --directory docs 8000")


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="simtraffico", description="Simulatore di traffico e comportamento dei «furbetti»")
    comandi = p.add_subparsers(dest="comando", required=True)

    def comune(sp, scenario=True):
        if scenario:
            sp.add_argument("scenario", help="nome di uno scenario (vedi «scenari») o percorso di un file YAML")
        sp.add_argument("--set", action="append", default=[], metavar="CHIAVE=VALORE",
                        help="sovrascrive un parametro, es. popolazione.quota_furbetti=0.3 (ripetibile)")
        sp.add_argument("--processi", type=int, default=None, help="processi in parallelo (predefinito: tutti i core)")

    comandi.add_parser("scenari", help="elenca gli scenari disponibili").set_defaults(f=cmd_scenari)
    sp = comandi.add_parser("esegui", help="una singola simulazione")
    comune(sp)
    sp.add_argument("--animazione", metavar="FILE.html", help="salva l'animazione da aprire nel browser")
    sp.add_argument("--traccia", metavar="FILE.csv|.parquet", help="salva le traiettorie complete")
    sp.add_argument("--finestra", nargs=2, type=float, metavar=("DA", "A"), help="secondi da registrare in traccia/animazione")
    sp.add_argument("--json", action="store_true", help="stampa i risultati in JSON")
    sp.set_defaults(f=cmd_esegui)
    sp = comandi.add_parser("esperimento", help="griglia di simulazioni descritta in un file YAML")
    sp.add_argument("file")
    comune(sp, scenario=False)
    sp.add_argument("--uscita", help="cartella dei risultati")
    sp.set_defaults(f=cmd_esperimento)
    sp = comandi.add_parser("rapporto", help="rigenera il rapporto da una cartella di risultati")
    sp.add_argument("cartella")
    sp.set_defaults(f=cmd_rapporto)
    sp = comandi.add_parser("singolo", help="esperimento «furbetto singolo»")
    comune(sp)
    sp.add_argument("--repliche", type=int, default=20)
    sp.add_argument("--uscita")
    sp.set_defaults(f=cmd_singolo)
    sp = comandi.add_parser("imitazione", help="imitazione a turni")
    comune(sp)
    sp.add_argument("--uscita")
    sp.set_defaults(f=cmd_imitazione)
    sp = comandi.add_parser("capacita", help="misura la capacità di uno scenario con soli ligi")
    comune(sp)
    sp.set_defaults(f=cmd_capacita)
    sp = comandi.add_parser("gui", help="avvia l'interfaccia grafica web locale unificata")
    sp.add_argument("--host", default="127.0.0.1", help="indirizzo di ascolto (predefinito: 127.0.0.1)")
    sp.add_argument("--porta", type=int, default=8765, help="porta HTTP locale (predefinito: 8765)")
    sp.add_argument("--senza-browser", action="store_true", help="non apre automaticamente il browser")
    sp.set_defaults(f=cmd_gui)
    sp = comandi.add_parser("build-web", help="genera il sito statico Pyodide per GitHub Pages")
    sp.add_argument("--uscita", default="docs", help="cartella di destinazione (predefinita: docs)")
    sp.set_defaults(f=cmd_build_web)

    args = p.parse_args(argv)
    try:
        args.f(args)
    except config.ErroreConfigurazione as errore:
        sys.exit(f"Errore di configurazione: {errore}")


if __name__ == "__main__":
    main()
