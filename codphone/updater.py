"""Atualização do PhoneCóde pelo celular.

Confere a página de Releases do GitHub (repositório público), baixa o zip do computador,
confere o arquivo, instala por cima com o pip do próprio PhoneCóde e pede para reiniciar.
Se algo falhar antes da instalação terminar, a versão atual continua funcionando.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable

from . import __version__

DEFAULT_REPO = "Freddynic/phonecode"
RELEASE_TAG = "android-latest"
MAX_ZIP_BYTES = 60 * 1024 * 1024
USER_AGENT = f"PhoneCode/{__version__} (atualizador)"


class UpdateError(RuntimeError):
    pass


def _repo() -> str:
    repo = os.environ.get("PHONECODE_UPDATE_REPO", DEFAULT_REPO).strip()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise UpdateError("Repositório de atualização inválido.")
    return repo


def _get(url: str, *, timeout: float = 20, accept: str = "application/vnd.github+json") -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.read(MAX_ZIP_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise UpdateError(
                "Não encontrei a página de atualizações no GitHub. Se uma versão nova está sendo publicada agora, "
                "tente de novo em alguns minutos."
            ) from exc
        raise UpdateError(f"O GitHub respondeu com erro {exc.code}.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise UpdateError("Não consegui acessar o GitHub. Confira a internet do computador.") from exc


def fetch_latest() -> dict[str, Any]:
    """Dados do zip do computador na versão mais nova publicada."""
    repo = _repo()
    raw = _get(f"https://api.github.com/repos/{repo}/releases/tags/{RELEASE_TAG}")
    try:
        release = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateError("Resposta inesperada do GitHub.") from exc
    assets = sorted(release.get("assets") or [], key=lambda a: str(a.get("updated_at") or ""), reverse=True)
    for asset in assets:
        name = str(asset.get("name", ""))
        if re.fullmatch(r"phonecode_[0-9][0-9A-Za-z.\-]*\.zip", name):
            url = str(asset.get("browser_download_url", ""))
            if not url.startswith(f"https://github.com/{repo}/releases/download/"):
                raise UpdateError("Endereço de download inesperado; atualização cancelada.")
            title = str(release.get("name", ""))
            build = re.search(r"compila[cç][aã]o\s+(\d+)", title)
            digest = str(asset.get("digest") or "")
            return {
                "id": int(asset.get("id") or 0),
                "name": name,
                "version": name[len("phonecode_"):-len(".zip")],
                "build": int(build.group(1)) if build else None,
                "size": int(asset.get("size") or 0),
                "publishedAt": str(asset.get("updated_at") or release.get("published_at") or ""),
                "url": url,
                "sha256": digest[len("sha256:"):] if digest.startswith("sha256:") else None,
            }
    raise UpdateError("A página de atualizações ainda não tem o programa do computador.")


def _safe_extract(archive: zipfile.ZipFile, target: Path) -> Path:
    root = target.resolve()
    for member in archive.infolist():
        name = member.filename
        if name.startswith(("/", "\\")) or ".." in Path(name).parts:
            raise UpdateError("O arquivo baixado tem caminhos suspeitos; atualização cancelada.")
        destination = (root / name).resolve()
        if root not in destination.parents and destination != root:
            raise UpdateError("O arquivo baixado tem caminhos suspeitos; atualização cancelada.")
    archive.extractall(root)
    project = root / "phonecode_project"
    if not (project / "pyproject.toml").is_file() or not (project / "codphone" / "__init__.py").is_file():
        raise UpdateError("O arquivo baixado não parece ser o PhoneCóde; atualização cancelada.")
    return project


class Updater:
    """Guarda o estado da atualização (para o celular acompanhar) e faz o trabalho numa thread."""

    def __init__(
        self,
        state_file: Path,
        *,
        request_restart: Callable[[], None] | None = None,
        is_busy: Callable[[], bool] | None = None,
        fetch: Callable[[], dict[str, Any]] = fetch_latest,
        download: Callable[[str], bytes] | None = None,
        install: Callable[[Path], None] | None = None,
    ) -> None:
        self.state_file = state_file
        self.request_restart = request_restart
        self.is_busy = is_busy or (lambda: False)
        self._fetch = fetch
        self._download = download or (lambda url: _get(url, timeout=120, accept="application/octet-stream"))
        self._install = install or self._pip_install
        self._lock = threading.Lock()
        self._phase = "idle"  # idle | checking | downloading | installing | restarting | error | done
        self._message = ""
        self._latest: dict[str, Any] | None = None
        self.restart_requested = False

    # ---- estado ----

    def _installed(self) -> dict[str, Any]:
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _remember(self, latest: dict[str, Any]) -> None:
        payload = {"assetId": latest["id"], "build": latest.get("build"), "version": latest.get("version"), "installedAt": int(time.time())}
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(self.state_file)

    def status(self) -> dict[str, Any]:
        with self._lock:
            installed = self._installed()
            latest = self._latest
            available = None
            if latest is not None:
                available = latest["id"] != installed.get("assetId")
            return {
                "currentVersion": __version__,
                "installedBuild": installed.get("build"),
                "phase": self._phase,
                "message": self._message,
                "latest": None if latest is None else {
                    "version": latest["version"],
                    "build": latest["build"],
                    "publishedAt": latest["publishedAt"],
                    "sizeMb": round(latest["size"] / 1048576, 1) if latest["size"] else None,
                },
                "updateAvailable": available,
            }

    def _set(self, phase: str, message: str = "") -> None:
        with self._lock:
            self._phase = phase
            self._message = message

    # ---- ações ----

    def check(self) -> dict[str, Any]:
        self._set("checking", "Procurando atualização…")
        try:
            latest = self._fetch()
        except UpdateError as exc:
            self._set("error", str(exc))
            return self.status()
        with self._lock:
            self._latest = latest
        self._set("idle", "")
        return self.status()

    def start(self) -> None:
        with self._lock:
            if self._phase in {"checking", "downloading", "installing", "restarting"}:
                raise UpdateError("Já tem uma atualização em andamento.")
        if self.is_busy():
            raise UpdateError("Espere o Codex terminar a tarefa atual antes de atualizar.")
        self._set("downloading", "Baixando a versão nova…")
        threading.Thread(target=self._run, name="phonecode-update", daemon=True).start()

    def _run(self) -> None:
        try:
            latest = self._fetch()
            with self._lock:
                self._latest = latest
            data = self._download(latest["url"])
            if len(data) > MAX_ZIP_BYTES:
                raise UpdateError("O arquivo baixado é grande demais; atualização cancelada.")
            if latest.get("sha256") and hashlib.sha256(data).hexdigest() != latest["sha256"].lower():
                raise UpdateError("O arquivo baixado veio corrompido (a conferência falhou). Tente de novo.")
            self._set("installing", "Instalando… o PhoneCóde vai reiniciar sozinho.")
            with tempfile.TemporaryDirectory(prefix="phonecode-update-") as temp:
                zip_path = Path(temp) / latest["name"]
                zip_path.write_bytes(data)
                try:
                    with zipfile.ZipFile(zip_path) as archive:
                        if archive.testzip() is not None:
                            raise UpdateError("O arquivo baixado veio corrompido. Tente de novo.")
                        project = _safe_extract(archive, Path(temp) / "src")
                except zipfile.BadZipFile as exc:
                    raise UpdateError("O arquivo baixado não é um zip válido. Tente de novo.") from exc
                self._install(project)
            self._remember(latest)
            self.restart_requested = True
            self._set("restarting", "Atualizado. Reiniciando o PhoneCóde…")
            if self.request_restart is not None:
                # Dá tempo de o celular receber a resposta antes de reiniciar.
                threading.Timer(1.5, self.request_restart).start()
        except UpdateError as exc:
            self._set("error", f"{exc} O PhoneCóde continua na versão atual.")
        except Exception as exc:  # pragma: no cover - proteção final
            self._set("error", f"Falha inesperada na atualização ({type(exc).__name__}). O PhoneCóde continua na versão atual.")

    @staticmethod
    def _pip_install(project: Path) -> None:
        """Instala por cima com o pip do ambiente do PhoneCóde (o mesmo que o install.sh usa)."""
        command = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--quiet", "--upgrade", str(project)]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=600)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UpdateError("A instalação demorou demais ou não pôde começar.") from exc
        if result.returncode != 0:
            raise UpdateError("A instalação falhou (o pip não conseguiu instalar a versão nova).")


def restart_command(argv: list[str] | None = None) -> list[str]:
    """Comando para reiniciar o PhoneCóde com os mesmos argumentos, sem abrir o navegador de novo."""
    args = list(sys.argv[1:] if argv is None else argv)
    if "--no-open" not in args and "--headless" not in args:
        args.append("--no-open")
    return [sys.executable, "-m", "phonecode", *args]


def restart_now() -> None:  # pragma: no cover - troca o processo
    command = restart_command()
    sys.stdout.flush()
    sys.stderr.flush()
    os.execv(command[0], command)


__all__ = ["Updater", "UpdateError", "fetch_latest", "restart_command", "restart_now"]
