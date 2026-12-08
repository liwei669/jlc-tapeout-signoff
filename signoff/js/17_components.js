// 导出 PCB 侧器件位姿（设计真值），用于与 CPL 贴片文件对账。
// 契约同 15_pads.js：只 return 数据，落盘由 Python 侧负责。
//
// 重要：必须读"当前打开的 PCB"，不能用 pcbs[0]。
// 多 Board 工程（例如 5 块板的合成板项目）里 pcbs[0] 是第一个 PCB，
// 早期版本这么写会把 A 板的器件位姿配到 B 板的 CPL 上，刷出成片假"漏料/多料"。
const o = {};
o.pcbReady = await eda.dmt_Project.waitForReady();
const cur = await eda.dmt_Pcb.getCurrentPcbInfo();
if (!cur) throw new Error("NO_CURRENT_PCB");
o.pcb = { uuid: cur.uuid, name: cur.name };
const tab = await eda.dmt_EditorControl.openDocument(cur.uuid);
const tabId = tab && (tab.tabId || tab);
await eda.dmt_EditorControl.waitForDocumentReady(tabId);

const ids = (await eda.pcb_PrimitiveComponent.getAllPrimitiveId()) || [];
const items = [];
for (const id of ids) {
  try {
    const c = await eda.pcb_PrimitiveComponent.get(id);
    if (!c) continue;
    items.push({ primitiveId: id, raw: c });
  } catch (e) {
    items.push({ primitiveId: id, error: String((e && e.message) || e) });
  }
}
o.count = items.length;
o.items = items;
return o;