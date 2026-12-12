"""Rapporto automatico (RF-16): grafici «metrica contro quota di furbetti» con
intervalli di confidenza al 95%, tabelle di sintesi e verifica delle tre ipotesi.

Il rapporto è una pagina HTML autonoma (grafici incorporati); gli stessi grafici
sono salvati anche come PNG nella sottocartella ``grafici``.

Scelte grafiche: un colore per serie in ordine fisso (blu, arancio, verde acqua),
linee sottili con banda di confidenza, un solo asse per grafico, griglia leggera,
etichette dirette a fine linea oltre alla legenda.
"""

from __future__ import annotations

import base64
import html
import io
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

SERIE = ["#2a78d6", "#eb6834", "#1baf7a", "#7b4fd6", "#d49a1a", "#c93b6b"]
INCHIOSTRO, INCHIOSTRO2, GRIGLIA, SFONDO = "#0b0b0b", "#52514e", "#e4e2da", "#fcfcfb"
# Quantili t di Student al 97,5% per gradi di libertà 1..30
T_975 = [12.71, 4.30, 3.18, 2.78, 2.57, 2.45, 2.36, 2.31, 2.26, 2.23, 2.20, 2.18, 2.16, 2.14, 2.13,
         2.12, 2.11, 2.10, 2.09, 2.09, 2.08, 2.07, 2.07, 2.06, 2.06, 2.06, 2.05, 2.05, 2.05, 2.04]

METRICHE_SISTEMA = [
    ("throughput", "Throughput", "veicoli/ora"),
    ("tempo_medio", "Tempo medio di percorrenza", "secondi"),
    ("coda_media_m", "Lunghezza media della coda", "metri"),
    ("incidenti_per_1000", "Incidenti", "ogni 1.000 veicoli"),
    ("quasi_incidenti_per_1000", "Quasi-incidenti (TTC e PET)", "ogni 1.000 veicoli"),
    ("frenate_brusche_per_1000", "Frenate brusche", "ogni 1.000 veicoli"),
]
NOMI_SCENARI = {"rettilineo": "Rettilineo a più corsie", "immissione": "Immissione in tangenziale",
                "incrocio": "Incrocio a raso", "rotonda": "Rotonda", "uscita": "Uscita con coda",
                "restringimento_2_1": "Restringimento da 2 corsie a 1",
                "restringimento_3_2": "Restringimento da 3 corsie a 2"}

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9.5, "axes.edgecolor": GRIGLIA, "axes.labelcolor": INCHIOSTRO2,
    "xtick.color": INCHIOSTRO2, "ytick.color": INCHIOSTRO2, "axes.titlecolor": INCHIOSTRO,
    "axes.titlesize": 10.5, "axes.titleweight": "bold", "axes.titlelocation": "left",
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRIGLIA,
    "grid.linewidth": 0.7, "figure.facecolor": SFONDO, "axes.facecolor": SFONDO, "savefig.facecolor": SFONDO,
    "legend.frameon": False,
})


def media_e_ic(valori: np.ndarray) -> tuple[float, float]:
    """Media e semi-ampiezza dell'intervallo di confidenza al 95% (t di Student)."""
    valori = np.asarray(valori, dtype=float)
    valori = valori[np.isfinite(valori)]
    n = len(valori)
    if n == 0:
        return float("nan"), float("nan")
    if n == 1:
        return float(valori[0]), float("nan")
    t = T_975[n - 2] if n - 2 < len(T_975) else 1.96
    return float(valori.mean()), float(t * valori.std(ddof=1) / np.sqrt(n))


def riassumi(tabella: pd.DataFrame, chiavi: list[str], metrica: str) -> pd.DataFrame:
    righe = []
    for valori_chiave, gruppo in tabella.groupby(chiavi):
        media, ic = media_e_ic(gruppo[metrica].to_numpy())
        righe.append((*np.atleast_1d(valori_chiave), media, ic, len(gruppo)))
    return pd.DataFrame(righe, columns=[*chiavi, "media", "ic", "n"])


def _linea(ax, x, media, ic, colore, etichetta, tratteggio=False):
    x, media, ic = np.asarray(x) * 100, np.asarray(media), np.nan_to_num(np.asarray(ic))
    ok = np.isfinite(media)
    ax.fill_between(x[ok], (media - ic)[ok], (media + ic)[ok], color=colore, alpha=0.16, linewidth=0)
    ax.plot(x[ok], media[ok], color=colore, linewidth=2, marker="o", markersize=4.5,
            markeredgecolor=SFONDO, markeredgewidth=1.2, label=etichetta, linestyle="--" if tratteggio else "-")


def _assi(ax, titolo, unita):
    ax.set_title(titolo)
    ax.set_ylabel(unita)
    ax.set_xlabel("quota di furbetti (%)")
    ax.set_xlim(-2, 102)
    ax.set_xticks([0, 20, 40, 60, 80, 100])
    ax.tick_params(length=0)


def _in_base64(fig, percorso: Path | None) -> str:
    memoria = io.BytesIO()
    fig.savefig(memoria, format="png", dpi=150, bbox_inches="tight")
    plt.close(fig)
    if percorso:
        percorso.parent.mkdir(parents=True, exist_ok=True)
        percorso.write_bytes(memoria.getvalue())
    return base64.b64encode(memoria.getvalue()).decode()


def _nome_livello(livello: float) -> str:
    return f"domanda {livello:.0%} della capacità"


def grafico_sistema(dati: pd.DataFrame, percorso: Path | None) -> str:
    """Sei metriche di sistema e sicurezza; una linea per livello di domanda."""
    livelli = sorted(dati["livello_domanda"].unique())
    fig, assi = plt.subplots(2, 3, figsize=(12.5, 6.6))
    for ax, (metrica, titolo, unita) in zip(assi.ravel(), METRICHE_SISTEMA):
        for k, livello in enumerate(livelli):
            colore = SERIE[k % len(SERIE)]
            r = riassumi(dati[dati["livello_domanda"] == livello], ["quota"], metrica)
            _linea(ax, r["quota"], r["media"], r["ic"], colore, _nome_livello(livello))
        _assi(ax, titolo, unita)
        ax.set_ylim(bottom=0)
    maniglie, etichette = assi[0, 0].get_legend_handles_labels()
    fig.legend(maniglie, etichette, loc="upper center", ncol=len(livelli), bbox_to_anchor=(0.5, 1.03))
    fig.tight_layout()
    return _in_base64(fig, percorso)


def grafico_profili(dati: pd.DataFrame, percorso: Path | None) -> str:
    """Tempo di percorrenza di ligi e furbetti, un riquadro per livello di domanda.

    La linea tratteggiata è il tempo di un ligio quando non ci sono furbetti: dove la
    curva dei furbetti la supera, fare il furbo non conviene più nemmeno a loro."""
    livelli = sorted(dati["livello_domanda"].unique())
    fig, assi = plt.subplots(1, len(livelli), figsize=(4.2 * len(livelli), 3.6), squeeze=False)
    for ax, livello in zip(assi[0], livelli):
        d = dati[dati["livello_domanda"] == livello]
        for colore, metrica, nome in ((SERIE[0], "tempo_ligi", "ligi"), (SERIE[1], "tempo_furbetti", "furbetti")):
            r = riassumi(d, ["quota"], metrica)
            _linea(ax, r["quota"], r["media"], r["ic"], colore, nome)
            ok = np.isfinite(r["media"].to_numpy())
            if ok.any():        # etichetta diretta a fine linea
                ax.annotate(nome, (r["quota"][ok].iloc[-1] * 100, r["media"][ok].iloc[-1]), xytext=(5, 0),
                            textcoords="offset points", color=INCHIOSTRO, fontsize=8.5, va="center")
        base = d[d["quota"] == d["quota"].min()]["tempo_ligi"].mean()
        if np.isfinite(base):
            ax.axhline(base, color=INCHIOSTRO2, linewidth=1, linestyle=(0, (4, 3)), label="ligio con 0% di furbetti")
        _assi(ax, _nome_livello(livello).capitalize(), "tempo di percorrenza (s)")
        ax.set_xlim(-2, 118)
        ax.set_ylim(bottom=0)
    maniglie, etichette = assi[0, 0].get_legend_handles_labels()
    fig.legend(maniglie, etichette, loc="upper center", ncol=3, bbox_to_anchor=(0.5, 1.08))
    fig.tight_layout()
    return _in_base64(fig, percorso)


def grafico_varianti(dati: pd.DataFrame, metrica: str, titolo: str, unita: str, percorso: Path | None) -> str:
    """Confronto tra varianti (es. un comportamento alla volta) al livello di domanda più alto."""
    livello = dati["livello_domanda"].max()
    d = dati[dati["livello_domanda"] == livello]
    varianti = list(dict.fromkeys(d["variante"]))
    colonne = min(4, len(varianti))
    righe = int(np.ceil(len(varianti) / colonne))
    fig, assi = plt.subplots(righe, colonne, figsize=(3.3 * colonne, 2.9 * righe), squeeze=False, sharey=True)
    for ax, variante in zip(assi.ravel(), varianti):
        r = riassumi(d[d["variante"] == variante], ["quota"], metrica)
        _linea(ax, r["quota"], r["media"], r["ic"], SERIE[0], variante)
        _assi(ax, variante, unita)
    for ax in assi.ravel()[len(varianti):]:
        ax.set_visible(False)
    fig.suptitle(f"{titolo} — {_nome_livello(livello)}", x=0.01, ha="left", fontsize=11, fontweight="bold")
    fig.tight_layout()
    return _in_base64(fig, percorso)


def grafico_imitazione(dati: pd.DataFrame, percorso: Path | None) -> str:
    per_turno = dati.groupby("turno")[["quota", "tempo_medio", "throughput"]].mean()
    fig, assi = plt.subplots(1, 3, figsize=(12.5, 3.3))
    for ax, (colonna, titolo, unita, scala) in zip(assi, (
            ("quota", "Quota di furbetti", "%", 100), ("tempo_medio", "Tempo medio di percorrenza", "secondi", 1),
            ("throughput", "Throughput", "veicoli/ora", 1))):
        ax.plot(per_turno.index + 1, per_turno[colonna] * scala, color=SERIE[0], linewidth=2, marker="o",
                markersize=4, markeredgecolor=SFONDO)
        ax.set_title(titolo)
        ax.set_ylabel(unita)
        ax.set_xlabel("turno")
        ax.set_ylim(bottom=0)
        ax.tick_params(length=0)
    fig.tight_layout()
    return _in_base64(fig, percorso)


# ------------------------------------------------------------------ indicatori di sintesi

def quota_di_pareggio(d: pd.DataFrame) -> float | None:
    """Quota oltre la quale il tempo dei furbetti supera quello di un ligio con 0% di furbetti."""
    base = d[d["quota"] == d["quota"].min()]["tempo_ligi"].mean()
    r = riassumi(d[d["quota"] > 0], ["quota"], "tempo_furbetti").dropna(subset=["media"])
    precedente = None
    for quota, media in zip(r["quota"], r["media"]):
        if media > base:
            if precedente is None:
                return float(quota)
            q0, m0 = precedente                 # interpolazione lineare tra le due quote
            return float(q0 + (quota - q0) * (base - m0) / (media - m0))
        precedente = (quota, media)
    return None


def sintesi(dati: pd.DataFrame) -> list[dict]:
    """Per ogni livello di domanda: prezzo della furbizia, quota di pareggio, esito delle ipotesi."""
    righe = []
    quote = sorted(dati["quota"].unique())
    for livello in sorted(dati["livello_domanda"].unique()):
        d = dati[dati["livello_domanda"] == livello]
        medie = d.groupby("quota").mean(numeric_only=True)
        zero, massimo = medie.loc[quote[0]], medie.loc[quote[-1]]
        bassa = next((q for q in quote if q > 0 and np.isfinite(medie.loc[q, "tempo_furbetti"])), None)
        riga = {"livello": livello, "pareggio": quota_di_pareggio(d)}
        riga["prezzo"] = {q: 100 * (medie.loc[q, "tempo_medio"] / zero["tempo_medio"] - 1) for q in quote if q > 0}
        if bassa is not None:
            differenza = d[d["quota"] == bassa]
            media, ic = media_e_ic((differenza["tempo_ligi"] - differenza["tempo_furbetti"]).to_numpy())
            riga["h1"] = (bassa, media, ic)
        quote_pos = [q for q in quote if q > 0]
        def _peggiora(q: float) -> bool:
            m = medie.loc[q]
            return bool(
                (m["throughput"] < 0.98 * zero["throughput"] or m["tempo_medio"] > 1.02 * zero["tempo_medio"])
                and m["incidenti_per_1000"] + m["frenate_brusche_per_1000"]
                > zero["incidenti_per_1000"] + zero["frenate_brusche_per_1000"]
            )
        esito_h2 = None if not quote_pos else (
            _peggiora(quote[-1]) or sum(_peggiora(q) for q in quote_pos) > len(quote_pos) / 2
        )
        riga["h2"] = {"throughput": (zero["throughput"], massimo["throughput"]),
                      "tempo": (zero["tempo_medio"], massimo["tempo_medio"]),
                      "incidenti": (zero["incidenti_per_1000"], massimo["incidenti_per_1000"]),
                      "frenate": (zero["frenate_brusche_per_1000"], massimo["frenate_brusche_per_1000"]),
                      "confermata": esito_h2}
        righe.append(riga)
    return righe


# ------------------------------------------------------------------ pagina HTML

STILE = """
:root{--sfondo:#f4f3ef;--carta:#fcfcfb;--testo:#0b0b0b;--testo2:#52514e;--bordo:#dcdad2;--si:#0b6b3a;--no:#a3341f}
*{box-sizing:border-box}body{margin:0;background:var(--sfondo);color:var(--testo);font:16px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:1080px;margin:0 auto;padding:24px 16px 60px}h1{font-size:1.7rem;line-height:1.2;margin:.2em 0}
h2{font-size:1.25rem;margin:2.2em 0 .4em;padding-top:.8em;border-top:1px solid var(--bordo)}h3{font-size:1rem;margin:1.6em 0 .4em}
p,li{max-width:72ch}.sotto{color:var(--testo2)}figure{margin:1em 0;background:var(--carta);border:1px solid var(--bordo);border-radius:8px;padding:10px;overflow-x:auto}
figure img{display:block;max-width:100%;height:auto;margin:0 auto}figcaption{color:var(--testo2);font-size:.88rem;padding:6px 4px 0;max-width:80ch}
.tab{overflow-x:auto}table{border-collapse:collapse;font-size:.9rem;font-variant-numeric:tabular-nums;background:var(--carta);margin:.6em 0}
th,td{border:1px solid var(--bordo);padding:5px 10px;text-align:right}th:first-child,td:first-child{text-align:left}th{font-weight:600;background:var(--sfondo)}
.si{color:var(--si);font-weight:600}.no{color:var(--no);font-weight:600}.box{background:var(--carta);border:1px solid var(--bordo);border-left:4px solid #2a78d6;border-radius:6px;padding:10px 16px;margin:1em 0}
nav a{margin-right:14px}details{margin:.6em 0}summary{cursor:pointer;color:var(--testo2)}
"""


def _fmt(x, cifre=0, segno=False) -> str:
    if x is None or (isinstance(x, float) and not np.isfinite(x)):
        return "–"
    testo = f"{x:+,.{cifre}f}" if segno else f"{x:,.{cifre}f}"
    return testo.replace(",", "X").replace(".", ",").replace("X", ".")


def _esito(vero: bool | None) -> str:
    if vero is None:
        return "<span class='sotto'>non valutabile</span>"
    return "<span class='si'>confermata</span>" if vero else "<span class='no'>non confermata</span>"


def _tabella_sintesi(righe: list[dict]) -> str:
    quote = sorted(righe[0]["prezzo"])
    mostra = [q for q in quote if q in (0.1, 0.3, 0.5, 1.0)] or quote
    testa = "".join(f"<th>prezzo al {q:.0%}</th>" for q in mostra)
    corpo = ""
    for r in righe:
        h1 = r.get("h1")
        esito_h1 = None if (h1 is None or not np.isfinite(h1[2])) else (h1[1] - h1[2] > 0)
        esito_h2 = r["h2"]["confermata"]
        esito_h3 = r["pareggio"] is not None if h1 is not None else None
        pareggio = f"{r['pareggio']:.0%}" if r["pareggio"] is not None else "mai"
        corpo += (f"<tr><td>{r['livello']:.0%} della capacità</td>"
                  + "".join(f"<td>{_fmt(r['prezzo'].get(q), 0, True)}%</td>" for q in mostra)
                  + f"<td>{pareggio}</td><td>{_esito(esito_h1)}"
                  + (f"<br><span class='sotto'>{_fmt(h1[1], 1, True)} s ± {_fmt(h1[2], 1)} al {h1[0]:.0%}</span>" if h1 else "")
                  + f"</td><td>{_esito(esito_h2)}</td><td>{_esito(esito_h3)}</td></tr>")
    return ("<div class='tab'><table><tr><th>Domanda</th>" + testa
            + "<th>quota di pareggio</th><th>H1 vantaggio individuale</th><th>H2 danno sistemico</th>"
              "<th>H3 erosione del vantaggio</th></tr>" + corpo + "</table></div>")


def _tabella_dati(dati: pd.DataFrame) -> str:
    colonne = [("throughput", "throughput", 0), ("tempo_medio", "tempo medio (s)", 0), ("tempo_ligi", "ligi (s)", 0),
               ("tempo_furbetti", "furbetti (s)", 0), ("incidenti_per_1000", "incidenti/1000", 1),
               ("quasi_incidenti_per_1000", "quasi-inc./1000", 0), ("frenate_brusche_per_1000", "frenate/1000", 0)]
    righe = ""
    for (livello, quota), g in dati.groupby(["livello_domanda", "quota"]):
        celle = ""
        for chiave, _, cifre in colonne:
            media, ic = media_e_ic(g[chiave].to_numpy())
            celle += f"<td>{_fmt(media, cifre)} <span class='sotto'>±{_fmt(ic, cifre)}</span></td>"
        righe += f"<tr><td>{livello:.0%}</td><td>{quota:.0%}</td>{celle}</tr>"
    testa = "".join(f"<th>{nome}</th>" for _, nome, _ in colonne)
    return ("<details><summary>Tabella dei dati (media ± intervallo di confidenza al 95%)</summary><div class='tab'><table>"
            f"<tr><th>domanda</th><th>quota</th>{testa}</tr>{righe}</table></div></details>")


LIMITI = """
<h2 id="limiti">Come leggere questi risultati, e i loro limiti</h2>
<ul>
<li><b>Nulla è scritto nel codice.</b> Il simulatore non assegna ai furbetti probabilità di incidente né penalità:
definisce solo come guidano (distanza, velocità, cambi corsia, precedenze). Incidenti, code e ritardi nascono dalle
interazioni tra veicoli, e le ipotesi possono risultare false: quando succede, la tabella lo dice.</li>
<li><b>Contano i confronti, non i valori assoluti.</b> Il numero di incidenti del simulatore non è confrontabile con
le statistiche reali; ha senso solo il confronto tra configurazioni (per esempio 30% di furbetti contro 0%).
Il modello non è calibrato su dati di traffico reali.</li>
<li><b>Prezzo della furbizia</b>: variazione percentuale del tempo medio di percorrenza di tutti i veicoli rispetto
allo scenario con 0% di furbetti. <b>Quota di pareggio</b>: quota di furbetti oltre la quale il loro tempo supera
quello di un ligio in un traffico di soli ligi.</li>
<li><b>Tempi di percorrenza</b>: contano i veicoli arrivati dopo il riscaldamento e usciti prima della fine. In forte
congestione chi resta intrappolato non viene contato, quindi i tempi sono sottostimati: per questo vanno letti
insieme a throughput e code.</li>
<li><b>Dopo un incidente</b> i veicoli coinvolti bloccano la corsia per la durata configurata: buona parte del danno
sistemico passa da lì. Con numeri casuali comuni, a parità di replica gli arrivi dei veicoli sono identici per
tutte le quote.</li>
<li><b>Non tutto ciò che sembra «fare il furbo» è dannoso</b>: in alcuni scenari (per esempio sfruttare fino in
fondo la corsia che chiude) il risultato può essere neutro o perfino positivo.</li>
</ul>
"""


def scrivi_rapporto(cartella) -> Path:
    cartella = Path(cartella)
    metadati = json.loads((cartella / "metadati.json").read_text(encoding="utf-8")) if (cartella / "metadati.json").exists() else {}
    grafici = cartella / "grafici"
    corpo, indice = "", ""

    if (cartella / "risultati.csv").exists():
        tabella = pd.read_csv(cartella / "risultati.csv")
        varianti = list(dict.fromkeys(tabella["variante"]))
        for scenario in dict.fromkeys(tabella["scenario"]):
            ds = tabella[tabella["scenario"] == scenario]
            nome = NOMI_SCENARI.get(scenario, scenario)
            capacita = metadati.get("capacita", {}).get(scenario, {}).get("capacita")
            indice += f"<a href='#{scenario}'>{html.escape(nome)}</a>"
            corpo += f"<h2 id='{scenario}'>{html.escape(nome)}</h2>"
            if capacita:
                corpo += f"<p class='sotto'>Capacità misurata con soli ligi: {_fmt(capacita)} veicoli/ora.</p>"
            for variante in varianti:
                d = ds[ds["variante"] == variante]
                if d.empty:
                    continue
                if len(varianti) > 1:
                    corpo += f"<h3>Variante «{html.escape(str(variante))}»</h3>"
                corpo += _tabella_sintesi(sintesi(d))
                etichetta = f"{scenario}_{variante}"
                corpo += (f"<figure><img alt='Tempi di percorrenza di ligi e furbetti al variare della quota di furbetti' "
                          f"src='data:image/png;base64,{grafico_profili(d, grafici / f'{etichetta}_profili.png')}'>"
                          "<figcaption>Tempo medio di percorrenza dei due profili. La fascia colorata è l'intervallo di "
                          "confidenza al 95%. Sotto la linea tratteggiata il furbetto ci guadagna rispetto a un mondo di "
                          "soli ligi; sopra, ci perde anche lui.</figcaption></figure>")
                corpo += (f"<figure><img alt='Metriche di sistema e sicurezza al variare della quota di furbetti' "
                          f"src='data:image/png;base64,{grafico_sistema(d, grafici / f'{etichetta}_sistema.png')}'>"
                          "<figcaption>Efficienza del sistema (riga in alto) e sicurezza (riga in basso) per i livelli "
                          "di domanda simulati.</figcaption></figure>")
                corpo += _tabella_dati(d)
            if len(varianti) > 1:
                for metrica, titolo, unita in (("tempo_medio", "Tempo medio di percorrenza", "secondi"),
                                               ("frenate_brusche_per_1000", "Frenate brusche", "ogni 1.000 veicoli")):
                    immagine = grafico_varianti(ds, metrica, titolo, unita, grafici / f"{scenario}_varianti_{metrica}.png")
                    corpo += (f"<figure><img alt='Confronto tra varianti: {titolo}' src='data:image/png;base64,{immagine}'>"
                              "<figcaption>Confronto tra varianti: quanto del danno è dovuto a ciascuna.</figcaption></figure>")

    if (cartella / "imitazione.csv").exists():
        from .experiments import riassunto_imitazione
        tabella = pd.read_csv(cartella / "imitazione.csv")
        r = riassunto_imitazione(tabella)
        scenario = tabella["scenario"].iloc[0]
        indice += "<a href='#imitazione'>Imitazione a turni</a>"
        corpo += (f"<h2 id='imitazione'>Imitazione a turni — {html.escape(NOMI_SCENARI.get(scenario, scenario))}</h2>"
                  "<p>Ogni turno è un «giorno» sullo stesso tragitto. Dopo ogni turno una parte dei conducenti adotta il "
                  "profilo che in quel turno ha impiegato meno tempo, in proporzione al vantaggio osservato.</p>"
                  f"<div class='box'>La quota di furbetti passa dal {r['quota_iniziale']:.0%} iniziale al "
                  f"<b>{r['quota_equilibrio']:.0%}</b> (media degli ultimi turni). Il throughput passa da "
                  f"{_fmt(r['throughput_iniziale'])} a {_fmt(r['throughput_equilibrio'])} veicoli/ora e il tempo medio "
                  f"da {_fmt(r['tempo_iniziale'])} a {_fmt(r['tempo_equilibrio'])} secondi.</div>"
                  f"<figure><img alt='Andamento della quota di furbetti, del tempo medio e del throughput nei turni' "
                  f"src='data:image/png;base64,{grafico_imitazione(tabella, grafici / 'imitazione.png')}'></figure>")

    pagina = (f"<!doctype html><html lang='it'><head><meta charset='utf-8'>"
              f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
              f"<title>Furbetti e traffico — rapporto</title><style>{STILE}</style></head><body><main>"
              f"<h1>Fare il furbo conviene? I risultati della simulazione</h1>"
              f"<p class='sotto'>Simulatore di traffico e comportamento dei «furbetti» · versione "
              f"{html.escape(str(metadati.get('versione_codice', '?')))} · {html.escape(str(metadati.get('data', '')))}</p>"
              f"<p>Per ogni scenario si fa crescere la quota di conducenti scorretti dallo 0% al 100%, tenendo fermo tutto "
              f"il resto, e si misura che cosa succede al sistema e ai singoli. Tre ipotesi alla prova: <b>H1</b> quando "
              f"sono pochi, i furbetti ci guadagnano; <b>H2</b> al crescere della loro quota il sistema peggiora per "
              f"tutti; <b>H3</b> oltre una certa quota ci perdono anche loro.</p>"
              f"<nav>{indice}<a href='#limiti'>Limiti</a></nav>{corpo}{LIMITI}</main></body></html>")
    percorso = cartella / "rapporto.html"
    percorso.write_text(pagina, encoding="utf-8")
    return percorso
