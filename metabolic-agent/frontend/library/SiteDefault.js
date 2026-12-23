// Included in the existing React entry by build_library_frontend.py.
// Keep the empty chat selection ("follow the site") separate from explicit choices.
const modelUpdateEvent = "ma:models-updated";
function useModelRefresh(load) {
  k.useEffect(() => {
    const refresh = () => load(true);
    const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel(modelUpdateEvent) : null;
    if (channel) channel.onmessage = refresh;
    window.addEventListener(modelUpdateEvent, refresh);
    window.addEventListener("focus", refresh);
    return () => {
      window.removeEventListener(modelUpdateEvent, refresh);
      window.removeEventListener("focus", refresh);
      channel?.close();
    };
  }, [load]);
}

async function chooseSiteModel(id, run) {
  const selected = await run(() => Se.put("/api/admin/default-model", {model_id: id}));
  if (!selected) return;
  Wf.setState(state => ({
    data: state.data && {...state.data, default: selected}, at: 0
  }));
  Pn(id ? "已设为默认模型" : "已恢复基础模型");
  window.dispatchEvent(new Event(modelUpdateEvent));
  if (typeof BroadcastChannel === "function") {
    const channel = new BroadcastChannel(modelUpdateEvent);
    channel.postMessage("refresh");
    channel.close();
  }
}

function siteModelSummary(selected, run, busy) {
  if (!selected) return null;
  const linked = !!selected.source_id;
  return r.jsxs("div", {
    className: "row sm", role: "status",
    style: {gap: 10, flexWrap: "wrap", padding: "6px 0"},
    children: [
      r.jsx("span", {className: "tag", children: "当前默认"}),
      r.jsx("b", {style: {overflowWrap: "anywhere", minWidth: 0},
        children: linked ? selected.source_label : "基础模型"}),
      r.jsx("span", {className: "mono sub", style: {overflowWrap: "anywhere", minWidth: 0},
        children: selected.model}),
      linked && r.jsx("button", {
        type: "button", className: "btn ghost sm", disabled: busy,
        onClick: () => chooseSiteModel(null, run), children: "恢复基础模型"
      })
    ]
  });
}

function siteModelButton(row, current, run, busy) {
  if (row.id === current) {
    return r.jsx("span", {className: "tag green", title: "切换默认后可停用或删除", children: "已设为默认"});
  }
  return r.jsx("button", {
    type: "button", className: "btn sm", disabled: busy || !row.enabled,
    title: row.enabled ? "使用该模型已保存的配置" : "请先启用这个模型",
    onClick: () => chooseSiteModel(row.id, run), children: "设为默认"
  });
}
