"""Comandos simples que o próprio PhoneCóde executa no computador, sem depender do Codex.

Hoje: abrir sites e links ("abre o YouTube", "coloca Globoplay", "pesquisa receita de bolo no YouTube",
"abre https://..."). Se a frase pedir mais alguma coisa, ela vai para o Codex como sempre.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import unicodedata
from dataclasses import dataclass
from urllib.parse import quote_plus

SITES: dict[str, tuple[str, str]] = {
    "youtube": ("o YouTube", "https://www.youtube.com"),
    "you tube": ("o YouTube", "https://www.youtube.com"),
    "globoplay": ("o Globoplay", "https://globoplay.globo.com"),
    "globo play": ("o Globoplay", "https://globoplay.globo.com"),
    "netflix": ("a Netflix", "https://www.netflix.com"),
    "google": ("o Google", "https://www.google.com"),
    "gmail": ("o Gmail", "https://mail.google.com"),
    "email": ("o Gmail", "https://mail.google.com"),
    "whatsapp": ("o WhatsApp Web", "https://web.whatsapp.com"),
    "whatsapp web": ("o WhatsApp Web", "https://web.whatsapp.com"),
    "zap": ("o WhatsApp Web", "https://web.whatsapp.com"),
    "instagram": ("o Instagram", "https://www.instagram.com"),
    "facebook": ("o Facebook", "https://www.facebook.com"),
    "spotify": ("o Spotify", "https://open.spotify.com"),
    "prime video": ("o Prime Video", "https://www.primevideo.com"),
    "amazon prime": ("o Prime Video", "https://www.primevideo.com"),
    "disney": ("o Disney+", "https://www.disneyplus.com"),
    "disney plus": ("o Disney+", "https://www.disneyplus.com"),
    "max": ("o Max", "https://play.max.com"),
    "hbo": ("o Max", "https://play.max.com"),
    "hbo max": ("o Max", "https://play.max.com"),
    "twitch": ("a Twitch", "https://www.twitch.tv"),
    "tiktok": ("o TikTok", "https://www.tiktok.com"),
    "chatgpt": ("o ChatGPT", "https://chatgpt.com"),
    "claude": ("o Claude", "https://claude.ai"),
    "mercado livre": ("o Mercado Livre", "https://www.mercadolivre.com.br"),
    "g1": ("o g1", "https://g1.globo.com"),
    "github": ("o GitHub", "https://github.com"),
    "maps": ("o Google Maps", "https://www.google.com/maps"),
    "google maps": ("o Google Maps", "https://www.google.com/maps"),
}

# Onde dá para pesquisar direto.
SEARCH: dict[str, tuple[str, str]] = {
    "youtube": ("no YouTube", "https://www.youtube.com/results?search_query={q}"),
    "you tube": ("no YouTube", "https://www.youtube.com/results?search_query={q}"),
    "google": ("no Google", "https://www.google.com/search?q={q}"),
    "globoplay": ("no Globoplay", "https://globoplay.globo.com/busca/?q={q}"),
    "globo play": ("no Globoplay", "https://globoplay.globo.com/busca/?q={q}"),
    "netflix": ("na Netflix", "https://www.netflix.com/search?q={q}"),
    "spotify": ("no Spotify", "https://open.spotify.com/search/{q}"),
    "mercado livre": ("no Mercado Livre", "https://lista.mercadolivre.com.br/{q}"),
    "maps": ("no Google Maps", "https://www.google.com/maps/search/{q}"),
    "google maps": ("no Google Maps", "https://www.google.com/maps/search/{q}"),
}

_OPEN = r"(?:abre|abra|abrir|acessa|acesse|acessar|entra|entre|entrar|coloca|coloque|colocar|bota|bote|botar|liga|ligue|ligar|vai|va|ir)"
_SEARCH = r"(?:pesquisa|pesquise|pesquisar|procura|procure|procurar|busca|busque|buscar|toca|toque|tocar|coloca|coloque|colocar|bota|bote|botar|abre|abra|abrir|mostra|mostre|mostrar)"
_ARTICLE = r"(?:(?:o|a|os|as|um|uma|no|na|em|pro|pra|para|para o|para a|o site d[oa]|site d[oa]|a pagina d[oa]|pagina d[oa])\s+)?"
_FILLER_START = r"^(?:(?:ei|oi|ola|por favor|pfv|pf|codex|phonecode|phone code|heyphone|hey phone|rei fone|ei fone|voce pode|pode|consegue|tem como|me|da pra|dá pra)\s+)*"
_FILLER_END = r"(?:\s+(?:no computador|no pc|no meu computador|no meu pc|na tela|pra mim|para mim|ai|agora|por favor|pfv|pf|ali|la))*$"
_URL = re.compile(r"^(?:https?://\S+|(?:www\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|com\.br|br|net|org|tv|io|app|ai|gov\.br|me)(?:/\S*)?)$")


@dataclass(frozen=True)
class OpenAction:
    url: str
    label: str


class QuickActionError(RuntimeError):
    pass


def _fold(text: str) -> str:
    """Tira acentos sem mudar o tamanho do texto (cada letra vira uma letra)."""
    return "".join(unicodedata.normalize("NFKD", ch)[0] if ch.strip() else ch for ch in text)


def _normalize(text: str) -> str:
    return _fold(re.sub(r"\s+", " ", text.strip().lower())).strip(".,;!?")


def _site(name: str) -> str | None:
    name = name.strip()
    return name if name in SITES else None


def match(message: str) -> OpenAction | None:
    """Reconhece "abrir site/link" e "pesquisar X no site". Qualquer outra coisa: None (vai para o Codex)."""
    if len(message) > 300 or "\n" in message.strip():
        return None
    raw = message.strip()
    lower = re.sub(r"\s+", " ", raw.lower().replace(",", " ")).strip()
    lower = re.sub(r"[!?.;:]+$", "", lower).strip()
    folded = _fold(lower)  # mesmo tamanho de "lower": as posições valem nos dois
    start = re.match(_FILLER_START, folded).end()
    tail = re.search(_FILLER_END, folded[start:])
    end = start + (tail.start() if tail else len(folded) - start)
    text, original = folded[start:end], lower[start:end]
    if not text.strip():
        return None

    def keep(m: re.Match, group: int) -> str:
        """O trecho como foi escrito (com acentos), para a pesquisa."""
        return original[m.start(group):m.end(group)]

    # 1) "abre <link>"
    m = re.fullmatch(_OPEN + r"\s+" + _ARTICLE + r"(?:link\s+|site\s+)?(\S+)", text)
    if m and _URL.match(m.group(1)):
        url = _original_url(raw, m.group(1))
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        return OpenAction(url, "o link")

    # 2) "abre o youtube e pesquisa X"
    m = re.fullmatch(_OPEN + r"\s+" + _ARTICLE + r"(.+?)\s+e\s+" + _SEARCH + r"\s+(?:por\s+)?(.+)", text)
    if m and m.group(1) in SEARCH:
        return _search(m.group(1), keep(m, 2))

    # 3) "pesquisa X no youtube" / "coloca X no youtube"
    m = re.fullmatch(_SEARCH + r"\s+(?:por\s+)?(.+?)\s+(?:no|na|em)\s+(.+)", text)
    if m and m.group(2) in SEARCH:
        return _search(m.group(2), keep(m, 1))

    # 4) "abre no youtube X"
    m = re.fullmatch(_SEARCH + r"\s+(?:no|na|em)\s+(\S+(?:\s+(?:play|tube|maps|livre|video|plus|max|web))?)\s+(.+)", text)
    if m and m.group(1) in SEARCH:
        return _search(m.group(1), keep(m, 2))

    # 5) "abre o youtube"
    m = re.fullmatch(_OPEN + r"\s+" + _ARTICLE + r"(.+)", text)
    if m:
        name = _site(m.group(1))
        if name:
            label, url = SITES[name]
            return OpenAction(url, label)
    return None


def _original_url(raw: str, normalized: str) -> str:
    """Devolve o link como foi digitado (maiúsculas e acentos importam em links)."""
    for token in raw.split():
        if _normalize(token) == normalized:
            return token.rstrip(".,;!?")
    return normalized


def _search(site: str, query: str) -> OpenAction | None:
    query = re.sub(r"^(?:o|a|os|as|um|uma)\s+", "", query.strip())
    if not query or len(query) > 200:
        return None
    where, template = SEARCH[site]
    return OpenAction(template.format(q=quote_plus(query)), f"a pesquisa “{query}” {where}")


def open_url(url: str) -> None:
    """Abre o link no navegador padrão do computador (xdg-open)."""
    if not url.startswith(("http://", "https://")):
        raise QuickActionError("Só abro links da web (http ou https).")
    opener = shutil.which("xdg-open")
    if opener is None:
        raise QuickActionError("Não encontrei o xdg-open neste computador para abrir o navegador.")
    if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        raise QuickActionError(
            "O PhoneCóde está rodando sem acesso à tela do computador, então não consigo abrir o navegador. "
            "Abra o PhoneCóde pela área de trabalho do computador."
        )
    try:
        # Não espera o navegador: se ele ainda não estava aberto, o xdg-open fica rodando junto com ele.
        # (Esperar e depois encerrar o xdg-open fechava o navegador recém-aberto.)
        proc = subprocess.Popen(
            [opener, url],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except OSError as exc:
        raise QuickActionError(f"Não consegui abrir o navegador: {exc}") from exc
    try:
        code = proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        # Ainda abrindo o navegador: deixa rodar e recolhe o processo quando terminar.
        threading.Thread(target=proc.wait, name="phonecode-xdg-open", daemon=True).start()
        return
    if code != 0:
        raise QuickActionError("O computador não conseguiu abrir o navegador (o xdg-open falhou).")
