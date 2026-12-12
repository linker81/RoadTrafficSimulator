# Simulatore di traffico e comportamento dei «furbetti» — Studio e requisiti

## 1. Obiettivo e ipotesi

Il simulatore misura come cambiano throughput, tempi di percorrenza e incidenti quando la quota di conducenti scorretti («furbetti») sale da 0% a 100%. Lo scopo è verificare se un comportamento vantaggioso per il singolo produce un danno per il sistema.

Le ipotesi da mettere alla prova sono tre:

- **H1 – Vantaggio individuale.** Quando i furbetti sono pochi, il loro tempo di percorrenza è inferiore a quello dei conducenti ligi nello stesso scenario.
- **H2 – Danno sistemico.** Al crescere della quota di furbetti il throughput cala, il tempo medio di percorrenza di tutti cresce e aumentano incidenti e quasi-incidenti.
- **H3 – Erosione del vantaggio.** Oltre una certa quota anche i furbetti impiegano più tempo di quanto impiegherebbe un ligio in un traffico di soli ligi.

**Vincolo di progetto fondamentale:** il risultato non deve essere scritto nel codice. Il simulatore non assegna ai furbetti una «probabilità di incidente» né una penalità di rallentamento: definisce solo come guidano. Danni e vantaggi devono emergere dalle interazioni tra veicoli, e le ipotesi devono poter risultare false. Un simulatore che può solo confermare la tesi non dimostra nulla.

## 2. Ambito e scelte di fondo

La simulazione è microscopica e ad agenti: ogni veicolo è un'entità con un conducente che decide accelerazione, corsia e precedenze a ogni passo di tempo. È l'unico livello di dettaglio in cui il comportamento del singolo è rappresentabile; i modelli macroscopici (flussi e densità) non distinguono i conducenti.

| Scelta | Decisione proposta | Motivo |
| --- | --- | --- |
| Tempo | Discreto, passo 0,1 s | Abbastanza fine da risolvere frenate e tempi di reazione |
| Spazio | Continuo lungo la corsia, corsie discrete, manovra di cambio corsia con durata | Compromesso standard tra realismo e semplicità |
| Casualità | Stocastica con seme (seed) esplicito | Esperimenti riproducibili e replicabili |
| Norme | Codice della strada italiano, guida a destra | Sorpasso a sinistra, precedenza a destra, precedenza a chi è nell'anello in rotonda |
| Realizzazione | Simulatore su misura, basato su modelli pubblicati | Controllo completo sui comportamenti scorretti e sulle collisioni |

**Incluso nella prima versione:** veicoli a motore di più tipi, due profili di conducente con parametri regolabili, scenari singoli (un tratto o un nodo alla volta), collisioni, metriche, esecuzione di esperimenti in batch.

**Escluso dalla prima versione:** pedoni e ciclisti, reti urbane estese con scelta del percorso, meteo e visibilità, guasti meccanici, trasporto pubblico con fermate.

**Alternativa valutata:** usare un simulatore esistente come SUMO. È maturo e validato, ma i suoi modelli nascono per evitare le collisioni e i comportamenti scorretti vanno ottenuti forzando parametri pensati per altro. Per uno studio centrato proprio su violazioni e incidenti, il simulatore su misura è più trasparente. La scelta del simulatore su misura è confermata (sezione 13).

## 3. Modello dei veicoli

Ogni tipo di veicolo è definito da dimensioni e limiti fisici; il conducente (sezione 4) decide come usarli. I tipi sono configurabili e se ne possono aggiungere di nuovi senza modificare il codice.

| Tipo | Lunghezza (m) | Velocità massima (km/h) | Accelerazione max (m/s²) | Frenata confortevole (m/s²) | Frenata d'emergenza (m/s²) |
| --- | --- | --- | --- | --- | --- |
| Auto | 4,5 | 130 | 1,5 | 2,0 | 8,0 |
| Moto / scooter | 2,2 | 130 | 2,5 | 2,5 | 8,0 |
| Furgone | 6,0 | 110 | 1,2 | 2,0 | 7,0 |
| Camion | 12,0 | 80 | 0,6 | 1,5 | 6,0 |
| Autobus | 12,0 | 80 | 0,9 | 1,5 | 6,0 |

I valori sono default indicativi, da rivedere in fase di calibrazione.

### Moto longitudinale (car-following)

Si propone l'Intelligent Driver Model (IDM), il modello più usato per l'accodamento: pochi parametri, tutti con significato fisico, quindi facili da differenziare tra ligi e furbetti.

```latex
\frac{dv}{dt} = a\left[1 - \left(\frac{v}{v_0}\right)^{\delta} - \left(\frac{s^*(v,\Delta v)}{s}\right)^{2}\right],
\qquad
s^* = s_0 + vT + \frac{v\,\Delta v}{2\sqrt{ab}}
```

Dove v è la velocità, v₀ la velocità desiderata, s la distanza dal veicolo davanti, Δv la velocità di avvicinamento, T il distacco temporale desiderato, s₀ la distanza minima da fermo, a l'accelerazione massima, b la frenata confortevole.

L'IDM puro non produce mai collisioni. Per renderle possibili servono tre aggiunte: un tempo di reazione (il conducente agisce su informazioni vecchie di τ secondi), un errore di stima su distanze e velocità, e il limite fisico di frenata del veicolo.

### Cambio corsia

Si propone MOBIL: il conducente cambia corsia se il proprio guadagno di accelerazione supera una soglia, tenuto conto del danno imposto agli altri pesato da un fattore di cortesia p. Con p = 0 il conducente è del tutto egoista. Un vincolo di sicurezza limita la frenata che si può imporre a chi segue nella corsia di arrivo.

### Nodi (incroci, rotonde, immissioni)

Si usa l'accettazione del varco (gap acceptance): il conducente entra in una zona di conflitto solo se il tempo che lo separa dal prossimo veicolo con precedenza supera il suo varco critico.

## 4. Modello dei conducenti

Un profilo di conducente è un insieme di parametri che modifica i modelli della sezione 3; «ligio» e «furbetto» sono due profili predefiniti. L'utente sceglie la quota di furbetti e, se vuole, quanto sono scorretti (intensità da 0 a 1, che interpola tra i due profili).

| Comportamento | Ligio | Furbetto | Parametro |
| --- | --- | --- | --- |
| Distanza di sicurezza | Distacco 1,5 s | Distacco 0,6 s (sta attaccato) | T |
| Velocità | Limite ± 5% | 120–130% del limite | fattore di velocità |
| Sorpasso | Solo a sinistra, poi rientra a destra | Anche a destra, zigzag tra le corsie | sorpasso a destra sì/no |
| Cambio corsia | Cortese (p = 0,5), solo con varco ampio | Egoista (p = 0), si infila in varchi stretti e fa frenare chi segue | p, soglia, frenata imposta max |
| Immissione in tangenziale | Entra appena trova un varco sicuro | Percorre la rampa fino in fondo, o la corsia d'emergenza, e forza l'ingresso | varco critico, uso emergenza |
| Code in uscita o restringimento | Si accoda per tempo | Resta nella corsia libera e taglia all'ultimo | distanza di accodamento |
| Stop e precedenze | Si ferma, varco critico 5–6 s | Non si ferma, varco critico 2–3 s, a volte ignora la precedenza | varco critico, prob. di violazione |
| Semaforo | Si ferma al giallo se può | Passa col giallo e nei primi secondi di rosso | secondi di rosso tollerati |
| Rotonda | Dà precedenza a chi è nell'anello, corsia corretta | Entra forzando, taglia le corsie, esce dalla corsia interna | varco critico, disciplina di corsia |
| Freccia | Sempre | Mai: gli altri si accorgono della manovra in ritardo | segnalazione sì/no |

Regole comuni a entrambi i profili:

- **Tutti cercano di evitare l'urto.** Anche il furbetto frena se sta per tamponare, e i ligi frenano per chi taglia loro la strada. È questo meccanismo che trasferisce il costo sugli altri.
- **Tutti sono imperfetti.** Tempo di reazione ed errore di stima valgono per entrambi i profili, altrimenti gli incidenti non sarebbero possibili.
- **Variabilità individuale.** I parametri di ogni conducente sono estratti da una distribuzione attorno ai valori del profilo: non esistono due conducenti identici.
- **Comportamenti attivabili uno a uno.** Ogni riga della tabella si può accendere o spegnere, per capire quale comportamento causa quanta parte del danno.

Nota di realismo: non tutto ciò che viene percepito come «fare il furbo» è necessariamente dannoso. In un restringimento, per esempio, usare entrambe le corsie fino in fondo e alternarsi può smaltire la coda meglio dell'accodamento anticipato. Il simulatore deve poter mostrare anche risultati di questo tipo.

### Imitazione

Un conducente ligio può diventare furbetto, in due modalità indipendenti ed entrambe disattivabili. Nell'esperimento base l'imitazione è spenta, perché lì la quota di furbetti deve restare la variabile controllata.

- **Reazione al torto subito.** Ogni volta che un ligio è costretto a frenare da un taglio di corsia, si vede negare una precedenza o viene superato da chi salta la coda, diventa furbetto con una certa probabilità per il resto del suo viaggio. Dato che in uno scenario singolo un viaggio dura pochi minuti, l'effetto è limitato.
- **Imitazione a turni.** La simulazione si ripete per più turni, come giorni successivi sullo stesso tragitto. Dopo ogni turno una parte dei conducenti adotta il profilo che in quel turno ha impiegato meno tempo, in proporzione al vantaggio osservato. È la modalità che mostra come il comportamento si diffonde e dove si ferma.

| Parametro | Default | Intervallo |
| --- | --- | --- |
| Probabilità di conversione per torto subito | 5% | 0–50% |
| Numero di turni | 30 | 1–200 |
| Quota iniziale di furbetti | 5% | 0–100% |
| Velocità di imitazione: quota di conducenti che cambia profilo per ogni 10% di vantaggio | 5% | 0–50% |

Metriche aggiuntive: quota di furbetti nel tempo, quota di equilibrio a cui la diffusione si ferma, e throughput e tempi di percorrenza a quell'equilibrio rispetto al turno iniziale.

## 5. Scenari

La prima versione comprende sette scenari, ciascuno costruito attorno a un comportamento scorretto tipico. Sono tutti nella prima versione.

| # | Scenario | Geometria di default | Comportamento scorretto chiave | Versione |
| --- | --- | --- | --- | --- |
| 1 | Rettilineo a più corsie | 3 corsie, 3 km | Sorpasso a destra, zigzag, distanza ridotta | v1 (serve anche per la validazione) |
| 2 | Immissione in tangenziale | 2–3 corsie, rampa con corsia di accelerazione di 200 m, corsia d'emergenza | Ingresso forzato, uso della corsia d'emergenza | v1 |
| 3 | Incrocio a raso | 4 bracci; varianti con stop, precedenza a destra, semaforo | Mancata precedenza, stop ignorato, passaggio col rosso | v1 |
| 4 | Rotonda | 4 bracci, anello a 1 o 2 corsie, diametro 30–40 m | Ingresso forzato, taglio delle corsie | v1 |
| 5 | Uscita con coda | Corsia di uscita satura che risale sulla carreggiata | Salto della coda con taglio all'ultimo | v1 |
| 6 | Restringimento 1 | Da 2 corsie a 1 (cantiere) | Salto della coda, mancata alternanza | v1 |
| 7 | Restringimento 2 | Da 3 corsie a 2 corsie (Cantiere)&#32; | Salto della coda, mancata alternanza | v1 |

I due restringimenti si confrontano tra loro: nel passaggio da 3 a 2 corsie la capacità residua è doppia e chi salta la coda può continuare a cambiare corsia anche dopo la strettoia.

Per ogni scenario si configurano la domanda di traffico (veicoli/ora per ciascun ingresso), la ripartizione delle destinazioni (matrice origine/destinazione) e la composizione dei veicoli. Gli arrivi sono casuali (processo di Poisson) e ogni veicolo riceve tipo e profilo secondo le quote impostate.

Gli scenari sono descritti in file di configurazione, non nel codice: aggiungerne uno nuovo significa scrivere un file che elenca corsie, connessioni, zone di conflitto e regole di precedenza.

## 6. Incidenti e quasi-incidenti

Un incidente avviene quando le sagome di due veicoli si sovrappongono: è una conseguenza fisica della guida, non un evento estratto a sorte. Nasce quando un conducente si trova in una situazione che tempo di reazione e limite di frenata non gli permettono più di risolvere.

**Cosa si registra per ogni incidente:** istante, posizione, tipo (tamponamento, urto laterale in cambio corsia, urto in zona di conflitto), velocità relativa, tipo e profilo dei veicoli coinvolti, e quale veicolo stava violando una regola in quel momento.

**Conseguenze sul traffico:** i veicoli coinvolti restano fermi sul posto per una durata configurabile e bloccano la corsia, poi vengono rimossi. Questo è essenziale: buona parte del danno sistemico di un incidente è la coda che genera. Deve esistere anche una modalità in cui i veicoli incidentati spariscono subito, per separare l'effetto «comportamento» dall'effetto «blocco».

**Quasi-incidenti.** Gli incidenti sono eventi rari e servirebbero moltissime repliche per confrontarli in modo affidabile. Si misurano quindi anche indicatori surrogati, molto più frequenti:

- tempo alla collisione (TTC) sotto 1,5 s;
- tempo tra il passaggio di due veicoli sullo stesso punto di conflitto (PET) sotto 1 s;
- frenate oltre 4 m/s².

**Limite da dichiarare:** il numero assoluto di incidenti del simulatore non è confrontabile con le statistiche reali. Sono significativi solo i confronti relativi tra configurazioni (per esempio 30% di furbetti contro 0%).

## 7. Parametri configurabili

Tutti i parametri stanno in un file di configurazione e si possono sovrascrivere da riga di comando. La quota di furbetti è il parametro principale dello studio; gli altri definiscono le condizioni in cui lo si misura.

| Gruppo | Parametro | Default | Intervallo |
| --- | --- | --- | --- |
| Popolazione | Quota di furbetti | 0% | 0–100% |
| Popolazione | Quota di furbetti per tipo di veicolo (facoltativa) | uguale per tutti | 0–100% |
| Popolazione | Intensità della scorrettezza | 1,0 | 0–1 |
| Popolazione | Composizione: auto / moto / furgoni / camion / autobus | 75 / 8 / 10 / 5 / 2 % | libera, somma 100% |
| Domanda | Flusso per ingresso | 1.200 veic/h | 100–2.200 veic/h per corsia |
| Domanda | Ripartizione delle destinazioni | uniforme | libera |
| Infrastruttura | Limite di velocità | 90 km/h tangenziale, 50 km/h urbano | 30–130 km/h |
| Infrastruttura | Numero di corsie | secondo scenario | 1–4 |
| Infrastruttura | Lunghezza della corsia di accelerazione | 200 m | 50–400 m |
| Infrastruttura | Regolazione dell'incrocio | stop | stop, precedenza a destra, semaforo |
| Infrastruttura | Ciclo semaforico (verde / giallo / rosso) | 30 / 4 / 30 s | libero |
| Conducente | Tempo di reazione | 1,0 s | 0,5–1,5 s |
| Conducente | Errore di stima di distanza e velocità | 5% | 0–20% |
| Conducente | Distacco temporale, cortesia, varco critico, fattore di velocità | vedi sezione 4 | per profilo |
| Conducente | Interruttore per ogni comportamento scorretto | tutti attivi | sì / no |
| Incidenti | Durata del blocco dopo un incidente | 300 s | 0–1.800 s |
| Incidenti | Soglie di TTC, PET e frenata brusca | 1,5 s / 1 s / 4 m/s² | libere |
| Simulazione | Passo di tempo | 0,1 s | 0,05–0,5 s |
| Simulazione | Durata e periodo di riscaldamento escluso dalle metriche | 3.600 s e 600 s | liberi |
| Simulazione | Seme casuale e numero di repliche | 1 e 20 | liberi |

### Parametri aggiuntivi suggeriti

- **Livello di domanda rispetto alla capacità.** È il parametro che più condiziona i risultati: con strada vuota i furbetti danneggiano poco, vicino alla saturazione basta poco per innescare la coda.
- **Controlli.** Probabilità che una violazione sia sanzionata (autovelox, pattuglia), con il furbetto che torna ligio per un certo tratto. Permette di studiare quanto controllo serve per recuperare il throughput. Versione 2.
- **Imitazione.** Un ligio danneggiato più volte può diventare furbetto con una certa probabilità. Permette di studiare la diffusione del comportamento. Inclusa nella prima versione (sezione 4).
- **Aggressività crescente con l'attesa.** Il varco critico si riduce quanto più a lungo un conducente resta fermo a un incrocio. Vale anche per i ligi ed è un effetto osservato nella realtà.

## 8. Metriche

Le metriche sono di tre famiglie: efficienza del sistema, confronto tra i due profili, sicurezza. Ognuna è calcolata dopo il periodo di riscaldamento e salvata per singola replica.

| Famiglia | Metrica | Unità | Ipotesi che verifica |
| --- | --- | --- | --- |
| Sistema | Throughput: veicoli usciti dallo scenario | veic/h | H2 |
| Sistema | Tempo medio di percorrenza | s | H2 |
| Sistema | Ritardo medio rispetto al flusso libero | s/veicolo | H2 |
| Sistema | Velocità media e sua variabilità | km/h | H2 |
| Sistema | Rallentamenti: episodi con velocità sotto il 30% del limite, numero e durata | n, s | H2 |
| Sistema | Lunghezza delle code, media e massima | m | H2 |
| Sistema | Veicoli che non riescono a entrare (domanda non servita) | veic/h | H2 |
| Profilo | Tempo medio di percorrenza dei ligi e dei furbetti, separati | s | H1, H3 |
| Profilo | Vantaggio del furbetto: differenza tra i due tempi | s, % | H1 |
| Profilo | Costo imposto: frenate che ogni furbetto provoca negli altri | n per veicolo | H2 |
| Sicurezza | Incidenti per 1.000 veicoli, per tipo e per profilo coinvolto | n | H2 |
| Sicurezza | Quasi-incidenti (TTC, PET) per 1.000 veicoli | n | H2 |
| Sicurezza | Frenate brusche per 1.000 veicoli | n | H2 |

Due indicatori di sintesi riassumono lo studio:

- **Prezzo della furbizia:** variazione percentuale del tempo medio di percorrenza di tutti i veicoli rispetto allo scenario con 0% di furbetti.
- **Quota di pareggio:** la quota di furbetti oltre la quale il loro tempo di percorrenza supera quello di un ligio nello scenario con 0% di furbetti. Sotto questa soglia fare il furbo conviene; sopra, perdono tutti, furbetti compresi.

## 9. Disegno sperimentale

L'esperimento base fa variare la quota di furbetti tenendo fermo tutto il resto, e ripete ogni configurazione abbastanza volte da distinguere l'effetto dal caso.

1. **Quote di furbetti:** 0, 5, 10, 20, 30, 40, 50, 60, 80, 100%.
2. **Livelli di domanda:** tre per scenario, circa 50%, 85% e 110% della capacità misurata con soli ligi.
3. **Repliche:** almeno 20 per configurazione, con semi diversi.
4. **Numeri casuali comuni:** a parità di seme, gli arrivi dei veicoli sono identici per tutte le quote. Così le differenze dipendono dal comportamento e non da un traffico più o meno fortunato.
5. **Risultati:** per ogni metrica, media e intervallo di confidenza al 95% in funzione della quota di furbetti, un grafico per scenario e livello di domanda.

In totale sono 10 quote × 3 domande × 20 repliche = 600 simulazioni per scenario, da cui il requisito di prestazioni della sezione 10.

Tre esperimenti complementari:

- **Furbetto singolo.** Un solo furbetto in un traffico di ligi: misura il vantaggio individuale nella sua forma più pura (H1).
- **Un comportamento alla volta.** Si attiva una sola riga della tabella della sezione 4 per volta, per attribuire il danno ai singoli comportamenti.
- **Sensibilità.** Si ripete l'esperimento base variando tempo di reazione, intensità della scorrettezza e durata del blocco, per verificare che le conclusioni non dipendano da un solo valore scelto a mano.

## 10. Requisiti

I requisiti sono numerati per poterli richiamare in fase di implementazione e di verifica. Priorità: M = obbligatorio in v1, S = desiderabile in v1, C = versione 2.

### Funzionali

| ID | Requisito | Priorità |
| --- | --- | --- |
| RF-01 | Definire tipi di veicolo con lunghezza, velocità massima, accelerazione e frenate, da file di configurazione | M |
| RF-02 | Definire profili di conducente come insiemi di parametri; fornire i profili «ligio» e «furbetto» predefiniti | M |
| RF-03 | Impostare la quota di furbetti, globale e facoltativamente per tipo di veicolo | M |
| RF-04 | Attivare o disattivare singolarmente ogni comportamento scorretto e regolarne l'intensità | M |
| RF-05 | Moto longitudinale con IDM esteso con tempo di reazione, errore di stima e limite fisico di frenata | M |
| RF-06 | Cambio corsia con MOBIL, con regola di sorpasso a sinistra e rientro a destra per i ligi | M |
| RF-07 | Gestione dei nodi con accettazione del varco e regole di precedenza (stop, precedenza a destra, anello, semaforo) | M |
| RF-08 | Sette scenari: rettilineo, immissione in tangenziale, uscita con coda, restringimento 2→1, restringimento 3→2, incrocio, rotonda, descritti in file di configurazione | M |
| RF-09 | Generazione dei veicoli con arrivi casuali, flusso per ingresso e ripartizione delle destinazioni | M |
| RF-10 | Rilevamento delle collisioni per sovrapposizione delle sagome, con registrazione dei dati della sezione 6 | M |
| RF-11 | Blocco della corsia dopo un incidente per una durata configurabile, compresa la durata zero | M |
| RF-12 | Rilevamento dei quasi-incidenti (TTC, PET, frenate brusche) | M |
| RF-13 | Calcolo di tutte le metriche della sezione 8, totali e separate per profilo | M |
| RF-14 | Esecuzione in batch di una griglia di parametri con più repliche e numeri casuali comuni | M |
| RF-15 | Esportazione dei risultati per replica (CSV o Parquet) e della configurazione usata | M |
| RF-16 | Rapporto automatico con i grafici metrica contro quota di furbetti e intervalli di confidenza | M |
| RF-17 | Visualizzazione animata di una singola simulazione, con ligi e furbetti in colori diversi e incidenti evidenziati | M |
| RF-18 | Traccia completa delle traiettorie di una simulazione, per analisi e riproduzione | S |
| RF-19 | Imitazione in due modalità disattivabili, reazione al torto subito e imitazione a turni, con le relative metriche (sezione 4) | M |
| RF-20 | Controlli: autovelox e pattuglie (sezione 7) | C |

### Non funzionali

| ID | Requisito | Priorità |
| --- | --- | --- |
| RNF-01 | Riproducibilità: stessa configurazione e stesso seme producono risultati identici | M |
| RNF-02 | Prestazioni: un'ora simulata con 500 veicoli presenti in meno di 60 s senza grafica | M |
| RNF-03 | Esecuzione parallela delle repliche su più core | M |
| RNF-04 | Estendibilità: nuovi tipi di veicolo, profili e scenari senza modificare il motore | M |
| RNF-05 | Motore di simulazione separato dalla grafica, eseguibile senza interfaccia | M |
| RNF-06 | Test automatici per i modelli (IDM, MOBIL, varchi) e per i casi della sezione 12 | M |
| RNF-07 | Ogni file di risultati riporta configurazione, seme e versione del codice | S |
| RNF-08 | Implementazione in Python | M |
| RNF-09 | Implementazione privilegiando la leggibilità e non l'ottimizzazione prestazionale&#32; | M |
| RNF-10 | Non sovraingegnerizzare | M |

## 11. Architettura proposta

Si propone Python con un motore di simulazione senza grafica, attorno al quale stanno configurazione, esperimenti e visualizzazione come moduli separati. Python è adatto all'analisi dei risultati; se le prestazioni non bastassero, il ciclo interno si può vettorizzare con NumPy senza cambiare l'architettura. Per la parte grafica proponi tu qualcosa che possa essere renderizzato anche su browser

| Modulo | Responsabilità |
| --- | --- |
| `config` | Lettura e validazione dei file YAML: veicoli, profili, scenario, esperimento |
| `network` | Corsie, connessioni, zone di conflitto, regole di precedenza, semafori |
| `vehicles` | Stato e limiti fisici di ogni veicolo |
| `drivers` | Profili, estrazione dei parametri individuali, percezione con ritardo ed errore |
| `models` | IDM, MOBIL, accettazione del varco |
| `demand` | Generazione dei veicoli agli ingressi |
| `engine` | Ciclo di simulazione e gestione del seme |
| `safety` | Collisioni, quasi-incidenti, blocco e rimozione dei veicoli incidentati |
| `metrics` | Rilevatori, registro degli eventi, calcolo degli indicatori |
| `experiments` | Griglie di parametri, repliche in parallelo, raccolta dei risultati |
| `report` | Grafici e tabelle di sintesi |
| `viz` | Animazione di una singola simulazione (facoltativa) |

A ogni passo di tempo il motore esegue, nell'ordine:

1. inserimento dei nuovi veicoli agli ingressi;
2. percezione: ogni conducente osserva i vicini con il proprio ritardo ed errore;
3. decisioni discrete: cambio corsia, ingresso in una zona di conflitto;
4. calcolo dell'accelerazione, limitata dalla fisica del veicolo;
5. aggiornamento simultaneo di posizioni e velocità di tutti i veicoli;
6. rilevamento di collisioni e quasi-incidenti;
7. aggiornamento delle metriche e rimozione dei veicoli usciti.

L'aggiornamento simultaneo al punto 5 è un vincolo: se i veicoli fossero aggiornati uno dopo l'altro, il risultato dipenderebbe dall'ordine di elaborazione.

**Tecnologie:** Python 3.11 o superiore, NumPy, YAML per la configurazione, pandas e Parquet o CSV per i risultati, Matplotlib per i grafici, multiprocessing per le repliche, pytest per i test. Per l'animazione, pygame oppure una pagina web che riproduce la traccia salvata.

## 12. Validazione e piano di sviluppo

Prima di credere ai risultati sui furbetti bisogna verificare che il simulatore riproduca un traffico plausibile con soli conducenti ligi. I criteri di accettazione sono:

| Verifica | Criterio |
| --- | --- |
| Traffico di soli ligi | Incidenti assenti o rarissimi a ogni livello di domanda |
| Capacità di una corsia | Flusso massimo tra circa 1.800 e 2.200 veic/h, in linea con i valori tipici di una corsia autostradale |
| Relazione flusso–densità | Il flusso cresce con la densità fino a un massimo e poi cala; compaiono onde di stop-and-go in congestione |
| Conservazione | Veicoli entrati = usciti + presenti + rimossi per incidente |
| Riproducibilità | Due esecuzioni con lo stesso seme danno risultati identici |
| Passo di tempo | Dimezzando il passo le metriche cambiano meno del 5% |
| Veicolo isolato | Raggiunge la velocità desiderata e si ferma a uno stop senza superare la linea |

### Fasi di sviluppo

1. **Motore e rettilineo.** Configurazione, veicoli, IDM, MOBIL, generazione del traffico, metriche di sistema. Verifiche di validazione sul rettilineo.
2. **Profili e sicurezza.** Profilo furbetto, tempo di reazione ed errore di stima, collisioni, quasi-incidenti, metriche per profilo.
3. **Immissione, uscita e restringimenti.** Rampa, corsia di accelerazione, corsia d'emergenza; poi uscita con coda e restringimenti 2→1 e 3→2, che riusano la stessa logica di cambio corsia obbligato.
4. **Incrocio e rotonda.** Zone di conflitto, regole di precedenza, semaforo.
5. **Esperimenti e rapporto.** Griglie, repliche in parallelo, grafici con intervalli di confidenza.
6. **Animazione e imitazione.** Animazione semplice vista dall'alto e le due modalità di imitazione. I controlli restano per la versione 2.

Ogni fase si chiude con test automatici e con una simulazione dimostrativa; il primo risultato sulle ipotesi è disponibile già alla fine della fase 2.

## 13. Decisioni prese

Le otto scelte progettuali principali sono riepilogate di seguito e il resto del documento è allineato a queste decisioni.

| Decisione | Scelta | Conseguenza |
| --- | --- | --- |
| Piattaforma | Simulatore su misura in Python | Nessuna dipendenza da SUMO |
| Animazione | Sì, semplice, nella prima versione | RF-17 diventa obbligatorio; il motore resta indipendente dalla grafica |
| Destinatari | Divulgazione | Contano chiarezza dei grafici e animazione; non serve la calibrazione su dati reali, ma i limiti del modello vanno dichiarati |
| Scenari della prima versione | Tutti e sette: rettilineo, immissione, incrocio, rotonda, uscita con coda, restringimento da 2 a 1 corsia, restringimento da 3 a 2 corsie | Nessuno scenario rimandato alla versione 2 (sezione 5) |
| Quota di furbetti per tipo di veicolo | Uguale di default, differenziabile | Come proposto |
| Blocco dopo un incidente | 300 s di default, configurabile | Come proposto |
| Valori del profilo furbetto | Default della sezione 4, modificabili | Si regolano osservando la simulazione |
| Estensioni | Imitazione nella prima versione; controlli in versione 2 | Nuova sottosezione «Imitazione» nella sezione 4 |
