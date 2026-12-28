from __future__ import annotations

import unittest

import _temp
from app.db.instrument_cards import insert_holding_snapshot, insert_instrument_card
from app.schemas.comparison import ComparedHolding, HoldingsComparison
from app.services.holdings_comparison import HoldingsComparisonService


class HoldingsComparisonTestCase(_temp.IsolatedDataTestCase):
    temp_name = "compare"

    def setUp(self) -> None:
        super().setUp()
        self.service = HoldingsComparisonService()

    def _card(
        self, isin: str, name: str, holdings: list[dict[str, object]] | None
    ) -> str:
        card_id = str(
            insert_instrument_card(
                {
                    "primary_identifier": isin,
                    "primary_identifier_type": "isin",
                    "isin": isin,
                    "name": name,
                    "currency": "EUR",
                    "morningstar_item_range": 0,
                    "status": "active",
                }
            )["id"]
        )
        if holdings is not None:
            insert_holding_snapshot(
                card_id,
                {"source_type": "manual_csv", "status": "ok"},
                holdings,
                set_as_selected=True,
            )
        return card_id

    @staticmethod
    def _shared(result: HoldingsComparison) -> list[ComparedHolding]:
        """Le societa' in almeno due ETF: la vecchia tabella, ora una zona fra tante."""
        return [c for c in result.companies if c.etf_count >= 2]


class SharedCompaniesTests(HoldingsComparisonTestCase):
    def test_a_company_in_both_etfs_is_shared_with_raw_weights(self) -> None:
        world = self._card(
            "IE00B4L5Y983",
            "All-World",
            [
                {
                    "name": "Apple",
                    "isin": "US0378331005",
                    "sector": "Technology",
                    "weight_pct": 5.0,
                },
                {
                    "name": "Nestle",
                    "isin": "CH0038863350",
                    "sector": "Consumer",
                    "weight_pct": 2.0,
                },
            ],
        )
        emerging = self._card(
            "IE00BKM4GZ66",
            "EM IMI",
            [
                {
                    "name": "Apple Inc.",
                    "isin": "US0378331005",
                    "sector": "Technology",
                    "weight_pct": 1.0,
                },
                {
                    "name": "TSMC",
                    "isin": "TW0002330008",
                    "sector": "Technology",
                    "weight_pct": 13.0,
                },
            ],
        )

        result = self.service.compare([world, emerging])

        apple = next(c for c in self._shared(result) if c.isin == "US0378331005")
        self.assertEqual(apple.etf_count, 2)
        weights = {w.card_id: w.weight_pct for w in apple.per_etf}
        # Pesi grezzi dentro ciascun ETF, non contributi di portafoglio.
        self.assertAlmostEqual(weights[world], 5.0)
        self.assertAlmostEqual(weights[emerging], 1.0)
        # Nestle e TSMC sono in un solo ETF: non condivise.
        shared_isins = {c.isin for c in self._shared(result)}
        self.assertNotIn("CH0038863350", shared_isins)
        self.assertNotIn("TW0002330008", shared_isins)

    def test_companies_in_a_single_etf_are_listed_too(self) -> None:
        # "Tutte le partecipazioni di A, col peso in B se c'e'" e "A senza B" non si
        # ricostruiscono dalle sole condivise: l'elenco le porta tutte.
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 10.0},
                {"name": "Nestle", "isin": "X2", "weight_pct": 90.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [{"name": "Apple", "isin": "X1", "weight_pct": 100.0}],
        )

        result = self.service.compare([a, b])

        by_isin = {c.isin: c for c in result.companies}
        self.assertEqual(set(by_isin), {"X1", "X2"})
        self.assertEqual(by_isin["X2"].etf_count, 1)
        self.assertEqual([w.card_id for w in by_isin["X2"].per_etf], [a])

    def test_same_isin_different_name_is_merged(self) -> None:
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple Inc", "isin": "US0378331005", "weight_pct": 4.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {"name": "APPLE INC.", "isin": "US0378331005", "weight_pct": 6.0},
            ],
        )

        result = self.service.compare([a, b])

        apple = [c for c in self._shared(result) if c.isin == "US0378331005"]
        self.assertEqual(len(apple), 1)
        self.assertEqual(apple[0].etf_count, 2)

    def test_shared_companies_sorted_by_max_weight(self) -> None:
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Big", "isin": "X1", "weight_pct": 20.0},
                {"name": "Small", "isin": "X2", "weight_pct": 1.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {"name": "Big", "isin": "X1", "weight_pct": 2.0},
                {"name": "Small", "isin": "X2", "weight_pct": 3.0},
            ],
        )

        result = self.service.compare([a, b])

        self.assertEqual(self._shared(result)[0].isin, "X1")  # max 20 batte max 3


class SectorComparisonTests(HoldingsComparisonTestCase):
    def test_sectors_are_flagged_shared_when_present_in_two_etfs(self) -> None:
        a = self._card(
            "A1",
            "ETF A",
            [
                {
                    "name": "T1",
                    "isin": "X1",
                    "sector": "Technology",
                    "weight_pct": 40.0,
                },
                {
                    "name": "F1",
                    "isin": "X2",
                    "sector": "Financials",
                    "weight_pct": 10.0,
                },
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {
                    "name": "T2",
                    "isin": "Y1",
                    "sector": "Technology",
                    "weight_pct": 25.0,
                },
                {"name": "E1", "isin": "Y2", "sector": "Energy", "weight_pct": 15.0},
            ],
        )

        result = self.service.compare([a, b])
        by_label = {s.label: s for s in result.sectors}

        self.assertTrue(by_label["Technology"].shared)
        tech = {w.card_id: w.weight_pct for w in by_label["Technology"].per_etf}
        self.assertAlmostEqual(tech[a], 40.0)
        self.assertAlmostEqual(tech[b], 25.0)
        # Financials solo in A, Energy solo in B: non condivisi.
        self.assertFalse(by_label["Financials"].shared)
        self.assertFalse(by_label["Energy"].shared)

    def test_unknown_sector_labels_collapse_into_non_classificato(self) -> None:
        # "n.d." e "-" sono lo stesso non-settore: tenerli distinti li farebbe entrare
        # nella sovrapposizione settoriale, che invece deve escluderli.
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "T1", "isin": "X1", "sector": "n.d.", "weight_pct": 30.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {"name": "T2", "isin": "Y1", "sector": "-", "weight_pct": 40.0},
            ],
        )

        result = self.service.compare([a, b])
        labels = [s.label for s in result.sectors]

        self.assertEqual(labels, ["Non classificato"])
        self.assertTrue(result.sectors[0].shared)

    def test_sector_overlap_ignores_unclassified_weight(self) -> None:
        # Due fondi entrambi pieni di "non classificato" non si somigliano *per questo*.
        a = self._card(
            "A1",
            "ETF A",
            [
                {
                    "name": "T1",
                    "isin": "X1",
                    "sector": "Technology",
                    "weight_pct": 50.0,
                },
                {"name": "Z1", "isin": "X2", "sector": None, "weight_pct": 50.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {
                    "name": "T2",
                    "isin": "Y1",
                    "sector": "Technology",
                    "weight_pct": 20.0,
                },
                {"name": "Z2", "isin": "Y2", "sector": None, "weight_pct": 80.0},
            ],
        )

        pair = self.service.compare([a, b]).overlaps[0]

        # min(50, 20) sul solo settore dichiarato: 20, non 20 + min(50, 80).
        self.assertAlmostEqual(pair.sector_overlap_pct, 20.0)

    def test_sector_overlap_is_none_when_sectors_are_missing(self) -> None:
        # Gli obbligazionari non hanno settore: li' la sovrapposizione settoriale non e'
        # zero ("non hanno niente in comune"), e' non misurabile.
        a = self._card(
            "A1",
            "Bond A",
            [
                {"name": "BTP 2030", "isin": "IT1", "weight_pct": 60.0},
                {"name": "Bund 2032", "isin": "DE1", "weight_pct": 40.0},
            ],
        )
        b = self._card(
            "B2",
            "Bond B",
            [
                {"name": "BTP 2030", "isin": "IT1", "weight_pct": 55.0},
                {"name": "OAT 2031", "isin": "FR1", "weight_pct": 45.0},
            ],
        )

        pair = self.service.compare([a, b]).overlaps[0]

        self.assertIsNone(pair.sector_overlap_pct)
        # La sovrapposizione societaria invece si misura benissimo.
        self.assertAlmostEqual(pair.overlap_pct, 55.0)


class NonCompanyRowTests(HoldingsComparisonTestCase):
    def test_cash_lines_are_not_companies_in_common(self) -> None:
        # E' il caso vero: World ed Emergenti non hanno un'azione in comune, ma
        # entrambi tengono liquidita', e "USD - Spendable Cash" finiva in cima alle
        # societa' condivise -- con una sovrapposizione che di azionario non ha niente.
        a = self._card(
            "A1",
            "World",
            [
                {"name": "Apple", "isin": "US0378331005", "weight_pct": 99.0},
                {"name": "USD - Spendable Cash", "weight_pct": 1.0},
            ],
        )
        b = self._card(
            "B2",
            "Emergenti",
            [
                {"name": "TSMC", "isin": "TW0002330008", "weight_pct": 98.5},
                {"name": "USD - Spendable Cash", "weight_pct": 1.5},
            ],
        )

        result = self.service.compare([a, b])

        self.assertEqual(self._shared(result), [])
        self.assertAlmostEqual(result.overlaps[0].overlap_pct, 0.0)
        self.assertEqual(result.overlaps[0].shared_count, 0)

    def test_the_excluded_weight_is_declared_not_hidden(self) -> None:
        # Il peso non sparisce: si dichiara, perche' quella liquidita' esiste davvero.
        card = self._card(
            "A1",
            "World",
            [
                {"name": "Apple", "isin": "US0378331005", "weight_pct": 99.0},
                {"name": "USD - Spendable Cash", "weight_pct": 0.7},
                {"name": "HKD - Other Payables/Receivables", "weight_pct": 0.3},
            ],
        )
        other = self._card(
            "B2",
            "Altro",
            [
                {"name": "Apple", "isin": "US0378331005", "weight_pct": 100.0},
            ],
        )

        etf = next(
            e for e in self.service.compare([card, other]).etfs if e.card_id == card
        )

        self.assertAlmostEqual(etf.unidentified_weight_pct, 1.0)
        # La copertura resta quella dello snapshot: le righe ci sono, e sommano a 100.
        self.assertAlmostEqual(etf.weight_sum, 100.0)

    def test_a_row_with_a_ticker_but_no_isin_is_still_a_company(self) -> None:
        # Il criterio e' "ha un identificativo", non "ha un ISIN": molte holdings
        # arrivano col solo ticker, e scartarle sarebbe un disastro.
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple Inc", "symbol": "AAPL", "weight_pct": 50.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {"name": "Apple Inc", "symbol": "AAPL", "weight_pct": 30.0},
            ],
        )

        result = self.service.compare([a, b])

        self.assertEqual(len(self._shared(result)), 1)
        self.assertAlmostEqual(result.overlaps[0].overlap_pct, 30.0)

    def test_a_future_with_an_isin_stays_in(self) -> None:
        # Sui dati veri i future hanno un ISIN ("Euro Stoxx 50 Sep 26"): sono
        # esposizione vera, non una voce tecnica, e restano.
        a = self._card(
            "A1",
            "ETF A",
            [
                {
                    "name": "Euro Stoxx 50 Sep 26",
                    "isin": "DE000C757930",
                    "weight_pct": 10.0,
                },
                {"name": "Apple", "isin": "US0378331005", "weight_pct": 90.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {
                    "name": "Euro Stoxx 50 Sep 26",
                    "isin": "DE000C757930",
                    "weight_pct": 5.0,
                },
                {"name": "Apple", "isin": "US0378331005", "weight_pct": 95.0},
            ],
        )

        result = self.service.compare([a, b])

        names = {c.name for c in self._shared(result)}
        self.assertIn("Euro Stoxx 50 Sep 26", names)
        # min(10, 5) + min(90, 95) = 95
        self.assertAlmostEqual(result.overlaps[0].overlap_pct, 95.0)


class OverlapPairTests(HoldingsComparisonTestCase):
    def test_overlap_is_the_sum_of_min_weights_per_shared_company(self) -> None:
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 10.0},
                {"name": "Microsoft", "isin": "X2", "weight_pct": 8.0},
                {"name": "Nestle", "isin": "X3", "weight_pct": 82.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 4.0},
                {"name": "Microsoft", "isin": "X2", "weight_pct": 30.0},
                {"name": "TSMC", "isin": "X4", "weight_pct": 66.0},
            ],
        )

        result = self.service.compare([a, b])
        pair = result.overlaps[0]

        # min(10, 4) + min(8, 30) = 12. Nestle e TSMC stanno in un solo fondo.
        self.assertAlmostEqual(pair.overlap_pct, 12.0)
        self.assertEqual(pair.shared_count, 2)

        # La misura e' additiva, ed e' questo a renderla una misura: la tabella delle
        # societa' in comune deve ricostruire il totale riga per riga.
        from_table = sum(
            min(w.weight_pct for w in company.per_etf)
            for company in self._shared(result)
        )
        self.assertAlmostEqual(from_table, pair.overlap_pct)

    def test_shared_weight_is_read_in_both_directions(self) -> None:
        # Il caso che ha motivato la misura: le societa' in comune sono un quarto del
        # Momentum ma quasi tutto il Semiconduttori.
        momentum = self._card(
            "A1",
            "Momentum",
            [
                {"name": "Nvidia", "isin": "X1", "weight_pct": 15.0},
                {"name": "Broadcom", "isin": "X2", "weight_pct": 10.0},
                {"name": "Eli Lilly", "isin": "X3", "weight_pct": 75.0},
            ],
        )
        semis = self._card(
            "B2",
            "Semiconduttori",
            [
                {"name": "Nvidia", "isin": "X1", "weight_pct": 50.0},
                {"name": "Broadcom", "isin": "X2", "weight_pct": 30.0},
                {"name": "ASML", "isin": "X4", "weight_pct": 20.0},
            ],
        )

        pair = self.service.compare([momentum, semis]).overlaps[0]
        weights = {
            pair.card_a_id: pair.shared_weight_a_pct,
            pair.card_b_id: pair.shared_weight_b_pct,
        }

        self.assertAlmostEqual(weights[momentum], 25.0)
        self.assertAlmostEqual(weights[semis], 80.0)
        # min(15, 50) + min(10, 30) = 25: il peso in comune non supera nessuno dei due.
        self.assertAlmostEqual(pair.overlap_pct, 25.0)
        self.assertLessEqual(
            pair.overlap_pct, min(pair.shared_weight_a_pct, pair.shared_weight_b_pct)
        )
        self.assertLessEqual(pair.shared_weight_a_pct, pair.coverage_a_pct)
        self.assertLessEqual(pair.shared_weight_b_pct, pair.coverage_b_pct)

    def test_identical_snapshots_overlap_completely(self) -> None:
        # Due schede diverse sullo stesso indice: "sto comprando due volte lo stesso fondo".
        rows = [
            {"name": "Apple", "isin": "X1", "sector": "Technology", "weight_pct": 60.0},
            {"name": "Nestle", "isin": "X2", "sector": "Consumer", "weight_pct": 40.0},
        ]
        a = self._card("A1", "iShares World", list(rows))
        b = self._card("B2", "SPDR World", list(rows))

        pair = self.service.compare([a, b]).overlaps[0]

        self.assertAlmostEqual(pair.overlap_pct, 100.0)
        self.assertAlmostEqual(pair.sector_overlap_pct, 100.0)
        self.assertTrue(pair.exact)

    def test_disjoint_etfs_have_zero_overlap(self) -> None:
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 100.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {"name": "TSMC", "isin": "X2", "weight_pct": 100.0},
            ],
        )

        overlaps = self.service.compare([a, b]).overlaps

        # La coppia c'e' lo stesso: "non hanno niente in comune" e' informazione, non
        # assenza di dati.
        self.assertEqual(len(overlaps), 1)
        self.assertAlmostEqual(overlaps[0].overlap_pct, 0.0)
        self.assertEqual(overlaps[0].shared_count, 0)

    def test_partial_coverage_marks_the_overlap_as_a_lower_bound(self) -> None:
        # B e' un top-3 che copre il 30%: cio' che non e' elencato conta zero
        # nell'osservato, ma nella realta' contribuisce. Da qui il "almeno".
        full = self._card(
            "A1",
            "ETF pieno",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 20.0},
                {"name": "Nestle", "isin": "X2", "weight_pct": 80.0},
            ],
        )
        truncated = self._card(
            "B2",
            "ETF troncato",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 12.0},
                {"name": "TSMC", "isin": "X3", "weight_pct": 18.0},
            ],
        )

        pair = self.service.compare([full, truncated]).overlaps[0]

        self.assertFalse(pair.exact)
        self.assertAlmostEqual(pair.coverage_a_pct, 100.0)
        self.assertAlmostEqual(pair.coverage_b_pct, 30.0)
        self.assertAlmostEqual(pair.overlap_pct, 12.0)
        # Il tetto meccanico: non si rinormalizza, quindi non si puo' superare la
        # copertura piu' bassa.
        self.assertLessEqual(
            pair.overlap_pct, min(pair.coverage_a_pct, pair.coverage_b_pct)
        )

    def test_full_coverage_within_rounding_tolerance_is_exact(self) -> None:
        # Gli snapshot veri sommano 99,4 o 100,3: pretendere 100 esatto significherebbe
        # non dichiarare mai esatta una sovrapposizione.
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 99.4},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 100.3},
            ],
        )

        pair = self.service.compare([a, b]).overlaps[0]

        self.assertTrue(pair.exact)

    def test_duplicate_rows_of_the_same_company_are_summed_before_the_min(self) -> None:
        # Prima si somma dentro il fondo (due linee della stessa societa'), poi si fa il
        # minimo fra i fondi. Invertire l'ordine darebbe 3, non 4.
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 3.0},
                {"name": "Apple", "isin": "X1", "weight_pct": 2.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 4.0},
            ],
        )

        pair = self.service.compare([a, b]).overlaps[0]

        self.assertAlmostEqual(pair.overlap_pct, 4.0)
        self.assertEqual(pair.shared_count, 1)

    def test_a_snapshot_without_weights_is_excluded_with_a_note(self) -> None:
        # Uscirebbe "0%", che si legge "non si sovrappongono": ma non lo sappiamo.
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 50.0},
            ],
        )
        no_weights = self._card(
            "B2",
            "ETF senza pesi",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 0.0},
            ],
        )

        result = self.service.compare([a, no_weights])

        self.assertEqual(result.overlaps, [])
        self.assertTrue(any("non ha pesi" in note for note in result.notes))

    def test_the_same_card_twice_yields_no_self_pair(self) -> None:
        card = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 50.0},
            ],
        )

        result = self.service.compare([card, card])

        # Un fondo non si confronta con se stesso: darebbe 100 e non direbbe niente.
        self.assertEqual(result.overlaps, [])

    def test_a_card_without_snapshot_is_absent_from_the_pairs(self) -> None:
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 50.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 30.0},
            ],
        )
        without = self._card("C3", "ETF senza holdings", holdings=None)

        result = self.service.compare([a, b, without])

        self.assertEqual(len(result.overlaps), 1)
        card_ids = {result.overlaps[0].card_a_id, result.overlaps[0].card_b_id}
        self.assertNotIn(without, card_ids)

    def test_all_pairs_are_present_and_sorted_by_overlap(self) -> None:
        a = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 100.0},
            ],
        )
        b = self._card(
            "B2",
            "ETF B",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 50.0},
                {"name": "TSMC", "isin": "X2", "weight_pct": 50.0},
            ],
        )
        c = self._card(
            "C3",
            "ETF C",
            [
                {"name": "Apple", "isin": "X1", "weight_pct": 10.0},
                {"name": "TSMC", "isin": "X2", "weight_pct": 90.0},
            ],
        )

        overlaps = self.service.compare([a, b, c]).overlaps

        # Tre coppie, ciascuna una volta sola: (A,B), (A,C), (B,C).
        self.assertEqual(len(overlaps), 3)
        pairs = {(o.card_a_id, o.card_b_id) for o in overlaps}
        self.assertEqual(pairs, {(a, b), (a, c), (b, c)})
        # B e C condividono min(50,10) + min(50,90) = 60, il valore piu' alto: in cima.
        self.assertEqual((overlaps[0].card_a_id, overlaps[0].card_b_id), (b, c))
        self.assertAlmostEqual(overlaps[0].overlap_pct, 60.0)
        values = [o.overlap_pct for o in overlaps]
        self.assertEqual(values, sorted(values, reverse=True))


class EdgeCaseTests(HoldingsComparisonTestCase):
    def test_card_without_snapshot_is_reported_not_silently_dropped(self) -> None:
        with_holdings = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "US0378331005", "weight_pct": 5.0},
            ],
        )
        without = self._card("B2", "ETF senza holdings", holdings=None)

        result = self.service.compare([with_holdings, without])

        empty = next(e for e in result.etfs if e.card_id == without)
        self.assertFalse(empty.has_holdings)
        self.assertTrue(any("nessuno snapshot" in n for n in result.notes))
        # Con un solo ETF valorizzato non ci sono intersezioni, ma nessun errore.
        self.assertEqual(self._shared(result), [])

    def test_weight_sum_reports_snapshot_coverage(self) -> None:
        card = self._card(
            "A1",
            "ETF A",
            [
                {"name": "Apple", "isin": "US0378331005", "weight_pct": 60.0},
                {"name": "MSFT", "isin": "US5949181045", "weight_pct": 39.0},
            ],
        )
        other = self._card(
            "B2",
            "ETF B",
            [
                {"name": "Apple", "isin": "US0378331005", "weight_pct": 10.0},
            ],
        )

        result = self.service.compare([card, other])

        first = next(e for e in result.etfs if e.card_id == card)
        self.assertTrue(first.has_holdings)
        self.assertEqual(first.holdings_count, 2)
        self.assertAlmostEqual(first.weight_sum, 99.0)

    def test_each_etf_reports_the_dates_of_the_snapshot_used(self) -> None:
        holdings = [{"name": "Apple", "isin": "US0378331005", "weight_pct": 5.0}]
        dated = self._card("A1", "ETF A", None)
        insert_holding_snapshot(
            dated,
            {
                "source_type": "manual_csv",
                "status": "ok",
                "as_of": "2026-06-30",
                "fetched_at": "2026-07-18T00:07:08+00:00",
            },
            holdings,
            set_as_selected=True,
        )
        undated = self._card("B1", "ETF B", holdings)
        missing = self._card("C1", "ETF C", None)

        etfs = {
            e.card_id: e for e in self.service.compare([dated, undated, missing]).etfs
        }

        self.assertEqual(etfs[dated].snapshot_as_of, "2026-06-30")
        self.assertEqual(etfs[dated].snapshot_fetched_at, "2026-07-18T00:07:08+00:00")
        # Senza la data della fonte resta almeno quella del download.
        self.assertIsNone(etfs[undated].snapshot_as_of)
        self.assertIsNotNone(etfs[undated].snapshot_fetched_at)
        self.assertIsNone(etfs[missing].snapshot_fetched_at)


if __name__ == "__main__":
    unittest.main()
