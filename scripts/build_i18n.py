"""Monta os arquivos de tradução usados pelo app e pela página a partir de i18n/.

i18n/app.<idioma>.json    textos do app Android
i18n/web.<idioma>.json    textos da página do chat (PhoneCodeLittle)
i18n/server.<idioma>.json mensagens que o PC manda para o celular

Saídas: android/app/src/main/resources/i18n/<idioma>.json (app + server)
        codphone/web/i18n/<idioma>.json (web + server)
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANGS = ("en", "es")


def load(name: str) -> dict:
    path = ROOT / "i18n" / name
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def outputs() -> dict[Path, str]:
    result = {}
    for lang in LANGS:
        server = load(f"server.{lang}.json")
        for target, part in ((ROOT / "android/app/src/main/resources/i18n", "app"), (ROOT / "codphone/web/i18n", "web")):
            merged = {**server, **load(f"{part}.{lang}.json")}
            result[target / f"{lang}.json"] = json.dumps(merged, ensure_ascii=False, indent=0, sort_keys=True) + "\n"
    return result


def main() -> None:
    for path, text in outputs().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print("gerado:", path.relative_to(ROOT))


if __name__ == "__main__":
    main()
