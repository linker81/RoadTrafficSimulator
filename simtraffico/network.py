"""Rete stradale: corsie, connessioni, zone di conflitto, regole di precedenza, semafori.

Uno scenario è descritto in un file YAML (cartella ``config/scenari``) che elenca:

* ``tratti``: gruppi di corsie parallele con una geometria (spezzata o arco).
  La corsia 0 è la più a destra; le altre stanno alla sua sinistra. Le corsie di
  un tratto condividono la coordinata longitudinale ``s`` (metri dall'inizio del
  tratto), così un cambio corsia non cambia ``s``. Una corsia può esistere solo
  su una parte del tratto (``corsie_parziali``): è il caso della corsia di
  accelerazione o della corsia chiusa da un cantiere.
* ``connessioni``: da quale corsia (e a quale progressiva) si passa a quale altra.
  Se i due estremi non coincidono, la rete crea da sola la corsia di raccordo
  dentro il nodo (una curva di Bézier).
* ``ingressi`` e ``uscite``: dove nascono e dove spariscono i veicoli.
* regole di precedenza (``regola`` su tratto o connessione): ``stop``,
  ``dare_precedenza``, ``destra``, ``semaforo``; in assenza, la corsia ha precedenza.

Le zone di conflitto (incroci e confluenze di traiettorie) sono ricavate dalla
geometria; chi deve cedere è deciso dalle regole di precedenza.

Per ogni corsia e destinazione la rete precalcola una tabella di instradamento:
corsia successiva, numero di cambi corsia ancora necessari (``costo``) e ultima
progressiva utile per farli (``s_lim``). È su queste tabelle che si basa il
«cambio corsia obbligato» usato da immissione, uscita e restringimenti.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

# Codici delle regole di precedenza di una connessione.
NESSUNA, DESTRA, SEMAFORO, DARE_PRECEDENZA, STOP = 0, 1, 2, 3, 4
CODICI_REGOLA = {
    None: NESSUNA, "precedenza": NESSUNA, "destra": DESTRA, "semaforo": SEMAFORO,
    "dare_precedenza": DARE_PRECEDENZA, "stop": STOP,
}
# Rango: chi ha rango più alto passa prima.
RANGO = {NESSUNA: 2, DESTRA: 1, SEMAFORO: 1, DARE_PRECEDENZA: 0, STOP: 0}

VERDE, GIALLO, ROSSO = 0, 1, 2
USCITA_RETE = -2          # «corsia successiva» di chi sta lasciando lo scenario
ACCEL_LATERALE = 2.0      # m/s², fissa la velocità di percorrenza delle curve nei nodi
PUNTI_TABELLA = 65        # campioni per corsia nella tabella s -> (x, y)


# ----------------------------------------------------------------------------
# Geometria elementare su spezzate
# ----------------------------------------------------------------------------

def lunghezze_cumulate(punti: np.ndarray) -> np.ndarray:
    passi = np.hypot(*np.diff(punti, axis=0).T)
    return np.concatenate([[0.0], np.cumsum(passi)])


def punto_a(punti: np.ndarray, distanza: float) -> tuple[np.ndarray, np.ndarray]:
    """Punto e direzione (versore) alla distanza data lungo la spezzata."""
    cum = lunghezze_cumulate(punti)
    distanza = min(max(distanza, 0.0), cum[-1])
    i = min(int(np.searchsorted(cum, distanza, side="right")) - 1, len(punti) - 2)
    tratto = punti[i + 1] - punti[i]
    lung = np.hypot(*tratto)
    direzione = tratto / lung
    return punti[i] + direzione * (distanza - cum[i]), direzione


def sotto_spezzata(punti: np.ndarray, da: float, a: float) -> np.ndarray:
    cum = lunghezze_cumulate(punti)
    interni = [p for p, c in zip(punti, cum) if da + 1e-6 < c < a - 1e-6]
    return np.array([punto_a(punti, da)[0], *interni, punto_a(punti, a)[0]])


def sposta_a_sinistra(punti: np.ndarray, scarto: float, chiusa: bool = False) -> np.ndarray:
    """Spezzata parallela, spostata di ``scarto`` metri a sinistra del senso di marcia."""
    if scarto == 0:
        return punti.copy()
    seg = np.diff(punti, axis=0)
    seg = seg / np.hypot(*seg.T)[:, None]
    normali = np.column_stack([-seg[:, 1], seg[:, 0]])
    prima = np.vstack([normali[-1] if chiusa else normali[0], normali])
    dopo = np.vstack([normali, normali[0] if chiusa else normali[-1]])
    media = prima + dopo
    media /= np.hypot(*media.T)[:, None]
    coseno = np.clip(np.sum(media * dopo, axis=1), 0.3, 1.0)
    return punti + media * (scarto / coseno)[:, None]


def arco(centro, raggio, da_gradi, a_gradi) -> np.ndarray:
    n = max(2, int(abs(a_gradi - da_gradi) / 3) + 1)
    ang = np.radians(np.linspace(da_gradi, a_gradi, n))
    return np.column_stack([centro[0] + raggio * np.cos(ang), centro[1] + raggio * np.sin(ang)])


def bezier(p0, d0, p3, d3, n=13) -> np.ndarray:
    """Curva di raccordo dal punto p0 (direzione d0) al punto p3 (direzione d3)."""
    k = 0.4 * np.hypot(*(p3 - p0))
    p1, p2 = p0 + d0 * k, p3 - d3 * k
    t = np.linspace(0, 1, n)[:, None]
    return (1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t ** 2 * p2 + t ** 3 * p3


def raggio_minimo(punti: np.ndarray) -> float:
    """Raggio di curvatura minimo di una spezzata (cerchio per tre punti consecutivi)."""
    minimo = math.inf
    for a, b, c in zip(punti[:-2], punti[1:-1], punti[2:]):
        ab, bc, ca = np.hypot(*(b - a)), np.hypot(*(c - b)), np.hypot(*(a - c))
        area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
        if area2 > 1e-9:
            minimo = min(minimo, ab * bc * ca / (2 * area2))
    return minimo


def intersezioni(pa: np.ndarray, pb: np.ndarray) -> list[tuple[float, float]]:
    """Punti in cui due spezzate si incrociano, come distanze lungo ciascuna."""
    ca, cb = lunghezze_cumulate(pa), lunghezze_cumulate(pb)
    trovate = []
    for i in range(len(pa) - 1):
        p, r = pa[i], pa[i + 1] - pa[i]
        for j in range(len(pb) - 1):
            q, s = pb[j], pb[j + 1] - pb[j]
            den = r[0] * s[1] - r[1] * s[0]
            if abs(den) < 1e-12:
                continue
            qp = q - p
            t = (qp[0] * s[1] - qp[1] * s[0]) / den
            u = (qp[0] * r[1] - qp[1] * r[0]) / den
            if 0 <= t <= 1 and 0 <= u <= 1:
                da, db = ca[i] + t * np.hypot(*r), cb[j] + u * np.hypot(*s)
                if not any(abs(da - x) < 0.5 and abs(db - y) < 0.5 for x, y in trovate):
                    trovate.append((da, db))
    return trovate


# ----------------------------------------------------------------------------
# Elementi della rete
# ----------------------------------------------------------------------------

@dataclass
class Corsia:
    indice: int
    nome: str
    tratto: str
    numero: int                 # 0 = la più a destra del tratto
    s0: float                   # progressiva di inizio
    fine: float                 # progressiva di fine per tutti
    fine_ext: float             # fine per chi usa il tratto riservato (es. corsia d'emergenza)
    limite: float               # m/s
    punti: np.ndarray           # asse della corsia tra s0 e fine_ext
    giro: float = 0.0           # lunghezza dell'anello se la corsia è circolare, altrimenti 0
    in_nodo: bool = False       # corsia di raccordo creata dentro un nodo
    regola: int = NESSUNA
    fase: int = -1              # fase semaforica che ne regola l'ingresso
    richiede: str | None = None
    larghezza: float = 3.5

    def progressiva(self, dist_asse: float) -> float:
        """Converte una distanza lungo l'asse disegnato nella progressiva s."""
        totale = lunghezze_cumulate(self.punti)[-1]
        return self.s0 + dist_asse / totale * (self.fine_ext - self.s0)

    def punto(self, s: float):
        totale = lunghezze_cumulate(self.punti)[-1]
        return punto_a(self.punti, (s - self.s0) / (self.fine_ext - self.s0) * totale)


@dataclass
class Connessione:
    da: int
    partenza: float
    a: int
    arrivo: float
    regola: int = NESSUNA
    fase: int = -1
    richiede: str | None = None
    controllata: bool = False   # serve un «via libera» (accettazione del varco) per imboccarla


@dataclass
class Conflitto:
    corsia_a: int
    pos_a: float
    corsia_b: int
    pos_b: float
    tipo: str                   # "incrocio" o "confluenza"
    vince: int                  # 0 nessuno, 1 la corsia A ha precedenza, 2 la corsia B


@dataclass
class Ingresso:
    nome: str
    corsie: list[int]
    flusso: float               # veicoli/ora
    destinazioni: dict[int, float] = field(default_factory=dict)


class Rete:
    def __init__(self, scenario: dict):
        self.nome = scenario.get("nome", "scenario")
        self.descrizione = scenario.get("descrizione", "")
        self.larghezza = float(scenario.get("larghezza_corsia", 3.5))
        self.limite_default = float(scenario.get("limite_kmh", 50)) / 3.6
        self.semaforo = scenario.get("semaforo", {"verde": 30, "giallo": 4, "rosso": 30})
        self.vista = scenario.get("vista")
        self.corsie: list[Corsia] = []
        self.per_nome: dict[str, int] = {}
        self.connessioni: list[Connessione] = []
        self._riferimenti: dict[str, np.ndarray] = {}

        tratti = self._applica_variante(scenario)
        for tratto in tratti:
            self._crea_tratto(tratto)
        for conn in scenario.get("connessioni", []):
            self._crea_connessione(conn, {t["id"]: t for t in tratti})
        self._vicini()
        self._uscite_e_ingressi(scenario)
        self._trova_conflitti()
        self._tabelle_instradamento()
        self._tabelle_geometria()

    # ------------------------------------------------------------------ costruzione

    @staticmethod
    def _applica_variante(scenario: dict) -> list[dict]:
        """Le ``varianti`` sono ritocchi ai tratti scelti con ``regolazione`` (es. stop/semaforo)."""
        tratti = [dict(t) for t in scenario["tratti"]]
        scelta = scenario.get("regolazione")
        if scelta is not None:
            varianti = scenario.get("varianti", {})
            if scelta not in varianti:
                raise ValueError(f"regolazione «{scelta}» sconosciuta: disponibili {sorted(varianti)}")
            for tratto in tratti:
                tratto.update(varianti[scelta].get(tratto["id"], {}))
        return tratti

    def _crea_tratto(self, t: dict) -> None:
        if "arco" in t:
            a = t["arco"]
            riferimento = arco(a["centro"], a["raggio"], a["da_gradi"], a["a_gradi"])
            circolare = abs(abs(a["a_gradi"] - a["da_gradi"]) - 360) < 1e-6
        else:
            riferimento = np.array(t["geometria"], dtype=float)
            circolare = False
        lunghezza = lunghezze_cumulate(riferimento)[-1]
        self._riferimenti[t["id"]] = riferimento
        limite = float(t.get("limite_kmh", self.limite_default * 3.6)) / 3.6
        parziali = {p["corsia"]: p for p in t.get("corsie_parziali", [])}
        for k in range(int(t.get("corsie", 1))):
            p = parziali.get(k, {})
            s0, fine = float(p.get("da", 0.0)), float(p.get("a", lunghezza))
            fine_ext = float(p.get("a_scorretti", fine))
            if circolare:
                punti = sposta_a_sinistra(riferimento[:-1], k * self.larghezza, chiusa=True)
                punti = np.vstack([punti, punti[0]])
            else:
                punti = sposta_a_sinistra(sotto_spezzata(riferimento, s0, fine_ext), k * self.larghezza)
            self._aggiungi_corsia(Corsia(
                indice=len(self.corsie), nome=f"{t['id']}.{k}", tratto=t["id"], numero=k,
                s0=s0, fine=fine, fine_ext=fine_ext, limite=limite, punti=punti,
                giro=lunghezza if circolare else 0.0, richiede=p.get("richiede"),
                larghezza=self.larghezza))

    def _aggiungi_corsia(self, corsia: Corsia) -> int:
        self.corsie.append(corsia)
        self.per_nome[corsia.nome] = corsia.indice
        return corsia.indice

    def _crea_connessione(self, c: dict, tratti: dict) -> None:
        da, a = self.corsie[self.per_nome[c["da"]]], self.corsie[self.per_nome[c["a"]]]
        partenza = float(c.get("partenza", da.fine))
        arrivo = float(c.get("arrivo", a.s0))
        origine = tratti[da.tratto]
        regola = CODICI_REGOLA[c.get("regola", origine.get("regola"))]
        fase = int(c.get("fase", origine.get("fase", -1))) if regola == SEMAFORO else -1
        richiede = c.get("richiede")
        p0, d0 = da.punto(partenza)
        p3, d3 = a.punto(arrivo)
        if np.hypot(*(p3 - p0)) < 0.5:
            self.connessioni.append(Connessione(da.indice, partenza, a.indice, arrivo, regola, fase, richiede))
            return
        # Estremi distanti: serve una corsia di raccordo dentro il nodo.
        punti = bezier(p0, d0, p3, d3)
        lunghezza = lunghezze_cumulate(punti)[-1]
        limite = min(da.limite, a.limite, max(2.5, math.sqrt(ACCEL_LATERALE * raggio_minimo(punti))))
        raccordo = self._aggiungi_corsia(Corsia(
            indice=len(self.corsie), nome=f"{da.nome}>{a.nome}", tratto=f"{da.nome}>{a.nome}",
            numero=0, s0=0.0, fine=lunghezza, fine_ext=lunghezza, limite=limite, punti=punti,
            in_nodo=True, regola=regola, fase=fase, richiede=richiede, larghezza=self.larghezza))
        self.connessioni.append(Connessione(da.indice, partenza, raccordo, 0.0, regola, fase, richiede))
        self.connessioni.append(Connessione(raccordo, lunghezza, a.indice, arrivo))

    def _vicini(self) -> None:
        n = len(self.corsie)
        self.sx = np.full(n, -1, dtype=np.int64)
        self.dx = np.full(n, -1, dtype=np.int64)
        for c in self.corsie:
            sinistra = self.per_nome.get(f"{c.tratto}.{c.numero + 1}")
            if sinistra is not None and not c.in_nodo:
                self.sx[c.indice] = sinistra
                self.dx[sinistra] = c.indice

    def _uscite_e_ingressi(self, scenario: dict) -> None:
        self.destinazioni: list[str] = []
        self.pozzi: list[set[int]] = []
        for u in scenario["uscite"]:
            self.destinazioni.append(u["nome"])
            self.pozzi.append(set(self._corsie_di(u)))
        self.ingressi: list[Ingresso] = []
        for i in scenario["ingressi"]:
            corsie = [k for k in self._corsie_di(i) if self.corsie[k].s0 == 0.0]
            dest = {self.destinazioni.index(nome): float(q) for nome, q in i["destinazioni"].items()}
            self.ingressi.append(Ingresso(i["nome"], corsie, float(i["flusso"]), dest))

    def _corsie_di(self, voce: dict) -> list[int]:
        if "corsie" in voce:
            return [self.per_nome[nome] for nome in voce["corsie"]]
        return [c.indice for c in self.corsie if c.tratto == voce["tratto"]]

    # ------------------------------------------------------------------ conflitti e precedenze

    def _trova_conflitti(self) -> None:
        self.conflitti: list[Conflitto] = []
        collegate = {(c.da, c.a) for c in self.connessioni} | {(c.a, c.da) for c in self.connessioni}
        origine = {c.a: c.da for c in self.connessioni if self.corsie[c.a].in_nodo}
        sbocco = {c.da: c.a for c in self.connessioni if self.corsie[c.da].in_nodo}

        # 1) Incroci di traiettorie: almeno una delle due corsie è un raccordo di nodo.
        for a in self.corsie:
            for b in self.corsie[a.indice + 1:]:
                if not (a.in_nodo or b.in_nodo) or a.tratto == b.tratto or (a.indice, b.indice) in collegate:
                    continue
                if origine.get(a.indice, -1) == origine.get(b.indice, -2):
                    continue                      # stessa corsia di provenienza: divergono
                la, lb = lunghezze_cumulate(a.punti)[-1], lunghezze_cumulate(b.punti)[-1]
                trovata_int = False
                for da, db in intersezioni(a.punti, b.punti):
                    if la - da < 1.0 and lb - db < 1.0:
                        continue                  # si toccano alla fine: è una confluenza (punto 2)
                    self._aggiungi_conflitto(a, a.progressiva(da), b, b.progressiva(db), "incrocio")
                    trovata_int = True
                # Ingombro in curva (off-tracking dei veicoli lunghi fino a 12 m): se la corda
                # di un raccordo di nodo sfiora l'altro sotto 2,6 m, le due traiettorie interferiscono.
                if not trovata_int and a.in_nodo and b.in_nodo and sbocco.get(a.indice, -1) != sbocco.get(b.indice, -2):
                    sfior = self._sfioramento_curva(a, b)
                    if sfior is not None:
                        self._aggiungi_conflitto(a, sfior[0], b, sfior[1], "sfioramento")

        # 2) Confluenze: più connessioni che arrivano nello stesso punto di una corsia,
        #    oppure una connessione che arriva a metà di una corsia percorsa da altri.
        for corsia in self.corsie:
            arrivi = [c for c in self.connessioni if c.a == corsia.indice]
            for i, c1 in enumerate(arrivi):
                if c1.arrivo > corsia.s0 + 0.5:
                    self._aggiungi_conflitto(self.corsie[c1.da], c1.partenza, corsia, c1.arrivo, "confluenza")
                for c2 in arrivi[i + 1:]:
                    if abs(c1.arrivo - c2.arrivo) < 0.5:
                        self._aggiungi_conflitto(self.corsie[c1.da], c1.partenza,
                                                 self.corsie[c2.da], c2.partenza, "confluenza")

        self.conflitti_di: list[list[tuple]] = [[] for _ in self.corsie]
        for k, cf in enumerate(self.conflitti):
            self.conflitti_di[cf.corsia_a].append((cf.pos_a, cf.corsia_b, cf.pos_b, cf.vince == 2, k))
            self.conflitti_di[cf.corsia_b].append((cf.pos_b, cf.corsia_a, cf.pos_a, cf.vince == 1, k))

        # Una connessione è «controllata» se chi la imbocca deve dare precedenza a qualcuno.
        for conn in self.connessioni:
            cede = any(voce[3] for voce in self.conflitti_di[conn.a])
            conn.controllata = conn.regola in (STOP, DARE_PRECEDENZA) or (cede and self.corsie[conn.a].in_nodo)

    def _aggiungi_conflitto(self, a: Corsia, pos_a: float, b: Corsia, pos_b: float, tipo: str) -> None:
        self.conflitti.append(Conflitto(a.indice, pos_a, b.indice, pos_b, tipo, self._chi_vince(a, b)))

    @staticmethod
    def _sfioramento_curva(a: Corsia, b: Corsia, lung_rif: float = 12.0, soglia: float = 2.6):
        """Rileva se la corda di un veicolo lungo su un raccordo curvo sfiora l'altro raccordo."""
        sa = np.arange(a.s0, a.fine + 0.1, 1.0)
        sb = np.arange(b.s0, b.fine + 0.1, 1.0)
        pa_asse = np.array([a.punto(float(s))[0] for s in sa])
        pb_asse = np.array([b.punto(float(s))[0] for s in sb])
        pa_corda = np.array([0.5 * (a.punto(float(s))[0] + a.punto(max(a.s0, float(s) - lung_rif))[0]) for s in sa])
        pb_corda = np.array([0.5 * (b.punto(float(s))[0] + b.punto(max(b.s0, float(s) - lung_rif))[0]) for s in sb])
        d1 = np.hypot(pa_corda[:, None, 0] - pb_asse[None, :, 0], pa_corda[:, None, 1] - pb_asse[None, :, 1])
        d2 = np.hypot(pa_asse[:, None, 0] - pb_corda[None, :, 0], pa_asse[:, None, 1] - pb_corda[None, :, 1])
        m1, m2 = float(d1.min()), float(d2.min())
        if min(m1, m2) >= soglia:
            return None
        ia, ib = np.unravel_index(int(np.argmin(d1 if m1 <= m2 else d2)), d1.shape)
        return float(sa[ia]), float(sb[ib])

    def _chi_vince(self, a: Corsia, b: Corsia) -> int:
        """Applica le regole di precedenza a due corsie in conflitto."""
        if a.regola == SEMAFORO and b.regola == SEMAFORO and a.fase != b.fase:
            return 0                              # le separa il semaforo
        ra, rb = RANGO[a.regola], RANGO[b.regola]
        if ra != rb:
            return 1 if ra > rb else 2
        da, db = a.punto(a.s0)[1], b.punto(b.s0)[1]       # direzioni di provenienza
        vettoriale = da[0] * db[1] - da[1] * db[0]
        scalare = da[0] * db[0] + da[1] * db[1]
        if scalare < -0.7:                        # sensi opposti: chi svolta a sinistra cede
            sin_a, sin_b = self._svolta_a_sinistra(a), self._svolta_a_sinistra(b)
            return 2 if sin_a and not sin_b else 1 if sin_b and not sin_a else 0
        if vettoriale > 0.3:
            return 2                              # B arriva dalla destra di A
        if vettoriale < -0.3:
            return 1
        return 0

    @staticmethod
    def _svolta_a_sinistra(c: Corsia) -> bool:
        d0, d1 = c.punto(c.s0)[1], c.punto(c.fine)[1]
        return d0[0] * d1[1] - d0[1] * d1[0] > 0.3

    # ------------------------------------------------------------------ instradamento

    def _tabelle_instradamento(self) -> None:
        """Per classe di conducente (0 = solo percorsi regolari, 1 = anche quelli riservati
        agli scorretti), corsia e destinazione: dove si va e quanti cambi corsia mancano."""
        nc, nd = len(self.corsie), len(self.destinazioni)
        self.richieste = sorted({x.richiede for x in [*self.corsie, *self.connessioni] if x.richiede})
        self.s0 = np.array([c.s0 for c in self.corsie])
        self.giro = np.array([c.giro for c in self.corsie])
        self.scala_s = np.array([
            lunghezze_cumulate(c.punti)[-1] / max(c.fine_ext - c.s0, 1e-6)
            for c in self.corsie
        ])
        self.limite = np.array([c.limite for c in self.corsie])
        self.in_nodo = np.array([c.in_nodo for c in self.corsie])
        self.fine = np.array([[c.fine for c in self.corsie], [c.fine_ext for c in self.corsie]])
        self.fase_corsia = np.full(nc, -1, dtype=np.int64)
        for conn in self.connessioni:
            if conn.regola == SEMAFORO:
                self.fase_corsia[conn.da] = conn.fase
        self.predecessori: list[list[tuple]] = [[] for _ in self.corsie]
        for conn in self.connessioni:
            self.predecessori[conn.a].append((conn.da, conn.partenza, conn.arrivo))

        forma = (2, nc, nd)
        self.succ = np.full(forma, -1, dtype=np.int64)
        self.s_usc = np.zeros(forma)
        self.p_arr = np.zeros(forma)
        self.costo = np.full(forma, np.inf)
        self.s_lim = np.zeros(forma)
        self.dir_obbl = np.zeros(forma, dtype=np.int64)
        self.ctrl = np.zeros(forma, dtype=bool)
        self.regola_conn = np.zeros(forma, dtype=np.int64)

        for classe in (0, 1):
            fine = self.fine[classe]
            uscenti = [[] for _ in self.corsie]
            for conn in self.connessioni:
                if conn.richiede is None or classe == 1:
                    uscenti[conn.da].append(conn)
            costo, s_lim = self.costo[classe], self.s_lim[classe]
            for d, pozzo in enumerate(self.pozzi):
                for k in pozzo:
                    costo[k, d], s_lim[k, d] = 0.0, fine[k]
                    self.succ[classe, k, d], self.s_usc[classe, k, d] = USCITA_RETE, fine[k]
            for _ in range(nc + 5):
                cambiato = False
                for k in range(nc):
                    for d in range(nd):
                        if k in self.pozzi[d]:
                            continue
                        lungo = min(uscenti[k], key=lambda c: costo[c.a, d], default=None)
                        costo_lungo = costo[lungo.a, d] if lungo else np.inf
                        costo_lato, direzione, limite_lato = np.inf, 0, 0.0
                        for verso, vicina in ((1, self.sx[k]), (-1, self.dx[k])):
                            if vicina >= 0 and costo[vicina, d] + 1 < costo_lato:
                                costo_lato, direzione = costo[vicina, d] + 1, verso
                                limite_lato = min(s_lim[vicina, d], fine[k], fine[vicina])
                        nuovo = min(costo_lungo, costo_lato)
                        if nuovo == np.inf:
                            continue
                        if nuovo != costo[k, d]:
                            cambiato = True
                        costo[k, d] = nuovo
                        if costo_lungo <= costo_lato:
                            valori = (lungo.a, lungo.partenza, lungo.arrivo, lungo.partenza, 0,
                                      lungo.controllata, lungo.regola)
                        else:   # bisogna cambiare corsia entro limite_lato
                            circolare = self.giro[k] > 0
                            valori = (k if circolare else -1, np.inf if circolare else fine[k], 0.0,
                                      limite_lato, direzione, False, NESSUNA)
                        (self.succ[classe, k, d], self.s_usc[classe, k, d], self.p_arr[classe, k, d],
                         s_lim[k, d], self.dir_obbl[classe, k, d], self.ctrl[classe, k, d],
                         self.regola_conn[classe, k, d]) = valori
                if not cambiato:
                    break
        # Destinazione di ripiego per chi ha mancato la propria (es. uscita persa).
        self.ripiego = np.argmin(self.costo, axis=2)
        # Distanza (m) sulla corsia di arrivo oltre la quale l'asse si è scostato almeno 2,5 m
        # dalla corsia di partenza o dagli altri raccordi che partono dallo stesso punto.
        self.ingombro_conn = np.zeros((nc, nc), dtype=float)
        uscenti_da: dict[int, list[Connessione]] = {}
        for conn in self.connessioni:
            uscenti_da.setdefault(conn.da, []).append(conn)
        for conn in self.connessioni:
            c_da, c_a = self.corsie[conn.da], self.corsie[conn.a]
            lung_a = c_a.fine - conn.arrivo
            margine = 0.0
            if conn.partenza < c_da.fine - 0.5:
                # Biforcazione a metà corsia (es. rampa uscita, uscita rotonda).
                for d_test in np.arange(1.0, min(lung_a, 60.0) + 0.5, 1.0):
                    pa, _ = c_a.punto(conn.arrivo + float(d_test))
                    s_da = conn.partenza + float(d_test)
                    if c_da.giro > 0:
                        s_da %= c_da.giro
                    pd_, _ = c_da.punto(min(s_da, c_da.fine_ext))
                    if float(np.hypot(*(pa - pd_))) >= 2.5:
                        margine = float(d_test)
                        break
                else:
                    margine = min(lung_a, 40.0)
            sorelle = [alt for alt in uscenti_da[conn.da]
                       if alt.a != conn.a and abs(alt.partenza - conn.partenza) < 0.5]
            for alt in sorelle:
                c_alt = self.corsie[alt.a]
                lung_max = min(lung_a, c_alt.fine - alt.arrivo, 60.0)
                d_sorella = lung_max
                for d_test in np.arange(1.0, lung_max + 0.5, 1.0):
                    pa, _ = c_a.punto(conn.arrivo + float(d_test))
                    pb, _ = c_alt.punto(alt.arrivo + float(d_test))
                    if float(np.hypot(*(pa - pb))) >= 2.5:
                        d_sorella = float(d_test)
                        break
                margine = max(margine, d_sorella)
            self.ingombro_conn[conn.da, conn.a] = margine

        # Corsie di raccordo che entrano in (o escono da) un anello: lì vale il varco «da rotonda».
        self.raccordo_rotonda = np.zeros(nc, dtype=bool)
        for conn in self.connessioni:
            if self.giro[conn.a] > 0:
                self.raccordo_rotonda[conn.da] = True
            if self.giro[conn.da] > 0:
                self.raccordo_rotonda[conn.a] = True

    # ------------------------------------------------------------------ geometria per disegno

    def _tabelle_geometria(self) -> None:
        """Tabella s -> (x, y) per ogni corsia, interpolabile in blocco con NumPy."""
        n = len(self.corsie)
        self.tab_x = np.zeros((n, PUNTI_TABELLA))
        self.tab_y = np.zeros((n, PUNTI_TABELLA))
        for c in self.corsie:
            cum = lunghezze_cumulate(c.punti)
            campioni = np.linspace(0, cum[-1], PUNTI_TABELLA)
            self.tab_x[c.indice] = np.interp(campioni, cum, c.punti[:, 0])
            self.tab_y[c.indice] = np.interp(campioni, cum, c.punti[:, 1])
        self._passo_tab = (PUNTI_TABELLA - 1) / (self.fine[1] - self.s0)

    def xy(self, corsia: np.ndarray, s: np.ndarray):
        """Coordinate e angolo di marcia per vettori di (corsia, progressiva)."""
        u = np.clip((s - self.s0[corsia]) * self._passo_tab[corsia], 0, PUNTI_TABELLA - 1.001)
        i = u.astype(int)
        f = u - i
        x0, x1 = self.tab_x[corsia, i], self.tab_x[corsia, i + 1]
        y0, y1 = self.tab_y[corsia, i], self.tab_y[corsia, i + 1]
        return x0 + f * (x1 - x0), y0 + f * (y1 - y0), np.arctan2(y1 - y0, x1 - x0)

    # ------------------------------------------------------------------ semaforo

    def stato_semaforo(self, t: float) -> list[tuple[int, float]]:
        """Stato delle due fasi: (colore, secondi trascorsi dall'inizio del rosso).

        La fase 0 segue il ciclo verde/giallo/rosso; la fase 1 ha il verde
        durante il rosso della fase 0 (meno il proprio giallo)."""
        v, g, r = self.semaforo["verde"], self.semaforo["giallo"], self.semaforo["rosso"]
        ciclo = v + g + r
        x = t % ciclo
        fase0 = (VERDE, 0.0) if x < v else (GIALLO, 0.0) if x < v + g else (ROSSO, x - v - g)
        if x < v + g:
            fase1 = (ROSSO, x)
        elif x < ciclo - g:
            fase1 = (VERDE, 0.0)
        else:
            fase1 = (GIALLO, 0.0)
        return [fase0, fase1]

    # ------------------------------------------------------------------ esportazione

    def descrizione_grafica(self) -> dict:
        """Geometria essenziale per l'animazione nel browser."""
        linee_arresto = []
        for conn in self.connessioni:
            if conn.regola != NESSUNA:
                p, d = self.corsie[conn.da].punto(conn.partenza)
                linee_arresto.append({"x": round(float(p[0]), 2), "y": round(float(p[1]), 2),
                                      "dx": round(float(d[0]), 3), "dy": round(float(d[1]), 3),
                                      "regola": conn.regola, "fase": conn.fase})
        corsie = []
        for c in self.corsie:
            regolare = (c.fine - c.s0) / (c.fine_ext - c.s0)
            corsie.append({"punti": np.round(c.punti, 2).tolist(), "larghezza": c.larghezza,
                           "nodo": c.in_nodo, "riservata": c.richiede is not None and not c.in_nodo,
                           "quota_regolare": round(regolare, 4)})
        tutti = np.vstack([c.punti for c in self.corsie])
        return {"nome": self.nome, "corsie": corsie, "linee_arresto": linee_arresto,
                "limiti": [*tutti.min(axis=0).round(1).tolist(), *tutti.max(axis=0).round(1).tolist()],
                "vista": self.vista}
