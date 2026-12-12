/* Web Worker Pyodide per eseguire simtraffico direttamente nel browser (GitHub Pages). */
'use strict';

const PYODIDE_INDEX = 'https://cdn.jsdelivr.net/pyodide/v0.27.5/full/';
importScripts(PYODIDE_INDEX + 'pyodide.js');

let pyodide = null;
let dispatchApi = null;
let dispatchFile = null;
let bridgeReady = null;
let extraPromise = null;

function inviaStato(messaggio, pronto = false) {
  self.postMessage({ tipo: 'stato_init', messaggio, pronto });
}

async function caricaExtra() {
  if (!extraPromise) {
    extraPromise = (async () => {
      inviaStato('Caricamento pandas e matplotlib…', false);
      await pyodide.loadPackage(['pandas', 'matplotlib']);
      dispatchApi = pyodide.globals.get('_dispatch_api');
  dispatchFile = pyodide.globals.get('_dispatch_file');
  inviaStato('Pronto (browser)', true);
    })();
  }
  return extraPromise;
}

async function inizializza() {
  inviaStato('Caricamento runtime Python (Pyodide)…', false);
  pyodide = await loadPyodide({ indexURL: PYODIDE_INDEX });

  inviaStato('Caricamento NumPy e PyYAML…', false);
  await pyodide.loadPackage(['numpy', 'pyyaml']);

  inviaStato('Caricamento motore simtraffico…', false);
  const [bundleResp, bridgeResp] = await Promise.all([
    fetch('./simtraffico_bundle.zip'),
    fetch('./pyodide_bridge.py'),
  ]);
  if (!bundleResp.ok) throw new Error(`Impossibile scaricare simtraffico_bundle.zip (HTTP ${bundleResp.status})`);
  if (!bridgeResp.ok) throw new Error(`Impossibile scaricare pyodide_bridge.py (HTTP ${bridgeResp.status})`);

  const bundleBuf = await bundleResp.arrayBuffer();
  pyodide.unpackArchive(bundleBuf, 'zip', { extractDir: '/home/pyodide' });
  const bridgeSrc = await bridgeResp.text();
  pyodide.FS.writeFile('/home/pyodide/pyodide_bridge.py', bridgeSrc);

  pyodide.globals.set('_js_carica_extra', caricaExtra);
  await pyodide.runPythonAsync(`
import sys, json
if '/home/pyodide' not in sys.path:
    sys.path.insert(0, '/home/pyodide')
from pyodide_bridge import BridgeWeb

_BRIDGE = BridgeWeb('/tmp/simtraffico_risultati', carica_extra=_js_carica_extra)

async def _dispatch_api(url, metodo, corpo_json):
    corpo = json.loads(corpo_json) if corpo_json else None
    ris = await _BRIDGE.richiesta_api(url, metodo, corpo)
    return json.dumps(ris, ensure_ascii=False)

async def _dispatch_file(url):
    ris = await _BRIDGE.richiesta_file(url)
    return json.dumps(ris, ensure_ascii=False)
`);
  dispatchApi = pyodide.globals.get('_dispatch_api');
  dispatchFile = pyodide.globals.get('_dispatch_file');
  inviaStato('Pronto (browser)', true);
}

function assicuraPronto() {
  if (!bridgeReady) {
    bridgeReady = inizializza().catch(err => {
      bridgeReady = null;
      inviaStato('Errore avvio Pyodide', false);
      throw err;
    });
  }
  return bridgeReady;
}

self.onmessage = async e => {
  const msg = e.data || {};
  const { id, tipo } = msg;
  try {
    await assicuraPronto();
    if (tipo === 'api') {
      const raw = await dispatchApi(msg.url, msg.metodo || 'GET', msg.corpo != null ? JSON.stringify(msg.corpo) : '');
      self.postMessage({ id, dati: JSON.parse(raw) });
    } else if (tipo === 'file') {
      const raw = await dispatchFile(msg.url);
      self.postMessage({ id, dati: JSON.parse(raw) });
    } else {
      throw new Error(`Tipo messaggio sconosciuto: ${tipo}`);
    }
  } catch (err) {
    const testo = (err && err.message) ? String(err.message) : String(err);
    self.postMessage({ id, errore: testo });
  }
};
