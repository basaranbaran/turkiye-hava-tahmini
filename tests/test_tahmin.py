from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from hava import modeller
from hava.backtest import gun_bazli_kapsama
from hava.tahmin import (
    gecmis_girdi_hazirla,
    genel_karsilastirma,
    girdi_hazirla,
    gunluk_ozet,
    istasyon_adi,
    karsilastirma_ozeti,
    saatlik_tablo,
)

BAGLAM, UFUK = 48, 24


def _veri(son_olcum: str = "2026-12-12 14:00") -> tuple[pd.Series, pd.DataFrame]:
    saatler = pd.date_range("2026-12-01 00:00", "2026-12-20 23:00", freq="h")
    olcum = pd.Series(np.arange(saatler.size, dtype=float), index=saatler)
    olcum[olcum.index > pd.Timestamp(son_olcum)] = np.nan
    nwp = pd.DataFrame(
        {"g0": 100.0 + np.arange(saatler.size), "g1": 200.0 + np.arange(saatler.size)},
        index=saatler,
    )
    return olcum, nwp


def test_girdi_hazirla_son_olcumden_sonra_baslar() -> None:
    olcum, nwp = _veri()
    girdi = girdi_hazirla(olcum, nwp, BAGLAM, UFUK)
    assert girdi.son_olcum == pd.Timestamp("2026-12-12 14:00")
    assert girdi.saatler[0] == pd.Timestamp("2026-12-12 15:00")
    assert len(girdi.saatler) == UFUK
    # Bağlam son ölçümle biter ve yalnızca ölçüm içerir.
    son_konum = olcum.index.get_loc(girdi.son_olcum)
    np.testing.assert_array_equal(girdi.baglam, np.arange(son_konum - BAGLAM + 1, son_konum + 1))


def test_girdi_hazirla_ortak_degisken_gecmiste_g1_gelecekte_g0() -> None:
    olcum, nwp = _veri()
    girdi = girdi_hazirla(olcum, nwp, BAGLAM, UFUK)
    son_konum = olcum.index.get_loc(girdi.son_olcum)
    assert girdi.ortak.shape == (BAGLAM + UFUK,)
    np.testing.assert_array_equal(
        girdi.ortak[:BAGLAM], 200.0 + np.arange(son_konum - BAGLAM + 1, son_konum + 1)
    )
    np.testing.assert_array_equal(
        girdi.ortak[BAGLAM:], 100.0 + np.arange(son_konum + 1, son_konum + 1 + UFUK)
    )
    np.testing.assert_array_equal(girdi.nwp, girdi.ortak[BAGLAM:])


def test_girdi_hazirla_kucuk_boslugu_doldurur() -> None:
    olcum, nwp = _veri()
    olcum[pd.Timestamp("2026-12-12 10:00")] = np.nan
    girdi = girdi_hazirla(olcum, nwp, BAGLAM, UFUK)
    assert not np.isnan(girdi.baglam).any()


def test_girdi_hazirla_cok_eksik_olcumu_reddeder() -> None:
    olcum, nwp = _veri()
    olcum[pd.Timestamp("2026-12-11 00:00") : pd.Timestamp("2026-12-11 12:00")] = np.nan
    with pytest.raises(ValueError, match="eksik"):
        girdi_hazirla(olcum, nwp, BAGLAM, UFUK)


def test_girdi_hazirla_ufku_kapsamayan_nwp_reddeder() -> None:
    olcum, nwp = _veri(son_olcum="2026-12-20 12:00")
    with pytest.raises(ValueError, match="kapsamıyor"):
        girdi_hazirla(olcum, nwp, BAGLAM, UFUK)


def test_saatlik_tablo_turkiye_saatine_cevirir() -> None:
    olcum, nwp = _veri()
    girdi = girdi_hazirla(olcum, nwp, BAGLAM, UFUK)
    yuzdelik = np.tile(np.arange(1.0, 10.0), (UFUK, 1))
    tablo = saatlik_tablo(girdi, yuzdelik)
    assert tablo["zaman_utc"].iloc[0] == pd.Timestamp("2026-12-12 15:00")
    assert tablo["zaman_tr"].iloc[0] == pd.Timestamp("2026-12-12 18:00")  # UTC+3
    assert (tablo["alt_p10"] == 1.0).all()
    assert (tablo["tahmin"] == 5.0).all()
    assert (tablo["ust_p90"] == 9.0).all()


def test_gunluk_ozet_yerel_gune_gore_gruplar() -> None:
    zaman_tr = pd.date_range("2026-12-12 18:00", periods=30, freq="h")
    saatlik = pd.DataFrame(
        {
            "zaman_tr": zaman_tr,
            "tahmin": np.arange(30, dtype=float),
            "nwp_ham": np.arange(30, dtype=float) + 1,
        }
    )
    ozet = gunluk_ozet(saatlik)
    assert list(ozet["saat"]) == [6, 24]
    assert list(ozet["en_dusuk"]) == [0.0, 6.0]
    assert list(ozet["en_yuksek"]) == [5.0, 29.0]
    assert list(ozet["nwp_en_yuksek"]) == [6.0, 30.0]


def test_istasyon_adi() -> None:
    assert istasyon_adi("LTFM") == "İstanbul Havalimanı"
    assert istasyon_adi("LTFE") == "Bodrum Milas Havalimanı"
    assert istasyon_adi("XXXX") == "XXXX"


def test_site_istasyonlari_test_istasyonlarini_ve_bodrumu_icerir() -> None:
    from hava.istasyonlar import ISTASYONLAR, SITE_ISTASYONLARI

    kodlar = [istasyon.kod for istasyon in SITE_ISTASYONLARI]
    assert len(kodlar) == len(set(kodlar)) == len(ISTASYONLAR) + 1
    assert set(ISTASYONLAR) <= set(SITE_ISTASYONLARI)
    assert [i.ad.split()[0] for i in SITE_ISTASYONLARI if i.kod == "LTFE"] == ["Bodrum"]


def test_gun_bazli_kapsama() -> None:
    gercek = np.zeros((2, 48))
    gercek[0, 0] = np.nan  # eksik ölçüm sayılmaz
    alt = np.full((2, 48), -1.0)
    ust = np.full((2, 48), 1.0)
    ust[:, 24:36] = -0.5  # 2. günün yarısında ölçüm bandın dışında
    np.testing.assert_allclose(gun_bazli_kapsama(gercek, alt, ust), [1.0, 0.5])


def test_yuzdelik_sutun_konumlari() -> None:
    assert (modeller.ALT, modeller.MEDYAN, modeller.UST) == (0, 4, 8)


def _gecmis_veri() -> tuple[pd.Series, pd.DataFrame]:
    saatler = pd.date_range("2026-09-01 00:00", "2026-11-20 23:00", freq="h")
    olcum = pd.Series(5.0, index=saatler)
    olcum[olcum.index >= pd.Timestamp("2026-11-10")] = 1000.0  # tahmin anından sonraki ölçüm
    nwp = pd.DataFrame({f"g{gun}": 10.0 * gun for gun in range(1, 8)}, index=saatler)
    nwp["g0"] = 999.0  # en güncel tahmin; geçmiş gün tahmininde kullanılmamalı
    return olcum, nwp


def test_gecmis_girdi_0000_utc_de_baslar_ve_sonraki_olcumu_kullanmaz() -> None:
    olcum, nwp = _gecmis_veri()
    girdi = gecmis_girdi_hazirla(olcum, nwp, date(2026, 11, 10), baglam=240, ufuk=168)
    assert girdi.saatler[0] == pd.Timestamp("2026-11-10 00:00")
    assert len(girdi.saatler) == 168
    assert girdi.son_olcum == pd.Timestamp("2026-11-09 23:00")
    np.testing.assert_array_equal(girdi.baglam, np.full(240, 5.0))
    np.testing.assert_array_equal(girdi.olcum, np.full(168, 1000.0))


def test_gecmis_girdi_k_gun_icin_k_gun_once_yayimlanan_tahmini_kullanir() -> None:
    olcum, nwp = _gecmis_veri()
    girdi = gecmis_girdi_hazirla(olcum, nwp, date(2026, 11, 10), baglam=240, ufuk=168)
    np.testing.assert_array_equal(girdi.nwp[::24], [10, 20, 30, 40, 50, 60, 70])
    # Ortak değişken: geçmişte g1, gelecekte g1 düzeyine hizalanmış tahmin.
    assert girdi.ortak.shape == (240 + 168,)
    np.testing.assert_allclose(girdi.ortak, 10.0)
    assert 999.0 not in girdi.nwp


def test_gecmis_girdi_uzun_ufku_ve_eksik_veriyi_reddeder() -> None:
    olcum, nwp = _gecmis_veri()
    with pytest.raises(ValueError, match="ufuk"):
        gecmis_girdi_hazirla(olcum, nwp, date(2026, 11, 10), baglam=240, ufuk=192)
    with pytest.raises(ValueError, match="NWP arşivi"):
        gecmis_girdi_hazirla(olcum, nwp, date(2026, 11, 18), baglam=240, ufuk=168)
    olcum[olcum.index < pd.Timestamp("2026-11-10")] = np.nan
    with pytest.raises(ValueError, match="eksik"):
        gecmis_girdi_hazirla(olcum, nwp, date(2026, 11, 10), baglam=240, ufuk=168)


def test_saatlik_tablo_gecmis_gunde_olcum_sutununu_ekler() -> None:
    olcum, nwp = _gecmis_veri()
    girdi = gecmis_girdi_hazirla(olcum, nwp, date(2026, 11, 10), baglam=240, ufuk=24)
    tablo = saatlik_tablo(girdi, np.tile(np.arange(9.0), (24, 1)))
    assert list(tablo["olcum"]) == [1000.0] * 24
    assert tablo["zaman_tr"].iloc[0] == pd.Timestamp("2026-11-10 03:00")


def _karsilastirma_tablosu() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "zaman_tr": pd.date_range("2026-11-10 03:00", periods=4, freq="h"),
            "tahmin": [10.0, 12.0, 14.0, 16.0],
            "alt_p10": [9.0, 11.0, 13.0, 15.0],
            "ust_p90": [11.0, 13.0, 15.0, 17.0],
            "nwp_ham": [10.0, 10.0, 10.0, 10.0],
            "olcum": [11.0, 15.0, np.nan, 16.0],
        }
    )


def test_karsilastirma_ozeti_yalniz_olcumlu_saatleri_sayar() -> None:
    satir = karsilastirma_ozeti(_karsilastirma_tablosu()).iloc[0]
    assert satir["saat"] == 3
    assert satir["hata"] == pytest.approx((1 + 3 + 0) / 3)
    assert satir["nwp_hata"] == pytest.approx((1 + 5 + 6) / 3)
    assert satir["bant_ici"] == pytest.approx(100 * 2 / 3)
    assert satir["tahmin_en_dusuk"] == 10.0 and satir["olcum_en_dusuk"] == 11.0
    assert satir["tahmin_en_yuksek"] == 16.0 and satir["olcum_en_yuksek"] == 16.0


def test_genel_karsilastirma() -> None:
    tablo = _karsilastirma_tablosu()
    metin = genel_karsilastirma(tablo)
    assert "3 ölçümlü saat" in metin and "1.33 °C" in metin and "4.00 °C" in metin and "%67" in metin
    assert genel_karsilastirma(tablo.assign(olcum=np.nan)) == "Bu dönem için ölçüm yok."
