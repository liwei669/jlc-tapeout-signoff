// 导出 PCB 侧器件位姿（设计真值），用于与 CPL 贴片文件对账。
// 契约同 15_pads.js：只 return 数据，落盘由 Python 侧负责。
const o = {};
o.pcbReady = await eda.dmt_Project.waitForReady();
const pcbs = (await eda.dmt_Pcb.getAllPcbsInfo()) || [];
if (!pcbs.length) throw new Error("NO_PCB_FOUND");
const tab = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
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