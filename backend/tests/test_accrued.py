from __future__ import annotations

import datetime as dt
import os
import unittest

from app.services.accrued import (
    accrued_interest,
    coupon_period,
    indexed_bond_warnings,
    settlement_date,
)


def _bond(**extra: object) -> dict[str, object]:
    """Un BTP semestrale 1,7% con scadenza 1 settembre: stacchi l'1/3 e l'1/9."""
    card = {
        "instrument_type": "bond",
        "coupon_rate": 1.7,
        "coupon_frequency": "semiannual",
        "maturity_date": "2051-09-01",
        "day_count_convention": "ACT/ACT (PERIODIC BASIS)",
    }
    card.update(extra)
    return card


class SettlementDateTests(unittest.TestCase):
    """Il rateo si conta alla data di regolamento, non a quella dell'ordine.

    Verificato su una contabile Fineco: acquisto del 01/04/2025 con valuta
    03/04 e rateo pari a 78 giorni del semestre, cioe' due giorni lavorativi.
    """

    def test_a_weekday_settles_two_days_after(self) -> None:
        self.assertEqual(settlement_date(dt.date(2025, 4, 1)), dt.date(2025, 4, 3))

    def test_thursday_settles_on_monday(self) -> None:
        self.assertEqual(settlement_date(dt.date(2026, 7, 23)), dt.date(2026, 7, 27))

    def test_friday_settles_on_tuesday(self) -> None:
        self.assertEqual(settlement_date(dt.date(2026, 7, 24)), dt.date(2026, 7, 28))

    def test_saturday_settles_on_tuesday(self) -> None:
        self.assertEqual(settlement_date(dt.date(2026, 7, 25)), dt.date(2026, 7, 28))

    def test_target2_holidays_move_the_value_date(self) -> None:
        # Venerdi' Santo 3/4 e Pasquetta 6/4/2026; Natale e Santo Stefano.
        self.assertEqual(settlement_date(dt.date(2026, 4, 2)), dt.date(2026, 4, 8))
        self.assertEqual(settlement_date(dt.date(2025, 12, 23)), dt.date(2025, 12, 29))
        # Il 31/12 si regola, il 1/1 no.
        self.assertEqual(settlement_date(dt.date(2025, 12, 30)), dt.date(2026, 1, 2))

    def test_eu_markets_move_to_t_plus_one_in_october_2027(self) -> None:
        self.assertEqual(settlement_date(dt.date(2027, 10, 8)), dt.date(2027, 10, 12))
        self.assertEqual(settlement_date(dt.date(2027, 10, 11)), dt.date(2027, 10, 12))


class CouponPeriodTests(unittest.TestCase):
    def test_the_period_is_anchored_to_the_maturity(self) -> None:
        """Le date cedola sono anniversari del rimborso, non dell'acquisto."""
        period = coupon_period(dt.date(2051, 9, 1), 6, dt.date(2026, 7, 27))
        self.assertEqual(period, (dt.date(2026, 3, 1), dt.date(2026, 9, 1)))

    def test_the_day_of_a_coupon_opens_the_new_period(self) -> None:
        # Il giorno dello stacco il rateo riparte da zero, non e' pieno.
        period = coupon_period(dt.date(2051, 9, 1), 6, dt.date(2026, 3, 1))
        self.assertEqual(period, (dt.date(2026, 3, 1), dt.date(2026, 9, 1)))

    def test_after_the_maturity_there_is_no_period(self) -> None:
        self.assertIsNone(coupon_period(dt.date(2026, 1, 1), 6, dt.date(2026, 7, 27)))


class AccruedInterestTests(unittest.TestCase):
    def test_the_published_value_is_reproduced(self) -> None:
        """Il caso su cui la formula e' stata verificata contro Borsa Italiana.

        BTP 1,7% semestrale, stacco 1/3/2026, regolamento 27/7/2026: 148 giorni
        su 184. Il sito pubblicava 0,6837 per 100 di nominale, cioe' il rateo
        di un acquisto di giovedi' 23 regolato a T+2.
        """
        result = accrued_interest(_bond(), dt.date(2026, 7, 23), quantity=100)
        assert result is not None
        self.assertEqual(result.value_date, "2026-07-27")
        self.assertEqual(result.days_accrued, 148)
        self.assertEqual(result.period_start, "2026-03-01")
        self.assertEqual(result.period_end, "2026-09-01")
        self.assertAlmostEqual(result.amount, 0.68, places=2)

    def test_it_scales_with_the_nominal(self) -> None:
        result = accrued_interest(_bond(), dt.date(2026, 7, 23), quantity=10000)
        assert result is not None
        self.assertAlmostEqual(result.amount, 68.37, places=2)

    def test_on_the_coupon_day_nothing_has_accrued_yet(self) -> None:
        # Regolamento il giorno stesso dello stacco: il rateo riparte da zero.
        # L'1/9/2026 e' un martedi', quindi ci si arriva ordinando il venerdi'.
        result = accrued_interest(_bond(), dt.date(2026, 8, 28), quantity=10000)
        assert result is not None
        self.assertEqual(result.value_date, "2026-09-01")
        self.assertEqual(result.days_accrued, 0)
        self.assertEqual(result.amount, 0.0)

    def test_the_day_before_the_next_one_is_almost_a_whole_coupon(self) -> None:
        result = accrued_interest(_bond(), dt.date(2026, 8, 27), quantity=10000)
        assert result is not None
        # Semestrale all'1,7%: la cedola piena e' 85 su 10.000 di nominale.
        self.assertGreater(result.amount, 84.0)
        self.assertLess(result.amount, 85.0)

    def test_act_365_measures_on_the_year_not_on_the_period(self) -> None:
        """Un eurobond ACT/365 non da' lo stesso numero di un ACT/ACT.

        Non e' un dettaglio da uniformare: e' cio' che il titolo dichiara di
        essere, ed e' il motivo per cui la convenzione si legge invece di
        assumerla. Verificato sul governativo canadese: 2,75% annuo, 56 giorni
        dallo stacco, rateo pubblicato 0,42192 per 100.
        """
        canada = _bond(
            coupon_rate=2.75,
            maturity_date="2048-12-01",
            day_count_convention="ACT/365",
        )
        result = accrued_interest(canada, dt.date(2026, 7, 23), quantity=100)
        assert result is not None
        self.assertEqual(result.days_accrued, 56)
        self.assertAlmostEqual(result.amount, 0.42, places=2)

        # Lo stesso titolo con la convenzione dei BTP darebbe un altro numero.
        con_act_act = accrued_interest(
            _bond(coupon_rate=2.75, maturity_date="2048-12-01"),
            dt.date(2026, 7, 24),
            quantity=10000,
        )
        assert con_act_act is not None
        self.assertNotAlmostEqual(con_act_act.amount, result.amount * 100, places=2)

    def test_a_leap_year_is_counted_as_it_comes(self) -> None:
        """ACT/ACT conta i giorni veri: il 29 febbraio esiste e sta nel periodo."""
        bisestile = _bond(maturity_date="2052-09-01")
        result = accrued_interest(bisestile, dt.date(2028, 3, 14), quantity=10000)
        assert result is not None
        # Periodo 1/3-1/9/2028, regolamento a T+1 (dal 2027) il 15/3: 14 giorni.
        self.assertEqual(result.days_accrued, 14)

    def test_without_a_coupon_it_says_nothing_instead_of_zero(self) -> None:
        """Zero afferma che rateo non ce n'e'; None chiede di compilare.

        Uno zero coupon e una scheda a cui manca la cedola sono due cose
        diverse, e la app non ha modo di distinguerle: dice che non lo sa.
        """
        self.assertIsNone(
            accrued_interest(_bond(coupon_rate=None), dt.date(2026, 7, 24), 10000)
        )
        self.assertIsNone(
            accrued_interest(_bond(maturity_date=None), dt.date(2026, 7, 24), 10000)
        )
        self.assertIsNone(
            accrued_interest(_bond(coupon_frequency=None), dt.date(2026, 7, 24), 10000)
        )

    def test_only_bonds_have_one(self) -> None:
        etf = _bond(instrument_type="etf")
        self.assertIsNone(accrued_interest(etf, dt.date(2026, 7, 24), 10000))

    def test_a_matured_bond_accrues_nothing(self) -> None:
        scaduto = _bond(maturity_date="2020-01-01")
        self.assertIsNone(accrued_interest(scaduto, dt.date(2026, 7, 24), 10000))

    def test_a_card_without_a_declared_convention_falls_back_to_act_act(self) -> None:
        # Le schede compilate a mano prima che la fonte esistesse non la dichiarano,
        # e ACT/ACT e' la convenzione di quasi tutto cio' che si compra sul MOT.
        result = accrued_interest(
            _bond(day_count_convention=None), dt.date(2026, 7, 23), 100
        )
        assert result is not None
        self.assertEqual(result.day_count_convention, "ACT/ACT")
        self.assertAlmostEqual(result.amount, 0.68, places=2)


class IndexedBondWarningTests(unittest.TestCase):
    def test_an_inflation_linked_bond_says_the_number_is_a_floor(self) -> None:
        card = _bond(bond_structure="Titoli Indicizzati All'inflazione")
        result = accrued_interest(card, dt.date(2026, 7, 24), 10000)
        assert result is not None
        self.assertTrue(result.warnings)
        self.assertIn("inflazione", result.warnings[0])

    def test_a_plain_vanilla_stays_silent(self) -> None:
        self.assertEqual(
            indexed_bond_warnings(_bond(bond_structure="Plain Vanilla")), []
        )
        self.assertEqual(indexed_bond_warnings(_bond()), [])


@unittest.skipUnless(
    os.getenv("BORSA_ITALIANA_LIVE") == "1",
    "Test dal vivo: BORSA_ITALIANA_LIVE=1 per eseguirlo.",
)
class LiveOracleTests(unittest.TestCase):
    """Il calcolo contro il rateo che Borsa Italiana pubblica oggi.

    Un oracolo indipendente vale piu' di dieci esempi scritti da chi ha scritto
    anche la formula: questi confronti sono cio' che ha stabilito sia la
    convenzione di calcolo sia la data di regolamento, e restano il modo di
    accorgersi se una delle due cambia.
    """

    def test_three_bonds_match_the_published_accrued(self) -> None:
        import requests

        from app.services.borsa_italiana import BorsaItalianaDataService
        from app.services.borsa_italiana_parsing import italian_number, page_fields

        service = BorsaItalianaDataService()
        for isin in ("IT0005425233", "CA135087D358", "IT0005532723"):
            with self.subTest(isin=isin):
                profile = service.fetch_profile(isin)
                page = requests.get(
                    "https://www.borsaitaliana.it/borsa/obbligazioni/mot/btp/"
                    f"scheda/{isin}.html",
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=30,
                ).text
                published = italian_number(page_fields(page).get("rateolordo"))
                self.assertIsNotNone(published)

                computed = accrued_interest(
                    {**profile, "instrument_type": "bond"},
                    dt.date.today(),
                    quantity=10000,
                )
                assert computed is not None
                # Il pubblicato e' per 100 di nominale, il calcolato per 10.000.
                self.assertAlmostEqual(
                    computed.amount / 100, float(published), places=2
                )
