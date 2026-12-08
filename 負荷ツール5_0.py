from flask import Flask, jsonify, render_template_string, request
from threading import Thread, Event, Lock
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import requests
import subprocess
import time

app = Flask(__name__)

# サーバー側で強制する安全上限（ブラウザ側の変更では突破できない）

SAFETY_CAPS = {"workers": 500, "requests": 50000, "duration": 120}
REQUEST_TIMEOUT = (1, 1)

# VM2(LB)の切り替え設定。VM1からSSHでVM2のlbコマンドを実行する。
# コマンドはsudoersに登録したのと同じフルパスで書くこと。
LB_SSH_TARGET = "user@192.168.204.142"
LB_COMMANDS = {
    "on": "/usr/local/bin/lb-on",
    "web1": "/usr/local/bin/lb-web1",
    "web2": "/usr/local/bin/lb-web2",
}
LB_LABELS = {"on": "振り分け（Web1＋Web2）", "web1": "Web1のみ", "web2": "Web2のみ"}

PRESETS = {
    "weak": {"label": "弱", "workers": 1, "requests": 20, "duration": 10,
             "description": "動作確認・ごく軽い負荷"},
    "medium": {"label": "中", "workers": 5, "requests": 100, "duration": 40,
               "description": "通常の検証向け"},
    "strong": {"label": "強", "workers": 200, "requests": 1000, "duration": 60,
               "description": "高負荷・管理下の検証環境向け"},
}

WEAPONS = {
    "hinoki": {"label": "ひのきのぼう", "workers": 1, "description": "軽く扱いやすい入門用の武器"},
    "steel": {"label": "はがねのけん", "workers": 5, "description": "安定した攻撃力を持つ標準的な剣"},
    "legend": {"label": "でんせつのけん", "workers": 200, "description": "多数の同時攻撃を可能にする伝説の剣"},
}

# JRPG風の「とくぎ」。技は総攻撃回数と継続時間を決定
SKILLS = {
    "quick": {"label": "こうげき", "workers": 1, "requests": 20, "duration": 10,
              "description": "小さく試す基本技"},
    "double": {"label": "はやぶさ斬り", "workers": 10, "requests": 150, "duration": 20,
               "description": "手数を増やす連続攻撃"},
    "flame": {"label": "かえん斬り", "workers": 30, "requests": 400, "duration": 30,
              "description": "中規模の負荷を継続して与える"},
    "thunder": {"label": "いなずま斬り", "workers": 80, "requests": 700, "duration": 45,
                "description": "多数の同時攻撃を行う"},
    "giga": {"label": "ギガスラッシュ", "workers": 200, "requests": 1000, "duration": 60,
             "description": "強力な一撃。管理下の検証環境専用"},
}

lock = Lock()
lb_lock = Lock()
lb_mode = None
stop_event = Event()
running = False
success_count = 0
failure_count = 0
response_times = []
started_at = None
active_preset = "weak"
active_config = {"workers": 1, "requests": 20, "duration": 10}
active_target_label = "A"
active_skill_label = "こうげき"
active_weapon_label = "ひのきのぼう"
active_weapon_label = "ひのきのぼう"


HTML = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>負荷テストツール</title>
<style>
body{margin:0;padding:24px 16px 48px;background:#fff;color:#222;font-family:system-ui,-apple-system,"Segoe UI","Hiragino Sans","Yu Gothic",sans-serif;font-size:14px;line-height:1.6}
main{max-width:720px;margin:0 auto}
h1{font-size:20px;margin:0 0 4px}
h2{font-size:15px;margin:26px 0 8px;padding-bottom:4px;border-bottom:1px solid #ddd}
.sub{color:#666;margin:0}
.note{color:#666;font-size:13px;margin:0 0 8px}
.options{display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:8px}
.opt{text-align:left;padding:8px 10px;border:1px solid #ccc;border-radius:4px;background:#fff;color:inherit;font:inherit;cursor:pointer}
.opt:hover{background:#f5f5f5}
.opt:disabled{opacity:.5;cursor:not-allowed}
.opt.selected{border-color:#222;background:#eee}
.opt b{display:block;font-weight:600}
.opt span{color:#666;font-size:12px}
.target{display:flex;align-items:center;gap:8px;margin-bottom:8px}
.target label{white-space:nowrap}
input[type=url],input[type=number]{padding:6px 8px;border:1px solid #ccc;border-radius:4px;font:inherit;background:#fff;color:#222}
input[type=url]{flex:1;min-width:0}
details{margin-top:12px}
summary{cursor:pointer}
.custom{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:10px;margin-top:10px}
.custom label{display:block;font-size:12px;color:#666}
.custom input{width:100%;box-sizing:border-box}
.loadout{padding:8px 10px;border:1px solid #ddd;border-radius:4px;background:#fafafa}
.actions{margin:12px 0 0;display:flex;gap:8px}
.btn{padding:8px 18px;border:1px solid #222;border-radius:4px;background:#fff;color:#222;font:inherit;cursor:pointer}
.btn.primary{background:#222;color:#fff}
.btn:disabled{opacity:.4;cursor:not-allowed}
#message{margin:8px 0 0;color:#444;min-height:1.5em}
table{border-collapse:collapse;width:100%}
th,td{border:1px solid #ddd;padding:6px 10px;text-align:left}
th{background:#f7f7f7;font-weight:600;width:40%}
.warn{margin-top:26px;color:#666;font-size:12px}
</style>
</head>
<body><main>
<h1>負荷テストツール</h1>
<p class="sub">剣・技・ターゲットを選んで負荷テストを開始します。</p>

<h2>ぶき選択</h2>
<p class="note">剣の種類によって同時攻撃数（Workers）が変わります。</p>
<div class="options">
<button type="button" class="opt selected" data-weapon="hinoki" onclick="selectWeapon('hinoki')"><b>ひのきのぼう</b><span>同時攻撃数：1</span></button>
<button type="button" class="opt" data-weapon="steel" onclick="selectWeapon('steel')"><b>はがねのけん</b><span>同時攻撃数：5</span></button>
<button type="button" class="opt" data-weapon="legend" onclick="selectWeapon('legend')"><b>でんせつのけん</b><span>同時攻撃数：200</span></button>
</div>

<h2>とくぎ選択</h2>
<p class="note">技によって総攻撃回数（Requests）と継続時間が変わります。</p>
<div class="options">
<button type="button" class="opt selected" data-skill="quick" onclick="selectSkill('quick')"><b>こうげき</b><span>総攻撃回数 20 / 10秒</span></button>
<button type="button" class="opt" data-skill="double" onclick="selectSkill('double')"><b>はやぶさ斬り</b><span>総攻撃回数 150 / 20秒</span></button>
<button type="button" class="opt" data-skill="flame" onclick="selectSkill('flame')"><b>かえん斬り</b><span>総攻撃回数 400 / 30秒</span></button>
<button type="button" class="opt" data-skill="thunder" onclick="selectSkill('thunder')"><b>いなずま斬り</b><span>総攻撃回数 700 / 45秒</span></button>
<button type="button" class="opt" data-skill="giga" onclick="selectSkill('giga')"><b>ギガスラッシュ</b><span>総攻撃回数 1,000 / 60秒</span></button>
</div>

<h2>ターゲット選択</h2>
<p class="note">攻撃対象を選び、接続先URLを入力してください。</p>
<div class="target"><input type="radio" name="targetSlot" id="slotA" value="A" checked onchange="selectTarget('A')"><label for="slotA">ターゲット A</label><input id="targetA" type="url" placeholder="http://127.0.0.1:5000/health" autocomplete="url"></div>
<div class="target"><input type="radio" name="targetSlot" id="slotB" value="B" onchange="selectTarget('B')"><label for="slotB">ターゲット B</label><input id="targetB" type="url" placeholder="http://192.168.1.20:5000/health" autocomplete="url"></div>

<h2>LB切り替え（VM2）</h2>
<p class="note">VM2のnginxの振り分け先を切り替えます。ターゲットのURLはVM2（LB）を指定してください。</p>
<div class="options">
<button type="button" class="opt" data-lb="on" onclick="switchLb('on')"><b>振り分け</b><span>Web1 + Web2（lb-on）</span></button>
<button type="button" class="opt" data-lb="web1" onclick="switchLb('web1')"><b>Web1のみ</b><span>lb-web1</span></button>
<button type="button" class="opt" data-lb="web2" onclick="switchLb('web2')"><b>Web2のみ</b><span>lb-web2</span></button>
</div>
<p class="note" id="lbStatus" style="margin-top:8px">このツールからの切り替え：まだなし</p>

<h2>実行</h2>
<div class="loadout" id="loadout"></div>
<details><summary>数値を個別に調整する</summary>
<div class="custom">
<div><label for="customWorkers">剣：同時攻撃数（Workers）</label><input id="customWorkers" type="number" min="1" max="500" step="1" value="3"></div>
<div><label for="customRequests">技：総攻撃回数（Requests）</label><input id="customRequests" type="number" min="1" max="50000" step="1" value="100"></div>
<div><label for="customDuration">技：継続時間（秒）</label><input id="customDuration" type="number" min="1" max="120" step="1" value="30"></div>
</div>
<p class="note">剣の数値を編集するとオリジナルの剣、技側を編集するとオリジナル技として扱います。</p>
<div class="actions"><button type="button" class="btn" onclick="resetCustom()">リセット</button></div>
</details>
<div class="actions"><button type="button" class="btn primary" id="start" onclick="control('start')">開始</button><button type="button" class="btn" id="stop" onclick="control('stop')" disabled>停止</button></div>
<p id="message" role="status">武器を選んで「開始」を押してください。</p>

<h2>結果</h2>
<table>
<tr><th>状態</th><td id="statusText">待機中</td></tr>
<tr><th>成功数</th><td id="success">0</td></tr>
<tr><th>失敗数</th><td id="failure">0</td></tr>
<tr><th>平均応答時間</th><td id="latency">-- ms</td></tr>
<tr><th>経過時間</th><td id="elapsed">0 秒</td></tr>
</table>
<p class="note" id="activeConfig" style="margin-top:8px">現在の設定：ひのきのぼう</p>

<p class="warn">同時実行数が多いと接続先に大きな負荷がかかります。必ず自分が管理する検証環境で使用してください。</p>
</main>
<script>
const weapons={hinoki:{name:'ひのきのぼう',workers:1},steel:{name:'はがねのけん',workers:5},legend:{name:'でんせつのけん',workers:200}};
const skills={quick:{name:'こうげき',requests:20,duration:10},double:{name:'はやぶさ斬り',requests:150,duration:20},flame:{name:'かえん斬り',requests:400,duration:30},thunder:{name:'いなずま斬り',requests:700,duration:45},giga:{name:'ギガスラッシュ',requests:1000,duration:60}};
let selectedWeapon='hinoki',selectedSkill='quick',selectedTarget='A';
let customWeapon=false,customTechnique=false;
function selectTarget(slot){selectedTarget=slot;document.getElementById('message').textContent='ターゲット '+slot+' を選択しました。';}
function renderLoadout(){
 const w=weapons[selectedWeapon],s=skills[selectedSkill];
 const workers=customWeapon?Number(document.getElementById('customWorkers').value):w.workers;
 const requests=customTechnique?Number(document.getElementById('customRequests').value):s.requests;
 const duration=customTechnique?Number(document.getElementById('customDuration').value):s.duration;
 document.querySelectorAll('[data-weapon]').forEach(function(el){el.classList.toggle('selected',!customWeapon&&el.dataset.weapon===selectedWeapon);});
 document.querySelectorAll('[data-skill]').forEach(function(el){el.classList.toggle('selected',!customTechnique&&el.dataset.skill===selectedSkill);});
 document.getElementById('loadout').textContent=(customWeapon?'オリジナルの剣':w.name)+' ＋ '+(customTechnique?'オリジナル技':s.name)+' ／ 同時攻撃数 '+workers+' ／ 総攻撃回数 '+requests.toLocaleString()+' ／ 継続時間 '+duration+'秒';
}
function resetCustom(){
 document.getElementById('customWorkers').value=3;
 document.getElementById('customRequests').value=100;
 document.getElementById('customDuration').value=30;
 customWeapon=false;customTechnique=false;
 renderLoadout();
 document.getElementById('message').textContent='個別設定をリセットしました。';
}
function selectWeapon(key){selectedWeapon=key;customWeapon=false;renderLoadout();document.getElementById('message').textContent=weapons[key].name+'を装備しました。';}
function selectSkill(key){selectedSkill=key;customTechnique=false;renderLoadout();document.getElementById('message').textContent=skills[key].name+'を選択しました。';}
document.getElementById('customWorkers').addEventListener('input',function(){customWeapon=true;renderLoadout();});
for(const id of ['customRequests','customDuration'])document.getElementById(id).addEventListener('input',function(){customTechnique=true;renderLoadout();});
renderLoadout();
async function switchLb(mode){
 const buttons=document.querySelectorAll('[data-lb]');
 buttons.forEach(function(b){b.disabled=true;});
 document.getElementById('message').textContent='VM2のLBを切り替え中です...';
 try{
  const response=await fetch('/api/lb',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:mode})});
  const data=await response.json();
  document.getElementById('message').textContent=data.message;
 }catch(error){document.getElementById('message').textContent='通信エラーが発生しました。';}
 buttons.forEach(function(b){b.disabled=false;});
 await update();
}
async function control(action){
 const start=document.getElementById('start'),stop=document.getElementById('stop');
 start.disabled=true;stop.disabled=true;
 try{
  const options={method:'POST',headers:{'Content-Type':'application/json'}};
  if(action==='start'){
   const targetUrl=document.getElementById('target'+selectedTarget).value.trim();
   if(!targetUrl){document.getElementById('message').textContent='対象 '+selectedTarget+' のURLを入力してください。';start.disabled=false;return;}
   try{const parsed=new URL(targetUrl);if(!['http:','https:'].includes(parsed.protocol)||!parsed.hostname)throw new Error('invalid URL');}
   catch(error){document.getElementById('message').textContent='有効な http:// または https:// のURLを入力してください。';start.disabled=false;return;}
   const payload={weapon:selectedWeapon,skill:selectedSkill,custom_weapon:customWeapon,custom_technique:customTechnique,target_url:targetUrl,target_label:selectedTarget};
   if(customWeapon)payload.workers=Number(document.getElementById('customWorkers').value);
   if(customTechnique){payload.requests=Number(document.getElementById('customRequests').value);payload.duration=Number(document.getElementById('customDuration').value);}
   const limits={workers:[1,500],requests:[1,50000],duration:[1,120]};
   for(const [key,[min,max]] of Object.entries(limits)){
    if(payload[key]!==undefined&&(!Number.isInteger(payload[key])||payload[key]<min||payload[key]>max)){document.getElementById('message').textContent='数値が範囲外です。';start.disabled=false;return;}
   }
   options.body=JSON.stringify(payload);
  }
  const response=await fetch('/api/'+action,options);
  const data=await response.json();
  document.getElementById('message').textContent=data.message;
 }catch(error){document.getElementById('message').textContent='通信エラーが発生しました。';}
 await update();
}
async function update(){
 try{
  const response=await fetch('/api/status'),data=await response.json();
  document.getElementById('success').textContent=data.success.toLocaleString();
  document.getElementById('failure').textContent=data.failure.toLocaleString();
  document.getElementById('latency').textContent=data.avg_ms===null?'-- ms':data.avg_ms.toFixed(1)+' ms';
  document.getElementById('elapsed').textContent=data.elapsed+' 秒';
  const lbNames={on:'振り分け（Web1＋Web2）',web1:'Web1のみ',web2:'Web2のみ'};
  document.getElementById('lbStatus').textContent=data.lb_mode?'このツールで最後に切り替えた状態：'+lbNames[data.lb_mode]:'このツールからの切り替え：まだなし';
  document.querySelectorAll('[data-lb]').forEach(function(el){el.classList.toggle('selected',el.dataset.lb===data.lb_mode);});
  document.getElementById('start').disabled=data.running;
  document.getElementById('stop').disabled=!data.running;
  document.getElementById('statusText').textContent=data.running?'テスト実行中':'待機中';
  document.getElementById('activeConfig').textContent='実行中：'+data.weapon+' ＋ '+data.skill+' ・ 対象 '+data.target_label+'（同時攻撃 '+data.config.workers+' / 総攻撃 '+data.config.requests.toLocaleString()+' 回 / '+data.config.duration+' 秒）';
 }catch(error){}
}
update();setInterval(update,1000);
</script></body></html>"""


@app.route("/")
def index():
    return render_template_string(HTML)


@app.route("/health")
def health():
    value = sum(range(200000))
    return jsonify(ok=True, value=value)


def send_one_request(target_url):
    global success_count, failure_count, response_times
    if stop_event.is_set():
        return

    started = time.perf_counter()
    try:
        response = requests.get(target_url, timeout=REQUEST_TIMEOUT)
        elapsed_ms = (time.perf_counter() - started) * 1000
        with lock:
            if response.ok:
                success_count += 1
            else:
                failure_count += 1
            response_times.append(elapsed_ms)
    except requests.RequestException:
        with lock:
            failure_count += 1


def run_test(config, target_url):
    global running
    deadline = time.monotonic() + config["duration"]
    try:
        with ThreadPoolExecutor(max_workers=config["workers"]) as pool:
            pending = set()
            submitted = 0
            while (not stop_event.is_set()
                   and time.monotonic() < deadline
                   and submitted < config["requests"]):
                if len(pending) >= config["workers"]:
                    done, pending = wait(pending, return_when=FIRST_COMPLETED)
                    for future in done:
                        future.result()
                    continue
                pending.add(pool.submit(send_one_request, target_url))
                submitted += 1

            for future in pending:
                future.result()
    finally:
        with lock:
            running = False


@app.route("/api/start", methods=["POST"])
def start():
    global running, success_count, failure_count
    global response_times, started_at, active_preset, active_config, active_target_label

    payload = request.get_json(silent=True) or {}
    target_url = str(payload.get("target_url", "")).strip()
    target_label = payload.get("target_label", "A")
    from urllib.parse import urlparse
    parsed_target = urlparse(target_url)
    if target_label not in ("A", "B") or parsed_target.scheme not in ("http", "https") or not parsed_target.netloc:
        return jsonify(message="攻撃対象A/BのURLを正しく入力してください（http/https）。"), 400

    weapon_key = payload.get("weapon", "hinoki")
    skill_key = payload.get("skill", "quick")
    if weapon_key not in WEAPONS or skill_key not in SKILLS:
        return jsonify(message="剣または技の選択が無効です。"), 400

    weapon = WEAPONS[weapon_key]
    skill = SKILLS[skill_key]
    try:
        workers = int(payload.get("workers", weapon["workers"])) if payload.get("custom_weapon") else weapon["workers"]
        requests_count = int(payload.get("requests", skill["requests"])) if payload.get("custom_technique") else skill["requests"]
        duration = int(payload.get("duration", skill["duration"])) if payload.get("custom_technique") else skill["duration"]
    except (TypeError, ValueError):
        return jsonify(message="作戦メニューの数値は整数で入力してください。"), 400

    config = {"workers": workers, "requests": requests_count, "duration": duration}
    for key, value in config.items():
        if value < 1 or value > SAFETY_CAPS[key]:
            return jsonify(message=f"{key} の設定値が安全上限の範囲外です。"), 400

    active_weapon_name = "オリジナルの剣" if payload.get("custom_weapon") else weapon["label"]
    active_skill_name = "オリジナル技" if payload.get("custom_technique") else skill["label"]
    selected_label = f"{active_weapon_name}＋{active_skill_name}"

    with lock:
        if running:
            return jsonify(message="すでに実行中です。"), 409
        stop_event.clear()
        success_count = 0
        failure_count = 0
        response_times = []
        started_at = time.monotonic()
        active_preset = "independent_selection"
        active_config = config.copy()
        active_target_label = target_label
        active_skill_label = active_skill_name
        active_weapon_label = active_weapon_name
        running = True
        Thread(target=run_test, args=(config, target_url), daemon=True).start()

    return jsonify(message=f"負荷テストを「{selected_label}」で開始しました。")


@app.route("/api/lb", methods=["POST"])
def switch_lb():
    global lb_mode
    payload = request.get_json(silent=True) or {}
    mode = payload.get("mode")
    if mode not in LB_COMMANDS:
        return jsonify(message="LBの切り替え指定が無効です。"), 400

    with lb_lock:
        try:
            result = subprocess.run(
                ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
                 LB_SSH_TARGET, "sudo", LB_COMMANDS[mode]],
                capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.TimeoutExpired):
            return jsonify(message="VM2へのSSH接続に失敗しました。"), 502
        if result.returncode != 0:
            lines = (result.stderr or result.stdout).strip().splitlines()
            detail = lines[-1] if lines else "終了コード " + str(result.returncode)
            return jsonify(message="LBの切り替えに失敗しました：" + detail), 502
        lb_mode = mode

    return jsonify(message=f"LBを「{LB_LABELS[mode]}」に切り替えました。", mode=mode)


@app.route("/api/stop", methods=["POST"])
def stop():
    with lock:
        if not running:
            return jsonify(message="テストは停止しています。")
    stop_event.set()
    return jsonify(message="停止要求を送信しました。実行中の通信が終了すると停止します。")


@app.route("/api/status")
def status():
    with lock:
        running_now = running
        successes = success_count
        failures = failure_count
        times = list(response_times)
        start_time = started_at
        preset_key = active_preset
        config = active_config.copy()
        target_label = active_target_label
        lb_mode_now = lb_mode

    elapsed = int(time.monotonic() - start_time) if start_time is not None else 0
    avg_ms = sum(times) / len(times) if times else None
    return jsonify(
        running=running_now,
        status="実行中" if running_now else "停止中",
        preset=preset_key,
        config=config,
        success=successes,
        failure=failures,
        avg_ms=avg_ms,
        elapsed=elapsed,
        target_label=target_label,
        skill=active_skill_label,
        weapon=active_weapon_label,
        lb_mode=lb_mode_now,
    )


if __name__ == "__main__":
    # LANへ意図せず公開しないよう、ローカルPCからのみ接続可能にします。
    app.run(host="192.168.204.141", port=5000, debug=False, threaded=True)
