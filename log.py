from flask import Flask, request, jsonify
import sqlite3, re, time, threading, os, glob, subprocess
from datetime import datetime

LOG = "/var/log/nginx/access.log"
ERRLOG = "/var/log/nginx/error.log"
DB = "/opt/logviewer/logs.db"
PORT = 5001

# log_format main_up の形式: ... "UA" up=192.168.204.143:80
PAT = re.compile(
    r'(\S+) - \S+ \[([^\]]+)\] "(\S+) (\S+) [^"]*" (\d+) \d+ "[^"]*" "[^"]*"(?: up=(\S+))?'
)

app = Flask(__name__)
current = {"kind": None, "n": 0}  # ロードバランスの現在の状態


def connect():
    return sqlite3.connect(DB, timeout=10)


def init():
    con = connect()
    con.execute("PRAGMA journal_mode=WAL")
    con.execute(
        "CREATE TABLE IF NOT EXISTS logs("
        "id INTEGER PRIMARY KEY, time TEXT, ip TEXT, method TEXT, "
        "path TEXT, status INT, up TEXT)"
    )
    con.execute("CREATE INDEX IF NOT EXISTS i_time ON logs(time)")
    con.execute("CREATE INDEX IF NOT EXISTS i_ip ON logs(ip)")
    con.execute("CREATE INDEX IF NOT EXISTS i_status ON logs(status)")
    con.execute(
        "CREATE TABLE IF NOT EXISTS lb_events("
        "id INTEGER PRIMARY KEY, time TEXT, kind TEXT, n INT, text TEXT)"
    )
    con.commit()
    con.close()


def tail():
    """access.log の新しい行を読み続けて SQLite に保存する"""
    while not os.path.exists(LOG):
        time.sleep(1)
    con = connect()
    f = open(LOG)
    f.seek(0, 2)  # 末尾から(先頭から全部読むなら、この行を消す)
    while True:
        line = f.readline()
        if not line:
            try:
                if os.path.getsize(LOG) < f.tell():  # ログローテーション対策
                    f.close()
                    f = open(LOG)
            except OSError:
                pass
            time.sleep(0.5)
            continue
        m = PAT.match(line)
        if not m:
            continue
        ip, t, method, path, status, up = m.groups()
        try:
            t = datetime.strptime(t, "%d/%b/%Y:%H:%M:%S %z").isoformat()
        except ValueError:
            pass
        con.execute(
            "INSERT INTO logs(time,ip,method,path,status,up) VALUES(?,?,?,?,?,?)",
            (t, ip, method, path, int(status), up),
        )
        con.commit()


def get_state():
    """nginxの状態と、upstreamに書かれたserver台数から判定する"""
    try:
        r = subprocess.run(
            ["systemctl", "is-active", "nginx"],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return ("stopped", 0)
    if r.stdout.strip() != "active":
        return ("stopped", 0)
    n = 0
    for f in ["/etc/nginx/nginx.conf"] + glob.glob("/etc/nginx/conf.d/*.conf"):
        try:
            with open(f) as fh:
                text = re.sub(r"#.*", "", fh.read())  # コメントを除く
        except OSError:
            continue
        for body in re.findall(r"upstream\s+\S+\s*\{([^}]*)\}", text):
            n = max(n, len(re.findall(r"\bserver\s+\S+", body)))
    return ("on", n) if n >= 2 else ("off", n)


TEXT = {
    "on": "ロードバランスが起動中です",
    "off": "ロードバランスが停止中です",
    "stopped": "nginxが停止してます",
}


def lb_text(last, state):
    kind, n = state
    if last is None:
        text = "監視を開始"
    elif kind != last[0]:
        text = TEXT[kind]
    else:
        text = "振り分け台数が変わりました"
    if kind == "on":
        text += "(" + str(n) + "台に振り分け)"
    return text


def lb_record(state, text):
    con = connect()
    con.execute(
        "INSERT INTO lb_events(time,kind,n,text) VALUES(?,?,?,?)",
        (datetime.now().astimezone().isoformat(), state[0], state[1], text),
    )
    con.commit()
    con.close()


def lb_watcher():
    """1秒ごとに状態を見て、変わったときだけ記録する"""
    last = None
    while True:
        state = get_state()
        if state != last:
            lb_record(state, lb_text(last, state))
            last = state
        current["kind"], current["n"] = state
        time.sleep(1)


COLS = "id,time,ip,method,path,status,up"


@app.route("/api/recent")
def recent():
    """現在読み取ったデータ。after より新しい行だけ返す(新しい順)"""
    after = request.args.get("after", "0")
    after = int(after) if after.isdigit() else 0
    con = connect()
    reset = False
    top = con.execute("SELECT MAX(id) FROM logs").fetchone()[0] or 0
    if after > top:  # 履歴がリセットされた
        reset = True
        after = 0
    if after == 0:
        rows = con.execute(
            f"SELECT {COLS} FROM logs ORDER BY id DESC LIMIT 100"
        ).fetchall()
    else:
        rows = con.execute(
            f"SELECT {COLS} FROM logs WHERE id>? ORDER BY id DESC LIMIT 200",
            (after,),
        ).fetchall()
    con.close()
    return jsonify(reset=reset, rows=rows)


@app.route("/api/search")
def search():
    """検索結果"""
    q = f"SELECT {COLS} FROM logs WHERE 1=1"
    args = []
    for term in request.args.get("q", "").split():  # スペース区切りで、すべてに一致するものだけ
        t = term.lower()
        if t in ("error", "err", "エラー"):
            q += " AND status>=400"
        elif re.fullmatch(r"[1-5]xx", t):
            q += " AND status>=? AND status<?"
            args += [int(t[0]) * 100, int(t[0]) * 100 + 100]
        else:
            q += (" AND (replace(time,'T',' ')||' '||ip||' '||method||' '||path"
                  "||' '||status||' '||COALESCE(up,'')) LIKE ?")
            args.append("%" + term + "%")
    q += " ORDER BY id DESC LIMIT 500"
    con = connect()
    rows = con.execute(q, args).fetchall()
    con.close()
    return jsonify(rows)


def tail_lines(path, n=200, maxbytes=200000):
    """ファイルの末尾から、最大n行を返す(読めないときは None)"""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - maxbytes))
            data = f.read()
    except OSError:
        return None
    return data.decode("utf-8", "replace").splitlines()[-n:]


@app.route("/api/errlog")
def errlog():
    """nginxのエラーログ(error.log)の末尾"""
    lines = tail_lines(ERRLOG)
    if lines is None:
        return jsonify(ok=False, lines=[])
    return jsonify(ok=True, lines=lines)


@app.route("/api/lb")
def lb_status():
    """ランプ用: ロードバランスの現在の状態"""
    return jsonify(kind=current["kind"], n=current["n"])


@app.route("/api/lb_events")
def lb_events():
    """ロードバランスの記録(新しい順)"""
    con = connect()
    rows = con.execute(
        "SELECT id,time,kind,n,text FROM lb_events ORDER BY id DESC LIMIT 200"
    ).fetchall()
    con.close()
    return jsonify(rows)


@app.route("/api/clear", methods=["POST"])
def clear():
    """履歴をすべて削除する(ログとロードバランスの記録)"""
    con = connect()
    con.execute("DELETE FROM logs")
    con.execute("DELETE FROM lb_events")
    con.commit()
    con.close()
    lb_record(get_state(), "リセット(現在の状態)")
    return jsonify(ok=True)


@app.route("/")
def index():
    return r"""<!doctype html>
<html lang="ja">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>VM2のログビューア</title>
<style>
  * { box-sizing: border-box; }
  html, body { height: 100%; margin: 0; font-family: sans-serif; font-size: 14px; }
  body { display: grid; grid-template-rows: auto auto 1fr auto; }
  header { padding: 10px 16px; border-bottom: 1px solid #ccc; display: flex; justify-content: space-between; align-items: center; }
  header .title { font-size: 18px; font-weight: bold; }
  #dot { display: inline-block; width: 14px; height: 14px; border-radius: 50%; background: #888; margin-right: 6px; vertical-align: middle; }
  nav { padding: 8px 16px; border-bottom: 1px solid #ccc; background: #f3f3f3; }
  nav { display: flex; gap: 6px; align-items: center; }
  nav input { flex: 1; min-width: 0; padding: 8px 10px; font-size: 16px; }
  nav button { padding: 4px 12px; }
  main { display: flex; flex-direction: column; min-height: 0; }
  section { flex: 1; min-height: 0; display: flex; flex-direction: column; border-bottom: 1px solid #ccc; }
  section h2 { margin: 0; padding: 6px 16px; font-size: 14px; background: #e8e8e8; }
  section h2 button { margin-left: 10px; padding: 1px 10px; font-size: 12px; }
  .scroll { flex: 1; overflow: auto; }
  table { border-collapse: collapse; width: 100%; }
  th, td { text-align: left; padding: 3px 10px; border-bottom: 1px solid #eee; white-space: nowrap; }
  th { position: sticky; top: 0; background: #fff; border-bottom: 1px solid #ccc; }
  .s4 { color: #c60; }
  .s5 { color: #c00; }
  footer { padding: 6px 16px; border-top: 1px solid #ccc; color: #555; }
</style>

<header>
  <span class="title">VM2のログビューア</span>
  <span><i id="dot"></i><span id="lamptext">確認中...</span></span>
</header>

<nav>
  <input id="q" placeholder="検索(例: 192.168.204.141 / error / 502 / 143 / index)">
  <button id="go">検索</button>
  <button id="clear">クリア</button>
  <button id="reset">履歴をリセット</button>
</nav>

<main>
  <section>
    <h2><span id="lh">現在のログ(自動更新)</span><button id="lbbtn">ロードバランスの記録を表示</button><button id="errbtn">エラーログを表示</button><label id="followlabel" style="margin-left:10px;font-weight:normal"><input type="checkbox" id="follow" checked> 最新を追う</label></h2>
    <div class="scroll" id="livebox"><table id="live"></table></div>
  </section>
  <section>
    <h2 id="sh">検索結果</h2>
    <div class="scroll"><table id="result"></table></div>
  </section>
</main>

<footer id="foot">読み込み中...</footer>

<script>
const HEAD = ['時刻', '送信元IP', 'メソッド', 'パス', 'ステータス', '送信先IP'];
const LAMP = {on: '#2e9e4f', off: '#e08a00', stopped: '#d33'};
const LBNAME = {on: '実行中', off: '停止中', stopped: 'nginx停止'};

function render(table, rows) {
  table.textContent = '';
  const tr = document.createElement('tr');
  HEAD.forEach(h => { const th = document.createElement('th'); th.textContent = h; tr.appendChild(th); });
  table.appendChild(tr);
  rows.forEach(r => {
    const tr = document.createElement('tr');
    const cells = [r[1].replace('T', ' ').slice(0, 19), r[2], r[3], r[4], r[5], r[6] || '-'];
    cells.forEach((c, i) => {
      const td = document.createElement('td');
      td.textContent = c;
      if (i === 4) td.className = 's' + String(c).charAt(0);
      tr.appendChild(td);
    });
    table.appendChild(tr);
  });
}

function renderLb(table, rows) {
  table.textContent = '';
  const tr = document.createElement('tr');
  ['時刻', '状態', '内容'].forEach(h => { const th = document.createElement('th'); th.textContent = h; tr.appendChild(th); });
  table.appendChild(tr);
  rows.forEach(r => {
    const tr = document.createElement('tr');
    const cells = [r[1].replace('T', ' ').slice(0, 19), LBNAME[r[2]] || r[2], r[4]];
    cells.forEach((c, i) => {
      const td = document.createElement('td');
      td.textContent = c;
      if (i === 1) td.style.color = LAMP[r[2]] || '#000';
      tr.appendChild(td);
    });
    table.appendChild(tr);
  });
}

let live = [];
let lastId = 0;
let mode = 'log';
let lbRows = [];
let errLines = [];
let errOk = true;
let errLast = '';

function renderErr(table, lines) {
  table.textContent = '';
  const head = document.createElement('tr');
  const th = document.createElement('th');
  th.textContent = 'エラーログ(error.log)';
  head.appendChild(th);
  table.appendChild(head);
  let list = lines;
  if (!errOk) list = ['error.log を読めません。ファイルの場所と権限を確認してください。'];
  else if (!lines.length) list = ['(エラーログは空です)'];
  list.forEach(l => {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.textContent = l;
    if (/\[(error|crit|alert|emerg)\]/.test(l)) td.className = 's5';
    else if (/\[warn\]/.test(l)) td.className = 's4';
    tr.appendChild(td);
    table.appendChild(tr);
  });
}

function drawTop() {
  const t = document.getElementById('live');
  const box = document.getElementById('livebox');
  const keep = box.scrollTop;
  const follow = mode !== 'lb' && document.getElementById('follow').checked;
  if (mode === 'lb') renderLb(t, lbRows);
  else if (mode === 'err') renderErr(t, errLines);
  else render(t, live);
  box.scrollTop = follow ? box.scrollHeight : keep;
}

async function loadLive() {
  try {
    const d = await (await fetch('/api/recent?after=' + lastId)).json();
    const rows = d.rows;
    if (d.reset) {
      live = [];
      lastId = 0;
      drawTop();
    }
    if (rows.length) {
      lastId = rows[0][0];
      live = live.concat(rows.slice().reverse()).slice(-500);
      drawTop();
    } else if (lastId === 0) {
      drawTop();
    }
    document.getElementById('foot').textContent = '更新: ' + new Date().toLocaleTimeString();
  } catch (e) {
    document.getElementById('foot').textContent = '取得に失敗しました';
  }
}

async function loadLamp() {
  try {
    const d = await (await fetch('/api/lb')).json();
    const t = document.getElementById('lamptext');
    if (d.kind === 'on') t.textContent = 'ロードバランス 実行中(' + d.n + '台)';
    else if (d.kind === 'off') t.textContent = 'ロードバランス 停止中(' + d.n + '台のみ)';
    else if (d.kind === 'stopped') t.textContent = 'nginx 停止中';
    else t.textContent = '確認中...';
    document.getElementById('dot').style.background = LAMP[d.kind] || '#888';
  } catch (e) {
    document.getElementById('lamptext').textContent = '取得に失敗しました';
  }
}

async function loadLbEvents() {
  if (mode !== 'lb') return;
  try {
    lbRows = await (await fetch('/api/lb_events')).json();
    drawTop();
  } catch (e) {}
}

async function doSearch() {
  const p = new URLSearchParams();
  const v = document.getElementById('q').value.trim();
  if (v) p.set('q', v);
  const rows = await (await fetch('/api/search?' + p)).json();
  render(document.getElementById('result'), rows);
  document.getElementById('sh').textContent = '検索結果(' + rows.length + '件、最大500件)';
}

document.getElementById('go').onclick = doSearch;
document.getElementById('clear').onclick = () => {
  document.getElementById('q').value = '';
  doSearch();
};
async function loadErr() {
  if (mode !== 'err') return;
  try {
    const d = await (await fetch('/api/errlog')).json();
    const s = d.ok + '\n' + d.lines.join('\n');
    if (s === errLast) return;
    errLast = s;
    errOk = d.ok;
    errLines = d.lines;
    drawTop();
  } catch (e) {}
}

function setMode(m) {
  mode = (mode === m) ? 'log' : m;
  const names = {log: '現在のログ(自動更新)', lb: 'ロードバランスの記録', err: 'エラーログ'};
  document.getElementById('lh').textContent = names[mode];
  document.getElementById('lbbtn').textContent = mode === 'lb' ? '全体のログに戻す' : 'ロードバランスの記録を表示';
  document.getElementById('errbtn').textContent = mode === 'err' ? '全体のログに戻す' : 'エラーログを表示';
  document.getElementById('followlabel').style.display = mode === 'lb' ? 'none' : '';
  errLast = '';
  if (mode === 'lb') loadLbEvents();
  else if (mode === 'err') loadErr();
  else drawTop();
}
document.getElementById('lbbtn').onclick = () => setMode('lb');
document.getElementById('errbtn').onclick = () => setMode('err');
document.getElementById('reset').onclick = async () => {
  if (!confirm('保存したログとロードバランスの記録をすべて削除します。よろしいですか?')) return;
  await fetch('/api/clear', {method: 'POST'});
  live = [];
  lastId = 0;
  lbRows = [];
  drawTop();
  loadLbEvents();
  doSearch();
};
document.getElementById('livebox').addEventListener('scroll', () => {
  if (mode === 'lb') return;
  const b = document.getElementById('livebox');
  document.getElementById('follow').checked = (b.scrollHeight - b.scrollTop - b.clientHeight < 30);
});
document.getElementById('follow').onchange = () => {
  if (document.getElementById('follow').checked) drawTop();
};
document.querySelectorAll('nav input').forEach(i =>
  i.addEventListener('keydown', e => { if (e.key === 'Enter') doSearch(); })
);

loadLive();
loadLamp();
setInterval(loadLive, 1000);
setInterval(loadLamp, 1000);
setInterval(loadLbEvents, 1000);
setInterval(loadErr, 1000);
doSearch();
</script>
</html>"""


if __name__ == "__main__":
    init()
    threading.Thread(target=tail, daemon=True).start()
    threading.Thread(target=lb_watcher, daemon=True).start()
    app.run(host="0.0.0.0", port=PORT)