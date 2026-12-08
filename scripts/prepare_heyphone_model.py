"""Prepara o modelo de voz do HeyPhone para entrar no APK do PhoneCode.

Uso: python3 scripts/prepare_heyphone_model.py <pasta do modelo>

- Confere quais formas de "HeyPhone" o modelo conhece (palavras no vocabulário).
- Grava heyphone.txt (as formas aceitas) e uuid (o Vosk usa para saber se precisa copiar o modelo de novo).
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

CANDIDATES = ["ei fone", "rei fone", "hei fone", "hey phone", "ei phone", "rei phone"]


def vocabulary(model: Path) -> set[str] | None:
    for name in ("graph/words.txt", "words.txt"):
        path = model / name
        if path.exists():
            return {line.split()[0] for line in path.read_text(encoding="utf-8", errors="ignore").splitlines() if line.strip()}
    return None


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    model = Path(sys.argv[1])
    if not (model / "am").exists() and not (model / "final.mdl").exists():
        print(f"Modelo não encontrado em {model}")
        return 1
    words = vocabulary(model)
    if words is None:
        accepted = CANDIDATES[:4] + ["fone"]
        print("Aviso: o modelo não traz a lista de palavras; usando as formas padrão.")
    else:
        accepted = [phrase for phrase in CANDIDATES if all(word in words for word in phrase.split())]
        for phrase in CANDIDATES:
            missing = [word for word in phrase.split() if word not in words]
            print(f"  {phrase!r}: {'ok' if not missing else 'faltam ' + ', '.join(missing)}")
    if not accepted:
        print("Nenhuma forma de 'HeyPhone' está no vocabulário do modelo.")
        return 1
    (model / "heyphone.txt").write_text("\n".join(accepted) + "\n", encoding="utf-8")
    (model / "uuid").write_text(str(uuid.uuid4()), encoding="utf-8")
    print("Formas aceitas:", ", ".join(accepted))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
