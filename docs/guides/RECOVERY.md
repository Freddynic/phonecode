# Backup, diagnóstico e recuperação

Este documento descreve como proteger os dados locais do PhoneCóde e como coletar informações úteis quando algo não funciona. Os comandos abaixo devem ser executados como o usuário normal do Linux, sem `sudo`, salvo quando indicado explicitamente.

## 1. O que precisa ser protegido

O estado específico do PhoneCóde fica em `~/chatgpt-local/`:

- `workspace/`: arquivos de trabalho acessíveis ao Codex pelo workspace configurado.
- `thread_id.txt`: identificador usado para solicitar ao Codex a retomada da conversa.
- `sessions_https.json`: hashes de sessões e metadados dos dispositivos pareados.
- `tls/`: autoridade certificadora, chaves privadas e certificado do servidor.
- `performance.jsonl`: métricas agregadas, sem conteúdo de prompts ou respostas.

O identificador da conversa não é uma cópia do histórico armazenado pelo próprio Codex. O procedimento abaixo protege os dados do PhoneCóde; ele não substitui eventuais mecanismos de backup do Codex CLI nem de outras pastas do usuário.

**Atenção:** o backup contém a chave privada da autoridade certificadora. Quem obtiver essa chave poderá tentar se passar pelo servidor local. Mantenha o arquivo protegido e não o envie em conversas, chamados de suporte ou serviços públicos.

## 2. Criar um backup

1. Encerre o PhoneCóde com `Ctrl+C` para evitar copiar arquivos enquanto estão sendo atualizados.
2. Execute:

```bash
umask 077
BACKUP="$HOME/codphone-data-$(date +%F-%H%M%S).tar.gz"
tar -czf "$BACKUP" -C "$HOME" chatgpt-local
chmod 600 "$BACKUP"
printf 'Backup criado: %s\n' "$BACKUP"
```

3. Verifique se o arquivo contém a pasta esperada:

```bash
tar -tzf "$BACKUP" | head -30
```

Guarde o arquivo em local seguro. A permissão `600` restringe o acesso ao seu usuário naquele computador, mas não criptografa o conteúdo se o backup for copiado para outro lugar.

## 3. Restaurar um backup

**A restauração pode substituir dados atuais.** Encerre o PhoneCóde e confirme que escolheu o arquivo correto antes de continuar.

Para preservar o estado atual antes da restauração:

```bash
if [ -d "$HOME/chatgpt-local" ]; then
    mv "$HOME/chatgpt-local" "$HOME/chatgpt-local-before-restore-$(date +%F-%H%M%S)"
fi
```

Depois, substitua o caminho de exemplo pelo arquivo de backup real:

```bash
tar -xzf "$HOME/codphone-data-AAAA-MM-DD-HHMMSS.tar.gz" -C "$HOME"
chmod 700 "$HOME/chatgpt-local"
```

Não use `sudo` para extrair o backup na sua pasta pessoal. Isso poderia deixar arquivos pertencentes ao usuário `root` e impedir que o aplicativo os leia.

Se a chave privada da CA tiver sido perdida ou comprometida, não compartilhe nem tente reconstruí-la a partir de arquivos públicos. Interrompa o uso do serviço e não ignore avisos de certificado. A substituição da CA exige remover a confiança antiga dos celulares e provisionar uma nova autoridade certificadora por um procedimento de rotação apropriado; não tente improvisar essa troca apagando arquivos individualmente.

## 4. Diagnóstico inicial

Execute estes comandos no terminal e observe as saídas:

```bash
python3 --version
openssl version
ip -V
command -v codex
codex --version
ss -ltnp | grep -E ':(8764|8765)([[:space:]]|$)' || true
ip -4 route show
```

- Python deve ser 3.10 ou superior.
- `openssl` e `ip` precisam estar instalados.
- `codex` deve estar disponível no `PATH` do usuário que inicia o aplicativo.
- As portas padrão são `8764` (configuração HTTP inicial) e `8765` (aplicativo HTTPS). Se uma porta já estiver ocupada, o programa não conseguirá iniciar naquele endereço.
- A máquina e o celular precisam estar na mesma rede local.

Para exibir mensagens de inicialização e erros, abra o aplicativo pelo terminal:

```bash
~/.local/bin/codphone
```

Encerre com `Ctrl+C`. Não execute várias instâncias ao mesmo tempo.

## 5. Problemas comuns

### O atalho do menu abre, mas o Codex não é encontrado

Confira `command -v codex` no terminal. O instalador prepara alguns caminhos comuns para instalações do Node.js, mas uma configuração personalizada pode não estar no `PATH` do atalho gráfico. Inicie o aplicativo pelo terminal para comparar o ambiente e corrija o `PATH` da instalação do Codex antes de tentar novamente.

### O aplicativo informa que uma porta já está em uso

Use o comando `ss` da seção anterior para identificar o processo que está ouvindo em `8764` ou `8765`. Feche normalmente a outra aplicação responsável. Não encerre processos desconhecidos nem mate todos os processos Python.

### O celular não abre a página ou perde a conexão

Confirme que ambos estão na mesma rede Wi-Fi/LAN, que o computador não entrou em suspensão e que o firewall permite as portas locais para a sub-rede correta. Não configure redirecionamento de portas no roteador nem exponha o serviço à internet.

### O navegador mostra erro de certificado

Use o procedimento **Configurar HTTPS / instalar certificado** na página de conexão somente no primeiro acesso ou quando a CA tiver sido rotacionada. Compare a impressão digital SHA-256 mostrada no terminal. Não ignore avisos de certificado e não instale uma CA cuja impressão digital não tenha sido conferida.

### O celular pede para parear novamente

A sessão pode ter expirado ou sido revogada. Abra a tela de conexão no computador e faça um novo pareamento. Não é necessário apagar `~/chatgpt-local/` nem reinstalar o programa.

### Uma instrução foi interrompida

O PhoneCóde não a envia novamente automaticamente. O Codex pode ter continuado o trabalho no computador. Confira a conversa e os arquivos no workspace antes de decidir se deve reenviar a instrução.

## 6. Informações para pedir ajuda

Ao relatar um problema, informe a versão do PhoneCóde, a distribuição Linux, a versão do Python e uma descrição do que estava fazendo. Copie somente trechos relevantes do terminal depois de revisar o conteúdo.

**Nunca compartilhe:** `ca-key.pem`, chaves privadas, tokens, cookies, códigos QR de pareamento ainda válidos, arquivos de sessão, o backup completo, prompts privados ou arquivos do workspace sem revisar seu conteúdo.
