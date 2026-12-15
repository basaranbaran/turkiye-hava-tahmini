"""Yayındaki verinin yaşını ölçer.

GitHub zamanlanmış çalışmaların çoğunu başlatmaz. Bu yüzden iş akışı sık zamanlanır.
Zamanlanmış çalışma önce bu denetimi yapar. Veri tazeyse çalışma burada biter:
model yüklenmez, yayın yapılmaz.

Modül yalnız standart kitaplığı kullanır. İş akışı onu bağımlılıkları kurmadan çalıştırır.
"""

from __future__ import annotations

import argparse
import json
import os
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

# hava.site ve hava.haftalik "uretildi" damgasını bu biçimde yazar.
DAMGA_BICIMI = "%Y-%m-%dT%H:%MZ"
VARSAYILAN_ESIK_DAKIKA = 150


def veri_yasi(belge: object, simdi: datetime) -> timedelta | None:
    """Belgenin `uretildi` damgasından bu yana geçen süre. Damga okunamazsa None."""
    if not isinstance(belge, dict):
        return None
    damga = belge.get("uretildi")
    if not isinstance(damga, str):
        return None
    try:
        uretildi = datetime.strptime(damga, DAMGA_BICIMI).replace(tzinfo=UTC)
    except ValueError:
        return None
    return simdi - uretildi


def taze_mi(yas: timedelta | None, esik: timedelta) -> bool:
    """Yaş biliniyorsa ve eşikten küçükse veri tazedir.

    Bilinmeyen yaş ve gelecekteki damga taze sayılmaz: şüphede güncelleme çalışır.
    """
    return yas is not None and timedelta(0) <= yas < esik


def yayindaki_belge(adres: str, zaman_asimi: float = 30.0) -> object | None:
    """Yayındaki JSON belgesini indirir. İndirilemezse ya da çözülemezse None."""
    if not adres.startswith("https://"):
        return None
    try:
        with urllib.request.urlopen(adres, timeout=zaman_asimi) as yanit:  # noqa: S310
            return json.loads(yanit.read().decode("utf-8"))
    except (OSError, ValueError):
        return None


def cikti_yaz(taze: bool, dosya: Path | None) -> None:
    """Sonucu GitHub Actions adım çıktısına yazar. Dosya yoksa bir şey yazmaz."""
    if dosya is None:
        return
    with dosya.open("a", encoding="utf-8") as akis:
        akis.write(f"taze={'true' if taze else 'false'}\n")


def main(argv: list[str] | None = None) -> int:
    ayristirici = argparse.ArgumentParser(description="Yayındaki verinin yaşına bakar.")
    ayristirici.add_argument("adres", help="Yayındaki tahmin.json adresi (https)")
    ayristirici.add_argument("--esik-dakika", type=int, default=VARSAYILAN_ESIK_DAKIKA)
    secenekler = ayristirici.parse_args(argv)

    yas = veri_yasi(yayindaki_belge(secenekler.adres), datetime.now(UTC))
    taze = taze_mi(yas, timedelta(minutes=secenekler.esik_dakika))
    if yas is None:
        print("Yayındaki verinin yaşı okunamadı. Güncelleme çalışır.")
    else:
        dakika = int(yas.total_seconds() // 60)
        karar = "Güncelleme atlanır." if taze else "Güncelleme çalışır."
        print(f"Yayındaki veri {dakika} dakikalık. Eşik {secenekler.esik_dakika} dakika. {karar}")

    cikti = os.environ.get("GITHUB_OUTPUT")
    cikti_yaz(taze, Path(cikti) if cikti else None)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
