"""F4 — reading SPK's bulletin and deciding which fund a paragraph is about.

The source is a PDF of a legal bulletin laid out in multi-column tables, so the
extracted text arrives with names broken across lines. Every test here guards
either that breakage or the asymmetry the matcher is built on: missing a match
costs one item on a page, inventing one attaches a regulatory decision to a fund
it has nothing to do with.
"""

from __future__ import annotations

import pytest
from market_data_svc.tefas_funds import disclosures as spk

pytestmark = pytest.mark.unit


# --- Normalisation ----------------------------------------------------------


def test_turkish_casing_folds_both_ways() -> None:
    """`i` upper-cases to `İ` and `ı` to `I` in Turkish, so a naive upper() puts
    the bulletin's "İncir" and the registry's "INCIR" in different alphabets."""
    assert spk.normalise("İncir Portföy") == spk.normalise("INCIR PORTFOY")
    assert spk.normalise("Şemsiye Fonu") == "SEMSIYE FONU"


def test_broken_line_whitespace_collapses() -> None:
    assert spk.normalise("Yedinci Girişim  Sermayesi\nYatırım") == "YEDINCI GIRISIM SERMAYESI YATIRIM"


# --- Manager brands ---------------------------------------------------------


def test_the_brand_is_what_sits_before_portfoy() -> None:
    assert spk.manager_brand("AK PORTFÖY YÖNETİMİ A.Ş.") == "AK"
    assert spk.manager_brand("GARANTİ PORTFÖY YÖNETİMİ A.Ş.") == "GARANTI"
    assert spk.manager_brand("RE-PIE PORTFÖY YÖNETİMİ A.Ş.") == "RE-PIE"


def test_a_name_without_portfoy_has_no_brand() -> None:
    assert spk.manager_brand("TGS DIŞ TİCARET A.Ş.") is None


# --- Matching ---------------------------------------------------------------

_BRANDS = {"AKP": "AK", "GRP": "ONE", "NCR": "INCIR", "VPF": "V"}


def test_a_manager_is_matched_where_it_is_named() -> None:
    text = "İncir Portföy Yönetimi AŞ Gayrimenkul Şemsiye Fonu'nun kuruluşuna izin verilmesi"
    _funds, managers = spk.match_item(text, fund_titles={}, manager_brands=_BRANDS)
    assert managers == {"NCR"}


def test_a_short_brand_does_not_match_inside_another_word() -> None:
    """ "BURAK PORTFÖY" contains "AK PORTFÖY" as a substring. Attaching an SPK
    decision to the wrong manager is far worse than leaving it unlinked."""
    _funds, managers = spk.match_item("Burak Portföy Yönetimi AŞ hakkında", fund_titles={}, manager_brands=_BRANDS)
    assert managers == set()


def test_a_real_mention_still_matches_when_a_lookalike_is_present() -> None:
    _funds, managers = spk.match_item(
        "Burak Portföy Yönetimi AŞ ve Ak Portföy Yönetimi A.Ş.",
        fund_titles={},
        manager_brands=_BRANDS,
    )
    assert managers == {"AKP"}


def test_a_fund_is_matched_on_its_full_title() -> None:
    titles = {"XYZ": spk.normalise("İncir Portföy Birinci Para Piyasası (TL) Fonu")}
    funds, _managers = spk.match_item(
        "4. İncir Portföy Birinci Para Piyasası (TL) Fonu'nun katılma paylarının ihracı",
        fund_titles=titles,
        manager_brands={},
    )
    assert funds == {"XYZ"}


# --- Bulletin structure -----------------------------------------------------

_BULLETIN = """
______________________________________________________________________________
MERKEZ Eskişehir Yolu 8.Km No:156 06530 ANKARA Tel: (312) 292 90 90 www.spk.gov.tr
1
SERMAYE PİYASASI KURULU
BÜLTENİ
A. DUYURU VE İLKE KARARLARI
1. İncir Portföy Yönetimi AŞ Gayrimenkul Şemsiye Fonu'nun kuruluşuna izin verilmesi talebi
olumlu karşılanmıştır ve ilgili belgeler onaylanmıştır.
2. Kısa
B. DİĞER
1. Aşağıda ünvanlarına yer verilen fonların tasfiye edilmelerine izin verilmesi talepleri olumlu
karşılanmış, gerekli işlemler tamamlanmıştır.
"""


def test_items_are_split_on_the_bulletins_own_numbering() -> None:
    items = spk.split_items(_BULLETIN, year=2026, number=49)
    # "2. Kısa" is a heading fragment, below the minimum length.
    assert [i.reference for i in items] == ["2026/49 · A1", "2026/49 · B1"]


def test_page_furniture_is_not_folded_into_an_item() -> None:
    """SPK repeats its address block on every page; without dropping it the text
    lands inside whichever item straddles the break and shows up in the summary."""
    items = spk.split_items(_BULLETIN, year=2026, number=49)
    assert all("Eskişehir Yolu" not in item.text for item in items)
    assert all("www.spk.gov.tr" not in item.text for item in items)


def test_an_item_keeps_its_continuation_lines() -> None:
    items = spk.split_items(_BULLETIN, year=2026, number=49)
    assert "ilgili belgeler onaylanmıştır" in items[0].text


# --- Sector news ------------------------------------------------------------


def test_industry_news_is_recognised_without_a_company_name() -> None:
    """Of 75 items across three Turkish economy feeds, one mentioned funds and
    named no company. Requiring a manager empties this source entirely."""
    assert spk.is_sector_news("SPK düzenlemesinin yatırım fonlarında yoğunlaşmayı önlemesi bekleniyor")


def test_unrelated_economy_news_is_not_industry_news() -> None:
    assert not spk.is_sector_news("Borsa İstanbul günü düşüşle tamamladı")
    # "fon" alone also means a government fund or a capital-increase fund.
    assert not spk.is_sector_news("Sermaye artırımından elde edilen fonun kullanımı")


# --- RSS --------------------------------------------------------------------


def test_rss_items_are_read_without_a_parser_dependency() -> None:
    xml = """<rss><channel>
      <item><title><![CDATA[Fon haberi]]></title>
        <link>https://example.test/a</link>
        <description>Bir <b>özet</b></description>
        <pubDate>Sun, 31 Aug 2026 10:00:00 +0300</pubDate></item>
      <item><title>Başlıksız link yok</title></item>
    </channel></rss>"""
    items = spk.parse_rss(xml, source="test")
    assert len(items) == 1
    assert items[0].title == "Fon haberi"
    assert items[0].summary == "Bir özet"
    assert items[0].published is not None
    assert items[0].published.isoformat() == "2026-08-31"


def test_item_keys_are_unique_even_when_references_collide() -> None:
    """Bulletin 2026/53 really does produce two items numbered "F1" — a section
    heading laid out inside a table is not recognised as one. Keying on the
    reference would let the second silently overwrite the first."""
    text = """
A. BIR
1. Birinci maddenin metni yeterince uzun olmalı ki elenmesin, bu yüzden uzatıyoruz.
1. Aynı numarayı taşıyan ikinci bir madde, bölüm başlığı tanınmadığı için burada.
"""
    items = spk.split_items(text, year=2026, number=53)
    assert len({i.reference for i in items}) == 1, "the collision this guards must be reproducible"
    assert len({i.key for i in items}) == len(items)
