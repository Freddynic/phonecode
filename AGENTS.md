# PhoneCóde — guia para agentes

Controla o Codex ou o Claude Code do computador Linux pelo celular, na rede Wi-Fi local.

## Como o projeto se organiza

- `codphone/` — servidor no PC (Python 3.10+). Entrada: `codphone/app.py`; rotas: `http_server.py`.
  - `adapters/codex.py` (Codex App Server) e `adapters/claude.py` (Claude Code em `stream-json`); escolha em Ajustes.
  - `security.py`/`tls.py`: pareamento por QR e CA própria fixada no app. `approvals.py`: autorizações pelo celular.
  - `quick_actions.py`: abre sites/links sem passar pelo agente. `updater.py`: atualização do PC pelo celular.
  - `remote_input.py`: touchpad e teclado (XTest/X11). `web/`: página do chat (usada pelo PhoneCodeLittle).
- `android/` — app. Código comum em `src/main` (Java). Duas versões (flavors):
  - `little` = **PhoneCodeLittle**: WebView com a página do PC.
  - `full` = **PhoneCode**: Kotlin + Jetpack Compose (chat nativo, HeyPhone com Vosk, touchpad, Assist).
  - `AppUpdater.java`: o app se atualiza pela página de Releases.
- `docs/legal/` — termos, privacidade e resumo da licença. As páginas `codphone/web/{terms,privacy,license}.html`
  são geradas: depois de mudar os textos, rode `python3 scripts/build_legal_pages.py`.

## Testes e compilação

- Testes: `python3 -m unittest discover -s tests -q` (tudo precisa passar antes de enviar).
- O APK só compila no GitHub Actions (`.github/workflows/android.yml`) a cada envio para `main`. Ele gera
  `PhoneCode.apk`, `PhoneCodeLittle.apk` e `phonecode_X.Y.Z.zip` na release `android-latest`.
  `versionCode` = número da compilação + 1000.
- A chave de assinatura fica **só** nos segredos do GitHub (`ANDROID_KEYSTORE_BASE64`, `ANDROID_SIGNING_PASSWORD`).
  Nunca coloque `.p12` nem senhas no repositório.
- Ao trocar de versão, mude em: `codphone/__init__.py`, `pyproject.toml`, `android/app/build.gradle` (`versionName`),
  título do `README.md` e a linha de revisão de `docs/legal/TERMS_OF_USE.md` e `PRIVACY_POLICY.md`.

## Regras do dono do projeto

- Tudo em português do Brasil. Explique de forma simples: o dono não programa.
- Commits, README e notas de versão: só o básico, uma linha por mudança, sem textos longos.
- Autor: **V.IsaacFreddy**. Não publique nome real, caminhos pessoais (`/home/...`), IPs reais nem outros dados pessoais.
- O app deve continuar fácil para leigos. Opções ficam em Ajustes, não na tela do chat.
- Botões novos no app nativo precisam de nome para o TalkBack (`Modifier.a11yButton(...)`; enfeites com
  `Modifier.decorative()`). Opções de acessibilidade ficam na seção **Assist** dos Ajustes.
- Idiomas: português (padrão), inglês e espanhol, conforme o idioma do celular. Frase nova no app vai em
  `tr("...")`/`trf("... {0}", x)` (Kotlin) ou `I18n.t(...)` (Java), com tradução em `i18n/app.en.json` e
  `i18n/app.es.json`; textos da página em `i18n/web.*.json`; mensagens do PC para o celular em
  `i18n/server.*.json`. Depois rode `python3 scripts/build_i18n.py`.
- Segurança: versões das bibliotecas e das ações do GitHub ficam travadas (ações pelo código do commit).
  Sugestões de fora (pull requests e Dependabot) só entram depois de revisadas: procure código escondido,
  downloads novos, mudanças em `.github/`, no atualizador, na instalação ou na assinatura.
- Recursos que dão mais poder sobre o PC (mouse/teclado, comandos) vêm desligados ou pedem autorização no celular.
