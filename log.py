from flask import Flask, jsonify
import subprocess, threading, time, glob, re
from datetime import datetime

app = Flask(__name__)
history = []
current = {"kind": None, "n": 0}

def get_state():
    r = subprocess.run(["systemctl", "is-active", "nginx"],
                       capture_output=True, text=True)
    if r.stdout.strip() != "active":
        return ("stopped", 0)
    n = 0
    for f in ["/etc/nginx/nginx.conf"] + glob.glob("/etc/nginx/conf.d/*.conf"):
        try:
            text = re.sub(r"#.*", "", open(f).read())   # コメントを除く
        except OSError:
            continue
        for body in re.findall(r"upstream\s+\S+\s*\{([^}]*)\}", text):
            n = max(n, len(re.findall(r"\bserver\s+\S+", body)))
    return ("on", n) if n >= 2 else ("off", n)

TEXT = {
    "on": "ロードバランスが有効になりました！",
    "off": "ロードバランスが無効になりました",
    "stopped": "nginxが停止しました",
}

def watcher():
    last = None
    while True:
        state = get_state()
        if state != last:
            kind, n = state
            if last is None:
                text = "監視を開始"
            elif kind != last[0]:
                text = TEXT[kind]
            else:
                text = "振り分け台数が変わりました"
            if kind == "on":
                text += "(" + str(n) + "台に振り分け)"
            history.insert(0, {"time": datetime.now().strftime("%H:%M:%S"),
                               "kind": kind, "text": text})
            del history[50:]
            last = state
        current["kind"], current["n"] = state
        time.sleep(1)

@app.route("/api/status")
def status():
    return jsonify(kind=current["kind"], n=current["n"], history=history)

@app.route("/favicon.ico")
def favicon():
    return "", 204

@app.route("/")
def index():
    return r"""<meta charset="utf-8">
<div id="big" style="font-size:44px;font-weight:bold;padding:24px;text-align:center;color:#fff;background:#888">確認中...</div>
<h3>変化の記録</h3>
<ul id="hist"></ul>
<script>
const COLOR = {on: '#2e9e4f', off: '#e08a00', stopped: '#d33'};
async function load(){
  const d = await (await fetch('/api/status')).json();
  const big = document.getElementById('big');
  if (d.kind === 'on') big.textContent = 'ロードバランス 実行中(' + d.n + '台)';
  else if (d.kind === 'off') big.textContent = 'ロードバランス 停止中(1台のみ)';
  else big.textContent = 'nginx 停止中';
  big.style.background = COLOR[d.kind] || '#888';
  document.getElementById('hist').innerHTML = d.history.map(h =>
    `<li style="color:${COLOR[h.kind]}">${h.time}　${h.text}</li>`
  ).join('');
}
load(); setInterval(load, 1000);
</script>"""

if __name__ == "__main__":
    threading.Thread(target=watcher, daemon=True).start()
    app.run(host="0.0.0.0", port=800