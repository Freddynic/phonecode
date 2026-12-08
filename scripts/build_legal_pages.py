#!/usr/bin/env python3
"""Gera as páginas legais do app (codphone/web/{terms,privacy,license}.html) a partir de docs/legal/*.md.

Assim o texto que o usuário lê no app é sempre o mesmo dos documentos do repositório.
Uso: python3 scripts/build_legal_pages.py          (gera)
     python3 scripts/build_legal_pages.py --check  (só confere se estão atualizadas)
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "codphone" / "web"
LEGAL = ROOT / "docs" / "legal"

STYLE = (
    '<style>:root{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;color-scheme:dark;background:#10131b;color:#edf0f7}'
    "*{box-sizing:border-box}body{margin:0;min-height:100vh;padding:24px;background:radial-gradient(ellipse at top,#20283a 0,#10131b 60%)}"
    "main{width:min(820px,100%);margin:0 auto;background:#1b2230;border:1px solid #354157;border-radius:18px;padding:26px;line-height:1.6}"
    "h1{margin-top:0;font-size:1.45rem}h2{font-size:1.05rem;margin-top:24px}p,li{color:#c3cde0;overflow-wrap:anywhere}a{color:#a9c0ff;overflow-wrap:anywhere}"
    "code{font-size:.9em}nav{display:flex;flex-wrap:wrap;gap:14px;margin-bottom:18px;font-size:.9rem}"
    "pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#141a26;border:1px solid #354157;border-radius:10px;padding:14px;font-size:.8rem;color:#c3cde0}"
    "footer{margin-top:26px;padding-top:14px;border-top:1px solid #354157;font-size:.82rem;color:#9eabc2}"
    "@media(max-width:560px){body{padding:10px}main{padding:18px}}</style>"
)

PAGES = {
    "terms.html": ("Termos de Uso — PhoneCóde", "TERMS_OF_USE.md"),
    "privacy.html": ("Política de Privacidade — PhoneCóde", "PRIVACY_POLICY.md"),
    "license.html": ("Licença do projeto — PhoneCóde", "LICENCA.md"),
}
NAV = [("/", "Voltar ao aplicativo"), ("/terms", "Termos de uso"), ("/privacy", "Privacidade"), ("/license", "Licença")]


def inline(text: str) -> str:
    out = html.escape(text, quote=False)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<![*\w])\*([^*]+)\*(?!\w)", r"<em>\1</em>", out)

    def link(match: re.Match[str]) -> str:
        label, target = match.group(1), match.group(2)
        if target.endswith("LICENSE"):
            target = "#texto-oficial"
        elif target.endswith(".md"):
            target = "/license"
        return f'<a href="{target}">{label}</a>'

    out = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link, out)
    out = re.sub(r"&lt;(https?://[^&\s]+)&gt;", r'<a href="\1" rel="noopener">\1</a>', out)
    return out


def markdown_to_html(markdown: str) -> str:
    blocks: list[str] = []
    paragraph: list[str] = []
    items: list[str] = []

    def flush() -> None:
        if paragraph:
            blocks.append("<p>" + inline(" ".join(paragraph)) + "</p>")
            paragraph.clear()
        if items:
            blocks.append("<ul>" + "".join(f"<li>{inline(item)}</li>" for item in items) + "</ul>")
            items.clear()

    for raw in markdown.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush()
        elif line.startswith("# "):
            flush()
            blocks.append(f"<h1>{inline(line[2:])}</h1>")
        elif line.startswith("## "):
            flush()
            blocks.append(f"<h2>{inline(line[3:])}</h2>")
        elif line.startswith("- "):
            if paragraph:
                flush()
            items.append(line[2:].strip())
        elif items and raw.startswith("  "):
            items[-1] += " " + line.strip()
        else:
            if items:
                flush()
            paragraph.append(line.strip())
    flush()
    return "\n".join(blocks)


def render(filename: str) -> str:
    title, source = PAGES[filename]
    body = markdown_to_html((LEGAL / source).read_text(encoding="utf-8"))
    if filename == "license.html":
        official = (ROOT / "LICENSE").read_text(encoding="utf-8")
        body += '\n<h2 id="texto-oficial">Texto oficial (em inglês)</h2>\n<pre>' + html.escape(official, quote=False) + "</pre>"
    nav = "".join(f'<a href="{href}">{label}</a>' for href, label in NAV if href != "/" + filename[:-5])
    return (
        '<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="dark light">'
        f"<title>{html.escape(title)}</title>\n{STYLE}</head><body><main><nav>{nav}</nav>\n{body}\n"
        "<footer>PhoneCóde · v{{APP_VERSION}} · Projeto independente, não afiliado à OpenAI.</footer></main></body></html>\n"
    )


def main() -> int:
    check = "--check" in sys.argv[1:]
    stale = []
    for filename in PAGES:
        content = render(filename)
        target = WEB / filename
        if check:
            if not target.is_file() or target.read_text(encoding="utf-8") != content:
                stale.append(filename)
        else:
            target.write_text(content, encoding="utf-8")
    if stale:
        print("Páginas legais desatualizadas: " + ", ".join(stale) + ". Rode: python3 scripts/build_legal_pages.py")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
