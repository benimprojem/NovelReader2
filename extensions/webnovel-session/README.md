# NovelReader WebNovel Session Bridge

Bu eklenti, Chrome'da zaten açık olan WebNovel oturumunun çerezlerini, yalnızca kullanıcının başlattığı aktarım sırasında NovelReader masaüstü uygulamasına gönderir.

## Kurulum (Chrome)

1. NovelReader2 deposundaki `extensions/webnovel-session` klasörünü bilgisayarınıza indirin.
2. Chrome'da `chrome://extensions` adresini açın.
3. **Geliştirici modu**nu etkinleştirin.
4. **Paketlenmemiş öğe yükle** seçeneğiyle bu klasörü seçin.
5. Chrome'da WebNovel hesabınıza normal şekilde giriş yapın.

## Kullanım

1. NovelReader2'de Downloads sekmesinde **Chrome oturumunu al** düğmesine basın.
2. Uygulama CDP bağlantısını bulamazsa geçici yerel aktarım sunucusu başlatır ve bağlantı bilgisini panoya kopyalar.
3. Chrome araç çubuğundan **NovelReader WebNovel Session Bridge** eklentisini açın.
4. Panodaki port ve tek kullanımlık anahtarı kutuya yapıştırın.
5. **Oturumu aktar** düğmesine basın. Uygulama aktarımı otomatik algılar ve çerezleri işletim sisteminin kimlik bilgisi kasasına kaydeder.

Aktarım yalnızca `127.0.0.1` üzerinden, uygulama açıkken ve rastgele tek kullanımlık anahtarla yapılır. Yerel sunucu aktarım sonrası veya zaman aşımında kapanır. Eklenti Chrome profilini, kayıtlı parolaları veya diğer sitelerin çerezlerini okumaz. Sadece `webnovel.com` alanına ait çerezleri alır.

Bu eklenti Chrome Web Store'da yayımlanmış değildir; yerel olarak yüklenir.
