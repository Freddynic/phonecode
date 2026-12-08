# PhoneCóde 0.14.0

Controle o Codex ou o Claude do seu computador Linux pelo celular, na sua rede Wi-Fi.

## Baixar

Tudo fica em **Releases**: https://github.com/Freddynic/phonecode/releases/tag/android-latest

- **`phonecode_X.Y.Z.zip`**: programa do computador (Linux). Extraia e siga o `LEIA-ME-PRIMEIRO.txt`.
- **`PhoneCode.apk`**: app do celular (Android 10+), com visual animado e o HeyPhone.
- **`PhoneCodeLittle.apk`**: versão leve do app.

## Instalar no computador

Siga o `LEIA-ME-PRIMEIRO.txt`. Resumo: extraia o zip, abra a pasta `phonecode_project` no terminal e rode, sem `sudo`:

```bash
bash install.sh
```

Depois abra **PhoneCóde** no menu do Linux e escaneie o QR Code com o app.

Requisitos: Linux com Python 3.10+, o Codex CLI e/ou o Claude Code instalado e logado, celular e computador no mesmo Wi-Fi. O agente é escolhido em Ajustes, no app.

## Quando algo não funcionar

```bash
phonecode doctor          # confere Codex, versão e login
phonecode doctor --live   # faz um teste real (gasta um pouco do limite da sua conta Codex)
phonecode diagnose        # confere as dependências do Linux
```

Backup e recuperação: [`docs/guides/RECOVERY.md`](docs/guides/RECOVERY.md).

## Segurança

Tudo roda na rede local, com pareamento por QR Code e HTTPS. O app só confia no certificado do seu computador. Não abra portas no roteador. O Codex trabalha só na pasta escolhida e pede autorização pelo celular.

## Licença

Uso gratuito e não comercial: PolyForm Noncommercial 1.0.0 ([`LICENSE`](LICENSE), resumo em [`LICENCA.md`](docs/legal/LICENCA.md)). Termos: [`TERMS_OF_USE.md`](docs/legal/TERMS_OF_USE.md). Privacidade: [`PRIVACY_POLICY.md`](docs/legal/PRIVACY_POLICY.md).
