"""Mouse e teclado do computador controlados pelo celular (touchpad do app).

Usa a extensão XTest do X11 (python-xlib): funciona no Linux Mint padrão (sessão X11).
Fica desligado até o usuário ligar em Ajustes; só celulares pareados podem usar.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

MAX_EVENTS = 200
MAX_TEXT = 500
MAX_STEP = 2000

KEYS = {
    "Enter": "Return", "Backspace": "BackSpace", "Esc": "Escape", "Tab": "Tab", "Space": "space",
    "Delete": "Delete", "Home": "Home", "End": "End", "PageUp": "Prior", "PageDown": "Next",
    "Left": "Left", "Right": "Right", "Up": "Up", "Down": "Down",
    "F5": "F5", "F11": "F11",
    "PlayPause": "XF86_AudioPlay", "VolumeUp": "XF86_AudioRaiseVolume", "VolumeDown": "XF86_AudioLowerVolume",
    "Mute": "XF86_AudioMute", "Next": "XF86_AudioNext", "Previous": "XF86_AudioPrev",
}
MODIFIERS = {"ctrl": "Control_L", "alt": "Alt_L", "shift": "Shift_L", "super": "Super_L"}
BUTTONS = {"left": 1, "middle": 2, "right": 3}


class RemoteInputError(RuntimeError):
    pass


class XBackend:
    """Fala com o servidor X pela extensão XTest."""

    def __init__(self) -> None:
        try:
            from Xlib import X, XK, display  # type: ignore
            from Xlib.ext import xtest  # type: ignore
        except ImportError as exc:  # pragma: no cover - depende da instalação
            raise RemoteInputError("Falta o componente python-xlib. Atualize o PhoneCóde para instalar.") from exc
        if not os.environ.get("DISPLAY"):
            raise RemoteInputError("O PhoneCóde está rodando sem acesso à tela do computador.")
        self.X, self.XK, self.xtest = X, XK, xtest
        XK.load_keysym_group("xf86")
        try:
            self.d = display.Display()
        except Exception as exc:
            raise RemoteInputError(f"Não consegui acessar a tela do computador ({type(exc).__name__}).") from exc
        if not self.d.has_extension("XTEST"):
            raise RemoteInputError("A tela do computador não aceita controle remoto (falta a extensão XTEST).")
        self._spares: list[int] = []
        self._next_spare = 0

    def move(self, dx: int, dy: int) -> None:
        self.xtest.fake_input(self.d, self.X.MotionNotify, detail=True, x=dx, y=dy)

    def button(self, number: int, down: bool) -> None:
        self.xtest.fake_input(self.d, self.X.ButtonPress if down else self.X.ButtonRelease, number)

    def _keycode(self, keysym: int) -> tuple[int, bool]:
        """Keycode da tecla e se precisa de Shift; empresta uma tecla livre se o caractere não existir no teclado."""
        code = self.d.keysym_to_keycode(keysym)
        if code:
            shift = self.d.keycode_to_keysym(code, 0) != keysym and self.d.keycode_to_keysym(code, 1) == keysym
            return code, shift
        spares = self._spare_keycodes()
        # Usa as teclas livres em rodízio: assim o programa que recebe a tecla já leu o caractere
        # antes de a mesma tecla receber outro (senão ç e ã poderiam sair trocados).
        spare = spares[self._next_spare % len(spares)]
        if self._next_spare >= len(spares):
            time.sleep(0.05)
        self._next_spare += 1
        self.d.change_keyboard_mapping(spare, [(keysym, keysym)])
        self.d.sync()
        return spare, False

    def _spare_keycodes(self) -> list[int]:
        if self._spares:
            return self._spares
        first = self.d.display.info.min_keycode
        count = self.d.display.info.max_keycode - first + 1
        mapping = self.d.get_keyboard_mapping(first, count)
        self._spares = [first + offset for offset in range(count - 1, -1, -1) if not any(mapping[offset])][:16]
        if not self._spares:
            raise RemoteInputError("Não achei uma tecla livre para digitar esse caractere.")
        return self._spares

    def tap_keysym(self, keysym: int, modifiers: list[int] | None = None) -> None:
        code, shift = self._keycode(keysym)
        held = list(modifiers or [])
        if shift:
            held.append(self.d.keysym_to_keycode(self.XK.string_to_keysym("Shift_L")))
        for mod in held:
            self.xtest.fake_input(self.d, self.X.KeyPress, mod)
        self.xtest.fake_input(self.d, self.X.KeyPress, code)
        self.xtest.fake_input(self.d, self.X.KeyRelease, code)
        for mod in reversed(held):
            self.xtest.fake_input(self.d, self.X.KeyRelease, mod)
        if code in self._spares:
            self.d.sync()

    def key(self, name: str, modifiers: list[str]) -> None:
        keysym = self.XK.string_to_keysym(KEYS.get(name, name))
        if not keysym:
            raise RemoteInputError(f"Tecla desconhecida: {name}")
        mods = [self.d.keysym_to_keycode(self.XK.string_to_keysym(MODIFIERS[m])) for m in modifiers]
        self.tap_keysym(keysym, mods)

    def text(self, value: str) -> None:
        for char in value:
            if char == "\n":
                self.tap_keysym(self.XK.string_to_keysym("Return"))
                continue
            point = ord(char)
            keysym = point if 0x20 <= point <= 0x7E or 0xA0 <= point <= 0xFF else 0x01000000 + point
            self.tap_keysym(keysym)

    def flush(self) -> None:
        self.d.sync()


class RemoteInput:
    def __init__(self, state_file: Path, backend_factory=XBackend) -> None:
        self.state_file = state_file
        self._backend_factory = backend_factory
        self._backend: Any = None
        self._lock = threading.Lock()

    # ---- ligar/desligar ----

    def enabled(self) -> bool:
        try:
            return bool(json.loads(self.state_file.read_text(encoding="utf-8")).get("enabled"))
        except (OSError, ValueError, AttributeError):
            return False

    def set_enabled(self, value: bool) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"enabled": bool(value)}), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.state_file)
        if not value:
            with self._lock:
                self._backend = None

    def status(self) -> dict[str, Any]:
        message = None
        available = True
        if os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
            available = False
            message = "O computador está usando uma sessão Wayland; o controle do mouse só funciona em sessões X11 (o padrão do Linux Mint)."
        elif not os.environ.get("DISPLAY"):
            available = False
            message = "O PhoneCóde está rodando sem acesso à tela do computador."
        return {"enabled": self.enabled(), "available": available, "message": message}

    # ---- eventos ----

    def handle(self, events: Any) -> None:
        if not self.enabled():
            raise RemoteInputError("O controle do mouse está desligado. Ligue em Ajustes.")
        if not isinstance(events, list) or len(events) > MAX_EVENTS:
            raise RemoteInputError("Eventos inválidos.")
        with self._lock:
            if self._backend is None:
                self._backend = self._backend_factory()
            backend = self._backend
            try:
                for event in events:
                    self._apply(backend, event)
                backend.flush()
            except RemoteInputError:
                raise
            except Exception as exc:
                self._backend = None  # reconecta na próxima
                raise RemoteInputError(f"Falha ao controlar o computador ({type(exc).__name__}).") from exc

    @staticmethod
    def _int(value: Any) -> int:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise RemoteInputError("Movimento inválido.")
        return max(-MAX_STEP, min(MAX_STEP, int(round(value))))

    def _apply(self, backend: Any, event: Any) -> None:
        if not isinstance(event, dict):
            raise RemoteInputError("Evento inválido.")
        kind = event.get("t")
        if kind == "move":
            dx, dy = self._int(event.get("dx", 0)), self._int(event.get("dy", 0))
            if dx or dy:
                backend.move(dx, dy)
        elif kind == "click":
            number = BUTTONS.get(event.get("b", "left"))
            if number is None:
                raise RemoteInputError("Botão inválido.")
            backend.button(number, True)
            backend.button(number, False)
        elif kind == "button":
            number = BUTTONS.get(event.get("b", "left"))
            if number is None or not isinstance(event.get("down"), bool):
                raise RemoteInputError("Botão inválido.")
            backend.button(number, event["down"])
        elif kind == "scroll":
            steps = self._int(event.get("dy", 0))
            for _ in range(min(abs(steps), 30)):
                backend.button(4 if steps < 0 else 5, True)
                backend.button(4 if steps < 0 else 5, False)
        elif kind == "key":
            name = event.get("k")
            mods = event.get("mods") or []
            if (not isinstance(name, str) or not name or len(name) > 40
                    or not isinstance(mods, list) or any(m not in MODIFIERS for m in mods)):
                raise RemoteInputError("Tecla inválida.")
            if name not in KEYS and not (len(name) == 1 and name.isprintable()):
                raise RemoteInputError(f"Tecla não permitida: {name}")
            backend.key(name, mods)
        elif kind == "text":
            value = event.get("s")
            if not isinstance(value, str) or len(value) > MAX_TEXT:
                raise RemoteInputError("Texto inválido.")
            backend.text(value)
        else:
            raise RemoteInputError("Evento desconhecido.")
