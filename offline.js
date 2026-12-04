(() => {
  const label = document.getElementById("offline-status");
  const retry = document.getElementById("offline-retry");
  if (!label || !retry) return;
  const release = new URL(document.baseURI);
  const version = release.pathname.match(/\/_releases\/([a-f0-9]+)\/$/)?.[1];
  const root = new URL("../../", release);
  let registration, last, triedRepair = false;

  function display(state, message, canRetry = false) {
    label.hidden = false;
    label.dataset.state = state;
    label.textContent = message;
    retry.hidden = !canRetry;
  }
  function failed() {
    display("error", "Не удалось сохранить все материалы. Проверьте соединение и повторите загрузку.", true);
  }
  function worker() {
    return navigator.serviceWorker.controller || registration?.active;
  }
  function ask(type) {
    worker()?.postMessage({ type });
  }
  function render(data) {
    if (data.state === "saving") {
      display("saving", "Загружаем для офлайн-доступа. Записи: " + data.clips + " из " + data.total + ".");
    } else if (data.state === "ready") {
      if (!navigator.serviceWorker.controller) return;
      const next = registration?.waiting ? " Чтобы открыть обновление, закройте приложение и откройте снова." : "";
      display("ready", "Доступно без сети. Сохранены все записи: " + data.clips + " из " + data.total + "." + next);
    } else if (data.state === "incomplete") {
      display("incomplete", "Офлайн-копия неполная. Записи: " + data.clips + " из " + data.total + ".", data.repairable);
      if (data.repairable && !triedRepair && navigator.onLine) {
        triedRepair = true;
        ask("contrast-save");
      }
    } else if (data.state === "error") failed();
  }
  if (!("serviceWorker" in navigator) || !window.isSecureContext || !version) {
    display("unavailable", "Офлайн-копия недоступна в этом режиме.");
    return;
  }
  function followInstall() {
    const installing = registration.installing;
    if (!installing) return;
    installing.addEventListener("statechange", () => {
      if (installing.state === "redundant" && !worker()) failed();
      if (installing.state === "installed" && last) render(last);
      if (installing.state === "activated") ask("contrast-status");
    });
  }
  async function connect() {
    try {
      registration = await navigator.serviceWorker.register(new URL("sw.js", root), {
        scope: root.href, updateViaCache: "none"
      });
      registration.addEventListener("updatefound", followInstall);
      followInstall();
      ask("contrast-status");
    } catch {
      if (worker()) ask("contrast-status");
      else failed();
    }
  }
  navigator.serviceWorker.addEventListener("message", event => {
    const data = event.data;
    if (data?.type !== "contrast-offline" || data.version !== version) return;
    last = data;
    render(data);
  });
  navigator.serviceWorker.addEventListener("controllerchange", () => ask("contrast-status"));
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") ask("contrast-status");
  });
  retry.addEventListener("click", async () => {
    display("saving", "Проверяем сохранённые файлы…");
    if (worker()) ask("contrast-save");
    else await connect();
  });
  display("checking", "Проверяем офлайн-копию…");
  connect();
})();
