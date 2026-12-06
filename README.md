# NovelReader2

Python tabanlı masaüstü roman kütüphanesi. Desteklenen sitelerden roman bölümlerini indirir, orijinal metinleri saklar, bölümleri Türkçeye çevirebilir ve yerel arşivden okumanızı sağlar.

## Özellikler

- Desteklenen sitelerden roman bilgisi ve bölüm indirme
- İndirmeyi durdurma ve eksik bölümlerden devam etme
- Orijinal metinleri ve çevirileri ayrı saklama
- Google Translate tabanlı Türkçe çeviri
- Roman, bölüm ve okuma geçmişi yönetimi
- Ayrı Reader penceresi ve okuma konumunu koruma
- Siteye özel metin temizleme ve Words Filter
- Görünüm ve okuma ayarlarını kişiselleştirme
- Kayıtları ve roman içeriklerini ayrı yedekleme/geri yükleme

## Kurulum

Gereksinimler: Windows 10/11, Python 3.10 veya üzeri ve internet bağlantısı.

1. Depoyu ZIP olarak indirin veya Git ile klonlayın.
2. Proje klasöründe Komut İstemi açın.
3. Bağımlılıkları yükleyin:

```bat
py -m pip install -r requirements.txt
```

4. Uygulamayı `reader.bat` dosyasına çift tıklayarak başlatın. Alternatif:

```bat
py app.py
```

## Kullanım

### Roman ekleme ve indirme

1. **Downloads** sekmesine geçin.
2. Desteklenen sitedeki romanın ilk bölüm URL'sini girin.
3. **Romanı Ekle / Bilgileri Yenile** düğmesine basın.
4. Romanı seçip indirilecek bölüm sayısını girin.
5. **İndirmeyi başlat** düğmesine basın.

Bölüm sayısı:
- Pozitif sayı: En fazla belirtilen sayıda yeni bölüm indirir.
- `0`: Mevcut eksik bölümlerin tamamını indirmeyi dener.

İndirme durdurulabilir; daha sonra kayıtlı bölüm bilgilerinden devam edilebilir.

### Çeviri

1. **Novel List** sekmesinde romanı seçin.
2. Çeviri miktarını girin.
3. **Çeviriyi başlat** düğmesine basın.

`0`, indirilmiş ve henüz çevrilmemiş uygun bölümlerin tamamını işlemeyi dener. Orijinal metin korunur; çeviri ayrı dosyada tutulur. Başarısız çeviri için saklanan orijinal metin, başarılı çeviri olarak sayılmaz.

### Bölüm okuma

1. **Novel List** sekmesinde romanı seçin.
2. **Bölümleri Aç** düğmesine basın.
3. **Chapters** sekmesinden bölümü seçip orijinal metni veya çeviriyi açın.
4. **Reader** ekranında önceki/sonraki bölüm kontrollerini kullanın.

**Ayrı Pencerede Oku** tek bir ek Reader penceresi açar. Ana Reader ile bölüm ve gezinme durumu senkronize edilir; ayrı pencerede bölüm değiştirmek ana uygulamanın sekmesini kendiliğinden değiştirmez.

### Words Filter

**Words Filter** sekmesinde siteyi seçin ve kaldırılmasını istediğiniz kelime/ifadeleri satır satır girip kaydedin. Filtre, yeni indirilen metinlerin temizlenmesinde ve çeviri öncesinde uygulanır. Önceden oluşturulmuş çeviriler otomatik olarak yeniden üretilmez.

### Ayarlar

**Ayarlar** sekmesinden tema, renkler, yazı tipi, yazı boyutu ve satır aralığı düzenlenebilir. Değişiklikleri **Uygula ve kaydet** ile saklayın. Aynı sekmede yedekleme ve geri yükleme araçları bulunur.

### Yedekleme ve geri yükleme

Ayarlar sekmesindeki yedekleme bölümünden iki ayrı yedek türü oluşturabilirsiniz:

- **Kayıt yedeği:** Kütüphane, roman metadata ve bölüm kayıtlarını saklar.
- **Roman içerik yedeği:** Orijinal bölüm metinlerini, bilgi sayfasını ve çeviri dosyalarını saklar.

İki yedek türü birbirinden bağımsızdır. Geri yükleme yalnızca seçilen yedeğin kapsamını değiştirir; işlem öncesinde aynı kapsam için güvenlik yedeği alınır. İndirme veya çeviri çalışırken yedekleme/geri yükleme yapılamaz.

## Desteklenen siteler

- **FreeWebNovel** — bölüm bağlantısı zinciri
- **NovelBuddy** — bölüm bağlantısı zinciri
- **WebNovel** — bölüm API zinciri

WebNovel desteği, okuyucudaki sonsuz kaydırmayı taklit etmek yerine API yanıtındaki sonraki bölüm kimliğini takip eder. Kilitli/VIP bölümler veya WebNovel API değişiklikleri indirmeyi etkileyebilir. Site sayfaları ve erişim yöntemleri değişebileceğinden destek her roman için garanti edilmez.

Yeni sitelerin çoğu `sites/` altındaki JSON yapılandırmalarıyla eklenebilir. Farklı API veya özel davranış gereken siteler için adapter kullanılabilir.

## Veri ve güvenlik

Kullanıcı verileri proje içindeki `data/` klasöründe tutulur. Uygulamayı güncellerken bu klasörü silmeyin veya yeni sürüm dosyalarıyla değiştirmeyin. Güncellemeden önce yedek alın.

- `data/novels/`: Roman metadata, bölüm kayıtları, orijinal metinler ve çeviriler
- `data/backups/`: Oluşturulan ZIP yedekleri
- `data/appearance_settings.json`: Görünüm tercihleri

Romanı kütüphaneden silmek yerel kayıtları ve bölüm dosyalarını kaldırabilir. Silme onayını dikkatle kontrol edin.

## Sorun giderme

Uygulama açılmıyorsa proje klasöründe şu komutları çalıştırarak hata mesajını kontrol edin:

```bat
py --version
py -m pip install -r requirements.txt
py app.py
```

Roman bilgisi veya bölüm indirilemiyorsa URL'yi, siteye tarayıcıdan erişimi ve uygulamanın işlem günlüğünü kontrol edin. Site yapısı/API değişmiş olabilir.

Çeviri başarısızsa internet bağlantısını kontrol edin ve daha küçük bir bölüm grubuyla tekrar deneyin. Çeviri, üçüncü taraf Google Translate tabanlı `googletrans-py` paketini kullanır; resmî Google Translate API hizmeti değildir ve erişim garantisi yoktur.

## Katkıda bulunma

Hata bildirimlerinde işletim sistemi, Python sürümü, kullanılan site, tekrar üretme adımları ve ilgili hata günlüğünü ekleyin. Günlükleri paylaşmadan önce özel URL ve kişisel bilgileri kaldırın.
