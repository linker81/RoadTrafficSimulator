import pytest

from simtraffico import config
from simtraffico.engine import Simulazione


@pytest.fixture
def simula():
    """Esegue una simulazione breve e restituisce (simulazione, risultati)."""
    def _simula(scenario, durata=600, riscaldamento=120, traccia=False, **sovrascritture):
        extra = config.fondi({"simulazione": {"durata": durata, "riscaldamento": riscaldamento}}, sovrascritture)
        sim = Simulazione(config.carica(scenario, extra), traccia=traccia)
        return sim, sim.esegui()
    return _simula


SOLO_AUTO = {"auto": 1, "moto": 0, "furgone": 0, "camion": 0, "autobus": 0}
