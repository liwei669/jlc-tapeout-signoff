// 导出原理图制造网表（PADS 格式）；先确保原理图文档处于激活状态
const OUT = "__OUT__";
await eda.dmt_Project.waitForReady().catch(function () {});
let schs = [];
let pages = [];
for (let i = 0; i < 20; i++) {
  schs = (await eda.dmt_Schematic.getAllSchematicsInfo().catch(function () { return []; })) || [];
  pages = (await eda.dmt_Schematic.getAllSchematicPagesInfo().catch(function () { return []; })) || [];
  if (schs.length || pages.length) break;
  await new Promise(function (r) { setTimeout(r, 500); });
}
const candidates = [];
for (const p of pages || []) if (p && p.uuid) candidates.push(p.uuid);
for (const s of schs || []) if (s && s.uuid) candidates.push(s.uuid);
let opened = null;
for (const uuid of candidates) {
  try {
    const tab = await eda.dmt_EditorControl.openDocument(uuid);
    const tabId = tab && (tab.tabId || tab);
    await eda.dmt_EditorControl.waitForDocumentReady(tabId);
    opened = uuid;
    break;
  } catch (e) { /* try next */ }
}
if (!opened) throw new Error("NO_SCHEMATIC_DOC");
let f = null;
let tried = [];
for (const fmt of ["PADS", "JLCEDA_PRO", "PROTEL2", "EASYEDA_PRO"]) {
  try {
    f = await eda.sch_ManufactureData.getNetlistFile("sch_netlist", fmt);
    tried.push(fmt + ":" + (f ? "ok" : "undefined"));
    if (f) break;
  } catch (e) {
    tried.push(fmt + ":ERR:" + (e && e.message));
  }
}
if (!f) throw new Error("NETLIST_EXPORT_EMPTY " + tried.join(";"));
const saved = await eda.sys_FileSystem.saveFileToFileSystem(OUT + "/sch_netlist.asc", f, "sch_netlist.asc");
if (saved !== true) throw new Error("NETLIST_SAVE_FAILED");
return { opened: opened, tried: tried, name: f.name, size: f.size, file: OUT + "/sch_netlist.asc" };