// 读取原理图网表（S1 源侧真值）
// 工程树异步刷新：先 waitForReady 并重试列表，再打开原理图文档。
const o = { steps: [] };
await eda.dmt_Project.waitForReady().catch(function () {});
let schs = [];
let pages = [];
for (let i = 0; i < 20; i++) {
  schs = (await eda.dmt_Schematic.getAllSchematicsInfo().catch(function () { return []; })) || [];
  pages = (await eda.dmt_Schematic.getAllSchematicPagesInfo().catch(function () { return []; })) || [];
  if (schs.length || pages.length) break;
  await new Promise(function (r) { setTimeout(r, 500); });
}
o.schematicCount = schs.length;
o.pageCount = pages.length;

let opened = null;
const candidates = [];
for (const p of pages || []) if (p && p.uuid) candidates.push(p.uuid);
for (const s of schs || []) if (s && s.uuid) candidates.push(s.uuid);
for (const uuid of candidates) {
  try {
    const tab = await eda.dmt_EditorControl.openDocument(uuid);
    const tabId = tab && (tab.tabId || tab);
    await eda.dmt_EditorControl.waitForDocumentReady(tabId);
    opened = uuid;
    break;
  } catch (e) {
    o.steps.push("open_fail:" + uuid + ":" + (e && e.message));
  }
}
o.opened = opened;

let text = null;
try {
  text = await eda.sch_Netlist.getNetlist();
} catch (e) {
  o.netlistError = String((e && e.message) || e);
}
o.length = String(text || "").length;
if (!text) throw new Error("SCH_NETLIST_EMPTY");
o.text = String(text);
return o;