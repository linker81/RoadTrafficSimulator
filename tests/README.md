# Guida all'esecuzione dei test (`simtraffico`)

La suite automatica verifica configurazione, modelli di guida (IDM, MOBIL, accettazione del varco), costruzione della rete stradale, comportamenti dei conducenti, collisioni, esperimenti, reportistica, interfaccia grafica (locale e web Pyodide) e criteri di validazione della sezione 12 dello studio (**86 test** distribuiti in 6 file).

## Prerequisiti

Serve **Python 3.11 o superiore** con le dipendenze del progetto e `pytest`:

```bash
pip install numpy pyyaml pandas matplotlib pytest
```

Opzionale (solo per esportare tracce in formato `.parquet`):

```bash
pip install pyarrow
```

In alternativa, se usi un ambiente **Conda** già configurato con Python 3.11+:

```powershell
conda activate <nome-ambiente>
pip install pytest
```

> **Nota su Windows:** assicurati di lanciare i comandi da un terminale con l'ambiente Conda attivato (oppure con `Library\bin` dell'ambiente nel `PATH`), altrimenti `matplotlib` potrebbe fallire nel caricamento delle DLL.

## Comandi principali

Tutti i comandi vanno eseguiti dalla cartella radice del progetto (`simulatore-furbetti/`), dove si trova `pyproject.toml`.

### Eseguire l'intera suite

```bash
python -m pytest -q
```

Con output dettagliato (un test per riga):

```bash
python -m pytest -v
```

La suite completa richiede circa **2–3 minuti** (la maggior parte del tempo è spesa nelle simulazioni multi-minuto di `test_validazione.py`).

### Eseguire un singolo file di test

```bash
# Configurazione, profili YAML e arrivi di Poisson (veloce, ~1 s)
python -m pytest -v tests/test_config.py

# Modelli matematici puri: IDM, MOBIL, varchi (istantaneo, <1 s)
python -m pytest -v tests/test_models.py

# Geometria scenari, conflitti, precedenze e semafori (veloce, ~1 s)
python -m pytest -v tests/test_network.py

# Comportamenti, collisioni, imitazione, esperimenti e report (~30 s)
python -m pytest -v tests/test_comportamenti.py

# Validazione fisica, conservazione, riproducibilità e prestazioni (~2 min)
python -m pytest -v tests/test_validazione.py
```

### Filtrare singoli test per nome (`-k`)

```bash
# Solo i test sul cambio corsia MOBIL
python -m pytest -v -k "mobil"

# Solo il benchmark prestazionale RNF-02
python -m pytest -v tests/test_validazione.py -k "prestazioni"

# Tutti i test tranne il benchmark prestazionale (utile se la CPU è carica)
python -m pytest -v -k "not prestazioni"
```

### Interrompere al primo errore

```bash
python -m pytest -x -v
```

## Struttura della suite

| File | Contenuto |
|---|---|
| `conftest.py` | Fixture `simula` per eseguire simulazioni brevi e costante `SOLO_AUTO`. |
| `test_config.py` | Lettura YAML, sovrascritture `--set`, validazione intervalli, profili personalizzati, numeri casuali comuni e arrivi di Poisson. |
| `test_models.py` | Proprietà analitiche di IDM, MOBIL (incentivo e sicurezza), accettazione del varco e tempi di percorrenza. |
| `test_network.py` | Costruzione dei 7 scenari, corsie parziali/emergenza, instradamento, 28 conflitti dell'incrocio, precedenze (stop, destra, semaforo) e rotonda. |
| `test_comportamenti.py` | Differenze tra ligi e furbetti, corsia d'emergenza, sorpasso a destra, arresto post-tamponamento senza compenetrazione, velocità relativa vettoriale, collisioni su anello chiuso, cortesia MOBIL, attribuzione ritardata delle frenate, imitazione, esperimenti, report HTML e animazione. |
| `test_validazione.py` | Traffico di soli ligi senza incidenti su tutti gli scenari (incluse le 3 regolazioni dell'incrocio), capacità di una corsia, diagramma flusso–densità, conservazione veicoli, riproducibilità per seme, stabilità al passo `dt`, veicolo isolato e benchmark prestazioni RNF-02. |
| `test_gui.py` | Server locale dell'interfaccia grafica, API stato/esecuzione/capacità/furbetto singolo, download animazione HTML e traccia CSV, archivio e protezione contro percorsi non validi. |

## Note utili e risoluzione problemi

- **Benchmark prestazioni (`test_prestazioni_un_ora_con_500_veicoli_in_meno_di_60_secondi`):** verifica il requisito RNF-02 (`< 60 s` per 1 ora simulata con 500 veicoli). Se fallisce mentre altri programmi stanno saturando la CPU, rieseguilo in isolamento:
  ```bash
  python -m pytest -v tests/test_validazione.py -k "prestazioni"
  ```
- **Errore `ModuleNotFoundError: No module named 'simtraffico'`:** verifica di aver lanciato `pytest` dalla cartella `simulatore-furbetti/` (che contiene `pyproject.toml` con `pythonpath = ["."]`), oppure imposta `PYTHONPATH=.`.
- **Errore `Python was not found` su Windows:** l'alias `python` di Windows Store non punta a Conda; attiva prima l'ambiente Conda (`conda activate <env>`) o richiama il percorso completo dell'eseguibile `python.exe`.
