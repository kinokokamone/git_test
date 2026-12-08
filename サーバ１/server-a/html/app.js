// 表示サイト（アーティファクトのデモと同じ見せ方）
// HP は CPU 使用率と同期させる：HP ＝ 100 − CPU%（全体は動いている2台分の合計で、最大 200）
// 段階（画像と表記）は HP の割合で決める

const HP_MAX = 100;
const LIMIT_PER_SERVER = 200;   // CPU が取れないときだけ、件/秒 から CPU を見積もるのに使う（200件/秒 で 100%）
const LABELS = { 1: '段階1', 2: '段階2', 3: '段階3', 4: '段階4', 5: '段階5', stop: '停止中', offline: '通信できない' };

const $ = (sel) => document.querySelector(sel);

async function update() {
  let data;
  try {
    const res = await fetch('/api/metrics');
    data = await res.json();
    showRaw(data);
    if (!res.ok) throw new Error(data.error);
  } catch (e) {
    if (!data) showRaw({ error: '表示サイトのサーバー（サーバーA）につながらない' });
    for (const id of ['web1', 'web2', 'all']) {
      showServer(id, 'offline', '-');
      drawBar(id, null, id === 'all' ? HP_MAX * 2 : HP_MAX);
    }
    $('#all .note').hidden = true;
    return;
  }

  // キャラクターの種類（ロボット・スライム）。負荷ツールの画面で切り替える
  setSkin(data.skin);

  const s1 = data.servers.web1;
  const s2 = data.servers.web2;
  const isUp = (s) => s.up === 1;
  const r1 = isUp(s1) ? (s1.rps ?? 0) : 0;
  const r2 = isUp(s2) ? (s2.rps ?? 0) : 0;
  const total = r1 + r2;

  // サーバー1・サーバー2
  const hpOf = {};
  for (const [id, s] of [['web1', s1], ['web2', s2]]) {
    if (!isUp(s)) {
      hpOf[id] = 0;
      drawBar(id, 0, HP_MAX);
      showServer(id, 'stop', [['稼働率', pct(s.availability)]]);
      continue;
    }
    hpOf[id] = Math.max(0, HP_MAX - cpuOf(s));
    drawBar(id, hpOf[id], HP_MAX);
    const share = total > 0 ? ((id === 'web1' ? r1 : r2) / total) * 100 : null;
    showServer(id, stageOf(hpOf[id] / HP_MAX), serverRows(s, share));
  }

  // 全体：最大値は常に2台分（200）。止まっているサーバーの分は 0 として足す
  // LB が止まっていると、web1・web2 が動いていても外からは届かないので、全体は停止扱いにする
  const ups = [s1, s2].filter(isUp);
  const lbUp = data.lb_up === 1;
  const allMax = HP_MAX * 2;
  const allHp = hpOf.web1 + hpOf.web2;
  drawBar('all', lbUp && ups.length ? allHp : 0, allMax);
  if (!lbUp) {
    showServer('all', 'stop', [['LB', 'OFF'], ['稼働', `${ups.length}台`], ['稼働率', pct(data.availability)]]);
  } else if (!ups.length) {
    showServer('all', 'stop', '2台とも停止');
  } else {
    showServer('all', stageOf(allHp / allMax), allRows(data, ups, total, s1, s2));
  }
  $('#all .note').hidden = !lbUp || ups.length !== 1;
  // LB が ON の間に出していた全体の絵を覚えておく。OFF になった回は、上で全体の絵が「停止中」に変わってしまうので、
  // 分離の演出はこの絵から始める
  if (lbUp) allOnSrc = picOf('all').getAttribute('src');

  // LB が ON なら全体の1体だけ、OFF ならサーバー1・2の2体を出す。切り替わったときは合体・分離の演出を出す
  setLbMode(lbUp);
}

// ---- キャラクターの種類（ロボット・スライム） ----
// スライムは、サーバー1が青、サーバー2が赤、LB で合体した全体が王冠つきの紫。
// 段階1〜5はダメージ1〜5の絵、停止はつぶれた絵（ダメージ6）。
// 通信できないときは、ロボットもスライムも絵を出さない（src を外し、style.css で場所だけ残して隠す）
const SLIME_COLOR = { web1: 'blue', web2: 'red', all: 'purple' };
let skin = 'slime';   // 最初はスライム（サーバーAの最初の種類と同じ）

function setSkin(value) {
  skin = value === 'slime' ? 'slime' : 'robot';
  document.body.classList.toggle('slime', skin === 'slime');   // 青と赤のスライムの位置を下げる（style.css）
}

function picSrc(id, state) {
  if (state === 'offline') return null;
  if (skin !== 'slime') return `assets/${id}_${state}.png`;
  const n = typeof state === 'number' ? state : 6;
  return `assets/slime/${SLIME_COLOR[id]}_${n}.png`;
}

// 受け取った生のデータ（/api/metrics の JSON）を、「詳細」で開く四角に出す。
// サーバー1・2の欄にはそのサーバーの分だけ、全体の欄には LB を通した値など、サーバーごとでない分を出す
function showRaw(data) {
  const { servers, ...total } = data || {};
  const parts = { web1: servers?.web1 ?? total, web2: servers?.web2 ?? total, all: total };
  for (const [id, part] of Object.entries(parts)) {
    $(`#${id} .raw`).textContent = JSON.stringify(part, null, 2);
  }
}

// CPU 使用率（%）。取れないときは 件/秒 から見積もる
function cpuOf(s) {
  if (s.cpu !== null && s.cpu !== undefined) return Math.min(100, s.cpu);
  return Math.min(100, ((s.rps ?? 0) / LIMIT_PER_SERVER) * 100);
}

// HP の割合から段階を決める（80%以上で段階1、20%未満で段階5）
function stageOf(p) {
  if (p >= 0.8) return 1;
  if (p >= 0.6) return 2;
  if (p >= 0.4) return 3;
  if (p >= 0.2) return 4;
  return 5;
}

// HP バーを描く。hp が null のときは「HP ?」
function drawBar(id, hp, max) {
  const box = $(`#${id} .hp`);
  const bar = box.querySelector('.bar');
  const p = hp === null ? 0 : hp / max;
  bar.querySelector('.fill').style.width = `${p * 100}%`;
  bar.className = 'bar ' + (p > 0.5 ? 'ok' : p > 0.25 ? 'warn' : 'danger');
  box.querySelector('.text').textContent = hp === null ? 'HP ?' : `HP ${Math.round(hp)} / ${max}`;
}

// 段階の表記・メトリクス・画像を切り替える。info は文字か、[項目名, 値] の配列（表にして出す）
function showServer(id, state, info) {
  const cell = $(`#${id}`);
  cell.querySelector('.label').textContent = LABELS[state];
  const el = cell.querySelector('.info');
  el.classList.toggle('rows', Array.isArray(info));
  if (Array.isArray(info)) {
    el.replaceChildren(...info.flatMap(([k, v]) => [
      Object.assign(document.createElement('span'), { textContent: k }),
      Object.assign(document.createElement('span'), { className: 'v', textContent: v }),
    ]));
  } else {
    el.textContent = info;
  }
  const pic = cell.querySelector('.pic');
  const src = picSrc(id, state);
  if (src === null) pic.removeAttribute('src');
  else if (pic.getAttribute('src') !== src) pic.src = src;
}

// サーバー1・サーバー2の表
function serverRows(s, share) {
  return [
    ['件/秒', num(s.rps, '')],
    ['CPU', pct(s.cpu, 0)],
    ['メモリ', num(s.memory_mb, ' MB')],
    ['応答', num(s.response_ms, ' ms')],
    ['p95 / p99', `${num(s.p95_ms, '')} / ${num(s.p99_ms, ' ms')}`],
    ['稼働率', pct(s.availability)],
    ['エラー率', pct(s.error_rate)],
    ['同時接続', num(s.connections, '', 0)],
    ['ディスク', num(s.disk_kbps, ' KB/秒')],
    ['帯域 受信/送信', `${num(s.net_rx_kbps, '')} / ${num(s.net_tx_kbps, ' KB/秒')}`],
    ['割合', pct(share, 0)],
  ];
}

// 全体の表：LB を通したときの値と、動いている台数分の合計
function allRows(data, ups, total, s1, s2) {
  const sum = (key) => {
    const v = [s1, s2].filter((s) => s.up === 1).map((s) => s[key]).filter((x) => x !== null && x !== undefined);
    return v.length ? v.reduce((a, b) => a + b, 0) : null;
  };
  return [
    ['LB', 'ON'],
    ['稼働', `${ups.length}台`],
    ['合計 件/秒', num(total, '')],
    ['メモリ', num(sum('memory_mb'), ' MB')],
    ['応答', num(data.response_ms, ' ms')],
    ['p95 / p99', `${num(data.p95_ms, '')} / ${num(data.p99_ms, ' ms')}`],
    ['稼働率', pct(data.availability)],
    ['エラー率', pct(data.error_rate)],
    ['同時接続', num(data.connections, '', 0)],
    ['ディスク', num(sum('disk_kbps'), ' KB/秒')],
    ['帯域 受信/送信', `${num(sum('net_rx_kbps'), '')} / ${num(sum('net_tx_kbps'), ' KB/秒')}`],
  ];
}

function num(n, unit, digits = 1) {
  return n === null || n === undefined ? '-' : n.toFixed(digits) + unit;
}
function pct(n, digits = 1) {
  return num(n, '%', digits);
}

// ---- LB の切り替え演出（アーティファクトのデモと同じ） ----
// 合体：2体が全体の位置へ寄って光る → 光の輪 → 全体が出る。分離：全体が光って消える → 光の輪 → 2体が元の位置へ分かれる
// 絵は切り替える前と後のキャラクターの位置を測り、その位置から動かす。演出中に届いた切り替えは、演出が終わってから反映する
const FUSION_SPEED = 1.3;                             // 合体は1.3倍速
const FUSION_MS = Math.round(1700 / FUSION_SPEED);   // 約1.31秒
const SPLIT_MS = 1450;
const GLOW = 'drop-shadow(0 0 18px #fffbe6)';
const PAIR = ['web1', 'web2'];
let lbMode = null;      // 今の並び。true：全体1体、false：サーバー1・2の2体、null：まだ決めていない
let animating = false;
let allOnSrc = null;    // LB が ON の間に、最後に出していた全体の絵

const picOf = (id) => $(`#${id} .pic`);
const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function applyLayout(lbOn) {
  for (const id of PAIR) $(`#${id}`).hidden = lbOn;
  $('#all').hidden = !lbOn;
}

function setLbMode(lbOn) {
  if (lbMode === lbOn || animating) return;   // 演出中なら、次の更新（0.5秒後）でもう一度見る
  // 最初の1回と、動きを減らす設定の人には演出を出さない
  if (lbMode === null || reducedMotion()) { lbMode = lbOn; applyLayout(lbOn); return; }
  const before = lbOn
    ? { web1: rectIn(picOf('web1')), web2: rectIn(picOf('web2')) }
    : { all: rectIn(picOf('all')), allSrc: allOnSrc ?? picOf('all').getAttribute('src') };
  lbMode = lbOn;
  playTransition(lbOn, before);
}

// 画面の左上を原点にした、要素の位置と大きさ
function rectIn(el) {
  const r = el.getBoundingClientRect();
  return { x: r.left, y: r.top, w: r.width, h: r.height, cx: r.left + r.width / 2, cy: r.top + r.height / 2 };
}

function makeImg(src, r) {
  const i = document.createElement('img');
  i.src = src;
  i.alt = '';
  Object.assign(i.style, { left: `${r.x}px`, top: `${r.y}px`, width: `${r.w}px`, height: `${r.h}px` });
  return i;
}

function makeFlash(cx, cy) {
  const d = document.createElement('div');
  d.className = 'flash';
  Object.assign(d.style, { left: `${cx - 60}px`, top: `${cy - 60}px`, width: '120px', height: '120px' });
  return d;
}

function playTransition(turnOn, before) {
  animating = true;
  const field = $('.field');
  field.classList.add('fusing');   // 中身は隠すが、場所は残す
  applyLayout(turnOn);             // 切り替えたあとの並びにして、終わりの位置を測る
  const after = turnOn ? { all: rectIn(picOf('all')) } : { web1: rectIn(picOf('web1')), web2: rectIn(picOf('web2')) };

  const box = document.createElement('div');
  box.id = 'fusion';
  document.body.appendChild(box);
  const speed = turnOn ? FUSION_SPEED : 1;
  const opts = (duration, delay, easing) => ({ duration: duration / speed, delay: delay / speed, easing, fill: 'both' });

  if (turnOn) {
    const end = after.all;
    for (const id of PAIR) {
      const s = before[id];
      const dx = end.cx - s.cx;
      const dy = end.cy - s.cy;
      const i = makeImg(picOf(id).getAttribute('src'), s);
      box.appendChild(i);
      i.animate([
        { transform: 'translate(0px, 0px) scale(1)', filter: 'brightness(1)', opacity: 1 },
        { transform: `translate(${dx * 0.9}px, ${dy * 0.9}px) scale(1.05)`, filter: 'brightness(1)', opacity: 1, offset: 0.7 },
        { filter: `brightness(2.5) ${GLOW}`, opacity: 1, offset: 0.85 },
        { transform: `translate(${dx}px, ${dy}px) scale(1.1)`, filter: 'brightness(4)', opacity: 0 },
      ], opts(950, 0, 'ease-in'));
    }
    const flash = makeFlash(end.cx, end.cy);
    box.appendChild(flash);
    flash.animate([{ transform: 'scale(0)', opacity: 1 }, { transform: 'scale(14)', opacity: 0 }], opts(750, 700, 'ease-out'));
    const m = makeImg(picOf('all').getAttribute('src'), end);
    box.appendChild(m);
    m.animate([
      { transform: 'scale(0.2)', opacity: 0, filter: 'brightness(3)' },
      { transform: 'scale(1)', opacity: 1, filter: 'brightness(1)' },
    ], opts(600, 1000, 'ease-out'));
  } else {
    const s = before.all;
    const m = makeImg(before.allSrc, s);   // 「停止中」ではなく、LB が ON だったときの絵から分かれる
    box.appendChild(m);
    m.animate([
      { transform: 'scale(1)', filter: 'brightness(1)', opacity: 1 },
      { transform: 'scale(1.1)', filter: `brightness(2.5) ${GLOW}`, opacity: 1, offset: 0.6 },
      { transform: 'scale(1.15)', filter: 'brightness(4)', opacity: 0 },
    ], opts(600, 0, 'ease-in'));
    const flash = makeFlash(s.cx, s.cy);
    box.appendChild(flash);
    flash.animate([{ transform: 'scale(0)', opacity: 1 }, { transform: 'scale(14)', opacity: 0 }], opts(700, 400, 'ease-out'));
    for (const id of PAIR) {
      const e = after[id];
      const dx = s.cx - e.cx;
      const dy = s.cy - e.cy;
      const i = makeImg(picOf(id).getAttribute('src'), e);
      box.appendChild(i);
      i.animate([
        { transform: `translate(${dx}px, ${dy}px) scale(0.6)`, filter: 'brightness(4)', opacity: 0 },
        { opacity: 1, offset: 0.3 },
        { transform: 'translate(0px, 0px) scale(1)', filter: 'brightness(1)', opacity: 1 },
      ], opts(850, 500, 'cubic-bezier(.2, .9, .3, 1)'));
    }
  }
  setTimeout(() => {
    box.remove();
    field.classList.remove('fusing');
    animating = false;
  }, turnOn ? FUSION_MS : SPLIT_MS);
}

// キャラクターをクリック（または Enter・スペース）すると、そのサーバーのステータスとメトリクスを出す。
// もう一度押すと閉じる。キャラクターごとに別々に開け閉めするので、サーバー1とサーバー2を同時に出せる
function toggleDetail(id) {
  const cell = $(`#${id}`);
  const open = !cell.classList.contains('open');
  cell.classList.toggle('open', open);
  cell.querySelector('.pic').setAttribute('aria-expanded', String(open));
  if (!open) toggleRaw(id, false);   // ステータスを閉じたら、生のデータも閉じる
}
// ステータスの下の「詳細」で、生のデータの四角を出し入れする
function toggleRaw(id, open = !$(`#${id}`).classList.contains('raw-open')) {
  const cell = $(`#${id}`);
  cell.classList.toggle('raw-open', open);
  cell.querySelector('.more').setAttribute('aria-expanded', String(open));
}
for (const id of ['web1', 'web2', 'all']) {
  const pic = $(`#${id} .pic`);
  pic.addEventListener('click', () => toggleDetail(id));
  $(`#${id} .more`).addEventListener('click', () => toggleRaw(id));
  pic.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggleDetail(id); }
  });
}

setSkin(skin);
update();
setInterval(update, 500);   // 0.5秒ごとに取りに行く
