from __future__ import annotations

import json
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest

from hava import veri
from hava.haftalik import (
    BIZIM,
    WEB_KAYIT_SURUMU,
    IstasyonHaftasi,
    Yigin,
    bant_kapsamasi,
    baslangic_gunleri,
    es_kaynaklar,
    gun_saat_dizisi,
    gunluk_tablo,
    gunluk_uc_hatasi,
    hata_tablosu,
    hedef_gunleri,
    kazanma_orani,
    ortak_maske,
    saatlik_cerceve,
    sapma_duzeltilmis,
    sehir_tablosu,
    web_kaydi,
    yerlestir,
    yigin,
)

HEDEFLER = [date(2026, 12, 5), date(2026, 12, 6), date(2026, 12, 7)]


def test_hedef_ve_baslangic_gunleri() -> None:
    hedefler = hedef_gunleri(date(2026, 12, 11), 7)
    assert hedefler[0] == date(2026, 12, 5)
    assert hedefler[-1] == date(2026, 12, 11)
    baslangiclar = baslangic_gunleri(hedefler)
    assert baslangiclar[0] == date(2026, 11, 29)  # ilk hedef günü 7 gün önceden görür
    assert baslangiclar[-1] == date(2026, 12, 11)  # son hedef günü 1 gün önceden görür
    assert len(baslangiclar) == 13


def test_yerlestir_ongoru_gununu_dogru_satira_yazar() -> None:
    dizi = np.full((7, 3, 24), np.nan)
    tahmin = np.repeat(np.arange(7.0), 24)  # k. günün değeri k
    yerlestir(dizi, HEDEFLER, date(2026, 12, 4), tahmin)
    # Başlangıç 4 Aralık: 5 Aralık 2. gün (satır 1), 6 Aralık 3. gün, 7 Aralık 4. gün.
    assert np.all(dizi[1, 0] == 1.0)
    assert np.all(dizi[2, 1] == 2.0)
    assert np.all(dizi[3, 2] == 3.0)
    assert np.isfinite(dizi).sum() == 3 * 24

    yerlestir(dizi, HEDEFLER, date(2026, 12, 7), tahmin)
    assert np.all(dizi[0, 2] == 0.0)  # son hedef gün, 1 gün önceden
    assert np.isfinite(dizi).sum() == 4 * 24


def test_gun_saat_dizisi_eksik_saati_nan_yapar() -> None:
    saatler = pd.date_range("2026-12-05 00:00", periods=30, freq="h")
    dizi = gun_saat_dizisi(pd.Series(np.arange(30.0), index=saatler), HEDEFLER[:2])
    assert dizi.shape == (2, 24)
    assert dizi[0, 23] == 23.0
    assert dizi[1, 5] == 29.0
    assert np.isnan(dizi[1, 6:]).all()


def test_sapma_duzeltilmis_sabit_farki_giderir() -> None:
    saatler = pd.date_range("2026-10-01 00:00", "2026-12-20 23:00", freq="h")
    gercek = 10.0 + 5.0 * np.sin(np.arange(saatler.size) * 2 * np.pi / 24)
    olcum = pd.Series(gercek, index=saatler)
    olcum[olcum.index >= pd.Timestamp("2026-12-05")] = 999.0  # gelecek kullanılmamalı
    nwp = pd.DataFrame({f"g{gun}": gercek - 2.0 - gun for gun in veri.ONGORU_GUNLERI}, index=saatler)
    tahmin = sapma_duzeltilmis(olcum, nwp, date(2026, 12, 5))
    beklenen = gercek[saatler >= pd.Timestamp("2026-12-05")][:168]
    assert tahmin.shape == (168,)
    assert np.allclose(tahmin, beklenen)


def _yigin() -> Yigin:
    """2 istasyon, 2 öngörü günü, 2 gün. A her saatte 1 °C, B 2 °C hatalı; C'nin 2. günü yok."""
    olcum = np.zeros((2, 2, 24))
    olcum[0, 0, :4] = np.nan  # ölçümsüz saatler
    a = np.ones((2, 2, 2, 24))
    b = np.full((2, 2, 2, 24), 2.0)
    b[1, 0, 1, 0] = np.nan  # B'nin tek eksik saati ortak maskeden düşer
    c = np.full((2, 2, 2, 24), 3.0)
    c[:, 1] = np.nan
    return Yigin(olcum=olcum, tahmin={"A": a, "B": b, "C": c})


def test_ortak_maske_ve_hata_tablosu() -> None:
    y = _yigin()
    maske, kaynaklar = ortak_maske(y, 0)
    assert kaynaklar == ["A", "B", "C"]
    assert int(maske.sum()) == 96 - 4 - 1
    _, kaynaklar_2 = ortak_maske(y, 1)
    assert kaynaklar_2 == ["A", "B"]

    tablo, saatler = hata_tablosu(y)
    assert saatler == [91, 92]
    assert tablo.loc["A", "1. gün"] == pytest.approx(1.0)
    assert tablo.loc["B", "2. gün"] == pytest.approx(2.0)
    assert tablo.loc["C", "1. gün"] == pytest.approx(3.0)
    assert np.isnan(tablo.loc["C", "2. gün"])
    assert tablo.loc["A", "1-2 ort."] == pytest.approx(1.0)
    assert np.isnan(tablo.loc["C", "1-2 ort."])


def test_kazanma_orani_ve_gunluk_uc_hatasi() -> None:
    y = _yigin()
    oran = kazanma_orani(y, bizim="A")
    assert oran.loc["B", "1. gün"] == pytest.approx(100.0)
    assert oran.loc["C", "1. gün"] == pytest.approx(100.0)
    assert np.isnan(oran.loc["C", "2. gün"])
    assert "A" not in oran.index

    uclar = gunluk_uc_hatasi(y, 0)
    assert uclar.attrs["istasyon_gun"] == 4
    assert uclar.loc["A", "en yüksek"] == pytest.approx(1.0)
    assert uclar.loc["B", "en düşük"] == pytest.approx(2.0)


def _hafta(kod: str, ad: str, hata: float) -> IstasyonHaftasi:
    olcum = np.tile(np.arange(24.0), (3, 1))
    olcum[2, 12:] = np.nan
    tahmin = {
        BIZIM: np.tile(olcum + hata, (7, 1, 1)),
        "Open-Meteo": np.tile(olcum + 2 * hata, (7, 1, 1)),
    }
    bant = np.stack([np.tile(olcum - 1.0, (7, 1, 1)), np.tile(olcum + 1.0, (7, 1, 1))])
    bant[:, 6] = np.stack([olcum + 5.0, olcum + 6.0])  # 7. günde ölçüm bandın dışında
    return IstasyonHaftasi(kod=kod, ad=ad, olcum=olcum, tahmin=tahmin, bant=bant)


def test_sehir_tablosu_gunluk_tablo_ve_bant() -> None:
    haftalar = [_hafta("LTFM", "İstanbul Havalimanı", 1.0), _hafta("LTAC", "Ankara Esenboğa", 0.5)]
    sehir = sehir_tablosu(haftalar, 0)
    assert list(sehir.index) == ["İstanbul", "Ankara"]
    assert sehir.loc["İstanbul", BIZIM] == pytest.approx(1.0)
    assert sehir.loc["Ankara", "Open-Meteo"] == pytest.approx(1.0)

    gunluk = gunluk_tablo(haftalar[0], HEDEFLER, 0)
    assert list(gunluk.index) == ["05.12", "06.12", "07.12"]
    assert gunluk.loc["05.12", "Ölçüm"] == "0 / 23"
    assert gunluk.loc["05.12", BIZIM] == "1 / 24"
    assert gunluk.loc["07.12", "Ölçüm"] == "0 / 11"  # yalnız ölçümlü saatler
    assert gunluk.loc["07.12", "Open-Meteo"] == "2 / 13"

    kapsama = bant_kapsamasi(haftalar)
    assert kapsama[0] == pytest.approx(100.0)
    assert kapsama[6] == pytest.approx(0.0)

    y = yigin(haftalar)
    assert y.olcum.shape == (2, 3, 24)
    assert y.tahmin[BIZIM].shape == (2, 7, 3, 24)

    uzun = saatlik_cerceve(haftalar, HEDEFLER)
    assert len(uzun) == 2 * 7 * 3 * 24
    assert {"istasyon", "zaman_utc", "ongoru_gunu", "olcum", BIZIM, "alt_p10", "ust_p90"} <= set(
        uzun.columns
    )


def test_nwp_model_tablolari_eksik_gunu_nan_yapar() -> None:
    saatlik: dict[str, list[float | None] | list[str]] = {
        "time": ["2026-12-05T00:00", "2026-12-05T01:00"],
        "temperature_2m_previous_day1_ecmwf_ifs025": [5.0, None],
        "temperature_2m_previous_day1_gfs_seamless": [6.0, 6.5],
        "temperature_2m_previous_day2_gfs_seamless": [7.0, 7.5],
    }
    tablolar = veri.nwp_model_tablolari(saatlik, ("ecmwf_ifs025", "gfs_seamless"))
    ecmwf, gfs = tablolar["ecmwf_ifs025"], tablolar["gfs_seamless"]
    assert list(ecmwf.columns) == [f"g{gun}" for gun in veri.ONGORU_GUNLERI]
    assert ecmwf["g1"].iloc[0] == 5.0
    assert np.isnan(ecmwf["g1"].iloc[1])
    assert ecmwf["g2"].isna().all()
    assert gfs["g2"].tolist() == [7.0, 7.5]
    assert gfs.index[1] == pd.Timestamp("2026-12-05 01:00")

    tek = veri.nwp_model_tablolari(
        {"time": ["2026-12-05T00:00"], "temperature_2m_previous_day1": [4.0]}, ("best_match",)
    )
    assert tek["best_match"]["g1"].tolist() == [4.0]


def _kopyali_haftalar() -> list[IstasyonHaftasi]:
    """Open-Meteo ile aynı değerleri taşıyan, 7. günü olmayan bir ICON kaynağı ekler."""
    haftalar = []
    for kod, ad, hata in (("LTFM", "İstanbul Havalimanı", 1.0), ("LTAC", "Ankara Esenboğa", 0.5)):
        hafta = _hafta(kod, ad, hata)
        icon = hafta.tahmin["Open-Meteo"].copy()
        icon[6] = np.nan
        haftalar.append(
            IstasyonHaftasi(
                kod=hafta.kod,
                ad=hafta.ad,
                olcum=hafta.olcum,
                tahmin={**hafta.tahmin, "ICON": icon},
                bant=hafta.bant,
            )
        )
    return haftalar


def test_es_kaynaklar_kopyayi_bulur() -> None:
    y = yigin(_kopyali_haftalar())
    assert es_kaynaklar(y) == {"ICON": "Open-Meteo"}
    assert es_kaynaklar(yigin([_hafta("LTFM", "İstanbul Havalimanı", 1.0)])) == {}


def test_web_kaydi_json_olur_ve_kopyayi_birlestirir() -> None:
    kayit = web_kaydi(_kopyali_haftalar(), HEDEFLER, datetime(2026, 12, 12, 17, 5, tzinfo=UTC))
    metin = json.dumps(kayit, ensure_ascii=False, allow_nan=False)  # NaN kalmamalı
    geri = json.loads(metin)
    assert geri["uretildi"] == "2026-12-12T17:05Z"
    assert (geri["ilk_gun"], geri["son_gun"]) == ("2026-12-05", "2026-12-07")
    assert [kaynak["ad"] for kaynak in geri["kaynaklar"]] == [BIZIM, "Open-Meteo"]
    assert geri["surum"] == WEB_KAYIT_SURUMU
    assert geri["kaynaklar"][1]["etiket"] == "Open-Meteo"
    assert geri["kaynaklar"][1]["aciklama"] == "ham tahmin; 1–6. günde ICON ile aynı"
    assert geri["gun_kaynaklari"] == [BIZIM, "Open-Meteo"]
    assert geri["hata"][BIZIM] == [0.75] * 7  # (1,0 + 0,5) / 2
    assert geri["hata"]["Open-Meteo"][0] == 1.5
    assert len(geri["saat"]) == 7
    assert geri["uclar"][BIZIM]["ust"][0] == 0.75
    assert geri["kapsama"][0] == 100
    assert geri["kapsama"][6] == 0

    istanbul = geri["sehirler"][0]
    assert (istanbul["kod"], istanbul["sehir"]) == ("LTFM", "İstanbul")
    assert istanbul["hata"][BIZIM][0] == 1.0
    ilk_gun = istanbul["gunler"][0]
    assert ilk_gun["gun"] == "2026-12-05"
    assert ilk_gun["olcum"] == [0.0, 23.0]
    assert ilk_gun["tahmin"][BIZIM][0] == [1.0, 24.0]
    assert len(ilk_gun["tahmin"]["Open-Meteo"]) == 7
    son_gun = istanbul["gunler"][2]
    assert son_gun["olcum"] == [0.0, 11.0]  # yalnız ölçümlü saatler
    assert son_gun["tahmin"][BIZIM][0] == [1.0, 12.0]


def test_gun_araligi() -> None:
    from hava.haftalik import _gun_araligi

    assert _gun_araligi([1, 2, 3, 4, 5, 6, 7], 7) == ""
    assert _gun_araligi([1, 2, 3, 4, 5, 6], 7) == "1–6. günde "
    assert _gun_araligi([1, 3], 7) == "1., 3. günde "
