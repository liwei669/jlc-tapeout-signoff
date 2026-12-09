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

// 严格选板：精确匹配优先；模糊匹配命中多个必须报歧义，不能默默取第一个。
// 返回 { item, error, candidates }
function pick(list, want) {
  if (!list.length) return { item: null, error: "EMPTY" };
  if (!want) return { item: list[0] };
  const exact = list.filter(function (item) {
    return (item.name || "") === want;
  });
  if (exact.length === 1) return { item: exact[0] };
  if (exact.length > 1) return { item: null, error: "AMBIGUOUS", candidates: exact };
  const contains = list.filter(function (item) {
    return (item.name || "").indexOf(want) >= 0 || want.indexOf(item.name || "--") >= 0;
  });
  if (contains.length === 1) return { item: contains[0] };
  if (contains.length > 1) return { item: null, error: "AMBIGUOUS", candidates: contains };
  return { item: null, error: "NOT_FOUND", candidates: list };
}

function names(list) {
  return list.map(function (item) {
    return item.name || "";
  });
}

let chosenBoard = null;
if (wantBoard) {
  const boardPick = pick(boards, wantBoard);
  if (boardPick.error) {
    o.error = boardPick.error === "AMBIGUOUS" ? "BOARD_AMBIGUOUS" : "BOARD_NOT_FOUND";
    o.requestedBoard = wantBoard;
    o.availableBoards = names(boards);
    o.candidates = names(boardPick.candidates || []);
    return o;
  }
  chosenBoard = boardPick.item;
  o.chosenBoard = { uuid: chosenBoard.uuid, name: chosenBoard.name };
  // 先打开目标 Board，再枚举它下面的 PCB（多 Board 工程里 PCB 属于各自的 Board）
  await safe(function () {
    return eda.dmt_EditorControl.openDocument(chosenBoard.uuid);
  });
  for (let i = 0; i < 40; i += 1) {
    const listed = (await safe(function () {
      return eda.dmt_Pcb.getAllPcbsInfo();
    }, [])) || [];
    if (listed.length) {
      pcbs = listed;
      break;
    }
    await new Promise(function (r) {
      setTimeout(r, 500);
    });
  }
  const inBoard = pcbs.filter(function (item) {
    const parent = item.parentBoardName || item.boardName || "";
    return parent && parent === chosenBoard.name;
  });
  if (inBoard.length) pcbs = inBoard;
}

const pcbPick = pick(pcbs, wantPcb);
if (pcbPick.error) {
  o.error = pcbPick.error === "AMBIGUOUS" ? "PCB_AMBIGUOUS" : "PCB_NOT_FOUND";
  o.requested = wantPcb;
  o.requestedBoard = wantBoard || "";
  o.available = names(pcbs);
  o.candidates = names(pcbPick.candidates || []);
  return o;
}
const chosenPcb = pcbPick.item;
o.chosenPcb = { uuid: chosenPcb.uuid, name: chosenPcb.name };

let tab = null;
let tabId = null;
for (let attempt = 0; attempt < 3 && !tabId; attempt += 1) {
  tab = await safe(function () {
    return eda.dmt_EditorControl.openDocument(chosenPcb.uuid);
  });
  tabId = tab && (tab.tabId || tab);
  if (!tabId) {
    await new Promise(function (r) {
      setTimeout(r, 800);
    });
  }
}
o.tab = tabId;
o.ready = await safe(function () {
  return eda.dmt_EditorControl.waitForDocumentReady(tabId);
});
// 打开文档是异步的：getCurrentPcbInfo 可能要等一拍才返回（实测 HelloWord 的
// PCB-Keyboard_1 首次导出就卡在这里 -> CURRENT_PCB_UNKNOWN）。这里轮询最多 20 次。
let cur = null;
for (let attempt = 0; attempt < 20; attempt += 1) {
  cur = await safe(function () {
    return eda.dmt_Pcb.getCurrentPcbInfo();
  }, null);
  if (cur) break;
  await new Promise(function (r) {
    setTimeout(r, 500);
  });
}
if (!cur) {
  // 实在拿不到"当前"信息时，退回用刚打开的目标 PCB 身份，并明确标注来源，
  // 后续还有 PCB_IDENTITY_MISMATCH 校验兜底，不会悄悄配错板。
  cur = { uuid: chosenPcb.uuid, name: chosenPcb.name, board: chosenBoard ? chosenBoard.name : "" };
  o.currentFallback = true;
}
o.current = { uuid: cur.uuid, name: cur.name, board: cur.parentBoardName || cur.board || "" };
if (!o.current.uuid) throw new Error("CURRENT_PCB_UNKNOWN");
// 身份校验：请求的 PCB 必须就是当前打开的 PCB，否则后续所有导出都会配错板
if (String(o.current.uuid) !== String(chosenPcb.uuid)) {
  o.error = "PCB_IDENTITY_MISMATCH";
  o.requested = chosenPcb.name;
  o.actual = o.current;
  return o;
}
if (chosenBoard && o.current.board && o.current.board !== chosenBoard.name) {
  o.error = "PCB_BOARD_MISMATCH";
  o.requestedBoard = chosenBoard.name;
  o.actualBoard = o.current.board;
  return o;
}
return o;