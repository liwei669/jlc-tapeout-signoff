// 读取 PCB 焊盘（坐标/层/网络/尺寸/孔径/引脚号），作为 S2 源侧真值
const items = [];
let cursor = null;
for (let i = 0; i < 50; i++) {
  const opts = { types: ["Pad"], limit: 1000 };
  if (cursor) opts.cursor = cursor;
  const r = await eda.pcb_Primitive.findPrimitives(opts);
  if (!r) break;
  items.push.apply(items, r.items || []);
  if (!r.hasMore) break;
  cursor = r.nextCursor;
  if (!cursor) break;
}
const details = [];
for (const it of items) {
  try {
    const d = await eda.pcb_PrimitivePad.get(it.primitiveId);
    details.push(d);
  } catch (e) {
    details.push({ primitiveId: it.primitiveId, error: String((e && e.message) || e) });
  }
}
return { count: items.length, items: items, details: details };