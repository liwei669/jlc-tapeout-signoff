// 一次性：用模拟 EDA API 验证选板脚本的严格性（脚本不入库）。
// 场景：
//  1) 只给 Board B，不给 PCB -> 必须选到 B 下面的 PCB
//  2) PCB 名模糊命中多个 -> 必须报 PCB_AMBIGUOUS
//  3) 请求 PCB B 但 API 返回 PCB A -> 必须报 PCB_IDENTITY_MISMATCH
const fs = require('fs');
const path = require('path');

const TEMPLATE = fs.readFileSync(path.join(__dirname, '..', 'signoff', 'js', '00_open_pcb.js'), 'utf8');

const BOARDS = [
  { uuid: 'b-a', name: 'BoardA' },
  { uuid: 'b-b', name: 'BoardB' },
];
const PCBS = [
  { uuid: 'p-a1', name: 'A_PCB_v1', parentBoardName: 'BoardA' },
  { uuid: 'p-b1', name: 'B_PCB_v1', parentBoardName: 'BoardB' },
  { uuid: 'p-b2', name: 'B_PCB_v2', parentBoardName: 'BoardB' },
];

function makeEda(state) {
  return {
    dmt_Project: { waitForReady: async () => true },
    dmt_Board: { getAllBoardsInfo: async () => BOARDS },
    dmt_Pcb: {
      getAllPcbsInfo: async () => PCBS,
      getCurrentPcbInfo: async () => state.current,
    },
    dmt_EditorControl: {
      openDocument: async (uuid) => {
        state.opened = uuid;
        const board = BOARDS.find((b) => b.uuid === uuid);
        if (board) state.boardOpened = true;
        // 模拟"打开后当前 PCB"：正常情况就是请求的那个，除非场景强制
        const pcb = PCBS.find((p) => p.uuid === uuid);
        if (pcb) state.current = { uuid: pcb.uuid, name: pcb.name, parentBoardName: pcb.parentBoardName };
        return { tabId: uuid };
      },
      waitForDocumentReady: async () => true,
    },
  };
}

async function run({ wantBoard, wantPcb, forceCurrent }) {
  const src = TEMPLATE
    .replace('"__WANT_BOARD__"', JSON.stringify(wantBoard || ''))
    .replace('"__WANT_PCB__"', JSON.stringify(wantPcb || ''));
  const state = { boardOpened: false, current: null, opened: null };
  const eda = makeEda(state);
  if (forceCurrent) eda.dmt_Pcb.getCurrentPcbInfo = async () => forceCurrent;
  const fn = new Function('eda', 'return (async () => {' + src + '})()');
  return await fn(eda);
}

(async () => {
  const results = [];

  // 1) 只给 Board B
  let out = await run({ wantBoard: 'BoardB' });
  results.push([
    'board-only picks B PCB',
    out.error ? 'FAIL:' + out.error : out.chosenPcb && out.chosenPcb.name === 'B_PCB_v1' ? 'PASS' : 'FAIL:wrong-pcb',
    JSON.stringify(out.error || out.chosenPcb),
  ]);

  // 2) 模糊 PCB 名命中多个
  out = await run({ wantBoard: 'BoardB', wantPcb: 'B_PCB' });
  results.push(['ambiguous pcb rejects', out.error === 'PCB_AMBIGUOUS' ? 'PASS' : 'FAIL:' + out.error, JSON.stringify(out.candidates || [])]);

  // 3) 身份不一致：请求 p-b1 但当前是 p-a1
  out = await run({ wantPcb: 'B_PCB_v1', forceCurrent: { uuid: 'p-a1', name: 'A_PCB_v1', parentBoardName: 'BoardA' } });
  results.push(['identity mismatch rejects', out.error === 'PCB_IDENTITY_MISMATCH' ? 'PASS' : 'FAIL:' + out.error, JSON.stringify(out.actual || {})]);

  // 4) 精确匹配正常通过
  out = await run({ wantPcb: 'B_PCB_v2' });
  results.push(['exact pcb ok', !out.error && out.chosenPcb && out.chosenPcb.name === 'B_PCB_v2' ? 'PASS' : 'FAIL:' + out.error, JSON.stringify(out.chosenPcb || {})]);

  let failed = 0;
  for (const [name, status, detail] of results) {
    if (status !== 'PASS') failed += 1;
    console.log(`${status.padEnd(5)} ${name}  ${detail}`);
  }
  process.exit(failed ? 1 : 0);
})();