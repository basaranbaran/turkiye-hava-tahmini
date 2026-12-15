# Türkiye Hava Tahmini (TimesFM 3.0)

TimesFM 3.0 ile nokta hava tahmini üretir. Tahmini gerçek istasyon ölçümüyle sınar.

Canlı sayfa: <https://baranbasaran.com/hava-tahmini>

## Kurulum

```bash
uv sync
```

Model Apple Silicon'da MLX ile çalışır. Linux'ta PyTorch (CPU) ile çalışır.
İki arka uç aynı girdide en çok 0,02 °C farklı sonuç verir.
Arka ucu zorlamak için `HAVA_ARKA_UC` ortam değişkenine `mlx` ya da `torch` yaz.

## Birim testleri

```bash
uv run pytest -q
```

## Geriye dönük test

```bash
uv run python -m hava.backtest --degisken sicaklik --adim-gun 1
```

- `--degisken` üç değer alır: `sicaklik`, `ruzgar`, `yagis`.
- İlk çalıştırma model dosyasını indirir (1,3 GB, Hugging Face önbelleği).
- İlk çalıştırma ölçüm ve NWP verisini `data/` klasörüne indirir.
- Sonuç tabloları `sonuclar/` klasörüne yazılır. Dosya adı değişken adıyla başlar.
- `--timesfm-yok` seçeneği yalnızca referans yöntemleri çalıştırır.

Günlük yağış miktarı (mm) ayrı bir testtir:

```bash
uv run python -m hava.yagis_miktari
```

- İlk çalıştırma NOAA GHCNh yıl dosyalarını indirir (toplam yaklaşık 150 MB).
- Betik yalnız 06:00 UTC raporlarını `data/` klasörüne yazar. Yıl dosyalarını saklamaz.

### Tarih seçimi

İki test de `--test-baslangic` ve `--test-bitis` seçeneklerini kabul eder. Tarih biçimi `YYYY-AA-GG`. Seçilen aralık, tahminin yapıldığı günlerdir (iki uç dahil).

```bash
uv run python -m hava.backtest --degisken sicaklik --adim-gun 1 --test-baslangic 2026-07-01 --test-bitis 2026-07-31
```

```bash
uv run python -m hava.yagis_miktari --test-baslangic 2026-06-01 --test-bitis 2026-08-31
```

- Saatlik testte seçilebilen günler: 2025-08-26 – 2026-11-24.
- Günlük yağış testinde seçilebilen günler: 2025-07-27 – 2026-11-24.
- Bu aralıkta seçim yeni veri indirmez.
- Varsayılan dönem dışındaki sonuç dosyalarının adına dönem eklenir. Örnek: `sonuclar/sicaklik_2026-07-01_2026-07-31_gun.csv`.
- Kısa dönemde güven aralıkları geniştir. Tek bir ayın sonucunu genel sonuç sayma.

## Canlı tahmin (sıcaklık)

```bash
uv run python -m hava.tahmin --istasyon LTFM
```

- Betik son 92 günün ölçümünü ve güncel NWP tahminini indirir.
- Tahmin, son ölçümden sonraki saatte başlar ve 168 saat sürer.
- Ekrana günlük en düşük ve en yüksek sıcaklık yazılır (Türkiye saati).
- Saatlik tahmin ve %10–%90 bandı `sonuclar/tahminler/` klasörüne yazılır.
- `--istasyon` bir ICAO kodu alır. Örnek: LTFM, LTAC, LTBJ, LTAI, LTCE.

Canlı tahminde NWP girdisi en güncel tahmindir ve öngörü gününe göre hizalanmaz. Geriye dönük testte bu girdi 24 saat ya da daha eskiydi. Canlı tahminin kendi doğruluğu ölçülmedi.

### Geçmiş bir gün için tahmin ve ölçüm

```bash
uv run python -m hava.tahmin --istasyon LTFM --tarih 2026-11-10
```

- Betik tahmini o gün 03:00'te (Türkiye saati, 00:00 UTC) yapılmış gibi üretir.
- Betik yalnız o saatten önceki ölçümü kullanır.
- Ufkun k. günü için k gün önce yayımlanmış NWP tahmini kullanılır. Kural geriye dönük testteki kuralın aynısıdır.
- Ekrana gün gün tahmin, ölçüm, ortalama mutlak hata ve bant kapsaması yazılır.
- `hata` sütunu TimesFM 3.0 + NWP içindir. `nwp_hata` sütunu ham NWP içindir.
- Saatlik tablo `sonuclar/tahminler/` klasörüne `_gecmis.csv` ekiyle yazılır.
- `--tarih` dünden eski ya da dün olmalıdır. NWP arşivi 24 Mart 2021'de başlar.
- Son 7 gün içindeki bir tarihte ölçümü olmayan saatler tabloya girmez.

Kontrol: LTFM, 2026-11-10 için betik 1,21 °C (TimesFM 3.0 + NWP) ve 1,59 °C (ham NWP) verdi. Geriye dönük test aynı gün için aynı iki değeri verir.

Tek bir günün sonucu genel doğruluğu göstermez. Genel sonuç için geriye dönük teste bak.

## Web sayfası

```bash
uv run python -m hava.site --sun
```

- Betik 6 şehrin canlı tahminini üretir ve `web/data/tahmin.json` dosyasına yazar. Bu adım 1–2 dakika sürer.
- Şehirler: İstanbul, Ankara, İzmir, Bodrum, Antalya, Erzurum. Liste `hava/istasyonlar.py` içindeki `SITE_ISTASYONLARI`'dır.
- Bodrum ölçümü Milas-Bodrum Havalimanı'ndan (LTFE) gelir. Havalimanı Bodrum merkeze kuş uçuşu yaklaşık 32 km uzaktadır.
- Bodrum geriye dönük testte yoktur. İki geçmiş gün denemesinde hata 2,30 °C ve 1,62 °C, bant kapsaması %57 ve %66 çıktı.
- Betik sonra sayfayı `http://localhost:5180` adresinde yayınlar. Sunucuyu Ctrl+C ile durdur.
- Veriyi yenilemek için komutu yeniden çalıştır. `--sun` olmadan betik yalnız veriyi üretir.
- Sayfada şehir seçimi, son ölçüm, 48 saatlik şerit, günlük liste, sıcaklık eğrisi ve bilgi kutuları vardır.
- Sıcaklık ve belirsizlik bandı TimesFM 3.0 + NWP tahminidir.
- Simge, yağış ve rüzgâr tahmini ham Open-Meteo NWP değeridir. Model bunları düzeltmez.
- Veri 6 saatten eskiyse sayfa bir uyarı gösterir.
- Sayfa dış kaynak yüklemez. Dosyalar: `web/index.html`, `web/site.css`, `web/site.js`.
- Sayfanın altında "Geçen haftanın karnesi" bölümü vardır. Bölüm son 7 tam günü ölçümle karşılaştırır.
  - Üstteki 1–7 düğmeleri tahminin kaç gün önceden yapıldığını seçer.
  - "Ortalama hata" kartı kaynakları seçili şehir için sıralar. Karttaki ikinci düğme 6 şehrin ortalamasını gösterir.
  - Sayı hatadır: küçük sayı ve kısa çubuk daha doğru tahmin demektir. İlk satır "en doğru" rozetini taşır.
  - 5–11 Aralık'ta, 1 gün önceden, yöntem Bodrum ve Erzurum'da birinci oldu. İstanbul'da birinciliği Open-Meteo + düzeltme ile paylaştı (0,65 °C). İzmir ve Antalya'da üçüncü, Ankara'da dördüncü oldu.
  - İkinci kart seçili şehrin gün gün en yüksek ve en düşük değerini verir: ölçüm, bizim tahmin, Open-Meteo, ECMWF, GFS.
  - Aynı komut bu veriyi `web/data/karsilastirma.json` dosyasına yazar. Dosya dünle biten haftayı içeriyorsa komut onu yeniden üretmez.
  - Yöntem ve sınırlar için "Son haftanın karşılaştırması" başlığına bak.

## Otomatik güncelleme

Sayfa verisini GitHub Actions üretir: [.github/workflows/guncelle.yml](.github/workflows/guncelle.yml).

- Hedef, verinin yaklaşık 3 saatte bir yenilenmesidir. `main` dalına gönderim ve elle başlatma veriyi hemen yeniler.
- GitHub zamanlanmış çalışmaların çoğunu başlatmaz. Bu yüzden zamanlama saatte iki kez dener.
- Zamanlanmış çalışma önce yayındaki verinin yaşına bakar (`hava/tazelik.py`). Veri 150 dakikadan yeniyse çalışma orada biter.
- `baranbasaran.com/hava-tahmini` sayfasında veri 3 saatten eskiyse "Yenile" düğmesi çıkar. Düğme bu iş akışını başlatır.
- Düğme iş akışını `tazelik_denetimi` girdisiyle başlatır. İki kişi aynı anda basarsa ikinci çalışma güncellemeyi atlar.
- Düğmenin sunucu tarafı sitenin Cloudflare Worker'ındadır. GitHub jetonu orada gizli değişkendir; bu depoda durmaz.
- Yenileme yaklaşık 10 dakika sürer. Sayfa dakikada bir yeni veriye bakar ve veriyi kendisi yükler.
- İş akışı önce birim testlerini çalıştırır. Sonra `uv run python -m hava.site` ile veriyi üretir.
- İş akışı `web/` klasörünü GitHub Pages'e yükler.
- Geçen haftanın karşılaştırması günde bir kez yeniden hesaplanır. Diğer çalışmalar yayındaki dosyayı kullanır.
- Dörtten az şehir üretilirse yayın yapılmaz. Eski veri yayında kalır.
- Veri 6 saatten eskiyse sayfa uyarı gösterir.

`baranbasaran.com/hava-tahmini` sayfası `web/` klasörünün kopyasıdır. Sayfa veriyi GitHub Pages'ten okur.
Yerelde ve GitHub Pages'te sayfa kendi `data/` klasörünü okur (`web/site.js` içinde `VERI_KOKU`).

GitHub, 60 gün hiç gönderim almayan depoda zamanlanmış iş akışını durdurur. O durumda iş akışını Actions sekmesinden yeniden etkinleştir.

## Son haftanın karşılaştırması

```bash
uv run python -m hava.haftalik
```

- Betik son 7 tam günü alır. Ölçümü, 8 hava durumu modelini ve iki yöntemi karşılaştırır. Çalışma yaklaşık 1 dakika sürer.
- Her hedef gün için 1–7 gün önceden yapılan tahmin kullanılır. Kural, geriye dönük testteki kuralın aynısıdır.
- Gün 00:00 UTC'de (03:00 TSİ) başlar.
- Hava durumu modelleri Open-Meteo arşivindeki ham tahminlerdir: ECMWF, GFS, ICON, UKMO, Météo-France, GEM, JMA. Uygulamaların kendi düzeltmesi bu veride yoktur.
- `Open-Meteo` satırı Türkiye'de 1–6. günlerde ICON ile aynıdır. ICON arşivinde 7. gün yoktur.
- `OM+sapma` basit bir yöntemdir: Open-Meteo tahmini + son 30 günün saatlik sapması.
- Bütün kaynaklar aynı saatlerle ölçülür. Arşivinde bir öngörü günü olmayan model o sütunda boştur.
- Seçenekler: `--bitis YYYY-AA-GG` (son hedef gün), `--gun N` (gün sayısı, en çok 31), `--ongoru K` (şehir ve gün tablolarının öngörü günü).
- Çıktı: `sonuclar/haftalik/haftalik_<ilk>_<son>_hata.csv` ve `_saatlik.csv`.

Sonuç (12 Aralık 2026'da çalıştırıldı; 6 şehir; ortalama mutlak hata, °C):

| Kaynak | 5–11 Aralık: 1 gün | 3 gün | 7 gün | 14 Kasım–11 Aralık: 1 gün | 3 gün | 7 gün |
|:--|--:|--:|--:|--:|--:|--:|
| TimesFM 3.0 + NWP | 1,02 | 1,20 | 2,18 | 1,03 | 1,38 | 2,12 |
| Open-Meteo + sapma düzeltmesi | 1,24 | 1,24 | 2,29 | 1,21 | 1,41 | 2,19 |
| Open-Meteo (ICON) | 1,26 | 1,22 | 2,47 | 1,19 | 1,35 | 2,37 |
| Météo-France | 1,35 | 1,67 | – | 1,43 | 1,67 | – |
| ECMWF | 1,44 | 1,51 | 2,51 | 1,53 | 1,63 | 2,41 |
| UKMO | 1,57 | 1,77 | – | 1,57 | 1,74 | – |
| JMA | 1,60 | 1,71 | 2,61 | 1,86 | 1,97 | 2,64 |
| GFS | 1,76 | 2,09 | 2,69 | 1,78 | 1,96 | 2,84 |
| GEM | 1,83 | 2,21 | 3,52 | 1,70 | 1,90 | 2,87 |

- 1 gün önceden TimesFM 3.0 + NWP iki dönemde de en düşük hatayı verdi.
- 2–4 gün önceden Open-Meteo (ICON) ile fark yok denecek kadar küçük. 28 günlük pencerede 3. günde Open-Meteo biraz daha iyi.
- 5–11 Aralık'ta günlük en düşük sıcaklıkta yöntem daha iyi (1,20 ve 1,61 °C). Günlük en yüksek sıcaklıkta daha iyi değil (0,92 ve 0,83 °C).
- 5–11 Aralık'taki kazancın büyük kısmı Erzurum ve Bodrum'dan gelir. Erzurum olmadan 1. gün hatası 0,91 ve 1,00 °C'dir.
- Bir hafta küçük bir örnektir. Aynı haftanın günleri birbirine bağlıdır.

## Değişkenler

| Değişken | Ölçüm (METAR) | NWP (Open-Meteo) | Ölçüt |
|:--|:--|:--|:--|
| Sıcaklık | `tmpc`, °C, tam derece | `temperature_2m` | Ortalama mutlak hata |
| Rüzgâr hızı | `sknt`, km/sa birimine çevrilir | `wind_speed_10m` | Ortalama mutlak hata |
| Yağış olayı | `wxcodes`: ölçüm anında yağış var/yok | `precipitation`, mm/sa | Brier puanı |

METAR yağış miktarını vermez. Bu yüzden yağış bir olay olarak test edilir: ölçüm anında yağış var mı?

## Yöntemler

| Yöntem | Kullandığı bilgi |
|:--|:--|
| Süreklilik | Son 24 saatin ölçümü |
| Son 30 günün yağış oranı | Yalnız yağışta: sabit olasılık |
| NWP ham | Open-Meteo'nun o an elde olan tahmini. Yağışta 0,1 mm/sa ve üstü "yağış var" sayılır |
| NWP + sapma düzeltme | Sıcaklık ve rüzgâr: NWP + son 30 günün saatlik ortalama hatası, her öngörü günü için ayrı |
| NWP + kalibrasyon | Yağış: NWP miktarına göre geçmişteki yağış oranı, her öngörü günü için ayrı |
| TimesFM 3.0 (yalnız geçmiş) | Son 2048 saatin ölçümü |
| TimesFM 3.0 + NWP | Son 2048 saatin ölçümü + NWP tahmini (ortak değişken) |

- Her yöntem yalnızca tahmin başlangıcından önce bilinen veriyi kullanır.
- Uzak öngörü günlerinin NWP tahmini başka bir modelden gelir ve sistematik fark taşır.
- Sıcaklıkta ve rüzgârda TimesFM'in NWP girdisi 1. gün tahmininin düzeyine hizalanır.

## Sonuçlar (12 Aralık 2026)

Dönem 2025-12-01 – 2026-11-30. 5 istasyon, 1.768 tahmin başlangıcı, 7 gün ufuk.

### Sıcaklık: ortalama mutlak hata, °C

| Yöntem | 1. gün | 2. gün | 3. gün | 4. gün | 5. gün | 6. gün | 7. gün |
|:--|--:|--:|--:|--:|--:|--:|--:|
| Süreklilik | 2,17 | 2,84 | 3,13 | 3,35 | 3,50 | 3,59 | 3,64 |
| TimesFM 3.0 (yalnız geçmiş) | 1,66 | 2,47 | 2,76 | 2,93 | 3,00 | 3,05 | 3,08 |
| NWP ham | 1,21 | 1,29 | 1,39 | 1,54 | 1,88 | 2,12 | 2,30 |
| NWP + sapma düzeltme | 1,06 | 1,17 | 1,29 | 1,44 | 1,76 | 2,03 | 2,13 |
| TimesFM 3.0 + NWP | 0,94 | 1,12 | 1,24 | 1,40 | 1,70 | 1,95 | 2,09 |

%10–%90 bandının kapsaması (beklenen %80): %81, %80, %76, %71, %63, %59, %59.

### Rüzgâr hızı: ortalama mutlak hata, km/sa

| Yöntem | 1. gün | 2. gün | 3. gün | 4. gün | 5. gün | 6. gün | 7. gün |
|:--|--:|--:|--:|--:|--:|--:|--:|
| Süreklilik | 7,25 | 8,32 | 8,61 | 8,66 | 8,62 | 8,78 | 8,82 |
| NWP ham | 6,95 | 7,09 | 7,23 | 7,48 | 7,75 | 8,05 | 7,95 |
| TimesFM 3.0 (yalnız geçmiş) | 5,34 | 6,45 | 6,63 | 6,69 | 6,67 | 6,68 | 6,66 |
| NWP + sapma düzeltme | 4,60 | 4,81 | 5,06 | 5,37 | 5,85 | 6,28 | 6,59 |
| TimesFM 3.0 + NWP | 3,83 | 4,16 | 4,52 | 4,86 | 5,63 | 6,10 | 6,61 |

%10–%90 bandının kapsaması (beklenen %80): %80, %79, %76, %73, %67, %64, %63.

### Yağış olayı: Brier puanı (düşük olan iyi)

Test döneminde saatlerin %9,8'i yağışlıydı.

| Yöntem | 1. gün | 2. gün | 3. gün | 4. gün | 5. gün | 6. gün | 7. gün |
|:--|--:|--:|--:|--:|--:|--:|--:|
| Süreklilik | 0,148 | 0,159 | 0,164 | 0,161 | 0,165 | 0,165 | 0,164 |
| NWP ham | 0,110 | 0,117 | 0,129 | 0,142 | 0,153 | 0,168 | 0,200 |
| TimesFM 3.0 (yalnız geçmiş) | 0,088 | 0,097 | 0,098 | 0,098 | 0,099 | 0,097 | 0,096 |
| Son 30 günün yağış oranı | 0,086 | 0,086 | 0,087 | 0,087 | 0,087 | 0,087 | 0,086 |
| TimesFM 3.0 + NWP | 0,065 | 0,073 | 0,077 | 0,081 | 0,091 | 0,097 | 0,100 |
| NWP + kalibrasyon | 0,065 | 0,069 | 0,074 | 0,077 | 0,081 | 0,084 | 0,084 |

Yağışta TimesFM ek kazanç getirmedi. Basit NWP kalibrasyonu aynı ya da daha iyi sonuç verdi.

### Günlük yağış miktarı (mm/gün)

Ölçüm NOAA GHCNh arşivinden gelir: 06:00 UTC raporundaki 24 saatlik toplam. Gün, 06:00 UTC'de biten 24 saattir. Tahmin 06:00 UTC'de yapılır. TimesFM 512 günlük geçmiş kullanır. 5 istasyon, 1.726 tahmin başlangıcı.

İstasyonlar: İstanbul Sarıyer, Ankara (merkez), İzmir Adnan Menderes, Antalya, Erzurum. İstanbul Havalimanı ve Ankara Esenboğa için yağış miktarı yoktur.

Ortalama mutlak hata:

| Yöntem | 1. gün | 2. gün | 3. gün | 4. gün | 5. gün | 6. gün | 7. gün |
|:--|--:|--:|--:|--:|--:|--:|--:|
| Son 30 günün ortalaması | 2,80 | 2,83 | 2,84 | 2,85 | 2,86 | 2,88 | 2,87 |
| Hep kuru (0 mm) | 1,84 | 1,83 | 1,81 | 1,81 | 1,82 | 1,82 | 1,79 |
| TimesFM 3.0 (yalnız geçmiş) | 1,84 | 1,90 | 1,89 | 1,87 | 1,87 | 1,87 | 1,84 |
| NWP ham | 1,80 | 1,87 | 1,98 | 2,00 | 2,15 | 2,31 | 2,54 |
| TimesFM 3.0 + NWP (yüzdelik ortalaması) | 1,72 | 1,77 | 1,91 | 1,92 | 2,08 | 2,26 | 2,37 |
| TimesFM 3.0 + NWP (medyan) | 1,58 | 1,63 | 1,76 | 1,70 | 1,83 | 2,01 | 2,10 |
| NWP + 90 günlük ölçek düzeltme | 1,53 | 1,59 | 1,79 | 1,89 | 2,15 | 2,29 | 2,41 |

Karekök ortalama kare hata:

| Yöntem | 1. gün | 2. gün | 3. gün | 4. gün | 5. gün | 6. gün | 7. gün |
|:--|--:|--:|--:|--:|--:|--:|--:|
| Hep kuru (0 mm) | 7,69 | 7,67 | 7,56 | 7,56 | 7,57 | 7,58 | 7,55 |
| TimesFM 3.0 (yalnız geçmiş) | 7,52 | 7,68 | 7,64 | 7,59 | 7,60 | 7,59 | 7,55 |
| Son 30 günün ortalaması | 7,45 | 7,51 | 7,42 | 7,44 | 7,50 | 7,52 | 7,52 |
| TimesFM 3.0 + NWP (yüzdelik ortalaması) | 6,53 | 6,31 | 7,04 | 6,29 | 6,55 | 7,31 | 8,09 |
| TimesFM 3.0 + NWP (medyan) | 6,49 | 6,29 | 7,05 | 6,20 | 6,42 | 7,11 | 7,81 |
| NWP ham | 6,38 | 6,74 | 6,85 | 6,10 | 6,50 | 7,08 | 7,84 |
| NWP + 90 günlük ölçek düzeltme | 5,63 | 5,63 | 6,13 | 6,04 | 7,54 | 7,36 | 7,68 |

- Ortalama mutlak hata yanıltıcıdır: "hep kuru" tahmini bile ham NWP kadar iyi puan alır. Günlerin çoğu kurudur.
- TimesFM yalnız geçmişle "hep kuru" tahminden ayırt edilemez.
- İlk 2 günde en iyi yöntem ölçek düzeltilmiş NWP'dir.
- TimesFM + NWP'nin 4-7. gündeki mutlak hata kazancı, tahmini sıfıra yaklaştırmasından gelir.
- Kare hatada yöntemler arasındaki farklar güven aralığının içindedir. Birkaç şiddetli yağış günü sonucu belirler.

Ölçüm varsayımı: istasyonlar kuru günde yağış grubunu göndermez. Rapor var ama yağış grubu yoksa gün 0 mm sayılır. Test dönemindeki ölçüm toplamları: Sarıyer 713 mm, Ankara 449 mm, İzmir 878 mm, Antalya 921 mm, Erzurum 389 mm.

## Test edilmeyenler

- Saatlik yağış miktarı. Kaynakta yalnız 24 saatlik toplam var.
- İnce ayar (fine-tuning).
- Regresyon tabanlı ya da çarpımsal NWP düzeltmesi.
- Canlı tahminin doğruluğu.

## Veri kaynakları

- Saatlik ölçüm: Iowa State IEM METAR arşivi.
- Günlük yağış miktarı: NOAA NCEI GHCNh (Global Historical Climatology Network hourly) arşivi.
- NWP: Open-Meteo Previous Runs API. Ücretsiz katman ticari olmayan kullanım içindir (CC BY 4.0).

## Lisans notu

TimesFM 3.0 ağırlıkları yalnızca ticari olmayan kullanıma açıktır. Ticari kullanım için TimesFM 2.5 (Apache-2.0) ya da BigQuery ML gerekir.
