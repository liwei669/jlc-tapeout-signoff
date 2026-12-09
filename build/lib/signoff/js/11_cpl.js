// 导出贴片坐标（CSV，mm）
const OUT = "__OUT__";
const f = await eda.pcb_ManufactureData.getPickAndPlaceFile("cpl", "csv", "mm");
if (!f) throw new Error("CPL_EXPORT_EMPTY");
const saved = await eda.sys_FileSystem.saveFileToFileSystem(OUT + "/cpl.csv", f, "cpl.csv");
if (saved !== true) throw new Error("CPL_SAVE_FAILED");
return { name: f.name, size: f.size, type: f.type, file: OUT + "/cpl.csv" };