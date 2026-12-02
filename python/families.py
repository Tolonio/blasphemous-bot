"""Agrupa as animações da chefe por GOLPE (família) e acompanha cada ocorrência.

    BS201_ATK01_boss_anticipation        -> família BS201_ATK01, fase anticipation
    BS201_ATK01_boss_attack              -> BS201_ATK01, attack
    BS201_ATK01_boss_recoveryMirror      -> BS201_ATK01, recovery, lado espelhado
    BS201_ATK02-01_combo_boss_recoveryToAnticipation -> BS201_ATK02-01, anticipation
    BS201_moveLeft_loop                  -> BS201_moveLeft, loop
    BS201_idle                           -> BS201_idle, loop

Uma ocorrência começa na primeira animação da família (normalmente a anticipation) e termina
quando a chefe sai da família. Se a mesma família recomeça (fase volta para trás, ex.:
recovery -> anticipation), é uma ocorrência nova. Todos os tempos são contados desde o início
da ocorrência.
"""
import re

_NAME = re.compile(r"^(?P<boss>[A-Za-z]+\d+)_(?P<fam>ATK\d+(?:-\d+)?|[A-Za-z]+)(?:_(?P<rest>.*))?$")
_RANK = {"anticipation": 0, "attack": 1, "loop": 1, "recovery": 2}


def parse(clip):
    """clip -> (família, fase, espelhado). Fase: anticipation | attack | recovery | loop."""
    if not clip:
        return None, None, False
    m = _NAME.match(clip)
    if not m:
        return clip, "loop", False
    fam = f"{m['boss']}_{m['fam']}"
    rest = (m["rest"] or "").lower()
    mirror = "mirror" in rest
    if "recoveryto" in rest or "anticipation" in rest:
        phase = "anticipation"
    elif "attack" in rest:
        phase = "attack"
    elif "recovery" in rest:
        phase = "recovery"
    else:
        phase = "loop"
    return fam, phase, mirror


def is_attack(fam):
    return bool(fam) and "_ATK" in fam


def is_idle(fam):
    return bool(fam) and fam.endswith("_idle")


def is_intro(fam):
    return bool(fam) and fam.endswith("_intro")


def punish_window(fam, phase):
    """Fases em que a chefe está vulnerável: recovery dos golpes e idle."""
    return (is_attack(fam) and phase == "recovery") or is_idle(fam)


class Tracker:
    """Acompanha a família atual. update() devolve (ocorrência_terminada, ocorrência_nova)."""

    def __init__(self):
        self.fam = None
        self.phase = None
        self.mirror = False
        self.t0 = 0.0
        self.rank = -1
        self.seq = 0            # número da ocorrência (muda a cada nova)

    def since(self, t):
        return t - self.t0

    def update(self, clip, t):
        fam, phase, mirror = parse(clip)
        rank = _RANK.get(phase, 1)
        restarted = fam is not None and fam == self.fam and rank < self.rank and phase == "anticipation"
        if fam != self.fam or restarted:
            ended = self.fam is not None
            self.fam, self.t0, self.mirror = fam, t, mirror
            self.phase, self.rank = phase, rank
            self.seq += 1
            return ended, fam is not None
        self.phase, self.rank = phase, max(self.rank, rank) if phase != "anticipation" else rank
        self.mirror = self.mirror or mirror
        return False, False
