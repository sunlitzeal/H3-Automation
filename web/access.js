(() => {
  const settings = document.getElementById("accessSettings");
  const dialog = document.getElementById("accessDialog");
  const toggle = document.getElementById("remoteWrite");
  const feedback = document.getElementById("accessFeedback");
  const badge = document.getElementById("accessBadge");
  let revision = 0;
  let saving = false;
  function apply(state) {
    document.body.dataset.access = state.can_write ? "edit" : "view";
    settings.hidden = !state.local;
    document.getElementById('assetSettings').hidden = !state.local;
    if (!state.local && dialog.open) dialog.close();
    toggle.checked = state.allow_remote;
    badge.textContent = state.local ? "" : state.can_write ? "局域网 · 可操作" : "局域网 · 只读";
  }
  async function refresh() {
    if (saving) return;
    const current = ++revision;
    try {
      const r = await fetch("/api/access", {cache:"no-store"});
      if (!r.ok) throw Error();
      const state = await r.json();
      if (current === revision) apply(state);
    } catch {
      if (current === revision) apply({local:false, can_write:false, allow_remote:false});
    }
  }
  settings.onclick = () => { feedback.textContent = ""; dialog.showModal(); };
  toggle.onchange = async () => {
    ++revision;
    const enabled = toggle.checked;
    saving = toggle.disabled = true;
    try {
      const r = await fetch("/api/access", {method:"PUT", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({allow_remote: enabled})});
      if (!r.ok) throw Error();
      apply(await r.json());
      feedback.textContent = enabled ? "已允许远程操作" : "已切换为远程只读";
    } catch {
      toggle.checked = !enabled;
      feedback.textContent = "保存失败，请重试";
    } finally {
      saving = toggle.disabled = false;
      refresh();
    }
  };
  refresh();
  setInterval(refresh, 4000);
  window.addEventListener("focus", refresh);
})();
