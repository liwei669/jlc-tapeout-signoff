// 导出 IPC-D-356A（逐焊盘：网络名 + 位号 + 引脚 + 坐标 + 焊盘尺寸 + 旋转 + 面）
const OUT = "__OUT__";
const f = await eda.pcb_ManufactureData.getIpcD356AFile("ipc");
if (!f) throw new Error("IPC356_EXPORT_EMPTY");
const saved = await eda.sys_FileSystem.saveFileToFileSystem(OUT + "/ipc356a.txt", f, "ipc356a.txt");
if (saved !== true) throw new Error("IPC356_SAVE_FAILED");
return { name: f.name, size: f.size, type: f.type, file: OUT + "/ipc356a.txt" };