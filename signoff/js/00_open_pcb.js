// 打开 PCB 文档并等待就绪（PCB 侧导出的前置条件）
// 工程树是异步刷新的：open 之后要先 waitForReady，再重试列表，否则可能拿到空列表。
// 大型工程首次打开可能要十几秒，这里最多等 60 秒；仍为空时尝试先打开 Board 再取 PCB。
//
// 多 Board 工程需要逐块导出：__WANT_BOARD__ / __WANT_PCB__ 由 Python 侧替换成目标名字
// （为空表示"第一块"）。选择逻辑：先按名字精确匹配，再按名字包含匹配，最后退回第一块。
const o = {};
async function safe(fn, fallback) {
  try {
    return await fn();
  } catch (e) {
    return fallback === undefined ? "ERR:" + (e && e.message) : fallback;
  }
}

const wantBoard = "__WANT_BOARD__";
const wantPcb = "__WANT_PCB__";

o.projectReady = await safe(function () {
  return eda.dmt_Project.waitForReady();
});

let boards = [];
let pcbs = [];
for (let i = 0; i < 120; i += 1) {
  boards = (await safe(function () {
    return eda.dmt_Board.getAllBoardsInfo();
  }, [])) || [];
  pcbs = (await safe(function () {
    return eda.dmt_Pcb.getAllPcbsInfo();
  }, [])) || [];
  if (pcbs.length) break;
  await new Promise(function (r) {
    setTimeout(r, 500);
  });
}
o.boards = boards.map(function (b) {
  return { uuid: b.uuid, name: b.name };
});
o.pcbs = pcbs.map(function (p) {
  return { uuid: p.uuid, name: p.name };
});

// 有些工程要先打开 Board 才会枚举出 PCB
if (!pcbs.length && boards.length) {
  const board = boards[0];
  await safe(function () {
    return eda.dmt_EditorControl.openDocument(board.uuid);
  });
  for (let i = 0; i < 20; i += 1) {
    pcbs = (await safe(function () {
      return eda.dmt_Pcb.getAllPcbsInfo();
    }, [])) || [];
    if (pcbs.length) break;
    await new Promise(function (r) {
      setTimeout(r, 500);
    });
  }
  o.pcbsAfterBoard = pcbs.map(function (p) {
    return { uuid: p.uuid, name: p.name };
  });
}

if (!pcbs.length) throw new Error("NO_PCB_FOUND");

function pick(list, want) {
  if (!list.length) return null;
  if (!want) return list[0];
  const exact = list.filter(function (item) {
    return (item.name || "") === want;
  });
  if (exact.length) return exact[0];
  const contains = list.filter(function (item) {
    return (item.name || "").indexOf(want) >= 0 || want.indexOf(item.name || "--") >= 0;
  });
  if (contains.length) return contains[0];
  return null;
}

const chosenPcb = pick(pcbs, wantPcb);
if (!chosenPcb) {
  o.error = "PCB_NOT_FOUND";
  o.requested = wantPcb;
  o.available = o.pcbs;
  return o;
}
o.chosenPcb = { uuid: chosenPcb.uuid, name: chosenPcb.name };

const tab = await eda.dmt_EditorControl.openDocument(chosenPcb.uuid);
const tabId = tab && (tab.tabId || tab);
o.tab = tabId;
o.ready = await safe(function () {
  return eda.dmt_EditorControl.waitForDocumentReady(tabId);
});
const cur = await safe(function () {
  return eda.dmt_Pcb.getCurrentPcbInfo();
});
o.current = cur ? { uuid: cur.uuid, name: cur.name, board: cur.parentBoardName } : null;
if (!o.current) throw new Error("CURRENT_PCB_UNKNOWN");
return o;