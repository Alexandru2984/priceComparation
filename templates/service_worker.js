self.addEventListener("push", (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (_error) {
    payload = {body: "Ai o alertă nouă în PriceMatch."};
  }
  event.waitUntil(self.registration.showNotification(payload.title || "PriceMatch", {
    body: payload.body || "Ai o alertă nouă.",
    tag: payload.tag || "pricematch-alert",
    renotify: true,
    data: {url: payload.url || "/app/alerte/"}
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  let target = new URL("/app/alerte/", self.location.origin);
  try {
    const candidate = new URL(event.notification.data?.url || target.href, self.location.origin);
    if (candidate.origin === self.location.origin && candidate.pathname.startsWith("/app/")) target = candidate;
  } catch (_error) {
    // Invalid notification links fall back to the alerts page.
  }
  event.waitUntil(clients.matchAll({type: "window", includeUncontrolled: true}).then((windows) => {
    for (const client of windows) {
      if (client.url === target.href && "focus" in client) return client.focus();
    }
    return clients.openWindow ? clients.openWindow(target.href) : undefined;
  }));
});
