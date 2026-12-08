"""Persistent, validated server settings exposed to authorized mobile admins."""
from __future__ import annotations

import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any


class AdminConfigError(ValueError):
    """Raised when a server setting is invalid or cannot be stored safely."""


class AdminConfigStore:
    """Store only non-secret PhoneCóde configuration in a private JSON file.

    Credentials for optional integrations remain in their dedicated stores.
    Workspace changes are saved for the next manual server start; they never
    mutate a running Codex process or change its current sandbox.
    """

    VERSION = 1

    def __init__(self, path: Path, base_dir: Path):
        self.path = Path(path)
        self.base_dir = Path(base_dir).resolve()

    def _validate_directory(self, value: str | Path) -> Path:
        raw = str(value).strip()
        if not raw or len(raw) > 4096:
            raise AdminConfigError("Informe uma pasta válida.")
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            raise AdminConfigError("Escolha uma pasta com caminho absoluto.")
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            raise AdminConfigError("Essa pasta não existe ou não pode ser acessada.") from exc
        if not resolved.is_dir():
            raise AdminConfigError("O local escolhido não é uma pasta.")
        # Hidden directories commonly hold credentials and application state:
        # ~/.ssh, ~/.gnupg, ~/.codex, ~/.config, ~/.aws, ~/.kube, etc. A project
        # root itself must not be one of these locations or be nested beneath
        # a hidden path, whether selected from the phone or the CLI.
        if any(part.startswith(".") for part in resolved.parts if part not in {".", ".."}):
            raise AdminConfigError(
                "Pastas ocultas não podem ser usadas como workspace. Escolha uma pasta de projeto visível."
            )
        home = Path.home().resolve()
        default_workspace = (self.base_dir / "workspace").resolve()
        forbidden = {Path("/").resolve(), home, self.base_dir}
        for _label, browse_root in allowed_directory_roots():
            forbidden.add(browse_root.resolve())
        inside_private_data = resolved == self.base_dir or self.base_dir in resolved.parents
        is_default_workspace = resolved == default_workspace and not candidate.is_symlink()
        under_allowed_root = any(
            resolved == browse_root.resolve() or browse_root.resolve() in resolved.parents
            for _label, browse_root in allowed_directory_roots()
        )
        if resolved in forbidden or (inside_private_data and not is_default_workspace) or (not under_allowed_root and not is_default_workspace):
            raise AdminConfigError(
                "Por segurança, escolha uma pasta de projeto dentro da pasta pessoal ou de um disco montado. Não escolha uma raiz, a pasta pessoal inteira nem dados internos do PhoneCóde."
            )
        if not os.access(resolved, os.R_OK | os.W_OK | os.X_OK):
            raise AdminConfigError("O usuário que executa o PhoneCóde não tem permissão de leitura e escrita nessa pasta.")
        return resolved

    def load(self) -> dict[str, Any]:
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return {}
        except OSError as exc:
            raise AdminConfigError("Não foi possível acessar a configuração do servidor.") from exc
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
            raise AdminConfigError("O arquivo de configuração do servidor não é seguro.")
        if info.st_mode & 0o077:
            raise AdminConfigError("As permissões da configuração do servidor devem ser 0600.")
        if hasattr(os, "getuid") and info.st_uid != os.getuid():
            raise AdminConfigError("A configuração do servidor pertence a outro usuário.")
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise AdminConfigError("O arquivo de configuração do servidor está inválido.") from exc
        if not isinstance(raw, dict) or raw.get("version") != self.VERSION:
            raise AdminConfigError("A versão do arquivo de configuração do servidor não é compatível.")
        workspace = raw.get("workspace")
        if workspace is not None:
            if not isinstance(workspace, str):
                raise AdminConfigError("A pasta de trabalho salva é inválida.")
            resolved = self._validate_directory(workspace)
            return {"workspace": str(resolved)}
        return {}

    def workspace(self) -> Path | None:
        value = self.load().get("workspace")
        return Path(value) if value else None

    def save_workspace(self, value: str | Path) -> Path:
        workspace = self._validate_directory(value)
        current = self.load()
        current["workspace"] = str(workspace)
        self._save(current)
        return workspace

    def clear_workspace(self) -> None:
        self._save({})

    def _save(self, values: dict[str, Any]) -> None:
        directory = self.path.parent
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        directory_info = directory.lstat()
        if stat.S_ISLNK(directory_info.st_mode) or not stat.S_ISDIR(directory_info.st_mode):
            raise AdminConfigError("A pasta de configuração do servidor não é segura.")
        directory.chmod(0o700)
        try:
            current_info = self.path.lstat()
        except FileNotFoundError:
            current_info = None
        if current_info is not None and (
            stat.S_ISLNK(current_info.st_mode) or not stat.S_ISREG(current_info.st_mode)
        ):
            raise AdminConfigError("O arquivo de configuração do servidor não é um arquivo regular seguro.")

        payload = json.dumps(
            {"version": self.VERSION, **values}, ensure_ascii=False, separators=(",", ":")
        ) + "\n"
        fd, temporary_name = tempfile.mkstemp(prefix=".server-config-", dir=directory)
        temporary = Path(temporary_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
            self.path.chmod(0o600)
            try:
                directory_fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
        except Exception:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
            raise


def allowed_directory_roots() -> list[tuple[str, Path]]:
    """Return safe roots for the phone folder picker (home and mounted disks)."""
    candidates: list[tuple[str, Path]] = [("Pasta pessoal", Path.home())]
    username = Path.home().name
    candidates.extend([
        ("Discos em /mnt", Path("/mnt")),
        ("Discos em /media", Path("/media")),
        ("Discos removíveis", Path("/run/media") / username),
    ])
    roots: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for label, candidate in candidates:
        try:
            resolved = candidate.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not resolved.is_dir() or not os.access(resolved, os.R_OK | os.X_OK):
            continue
        key = str(resolved)
        if key not in seen:
            roots.append((label, resolved))
            seen.add(key)
    return roots


def list_child_directories(
    path: str | Path, *, excluded_paths: tuple[Path, ...] | list[Path] = ()
) -> dict[str, Any]:
    """List visible child folders beneath approved roots; never list files.

    `excluded_paths` are private application-data roots that must not be browsed
    or exposed as selectable workspace locations.
    """
    candidate = Path(str(path)).expanduser()
    try:
        current = candidate.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise AdminConfigError("Não foi possível abrir essa pasta.") from exc
    roots = allowed_directory_roots()
    if any(part.startswith(".") for part in current.parts if part not in {".", ".."}):
        raise AdminConfigError("Pastas ocultas e áreas privadas não podem ser abertas pelo seletor de workspace.")
    blocked = tuple(Path(item).resolve() for item in excluded_paths)
    if any(current == item or item in current.parents for item in blocked):
        raise AdminConfigError("Essa pasta contém dados internos do PhoneCóde e não pode ser usada como pasta de projeto.")
    containing = [(label, root) for label, root in roots if current == root or root in current.parents]
    if not containing:
        raise AdminConfigError("Por segurança, só é possível navegar pela pasta pessoal e pelos discos montados.")
    if not current.is_dir() or not os.access(current, os.R_OK | os.X_OK):
        raise AdminConfigError("Não há permissão para abrir essa pasta.")

    directories: list[dict[str, str]] = []
    try:
        entries = sorted(current.iterdir(), key=lambda item: item.name.casefold())
    except OSError as exc:
        raise AdminConfigError("Não foi possível listar essa pasta.") from exc
    for entry in entries:
        if entry.name.startswith("."):
            continue
        try:
            resolved = entry.resolve(strict=True)
            if not resolved.is_dir() or not os.access(resolved, os.R_OK | os.X_OK):
                continue
            if any(resolved == item or item in resolved.parents for item in blocked):
                continue
            if not any(resolved == root or root in resolved.parents for _label, root in roots):
                continue
        except (OSError, RuntimeError):
            continue
        directories.append({"name": entry.name, "path": str(resolved)})
        if len(directories) >= 100:
            break

    parent = current.parent if current.parent != current and any(
        current.parent == root or root in current.parent.parents for _label, root in roots
    ) else None
    return {
        "current": str(current),
        "parent": str(parent) if parent else None,
        "roots": [{"label": label, "path": str(root)} for label, root in roots],
        "directories": directories,
    }
