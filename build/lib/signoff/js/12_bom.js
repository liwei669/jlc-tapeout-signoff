// 导出 BOM（CSV）
const OUT = "__OUT__";
const f = await eda.pcb_ManufactureData.getBomFile("bom", "csv");
if (!f) throw new Error("BOM_EXPORT_EMPTY");
const saved = await eda.sys_FileSystem.saveFileToFileSystem(OUT + "/bom.csv", f, "bom.csv");
if (saved !== true) throw new Error("BOM_SAVE_FAILED");
return { name: f.name, size: f.size, type: f.type, file: OUT + "/bom.csv" };