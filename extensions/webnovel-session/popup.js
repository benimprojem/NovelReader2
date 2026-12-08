const bridgeField = document.getElementById("bridge");
const status = document.getElementById("status");
document.getElementById("send").addEventListener("click", async () => {
  status.textContent = "WebNovel oturumu kontrol ediliyor…";
  try {
    const lines = bridgeField.value.trim().split(/\s+/);
    const port = Number(lines[0]);
    const token = lines[1] || "";
    if (!Number.isInteger(port) || port < 1 || port > 65535 || token.length < 20) {
      throw new Error("Uygulamadaki bağlantı bilgisini (port ve anahtar) yapıştırın.");
    }
    const tabs = await chrome.tabs.query({url: ["https://www.webnovel.com/*", "https://*.webnovel.com/*"]});
    if (!tabs.length) throw new Error("Açık Chrome penceresinde WebNovel sekmesi bulunamadı.");
    const cookies = await chrome.cookies.getAll({domain: "webnovel.com"});
    const usable = cookies.filter(cookie => cookie.name && cookie.value && (cookie.domain.replace(/^\./, "") === "webnovel.com" || cookie.domain.replace(/^\./, "").endsWith(".webnovel.com")));
    if (!usable.length) throw new Error("WebNovel çerezleri bulunamadı. Önce hesabınıza giriş yapın.");
    const response = await fetch(`http://127.0.0.1:${port}/webnovel-cookies`, {
      method: "POST",
      headers: {"Content-Type": "application/json", "X-NovelReader-Token": token},
      body: JSON.stringify({cookies: usable})
    });
    const result = await response.json();
    if (!response.ok || !result.ok) throw new Error(result.error || "Oturum aktarılamadı.");
    status.textContent = "Oturum NovelReader'a güvenli şekilde aktarıldı.";
  } catch (error) {
    status.textContent = error.message || String(error);
  }
});
