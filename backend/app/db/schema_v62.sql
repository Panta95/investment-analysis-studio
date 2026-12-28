-- Schema del database alla versione 62, ricavato da un database nuovo creato dalla
-- 0.58.1 (baseline v49 piu' le migrazioni 050-062), equivalente a uno aggiornato
-- dalle migrazioni 050-062, ritirate con la 0.59.0. Congelato: le modifiche allo
-- schema si scrivono come migrazioni nuove in schema.py.

CREATE TABLE automation_policy (
            id INTEGER PRIMARY KEY CHECK(id=1), policy_json TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE automation_state (
            target TEXT NOT NULL, item_key TEXT NOT NULL, completed_cycle TEXT,
            last_due_key TEXT, last_attempt_at TEXT, last_success_at TEXT,
            status TEXT NOT NULL, message TEXT, PRIMARY KEY(target,item_key));

CREATE TABLE automation_runs (
            id TEXT PRIMARY KEY, target TEXT NOT NULL, item_key TEXT NOT NULL,
            label TEXT NOT NULL, due_key TEXT NOT NULL, expected_date TEXT, calendar TEXT,
            status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
            result_json TEXT, UNIQUE(target,item_key,due_key));

CREATE TABLE app_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

CREATE TABLE users (
                id TEXT PRIMARY KEY,
                username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                display_name TEXT,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'member')),
                can_delete INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            , managed_by TEXT REFERENCES users(id) ON DELETE CASCADE, last_seen_version TEXT, crypto_enabled INTEGER NOT NULL DEFAULT 0, api_access_open_until TEXT, api_tokens_enabled INTEGER NOT NULL DEFAULT 0);

CREATE TABLE sessions (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                last_used_at TEXT NOT NULL, acting_user_id TEXT REFERENCES users(id) ON DELETE SET NULL, user_agent TEXT,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

CREATE TABLE instruments (
                provider TEXT NOT NULL,
                symbol TEXT NOT NULL,
                display_name TEXT,
                currency TEXT,
                quote_type TEXT,
                exchange_name TEXT,
                last_synced_at TEXT NOT NULL,
                PRIMARY KEY (provider, symbol)
            );

CREATE TABLE prices (
                provider TEXT NOT NULL,
                symbol TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                open REAL,
                high REAL,
                low REAL,
                close REAL,
                adj_close REAL,
                volume REAL,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (provider, symbol, trade_date)
            );

CREATE TABLE current_quotes (
                provider TEXT NOT NULL,
                symbol TEXT NOT NULL,
                price REAL NOT NULL,
                previous_close REAL,
                change_pct REAL,
                currency TEXT,
                -- Il momento dichiarato dalla fonte, quando lo dichiara, e
                -- quello in cui l'abbiamo chiesto. Il secondo c'e' sempre ed e'
                -- quello che decide se la quotazione e' ancora buona.
                quoted_at TEXT,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (provider, symbol)
            );

CREATE TABLE price_exclusions (
                provider TEXT NOT NULL,
                symbol TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                reason TEXT,
                created_at TEXT NOT NULL,
                created_by TEXT,
                PRIMARY KEY (provider, symbol, trade_date)
            );

CREATE TABLE instrument_cards (
                id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                primary_identifier TEXT NOT NULL,
                primary_identifier_type TEXT NOT NULL,
                instrument_type TEXT NOT NULL DEFAULT 'etf',
                canonical_symbol TEXT,
                yahoo_symbol TEXT,
                isin TEXT,
                morningstar_security_id TEXT,
                morningstar_performance_id TEXT,
                morningstar_fund_id TEXT,
                morningstar_master_portfolio_id TEXT,
                morningstar_universe TEXT,
                name TEXT NOT NULL,
                issuer TEXT,
                domicile TEXT,
                currency TEXT,
                exchange TEXT,
                quote_type TEXT,
                asset_class TEXT,
                expense_ratio REAL,
                distribution_policy TEXT,
                total_return INTEGER,
                description TEXT,
                sector TEXT,
                country TEXT,
                maturity_date TEXT,
                coupon_rate REAL,
                coupon_frequency TEXT,
                issuer_type TEXT,
                redemption_price REAL,
                -- Emissione: data e prezzo (in percento del nominale) servono allo
                -- scarto di emissione, reddito di capitale maturato nel possesso.
                issue_date TEXT,
                issue_price REAL,
                -- Il taglio minimo negoziabile: un'obbligazione non si compra a pezzi
                -- qualsiasi ma a multipli del suo lotto (1.000 di nominale un BTP,
                -- spesso 100.000 un corporate). NULL = non lo sappiamo, e allora non si
                -- arrotonda niente: meglio una quantita' dichiarata indicativa che un
                -- numero eseguibile solo per finta.
                min_lot REAL,
                -- Come si contano i giorni del rateo (ACT/ACT, ACT/365, 30/360) e
                -- se il prezzo quotato lo comprende gia'. Li dichiara la scheda di
                -- Borsa Italiana, titolo per titolo: assumerli uguali per tutti
                -- darebbe un rateo giusto sulla maggioranza e sbagliato in
                -- silenzio sugli altri. NULL = non lo sappiamo.
                day_count_convention TEXT,
                quotation_mode TEXT,
                -- Che tipo di obbligazione e': "Plain Vanilla", "Titoli
                -- Indicizzati All'inflazione". Su un indicizzato la cedola
                -- dichiarata e' quella reale, e i flussi veri sono piu' alti
                -- perche' il capitale si rivaluta: il rateo e le cedole attese
                -- restano stime per difetto, e va detto invece che lasciato
                -- credere.
                bond_structure TEXT,
                -- Campi certificato. Un certificato non e' un'obbligazione con
                -- qualche colonna in piu': il sottostante da cui dipende, la
                -- barriera sotto la quale la protezione del capitale salta e il
                -- nominale su cui si misura il rimborso non hanno equivalente
                -- fra i campi dei bond. 'listing_market' e' SeDeX o Cert-X, e
                -- serve a rileggere l'anagrafica dalla pagina giusta: i due
                -- mercati la pubblicano con etichette diverse.
                underlying TEXT,
                certificate_type TEXT,
                certificate_class TEXT,
                capital_barrier_pct REAL,
                nominal_value REAL,
                strike REAL,
                autocallable INTEGER,
                first_trading_date TEXT,
                last_trading_date TEXT,
                listing_market TEXT,
                provider_source TEXT,
                morningstar_item_range INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                notes_json TEXT NOT NULL DEFAULT '{}',
                raw_sources_json TEXT NOT NULL DEFAULT '{}'
            , price_provider TEXT, holdings_download_policy TEXT NOT NULL DEFAULT 'enabled' CHECK (holdings_download_policy IN ('enabled', 'paused', 'not_applicable')), default_category TEXT CHECK (default_category IS NULL OR default_category IN ('equity','bonds','diversifiers','commodities','tactical','cash')));

CREATE TABLE instrument_links (
                id TEXT PRIMARY KEY,
                card_id TEXT NOT NULL,
                link_type TEXT NOT NULL,
                label TEXT NOT NULL,
                url TEXT NOT NULL,
                format TEXT NOT NULL,
                issuer TEXT,
                is_preferred INTEGER NOT NULL DEFAULT 0,
                last_checked_at TEXT,
                last_status TEXT,
                notes TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (card_id) REFERENCES instrument_cards(id) ON DELETE CASCADE
            );

CREATE TABLE instrument_holdings_sources (
                id TEXT PRIMARY KEY,
                card_id TEXT NOT NULL,
                source_type TEXT NOT NULL,
                provider TEXT,
                download_url TEXT,
                as_of TEXT,
                rows INTEGER,
                weight_sum REAL,
                normalized_columns_json TEXT NOT NULL DEFAULT '[]',
                diagnostics_json TEXT NOT NULL DEFAULT '{}',
                snapshot_key TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (card_id) REFERENCES instrument_cards(id) ON DELETE CASCADE
            );

CREATE TABLE holding_snapshots (
                id TEXT PRIMARY KEY,
                card_id TEXT NOT NULL,
                content_hash TEXT,
                source_type TEXT NOT NULL,
                provider TEXT,
                source_url TEXT,
                source_label TEXT,
                as_of TEXT,
                fetched_at TEXT NOT NULL,
                rows_count INTEGER NOT NULL DEFAULT 0,
                weight_sum REAL,
                currency TEXT,
                status TEXT NOT NULL,
                is_selected INTEGER NOT NULL DEFAULT 0,
                diagnostics_json TEXT NOT NULL DEFAULT '{}',
                raw_metadata_json TEXT NOT NULL DEFAULT '{}',
                notes TEXT,
                FOREIGN KEY (card_id) REFERENCES instrument_cards(id) ON DELETE CASCADE
            );

CREATE TABLE holding_snapshot_rows (
                id TEXT PRIMARY KEY,
                snapshot_id TEXT NOT NULL,
                position INTEGER,
                symbol TEXT,
                name TEXT,
                isin TEXT,
                cusip TEXT,
                sedol TEXT,
                country TEXT,
                sector TEXT,
                currency TEXT,
                security_type TEXT,
                asset_class TEXT,
                weight_pct REAL,
                shares REAL,
                market_value REAL,
                -- Non piu' popolata: duplicava per ogni riga l'intero record del
                -- provider (~50 campi gia' normalizzati sopra) e pesava l'84% dello
                -- snapshot. Resta per compatibilita' con le righe storiche.
                raw_json TEXT NOT NULL DEFAULT '{}',
                FOREIGN KEY (snapshot_id) REFERENCES holding_snapshots(id) ON DELETE CASCADE
            );

CREATE TABLE instrument_asset_allocation (
                card_id TEXT PRIMARY KEY,
                as_of TEXT,
                source TEXT NOT NULL,
                equity REAL,
                bond REAL,
                cash REAL,
                other REAL,
                not_classified REAL,
                fetched_at TEXT NOT NULL,
                FOREIGN KEY (card_id) REFERENCES instrument_cards(id) ON DELETE CASCADE
            );

CREATE TABLE accounts (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT,
                currency TEXT NOT NULL DEFAULT 'EUR',
                opening_balance REAL NOT NULL DEFAULT 0,
                -- Remunerazione della liquidita': tasso annuo lordo in percentuale.
                -- NULL e' la norma (un conto corrente non rende): solo i conti deposito
                -- lo valorizzano, ed e' la presenza del tasso a far comparire le
                -- proposte di accredito.
                interest_rate REAL,
                interest_frequency TEXT,
                interest_tax_rate REAL NOT NULL DEFAULT 26,
                -- Da quando il conto matura interessi. Sembra superflua e non lo e': senza,
                -- il giorno in cui imposti il tasso su un conto con tre anni di movimenti
                -- ti ritrovi dodici proposte retroattive di periodi che hai gia' incassato
                -- e registrato a mano. E' il punto zero, e lo decidi tu.
                interest_start_date TEXT,
                -- Quanto costa un eseguito presso questo intermediario:
                --   commissione = min(max(fee_pct% x importo, fee_min), fee_max) + fee_fixed
                -- Una formula sola per tutti: Fineco usa i tre di mezzo (0,19% con minimo
                -- 2,95 e massimo 19), Directa la sola fissa, Degiro fissa e percentuale.
                -- Tutto a zero (il default) vuol dire "non me l'hai detto", e la app si
                -- comporta come prima: non inventa un costo che non conosce.
                fee_fixed REAL NOT NULL DEFAULT 0,
                fee_pct REAL NOT NULL DEFAULT 0,
                fee_min REAL NOT NULL DEFAULT 0,
                -- NULL = nessun tetto, che e' diverso da un tetto a zero.
                fee_max REAL,
                -- Il broker vende frazioni di quota? Se no, le quantita' consigliate si
                -- arrotondano per difetto. Default 1: chi non lo dice ottiene il
                -- comportamento di prima.
                fractional_shares INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

CREATE TABLE portfolios (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT,
                kind TEXT NOT NULL DEFAULT 'portfolio',
                allocation_mode TEXT NOT NULL DEFAULT 'shares',
                rebalancing TEXT NOT NULL DEFAULT 'daily',
                account_id TEXT,
                benchmark_card_id TEXT,
                benchmark_portfolio_id TEXT,
                model_portfolio_id TEXT,
                -- La rata fissa del PAC, se il portafoglio ne segue uno.
                pac_amount REAL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, target_model_id TEXT REFERENCES target_models(id) ON DELETE NO ACTION, construction_mode TEXT NOT NULL DEFAULT 'instruments', categories_json TEXT NOT NULL DEFAULT '[]', category_sort TEXT NOT NULL DEFAULT 'manual', position_sort TEXT NOT NULL DEFAULT 'manual', target_amount REAL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (account_id) REFERENCES accounts(id),
                -- SET NULL e non CASCADE: se sparisce il benchmark si perde il
                -- confronto, non il portafoglio. E il riferimento si azzera da
                -- solo, invece di restare appeso a una scheda che non c'e' piu'.
                FOREIGN KEY (benchmark_card_id)
                    REFERENCES instrument_cards(id) ON DELETE SET NULL,
                FOREIGN KEY (benchmark_portfolio_id)
                    REFERENCES portfolios(id) ON DELETE SET NULL,
                -- Il modello a cui il portafoglio reale punta: e' cosa *vorrebbe*
                -- essere, mentre il benchmark e' cio' con cui si *confronta*.
                -- Spesso coincidono, ma non necessariamente, e uno non implica l'altro.
                FOREIGN KEY (model_portfolio_id)
                    REFERENCES portfolios(id) ON DELETE SET NULL
            );

CREATE TABLE portfolio_positions (
                id TEXT PRIMARY KEY,
                portfolio_id TEXT NOT NULL,
                card_id TEXT NOT NULL,
                shares REAL,
                weight_pct REAL,
                -- Una posizione spenta resta scritta ma non conta: e' fuori dai
                -- pesi, dalla composizione, dalla serie in analisi e dal
                -- riallineamento. Serve a provare il modello senza di essa.
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL, category_id TEXT, relative_weight_pct REAL, sort_order INTEGER NOT NULL DEFAULT 0, absolute_weight_pct REAL,
                FOREIGN KEY (portfolio_id) REFERENCES portfolios(id) ON DELETE CASCADE,
                FOREIGN KEY (card_id) REFERENCES instrument_cards(id) ON DELETE CASCADE
            );

CREATE TABLE portfolio_groups (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL,
                description TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

CREATE TABLE portfolio_group_members (
                group_id TEXT NOT NULL,
                portfolio_id TEXT NOT NULL,
                PRIMARY KEY (group_id, portfolio_id),
                FOREIGN KEY (group_id) REFERENCES portfolio_groups(id) ON DELETE CASCADE,
                FOREIGN KEY (portfolio_id) REFERENCES portfolios(id) ON DELETE CASCADE
            );

CREATE TABLE portfolio_transactions (
                id TEXT PRIMARY KEY,
                portfolio_id TEXT NOT NULL,
                card_id TEXT NOT NULL,
                type TEXT NOT NULL CHECK (
                    type IN ('buy', 'sell', 'redemption', 'dividend', 'split', 'transfer_in')
                ),
                trade_date TEXT NOT NULL,
                -- 'quantity' e 'price' valgono per acquisti, vendite e trasferimenti;
                -- 'amount' e' il lordo di un dividendo; 'split_ratio' il rapporto di
                -- uno split. Il prezzo e l'importo sono nella valuta della scheda,
                -- mai in euro: e' 'fx_rate' a portarli in euro.
                quantity REAL,
                price REAL,
                amount REAL,
                split_ratio REAL,
                -- Il rateo d'interesse di un'obbligazione, nella valuta della scheda
                -- come il prezzo. Non e' un costo e non e' capitale: e' la cedola gia'
                -- maturata che si anticipa a chi vende, e si compensa con la cedola che
                -- si incassera'. Muove la cassa e resta fuori dal carico. Zero per
                -- tutto cio' che non e' un'obbligazione.
                accrued_interest REAL NOT NULL DEFAULT 0,
                -- Commissioni e imposte hanno una valuta propria: il broker puo'
                -- addebitarle in euro anche su un titolo in dollari, o viceversa.
                fees REAL NOT NULL DEFAULT 0,
                fees_currency TEXT NOT NULL DEFAULT 'EUR',
                tax REAL NOT NULL DEFAULT 0,
                tax_currency TEXT NOT NULL DEFAULT 'EUR',
                fx_rate REAL NOT NULL DEFAULT 1,
                amount_eur REAL NOT NULL,
                note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, tax_source TEXT NOT NULL DEFAULT 'legacy',
                FOREIGN KEY (portfolio_id) REFERENCES portfolios(id) ON DELETE CASCADE,
                FOREIGN KEY (card_id) REFERENCES instrument_cards(id)
            );

CREATE TABLE coupon_dismissals (
                id TEXT PRIMARY KEY,
                portfolio_id TEXT NOT NULL,
                card_id TEXT NOT NULL,
                coupon_date TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (portfolio_id, card_id, coupon_date),
                FOREIGN KEY (portfolio_id) REFERENCES portfolios(id) ON DELETE CASCADE,
                FOREIGN KEY (card_id) REFERENCES instrument_cards(id) ON DELETE CASCADE
            );

CREATE TABLE account_movements (
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                movement_date TEXT NOT NULL,
                amount REAL NOT NULL,
                -- Imposta trattenuta alla fonte (la ritenuta sugli interessi). 'amount'
                -- resta il NETTO accreditato: il saldo continua a essere la somma degli
                -- importi, e non c'e' una sola riga di codice esistente da rivedere.
                -- Il lordo, quando serve, e' 'amount + tax'.
                tax REAL NOT NULL DEFAULT 0,
                category TEXT,
                description TEXT,
                transaction_id TEXT,
                transfer_group TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL, tax_settlement_id TEXT,
                FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE,
                FOREIGN KEY (transaction_id)
                    REFERENCES portfolio_transactions(id) ON DELETE CASCADE
            );

CREATE TABLE account_interest_dismissals (
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                period_end TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE (account_id, period_end),
                FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
            );

CREATE TABLE watchlists (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                name TEXT NOT NULL COLLATE NOCASE,
                payload_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                UNIQUE (user_id, name),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

CREATE TABLE private_card_notes (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            card_id TEXT NOT NULL REFERENCES instrument_cards(id) ON DELETE CASCADE,
            note TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, card_id)
        );

CREATE TABLE card_change_log (
            id INTEGER PRIMARY KEY,
            card_id TEXT NOT NULL,
            actor_id TEXT,
            changed_at TEXT NOT NULL,
            before_json TEXT NOT NULL,
            after_json TEXT NOT NULL
        );

CREATE TABLE factor_series (
            id TEXT PRIMARY KEY,
            provider TEXT NOT NULL,
            metadata_json TEXT NOT NULL,
            current_revision_id TEXT REFERENCES factor_revisions(id)
        );

CREATE TABLE factor_revisions (
            id TEXT PRIMARY KEY,
            series_id TEXT NOT NULL REFERENCES factor_series(id),
            version INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            actor_id TEXT REFERENCES users(id) ON DELETE SET NULL,
            metadata_json TEXT NOT NULL,
            source_checksum TEXT NOT NULL,
            content_checksum TEXT NOT NULL,
            observations INTEGER NOT NULL,
            missing INTEGER NOT NULL,
            start_date TEXT NOT NULL,
            end_date TEXT NOT NULL,
            UNIQUE(series_id, version)
        );

CREATE TABLE factor_observations (
            revision_id TEXT NOT NULL REFERENCES factor_revisions(id),
            date TEXT NOT NULL,
            value REAL,
            PRIMARY KEY(revision_id, date)
        );

CREATE TABLE factor_configurations (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            configuration_json TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, name COLLATE NOCASE)
        );

CREATE TABLE price_series_state (
            provider TEXT NOT NULL, symbol TEXT NOT NULL, kind TEXT NOT NULL,
            price_basis TEXT, last_attempt_at TEXT, last_attempt_status TEXT,
            last_success_at TEXT, validation_json TEXT, identity_json TEXT,
            PRIMARY KEY(provider, symbol, kind)
        );

CREATE TABLE user_history_state (
            user_id TEXT NOT NULL PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL CHECK (revision >= 0),
            updated_at TEXT NOT NULL
        );

CREATE TABLE mutation_receipts (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            idempotency_key TEXT NOT NULL,
            fingerprint TEXT NOT NULL,
            status_code INTEGER NOT NULL CHECK (status_code BETWEEN 200 AND 299),
            response_json TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            PRIMARY KEY (user_id, idempotency_key)
        );

CREATE TABLE import_batches (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
        created_at TEXT NOT NULL
    );

CREATE TABLE import_rows (
        id TEXT PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES import_batches(id) ON DELETE CASCADE,
        document_id TEXT NOT NULL REFERENCES import_documents(id) ON DELETE CASCADE,
        ordinal INTEGER NOT NULL, source_json TEXT NOT NULL, overrides_json TEXT NOT NULL,
        origins_json TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 0,
        target_id TEXT, target_snapshot TEXT, transaction_id TEXT, merged_into TEXT
    );

CREATE TABLE portfolio_organization (
            portfolio_id TEXT PRIMARY KEY REFERENCES portfolios(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL DEFAULT 0,
            preferences_json TEXT NOT NULL DEFAULT '{}'
        );

CREATE TABLE target_models (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL, description TEXT, categories_json TEXT NOT NULL,
        revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    , measure TEXT NOT NULL DEFAULT 'capital', leveraged_json TEXT NOT NULL DEFAULT '[]', target_amount REAL);

CREATE TABLE target_model_cards (
        model_id TEXT NOT NULL REFERENCES target_models(id) ON DELETE CASCADE,
        card_id TEXT NOT NULL REFERENCES instrument_cards(id) ON DELETE RESTRICT,
        PRIMARY KEY (model_id, card_id)
    );

CREATE TABLE tax_wallets (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL, revision INTEGER NOT NULL, values_json TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL, automatic INTEGER NOT NULL DEFAULT 0, sync_json TEXT NOT NULL DEFAULT '{}');

CREATE TABLE tax_wallet_portfolios (
            portfolio_id TEXT PRIMARY KEY REFERENCES portfolios(id) ON DELETE CASCADE,
            wallet_id TEXT NOT NULL REFERENCES tax_wallets(id) ON DELETE CASCADE);

CREATE TABLE tax_scenarios (
            id TEXT PRIMARY KEY, wallet_id TEXT NOT NULL REFERENCES tax_wallets(id) ON DELETE CASCADE,
            name TEXT NOT NULL, revision INTEGER NOT NULL, inputs_json TEXT NOT NULL,
            result_json TEXT NOT NULL, source_fingerprint TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE cma_editions (
        id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL UNIQUE, file_hash TEXT NOT NULL,
        filename TEXT NOT NULL, original BLOB NOT NULL, data_json TEXT NOT NULL,
        created_at TEXT NOT NULL);

CREATE TABLE construction_mappings (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        edition_id TEXT NOT NULL REFERENCES cma_editions(id), card_id TEXT NOT NULL,
        revision INTEGER NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
        UNIQUE(user_id,edition_id,card_id,revision));

CREATE TABLE construction_projects (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name TEXT NOT NULL, revision INTEGER NOT NULL, configuration_json TEXT NOT NULL,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE construction_runs (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        project_id TEXT, status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0,
        snapshot_json TEXT NOT NULL, result_json TEXT, error TEXT,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL);

CREATE TABLE construction_model_receipts (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        request_id TEXT NOT NULL, fingerprint TEXT NOT NULL, result_json TEXT NOT NULL,
        PRIMARY KEY(user_id,request_id));

CREATE TABLE card_lifecycle_previews (
        token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        action TEXT NOT NULL, source_id TEXT NOT NULL, target_id TEXT,
        fingerprint TEXT NOT NULL, payload_json TEXT NOT NULL, expires_at TEXT NOT NULL
    );

CREATE TABLE listing_replacements (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        source_id TEXT NOT NULL, target_id TEXT NOT NULL, created_at TEXT NOT NULL,
        effective_date TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
        policy TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,
        prices_json TEXT NOT NULL, identities_json TEXT NOT NULL
    );

CREATE TABLE listing_preferences (
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        isin TEXT NOT NULL, currency TEXT NOT NULL, card_id TEXT NOT NULL
            REFERENCES instrument_cards(id) ON DELETE RESTRICT,
        PRIMARY KEY(user_id,isin,currency)
    );

CREATE TABLE "import_documents" (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
            batch_id TEXT NOT NULL REFERENCES import_batches(id) ON DELETE CASCADE,
            filename TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
            created_at TEXT NOT NULL, upload_id TEXT, upload_fingerprint TEXT,
            UNIQUE(user_id, upload_id)
        );

CREATE TABLE instrument_tax_profiles (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            instrument_key TEXT NOT NULL, revision INTEGER NOT NULL,
            values_json TEXT NOT NULL, conflict_json TEXT NOT NULL DEFAULT '[]',
            PRIMARY KEY(user_id,instrument_key));

CREATE TABLE tax_events (
            wallet_id TEXT NOT NULL REFERENCES tax_wallets(id) ON DELETE CASCADE,
            transaction_id TEXT NOT NULL, values_json TEXT NOT NULL,
            PRIMARY KEY(wallet_id,transaction_id));

CREATE TABLE tax_settlements (
            id TEXT PRIMARY KEY, wallet_id TEXT NOT NULL REFERENCES tax_wallets(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL DEFAULT 1, values_json TEXT NOT NULL,
            override_json TEXT NOT NULL DEFAULT '{}');

CREATE TABLE "history_actions" (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            id TEXT NOT NULL UNIQUE,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK (
                kind IN ('transaction', 'movement', 'transfer', 'model', 'tax', 'listing_replacement', 'import')
            ),
            operation TEXT NOT NULL CHECK (operation IN ('insert', 'update', 'delete')),
            label TEXT NOT NULL,
            created_at TEXT NOT NULL,
            applied INTEGER NOT NULL DEFAULT 1 CHECK (applied IN (0, 1)),
            payload_version INTEGER NOT NULL CHECK (payload_version > 0),
            before_json TEXT NOT NULL,
            after_json TEXT NOT NULL,
            dependencies_json TEXT NOT NULL,
            resources_json TEXT NOT NULL
        );

CREATE TABLE "portfolio_categories" (
                portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
                card_id TEXT NOT NULL REFERENCES instrument_cards(id) ON DELETE CASCADE,
                category_id TEXT NOT NULL CHECK(category_id IN (
                    'equity', 'bonds', 'diversifiers', 'commodities', 'tactical', 'cash'
                )),
                PRIMARY KEY (portfolio_id, card_id)
            );

CREATE TABLE instrument_exposure_overrides (
            card_id TEXT PRIMARY KEY
                REFERENCES instrument_cards(id) ON DELETE CASCADE,
            equity REAL NOT NULL DEFAULT 0,
            bond REAL NOT NULL DEFAULT 0,
            cash REAL NOT NULL DEFAULT 0,
            gold REAL NOT NULL DEFAULT 0,
            commodity REAL NOT NULL DEFAULT 0,
            other REAL NOT NULL DEFAULT 0,
            notes TEXT,
            updated_by TEXT,
            updated_at TEXT NOT NULL
        );

CREATE TABLE portfolio_states (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        as_of TEXT NOT NULL, note TEXT, cash REAL NOT NULL DEFAULT 0,
        revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );

CREATE TABLE portfolio_state_rows (
        state_id TEXT NOT NULL REFERENCES portfolio_states(id) ON DELETE CASCADE,
        card_id TEXT NOT NULL REFERENCES instrument_cards(id) ON DELETE RESTRICT,
        quantity REAL NOT NULL CHECK (quantity > 0), category_id TEXT CHECK (category_id IS NULL OR category_id IN ('equity','bonds','diversifiers','commodities','tactical','cash')),
        PRIMARY KEY (state_id, card_id)
    );

CREATE INDEX idx_automation_runs_started ON automation_runs(started_at);

CREATE INDEX idx_sessions_user
            ON sessions(user_id);

CREATE INDEX idx_instrument_cards_isin
            ON instrument_cards(isin);

CREATE INDEX idx_instrument_cards_symbol
            ON instrument_cards(canonical_symbol);

CREATE INDEX idx_instrument_cards_status
            ON instrument_cards(status);

CREATE INDEX idx_instrument_links_card
            ON instrument_links(card_id);

CREATE INDEX idx_instrument_holdings_sources_card
            ON instrument_holdings_sources(card_id);

CREATE INDEX idx_holding_snapshots_card
            ON holding_snapshots(card_id);

CREATE INDEX idx_holding_snapshot_rows_snapshot
            ON holding_snapshot_rows(snapshot_id);

CREATE INDEX idx_accounts_user
            ON accounts(user_id);

CREATE INDEX idx_portfolios_user
            ON portfolios(user_id);

CREATE INDEX idx_portfolio_positions_portfolio
            ON portfolio_positions(portfolio_id);

CREATE INDEX idx_portfolio_positions_card
            ON portfolio_positions(card_id);

CREATE INDEX idx_portfolio_groups_user
            ON portfolio_groups(user_id);

CREATE INDEX idx_portfolio_transactions_portfolio
            ON portfolio_transactions(portfolio_id);

CREATE INDEX idx_portfolio_transactions_card
            ON portfolio_transactions(card_id);

CREATE INDEX idx_coupon_dismissals_portfolio
            ON coupon_dismissals(portfolio_id);

CREATE INDEX idx_account_movements_account
            ON account_movements(account_id);

CREATE INDEX idx_account_movements_transaction
            ON account_movements(transaction_id);

CREATE INDEX idx_account_interest_dismissals_account
            ON account_interest_dismissals(account_id);

CREATE INDEX idx_watchlists_user
            ON watchlists(user_id);

CREATE INDEX idx_mutation_receipts_expires_at
        ON mutation_receipts(expires_at);

CREATE INDEX idx_import_rows_batch ON import_rows(batch_id);

CREATE INDEX idx_import_batches_user ON import_batches(user_id, portfolio_id);

CREATE INDEX idx_target_models_user ON target_models(user_id);

CREATE INDEX idx_portfolios_target ON portfolios(target_model_id);

CREATE INDEX idx_tax_wallets_user ON tax_wallets(user_id);

CREATE INDEX idx_tax_scenarios_wallet ON tax_scenarios(wallet_id);

CREATE INDEX idx_construction_runs_user ON construction_runs(user_id,created_at);

CREATE INDEX idx_listing_replacements_user
        ON listing_replacements(user_id,created_at);

CREATE INDEX idx_import_documents_hash ON import_documents(user_id,portfolio_id,sha256);

CREATE UNIQUE INDEX idx_movement_tax_settlement ON account_movements(tax_settlement_id) WHERE tax_settlement_id IS NOT NULL;

CREATE INDEX idx_history_actions_user_sequence ON history_actions(user_id,sequence);

CREATE INDEX idx_history_actions_created_at ON history_actions(created_at);

CREATE INDEX idx_portfolio_states_user ON portfolio_states(user_id, as_of);

CREATE INDEX idx_portfolio_state_rows_card ON portfolio_state_rows(card_id);

CREATE INDEX idx_automation_runs_target_status ON automation_runs(target, status, finished_at);

CREATE INDEX idx_account_movements_transfer ON account_movements(transfer_group) WHERE transfer_group IS NOT NULL;

CREATE INDEX idx_instrument_cards_isin_normalized ON instrument_cards(UPPER(TRIM(isin)));

CREATE INDEX idx_portfolios_account ON portfolios(account_id);

CREATE INDEX idx_portfolios_benchmark_card ON portfolios(benchmark_card_id);

CREATE INDEX idx_portfolio_group_members_portfolio ON portfolio_group_members(portfolio_id);

CREATE INDEX idx_coupon_dismissals_card ON coupon_dismissals(card_id);

CREATE INDEX idx_private_card_notes_card ON private_card_notes(card_id);

CREATE INDEX idx_target_model_cards_card ON target_model_cards(card_id);

CREATE INDEX idx_listing_preferences_card ON listing_preferences(card_id);

CREATE INDEX idx_portfolio_categories_card ON portfolio_categories(card_id);

CREATE INDEX idx_import_batches_portfolio ON import_batches(portfolio_id);

CREATE INDEX idx_import_documents_batch ON import_documents(batch_id);

CREATE INDEX idx_import_documents_portfolio ON import_documents(portfolio_id);

CREATE INDEX idx_import_rows_document ON import_rows(document_id);

CREATE INDEX idx_tax_settlements_wallet ON tax_settlements(wallet_id);

CREATE TABLE equivalent_groups (
            id TEXT PRIMARY KEY CHECK (id LIKE 'equivalenti:%'),
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL COLLATE NOCASE,
            revision INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE (user_id, name),
            UNIQUE (id, user_id)
        );

CREATE TABLE equivalent_group_members (
            group_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            card_id TEXT NOT NULL REFERENCES instrument_cards(id) ON DELETE CASCADE,
            position INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (group_id, card_id),
            UNIQUE (user_id, card_id),
            FOREIGN KEY (group_id, user_id)
                REFERENCES equivalent_groups(id, user_id) ON DELETE CASCADE
        );

CREATE TABLE portfolio_equivalent_categories (
            portfolio_id TEXT NOT NULL REFERENCES portfolios(id) ON DELETE CASCADE,
            group_id TEXT NOT NULL REFERENCES equivalent_groups(id) ON DELETE CASCADE,
            category_id TEXT NOT NULL CHECK(category_id IN (
                'equity', 'bonds', 'diversifiers', 'commodities', 'tactical', 'cash'
            )),
            PRIMARY KEY (portfolio_id, group_id)
        );

CREATE TABLE target_model_groups (
            model_id TEXT NOT NULL REFERENCES target_models(id) ON DELETE CASCADE,
            group_id TEXT NOT NULL REFERENCES equivalent_groups(id) ON DELETE RESTRICT,
            PRIMARY KEY (model_id, group_id)
        );

CREATE INDEX idx_equivalent_groups_user ON equivalent_groups(user_id);

CREATE INDEX idx_equivalent_group_members_card ON equivalent_group_members(card_id);

CREATE INDEX idx_portfolio_equivalent_categories_group ON portfolio_equivalent_categories(group_id);

CREATE INDEX idx_target_model_groups_group ON target_model_groups(group_id);

CREATE TABLE manual_price_notes (
            card_id TEXT NOT NULL REFERENCES instrument_cards(id) ON DELETE CASCADE,
            trade_date TEXT NOT NULL,
            note TEXT NOT NULL,
            PRIMARY KEY (card_id, trade_date)
        );

CREATE TABLE crypto_assets (
            id TEXT PRIMARY KEY,
            symbol TEXT NOT NULL,
            name TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN
                ('coin', 'token', 'liquid_staking', 'stablecoin', 'fiat')),
            coingecko_id TEXT UNIQUE,
            fiat_currency TEXT,
            price_provider TEXT CHECK (price_provider IS NULL OR price_provider IN
                ('yahoo', 'coingecko', 'manual')),
            price_symbol TEXT,
            anchor TEXT CHECK (anchor IS NULL OR anchor IN ('EUR', 'USD')),
            emt_euro INTEGER NOT NULL DEFAULT 0,
            reference_coingecko_id TEXT,
            check_reviewed_through TEXT,
            added_by TEXT REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, contracts_checked_at TEXT, swap_relevant_from TEXT, underlying_asset_id TEXT REFERENCES crypto_assets(id) ON DELETE SET NULL,
            CHECK (kind != 'fiat' OR fiat_currency IS NOT NULL),
            CHECK ((price_provider IS NULL) = (price_symbol IS NULL))
        );

CREATE TABLE crypto_asset_logos (
            asset_id TEXT PRIMARY KEY REFERENCES crypto_assets(id) ON DELETE CASCADE,
            content_type TEXT NOT NULL,
            data BLOB NOT NULL,
            fetched_at TEXT NOT NULL
        );

CREATE TABLE crypto_venues (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL CHECK (kind IN ('wallet', 'exchange', 'manual')),
            custody TEXT NOT NULL CHECK (custody IN ('self', 'platform')),
            exchange TEXT,
            stamp_duty_paid INTEGER NOT NULL DEFAULT 0,
            note TEXT,
            archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        , tax_container TEXT);

CREATE INDEX idx_crypto_venues_user ON crypto_venues(user_id, archived);

CREATE TABLE crypto_balances (
            id INTEGER PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            venue_id TEXT NOT NULL REFERENCES crypto_venues(id) ON DELETE CASCADE,
            asset_id TEXT REFERENCES crypto_assets(id) ON DELETE RESTRICT,
            raw_key TEXT,
            compartment TEXT NOT NULL CHECK (compartment IN
                ('available', 'staked', 'unbonding', 'rewards', 'earn', 'locked')),
            quantity TEXT NOT NULL,
            source TEXT NOT NULL CHECK (source IN ('chain', 'exchange', 'manual')),
            snapshot_day TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            block TEXT, address_id TEXT REFERENCES crypto_addresses(id) ON DELETE CASCADE, network TEXT,
            CHECK (asset_id IS NOT NULL OR raw_key IS NOT NULL)
        );

CREATE INDEX idx_crypto_balances_user ON crypto_balances(user_id, snapshot_day);

CREATE INDEX idx_crypto_balances_asset ON crypto_balances(asset_id);

CREATE TABLE crypto_reads (
            address_id TEXT NOT NULL REFERENCES crypto_addresses(id) ON DELETE CASCADE,
            network TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('ok', 'error')),
            provider TEXT,
            block TEXT,
            attempted_at TEXT NOT NULL,
            ok_at TEXT,
            error_code TEXT,
            message TEXT,
            detail TEXT,
            PRIMARY KEY (address_id, network)
        );

CREATE UNIQUE INDEX idx_crypto_balances_day ON crypto_balances(
            venue_id, COALESCE(address_id, ''), COALESCE(network, ''),
            COALESCE(asset_id, raw_key), compartment, snapshot_day
        );

CREATE INDEX idx_crypto_balances_address ON crypto_balances(address_id);

CREATE TABLE crypto_tokens (
            network TEXT NOT NULL,
            contract TEXT NOT NULL,
            symbol TEXT,
            name TEXT,
            decimals INTEGER,
            coingecko_id TEXT,
            looked_up_at TEXT,
            seen_at TEXT NOT NULL,
            PRIMARY KEY (network, contract)
        );

CREATE TABLE crypto_ignored_tokens (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            network TEXT NOT NULL,
            contract TEXT NOT NULL,
            ignored_at TEXT NOT NULL,
            PRIMARY KEY (user_id, network, contract)
        );

CREATE TABLE crypto_credentials (
            venue_id TEXT PRIMARY KEY REFERENCES crypto_venues(id) ON DELETE CASCADE,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            exchange TEXT NOT NULL,
            secret_box TEXT NOT NULL,
            key_hint TEXT NOT NULL,
            read_only INTEGER NOT NULL,
            permissions TEXT,
            ips TEXT,
            expires_at TEXT,
            key_label TEXT,
            checked_at TEXT NOT NULL,
            status TEXT CHECK (status IS NULL OR status IN ('ok', 'error')),
            attempted_at TEXT,
            ok_at TEXT,
            error_code TEXT,
            message TEXT,
            detail TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

CREATE INDEX idx_crypto_credentials_user ON crypto_credentials(user_id);

CREATE TABLE crypto_asset_aliases (
            source TEXT NOT NULL,
            ticker TEXT NOT NULL,
            asset_id TEXT NOT NULL REFERENCES crypto_assets(id) ON DELETE CASCADE,
            added_by TEXT REFERENCES users(id) ON DELETE SET NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (source, ticker)
        );

CREATE TABLE crypto_import_batches (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status TEXT NOT NULL CHECK (status IN ('draft', 'committed', 'undone')),
            filename TEXT,
            generator TEXT,
            source TEXT,
            payload TEXT,
            choices TEXT,
            summary TEXT,
            undo TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            committed_at TEXT,
            undone_at TEXT
        );

CREATE INDEX idx_crypto_import_batches_user ON crypto_import_batches(user_id, created_at);

CREATE TABLE crypto_operations (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            kind TEXT NOT NULL CHECK (kind IN ('buy', 'sell', 'swap', 'transfer',
                'reward', 'spend', 'fee', 'adjustment', 'opening')),
            subtype TEXT,
            at TEXT NOT NULL,
            eur_value REAL,
            eur_value_source TEXT CHECK (eur_value_source IS NULL OR eur_value_source
                IN ('file', 'manual', 'daily_close', 'month_average')),
            valuation TEXT CHECK (valuation IS NULL OR valuation
                IN ('daily_close', 'month_average')),
            relevance TEXT NOT NULL DEFAULT 'auto'
                CHECK (relevance IN ('auto', 'yes', 'no')),
            relevance_note TEXT,
            declared INTEGER,
            as_loss INTEGER,
            adjustment_cost TEXT CHECK (adjustment_cost IS NULL OR adjustment_cost
                IN ('keep', 'exits')),
            tax_exclusion TEXT,
            reason TEXT,
            note TEXT,
            source TEXT NOT NULL DEFAULT 'manual',
            source_ref TEXT,
            source_local_time TEXT,
            confirmed_by TEXT,
            import_batch_id TEXT
                REFERENCES crypto_import_batches(id) ON DELETE SET NULL,
            import_digest TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

CREATE INDEX idx_crypto_operations_user ON crypto_operations(user_id, at);

CREATE UNIQUE INDEX idx_crypto_operations_ref ON crypto_operations(user_id, source, source_ref) WHERE source_ref IS NOT NULL;

CREATE INDEX idx_crypto_operations_batch ON crypto_operations(import_batch_id);

CREATE TABLE crypto_operation_legs (
            id INTEGER PRIMARY KEY,
            operation_id TEXT NOT NULL
                REFERENCES crypto_operations(id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            venue_id TEXT NOT NULL REFERENCES crypto_venues(id) ON DELETE CASCADE,
            network TEXT,
            asset_id TEXT NOT NULL REFERENCES crypto_assets(id) ON DELETE RESTRICT,
            quantity TEXT NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('in', 'out', 'fee')),
            cost_eur TEXT
        );

CREATE INDEX idx_crypto_legs_operation ON crypto_operation_legs(operation_id, position);

CREATE INDEX idx_crypto_legs_venue ON crypto_operation_legs(venue_id);

CREATE INDEX idx_crypto_legs_asset ON crypto_operation_legs(asset_id);

CREATE TABLE crypto_tax_settings (
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            tax_start TEXT,
            tax_start_local TEXT,
            import_batch_id TEXT
                REFERENCES crypto_import_batches(id) ON DELETE SET NULL,
            updated_at TEXT NOT NULL
        );

CREATE TABLE crypto_tax_opening_lots (
            id INTEGER PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            position INTEGER NOT NULL,
            asset_id TEXT NOT NULL REFERENCES crypto_assets(id) ON DELETE RESTRICT,
            quantity TEXT NOT NULL,
            cost_eur TEXT NOT NULL,
            acquired_at TEXT NOT NULL,
            source_ref TEXT,
            note TEXT,
            import_batch_id TEXT
                REFERENCES crypto_import_batches(id) ON DELETE SET NULL
        );

CREATE INDEX idx_crypto_opening_lots_user ON crypto_tax_opening_lots(user_id, position);

CREATE TABLE crypto_tax_years (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            year INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('open', 'closed')),
            origin TEXT NOT NULL,
            data TEXT NOT NULL,
            import_batch_id TEXT
                REFERENCES crypto_import_batches(id) ON DELETE SET NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, year)
        );

CREATE TABLE crypto_balance_explanations (
            id INTEGER PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            venue_id TEXT NOT NULL REFERENCES crypto_venues(id) ON DELETE CASCADE,
            network TEXT,
            asset_id TEXT NOT NULL REFERENCES crypto_assets(id) ON DELETE CASCADE,
            difference TEXT NOT NULL,
            note TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

CREATE UNIQUE INDEX idx_crypto_explanations_key ON crypto_balance_explanations(venue_id, COALESCE(network, ''), asset_id);

CREATE TABLE "crypto_addresses" (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            venue_id TEXT NOT NULL REFERENCES crypto_venues(id) ON DELETE CASCADE,
            family TEXT NOT NULL
                CHECK (family IN ('bitcoin', 'evm', 'solana', 'cosmos')),
            value TEXT NOT NULL,
            account_type TEXT CHECK (account_type IS NULL OR account_type IN
                ('native', 'taproot', 'segwit', 'legacy')),
            networks TEXT,
            label TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            CHECK ((family = 'bitcoin') = (account_type IS NOT NULL)),
            CHECK ((family = 'bitcoin') = (networks IS NULL))
        );

CREATE UNIQUE INDEX idx_crypto_addresses_value ON crypto_addresses(venue_id, value);

CREATE INDEX idx_crypto_addresses_user ON crypto_addresses(user_id);

CREATE TABLE "crypto_asset_contracts" (
            network TEXT NOT NULL,
            contract TEXT NOT NULL,
            asset_id TEXT NOT NULL REFERENCES crypto_assets(id) ON DELETE CASCADE,
            decimals INTEGER NOT NULL CHECK (decimals BETWEEN 0 AND 36),
            source TEXT NOT NULL
                CHECK (source IN ('coingecko', 'linked', 'chain_registry')),
            created_at TEXT NOT NULL,
            PRIMARY KEY (network, contract)
        );

CREATE INDEX idx_crypto_asset_contracts_asset ON crypto_asset_contracts(asset_id);

CREATE TABLE api_tokens (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            scope TEXT NOT NULL DEFAULT 'crypto' CHECK (scope IN ('crypto')),
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            last_used_at TEXT,
            revoked_at TEXT,
            backup_on TEXT
        , subject_user_id TEXT REFERENCES users(id) ON DELETE CASCADE, can_delete INTEGER NOT NULL DEFAULT 0, admin_rights INTEGER NOT NULL DEFAULT 0, mask_identifiers INTEGER NOT NULL DEFAULT 1);

CREATE INDEX idx_api_tokens_user ON api_tokens(user_id);

CREATE TABLE api_token_activity (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            token_id TEXT NOT NULL REFERENCES api_tokens(id) ON DELETE CASCADE,
            at TEXT NOT NULL,
            method TEXT NOT NULL,
            path TEXT NOT NULL,
            status INTEGER NOT NULL
        , kind TEXT NOT NULL DEFAULT 'write', area TEXT, reason TEXT);

CREATE INDEX idx_api_token_activity_token ON api_token_activity(token_id, at);

CREATE TABLE crypto_venue_containers (
            venue_id TEXT NOT NULL REFERENCES crypto_venues(id) ON DELETE CASCADE,
            from_year INTEGER NOT NULL CHECK (from_year BETWEEN 2000 AND 2200),
            container TEXT,
            created_at TEXT NOT NULL,
            PRIMARY KEY (venue_id, from_year)
        );

CREATE TABLE broker_instrument_aliases (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            broker TEXT NOT NULL,
            instrument_key TEXT NOT NULL,
            name TEXT NOT NULL,
            card_id TEXT NOT NULL REFERENCES instrument_cards(id) ON DELETE CASCADE,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, broker, instrument_key)
        );

CREATE INDEX idx_broker_instrument_aliases_card ON broker_instrument_aliases(card_id);

CREATE TABLE api_token_areas (
            token_id TEXT NOT NULL REFERENCES api_tokens(id) ON DELETE CASCADE,
            area TEXT NOT NULL CHECK (area IN (
                'patrimonio', 'import', 'strumenti', 'analisi', 'fisco', 'cripto'
            )),
            access TEXT NOT NULL CHECK (access IN ('read', 'write')),
            PRIMARY KEY (token_id, area)
        );

CREATE INDEX idx_api_tokens_subject ON api_tokens(subject_user_id);
