#!/usr/bin/env bash
# Repeatable validation for PhoneCóde source releases.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
PYTHON="${PYTHON:-python3}"
TMP_DIR="$(mktemp -d)"
cleanup() { rm -rf "$TMP_DIR"; }
trap cleanup EXIT INT TERM
export PIP_CACHE_DIR="$TMP_DIR/pip-cache"

fail() { printf 'FALHA: %s\n' "$1" >&2; exit 1; }
command -v "$PYTHON" >/dev/null 2>&1 || fail "Python não encontrado: $PYTHON"
"$PYTHON" - <<'PY' || exit 1
import sys
if sys.version_info < (3, 10):
    print("FALHA: o projeto exige Python 3.10 ou superior.", file=sys.stderr)
    raise SystemExit(1)
print(f"Python: {sys.version.split()[0]}")
PY

printf '\n[1/6] Conferindo versão, nome de pacote e guias...\n'
"$PYTHON" - <<'PY'
from pathlib import Path
import re

root = Path.cwd()
pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
init = (root / "codphone" / "__init__.py").read_text(encoding="utf-8")
readme = (root / "README.md").read_text(encoding="utf-8")
installer = (root / "install.sh").read_text(encoding="utf-8")
version_pattern = r'(?m)^version\s*=\s*"([^\"]+)"\s*$'
version_values = [re.search(version_pattern, pyproject), re.search(r'(?m)^__version__\s*=\s*["\']([^"\']+)["\']\s*$', init)]
if any(match is None for match in version_values):
    raise SystemExit("FALHA: versão ausente no pyproject.toml ou codphone/__init__.py")
version = version_values[0].group(1)
if version_values[1].group(1) != version:
    raise SystemExit("FALHA: a versão do runtime diverge do pyproject.toml")
if not readme.startswith(f"# PhoneCóde {version}"):
    raise SystemExit("FALHA: título/versão do README divergente")
if not (root / "scripts" / "preflight_install.py").is_file() or "preflight_install.py" not in installer:
    raise SystemExit("FALHA: pré-verificação do instalador ausente ou não integrada")
print(f"PhoneCóde {version}: versão consistente.")
PY

printf '\n[2/6] Executando testes automatizados por módulo isolado...\n'
# Each module runs in a fresh interpreter so local HTTP servers, worker threads,
# rate-limit fixtures, and process mocks cannot leak state into later modules.
mapfile -t TEST_FILES < <(find tests -maxdepth 1 -type f -name 'test_*.py' -print | sort)
for test_file in "${TEST_FILES[@]}"; do
    module="tests.$(basename "$test_file" .py)"
    log_file="$TMP_DIR/${module//./_}.log"
    printf '\n--- %s ---\n' "$module"
    # Use a regular log file so subprocesses in tests cannot hold the
    # release runner's stdout pipe open after unittest exits.
    if ! "$PYTHON" -m unittest "$module" -q </dev/null >"$log_file" 2>&1; then
        cat "$log_file"
        fail "testes reprovados em $module"
    fi
    cat "$log_file"
done

printf '\n[3/6] Verificando sintaxe Python e shell...\n'
"$PYTHON" -m compileall -q codphone phonecode yourcodexphone scripts tests
bash -n install.sh uninstall.sh scripts/validate_release.sh

printf '\n[4/6] Verificando JavaScript da interface...\n'
"$PYTHON" - "$TMP_DIR/mobile.js" <<'PY'
from html.parser import HTMLParser
from pathlib import Path
import sys

class InlineScriptExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.in_inline_script = False
        self.parts = []
    def handle_starttag(self, tag, attrs):
        if tag.lower() == "script" and not dict(attrs).get("src"):
            self.in_inline_script = True
    def handle_endtag(self, tag):
        if tag.lower() == "script":
            self.in_inline_script = False
    def handle_data(self, data):
        if self.in_inline_script:
            self.parts.append(data)

parser = InlineScriptExtractor()
parser.feed(Path("codphone/web/mobile.html").read_text(encoding="utf-8"))
Path(sys.argv[1]).write_text("\n".join(parser.parts), encoding="utf-8")
if not parser.parts:
    raise SystemExit("FALHA: nenhum JavaScript inline foi encontrado.")
PY
if command -v node >/dev/null 2>&1; then
    node --check "$TMP_DIR/mobile.js"
    printf 'JavaScript: sintaxe aprovada.\n'
else
    printf 'AVISO: Node.js não está instalado; verificação de sintaxe JavaScript ignorada.\n'
fi

printf '\n[5/6] Construindo wheel...\n'
"$PYTHON" -m pip wheel --disable-pip-version-check --no-deps --no-build-isolation \
    --wheel-dir "$TMP_DIR/wheel" .
WHEEL="$(find "$TMP_DIR/wheel" -maxdepth 1 -type f -name 'phonecode-*.whl' -print -quit)"
[[ -n "$WHEEL" ]] || fail "o wheel phonecode não foi criado."

printf '\n[6/6] Instalando pacote isoladamente e conferindo os pontos de entrada...\n'
"$PYTHON" -m pip install --disable-pip-version-check --no-deps --no-compile \
    --target "$TMP_DIR/installed" "$WHEEL" >/dev/null
PYTHONPATH="$TMP_DIR/installed" "$PYTHON" - <<'PY'
from importlib.metadata import distribution
from pathlib import Path
import codphone
import phonecode
import yourcodexphone

package_dir = Path(codphone.__file__).resolve().parent
if not (package_dir / "web" / "mobile.html").is_file():
    raise SystemExit("FALHA: mobile.html não foi incluído no pacote.")
if phonecode.__version__ != codphone.__version__ or yourcodexphone.__version__ != codphone.__version__:
    raise SystemExit("FALHA: namespace público/legado não aponta para a versão canônica.")
dist = distribution("phonecode")
entry_points = {(ep.group, ep.name, ep.value) for ep in dist.entry_points}
expected = {
    ("console_scripts", "phonecode", "codphone.app:main"),
    ("console_scripts", "codphone", "codphone.app:main"),
    ("console_scripts", "yourcodexphone", "codphone.app:main"),
}
missing = expected - entry_points
if missing:
    raise SystemExit("FALHA: pontos de entrada ausentes: " + repr(sorted(missing)))
print(f"Pacote instalado: PhoneCóde {dist.version}; namespace público e aliases presentes.")
PY

printf '\nSUCESSO: validação automatizada do PhoneCóde concluída.\n'
