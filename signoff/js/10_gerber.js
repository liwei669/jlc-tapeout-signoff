// 导出 Gerber 全套层 + 钻孔（一次调用即全套，zip）
const OUT = "__OUT__";
const f = await eda.pcb_ManufactureData.getGerberFile("gerber");
if (!f) throw new Error("GERBER_EXPORT_EMPTY");
const saved = await eda.sys_FileSystem.saveFileToFileSystem(OUT + "/gerber.zip", f, "gerber.zip");
if (saved !== true) throw new Error("GERBER_SAVE_FAILED");
return { name: f.name, size: f.size, type: f.type, file: OUT + "/gerber.zip" };