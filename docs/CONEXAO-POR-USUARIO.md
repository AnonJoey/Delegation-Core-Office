# Conectar uma pessoa ao servidor, com token próprio

Para o agente (Claude Code, Codex ou outro) que vai ligar uma pessoa a um
delegation-core que roda em servidor compartilhado, e para o agente dessa
pessoa, do outro lado. Siga os passos na ordem. O mesmo guia em inglês:
[per-user-connection.md](per-user-connection.md).

A regra em uma linha: **uma pessoa, um token com o nome dela, de leitura por
padrão, pela rede privada.** O token mestre (`server_token`) fica só com o dono
do servidor.

## O que foi medido

Em 12/12/2026, no servidor gss, de outra máquina pela tailnet. Esse servidor
roda o fork delegation-core-agents; o comando `token` e a mensagem de recusa do
token de leitura são idênticos neste repositório (comparados linha a linha no
mesmo dia).

| Passo | Resultado |
|---|---|
| `delegation-core token create teste-conexao-12-12` | token de leitura com 43 caracteres, aceito sem reiniciar o daemon |
| `initialize` e `heartbeat` com esse token | 200, servidor `healthy` |
| `list_mcp_clients` | a lista traz `client:teste-conexao-12-12` |
| `write_note` com esse token | `permission_denied: the token for client:teste-conexao-12-12 is read-only` |
| pedido sem token | 401 |
| `token revoke` e um pedido logo depois com o token revogado | 401, sem reiniciar |

Não foram testados: o Claude Desktop (a ponte `mcp-stdio` lê o `config.json`
da própria máquina), o Codex com token por pessoa, e a política por cliente
(`delegation-core policy`) aplicada a um token por pessoa.

## 1. No servidor (quem administra)

1. Confira que o daemon está no ar: `delegation-core status`. A pessoa vai
   chegar pela rede privada (por exemplo, uma tailnet), então o daemon precisa
   escutar numa interface que ela alcança. No Linux com ativação por socket do
   systemd, veja `ListenStream` em `~/.config/systemd/user/delegation-core.socket`.
   Se ele escuta fora do loopback, o `delegation-core doctor` avisa
   (`network_exposure`); veja [operations-and-security.md](operations-and-security.md).
2. Crie o token, como o mesmo usuário que roda o daemon:

   ```
   delegation-core token create <nome>            # leitura: busca, leitura de nota, grafos, histórico
   delegation-core token create <nome> --write    # também escreve: só com o ok do dono do servidor
   ```

   - `<nome>` é o nome da pessoa, minúsculo e sem espaço (`joao`, `saad`). Uma
     pessoa com duas máquinas pode ter `joao-notebook` e `joao-pc`, para
     revogar uma sem a outra.
   - O token aparece **uma vez**, na criação. Ele fica no `config.json` do
     servidor, gravado com permissão 0600.
   - O daemon passa a aceitar o token sem reiniciar.
3. Confira: `delegation-core token list` mostra nome, escopo e os 4 últimos
   caracteres de cada token.
4. Entregue o token à pessoa por um canal privado combinado entre vocês.

## 2. Na máquina da pessoa

1. **Entrar na rede privada.** O administrador convida a pessoa (por exemplo,
   para uma tailnet). Para conferir que o servidor responde, um pedido sem token tem
   de voltar 401:

   ```
   curl -s -o /dev/null -w '%{http_code}\n' -X POST http://<servidor>:<porta>/mcp
   ```

2. **Registrar o servidor no cliente.**
   - Claude Code:

     ```
     claude mcp add --transport http --scope user delegation-core \
       http://<servidor>:<porta>/mcp --header "Authorization: Bearer <token>"
     ```

     Se a máquina já tem um delegation-core próprio, use outro nome no lugar de
     `delegation-core` (por exemplo `delegation-core-compartilhado`), para não sobrescrever
     a entrada local. Pelo mesmo motivo, não rode `delegation-core clients
     --claude-code` depois: ele reescreve a entrada `delegation-core` com o token
     mestre da máquina local. Depois do `add`, reconecte pelo `/mcp`.
   - Codex: em `~/.codex/config.toml`, a mesma forma que `delegation-core
     clients --codex` escreve, com o endereço do servidor:

     ```
     [mcp_servers.delegation-core]
     url = "http://<servidor>:<porta>/mcp"
     bearer_token_env_var = "DELEGATION_CORE_TOKEN"
     ```

     e o token na variável de ambiente `DELEGATION_CORE_TOKEN` da pessoa.
   - Outro cliente MCP por HTTP: o mesmo endereço e o cabeçalho
     `Authorization: Bearer <token>`.
3. **Conferir.**
   - No cliente, `heartbeat()` responde.
   - Com token de leitura, uma ferramenta que escreve volta
     `permission_denied: the token for client:<nome> is read-only`. Isso é o
     esperado, não é defeito.
   - No servidor, `list_mcp_clients` mostra `client:<nome>`.

## 3. Revogar ou trocar

```
delegation-core token revoke <nome>            # o próximo pedido com esse token volta 401
delegation-core token create <nome> --force    # troca o token da pessoa por um novo
```

Revogar um token não afeta os outros, e nenhum dos dois comandos pede
reinício.

## Regras para o agente

- **Nunca** entregue o token mestre (`server_token`) a outra pessoa, nem o copie
  para a máquina dela. Cada pessoa tem o próprio token, para que se saiba quem
  chamou o quê e para que se possa cortar só ela.
- Leitura por padrão. Token de escrita só com o ok explícito do dono do
  servidor; anote quem aprovou e quando.
- O token aparece uma vez: mostre-o só para quem administra, na sessão dele.
  Não grave o valor em nota do vault, commit, issue, Drive, planilha, log ou
  chat de grupo.
- Não abra o servidor para a internet (túnel, porta no roteador) para conectar
  uma pessoa: a rede privada basta. Um agente de nuvem que chame este MCP é
  outra decisão, com outro desenho, e fica fora deste guia.
- Token de leitura lê o vault inteiro: hoje não existe escopo por pasta.
  Quem não deve ver uma parte do vault não recebe token.
