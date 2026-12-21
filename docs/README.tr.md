# 🚀 haze-release

[🇬🇧 English](../README.md)

Yazılım güncellemesini izler, nasıl bittiğini bir kez bildirir.

"Güncelleme başladı" bir sonuç değildir. Bu paket gerçek sonu bekler, hangi son olduğunu ayırır ve bir kez bildirir.
Arada bilgisayar yeniden başlasa da aynı sonucu ikinci kez bildirmez.

## Kimin işine yarar?

- Site, sunucu ya da ev sistemi güncelleyip ekranın başından kalkıyorsanız
- Sohbete on değil bir mesaj gelsin istiyorsanız
- Daha yeni başlamış bir betikten "tamam" cevabı aldıysanız

## Kurulum

Python 3.10 ya da üstü yeter, başka kütüphane istemez:

```sh
pip install "haze-release @ git+https://github.com/yarimbyte/haze-release@v0.1.1"
```

## Kullanım

İki küçük fonksiyon yazarsınız: `read` güncellemenin ne durumda olduğunu söyler, `notify` haberi gönderir. Bu örnekte
güncelleme betiği `site-2.4.txt` dosyasına `running`, `done`, `failed` ya da `rolled_back` yazıyor:

```python
import time
from pathlib import Path

from haze_release import Follower, Status


def read(name):
    # Kaynağınız: dosya, web adresi, GitHub API ...
    return Status(Path(f"{name}.txt").read_text().strip())


def notify(result):
    # Kanalınız: sohbet, mail, telefon bildirimi ...
    print(f"{result.name}: {result.status}")


follower = Follower("releases.db", read=read, notify=notify, timeout=3 * 60 * 60)
follower.start("site-2.4")

while True:
    follower.check()
    time.sleep(30)
```

Döngü yazmanız şart değil: `check()` cron'dan ya da uygulamanızdaki bir zamanlayıcıdan çağrılınca da aynı çalışır.

Yukarıdaki örnek bir kez sonuna kadar çalıştırıldı, sonra yeniden başlatıldı. `history.py`, `follower.history()`
çıktısını yazdıran birkaç satır:

![Terminal: güncellemenin bittiği bir kez bildiriliyor, yeniden başlatınca ikinci kez bildirilmiyor](images/terminal.png)

## Bir güncelleme nasıl bitebilir?

| Durum | Anlamı |
|---|---|
| `Status.DONE` | Tamamlandı |
| `Status.FAILED` | Başarısız oldu |
| `Status.ROLLED_BACK` | Olmadı, eski sürüme dönüldü |
| `Status.TIMED_OUT` | `timeout` dolduğunda hâlâ sürüyordu |
| `Status.UNKNOWN` | `timeout` dolduğunda durumu okunamıyordu |

Güncelleme sürerken `read`, `Status.RUNNING` döndürür. `read` hata verirse ya da başka bir şey döndürürse bu loga
yazılır, sonraki `check()` yeniden sorar.

## Bilmekte fayda var

- **Bir ad, bir güncelleme.** `start()` daha önce gördüğü ad için `False` döndürür ve bir şey değiştirmez. İkinci denemeye
  yeni bir ad verin, örneğin `site-2.4-tekrar`.
- **En çok bir mesaj.** Sonuç, `notify` çağrılmadan önce kaydedilir. `notify` hata verirse ya da o sırada elektrik giderse
  mesaj yeniden gönderilmez, çünkü ulaşmış olabilir. Yani bir mesaj kaybolabilir ama iki kez gelmez. Kanalınız yeniden
  deneme istiyorsa bunu `notify` içinde yapın.
- **Hiçbir şey gizlenmez.** `follower.history()` biten bütün güncellemeleri verir. Mesajın ulaşıp ulaşmadığı
  bilinmiyorsa `notified` değeri `False` olur.
- **Yalnızca izler.** Komut çalıştırmaz, bir şey kurmaz, ağ bağlantısı açmaz. İki fonksiyonunuz ise ne yazdıysanız onu
  yapar.
- Aynı bilgisayardaki birden çok program aynı kayıt dosyasını kullanabilir. Dosyayı ağ sürücüsüne koymayın.

## Katılmak isterseniz

Değişikliğin nasıl girdiği [CONTRIBUTING.md](../CONTRIBUTING.md), güvenlik sorununun nasıl bildirileceği
[SECURITY.md](../SECURITY.md), nelerin değiştiği [CHANGELOG.md](../CHANGELOG.md) dosyasında (İngilizce). Lisans:
[Apache License 2.0](../LICENSE).

Diğer projeler ve videolar: [yarimbyte](https://github.com/yarimbyte) · [YouTube](https://www.youtube.com/@yarimbyte) · [Instagram](https://www.instagram.com/yarimbyte)
