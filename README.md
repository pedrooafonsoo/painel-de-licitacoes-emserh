# Painel de Licitações - EMSERH

Painel público das sessões de licitação da Comissão de Licitação (CL) da Empresa Maranhense de Serviços Hospitalares, no ar em **https://painelcl.netlify.app**.

Idealizado por Pedro Afonso (Afonso Tecnologia).

## Como os dados chegam ao painel

1. O portal da EMSERH publica as licitações num sistema Directus com API pública (`dash.emserh.ma.gov.br/items/licitacao`).
2. O coletor (`coletor/coletar.py`) lê essa API, descobre o agente de licitação pela assinatura do Aviso de Licitação (PDF) e grava `dados/licitacoes.json`.
3. O GitHub Actions roda o coletor sozinho, de meia em meia hora das 8h às 18h e às 19h (horário de Brasília). Só grava quando algo mudou.
4. O painel, hospedado no Netlify, lê `dados/licitacoes.json` direto deste repositório. Não precisa de nenhum computador ligado.

Para atualizar na hora: aba **Actions**, "Atualizar licitações", botão **Run workflow**.

## Arquivos

- `index.html`, `sw.js`, `manifest.json`: o painel (com tema de Natal automático de 13/11 a 03/02).
- `coletor/coletar.py`: o coletor.
- `.github/workflows/atualizar-licitacoes.yml`: os horários.
- `dados/`: o resultado da última coleta e o cache dos agentes já lidos.
