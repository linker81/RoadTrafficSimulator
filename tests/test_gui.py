"""Test dell'interfaccia grafica web locale (simtraffico.gui)."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import pytest

from simtraffico import gui


@pytest.fixture
def server_url(monkeypatch, tmp_path):
    """Avvia un server GUI su porta effimera con cartella risultati isolata in tmp_path."""
    monkeypatch.setattr(gui, "RADICE_PROGETTO", tmp_path)
    srv = gui.crea_server("127.0.0.1", 0)
    porta = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{porta}"
    finally:
        srv.shutdown()
        srv.server_close()


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _get(url: str):
    with OPENER.open(url, timeout=10) as resp:
        return resp.status, resp.read(), resp.headers.get("Content-Type", "")


def _post_json(url: str, payload: dict):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with OPENER.open(req, timeout=10) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _attendi_lavoro(base_url: str, jid: str, timeout: float = 45.0) -> dict:
    scadenza = time.time() + timeout
    while time.time() < scadenza:
        _, raw, _ = _get(f"{base_url}/api/lavori/{jid}")
        stato = json.loads(raw.decode("utf-8"))
        if stato["stato"] != "in_corso":
            return stato
        time.sleep(0.1)
    raise AssertionError(f"Timeout attesa lavoro {jid}")


def test_pagina_principale_e_stato(server_url):
    st, html_bytes, ctype = _get(f"{server_url}/")
    assert st == 200 and "text/html" in ctype
    testo = html_bytes.decode("utf-8")
    assert "Simulatore di traffico" in testo and 'id="tela"' in testo

    st, raw, _ = _get(f"{server_url}/api/stato")
    assert st == 200
    stato = json.loads(raw.decode("utf-8"))
    assert len([s for s in stato["scenari"] if s["ufficiale"]]) == 7
    assert "ligio" in stato["profili"] and "furbetto" in stato["profili"]
    assert len(stato["comportamenti"]) == 10
    assert any(p["id"] == "rapido" for p in stato["esperimenti_preset"])


def test_simulazione_singola_animazione_e_download(server_url):
    st, resp = _post_json(f"{server_url}/api/esegui", {
        "scenario": "immissione",
        "registra_animazione": True,
        "finestra": [30, 120],
        "sovrascritture": {
            "popolazione": {"quota_furbetti": 0.3},
            "simulazione": {"durata": 120, "riscaldamento": 30, "seme": 1},
        },
    })
    assert st == 202
    job = _attendi_lavoro(server_url, resp["job_id"])
    assert job["stato"] == "completato", job.get("errore")
    esito = job["esito"]
    assert esito["risultati"]["throughput"] > 0
    assert esito["ha_traccia"] is True and esito["n_fotogrammi"] > 0

    st_j, raw_anim, _ = _get(f"{server_url}/api/lavori/{resp['job_id']}/animazione.json")
    assert st_j == 200 and len(json.loads(raw_anim.decode("utf-8"))["fotogrammi"]) > 0
    st_a, html_anim, _ = _get(f"{server_url}/api/lavori/{resp['job_id']}/animazione.html")
    assert st_a == 200 and b'"fotogrammi"' in html_anim
    st_c, csv_traccia, _ = _get(f"{server_url}/api/lavori/{resp['job_id']}/traccia.csv")
    assert st_c == 200 and b"t,id,tipo,profilo,corsia" in csv_traccia


def test_capacita_e_furbetto_singolo_e_archivio(server_url):
    # Anche con durata=300 senza riscaldamento esplicito deve adattare il riscaldamento senza fallire
    st, resp = _post_json(f"{server_url}/api/capacita", {
        "scenario": "rettilineo",
        "opzioni": {"durata": 300, "repliche": 1},
        "processi": 1,
    })
    assert st == 202
    job = _attendi_lavoro(server_url, resp["job_id"])
    assert job["stato"] == "completato" and job["esito"]["capacita"] > 1000

    st2, resp2 = _post_json(f"{server_url}/api/singolo", {
        "scenario": "rettilineo",
        "repliche": 2,
        "uscita": "test_singolo",
        "processi": 1,
        "sovrascritture": {"simulazione": {"durata": 180, "riscaldamento": 30}},
    })
    assert st2 == 202
    job2 = _attendi_lavoro(server_url, resp2["job_id"])
    assert job2["stato"] == "completato"
    aid = urllib.parse.quote(job2["esito"]["archivio_id"])
    st_d, raw_d, _ = _get(f"{server_url}/api/archivio/dati?id={aid}")
    assert st_d == 200 and json.loads(raw_d.decode("utf-8"))["tipo"] == "singolo"


def test_sicurezza_percorsi_inesistenti_restituiscono_404(server_url):
    for url in (
        f"{server_url}/api/lavori/inesistente",
        f"{server_url}/api/archivio/file?id=locale:../config&nome=predefiniti.yaml",
        f"{server_url}/api/animazione_file?id=locale:../README.md",
    ):
        with pytest.raises(urllib.error.HTTPError) as err:
            _get(url)
        assert err.value.code == 404


def test_build_web_genera_pacchetto_statico(tmp_path):
    """Il builder statico per GitHub Pages genera tutti i file necessari e uno ZIP completo."""
    import zipfile
    from simtraffico import config, web_build

    out = web_build.costruisci_sito(tmp_path / "docs")
    for nome in ("index.html", "pyodide_worker.js", "pyodide_bridge.py", "simtraffico_bundle.zip", ".nojekyll"):
        assert (out / nome).exists(), f"Manca {nome}"
    index_txt = (out / "index.html").read_text(encoding="utf-8")
    assert "window.SIMTRAFFICO_MODALITA = 'pyodide'" in index_txt
    with zipfile.ZipFile(out / "simtraffico_bundle.zip") as zf:
        nomi = set(zf.namelist())
    assert "simtraffico/engine.py" in nomi
    assert "simtraffico/viz_modello.html" in nomi
    assert "simtraffico/gui.py" not in nomi
    for sc in config.SCENARI:
        assert f"config/scenari/{sc}.yaml" in nomi


def test_pyodide_bridge_end_to_end(tmp_path):
    """Il bridge Pyodide supporta simulazione singola, download, capacità e batch con archivio."""
    import asyncio
    from simtraffico.web.pyodide_bridge import BridgeWeb

    async def _run():
        chiamate_extra = []
        async def _fake_extra():
            chiamate_extra.append(True)

        br = BridgeWeb(tmp_path / "risultati", carica_extra=_fake_extra)
        stato = await br.richiesta_api("/api/stato")
        assert stato["cpu"] == 1
        assert len([s for s in stato["scenari"] if s["ufficiale"]]) == 7
        assert len(chiamate_extra) == 0  # avvio leggero senza pandas/matplotlib

        # 1. Simulazione singola + animazione JSON/HTML + traccia CSV (senza pandas!)
        r = await br.richiesta_api("/api/esegui", "POST", {
            "scenario": "rotonda",
            "registra_animazione": True,
            "finestra": [10, 80],
            "sovrascritture": {
                "popolazione": {"quota_furbetti": 0.3},
                "simulazione": {"durata": 80, "riscaldamento": 10, "seme": 1},
            },
        })
        jid = r["job_id"]
        while True:
            st = await br.richiesta_api(f"/api/lavori/{jid}")
            if st["stato"] != "in_corso":
                break
            await asyncio.sleep(0.01)
        assert st["stato"] == "completato", st.get("errore")
        assert st["esito"]["ha_traccia"] is True
        anim_j = await br.richiesta_api(f"/api/lavori/{jid}/animazione.json")
        assert len(anim_j["fotogrammi"]) > 0
        anim_h = await br.richiesta_file(f"/api/lavori/{jid}/animazione.html")
        assert '"fotogrammi"' in anim_h["contenuto"]
        traccia = await br.richiesta_file(f"/api/lavori/{jid}/traccia.csv")
        assert traccia["contenuto"].startswith("t,id,tipo,profilo,corsia")
        assert len(chiamate_extra) == 0  # Tab 1 completa senza mai caricare pandas/matplotlib!

        # 2. Esperimento batch leggero -> attiva caricamento pigro e genera rapporto in archivio sessione
        r2 = await br.richiesta_api("/api/esperimento", "POST", {
            "uscita": "batch_web",
            "esperimento": {
                "nome": "batch_web",
                "scenari": ["rettilineo"],
                "quote": [0.0, 0.5],
                "livelli_domanda": [0.7],
                "repliche": 1,
                "capacita": {"durata": 120, "riscaldamento": 30, "repliche": 1},
                "sovrascritture": {"simulazione": {"durata": 120, "riscaldamento": 30}},
            },
        })
        jid2 = r2["job_id"]
        while True:
            st2 = await br.richiesta_api(f"/api/lavori/{jid2}")
            if st2["stato"] != "in_corso":
                break
            await asyncio.sleep(0.01)
        assert st2["stato"] == "completato", st2.get("errore")
        assert len(chiamate_extra) == 1
        aid = st2["esito"]["archivio_id"]
        rep = await br.richiesta_file(f"/api/archivio/rapporto?id={urllib.parse.quote(aid)}")
        assert "<html" in rep["contenuto"].lower()
        stato_dopo = await br.richiesta_api("/api/stato")
        assert any(a["id"] == aid for a in stato_dopo["archivi"])

    asyncio.run(_run())
