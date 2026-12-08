# Política de Privacidade — PhoneCóde

Revisão de 7 de dezembro de 2026 (versão 0.14.0). Titular do projeto: V.IsaacFreddy. Esta política descreve o que
o código desta versão faz. Ela foi escrita em linguagem simples e **não passou por revisão de advogado**.

## 1. Resumo

O PhoneCóde funciona dentro da sua casa ou escritório: o celular conversa diretamente com o seu computador pela rede
local. **O autor do PhoneCóde não recebe, não armazena e não vende dados de quem usa o PhoneCóde.** Não há conta,
nuvem própria, anúncios nem telemetria. O Codex (OpenAI) e o Claude (Anthropic), porém, são serviços externos e podem enviar dados a essas empresas (seção 4).

## 2. Dados guardados no computador

O programa do computador pode guardar, na pasta `~/chatgpt-local/`:

- endereços IP e linhas de requisição mostrados no terminal enquanto ele roda;
- nomes dos aparelhos pareados, identificadores, informações limitadas do navegador, datas de criação e de uso e
  resumos (hashes) dos códigos de sessão;
- certificados e chaves do HTTPS local, inclusive a autoridade certificadora local;
- identificadores das conversas do Codex e do Claude;
- uma cópia do histórico visual da conversa ativa (`conversation_history.json`, com permissão `0600`);
- métricas técnicas de desempenho (tempos e resultados), sem o texto das mensagens;
- a pasta de trabalho escolhida e os arquivos que você e o Codex criam nela.

## 3. Dados guardados no celular

**No app Android:** o endereço (IP e porta) do computador pareado e o certificado público dele; os cookies da sessão;
se os avisos estão ligados; e, se o app fechar por um erro, um relatório técnico (modelo do aparelho, versão do Android
e o ponto do código onde o erro ocorreu), mostrado na abertura seguinte e então apagado. O relatório não contém
mensagens, códigos de pareamento nem cookies, e só sai do aparelho se você o copiar. Esses dados ficam no
armazenamento privado do app e são apagados ao desinstalá-lo.

**No navegador:** cookies da sessão e preferências visuais (tema, modo compacto, animações) e o nome do aparelho, no
armazenamento local do navegador. Limpar os dados do site apaga essas informações.

**Câmera:** usada somente na tela de conexão do app, para ler o QR Code, e só depois que você permitir. As imagens
não são gravadas nem enviadas.

**Mensagem de voz (microfone):** ao tocar no botão de microfone do app, quem ouve e transforma sua fala em texto é o
serviço de reconhecimento de voz do próprio Android (normalmente o do Google), não o PhoneCóde. Dependendo do celular
e das configurações, a fala pode ser processada no aparelho ou enviada a esse serviço, conforme a política de
privacidade dele. O PhoneCóde recebe apenas o texto resultante, que aparece na caixa de mensagem para você conferir
antes de enviar; o áudio não é gravado nem enviado ao seu computador.

**HeyPhone (só no app PhoneCode, desligado por padrão):** quando ligado, o app escuta o microfone para reconhecer a
frase "HeyPhone". O reconhecimento é feito no próprio celular, sem internet; o áudio não é gravado nem enviado a lugar
nenhum. Enquanto estiver ligado, o Android mostra uma notificação de que o app está ouvindo.

**Avisos no celular:** quando ligados, o app mantém uma conexão com o seu computador. O computador envia apenas avisos
genéricos ("terminou", "pede autorização", "erro"), sem o conteúdo da conversa. As notificações são geradas no
próprio celular; nada passa por serviços do Google ou de terceiros. O app também desativa a Navegação Segura do Google
no seu navegador interno, para que os endereços do seu computador não sejam consultados fora da sua rede.

## 4. Conversas, o Codex e o Claude

Você escolhe nos Ajustes qual agente responde. Se escolher o **Claude**, o que você digita vai para o Claude Code
instalado no seu computador, que pode transmitir instruções, contexto, conteúdo de arquivos e resultados à
Anthropic, conforme a sua conta e os termos da Anthropic. Com o **Codex**, vale o parágrafo abaixo.

O que você digita é enviado ao Codex instalado no seu computador. O Codex pode transmitir instruções, contexto,
conteúdo de arquivos e resultados ao serviço da OpenAI, conforme o funcionamento dele, sua configuração e os termos
da sua conta. A retenção e o uso desses dados pela OpenAI seguem as condições e configurações da OpenAI, não esta
política. O PhoneCóde liga a **busca na web ao vivo** do Codex, para ele conseguir responder sobre o presente (clima,
notícias): quando o Codex decide pesquisar, a pesquisa é feita pelos servidores da OpenAI, e não pelo seu computador,
que continua sem acesso à rede dentro da área protegida do Codex. Quando você pede ao PhoneCóde para instalar ou entrar no Codex, ele usa o instalador oficial e não envia ao
celular arquivos de autenticação, tokens ou chaves; o código temporário de login fica só na memória e é descartado
ao terminar.

## 5. Compartilhamento

O PhoneCóde não compartilha dados com o autor do projeto nem com terceiros, além do fluxo do Codex descrito acima. O
sistema operacional do computador, o Android e o navegador seguem as próprias políticas. Quem tiver acesso à sua conta
do computador ou ao seu celular desbloqueado pode conseguir ver dados guardados neles.

## 6. Retenção e exclusão

O histórico visual fica no computador para permitir continuar a conversa depois de recarregar a página ou trocar de
aparelho. Revogar um aparelho não apaga o histórico. A opção **Encerrar sessão e apagar conversa** pede ao Codex a
exclusão da conversa ativa e, se ele confirmar, apaga a cópia local e revoga todos os aparelhos pareados. Desinstalar
o app apaga os dados dele no celular. Essas exclusões não alcançam cópias de segurança que você tenha feito nem os dados
mantidos por serviços externos.

## 7. Segurança

Arquivos sensíveis são criados com permissões restritas quando o sistema permite, o tráfego entre celular e computador
é cifrado (HTTPS) e o app só aceita o certificado do computador pareado. Ainda assim, nenhum sistema é totalmente
seguro.

## 8. Seus direitos

Como os dados ficam nos seus próprios aparelhos, você mesmo pode consultá-los, corrigi-los ou apagá-los (seções 2, 3
e 6). Como o autor do PhoneCóde não recebe dados de quem usa o software, ele não tem dados seus para consultar ou
apagar. Pedidos relacionados aos dados tratados pela OpenAI devem ser feitos à OpenAI.

## 9. Contato

Titular: V.IsaacFreddy. Dúvidas: pela página do projeto no GitHub, <https://github.com/Freddynic/phonecode>.
