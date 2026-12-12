# Simulatore di traffico e comportamento dei «furbetti»

Simulatore microscopico ad agenti che misura come cambiano throughput, tempi di
percorrenza e incidenti quando la quota di conducenti scorretti («furbetti»)
sale dallo 0% al 100%. Realizza la prima versione descritta nel documento
*Studio e requisiti*: sette scenari, due profili di
conducente, collisioni, metriche, esperimenti in batch, rapporto con grafici,
animazione nel browser, imitazione.

**Il risultato non è scritto nel codice.** I profili dicono solo *come si guida*
(distanza, velocità, cambi corsia, precedenze, freccia): non esistono
probabilità di incidente né penalità per i furbetti. Incidenti, code e ritardi
nascono dalle interazioni tra veicoli, e le tre ipotesi dello studio possono
risultare false — in alcuni scenari e livelli di domanda, infatti, lo sono.

## Per cominciare

Serve Python 3.11 o superiore.

```bash
pip install numpy pyyaml pandas matplotlib pytest pyarrow
```

Tutti i comandi si lanciano dalla cartella del progetto.

```bash
python -m simtraffico scenari
```

Per aprire l'**interfaccia grafica unificata** sul proprio PC (Python nativo, multi-core, accesso all'archivio su disco):

```bash
python -m simtraffico gui
```

## Pubblicazione come sito web su GitHub Pages (Pyodide)

Il progetto include una build statica nella cartella `docs/` che esegue lo stesso motore Python direttamente nel browser dei visitatori tramite **Pyodide (WebAssembly)**, senza alcun server remoto e lasciando del tutto invariata l'esecuzione locale su PC (`python -m simtraffico gui`).

Per rigenerare la cartella `docs/` dopo eventuali modifiche al codice o agli scenari:

```bash
python -m simtraffico build-web
```

Per provare il sito statico in locale prima di pubblicarlo:

```bash
python -m http.server --directory docs 8000
```

e aprire `http://127.0.0.1:8000/`.

### Passi per metterlo online su GitHub

1. Crea un repository pubblico su GitHub e carica il progetto:
   ```bash
   git init
   git add .
   git commit -m "Prima pubblicazione simulatore traffico"
   git branch -M main
   git remote add origin https://github.com/<tuo-utente>/<nome-repo>.git
   git push -u origin main
   ```
2. Su GitHub apri **Settings → Pages**:
   - **Con GitHub Actions (automatico ad ogni push)**: in *Source* seleziona **GitHub Actions** (il workflow `.github/workflows/pages.yml` è già pronto e rigenera `docs/` automaticamente).
   - **Oppure direttamente dal branch**: in *Source* seleziona **Deploy from a branch**, scegli branch `main` e cartella `/docs`, poi premi **Save**.
3. Dopo 1–2 minuti il simulatore sarà accessibile pubblicamente all'indirizzo `https://<tuo-utente>.github.io/<nome-repo>/`.

Una simulazione singola, con animazione da aprire nel browser:

```bash
python -m simtraffico esegui immissione --set popolazione.quota_furbetti=0.3 --set simulazione.durata=900 --set simulazione.riscaldamento=300 --finestra 300 900 --animazione uscite/immissione.html
```

L'esperimento ridotto su tutti e sette gli scenari (una ventina di minuti su 4 core), con rapporto finale:

```bash
python -m simtraffico esperimento config/esperimenti/rapido.yaml --uscita risultati/rapido
```

L'esperimento base completo della sezione 9 (600 simulazioni di un'ora per scenario: molte ore di calcolo):

```bash
python -m simtraffico esperimento config/esperimenti/base.yaml --uscita risultati/base
```

Gli esperimenti complementari:

```bash
python -m simtraffico singolo immissione --repliche 20
```

```bash
python -m simtraffico esperimento config/esperimenti/un_comportamento.yaml
```

```bash
python -m simtraffico esperimento config/esperimenti/sensibilita.yaml
```

```bash
python -m simtraffico imitazione restringimento_2_1 --set simulazione.durata=1800 --set domanda.fattore=0.75
```

I test automatici (un paio di minuti):

```bash
python -m pytest -q
```

## Risultati già pronti in questa cartella

| Cartella | Contenuto |
|---|---|
| `risultati/rapido/` | esperimento ridotto sui sette scenari: 5 quote × 3 livelli di domanda × 4 repliche da 20 minuti (420 simulazioni); aprire `rapporto.html` |
| `risultati/imitazione_restringimento/` | imitazione a turni sul restringimento 2→1 (12 turni) |
| `risultati/singolo_immissione/` | furbetto singolo sull'immissione (8 confronti appaiati) |
| `uscite/animazioni/` | sei animazioni con il 30% di furbetti, da aprire nel browser |

Con sole 4 repliche gli intervalli di confidenza sono larghi: è un primo
risultato, non l'esperimento base. Che cosa si vede già: con soli ligi non c'è
alcun incidente in nessuna delle 84 simulazioni; a domanda bassa (50% della
capacità) i furbetti non danneggiano nessuno e anzi il tempo medio cala (H2 non
confermata); vicino o sopra la capacità il sistema peggiora nettamente e la
quota di pareggio è tra il 10% e il 35% a seconda dello scenario.

## Che cosa si ottiene

| Uscita | Dove | Contenuto |
|---|---|---|
| Risultati per replica | `risultati/<nome>/risultati.csv` | una riga per simulazione, con tutte le metriche della sezione 8 |
| Incidenti | `risultati/<nome>/risultati_incidenti.csv` | istante, posizione, tipo, velocità relativa, veicoli e profili coinvolti, infrazioni in corso |
| Configurazione e metadati | `config_usata.yaml`, `metadati.json` | parametri, semi, versione del codice, capacità misurate |
| Rapporto | `risultati/<nome>/rapporto.html` | grafici metrica/quota con intervalli di confidenza al 95%, prezzo della furbizia, quota di pareggio, esito di H1–H3 |
| Grafici | `risultati/<nome>/grafici/*.png` | gli stessi grafici del rapporto |
| Animazione | file `.html` scelto con `--animazione` | pagina autonoma: vista dall'alto, ligi blu, furbetti arancio, incidenti evidenziati |
| Traccia | `--traccia file.csv` o `.parquet` | traiettorie complete (t, id, corsia, s, v, a, x, y) |

## Configurazione

Tutto sta in file YAML nella cartella `config/` e si può sovrascrivere da riga
di comando con `--set chiave.sottochiave=valore`.

| File | Contenuto |
|---|---|
| `predefiniti.yaml` | passo, durata, seme, popolazione, interruttori dei comportamenti, imperfezioni dei conducenti, incidenti, imitazione |
| `veicoli.yaml` | tipi di veicolo (lunghezza, velocità massima, accelerazione, frenate) |
| `profili.yaml` | profili «ligio» e «furbetto», raggruppati per comportamento |
| `scenari/*.yaml` | i sette scenari: tratti, connessioni, ingressi, uscite, regole di precedenza |
| `esperimenti/*.yaml` | griglie di simulazioni |

Esempi di sovrascrittura:

```bash
python -m simtraffico esegui incrocio --set scenario.regolazione=semaforo --set popolazione.quota_furbetti=0.2
```

```bash
python -m simtraffico esegui rettilineo --set popolazione.solo_comportamento=distanza --set popolazione.quota_furbetti=0.5
```

```bash
python -m simtraffico esegui uscita --set incidenti.durata_blocco=0 --set "popolazione.quota_per_tipo={moto: 0.6, camion: 0}"
```

Aggiungere un tipo di veicolo, un profilo o uno scenario significa scrivere
YAML, senza toccare il motore. Uno scenario elenca tratti (gruppi di corsie
parallele con una geometria), connessioni tra corsie e regole di precedenza;
le corsie di svolta dentro i nodi e le **zone di conflitto sono ricavate dalla
geometria** (non vanno elencate a mano: per un incrocio a quattro bracci
sarebbero 28).

## Come è fatto

| Modulo | Responsabilità |
|---|---|
| `config` | lettura e validazione dei file YAML |
| `network` | corsie, connessioni, zone di conflitto, precedenze, semafori, instradamento |
| `vehicles` | stato e limiti fisici dei veicoli (vettori NumPy paralleli) |
| `drivers` | profili, parametri individuali |
| `models` | IDM, MOBIL, accettazione del varco: funzioni pure |
| `demand` | arrivi di Poisson agli ingressi |
| `engine` | ciclo di simulazione, percezione con ritardo ed errore, cambio corsia |
| `nodes` | via libera e reazioni nei nodi (incroci, rotonde, confluenze) |
| `safety` | collisioni, blocco e rimozione, quasi-incidenti |
| `metrics` | registro degli eventi e calcolo degli indicatori |
| `experiments` | griglie, repliche in parallelo, furbetto singolo, imitazione a turni |
| `report` | grafici e tabelle di sintesi |
| `viz` | animazione nel browser e traccia |
| `gui` | interfaccia grafica web locale unificata (server stdlib + pagina autonoma) |
| `web_build` | generatore del sito statico GitHub Pages (Pyodide in Web Worker) |

Il motore non dipende dalla grafica e gira senza interfaccia. A ogni passo
(0,1 s) esegue: inserimento, percezione, decisioni discrete, accelerazione,
aggiornamento simultaneo, collisioni e quasi-incidenti, metriche.

### I modelli

- **Moto longitudinale: IDM**, esteso con tempo di reazione (il comando deciso
  ora agisce dopo τ secondi), errore di stima su distanze e velocità, limite
  fisico di frenata. Come nel *Human Driver Model* degli stessi autori, il
  conducente sa di reagire in ritardo e anticipa: prevede la propria velocità
  e, se chi precede frena, suppone che continui. Senza questa anticipazione
  anche un traffico di soli ligi produce tamponamenti a catena.
- **Cambio corsia: MOBIL**, con sorpasso solo a sinistra e rientro a destra per
  i ligi. La manovra ha una durata; chi mette la freccia è visibile in anticipo
  a chi gli cede il passo.
- **Cambio corsia obbligato**: un'unica logica per immissione, uscita e
  restringimenti. Per ogni corsia e destinazione la rete sa quanti cambi
  mancano e qual è l'ultimo punto utile; il ligio si accoda 800 m prima, il
  furbetto negli ultimi 80 m.
- **Nodi: accettazione del varco**, con varco critico che cala con l'attesa.
  Chi è già nel nodo viene trattato come un ostacolo da chi arriva dopo, anche
  se questi aveva la precedenza: è così che il costo di un ingresso forzato
  ricade sugli altri.
- **Incidenti**: sovrapposizione fisica delle sagome. I veicoli coinvolti
  frenano fino a fermarsi, bloccano la corsia per 300 s e poi vengono rimossi.

### Numeri casuali

Tre flussi indipendenti per seme: domanda, dinamica, eventi. Arrivi, tipi di
veicolo, destinazioni ed estrazioni individuali dei conducenti dipendono solo
dal primo: a parità di seme sono identici per ogni quota di furbetti, e cambia
soltanto chi tra gli stessi veicoli guida in modo scorretto.

## Validazione (sezione 12)

Verificata dai test in `tests/test_validazione.py`:

| Verifica | Esito |
|---|---|
| Traffico di soli ligi | nessun incidente in tutti gli scenari e a tutti i livelli di domanda provati (incrocio con stop, precedenza a destra e semaforo compresi) |
| Capacità di una corsia | circa 1.800 veic/h con sole auto (limite inferiore dell'intervallo atteso 1.800–2.200) |
| Relazione flusso–densità | su un anello chiuso il flusso cresce, raggiunge un massimo e cala |
| Conservazione | entrati = usciti + presenti + rimossi per incidente |
| Riproducibilità | stesso seme, risultati identici |
| Passo di tempo | da 0,1 a 0,05 s le metriche cambiano meno del 5% |
| Veicolo isolato | raggiunge la velocità desiderata; si ferma allo stop senza superare la linea |
| Prestazioni | un'ora simulata con 500 veicoli in circa 25–35 s su un core |

## Limiti da dichiarare

- Il modello **non è calibrato su dati reali**. Il numero assoluto di incidenti
  non è confrontabile con le statistiche: contano solo i confronti tra
  configurazioni. Con molti furbetti in coda gli incidenti sono frequenti
  perché un distacco di 0,6 s con un tempo di reazione di circa 1 s non lascia
  margine quando chi precede inchioda.
- I tempi di percorrenza contano solo chi esce entro la fine della simulazione:
  in forte congestione sono sottostimati e vanno letti insieme a throughput,
  code e domanda non servita.
- La capacità di riferimento per i livelli di domanda è il throughput con soli
  ligi e ingressi saturi; negli scenari con nodi dipende dalla ripartizione dei
  flussi tra i bracci.
- Negli incroci le svolte a sinistra aspettano sulla linea d'arresto, non al
  centro dell'incrocio. In rotonda tutti entrano nella corsia esterna; la
  corsia interna è usata da chi fa più strada e, per uscire direttamente da lì
  tagliando l'esterna, solo dai furbetti.
- Nell'anello le corsie condividono la stessa progressiva: la corsia interna,
  più corta, è percorsa a velocità angolare uguale a parità di velocità.
- Fuori dalla prima versione: pedoni e ciclisti, reti estese con scelta del
  percorso, meteo, guasti, trasporto pubblico con fermate, controlli (autovelox
  e pattuglie, RF-20).

## Scostamenti dal documento

- Le zone di conflitto non si elencano nel file dello scenario: sono calcolate
  dalla geometria. Le regole di precedenza restano nel file.
- Il ciclo semaforico 30/4/30 dà alla seconda fase 26 s di verde più 4 di
  giallo (dentro i 30 s di rosso della prima).
- Il modulo `nodes` è separato da `engine` per leggibilità.
- Il ciclo interno è vettorizzato con NumPy fin da subito: in Python puro il
  requisito di prestazioni RNF-02 non era raggiungibile.
- L'esperimento base completo non è stato eseguito qui per il tempo di calcolo
  che richiede; `risultati/rapido` contiene la versione ridotta.
