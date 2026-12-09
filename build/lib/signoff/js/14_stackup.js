// 读取物理叠层（材料/厚度/介电常数/铜厚/板厚）
const s = await eda.pcb_Layer.getStackup();
if (!s || !s.layers) throw new Error("STACKUP_EMPTY");
return s;