const root = document.querySelector("[data-barcode-scanner]");

if (root) {
  const video = document.getElementById("barcode-video");
  const start = document.getElementById("start-scanner");
  const stop = document.getElementById("stop-scanner");
  const status = document.getElementById("scanner-status");
  const codeInput = document.getElementById("barcode-code");
  const result = document.getElementById("barcode-result");
  const product = document.getElementById("barcode-product");
  const stocktakeUrl = root.dataset.stocktakeUrl;
  const expectedProduct = root.dataset.expectedProduct || "";
  let stream = null;
  let timer = null;
  let detector = null;
  let detecting = false;

  const lookup = async (code) => {
    codeInput.value = code;
    const response = await fetch(`${root.dataset.lookupUrl}?code=${encodeURIComponent(code)}`, {
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    const data = await response.json();
    if (data.found) {
      if (stocktakeUrl) {
        const destination = new URL(stocktakeUrl, window.location.origin);
        destination.searchParams.set("product", data.product.id);
        window.location.assign(destination.href);
        return;
      }
      if (expectedProduct && String(data.product.id) !== expectedProduct) {
        result.textContent = `Conflict: codul aparține deja produsului ${data.product.name}. Nu a fost schimbată selecția.`;
        result.className = "barcode-result warning";
        return;
      }
      product.value = String(data.product.id);
      result.textContent = `Găsit: ${data.product.name}${data.product.brand ? ` · ${data.product.brand}` : ""}`;
      result.className = "barcode-result success";
    } else {
      result.textContent = stocktakeUrl ? "Cod necunoscut în catalog. Caută după denumire." : expectedProduct
        ? "Cod nou. Va fi atribuit produsului selectat după salvare."
        : "Cod nou. Alege produsul căruia vrei să-i atribui EAN-ul.";
      result.className = "barcode-result warning";
    }
  };

  const stopCamera = (message = "Camera este oprită.") => {
    if (timer) window.clearInterval(timer);
    if (stream) stream.getTracks().forEach((track) => track.stop());
    timer = null;
    stream = null;
    video.srcObject = null;
    if (stocktakeUrl) video.hidden = true;
    start.disabled = false;
    stop.disabled = true;
    status.textContent = typeof message === "string" ? message : "Camera este oprită.";
  };

  start.addEventListener("click", async () => {
    if (!("BarcodeDetector" in window)) {
      status.textContent = "Browserul nu oferă BarcodeDetector. Introdu codul manual sau folosește Chrome pe Android.";
      return;
    }
    start.disabled = true;
    try {
      detector = new BarcodeDetector({ formats: ["ean_13", "ean_8", "upc_a", "upc_e", "itf"] });
      stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false });
      video.srcObject = stream;
      video.hidden = false;
      await video.play();
      start.disabled = true;
      stop.disabled = false;
      status.textContent = "Caut un cod de bare…";
      timer = window.setInterval(async () => {
        if (detecting || !stream) return;
        detecting = true;
        try {
          const codes = await detector.detect(video);
          if (codes.length && stream) {
            stopCamera(`Cod citit: ${codes[0].rawValue}`);
            await lookup(codes[0].rawValue);
          }
        } catch (_) {
          status.textContent = stream
            ? "Camera pornește; ține codul nemișcat și bine luminat."
            : "Căutarea nu a reușit. Încearcă din nou.";
        } finally {
          detecting = false;
        }
      }, 650);
    } catch (error) {
      stopCamera(`Camera nu poate fi pornită: ${error.message}`);
    }
  });

  stop.addEventListener("click", stopCamera);
  codeInput.addEventListener("change", () => {
    const code = codeInput.value.replace(/\D/g, "");
    if (stocktakeUrl && (!/^\d+[\d\s-]*$/.test(codeInput.value) || code.length < 8)) return;
    if (code) lookup(code).catch(() => { result.textContent = "Căutarea nu a reușit. Încearcă din nou."; });
  });
  window.addEventListener("pagehide", stopCamera);
}
