# Assistente Financeiro — V4 online (pré-publicação)

Esta versão é independente da V3 local. Preserva o painel e o motor de cálculo e sincronização V3. Não inclui dados reais, senhas ou chaves. O banco SQLite utilizado pelo motor é criado em uma pasta temporária a cada operação; a base persistente é mantida no Supabase.

## Antes de publicar
1. Crie o projeto Vercel `assistente-financeiro` na conta correta. A integração retornou 403 na tentativa de criação. Não existe uma publicação verificada.
2. Crie um projeto Supabase **dedicado** (não reutilize a base de outro app) e confira plano/custos. No SQL Editor, execute `schema.sql` uma única vez.
3. Em Authentication → Users crie a sua conta, confirme o e-mail e copie o UUID do usuário. Desative registros públicos (signups) e use senha exclusiva e forte. A aplicação não tem cadastro aberto.
4. Na Vercel, Settings → Environment Variables, configure exclusivamente em Production:
   - APP_ORIGIN: URL HTTPS real da publicação, sem barra final;
   - SUPABASE_URL: URL do projeto, sem barra final;
   - SUPABASE_ANON_KEY: chave legada anon do projeto;
   - SUPABASE_SERVICE_ROLE_KEY: chave legada service_role (segredo de servidor);
   - OWNER_USER_ID: UUID da conta autorizada;
   - PLUGGY_CLIENT_ID, PLUGGY_CLIENT_SECRET, PLUGGY_ITEM_IDS: integração opcional, os IDs das conexões já autorizadas, separados por vírgulas.
   Não coloque chaves no código, em um repositório ou no chat. As chaves service_role e Pluggy devem ser marcadas como sensíveis no Vercel.
5. Envie o conteúdo da pasta V4 como a raiz de um projeto privado, Framework Flask, Python 3.12. O arquivo app.py é o entrypoint. Ative Fluid Compute. Não publique a V3 nem seu arquivo .env.
6. Faça deploy. Verifique a URL de produção e a configuração APP_ORIGIN antes de acessar. Um origin alternativo/preview é bloqueado de propósito.
7. Teste antes de conectar bancos reais: acesse / sem login e confirme que só aparece a página de login; /api/data deve dar 401 sem sessão. Entre com o proprietário, abra dados de demonstração, ajuste meta, saia e confirme que os dados não são acessíveis. Teste com outro usuário (deve ser rejeitado).
8. Após validação, configure Pluggy e use Sincronizar bancos. Para migrar a V3, exporte JSON com gerenciar_dados.py (consulte --help) e importe pelo painel; confirme que está no ambiente correto. Não publique os JSONs financeiros em Git.

## Persistência e segurança
- O servidor verifica a identidade do proprietário a cada acesso protegido usando Supabase Auth; JWT de curta validade e renovação automática em cookies Secure, HttpOnly, SameSite=Lax e restritos ao host.
- Acesso sem sessão e de origens não autorizadas é bloqueado. Nenhum segredo é enviado ao frontend.
- A base tem controle otimista de revisão; alteração concorrente é rejeitada em vez de sobrescrever outra.
- Trigger transacional guarda as últimas 20 revisões. Histórico de revisão acessível ao administrador via SQL Editor, com exportação JSON pelo painel; não há tela de restauração das 20 revisões nesta versão.
- Sem cache de dados financeiros no service worker. Regras pendentes da interface ficam só em memória; se uma gravação falhar e você fechar a página, será necessário repetir a alteração.
- Sincronização manual, somente leitura Pluggy. Nenhuma automação cron foi ativada. Uma tentativa longa pode exceder o limite Vercel; não há commit parcial do snapshot online se o processo for interrompido.
- Esta implementação entrega o snapshot de dados completo para o painel. Limite conservador de aproximadamente 3,5 MB por gravação. Bases maiores exigirão paginação/normalização antes de serem migradas.
- A partir da V15, o JWT continua de curta validade, mas a sessão é renovada pelo servidor via Supabase Auth, com cookie de renovação persistente de até 400 dias a cada renovação (limite do Chrome). Não há logout por fechar o aplicativo nem timeout adicional implantado pelo painel. Revogação do Supabase, limpeza de cookies ou inatividade maior que o limite do navegador podem exigir novo login. A saída manual invalida a sessão local no Supabase quando disponível, limpa ambos os cookies e solicita limpeza de cache/armazenamento; outros aparelhos não são desconectados. Tokens de acesso já copiados podem valer até expirar. Não há MFA implementado no painel.
- Não é auditoria independente de segurança. Testes reais de Auth, RLS, SQL, build Vercel e Pluggy são obrigatórios antes de usar dados reais.

## Testes
`python -m unittest discover -s tests -v` no diretório V4. A suíte usa respostas simuladas do Supabase, sem rede. Os módulos V3 permaneceram intactos. Não executamos build/deploy real ou instalação Flask neste ambiente, nem aplicamos o SQL remoto.

## V5 — Patrimônio

Novo menu Patrimônio, com saldo de contas bancárias (sem cartão), investimentos por instituição e tipo, saldo líquido, capital original, lucro/prejuízo, taxas fornecidas, vencimentos e datas de referência. O botão **Atualizar patrimônio** consulta os mesmos IDs explícitos já configurados no servidor; não inicia transferências nem resgates. A consulta é independente da sincronização de lançamentos para evitar que um erro em um produto impeça o outro.

Usa `/accounts` e `/investments` da Pluggy. Nenhuma credencial adicional é necessária e não há migração SQL: o snapshot fica na mesma coluna JSONB privada, com controle de revisão. Dados anteriores são preservados em falhas de consulta por produto; valores faltantes não viram zero. Moedas diferentes são apresentadas separadamente; só se soma o saldo líquido conhecido, não o valor bruto, limites de crédito, dívidas ou bens externos. A cobertura depende dos dados disponibilizados pela instituição. A atualização deve ser publicada no mesmo projeto Vercel para preservar login, ambiente, URL e banco de dados.


## V6 — Inteligência financeira, entradas, relatórios e cripto

A V6 utiliza a mesma base JSONB e autenticação V5, sem migração de SQL. Sincronize os bancos para buscar créditos bancários e faturas oficiais. Atualize os saldos e investimentos no módulo Patrimônio ou no novo resumo de caixa. Financeiro não é aconselhamento de investimentos: os indicadores e as sugestões são educacionais, baseados apenas nos registros disponíveis. Sem histórico suficiente, o score fica indisponível ou provisório.

Relatórios são calculados ao abrir a aba, com periodização por mês, trimestre, semestre e ano civil, comparando períodos e indicando cobertura. Não há envio automático de notificações ou e-mail nem snapshots históricos do patrimônio.

Cripto: configure COINGECKO_API_KEY como variável sensível na Vercel e COINGECKO_API_PLAN como demo ou pro, conforme a chave. A API oficial de preços não exporta a carteira pessoal do site; informe as quantidades manualmente. Consulta de saldos on-chain depende do plano da API; a Aave V3 é somente leitura. Use apenas endereços públicos, não informe seed phrase, credenciais ou chaves privadas. Posições da carteira manual, wallet e Aave não são automaticamente somadas, para evitar dupla contagem.

## V12 — Analytics, patrimônio e alertas inteligentes

Painel de patrimônio com composição dos ativos por moeda e estimativa após faturas oficiais conhecidas do mês, sem incluir outras dívidas ou cripto. Fluxo observado é analítico, não saldo bancário conciliado. Gráficos de cripto simulam quantidades atuais de até cinco ativos e mostram cobertura, não histórico de compras e vendas.

A central persistente permite regras de preço e variação diária das nove moedas principais em USD, pausa, exclusão e leitura. Avalia também o menor Health Factor observado nas carteiras Aave configuradas, faturas oficiais, vencimentos, orçamento, aumento de despesas e atualização de bancos. Regras disparam ao observar condição satisfeita e rearmam após recuperação observada; dados ausentes não resolvem alertas. Histórico limitado a 250 registros; regra de mercado limitada a 30 regras. Revisão otimista preserva alterações simultâneas.

Consulta pelo navegador a cada 5 min com sessão ativa; verificação independente diária em UTC via Vercel Cron e CRON_SECRET. Não há garantias de tempo real, entrega ou detecção entre consultas. As notificações do navegador precisam de autorização e aplicativo aberto. Opcionalmente configure ALERT_TELEGRAM_BOT_TOKEN e ALERT_TELEGRAM_CHAT_ID (chat privado individual, usuário já iniciou o bot) como variáveis sensíveis na Vercel. Só se ambos estiverem presentes e válidos o servidor tenta enviar uma mensagem genérica após gravar novos eventos; nenhum valor financeiro, endereço de carteira ou credencial é enviado no texto. Não há retentativa automática após falha de entrega; histórico fica no painel. Não execute ordens pelo aplicativo. Uma futura análise de indicadores deverá identificar fonte, frequência, janela e limitações de cada sinal.

## V13 — Notificações Android (Web Push)
Instale pelo Chrome, abra Alertas inteligentes → Notificações no Android, escolha as categorias, autorize e envie um teste. Até seis dispositivos, revogáveis. Apenas o Chrome/FCM é suportado nesta versão. O VAPID é gerado uma vez na base privada e nunca exibido, exportado ou restaurado por backup do usuário. Endpoints e chaves de assinatura permanecem na base restrita; a tela recebe apenas a chave pública VAPID e identificadores derivados. As mensagens de tela bloqueada são genéricas. Logout tenta revogar o dispositivo local; fechar o aplicativo sem sair permite receber push. Assinaturas expiradas são removidas após resposta 404/410; falhas não são repetidas cegamente.
O protocolo RFC 8291/8292 usa a biblioteca cryptography; o teste RFC 8291 Appendix A valida o ciphertext publicado. Testes mockam o serviço externo, então é necessário confirmar uma entrega no Android real. A aceitação no provedor não equivale à confirmação do recebimento. A V13 migra para Vercel Schedules com alertas no calendário de 15 minutos, jitter Hobby (até 15 min), sincronização bancária diária. CRON_SECRET continua necessário, nenhum plano pago é ativado. A frequência depende da disponibilidade do scheduler, cotas do time e dos provedores, além de rede/permissões do dispositivo. O monitor não garante detectar eventos entre consultas, especialmente liquidação DeFi.

## V15 — Sessão persistente e acesso pelo celular

- Sem novas variáveis nem migração do banco. Sessões da V14 precisam de um login uma vez para receber a credencial de renovação que antes não era armazenada.
- Navegação GET para o documento principal via link externo aceita quando os cabeçalhos do navegador identificam navegação de documento; APIs continuam restritas à origem configurada, sem CORS aberto. POST com Origin ausente/nulo só é aceito com Fetch Metadata same-origin ou, se o navegador antigo não envia Fetch Metadata, um cabeçalho não simples do app (preflight CORS bloqueado), destino de fetch e JSON. O domínio de produção permanece estritamente fixado em APP_ORIGIN.
- Teste de regressão: login, fechamento/reabertura após expiração simulada, rotação, erros transitórios, abertura por link externo, CSRF e logout por dispositivo. Os testes usam Supabase simulado.

### V15 — atualização bancária automática

O Passport atualiza as conexões originais a cada 24 horas; os Items proxy apenas refletem essa coleta (não aceitam atualização forçada por PATCH). O painel aberto consulta mudanças a cada minuto, com verificação da API limitada a uma a cada dois minutos entre dispositivos e coleta de contingência a cada hora. O monitor existente de 15 minutos passa a verificar também os bancos, inclusive com o painel fechado, sem adicionar um agendamento de 15 minutos. O cron diário continua como contingência. A operação depende do agendamento e de CRON_SECRET configurado. A atualização da tela não garante disponibilização instantânea de uma compra pelo banco.

Para receber imediatamente os eventos de atualização publicados pela Pluggy, configure o webhook opcional de eventos item/updated (e item/created, se necessário) no Dashboard da aplicação que emitiu as credenciais. Defina PLUGGY_WEBHOOK_SECRET (segredo de assinatura whsec_...) na Vercel, faça redeploy e aponte o webhook para APP_ORIGIN/api/webhooks/pluggy. O endpoint verifica HMAC, timestamp, clientId e a lista PLUGGY_ITEM_IDS; não aceita dados avulsos do evento e não divulga a base. Erros e conflitos não confirmam o evento; polling e agendamento continuam como contingência. Se a Pluggy não permitir webhooks nesta aplicação, mantenha somente a atualização automática. Nenhum webhook é criado ou habilitado automaticamente pelo projeto.
