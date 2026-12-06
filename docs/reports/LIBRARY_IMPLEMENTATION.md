# Kütüphane Veri Yönetimi — Teknik Rapor

Bu belge LIB-001–LIB-006 kapsamındaki hedefleri, mevcut uygulamaları ve kalan işleri takip eder. Kullanıcıya yönelik kurulum ve kullanım bilgileri için kök dizindeki [README.md](../../README.md) dosyasına bakın.

## Kapsam ve hedefler

| Kod | Konu | Hedef |
|---|---|---|
| LIB-001 | Kütüphane bütünlüğü denetimi | Metadata, bölüm kayıtları ve yerel dosyaları karşılaştırmak |
| LIB-002 | Eksik/hatalı kayıt tespiti | Eksik, boş, bozuk ve sahipsiz kayıtları raporlamak |
| LIB-003 | Güvenli onarım | Kullanıcı seçimiyle, geri alınabilir şekilde sınırlı onarım yapmak |
| LIB-004 | Sayaç uzlaştırma | İndirilen ve çevrilen sayıları gerçek dosya durumuyla eşleştirmek |
| LIB-005 | Yedekleme/geri yükleme | Kayıtları ve roman içeriklerini ayrı kapsamlarla korumak |
| LIB-006 | Büyük kütüphane görünümü | Listeleme ve aramayı büyük koleksiyonlarda verimli tutmak |

## LIB-001 — Kütüphane ve bölüm bütünlüğü denetimi

- Roman metadata kayıtlarını, bölüm kayıtlarını ve yerel dosyaları karşılaştırmak.
- Denetimi kullanıcı tarafından başlatılabilir yapmak; büyük kütüphanelerde ilerleme ve sonuç özeti göstermek.
- Raporlarda romanı, bölüm kimliğini, sorun türünü ve ilgili dosya yolunu belirtmek.
- Denetimi salt okunur tutmak; kullanıcı onayı olmadan kayıt veya dosya silmemek.

**İlk uygulama:** `core/library_audit.py` ile salt okunur denetim temeli eklendi. Eksik/bozuk metadata ve bölüm kayıtları, eksik/boş dosyalar, dosya-kayıt eşleşmeleri, yetkisiz dosya yolları, sahipsiz bölüm/çeviri dosyaları ve sayaç uyuşmazlıkları raporlanır. Testler `tests/test_library_audit.py` içindedir.

## LIB-002 — Eksik dosya ve hatalı kayıt tespiti

- Dosyası bulunmayan bölüm kayıtlarını ve kaydı bulunmayan yerel bölüm dosyalarını tespit etmek.
- Boş, okunamayan veya beklenen biçimde olmayan dosyaları belirlemek.
- Boş/eksik başlık, geçersiz bölüm numarası, yinelenen kimlik ve bozuk metadata kayıtlarını raporlamak.
- Orijinal bölüm, çeviri ve çeviri başarısızlığında saklanan orijinal yedeği birbirinden ayırmak.

**İlk uygulama:** Denetim altyapısı bu sorun türlerinin önemli bölümünü raporlar. Belirsiz veya yıkıcı olabilecek sorunlar otomatik düzeltilmez.

## LIB-003 — Güvenli veri onarımı

- Denetim raporundan seçilen sorunlar için onarım seçenekleri sunmak.
- Dosya/kayıt silme veya yeniden oluşturma işlemlerini varsayılan olarak otomatik yapmamak.
- Onarım öncesinde etkilenen kayıtları yedeklemek ve yapılan değişiklikleri raporlamak.
- Uygun işlemler için geri alınabilir onarım akışı sağlamak.

**İlk teslimat:** Denetim raporundan seçilen `downloaded_chapter_count` ve `translated_chapter_count` metadata/index uyuşmazlıkları düzeltilebilir. Dosyası mevcut ve boş olmayan, ancak `downloaded` işareti kapalı bölüm kayıtları da seçilerek indirilmiş olarak işaretlenebilir; metadata/index indirme sayaçları eşitlenir.

Onarım öncesinde kayıt kapsamı güvenlik yedeği alınır; roman metinleri kopyalanmaz veya değiştirilmez. İşlem öncesinde denetim yeniden çalıştırılır ve geçersiz hâle gelen seçimler reddedilir. Değişiklikler `data/repair_history.jsonl` dosyasına eski/yeni değerler ve yedek yolu ile yazılır. Yazma hatasında değiştirilen JSON dosyaları önceki bayt içeriklerine döndürülür.

Eksik dosyalar, sahipsiz dosyalar, çeviri dosyası/işareti uyuşmazlıkları, bozuk JSON ve diğer belirsiz sorunlar bu aşamada otomatik onarılmaz; yalnızca raporlanır. Testler `tests/test_library_repair.py` içindedir.

## LIB-004 — İndirilen ve çevrilen bölüm sayaçları

- İndirilen sayısını yalnızca geçerli ve mevcut orijinal bölüm dosyalarına göre hesaplamak.
- Çevrilen sayısını yalnızca geçerli çeviri içeriğine göre hesaplamak.
- Çeviri başarısızlığında saklanan orijinal metni başarılı çeviri saymamak.
- Site toplamını, keşfedilen, indirilen ve çevrilen bölüm sayılarını ayrı tutmak.

**Uygulama notu:** Denetim, metadata/index sayaç uyuşmazlıklarını raporlar. Çeviri yedeği ile gerçek çevirinin ayrımı denetim ve sayaç hesaplamasında korunur. Daha geniş otomatik sayaç uzlaştırması kontrollü onarım kapsamına alınmalıdır.

## LIB-005 — Yedekleme ve geri yükleme

- `library.json`, `metadata.json` ve `chapters.json` dosyalarını içeren küçük kayıt yedeğini roman metinlerinden ayrı tutmak.
- Bölüm metinleri, bilgi sayfası ve çeviri dosyalarını içeren roman içerik yedeğini ayrı ve isteğe bağlı çalıştırmak.
- Yedek kapsamını ve tarih-saatini belirtmek; yedekleri listeleyip seçtirmek.
- SHA-256 ve arşiv yolu kontrolleriyle bütünlüğü doğrulamak.
- Geri yükleme öncesinde yalnızca aynı kapsam için otomatik güvenlik yedeği almak.
- Kayıt yedeği geri yüklenirken roman metinlerine; içerik yedeği geri yüklenirken metadata ve bölüm kayıtlarına dokunmamak.
- Hata durumunda değiştirilen dosyaları geri almak.
- Görünüm ve pencere ayarlarını kütüphane yedeğine dahil etmemek.

**İlk teslimat:** `core/library_backup.py` ve yedekleme/geri yükleme arayüzü eklendi. Kayıt ve içerik yedekleri ayrı tutulur. Geri yükleme seçilen kapsamı snapshot olarak geri getirir; o kapsamdaki daha yeni dosyalar kaldırılır, diğer kapsam korunur. SHA-256 ve arşiv yolu kontrolleri, aynı kapsam için otomatik güvenlik yedeği ve dosya bazlı geri alma uygulanır. İndirme/çeviri çalışırken yedekleme ve geri yükleme engellenir. Testler `tests/test_library_backup.py` içindedir.

## LIB-006 — Büyük kütüphanelerde listeleme ve arama

- Roman listesini ve bölüm listesini büyük koleksiyonlarda daha verimli yüklemek.
- Başlık, yazar, site ve okuma/indirme/çeviri durumlarında arama ve filtreleme sağlamak.
- Gereksiz tam liste yenilemelerini ve arayüzün uzun süre bloklanmasını azaltmak.
- Dosya bütünlüğü taramasını her liste açılışında zorunlu kılmamak.
- Arama/listeleme sonuçlarında mevcut roman ve bölüm kimliklerini korumak.

**İlk uygulama:** Ana kütüphane yenilemesinde her romanın `chapters.json` dosyası sırayla açılıp yeniden yazılmaz. Liste küçük `library.json` indeksinden oluşturulur; eski bölüm kayıtları roman açıldığında tembel olarak normalleştirilir ve yalnızca o romanın satırı güncellenir. Roman araması başlık, yazar, site adı/kimliği ve klasör adında eşleşme arar.

Daha ileri indeksleme ve büyük liste sayfalaması ayrı geliştirme işidir; bu raporda tamamlanmış kabul edilmez.

## Durum özeti

Bu geliştirme dalındaki uygulamalar:

- LIB-001/002 için salt okunur denetim temeli
- LIB-003 için seçilmiş sayaç uyuşmazlıkları ve doğrulanmış indirme işareti için sınırlı güvenli onarım
- LIB-004 için sayaç farklarını ve çeviri/orijinal yedek ayrımını denetleme
- LIB-005 için ayrı kapsamlı yedekleme ve geri yükleme
- LIB-006 için indeks tabanlı listeleme ve tembel bölüm kaydı normalleştirme

Kalan işler: LIB-003 kapsamındaki diğer onarımlar, LIB-004 için daha kapsamlı kontrollü uzlaştırma ve LIB-006 için ileri indeksleme/sayfalama. Her değişiklik CI ve kullanıcı verisi üzerinde güvenli regresyon testleriyle doğrulanmalıdır.

**Önerilen sıra:** LIB-001 → LIB-002 → LIB-004 → LIB-005 → LIB-003 → LIB-006. Güvenli onarımdan önce yedekleme ve geri yükleme altyapısının hazır olması veri kaybı riskini azaltır.
