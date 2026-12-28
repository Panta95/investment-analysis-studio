# Catalogo delle API

<!-- Generato da tools/docs/api_catalog.py: non modificare a mano. -->

Tutte le operazioni sotto `/api`, raggruppate per area del token dell'assistente. Per
come si usano (autenticazione, errori, revisioni, flussi passo passo) leggere prima la
[guida alle API](api.md). Il file si rigenera con
`backend/.venv/bin/python tools/docs/api_catalog.py`; `test_api_catalog` fallisce se non
è aggiornato.

Per ogni operazione: tipo per il token (lettura, scrittura, cancellazione), descrizione
quando la rotta ne ha una, parametri di query, intestazioni, campi del corpo (`*` =
obbligatorio, `?` = può essere `null`) e modello della risposta. I modelli annidati
sono indicati per nome: la loro forma completa è nei componenti dell'OpenAPI
(`GET /openapi.json`) o in `backend/app/schemas/`.

## Patrimonio (`patrimonio`, 67 operazioni)

### `/api/accounts`

- **`GET /api/accounts`** · lettura (List Accounts Endpoint).
  - Risposta: `AccountListResponse`
- **`POST /api/accounts`** · scrittura (Create Account Endpoint).
  - Corpo `AccountCreateRequest`: `fee_fixed` number, `fee_pct` number, `fee_min` number, `fee_max` number?, `fractional_shares` boolean, `name`* string, `description` string?, `currency` string, `opening_balance` number, `interest_rate` number?, `interest_frequency` monthly|quarterly|semiannual|annual?, `interest_tax_rate` number, `interest_start_date` date?, `parent_account_id` string?, `stamp_duty_period` none|quarterly|semiannual|annual, `stamp_duty_fixed` number
  - Risposta: `AccountSummary`
- **`GET /api/accounts/currency-holding`** · lettura. La giacenza in valuta anno per anno, contro la soglia dell'art. 67 TUIR.
  - Risposta: `CurrencyHoldingResponse`
- **`POST /api/accounts/transfers`** · scrittura (Create Transfer Endpoint).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `TransferRequest`: `from_account_id`* string, `to_account_id`* string, `movement_date`* date, `amount`* number, `target_amount` number?, `description` string?
  - Risposta: `TransferResponse`
- **`DELETE /api/accounts/transfers/{transfer_group}`** · cancellazione (Delete Transfer Endpoint).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
- **`GET /api/accounts/{account_id}`** · lettura (Get Account Endpoint).
  - Risposta: `AccountSummary`
- **`PATCH /api/accounts/{account_id}`** · scrittura (Update Account Endpoint).
  - Corpo `AccountUpdateRequest`: `fee_fixed` number, `fee_pct` number, `fee_min` number, `fee_max` number?, `fractional_shares` boolean, `name` string?, `description` string?, `currency` string?, `opening_balance` number?, `interest_rate` number?, `interest_frequency` monthly|quarterly|semiannual|annual?, `interest_tax_rate` number?, `interest_start_date` date?, `stamp_duty_period` none|quarterly|semiannual|annual?, `stamp_duty_fixed` number?
  - Risposta: `AccountSummary`
- **`DELETE /api/accounts/{account_id}`** · cancellazione (Delete Account Endpoint).
- **`GET /api/accounts/{account_id}/balance-history`** · lettura. Il saldo del conto nel tempo, per il grafico sopra i movimenti.
  - Query: `date_from` date?
  - Risposta: `BalanceHistoryResponse`
- **`GET /api/accounts/{account_id}/history`** · lettura (Account History Endpoint).
  - Query: `start` date?, `end` date?, `benchmark_card_id` string?, `benchmark_portfolio_id` string?, `include_accounts` boolean
  - Risposta: `PortfolioHistory`
- **`POST /api/accounts/{account_id}/interest-dismissals`** · scrittura (Dismiss Interest Endpoint).
  - Corpo `InterestDismissRequest`: `period_end`* date
- **`GET /api/accounts/{account_id}/interest-suggestions`** · lettura (Interest Suggestions Endpoint).
  - Risposta: `InterestSuggestionsResponse`
- **`GET /api/accounts/{account_id}/movements`** · lettura (List Movements Endpoint).
  - Query: `limit` integer, `offset` integer, `query` string?, `category` string?, `date_from` date?, `date_to` date?, `origin` transaction|tax|transfer|manual?
  - Risposta: `MovementListResponse`
- **`POST /api/accounts/{account_id}/movements`** · scrittura (Create Movement Endpoint).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `MovementCreateRequest`: `movement_date`* date, `amount`* number, `tax` number, `category` string?, `description` string?
  - Risposta: `Movement`
- **`GET /api/accounts/{account_id}/movements/export`** · lettura (Export Movements Endpoint).
  - Query: `query` string?, `category` string?, `date_from` date?, `date_to` date?, `origin` transaction|tax|transfer|manual?
- **`PATCH /api/accounts/{account_id}/movements/{movement_id}`** · scrittura (Update Movement Endpoint).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `MovementUpdateRequest`: `movement_date` date?, `amount` number?, `tax` number?, `category` string?, `description` string?
  - Risposta: `Movement`
- **`DELETE /api/accounts/{account_id}/movements/{movement_id}`** · cancellazione (Delete Movement Endpoint).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
- **`GET /api/accounts/{account_id}/overview`** · lettura. Quanto hai presso questo intermediario: liquidita' del conto piu' i portafogli che ci stanno appoggiati. E' un gruppo implicito, i cui membri li decide il conto.
  - Query: `include_accounts` boolean
  - Risposta: `WealthOverview`
- **`GET /api/accounts/{account_id}/upcoming-charges`** · lettura. I prossimi addebiti del conto: imposte calcolate dallo zainetto e bollo stimato sul controvalore dei portafogli collegati, contro il saldo di oggi.
  - Risposta: `UpcomingChargesResponse`

### `/api/activity`

- **`GET /api/activity`** · lettura. I download in corso: le schede sono condivise, li vede chiunque sia entrato.
  - Risposta: `DownloadActivityResponse`

### `/api/cashflow`

- **`GET /api/cashflow`** · lettura (Cashflow Endpoint).
  - Query: `date_from`* date, `date_to`* date, `account_id` string?
  - Risposta: `CashflowOverview`

### `/api/export`

- **`GET /api/export/json`** · lettura. Il backup logico per-utente: tutto cio' che e' stato scritto a mano.

### `/api/history`

- **`GET /api/history`** · lettura (Get History).
  - Risposta: `HistoryState`
- **`POST /api/history/clear`** · scrittura (Clear History).
  - Intestazioni: `Idempotency-Key`*
  - Corpo `HistoryClearRequest`: `expected_revision`* integer
  - Risposta: `HistoryMutationResponse`
- **`POST /api/history/redo`** · cancellazione (Redo History).
  - Intestazioni: `Idempotency-Key`*
  - Corpo `HistoryCommandRequest`: `expected_revision`* integer, `action_id`* uuid
  - Risposta: `HistoryMutationResponse`
- **`POST /api/history/undo`** · cancellazione (Undo History).
  - Intestazioni: `Idempotency-Key`*
  - Corpo `HistoryCommandRequest`: `expected_revision`* integer, `action_id`* uuid
  - Risposta: `HistoryMutationResponse`

### `/api/models`

- **`GET /api/models/overview`** · lettura. Obiettivi con lo stato dei portafogli collegati e modelli per l'analisi con categorie, un anno e usi: l'elenco della sezione Modelli.
  - Risposta: `object`
- **`GET /api/models/{portfolio_id}/usage`** · lettura. Dove e' usato un modello: analisi, Laboratorio, benchmark, obiettivo.
  - Risposta: `object`

### `/api/movement-categories`

- **`GET /api/movement-categories`** · lettura. Le categorie dei movimenti, con il loro verso.
  - Risposta: `MovementCategoryListResponse`

### `/api/portfolio-groups`

- **`GET /api/portfolio-groups`** · lettura (List Portfolio Groups Endpoint).
  - Risposta: `PortfolioGroupListResponse`
- **`POST /api/portfolio-groups`** · scrittura (Create Portfolio Group Endpoint).
  - Corpo `PortfolioGroupCreate`: `name`* string, `description` string?, `portfolio_ids` [string]
  - Risposta: `PortfolioGroup`
- **`GET /api/portfolio-groups/{group_id}`** · lettura (Get Portfolio Group Endpoint).
  - Risposta: `PortfolioGroup`
- **`PATCH /api/portfolio-groups/{group_id}`** · scrittura (Update Portfolio Group Endpoint).
  - Corpo `PortfolioGroupUpdate`: `name` string?, `description` string?, `portfolio_ids` [string]?
  - Risposta: `PortfolioGroup`
- **`DELETE /api/portfolio-groups/{group_id}`** · cancellazione (Delete Portfolio Group Endpoint).
- **`GET /api/portfolio-groups/{group_id}/history`** · lettura (Portfolio Group History Endpoint).
  - Query: `start` date?, `end` date?, `benchmark_card_id` string?, `benchmark_portfolio_id` string?, `include_accounts` boolean
  - Risposta: `PortfolioHistory`
- **`GET /api/portfolio-groups/{group_id}/overview`** · lettura (Portfolio Group Overview Endpoint).
  - Query: `include_accounts` boolean
  - Risposta: `WealthOverview`

### `/api/portfolios`

- **`GET /api/portfolios`** · lettura (List Portfolios Endpoint).
  - Query: `kind` portfolio|benchmark|real?
  - Risposta: `PortfolioListResponse`
- **`POST /api/portfolios`** · scrittura (Create Portfolio Endpoint).
  - Corpo `PortfolioCreateRequest`: `construction_mode` instruments|categories, `categories` [ModelCategory], `category_sort` manual|weight, `position_sort` manual|weight, `name`* string, `description` string?, `kind` portfolio|benchmark|real, `allocation_mode` shares|weight, `rebalancing` none|daily|monthly|quarterly|yearly, `account_id` string?, `target_amount` number?, `positions` [PortfolioPositionInput]
  - Risposta: `PortfolioDetail`
- **`GET /api/portfolios/{portfolio_id}`** · lettura (Get Portfolio Endpoint).
  - Risposta: `PortfolioDetail`
- **`PATCH /api/portfolios/{portfolio_id}`** · scrittura (Update Portfolio Endpoint).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `PortfolioUpdateRequest`: `construction_mode` instruments|categories?, `categories` [ModelCategory]?, `category_sort` manual|weight?, `position_sort` manual|weight?, `name` string?, `description` string?, `kind` portfolio|benchmark|real?, `allocation_mode` shares|weight?, `rebalancing` none|daily|monthly|quarterly|yearly?, `account_id` string?, `benchmark_card_id` string?, `benchmark_portfolio_id` string?, `model_portfolio_id` string?, `target_model_id` string?, `pac_amount` number?, `target_amount` number?, `positions` [PortfolioPositionInput]?
  - Risposta: `PortfolioDetail`
- **`DELETE /api/portfolios/{portfolio_id}`** · cancellazione (Delete Portfolio Endpoint).
- **`GET /api/portfolios/{portfolio_id}/accrued-interest`** · lettura. Il rateo proposto per un'operazione che non e' ancora stata registrata.
  - Query: `card_id`* string, `trade_date`* date, `quantity`* number
  - Risposta: `AccruedInterestPreview?`
- **`GET /api/portfolios/{portfolio_id}/attribution`** · lettura (Portfolio Attribution Endpoint).
  - Risposta: `PortfolioAttribution`
- **`GET /api/portfolios/{portfolio_id}/backtest`** · lettura. Come sarebbe andato un modello negli ultimi anni, ricostruito con i prezzi.
  - Query: `years` integer
  - Risposta: `object`
- **`GET /api/portfolios/{portfolio_id}/bonds/{card_id}`** · lettura. Rendimento a scadenza di ogni acquisto e della posizione. Sola lettura.
  - Risposta: `BondAnalysis`
- **`POST /api/portfolios/{portfolio_id}/bonds/{card_id}/sale-preview`** · lettura. Plus o minus di una vendita prima della scadenza. Non registra niente.
  - Corpo `BondSaleRequest`: `quantity`* number, `price`* number, `trade_date`* date, `fees` number
  - Risposta: `BondSalePreview`
- **`GET /api/portfolios/{portfolio_id}/composition`** · lettura (Portfolio Composition Endpoint).
  - Query: `companies_limit` integer
  - Risposta: `PortfolioComposition`
- **`GET /api/portfolios/{portfolio_id}/contribution`** · lettura (Portfolio Contribution Endpoint).
  - Query: `start` date?, `end` date?
  - Risposta: `PortfolioContribution`
- **`GET /api/portfolios/{portfolio_id}/coupon-suggestions`** · lettura (Coupon Suggestions Endpoint).
  - Risposta: `CouponSuggestionsResponse`
- **`POST /api/portfolios/{portfolio_id}/coupon-suggestions/dismiss`** · scrittura (Dismiss Coupon Endpoint).
  - Corpo `CouponDismissRequest`: `card_id`* string, `coupon_date`* date
- **`GET /api/portfolios/{portfolio_id}/entry-plan`** · lettura (Portfolio Entry Plan Endpoint).
  - Query: `amount` number?, `instalments` integer?, `months` integer, `buy_with` [string]
  - Risposta: `PortfolioEntryPlan`
- **`GET /api/portfolios/{portfolio_id}/history`** · lettura (Portfolio History Endpoint).
  - Query: `start` date?, `end` date?, `benchmark_card_id` string?, `benchmark_portfolio_id` string?
  - Risposta: `PortfolioHistory`
- **`GET /api/portfolios/{portfolio_id}/organization`** · lettura (Portfolio Organization Endpoint).
  - Risposta: `PortfolioOrganization`
- **`PATCH /api/portfolios/{portfolio_id}/organization`** · scrittura (Update Portfolio Organization Endpoint).
  - Corpo `OrganizationUpdate`: `assignments` {str: equity|bonds|balanced|certificates|diversifiers|commodities|tactical|cash}, `group_assignments` {str: equity|bonds|balanced|certificates|diversifiers|commodities|tactical|cash}, `group_order` [string], `category_sort` manual|weight, `position_sort` desc|asc|name, `expected_revision`* integer
  - Risposta: `PortfolioOrganization`
- **`GET /api/portfolios/{portfolio_id}/performance`** · lettura (Portfolio Performance Endpoint).
  - Risposta: `PortfolioPerformance`
- **`GET /api/portfolios/{portfolio_id}/rebalance`** · lettura (Portfolio Rebalance Endpoint).
  - Query: `contribution` number, `mode` full|buy_only, `tolerance_pct` number, `whole_quantities` boolean, `model_bands` boolean, `buy_with` [string], `sell_with` [string]
  - Risposta: `PortfolioRebalance`
- **`POST /api/portfolios/{portfolio_id}/regression`** · lettura (Portfolio Regression Endpoint).
  - Corpo `RegressionRequest`: `benchmark_card_id` string?, `benchmark_portfolio_id` string?, `start` date?, `end` date?, `frequency` monthly|weekly, `rolling_window` integer, `risk_free_series_id` string?, `risk_free_revision_id` string?
  - Risposta: `PortfolioRegression`
- **`GET /api/portfolios/{portfolio_id}/transactions`** · lettura (List Transactions Endpoint).
  - Query: `query` string?, `card_id` string?, `transaction_type` buy|sell|redemption|dividend|split|transfer_in?, `date_from` date?, `date_to` date?
  - Risposta: `TransactionListResponse`
- **`POST /api/portfolios/{portfolio_id}/transactions`** · scrittura (Create Transaction Endpoint).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `TransactionCreateRequest`: `card_id`* string, `type`* buy|sell|redemption|dividend|split|transfer_in, `trade_date`* date, `quantity` number?, `price` number?, `amount` number?, `split_ratio` number?, `accrued_interest` number, `fees` number, `fees_currency` string, `tax` number, `tax_source` unknown|document|manual|legacy, `tax_currency` string, `fx_rate` number, `settlement_currency` string, `taxable_share` number?, `generated_loss` number?, `note` string?
  - Risposta: `Transaction`
- **`GET /api/portfolios/{portfolio_id}/transactions/export`** · lettura (Export Transactions Endpoint).
  - Query: `query` string?, `card_id` string?, `transaction_type` buy|sell|redemption|dividend|split|transfer_in?, `date_from` date?, `date_to` date?
- **`PATCH /api/portfolios/{portfolio_id}/transactions/{transaction_id}`** · scrittura (Update Transaction Endpoint).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `TransactionUpdateRequest`: `card_id` string?, `type` buy|sell|redemption|dividend|split|transfer_in?, `trade_date` date?, `quantity` number?, `price` number?, `amount` number?, `split_ratio` number?, `accrued_interest` number?, `fees` number?, `fees_currency` string?, `tax` number?, `tax_source` unknown|document|manual|legacy?, `tax_currency` string?, `fx_rate` number?, `settlement_currency` string?, `taxable_share` number?, `generated_loss` number?, `note` string?
  - Risposta: `Transaction`
- **`DELETE /api/portfolios/{portfolio_id}/transactions/{transaction_id}`** · cancellazione (Delete Transaction Endpoint).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`

### `/api/real-portfolios`

- **`GET /api/real-portfolios/overview`** · lettura. Le card dell'elenco dei portafogli: valore, un anno e le cose da fare.
  - Risposta: `object`
- **`GET /api/real-portfolios/transactions/export`** · lettura (Export All Transactions Endpoint).

### `/api/reminders`

- **`GET /api/reminders`** · lettura. Cosa c'e' da fare: cedole e interessi da registrare, prezzi fermi.
  - Risposta: `ReminderListResponse`

### `/api/wealth`

- **`GET /api/wealth/history`** · lettura (Wealth History Endpoint).
  - Query: `start` date?, `end` date?, `benchmark_card_id` string?, `benchmark_portfolio_id` string?, `include_accounts` boolean, `include_crypto` boolean
  - Risposta: `PortfolioHistory`
- **`GET /api/wealth/overview`** · lettura (Wealth Overview Endpoint).
  - Query: `include_accounts` boolean, `include_crypto` boolean, `include_composition` boolean
  - Risposta: `WealthOverview`

## Import (`import`, 15 operazioni)

### `/api/import-documents`

- **`DELETE /api/import-documents`** · cancellazione (Clear Documents).
- **`GET /api/import-documents/{document_id}`** · lettura. L'originale da scaricare; con inline=true un PDF si apre nel visore.
  - Query: `inline` boolean
- **`DELETE /api/import-documents/{document_id}`** · cancellazione (Delete Document).

### `/api/import-rows`

- **`PATCH /api/import-rows/{row_id}`** · scrittura (Edit).
  - Corpo `ImportRowEdit`: `version`* integer, `fields` TransactionUpdateRequest, `target_id` string?, `source_row_id` string?, `source_version` integer?, `resolution` pdf|manual?, `decision` ImportDecision?, `preview_token` string?
- **`DELETE /api/import-rows/{row_id}`** · scrittura (Delete Row).
  - Query: `version`* integer

### `/api/imports`

- **`GET /api/imports/{batch_id}`** · lettura (Preview).
- **`DELETE /api/imports/{batch_id}`** · scrittura (Delete Batch).
- **`POST /api/imports/{batch_id}/aggregate`** · scrittura (Aggregate).
  - Corpo `ImportAggregate`: `rows`* [ImportCommitRow], `preview_token`* string
- **`POST /api/imports/{batch_id}/aggregate-orders`** · scrittura. Somma tutti gli ordini sommabili della bozza, ognuno con le sue contabili.
  - Corpo `ImportAggregateOrders`: `preview_token`* string
- **`POST /api/imports/{batch_id}/commit`** · scrittura (Commit).
  - Intestazioni: `Idempotency-Key`*, `X-History-Revision`*
  - Corpo `ImportCommit`: `rows`* [ImportCommitRow], `preview_token`* string

### `/api/portfolios`

- **`GET /api/portfolios/{portfolio_id}/import-settings`** · lettura (Import Settings).
- **`PUT /api/portfolios/{portfolio_id}/import-settings`** · scrittura (Update Import Settings).
  - Corpo `ImportSettings`: `ignore_internal_transfers`* boolean
- **`GET /api/portfolios/{portfolio_id}/imports`** · lettura (Batches).
- **`POST /api/portfolios/{portfolio_id}/imports`** · scrittura (Upload).
  - Corpo `app__schemas__broker_imports__ImportUpload`: `filename`* string, `content_base64`* string, `batch_id` string?, `as_new_part` boolean, `upload_id` uuid?
- **`DELETE /api/portfolios/{portfolio_id}/imports`** · scrittura (Clear Imports).

## Strumenti (`strumenti`, 45 operazioni)

### `/api/cards`

- **`GET /api/cards`** · lettura (List Instrument Cards Endpoint).
  - Query: `query` string?, `issuer` string?, `status` draft|active|needs_review|archived?, `instrument_type` etf|fund|stock|bond|index|certificate?, `limit` integer, `offset` integer
  - Risposta: `InstrumentCardListResponse`
- **`POST /api/cards`** · scrittura (Create Instrument Card).
  - Corpo `InstrumentCardCreateRequest`: `holdings_download_policy` enabled|paused|not_applicable, `canonical_symbol` string?, `yahoo_symbol` string?, `isin` string?, `morningstar_security_id` string?, `morningstar_performance_id` string?, `morningstar_fund_id` string?, `morningstar_master_portfolio_id` string?, `morningstar_universe` string?, `name` string?, `issuer` string?, `domicile` string?, `currency` string?, `exchange` string?, `quote_type` string?, `asset_class` string?, `expense_ratio` number?, `distribution_policy` string?, `total_return` boolean?, `description` string?, `sector` string?, `country` string?, `maturity_date` string?, `coupon_rate` number?, `coupon_frequency` annual|semiannual|quarterly?, `issuer_type` government|supranational|corporate?, `redemption_price` number?, `issue_date` string?, `issue_price` number?, `fixed_yield` number?, `default_category` equity|bonds|balanced|certificates|diversifiers|commodities|tactical|cash?, `min_lot` number?, `day_count_convention` string?, `quotation_mode` clean|dirty?, `bond_structure` string?, `underlying` string?, `certificate_type` string?, `certificate_class` string?, `capital_barrier_pct` number?, `nominal_value` number?, `strike` number?, `autocallable` boolean?, `first_trading_date` string?, `last_trading_date` string?, `listing_market` string?, `provider_source` string?, `notes` string?, `price_provider` yahoo|morningstar|borsaitaliana?, `primary_identifier`* string, `primary_identifier_type` isin|ticker|name|unknown, `instrument_type` etf|fund|stock|bond|index|certificate, `morningstar_item_range` integer, `status` draft|active|needs_review|archived, `raw_sources` object, `links` [InstrumentLinkInput], `allow_additional_listing` boolean
  - Risposta: `InstrumentCardDetail`
- **`POST /api/cards/conflict-check`** · lettura (Check Instrument Card Conflict).
  - Corpo `InstrumentCardConflictCheckRequest`: `instrument_type` etf|fund|stock|bond|index|certificate, `isin` string?, `morningstar_security_id` string?, `yahoo_symbol` string?, `canonical_symbol` string?, `exchange` string?, `currency` string?
  - Risposta: `InstrumentCardConflictCheckResponse`
- **`GET /api/cards/overview`** · lettura. Tutte le schede, archiviate comprese, con prezzo, un anno e le cose da controllare: l'elenco filtra e raggruppa nel browser, senza paginare.
  - Risposta: `InstrumentCardOverviewResponse`
- **`POST /api/cards/preview`** · lettura (Preview Instrument Card).
  - Corpo `InstrumentCardPreviewRequest`: `identifier`* string, `instrument_type` etf|fund|bond|certificate, `selected_result` InstrumentSearchResult?, `include_issuer_links` boolean, `manual_fields` object
  - Risposta: `InstrumentCardPreviewResponse`
- **`GET /api/cards/search`** · lettura (Search Instrument Cards).
  - Query: `q`* string, `limit` integer
  - Risposta: `InstrumentSearchResponse`
- **`GET /api/cards/{card_id}`** · lettura (Get Instrument Card Endpoint).
  - Risposta: `InstrumentCardDetail`
- **`PATCH /api/cards/{card_id}`** · scrittura (Update Instrument Card Endpoint).
  - Corpo `InstrumentCardUpdateRequest`: `holdings_download_policy` enabled|paused|not_applicable, `canonical_symbol` string?, `yahoo_symbol` string?, `isin` string?, `morningstar_security_id` string?, `morningstar_performance_id` string?, `morningstar_fund_id` string?, `morningstar_master_portfolio_id` string?, `morningstar_universe` string?, `name` string?, `issuer` string?, `domicile` string?, `currency` string?, `exchange` string?, `quote_type` string?, `asset_class` string?, `expense_ratio` number?, `distribution_policy` string?, `total_return` boolean?, `description` string?, `sector` string?, `country` string?, `maturity_date` string?, `coupon_rate` number?, `coupon_frequency` annual|semiannual|quarterly?, `issuer_type` government|supranational|corporate?, `redemption_price` number?, `issue_date` string?, `issue_price` number?, `fixed_yield` number?, `default_category` equity|bonds|balanced|certificates|diversifiers|commodities|tactical|cash?, `min_lot` number?, `day_count_convention` string?, `quotation_mode` clean|dirty?, `bond_structure` string?, `underlying` string?, `certificate_type` string?, `certificate_class` string?, `capital_barrier_pct` number?, `nominal_value` number?, `strike` number?, `autocallable` boolean?, `first_trading_date` string?, `last_trading_date` string?, `listing_market` string?, `provider_source` string?, `notes` string?, `primary_identifier` string?, `primary_identifier_type` isin|ticker|name|unknown?, `instrument_type` etf|fund|stock|bond|index|certificate?, `morningstar_item_range` integer?, `status` draft|active|needs_review|archived?, `raw_sources` object?, `links` [InstrumentLinkInput]?
  - Risposta: `InstrumentCardDetail`
- **`DELETE /api/cards/{card_id}`** · cancellazione (Delete Instrument Card Endpoint).
  - Intestazioni: `X-Card-Preview-Token`
- **`POST /api/cards/{card_id}/deletion-preview`** · lettura (Card Deletion Preview).
- **`PUT /api/cards/{card_id}/exposure`** · scrittura (Save Exposure Override Endpoint).
  - Corpo `ExposureOverrideRequest`: `equity` number, `bond` number, `cash` number, `gold` number, `commodity` number, `other` number, `notes` string?
  - Risposta: `InstrumentCardDetail`
- **`DELETE /api/cards/{card_id}/exposure`** · cancellazione (Clear Exposure Override Endpoint).
  - Risposta: `InstrumentCardDetail`
- **`POST /api/cards/{card_id}/holdings/refresh`** · scrittura (Refresh Holdings Endpoint).
  - Corpo `HoldingRefreshRequest`: `source_type` morningstar|manual_csv|openbb|issuer|sec|alpha_vantage, `provider` string?, `symbol` string?, `item_range` integer?, `download_url` string?, `csv_text` string?, `file_name` string?, `limit` integer, `set_as_selected` boolean
  - Risposta: `HoldingSnapshot`
- **`GET /api/cards/{card_id}/holdings/snapshots`** · lettura (List Holding Snapshots Endpoint).
  - Risposta: `HoldingSnapshotListResponse`
- **`GET /api/cards/{card_id}/holdings/snapshots/{snapshot_id}`** · lettura (Get Holding Snapshot Endpoint).
  - Risposta: `HoldingSnapshot`
- **`POST /api/cards/{card_id}/holdings/snapshots/{snapshot_id}/select`** · scrittura (Select Holding Snapshot Endpoint).
  - Risposta: `HoldingSnapshot`
- **`GET /api/cards/{card_id}/market`** · lettura. Quotazione, rendimenti, rischio e cose da controllare per la Panoramica; per un'obbligazione anche rendimento a scadenza, rateo e cedole.
  - Risposta: `object`
- **`POST /api/cards/{card_id}/metadata/refresh`** · scrittura (Refresh Instrument Card Metadata Endpoint).
  - Risposta: `InstrumentCardDetail`
- **`GET /api/cards/{card_id}/position`** · lettura. La tua posizione nello strumento, sommata sui tuoi portafogli reali.
  - Risposta: `object`
- **`POST /api/cards/{card_id}/prices/exclusions`** · scrittura (Add Price Exclusion Endpoint).
  - Corpo `PriceExclusionRequest`: `provider`* string, `trade_date`* date, `reason` string?
  - Risposta: `PriceExclusionResponse`
- **`DELETE /api/cards/{card_id}/prices/exclusions/{provider}/{trade_date}`** · cancellazione (Remove Price Exclusion Endpoint).
  - Risposta: `PriceExclusionResponse`
- **`POST /api/cards/{card_id}/prices/manual`** · scrittura (Add Manual Price Endpoint).
  - Corpo `ManualPriceRequest`: `trade_date`* date, `price`* number, `note` string?
  - Risposta: `ManualPriceResponse`
- **`DELETE /api/cards/{card_id}/prices/manual/{trade_date}`** · cancellazione (Delete Manual Price Endpoint).
- **`POST /api/cards/{card_id}/prices/refresh`** · scrittura (Refresh Instrument Card Prices Endpoint).
  - Query: `force` boolean
  - Risposta: `PriceRefreshResponse`
- **`GET /api/cards/{card_id}/prices/series`** · lettura (Card Price Series Endpoint).
  - Query: `provider` string?
  - Risposta: `PriceSeriesResponse`
- **`GET /api/cards/{card_id}/prices/sources`** · lettura. Le fonti dei prezzi della scheda nell'ordine di lettura, con quella in uso.
  - Risposta: `object`
- **`GET /api/cards/{card_id}/private-note`** · lettura (Get Private Note).
  - Risposta: `PrivateCardNote`
- **`PUT /api/cards/{card_id}/private-note`** · scrittura (Save Private Note).
  - Corpo `PrivateCardNote`: `note` string
  - Risposta: `PrivateCardNote`
- **`GET /api/cards/{card_id}/quote`** · lettura (Instrument Card Quote Endpoint).
  - Risposta: `QuoteResult`
- **`POST /api/cards/{card_id}/replacement`** · scrittura (Card Replacement).
  - Intestazioni: `Idempotency-Key`*, `X-History-Revision`
  - Corpo `ListingReplacementRequest`: `preview_token`* string
- **`POST /api/cards/{card_id}/replacement-preview`** · lettura (Card Replacement Preview).
  - Corpo `ListingReplacementPreviewRequest`: `target_id`* string
- **`GET /api/cards/{card_id}/trade-history`** · lettura (Card Trade History Endpoint).
  - Query: `portfolio_id` string?, `start` date?, `end` date?, `in_eur` boolean, `all_history` boolean
  - Risposta: `TradeTimingResponse`
- **`GET /api/cards/{card_id}/usage`** · lettura (Card Usage Endpoint).

### `/api/fx`

- **`GET /api/fx/rates`** · lettura (Fx Rates).
  - Risposta: `FxRatesResponse`
- **`POST /api/fx/rates/refresh`** · scrittura (Fx Rates Refresh).
  - Corpo `FxRefreshRequest`: `currencies` [string]
  - Risposta: `FxRefreshResponse`

### `/api/instruments`

- **`GET /api/instruments/equity-isin`** · lettura. ISIN di un'azione dal ticker Yahoo, risolto via screener Morningstar.
  - Query: `ticker`* string, `name` string?
  - Risposta: `EquityIsinResponse`
- **`POST /api/instruments/holdings/compare`** · lettura (Compare Holdings Endpoint).
  - Corpo `HoldingsCompareRequest`: `card_ids`* [string]
  - Risposta: `HoldingsComparison`
- **`POST /api/instruments/max-start`** · lettura (Resolve Max Start).
  - Corpo `MaxStartRequest`: `instruments` [AnalysisInstrumentInput], `portfolios` [AnalysisPortfolioInput], `end_date`* date, `strategy` oldest|newest
  - Risposta: `MaxStartResponse`
- **`GET /api/instruments/prices/coverage`** · lettura (Price Coverage).
  - Query: `symbol`* string, `provider` yahoo|morningstar|borsaitaliana|manual|computed, `card_id` string?
  - Risposta: `PriceCoverageResponse`
- **`GET /api/instruments/search`** · lettura (Search Instruments).
  - Query: `q`* string, `provider` yahoo|morningstar|borsaitaliana, `limit` integer
  - Risposta: `SearchResponse`

### `/api/portfolios`

- **`POST /api/portfolios/{portfolio_id}/prices/refresh`** · scrittura (Refresh Portfolio Prices Endpoint).
  - Query: `force` boolean
  - Risposta: `PortfolioPricesRefreshResponse`

### `/api/refresh`

- **`POST /api/refresh`** · scrittura. Aggiorna cio' che lo scope descrive, raccontandolo mentre lo fa.
  - Corpo `RefreshRequest`: `scope`* RefreshScope, `targets` [history|quotes|fx|holdings], `force` boolean

### `/api/watchlists`

- **`GET /api/watchlists`** · lettura (List Watchlists Endpoint).
  - Risposta: `WatchlistListResponse`
- **`POST /api/watchlists`** · scrittura (Save Watchlist Endpoint).
  - Corpo `WatchlistSaveRequest`: `name`* string, `payload` object
  - Risposta: `Watchlist`
- **`DELETE /api/watchlists/{watchlist_id}`** · cancellazione (Delete Watchlist Endpoint).

## Analisi (`analisi`, 54 operazioni)

### `/api/analysis`

- **`POST /api/analysis/compare`** · lettura (Compare Analysis).
  - Corpo `AnalysisRequest`: `instruments` [AnalysisInstrumentInput], `portfolios` [AnalysisPortfolioInput], `start_date`* date, `end_date`* date, `rolling_window_value` integer, `rolling_window_unit` day|month|year, `rolling_window_position` start|end, `risk_free_rate` number?, `currency_mode` eur|native
  - Risposta: `AnalysisResponse`

### `/api/cma`

- **`GET /api/cma`** · lettura (Catalog).
- **`POST /api/cma/import`** · scrittura (Import Confirm).
  - Corpo `CmaImport`: `filename`* string, `content_base64`* string, `as_of`* date, `source_url` string, `sheet` string?, `columns` {str: string}, `preview_token` string?
- **`POST /api/cma/import/inspect`** · lettura (Inspect).
  - Corpo `CmaImport`: `filename`* string, `content_base64`* string, `as_of`* date, `source_url` string, `sheet` string?, `columns` {str: string}, `preview_token` string?
- **`POST /api/cma/import/preview`** · lettura (Import Preview).
  - Corpo `CmaImport`: `filename`* string, `content_base64`* string, `as_of`* date, `source_url` string, `sheet` string?, `columns` {str: string}, `preview_token` string?
- **`GET /api/cma/{identifier}`** · lettura (Edition).

### `/api/construction`

- **`GET /api/construction/defaults`** · lettura (Defaults).
  - Query: `edition_id`* string
- **`GET /api/construction/mappings`** · lettura (Mappings).
  - Query: `edition_id`* string
- **`POST /api/construction/mappings`** · scrittura (Save Mapping).
  - Corpo `MappingInput`: `edition_id`* string, `card_id`* string, `exposures`* [ExposureWeight], `annual_cost_pct` number?, `gold_tracker` boolean, `confirmed`* True, `notes` string, `expected_revision` integer
- **`POST /api/construction/models`** · scrittura (Create Model).
  - Corpo `ModelFromAllocation`: `configuration`* ConstructionConfig, `allocation_id`* string, `name`* string, `request_id`* string
- **`GET /api/construction/models/{identifier}`** · lettura (Import Model).
- **`POST /api/construction/preview`** · lettura (Preview).
  - Corpo `ConstructionConfig`: `edition_id`* string, `capital` number, `years` integer, `rebalancing` yearly|monthly|none, `seed` integer, `allocations`* [Allocation], `scenarios`* [Scenario]
- **`GET /api/construction/projects`** · lettura (Projects).
- **`POST /api/construction/projects`** · scrittura (Save Project).
  - Corpo `ProjectInput`: `name`* string, `configuration`* ConstructionConfig, `expected_revision` integer
- **`GET /api/construction/projects/{identifier}`** · lettura (Project).
- **`PUT /api/construction/projects/{identifier}`** · scrittura (Update Project).
  - Corpo `ProjectInput`: `name`* string, `configuration`* ConstructionConfig, `expected_revision` integer
- **`DELETE /api/construction/projects/{identifier}`** · cancellazione (Delete Project).
  - Query: `expected_revision`* integer
- **`GET /api/construction/runs`** · lettura (Runs).
- **`POST /api/construction/runs`** · scrittura (Start).
  - Corpo `RunInput`: `configuration`* ConstructionConfig, `project_id` string?, `preview_token`* string, `accept_corrections` boolean
- **`GET /api/construction/runs/{identifier}`** · lettura (Run).
- **`DELETE /api/construction/runs/{identifier}`** · cancellazione (Delete Run).
- **`POST /api/construction/runs/{identifier}/cancel`** · scrittura (Cancel).
- **`GET /api/construction/runs/{identifier}/export`** · lettura (Export).
  - Query: `format` string

### `/api/equivalent-groups`

- **`GET /api/equivalent-groups`** · lettura (List Equivalent Groups).
  - Risposta: `[EquivalentGroup]`
- **`POST /api/equivalent-groups`** · scrittura (Create Equivalent Group).
  - Corpo `EquivalentGroupValues`: `name`* string, `card_ids`* [string]
  - Risposta: `EquivalentGroup`
- **`GET /api/equivalent-groups/{group_id}`** · lettura (Get Equivalent Group).
  - Risposta: `EquivalentGroup`
- **`PUT /api/equivalent-groups/{group_id}`** · scrittura (Update Equivalent Group).
  - Corpo `EquivalentGroupUpdate`: `name`* string, `card_ids`* [string], `expected_revision`* integer
  - Risposta: `EquivalentGroup`
- **`DELETE /api/equivalent-groups/{group_id}`** · cancellazione (Delete Equivalent Group).
  - Query: `expected_revision`* integer

### `/api/factor-analysis`

- **`POST /api/factor-analysis`** · lettura (Analyze Factors).
  - Corpo `FactorAnalysisRequest`: `portfolio_id`* string, `perspective` actual_history|current_composition|model, `model` benchmark|multi_asset|french, `currency` EUR|USD, `frequency` monthly|weekly, `start` date?, `end` date?, `rebalancing` monthly|none, `rolling_window` integer, `factors` [AnalysisFactor], `include_momentum` boolean, `risk_free_series_id` string?, `risk_free_revision_id` string?
  - Risposta: `FactorAnalysisResult`
- **`POST /api/factor-analysis/check`** · lettura. Storia disponibile per la configurazione, prima del calcolo.
  - Corpo `FactorAnalysisRequest`: `portfolio_id`* string, `perspective` actual_history|current_composition|model, `model` benchmark|multi_asset|french, `currency` EUR|USD, `frequency` monthly|weekly, `start` date?, `end` date?, `rebalancing` monthly|none, `rolling_window` integer, `factors` [AnalysisFactor], `include_momentum` boolean, `risk_free_series_id` string?, `risk_free_revision_id` string?
  - Risposta: `FactorHistoryCheck`
- **`GET /api/factor-analysis/configurations`** · lettura (Configurations).
  - Risposta: `[FactorConfiguration]`
- **`POST /api/factor-analysis/configurations`** · scrittura (Create Configuration).
  - Corpo `FactorConfigurationInput`: `name`* string, `configuration`* FactorAnalysisRequest
  - Risposta: `FactorConfiguration`
- **`PUT /api/factor-analysis/configurations/{identifier}`** · scrittura (Replace Configuration).
  - Corpo `FactorConfigurationInput`: `name`* string, `configuration`* FactorAnalysisRequest
  - Risposta: `FactorConfiguration`
- **`DELETE /api/factor-analysis/configurations/{identifier}`** · cancellazione (Remove Configuration).
- **`POST /api/factor-analysis/scenarios`** · lettura (Factor Scenarios).
  - Corpo `FactorScenarioRequest`: `configuration`* FactorAnalysisRequest, `objective_rebalancing` monthly|none, `objective_portfolio_id` string?, `historical` HistoricalSelection, `shock` FactorShock?
  - Risposta: `FactorScenarioResult`

### `/api/factor-series`

- **`GET /api/factor-series`** · lettura (List Factor Series).
  - Risposta: `[FactorSeries]`
- **`POST /api/factor-series/import`** · scrittura (Import Factor Csv).
  - Corpo `FactorImportRequest`: `metadata`* FactorMetadata, `csv_text`* string, `delimiter` ,|;, `decimal_separator` .|,, `series_id` string?, `expected_revision` string?, `preview_digest` string?
  - Risposta: `FactorSeries`
- **`POST /api/factor-series/import/preview`** · lettura (Preview Factor Import).
  - Corpo `FactorImportRequest`: `metadata`* FactorMetadata, `csv_text`* string, `delimiter` ,|;, `decimal_separator` .|,, `series_id` string?, `expected_revision` string?, `preview_digest` string?
  - Risposta: `FactorImportPreview`
- **`GET /api/factor-series/overview`** · lettura (Factor Data Overview).
  - Risposta: `FactorDataOverview`
- **`POST /api/factor-series/providers/{provider}/refresh`** · scrittura (Refresh Factor Provider).
  - Risposta: `FactorRefreshResult`
- **`GET /api/factor-series/{series_id}`** · lettura (Read Factor Series).
  - Query: `revision_id` string?
  - Risposta: `FactorSeriesDetail`
- **`DELETE /api/factor-series/{series_id}`** · cancellazione (Delete Factor Series).

### `/api/portfolio-states`

- **`GET /api/portfolio-states`** · lettura (List States).
  - Risposta: `[PortfolioState]`
- **`POST /api/portfolio-states`** · scrittura (Create State).
  - Corpo `PortfolioStateValues`: `as_of`* date, `note` string?, `cash` number, `rows` [StateRowInput]
  - Risposta: `PortfolioState`
- **`PUT /api/portfolio-states/{state_id}`** · scrittura (Update State).
  - Corpo `PortfolioStateUpdate`: `as_of`* date, `note` string?, `cash` number, `rows` [StateRowInput], `expected_revision`* integer
  - Risposta: `PortfolioState`
- **`DELETE /api/portfolio-states/{state_id}`** · cancellazione (Delete State).
  - Query: `expected_revision`* integer
- **`GET /api/portfolio-states/{state_id}/plan`** · lettura (Plan).
  - Query: `target_model_id` string?, `model_portfolio_id` string?, `contribution` number, `start_date` date?, `buy_months` integer, `buy_cadence` weekly|biweekly|monthly|bimonthly|quarterly, `sell_months` integer, `sell_cadence` weekly|biweekly|monthly|bimonthly|quarterly, `buy_with` [string], `sell_with` [string]
  - Risposta: `TransitionPlan`

### `/api/portfolios`

- **`GET /api/portfolios/{portfolio_id}/target-comparison`** · lettura (Comparison).
  - Risposta: `TargetComparison`
- **`GET /api/portfolios/{portfolio_id}/target-proposal`** · lettura. Un obiettivo dalle posizioni di oggi: non si salva, lo si scrive poi.
  - Risposta: `TargetProposal`

### `/api/target-models`

- **`GET /api/target-models`** · lettura (List Models).
  - Risposta: `[TargetModel]`
- **`POST /api/target-models`** · scrittura (Create Model).
  - Corpo `TargetModelValues`: `name`* string, `description` string?, `categories`* [TargetCategory], `measure` capital|exposure, `leveraged` [TargetInstrument], `target_amount` number?
  - Risposta: `TargetModel`
- **`GET /api/target-models/{model_id}`** · lettura (Get Model).
  - Risposta: `TargetModel`
- **`PUT /api/target-models/{model_id}`** · scrittura (Update Model).
  - Corpo `TargetModelUpdate`: `name`* string, `description` string?, `categories`* [TargetCategory], `measure` capital|exposure, `leveraged` [TargetInstrument], `target_amount` number?, `expected_revision`* integer
  - Risposta: `TargetModel`
- **`DELETE /api/target-models/{model_id}`** · cancellazione (Delete Model).
  - Query: `expected_revision`* integer

## Fisco (`fisco`, 17 operazioni)

### `/api/cards`

- **`GET /api/cards/{card_id}/tax-profile`** · lettura (Instrument Profile).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
- **`PUT /api/cards/{card_id}/tax-profile`** · scrittura (Update Instrument Profile).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `InstrumentTaxProfile`: `expected_revision` integer, `mode` fixed|variable, `kind`* diverse|fund|unsupported, `income_kind` capital|diverse|unsupported, `periods`* [TaxPeriod]

### `/api/portfolios`

- **`POST /api/portfolios/{portfolio_id}/tax-preview`** · lettura (Operation Preview).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `TaxOperationPreview`: `transactions`* [TransactionCreateRequest], `replace_ids` [string], `fiscal_dates` [date?]

### `/api/tax-wallets`

- **`GET /api/tax-wallets`** · lettura (List Wallets).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
- **`POST /api/tax-wallets`** · scrittura (Create Wallet).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `TaxWalletValues`: `name`* string, `portfolio_ids` [string], `snapshots` [TaxSnapshot], `profiles` {str: TaxProfile}, `adjustments` {str: TaxAdjustment}, `confirmed_zero` boolean, `snapshot_mode` baseline|comparison, `account_id` string?
- **`GET /api/tax-wallets/{wallet_id}`** · lettura (Get Wallet).
  - Query: `as_of` date?
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
- **`PUT /api/tax-wallets/{wallet_id}`** · scrittura (Update Wallet).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `TaxWalletUpdate`: `name`* string, `portfolio_ids` [string], `snapshots` [TaxSnapshot], `profiles` {str: TaxProfile}, `adjustments` {str: TaxAdjustment}, `confirmed_zero` boolean, `snapshot_mode` baseline|comparison, `account_id` string?, `expected_revision`* integer
- **`DELETE /api/tax-wallets/{wallet_id}`** · cancellazione (Delete Wallet).
  - Query: `expected_revision`* integer
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
- **`POST /api/tax-wallets/{wallet_id}/activate`** · scrittura (Activate).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `TaxActivation`: `source_fingerprint`* string, `confirmed_zero` boolean, `from_origin` boolean, `account_id`* string
- **`POST /api/tax-wallets/{wallet_id}/activation-preview`** · lettura (Activation Preview).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `TaxActivationPreview`: `confirmed_zero` boolean, `from_origin` boolean, `account_id`* string
- **`POST /api/tax-wallets/{wallet_id}/reconstruct`** · scrittura (Reconstruct).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `ReconstructionRequest`: `as_of`* date, `confirmed_zero` boolean, `from_origin` boolean
- **`GET /api/tax-wallets/{wallet_id}/scenarios`** · lettura (List Scenarios).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
- **`POST /api/tax-wallets/{wallet_id}/scenarios`** · scrittura (Create Scenario).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `ScenarioValues`: `name`* string, `inputs`* SimulationRequest, `source_fingerprint`* string
- **`PUT /api/tax-wallets/{wallet_id}/scenarios/{scenario_id}`** · scrittura (Update Scenario).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `ScenarioUpdate`: `name`* string, `inputs`* SimulationRequest, `source_fingerprint`* string, `expected_revision`* integer
- **`DELETE /api/tax-wallets/{wallet_id}/scenarios/{scenario_id}`** · cancellazione (Delete Scenario).
  - Query: `expected_revision`* integer
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
- **`PATCH /api/tax-wallets/{wallet_id}/settlements/{settlement_id}`** · scrittura (Patch Settlement).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `SettlementUpdate`: `expected_revision`* integer, `amount` number|string?, `payment_date` date?, `verified` boolean, `note` string, `linked_movement_id` string?, `reset` boolean
- **`POST /api/tax-wallets/{wallet_id}/simulate`** · lettura (Simulate).
  - Intestazioni: `Idempotency-Key`, `X-History-Revision`
  - Corpo `SimulationRequest`: `as_of`* date, `sales`* [SimulatedSale]

## Cripto (`cripto`, 59 operazioni)

### `/api/crypto`

- **`PATCH /api/crypto/addresses/{address_id}`** · scrittura (Update Address).
  - Corpo `AddressUpdate`: `account_type` native|taproot|segwit|legacy?, `networks` [ethereum|base|optimism|arbitrum|bsc|cronos]?, `label` string?
  - Risposta: `object`
- **`DELETE /api/crypto/addresses/{address_id}`** · cancellazione (Delete Address).
- **`POST /api/crypto/aliases`** · scrittura (Set Alias).
  - Corpo `AliasInput`: `source`* bybit_eu|okx_eea, `ticker`* string, `asset_id`* string
- **`GET /api/crypto/assets`** · lettura (List Assets).
  - Risposta: `object`
- **`POST /api/crypto/assets`** · scrittura (Add Asset).
  - Corpo `AssetCreate`: `coingecko_id` string?, `fiat_currency` EUR|USD?
  - Risposta: `object`
- **`GET /api/crypto/assets/search`** · lettura (Search Assets).
  - Query: `q` string
  - Risposta: `object`
- **`GET /api/crypto/assets/{asset_id}`** · lettura (Asset Detail).
  - Risposta: `object`
- **`PATCH /api/crypto/assets/{asset_id}`** · scrittura (Update Asset).
  - Corpo `AssetUpdate`: `name` string?, `kind` coin|token|liquid_staking|stablecoin?, `anchor` EUR|USD?, `emt_euro` boolean?, `reference_coingecko_id` string?, `price_provider` yahoo|coingecko|manual?, `price_symbol` string?, `swap_relevant_from` date?, `underlying_asset_id` string?
  - Risposta: `object`
- **`DELETE /api/crypto/assets/{asset_id}`** · cancellazione (Delete Asset).
- **`GET /api/crypto/assets/{asset_id}/logo`** · lettura (Asset Logo).
- **`POST /api/crypto/assets/{asset_id}/prices/csv`** · scrittura (Import Prices Csv).
  - Corpo `PriceCsvRequest`: `content`* string, `apply` boolean
  - Risposta: `object`
- **`POST /api/crypto/assets/{asset_id}/review`** · scrittura (Review Asset).
  - Risposta: `object`
- **`POST /api/crypto/balances/read`** · scrittura (Read Balances).
  - Corpo `ReadRequest`: `venue_id` string?
  - Risposta: `object`
- **`GET /api/crypto/checks`** · lettura (Checks).
  - Risposta: `object`
- **`GET /api/crypto/cosmos/siblings`** · lettura. Lo stesso indirizzo sulle altre catene Cosmos, con la venue da proporre.
  - Query: `address`* string
  - Risposta: `object`
- **`GET /api/crypto/export`** · lettura. Il registro nel formato di scambio, o il rapporto di controllo.
  - Query: `kind` registry|report, `year` integer?, `notes` boolean
- **`GET /api/crypto/history`** · lettura. L'andamento dalle fotografie (dal primo giorno letto) o dal registro.
  - Query: `start` date?, `end` date?, `source` snapshots|registry
  - Risposta: `object`
- **`GET /api/crypto/imports`** · lettura (List Imports).
  - Risposta: `object`
- **`POST /api/crypto/imports`** · scrittura (Upload Import).
  - Corpo `app__schemas__crypto__ImportUpload`: `filename` string?, `content`* string
  - Risposta: `object`
- **`GET /api/crypto/imports/{batch_id}`** · lettura (Import Preview).
  - Risposta: `object`
- **`PATCH /api/crypto/imports/{batch_id}`** · scrittura (Import Choices).
  - Corpo `ImportChoices`: `venues` {str: object?}, `assets` {str: object?}, `changed` {str: file|app}, `values` {str: string|number?}
  - Risposta: `object`
- **`DELETE /api/crypto/imports/{batch_id}`** · scrittura (Discard Import).
- **`POST /api/crypto/imports/{batch_id}/assets`** · scrittura (Import Add Asset).
  - Corpo `ImportAsset`: `key`* string, `coingecko_id` string?
  - Risposta: `object`
- **`POST /api/crypto/imports/{batch_id}/commit`** · scrittura (Commit Import).
  - Risposta: `object`
- **`POST /api/crypto/imports/{batch_id}/undo`** · cancellazione (Undo Import).
  - Risposta: `object`
- **`GET /api/crypto/operations`** · lettura (List Operations).
  - Query: `q` string, `kind` string?, `asset_id` string?, `venue_id` string?, `year` integer?, `source` string?, `attention` boolean, `offset` integer, `limit` integer
  - Risposta: `object`
- **`POST /api/crypto/operations`** · scrittura (Create Operation).
  - Corpo `OperationInput`: `kind`* buy|sell|swap|transfer|reward|spend|fee|adjustment|…, `subtype` string?, `at`* string, `legs`* [OperationLeg], `eur_value` string?, `valuation` daily_close|month_average?, `relevance` auto|yes|no, `relevance_note` string?, `declared` boolean?, `as_loss` boolean?, `adjustment_cost` keep|exits?, `tax_exclusion` TaxExclusionInput?, `reason` string?, `note` string?
  - Risposta: `object`
- **`GET /api/crypto/operations/options`** · lettura. Venue e asset per il modulo delle operazioni.
  - Risposta: `object`
- **`GET /api/crypto/operations/price`** · lettura. Il prezzo del giorno di un asset: i controlli e le proposte del modulo.
  - Query: `asset_id`* string, `at`* string
  - Risposta: `object`
- **`GET /api/crypto/operations/{operation_id}`** · lettura (Operation Detail).
  - Risposta: `object`
- **`PUT /api/crypto/operations/{operation_id}`** · scrittura (Update Operation).
  - Corpo `OperationInput`: `kind`* buy|sell|swap|transfer|reward|spend|fee|adjustment|…, `subtype` string?, `at`* string, `legs`* [OperationLeg], `eur_value` string?, `valuation` daily_close|month_average?, `relevance` auto|yes|no, `relevance_note` string?, `declared` boolean?, `as_loss` boolean?, `adjustment_cost` keep|exits?, `tax_exclusion` TaxExclusionInput?, `reason` string?, `note` string?
  - Risposta: `object`
- **`DELETE /api/crypto/operations/{operation_id}`** · cancellazione (Delete Operation).
- **`GET /api/crypto/overview`** · lettura (Overview).
  - Risposta: `object`
- **`POST /api/crypto/prices/refresh`** · scrittura (Refresh Prices).
  - Corpo `PriceRefreshRequest`: `asset_ids` [string]?, `full` boolean, `force` boolean
  - Risposta: `object`
- **`POST /api/crypto/providers/check`** · scrittura (Check Providers).
  - Risposta: `object`
- **`GET /api/crypto/reconcile`** · lettura (Reconcile View).
  - Risposta: `object`
- **`POST /api/crypto/reconcile/compound`** · scrittura (Compound Adjustment).
  - Corpo `CompoundInput`: `venue_id`* string, `rows`* [BalanceKey], `at`* string, `reason` string
  - Risposta: `object`
- **`POST /api/crypto/reconcile/explain`** · scrittura (Explain Difference).
  - Corpo `ExplainInput`: `network` string?, `asset_id`* string, `venue_id`* string, `note` string
  - Risposta: `object`
- **`POST /api/crypto/reconcile/reopen`** · scrittura (Reopen Difference).
  - Corpo `ReopenInput`: `network` string?, `asset_id`* string, `venue_id`* string
  - Risposta: `object`
- **`GET /api/crypto/tax`** · lettura. Strati aperti per asset, conti per anno e controllo del costo.
  - Risposta: `object`
- **`GET /api/crypto/tax/assets/{asset_id}`** · lettura (Tax Asset Lots).
  - Risposta: `object`
- **`GET /api/crypto/tax/cost`** · lettura. Il costo degli strati di un asset a un istante: il modulo della rettifica.
  - Query: `asset_id`* string, `at`* string, `without` string?
  - Risposta: `object`
- **`POST /api/crypto/tax/impact`** · lettura. Cosa cambia negli anni chiusi se si salva o si toglie un'operazione.
  - Corpo `TaxImpactInput`: `operation` OperationInput?, `operation_id` string?
  - Risposta: `object`
- **`GET /api/crypto/tax/years/{year}`** · lettura (Tax Year).
  - Risposta: `object`
- **`POST /api/crypto/tax/years/{year}/close`** · scrittura. Congela i numeri di un anno finito (giro C8).
  - Risposta: `object`
- **`GET /api/crypto/tax/years/{year}/export`** · lettura (Export Tax Year).
- **`POST /api/crypto/tax/years/{year}/reopen`** · cancellazione (Reopen Tax Year).
  - Risposta: `object`
- **`POST /api/crypto/tokens/ignore`** · scrittura (Ignore Token).
  - Corpo `TokenIgnore`: `network`* ethereum|base|optimism|arbitrum|bsc|cronos|solana|cosmoshub|…, `contract`* string, `ignored` boolean
- **`POST /api/crypto/tokens/link`** · scrittura (Link Token).
  - Corpo `TokenLink`: `network`* ethereum|base|optimism|arbitrum|bsc|cronos|solana|cosmoshub|…, `contract`* string, `asset_id`* string
  - Risposta: `object`
- **`POST /api/crypto/tokens/recognize`** · scrittura (Recognize Token).
  - Corpo `TokenKey`: `network`* ethereum|base|optimism|arbitrum|bsc|cronos|solana|cosmoshub|…, `contract`* string
  - Risposta: `object`
- **`GET /api/crypto/venues`** · lettura (List Venues).
  - Risposta: `object`
- **`POST /api/crypto/venues`** · scrittura (Create Venue).
  - Corpo `VenueCreate`: `name`* string, `kind` manual|wallet|exchange, `custody` self|platform, `note` string?, `balances` [BalanceInput], `family` bitcoin|evm|solana|cosmos?, `addresses` [AddressInput], `exchange` bybit_eu|okx_eea?, `credentials` ExchangeKey?
  - Risposta: `object`
- **`PATCH /api/crypto/venues/{venue_id}`** · scrittura (Update Venue).
  - Corpo `VenueUpdate`: `name` string?, `custody` self|platform?, `note` string?, `archived` boolean?, `tax_container` string?, `stamp_duty_paid` boolean?
  - Risposta: `object`
- **`DELETE /api/crypto/venues/{venue_id}`** · cancellazione (Delete Venue).
- **`POST /api/crypto/venues/{venue_id}/addresses`** · scrittura (Add Address).
  - Corpo `AddressCreate`: `value`* string, `account_type` native|taproot|segwit|legacy?, `networks` [ethereum|base|optimism|arbitrum|bsc|cronos], `label` string?, `family` bitcoin|evm|solana|cosmos?
  - Risposta: `object`
- **`PUT /api/crypto/venues/{venue_id}/balances`** · scrittura (Set Balances).
  - Corpo `BalancesUpdate`: `balances`* [BalanceInput]
  - Risposta: `object`
- **`PUT /api/crypto/venues/{venue_id}/containers`** · scrittura. Il contenitore della dichiarazione dal 1° gennaio di un anno.
  - Corpo `ContainerChange`: `from_year`* integer, `container` string?
  - Risposta: `object`
- **`DELETE /api/crypto/venues/{venue_id}/containers/{from_year}`** · cancellazione (Remove Container From).
  - Risposta: `object`
- **`POST /api/crypto/venues/{venue_id}/link`** · scrittura. Collega un indirizzo a una venue manuale: la venue diventa un wallet.
  - Corpo `AddressCreate`: `value`* string, `account_type` native|taproot|segwit|legacy?, `networks` [ethereum|base|optimism|arbitrum|bsc|cronos], `label` string?, `family` bitcoin|evm|solana|cosmos?
  - Risposta: `object`

## Diagnostica (`diagnostica`, 8 operazioni)

### `/api/admin`

- **`GET /api/admin/diagnostics/events`** · lettura (Events).
  - Query: `before` string?, `limit` integer, `since` date-time?, `until` date-time?, `level` DEBUG|INFO|WARNING|ERROR?, `provider` string?, `reference` string?, `category` imports|browser|backend|providers|data?, `group` string?
- **`GET /api/admin/diagnostics/export`** · lettura (Export).
  - Query: `since` date-time?, `until` date-time?, `level` DEBUG|INFO|WARNING|ERROR?, `provider` string?, `reference` string?, `category` imports|browser|backend|providers|data?, `group` string?
- **`GET /api/admin/diagnostics/issues`** · lettura (Issues).
  - Query: `before` string?, `limit` integer, `since` date-time?, `until` date-time?, `level` DEBUG|INFO|WARNING|ERROR?, `provider` string?, `reference` string?, `category` imports|browser|backend|providers|data?, `group` string?
- **`GET /api/admin/diagnostics/runtime-tests`** · lettura (List Runs).
- **`GET /api/admin/diagnostics/runtime-tests/catalog`** · lettura (Catalog).
- **`GET /api/admin/diagnostics/runtime-tests/{run_id}`** · lettura (Get Run).
- **`GET /api/admin/diagnostics/runtime-tests/{run_id}/export`** · lettura (Export).
- **`GET /api/admin/diagnostics/status`** · lettura (Status).

## Mai con un token (48 operazioni)

Solo dal browser: autenticazione e sessioni, token e stato dell'accesso, utenti e profili, amministrazione, diagnostica, chiavi degli exchange.

- `/api/admin`: `GET /api/admin/automation`, `PUT /api/admin/automation`, `GET /api/admin/automation/runs`, `GET /api/admin/backups`, `POST /api/admin/backups`, `PUT /api/admin/backups/automatic`, `PUT /api/admin/backups/folder`, `POST /api/admin/backups/folder/check`, `GET /api/admin/backups/{filename}`, `POST /api/admin/diagnostics/debug`, `POST /api/admin/diagnostics/runtime-tests`, `POST /api/admin/diagnostics/runtime-tests/{run_id}/cancel`
- `/api/assistant-access`: `GET /api/assistant-access/users`, `POST /api/assistant-access/users/{user_id}/pause`, `DELETE /api/assistant-access/users/{user_id}/tokens/{token_id}`
- `/api/auth`: `POST /api/auth/acting`, `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`, `PATCH /api/auth/me`, `POST /api/auth/me/seen-version`, `POST /api/auth/password`, `GET /api/auth/session`, `GET /api/auth/sessions`, `POST /api/auth/sessions/logout-others`, `DELETE /api/auth/sessions/{session_id}`, `POST /api/auth/setup`, `GET /api/auth/tokens`, `POST /api/auth/tokens`, `POST /api/auth/tokens/pause`, `DELETE /api/auth/tokens/{token_id}`, `PUT /api/auth/tokens/{token_id}/access`
- `/api/crypto`: `PUT /api/crypto/venues/{venue_id}/credentials`
- `/api/diagnostics`: `POST /api/diagnostics/client-events`
- `/api/health`: `GET /api/health`
- `/api/morningstar`: `GET /api/morningstar/session`, `POST /api/morningstar/session/refresh`
- `/api/presence`: `POST /api/presence`
- `/api/profiles`: `GET /api/profiles`, `POST /api/profiles`, `GET /api/profiles/overview`, `PATCH /api/profiles/{profile_id}`, `DELETE /api/profiles/{profile_id}`
- `/api/users`: `GET /api/users`, `POST /api/users`, `PATCH /api/users/{user_id}`, `DELETE /api/users/{user_id}`, `DELETE /api/users/{user_id}/sessions`
