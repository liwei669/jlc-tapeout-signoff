// 打开 PCB 文档并等待就绪（PCB 侧导出的前置条件）
// 工程树是异步刷新的：open 之后要先 waitForReady，再重试列表，否则可能拿到空列表。
const o = {};
let ready = null;
try {
  ready = await eda.dmt_Project.waitForReady();
} catch (e) {
  ready = "ERR:" + (e && e.message);
}
o.projectReady = ready;

let pcbs = [];
for (let i = 0; i < 20; i++) {
  pcbs = (await eda.dmt_Pcb.getAllPcbsInfo()) || [];
  if (pcbs.length) break;
  await new Promise(function (r) { setTimeout(r, 500); });
}
if (!pcbs.length) throw new Error("NO_PCB_FOUND");
o.pcbs = pcbs.map(function (p) { return { uuid: p.uuid, name: p.name }; });

const tab = await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
const tabId = tab && (tab.tabId || tab);
o.tab = tabId;
o.ready = await eda.dmt_EditorControl.waitForDocumentReady(tabId);
const cur = await eda.dmt_Pcb.getCurrentPcbInfo();
o.current = cur ? { uuid: cur.uuid, name: cur.name } : null;
if (!o.current) throw new Error("CURRENT_PCB_UNKNOWN");
return o;