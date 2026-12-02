"""Cliente do plugin BlasBot (só biblioteca padrão do Python).

Uso básico:
    from blasbot import BlasBot
    with BlasBot() as bot:
        for state in bot.states():
            ...
            bot.input(hold=["Attack"], h=1)
"""
import json
import socket
import time

HOST, PORT = "127.0.0.1", 7777


class BlasBot:
    def __init__(self, host=HOST, port=PORT, timeout=30.0):
        self.host, self.port, self.timeout = host, port, timeout
        self.sock = None
        self._buf = b""
        self.hello = None

    # ---------------------------------------------------------------- conexão
    def connect(self):
        t0 = time.time()
        while True:
            try:
                self.sock = socket.create_connection((self.host, self.port), timeout=2)
                break
            except OSError:
                if time.time() - t0 > self.timeout:
                    raise ConnectionError(
                        "Não conectei no jogo. Ele está aberto com o mod BlasBot carregado?")
                time.sleep(0.5)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock.settimeout(None)
        return self

    def close(self):
        if self.sock:
            try:
                self.send(cmd="release")
                self.send(cmd="enable", v=False)
                self.send(cmd="timescale", v=1)
            except OSError:
                pass
            self.sock.close()
            self.sock = None

    def __enter__(self):
        return self.connect()

    def __exit__(self, *exc):
        self.close()

    # ---------------------------------------------------------------- recepção
    def _lines(self):
        while True:
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                if line.strip():
                    yield json.loads(line)
            chunk = self.sock.recv(1 << 16)
            if not chunk:
                raise ConnectionError("O jogo fechou a conexão")
            self._buf += chunk

    def states(self, latest_only=True):
        """Gera estados do jogo. Com latest_only=True, descarta estados
        acumulados e entrega sempre o mais recente (bom para controle)."""
        gen = self._lines()
        for msg in gen:
            if msg.get("type") == "hello":
                self.hello = msg
                continue
            if latest_only:
                # Se já tem mais linhas completas no buffer, pula para a última
                while self._buf.count(b"\n") > 0:
                    nxt = next(gen)
                    if nxt.get("type") == "state":
                        msg = nxt
            yield msg

    # ---------------------------------------------------------------- comandos
    def send(self, **cmd):
        self.sock.sendall((json.dumps(cmd) + "\n").encode())

    def enable(self, on=True):
        self.send(cmd="enable", v=bool(on))

    def input(self, hold=(), h=0.0, v=0.0, force=False):
        """Segura exatamente estes botões (os outros são soltos) e define o analógico.
        Só envia se mudou (a não ser com force=True)."""
        key = (tuple(sorted(hold)), round(float(h), 3), round(float(v), 3))
        if not force and key == getattr(self, "_last_input", None):
            return
        self._last_input = key
        self.send(cmd="input", hold=list(hold), h=float(h), v=float(v))

    def tap(self, button, frames=2):
        """Aperta e solta um botão depois de N frames (preciso, sem depender da rede)."""
        self.send(cmd="tap", button=button, frames=int(frames))

    def release(self):
        self._last_input = None
        self.send(cmd="release")

    def timescale(self, v):
        self.send(cmd="timescale", v=float(v))

    def god(self, on=True):
        self.send(cmd="god", v=bool(on))

    def heal(self, player=True, boss=True):
        self.send(cmd="heal", player=player, boss=boss)


# Botões aceitos: Attack, Dash, Jump, Flask, Prayer, WeaponArt, Interact,
#                 NextWeapon, PrevWeapon, Weapon1, Weapon2, Weapon3


# Animações da chefe que não são ataques (ficam em animators secundários ou ocultos)
IGNORED_CLIPS = {"", "Empty Anim", "Common Hidden Anim"}


def main_anim(boss):
    """Animação principal da chefe, ignorando clips vazios/ocultos."""
    for a in (boss or {}).get("anims") or []:
        if a and a.get("clip") not in IGNORED_CLIPS and a.get("clip") is not None:
            return a
    return None
